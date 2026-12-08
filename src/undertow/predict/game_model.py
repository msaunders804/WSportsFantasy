"""The game model: one set of pure functions used by game predictions, the season simulation and
the backtest. Standard library only.

Team ratings are on a log scale (0 = league average). A team's rating starts at the preseason
projection (the prior) and moves toward this season's numbers at a speed set by how repeatable
each number has been in the PWHL: shots quickly (k = 6 games), save percentage slowly (k = 30),
shooting percentage very slowly (k = 50). Standings points are not an input at all.

A game is two Poisson goal counts for regulation, with tied scores made more likely by a factor
`d` (independent Poisson gives about 19% ties; the PWHL has about 27%). A tie goes to overtime
or a shootout, close to a coin flip with a small tilt toward the stronger side.

See docs/decisions.md (2026-12-08) and the plan this implements:
PWHLByTheNumbers/docs/plans/prediction-model-rework.md, "Implementation spec: steps 1 and 2".
"""

import math
import random
from dataclasses import dataclass, replace

MAX_GOALS = 12  # score matrix covers 0..12 regulation goals a side
Z80 = 1.2816  # 10th / 90th percentile of a standard normal


@dataclass(frozen=True)
class League:
    """League-wide constants, estimated from past seasons (see prior.py)."""

    gpg: float  # regulation goals per team per game
    home_factor: float  # H: ratio of home to away expected goals between equal teams
    diag: float  # d: how much more likely a tied regulation score is than independent Poisson
    ot_tilt: float = 0.5  # 0 = overtime is a coin flip, 1 = fully proportional to goal rates
    so_share: float = 0.23  # share of tied games decided by shootout rather than in overtime


@dataclass(frozen=True)
class Params:
    """The few knobs. Tuned once on seasons 1 and 5 in backtest.py; do not add more."""

    k_shots: float = 6.0
    k_finish: float = 50.0
    k_save: float = 30.0
    sigma0: float = 0.10  # rating uncertainty (log scale) before any games


@dataclass(frozen=True)
class Prior:
    """Preseason projection for one team, multiplicative, 1.0 = league average."""

    attack: float = 1.0
    goals_against_idx: float = 1.0  # lower is better


@dataclass
class TeamStats:
    """One team's totals this season. Goals exclude the shootout-winner goal."""

    gp: int = 0
    shots_for: int = 0
    shots_against: int = 0
    goals_for: int = 0
    goals_against: int = 0


@dataclass(frozen=True)
class Rating:
    attack: float  # log scale, higher scores more
    defense: float  # log scale, higher allows more (worse)
    gp: int
    sd: float  # uncertainty of each of attack and defense, log scale

    @property
    def strength(self) -> float:
        return self.attack - self.defense


@dataclass(frozen=True)
class GameProbs:
    exp_goals_home: float
    exp_goals_away: float
    p_home_reg: float
    p_ot: float  # game is tied after regulation
    p_away_reg: float
    p_home_ot: float  # P(home wins | tied after regulation)
    top_scores: tuple[tuple[str, float], ...]  # most likely regulation scores, "home-away"

    @property
    def p_home_ot_win(self) -> float:
        return self.p_ot * self.p_home_ot

    @property
    def p_away_ot_win(self) -> float:
        return self.p_ot * (1 - self.p_home_ot)

    @property
    def p_home_win(self) -> float:
        return self.p_home_reg + self.p_home_ot_win


@dataclass(frozen=True)
class GameResult:
    home_goals: int
    away_goals: int
    result_type: str  # REG / OT / SO

    @property
    def home_points(self) -> int:
        if self.home_goals > self.away_goals:
            return 3 if self.result_type == "REG" else 2
        return 0 if self.result_type == "REG" else 1

    @property
    def away_points(self) -> int:
        return 3 - self.home_points


# ---- ratings ----


def team_ratings(
    priors: dict[int, Prior], stats: dict[int, TeamStats], params: Params | None = None
) -> dict[int, Rating]:
    """Ratings for every team in `priors` or `stats`, from the prior and this season's totals.

    A team with no games is exactly its prior. League averages for the ratios come from the same
    `stats` (this season only; earlier seasons are already inside the prior).
    """
    params = params or Params()
    played = [s for s in stats.values() if s.gp > 0]
    team_games = sum(s.gp for s in played)
    shots = sum(s.shots_for for s in played)
    goals = sum(s.goals_for for s in played)
    out: dict[int, Rating] = {}
    for team_id in set(priors) | set(stats):
        prior = priors.get(team_id, Prior())
        s = stats.get(team_id)
        gp = s.gp if s else 0
        attack, defense = math.log(prior.attack), math.log(prior.goals_against_idx)
        if gp > 0 and shots > 0:
            lg_shots = shots / team_games  # per team per game
            lg_sh = goals / shots
            w_shots = gp / (gp + params.k_shots)
            w_finish = gp / (gp + params.k_finish)
            w_save = gp / (gp + params.k_save)
            # One league-average game is added to each finishing rate so a shutout (zero goals)
            # has a finite log; the k weights do the real shrinking.
            sh_for = (s.goals_for + lg_sh * lg_shots) / (s.shots_for + lg_shots)
            sh_against = (s.goals_against + lg_sh * lg_shots) / (s.shots_against + lg_shots)
            sf_ratio = max(s.shots_for / gp, 1.0) / lg_shots
            sa_ratio = max(s.shots_against / gp, 1.0) / lg_shots
            attack = (1 - w_shots) * attack + w_shots * math.log(sf_ratio)
            defense = (1 - w_shots) * defense + w_shots * math.log(sa_ratio)
            if lg_sh > 0:
                attack += w_finish * math.log(sh_for / lg_sh)
                defense += w_save * math.log(sh_against / lg_sh)
        sd = params.sigma0 * math.sqrt(6 / (6 + gp))
        out[team_id] = Rating(attack=attack, defense=defense, gp=gp, sd=sd)
    return out


def sample_ratings(ratings: dict[int, Rating], rng: random.Random) -> dict[int, Rating]:
    """One draw of every team's rating from its uncertainty; a simulation run draws once."""
    return {
        t: replace(r, attack=rng.gauss(r.attack, r.sd), defense=rng.gauss(r.defense, r.sd))
        for t, r in ratings.items()
    }


# ---- one game ----


def expected_goals(home: Rating, away: Rating, league: League) -> tuple[float, float]:
    h = math.sqrt(league.home_factor)
    lam_home = league.gpg * h * math.exp(home.attack + away.defense)
    lam_away = league.gpg / h * math.exp(away.attack + home.defense)
    return lam_home, lam_away


def _poisson_pmf(lam: float) -> list[float]:
    p = [math.exp(-lam)]
    for k in range(1, MAX_GOALS + 1):
        p.append(p[-1] * lam / k)
    return p


def _home_ot_prob(lam_home: float, lam_away: float, league: League, playoff: bool) -> float:
    share = lam_home / (lam_home + lam_away)
    if playoff:  # sudden-death 5-on-5, no shootout
        return share
    return 0.5 + league.ot_tilt * (share - 0.5)


def probs_from_rates(
    lam_home: float, lam_away: float, league: League, playoff: bool = False
) -> GameProbs:
    ph, pa = _poisson_pmf(lam_home), _poisson_pmf(lam_away)
    home = tie = away = 0.0
    cells: list[tuple[float, int, int]] = []
    for x, px in enumerate(ph):
        for y, py in enumerate(pa):
            p = px * py
            if x == y:
                p *= league.diag
                tie += p
            elif x > y:
                home += p
            else:
                away += p
            cells.append((p, x, y))
    total = home + tie + away
    cells.sort(key=lambda c: (-c[0], c[1], c[2]))
    return GameProbs(
        exp_goals_home=lam_home,
        exp_goals_away=lam_away,
        p_home_reg=home / total,
        p_ot=tie / total,
        p_away_reg=away / total,
        p_home_ot=_home_ot_prob(lam_home, lam_away, league, playoff),
        top_scores=tuple((f"{x}-{y}", p / total) for p, x, y in cells[:3]),
    )


def game_probs(home: Rating, away: Rating, league: League, playoff: bool = False) -> GameProbs:
    return probs_from_rates(*expected_goals(home, away, league), league, playoff)


def home_win_range(home: Rating, away: Rating, league: League) -> tuple[float, float]:
    """10th and 90th percentile of the home win probability given rating uncertainty.

    The gap in strength between the two teams has four uncertain parts (two attacks, two
    defenses), so its sd is sqrt(2 sd_home^2 + 2 sd_away^2). The gap is moved by 1.28 sd each way.
    """
    lam_home, lam_away = expected_goals(home, away, league)
    shift = Z80 * math.sqrt(2 * home.sd**2 + 2 * away.sd**2) / 2
    lo = probs_from_rates(lam_home * math.exp(-shift), lam_away * math.exp(shift), league)
    hi = probs_from_rates(lam_home * math.exp(shift), lam_away * math.exp(-shift), league)
    return lo.p_home_win, hi.p_home_win


def _poisson_draw(lam: float, rng: random.Random) -> int:
    limit, k, p = math.exp(-lam), 0, rng.random()
    while p > limit:
        k += 1
        p *= rng.random()
    return k


def sample_game(
    home: Rating, away: Rating, league: League, rng: random.Random, playoff: bool = False
) -> GameResult:
    """Simulate one game. In overtime or a shootout the winner gets one extra goal, which is how
    the league counts goal differential."""
    lam_home, lam_away = expected_goals(home, away, league)
    while True:
        x, y = _poisson_draw(lam_home, rng), _poisson_draw(lam_away, rng)
        # Keeping every tie and a 1/d share of the rest is the diagonal-inflated distribution.
        if x == y or rng.random() < 1 / league.diag:
            break
    if x != y:
        return GameResult(x, y, "REG")
    home_wins = rng.random() < _home_ot_prob(lam_home, lam_away, league, playoff)
    kind = "OT" if playoff or rng.random() >= league.so_share else "SO"
    return GameResult(x + home_wins, y + (not home_wins), kind)


# ---- league constants from history ----


def calibrate_league(
    gpg: float, ot_rate: float, home_win_rate: float, ot_tilt: float = 0.5, so_share: float = 0.23
) -> League:
    """Find H and d so that two equal teams reproduce the league's overtime rate and home win
    rate. Both are found by bisection, alternating until they settle."""

    def solve(fn, lo: float, hi: float) -> float:
        for _ in range(60):
            mid = (lo + hi) / 2
            if fn(mid) < 0:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    def probs(h: float, d: float) -> GameProbs:
        root = math.sqrt(h)
        league = League(gpg=gpg, home_factor=h, diag=d, ot_tilt=ot_tilt, so_share=so_share)
        return probs_from_rates(gpg * root, gpg / root, league)

    h, d = 1.1, 1.5
    for _ in range(30):
        d = solve(lambda v, h=h: probs(h, v).p_ot - ot_rate, 0.5, 5.0)
        h = solve(lambda v, d=d: probs(v, d).p_home_win - home_win_rate, 0.5, 2.5)
    return League(gpg=gpg, home_factor=h, diag=d, ot_tilt=ot_tilt, so_share=so_share)
