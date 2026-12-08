"""Game-changers: one sentence each way, built from the two teams' numbers."""

from undertow.content.game_changer import MIN_TEAMS, best_pair, game_changers
from undertow.content.team_profile import Measure

KEYS = ("shots_for", "shots_against", "shooting", "saves", "power_play", "discipline")


def measures(
    places: dict[str, int], values: dict[str, str] | None = None, of: int = 12, **extra
) -> tuple[Measure, ...]:
    values = values or {}
    return tuple(
        Measure(k, k, values.get(k, "1.0"), places.get(k, of // 2), of, "", **extra.get(k, {}))
        for k in KEYS
    )


def by_key(ms):
    return {m.key: m for m in ms}


def test_the_pairing_chosen_is_where_a_team_is_strong_and_the_opponent_is_weak():
    shooters = measures({"shots_for": 1, "shooting": 3})
    leaky = measures({"shots_against": 12})
    assert best_pair(by_key(shooters), by_key(leaky)) == "shots_for"
    # Against a team that allows the fewest shots but has shaky goaltending, the story is
    # finishing: shot volume is not promised against the league's best at preventing it.
    stingy = measures({"shots_against": 1, "saves": 12})
    assert best_pair(by_key(shooters), by_key(stingy)) == "shooting"


def test_each_team_gets_a_sentence_with_both_teams_numbers():
    hamilton = measures({"shots_for": 1}, {"shots_for": "34.0", "saves": "88.0%"})
    toronto = measures(
        {"shots_against": 12, "shooting": 1}, {"shots_against": "36.0", "shooting": "14.0%"}
    )
    found = game_changers("Toronto", toronto, "Hamilton", hamilton)
    assert found.swing_team == "Hamilton" and found.seal_team == "Toronto"
    assert found.swing == (
        "Hamilton can swing it by flooding the net. They put up 34.0 shots a game, "
        "and Toronto allow 36.0."
    )
    assert found.seal.startswith("Toronto seal it if the finishing holds. 14.0% of their shots")
    assert "Hamilton have stopped 88.0%" in found.seal


def test_the_second_sentence_is_never_the_mirror_of_the_first():
    # Hamilton's story is its goaltending against Toronto's finishing. Toronto's own top
    # strength is that same finishing, which would be the same matchup from the other side, so
    # Toronto's next best strength is used.
    hamilton = measures({"saves": 1})
    toronto = measures({"shooting": 1, "shots_for": 2})
    found = game_changers("Toronto", toronto, "Hamilton", hamilton)
    assert "big night in goal" in found.swing
    assert "finishing" not in found.seal and "owning the puck" in found.seal


def test_a_weakness_is_never_the_headline():
    # Toronto's power play is poor; Hamilton's penalty trouble must not turn it into the story.
    toronto = measures({"power_play": 12, "saves": 3}, {"power_play": "0.00"})
    hamilton = measures({"discipline": 12})
    found = game_changers("Toronto", toronto, "Hamilton", hamilton)
    assert "power play" not in found.seal and "goaltending" in found.seal


def test_a_defensive_strength_matters_most_against_a_strong_attack():
    stingy = by_key(measures({"shots_against": 1, "saves": 1}))
    assert best_pair(stingy, by_key(measures({"shots_for": 1, "shooting": 12}))) == "shots_against"
    assert best_pair(stingy, by_key(measures({"shots_for": 12, "shooting": 1}))) == "saves"


def test_no_sentence_about_a_team_that_has_not_played():
    assert game_changers("Toronto", measures({}), "Hamilton", ()) is None
    assert game_changers("Toronto", (), "Hamilton", measures({})) is None


def test_discipline_is_only_the_story_against_a_dangerous_power_play():
    careful = by_key(measures({"discipline": 1}))
    assert best_pair(careful, by_key(measures({"power_play": 1}))) == "discipline"
    assert best_pair(careful, by_key(measures({"power_play": 7}))) != "discipline"


def test_only_a_top_third_measure_is_called_a_strength():
    # Toronto are middle of the league everywhere, so nothing of theirs is called a strength:
    # their sentence is about the best thing Hamilton do that has not already been said.
    toronto = measures({"shots_against": 5}, {"shots_against": "31.2", "shooting": "9.0%"})
    hamilton = measures({"shots_for": 1, "saves": 2}, {"shots_for": "34.0", "saves": "93.0%"})
    found = game_changers("Hamilton", hamilton, "Toronto", toronto)
    assert "owning the puck" in found.seal
    assert found.swing == (
        "Toronto can swing it if they solve the goalie. Hamilton have stopped 93.0% of shots, "
        "and Toronto score on 9.0% of their own."
    )
    # With only the one Hamilton strength, already told from Hamilton's side, Toronto get none.
    found = game_changers("Hamilton", measures({"shots_for": 1}), "Toronto", toronto)
    assert found.swing is None and found.seal is not None


def test_a_poor_measure_is_never_dressed_up_and_two_ordinary_teams_get_nothing():
    poor = measures(dict.fromkeys(KEYS, 11))
    assert best_pair(by_key(poor), by_key(measures({}))) is None
    assert game_changers("Toronto", poor, "Hamilton", measures({})) is None


def test_a_zero_or_a_league_wide_tie_is_not_a_strength():
    # Nobody has a power-play goal yet: every team is "first" on 0.00.
    blank = {"power_play": {"tied": 12, "empty": True}}
    toronto = measures({"power_play": 1}, {"power_play": "0.00"}, **blank)
    hamilton = measures({"power_play": 1, "discipline": 12}, {"power_play": "0.00"}, **blank)
    assert by_key(toronto)["power_play"].standing != "good"
    assert game_changers("Toronto", toronto, "Hamilton", hamilton) is None
    # Four teams level for first of twelve is not the top third either.
    assert Measure("saves", "", "90.0%", 1, 12, "", tied=5).standing == "middle"
    assert Measure("saves", "", "90.0%", 1, 12, "", tied=4).standing == "good"


def test_no_game_changers_until_enough_of_the_league_has_played():
    few = MIN_TEAMS - 1
    first, second = measures(dict.fromkeys(KEYS, 1), of=few), measures({}, of=few)
    assert game_changers("Toronto", first, "Hamilton", second) is None
    assert game_changers("Toronto", measures({"saves": 1}, of=MIN_TEAMS), "Hamilton",
                         measures({}, of=MIN_TEAMS)) is not None  # fmt: skip


def test_level_chances_name_no_leader():
    hamilton = measures({"shots_for": 1})
    toronto = measures({"shots_against": 12, "shooting": 1})
    found = game_changers("Toronto", toronto, "Hamilton", hamilton, level=True)
    assert found.level
    assert found.swing.startswith("Hamilton can win it") and "Toronto win it" in found.seal
    assert "swing it" not in found.swing + found.seal and "seal it" not in found.seal


def test_no_possessive_is_built_from_a_team_name():
    careful = measures({"discipline": 1})
    dangerous = measures({"power_play": 1, "saves": 1}, {"power_play": "0.75"})
    found = game_changers("Toronto", careful, "Toronto Sceptres", dangerous)
    assert "keeps the Toronto Sceptres power play (0.75 goals a game) off the ice" in found.seal
    assert "'s" not in found.swing + found.seal
