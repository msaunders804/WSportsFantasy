"""Public predictions page: the coming week's games with each team's chance of winning.

Read-only, no login. It shows only predictions that the worker stored before the game started
(`undertow.predict.read`); it never runs the model. Probabilities only: no odds, no picks, no
betting language (docs/decisions.md, 2026-12-08).
"""

import logging
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.content import team_profile
from undertow.content.game_changer import GameChangers, game_changers
from undertow.data import get_session
from undertow.predict import read
from undertow.web.games import logos_by_code

router = APIRouter()
log = logging.getLogger(__name__)
CACHE = "public, max-age=300"
EASTERN = ZoneInfo("America/New_York")


def eastern_day(when: datetime) -> str:
    local = when.astimezone(EASTERN)
    return f"{local:%A, %B} {local.day}"


def eastern_time(when: datetime) -> str:
    local = when.astimezone(EASTERN)
    return f"{local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'} ET"


def by_day(cards: list[read.GameCard]) -> list[tuple[str, list[read.GameCard]]]:
    days: list[tuple[str, list[read.GameCard]]] = []
    for card in cards:
        label = eastern_day(card.start_utc)
        if not days or days[-1][0] != label:
            days.append((label, []))
        days[-1][1].append(card)
    return days


def changers_for(
    session: Session, season_ids: list[int], cards: list[read.GameCard]
) -> dict[int, GameChangers]:
    """Game-changers for each upcoming game that has a stored prediction: what could swing it
    for the team with the lower chance, and what would seal it for the other."""
    cards = [c for c in cards if c.prediction is not None]
    if not cards or not season_ids:
        return {}
    totals = team_profile.team_totals(session, season_ids[0])
    by_code = {c.code: c for c in team_profile.clubs(session).values()}
    out: dict[int, GameChangers] = {}
    for card in cards:
        home, away = by_code.get(card.home_code), by_code.get(card.away_code)
        if home is None or away is None:
            continue
        # Level chances: the home team is treated as the one with the edge.
        fav, dog = (home, away) if card.home_pct >= card.away_pct else (away, home)
        found = game_changers(
            fav.short,
            team_profile.measures_for(fav.id, totals),
            dog.short,
            team_profile.measures_for(dog.id, totals),
        )
        if found is not None:
            out[card.game_id] = found
    return out


@router.get("/predictions", response_class=HTMLResponse)
async def predictions_page(request: Request, session: Session = Depends(get_session)) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    settings = get_settings()

    def build():
        upcoming, recent = read.week_view(session, settings.season_ids, datetime.now(UTC))
        try:
            changers = changers_for(session, settings.season_ids, upcoming)
        except Exception:
            # The percentages are the page; a problem with the extra sentences must not hide them.
            log.exception("predictions: could not build game-changers")
            changers = {}
        return upcoming, recent, logos_by_code(session), changers

    upcoming, recent, logos, changers = await run_in_threadpool(build)
    shown = [c for c in upcoming if c.prediction is not None]
    response = templates.TemplateResponse(
        request,
        "predictions.html",
        {
            "app_name": settings.app_name,
            "upcoming_days": by_day(upcoming),
            "recent": recent,
            "logos": logos,
            "changers": changers,
            "any_upcoming": bool(upcoming),
            "any_predictions": bool(shown),
            "early_season": any(c.early_season for c in shown),
            "time_of": eastern_time,
            "day_of": eastern_day,
        },
    )
    response.headers["Cache-Control"] = CACHE
    return response
