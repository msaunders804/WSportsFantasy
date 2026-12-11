"""LOVB Pro (volleyball). Its data comes from lovb.com's schedule page (`ingest/lovb.py`).

How often we read: once each morning, and then only around matches: every 20 minutes from an
hour and a half after a match starts until its result is in, for at most four hours. That is a
handful of requests on a match night and one on any other day, each one identified as Undertow.
LOVB's team logos are not shown: their terms ask for written permission (docs/feed_lovb.md).
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from undertow.data.models import Game, Season
from undertow.data.scope import competition_id
from undertow.data.session import session_factory
from undertow.ingest import jobs, league_store
from undertow.ingest import lovb as site
from undertow.leagues.spec import LeagueSpec, Section

log = logging.getLogger(__name__)

SLUG = "lovb"
EASTERN = "America/New_York"
# A match is checked for its result from this long after its start, for this long.
CHECK_AFTER = timedelta(minutes=90)
CHECK_FOR = timedelta(hours=4)

# lovb.com's team slug → (code, short name, full name, conference). The schedule gives only the
# short name, and the league publishes no codes, so these are ours.
TEAMS: dict[str, tuple[str, str, str, str]] = {
    "lovb-atlanta-volleyball": ("ATL", "Atlanta", "LOVB Atlanta", "East"),
    "lovb-madison-volleyball": ("MAD", "Madison", "LOVB Madison", "East"),
    "lovb-miami-volleyball": ("MIA", "Miami", "LOVB Miami", "East"),
    "lovb-minnesota-volleyball": ("MIN", "Minnesota", "LOVB Minnesota", "East"),
    "lovb-nebraska-volleyball": ("NEB", "Nebraska", "LOVB Nebraska", "East"),
    "lovb-austin-volleyball": ("ATX", "Austin", "LOVB Austin", "West"),
    "lovb-houston-volleyball": ("HOU", "Houston", "LOVB Houston", "West"),
    "la-orbit": ("LA", "Los Angeles", "Los Angeles Orbit", "West"),
    "lovb-salt-lake-volleyball": ("SLC", "Salt Lake", "LOVB Salt Lake", "West"),
    "sanfranciscosignal": ("SF", "San Francisco", "San Francisco Signal", "West"),
}


def season_name(season: int) -> str:
    return f"{season - 1}-{season % 100:02d}"


def team_in(slug: str, name: str) -> league_store.TeamIn:
    """A team as we store it. One we have not listed still gets a row, from its name."""
    code, city, full, conference = TEAMS.get(
        slug, ("".join(c for c in name.upper() if c.isalpha())[:3] or "TBD", name, name, None)
    )
    return league_store.TeamIn(
        source_id=slug, name=full, code=code, city=city, nickname="", conference=conference
    )


def store_schedule(
    session, matches: list[site.LovbMatch], season: int, now: datetime, current: bool = True
) -> str:
    """Write a season's matches. Postseason matches go to a season of their own, so standings
    count only the regular season."""
    comp = league_store.ensure_competition(session, SLUG, "volleyball", "LOVB", EASTERN)
    name = season_name(season)
    regular = league_store.upsert_season(session, comp, str(season), name, is_current=current)
    playoff = None
    teams: dict[str, int] = {}
    finals = 0
    for m in matches:
        for slug, short in ((m.home_slug, m.home_name), (m.away_slug, m.away_name)):
            if slug not in teams:
                teams[slug] = league_store.upsert_team(session, comp, team_in(slug, short))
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


def sync(
    sf, source: site.LovbSite, season: int, now: datetime | None = None, current: bool = True
) -> str:
    """Read the season's schedule page once and store it."""
    now = now or datetime.now(UTC)
    html = source.schedule_page(season)
    matches = site.parse_schedule(html, now)
    with sf() as session:
        url = site.schedule_url(season)
        rows = [m.__dict__ | {"start_utc": m.start_utc.isoformat()} for m in matches]
        league_store.save_json_snapshot(session, SLUG, url, rows, now)
        summary = store_schedule(session, matches, season, now, current=current)
        session.commit()
    return summary


def past_seasons(settings) -> list[int]:
    """The earlier seasons to keep, from `LOVB_PAST_SEASONS`, never including the current one."""
    years = []
    for part in settings.lovb_past_seasons.split(","):
        if part.strip().isdigit() and int(part) != settings.lovb_season:
            years.append(int(part))
    return sorted(set(years))


def has_season(session, season: int) -> bool:
    """Is this season already stored with every match finished?"""
    comp = competition_id(session, SLUG)
    if comp is None:
        return False
    row = session.scalar(
        select(Season.id).where(Season.competition_id == comp, Season.source_id == str(season))
    )
    if row is None:
        return False
    games = session.scalars(select(Game.status).where(Game.season_id == row)).all()
    return bool(games) and all(status == "final" for status in games)


def fill_history(sf, source: site.LovbSite, seasons: list[int], now: datetime | None = None) -> str:
    """Load earlier seasons, one page request each, and only once: a season already stored in
    full is never asked for again. They are kept for records and predictions; the pages show
    the current season."""
    done = []
    for season in seasons:
        with sf() as session:
            if has_season(session, season):
                continue
        done.append(f"{season}: {sync(sf, source, season, now, current=False)}")
    return "; ".join(done) or "nothing to load"


def result_due(session, now: datetime) -> bool:
    """Is there a match that should have a result by now and does not?"""
    comp = competition_id(session, SLUG)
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


def check_results(sf, source: site.LovbSite, season: int, now: datetime | None = None) -> str:
    """Runs often, reads rarely: fetches the schedule only while a result is awaited."""
    now = now or datetime.now(UTC)
    with sf() as session:
        if not result_due(session, now):
            return "nothing due"
    return sync(sf, source, season, now)


def register_jobs(scheduler, settings, source: site.LovbSite | None = None) -> None:
    sf = session_factory()
    source = source or site.LovbSite()
    season = settings.lovb_season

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
        lambda: sync(sf, source, season),
        "lovb_schedule",
        "cron",
        hour=5,
        minute=40,
        timezone=EASTERN,
        next_run_time=datetime.now(UTC),
    )
    add(lambda: check_results(sf, source, season), "lovb_results", "interval", minutes=20)
    # Earlier seasons: checked once each time the worker starts, fetched only if missing.
    history = past_seasons(settings)
    if history:
        add(
            lambda: fill_history(sf, source, history),
            "lovb_history",
            "date",
            run_date=datetime.now(UTC) + timedelta(minutes=1),
        )


SPEC = LeagueSpec(
    slug=SLUG,
    name="LOVB",
    sport="volleyball",
    sport_label="women's pro volleyball",
    menu="Volleyball",
    timezone=EASTERN,
    hashtags="#LOVB #ProVolleyball",
    segment_label="Set",
    sections=(
        Section("games", "Matches"),
        Section("standings", "Standings"),
        Section("teams", "Teams"),
    ),
    jobs=register_jobs,
)
