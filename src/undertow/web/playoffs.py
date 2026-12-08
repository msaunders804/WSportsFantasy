"""Public playoff race page: each team's chance of making the playoffs, updated weekly.

Read-only, no login. It shows the latest snapshot the worker stored (`undertow.predict.read`)
next to today's standings; it never runs the simulation. Chances only: no betting language.
"""

import json
from functools import lru_cache

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.data import get_session
from undertow.predict import read
from undertow.predict.season_backtest import RESULTS_PATH
from undertow.predict.season_sim import PLAYOFF_SPOTS
from undertow.web.games import logos_by_code
from undertow.web.predictions import eastern_day

router = APIRouter()
CACHE = "public, max-age=300"


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


@lru_cache
def track_record() -> dict:
    """The season backtest in the few numbers the page quotes."""
    result = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
    return {
        "team_seasons": result["team_seasons"],
        "seasons": len(result["seasons"]),
        "bins": [
            {
                "label": f"{round(b['from'] * 100)}% to {round(b['to'] * 100)}%",
                "teams": b["teams"],
                "predicted": round(b["predicted"] * 100),
                "made": round(b["made"] * 100),
            }
            for b in result["calibration"]
        ],
    }


@router.get("/playoff-race", response_class=HTMLResponse)
async def playoff_race_page(request: Request, session: Session = Depends(get_session)) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    settings = get_settings()

    def build():
        season_id = settings.season_ids[0] if settings.season_ids else None
        race = read.playoff_race(session, season_id) if season_id else None
        return race, logos_by_code(session)

    race, logos = await run_in_threadpool(build)
    teams = len(race.rows) if race else 0
    response = templates.TemplateResponse(
        request,
        "playoff_race.html",
        {
            "app_name": settings.app_name,
            "race": race,
            "logos": logos,
            "spots": PLAYOFF_SPOTS,
            "base_pct": round(100 * PLAYOFF_SPOTS * len(race.conferences) / teams) if teams else 0,
            "made_day": eastern_day(race.made_at) if race else "",
            "ordinal": ordinal,
            "record": track_record(),
        },
    )
    response.headers["Cache-Control"] = CACHE
    return response
