"""Public game pages: the games index and a Game in Review page for every finished game.

No login needed. Everything comes from the app's own database (the same box scores and
play-by-play the worker stores); nothing here calls the feed. Pages are cached for a few
minutes, like the stats pages.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.content import game_review
from undertow.content.storylines import TIPS
from undertow.data import get_session

router = APIRouter()
CACHE = "public, max-age=300"

# Short tags on goals, spelled out under the scoring summary when they appear.
GOAL_TAGS = {
    "PP": "power-play goal, scored with an extra skater while the other team had a penalty",
    "SH": "short-handed goal, scored while playing a skater short",
    "EN": "empty-net goal, scored after the other team took its goalie off for an extra skater",
    "PS": "penalty-shot goal",
    "GWG": "game-winning goal, the one that put the winner ahead for good",
}
DECISIONS = {"W": "Win", "L": "Loss", "OTL": "Overtime loss", "SOL": "Shootout loss"}
RESULT_LABELS = {"REG": "Final", "OT": "Final in overtime", "SO": "Final in a shootout"}


def render(request: Request, template: str, status_code: int = 200, **context) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    response = templates.TemplateResponse(
        request,
        template,
        {"app_name": get_settings().app_name, "tips": TIPS, **context},
        status_code=status_code,
    )
    response.headers["Cache-Control"] = CACHE
    return response


@router.get("/games", response_class=HTMLResponse)
async def games_page(
    request: Request, page: str | None = None, session: Session = Depends(get_session)
) -> Response:
    try:
        number = int(page) if page else 1
    except ValueError as exc:
        raise HTTPException(status_code=404) from exc
    if number < 1:
        raise HTTPException(status_code=404)

    def build():
        results = game_review.results(session, number)
        coming = game_review.upcoming(session) if results.page == 1 else []
        return results, coming

    results, coming = await run_in_threadpool(build)
    if number > results.pages:
        raise HTTPException(status_code=404)
    return render(
        request, "games.html", results=results, coming=coming, result_labels=RESULT_LABELS
    )


@router.get("/games/{game_id}", response_class=HTMLResponse)
async def game_page(
    request: Request, game_id: int, session: Session = Depends(get_session)
) -> Response:
    review = await run_in_threadpool(game_review.get_review, session, game_id)
    if review is None:
        raise HTTPException(status_code=404)
    tags = [
        (tag, GOAL_TAGS[tag]) for tag in GOAL_TAGS if any(tag in g.tags for g in review.goals or [])
    ]
    return render(
        request,
        "game_review.html",
        r=review,
        goal_tags=tags,
        decisions=DECISIONS,
        result_label=RESULT_LABELS.get(review.result_type, "Final"),
    )
