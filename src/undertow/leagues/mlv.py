"""Major League Volleyball. Its data comes from mlvb.com's own feed (`ingest/mlv.py`).

How often we read: once each morning, and then only around matches: every 20 minutes from an
hour and a half after a match starts until its result is in, for at most four hours. A read is
two requests (a season is two pages of matches), plus the team and schedule lists once a day,
each identified as Undertow. The league's team logos are not shown: the site's terms ask for
written permission (docs/feed_mlv.md).

The feed gives sets won, not the points of each set, so match pages and standings show sets
only until box scores are read.
"""

from datetime import datetime

from undertow.ingest import league_store
from undertow.ingest import mlv as site
from undertow.leagues import match_league
from undertow.leagues.spec import LeagueSpec, Section

SLUG = "mlv"
EASTERN = "America/New_York"

# mlvb.com's team slug → (code, conference). The site's own abbreviations are uneven ("Vegas
# Thrill", "NorCal"), and its feed has no conferences, so both are ours. A club that has left
# the league keeps a code so past seasons read properly.
TEAMS: dict[str, tuple[str, str | None]] = {
    "atlanta-vibe": ("ATL", "East"),
    "columbus-fury": ("CLB", "East"),
    "dc": ("DC", "East"),
    "grand-rapids-rise": ("GR", "East"),
    "indy-ignite": ("IND", "East"),
    "orlando-valkyries": ("ORL", "East"),
    "dallas-pulse": ("DAL", "West"),
    "la": ("LA", "West"),
    "minnesota": ("MIN", "West"),
    "norcalrumble": ("NOR", "West"),
    "omaha-supernovas": ("OMA", "West"),
    "vegas-thrill": ("LV", "West"),
    "san-diego-mojo": ("SD", None),
}


def season_name(season: int) -> str:
    return str(season)


def team_in(slug: str, name: str) -> league_store.TeamIn:
    """A team as we store it: "Grand Rapids Rise" is Grand Rapids, nicknamed the Rise. One we
    have not listed still gets a row, with a code made from its name."""
    code, conference = TEAMS.get(
        slug, ("".join(c for c in name.upper() if c.isalpha())[:3] or "TBD", None)
    )
    city, _, nickname = name.rpartition(" ")
    return league_store.TeamIn(
        source_id=slug,
        name=name,
        code=code,
        city=city or name,
        nickname=nickname if city else "",
        conference=conference,
    )


def read(source: site.MlvSite, season: int, now: datetime) -> tuple[str, list]:
    schedule_id = site.parse_schedule_id(source.schedules(), season)
    teams = site.parse_teams(source.teams())
    matches = site.parse_matches(source.events(schedule_id), teams, now)
    return site.events_url(schedule_id), matches


LEAGUE = match_league.League(
    slug=SLUG,
    sport="volleyball",
    name="MLV",
    timezone=EASTERN,
    team_in=team_in,
    season_name=season_name,
    read=read,
)


def sync(sf, source, season: int, now: datetime | None = None, current: bool = True) -> str:
    return match_league.sync(sf, LEAGUE, source, season, now, current=current)


def past_seasons(settings) -> list[int]:
    """The earlier seasons to keep, from `MLV_PAST_SEASONS`, never including the current one."""
    return match_league.past_seasons(settings.mlv_past_seasons, settings.mlv_season)


def fill_history(sf, source, seasons: list[int], now: datetime | None = None) -> str:
    return match_league.fill_history(sf, LEAGUE, source, seasons, now)


def check_results(sf, source, season: int, now: datetime | None = None) -> str:
    return match_league.check_results(sf, LEAGUE, source, season, now)


def register_jobs(scheduler, settings, source: site.MlvSite | None = None) -> None:
    match_league.register_jobs(
        scheduler,
        LEAGUE,
        source or site.MlvSite(),
        settings.mlv_season,
        past_seasons(settings),
        minute=50,
    )


SPEC = LeagueSpec(
    slug=SLUG,
    name="MLV",
    sport="volleyball",
    sport_label="women's pro volleyball",
    menu="Volleyball",
    timezone=EASTERN,
    hashtags="#MLV #ProVolleyball",
    segment_label="Set",
    segment_points=False,
    sections=(
        Section("games", "Matches"),
        Section("standings", "Standings"),
        Section("teams", "Teams"),
    ),
    jobs=register_jobs,
)
