"""Find and undo two scorer mistakes: events entered at the wrong end of the ice. Pure.

The feed plots every event with the home team attacking low x, in every period (docs/feed.md).
That relies on the scorer at the arena switching the ends when the teams do. When they forget,
a stretch of play comes through turned around: every shot in it, by both teams, sits in the
shooter's own half. A shot from a team's own half is rare, so several in a row is a mistake and
not hockey. It usually starts with a period and lasts until someone notices.

`repair` finds those stretches and turns their events back (a half turn of the rink: x and y
both flip). It only touches a stretch it can see clearly: a run of at least `min_run` shot
attempts in a row, in one period, all at the wrong end. Scattered wrong-end shots are left
alone, and the review's own check still hides the location charts when too many remain.

The second mistake is a single goal clicked at the wrong net. A goal scored on a goalie cannot
come from inside the other team's zone, 125 feet or more away, so a goal plotted there is turned
around on its own. This is for goals only: an ordinary shot from far out is unusual but real,
and one stray shot gives no evidence of where it belongs.

Nothing is changed in the database. The stored coordinates stay exactly as the feed gave them;
this runs each time a game is read, so it covers every game, old and new, the same way.
"""

from dataclasses import dataclass, replace
from typing import Protocol

RINK_X, RINK_Y = 600, 300
MIN_RUN = 4  # shot attempts in a row at the wrong end before it is called a mistake
# The blue lines in the feed's frame. A goal on a goalie plotted beyond the far one is at the
# wrong net.
BLUE_LINE_LOW, BLUE_LINE_HIGH = 225, 375


class Placed(Protocol):
    period: int
    seconds: int
    x: int | None


@dataclass(frozen=True)
class Fix:
    """One stretch of a period whose events were turned around."""

    period: int
    start: int  # seconds into the period; 0 when the stretch opens the period
    end: int | None  # None when it runs to the end of the period
    shots: int  # shot attempts turned around
    others: int  # faceoffs and hits turned around
    kind: str = "stretch"  # "stretch", or "goal" for a single goal entered at the wrong net

    @property
    def whole_period(self) -> bool:
        return self.start == 0 and self.end is None


def wrong_end(x: int, is_home: bool) -> bool:
    """True when a shot is plotted in the shooter's own half."""
    return x != RINK_X // 2 and (x > RINK_X // 2) == is_home


def at_wrong_net(shot) -> bool:
    """True for a goal scored on a goalie that is plotted inside the far zone: the end the
    scoring team defends. An empty-net goal can come from anywhere, so it never counts."""
    if not shot.is_goal or shot.empty_net or shot.x is None:
        return False
    return shot.x > BLUE_LINE_HIGH if shot.is_home else shot.x < BLUE_LINE_LOW


def _turn(event):
    y = getattr(event, "y", None)
    changes = {"x": RINK_X - event.x}
    if y is not None:
        changes["y"] = RINK_Y - y
    return replace(event, **changes)


def find_stretches(shots: list, min_run: int = MIN_RUN) -> list[tuple[int, int, int | None]]:
    """(period, start, end) for each run of `min_run` or more located shot attempts in a row,
    within one period, that are all plotted at the wrong end.

    A run that begins with the period's first shot is taken to start with the period, and one
    that reaches its last shot to run to the end, because that is how the mistake happens: the
    ends were not switched at the break. Otherwise the stretch is from the run's first shot to
    its last, and nothing outside those two moments is touched.
    """
    stretches = []
    for period in sorted({s.period for s in shots}):
        located = sorted(
            (s for s in shots if s.period == period and s.x is not None),
            key=lambda s: s.seconds,
        )
        i = 0
        while i < len(located):
            if not wrong_end(located[i].x, located[i].is_home):
                i += 1
                continue
            j = i
            while j + 1 < len(located) and wrong_end(located[j + 1].x, located[j + 1].is_home):
                j += 1
            if j - i + 1 >= min_run:
                start = 0 if i == 0 else located[i].seconds
                end = None if j == len(located) - 1 else located[j].seconds
                stretches.append((period, start, end))
            i = j + 1
    return stretches


def repair[S: Placed, P: Placed](
    shots: list[S], spots: tuple[P, ...] = (), min_run: int = MIN_RUN
) -> tuple[list[S], tuple[P, ...], tuple[Fix, ...]]:
    """The same shots and spots with any turned-around stretch turned back, and what was done.
    With nothing to fix, the inputs come back untouched and the last value is empty."""
    stretches = find_stretches(shots, min_run)
    if not stretches:
        return _repair_goals(shots, spots, ())

    def inside(event, stretch) -> bool:
        period, start, end = stretch
        return (
            event.x is not None
            and event.period == period
            and event.seconds >= start
            and (end is None or event.seconds <= end)
        )

    fixes = []
    for stretch in stretches:
        period, start, end = stretch
        fixes.append(
            Fix(
                period,
                start,
                end,
                shots=sum(1 for s in shots if inside(s, stretch)),
                others=sum(1 for s in spots if inside(s, stretch)),
            )
        )

    def fixed(event):
        return _turn(event) if any(inside(event, s) for s in stretches) else event

    return _repair_goals([fixed(s) for s in shots], tuple(fixed(s) for s in spots), tuple(fixes))


def _repair_goals(shots, spots, fixes):
    """After any stretches are turned back: turn each goal still plotted at the wrong net."""
    if not any(at_wrong_net(s) for s in shots):
        return shots, spots, fixes
    goal_fixes = tuple(
        Fix(s.period, s.seconds, s.seconds, shots=1, others=0, kind="goal")
        for s in shots
        if at_wrong_net(s)
    )
    return [_turn(s) if at_wrong_net(s) else s for s in shots], spots, fixes + goal_fixes
