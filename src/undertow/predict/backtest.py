"""Rolling-origin backtest of the game model against simple baselines. Run by hand:

    uv run python -m undertow.predict.backtest            # tables for the chosen knobs
    uv run python -m undertow.predict.backtest --tune     # also the small grid on seasons 1 and 5
    uv run python -m undertow.predict.backtest --write    # also write backtest_results.json

Every game of seasons 1, 5 and 8 is predicted using only what was known before that game day:
- ratings from that season's games on earlier (Eastern) days only;
- a preseason prior built only from earlier seasons (season 1 has none: all teams equal);
- league constants (goals, home edge H, tie factor d) from earlier seasons only. Season 1 has no
  earlier season, so it uses outside round numbers (FIRST_SEASON_LEAGUE below).

One known leak, inherited from the original projection's backtest: the prior for seasons 5 and 8
is built from the players who went on to dress that season ("hindsight rosters"), because
opening-day rosters are not stored. It favours the model and the prior-only baseline equally.

Tuning rule: only the knobs in GRID, chosen on seasons 1 and 5; season 8 is looked at once.
"""

import argparse
import itertools
import json
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from undertow.predict import MODEL_VERSION, inputs, prior
from undertow.predict.game_model import (
    League,
    Params,
    Prior,
    TeamStats,
    calibrate_league,
    game_probs,
    team_ratings,
)

EASTERN = ZoneInfo("America/New_York")
RESULTS_PATH = Path(__file__).parent / "backtest_results.json"

SEASONS = [1, 5, 8]
TUNE_SEASONS = [1, 5]
# Prior for each season from earlier seasons only (same configs as player_projection.BACKTESTS).
PRIOR_HISTORY: dict[int, list[tuple[int, float]]] = {1: [], 5: [(1, 1.0)], 8: [(5, 1.0), (1, 0.5)]}
# Before the PWHL existed there was no PWHL data: round numbers typical of pro hockey.
FIRST_SEASON_LEAGUE = {"reg_gpg": 2.5, "ot_rate": 0.23, "home_win_rate": 0.54, "so_share": 0.33}
# The fixed rates the plan names for the simple baselines (pooled over all three seasons, so
# these baselines get a small peek at the answers; that only makes them harder to beat).
HOME_RATE, OT_RATE = 0.546, 0.273

GRID = {
    "k_shots": [3.0, 6.0, 12.0, 24.0],
    "k_finish": [25.0, 50.0, 100.0],
    "k_save": [15.0, 30.0, 60.0],
    "ot_tilt": [0.0, 0.5, 1.0],
}
# Chosen once from the grid on seasons 1 and 5 (see docs/decisions.md, 2026-12-08).
CHOSEN = {"k_shots": 6.0, "k_finish": 50.0, "k_save": 30.0, "ot_tilt": 0.5}

ELO_K, ELO_START = 20.0, 1500.0
ELO_HOME_ORIGINAL = 100.0  # elo_baseline.py as written; implies about a 64% home win rate
ELO_HOME_FAIR = 400 * math.log10(HOME_RATE / (1 - HOME_RATE))  # about 32 points
ELO_CARRY = 0.5  # share of last season's rating kept by the "fair" Elo


@dataclass
class Pred:
    """Three-way probabilities for one game: home regulation win, tie, away regulation win,
    plus the overall home win probability."""

    p_home_reg: float
    p_ot: float
    p_away_reg: float
    p_home_win: float


def flat(p_home_win: float) -> Pred:
    """A baseline that only gives a win probability: assume the league overtime rate and split
    overtime games evenly."""
    reg = p_home_win - OT_RATE / 2
    return Pred(reg, OT_RATE, 1 - OT_RATE - reg, p_home_win)


def from_model(home, away, league: League) -> Pred:
    p = game_probs(home, away, league)
    return Pred(p.p_home_reg, p.p_ot, p.p_away_reg, p.p_home_win)


@dataclass
class SeasonData:
    season_id: int
    games: list[dict]  # oldest first, with "day" (Eastern date)
    priors: dict[int, Prior]
    league_facts: dict  # from earlier seasons only


def load(session: Session) -> dict[int, SeasonData]:
    conn = session.connection()
    out = {}
    for season_id in SEASONS:
        games = inputs.finished_games(session, season_id)
        for g in games:
            g["day"] = g["start_utc"].astimezone(EASTERN).date()
        history = PRIOR_HISTORY[season_id]
        if history:
            teams = prior.team_priors_for(conn, history, prior.hindsight_rosters(conn, season_id))
            priors = {t: Prior(p.attack, p.goals_against_idx) for t, p in teams.items()}
            facts = prior.league_history(conn, [s for s, _ in history])
        else:
            priors, facts = {}, dict(FIRST_SEASON_LEAGUE)
        out[season_id] = SeasonData(season_id, games, priors, facts)
    return out


def league_for(facts: dict, ot_tilt: float) -> League:
    return calibrate_league(
        facts["reg_gpg"], facts["ot_rate"], facts["home_win_rate"], ot_tilt, facts["so_share"]
    )


def model_preds(data: SeasonData, params: Params, ot_tilt: float, update: bool = True) -> list:
    """Predict each game from ratings built on earlier days only. `update=False` is the
    prior-only baseline (ratings never move)."""
    league = league_for(data.league_facts, ot_tilt)
    teams = {g["home_team_id"] for g in data.games} | {g["away_team_id"] for g in data.games}
    priors = {t: data.priors.get(t, Prior()) for t in teams}
    stats: dict[int, TeamStats] = {}
    preds = []
    for _day, day_games in itertools.groupby(data.games, key=lambda g: g["day"]):
        day_games = list(day_games)
        ratings = team_ratings(priors, stats if update else {}, params)
        for g in day_games:
            preds.append(from_model(ratings[g["home_team_id"]], ratings[g["away_team_id"]], league))
        for g in day_games:
            inputs.add_game(stats, g)
    return preds


def elo_preds(seasons: dict[int, SeasonData], home_adv: float, carry: float) -> dict[int, list]:
    """Elo as in PWHLByTheNumbers elo_baseline.py (K 20, overtime results count 0.75 / 0.25),
    updated game by game. `carry` keeps that share of a team's rating into the next season."""
    out: dict[int, list] = {}
    ratings: dict[int, float] = {}
    for season_id in SEASONS:
        ratings = {t: ELO_START + carry * (r - ELO_START) for t, r in ratings.items()}
        preds = []
        for _day, day_games in itertools.groupby(seasons[season_id].games, key=lambda g: g["day"]):
            day_games = list(day_games)
            expected = []
            for g in day_games:
                r_h = ratings.get(g["home_team_id"], ELO_START)
                r_a = ratings.get(g["away_team_id"], ELO_START)
                e_h = 1 / (1 + 10 ** ((r_a - r_h - home_adv) / 400))
                expected.append(e_h)
                preds.append(flat(e_h))
            for g, e_h in zip(day_games, expected, strict=True):
                home_won = g["home_goals"] > g["away_goals"]
                if g["result_type"] == "REG":
                    s_h = 1.0 if home_won else 0.0
                else:
                    s_h = 0.75 if home_won else 0.25
                h, a = g["home_team_id"], g["away_team_id"]
                ratings[h] = ratings.get(h, ELO_START) + ELO_K * (s_h - e_h)
                ratings[a] = ratings.get(a, ELO_START) - ELO_K * (s_h - e_h)
        out[season_id] = preds
    return out


# ---- scoring ----


def outcome(g: dict) -> tuple[int, int]:
    """(home won 0/1, three-way class: 0 home regulation, 1 overtime/shootout, 2 away regulation)"""
    home_won = int(g["home_goals"] > g["away_goals"])
    three = 1 if g["result_type"] in ("OT", "SO") else (0 if home_won else 2)
    return home_won, three


def per_game_logloss(preds: list[Pred], games: list[dict]) -> list[float]:
    return [
        -math.log(p.p_home_win if outcome(g)[0] else 1 - p.p_home_win)
        for p, g in zip(preds, games, strict=True)
    ]


def score(preds: list[Pred], games: list[dict]) -> dict:
    n = len(games)
    ll2 = sum(per_game_logloss(preds, games)) / n
    brier = sum((p.p_home_win - outcome(g)[0]) ** 2 for p, g in zip(preds, games, strict=True)) / n
    ll3 = (
        -sum(
            math.log((p.p_home_reg, p.p_ot, p.p_away_reg)[outcome(g)[1]])
            for p, g in zip(preds, games, strict=True)
        )
        / n
    )
    right = sum(
        (p.p_home_win > 0.5) == bool(outcome(g)[0]) for p, g in zip(preds, games, strict=True)
    )
    return {
        "games": n,
        "logloss": round(ll2, 4),
        "brier": round(brier, 4),
        "logloss_3way": round(ll3, 4),
        "accuracy": round(right / n, 3),
        "pred_ot_rate": round(sum(p.p_ot for p in preds) / n, 3),
        "actual_ot_rate": round(sum(outcome(g)[1] == 1 for g in games) / n, 3),
        "pred_home_win": round(sum(p.p_home_win for p in preds) / n, 3),
        "actual_home_win": round(sum(outcome(g)[0] for g in games) / n, 3),
    }


def calibration(preds: list[Pred], games: list[dict]) -> list[dict]:
    """Home win probability in 10-point bins: how often did the home team actually win?"""
    bins: dict[int, list[tuple[float, int]]] = {}
    for p, g in zip(preds, games, strict=True):
        bins.setdefault(min(int(p.p_home_win * 10), 9), []).append((p.p_home_win, outcome(g)[0]))
    return [
        {
            "bin": f"{b * 10}-{b * 10 + 10}%",
            "games": len(rows),
            "predicted": round(sum(p for p, _ in rows) / len(rows), 3),
            "actual": round(sum(y for _, y in rows) / len(rows), 3),
        }
        for b, rows in sorted(bins.items())
    ]


def paired_bootstrap(a: list[float], b: list[float], n: int = 5000, seed: int = 7) -> dict:
    """How sure are we that model `a` has lower log loss than `b`? Resamples games."""
    rng = random.Random(seed)
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    m = len(diffs)
    means = sorted(sum(rng.choices(diffs, k=m)) / m for _ in range(n))
    return {
        "mean_diff": round(sum(diffs) / m, 4),
        "p05": round(means[int(n * 0.05)], 4),
        "p95": round(means[int(n * 0.95)], 4),
        "share_of_resamples_model_better": round(sum(d < 0 for d in means) / n, 3),
    }


# ---- running ----


def all_models(seasons: dict[int, SeasonData], knobs: dict) -> dict[str, dict[int, list[Pred]]]:
    params = Params(knobs["k_shots"], knobs["k_finish"], knobs["k_save"])
    tilt = knobs["ot_tilt"]
    elo_orig = elo_preds(seasons, ELO_HOME_ORIGINAL, carry=0.0)
    elo_fair = elo_preds(seasons, ELO_HOME_FAIR, carry=ELO_CARRY)
    return {
        "model": {s: model_preds(d, params, tilt) for s, d in seasons.items()},
        "coin flip": {s: [flat(0.5)] * len(d.games) for s, d in seasons.items()},
        "home rate (54.6%)": {s: [flat(HOME_RATE)] * len(d.games) for s, d in seasons.items()},
        "prior only": {s: model_preds(d, params, tilt, update=False) for s, d in seasons.items()},
        "Elo (as in elo_baseline.py)": elo_orig,
        "Elo (fair home edge, 50% carry-over)": elo_fair,
    }


def pooled(by_season: dict[int, list], season_ids: list[int]) -> list:
    return [x for s in season_ids for x in by_season[s]]


def tune(seasons: dict[int, SeasonData]) -> list[dict]:
    games = pooled({s: d.games for s, d in seasons.items()}, TUNE_SEASONS)
    rows = []
    for combo in itertools.product(*GRID.values()):
        knobs = dict(zip(GRID, combo, strict=True))
        params = Params(knobs["k_shots"], knobs["k_finish"], knobs["k_save"])
        preds = pooled(
            {s: model_preds(seasons[s], params, knobs["ot_tilt"]) for s in TUNE_SEASONS},
            TUNE_SEASONS,
        )
        sc = score(preds, games)
        rows.append({**knobs, "logloss": sc["logloss"], "logloss_3way": sc["logloss_3way"]})
    return sorted(rows, key=lambda r: r["logloss"])


def run(session: Session, knobs: dict) -> dict:
    seasons = load(session)
    models = all_models(seasons, knobs)
    games = {s: d.games for s, d in seasons.items()}
    result: dict = {
        "model_version": MODEL_VERSION,
        "knobs": knobs,
        "league_by_season": {
            s: {
                "facts_from_earlier_seasons": {
                    k: (round(v, 4) if isinstance(v, float) else v)
                    for k, v in d.league_facts.items()
                },
                **{
                    k: round(v, 4)
                    for k, v in asdict(league_for(d.league_facts, knobs["ot_tilt"])).items()
                },
            }
            for s, d in seasons.items()
        },
        "scores": {},
    }
    for label, ids in [*[(f"season {s}", [s]) for s in SEASONS], ("pooled", SEASONS)]:
        result["scores"][label] = {
            name: score(pooled(preds, ids), pooled(games, ids)) for name, preds in models.items()
        }
    all_games = pooled(games, SEASONS)
    model_all = pooled(models["model"], SEASONS)
    result["calibration_pooled"] = calibration(model_all, all_games)
    model_ll = per_game_logloss(model_all, all_games)
    result["model_vs_baselines_pooled"] = {
        name: paired_bootstrap(model_ll, per_game_logloss(pooled(preds, SEASONS), all_games))
        for name, preds in models.items()
        if name != "model"
    }
    pooled_scores = result["scores"]["pooled"]
    beaten = {
        name: pooled_scores["model"]["logloss"] < sc["logloss"]
        for name, sc in pooled_scores.items()
        if name != "model"
    }
    bad_bins = [
        b
        for b in result["calibration_pooled"]
        if b["games"] >= 20 and abs(b["predicted"] - b["actual"]) > 0.10
    ]
    result["ship_rule"] = {
        "beats_each_baseline_on_pooled_logloss": beaten,
        "calibration_bins_off_by_more_than_10_points": bad_bins,
        "passed": all(beaten.values()) and not bad_bins,
    }
    return result


def print_result(result: dict) -> None:
    for label, table in result["scores"].items():
        n = table["model"]["games"]
        print(f"\n{label} ({n} games)")
        print(f"  {'':<38}{'logloss':>8}{'Brier':>8}{'3-way LL':>9}{'acc':>7}{'OT pred':>9}")
        for name, sc in table.items():
            print(
                f"  {name:<38}{sc['logloss']:>8.4f}{sc['brier']:>8.4f}{sc['logloss_3way']:>9.4f}"
                f"{sc['accuracy']:>7.3f}{sc['pred_ot_rate']:>9.3f}"
            )
        m = table["model"]
        print(
            f"  actual: overtime {m['actual_ot_rate']:.3f}, home win {m['actual_home_win']:.3f} "
            f"(model average {m['pred_home_win']:.3f})"
        )
    print("\ncalibration, pooled (model's home win probability)")
    for b in result["calibration_pooled"]:
        print(
            f"  {b['bin']:>8}  games {b['games']:>4}  predicted {b['predicted']:.3f}"
            f"  actual {b['actual']:.3f}"
        )
    print("\nmodel minus baseline, pooled log loss (negative = model better), paired bootstrap")
    for name, d in result["model_vs_baselines_pooled"].items():
        print(
            f"  {name:<38}{d['mean_diff']:>+8.4f}  90% range {d['p05']:+.4f} to {d['p95']:+.4f}"
            f"  model better in {d['share_of_resamples_model_better']:.0%} of resamples"
        )
    print("\nship rule:", json.dumps(result["ship_rule"], indent=2))


def main() -> None:
    from undertow.data.session import session_factory

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tune", action="store_true", help="print the grid on seasons 1 and 5")
    ap.add_argument("--write", action="store_true", help=f"write {RESULTS_PATH.name}")
    args = ap.parse_args()
    with session_factory()() as session:
        if args.tune:
            rows = tune(load(session))
            print(f"grid on seasons {TUNE_SEASONS}: {len(rows)} combinations, best and worst")
            for r in [*rows[:8], *rows[-3:]]:
                print(" ", r)
        result = run(session, CHOSEN)
    print_result(result)
    if args.write:
        RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {RESULTS_PATH}")


if __name__ == "__main__":
    main()
