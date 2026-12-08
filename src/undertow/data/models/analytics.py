"""Prediction tables in the `analytics` schema (docs/predictions-design.md).

Written only by `undertow.predict.job`; the web app reads them. Rows are append-only and a
prediction cannot be inserted once its game has started: both rules are enforced by database
triggers (migration 0015), not just by code.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from undertow.data import Base

SCHEMA = "analytics"


class ModelRun(Base):
    """One row per execution that stored something, so any number can be traced to its inputs."""

    __tablename__ = "model_run"
    __table_args__ = {"schema": SCHEMA}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_name: Mapped[str] = mapped_column(String(50))
    model_version: Mapped[str] = mapped_column(String(20))
    code_ref: Mapped[str] = mapped_column(String(64), default="")  # git commit when known
    params: Mapped[dict] = mapped_column(JSONB)
    # Start time of the latest finished game whose box score was used; null = prior only.
    data_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Unpublishing (never deleting) is how a bad run is withdrawn.
    published: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    notes: Mapped[str] = mapped_column(Text, default="", server_default="")


class TeamRating(Base):
    __tablename__ = "team_rating"
    __table_args__ = {"schema": SCHEMA}

    model_run_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.model_run.id"), primary_key=True
    )
    pro_team_id: Mapped[int] = mapped_column(ForeignKey("pro_team.id"), primary_key=True)
    attack: Mapped[float] = mapped_column(Float)  # log scale, 0 = league average
    defense: Mapped[float] = mapped_column(Float)  # log scale, higher allows more goals
    rating_sd: Mapped[float] = mapped_column(Float)
    games_played: Mapped[int] = mapped_column(Integer)
    inputs: Mapped[dict] = mapped_column(JSONB)  # the prior and this season's totals used


class GamePrediction(Base):
    """Append-only. `made_at` is always the database clock (the insert trigger overwrites it)."""

    __tablename__ = "game_prediction"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    model_run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.model_run.id"))
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"))
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    p_home_reg_win: Mapped[float] = mapped_column(Float)
    p_home_ot_so_win: Mapped[float] = mapped_column(Float)
    p_away_ot_so_win: Mapped[float] = mapped_column(Float)
    p_away_reg_win: Mapped[float] = mapped_column(Float)
    exp_goals_home: Mapped[float] = mapped_column(Float)  # regulation
    exp_goals_away: Mapped[float] = mapped_column(Float)
    # 10th to 90th percentile of the home win probability, from rating uncertainty.
    p_home_win_lo: Mapped[float] = mapped_column(Float)
    p_home_win_hi: Mapped[float] = mapped_column(Float)
    top_scores: Mapped[list] = mapped_column(JSONB)  # most likely regulation scores
    lineup_assumptions: Mapped[dict] = mapped_column(JSONB)  # assumed starting goalies etc.

    __table_args__ = (
        UniqueConstraint("model_run_id", "game_id"),
        Index("ix_game_prediction_game_id_made_at", "game_id", "made_at"),
        {"schema": SCHEMA},
    )


class SeasonOdds(Base):
    """One row per team per season-simulation run: playoff chance and projected points.
    Append-only (migration 0016). The run's `created_at` is when the snapshot was taken."""

    __tablename__ = "season_odds"
    __table_args__ = (
        Index("ix_season_odds_season_id", "season_id", "model_run_id"),
        {"schema": SCHEMA},
    )

    model_run_id: Mapped[int] = mapped_column(
        ForeignKey(f"{SCHEMA}.model_run.id"), primary_key=True
    )
    pro_team_id: Mapped[int] = mapped_column(ForeignKey("pro_team.id"), primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id"))
    conference: Mapped[str] = mapped_column(String(10))
    playoff_pct: Mapped[float] = mapped_column(Float)  # 0..1
    first_pct: Mapped[float] = mapped_column(Float)  # first in its conference
    finish_pcts: Mapped[list] = mapped_column(JSONB)  # chance of each conference place
    proj_points: Mapped[float] = mapped_column(Float)
    proj_points_lo: Mapped[int] = mapped_column(Integer)  # 10th percentile
    proj_points_hi: Mapped[int] = mapped_column(Integer)  # 90th percentile
    # The standings the simulation started from.
    points_now: Mapped[int] = mapped_column(Integer)
    games_played: Mapped[int] = mapped_column(Integer)
