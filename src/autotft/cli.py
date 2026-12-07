"""Command line: ``autotft update`` refreshes the data, ``autotft serve`` shows it."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autotft.config import RANKED_TFT_QUEUE_ID, Settings
from autotft.gamedata.cdragon import fetch_gamedata
from autotft.gamedata.models import GameData
from autotft.meta.infer import enrich_gamedata
from autotft.meta.stats import StatsOptions, build_stats, load_stats, save_stats, select_patches
from autotft.planner import decode_team, encode_team
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.crawler import CrawlOptions, crawl
from autotft.store.db import Store

log = logging.getLogger("autotft")


def _load_or_fetch_gamedata(settings: Settings, *, refresh: bool) -> GameData:
    path = settings.gamedata_path
    if refresh or not path.is_file():
        try:
            gamedata = fetch_gamedata(settings.cdragon_channel, settings.locale)
            gamedata.save(path)
            log.info(
                "Game data: Set %s (%s), %d champions, %d items, %d augments",
                gamedata.set_number,
                gamedata.set_name,
                len(gamedata.champions),
                len(gamedata.items),
                len(gamedata.augments),
            )
            return gamedata
        except Exception as exc:  # network or format problem: fall back to the last good copy
            if not path.is_file():
                raise
            log.warning("Could not refresh game data (%s); using the saved copy", exc)
    return GameData.load(path)


def cmd_gamedata(settings: Settings, args: argparse.Namespace) -> int:
    _load_or_fetch_gamedata(settings, refresh=True)
    return 0


async def _crawl(settings: Settings, args: argparse.Namespace, gamedata: GameData) -> None:
    options = CrawlOptions(
        platforms=tuple(args.platforms or settings.platforms),
        min_tier=(args.min_tier or settings.min_tier).upper(),
        players_per_platform=args.players,
        matches_per_player=args.per_player,
        max_new_matches_per_platform=args.max_matches,
        since=datetime.now(timezone.utc) - timedelta(days=args.days),
        set_number=gamedata.set_number,
    )
    if not settings.api_key:
        log.warning("RIOT_API_KEY is not set: requests only work if a proxy adds the key")
    async with RiotClient(settings.api_key) as client:
        with Store(settings.db_path) as store:
            reports = await crawl(client, store, options)
            for report in reports:
                log.info(
                    "%s: %d players, %d new matches, %d fetched, %d kept%s",
                    report.platform,
                    report.players,
                    report.new_match_ids,
                    report.fetched,
                    report.kept,
                    f", {len(report.errors)} errors" if report.errors else "",
                )
            log.info("Database: %s", store.summary())


def cmd_crawl(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=False)
    asyncio.run(_crawl(settings, args, gamedata))
    return 0


def cmd_stats(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=False)
    options = StatsOptions()
    with Store(settings.db_path) as store:
        patch_counts = store.patch_counts(gamedata.set_number, RANKED_TFT_QUEUE_ID)
        if not patch_counts:
            log.error("No ranked matches of Set %s in the database: run `autotft crawl` first", gamedata.set_number)
            return 1
        patches = select_patches(patch_counts, options.min_patch_matches)
        boards = list(store.iter_boards(gamedata.set_number, patches=patches))
    if any(not c.traits for c in gamedata.champions.values()):
        gamedata, filled = enrich_gamedata(gamedata, boards)
        gamedata.save(settings.gamedata_path)
        log.info(
            "Filled in from %d boards: traits of %d champions, breakpoints of %d traits",
            len(boards),
            filled["champions"],
            filled["traits"],
        )
    stats = build_stats(
        boards,
        gamedata,
        patches=patches,
        options=options,
        sources={"platforms": list(settings.platforms), "min_tier": settings.min_tier, "queue_id": RANKED_TFT_QUEUE_ID},
    )
    save_stats(stats, settings.stats_path)
    log.info(
        "Stats: %d comps from %d boards (%d matches, patch %s)",
        len(stats["comps"]),
        stats["boards"],
        stats["matches"],
        ", ".join(patches),
    )
    return 0


def cmd_update(settings: Settings, args: argparse.Namespace) -> int:
    gamedata = _load_or_fetch_gamedata(settings, refresh=True)
    asyncio.run(_crawl(settings, args, gamedata))
    return cmd_stats(settings, args)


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


def cmd_serve(settings: Settings, args: argparse.Namespace) -> int:
    import uvicorn

    from autotft.web.app import create_app

    url = f"http://{args.host}:{args.port}/"
    if args.open:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"AutoTFT running at {url} (Ctrl+C to stop)")
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autotft", description="Personal TFT coach built on the Riot API.")
    parser.add_argument("--data-dir", type=Path, help="Where the database and stats live (default: ./data)")
    sub = parser.add_subparsers(dest="command", required=True)

    def crawl_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--platforms", type=lambda s: [x.strip().lower() for x in s.split(",") if x.strip()],
                       help="Comma-separated platforms, e.g. euw1,kr,na1")
        p.add_argument("--min-tier", help="Lowest ranked tier to include (default: DIAMOND)")
        p.add_argument("--players", type=int, default=200, help="Players per platform (default: 200)")
        p.add_argument("--per-player", type=int, default=10, help="Recent matches per player (default: 10)")
        p.add_argument("--max-matches", type=int, default=1000, help="New matches per platform (default: 1000)")
        p.add_argument("--days", type=int, default=10, help="Only matches from the last N days (default: 10)")

    sub.add_parser("gamedata", help="Download champions, traits, items and augments").set_defaults(func=cmd_gamedata)
    crawl_parser = sub.add_parser("crawl", help="Fetch recent high-elo ranked matches")
    crawl_args(crawl_parser)
    crawl_parser.set_defaults(func=cmd_crawl)
    sub.add_parser("stats", help="Recompute comps and the tier list").set_defaults(func=cmd_stats)
    update_parser = sub.add_parser("update", help="gamedata + crawl + stats")
    crawl_args(update_parser)
    update_parser.set_defaults(func=cmd_update)
    sub.add_parser("tierlist", help="Print the tier list").set_defaults(func=cmd_tierlist)

    planner_parser = sub.add_parser("planner-code", help="Build or decode a Team Planner code")
    planner_parser.add_argument("champions", nargs="*", help="Champion names or api names")
    planner_parser.add_argument("--decode", help="A Team Planner code to decode")
    planner_parser.set_defaults(func=cmd_planner)

    serve_parser = sub.add_parser("serve", help="Run the web app")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.add_argument("--open", action="store_true", help="Open the page in the browser")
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
