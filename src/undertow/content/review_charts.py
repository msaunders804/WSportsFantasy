"""Chart geometry for the game review, worked out here so the template only draws. Pure.

Two charts, both from play-by-play shots on goal:

- Game flow: each team's running count of shots on goal across the game, with goals marked.
- Shot map: where each shot on goal was taken from, on a rink drawn to the feed's own
  600 x 300 coordinate space (home team attacks the left end; docs/feed.md).

Both are sized for a phone first (the flow chart's view box is 360 units wide, so text set at
11 units is about 11 px on a small screen).
"""

from dataclasses import dataclass

from undertow.content.game_facts import PERIOD_SECONDS, GameFacts, Shot, period_label

OVERTIME_SECONDS = 5 * 60

FLOW_W, FLOW_H = 360, 236
LEFT, RIGHT, TOP, BOTTOM = 30, 44, 14, 30


@dataclass(frozen=True)
class Marker:
    x: float
    y: float
    label: str  # read by screen readers and shown on hover


@dataclass(frozen=True)
class FlowLine:
    side: str  # "away" or "home": picks the colour
    code: str
    name: str
    total: int
    path: str
    end_x: float
    end_y: float
    label_y: float
    goals: list[Marker]


@dataclass(frozen=True)
class Tick:
    pos: float
    label: str


@dataclass(frozen=True)
class FlowChart:
    width: int
    height: int
    plot_left: float
    plot_right: float
    plot_top: float
    plot_bottom: float
    lines: list[FlowLine]
    y_ticks: list[Tick]
    period_lines: list[float]
    period_labels: list[Tick]
    show_totals: bool  # false when play-by-play is a shot off the box score
    summary: str  # the text alternative


@dataclass(frozen=True)
class Dot:
    x: int
    y: int
    side: str
    goal: bool
    label: str


@dataclass(frozen=True)
class ShotMap:
    dots: list[Dot]  # saves first, goals last so they sit on top
    home_label: str
    away_label: str
    summary: str


def _when(shot: Shot) -> str:
    return f"{period_label(shot.period)} {shot.seconds // 60}:{shot.seconds % 60:02d}"


def _game_length(facts: GameFacts, shots: list[Shot]) -> int:
    """Seconds on the x axis: three periods, plus overtime when it was played."""
    last = max((s.game_seconds for s in shots), default=0)
    if facts.result_type == "REG" and last <= 3 * PERIOD_SECONDS:
        return 3 * PERIOD_SECONDS
    return max(3 * PERIOD_SECONDS + OVERTIME_SECONDS, last)


def flow_chart(facts: GameFacts) -> FlowChart | None:
    shots = [s for s in facts.shots if s.on_goal]
    if not shots:
        return None
    length = _game_length(facts, shots)
    # Where each line stops: the final horn, or the overtime goal that ended the game.
    end = length
    if facts.result_type == "OT":
        end = max(s.game_seconds for s in shots)
    most = max(sum(1 for s in shots if s.team_id == t.id) for t in (facts.away, facts.home))
    top_value = max(10, -(-most // 10) * 10)
    plot_w, plot_h = FLOW_W - LEFT - RIGHT, FLOW_H - TOP - BOTTOM

    def px(seconds: float) -> float:
        return round(LEFT + plot_w * seconds / length, 1)

    def py(count: float) -> float:
        return round(TOP + plot_h * (1 - count / top_value), 1)

    lines: list[FlowLine] = []
    for side, team in (("away", facts.away), ("home", facts.home)):
        count = 0
        path = [f"M{px(0)},{py(0)}"]
        goals: list[Marker] = []
        for shot in shots:
            if shot.team_id != team.id:
                continue
            count += 1
            path.append(f"H{px(shot.game_seconds)}V{py(count)}")
            if shot.is_goal:
                goals.append(
                    Marker(
                        px(shot.game_seconds),
                        py(count),
                        f"{team.code} goal: {shot.shooter}, {_when(shot)}",
                    )
                )
        path.append(f"H{px(end)}")
        lines.append(
            FlowLine(
                side,
                team.code,
                team.short,
                count,
                "".join(path),
                px(end),
                py(count),
                py(count),
                goals,
            )
        )
    # Keep the two end labels from sitting on top of each other.
    a, b = lines
    if abs(a.label_y - b.label_y) < 13:
        upper, lower = (a, b) if (a.end_y, a.side) <= (b.end_y, b.side) else (b, a)
        mid = (upper.end_y + lower.end_y) / 2
        moved = {upper.side: mid - 6.5, lower.side: mid + 6.5}
        lines = [FlowLine(**{**ln.__dict__, "label_y": round(moved[ln.side], 1)}) for ln in lines]

    periods = -(-length // PERIOD_SECONDS) if length > 3 * PERIOD_SECONDS else 3
    period_lines = [
        px(p * PERIOD_SECONDS) for p in range(1, periods) if p * PERIOD_SECONDS < length
    ]
    period_labels = []
    for p in range(1, periods + 1):
        start, stop = (p - 1) * PERIOD_SECONDS, min(p * PERIOD_SECONDS, length)
        if stop > start:
            period_labels.append(Tick(px((start + stop) / 2), period_label(p)))
    step = 10 if top_value <= 50 else 20
    y_ticks = [Tick(py(v), str(v)) for v in range(0, top_value + 1, step)]

    away, home = lines
    # Play-by-play may be one shot off the box score (docs/feed.md). Totals are only printed
    # when the two agree, so the chart never shows a number the tables contradict.
    exact = away.total == facts.team_shots(facts.away.id) and home.total == facts.team_shots(
        facts.home.id
    )
    goal_count = len(away.goals) + len(home.goals)
    summary = "Running count of each team's shots on goal through the game. "
    if exact:
        summary += f"{away.name} finished with {away.total} and {home.name} with {home.total}. "
    if goal_count:
        summary += "The dot marks the goal." if goal_count == 1 else "Dots mark the goals."
    return FlowChart(
        width=FLOW_W,
        height=FLOW_H,
        plot_left=LEFT,
        plot_right=FLOW_W - RIGHT,
        plot_top=TOP,
        plot_bottom=FLOW_H - BOTTOM,
        lines=lines,
        y_ticks=y_ticks,
        period_lines=period_lines,
        period_labels=period_labels,
        show_totals=exact,
        summary=summary.strip(),
    )


def shot_map(facts: GameFacts) -> ShotMap | None:
    shots = [s for s in facts.shots if s.on_goal and s.x is not None and s.y is not None]
    if not shots:
        return None
    dots = [
        Dot(
            x=s.x,
            y=s.y,
            side="home" if s.is_home else "away",
            goal=s.is_goal,
            label=(
                f"{facts.team(s.team_id).code} {'goal' if s.is_goal else 'shot'}: "
                f"{s.shooter}, {_when(s)}"
            ),
        )
        for s in sorted(shots, key=lambda s: s.is_goal)
    ]
    return ShotMap(
        dots=dots,
        home_label=f"{facts.home.short} shooting this way",
        away_label=f"{facts.away.short} shooting this way",
        summary=(
            f"Where each shot on goal was taken from. {facts.home.short} attacked the left "
            f"end and {facts.away.short} the right end. Filled dots are goals."
        ),
    )
