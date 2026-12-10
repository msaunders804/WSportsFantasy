"""The record book: single-game PWHL regular-season records, and the games that broke them.

Worked out from the box scores in the database, oldest game first, so every record carries its
whole history: who set it, who tied it, and what it replaced. Nothing is typed in by hand and
nothing is taken from the league's own record pages, so every claim here means "in our records":
every regular-season game back to the league's first season. Playoff and preseason games are
not counted.

`build` is pure. `load` reads the database and caches the result for a few minutes. A record is
only ever claimed when the history is complete (`RecordBook.complete`): every regular season on
file has its games, and every finished game has its box score.

Goals leave out the extra goal the league awards the winner of a shootout.
"""

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from undertow.data.models.competition import PWHL_ID

EASTERN = ZoneInfo("America/New_York")
CACHE_SECONDS = 300
# A record "broken" in the league's first weeks is just the first time something happened. An
# event only counts as news once this many regular-season games came before it.
MIN_EARLIER_GAMES = 60
ALERT_DAYS = 5  # how long a broken record stays in the site-wide banner
RECENT_DAYS = 21  # how long it stays in the "just broken" list on the records page

SCOPE = "PWHL regular-season"
TIP = (
    "Based on every PWHL regular-season game in our records, back to the league's first "
    "season. Playoff and preseason games are not counted."
)


@dataclass(frozen=True)
class RecordDef:
    key: str
    kind: str  # team / game / skater / goalie
    title: str  # the line in the record book
    unit: str
    what: str  # "{holder} scored {value} goals against {opponent}"
    most: str  # "the most by one team in a {scope} game"
    also: str  # how it reads as a second record from the same game
    holders: str  # what several holders are called: "teams", "players"


DEFS = (
    RecordDef(
        "team_goals", "team", "Most goals by a team in a game", "goals",
        "{holder} scored {value} goals against {opponent}",
        "the most by one team in a {scope} game",
        "the most goals by one team", "teams",
    ),
    RecordDef(
        "margin", "team", "Biggest win", "goals",
        "{holder} beat {opponent} by {value} goals",
        "the biggest win in a {scope} game",
        "the biggest win ({value} goals)", "teams",
    ),
    RecordDef(
        "combined_goals", "game", "Most goals in a game, both teams", "goals",
        "{holder} and {opponent} combined for {value} goals",
        "the most in a {scope} game",
        "the highest-scoring game ({value} goals)", "games",
    ),
    RecordDef(
        "team_shots", "team", "Most shots on goal by a team in a game", "shots",
        "{holder} put {value} shots on goal against {opponent}",
        "the most by one team in a {scope} game",
        "the most shots on goal by one team ({value})", "teams",
    ),
    RecordDef(
        "points", "skater", "Most points by a player in a game", "points",
        "{holder} had {value} points ({detail})",
        "the most by one player in a {scope} game",
        "", "players",
    ),
    RecordDef(
        "goals", "skater", "Most goals by a player in a game", "goals",
        "{holder} scored {value} goals",
        "the most by one player in a {scope} game",
        "", "players",
    ),
    RecordDef(
        "assists", "skater", "Most assists by a player in a game", "assists",
        "{holder} had {value} assists",
        "the most by one player in a {scope} game",
        "", "players",
    ),
    RecordDef(
        "shots", "skater", "Most shots on goal by a player in a game", "shots",
        "{holder} had {value} shots on goal",
        "the most by one player in a {scope} game",
        "", "players",
    ),
    RecordDef(
        "saves", "goalie", "Most saves by a goalie in a game", "saves",
        "{holder} made {value} saves",
        "the most by one goalie in a {scope} game",
        "", "goalies",
    ),
)  # fmt: skip
BY_KEY = {d.key: d for d in DEFS}
ORDER = {d.key: i for i, d in enumerate(DEFS)}


@dataclass(frozen=True)
class Mark:
    """One performance: a value somebody put up in one game."""

    key: str
    value: int
    game_id: int
    start_utc: datetime
    holder: str  # team short name, or the player's name
    team_id: int
    team_code: str
    opponent: str
    opponent_code: str
    player_id: int | None = None
    detail: str = ""  # "3 goals, 2 assists"

    @property
    def day(self) -> date:
        return self.start_utc.astimezone(EASTERN).date()

    @property
    def day_text(self) -> str:
        return f"{self.day:%B} {self.day.day}, {self.day.year}"

    @property
    def month_text(self) -> str:
        return f"{self.day:%B %Y}"


@dataclass(frozen=True)
class RecordEvent:
    """A game in which a record was broken or tied."""

    mark: Mark
    broke: bool  # False: tied
    old_value: int | None  # None: the first time it was ever set
    old_holders: tuple[Mark, ...]  # who held it going into the game
    earlier_games: int  # regular-season games played before this one
    same_game: int = 1  # performances that reached the mark in this game (two players can)

    @property
    def definition(self) -> RecordDef:
        return BY_KEY[self.mark.key]

    @property
    def is_news(self) -> bool:
        return self.earlier_games >= MIN_EARLIER_GAMES

    @property
    def id(self) -> str:
        return f"{self.mark.key}-{self.mark.game_id}-{self.mark.player_id or self.mark.team_id}"


@dataclass(frozen=True)
class RecordLine:
    """One line of the record book as it stands today."""

    definition: RecordDef
    value: int
    holders: tuple[Mark, ...]  # everyone who shares it, the first to do it first
    old_value: int | None  # the record before this one
    old_holders: tuple[Mark, ...]


@dataclass(frozen=True)
class RecordBook:
    complete: bool = False
    lines: tuple[RecordLine, ...] = ()
    events: tuple[RecordEvent, ...] = ()  # every break and tie, oldest first
    games: int = 0
    first_day: date | None = None
    last_day: date | None = None
    by_game: dict[int, tuple[RecordEvent, ...]] = field(default_factory=dict)

    def for_game(self, game_id: int) -> tuple[RecordEvent, ...]:
        """The newsworthy breaks and ties from one game. Empty unless the history is complete."""
        if not self.complete:
            return ()
        return tuple(e for e in self.by_game.get(game_id, ()) if e.is_news)

    def broken_since(self, now: datetime, days: int) -> tuple[RecordEvent, ...]:
        """Records broken (not tied) in the last `days`, newest first, biggest record first."""
        if not self.complete:
            return ()
        since = now - timedelta(days=days)
        found = [e for e in self.events if e.broke and e.is_news and e.mark.start_utc >= since]
        found.sort(key=lambda e: (-e.mark.start_utc.timestamp(), ORDER[e.mark.key]))
        return tuple(found)


def build(marks: list[Mark], game_order: list[int], complete: bool = True) -> RecordBook:
    """`marks`: every performance worth considering, any order. `game_order`: every finished
    regular-season game id, oldest first. Pure."""
    position = {game_id: i for i, game_id in enumerate(game_order)}
    by_key: dict[str, dict[int, list[Mark]]] = {}
    for m in marks:
        if m.value > 0 and m.game_id in position:
            by_key.setdefault(m.key, {}).setdefault(m.game_id, []).append(m)

    lines: list[RecordLine] = []
    events: list[RecordEvent] = []
    for definition in DEFS:
        best: int | None = None
        holders: list[Mark] = []
        old_value: int | None = None
        old_holders: tuple[Mark, ...] = ()
        games = by_key.get(definition.key, {})
        for game_id in sorted(games, key=position.__getitem__):
            top = max(m.value for m in games[game_id])
            if best is not None and top < best:
                continue
            tops = sorted((m for m in games[game_id] if m.value == top), key=lambda m: m.holder)
            before = tuple(holders)
            broke = best is None or top > best
            for m in tops:
                events.append(RecordEvent(m, broke, best, before, position[game_id], len(tops)))
            if broke:
                old_value, old_holders = best, before
                best, holders = top, list(tops)
            else:
                holders.extend(tops)
        if best is not None:
            lines.append(RecordLine(definition, best, tuple(holders), old_value, old_holders))

    events.sort(key=lambda e: (position[e.mark.game_id], ORDER[e.mark.key], e.mark.holder))
    by_game: dict[int, list[RecordEvent]] = {}
    for e in events:
        by_game.setdefault(e.mark.game_id, []).append(e)
    days = sorted(m.day for m in marks if m.game_id in position)
    return RecordBook(
        complete=complete,
        lines=tuple(lines),
        events=tuple(events),
        games=len(game_order),
        first_day=days[0] if days else None,
        last_day=days[-1] if days else None,
        by_game={g: tuple(found) for g, found in by_game.items()},
    )


# ---- sentences ----


def _count(n: int, noun: str) -> str:
    return f"{n} {noun if n != 1 else noun.removesuffix('s')}"


def what(event: RecordEvent) -> str:
    m, d = event.mark, event.definition
    text_ = d.what.format(holder=m.holder, value=m.value, opponent=m.opponent, detail=m.detail)
    return re.sub(r"\b1 (goal|assist|point|save|shot)s\b", r"1 \1", text_)


def old_record(event: RecordEvent) -> str:
    """ "The old record was 8, set by Montréal in May 2025." Empty for a first-ever mark."""
    if event.old_value is None or not event.old_holders:
        return ""
    old = event.old_holders
    if len(old) == 1:
        who = f"set by {old[0].holder} in {old[0].month_text}"
    elif event.definition.kind == "game":
        who = f"reached {len(old)} times"
    else:
        names = {m.holder for m in old}
        who = f"shared by {_count(len(names), event.definition.holders)}"
        if len(names) == 1:
            who = f"set by {old[0].holder}, {len(old)} times"
    return f"The old record was {event.old_value}, {who}."


def sentence(event: RecordEvent) -> str:
    """The whole claim in plain words, as it was true on the night."""
    d = event.definition
    if event.broke:
        most = d.most.format(scope=SCOPE)
        return " ".join(x for x in (f"{what(event)}, {most}.", old_record(event)) if x)
    # Every earlier performance counts, including the same team or player doing it twice.
    done = len(event.old_holders) + event.same_game
    shared = f" It has now been done {done} times." if event.old_holders else ""
    return f"{what(event)}, tying the {SCOPE} record.{shared}"


def also(events: list[RecordEvent]) -> str:
    """One sentence for the other team records from the same game."""
    parts = [e.definition.also.format(value=e.mark.value) for e in events if e.definition.also]
    if not parts:
        return ""
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"It was also {joined} on record."


def headline(event: RecordEvent) -> str:
    """A short line for a banner or a social post."""
    return f"{what(event)}, {event.definition.most.format(scope='PWHL')}."


# ---- loading ----

_SEASONS = text(
    f"SELECT id FROM season WHERE competition_id = {PWHL_ID} AND NOT is_playoff "
    "AND name ILIKE '%regular season%' ORDER BY id"
)
_GAMES = text(
    """
    SELECT g.id, g.season_id, g.start_utc, g.status, g.result_type, g.home_goals, g.away_goals,
           g.home_team_id, g.away_team_id
    FROM game g WHERE g.season_id = ANY(:seasons) ORDER BY g.start_utc, g.id
    """
)
_TEAMS = text(f"SELECT id, code, name, city FROM pro_team WHERE competition_id = {PWHL_ID}")
_SKATERS = text(
    """
    SELECT s.game_id, s.player_id, s.team_id, s.goals, s.assists, s.shots,
           p.first_name || ' ' || p.last_name AS name
    FROM skater_game_stats s
    JOIN game g ON g.id = s.game_id
    JOIN player p ON p.id = s.player_id
    WHERE g.season_id = ANY(:seasons) AND g.status = 'final'
    """
)
_GOALIES = text(
    """
    SELECT s.game_id, s.player_id, s.team_id, s.saves,
           p.first_name || ' ' || p.last_name AS name
    FROM goalie_game_stats s
    JOIN game g ON g.id = s.game_id
    JOIN player p ON p.id = s.player_id
    WHERE g.season_id = ANY(:seasons) AND g.status = 'final' AND s.saves > 0
    """
)


def regular_season_ids(session: Session) -> list[int]:
    """Regular seasons, recognised by the feed's name as on the stats pages."""
    return list(session.execute(_SEASONS).scalars())


def read(session: Session) -> RecordBook:
    """Work the record book out from the database. Use `load` unless you need it fresh."""
    seasons = regular_season_ids(session)
    rows = session.execute(_GAMES, {"seasons": seasons}).all() if seasons else []
    finals = [g for g in rows if g.status == "final"]
    if not finals:
        return RecordBook()
    teams = {t.id: t for t in session.execute(_TEAMS)}
    skaters = session.execute(_SKATERS, {"seasons": seasons}).all()
    goalies = session.execute(_GOALIES, {"seasons": seasons}).all()

    # Complete: every regular season up to the latest one with games has games, and every
    # finished game has both teams' box scores.
    with_games = {g.season_id for g in rows}
    boxed: dict[int, set[int]] = {}
    for s in skaters:
        boxed.setdefault(s.game_id, set()).add(s.team_id)
    complete = all(s in with_games for s in seasons if s <= max(with_games)) and all(
        len(boxed.get(g.id, ())) == 2 for g in finals
    )

    def short(team_id: int) -> str:
        t = teams.get(team_id)
        return (t.city or t.name) if t else "?"

    def code(team_id: int) -> str:
        t = teams.get(team_id)
        return t.code if t else "?"

    game_of = {g.id: g for g in finals}
    marks: list[Mark] = []

    def add(key, value, g, team_id, name=None, player_id=None, detail=""):
        other = g.away_team_id if team_id == g.home_team_id else g.home_team_id
        marks.append(
            Mark(
                key=key, value=int(value or 0), game_id=g.id, start_utc=g.start_utc,
                holder=name or short(team_id), team_id=team_id, team_code=code(team_id),
                opponent=short(other), opponent_code=code(other),
                player_id=player_id, detail=detail,
            )
        )  # fmt: skip

    team_shots: dict[tuple[int, int], int] = {}
    for s in skaters:
        team_shots[(s.game_id, s.team_id)] = team_shots.get((s.game_id, s.team_id), 0) + s.shots
    for g in finals:
        home, away = g.home_goals or 0, g.away_goals or 0
        home_won = home > away
        if g.result_type == "SO":  # take off the goal awarded for winning the shootout
            home, away = (home - 1, away) if home_won else (home, away - 1)
        winner, loser = (
            (g.home_team_id, g.away_team_id) if home_won else (g.away_team_id, g.home_team_id)
        )
        add("team_goals", home, g, g.home_team_id)
        add("team_goals", away, g, g.away_team_id)
        add("margin", abs(home - away), g, winner)
        add("combined_goals", home + away, g, winner if home != away else loser)
        for team_id in (g.home_team_id, g.away_team_id):
            add("team_shots", team_shots.get((g.id, team_id), 0), g, team_id)
    for s in skaters:
        # The stat rows are read after the games: a game that went final in between is not in
        # `game_of` yet. Leave it for the next read.
        g = game_of.get(s.game_id)
        if g is None:
            continue
        detail = f"{_count(s.goals, 'goals')}, {_count(s.assists, 'assists')}"
        add("points", s.goals + s.assists, g, s.team_id, s.name.strip(), s.player_id, detail)
        add("goals", s.goals, g, s.team_id, s.name.strip(), s.player_id)
        add("assists", s.assists, g, s.team_id, s.name.strip(), s.player_id)
        add("shots", s.shots, g, s.team_id, s.name.strip(), s.player_id)
    for s in goalies:
        if s.game_id in game_of:
            add("saves", s.saves, game_of[s.game_id], s.team_id, s.name.strip(), s.player_id)
    return build(marks, [g.id for g in finals], complete)


_lock = threading.Lock()
_read_lock = threading.Lock()  # one rebuild at a time; the others wait and use its result
_cached: tuple[float, RecordBook] | None = None


def clear_cache() -> None:
    global _cached
    with _lock:
        _cached = None


def peek() -> tuple[RecordBook | None, bool]:
    """(the book in memory, whether it is still fresh), without touching the database. A stale
    book is still returned: a few minutes old is better than nothing while a new one is read."""
    with _lock:
        if _cached is None:
            return None, False
        return _cached[1], time.monotonic() <= _cached[0]


def cached() -> RecordBook | None:
    """The record book if a fresh copy is in memory, without touching the database."""
    book, fresh = peek()
    return book if fresh else None


def refresh(session: Session) -> RecordBook:
    """Read the book again and put it in the cache."""
    global _cached
    book = read(session)
    with _lock:
        _cached = (time.monotonic() + CACHE_SECONDS, book)
    return book


def load(session: Session) -> RecordBook:
    """The record book, cached for a few minutes. Callers that arrive while it is being
    rebuilt wait for that one rebuild and do not start their own."""
    book = cached()
    if book is not None:
        return book
    with _read_lock:
        return cached() or refresh(session)
