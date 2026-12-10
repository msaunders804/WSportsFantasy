"""The weekly worker job that stores each team's playoff chances (`analytics.season_odds`).

One snapshot a week: it is due once Monday 06:00 Eastern has passed (after the overnight syncs,
so the weekend's games are in) and no snapshot has been stored since. The job is checked often
and does nothing when not due, so a missed Monday is caught up at the next check, and the first
deploy stores a snapshot straight away.

Rows are append-only. The page shows the latest snapshot and compares it with the one before.
"""

import logging
import random
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.data.models import Game, ModelRun, ProTeam, SeasonOdds
from undertow.data.models.competition import PWHL_ID
from undertow.predict import MODEL_VERSION, inputs
from undertow.predict.game_model import team_ratings
from undertow.predict.job import (
    EASTERN,
    PARAMS,
    SessionFactory,
    league_from_prior,
    load_prior,
    priors_from_file,
)
from undertow.predict.season_sim import DEFAULT_RUNS, PLAYOFF_SPOTS, SIM_VERSION, simulate_season

log = logging.getLogger(__name__)

SEASON_MODEL_NAME = "season_sim"
WEEK_STARTS = time(6, 0)  # Monday, Eastern


def week_start(now: datetime) -> datetime:
    """The most recent Monday 06:00 Eastern at or before `now`."""
    local = now.astimezone(EASTERN)
    monday = local.date() - timedelta(days=local.weekday())
    start = datetime.combine(monday, WEEK_STARTS, tzinfo=EASTERN)
    return start if start <= local else start - timedelta(days=7)


def snapshot_due(session: Session, season_id: int, now: datetime) -> bool:
    latest = session.scalar(
        select(func.max(ModelRun.created_at))
        .join(SeasonOdds, SeasonOdds.model_run_id == ModelRun.id)
        .where(ModelRun.model_name == SEASON_MODEL_NAME, SeasonOdds.season_id == season_id)
    )
    return latest is None or latest < week_start(now)


def store_for_season(
    session: Session, season_id: int, now: datetime, runs: int = DEFAULT_RUNS, force: bool = False
) -> str:
    prior = load_prior()
    if prior["target_season_id"] != season_id:
        return f"season {season_id}: no preseason ratings for this season, nothing stored"
    if not force and not snapshot_due(session, season_id, now):
        return f"season {season_id}: not due"

    games = list(
        session.scalars(
            select(Game).where(Game.season_id == season_id).order_by(Game.start_utc, Game.id)
        )
    )
    played = [
        (g.home_team_id, g.away_team_id, g.home_goals, g.away_goals, g.result_type or "REG")
        for g in games
        if g.status == "final"
    ]
    remaining = [(g.home_team_id, g.away_team_id) for g in games if g.status != "final"]
    if not remaining:
        return f"season {season_id}: no games left to simulate"

    priors = priors_from_file(prior)
    stats, data_through, games_used = inputs.season_team_stats(session, season_id)
    ratings = team_ratings(priors, stats, PARAMS)
    conference = {
        team_id: conf
        for team_id, conf in session.execute(
            select(ProTeam.id, ProTeam.conference).where(ProTeam.competition_id == PWHL_ID)
        )
        if conf and str(team_id) in prior["teams"]
    }
    in_schedule = {t for g in games for t in (g.home_team_id, g.away_team_id)}
    if not in_schedule <= set(conference):
        missing = sorted(in_schedule - set(conference))
        return f"season {season_id}: teams {missing} have no conference or rating, nothing stored"

    run = ModelRun(
        model_name=SEASON_MODEL_NAME,
        model_version=MODEL_VERSION,
        code_ref=get_settings().railway_git_commit_sha[:64],
        params={
            "sim_version": SIM_VERSION,
            "runs": runs,
            "playoff_spots_per_conference": PLAYOFF_SPOTS,
            "k_shots": PARAMS.k_shots,
            "k_finish": PARAMS.k_finish,
            "k_save": PARAMS.k_save,
            "sigma0": PARAMS.sigma0,
            "league": prior["league"],
            "prior_code_version": prior["code_version"],
            "season_id": season_id,
            "games_played": len(played),
            "games_remaining": len(remaining),
            "box_scores_used": games_used,
        },
        data_through=data_through,
    )
    session.add(run)
    session.flush()
    # Seeded by the run id: a snapshot can be reproduced from its own row.
    odds = simulate_season(
        {t: conference[t] for t in in_schedule},
        played,
        remaining,
        ratings,
        league_from_prior(prior),
        random.Random(run.id),
        runs,
    )
    for team_id, o in sorted(odds.items()):
        session.add(
            SeasonOdds(
                model_run_id=run.id,
                pro_team_id=team_id,
                season_id=season_id,
                conference=o.conference,
                playoff_pct=o.playoff_pct,
                first_pct=o.first_pct,
                finish_pcts=[round(p, 4) for p in o.finish_pcts],
                proj_points=round(o.proj_points, 2),
                proj_points_lo=o.proj_points_lo,
                proj_points_hi=o.proj_points_hi,
                points_now=o.now.points,
                games_played=o.now.gp,
            )
        )
    session.commit()
    return f"season {season_id}: run={run.id} teams={len(odds)} runs={runs}"


def store_season_odds(
    session_factory: SessionFactory,
    season_ids: list[int],
    now: datetime | None = None,
    runs: int = DEFAULT_RUNS,
) -> str:
    """The job. Returns a short summary for `job_run`."""
    now = now or datetime.now(UTC)
    parts = []
    for season_id in season_ids:
        with session_factory() as session:
            parts.append(store_for_season(session, season_id, now, runs))
    return "; ".join(parts) or "no seasons configured"
