"""Game-changers: one sentence each way, built from the two teams' numbers."""

from undertow.content.game_changer import best_pair, game_changers
from undertow.content.team_profile import Measure

KEYS = ("shots_for", "shots_against", "shooting", "saves", "power_play", "discipline")


def measures(places: dict[str, int], values: dict[str, str] | None = None) -> tuple[Measure, ...]:
    values = values or {}
    return tuple(Measure(k, k, values.get(k, "1.0"), places.get(k, 6), 12, "") for k in KEYS)


def by_key(ms):
    return {m.key: m for m in ms}


def test_the_pairing_chosen_is_where_a_team_is_strong_and_the_opponent_is_weak():
    shooters = measures({"shots_for": 1})
    leaky = measures({"shots_against": 12})
    assert best_pair(by_key(shooters), by_key(leaky)) == "shots_for"
    # Against a team that allows few shots but has shaky goaltending, the story is finishing.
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
