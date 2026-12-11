"""What the site and the worker need to know about one league."""

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Section:
    """One page of a league, as the header lists it: `/pwhl/games` is slug `games`."""

    slug: str
    label: str
    needs_predictions: bool = False  # shown only where the predictions pages are switched on


@dataclass(frozen=True)
class LeagueSpec:
    slug: str  # in addresses and settings: pwhl, lovb
    name: str  # as written: PWHL
    sport: str  # hockey, volleyball, basketball
    sport_label: str  # for sentences: "women's hockey"
    # The header menu this league sits in. Leagues that name the same menu share it ("Volleyball"
    # holds LOVB and MLV); a league that names none gets a menu of its own, under its own name.
    menu: str = ""
    timezone: str = "America/New_York"
    hashtags: str = ""
    segment_label: str = "Period"  # Set, Quarter
    # Does the source give the points of each set or quarter? MLV's gives only sets won, so its
    # pages leave the points out.
    segment_points: bool = True
    sections: tuple[Section, ...] = ()
    # Registers this league's scheduled jobs. Called by the worker with its scheduler and the
    # settings; a league with no jobs yet leaves it as None.
    jobs: Callable[..., None] | None = field(default=None, compare=False)

    def url(self, path: str = "") -> str:
        """The address of one of this league's pages: `url("games/12")` → `/pwhl/games/12`."""
        path = path.strip("/")
        return f"/{self.slug}/{path}" if path else f"/{self.slug}"
