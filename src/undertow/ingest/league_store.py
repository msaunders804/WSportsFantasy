"""Idempotent writes for any competition other than the PWHL.

Rows are found by `(competition_id, source_id)`, the source's own id as text; a new row takes
its primary key from the shared sequence (`data.scope.next_id`). The PWHL keeps its own store
(`ingest/store.py`), where the feed's integer is the primary key.
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from undertow.data.models import Competition, Game, GameSegment, ProTeam, RawSnapshot, Season
from undertow.data.scope import next_id


def ensure_competition(
    session: Session, slug: str, sport: str, name: str, timezone: str = "America/New_York"
) -> int:
    row = session.scalar(select(Competition).where(Competition.slug == slug))
    if row is None:
        row = Competition(slug=slug, sport=sport, name=name, timezone=timezone)
        session.add(row)
        session.flush()
    return row.id


def save_json_snapshot(
    session: Session, source: str, url: str, payload: dict | list, fetched_at: datetime
) -> bool:
    """Keep what a source gave us, unless it is identical to the last copy for the same URL.
    Returns whether it was new."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    latest = session.scalar(
        select(RawSnapshot.content_hash)
        .where(RawSnapshot.url == url)
        .order_by(RawSnapshot.fetched_at.desc(), RawSnapshot.id.desc())
        .limit(1)
    )
    if latest == digest:
        return False
    session.add(
        RawSnapshot(
            source=source, url=url, fetched_at=fetched_at, content_hash=digest, payload=payload
        )
    )
    session.flush()
    return True


def upsert_season(
    session: Session,
    competition_id: int,
    source_id: str,
    name: str,
    is_current: bool,
    is_playoff: bool = False,
) -> int:
    row = session.scalar(
        select(Season).where(Season.competition_id == competition_id, Season.source_id == source_id)
    )
    if row is None:
        row = Season(id=next_id(session), competition_id=competition_id, source_id=source_id)
        session.add(row)
    row.name, row.is_playoff, row.is_current = name, is_playoff, is_current
    session.flush()
    return row.id


@dataclass(frozen=True)
class TeamIn:
    source_id: str
    name: str
    code: str
    city: str = ""
    nickname: str = ""
    conference: str | None = None
    logo_url: str = ""


def upsert_team(session: Session, competition_id: int, team: TeamIn) -> int:
    row = session.scalar(
        select(ProTeam).where(
            ProTeam.competition_id == competition_id, ProTeam.source_id == team.source_id
        )
    )
    if row is None:
        row = ProTeam(id=next_id(session), competition_id=competition_id, source_id=team.source_id)
        session.add(row)
    row.name, row.code, row.city = team.name, team.code, team.city
    row.nickname, row.conference, row.logo_url = team.nickname, team.conference, team.logo_url
    session.flush()
    return row.id


@dataclass(frozen=True)
class MatchIn:
    """One match as a league's site gives it, before our ids are known."""

    source_id: str
    id_is_stable: bool  # False for a placeholder such as "first-serve"
    home_slug: str  # the source's own key for the team
    home_name: str
    away_slug: str
    away_name: str
    start_utc: datetime
    status: str  # scheduled / live / final
    home_sets: int = 0
    away_sets: int = 0
    sets: tuple[tuple[int, int], ...] = ()  # (home points, away points) per set played
    venue: str = ""
    city: str = ""
    label: str = ""  # a special event's name, when the league gives one
    postseason: bool = False


@dataclass(frozen=True)
class GameIn:
    source_id: str
    home_team_id: int
    away_team_id: int
    start_utc: datetime
    status: str  # scheduled / live / final
    home_score: int = 0
    away_score: int = 0
    venue_name: str = ""
    venue_location: str = ""
    notes: str = ""
    # (home points, away points) for each set or quarter played, in order.
    segments: list[tuple[int, int]] = field(default_factory=list)
    # False when the source has not given this game its real id yet (see `upsert_game`).
    id_is_stable: bool = True


def upsert_game(
    session: Session,
    competition_id: int,
    season_id: int,
    game: GameIn,
    now: datetime | None = None,
) -> int:
    """Create or update one game and its segment scores.

    A source can list a game under a placeholder id before giving it its real one. So a game
    not found by id is looked for by season, teams and start time before a new row is made, and
    a row found that way takes the id once it is a stable one. Without this the same game would
    appear twice.
    """
    now = now or datetime.now(UTC)
    row = session.scalar(
        select(Game).where(Game.competition_id == competition_id, Game.source_id == game.source_id)
    )
    if row is None:
        row = session.scalar(
            select(Game).where(
                Game.competition_id == competition_id,
                Game.season_id == season_id,
                Game.home_team_id == game.home_team_id,
                Game.away_team_id == game.away_team_id,
                Game.start_utc == game.start_utc,
            )
        )
        if row is not None and game.id_is_stable:
            row.source_id = game.source_id
    if row is None:
        row = Game(id=next_id(session), competition_id=competition_id, source_id=game.source_id)
        session.add(row)
    row.season_id = season_id
    row.home_team_id, row.away_team_id = game.home_team_id, game.away_team_id
    row.start_utc, row.status, row.status_text = game.start_utc, game.status, ""
    row.home_score, row.away_score = game.home_score, game.away_score
    row.venue_name, row.venue_location, row.notes = (
        game.venue_name[:200],
        game.venue_location[:200],
        game.notes,
    )
    if game.status == "final" and row.final_at is None:
        row.final_at = now
    if game.status != "final":
        row.final_at = None
    session.flush()
    session.execute(delete(GameSegment).where(GameSegment.game_id == row.id))
    session.add_all(
        GameSegment(game_id=row.id, number=i, home_points=home, away_points=away)
        for i, (home, away) in enumerate(game.segments, start=1)
    )
    session.flush()
    return row.id
