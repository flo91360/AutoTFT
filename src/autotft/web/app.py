"""Local web app: tier list, comp sheets and augment table, in English.

Open it in a browser on the second screen. The page reads ``stats.json`` on every
request, so a fresh ``autotft update`` shows up on the next refresh.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from autotft import __version__
from autotft.config import Settings, save_dotenv
from autotft.gamedata.models import GameData
from autotft.me import RiotIdError, load_me, split_riot_id
from autotft.meta.items import item_guide
from autotft.meta.stats import TIER_MEANING, TIER_ORDER, load_stats
from autotft.riot.routing import PLATFORM_TO_REGION
from autotft.updater import AutoUpdater, read_status

HERE = Path(__file__).parent


def _percent(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:.0f}%"


def _placement(value: float | None) -> str:
    return "–" if value is None else f"{value:.2f}"


def _delta(value: float | None) -> str:
    return "–" if value is None else f"{value:+.2f}"


def _margin(value: float | None) -> str:
    return "" if value is None else f"± {value:.2f}"


def _when(value: str | None) -> str:
    if not value:
        return "never"
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return value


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
    """Refuse form posts made by other web sites (the app listens on this computer only)."""
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    return urlparse(origin).netloc == request.headers.get("host")


OPENERS_SHOWN = 15  # comps listed with their opener on the Early game page


def create_app(
    settings: Settings | None = None,
    *,
    updater: AutoUpdater | None = None,
    key_checker: KeyChecker = check_riot_key,
) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="AutoTFT", version=__version__, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(percent=_percent, placement=_placement, delta=_delta, margin=_margin, when=_when)
    # Every page shows the background update's state (running, failed, next run).
    def current_status() -> dict:
        return updater.status() if updater is not None else read_status(settings.status_path)

    templates.env.globals["update_status"] = lambda: {
        **current_status(),
        "auto": updater is not None,
    }
    templates.env.globals["configured"] = lambda: bool(settings.api_key)

    def stats_or_none() -> dict | None:
        return load_stats(settings.stats_path)

    @app.get("/", response_class=HTMLResponse)
    def tier_list(request: Request) -> HTMLResponse:
        stats = stats_or_none()
        comps = (stats or {}).get("comps", [])
        tiers: dict[str, list[dict]] = {t: [] for t in TIER_ORDER}
        for comp in comps:
            if not comp.get("variant_of"):  # variants are listed on their lead comp's card
                tiers.setdefault(comp["tier"], []).append(comp)
        by_id = {c["id"]: c for c in comps}
        learn_first = [by_id[i] for i in (stats or {}).get("learn_first", []) if i in by_id]
        return templates.TemplateResponse(
            request,
            "tierlist.html",
            {
                "stats": stats,
                "tiers": tiers,
                "tier_meaning": TIER_MEANING,
                "learn_first": learn_first,
                "page": "comps",
            },
        )

    @app.get("/comp/{comp_id}", response_class=HTMLResponse)
    def comp_sheet(request: Request, comp_id: str) -> HTMLResponse:
        stats = stats_or_none()
        comp = next((c for c in (stats or {}).get("comps", []) if c["id"] == comp_id), None)
        if comp is None:
            raise HTTPException(status_code=404, detail="Unknown comp")
        return templates.TemplateResponse(request, "comp.html", {"stats": stats, "comp": comp, "page": "comps"})

    @app.get("/augments", response_class=HTMLResponse)
    def augments(request: Request) -> HTMLResponse:
        stats = stats_or_none()
        return templates.TemplateResponse(
            request, "augments.html", {"stats": stats, "augments": (stats or {}).get("augments", []), "page": "augments"}
        )

    @app.get("/items", response_class=HTMLResponse)
    def items(request: Request) -> HTMLResponse:
        stats = stats_or_none()
        gamedata = GameData.load(settings.gamedata_path) if settings.gamedata_path.is_file() else None
        guide = item_guide(stats, gamedata) if stats else {"items": [], "components": []}
        return templates.TemplateResponse(request, "items.html", {"stats": stats, "guide": guide, "page": "items"})

    @app.get("/early", response_class=HTMLResponse)
    def early_game(request: Request) -> HTMLResponse:
        stats = stats_or_none()
        guide = (stats or {}).get("early") or {}
        openers = [
            c
            for c in (stats or {}).get("comps", [])
            if not c.get("variant_of") and c.get("tier") in ("S", "A", "B") and (c.get("openers") or {}).get("levels")
        ][:OPENERS_SHOWN]
        return templates.TemplateResponse(
            request, "early.html", {"stats": stats, "guide": guide, "openers": openers, "page": "early"}
        )

    @app.get("/me", response_class=HTMLResponse)
    def my_games(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "me.html",
            {"stats": stats_or_none(), "me": load_me(settings.me_path), "riot_id": settings.riot_id, "page": "me"},
        )

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, saved: str | None = None, key: str | None = None) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                "stats": stats_or_none(),
                "settings": settings,
                "platforms": sorted(PLATFORM_TO_REGION),
                "saved": saved,
                "key_check": key,
                "errors": [],
                "page": "settings",
            },
        )

    @app.post("/settings", response_class=HTMLResponse)
    async def save_settings(request: Request):
        if not _same_origin(request):
            raise HTTPException(status_code=403, detail="Form posted from another site")
        form = {k: v[0].strip() for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
        errors = []
        api_key = form.get("api_key") or settings.api_key
        riot_id = form.get("riot_id") or None
        platform = (form.get("my_platform") or settings.my_platform).lower()
        if riot_id:
            try:
                split_riot_id(riot_id)
            except RiotIdError as exc:
                errors.append(str(exc))
        if platform not in PLATFORM_TO_REGION:
            errors.append(f"Unknown server {platform!r}")
        if errors:
            return templates.TemplateResponse(
                request,
                "settings.html",
                {
                    "stats": stats_or_none(),
                    "settings": settings,
                    "platforms": sorted(PLATFORM_TO_REGION),
                    "saved": None,
                    "key_check": None,
                    "errors": errors,
                    "page": "settings",
                },
                status_code=400,
            )
        save_dotenv(
            settings.env_file or Path(".env"),
            {"RIOT_API_KEY": api_key, "AUTOTFT_RIOT_ID": riot_id, "AUTOTFT_MY_PLATFORM": platform},
        )
        key_changed = bool(form.get("api_key"))
        settings.api_key, settings.riot_id, settings.my_platform = api_key, riot_id, platform
        key_check = await key_checker(api_key, platform) if key_changed and api_key else None
        if updater is not None and api_key and key_check != "rejected":
            updater.start()
            updater.trigger()
        target = "/settings?saved=1" + (f"&key={key_check}" if key_check else "")
        return RedirectResponse(target, status_code=303)

    @app.get("/api/status")
    def api_status() -> JSONResponse:
        return JSONResponse({**current_status(), "auto": updater is not None})

    @app.post("/api/update")
    def api_update() -> JSONResponse:
        if updater is None:
            raise HTTPException(status_code=409, detail="Auto-update is off: run `autotft update`")
        updater.trigger()
        return JSONResponse({"triggered": True})

    @app.get("/api/stats")
    def api_stats() -> JSONResponse:
        stats = stats_or_none()
        if stats is None:
            raise HTTPException(status_code=404, detail="No stats yet: run `autotft update`")
        return JSONResponse(stats)

    return app
