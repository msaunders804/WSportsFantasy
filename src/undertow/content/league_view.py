"""What a league's basic pages show: matches, standings and teams, read from the shared tables.

Works for any competition that keeps its scores in `game` and `game_segment`. The PWHL has its
own, richer pages (`game_review`, `team_profile`) and does not use this.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from undertow.content import league_standings
from undertow.data.models import Game, GameSegment, ProTeam, Season

UPCOMING_DAYS = 14
OPENING_DAYS = 7  # shown from the next match on, when nothing is within two weeks
RESULTS_SHOWN = 30


@dataclass(frozen=True)
class Team:
    id: int
    code: str
    name: str  # LOVB Atlanta
    short: str  # Atlanta
    conference: str

    @property
    def slug(self) -> str:
        return self.code.lower()


@dataclass(frozen=True)
class Match:
    id: int
    start_utc: datetime
    status: str
    home: Team
    away: Team
    home_score: int
    away_score: int
    segments: tuple[tuple[int, int], ...]  # (home points, away points)
    venue: str
    location: str
    label: str
    day: date
    time: str  # "7:00 PM ET"

    @property
    def final(self) -> bool:
        return self.status == "final"

    @property
    def live(self) -> bool:
        return self.status == "live"

    @property
    def winner(self) -> Team | None:
        if not self.final or self.home_score == self.away_score:
            return None
        return self.home if self.home_score > self.away_score else self.away

    @property
    def loser(self) -> Team | None:
        won = self.winner
        return None if won is None else (self.away if won.id == self.home.id else self.home)

    @property
    def headline(self) -> str:
        """Plain words for a finished match: "Austin beat Nebraska 3-2"."""
        won, lost = self.winner, self.loser
        if won is None:
            return f"{self.away.short} at {self.home.short}"
        high, low = max(self.home_score, self.away_score), min(self.home_score, self.away_score)
        return f"{won.short} beat {lost.short} {high}-{low}"


@dataclass(frozen=True)
class DayGroup:
    day: date
    label: str
    matches: list[Match]


@dataclass(frozen=True)
class StandingRow:
    team: Team
    row: league_standings.Row


@dataclass(frozen=True)
class LeagueData:
    """One read of a league's current season, enough for every basic page."""

    season_name: str
    teams: dict[int, Team]
    matches: list[Match]  # every match of the season, earliest first

    def upcoming(self, now: datetime, days: int = UPCOMING_DAYS) -> list[DayGroup]:
        """What is on in the next two weeks. When nothing is (the season has not started, or a
        long break), the first week of what comes next, so the page is never empty."""
        ahead = [m for m in self.matches if not m.final and m.start_utc >= now - timedelta(hours=5)]
        end = now + timedelta(days=days)
        rows = [m for m in ahead if m.start_utc <= end]
        if not rows and ahead:
            first = min(m.start_utc for m in ahead)
            rows = [m for m in ahead if m.start_utc <= first + timedelta(days=OPENING_DAYS)]
        return _by_day(rows)

    def results(self, limit: int = RESULTS_SHOWN) -> list[DayGroup]:
        rows = [m for m in self.matches if m.final]
        return _by_day(sorted(rows, key=lambda m: m.start_utc, reverse=True)[:limit])

    def standings(self) -> dict[str, list[StandingRow]]:
        """Conference name to its teams, best first. One group, "League", without conferences."""
        results = [
            league_standings.Result(m.home.id, m.away.id, m.home_score, m.away_score, m.segments)
            for m in self.matches
            if m.final
        ]
        # Every match counts towards a team's record, whichever conference the opponent is in;
        # only the ranking is done conference by conference.
        records = league_standings.tally(sorted(self.teams), results)
        out: dict[str, list[StandingRow]] = {}
        for conference in sorted({t.conference for t in self.teams.values()}):
            members = sorted(
                (t for t in self.teams.values() if t.conference == conference),
                key=lambda t: t.short,
            )
            ranked = league_standings.order([records[t.id] for t in members])
            out[conference or "League"] = [StandingRow(self.teams[r.team_id], r) for r in ranked]
        return out

    def team(self, code: str) -> Team | None:
        return next((t for t in self.teams.values() if t.slug == code.lower()), None)

    def for_team(self, team: Team) -> list[Match]:
        return [m for m in self.matches if team.id in (m.home.id, m.away.id)]

    def match(self, game_id: int) -> Match | None:
        return next((m for m in self.matches if m.id == game_id), None)


def _by_day(matches: list[Match]) -> list[DayGroup]:
    groups: list[DayGroup] = []
    for m in matches:
        if not groups or groups[-1].day != m.day:
            groups.append(DayGroup(m.day, f"{m.day:%A, %B} {m.day.day}", []))
        groups[-1].matches.append(m)
    return groups


def _time_text(local: datetime) -> str:
    return f"{local:%I:%M %p}".lstrip("0") + f" {local:%Z}".replace("EST", "ET").replace(
        "EDT", "ET"
    )


def load(session: Session, competition_id: int, timezone: str) -> LeagueData | None:
    """The competition's current regular season, or None before any schedule is stored."""
    season = session.scalar(
        select(Season)
        .where(
            Season.competition_id == competition_id,
            Season.is_current,
            Season.is_playoff.is_(False),
        )
        .order_by(Season.id.desc())
        .limit(1)
    )
    if season is None:
        return None
    zone = ZoneInfo(timezone)
    games = list(
        session.scalars(
            select(Game)
            .where(Game.competition_id == competition_id, Game.season_id == season.id)
            .order_by(Game.start_utc, Game.id)
        )
    )
    team_ids = {g.home_team_id for g in games} | {g.away_team_id for g in games}
    teams = {
        t.id: Team(t.id, t.code, t.name, t.city or t.name, t.conference or "")
        for t in session.scalars(
            select(ProTeam).where(
                ProTeam.competition_id == competition_id, ProTeam.id.in_(team_ids)
            )
        )
    }
    segments: dict[int, list[tuple[int, int]]] = {}
    for s in session.scalars(
        select(GameSegment)
        .where(GameSegment.game_id.in_([g.id for g in games]))
        .order_by(GameSegment.game_id, GameSegment.number)
    ):
        segments.setdefault(s.game_id, []).append((s.home_points, s.away_points))
    matches = []
    for g in games:
        local = g.start_utc.astimezone(zone)
        matches.append(
            Match(
                id=g.id,
                start_utc=g.start_utc.astimezone(UTC),
                status=g.status,
                home=teams[g.home_team_id],
                away=teams[g.away_team_id],
                home_score=g.home_score,
                away_score=g.away_score,
                segments=tuple(segments.get(g.id, ())),
                venue=g.venue_name,
                location=g.venue_location,
                label=g.notes,
                day=local.date(),
                time=_time_text(local),
            )
        )
    return LeagueData(season_name=season.name, teams=teams, matches=matches)
