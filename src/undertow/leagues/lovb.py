"""LOVB Pro (volleyball). Its data comes from lovb.com's schedule page (`ingest/lovb.py`).

How often we read: once each morning, and then only around matches: every 20 minutes from an
hour and a half after a match starts until its result is in, for at most four hours. That is a
handful of requests on a match night and one on any other day, each one identified as Undertow.
LOVB's team logos are not shown: their terms ask for written permission (docs/feed_lovb.md).
"""

from datetime import datetime

from undertow.ingest import league_store
from undertow.ingest import lovb as site
from undertow.leagues import match_league
from undertow.leagues.spec import LeagueSpec, Section

SLUG = "lovb"
EASTERN = "America/New_York"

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


def read(source: site.LovbSite, season: int, now: datetime) -> tuple[str, list]:
    """One request: the season's schedule page."""
    return site.schedule_url(season), site.parse_schedule(source.schedule_page(season), now)


LEAGUE = match_league.League(
    slug=SLUG,
    sport="volleyball",
    name="LOVB",
    timezone=EASTERN,
    team_in=team_in,
    season_name=season_name,
    read=read,
)


def sync(sf, source, season: int, now: datetime | None = None, current: bool = True) -> str:
    return match_league.sync(sf, LEAGUE, source, season, now, current=current)


def past_seasons(settings) -> list[int]:
    """The earlier seasons to keep, from `LOVB_PAST_SEASONS`, never including the current one."""
    return match_league.past_seasons(settings.lovb_past_seasons, settings.lovb_season)


def fill_history(sf, source, seasons: list[int], now: datetime | None = None) -> str:
    return match_league.fill_history(sf, LEAGUE, source, seasons, now)


def check_results(sf, source, season: int, now: datetime | None = None) -> str:
    return match_league.check_results(sf, LEAGUE, source, season, now)


def register_jobs(scheduler, settings, source: site.LovbSite | None = None) -> None:
    match_league.register_jobs(
        scheduler,
        LEAGUE,
        source or site.LovbSite(),
        settings.lovb_season,
        past_seasons(settings),
        minute=40,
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
