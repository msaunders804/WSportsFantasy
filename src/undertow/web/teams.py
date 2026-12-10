"""Public team pages: `/teams` (every team) and `/teams/{code}` (one team's season so far).

Read-only, no login. A team page puts together the team profile (numbers and templated
sentences, `content.team_profile`), the team's fantasy scorers (`fantasy.season_stats`) and,
when the predictions pages are on, its stored playoff chance and next-game win chance. Nothing
is predicted here.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.content import team_profile
from undertow.data import get_session
from undertow.fantasy import season_stats as ss
from undertow.predict import read
from undertow.web.games import logos_by_code
from undertow.web.predictions import eastern_day, eastern_time

router = APIRouter()
CACHE = "public, max-age=300"
FANTASY_ROWS = 6


def current_season() -> int | None:
    ids = get_settings().season_ids
    return ids[0] if ids else None


def fantasy_view(session: Session, season_id: int, code: str) -> dict | None:
    """The team's best fantasy scorers, with where each ranks among all players."""
    stats = ss.season_stats(session, season_id)
    if stats is None:
        return None
    players = [p for p in [*stats.skaters, *stats.goalies] if p.team == code]
    if not players:
        return None
    players.sort(key=lambda p: (-p.fantasy, p.name))
    rows = [(p, *ss.rank_of(stats, p)) for p in players[:FANTASY_ROWS]]
    team_total = sum(p.fantasy for p in players)
    best = players[0]
    by_game = max((p for p in players if p.gp), key=lambda p: (p.fpg, p.fantasy), default=None)
    return {
        "rows": rows,
        "total_players": len(stats.skaters) + len(stats.goalies),
        "best": best,
        "best_share": round(100 * best.fantasy / team_total) if team_total > 0 else None,
        "by_game": by_game if by_game is not None and by_game.player_id != best.player_id else None,
        "top_goalie": next((p for p in players if p.pos == "G"), None),
    }


def render(request: Request, template: str, **context) -> Response:
    from undertow.web.app import templates  # the app's shared Jinja environment

    response = templates.TemplateResponse(
        request, template, {"app_name": get_settings().app_name, **context}
    )
    response.headers["Cache-Control"] = CACHE
    return response


@router.get("/teams", response_class=HTMLResponse)
async def teams_page(request: Request, session: Session = Depends(get_session)) -> Response:
    def build():
        season_id = current_season()
        clubs = team_profile.season_clubs(session, season_id) if season_id else []
        return clubs, logos_by_code(session)

    clubs, logos = await run_in_threadpool(build)
    conferences: dict[str, list] = {}
    for club in clubs:
        conferences.setdefault(club.conference or "League", []).append(club)
    return render(request, "teams.html", conferences=conferences, logos=logos)


@router.get("/teams/{code}", response_class=HTMLResponse)
async def team_page(
    request: Request, code: str, session: Session = Depends(get_session)
) -> Response:
    from undertow.web.app import templates

    predictions_on = bool(templates.env.globals.get("predictions_enabled"))

    def build():
        season_id = current_season()
        if season_id is None:
            raise HTTPException(status_code=404)
        club = next(
            (c for c in team_profile.clubs(session).values() if c.code.lower() == code.lower()),
            None,
        )
        profile = team_profile.build(session, season_id, club.id) if club else None
        if profile is None:
            raise HTTPException(status_code=404)
        race_row, chance = None, None
        if predictions_on:
            race = read.playoff_race(session, season_id)
            if race is not None:
                race_row = next((r for r in race.rows if r.team_id == club.id), None)
            if profile.upcoming:
                nxt = profile.upcoming[0]
                stored = read.latest_pregame_predictions(session, [nxt.game_id]).get(nxt.game_id)
                if stored is not None:
                    home = round(stored.p_home_win * 100)
                    chance = home if nxt.home else 100 - home
        return (
            profile,
            fantasy_view(session, season_id, club.code),
            race_row,
            chance,
            logos_by_code(session),
        )

    profile, fantasy, race_row, chance, logos = await run_in_threadpool(build)
    if code != profile.club.slug:
        return RedirectResponse(f"/pwhl/teams/{profile.club.slug}", status_code=301)
    return render(
        request,
        "team.html",
        t=profile,
        fantasy=fantasy,
        race=race_row,
        chance=chance,
        logos=logos,
        day_of=eastern_day,
        time_of=eastern_time,
        ordinal=team_profile.ordinal,
    )
