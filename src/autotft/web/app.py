"""Local web app: tier list, comp sheets and augment table, in English.

Open it in a browser on the second screen. The page reads ``stats.json`` on every
request, so a fresh ``autotft update`` shows up on the next refresh.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from autotft import __version__
from autotft.config import Settings
from autotft.gamedata.models import GameData
from autotft.me import load_me
from autotft.meta.items import item_guide
from autotft.meta.stats import TIER_MEANING, TIER_ORDER, load_stats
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


def create_app(settings: Settings | None = None, *, updater: AutoUpdater | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="AutoTFT", version=__version__, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(percent=_percent, placement=_placement, delta=_delta, margin=_margin, when=_when)
    # Every page shows the background update's state (running, failed, next run).
    templates.env.globals["update_status"] = lambda: {
        **read_status(settings.status_path),
        "auto": updater is not None,
    }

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

    @app.get("/me", response_class=HTMLResponse)
    def my_games(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "me.html",
            {"stats": stats_or_none(), "me": load_me(settings.me_path), "riot_id": settings.riot_id, "page": "me"},
        )

    @app.get("/api/status")
    def api_status() -> JSONResponse:
        return JSONResponse({**read_status(settings.status_path), "auto": updater is not None})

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
