"""Real-hockey standings from game results, and the league's tiebreak order. Pure, standard
library only; used by the season simulation and by the page that shows today's standings.

Points: 3 for a regulation win, 2 for an overtime or shootout win, 1 for an overtime or shootout
loss, 0 for a regulation loss. Final scores include the extra goal the league awards the winner
of overtime or a shootout, which is also how the league counts goal difference.

Ranking order (the league's published playoff tiebreaker procedure, re-check it each season):
points, points percentage (only differs while teams have played different numbers of games),
regulation wins, regulation plus overtime wins, total wins, head-to-head, goal difference, goals
for, then a coin flip.

Head-to-head here is the share of available points each tied team earned in games among the tied
teams, after dropping the "odd game" (the first game in the city that hosted one more of the
pair's meetings). The league re-runs its procedure from the top when a three-way tie is partly
broken; this module does not, it falls through to goal difference. That only matters for exact
ties on five counts at once, which are rare.
"""

import random
from collections import defaultdict
from dataclasses import dataclass

# (home team, away team, home goals, away goals, result type REG / OT / SO), oldest first.
Result = tuple[int, int, int, int, str]


@dataclass
class TeamLine:
    gp: int = 0
    points: int = 0
    reg_wins: int = 0
    ot_wins: int = 0
    so_wins: int = 0
    ot_losses: int = 0  # overtime and shootout losses
    reg_losses: int = 0
    goals_for: int = 0
    goals_against: int = 0

    @property
    def wins(self) -> int:
        return self.reg_wins + self.ot_wins + self.so_wins

    @property
    def points_pct(self) -> float:
        return self.points / (3 * self.gp) if self.gp else 0.0

    @property
    def goal_diff(self) -> int:
        return self.goals_for - self.goals_against


def points_for(home_goals: int, away_goals: int, kind: str) -> tuple[int, int]:
    """(home points, away points) for one finished game."""
    home_won = home_goals > away_goals
    if kind == "REG":
        return (3, 0) if home_won else (0, 3)
    return (2, 1) if home_won else (1, 2)


def add_result(lines: dict[int, TeamLine], result: Result) -> None:
    home_id, away_id, hg, ag, kind = result
    home, away = lines.setdefault(home_id, TeamLine()), lines.setdefault(away_id, TeamLine())
    hp, ap = points_for(hg, ag, kind)
    for line, pts, gf, ga in ((home, hp, hg, ag), (away, ap, ag, hg)):
        line.gp += 1
        line.points += pts
        line.goals_for += gf
        line.goals_against += ga
        if pts == 3:
            line.reg_wins += 1
        elif pts == 2 and kind == "OT":
            line.ot_wins += 1
        elif pts == 2:
            line.so_wins += 1
        elif pts == 1:
            line.ot_losses += 1
        else:
            line.reg_losses += 1


def table(team_ids: list[int], results: list[Result]) -> dict[int, TeamLine]:
    """Every team's line, including teams that have not played."""
    lines = {t: TeamLine() for t in team_ids}
    for result in results:
        add_result(lines, result)
    return lines


def head_to_head(tied: list[int], results: list[Result]) -> dict[int, float]:
    """Share of available points each tied team earned in games among the tied teams."""
    group = set(tied)
    by_pair: dict[tuple[int, int], list[Result]] = defaultdict(list)
    for r in results:
        if r[0] in group and r[1] in group:
            by_pair[(min(r[0], r[1]), max(r[0], r[1]))].append(r)
    earned: dict[int, int] = dict.fromkeys(tied, 0)
    available: dict[int, int] = dict.fromkeys(tied, 0)
    for (a, b), games in by_pair.items():
        hosted_a = sum(1 for g in games if g[0] == a)
        hosted_b = len(games) - hosted_a
        extra_host = a if hosted_a > hosted_b else b
        extra = abs(hosted_a - hosted_b)
        for g in games:
            if extra > 0 and g[0] == extra_host:
                extra -= 1  # the odd game: the first one in the city with more meetings
                continue
            hp, ap = points_for(g[2], g[3], g[4])
            earned[g[0]] += hp
            earned[g[1]] += ap
            available[g[0]] += 3
            available[g[1]] += 3
    return {t: (earned[t] / available[t] if available[t] else 0.0) for t in tied}


def _key(line: TeamLine) -> tuple:
    return (
        line.points,
        line.points_pct,
        line.reg_wins,
        line.reg_wins + line.ot_wins,
        line.wins,
    )


def rank(
    team_ids: list[int],
    lines: dict[int, TeamLine],
    results: list[Result],
    rng: random.Random | None = None,
) -> list[int]:
    """`team_ids` best first. `results` is only read when teams are tied on the first five
    counts. Without `rng` the last resort is the lower team id, so the order is repeatable."""
    groups: dict[tuple, list[int]] = defaultdict(list)
    for t in team_ids:
        groups[_key(lines[t])].append(t)
    ordered: list[int] = []
    for key in sorted(groups, reverse=True):
        tied = groups[key]
        if len(tied) > 1:
            h2h = head_to_head(tied, results)
            last = {t: (rng.random() if rng else -t) for t in tied}
            tied.sort(
                key=lambda t: (h2h[t], lines[t].goal_diff, lines[t].goals_for, last[t]),
                reverse=True,
            )
        ordered.extend(tied)
    return ordered
