"""Local web app: tier list, comp sheets, items and augments guides, in English.

Open it in a browser on the second screen. The page reads ``stats.json`` on every
request, so a fresh ``autotft update`` shows up on the next refresh.
"""

from __future__ import annotations

import re
import sqlite3

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from autotft import __version__, winstart
from autotft.config import MODE_LABELS, MODES, SOLO, Settings, parse_reference_players, save_api_key, save_dotenv
from autotft.config import TIER_ORDER as RANKED_TIERS
from autotft.gamedata.models import GameData
from autotft.gamesheet import game_sheet
from autotft.journal import STREAKS, augment_label, journal_stats, load_journal, save_entry
from autotft.meta.boards import parse_participant
from autotft.meta.builds import find_comp
from autotft.meta.comps import match_comp
from autotft.references import load_references
from autotft import backup, lan, quiz, trainer
from autotft.fundamentals import INTEREST, level_plans, levels_by_stage
from autotft.favorites import STYLES, comp_style, current_ids, load_favorites, toggle_favorite
from autotft.review import patch_review, trusted_comps
from autotft.me import (
    MY_GAMES_LOCK,
    RiotIdError,
    current_me,
    level_reference,
    load_cache,
    lobby_rank,
    rebuild_me,
    split_riot_id,
)
from autotft.meta.augment_tiers import LIST_MEANING as AUGMENT_LIST_MEANING
from autotft.meta.augment_tiers import MIN_GAMES as AUGMENT_MIN_GAMES
from autotft.meta.augment_tiers import TIER_MEANING as AUGMENT_TIER_MEANING
from autotft.meta.augment_tiers import augment_tier_list, load_augment_stats, measured_source
from autotft.meta.augments import METATFT_URL, augment_guide, comp_augments, guide_entries, language_name
from autotft.meta.elo import band_label
from autotft.meta.fallbacks import fallbacks
from autotft.meta.items import item_guide
from autotft.meta.livepatch import is_live, load_live_patch
from autotft.meta.openers import comps_for_picks, pickable
from autotft.meta.stats import TIER_MEANING, TIER_ORDER, load_stats
from autotft.riot.routing import PLATFORM_TO_REGION
from autotft.gamedata.unlocks import load_unlocks
from autotft.riot.usage import usage_report
from autotft.selfupdate import BUILD_COMMIT, RELEASES_PAGE, Installed
from autotft.sources import load_sources
from autotft.sources import problems as source_problems
from autotft.store import Store
from autotft.partner import TEAMS_MEASURED
from autotft.places import places_of
from autotft.updater import AutoUpdater, read_status
from autotft.web.format import FILTERS, fresh
from autotft.web.locks import mark, mark_unlocks
from autotft.web.pages import keep_mode, menu, with_mode

if TYPE_CHECKING:
    from autotft.cli import MyGamesRefresh

HERE = Path(__file__).parent


# "Hide 5-cost carries": a comp built on a 5-cost carry depends on hitting that unit, so
# the player can hide those comps. The choice is kept in a cookie.
HIDE_FIVE_COOKIE = "hide_5cost"
# The elo menu: ``?elo=master`` shows the stats of Master+ games, and a cookie remembers it.
ELO_COOKIE = "elo"
COOKIE_AGE = 10 * 365 * 24 * 3600
# The mode switch: ``?mode=doubleup`` shows the Double Up stats and games. Every link of a page
# keeps its mode (see ``autotft.web.pages``), so each tab has its own; a cookie remembers the last
# one for an address without a mode. Each mode reads its own files only (see ``Settings.for_mode``).
MODE_COOKIE = "mode"


def mode_choice(request: Request) -> str:
    """The mode of the page asked for (``?mode=`` first, then the cookie): ranked by default."""
    for choice in (request.query_params.get("mode"), request.cookies.get(MODE_COOKIE)):
        if (choice or "").strip().lower() in MODES:
            return choice.strip().lower()
    return SOLO


def elo_choice(request: Request) -> str | None:
    """The tier picked in the elo menu (``?elo=`` first, then the cookie), or ``None``."""
    for choice in (request.query_params.get("elo"), request.cookies.get(ELO_COOKIE)):
        tier = (choice or "").strip().upper()
        if tier in RANKED_TIERS:
            return tier
    return None


def five_cost_carry(comp: dict) -> bool:
    """True when the comp's main carry is a 5-cost unit (or above)."""
    return ((comp.get("carry") or {}).get("cost") or 0) >= 5


def visible_comps(stats: dict | None, hide_five: bool) -> list[dict]:
    comps = (stats or {}).get("comps", [])
    return [c for c in comps if not (hide_five and five_cost_carry(c))]


def icon_index(stats: dict | None, gamedata: GameData | None) -> tuple[dict[str, str], dict[str, dict]]:
    """Icons by display name, for pages that only kept names (My games): items, then champions."""
    items: dict[str, str] = {}
    champions: dict[str, dict] = {}
    if gamedata is not None:
        for item in gamedata.items.values():
            if item.icon:
                items.setdefault(item.name, item.icon)
        for champion in gamedata.champions.values():
            champions.setdefault(champion.name, {"name": champion.name, "cost": champion.cost, "icon": champion.icon})
    for comp in (stats or {}).get("comps", []):
        for unit in comp.get("units", []):
            champions.setdefault(unit["name"], {k: unit.get(k) for k in ("name", "cost", "icon")})
        for holder in [comp.get("carry") or {}, *comp.get("key_units", []), *comp.get("item_holders", [])]:
            for item in holder.get("items", []):
                if item.get("icon"):
                    items.setdefault(item["name"], item["icon"])
    return items, champions


KeyChecker = Callable[[str, str], Awaitable[str]]


async def check_riot_key(api_key: str, platform: str) -> str:
    """``ok``, ``rejected`` or ``unknown``: one call to the TFT status endpoint."""
    url = f"https://{platform}.api.riotgames.com/tft/status/v1/platform-data"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(url, headers={"X-Riot-Token": api_key})
    except httpx.HTTPError:
        return "unknown"
    if response.status_code == 200:
        return "ok"
    return "rejected" if response.status_code in (401, 403) else "unknown"


def _same_origin(request: Request) -> bool:
    """Whether a form was posted by AutoTFT's own pages, as far as the browser says."""
    if request.headers.get("sec-fetch-site") == "cross-site":  # the browser says so itself
        return False
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    return urlparse(origin).netloc == request.headers.get("host")


OPENERS_SHOWN = 15  # comps listed with their level-4 board on the Early game page
HERO_COMP_SHARE = 0.2  # a hero augment shows on a comp sheet when this share of its games end on the comp


def heroes_of(stats: dict | None, comp_id: str) -> list[dict]:
    """The hero augments (with enough games) whose carry boards often end on this comp; ``here`` is that share."""
    found = []
    for hero in (stats or {}).get("heroes", []):
        share = next((c.get("share", 0) for c in hero.get("comps", []) if c.get("id") == comp_id), 0)
        if hero.get("enough") and share >= HERO_COMP_SHARE:
            found.append({**hero, "here": share})
    return found


def named_heroes(heroes: list[dict], guide: dict | None) -> list[dict]:
    """The hero augments with the names and texts seen in the game client, when the game data has them."""
    listed = {h["id"]: h for h in (guide or {}).get("heroes", [])}
    keys = ("local_name", "local_description", "search")
    return [{**h, **{k: listed[h["id"]][k] for k in keys}} if h["id"] in listed else h for h in heroes]


def create_app(
    settings: Settings | None = None,
    *,
    updater: AutoUpdater | None = None,
    key_checker: KeyChecker = check_riot_key,
    my_games_refresh: MyGamesRefresh | None = None,
    installed: Installed | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if my_games_refresh is None:
        from autotft.cli import MyGamesRefresh

        my_games_refresh = MyGamesRefresh(settings)
    load_unlocks(settings.unlocks_path)  # the quests read from Data Dragon at the last update
    app = FastAPI(title="AutoTFT", version=__version__, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(FILTERS)
    templates.env.tests["fresh"] = fresh
    templates.env.globals["tier_meaning"] = TIER_MEANING
    templates.env.globals["augment_tier_meaning"] = AUGMENT_TIER_MEANING
    templates.env.globals["list_meaning"] = AUGMENT_LIST_MEANING
    templates.env.globals["version"] = __version__
    templates.env.globals["start_with_windows"] = lambda: winstart.is_enabled() if winstart.available() else None
    templates.env.globals["coach_tiers"] = [(t, band_label(t)) for t in RANKED_TIERS[:7]]  # Challenger to Platinum
    # Every page shows the background update's state (running, failed, next run).
    def current_status() -> dict:
        return updater.status() if updater is not None else read_status(settings.status_path)

    templates.env.globals["update_status"] = lambda: {
        **current_status(),
        "auto": updater is not None,
    }
    templates.env.globals["configured"] = lambda: bool(settings.api_key)
    build = (BUILD_COMMIT or "source")[:7]
    templates.env.globals["build"] = build

    def gamedata_or_none() -> GameData | None:
        return GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None

    names_cache: dict = {"mtime": None, "names": {}, "items": {}, "patterns": {}}

    def local_names(kind: str = "names") -> dict[str, str]:
        """English name -> the game client's name, read again when the game data file changes.
        ``kind="items"`` for a text about items: a name shared with a trait is the item's there."""
        try:
            mtime = settings.gamedata_path.stat().st_mtime_ns
        except OSError:
            return {}
        if names_cache["mtime"] != mtime:
            try:
                gamedata = GameData.load(settings.gamedata_path)
                found = {"names": gamedata.local_names(), "items": gamedata.local_names(items_first=True)}
            except (OSError, ValueError, KeyError, TypeError):
                found = {"names": {}, "items": {}}
            names_cache.update(found, mtime=mtime, patterns={})
        return names_cache[kind]

    def game_name(name: object) -> object:
        """A champion, trait or item name as the game client shows it (French by default)."""
        return local_names().get(name, name) if isinstance(name, str) else name

    def item_name(name: object) -> object:
        """An item's name as the game client shows it."""
        return local_names("items").get(name, name) if isinstance(name, str) else name

    def game_text(text: object, kind: str = "names") -> object:
        """Every champion, trait and item name in a text (a comp name such as "Pentakill Karthus",
        a search string) as the game client shows it."""
        names = local_names(kind)
        if not isinstance(text, str) or not names:
            return text
        if kind not in names_cache["patterns"]:
            words = sorted(names, key=len, reverse=True)
            names_cache["patterns"][kind] = re.compile(rf"(?<![\w'])({'|'.join(map(re.escape, words))})(?![\w'])")
        return names_cache["patterns"][kind].sub(lambda m: names[m.group(1)], text)

    def both_names(text: str) -> str:
        """A search string with the English names and the client's, so either finds the row."""
        return " ".join(dict.fromkeys([text, game_text(text), game_text(text, "items")]))

    templates.env.filters.update(game_name=game_name, item_name=item_name, game_text=game_text, both_names=both_names)

    # The Augments page lists every augment of the game data, even when Riot's games list none.
    templates.env.globals["has_gamedata"] = lambda: settings.gamedata_path.is_file()
    templates.env.globals["reference_players"] = lambda: settings.reference_players

    def phone_link(port: int | None) -> str | None:
        """The link a phone on the same Wi-Fi opens once, with the access code."""
        address = lan.lan_address()
        if not (settings.lan_access and settings.lan_token and address):
            return None
        return f"http://{address}:{port or 8765}/?key={settings.lan_token}"

    templates.env.globals["phone_link"] = phone_link
    templates.env.globals["source_problems"] = lambda: source_problems(settings.sources_path)

    def augment_source(stats: dict | None, gamedata: GameData | None) -> dict | None:
        """The augment tiers or win rates of the tier list: the saved ones (for the set being played),
        or AutoTFT's own if Riot's games list augments."""
        saved = load_augment_stats(settings.augment_stats_path)
        if saved and gamedata and saved.get("set") and saved["set"] != gamedata.set_mutator:
            saved = None  # read for another set: its augments are not this set's
        return saved or measured_source(stats)

    def mode_settings(request: Request) -> Settings:
        return settings.for_mode(mode_choice(request))

    def stats_or_none(request: Request) -> dict | None:
        """The stats of the mode and elo band picked; the mode's default band without a pick or its file."""
        chosen = mode_settings(request)
        tier = elo_choice(request)
        path = chosen.band_stats_path(tier) if tier else None
        if path is None or not path.is_file():
            path = chosen.stats_path
        return mark_unlocks(load_stats(path))

    def my_report(request: Request, stats: dict | None, gamedata: GameData | None) -> dict | None:
        """The My games report of the mode picked: its own games against its own stats."""
        chosen = mode_settings(request)
        report = current_me(chosen.me_path, settings.my_matches_path, stats, gamedata, chosen.mode)
        if report is None and stats is not None:
            # The mode's stats arrived after the last game check, or a backup was restored: build the
            # report from the games kept.
            with MY_GAMES_LOCK:
                cache = load_cache(settings.my_matches_path)
                if cache.get("matches"):
                    report = rebuild_me(cache, stats, gamedata, chosen.me_path, settings.my_matches_path, chosen.mode)
        return report

    def live_patch() -> dict | None:
        """The patch being played, with its exact start, when MetaTFT's file can be read."""
        saved = load_live_patch(settings.patch_path)
        if not is_live(saved):
            return None
        started = datetime.fromtimestamp(saved["start_ms"] / 1000, timezone.utc)
        return {**saved, "started_at": started.isoformat(timespec="seconds")}

    def patch_by_hand(stats: dict | None) -> dict | None:
        """The patch the hotfix button started last, if it is still the newest one, and what undoing
        it goes back to."""
        if not stats or not settings.db_path.is_file():
            return None
        try:
            with Store(settings.db_path) as store:
                patches = store.patches(stats.get("set_number") or 0)
        except sqlite3.Error:
            return None
        if len(patches) < 2 or not patches[-1].by_hand:
            return None
        started = patches[-1].started_at
        return {
            "label": patches[-1].label,
            "started_at": started.isoformat(timespec="seconds") if started else None,
            "previous": patches[-2].label,
        }

    templates.env.globals["live_patch"] = live_patch
    templates.env.globals["patch_by_hand"] = patch_by_hand
    templates.env.globals["mode_of"] = mode_choice
    templates.env.globals["modes"] = MODE_LABELS
    templates.env.globals["menu"] = menu

    def page(request: Request, name: str, context: dict, status_code: int = 200) -> HTMLResponse:
        """A page of AutoTFT, with the mode of its tab in every link."""
        html = templates.get_template(name).render({"request": request, **context})
        return HTMLResponse(keep_mode(html, mode_choice(request)), status_code=status_code)

    @app.exception_handler(StarletteHTTPException)
    async def explain(request: Request, exc: StarletteHTTPException):
        """A page that does not exist: a plain page with a way back in a browser, JSON for the scripts."""
        if request.url.path.startswith("/api/") or "text/html" not in request.headers.get("accept", ""):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        context = {"stats": stats_or_none(request), "problem": exc.detail, "page": "problem"}
        return page(request, "problem.html", context, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def crashed(request: Request, exc: Exception):
        """A page that fails says so, on a page that needs no data, with the way back to the version before."""
        if request.url.path.startswith("/api/") or "text/html" not in request.headers.get("accept", ""):
            return JSONResponse({"detail": "AutoTFT failed on this request: see its window"}, status_code=500)
        here = lan.is_local(request.client.host if request.client else None)
        html = templates.get_template("crash.html").render(
            request=request, error=f"{type(exc).__name__}: {exc}", previous=installed.previous if installed and here else None
        )
        return HTMLResponse(html, status_code=500)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Who gets in: this computer; another device with the secret link, never to Settings; and no web
        site, whether it borrows AutoTFT's address or posts a form to it (see autotft.lan)."""
        client = request.client.host if request.client else None
        if not lan.host_ok(request.headers.get("host"), client):
            return PlainTextResponse("AutoTFT does not answer to this address: open http://127.0.0.1 with its port.", status_code=403)
        if request.method not in ("GET", "HEAD") and not _same_origin(request):
            return PlainTextResponse("This was sent by another site.", status_code=403)
        if lan.is_local(client):
            return await call_next(request)
        if not (settings.lan_access and settings.lan_token):
            return PlainTextResponse("AutoTFT opens on this computer only.", status_code=403)
        if request.url.path.startswith(lan.LOCAL_ONLY):
            return PlainTextResponse("Settings open on the computer that runs AutoTFT only.", status_code=403)
        given = request.query_params.get("key")
        if lan.token_ok(given, settings.lan_token):
            response = RedirectResponse(request.url.path, status_code=303)
            response.set_cookie(lan.COOKIE, settings.lan_token, max_age=COOKIE_AGE, httponly=True, samesite="strict")
            return response
        if not lan.token_ok(request.cookies.get(lan.COOKIE), settings.lan_token):
            return PlainTextResponse(
                "Open the phone link shown on AutoTFT's Settings page, on the computer that runs it.", status_code=401
            )
        return await call_next(request)

    @app.middleware("http")
    async def remember_elo(request: Request, call_next):
        response = await call_next(request)
        mode = (request.query_params.get("mode") or "").strip().lower()
        if mode in MODES:
            response.set_cookie(MODE_COOKIE, mode, max_age=COOKIE_AGE, samesite="lax")
            if response.headers.get("location", "").startswith("/"):  # sent to another page: the same mode there
                response.headers["location"] = with_mode(response.headers["location"], mode)
        choice = (request.query_params.get("elo") or "").strip().upper()
        if choice in RANKED_TIERS:
            response.set_cookie(ELO_COOKIE, choice.lower(), max_age=COOKIE_AGE, samesite="lax")
        return response

    def hide_five_choice(request: Request, choice: str | None) -> bool:
        """``?hide_5cost=1`` or ``0`` sets the filter; otherwise the cookie remembers it."""
        if choice in ("0", "1"):
            return choice == "1"
        return request.cookies.get(HIDE_FIVE_COOKIE) == "1"

    def filter_context(stats: dict | None, hide_five: bool, path: str) -> dict:
        five = [c for c in (stats or {}).get("comps", []) if five_cost_carry(c)]
        return {"hide_five": hide_five, "five_count": len(five), "filter_path": path}

    def remember(response, hide_five: bool):
        response.set_cookie(HIDE_FIVE_COOKIE, "1" if hide_five else "0", max_age=COOKIE_AGE, samesite="lax")
        return response

    @app.get("/", response_class=HTMLResponse)
    def tier_list(request: Request, hide_5cost: str | None = None, style: str = "") -> HTMLResponse:
        stats = stats_or_none(request)
        hide_five = hide_five_choice(request, hide_5cost)
        comps = visible_comps(stats, hide_five)
        style = style if style in STYLES else ""
        style_counts = {s: sum(1 for c in comps if comp_style(c) == s) for s in STYLES}
        favorites = current_ids(load_favorites(settings.favorites_path), (stats or {}).get("comps", []))
        tiers: dict[str, list[dict]] = {t: [] for t in TIER_ORDER}
        for comp in comps:
            if style and comp_style(comp) != style:
                continue
            tiers.setdefault(comp["tier"], []).append(comp)
        shown = {c["id"]: c for group in tiers.values() for c in group}
        starred = [shown[c] for c in favorites if c in shown]
        by_id = {c["id"]: c for c in comps}
        wanted = (stats or {}).get("learn_first", [])
        if hide_five:
            # Refill the list with the next best comps, in the stats' ranking order.
            learn_first = comps[: len(wanted)]
        else:
            learn_first = [by_id[i] for i in wanted if i in by_id]
        if style:
            learn_first = [c for c in learn_first if comp_style(c) == style]
        response = page(
            request,
            "tierlist.html",
            {
                "stats": stats,
                "tiers": tiers,
                "tier_meaning": TIER_MEANING,
                "learn_first": learn_first,
                "favorites": favorites,
                "starred": starred,
                "styles": STYLES,
                "style": style,
                "style_counts": style_counts,
                "page": "comps",
                **filter_context(stats, hide_five, "/"),
            },
        )
        return remember(response, hide_five)

    def comp_elsewhere(request: Request, comp_id: str) -> list[dict]:
        """Where a comp missing from the page's tier list has a sheet: another rank, or the other mode."""
        found = []
        here = mode_choice(request)
        for mode in sorted(MODES, key=lambda m: m != here):
            stats = load_stats(settings.for_mode(mode).stats_path) or {}
            comp = find_comp(stats.get("comps", []), comp_id)
            band = (stats.get("elo") or {}).get("tier")
            if comp and (mode != here or band):
                elo = f"&elo={band.lower()}" if band else ""
                found.append({
                    "comp": comp,
                    "url": f"/comp/{comp['id']}?mode={mode}{elo}",
                    "where": MODE_LABELS[mode] + (f", {band_label(band)} games" if band else ""),
                })
        return found

    @app.get("/comp/{comp_id}", response_class=HTMLResponse)
    def comp_sheet(request: Request, comp_id: str) -> HTMLResponse:
        stats = stats_or_none(request)
        comps = (stats or {}).get("comps", [])
        comp = find_comp(comps, comp_id)
        if comp is not None and comp["id"] != comp_id:  # an old id: the comp that took it over
            return RedirectResponse(f"/comp/{comp['id']}", status_code=303)
        if comp is None:
            if request.query_params.get("elo"):  # not played in the elo just picked: show that elo's comps
                return RedirectResponse("/", status_code=303)
            context = {"stats": stats, "elsewhere": comp_elsewhere(request, comp_id), "page": "comps"}
            return page(request, "problem.html", context, status_code=404)
        gamedata = gamedata_or_none()
        guide = augment_guide(gamedata) if gamedata and gamedata.augments else None
        fits, fits_rated = None, False
        if guide:
            fits = comp_augments(guide, comp)
            source = augment_source(stats, gamedata)
            if source:  # each augment's tier, from the Augments page's tier list
                table = augment_tier_list(source, guide_entries(guide))
                tiers = {a["id"]: a["tier"] for group in table["tiers"].values() for a in group}
                for group in fits["traits"]:
                    group["augments"] = [{**a, "tier": tiers.get(a["id"])} for a in group["augments"]]
                fits_rated = any(a["tier"] for group in fits["traits"] for a in group["augments"])
        return page(
            request,
            "comp.html",
            {
                "stats": stats,
                "comp": comp,
                "heroes": named_heroes(heroes_of(stats, comp_id), guide),
                "fits": fits,
                "fits_rated": fits_rated,
                "client_names": {a.api_name: {"name": a.local_name} for a in gamedata.augments.values() if a.local_name} if gamedata else {},
                "starred": comp_id in current_ids(load_favorites(settings.favorites_path), comps),
                "fallbacks": fallbacks(comp, comps),
                "language": language_name(settings.game_locale),
                "metatft_url": METATFT_URL,
                "page": "comps",
            },
        )

    @app.get("/augments", response_class=HTMLResponse)
    def augments(request: Request, stage: str | None = None, q: str = "") -> HTMLResponse:
        stats = stats_or_none(request)
        gamedata = gamedata_or_none()
        guide = augment_guide(gamedata) if gamedata and gamedata.augments else None
        source = augment_source(stats, gamedata)
        table = augment_tier_list(source, guide_entries(guide), stage) if source or guide else None
        heroes = named_heroes((stats or {}).get("heroes", []), guide)
        return page(
            request,
            "augments.html",
            {
                "stats": stats,
                "heroes": heroes,
                "table": table,
                "source": source,
                "query": q,
                "min_games": AUGMENT_MIN_GAMES,
                "language": language_name(settings.game_locale),
                "metatft_url": METATFT_URL,
                "page": "augments",
            },
        )

    @app.get("/items", response_class=HTMLResponse)
    def items(request: Request, hide_5cost: str | None = None) -> HTMLResponse:
        stats = stats_or_none(request)
        hide_five = hide_five_choice(request, hide_5cost)
        gamedata = gamedata_or_none()
        shown = {**stats, "comps": visible_comps(stats, hide_five)} if stats else None
        guide = item_guide(shown, gamedata) if shown else {"items": [], "components": []}
        response = page(
            request,
            "items.html",
            {"stats": stats, "guide": guide, "page": "items", **filter_context(stats, hide_five, "/items")},
        )
        return remember(response, hide_five)

    @app.get("/early", response_class=HTMLResponse)
    def early_game(request: Request, hide_5cost: str | None = None) -> HTMLResponse:
        stats = stats_or_none(request)
        hide_five = hide_five_choice(request, hide_5cost)
        guide = (stats or {}).get("early") or {}
        if hide_five and guide.get("boards"):
            shown = {c["id"] for c in visible_comps(stats, hide_five)}
            boards = [{**b, "leads_to": [c for c in b.get("leads_to") or [] if c["id"] in shown]} for b in guide["boards"]]
            guide = {**guide, "boards": boards}
        openers = [
            c
            for c in visible_comps(stats, hide_five)
            if c.get("tier") in ("S", "A", "B") and (c.get("early_boards") or {}).get("levels")
        ][:OPENERS_SHOWN]
        response = page(
            request,
            "early.html",
            {
                "stats": stats,
                "guide": guide,
                "openers": openers,
                "page": "early",
                **filter_context(stats, hide_five, "/early"),
            },
        )
        return remember(response, hide_five)

    @app.get("/picks", response_class=HTMLResponse)
    def early_picks(request: Request, u: list[str] | None = Query(default=None), hide_5cost: str | None = None) -> HTMLResponse:
        stats = stats_or_none(request)
        hide_five = hide_five_choice(request, hide_5cost)
        comps = visible_comps(stats, hide_five)
        gamedata = gamedata_or_none()
        choices = pickable((stats or {}).get("comps", []), gamedata)
        for group in choices.values():
            mark((stats or {}).get("set_number") or (gamedata.set_number if gamedata else None), group)
        known = {c["id"] for group in choices.values() for c in group}
        picks = [p for p in (u or []) if p in known]
        response = page(
            request,
            "picks.html",
            {
                "stats": stats,
                "choices": choices,
                "picks": picks,
                "rows": comps_for_picks(comps, picks) if picks else [],
                "page": "picks",
                **filter_context(stats, hide_five, "/picks"),
            },
        )
        return remember(response, hide_five)

    @app.get("/me", response_class=HTMLResponse)
    def my_games(request: Request, problem: str = "") -> HTMLResponse:
        stats = stats_or_none(request)
        gamedata = gamedata_or_none()
        item_icons, champion_icons = icon_index(stats, gamedata)
        me = my_report(request, stats, gamedata)
        journal = load_journal(settings.journal_path)
        return page(
            request,
            "me.html",
            {
                "stats": stats,
                "me": me,
                "places": places_of(mode_choice(request)),
                "teams_measured": TEAMS_MEASURED,
                "journal": journal_stats(journal, (me or {}).get("games") or [], gamedata),
                "noted": set(journal),
                "riot_id": settings.riot_id,
                "refresh": my_games_refresh.status(),
                "refresh_problem": problem[:200],
                "item_icons": item_icons,
                "champion_icons": champion_icons,
                "page": "me",
            },
        )

    @app.post("/me/refresh")
    async def refresh_me(request: Request):
        """The "Refresh my games" button: read your finished games now, in the background."""
        problem = my_games_refresh.start()
        if "application/json" in request.headers.get("accept", ""):
            status = my_games_refresh.status()
            return JSONResponse({**status, "error": problem or status["error"]}, status_code=409 if problem else 200)
        return RedirectResponse("/me" + (f"?{urlencode({'problem': problem})}" if problem else ""), status_code=303)

    @app.get("/api/me/refresh")
    def refresh_me_status() -> JSONResponse:
        return JSONResponse(my_games_refresh.status())

    @app.get("/me/games/{match_id}", response_class=HTMLResponse)
    def my_game(request: Request, match_id: str) -> HTMLResponse:
        stats = stats_or_none(request)
        cache = load_cache(settings.my_matches_path)
        match = (cache.get("matches") or {}).get(match_id)
        if stats is None or match is None:
            raise HTTPException(status_code=404, detail="Game not found in My games")
        gamedata = gamedata_or_none()
        sheet = game_sheet(match, cache.get("puuid") or "", stats, gamedata, level_baseline=level_reference(stats))
        if sheet is None:
            raise HTTPException(status_code=404, detail="You are not in this game")
        item_icons, champion_icons = icon_index(stats, gamedata)
        augment_names = sorted(
            {a.local_name or a.name for a in gamedata.augments.values()} if gamedata else set()
        )
        note = load_journal(settings.journal_path).get(match_id) or {}
        return page(
            request,
            "game.html",
            {
                "stats": stats,
                "g": sheet,
                "teams_measured": TEAMS_MEASURED,
                "lobby": lobby_rank((cache.get("lobby_ranks") or {}).get(match_id)),
                "match_id": match_id,
                "note": note,
                "led": opening_led_to(request, note, sheet.get("comp")),
                "starters": pickable(stats.get("comps", []), gamedata),
                "components": basic_components(gamedata),
                "augment_names": augment_names,
                "augment_label": lambda v: augment_label(v, gamedata),
                "streaks": STREAKS,
                "saved": request.query_params.get("saved"),
                "me": my_report(request, stats, gamedata),
                "item_icons": item_icons,
                "champion_icons": champion_icons,
                "page": "me",
            },
        )

    @app.get("/sheet", response_class=HTMLResponse)
    def revision_sheet(request: Request) -> HTMLResponse:
        stats = stats_or_none(request)
        gamedata = gamedata_or_none()
        item_icons, champion_icons = icon_index(stats, gamedata)
        me = my_report(request, stats, gamedata)
        return page(
            request,
            "sheet.html",
            {
                "stats": stats,
                "comps": trusted_comps(stats or {}, me),
                "review": patch_review(stats or {}, me),
                "item_icons": item_icons,
                "champion_icons": champion_icons,
                "page": "sheet",
            },
        )

    @app.post("/favorites/{comp_id}")
    async def star_comp(request: Request, comp_id: str):
        """Star or unstar a comp, then go back to the page the star was on."""
        toggle_favorite(settings.favorites_path, comp_id, (stats_or_none(request) or {}).get("comps", []))
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        back = form.get("next") or "/"
        if not back.startswith("/") or back.startswith("//"):
            back = "/"  # only a page of AutoTFT
        return RedirectResponse(back, status_code=303)

    @app.get("/data", response_class=HTMLResponse)
    def data_page(request: Request) -> HTMLResponse:
        """How the key is used and what the database holds: requests and rate limits per day,
        games per day, per rank and per region."""
        stats = stats_or_none(request)
        daily, summary = [], None
        if settings.db_path.is_file():
            with Store(settings.db_path) as store:
                daily = store.daily_matches(14)
                summary = store.summary()
        return page(
            request,
            "data.html",
            {
                "stats": stats,
                "usage": usage_report(settings.api_usage_path),
                "sources": load_sources(settings.sources_path),
                "daily": daily,
                "summary": summary,
                "page": "data",
            },
        )

    def quiz_questions(request: Request) -> tuple[dict | None, list[dict]]:
        stats = stats_or_none(request)
        return stats, quiz.questions(stats, name=game_text, item=item_name)

    @app.get("/quiz", response_class=HTMLResponse)
    def quiz_page(request: Request, q: str = "", given: str = "") -> HTMLResponse:
        """One question at a time; after an answer, the right one and why."""
        stats, all_questions = quiz_questions(request)
        progress = quiz.load_progress(settings.quiz_path)
        answered = next((x for x in all_questions if x["id"] == q), None) if q else None
        todo = quiz.due(all_questions, progress)
        current = None if answered else (todo[0] if todo else None)
        return page(
            request,
            "quiz.html",
            {
                "stats": stats,
                "question": current,
                "answered": answered,
                "given": given,
                "right": answered is not None and given == answered["answer"],
                "summary": quiz.summary(all_questions, progress),
                "page": "quiz",
            },
        )

    @app.post("/quiz")
    async def quiz_answer(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        _, all_questions = quiz_questions(request)
        question = next((x for x in all_questions if x["id"] == form.get("q")), None)
        if question is None:
            return RedirectResponse("/quiz", status_code=303)
        given = form.get("given", "")
        quiz.record_answer(settings.quiz_path, question, given)
        return RedirectResponse(f"/quiz?{urlencode({'q': question['id'], 'given': given})}", status_code=303)

    def opening_trainer(request: Request) -> tuple[dict | None, trainer.Trainer | None]:
        stats, gamedata = stats_or_none(request), gamedata_or_none()
        if not stats or not stats.get("comps") or gamedata is None:
            return stats, None
        return stats, trainer.Trainer(stats["comps"], gamedata, load_augment_stats(settings.augment_stats_path))

    def basic_components(gamedata: GameData | None) -> list[dict]:
        items = gamedata.items.values() if gamedata else ()
        found = [{"id": i.api_name, "name": i.name, "kind": i.kind, "icon": i.icon} for i in items if i.kind == "component"]
        return sorted(found, key=lambda i: str(item_name(i["name"])))

    def opening_led_to(request: Request, note: dict, played: dict | None) -> dict | None:
        """After a finished game: the comps its opening led to, and where the one played stands."""
        opening = trainer.opening_of({**(note.get("opening") or {}), "augments": (note.get("augments") or [])[:1]})
        _, coach = opening_trainer(request) if opening.champions else (None, None)
        if coach is None:
            return None
        ranking = coach.ranking(opening)
        place = next((i for i, fit in enumerate(ranking) if played and fit.comp["id"] == played["id"]), None)
        return {
            "fits": [coach.explain(fit) for fit in ranking[:3]],
            "played": coach.explain(ranking[place]) if place is not None else None,
            "place": place + 1 if place is not None else None,
            "comps": len(ranking),
        }

    @app.get("/openings", response_class=HTMLResponse)
    def openings_page(request: Request, done: str = "") -> HTMLResponse:
        """A made-up opening and four comps to choose from; after the answer, the three best fits."""
        stats, coach = opening_trainer(request)
        path = mode_settings(request).openings_path
        context: dict = {"stats": stats, "answers": trainer.load_answers(path), "page": "openings"}
        last = context["answers"]["last"] if done else None
        if coach and last and coach.usable(trainer.opening_of(last["opening"]), last["choices"]):
            opening = trainer.opening_of(last["opening"])
            ranking = coach.ranking(opening)
            place = next(i for i, fit in enumerate(ranking) if fit.comp["id"] == last["given"])
            context.update(
                last=last,
                opening=coach.describe(opening),
                fits=[coach.explain(fit) for fit in ranking[:3]],
                picked=coach.explain(ranking[place]),
                picked_rank=place + 1,
            )
        elif coach and (question := trainer.current_question(path, coach)):
            by_id = {c["id"]: c for c in stats["comps"]}
            context.update(
                question=question,
                opening=coach.describe(trainer.opening_of(question["opening"])),
                choices=[by_id[c] for c in question["choices"]],
            )
        return page(request, "openings.html", context)

    @app.post("/openings")
    async def openings_answer(request: Request):
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        _, coach = opening_trainer(request)
        if coach:
            trainer.answer(mode_settings(request).openings_path, coach, form.get("given", ""))
        return RedirectResponse("/openings?done=1", status_code=303)

    @app.get("/basics", response_class=HTMLResponse)
    def basics(request: Request) -> HTMLResponse:
        """Economy and levels: interest, the level the field reaches by stage, the level plans."""
        stats = stats_or_none(request)
        return page(
            request,
            "basics.html",
            {
                "stats": stats,
                "interest": INTEREST,
                "stages": levels_by_stage((stats or {}).get("round_baseline")),
                "plans": level_plans((stats or {}).get("comps", [])),
                "page": "basics",
            },
        )

    @app.get("/compare", response_class=HTMLResponse)
    def compare(request: Request, a: str = "", b: str = "") -> HTMLResponse:
        """Two comps side by side: place, risk, levels, board, builds and the units they share."""
        stats = stats_or_none(request)
        comps = (stats or {}).get("comps", [])
        left, right = find_comp(comps, a), find_comp(comps, b)
        shared: list[dict] = []
        if left and right:
            right_units = {u["id"] for u in right.get("units", []) if u["id"] in right.get("final_board", [])}
            shared = [u for u in left.get("units", []) if u["id"] in left.get("final_board", []) and u["id"] in right_units]
        return page(
            request,
            "compare.html",
            {"stats": stats, "comps": comps, "left": left, "right": right, "shared": shared, "page": "compare"},
        )

    @app.get("/focus", response_class=HTMLResponse)
    def focus(request: Request, comp: str = "") -> HTMLResponse:
        """One comp on one screen (a second screen or a phone): its boards from level 4 to the last,
        its items, its planner code and two comps to move to. A static reference, the same in every
        game; each mode remembers the comp picked in a cookie."""
        stats = stats_or_none(request)
        comps = (stats or {}).get("comps", [])
        mode = mode_choice(request)
        cookie = "focus_comp" if mode == SOLO else f"focus_comp_{mode}"
        chosen = find_comp(comps, comp or request.cookies.get(cookie, ""))
        context = {
            "stats": stats,
            "comps": comps,
            "comp": chosen,
            "fallbacks": fallbacks(chosen, comps) if chosen else [],
            "favorites": current_ids(load_favorites(settings.favorites_path), comps),
            "page": "focus",
        }
        response = page(request, "focus.html", context)
        if chosen and comp:
            response.set_cookie(cookie, chosen["id"], max_age=COOKIE_AGE, samesite="lax")
        return response

    @app.get("/refs", response_class=HTMLResponse)
    def references_page(request: Request) -> HTMLResponse:
        stats = stats_or_none(request)
        gamedata = gamedata_or_none()
        item_icons, champion_icons = icon_index(stats, gamedata)
        refs = load_references(settings.references_path)
        comps = (stats or {}).get("comps") or []
        players = []
        for riot_id in settings.reference_players:
            entry = (refs.get("players") or {}).get(riot_id) or {"riot_id": riot_id, "games": []}
            games = []
            for game in entry.get("games") or []:
                board = parse_participant(game["raw"], match_id=game["match_id"], patch="")
                comp = match_comp(board, comps, gamedata)
                champ_name = gamedata.champion_name if gamedata else (lambda x: x)
                item_name = gamedata.item_name if gamedata else (lambda x: x)
                games.append({**game, "comp": comp, "units": [
                    {"name": champ_name(u.character_id), "stars": u.stars, "items": [item_name(i) for i in u.items]}
                    for u in board.units
                    if not gamedata or gamedata.is_playable(u.character_id)
                ]})
            placements = [g["placement"] for g in games]
            players.append({
                **entry, "games": games,
                "avg": round(sum(placements) / len(placements), 2) if placements else None,
            })
        return page(
            request,
            "refs.html",
            {
                "stats": stats,
                "players": players,
                "fetched_at": refs.get("fetched_at"),
                "item_icons": item_icons,
                "champion_icons": champion_icons,
                "page": "refs",
            },
        )

    @app.post("/me/games/{match_id}/journal")
    async def save_journal(request: Request, match_id: str):
        cache = load_cache(settings.my_matches_path)
        if match_id not in (cache.get("matches") or {}):
            raise HTTPException(status_code=404, detail="Game not found in My games")
        fields = parse_qs((await request.body()).decode("utf-8"))
        opening = {"champions": fields.pop("champion", []), "components": fields.pop("component", [])}
        save_entry(settings.journal_path, match_id, {k: v[0] for k, v in fields.items()}, gamedata_or_none(), opening)
        return RedirectResponse(f"/me/games/{match_id}?saved=1#journal", status_code=303)

    def settings_view(
        request: Request, *, saved: str | None = None, key_check: str | None = None, restored: str | None = None,
        games: bool = False, errors: Sequence[str] = (), backup_error: str | None = None,
        version_error: str | None = None, status_code: int = 200,
    ) -> HTMLResponse:
        saves = backup.backups(settings)
        return page(
            request,
            "settings.html",
            {
                "stats": stats_or_none(request),
                "settings": settings,
                "platforms": sorted(PLATFORM_TO_REGION),
                "saved": saved,
                "key_check": key_check,
                "errors": errors,
                "backups": saves,
                "backup_error": backup_error,
                "restored": next((s for s in saves if s.name == restored), None),
                "games_restored": games,
                "installed": installed,
                "releases_page": RELEASES_PAGE,
                "version_error": version_error,
                "page": "settings",
            },
            status_code=status_code,
        )

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(
        request: Request, saved: str | None = None, key: str | None = None, restored: str | None = None, games: bool = False
    ) -> HTMLResponse:
        return settings_view(request, saved=saved, key_check=key, restored=restored, games=games)

    @app.post("/settings/backup", response_class=HTMLResponse)
    async def back_up_now(request: Request):
        """Copy everything now: your files and the collected games."""
        try:
            await run_in_threadpool(backup.backup_data, settings, backup.BY_HAND)
        except backup.BackupError as exc:
            return settings_view(request, backup_error=f"{exc}.", status_code=500)
        return RedirectResponse("/settings#backups", status_code=303)

    @app.post("/settings/restore", response_class=HTMLResponse)
    async def restore_backup(request: Request):
        """Bring a backup back, after a copy of what is there now."""
        form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        name, games = form.get("name") or "", form.get("database") == "on"
        if games and current_status().get("state") == "running":
            return settings_view(
                request, backup_error="An update is running: bring the collected games back once it is done.", status_code=409
            )
        try:
            await run_in_threadpool(backup.restore, settings, name, database=games)
        except backup.BackupError as exc:
            return settings_view(request, backup_error=f"{exc}.", status_code=409)
        if games and updater is not None:
            updater.trigger()  # the stats of the games brought back
        done = {"restored": name, **({"games": 1} if games else {})}
        return RedirectResponse(f"/settings?{urlencode(done)}#backups", status_code=303)

    @app.post("/settings/previous-version", response_class=HTMLResponse)
    async def use_previous_version(request: Request):
        """Put the AutoTFT.exe used before this one back, then stop: the launcher starts it."""
        if installed is None or installed.previous is None:
            raise HTTPException(status_code=404, detail="The version before this one is not on this computer")
        try:
            before = await run_in_threadpool(installed.go_back)
        except OSError as exc:
            return settings_view(request, version_error=f"The version before could not be put back ({exc}).", status_code=500)
        html = templates.get_template("restarting.html").render(request=request, before=before)
        return HTMLResponse(html, background=BackgroundTask(request.app.state.stop))

    @app.post("/settings", response_class=HTMLResponse)
    async def save_settings(request: Request):
        form = {k: v[0].strip() for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        errors = []
        api_key = form.get("api_key") or settings.api_key
        riot_id = form.get("riot_id") or None
        platform = (form.get("my_platform") or settings.my_platform).lower()
        coach_tier = (form.get("coach_tier") or settings.coach_tier).upper()
        region = (form.get("stats_region") or settings.stats_region).lower()
        if region not in ("auto", "all", "europe", "americas", "asia", "sea"):
            errors.append(f"Unknown region {region!r}")
        if coach_tier not in RANKED_TIERS:
            errors.append(f"Unknown rank {coach_tier!r}")
        if riot_id:
            try:
                split_riot_id(riot_id)
            except RiotIdError as exc:
                errors.append(str(exc))
        if platform not in PLATFORM_TO_REGION:
            errors.append(f"Unknown server {platform!r}")
        if errors:
            return settings_view(request, errors=errors, status_code=400)
        refs = parse_reference_players(form.get("reference_players") or "")
        key_changed = bool(form.get("api_key"))
        save_dotenv(
            settings.env_file or Path(".env"),
            {
                "AUTOTFT_REFERENCE_PLAYERS": ",".join(refs) or None,
                **(save_api_key(settings, api_key) if key_changed else ({} if settings.key_in_store else {"RIOT_API_KEY": api_key})),
                "AUTOTFT_RIOT_ID": riot_id,
                "AUTOTFT_MY_PLATFORM": platform,
                "AUTOTFT_COACH_TIER": coach_tier,
                "AUTOTFT_STATS_REGION": region,
            },
        )
        lan_on = form.get("lan_access") == "on"
        if lan_on and not settings.lan_token:
            settings.lan_token = lan.new_token()
        if form.get("lan_new_code") == "on" and settings.lan_token:
            settings.lan_token = lan.new_token()  # a lost phone or a shared link: the old link stops working
        save_dotenv(
            settings.env_file or Path(".env"),
            {"AUTOTFT_LAN_ACCESS": "1" if lan_on else None, "AUTOTFT_LAN_TOKEN": settings.lan_token},
        )
        settings.lan_access = lan_on
        if winstart.available():
            winstart.set_enabled(form.get("start_with_windows") == "on")
        settings.coach_tier = coach_tier
        settings.stats_region = region
        settings.reference_players = refs
        settings.api_key, settings.riot_id, settings.my_platform = api_key, riot_id, platform
        key_check = await key_checker(api_key, platform) if key_changed and api_key else None
        if updater is not None and api_key and key_check != "rejected":
            updater.start()
            updater.trigger()
        target = "/settings?saved=1" + (f"&key={key_check}" if key_check else "")
        return RedirectResponse(target, status_code=303)

    @app.get("/api/status")
    def api_status() -> JSONResponse:
        return JSONResponse({**current_status(), "auto": updater is not None, "build": build})

    @app.post("/api/update")
    def api_update() -> JSONResponse:
        if updater is None:
            raise HTTPException(status_code=409, detail="Auto-update is off: run `autotft update`")
        updater.trigger()
        return JSONResponse({"triggered": True})

    @app.post("/api/hotfix")
    async def api_hotfix(request: Request) -> JSONResponse:
        """Start a new patch for a hotfix: now, or at ``at_ms`` (the day the stats point to)."""
        form = {k: v[0].strip() for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        gamedata = gamedata_or_none()
        if gamedata is None:
            raise HTTPException(status_code=409, detail="No game data yet: run an update first")
        at_ms = int(form["at_ms"]) if form.get("at_ms", "").isdigit() else None
        with Store(settings.db_path) as store:
            patch = store.start_hotfix(gamedata.set_number, at_ms=at_ms, detected=at_ms is not None)
        if patch is None:
            raise HTTPException(status_code=409, detail="That time is not after the start of the current patch")
        if updater is not None:
            updater.trigger()  # the stats move to the new patch once it has enough games
        return JSONResponse({"patch": patch.label, "started_at": patch.started_at.isoformat(timespec="seconds")})

    @app.post("/api/hotfix/undo")
    async def api_undo_hotfix() -> JSONResponse:
        """Take back a new patch started by mistake: its games go back to the patch before."""
        gamedata = gamedata_or_none()
        patch = None
        if gamedata is not None and settings.db_path.is_file():
            with Store(settings.db_path) as store:
                patch = store.undo_hotfix(gamedata.set_number)
        if patch is None:
            raise HTTPException(status_code=409, detail="No patch started by hand to undo")
        if updater is not None:
            updater.trigger()
        return JSONResponse({"patch": patch.label})

    @app.get("/api/stats")
    def api_stats(request: Request) -> JSONResponse:
        stats = stats_or_none(request)
        if stats is None:
            raise HTTPException(status_code=404, detail="No stats yet: run `autotft update`")
        return JSONResponse(stats)

    return app
