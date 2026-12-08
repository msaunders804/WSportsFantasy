"""Backtest of the season simulation on past seasons. Run by hand:

    uv run python -m undertow.predict.season_backtest            # print the tables
    uv run python -m undertow.predict.season_backtest --write    # also write the results file

For seasons 1, 5 and 8, at four points in the season (before any game, and after a quarter, half
and three quarters of the games), the simulation is run using only what was known then: results
and box scores up to that point, the preseason projection built from earlier seasons, and league
constants from earlier seasons (the same inputs and the same known "hindsight rosters" leak as
`backtest.py`). Its playoff chances are scored against who really made it.

Past seasons had one table of 6 or 8 teams with the top 4 qualifying, not two conferences of 6,
so this checks the method, not this season's format. And it is only 20 team-seasons: treat the
numbers as a sanity check, not a measurement.

Baselines: "everyone equal" gives every team spots/teams. "Points so far" plays out the rest of
the season with all teams equal, so only the points already banked matter.
"""

import argparse
import json
import random
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from undertow.predict import backtest, inputs
from undertow.predict.game_model import Params, Prior, Rating, TeamStats, team_ratings
from undertow.predict.season_sim import PLAYOFF_SPOTS, SIM_VERSION, simulate_season
from undertow.predict.standings import Result, rank, table

RESULTS_PATH = Path(__file__).parent / "season_backtest_results.json"
CHECKPOINTS = (0.0, 0.25, 0.5, 0.75)
RUNS = 4000
BINS = ((0.0, 0.25), (0.25, 0.5), (0.5, 0.75), (0.75, 1.01))

_RESULTS = text(
    """
    SELECT id, home_team_id, away_team_id, home_goals, away_goals, result_type
    FROM game WHERE season_id = :season AND status = 'final' ORDER BY start_utc, id
    """
)


def season_results(session: Session, season_id: int) -> list[tuple[int, Result]]:
    return [
        (r.id, (r.home_team_id, r.away_team_id, r.home_goals, r.away_goals, r.result_type))
        for r in session.execute(_RESULTS, {"season": season_id})
    ]


def checkpoint_rows(session: Session, data: backtest.SeasonData, params: Params, seed: int) -> list:
    """One row per (checkpoint, team): the three methods' playoff chances, projected points, and
    what happened."""
    games = season_results(session, data.season_id)
    results = [r for _, r in games]
    teams = sorted({r[0] for r in results} | {r[1] for r in results})
    one_table = dict.fromkeys(teams, "all")
    final = table(teams, results)
    qualified = set(rank(teams, final, results)[:PLAYOFF_SPOTS])
    league = backtest.league_for(data.league_facts, backtest.CHOSEN["ot_tilt"])
    priors = {t: data.priors.get(t, Prior()) for t in teams}
    box = {g["id"]: g for g in data.games}
    rows = []
    for share in CHECKPOINTS:
        cut = round(len(games) * share)
        stats: dict[int, TeamStats] = {}
        for game_id, _ in games[:cut]:
            if game_id in box:
                inputs.add_game(stats, box[game_id])
        played = results[:cut]
        remaining = [(r[0], r[1]) for r in results[cut:]]
        ratings = team_ratings(priors, stats, params)
        flat = {t: Rating(0.0, 0.0, 0, 0.0) for t in teams}
        rng = random.Random(seed)
        model = simulate_season(one_table, played, remaining, ratings, league, rng, RUNS)
        banked = simulate_season(one_table, played, remaining, flat, league, rng, RUNS)
        for t in teams:
            rows.append(
                {
                    "season": data.season_id,
                    "share": share,
                    "team": t,
                    "made": t in qualified,
                    "model": model[t].playoff_pct,
                    "points_so_far": banked[t].playoff_pct,
                    "equal": PLAYOFF_SPOTS / len(teams),
                    "proj_points": model[t].proj_points,
                    "lo": model[t].proj_points_lo,
                    "hi": model[t].proj_points_hi,
                    "final_points": final[t].points,
                }
            )
    return rows


def brier(rows: list[dict], method: str) -> float:
    return sum((r[method] - r["made"]) ** 2 for r in rows) / len(rows)


def summarize(rows: list[dict]) -> dict:
    by_share = []
    for share in CHECKPOINTS:
        part = [r for r in rows if r["share"] == share]
        by_share.append(
            {
                "share": share,
                "teams": len(part),
                "brier": {m: round(brier(part, m), 4) for m in ("model", "points_so_far", "equal")},
                "points_mae": round(
                    sum(abs(r["proj_points"] - r["final_points"]) for r in part) / len(part), 2
                ),
                "inside_range": round(
                    sum(r["lo"] <= r["final_points"] <= r["hi"] for r in part) / len(part), 3
                ),
            }
        )
    bins = []
    for lo, hi in BINS:
        part = [r for r in rows if lo <= r["model"] < hi]
        if part:
            bins.append(
                {
                    "from": lo,
                    "to": min(hi, 1.0),
                    "teams": len(part),
                    "predicted": round(sum(r["model"] for r in part) / len(part), 3),
                    "made": round(sum(r["made"] for r in part) / len(part), 3),
                }
            )
    return {
        "sim_version": SIM_VERSION,
        "runs": RUNS,
        "seasons": sorted({r["season"] for r in rows}),
        "team_seasons": len({(r["season"], r["team"]) for r in rows}),
        "by_checkpoint": by_share,
        "calibration": bins,
        "brier_all": {m: round(brier(rows, m), 4) for m in ("model", "points_so_far", "equal")},
    }


def run(session: Session, params: Params | None = None, seed: int = 11) -> dict:
    params = params or Params()
    rows = []
    for data in backtest.load(session).values():
        rows.extend(checkpoint_rows(session, data, params, seed))
    return summarize(rows)


def main() -> None:
    from undertow.data.session import session_factory

    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--sigma0", type=float, default=Params().sigma0)
    parser.add_argument("--k-shots", type=float, default=Params().k_shots)
    args = parser.parse_args()
    with session_factory()() as session:
        result = run(session, Params(k_shots=args.k_shots, sigma0=args.sigma0))
    print(json.dumps(result, indent=2))
    if args.write:
        RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
