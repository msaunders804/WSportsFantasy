"""Game in Review: one finished game as a page-ready structure. No HTTP.

`build_review` is pure: facts in, review out. It runs the cross-checks first, leaves out any
section a check failed (or whose data is missing), then runs the storyline detectors on what
is left. `get_review` loads the facts from the database and caches the result for a few
minutes, the same way the stats pages do. `results` and `upcoming` feed the /games index.

There is no win-probability or playoff-odds section: no prediction was saved before these
games, and showing one worked out afterwards would not be honest.
"""

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from undertow.content import records, review_charts, storylines
from undertow.content.game_facts import (
    GameFacts,
    Goal,
    Goalie,
    NextMeeting,
    SeriesGame,
    Skater,
    Team,
    clock,
    load_facts,
    period_label,
    venue_name,
)
from undertow.content.review_checks import Checks, check
from undertow.content.review_config import CONFIG, ReviewConfig
from undertow.content.storylines import Storyline
from undertow.data.models import Game, ProTeam, Season, SkaterGameStats
from undertow.data.models.competition import PWHL_ID
from undertow.fantasy.season_calendar import EASTERN

log = logging.getLogger(__name__)

UNSETTLED_TTL_SECONDS = 60  # the record book was not ready: look again soon
RECENT_TTL_SECONDS = 300  # a game from the last few days can still be corrected
SETTLED_TTL_SECONDS = 3600
RECENT_DAYS = 3
CACHE_MAX_GAMES = 600
RESULTS_PER_PAGE = 12
UPCOMING_DAYS = 7
STALE_HOURS = 12  # an unfinished game older than this no longer holds its night back

RESULT_WORDS = {"OT": "in overtime", "SO": "in a shootout"}
RESULT_TAGS = {"OT": "OT", "SO": "SO"}


def eastern(moment: datetime) -> datetime:
    return moment.astimezone(EASTERN)


def day_text(moment: datetime, year: bool = True) -> str:
    """Saturday, December 5, 2026 (Eastern)."""
    local = eastern(moment)
    text = f"{local:%A}, {local:%B} {local.day}"
    return f"{text}, {local.year}" if year else text


def time_text(moment: datetime) -> str:
    """7:00 PM ET."""
    local = eastern(moment)
    return f"{local.hour % 12 or 12}:{local:%M} {'AM' if local.hour < 12 else 'PM'} ET"


@dataclass(frozen=True)
class TeamStats:
    team: Team
    goals: int
    shots: int | None
    shots_by_period: list[int] | None
    power_play: tuple[int, int] | None  # (goals, chances)
    faceoff_pct: int | None
    faceoff_wins: int
    hits: int
    blocks: int


@dataclass(frozen=True)
class Standout:
    name: str
    pos: str
    line: str  # "1 goal, 1 assist, 4 shots"


@dataclass(frozen=True)
class Series:
    games: list[SeriesGame]
    text: str  # "Vancouver leads the season series 1-0."
    next_meeting: NextMeeting | None
    next_text: str


@dataclass(frozen=True)
class GameReview:
    game_id: int
    season_name: str
    away: Team
    home: Team
    away_goals: int
    home_goals: int
    winner: Team
    result_type: str
    result_tag: str  # "", "OT" or "SO"
    headline: str
    start_utc: datetime
    day: str
    venue: str
    location: str
    attendance: int | None
    stars: list[tuple[str, str]]
    storylines: list[Storyline]
    more_storylines: list[Storyline]
    goals: list[Goal] | None  # None: scoring summary hidden or unavailable
    periods: list[tuple[str, list[Goal]]] | None
    shootout_text: str
    goalies: list[Goalie] | None
    team_stats: list[TeamStats] | None  # away then home
    period_labels: list[str]
    standouts: list[tuple[Team, list[Standout]]] | None
    series: Series | None
    flow: review_charts.FlowChart | None
    momentum: review_charts.Momentum | None
    territory: review_charts.Territory | None
    location_note: str  # says so when shot locations were corrected; else empty
    shot_map: review_charts.ShotMap | None
    box: list[tuple[Team, list[Skater]]] | None
    updated: str  # when the box score behind this page was last fetched
    problems: tuple[str, ...] = field(default_factory=tuple)

    @property
    def top_storyline(self) -> Storyline | None:
        return self.storylines[0] if self.storylines else None


def headline(facts: GameFacts) -> str:
    winner, loser = facts.winner, facts.loser
    text = (
        f"{winner.short} beat {loser.short} {facts.score_of(winner.id)}-{facts.score_of(loser.id)}"
    )
    how = RESULT_WORDS.get(facts.result_type)
    return f"{text} {how}" if how else text


def _standout_line(s: Skater) -> str:
    parts = []
    for count, noun in (
        (s.goals, "goal"),
        (s.assists, "assist"),
        (s.shots, "shot"),
        (s.blocks, "block"),
        (s.hits, "hit"),
    ):
        if count:
            parts.append(f"{count} {noun}" if count == 1 else f"{count} {noun}s")
    return ", ".join(parts[:4])


def standouts(facts: GameFacts, config: ReviewConfig = CONFIG) -> list[tuple[Team, list[Standout]]]:
    weights = config.standout_weights

    def score(s: Skater) -> float:
        return sum(weight * getattr(s, stat) for stat, weight in weights.items())

    out = []
    for team in (facts.away, facts.home):
        ranked = sorted(
            facts.team_skaters(team.id), key=lambda s: (-score(s), -s.toi_seconds, s.name)
        )
        picks = [
            Standout(s.name, s.pos, _standout_line(s))
            for s in ranked[: config.standouts_per_team]
            if score(s) > 0
        ]
        out.append((team, picks))
    return out


def team_stats(facts: GameFacts, checks: Checks) -> list[TeamStats]:
    out = []
    for team in (facts.away, facts.home):
        skaters = facts.team_skaters(team.id)
        wins = sum(s.faceoff_wins for s in skaters)
        opp_wins = sum(s.faceoff_wins for s in facts.team_skaters(facts.opponent(team.id).id))
        summary = facts.summary
        by_period = None
        if summary is not None and checks.ok("shots"):
            by_period = summary.shots_by_period.get(team.id)
        out.append(
            TeamStats(
                team=team,
                goals=facts.goals_in_play(team.id),
                shots=facts.team_shots(team.id) if checks.ok("shots") else None,
                shots_by_period=by_period,
                power_play=summary.power_plays.get(team.id) if summary else None,
                # Every faceoff has one winner, so the two teams' wins are all the draws.
                faceoff_pct=round(100 * wins / (wins + opp_wins)) if wins + opp_wins else None,
                faceoff_wins=wins,
                hits=sum(s.hits for s in skaters),
                blocks=sum(s.blocks for s in skaters),
            )
        )
    return out


def series(facts: GameFacts) -> Series | None:
    games = facts.series
    if not games:
        return None
    wins = {facts.away.id: 0, facts.home.id: 0}
    for g in games:
        if g.winner_id in wins:
            wins[g.winner_id] += 1
    a, h = wins[facts.away.id], wins[facts.home.id]
    if len(games) == 1:
        text = "This was the first meeting between these teams this season."
    elif a == h:
        text = f"The season series is tied {a}-{h} after {len(games)} games."
    else:
        leader = facts.away if a > h else facts.home
        score = f"{max(a, h)}-{min(a, h)}"
        text = f"{leader.short} leads the season series {score} after {len(games)} games."
    nxt = facts.next_meeting
    next_text = ""
    if nxt is not None:
        next_text = f"They meet again on {day_text(nxt.start_utc)} at {time_text(nxt.start_utc)}"
        place = " in ".join(part for part in (nxt.venue, nxt.location) if part)
        next_text += f", at {place}." if place else f", in {nxt.home.short}."
    return Series(games, text, nxt, next_text)


def _shootout_text(facts: GameFacts) -> str:
    if facts.result_type != "SO" or facts.summary is None or facts.summary.shootout is None:
        return ""
    so = facts.summary.shootout
    winner = facts.winner
    text = f"{winner.short} won the shootout"
    made = so.attempts.get(winner.id)
    other = so.attempts.get(facts.loser.id)
    if made and other:
        text += f", scoring on {made[0]} of {made[1]} tries"
        text += f" to {facts.loser.short}'s {other[0]} of {other[1]}"
    text += "."
    if so.decider:
        text += f" {so.decider} scored the deciding goal."
    return text + " The final score adds one goal for the shootout winner."


def location_note(facts: GameFacts) -> str:
    """The sentence under the location charts when part of the game was entered at the wrong
    end at the arena and we turned it back (`content/location_repair.py`)."""
    if not facts.location_fixes:
        return ""

    def period_name(period: int) -> str:
        label = period_label(period)
        return "overtime" if "OT" in label else f"the {label} period"

    def stretch(fix) -> str:
        name = period_name(fix.period)
        if fix.whole_period:
            return f"all of {name}"
        if fix.start == 0:
            return f"the first {clock(fix.end)} of {name}"
        if fix.end is None:
            return f"{name} from {clock(fix.start)} on"
        return f"{name} from {clock(fix.start)} to {clock(fix.end)}"

    def listed(parts: list[str]) -> str:
        return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]

    sentences = []
    stretches = [f for f in facts.location_fixes if f.kind == "stretch"]
    if stretches:
        shots = sum(f.shots for f in stretches)
        what = "that 1 shot attempt" if shots == 1 else f"those {shots} shot attempts"
        if any(f.others for f in stretches):
            what += ", and the faceoffs and hits with them,"
        sentences.append(
            f"{listed([stretch(f) for f in stretches])} "
            f"{'was' if len(stretches) == 1 else 'were'} entered at the wrong end of the ice, "
            f"so we turned {what} around."
        )
    goals = [f for f in facts.location_fixes if f.kind == "goal"]
    if goals:
        when = listed([f"{clock(f.start)} of {period_name(f.period)}" for f in goals])
        if len(goals) == 1:
            text = f"the goal at {when} was entered at the wrong net, so we turned it around."
        else:
            text = f"the goals at {when} were entered at the wrong net, so we turned them around."
        sentences.append(text)
    first, *rest = sentences
    also = f"Also, {rest[0]}" if rest else ""
    return " ".join(
        part
        for part in (f"Corrected: at the arena, {first}", also, "Everything else is as recorded.")
        if part
    )


def build_review(facts: GameFacts, config: ReviewConfig = CONFIG) -> GameReview:
    """Facts to a page-ready review. Pure."""
    checks = check(facts, config)
    summary = facts.summary
    found = storylines.detect(facts, checks, config)
    top, rest = storylines.select(found, (facts.away.id, facts.home.id), config)

    goals = periods = None
    if summary is not None and checks.ok("scoring", "box"):
        goals = summary.goals
        count = max([3, *(g.period for g in goals)])
        periods = [
            (g0, [g for g in goals if g.period == p])
            for p in range(1, count + 1)
            for g0 in [review_period_name(p)]
        ]
    stats = team_stats(facts, checks) if checks.ok("box") else None
    period_count = max((len(t.shots_by_period or []) for t in stats or []), default=0)
    show_flow = bool(facts.shots) and checks.ok("flow", "box", "shots")
    box = None
    if checks.ok("box"):
        box = [
            (
                team,
                sorted(
                    facts.team_skaters(team.id),
                    key=lambda s: (-s.points, -s.goals, -s.shots, s.name),
                ),
            )
            for team in (facts.away, facts.home)
        ]
    fetched = summary.fetched_at if summary else None
    return GameReview(
        game_id=facts.game_id,
        season_name=facts.season_name,
        away=facts.away,
        home=facts.home,
        away_goals=facts.away_goals,
        home_goals=facts.home_goals,
        winner=facts.winner,
        result_type=facts.result_type,
        result_tag=RESULT_TAGS.get(facts.result_type, ""),
        headline=headline(facts),
        start_utc=facts.start_utc,
        day=day_text(facts.start_utc),
        venue=facts.venue,
        location=facts.location,
        attendance=summary.attendance if summary else None,
        stars=summary.stars if summary else [],
        storylines=top,
        more_storylines=rest,
        goals=goals,
        periods=periods,
        shootout_text=_shootout_text(facts) if goals is not None else "",
        goalies=facts.goalies if checks.ok("goalies") and facts.goalies else None,
        team_stats=stats,
        period_labels=[review_period_name(p, short=True) for p in range(1, period_count + 1)],
        standouts=standouts(facts, config) if checks.ok("box") else None,
        series=series(facts),
        flow=review_charts.flow_chart(facts) if show_flow else None,
        momentum=review_charts.momentum(facts) if show_flow else None,
        territory=(review_charts.territory(facts) if show_flow and checks.ok("shot_map") else None),
        location_note=location_note(facts) if show_flow and checks.ok("shot_map") else "",
        shot_map=review_charts.shot_map(facts) if show_flow and checks.ok("shot_map") else None,
        box=box,
        updated=f"{day_text(fetched)}, {time_text(fetched)}" if fetched else "",
        problems=checks.problems,
    )


def review_period_name(period: int, short: bool = False) -> str:
    if short:
        return (
            ("1st", "2nd", "3rd")[period - 1]
            if period <= 3
            else ("OT" if period == 4 else f"{period - 3}OT")
        )
    if period <= 3:
        return ("1st period", "2nd period", "3rd period")[period - 1]
    return "Overtime" if period == 4 else f"Overtime {period - 3}"


_lock = threading.Lock()
_cache: dict[int, tuple[float, GameReview]] = {}


def clear_cache() -> None:
    with _lock:
        _cache.clear()
    records.clear_cache()


def get_review(session: Session, game_id: int, now: datetime | None = None) -> GameReview | None:
    """The review for a finished game, or None if the game is unknown or not final."""
    with _lock:
        hit = _cache.get(game_id)
        if hit is not None and time.monotonic() <= hit[0]:
            return hit[1]
    facts = load_facts(session, game_id)
    if facts is None:
        return None
    review = build_review(facts)
    for problem in review.problems:
        log.warning("game review check failed: %s", problem)
    now = now or datetime.now(UTC)
    recent = now - facts.start_utc <= timedelta(days=RECENT_DAYS)
    ttl = RECENT_TTL_SECONDS if recent else SETTLED_TTL_SECONDS
    if not facts.records_settled:
        ttl = UNSETTLED_TTL_SECONDS
    with _lock:
        if len(_cache) >= CACHE_MAX_GAMES:
            _cache.pop(min(_cache, key=lambda k: _cache[k][0]))
        _cache[game_id] = (time.monotonic() + ttl, review)
    return review


@dataclass(frozen=True)
class UpcomingGame:
    game_id: int
    away: Team
    home: Team
    start_utc: datetime
    time: str
    venue: str
    location: str
    live: bool
    # Reserved for the predictions work: a home win probability (0 to 1) saved BEFORE the
    # game. Nothing fills it yet; the /games template shows it only when it is set.
    home_win_probability: float | None = None


@dataclass(frozen=True)
class DayGroup[T]:
    day: date
    label: str
    games: list[T]


@dataclass(frozen=True)
class ResultsPage:
    days: list[DayGroup[GameReview]]
    page: int
    pages: int


def _teams(session: Session) -> dict[int, Team]:
    return {
        t.id: Team(id=t.id, code=t.code, name=t.name, city=t.city)
        for t in session.scalars(select(ProTeam).where(ProTeam.competition_id == PWHL_ID))
    }


def _group[T](items: list[T], year: bool) -> list[DayGroup[T]]:
    groups: list[DayGroup[T]] = []
    for item in items:
        day = eastern(item.start_utc).date()
        if not groups or groups[-1].day != day:
            groups.append(DayGroup(day, day_text(item.start_utc, year=year), []))
        groups[-1].games.append(item)
    return groups


def upcoming(
    session: Session, now: datetime | None = None, days: int = UPCOMING_DAYS
) -> list[DayGroup[UpcomingGame]]:
    """Games not yet final over the next week (Eastern days), soonest first."""
    now = now or datetime.now(UTC)
    last_day = eastern(now).date() + timedelta(days=days)
    teams = _teams(session)
    rows = session.scalars(
        select(Game)
        .where(
            Game.competition_id == PWHL_ID,
            Game.status != "final",
            Game.start_utc >= now - timedelta(hours=5),
            Game.start_utc <= now + timedelta(days=days + 1),
        )
        .order_by(Game.start_utc, Game.id)
    )
    games = [
        UpcomingGame(
            game_id=g.id,
            away=teams[g.away_team_id],
            home=teams[g.home_team_id],
            start_utc=g.start_utc,
            time=time_text(g.start_utc),
            venue=venue_name(g.venue_name),
            location=g.venue_location,
            live=g.status == "live",
        )
        for g in rows
        if eastern(g.start_utc).date() <= last_day
        and g.home_team_id in teams
        and g.away_team_id in teams
    ]
    return _group(games, year=False)


def results(session: Session, page: int = 1, per_page: int = RESULTS_PER_PAGE) -> ResultsPage:
    """Finished regular-season games that have a box score, newest first, a page at a time."""
    regular = select(Season.id).where(
        Season.competition_id == PWHL_ID,
        Season.is_playoff.is_(False),
        Season.name.ilike("%regular season%"),
    )
    has_box = select(SkaterGameStats.game_id).distinct()
    where = (Game.status == "final", Game.season_id.in_(regular), Game.id.in_(has_box))
    total = session.scalar(select(func.count()).select_from(Game).where(*where)) or 0
    pages = max(1, -(-total // per_page))
    page = min(max(page, 1), pages)
    ids = session.scalars(
        select(Game.id)
        .where(*where)
        .order_by(Game.start_utc.desc(), Game.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    reviews = [r for r in (get_review(session, game_id) for game_id in ids) if r is not None]
    return ResultsPage(_group(reviews, year=True), page, pages)


@dataclass(frozen=True)
class Night:
    """One Eastern day of regular-season games. `finished` is true once every game that day
    has ended and has its box score, so the night can be reported as a whole."""

    day: date
    games: list[GameReview]  # the finished ones, earliest first
    finished: bool


def nights(session: Session, since: date, now: datetime | None = None) -> list[Night]:
    """Game nights from `since` (an Eastern date) on, newest first.

    A game that has not ended keeps its night unfinished, unless it should have ended long ago
    (`STALE_HOURS`): the feed has no "postponed" status, so a postponed game can sit on its old
    date as "scheduled" until the schedule is corrected, and must not hold a night back for ever.
    """
    now = now or datetime.now(UTC)
    regular = select(Season.id).where(
        Season.competition_id == PWHL_ID,
        Season.is_playoff.is_(False),
        Season.name.ilike("%regular season%"),
    )
    start = datetime.combine(since, datetime.min.time(), tzinfo=EASTERN)
    rows = session.execute(
        select(Game.id, Game.start_utc, Game.status)
        .where(Game.season_id.in_(regular), Game.start_utc >= start, Game.start_utc <= now)
        .order_by(Game.start_utc, Game.id)
    ).all()
    boxed = set(
        session.scalars(
            select(SkaterGameStats.game_id)
            .distinct()
            .where(SkaterGameStats.game_id.in_([r.id for r in rows]))
        )
    )
    by_day: dict[date, Night] = {}
    for game_id, start_utc, status in rows:
        day = eastern(start_utc).date()
        night = by_day.setdefault(day, Night(day, [], True))
        ended = status == "final" and game_id in boxed
        review = get_review(session, game_id, now) if ended else None
        if review is not None:
            night.games.append(review)
        elif now - start_utc < timedelta(hours=STALE_HOURS):
            by_day[day] = Night(day, night.games, False)
    return sorted((n for n in by_day.values() if n.games), key=lambda n: n.day, reverse=True)
