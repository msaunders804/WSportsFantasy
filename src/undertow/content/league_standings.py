"""Standings for a league whose matches are won by sets (volleyball). Pure.

Ordered by the share of matches won. Teams level on that are separated the way LOVB states
(docs/feed_lovb.md): by the matches between the tied teams, then the sets and the points in
those matches, then sets and points over the whole season.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Result:
    """One finished match. `sets` holds (home points, away points) for each set."""

    home_id: int
    away_id: int
    home_sets: int
    away_sets: int
    sets: tuple[tuple[int, int], ...] = ()


@dataclass
class Row:
    team_id: int
    played: int = 0
    wins: int = 0
    losses: int = 0
    sets_won: int = 0
    sets_lost: int = 0
    points_won: int = 0
    points_lost: int = 0
    rank: int = 0
    by_opponent: dict[int, "Row"] = field(default_factory=dict, repr=False)

    @property
    def win_pct(self) -> float:
        return self.wins / self.played if self.played else 0.0

    @property
    def set_ratio(self) -> float:
        total = self.sets_won + self.sets_lost
        return self.sets_won / total if total else 0.0

    @property
    def point_ratio(self) -> float:
        total = self.points_won + self.points_lost
        return self.points_won / total if total else 0.0

    def add(self, won: bool, sets_for: int, sets_against: int, pts_for: int, pts_against: int):
        self.played += 1
        self.wins += won
        self.losses += not won
        self.sets_won += sets_for
        self.sets_lost += sets_against
        self.points_won += pts_for
        self.points_lost += pts_against


def tally(team_ids: list[int], results: list[Result]) -> dict[int, Row]:
    rows = {team_id: Row(team_id) for team_id in team_ids}
    for r in results:
        if r.home_id not in rows or r.away_id not in rows or r.home_sets == r.away_sets:
            continue
        home_pts, away_pts = sum(h for h, _ in r.sets), sum(a for _, a in r.sets)
        sides = (
            (r.home_id, r.away_id, r.home_sets, r.away_sets, home_pts, away_pts),
            (r.away_id, r.home_id, r.away_sets, r.home_sets, away_pts, home_pts),
        )
        for team, other, sets_for, sets_against, pts_for, pts_against in sides:
            won = sets_for > sets_against
            rows[team].add(won, sets_for, sets_against, pts_for, pts_against)
            versus = rows[team].by_opponent.setdefault(other, Row(other))
            versus.add(won, sets_for, sets_against, pts_for, pts_against)
    return rows


def _among(row: Row, group: set[int]) -> Row:
    """A team's record in matches against the other teams in `group`."""
    total = Row(row.team_id)
    for other, versus in row.by_opponent.items():
        if other in group:
            total.played += versus.played
            total.wins += versus.wins
            total.losses += versus.losses
            total.sets_won += versus.sets_won
            total.sets_lost += versus.sets_lost
            total.points_won += versus.points_won
            total.points_lost += versus.points_lost
    return total


def order(rows: list[Row]) -> list[Row]:
    """Best first, with `rank` set. Teams that nothing separates keep the order given."""
    ranked: list[Row] = []
    for pct in sorted({r.win_pct for r in rows}, reverse=True):
        tied = [r for r in rows if r.win_pct == pct]
        group = {r.team_id for r in tied}
        head = {r.team_id: _among(r, group) for r in tied}

        def key(r: Row, head=head) -> tuple:
            h = head[r.team_id]
            return (-h.win_pct, -h.set_ratio, -h.point_ratio, -r.set_ratio, -r.point_ratio)

        ranked.extend(sorted(tied, key=key) if len(tied) > 1 else tied)
    for i, row in enumerate(ranked, start=1):
        row.rank = i
    return ranked


def standings(team_ids: list[int], results: list[Result]) -> list[Row]:
    """Every team, best first, including teams that have not played."""
    return order(list(tally(team_ids, results).values()))
