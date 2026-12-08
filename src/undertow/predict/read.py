"""Read stored predictions. This is the only predictions module the web app imports; it runs no
model code and does not import the model.

A prediction is returned only if it was stored before the game's start time and its run is
published. Where a game has several (an early one and a day-of one), the latest wins.
"""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class PregamePrediction:
    game_id: int
    made_at: datetime
    model_version: str
    p_home_reg_win: float
    p_home_ot_so_win: float
    p_away_ot_so_win: float
    p_away_reg_win: float
    exp_goals_home: float  # regulation
    exp_goals_away: float
    p_home_win_lo: float  # 10th to 90th percentile of the home win chance
    p_home_win_hi: float
    top_scores: list  # [["2-2", 0.11], ...] most likely scores after regulation, home first
    lineup_assumptions: dict
    home_games_played: int  # games each team had played when the prediction was made
    away_games_played: int

    @property
    def p_home_win(self) -> float:
        return self.p_home_reg_win + self.p_home_ot_so_win

    @property
    def p_away_win(self) -> float:
        return self.p_away_reg_win + self.p_away_ot_so_win

    @property
    def p_overtime(self) -> float:
        """Chance the game is tied after regulation (goes to overtime, maybe a shootout)."""
        return self.p_home_ot_so_win + self.p_away_ot_so_win


_LATEST = text(
    """
    SELECT DISTINCT ON (p.game_id) p.*, r.model_version
    FROM analytics.game_prediction p
    JOIN analytics.model_run r ON r.id = p.model_run_id
    JOIN game g ON g.id = p.game_id
    WHERE p.game_id = ANY(:ids) AND r.published AND p.made_at < g.start_utc
    ORDER BY p.game_id, p.made_at DESC, p.id DESC
    """
)


def latest_pregame_predictions(
    session: Session, game_ids: list[int]
) -> dict[int, PregamePrediction]:
    """The latest prediction stored before puck drop for each of the given games.

    Games with no such prediction are simply absent from the result: callers must show "no
    prediction", never compute one after the fact.
    """
    if not game_ids:
        return {}
    out = {}
    for r in session.execute(_LATEST, {"ids": list(game_ids)}).mappings():
        assumptions = r["lineup_assumptions"] or {}
        out[r["game_id"]] = PregamePrediction(
            game_id=r["game_id"],
            made_at=r["made_at"],
            model_version=r["model_version"],
            p_home_reg_win=r["p_home_reg_win"],
            p_home_ot_so_win=r["p_home_ot_so_win"],
            p_away_ot_so_win=r["p_away_ot_so_win"],
            p_away_reg_win=r["p_away_reg_win"],
            exp_goals_home=r["exp_goals_home"],
            exp_goals_away=r["exp_goals_away"],
            p_home_win_lo=r["p_home_win_lo"],
            p_home_win_hi=r["p_home_win_hi"],
            top_scores=r["top_scores"],
            lineup_assumptions=assumptions,
            home_games_played=int(assumptions.get("home_games_played", 0)),
            away_games_played=int(assumptions.get("away_games_played", 0)),
        )
    return out


def latest_pregame_prediction(session: Session, game_id: int) -> PregamePrediction | None:
    return latest_pregame_predictions(session, [game_id]).get(game_id)
