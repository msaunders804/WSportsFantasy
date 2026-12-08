"""Season simulation: each team's chance of making the playoffs. Pure, standard library only.

Start from the real results so far, then play out every remaining game many times with the same
game model the single-game predictions use. Each run first draws every team's rating from its
uncertainty (one draw per run, so a team that is secretly better is better all season), then
samples each game, then ranks each conference with the league's tiebreak order. A team's playoff
chance is the share of runs in which it finishes in its conference's top `spots`.

Not modelled: the playoff bracket itself (no championship chances yet), injuries, trades, rest
and travel. Postponed games are simply played whenever they are on the schedule.
"""

import random
from dataclasses import dataclass, field

from undertow.predict.game_model import League, Rating, sample_game, sample_ratings
from undertow.predict.standings import Result, TeamLine, add_result, rank, table

SIM_VERSION = "season-sim-1.0"
PLAYOFF_SPOTS = 4  # per conference, 2026-27 format
DEFAULT_RUNS = 10_000
MAX_POINTS = 3 * 60  # histogram size; far above any real season


@dataclass(frozen=True)
class TeamOdds:
    team_id: int
    conference: str
    playoff_pct: float  # 0..1
    first_pct: float  # finishes first in its conference
    finish_pcts: tuple[float, ...]  # chance of each conference place, best first
    proj_points: float
    proj_points_lo: int  # 10th percentile
    proj_points_hi: int  # 90th percentile
    now: TeamLine = field(compare=False, default_factory=TeamLine)


def _percentile(hist: list[int], total: int, q: float) -> int:
    seen = 0
    for points, count in enumerate(hist):
        seen += count
        if seen >= q * total:
            return points
    return len(hist) - 1


def simulate_season(
    conference: dict[int, str],
    played: list[Result],
    remaining: list[tuple[int, int]],
    ratings: dict[int, Rating],
    league: League,
    rng: random.Random,
    runs: int = DEFAULT_RUNS,
    spots: int = PLAYOFF_SPOTS,
) -> dict[int, TeamOdds]:
    """`conference` maps every team to its conference; `remaining` is (home, away) pairs in
    schedule order. Every team in `conference` needs a rating."""
    teams = sorted(conference)
    by_conf: dict[str, list[int]] = {}
    for t in teams:
        by_conf.setdefault(conference[t], []).append(t)
    start = table(teams, played)
    made = dict.fromkeys(teams, 0)
    finishes = {t: [0] * len(by_conf[conference[t]]) for t in teams}
    hists = {t: [0] * (MAX_POINTS + 1) for t in teams}
    points_sum = dict.fromkeys(teams, 0)

    for _ in range(runs):
        drawn = sample_ratings(ratings, rng)
        lines = {t: TeamLine(**vars(line)) for t, line in start.items()}
        results = list(played)
        for home, away in remaining:
            g = sample_game(drawn[home], drawn[away], league, rng)
            result = (home, away, g.home_goals, g.away_goals, g.result_type)
            add_result(lines, result)
            results.append(result)
        for members in by_conf.values():
            for place, t in enumerate(rank(members, lines, results, rng)):
                finishes[t][place] += 1
                if place < spots:
                    made[t] += 1
        for t in teams:
            pts = lines[t].points
            points_sum[t] += pts
            hists[t][min(pts, MAX_POINTS)] += 1

    return {
        t: TeamOdds(
            team_id=t,
            conference=conference[t],
            playoff_pct=made[t] / runs,
            first_pct=finishes[t][0] / runs,
            finish_pcts=tuple(n / runs for n in finishes[t]),
            proj_points=points_sum[t] / runs,
            proj_points_lo=_percentile(hists[t], runs, 0.10),
            proj_points_hi=_percentile(hists[t], runs, 0.90),
            now=start[t],
        )
        for t in teams
    }
