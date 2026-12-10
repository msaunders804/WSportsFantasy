"""The worker job that stores pregame predictions. The only code that writes `analytics`.

For every scheduled game starting within the next `horizon_days`, it stores a prediction if the
current model version has none for that game, and one more on game day (from 06:00 Eastern, after
the overnight syncs), so both an early and a day-of prediction are on record. The track record
uses the latest one made before puck drop.

Safe to run as often as you like: when nothing is due it only reads. It never writes for a game
that has started (checked here and refused by a database trigger), and with no finished games
this season it simply predicts from the preseason projection.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from undertow.config import get_settings
from undertow.data.models import Game, GamePrediction, ModelRun, ProTeam, TeamRating
from undertow.data.models.competition import PWHL_ID
from undertow.predict import MODEL_NAME, MODEL_VERSION, inputs
from undertow.predict.game_model import (
    League,
    Params,
    Prior,
    game_probs,
    home_win_range,
    team_ratings,
)
from undertow.predict.prior import PRIOR_PATH

log = logging.getLogger(__name__)

SessionFactory = Callable[[], Session]
EASTERN = ZoneInfo("America/New_York")
HORIZON_DAYS = 7
# The day-of prediction waits for the 04:30 and 05:00 Eastern syncs, so it sees last night's games.
GAME_DAY_FROM = time(6, 0)
PARAMS = Params()


@lru_cache
def load_prior() -> dict:
    return json.loads(PRIOR_PATH.read_text(encoding="utf-8"))


def league_from_prior(prior: dict) -> League:
    return League(**prior["league"])


def priors_from_file(prior: dict) -> dict[int, Prior]:
    return {
        int(t): Prior(attack=v["attack"], goals_against_idx=v["goals_against_idx"])
        for t, v in prior["teams"].items()
    }


def game_day_start(start_utc: datetime) -> datetime:
    """06:00 Eastern on the game's Eastern date."""
    return datetime.combine(start_utc.astimezone(EASTERN).date(), GAME_DAY_FROM, tzinfo=EASTERN)


def games_due(session: Session, season_id: int, now: datetime, horizon_days: int) -> list[Game]:
    """Upcoming games that still need a prediction from this model version."""
    upcoming = list(
        session.scalars(
            select(Game)
            .where(
                Game.season_id == season_id,
                Game.status == "scheduled",
                Game.start_utc > now,
                Game.start_utc <= now + timedelta(days=horizon_days),
            )
            .order_by(Game.start_utc, Game.id)
        )
    )
    if not upcoming:
        return []
    latest = dict(
        session.execute(
            select(GamePrediction.game_id, func.max(GamePrediction.made_at))
            .join(ModelRun, ModelRun.id == GamePrediction.model_run_id)
            .where(
                ModelRun.model_name == MODEL_NAME,
                ModelRun.model_version == MODEL_VERSION,
                GamePrediction.game_id.in_([g.id for g in upcoming]),
            )
            .group_by(GamePrediction.game_id)
        ).all()
    )
    due = []
    for game in upcoming:
        last = latest.get(game.id)
        day_of_from = game_day_start(game.start_utc)
        if last is None or (now >= day_of_from and last < day_of_from):
            due.append(game)
    return due


def _goalie(team_id: int, starters: dict[int, dict], prior: dict) -> dict:
    if team_id in starters:
        s = starters[team_id]
        return {
            "player_id": s["player_id"],
            "name": s["name"],
            "basis": f"started the team's most recent game ({s['game_id']})",
        }
    team = prior["teams"].get(str(team_id), {})
    return {
        "player_id": team.get("projected_starter_id"),
        "name": team.get("projected_starter"),
        "basis": "preseason projection (no game played yet this season)",
    }


def store_for_season(
    session: Session, season_id: int, now: datetime, horizon_days: int = HORIZON_DAYS
) -> str:
    prior = load_prior()
    if prior["target_season_id"] != season_id:
        return f"season {season_id}: no preseason ratings for this season, nothing stored"
    due = games_due(session, season_id, now, horizon_days)
    if not due:
        return f"season {season_id}: nothing due"

    league = league_from_prior(prior)
    priors = priors_from_file(prior)
    stats, data_through, games_used = inputs.season_team_stats(session, season_id)
    ratings = team_ratings(priors, stats, PARAMS)
    starters = inputs.recent_starters(session, season_id)

    run = ModelRun(
        model_name=MODEL_NAME,
        model_version=MODEL_VERSION,
        code_ref=get_settings().railway_git_commit_sha[:64],
        params={
            "k_shots": PARAMS.k_shots,
            "k_finish": PARAMS.k_finish,
            "k_save": PARAMS.k_save,
            "sigma0": PARAMS.sigma0,
            "league": prior["league"],
            "prior_code_version": prior["code_version"],
            "prior_built_at": prior["built_at"],
            "season_id": season_id,
            "games_used": games_used,
        },
        data_through=data_through,
    )
    session.add(run)
    session.flush()
    known_teams = set(session.scalars(select(ProTeam.id).where(ProTeam.competition_id == PWHL_ID)))
    for team_id, r in sorted(ratings.items()):
        # Only teams that are both in the preseason file and in our team table.
        if str(team_id) not in prior["teams"] or team_id not in known_teams:
            continue
        s = stats.get(team_id)
        session.add(
            TeamRating(
                model_run_id=run.id,
                pro_team_id=team_id,
                attack=r.attack,
                defense=r.defense,
                rating_sd=r.sd,
                games_played=r.gp,
                inputs={
                    "prior_attack": priors[team_id].attack,
                    "prior_goals_against_idx": priors[team_id].goals_against_idx,
                    "shots_for": s.shots_for if s else 0,
                    "shots_against": s.shots_against if s else 0,
                    "goals_for": s.goals_for if s else 0,
                    "goals_against": s.goals_against if s else 0,
                },
            )
        )
    session.flush()

    stored, skipped = 0, 0
    for game in due:
        home, away = ratings.get(game.home_team_id), ratings.get(game.away_team_id)
        if home is None or away is None or str(game.home_team_id) not in prior["teams"]:
            log.warning("no rating for a team in game %s; not predicted", game.id)
            skipped += 1
            continue
        p = game_probs(home, away, league)
        lo, hi = home_win_range(home, away, league)
        row = GamePrediction(
            model_run_id=run.id,
            game_id=game.id,
            p_home_reg_win=p.p_home_reg,
            p_home_ot_so_win=p.p_home_ot_win,
            p_away_ot_so_win=p.p_away_ot_win,
            # The remainder, so the four always sum to exactly 1 (the table checks this).
            p_away_reg_win=1 - p.p_home_reg - p.p_home_ot_win - p.p_away_ot_win,
            exp_goals_home=p.exp_goals_home,
            exp_goals_away=p.exp_goals_away,
            p_home_win_lo=lo,
            p_home_win_hi=hi,
            top_scores=[[score, round(prob, 4)] for score, prob in p.top_scores],
            lineup_assumptions={
                "ratings_level": "team (the goalie named is recorded, not yet used in the maths)",
                "home_goalie": _goalie(game.home_team_id, starters, prior),
                "away_goalie": _goalie(game.away_team_id, starters, prior),
                "injuries": "not modelled",
                "home_games_played": home.gp,
                "away_games_played": away.gp,
            },
        )
        try:
            # A savepoint per game: if the database refuses one (the game just started), the
            # others still go in.
            with session.begin_nested():
                session.add(row)
        except DBAPIError as exc:
            log.warning("prediction for game %s refused by the database: %s", game.id, exc.orig)
            skipped += 1
            continue
        stored += 1
    if stored == 0:
        session.rollback()  # do not leave an empty run behind
        return f"season {season_id}: stored=0 skipped={skipped}"
    session.commit()
    return f"season {season_id}: run={run.id} stored={stored} skipped={skipped}"


def store_pregame_predictions(
    session_factory: SessionFactory,
    season_ids: list[int],
    now: datetime | None = None,
    horizon_days: int = HORIZON_DAYS,
) -> str:
    """The job. Returns a short summary for `job_run`."""
    now = now or datetime.now(UTC)
    parts = []
    for season_id in season_ids:
        with session_factory() as session:
            parts.append(store_for_season(session, season_id, now, horizon_days))
    return "; ".join(parts) or "no seasons configured"
