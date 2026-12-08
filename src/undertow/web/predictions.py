"""Public predictions page: the coming week's games with each team's chance of winning.

Read-only, no login. It shows only predictions that the worker stored before the game started
(`undertow.predict.read`); it never runs the model. Probabilities only: no odds, no picks, no
betting language (docs/decisions.md, 2026-12-08).
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.data import get_session
from undertow.predict import read
from undertow.web.games import logos_by_code

router = APIRouter()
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


@router.get("/predictions", response_class=HTMLResponse)
async def predictions_page(request: Request, session: Session = Depends(get_session)) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    settings = get_settings()

    def build():
        upcoming, recent = read.week_view(session, settings.season_ids, datetime.now(UTC))
        return upcoming, recent, logos_by_code(session)

    upcoming, recent, logos = await run_in_threadpool(build)
    shown = [c for c in upcoming if c.prediction is not None]
    response = templates.TemplateResponse(
        request,
        "predictions.html",
        {
            "app_name": settings.app_name,
            "upcoming_days": by_day(upcoming),
            "recent": recent,
            "logos": logos,
            "any_upcoming": bool(upcoming),
            "any_predictions": bool(shown),
            "early_season": any(c.early_season for c in shown),
            "time_of": eastern_time,
            "day_of": eastern_day,
        },
    )
    response.headers["Cache-Control"] = CACHE
    return response
