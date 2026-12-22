"""Command line: ``autotft update`` refreshes the data, ``autotft serve`` shows it."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import sys
import threading
import webbrowser
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from autotft.backup import daily_backup
from autotft.config import DOUBLE_UP, MODE_LABELS, MODES, SOLO, TIER_ORDER, Settings
from autotft.files import write_json
from autotft.gamedata.cdragon import fetch_gamedata
from autotft.gamedata.ddragon import (
    add_local_augment_texts,
    ddragon_version,
    fetch_unlockables,
    has_local_names,
    same_language,
)
from autotft.gamedata.unlocks import UNLOCKS, load_unlocks, merge_unlocks, parse_unlockables, save_unlocks, use_fetched
from autotft.gamedata.models import GameData
from autotft.sources import check_if_due
from autotft.meta.infer import carry_inferred, enrich_gamedata
from autotft.coach import COACH_TIER, baselines, participant_metrics, read_participants, round_baselines_from_store
from autotft.meta.duo import duo_stats
from autotft.me import (
    MY_GAMES_LOCK,
    load_me,
    RECENT_GAMES,
    RiotIdError,
    fetch_my_games,
    game_row,
    latest_game_is_new,
    level_reference,
    load_cache,
    rebuild_me,
    refresh_rank,
    save_cache,
)
from autotft.meta.early import early_guide, relink
from autotft.meta.elo import at_or_above, band_index, band_label, default_band, elo_bands, in_band, lobby_tiers
from autotft.meta.heroes import HeroOptions, hero_augments
from autotft.meta.metatft import REFRESH_AFTER, fetch_planner_codes, refresh_augment_tiers
from autotft.meta.hotfix import detect_hotfix
from autotft.meta.livepatch import is_live, load_live_patch, read_live_patches
from autotft.meta.trends import attach_trends
from autotft.meta.stats import StatsOptions, build_stats, load_stats, save_stats, select_patches
from autotft.notify import game_message, notify
from autotft.peers import peer_profile, regular_players
from autotft.places import places_of
from autotft.planner import decode_team, encode_team
from autotft.references import fetch_references, load_references
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.crawler import CrawlOptions, crawl
from autotft.riot.routing import region_for
from autotft.store.db import Store
from autotft.updater import AutoUpdater, Repeater, read_status, write_status

log = logging.getLogger("autotft")

WATCH_EVERY_MINUTES = 3.0
RAW_PATCHES_KEPT = 2  # the current patch and the previous one keep their raw payloads
MIN_COACH_GAMES = 100  # games of a rank before the coach compares with them
NEWS_FOR = timedelta(days=3)  # a patch older than this is not announced as new
RANK_RECHECKS = 3  # reads of the rank after a game: Riot's league data can lag behind the match


def _load_or_fetch_gamedata(settings: Settings, *, refresh: bool) -> GameData:
    path = settings.gamedata_path
    if refresh or not path.is_file():
        try:
            gamedata = fetch_gamedata(settings.cdragon_channel, settings.locale, game_locale=settings.game_locale)
            gamedata = add_planner_codes(gamedata)
            if path.is_file():
                # Keep the traits read from match data until the next stats run reads them again.
                gamedata = carry_inferred(gamedata, GameData.load(path))
            gamedata.save(path)
            log.info(
                "Game data: Set %s (%s), %d champions, %d items, %d augments",
                gamedata.set_number,
                gamedata.set_name,
                len(gamedata.champions),
                len(gamedata.items),
                len(gamedata.augments),
            )
            _record_patch(settings, gamedata)
            refresh_unlocks(settings, gamedata)
            return gamedata
        except Exception as exc:  # network or format problem: fall back to the last good copy
            if not path.is_file():
                raise
            log.warning("Could not refresh game data (%s); using the saved copy", exc)
    load_unlocks(settings.unlocks_path)  # the quests read at the last update, if any
    return GameData.load(path)


def add_planner_codes(gamedata: GameData, client: httpx.Client | None = None) -> GameData:
    """Team Planner indexes from MetaTFT when CommunityDragon has none for this set yet (Set 19:
    CommunityDragon stopped at Set 18). Champions that already have one keep it."""
    if any(c.planner_code for c in gamedata.champions.values()):
        return gamedata
    own = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        codes = fetch_planner_codes(client, gamedata.set_mutator)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Team Planner indexes not read from MetaTFT (%s)", exc)
        return gamedata
    finally:
        if own:
            client.close()
    champions = {
        api: replace(c, planner_code=codes[api]) if api in codes and not c.planner_code else c
        for api, c in gamedata.champions.items()
    }
    found = sum(1 for c in champions.values() if c.planner_code)
    if found:
        log.info("Team Planner indexes of %d champions read from MetaTFT", found)
    return replace(gamedata, champions=champions)


def refresh_unlocks(settings: Settings, gamedata: GameData, client: httpx.Client | None = None) -> list[str] | None:
    """Read the quests of the locked champions from Data Dragon, compare them with the hand table
    and keep the result (unlocks.json). Returns what differs from the hand table, ``None`` when
    Data Dragon has no quests for this set or cannot be reached: the hand table stays in use."""
    own = client is None
    client = client or httpx.Client(timeout=20.0, follow_redirects=True)
    try:
        version = ddragon_version(gamedata)
        data = fetch_unlockables(client, settings.locale, version)
        local = None
        if data and not same_language(settings.game_locale, settings.locale):
            local = fetch_unlockables(client, settings.game_locale, version)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Unlock quests not read from Data Dragon (%s); the saved ones stay", exc)
        return None
    finally:
        if own:
            client.close()
    names = {c.api_name: (c.name, c.cost) for c in gamedata.champions.values()}
    fetched = parse_unlockables(data or {}, names, local)
    if not fetched:
        return None
    merged, changes = merge_unlocks(UNLOCKS.get(gamedata.set_number, {}), fetched)
    for change in changes:
        log.info("Unlock quest from Data Dragon: %s", change)
    save_unlocks(settings.unlocks_path, gamedata.set_number, merged, changes)
    use_fetched(gamedata.set_number, merged)
    return changes


def add_missing_local_names(settings: Settings) -> bool:
    """Give the saved augments, champions, traits and items their names in the game client's
    language when they have none (saved by an older AutoTFT). The next update does it anyway; this makes the search by the
    names seen in game work at once. Returns whether the saved game data changed."""
    path = settings.gamedata_path
    if same_language(settings.game_locale, settings.locale) or not path.is_file():
        return False
    try:
        gamedata = GameData.load(path)
        if has_local_names(gamedata) or not (gamedata.augments or gamedata.champions):
            return False
        with httpx.Client(timeout=20.0, follow_redirects=True) as client:
            localized = add_local_augment_texts(gamedata, client, settings.game_locale, settings.locale)
        if localized.to_dict() == gamedata.to_dict():
            return False
        localized.save(path)
        return True
    except Exception as exc:  # never stops the app from starting
        log.warning("Augment names in %s not added (%s)", settings.game_locale, exc)
        return False


def refresh_augments_at_start(settings: Settings) -> None:
    """At start: the augment names seen in game if an older AutoTFT saved none, and MetaTFT's
    augment tier list if none was read in the last hours (an update reads it anyway)."""
    add_missing_local_names(settings)
    refresh_augment_tiers(settings.augment_stats_path, max_age=REFRESH_AFTER, language=settings.game_locale)


def start_augments_refresh(settings: Settings) -> threading.Thread:
    """Run :func:`refresh_augments_at_start` in the background, so the page opens at once."""
    thread = threading.Thread(target=refresh_augments_at_start, args=(settings,), name="autotft-augments", daemon=True)
    thread.start()
    return thread


def _record_patch(settings: Settings, gamedata: GameData, client: httpx.Client | None = None) -> None:
    """Date the games: against the exact patch MetaTFT gives, else against the changes of the game
    data, where a new version starts a new patch."""
    if not gamedata.fingerprint:
        return
    with Store(settings.db_path) as store:
        exact = {p.label for p in store.patches(gamedata.set_number) if p.exact}
        live = read_live_patches(settings.patch_path, gamedata.set_number, exact, client=client)
        patch, is_new = store.record_game_data(
            gamedata.set_number,
            gamedata.fingerprint,
            source=gamedata.source,
            version_label=gamedata.version_label,
            guess=not live,
        )
        if live:
            patch, is_new = store.follow_patches(gamedata.set_number, [(p.label, p.start_ms) for p in live])
    if is_new and patch.started_at:
        log.warning("New patch %s, since %s UTC: stats will move to it", patch.label, patch.started_at.strftime("%Y-%m-%d %H:%M"))
        if datetime.now(timezone.utc) - patch.started_at < NEWS_FOR:
            notify("New patch", f"Patch {patch.label} is out: AutoTFT collects its games; the tier list moves to it at 300 games.")
    elif is_new:
        log.info("Patch %s recorded", patch.label)


def cmd_gamedata(settings: Settings, args: argparse.Namespace) -> int:
    _load_or_fetch_gamedata(settings, refresh=True)
    return 0


def crawl_since(settings: Settings, args: argparse.Namespace, gamedata: GameData) -> datetime:
    """Oldest game to fetch: ``--days`` ago, or the start of the current patch if later."""
    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    if getattr(args, "all_patches", False):
        return since
    with Store(settings.db_path) as store:
        patch = store.current_patch(gamedata.set_number)
    if patch is not None and patch.started_at and patch.started_at > since:
        log.info("Collecting games of patch %s only (since %s UTC)", patch.label, patch.started_at.strftime("%Y-%m-%d %H:%M"))
        return patch.started_at
    return since


def my_tier(settings: Settings) -> str | None:
    """The player's tier from the last rank My games read, if any."""
    history = load_cache(settings.my_matches_path).get("lp_history") or []
    tier = history[-1].get("tier") if history else None
    return tier.upper() if tier and tier.upper() in TIER_ORDER else None


async def _crawl(settings: Settings, args: argparse.Namespace, gamedata: GameData) -> None:
    min_tier = (args.min_tier or settings.min_tier).upper()
    focus = my_tier(settings)
    if focus and not args.min_tier and TIER_ORDER.index(focus) > TIER_ORDER.index(min_tier):
        min_tier = focus  # your own games are compared with players of your rank too
    options = CrawlOptions(
        platforms=tuple(args.platforms or settings.platforms),
        min_tier=min_tier,
        focus_tier=focus,
        players_per_platform=args.players,
        matches_per_player=args.per_player,
        max_new_matches_per_platform=args.max_matches,
        since=crawl_since(settings, args, gamedata),
        set_number=gamedata.set_number,
    )
    if not settings.api_key:
        log.warning("RIOT_API_KEY is not set: requests only work if a proxy adds the key")
    async with RiotClient(settings.api_key, usage_path=settings.api_usage_path) as client:
        with Store(settings.db_path) as store:
            reports = await crawl(client, store, options)
            for report in reports:
                log.info(
                    "%s: %d players, %d new matches, %d fetched, %d kept, %d ranks read%s",
                    report.platform,
                    report.players,
                    report.new_match_ids,
                    report.fetched,
                    report.kept,
                    report.ranks_read,
                    f", {len(report.errors)} errors" if report.errors else "",
                )
            log.info("Database: %s", store.summary())


def cmd_crawl(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=False)
    asyncio.run(_crawl(settings, args, gamedata))
    return 0


MIN_REGION_MATCHES = 300  # games of one region before the stats read that region alone


def stats_region(settings: Settings) -> str | None:
    """The region the stats should read: the player's own (auto), a named one, or None for all."""
    choice = (settings.stats_region or "auto").lower()
    if choice == "all":
        return None
    if choice == "auto":
        return region_for(settings.my_platform)
    return choice


def clean_boards(settings: Settings, store: Store, boards: list, gamedata: GameData, regions: dict[str, int]):
    """Leave out the boards of players who were not playing (AFK), then keep the player's region
    alone once it has MIN_REGION_MATCHES games: the meta of your server, not a mix of three.
    Returns the boards and the region they come from (None: every region)."""
    from autotft.meta.boards import is_abnormal
    from autotft.meta.comps import playable_units

    kept = [b for b in boards if not is_abnormal(b, len(playable_units(b, gamedata)))]
    if dropped := len(boards) - len(kept):
        log.info("Left out %d boards of players who were not playing (%.1f%%)", dropped, 100 * dropped / len(boards))
    target = stats_region(settings)
    if not target:
        return kept, None
    if regions.get(target, 0) < MIN_REGION_MATCHES:
        log.info("Only %d %s games: the stats read every region", regions.get(target, 0), target.title())
        return kept, None
    region_of = store.match_regions({b.match_id for b in kept})
    return [b for b in kept if region_of.get(b.match_id) == target], target


TRAITS_REREAD_GROWTH = 1.25  # read the champions' traits again once the boards grew by a quarter


def _code_version() -> str:
    """The build commit of the Windows app, or a hash of the source files when run from source."""
    from autotft.selfupdate import BUILD_COMMIT

    if BUILD_COMMIT:
        return BUILD_COMMIT
    digest = hashlib.sha1()
    for path in sorted(Path(__file__).parent.rglob("*.py")):
        digest.update(path.read_bytes())
    return digest.hexdigest()


def stats_signature(settings: Settings, store: Store, gamedata: GameData) -> str:
    """Everything the stats depend on. The same signature as the saved stats: nothing to redo.
    The day is part of it, so recency weights move on even without new games."""
    inputs = [
        _code_version(),
        gamedata.fingerprint,
        gamedata.set_number,
        store.input_marks(gamedata.set_number),
        [settings.min_tier, settings.stats_region, settings.coach_tier, list(settings.platforms), settings.mode],
        datetime.now(timezone.utc).strftime("%Y-%m-%d"),
    ]
    return hashlib.sha1(json.dumps(inputs, default=str, sort_keys=True).encode("utf-8")).hexdigest()


def _traits_cache(settings: Settings) -> dict:
    try:
        return json.loads((settings.data_dir / "inferred.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def cmd_stats(settings: Settings, args: argparse.Namespace) -> int:
    """The stats of each mode, apart: ranked games make the ranked stats, Double Up games the
    Double Up ones. Ranked is required; Double Up only once some games of it are stored."""
    code = mode_stats(settings.for_mode(SOLO), args)
    mode_stats(settings.for_mode(DOUBLE_UP), args)
    return code


def mode_stats(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=False)
    options = StatsOptions(places=places_of(settings.mode))
    queue_id = settings.queue_id
    label = MODE_LABELS[settings.mode]
    with Store(settings.db_path) as store:
        if filled := store.backfill_finishes():
            log.info("End-of-game fields stored for %d older games", filled)
        patch_counts = store.patch_counts(gamedata.set_number, queue_id)
        if not patch_counts:
            if settings.mode != SOLO:
                log.info("No %s games of Set %s yet: no %s stats", label, gamedata.set_number, label)
                return 0
            log.error("No ranked matches of Set %s in the database: run `autotft crawl` first", gamedata.set_number)
            return 1
        signature = stats_signature(settings, store, gamedata)
        saved = load_stats(settings.stats_path) if settings.stats_path.is_file() else None
        if not getattr(args, "force", False) and saved and saved.get("input_signature") == signature:
            log.info("%s: no new games or ranks since the last stats, kept as they are", label)
            return 0
        patches = select_patches(patch_counts, options.min_patch_matches)
        # Raw payloads only for the patches the stats read, the one before, and your own games:
        # boards and end-of-game fields stay for every game, so the database stays small and fast.
        keep = {p for p, _ in patch_counts[:RAW_PATCHES_KEPT]} | set(patches)
        mine = set(load_cache(settings.my_matches_path).get("matches") or {})
        # Ranked prunes for both modes (Double Up reads the same patches or older ones it then lacks).
        if settings.mode == SOLO and (dropped := store.prune_raw(gamedata.set_number, keep, mine)):
            log.info("Raw payloads of %d older games dropped (their boards stay)", dropped)
        boards = list(store.iter_boards(gamedata.set_number, queue_id=queue_id, patches=patches))
        regions = store.region_counts(gamedata.set_number, patches, queue_id=queue_id)
        boards, region_scope = clean_boards(settings, store, boards, gamedata, regions)
        # The rank of each game, from the players AutoTFT knows in it: one set of stats per elo band.
        lobbies = lobby_tiers(store.player_tiers(gamedata.set_number, queue_id=queue_id, patches=patches))
        teams: dict = {}
        if settings.mode == DOUBLE_UP:  # who played with whom, for the comps that go well together
            store.backfill_teams(queue_id)
            teams = store.teams({b.match_id for b in boards})
        match_ids = {b.match_id for b in boards}
        bands = elo_bands(lobbies, match_ids, settings.min_tier)
        # The coach measures your games against the rank you aim for (Diamond+ by default), whatever
        # band the pages show; with too few such games, against Diamond+, then every game.
        coach_ref, coach_ids = bands[-1]["label"], match_ids
        for coach_tier in (settings.coach_tier, COACH_TIER):
            ids = {m for m in match_ids if at_or_above(lobbies.get(m), coach_tier)}
            if len(ids) >= MIN_COACH_GAMES:
                coach_ref, coach_ids = band_label(coach_tier), ids
                break
        if coach_ref != band_label(settings.coach_tier):
            log.info("Too few %s games (%s): the coach compares with %s", band_label(settings.coach_tier), label, coach_ref)
        regulars = regular_players(boards, coach_ids)
        peers: dict[str, list[tuple[str, dict]]] = defaultdict(list)  # their final boards, read like yours below

        def reference_boards():
            for match_id, raw in read_participants(store.conn, gamedata.set_number, queue_id, patches, coach_ids):
                if raw.get("puuid") in regulars:
                    peers[raw["puuid"]].append((match_id, raw))
                yield participant_metrics(raw, gamedata)

        coach_baseline = baselines(reference_boards(), places_of(settings.mode))
        # The same players, by the round they went out at: comparisons at equal round.
        round_baseline = round_baselines_from_store(
            store.conn, gamedata.set_number, queue_id, gamedata, patches, coach_ids
        )
        # Trends: the previous patch's boards (not read by the stats) and Korea's, where comps
        # often rise first.
        older = [p for p, _ in patch_counts if p not in patches][:1]
        previous_boards = list(store.iter_boards(gamedata.set_number, queue_id=queue_id, patches=older)) if older else []
        korea_boards = []
        if region_scope and region_scope != "asia" and regions.get("asia", 0):
            every = list(store.iter_boards(gamedata.set_number, queue_id=queue_id, patches=patches))
            region_of = store.match_regions({b.match_id for b in every})
            korea_boards = [b for b in every if region_of.get(b.match_id) == "asia"]
        current = store.current_patch(gamedata.set_number)
        # Data Dragon never lists traits: the ones it has were read from games, so read them again,
        # once per patch and then each time the boards grew by a quarter.
        inferred_only = gamedata.source.startswith("ddragon")
        cache = _traits_cache(settings)
        total_boards = store.count_boards(gamedata.set_number)
        fresh_traits = (
            cache.get("set") == gamedata.set_number
            and cache.get("patch") == (current.label if current else None)
            and total_boards < cache.get("boards", 0) * TRAITS_REREAD_GROWTH
            and all(c.traits for c in gamedata.champions.values())
        )
        if fresh_traits:
            log.info("Champion traits read from %d boards of this patch: kept", cache["boards"])
        elif inferred_only or any(not c.traits for c in gamedata.champions.values()):
            # Every game of the set helps, not only the current patch's: traits rarely change.
            all_boards = list(store.iter_boards(gamedata.set_number))
            gamedata, filled = enrich_gamedata(gamedata, all_boards, force=inferred_only)
            gamedata.save(settings.gamedata_path)
            log.info(
                "Filled in from %d boards: traits of %d champions, breakpoints of %d traits",
                len(all_boards),
                filled["champions"],
                filled["traits"],
            )
            write_json(
                settings.data_dir / "inferred.json",
                {"set": gamedata.set_number, "patch": current.label if current else None, "boards": total_boards},
            )
    counts = dict(patch_counts)
    newest = patch_counts[0][0]
    # Without the exact patch, a hotfix leaves no trace but the results: look for a sudden break
    # inside the newest one.
    start_ms = current.start_ms if current is not None and current.label == newest else 0
    exact = current is not None and is_live(load_live_patch(settings.patch_path))
    hotfix_hint = None if exact else detect_hotfix([b for b in boards if b.patch == newest], gamedata, patch_start_ms=start_ms)
    if hotfix_hint:
        log.warning(
            "Possible hotfix on %s: %d champions changed (%s)",
            hotfix_hint["at"][:10],
            hotfix_hint["shifted"],
            ", ".join(u["name"] for u in hotfix_hint["units"][:3]),
        )
    patch_info = {
        "current": newest,
        "current_matches": counts.get(newest, 0),
        "min_matches": options.min_patch_matches,
        "hotfix_hint": hotfix_hint,
        "previous": older[0] if older else None,
        "started_at": (
            current.started_at.isoformat(timespec="seconds")
            if current is not None and current.label == newest and current.started_at
            else None
        ),
    }
    sources = {
        "platforms": list(settings.platforms),
        "regions": [region_scope] if region_scope else sorted(regions),
        "all_regions": {region: n for region, n in sorted(regions.items())},
        "queue_id": queue_id,
        "mode": settings.mode,
    }
    widest = bands[-1]["tier"]
    default = default_band(bands) or widest
    shown = [default, *(b["tier"] for b in bands if b["available"] and b["tier"] != default)]
    early: dict | None = None
    written: set[Path] = set()
    for tier in shown:
        band_boards = boards if tier == widest else [b for b in boards if in_band(lobbies.get(b.match_id), tier, widest)]
        path = settings.stats_path if tier == default else settings.band_stats_path(tier)
        before = (load_stats(path) or {}).get("comps") if path.is_file() else None
        stats = build_stats(
            band_boards,
            gamedata,
            patches=patches,
            options=options,
            sources={**sources, "min_tier": tier},
            lobby_of=lobbies,
            previous_comps=before,
        )
        stats["patch_info"] = patch_info
        stats["input_signature"] = signature
        stats["app_version"] = _code_version()
        stats["mode"] = settings.mode
        stats["coach_baseline"] = coach_baseline
        if tier == default:  # the band My games reads
            levels, comps = level_reference(stats), stats["comps"]
            coach_baseline["players"] = peer_profile(
                [[game_row(raw, m, comps, gamedata, levels, settings.mode) for m, raw in games] for games in peers.values()],
                coach_baseline,
                comps,
                places_of(settings.mode),
            )
        stats["round_baseline"] = round_baseline
        stats["coach_ref"] = coach_ref
        stats["elo"] = band_index(bands, tier, default)
        # The early boards only depend on the game data: search them once, link them to each band's comps.
        if early is None:
            early = early_guide(gamedata, stats["comps"])
        stats["early"] = early if tier == default else relink(early, stats["comps"])
        stats["heroes"] = hero_augments(band_boards, gamedata, stats["comps"], HeroOptions(places=places_of(settings.mode)))
        if teams:
            stats["duo"] = duo_stats(band_boards, stats["comps"], gamedata, teams)
        attach_trends(stats["comps"], gamedata, previous=previous_boards, korea=korea_boards if region_scope != "asia" else ())
        save_stats(stats, path)
        written.add(path)
        log.info(
            "Stats, %s games%s: %d comps from %d boards (%d matches, patch %s)",
            band_label(tier),
            "" if settings.mode == SOLO else f" ({label})",
            len(stats["comps"]),
            stats["boards"],
            stats["matches"],
            ", ".join(patches),
        )
    for old in settings.mode_dir.glob("stats-*.json"):  # bands without enough games any more
        if old not in written:
            old.unlink(missing_ok=True)
    return 0


def refresh_after_upgrade(settings: Settings) -> bool:
    """A new version of AutoTFT may read the same games better: compute the stats and the My games
    reports again at start, from the games already on this computer, instead of showing the old
    version's numbers until the next update. Returns whether it did."""
    saved = load_stats(settings.stats_path)
    if saved is None or saved.get("app_version") == _code_version() or not settings.db_path.is_file():
        return False
    log.info("AutoTFT was updated: computing the stats again")
    if settings.gamedata_path.is_file():
        _record_patch(settings, GameData.load(settings.gamedata_path))  # games dated as this version does
    if cmd_stats(settings, argparse.Namespace(force=True)) != 0:
        return False
    with MY_GAMES_LOCK:
        my_games = load_cache(settings.my_matches_path)
        if my_games.get("matches"):
            gamedata = GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None
            rebuild_reports(settings, my_games, gamedata)
    return True


def run_update(settings: Settings, args: argparse.Namespace) -> int:
    daily_backup(settings)  # your own files, once a day
    gamedata = _load_or_fetch_gamedata(settings, refresh=True)
    # MetaTFT's augment tier list; a failure never stops the update.
    refresh_augment_tiers(settings.augment_stats_path, language=settings.game_locale)
    asyncio.run(_crawl(settings, args, gamedata))
    code = cmd_stats(settings, args)
    if code == 0 and settings.riot_id:
        try:
            refresh_my_games(settings, count=RECENT_GAMES)
        except (RiotApiError, RiotIdError) as exc:  # the meta update still counts as done
            log.warning("My games not refreshed: %s", exc)
    if code == 0 and settings.reference_players:
        refresh_references(settings)
    return code


def refresh_references(settings: Settings) -> dict:
    """The last games of the players you learn from (Settings > Reference players)."""
    gamedata = GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None

    async def fetch() -> dict:
        async with RiotClient(settings.api_key, usage_path=settings.api_usage_path) as client:
            return await fetch_references(
                client, settings.reference_players, settings.my_platform, load_references(settings.references_path),
                set_number=gamedata.set_number if gamedata else None,
            )

    refs = asyncio.run(fetch())
    write_json(settings.references_path, refs)
    log.info("Reference players: %d games read", sum(len(p["games"]) for p in refs["players"].values()))
    return refs


def cmd_refs(settings: Settings, args: argparse.Namespace) -> int:
    if not settings.reference_players:
        print("No reference players: set AUTOTFT_REFERENCE_PLAYERS=Name#TAG,Other#TAG or use the Settings page.")
        return 1
    refresh_references(settings)
    return 0


def refresh_my_games(settings: Settings, *, count: int) -> dict | None:
    """Fetch the player's recent games and compare them with the current meta."""
    with MY_GAMES_LOCK:
        return _refresh_my_games(settings, count=count)


def _refresh_my_games(settings: Settings, *, count: int) -> dict | None:
    stats = load_stats(settings.stats_path)
    if stats is None:
        log.error("No stats yet: run `autotft update` first")
        return None
    gamedata = GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None
    cache = load_cache(settings.my_matches_path)

    async def fetch() -> dict:
        async with RiotClient(settings.api_key, usage_path=settings.api_usage_path) as client:
            return await fetch_my_games(
                client, settings.riot_id or "", settings.my_platform, cache, count=count, set_number=stats.get("set_number")
            )

    my_games = asyncio.run(fetch())
    save_cache(settings.my_matches_path, my_games)
    report = rebuild_reports(settings, my_games, gamedata)
    s = report["summary"]
    log.info("My games: %d ranked games of the set, average %s", s["games"], s["avg_placement"])
    return report


def newest_game_mode(my_games: dict) -> str:
    """The mode of the newest cached game: ranked unless it was a Double Up game."""
    infos = [(m.get("info") or {}) for m in (my_games.get("matches") or {}).values()]
    newest = max(infos, key=lambda i: int(i.get("game_datetime") or 0), default={})
    queue = newest.get("queue_id", newest.get("queueId"))
    return next((mode for mode, q in MODES.items() if q == queue), SOLO)


def rebuild_reports(settings: Settings, my_games: dict, gamedata: GameData | None) -> dict | None:
    """The My games report of each mode, from its own games and its own stats; returns ranked's.
    A mode without stats yet keeps no report."""
    reports: dict[str, dict] = {}
    for mode in MODES:
        mode_settings = settings.for_mode(mode)
        stats = load_stats(mode_settings.stats_path)
        if stats is None:
            continue
        reports[mode] = rebuild_me(
            my_games, stats, gamedata, mode_settings.me_path, settings.my_matches_path, mode
        )
    return reports.get(SOLO)


def cmd_me(settings: Settings, args: argparse.Namespace) -> int:
    if args.riot_id:
        settings.riot_id = args.riot_id
    if args.platform:
        settings.my_platform = args.platform.lower()
    if not settings.riot_id:
        print("Set your Riot ID: AUTOTFT_RIOT_ID=Name#TAG in .env, or `autotft me --riot-id Name#TAG`.")
        return 1
    try:
        report = refresh_my_games(settings, count=args.count)
    except RiotIdError as exc:
        log.error("%s", exc)
        return 1
    if report is None:
        return 1
    for line in report["insights"]:
        print(f"- {line}")
    return 0


def cmd_update(settings: Settings, args: argparse.Namespace) -> int:
    code = run_update(settings, args)
    if code == 0:
        status = read_status(settings.status_path)
        status.update(last_success=datetime.now(timezone.utc).isoformat(timespec="seconds"), state="idle", error=None)
        write_status(settings.status_path, status)
    return code


def cmd_fields(settings: Settings, args: argparse.Namespace) -> int:
    """Which fields Riot's match payloads carry, in how many of the latest stored games."""
    with Store(settings.db_path) as store:
        survey = store.field_survey(args.set, limit=args.games)
    games = max((max(counts.values(), default=0) for counts in survey.values()), default=0)
    if not games:
        print("No raw games stored yet: run `autotft update` first")
        return 1
    for part, counts in survey.items():
        print(f"{part} ({len(counts)} fields)")
        for key, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            print(f"  {key:<32} {n:>5}/{games}")
    return 0


def cmd_tierlist(settings: Settings, args: argparse.Namespace) -> int:
    stats = load_stats(settings.stats_path)
    if not stats:
        print("No stats yet: run `autotft update`.")
        return 1
    print(f"{stats.get('set_name')} - patch {', '.join(stats.get('patches', []))} - {stats.get('matches')} matches")
    for comp in stats["comps"]:
        print(
            f"{comp['tier']}  {comp['avg_placement']:.2f}  top4 {comp['top4_rate'] * 100:4.0f}%  "
            f"{comp['games']:5d} games  {comp['name']}  [{comp['plan']['summary']}]"
        )
        if comp.get("planner_code"):
            print(f"      planner: {comp['planner_code']}")
    return 0


def cmd_planner(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=False)
    if args.decode:
        for api_name in decode_team(args.decode, gamedata):
            print(f"{api_name}\t{gamedata.champion_name(api_name)}")
        return 0
    by_name = {c.name.lower(): c.api_name for c in gamedata.champions.values()}
    wanted = []
    for name in args.champions:
        api_name = name if name in gamedata.champions else by_name.get(name.lower())
        if api_name is None:
            print(f"Unknown champion: {name}", file=sys.stderr)
            return 1
        wanted.append(api_name)
    print(encode_team(wanted, gamedata, strict=True))
    return 0


class MyGamesWatch:
    """Looks for a finished game every few minutes and analyses it at once (one request when none).

    Post-game only: TFT-MATCH-V1 lists a game once it is over. After a new game the rank is read a
    few more times, so the LP it won or lost lands on that game.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.rank_reads = 0

    def _fresh(self) -> Settings:
        fresh = Settings.from_env(self.settings.env_file)  # a new key or Riot ID works without a restart
        fresh.data_dir = self.settings.data_dir
        return fresh

    def __call__(self) -> str:
        """``"new"`` after a new game, ``"rank"`` after a rank change alone, else ``"none"``."""
        settings = self._fresh()
        if not settings.riot_id or not settings.api_key or not settings.stats_path.is_file():
            return "none"
        cache = load_cache(settings.my_matches_path)

        async def check() -> bool:
            async with RiotClient(settings.api_key, usage_path=settings.api_usage_path) as client:
                return await latest_game_is_new(client, settings.riot_id or "", settings.my_platform, cache)

        if asyncio.run(check()):
            log.info("A game ended: analysing it")
            report = refresh_my_games(settings, count=RECENT_GAMES)
            mode = newest_game_mode(load_cache(settings.my_matches_path))
            if mode != SOLO:  # the report of the mode just played: a Double Up game is told as one
                report = load_me(settings.for_mode(mode).me_path)
            if message := game_message(report):
                notify(f"{MODE_LABELS[mode]} game analysed" if mode != SOLO else "Game analysed", message)
            self.rank_reads = RANK_RECHECKS
            return "new"
        if self.rank_reads <= 0:
            return "none"
        self.rank_reads -= 1
        return "rank" if self._reread_rank(settings) else "none"

    def _reread_rank(self, settings: Settings) -> bool:
        with MY_GAMES_LOCK:
            cache = load_cache(settings.my_matches_path)

            async def read() -> bool:
                async with RiotClient(settings.api_key, usage_path=settings.api_usage_path) as client:
                    return await refresh_rank(client, settings.my_platform, cache)

            if not asyncio.run(read()):
                return False
            self.rank_reads = 0  # the LP moved: that game is settled
            save_cache(settings.my_matches_path, cache)
            gamedata = GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None
            rebuild_reports(settings, cache, gamedata)
            return True


class MyGamesRefresh:
    """The My games page's "Refresh my games" button: reads your finished games now, in the background.

    The game watcher does the same within a few minutes of a game; the button saves the wait, and
    works when the watcher is off. One refresh at a time; the page polls :meth:`status`.
    """

    def __init__(self, settings: Settings, job: Callable[[Settings], dict | None] | None = None):
        self.settings = settings
        self.job = job or (lambda fresh: refresh_my_games(fresh, count=RECENT_GAMES))
        self._lock = threading.Lock()
        self._state: dict = {"state": "idle", "started_at": None, "finished_at": None, "error": None, "games": None}

    def _fresh(self) -> Settings:
        fresh = Settings.from_env(self.settings.env_file)  # a Riot ID saved in Settings works without a restart
        fresh.data_dir = self.settings.data_dir
        return fresh

    def status(self) -> dict:
        with self._lock:
            return dict(self._state)

    def start(self) -> str | None:
        """Start a refresh; returns why it cannot start (no Riot ID, no key...), else None."""
        settings = self._fresh()
        if not settings.riot_id:
            return "Add your Riot ID on the Settings page first"
        if not settings.api_key:
            return "Add your Riot API key on the Settings page first"
        if not settings.stats_path.is_file():
            return "No tier list yet: wait for the first update to finish"
        with self._lock:
            if self._state["state"] == "running":
                return None  # already on it: the page just waits for it
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._state = {"state": "running", "started_at": now, "finished_at": None, "error": None, "games": None}
        threading.Thread(target=self._run, args=(settings,), name="autotft-my-games-refresh", daemon=True).start()
        return None

    def _run(self, settings: Settings) -> None:
        error, games = None, None
        try:
            report = self.job(settings)
            if report is None:
                error = "No tier list yet: wait for the first update to finish"
            else:
                games = (report.get("summary") or {}).get("games")
        except RiotIdError as exc:
            error = str(exc)
        except RiotApiError as exc:
            error = f"Riot API: {exc}"
        except Exception as exc:  # the page shows it; the app keeps running
            log.exception("My games refresh failed")
            error = f"Refresh failed: {exc}"
        with self._lock:
            self._state = {
                **self._state,
                "state": "error" if error else "idle",
                "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "error": error,
                "games": games,
            }


def make_game_watch(settings: Settings, minutes: float = WATCH_EVERY_MINUTES) -> Repeater:
    return Repeater(MyGamesWatch(settings), timedelta(minutes=minutes), name="autotft-my-games")


def make_updater(settings: Settings, hours: float) -> AutoUpdater:
    """An updater that runs ``autotft update`` with its default options."""
    data_dir, platforms, min_tier = settings.data_dir, settings.platforms, settings.min_tier

    def update() -> None:
        fresh = Settings.from_env(settings.env_file)  # re-read it: a new API key works without a restart
        fresh.data_dir, fresh.platforms, fresh.min_tier = data_dir, platforms, min_tier
        # The very first run fetches fewer games, so a tier list shows up in minutes, not an hour;
        # the next runs fill in the rest.
        first_run = [] if fresh.stats_path.is_file() else ["--players", "60", "--max-matches", "300"]
        before = (load_stats(fresh.stats_path) or {}).get("patches") if fresh.stats_path.is_file() else None
        args = build_parser().parse_args(["update", *first_run])
        try:  # once a day: a source that is down or changed its format shows in a banner
            gamedata = GameData.load(fresh.gamedata_path) if fresh.gamedata_path.is_file() else None
            check_if_due(fresh.sources_path, gamedata.set_mutator if gamedata else None)
        except Exception as exc:  # never stops an update
            log.warning("Sources not checked (%s)", exc)
        if run_update(fresh, args) != 0:
            raise RuntimeError("update finished without stats (no matches of the current set yet?)")
        after = (load_stats(fresh.stats_path) or {}).get("patches")
        if first_run:
            notify("Tier list ready", "AutoTFT's first tier list is ready: open the Comps page.")
        elif before and after and len(after) == 1 and after != before:  # the new patch is read alone now
            notify("Tier list ready", f"The tier list now reads patch {after[0]} alone.")

    return AutoUpdater(
        update,
        settings.status_path,
        interval=timedelta(hours=hours),
        at_start=lambda: refresh_after_upgrade(settings),
    )


def cmd_serve(settings: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    from autotft.web.app import create_app

    start_augments_refresh(settings)
    updater = None
    if args.update_every > 0:
        updater = make_updater(settings, args.update_every)
        updater.start()
        print(f"Auto-update every {args.update_every:g} h (now if the data is older); --update-every 0 turns it off")
    watch = make_game_watch(settings, args.watch_every) if args.watch_every > 0 else None
    if watch is not None:
        watch.start()
    from autotft.lan import SERVER, bind_host

    args.host = args.host or bind_host(settings)
    url = f"http://{'127.0.0.1' if args.host == '0.0.0.0' else args.host}:{args.port}/"
    if args.open:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"AutoTFT running at {url} (Ctrl+C to stop)")
    try:
        uvicorn.run(create_app(settings, updater=updater), host=args.host, port=args.port, **SERVER)
    finally:
        if updater is not None:
            updater.stop()
        if watch is not None:
            watch.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autotft", description="Personal TFT coach built on the Riot API.")
    parser.add_argument("--data-dir", type=Path, help="Where the database and stats live (default: ./data)")
    sub = parser.add_subparsers(dest="command", required=True)

    def crawl_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--platforms", type=lambda s: [x.strip().lower() for x in s.split(",") if x.strip()],
                       help="Comma-separated platforms, e.g. euw1,eun1,kr,na1")
        p.add_argument("--min-tier", help="Lowest ranked tier to collect games from (default: GOLD)")
        p.add_argument("--players", type=int, default=200, help="Players per platform (default: 200)")
        p.add_argument("--per-player", type=int, default=10, help="Recent matches per player (default: 10)")
        p.add_argument("--max-matches", type=int, default=1000, help="New matches per platform (default: 1000)")
        p.add_argument("--days", type=int, default=10, help="Only matches from the last N days (default: 10)")
        p.add_argument(
            "--all-patches",
            action="store_true",
            help="Also fetch games older than the current patch (default: current patch only, once known)",
        )

    sub.add_parser("gamedata", help="Download champions, traits, items and augments").set_defaults(func=cmd_gamedata)
    crawl_parser = sub.add_parser("crawl", help="Fetch recent ranked matches, from --min-tier up to Challenger")
    crawl_args(crawl_parser)
    crawl_parser.set_defaults(func=cmd_crawl)
    sub.add_parser("refs", help="Fetch the last games of your reference players").set_defaults(func=cmd_refs)
    stats_parser = sub.add_parser("stats", help="Recompute comps and the tier list of each elo band")
    stats_parser.add_argument("--force", action="store_true", help="Recompute even when no new games came in")
    stats_parser.set_defaults(func=cmd_stats)
    update_parser = sub.add_parser("update", help="gamedata + crawl + stats")
    crawl_args(update_parser)
    update_parser.set_defaults(func=cmd_update)
    sub.add_parser("tierlist", help="Print the tier list").set_defaults(func=cmd_tierlist)
    fields_parser = sub.add_parser("fields", help="List the fields of Riot's match payloads in the stored games")
    fields_parser.add_argument("--set", type=int, help="Only games of this set (default: all)")
    fields_parser.add_argument("--games", type=int, default=500, help="Latest games to read (default: 500)")
    fields_parser.set_defaults(func=cmd_fields)
    me_parser = sub.add_parser("me", help="Compare your own recent ranked games with the meta")
    me_parser.add_argument("--riot-id", help="Your Riot ID, Name#TAG (default: AUTOTFT_RIOT_ID)")
    me_parser.add_argument("--platform", help="Your platform (default: AUTOTFT_MY_PLATFORM or euw1)")
    me_parser.add_argument("--count", type=int, default=30, help="Recent games to fetch (default: 30)")
    me_parser.set_defaults(func=cmd_me)

    planner_parser = sub.add_parser("planner-code", help="Build or decode a Team Planner code")
    planner_parser.add_argument("champions", nargs="*", help="Champion names or api names")
    planner_parser.add_argument("--decode", help="A Team Planner code to decode")
    planner_parser.set_defaults(func=cmd_planner)

    serve_parser = sub.add_parser("serve", help="Run the web app")
    serve_parser.add_argument("--host", default=None,
                              help="Address to listen on (default: this computer only; the local network too with phone access on)")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument("--open", action="store_true", help="Open the page in the browser")
    serve_parser.add_argument(
        "--update-every",
        type=float,
        default=1.0,
        metavar="HOURS",
        help="Run `update` in the background every N hours, and at start if the data is older (0: never; default: 1)",
    )
    serve_parser.add_argument(
        "--watch-every",
        type=float,
        default=WATCH_EVERY_MINUTES,
        metavar="MINUTES",
        help="Look for your finished games every N minutes and analyse them at once (0: never; default: 3)",
    )
    serve_parser.set_defaults(func=cmd_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    args = build_parser().parse_args(argv)
    settings = Settings.from_env()
    if args.data_dir:
        settings.data_dir = args.data_dir
    if getattr(args, "platforms", None):
        settings.platforms = tuple(args.platforms)
    if getattr(args, "min_tier", None):
        settings.min_tier = args.min_tier.upper()
    try:
        return args.func(settings, args)
    except RiotApiError as exc:
        log.error("%s", exc)
        return 2
