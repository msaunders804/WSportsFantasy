"""Team page sentences: built from the numbers, and only when the numbers support them."""

from undertow.content.team_profile import (
    Club,
    Measure,
    Totals,
    headline_for,
    measures_for,
    narrative,
    summary_for,
)
from undertow.predict.standings import TeamLine

CLUB = Club(9, "VAN", "Vancouver Goldeneyes", "Vancouver", "West")


def totals(n=12):
    """Twelve teams, each one game; team 1 shoots most and allows fewest, team 12 the reverse."""
    return {
        t: Totals(gp=1, shots_for=40 - t, shots_against=20 + t, goals=2, pp_goals=0, pim=4,
                  saves=18 + t, faced=20 + t)
        for t in range(1, n + 1)
    }  # fmt: skip


def test_measures_rank_a_team_against_the_league_in_the_right_direction():
    best = {m.key: m for m in measures_for(1, totals())}
    worst = {m.key: m for m in measures_for(12, totals())}
    assert (best["shots_for"].place, best["shots_against"].place) == (1, 1)
    assert (worst["shots_for"].place, worst["shots_against"].place) == (12, 12)
    assert best["shots_for"].value == "39.0" and best["shots_for"].of == 12
    assert best["shots_for"].standing == "good" and worst["shots_for"].standing == "poor"
    assert best["discipline"].place == 1  # everyone level: nobody is behind
    assert measures_for(99, totals()) == ()  # a team with no games has no measures


def test_the_narrative_takes_the_two_most_extreme_of_each_and_names_the_numbers():
    working, to_work_on = narrative(measures_for(12, totals()))
    assert len(to_work_on) == 2
    assert any("28.0 shots a game is 12th of 12" in s for s in to_work_on)
    assert all("12th" not in s for s in working)
    working, to_work_on = narrative(measures_for(1, totals()))
    assert any("39.0 shots a game, 1st in the league" in s for s in working)


def test_a_middling_team_gets_no_invented_strength_or_weakness():
    middle = tuple(Measure(k, k, "1.0", 6, 12, "") for k in ("shots_for", "saves"))
    assert narrative(middle) == ((), ())


def test_the_headline_reads_the_record_against_the_shots():
    winning = TeamLine(gp=2, points=6, reg_wins=2)
    losing = TeamLine(gp=2, points=0, reg_losses=2)
    outshooting = Totals(gp=2, shots_for=70, shots_against=40)
    outshot = Totals(gp=2, shots_for=40, shots_against=70)
    assert headline_for(winning, outshooting) == "Winning, and earning it."
    assert headline_for(winning, outshot) == "Winning, but living dangerously."
    assert headline_for(losing, outshooting) == "Better than the record says."
    assert headline_for(losing, outshot) == "Still searching for answers."
    assert (
        headline_for(TeamLine(gp=2, points=3, reg_wins=1, reg_losses=1), None)
        == "Right in the mix."
    )
    assert headline_for(TeamLine(), None) == "The season starts soon."


def test_the_summary_counts_wins_losses_and_shots_in_plain_words():
    line = TeamLine(
        gp=3, points=6, reg_wins=1, ot_wins=1, ot_losses=1, goals_for=8, goals_against=6
    )
    text = summary_for(CLUB, line, 2, Totals(gp=3, shots_for=80, shots_against=95))
    assert "Vancouver have 2 wins and 1 loss (6 points from 3 games), 2nd in the West." in text
    assert "1 loss came after regulation." in text
    assert "been outshot 95-80 and scored 8 while allowing 6" in text
    assert summary_for(CLUB, TeamLine(), 1, None) == "Vancouver have not played yet this season."


def test_a_league_wide_tie_or_a_zero_is_not_a_strength():
    measures = {m.key: m for m in measures_for(1, totals())}
    # Nobody has a power-play goal: all twelve are "first" on 0.00, which is nothing to praise.
    assert (measures["power_play"].place, measures["power_play"].tied) == (1, 12)
    assert measures["power_play"].empty and measures["power_play"].standing != "good"
    # Everyone takes the same penalty minutes: a twelve-way tie for first is not a strength.
    assert measures["discipline"].standing != "good"
    working, _ = narrative(tuple(measures.values()))
    assert not any("power play" in line or "penalty box" in line for line in working)
