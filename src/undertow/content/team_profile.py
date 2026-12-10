"""One team's season in numbers and plain sentences, for the public team page.

Everything here is worked out from finished games in the database. The sentences are templates
filled from the numbers (like `storylines.py`): nothing is written by a language model, and a
sentence only appears when its number supports it. A measure counts as a strength when the team
is in the top third of the league for it and as something to work on in the bottom third.

Early in a season every team has played a game or two, so ranks swing wildly; `TeamProfile.early`
is set until `EARLY_GAMES` and the page says so.
"""

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from undertow.data.models.competition import PWHL_ID
from undertow.predict.standings import TeamLine, rank, table

EASTERN = ZoneInfo("America/New_York")
EARLY_GAMES = 5
RECENT = 5
NEXT = 3
SCORERS = 5


@dataclass(frozen=True)
class Club:
    id: int
    code: str
    name: str
    city: str
    conference: str

    @property
    def short(self) -> str:
        return self.city or self.name

    @property
    def slug(self) -> str:
        return self.code.lower()


@dataclass
class Totals:
    gp: int = 0
    shots_for: int = 0
    shots_against: int = 0
    goals: int = 0  # skater goals: leaves out the shootout-winner goal
    pp_goals: int = 0
    pim: int = 0
    saves: int = 0
    faced: int = 0


@dataclass(frozen=True)
class Measure:
    key: str
    label: str
    value: str
    place: int  # 1 = best in the league for this measure
    of: int
    tip: str
    tied: int = 1  # teams sharing this place, this one included
    empty: bool = False  # nothing counted yet for a measure where more is better (no goals, say)

    @property
    def standing(self) -> str:
        """good / middle / poor by thirds of the league. A place shared by so many teams that
        the tie runs past the top third is not "good", and neither is a zero: before anyone has
        a power-play goal, every team is tied for first on 0.00."""
        if not self.empty and self.place + self.tied - 1 <= self.of / 3:
            return "good"
        return "poor" if self.place > 2 * self.of / 3 else "middle"


@dataclass(frozen=True)
class PlayedGame:
    game_id: int
    day: date
    home: bool
    opponent: Club
    goals_for: int
    goals_against: int
    kind: str  # REG / OT / SO

    @property
    def won(self) -> bool:
        return self.goals_for > self.goals_against

    @property
    def label(self) -> str:
        extra = {"OT": " in overtime", "SO": " in a shootout"}.get(self.kind, "")
        return f"{'Won' if self.won else 'Lost'} {self.goals_for}-{self.goals_against}{extra}"


@dataclass(frozen=True)
class NextGame:
    game_id: int
    start_utc: datetime
    home: bool
    opponent: Club


@dataclass(frozen=True)
class Scorer:
    player_id: int
    name: str
    position: str
    gp: int
    goals: int
    assists: int
    shots: int

    @property
    def points(self) -> int:
        return self.goals + self.assists


@dataclass(frozen=True)
class TeamProfile:
    club: Club
    line: TeamLine
    conference_place: int
    conference_size: int
    league_place: int
    league_size: int
    headline: str
    summary: str
    working: tuple[str, ...]
    to_work_on: tuple[str, ...]
    measures: tuple[Measure, ...]
    scorers: tuple[Scorer, ...]
    recent: tuple[PlayedGame, ...]  # newest first
    upcoming: tuple[NextGame, ...]
    early: bool


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def count(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def clubs(session: Session) -> dict[int, Club]:
    rows = session.execute(
        text(
            "SELECT id, code, name, city, conference FROM pro_team "
            f"WHERE competition_id = {PWHL_ID}"
        )
    )
    return {r.id: Club(r.id, r.code, r.name, r.city or "", r.conference or "") for r in rows}


def season_clubs(session: Session, season_id: int) -> list[Club]:
    """The teams on this season's schedule, by conference then name."""
    ids = set(
        session.execute(
            text(
                "SELECT home_team_id FROM game WHERE season_id = :s "
                "UNION SELECT away_team_id FROM game WHERE season_id = :s"
            ),
            {"s": season_id},
        ).scalars()
    )
    return sorted(
        (c for c in clubs(session).values() if c.id in ids), key=lambda c: (c.conference, c.name)
    )


_GAMES = text(
    """
    SELECT id, start_utc, status, home_team_id, away_team_id, home_goals, away_goals, result_type
    FROM game WHERE season_id = :s ORDER BY start_utc, id
    """
)
_SKATER_TOTALS = text(
    """
    SELECT s.game_id, s.team_id, sum(s.shots) AS shots, sum(s.goals) AS goals,
           sum(s.pp_goals) AS pp_goals, sum(s.penalty_minutes) AS pim
    FROM skater_game_stats s JOIN game g ON g.id = s.game_id
    WHERE g.season_id = :s AND g.status = 'final'
    GROUP BY s.game_id, s.team_id
    """
)
_GOALIE_TOTALS = text(
    """
    SELECT s.team_id, sum(s.saves) AS saves, sum(s.shots_against) AS faced
    FROM goalie_game_stats s JOIN game g ON g.id = s.game_id
    WHERE g.season_id = :s AND g.status = 'final'
    GROUP BY s.team_id
    """
)
_SCORERS = text(
    """
    SELECT p.id, p.first_name || ' ' || p.last_name AS name, p.position,
           count(*) AS gp, sum(s.goals) AS goals, sum(s.assists) AS assists, sum(s.shots) AS shots
    FROM skater_game_stats s
    JOIN game g ON g.id = s.game_id
    JOIN player p ON p.id = s.player_id
    WHERE g.season_id = :s AND g.status = 'final' AND s.team_id = :t
    GROUP BY p.id
    ORDER BY sum(s.goals) + sum(s.assists) DESC, sum(s.goals) DESC, sum(s.shots) DESC, name
    LIMIT :n
    """
)


def team_totals(session: Session, season_id: int) -> dict[int, Totals]:
    """Box-score totals per team. A game counts only when both teams' box scores are stored."""
    by_game: dict[int, list] = {}
    for r in session.execute(_SKATER_TOTALS, {"s": season_id}):
        by_game.setdefault(r.game_id, []).append(r)
    totals: dict[int, Totals] = {}
    for rows in by_game.values():
        if len(rows) != 2:
            continue
        for mine, theirs in ((rows[0], rows[1]), (rows[1], rows[0])):
            t = totals.setdefault(mine.team_id, Totals())
            t.gp += 1
            t.shots_for += mine.shots
            t.shots_against += theirs.shots
            t.goals += mine.goals
            t.pp_goals += mine.pp_goals
            t.pim += mine.pim
    for r in session.execute(_GOALIE_TOTALS, {"s": season_id}):
        if r.team_id in totals:
            totals[r.team_id].saves = r.saves
            totals[r.team_id].faced = r.faced
    return totals


# key, label, value from totals, higher is better, how to show it, tip
_MEASURES = (
    ("shots_for", "Shots a game", lambda t: t.shots_for / t.gp, True, "{:.1f}",
     "Shots on goal: shots that would go in if the goalie didn't stop them."),
    ("shots_against", "Shots allowed a game", lambda t: t.shots_against / t.gp, False, "{:.1f}",
     "How many shots on goal opponents get. Fewer is better."),
    ("shooting", "Shots that go in", lambda t: 100 * t.goals / max(t.shots_for, 1), True, "{:.1f}%",
     "The share of the team's shots on goal that became goals. It swings a lot over a few games."),
    ("saves", "Shots stopped", lambda t: 100 * t.saves / max(t.faced, 1), True, "{:.1f}%",
     "Save percentage: the share of shots on goal the team's goalies stopped."),
    ("power_play", "Power-play goals a game", lambda t: t.pp_goals / t.gp, True, "{:.2f}",
     "Goals scored while the other team had a player in the penalty box."),
    ("discipline", "Penalty minutes a game", lambda t: t.pim / t.gp, False, "{:.1f}",
     "Time spent in the penalty box. Fewer is better."),
)  # fmt: skip


def measures_for(team_id: int, totals: dict[int, Totals]) -> tuple[Measure, ...]:
    played = {t: v for t, v in totals.items() if v.gp > 0}
    if team_id not in played:
        return ()
    out = []
    for key, label, value, higher, fmt, tip in _MEASURES:
        mine = value(played[team_id])
        better = sum(1 for v in played.values() if (value(v) > mine if higher else value(v) < mine))
        tied = sum(1 for v in played.values() if value(v) == mine)
        out.append(
            Measure(
                key, label, fmt.format(mine), better + 1, len(played), tip,
                tied=tied, empty=higher and mine == 0,
            )
        )  # fmt: skip
    return tuple(out)


_WORKING = {
    "shots_for": "They get pucks to the net: {v} shots a game, {place} in the league.",
    "shots_against": "They give opponents very little: {v} shots against a game, {place} fewest.",
    "shooting": "The finishing is there: {v} of their shots have gone in ({place}). "
    "Hot shooting tends to cool off, so enjoy it while it lasts.",
    "saves": "The goaltending has been a wall: {v} of shots stopped, {place} in the league.",
    "power_play": "The power play is paying off: {v} goals a game with the extra skater ({place}).",
    "discipline": "They stay out of the penalty box: {v} penalty minutes a game, {place} fewest.",
}
_TO_WORK_ON = {
    "shots_for": "Get more pucks to the net. {v} shots a game is {place} of {of}.",
    "shots_against": "Tighten up in their own end. They allow {v} shots a game, {place} of {of}.",
    "shooting": "Find the finish. Only {v} of their shots have gone in ({place} of {of}). "
    "That usually comes around if the shots keep coming.",
    "saves": "Keep more out. {v} of shots stopped is {place} of {of}.",
    "power_play": "Cash in with the extra skater: {v} power-play goals a game is {place} of {of}.",
    "discipline": "Stay out of the penalty box. {v} penalty minutes a game is {place} of {of}.",
}


def narrative(measures: tuple[Measure, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(what is working, what to work on), at most two of each, the most extreme first."""
    good = sorted((m for m in measures if m.standing == "good"), key=lambda m: m.place)
    poor = sorted((m for m in measures if m.standing == "poor"), key=lambda m: -m.place)

    def fill(templates: dict[str, str], m: Measure) -> str:
        return templates[m.key].format(v=m.value, place=ordinal(m.place), of=m.of)

    return (
        tuple(fill(_WORKING, m) for m in good[:2]),
        tuple(fill(_TO_WORK_ON, m) for m in poor[:2]),
    )


def headline_for(line: TeamLine, totals: Totals | None) -> str:
    if line.gp == 0:
        return "The season starts soon."
    outshooting = totals is not None and totals.shots_for > totals.shots_against
    outshot = totals is not None and totals.shots_for < totals.shots_against
    if line.points_pct >= 0.6:
        return "Winning, but living dangerously." if outshot else "Winning, and earning it."
    if line.points_pct <= 0.4:
        return "Better than the record says." if outshooting else "Still searching for answers."
    return "Right in the mix."


def summary_for(club: Club, line: TeamLine, place: int, totals: Totals | None) -> str:
    if line.gp == 0:
        return f"{club.short} have not played yet this season."
    losses = line.reg_losses + line.ot_losses
    text_ = (
        f"{club.short} have {count(line.wins, 'win')} and {count(losses, 'loss', 'losses')} "
        f"({count(line.points, 'point')} from {count(line.gp, 'game')}), "
        f"{ordinal(place)} in the {club.conference or 'league'}."
    )
    if line.ot_losses:
        text_ += f" {count(line.ot_losses, 'loss', 'losses')} came after regulation."
    if totals and totals.gp:
        sf, sa = totals.shots_for, totals.shots_against
        verb = (
            "outshot opponents" if sf > sa else "been outshot" if sf < sa else "matched opponents"
        )
        text_ += (
            f" They have {verb} {max(sf, sa)}-{min(sf, sa)} and scored {line.goals_for} "
            f"while allowing {line.goals_against}."
        )
    return text_


def build(session: Session, season_id: int, team_id: int) -> TeamProfile | None:
    """The team's page for this season, or None if the team is not on the season's schedule."""
    everyone = clubs(session)
    games = session.execute(_GAMES, {"s": season_id}).all()
    in_season = sorted({t for g in games for t in (g.home_team_id, g.away_team_id)})
    if team_id not in in_season or team_id not in everyone:
        return None
    club = everyone[team_id]
    finals = [g for g in games if g.status == "final"]
    results = [
        (g.home_team_id, g.away_team_id, g.home_goals, g.away_goals, g.result_type or "REG")
        for g in finals
    ]
    lines = table(in_season, results)
    same_conference = [t for t in in_season if everyone[t].conference == club.conference]
    totals = team_totals(session, season_id)
    mine = totals.get(team_id)
    measures = measures_for(team_id, totals)
    working, to_work_on = narrative(measures)

    def side(g) -> tuple[bool, Club, int, int]:
        home = g.home_team_id == team_id
        other = everyone[g.away_team_id if home else g.home_team_id]
        return (
            home,
            other,
            (g.home_goals if home else g.away_goals),
            (g.away_goals if home else g.home_goals),
        )

    recent, coming = [], []
    for g in games:
        if team_id not in (g.home_team_id, g.away_team_id):
            continue
        home, other, gf, ga = side(g)
        if g.status == "final":
            day = g.start_utc.astimezone(EASTERN).date()
            recent.append(PlayedGame(g.id, day, home, other, gf, ga, g.result_type or "REG"))
        elif g.status == "scheduled":
            coming.append(NextGame(g.id, g.start_utc, home, other))
    scorers = tuple(
        Scorer(r.id, r.name, r.position or "", r.gp, r.goals, r.assists, r.shots)
        for r in session.execute(_SCORERS, {"s": season_id, "t": team_id, "n": SCORERS})
    )
    conference_place = rank(same_conference, lines, results).index(team_id) + 1
    line = lines[team_id]
    return TeamProfile(
        club=club,
        line=line,
        conference_place=conference_place,
        conference_size=len(same_conference),
        league_place=rank(in_season, lines, results).index(team_id) + 1,
        league_size=len(in_season),
        headline=headline_for(line, mine),
        summary=summary_for(club, line, conference_place, mine),
        working=working,
        to_work_on=to_work_on,
        measures=measures,
        scorers=scorers,
        recent=tuple(recent[::-1][:RECENT]),
        upcoming=tuple(coming[:NEXT]),
        early=line.gp < EARLY_GAMES,
    )
