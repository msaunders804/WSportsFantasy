"""What every league read from a schedule has in common: storing a season's matches, loading
past seasons once, and asking for results only around matches.

A league gives a `League`: its names, how it turns the source's team into ours, and `read`,
which fetches one season and returns where it came from and its matches. LOVB and MLV both run
on this; the modules in `ingest/` are the only code that talks to their sites.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from undertow.data.models import Game, Season
from undertow.data.scope import competition_id
from undertow.data.session import session_factory
from undertow.ingest import jobs, league_store
from undertow.ingest.league_store import MatchIn, TeamIn

log = logging.getLogger(__name__)

# A match is checked for its result from this long after its start, for this long.
CHECK_AFTER = timedelta(minutes=90)
CHECK_FOR = timedelta(hours=4)


@dataclass(frozen=True)
class League:
    slug: str
    sport: str
    name: str
    timezone: str
    team_in: Callable[[str, str], TeamIn]  # (the source's team key, its name there) -> ours
    season_name: Callable[[int], str]
    read: Callable[..., tuple[str, list[MatchIn]]]  # (source, season, now) -> (url, matches)


def store_schedule(
    session, league: League, matches: list[MatchIn], season: int, now: datetime, current=True
) -> str:
    """Write a season's matches. Postseason matches go to a season of their own, so standings
    count only the regular season."""
    comp = league_store.ensure_competition(
        session, league.slug, league.sport, league.name, league.timezone
    )
    name = league.season_name(season)
    regular = league_store.upsert_season(session, comp, str(season), name, is_current=current)
    playoff = None
    teams: dict[str, int] = {}
    finals = 0
    for m in matches:
        for key, shown in ((m.home_slug, m.home_name), (m.away_slug, m.away_name)):
            if key not in teams:
                teams[key] = league_store.upsert_team(session, comp, league.team_in(key, shown))
        season_id = regular
        if m.postseason:
            if playoff is None:
                playoff = league_store.upsert_season(
                    session,
                    comp,
                    f"{season}-playoffs",
                    f"{name} Playoffs",
                    is_current=False,
                    is_playoff=True,
                )
            season_id = playoff
        league_store.upsert_game(
            session,
            comp,
            season_id,
            league_store.GameIn(
                source_id=m.source_id,
                id_is_stable=m.id_is_stable,
                home_team_id=teams[m.home_slug],
                away_team_id=teams[m.away_slug],
                start_utc=m.start_utc,
                status=m.status,
                home_score=m.home_sets,
                away_score=m.away_sets,
                venue_name=m.venue,
                venue_location=m.city,
                notes=m.label,
                segments=list(m.sets),
            ),
            now=now,
        )
        finals += m.status == "final"
    return f"matches={len(matches)} final={finals} teams={len(teams)}"


def sync(sf, league: League, source, season: int, now: datetime | None = None, current=True) -> str:
    """Read one season from the league's site and store it."""
    now = now or datetime.now(UTC)
    url, matches = league.read(source, season, now)
    with sf() as session:
        rows = [m.__dict__ | {"start_utc": m.start_utc.isoformat()} for m in matches]
        league_store.save_json_snapshot(session, league.slug, url, rows, now)
        summary = store_schedule(session, league, matches, season, now, current=current)
        session.commit()
    return summary


def past_seasons(listed: str, current: int) -> list[int]:
    """The earlier seasons to keep, from a comma-separated setting, never the current one."""
    years = {int(part) for part in listed.split(",") if part.strip().isdigit()}
    return sorted(years - {current})


def has_season(session, league: League, season: int) -> bool:
    """Is this season already stored with every match finished?"""
    comp = competition_id(session, league.slug)
    if comp is None:
        return False
    row = session.scalar(
        select(Season.id).where(Season.competition_id == comp, Season.source_id == str(season))
    )
    if row is None:
        return False
    games = session.scalars(select(Game.status).where(Game.season_id == row)).all()
    return bool(games) and all(status == "final" for status in games)


def fill_history(sf, league: League, source, seasons: list[int], now=None) -> str:
    """Load earlier seasons, and only once: a season already stored in full is never asked for
    again. They are kept for records and predictions; the pages show the current season."""
    done = []
    for season in seasons:
        with sf() as session:
            if has_season(session, league, season):
                continue
        done.append(f"{season}: {sync(sf, league, source, season, now, current=False)}")
    return "; ".join(done) or "nothing to load"


def result_due(session, league: League, now: datetime) -> bool:
    """Is there a match that should have a result by now and does not?"""
    comp = competition_id(session, league.slug)
    if comp is None:
        return False
    return bool(
        session.scalar(
            select(Game.id)
            .where(
                Game.competition_id == comp,
                Game.status != "final",
                Game.start_utc <= now - CHECK_AFTER,
                Game.start_utc >= now - CHECK_AFTER - CHECK_FOR,
            )
            .limit(1)
        )
    )


def check_results(sf, league: League, source, season: int, now: datetime | None = None) -> str:
    """Runs often, reads rarely: fetches the schedule only while a result is awaited."""
    now = now or datetime.now(UTC)
    with sf() as session:
        if not result_due(session, league, now):
            return "nothing due"
    return sync(sf, league, source, season, now)


def register_jobs(
    scheduler, league: League, source, season: int, history: list[int], minute: int
) -> None:
    """The three jobs a schedule-read league has, named `<slug>_schedule`, `_results` and
    `_history`. `minute` staggers the morning read so leagues do not all ask at once."""
    sf = session_factory()

    def add(fn, name: str, trigger: str, **trigger_args) -> None:
        scheduler.add_job(
            jobs.run_job,
            trigger,
            args=[sf, name, fn],
            id=name,
            max_instances=1,
            coalesce=True,
            **trigger_args,
        )

    # Each morning, and once at startup so a fresh deploy has the schedule.
    add(
        lambda: sync(sf, league, source, season),
        f"{league.slug}_schedule",
        "cron",
        hour=5,
        minute=minute,
        timezone=league.timezone,
        next_run_time=datetime.now(UTC),
    )
    add(
        lambda: check_results(sf, league, source, season),
        f"{league.slug}_results",
        "interval",
        minutes=20,
    )
    # Earlier seasons: checked once each time the worker starts, fetched only if missing.
    if history:
        add(
            lambda: fill_history(sf, league, source, history),
            f"{league.slug}_history",
            "date",
            run_date=datetime.now(UTC) + timedelta(minutes=1),
        )
