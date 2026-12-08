"""The season simulation: sane with equal teams, and it respects results already in the books."""

import random

from undertow.predict.game_model import League, Rating
from undertow.predict.season_sim import simulate_season

LEAGUE = League(gpg=2.4, home_factor=1.12, diag=1.58, ot_tilt=0.5, so_share=0.36)
EAST, WEST = [1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12]
CONF = {**dict.fromkeys(EAST, "East"), **dict.fromkeys(WEST, "West")}
# Everyone plays everyone home and away: 132 games, 22 a team.
SCHEDULE = [(h, a) for h in CONF for a in CONF if h != a]


def equal(sd=0.1):
    return {t: Rating(0.0, 0.0, 0, sd) for t in CONF}


def test_equal_teams_each_get_about_two_in_three_and_points_add_up():
    odds = simulate_season(CONF, [], SCHEDULE, equal(), LEAGUE, random.Random(1), runs=600)
    assert all(0.55 < o.playoff_pct < 0.78 for o in odds.values())
    # Four spots per conference are always filled, and every game hands out three points.
    for members in (EAST, WEST):
        assert abs(sum(odds[t].playoff_pct for t in members) - 4) < 1e-9
        assert abs(sum(odds[t].first_pct for t in members) - 1) < 1e-9
    assert abs(sum(o.proj_points for o in odds.values()) - 3 * len(SCHEDULE)) < 1e-6
    one = odds[1]
    assert abs(sum(one.finish_pcts) - 1) < 1e-9 and len(one.finish_pcts) == 6
    assert one.proj_points_lo < one.proj_points < one.proj_points_hi


def test_a_stronger_team_gets_a_better_chance():
    ratings = equal()
    ratings[1] = Rating(0.25, -0.25, 0, 0.05)
    ratings[2] = Rating(-0.25, 0.25, 0, 0.05)
    odds = simulate_season(CONF, [], SCHEDULE, ratings, LEAGUE, random.Random(2), runs=400)
    assert odds[1].playoff_pct > 0.9 > 0.4 > odds[2].playoff_pct
    assert odds[1].proj_points > odds[3].proj_points > odds[2].proj_points


def test_results_already_played_are_kept_and_a_finished_race_is_certain():
    # East teams 1 to 4 won every game they played against 5 and 6; nothing is left to play
    # for those two except one game against each other.
    played = [(w, loser, 3, 0, "REG") for w in EAST[:4] for loser in (5, 6) for _ in range(3)]
    odds = simulate_season(CONF, played, [(5, 6)], equal(), LEAGUE, random.Random(3), runs=200)
    assert all(odds[t].playoff_pct == 1.0 for t in EAST[:4])
    assert odds[5].playoff_pct == odds[6].playoff_pct == 0.0
    assert odds[1].now.points == 18 and odds[1].proj_points == 18
    assert odds[5].now.gp == 12 and 0 < odds[5].proj_points < 3


def test_the_same_seed_gives_the_same_answer():
    a = simulate_season(CONF, [], SCHEDULE[:40], equal(), LEAGUE, random.Random(9), runs=50)
    b = simulate_season(CONF, [], SCHEDULE[:40], equal(), LEAGUE, random.Random(9), runs=50)
    assert a == b
