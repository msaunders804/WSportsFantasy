import math
import random

import pytest

from undertow.predict.game_model import (
    League,
    Params,
    Prior,
    Rating,
    TeamStats,
    calibrate_league,
    game_probs,
    home_win_range,
    sample_game,
    sample_ratings,
    team_ratings,
)

# The league facts the model is calibrated to (seasons 1, 5 and 8 pooled).
OT_RATE, HOME_WIN, GPG = 0.273, 0.546, 2.275
LEAGUE = calibrate_league(GPG, OT_RATE, HOME_WIN)
EVEN = Rating(attack=0.0, defense=0.0, gp=0, sd=0.1)


def test_equal_teams_reproduce_the_league_overtime_and_home_win_rates():
    p = game_probs(EVEN, EVEN, LEAGUE)
    assert p.p_ot == pytest.approx(OT_RATE, abs=0.001)
    assert p.p_home_win == pytest.approx(HOME_WIN, abs=0.001)
    assert p.p_home_reg + p.p_ot + p.p_away_reg == pytest.approx(1.0)
    assert p.p_home_win + p.p_away_reg + p.p_away_ot_win == pytest.approx(1.0)
    # Independent Poisson would give about 19% ties, so d has to be well above 1.
    assert 1.3 < LEAGUE.diag < 1.9
    assert 1.05 < LEAGUE.home_factor < 1.2


def test_a_simulated_season_of_equal_teams_matches_the_league():
    rng = random.Random(11)
    n = 40_000
    ot = home_wins = goals = so = 0
    for _ in range(n):
        g = sample_game(EVEN, EVEN, LEAGUE, rng)
        assert g.home_points + g.away_points == 3  # every game hands out exactly 3 points
        assert g.home_goals != g.away_goals
        extra = g.result_type != "REG"
        assert abs(g.home_goals - g.away_goals) == 1 or not extra
        ot += extra
        so += g.result_type == "SO"
        home_wins += g.home_goals > g.away_goals
        goals += g.home_goals + g.away_goals - extra  # regulation goals
    assert ot / n == pytest.approx(OT_RATE, abs=0.01)
    assert home_wins / n == pytest.approx(HOME_WIN, abs=0.01)
    assert so / ot == pytest.approx(LEAGUE.so_share, abs=0.02)
    # Making ties more likely shifts the goal total a little; it stays near the league's 2.3.
    assert goals / (2 * n) == pytest.approx(GPG, abs=0.1)


def test_sampling_agrees_with_the_stated_probabilities_for_unequal_teams():
    strong, weak = Rating(0.15, -0.1, 10, 0.08), Rating(-0.1, 0.1, 10, 0.08)
    p = game_probs(strong, weak, LEAGUE)
    rng = random.Random(5)
    n = 40_000
    results = [sample_game(strong, weak, LEAGUE, rng) for _ in range(n)]
    assert sum(r.home_goals > r.away_goals for r in results) / n == pytest.approx(
        p.p_home_win, abs=0.01
    )
    assert sum(r.result_type != "REG" for r in results) / n == pytest.approx(p.p_ot, abs=0.01)


def test_playoff_games_never_end_in_a_shootout():
    rng = random.Random(3)
    kinds = {sample_game(EVEN, EVEN, LEAGUE, rng, playoff=True).result_type for _ in range(3000)}
    assert kinds == {"REG", "OT"}


def test_the_stronger_team_is_favoured_but_never_a_lock():
    strong, weak = Rating(0.1, -0.1, 30, 0.05), Rating(-0.1, 0.1, 30, 0.05)
    at_home, on_road = game_probs(strong, weak, LEAGUE), game_probs(weak, strong, LEAGUE)
    assert at_home.p_home_win > HOME_WIN > on_road.p_home_win
    assert 1 - on_road.p_home_win > 0.5  # still favoured away from home
    assert at_home.p_home_win < 0.8
    assert at_home.exp_goals_home > at_home.exp_goals_away
    lo, hi = home_win_range(strong, weak, LEAGUE)
    assert lo < at_home.p_home_win < hi
    assert len(at_home.top_scores) == 3
    assert at_home.top_scores[0][1] >= at_home.top_scores[1][1] >= at_home.top_scores[2][1]


def test_overtime_tilt_is_between_a_coin_flip_and_fully_proportional():
    strong, weak = Rating(0.2, -0.2, 30, 0.05), Rating(-0.2, 0.2, 30, 0.05)
    p = game_probs(strong, weak, LEAGUE)
    share = p.exp_goals_home / (p.exp_goals_home + p.exp_goals_away)
    assert 0.5 < p.p_home_ot < share
    assert game_probs(strong, weak, LEAGUE, playoff=True).p_home_ot == pytest.approx(share)


def test_with_no_games_a_rating_is_exactly_the_prior():
    priors = {1: Prior(1.04, 0.94), 2: Prior(0.97, 1.03)}
    r = team_ratings(priors, {})
    assert r[1].attack == pytest.approx(math.log(1.04))
    assert r[1].defense == pytest.approx(math.log(0.94))
    assert r[1].gp == 0 and r[1].sd == pytest.approx(Params().sigma0)
    # A team that has not played keeps its prior even when others have.
    r = team_ratings(priors, {2: TeamStats(1, 30, 25, 2, 2), 3: TeamStats(1, 25, 30, 2, 2)})
    assert r[1].attack == pytest.approx(math.log(1.04))
    assert r[3].gp == 1  # a team with no prior starts from league average


def test_one_game_barely_moves_a_rating_and_outshooting_while_losing_moves_it_up():
    # Opening weekend 2026-27: San Jose outshot Minnesota 32-23 and lost 3-1.
    priors = {13: Prior(0.96, 0.996), 2: Prior(1.028, 1.01)}
    stats = {13: TeamStats(1, 32, 23, 1, 3), 2: TeamStats(1, 23, 32, 3, 1)}
    before, after = team_ratings(priors, {}), team_ratings(priors, stats)
    assert after[13].strength > before[13].strength  # up, not down
    assert after[2].strength < before[2].strength
    for t in (13, 2):
        assert abs(after[t].strength - before[t].strength) < 0.1
        assert after[t].sd < before[t].sd


def test_a_shutout_does_not_break_the_maths():
    stats = {1: TeamStats(1, 24, 28, 0, 1), 2: TeamStats(1, 28, 24, 1, 0)}
    r = team_ratings({1: Prior(), 2: Prior()}, stats)
    assert all(math.isfinite(v) for t in r.values() for v in (t.attack, t.defense))


def test_more_games_means_more_weight_on_shots():
    def attack(gp):
        stats = {1: TeamStats(gp, 33 * gp, 27 * gp, 3 * gp, 2 * gp)}
        stats[2] = TeamStats(gp, 27 * gp, 33 * gp, 2 * gp, 3 * gp)
        return team_ratings({1: Prior(), 2: Prior()}, stats)[1].attack

    assert 0 < attack(1) < attack(6) < attack(30)


def test_sample_ratings_draws_around_the_rating():
    rng = random.Random(1)
    draws = [sample_ratings({1: EVEN}, rng)[1].attack for _ in range(4000)]
    assert sum(draws) / len(draws) == pytest.approx(0.0, abs=0.01)
    assert math.sqrt(sum(d * d for d in draws) / len(draws)) == pytest.approx(0.1, abs=0.01)


def test_league_is_plain_data():
    assert League(gpg=2.3, home_factor=1.1, diag=1.6).ot_tilt == 0.5
