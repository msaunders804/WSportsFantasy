"""The basic pages every league gets: matches, one match, standings, teams, one team.

One router per league, built from its spec and mounted at its address (`/lovb/...`). The PWHL
does not use these: it has its own pages.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from undertow import leagues
from undertow.config import get_settings
from undertow.content import league_view
from undertow.data import get_session
from undertow.data.scope import competition_id
from undertow.leagues.spec import LeagueSpec

CACHE = "public, max-age=300"
CACHE_LIVE = "public, max-age=60"


def front_cards(session: Session, now: datetime | None = None) -> list[dict]:
    """For the home page: each league shown besides the first, with its next match and its
    latest result. A league with nothing stored yet is left out."""
    now = now or datetime.now(UTC)
    cards = []
    for spec in leagues.enabled(get_settings())[1:]:
        comp = competition_id(session, spec.slug)
        data = league_view.load(session, comp, spec.timezone) if comp is not None else None
        if data is None:
            continue
        coming, played = data.upcoming(now), data.results(limit=1)
        cards.append(
            {
                "league": spec,
                "next": coming[0].matches[0] if coming else None,
                "last": played[0].matches[0] if played else None,
            }
        )
    return cards


def build_router(spec: LeagueSpec) -> APIRouter:
    router = APIRouter()

    def load(session: Session) -> league_view.LeagueData | None:
        comp = competition_id(session, spec.slug)
        return None if comp is None else league_view.load(session, comp, spec.timezone)

    def render(request: Request, template: str, data, **context) -> Response:
        from undertow.web.app import templates  # the app's shared Jinja environment

        response = templates.TemplateResponse(
            request,
            f"league/{template}",
            {"app_name": get_settings().app_name, "L": spec, "data": data, **context},
        )
        live = data is not None and any(m.live for m in data.matches)
        response.headers["Cache-Control"] = CACHE_LIVE if live else CACHE
        return response

    @router.get("/games", response_class=HTMLResponse)
    async def games_page(request: Request, session: Session = Depends(get_session)) -> Response:
        data = await run_in_threadpool(load, session)
        now = datetime.now(UTC)
        return render(
            request,
            "games.html",
            data,
            coming=data.upcoming(now) if data else [],
            results=data.results() if data else [],
            today=now.astimezone(league_view.ZoneInfo(spec.timezone)).date(),
        )

    @router.get("/games/{game_id}", response_class=HTMLResponse)
    async def game_page(
        request: Request, game_id: int, session: Session = Depends(get_session)
    ) -> Response:
        data = await run_in_threadpool(load, session)
        match = data.match(game_id) if data else None
        if match is None:
            raise HTTPException(status_code=404)
        return render(request, "game.html", data, m=match)

    @router.get("/standings", response_class=HTMLResponse)
    async def standings_page(request: Request, session: Session = Depends(get_session)) -> Response:
        data = await run_in_threadpool(load, session)
        return render(request, "standings.html", data, tables=data.standings() if data else {})

    @router.get("/teams", response_class=HTMLResponse)
    async def teams_page(request: Request, session: Session = Depends(get_session)) -> Response:
        data = await run_in_threadpool(load, session)
        return render(request, "teams.html", data, tables=data.standings() if data else {})

    @router.get("/teams/{code}", response_class=HTMLResponse)
    async def team_page(
        request: Request, code: str, session: Session = Depends(get_session)
    ) -> Response:
        data = await run_in_threadpool(load, session)
        team = data.team(code) if data else None
        if team is None:
            raise HTTPException(status_code=404)
        mine = data.for_team(team)
        row = next(
            (r for rows in data.standings().values() for r in rows if r.team.id == team.id), None
        )
        return render(
            request,
            "team.html",
            data,
            team=team,
            standing=row,
            played=[m for m in reversed(mine) if m.final],
            ahead=[m for m in mine if not m.final],
        )

    return router
