"""Preseason team ratings (the model's prior), built from players.

A port of PWHLByTheNumbers `analytics/player_projection.py` onto this repo's Postgres tables.
Why player-based: 2026-27 adds four expansion teams and moves many players, so last season's team
results say little about this season's teams. Each player is rated from past regular seasons
(recent seasons count more, small samples are pulled toward the position average), each team is
rebuilt from its current roster, and the team numbers are then pulled most of the way back to
league average, because backtests found the preseason signal is weak.

Run by hand; production never runs this. It writes the small JSON the worker job loads:

    uv run python -m undertow.predict.prior            # print the table
    uv run python -m undertow.predict.prior --write    # also write prior_2026_27.json

Difference from the original: it used the 2026-27 preseason games (season 10) as a light nudge
and took rosters from the live feed. Preseason box scores are not in this database, so that
input is skipped, and rosters come from `player.pro_team_id` (kept current by the roster sync).
"""

import argparse
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean

from sqlalchemy import text
from sqlalchemy.engine import Connection

from undertow.data.models.competition import PWHL_ID
from undertow.predict.game_model import League, calibrate_league

PRIOR_PATH = Path(__file__).parent / "prior_2026_27.json"
PRIOR_CODE_VERSION = "prior-1.0"

# (season id, recency weight): 8 = 2025-26, 5 = 2024-25, 1 = 2024.
LIVE_TARGET = 11
LIVE_HISTORY = [(8, 1.0), (5, 0.5), (1, 0.25)]

# Knobs, unchanged from player_projection.py.
OFF_WEIGHTS = {"goals": 0.4, "assists": 0.3, "shots": 0.3}
K_SKATER = 15  # games of prior for skater offence
K_DEFENSE = 30  # games of prior for the (noisy) defensive proxy
K_GOALIE = 500  # shots of prior for goalie save %
LINEUP = {"F": 12, "D": 6}
GOALIE_SHARE = (0.65, 0.35)
REGRESS_ATTACK = 0.25  # share of a team's distance from average that is kept
REGRESS_DEFENSE = 0.5


def _rows(conn: Connection, sql: str, **params):
    return conn.execute(text(sql), params).mappings().all()


def _league_context(conn: Connection, season_id: int) -> dict:
    """Per-season league averages, so seasons with different scoring are comparable."""
    g = _rows(
        conn,
        "SELECT count(*) AS n FROM game WHERE season_id = :s AND status = 'final'",
        s=season_id,
    )[0]
    sk = _rows(
        conn,
        """
        SELECT count(*) AS sg, sum(s.goals) AS goals, sum(s.assists) AS assists,
               sum(s.shots) AS shots
        FROM skater_game_stats s
        JOIN game g ON g.id = s.game_id
        JOIN player p ON p.id = s.player_id
        WHERE g.season_id = :s AND g.status = 'final' AND p.position IN ('F', 'D')
        """,
        s=season_id,
    )[0]
    gl = _rows(
        conn,
        """
        SELECT sum(s.saves) AS sv, sum(s.shots_against) AS sa
        FROM goalie_game_stats s JOIN game g ON g.id = s.game_id
        WHERE g.season_id = :s AND g.status = 'final'
        """,
        s=season_id,
    )[0]
    team_games = 2 * int(g["n"])
    sg = float(sk["sg"])
    return {
        "g_per_sg": float(sk["goals"]) / sg,
        "a_per_sg": float(sk["assists"]) / sg,
        "s_per_sg": float(sk["shots"]) / sg,
        "sa_per_tg": float(sk["shots"]) / team_games,
        "sv_pct": float(gl["sv"]) / float(gl["sa"]),
    }


def _team_sa_index(conn: Connection, season_id: int, sa_per_tg: float) -> dict[int, float]:
    """Shots against per game for each team, relative to league average."""
    rows = _rows(
        conn,
        """
        SELECT x.tid, count(DISTINCT x.game_id) AS gp, sum(p.shots) AS sa
        FROM (SELECT id AS game_id, home_team_id AS tid, away_team_id AS oid FROM game
                WHERE season_id = :s AND status = 'final'
              UNION ALL
              SELECT id, away_team_id, home_team_id FROM game
                WHERE season_id = :s AND status = 'final') x
        JOIN skater_game_stats p ON p.game_id = x.game_id AND p.team_id = x.oid
        GROUP BY x.tid
        """,
        s=season_id,
    )
    return {r["tid"]: (float(r["sa"]) / r["gp"]) / sa_per_tg for r in rows}


@dataclass
class PlayerRating:
    player_id: int
    name: str
    pos: str  # F / D / G
    hist_gp: float  # recency-weighted games of history
    off: float = 1.0  # skater offence index (1.0 = average veteran)
    dfn: float = 1.0  # skater shots-against index (lower is better)
    sv: float = 0.0  # goalie projected save %
    rookie: bool = False


def build_player_ratings(
    conn: Connection, history: list[tuple[int, float]]
) -> tuple[dict[int, PlayerRating], dict]:
    """Rate every player who appears in the history seasons. Returns (ratings, priors); the
    priors are what a player with no history gets."""
    ctx = {s: _league_context(conn, s) for s, _ in history}
    sa_idx = {s: _team_sa_index(conn, s, ctx[s]["sa_per_tg"]) for s, _ in history}
    hist_seasons = [s for s, _ in history]
    first_hist = min(hist_seasons)

    sk = defaultdict(lambda: {"gp": 0.0, "off": 0.0, "dfn": 0.0})
    meta: dict[int, dict] = {}
    first_season: dict[int, int] = {}
    per_season_off: dict[int, dict[int, tuple[int, float]]] = defaultdict(dict)

    for s, w in history:
        c = ctx[s]
        for r in _rows(
            conn,
            """
            SELECT s.player_id, s.team_id, p.first_name, p.last_name, p.position,
                   count(*) AS gp, sum(s.goals) AS g, sum(s.assists) AS a, sum(s.shots) AS sh
            FROM skater_game_stats s
            JOIN game g ON g.id = s.game_id
            JOIN player p ON p.id = s.player_id
            WHERE g.season_id = :s AND g.status = 'final' AND p.position IN ('F', 'D')
            GROUP BY s.player_id, s.team_id, p.first_name, p.last_name, p.position
            """,
            s=s,
        ):
            pid, gp = r["player_id"], int(r["gp"])
            off_sum = (
                OFF_WEIGHTS["goals"] * float(r["g"]) / c["g_per_sg"]
                + OFF_WEIGHTS["assists"] * float(r["a"]) / c["a_per_sg"]
                + OFF_WEIGHTS["shots"] * float(r["sh"]) / c["s_per_sg"]
            )
            d = sk[pid]
            d["gp"] += w * gp
            d["off"] += w * off_sum
            d["dfn"] += w * gp * sa_idx[s].get(r["team_id"], 1.0)
            meta[pid] = {"name": f"{r['first_name']} {r['last_name']}", "pos": r["position"]}
            first_season[pid] = min(first_season.get(pid, s), s)
            prev = per_season_off[s].get(pid, (0, 0.0))
            per_season_off[s][pid] = (prev[0] + gp, prev[1] + off_sum)

    # Veteran mean vs first-season mean, by position. The earliest history season cannot
    # identify first-timers (everyone is new), so it is left out of the rookie average.
    def pooled(pids_by_season: dict[int, list[int]], pos: str) -> float:
        gp = off = 0.0
        for s, pids in pids_by_season.items():
            for pid in pids:
                if meta[pid]["pos"] != pos:
                    continue
                g_, o_ = per_season_off[s][pid]
                gp += g_
                off += o_
        return off / gp if gp else 1.0

    rookies_by_season = {
        s: [p for p in per_season_off[s] if first_season[p] == s]
        for s in hist_seasons
        if s != first_hist
    }
    vets_by_season = {
        s: [p for p in per_season_off[s] if first_season[p] < s or s == first_hist]
        for s in hist_seasons
    }
    priors: dict = {"off": {}, "off_rookie": {}}
    for pos in ("F", "D"):
        priors["off"][pos] = pooled(vets_by_season, pos)
        priors["off_rookie"][pos] = (
            pooled(rookies_by_season, pos) if rookies_by_season else priors["off"][pos] * 0.8
        )

    ratings: dict[int, PlayerRating] = {}
    for pid, d in sk.items():
        pos = meta[pid]["pos"]
        prior = priors["off"][pos]
        ratings[pid] = PlayerRating(
            player_id=pid,
            name=meta[pid]["name"],
            pos=pos,
            hist_gp=d["gp"],
            off=(d["off"] + K_SKATER * prior) / (d["gp"] + K_SKATER),
            dfn=(d["dfn"] + K_DEFENSE * 1.0) / (d["gp"] + K_DEFENSE),
        )

    gl = defaultdict(lambda: {"sv": 0.0, "sa": 0.0, "gp": 0.0})
    gl_first: dict[int, int] = {}
    gl_season: dict[int, dict[int, tuple[float, float]]] = defaultdict(dict)
    for s, w in history:
        for r in _rows(
            conn,
            """
            SELECT s.player_id, p.first_name, p.last_name, count(*) AS gp,
                   sum(s.saves) AS sv, sum(s.shots_against) AS sa
            FROM goalie_game_stats s JOIN game g ON g.id = s.game_id
            JOIN player p ON p.id = s.player_id
            WHERE g.season_id = :s AND g.status = 'final' AND s.toi_seconds > 0
            GROUP BY s.player_id, p.first_name, p.last_name
            """,
            s=s,
        ):
            pid = r["player_id"]
            gl[pid]["sv"] += w * float(r["sv"])
            gl[pid]["sa"] += w * float(r["sa"])
            gl[pid]["gp"] += w * int(r["gp"])
            meta[pid] = {"name": f"{r['first_name']} {r['last_name']}", "pos": "G"}
            gl_first[pid] = min(gl_first.get(pid, s), s)
            gl_season[s][pid] = (float(r["sv"]), float(r["sa"]))

    total_w = sum(w for _, w in history)
    lg_sv = sum(ctx[s]["sv_pct"] * w for s, w in history) / total_w
    rk_sv = rk_sa = 0.0
    for s in hist_seasons:
        if s == first_hist:
            continue
        for pid, (sv, sa) in gl_season[s].items():
            if gl_first[pid] == s:
                rk_sv += sv
                rk_sa += sa
    priors["sv"] = lg_sv
    priors["sv_rookie"] = rk_sv / rk_sa if rk_sa > 300 else lg_sv - 0.010
    for pid, d in gl.items():
        ratings[pid] = PlayerRating(
            player_id=pid,
            name=meta[pid]["name"],
            pos="G",
            hist_gp=d["gp"],
            sv=(d["sv"] + K_GOALIE * lg_sv) / (d["sa"] + K_GOALIE),
        )
    return ratings, priors


# ---- rosters ----


def current_rosters(conn: Connection) -> dict[int, list[dict]]:
    """{team id: [{player_id, name, pos}]} from the roster sync's `player.pro_team_id`."""
    out: dict[int, list[dict]] = defaultdict(list)
    for r in _rows(
        conn,
        """
        SELECT id, pro_team_id, first_name, last_name, position FROM player
        WHERE pro_team_id IS NOT NULL AND position IN ('F', 'D', 'G')
        """,
    ):
        out[r["pro_team_id"]].append(
            {
                "player_id": r["id"],
                "name": f"{r['first_name']} {r['last_name']}",
                "pos": r["position"],
            }
        )
    return dict(out)


def hindsight_rosters(conn: Connection, season_id: int) -> dict[int, list[dict]]:
    """Everyone who dressed for a team in a past season. Used only by the backtest; it is a small
    leak (it knows who made the team), the same one the original backtest accepted."""
    out: dict[int, list[dict]] = defaultdict(list)
    for r in _rows(
        conn,
        """
        SELECT x.team_id, x.player_id, p.first_name, p.last_name, p.position
        FROM (SELECT s.team_id, s.player_id FROM skater_game_stats s
                JOIN game g ON g.id = s.game_id WHERE g.season_id = :s
              UNION
              SELECT s.team_id, s.player_id FROM goalie_game_stats s
                JOIN game g ON g.id = s.game_id WHERE g.season_id = :s) x
        JOIN player p ON p.id = x.player_id
        WHERE p.position IN ('F', 'D', 'G')
        """,
        s=season_id,
    ):
        out[r["team_id"]].append(
            {
                "player_id": r["player_id"],
                "name": f"{r['first_name']} {r['last_name']}",
                "pos": r["position"],
            }
        )
    return dict(out)


# ---- team ratings ----


@dataclass
class TeamPrior:
    team_id: int
    attack: float
    goals_against_idx: float  # lower is better
    team_sv: float
    lineup: list[PlayerRating] = field(default_factory=list)
    goalies: list[PlayerRating] = field(default_factory=list)
    n_new: int = 0  # lineup players with no PWHL history


def build_team_priors(
    rosters: dict[int, list[dict]],
    ratings: dict[int, PlayerRating],
    priors: dict,
    regress_attack: float = REGRESS_ATTACK,
    regress_defense: float = REGRESS_DEFENSE,
) -> dict[int, TeamPrior]:
    raw = {}
    for team_id, roster in rosters.items():
        by_pos: dict[str, list[PlayerRating]] = defaultdict(list)
        for p in roster:
            r = ratings.get(p["player_id"])
            # A player listed at a new position keeps her old rating only if it fits.
            if r is None or r.pos != p["pos"]:
                if p["pos"] == "G":
                    r = PlayerRating(
                        p["player_id"], p["name"], "G", 0.0, sv=priors["sv_rookie"], rookie=True
                    )
                else:
                    base = r.off if r is not None and r.pos != "G" else None
                    r = PlayerRating(
                        p["player_id"],
                        p["name"],
                        p["pos"],
                        r.hist_gp if base is not None else 0.0,
                        off=base if base is not None else priors["off_rookie"][p["pos"]],
                        dfn=r.dfn if base is not None else 1.0,
                        rookie=base is None,
                    )
            by_pos[r.pos].append(r)

        lineup: list[PlayerRating] = []
        for pos, n in LINEUP.items():
            picks = sorted(by_pos[pos], key=lambda r: (r.off, r.hist_gp), reverse=True)[:n]
            while len(picks) < n:  # thin roster: fill with replacement-level rookies
                picks.append(
                    PlayerRating(
                        -1, "replacement", pos, 0.0, off=priors["off_rookie"][pos], rookie=True
                    )
                )
            lineup += picks
        # Starter = the most proven goalie (history-weighted games), not just the best save %.
        gs = sorted(by_pos["G"], key=lambda r: (r.hist_gp, r.sv), reverse=True)[:2]
        while len(gs) < 2:
            gs.append(
                PlayerRating(-1, "replacement", "G", 0.0, sv=priors["sv_rookie"], rookie=True)
            )
        if gs[1].sv > gs[0].sv + 0.010 and gs[1].hist_gp >= 10:  # clearly better backup starts
            gs = [gs[1], gs[0]]

        team_sv = GOALIE_SHARE[0] * gs[0].sv + GOALIE_SHARE[1] * gs[1].sv
        raw[team_id] = (
            mean(r.off for r in lineup),
            mean(r.dfn for r in lineup),
            team_sv,
            lineup,
            gs,
        )

    lg_sv = priors["sv"]
    att_mean = mean(v[0] for v in raw.values())
    ga_raw = {t: v[1] * (1 - v[2]) / (1 - lg_sv) for t, v in raw.items()}
    ga_mean = mean(ga_raw.values())
    teams = {}
    for t, (att, _sa, sv, lineup, gs) in raw.items():
        teams[t] = TeamPrior(
            team_id=t,
            attack=1 + regress_attack * (att / att_mean - 1),
            goals_against_idx=1 + regress_defense * (ga_raw[t] / ga_mean - 1),
            team_sv=sv,
            lineup=lineup,
            goalies=gs,
            n_new=sum(1 for r in lineup if r.rookie or r.hist_gp == 0),
        )
    return teams


def team_priors_for(
    conn: Connection, history: list[tuple[int, float]], rosters: dict[int, list[dict]]
) -> dict[int, TeamPrior]:
    ratings, priors = build_player_ratings(conn, history)
    return build_team_priors(rosters, ratings, priors)


# ---- league constants ----


def league_history(conn: Connection, season_ids: list[int]) -> dict:
    """Pooled league facts from finished games of the given seasons.

    Regulation goals: in an overtime or shootout game both teams had the loser's score after
    regulation, because the winner's final total includes the deciding goal.
    """
    rows = _rows(
        conn,
        """
        SELECT home_goals AS h, away_goals AS a, result_type AS rt FROM game
        WHERE season_id = ANY(:s) AND status = 'final'
        """,
        s=season_ids,
    )
    n = len(rows)
    extra = [r for r in rows if r["rt"] in ("OT", "SO")]
    reg_goals = sum(
        2 * min(r["h"], r["a"]) if r["rt"] in ("OT", "SO") else r["h"] + r["a"] for r in rows
    )
    return {
        "seasons": season_ids,
        "games": n,
        "reg_gpg": reg_goals / (2 * n),
        "ot_rate": len(extra) / n,
        "home_win_rate": sum(1 for r in rows if r["h"] > r["a"]) / n,
        "so_share": sum(1 for r in extra if r["rt"] == "SO") / len(extra) if extra else 0.23,
        "home_ot_win_rate": (
            sum(1 for r in extra if r["h"] > r["a"]) / len(extra) if extra else 0.5
        ),
        "reg_home_goal_ratio": (
            sum(min(r["h"], r["a"]) if r["rt"] in ("OT", "SO") else r["h"] for r in rows)
            / sum(min(r["h"], r["a"]) if r["rt"] in ("OT", "SO") else r["a"] for r in rows)
        ),
    }


def league_from_history(hist: dict, ot_tilt: float = 0.5) -> League:
    return calibrate_league(
        hist["reg_gpg"], hist["ot_rate"], hist["home_win_rate"], ot_tilt, hist["so_share"]
    )


# ---- entry point ----


def build_live(conn: Connection) -> dict:
    seasons = [s for s, _ in LIVE_HISTORY]
    hist = league_history(conn, seasons)
    league = league_from_history(hist)
    teams = team_priors_for(conn, LIVE_HISTORY, current_rosters(conn))
    codes = {
        r["id"]: r["code"]
        for r in _rows(conn, f"SELECT id, code FROM pro_team WHERE competition_id = {PWHL_ID}")
    }
    return {
        "what": "Preseason team ratings and league constants for the game model. Derived "
        "numbers only. Written by undertow.predict.prior; do not edit by hand.",
        "code_version": PRIOR_CODE_VERSION,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "target_season_id": LIVE_TARGET,
        "inputs": {
            "history": [{"season_id": s, "weight": w} for s, w in LIVE_HISTORY],
            "rosters": "player.pro_team_id at build time",
            "preseason_games": "not used (season 10 box scores are not in this database)",
            "knobs": {
                "off_weights": OFF_WEIGHTS,
                "k_skater": K_SKATER,
                "k_defense": K_DEFENSE,
                "k_goalie": K_GOALIE,
                "goalie_share": GOALIE_SHARE,
                "regress_attack": REGRESS_ATTACK,
                "regress_defense": REGRESS_DEFENSE,
            },
        },
        "league_history": {
            k: (round(v, 5) if isinstance(v, float) else v) for k, v in hist.items()
        },
        "league": {
            "gpg": round(league.gpg, 4),
            "home_factor": round(league.home_factor, 4),
            "diag": round(league.diag, 4),
            "ot_tilt": league.ot_tilt,
            "so_share": round(league.so_share, 4),
        },
        "teams": {
            str(t): {
                "code": codes.get(t, str(t)),
                "attack": round(p.attack, 4),
                "goals_against_idx": round(p.goals_against_idx, 4),
                "team_sv": round(p.team_sv, 4),
                "new_in_lineup": p.n_new,
                "projected_starter_id": p.goalies[0].player_id
                if p.goalies[0].player_id > 0
                else None,
                "projected_starter": p.goalies[0].name,
            }
            for t, p in sorted(teams.items())
        },
    }


def main() -> None:
    from undertow.data import get_engine

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help=f"write {PRIOR_PATH.name}")
    args = ap.parse_args()
    with get_engine().connect() as conn:
        out = build_live(conn)
    print(json.dumps({k: out[k] for k in ("league_history", "league")}, indent=2))
    print(f"\n{'Team':<5}{'attack':>8}{'GA idx':>8}{'strength':>10}{'SV%':>7}{'new':>5}  starter")
    for t in sorted(
        out["teams"].values(), key=lambda t: t["attack"] / t["goals_against_idx"], reverse=True
    ):
        strength = math.log(t["attack"] / t["goals_against_idx"])
        print(
            f"{t['code']:<5}{t['attack']:>8.3f}{t['goals_against_idx']:>8.3f}{strength:>+10.3f}"
            f"{t['team_sv']:>7.3f}{t['new_in_lineup']:>5}  {t['projected_starter']}"
        )
    if args.write:
        PRIOR_PATH.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"\nwrote {PRIOR_PATH}")


if __name__ == "__main__":
    main()
