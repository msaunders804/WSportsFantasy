"""Shots entered at the wrong end of the ice: found, turned back, and reported."""

from dataclasses import replace

from undertow.content import location_repair as lr
from undertow.content.game_facts import Shot, Spot


def shot(period, seconds, is_home, x, y=100):
    return Shot(period, seconds, 2 if is_home else 1, is_home, "Shooter", x, y, True, False)


def right(period, seconds, is_home):
    return shot(period, seconds, is_home, 100 if is_home else 500)


def wrong(period, seconds, is_home):
    return shot(period, seconds, is_home, 500 if is_home else 100)


def test_a_clean_game_comes_back_untouched():
    shots = [right(1, 60 * i, i % 2 == 0) for i in range(12)]
    spots = (Spot("faceoff", 1, 300, 5),)
    fixed, fixed_spots, fixes = lr.repair(shots, spots)
    assert fixed is shots and fixed_spots is spots and fixes == ()


def test_a_run_in_the_middle_of_a_period_is_turned_back_and_nothing_outside_it():
    shots = (
        [right(1, 100, True), right(1, 200, False)]
        + [wrong(1, 300, True), wrong(1, 360, False), wrong(1, 420, True), wrong(1, 480, False)]
        + [right(1, 600, True), right(2, 300, False)]
    )
    spots = (
        Spot("faceoff", 1, 100, 250),  # before the run: left alone
        Spot("hit", 1, 100, 400),  # inside it: turned
        Spot("hit", 1, 100, 500),  # after it: left alone
        Spot("faceoff", 2, 100, 400),  # same clock time, another period: left alone
    )
    fixed, fixed_spots, fixes = lr.repair(shots, spots)
    assert fixes == (lr.Fix(period=1, start=300, end=480, shots=4, others=1),)
    assert not any(lr.wrong_end(s.x, s.is_home) for s in fixed)
    # A half turn of the rink: both x and y flip.
    assert (fixed[2].x, fixed[2].y) == (100, 200)
    assert [s.x for s in fixed_spots] == [100, 500, 100, 100]
    assert fixed[0] is shots[0] and fixed[-1] is shots[-1]


def test_a_run_that_opens_a_period_starts_at_the_break_and_one_that_closes_it_runs_out():
    opening = [wrong(3, 15 + 60 * i, i % 2 == 0) for i in range(5)] + [right(3, 600, True)]
    _, spots, fixes = lr.repair(opening, (Spot("faceoff", 3, 300, 0), Spot("hit", 3, 80, 5)))
    assert (fixes[0].start, fixes[0].end, fixes[0].whole_period) == (0, 255, False)
    assert [s.x for s in spots] == [300, 520]  # the opening faceoff at centre stays at centre

    whole = [wrong(2, 60 * i, i % 2 == 0) for i in range(1, 9)]
    _, spots, fixes = lr.repair(whole, (Spot("hit", 2, 80, 1190),))
    assert fixes[0].whole_period and fixes[0].shots == 8 and spots[0].x == 520


def test_a_few_stray_wrong_end_shots_are_left_alone():
    shots = []
    for i in range(20):
        shots.append(wrong(1, 60 * i, True) if i in (2, 3, 4, 11) else right(1, 60 * i, True))
    fixed, _, fixes = lr.repair(shots)
    assert fixes == () and fixed is shots
    # Shots with no location neither start nor break a run.
    gap = [wrong(1, 10, True), wrong(1, 20, True), replace(right(1, 25, True), x=None)]
    gap += [wrong(1, 30, True), wrong(1, 40, True), right(1, 50, True)]
    assert lr.repair(gap)[2][0].shots == 4


def goal(period, seconds, is_home, x, empty_net=False):
    return Shot(
        period, seconds, 2 if is_home else 1, is_home, "Scorer", x, 140, True, True, empty_net
    )


def test_a_goal_plotted_at_the_wrong_net_is_turned_around_on_its_own():
    shots = [right(2, 60 * i, i % 2 == 0) for i in range(10)]
    shots.insert(5, goal(2, 755, False, 41))  # an away goal drawn beside the away net
    fixed, _, fixes = lr.repair(shots)
    assert fixes == (lr.Fix(2, 755, 755, shots=1, others=0, kind="goal"),)
    assert (fixed[5].x, fixed[5].y) == (559, 160)
    assert [s for i, s in enumerate(fixed) if i != 5] == [s for i, s in enumerate(shots) if i != 5]


def test_only_goals_on_a_goalie_from_inside_the_far_zone_are_moved():
    stray_shot = wrong(1, 100, True)  # an ordinary shot from far out: unusual, but left alone
    empty_net = goal(3, 1190, True, 450, empty_net=True)  # can be scored from anywhere
    own_side_of_centre = goal(2, 300, True, 340)  # wrong half, but not inside the far zone
    good = goal(1, 500, True, 60)
    shots = [stray_shot, good, own_side_of_centre, empty_net]
    fixed, _, fixes = lr.repair(shots)
    assert fixes == () and fixed is shots


def test_a_goal_inside_a_turned_stretch_is_not_turned_twice():
    shots = [wrong(1, 60, True), wrong(1, 120, False), goal(1, 180, True, 540)]
    shots += [wrong(1, 240, False), right(1, 600, True)]
    fixed, _, fixes = lr.repair(shots)
    assert [f.kind for f in fixes] == ["stretch"] and fixed[2].x == 60
