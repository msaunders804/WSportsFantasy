"""Standings points and the league's tiebreak order."""

import random

from undertow.predict.standings import head_to_head, points_for, rank, table

A, B, C = 1, 2, 3


def test_every_game_hands_out_three_points():
    assert points_for(3, 1, "REG") == (3, 0)
    assert points_for(1, 3, "REG") == (0, 3)
    assert points_for(2, 1, "OT") == (2, 1)
    assert points_for(1, 2, "SO") == (1, 2)


def test_a_line_counts_each_kind_of_result():
    results = [(A, B, 3, 1, "REG"), (B, A, 2, 1, "OT"), (A, B, 2, 3, "SO")]
    lines = table([A, B, C], results)
    a, b = lines[A], lines[B]
    assert (a.gp, a.points, a.reg_wins, a.ot_losses) == (3, 5, 1, 2)
    assert (b.points, b.ot_wins, b.so_wins, b.reg_losses, b.wins) == (4, 1, 1, 1, 2)
    assert a.goals_for == 6 and a.goals_against == 6
    assert lines[C].gp == 0 and lines[C].points_pct == 0.0


def test_regulation_wins_break_a_tie_on_points():
    # A: a regulation win and a regulation loss (3). B: an overtime win and an overtime loss (3).
    results = [
        (A, C, 2, 0, "REG"),
        (A, C, 0, 1, "REG"),
        (B, C, 2, 1, "OT"),
        (C, B, 2, 1, "OT"),
    ]
    lines = table([A, B, C], results)
    assert lines[A].points == lines[B].points == 3
    assert rank([A, B], lines, results) == [A, B]


def test_points_percentage_separates_teams_with_games_in_hand():
    results = [(A, C, 2, 0, "REG"), (B, C, 2, 0, "REG"), (B, C, 0, 2, "REG")]
    lines = table([A, B, C], results)
    assert rank([A, B], lines, results) == [A, B]  # 3 points in 1 game beats 3 in 2


def test_head_to_head_decides_when_the_counts_are_level():
    # A and B each have two regulation wins and two regulation losses; B won both meetings.
    results = [
        (B, A, 3, 1, "REG"),
        (A, B, 1, 3, "REG"),
        (A, C, 3, 1, "REG"),
        (A, C, 3, 1, "REG"),
        (C, B, 3, 1, "REG"),
        (C, B, 3, 1, "REG"),
    ]
    lines = table([A, B, C], results)
    assert rank([A, B], lines, results) == [B, A]


def test_a_single_meeting_is_the_odd_game_so_goal_difference_decides():
    # One meeting, hosted by B: it is dropped, and A's better goal difference wins the tie.
    results = [(B, A, 3, 2, "REG"), (A, C, 5, 1, "REG"), (C, B, 3, 1, "REG")]
    lines = table([A, B, C], results)
    assert rank([A, B], lines, results) == [A, B]


def test_head_to_head_drops_the_first_game_in_the_city_with_the_extra_game():
    # Three meetings, two hosted by A. A won the first at home (the odd game, dropped),
    # then each won once: level at 3 of 6 points.
    results = [(A, B, 2, 0, "REG"), (B, A, 2, 0, "REG"), (A, B, 2, 0, "REG")]
    assert head_to_head([A, B], results) == {A: 0.5, B: 0.5}


def test_the_last_resort_is_repeatable_without_a_random_source_and_fair_with_one():
    lines = table([A, B], [])
    assert rank([A, B], lines, []) == rank([B, A], lines, []) == [A, B]
    rng = random.Random(3)
    firsts = sum(rank([A, B], lines, [], rng)[0] == A for _ in range(400))
    assert 150 < firsts < 250
