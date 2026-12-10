"""LOVB Pro (volleyball): reading the schedule and set scores from lovb.com.

LOVB has no public feed. Its schedule page carries every match of a season as JSON inside the
page (docs/feed_lovb.md), so one request a season gives teams, times, venues and, once played,
sets won and the points of each set. This module is the only LOVB access; `parse_schedule` is
pure and tested from a recorded page.

Automated reading is against LOVB's terms without their permission. Megan asked for permission
on 2026-12-10 and chose to read lightly in the meantime: see `leagues/lovb.py` for how often.
"""

import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from undertow.config import get_settings

SITE = "https://www.lovb.com"
# A match is "under way" from its start until this long after it, unless it has a result.
LIVE_FOR = timedelta(hours=4)
MAX_SETS = 5
# The schedule tags regular-season matches "Head-to-head" or "LOVB Classic".
POSTSEASON_TAGS = ("Playoffs", "Championship", "Finals")  # 2025 called them the LOVB Finals

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_GAMES = '"games":[{"id"'


class LovbError(RuntimeError):
    pass


@dataclass(frozen=True)
class LovbMatch:
    source_id: str
    id_is_stable: bool  # False for a placeholder such as "first-serve"
    home_slug: str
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


def schedule_url(season: int) -> str:
    """`season` is the year a season ends in: 2027 is the 2026-27 season."""
    return f"{SITE}/{season}/schedule"


def page_payload(html: str) -> str:
    """The data a lovb.com page carries, as one string. The site (Next.js) writes it as a series
    of `self.__next_f.push([1,"..."])` calls whose strings join into one document."""
    parts = [json.loads(m.group(1)) for m in _PUSH.finditer(html)]
    if not parts:
        raise LovbError("no page data found: the site's layout has changed")
    return "".join(parts)


def _schedule_items(payload: str) -> list[dict]:
    """The longest `games` list on the page (other parts of the page carry shorter ones)."""
    decoder, best, at = json.JSONDecoder(), [], 0
    while (at := payload.find(_GAMES, at)) != -1:
        start = at + len('"games":')
        try:
            items, _ = decoder.raw_decode(payload, start)
        except json.JSONDecodeError:
            items = []
        if len(items) > len(best):
            best = items
        at = start
    if not best:
        raise LovbError("no schedule found on the page: the site's layout has changed")
    return best


def _number(value) -> int | None:
    """Their unplayed sets are the string "$undefined"; a played set is a number."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value)


def _text(value) -> str:
    return value if isinstance(value, str) and not value.startswith("$") else ""


def _dict(value) -> dict:
    """A missing part of their data is the string "$undefined", not an empty object."""
    return value if isinstance(value, dict) else {}


def _is_team(side: dict) -> bool:
    """An all-star side ("Eastern Conference") is not a team in the standings."""
    return "conference" not in side.get("slug", "")


def parse_match(item: dict, now: datetime) -> LovbMatch | None:
    host, guest = _dict(item.get("host")), _dict(item.get("guest"))
    if not (host.get("slug") and guest.get("slug") and _is_team(host) and _is_team(guest)):
        return None
    start = datetime.fromisoformat(item["startDate"].replace("Z", "+00:00")).astimezone(UTC)
    listed = item.get("stats")
    stats = _dict(listed[0]) if isinstance(listed, list) and listed else {}
    sets = []
    for n in range(1, MAX_SETS + 1):
        home, away = _number(stats.get(f"set{n}_host")), _number(stats.get(f"set{n}_guest"))
        if home is None or away is None:
            break
        sets.append((home, away))
    home_sets, away_sets = _number(stats.get("won_set_host")), _number(stats.get("won_set_guest"))
    # The site leaves `game_status` at "scheduled" for finished matches, so a result is what
    # says a match is over: a best-of-five ends when one side has three sets.
    decided = home_sets is not None and away_sets is not None and max(home_sets, away_sets) >= 3
    if decided:
        status = "final"
    elif start <= now < start + LIVE_FOR:
        status = "live"
    else:
        status = "scheduled"
    source_id = str(item["id"])
    venue = _dict(item.get("venue"))
    return LovbMatch(
        source_id=source_id,
        id_is_stable=source_id.isdigit(),
        home_slug=host["slug"],
        home_name=_text(host.get("name")),
        away_slug=guest["slug"],
        away_name=_text(guest.get("name")),
        start_utc=start,
        status=status,
        home_sets=home_sets or 0 if decided else 0,
        away_sets=away_sets or 0 if decided else 0,
        sets=tuple(sets) if decided else (),
        venue=_text(venue.get("name")),
        city=_text(venue.get("city")),
        label=_text(item.get("special_event_description")),
        postseason=any(word in _text(item.get("tag")) for word in POSTSEASON_TAGS),
    )


def parse_schedule(html: str, now: datetime | None = None) -> list[LovbMatch]:
    """Every match on a season's schedule page, in the page's order."""
    now = now or datetime.now(UTC)
    matches = [parse_match(item, now) for item in _schedule_items(page_payload(html))]
    return [m for m in matches if m is not None]


class LovbSite:
    """Fetches pages from lovb.com, never faster than one every `min_interval` seconds, and
    says who is asking."""

    def __init__(self, client: httpx.Client | None = None, min_interval: float = 5.0) -> None:
        self._client = client or httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": get_settings().lovb_user_agent},
        )
        self._min_interval = min_interval
        self._last = 0.0
        self._lock = threading.Lock()

    def schedule_page(self, season: int) -> str:
        url = schedule_url(season)
        with self._lock:
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            try:
                response = self._client.get(url)
            finally:
                self._last = time.monotonic()
        if response.status_code != 200:
            raise LovbError(f"lovb.com returned HTTP {response.status_code} for {url}")
        return response.text
