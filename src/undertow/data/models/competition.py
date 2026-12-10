"""Competitions (the real leagues Undertow covers) and the tables every competition can use.

"Competition" and not "league" because `league` is already a fantasy league. Hockey has its own
typed stats tables (models/hockey.py); a competition without them stores scores by segment and
box score lines as JSON, with the keys and labels defined by its spec in `undertow.leagues`.
"""

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from undertow.data import Base

# The PWHL was here first: its row is created by migration 0019 with this id, and it is the
# database default for `competition_id` on season, pro_team, player and game.
PWHL_ID = 1
PWHL = "pwhl"

# Ids for rows of any competition other than the PWHL come from this sequence.
ENTITY_ID_SEQUENCE = "league_entity_id_seq"
ENTITY_ID_START = 10_000_000


class Competition(Base):
    __tablename__ = "competition"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    slug: Mapped[str] = mapped_column(String(30), unique=True)  # pwhl, lovb: used in addresses
    sport: Mapped[str] = mapped_column(String(30))  # hockey, volleyball, basketball
    name: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(50), default="America/New_York")


class GameSegment(Base):
    """The score of one part of a game: a set, a quarter, a period."""

    __tablename__ = "game_segment"

    game_id: Mapped[int] = mapped_column(
        ForeignKey("game.id", ondelete="CASCADE"), primary_key=True
    )
    number: Mapped[int] = mapped_column(Integer, primary_key=True)  # 1-based
    home_points: Mapped[int] = mapped_column(Integer, default=0)
    away_points: Mapped[int] = mapped_column(Integer, default=0)


class PlayerGameLine(Base):
    """One player's box score line in one game, as the source gives it."""

    __tablename__ = "player_game_line"

    game_id: Mapped[int] = mapped_column(
        ForeignKey("game.id", ondelete="CASCADE"), primary_key=True
    )
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id"), primary_key=True)
    pro_team_id: Mapped[int] = mapped_column(ForeignKey("pro_team.id"))
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)

    __table_args__ = (Index("ix_player_game_line_player_id", "player_id"),)


class TeamGameLine(Base):
    """One team's totals in one game."""

    __tablename__ = "team_game_line"

    game_id: Mapped[int] = mapped_column(
        ForeignKey("game.id", ondelete="CASCADE"), primary_key=True
    )
    pro_team_id: Mapped[int] = mapped_column(ForeignKey("pro_team.id"), primary_key=True)
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
