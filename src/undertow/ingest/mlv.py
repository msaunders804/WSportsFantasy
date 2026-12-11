"""Major League Volleyball: reading the schedule and results from mlvb.com.

The league's site asks a JSON feed on its own host for what it shows (docs/feed_mlv.md). Three
of its lists are read here: the schedules (one per season), the teams, and a schedule's matches.
A finished match carries the sets each side won, not the points of each set. This module is the
only MLV access; the `parse_*` functions are pure and tested from recorded replies.

Automated reading is against the site's terms without permission. Megan asked for permission on
2026-12-11 and chose to read lightly in the meantime: see `leagues/mlv.py` for how often.
"""

import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from undertow.config import get_settings
from undertow.ingest.league_store import MatchIn

SITE = "https://mlvb.com"
PAGE_SIZE = 100
MAX_PAGES = 10  # a season is two pages; this only stops a loop if the feed misbehaves
# A match is "under way" from its start until this long after it, unless it has a result.
LIVE_FOR = timedelta(hours=4)
OFF = ("postponed", "canceled", "cancelled")  # a postponed match returns as a new row
# The feed does not flag the postseason; its titles do: "No. 1 Indy Ignite vs. No. 4 Omaha
# Supernovas", "2026 MLV Championship".
_POSTSEASON = re.compile(r"^No\. \d|championship|semifinal|playoff|\bfinals?\b", re.IGNORECASE)


class MlvError(RuntimeError):
    pass


@dataclass(frozen=True)
class MlvTeam:
    slug: str
    name: str


def parse_schedule_id(schedules: list[dict], season: int) -> int:
    """The site's id for a season's schedule. Schedules are titled by year: "2027"."""
    for row in schedules:
        if str(row.get("title", "")).strip() == str(season):
            return int(row["id"])
    raise MlvError(f"mlvb.com lists no schedule titled {season}")


def parse_teams(teams: list[dict]) -> dict[int, MlvTeam]:
    """The league's clubs by the site's id. The list also holds stand-ins ("No. 1 seed",
    all-star sides); those have no abbreviation and are left out."""
    return {
        int(row["id"]): MlvTeam(str(row["slug"]), str(row["name"]))
        for row in teams
        if row.get("abbreviation") and row.get("slug") and row.get("name")
    }


def _score(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_match(row: dict, teams: dict[int, MlvTeam], now: datetime) -> MatchIn | None:
    first, second = teams.get(row.get("first_team_id")), teams.get(row.get("second_team_id"))
    status = str(row.get("status") or "")
    if first is None or second is None or status in OFF or not row.get("start_datetime"):
        return None
    start = datetime.fromisoformat(row["start_datetime"].replace("Z", "+00:00")).astimezone(UTC)
    first_sets, second_sets = (
        _score(row.get("first_team_score")),
        _score(row.get("second_team_score")),
    )
    # The first team is the host unless the feed says the match is at the other side's home.
    home, away, home_sets, away_sets = first, second, first_sets, second_sets
    if row.get("venue_type") == "away":
        home, away, home_sets, away_sets = second, first, second_sets, first_sets
    decided = (
        status == "completed"
        and home_sets is not None
        and away_sets is not None
        and home_sets != away_sets
    )
    if decided:
        state = "final"
    elif start <= now < start + LIVE_FOR:
        state = "live"
    else:
        state = "scheduled"
    title = str(row.get("title") or "")
    postseason = bool(_POSTSEASON.search(title))
    return MatchIn(
        source_id=str(row["id"]),
        id_is_stable=True,
        home_slug=home.slug,
        home_name=home.name,
        away_slug=away.slug,
        away_name=away.name,
        start_utc=start,
        status=state,
        home_sets=home_sets if decided else 0,
        away_sets=away_sets if decided else 0,
        venue=str(row.get("location") or ""),
        label=title if postseason else "",
        postseason=postseason,
    )


def parse_matches(rows: list[dict], teams: dict[int, MlvTeam], now: datetime) -> list[MatchIn]:
    """Every real match in a schedule, earliest first."""
    matches = [parse_match(row, teams, now) for row in rows]
    return sorted((m for m in matches if m is not None), key=lambda m: (m.start_utc, m.source_id))


def events_url(schedule_id: int) -> str:
    return f"{SITE}/api/schedule-events/?filter[schedule_id]={schedule_id}"


class MlvSite:
    """Asks mlvb.com's feed, never faster than one request every `min_interval` seconds, and
    says who is asking. Schedules and teams change rarely, so each is asked for once a day."""

    KEEP_FOR = 24 * 3600.0

    def __init__(self, client: httpx.Client | None = None, min_interval: float = 5.0) -> None:
        self._client = client or httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": get_settings().mlv_user_agent, "Accept": "application/json"},
        )
        self._min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, list[dict]]] = {}

    def _get(self, path: str, params: dict) -> dict:
        url = f"{SITE}{path}"
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                response = self._client.get(url, params=params)
            finally:
                self._last = time.monotonic()
        if response.status_code != 200:
            raise MlvError(f"mlvb.com returned HTTP {response.status_code} for {url}")
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise MlvError(f"mlvb.com's reply for {url} is not the list it used to be")
        return body

    def _all(self, path: str, params: dict) -> list[dict]:
        rows: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            body = self._get(path, params | {"per_page": PAGE_SIZE, "page": page})
            rows.extend(body["data"])
            if page >= int((body.get("meta") or {}).get("last_page") or 1):
                break
        return rows

    def _daily(self, path: str) -> list[dict]:
        kept = self._kept.get(path)
        if kept and time.monotonic() - kept[0] < self.KEEP_FOR:
            return kept[1]
        rows = self._all(path, {})
        self._kept[path] = (time.monotonic(), rows)
        return rows

    def schedules(self) -> list[dict]:
        return self._daily("/api/schedules/")

    def teams(self) -> list[dict]:
        return self._daily("/api/teams")

    def events(self, schedule_id: int) -> list[dict]:
        return self._all("/api/schedule-events/", {"filter[schedule_id]": schedule_id})
