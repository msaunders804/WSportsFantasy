"""The record book: worked out oldest game first, and only claimed when the history is whole."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from undertow.content import records, storylines
from undertow.content.records import Mark, build
from undertow.content.review_config import CONFIG

NOW = datetime(2026, 12, 9, 15, tzinfo=UTC)


def mark(key, value, game, holder="Toronto", player=None, opponent="Hamilton", detail=""):
    start = datetime(2026, 1, 1, 0, tzinfo=UTC) + timedelta(days=game)
    return Mark(key, value, game, start, holder, 6, "TOR", opponent, "HAM", player, detail)


def book_of(marks, games=None, complete=True):
    return build(marks, games or sorted({m.game_id for m in marks}), complete)


@pytest.fixture(autouse=True)
def every_game_is_news(monkeypatch):
    monkeypatch.setattr(records, "MIN_EARLIER_GAMES", 0)
    records.clear_cache()
    yield
    records.clear_cache()


def test_a_record_is_broken_by_more_and_tied_by_the_same():
    book = book_of(
        [
            mark("team_goals", 6, 1, "Boston"),
            mark("team_goals", 4, 2, "Ottawa"),
            mark("team_goals", 8, 3, "Minnesota"),
            mark("team_goals", 8, 4, "Montréal"),
            mark("team_goals", 10, 5),
        ]
    )
    line = book.lines[0]
    assert (line.value, [m.holder for m in line.holders], line.old_value) == (10, ["Toronto"], 8)
    assert [m.holder for m in line.old_holders] == ["Minnesota", "Montréal"]
    kinds = [(e.mark.game_id, e.broke) for e in book.events]
    assert kinds == [(1, True), (3, True), (4, False), (5, True)]  # game 2 was no record
    assert book.for_game(2) == ()


def test_the_sentence_names_the_old_record_and_who_held_it():
    book = book_of(
        [
            mark("team_goals", 8, 1, "Minnesota"),
            mark("team_goals", 8, 2, "Montréal"),
            mark("team_goals", 10, 3),
            mark("margin", 7, 1, "Minnesota"),
            mark("margin", 8, 3),
            mark("combined_goals", 11, 1, "Minnesota", opponent="Boston"),
            mark("combined_goals", 11, 2, "Montréal", opponent="Ottawa"),
        ]
    )
    goals, margin = book.for_game(3)
    assert records.sentence(goals) == (
        "Toronto scored 10 goals against Hamilton, the most by one team in a PWHL "
        "regular-season game. The old record was 8, shared by 2 teams."
    )
    assert records.sentence(margin).endswith(
        "The old record was 7, set by Minnesota in January 2026."
    )
    tied = book.for_game(2)[-1]
    assert not tied.broke
    assert records.sentence(tied) == (
        "Montréal and Ottawa combined for 11 goals, tying the PWHL regular-season record. "
        "It has now been done 2 times."
    )
    assert "PWHL game" in records.headline(goals)


def test_two_players_can_set_the_same_record_in_one_game():
    book = book_of(
        [
            mark("points", 4, 1, "Hilary Knight", 10),
            mark("points", 5, 2, "Kirsten Simms", 11, detail="3 goals, 2 assists"),
            mark("points", 5, 2, "Kali Flanagan", 12, detail="1 goal, 4 assists"),
        ]
    )
    assert [m.holder for m in book.lines[0].holders] == ["Kali Flanagan", "Kirsten Simms"]
    assert all(e.broke and e.old_value == 4 for e in book.for_game(2))


def test_early_games_are_not_news_and_an_incomplete_history_claims_nothing(monkeypatch):
    marks = [mark("team_goals", 3, 1), mark("team_goals", 5, 2), mark("team_goals", 7, 3)]
    monkeypatch.setattr(records, "MIN_EARLIER_GAMES", 2)
    book = book_of(marks)
    assert book.for_game(2) == () and len(book.for_game(3)) == 1
    assert [e.mark.game_id for e in book.broken_since(NOW, 400)] == [3]
    partial = book_of(marks, complete=False)
    assert partial.for_game(3) == () and partial.broken_since(NOW, 400) == ()


def test_only_recent_broken_records_are_in_the_banner_list():
    book = book_of(
        [mark("team_goals", 5, 1), mark("team_goals", 5, 340), mark("team_goals", 9, 341)]
    )
    assert [e.mark.game_id for e in book.broken_since(NOW, records.ALERT_DAYS)] == [341]
    assert book.broken_since(NOW + timedelta(days=30), records.ALERT_DAYS) == ()


def test_one_story_per_player_and_one_per_team_with_the_other_records_folded_in():
    class Facts:
        records = book_of(
            [
                mark("team_goals", 8, 1, "Minnesota"),
                mark("margin", 7, 1, "Minnesota"),
                mark("combined_goals", 11, 1, "Minnesota"),
                mark("points", 4, 1, "Hilary Knight", 10),
                mark("goals", 3, 1, "Hilary Knight", 10),
                mark("team_goals", 10, 2),
                mark("margin", 8, 2),
                mark("combined_goals", 12, 2),
                mark("points", 5, 2, "Kirsten Simms", 11, detail="3 goals, 2 assists"),
                mark("goals", 3, 2, "Kirsten Simms", 11),
            ]
        ).for_game(2)

    found = storylines.record_stories(Facts, None, CONFIG)
    assert [(s.key, s.subject) for s in found] == [("league_record", 11), ("league_record", None)]
    simms, team = found
    assert simms.sentence.startswith("Kirsten Simms had 5 points (3 goals, 2 assists), the most")
    assert team.sentence.endswith(
        "It was also the biggest win (8 goals) and the highest-scoring game (12 goals) on record."
    )
    assert team.numbers == (("New record", "10"), ("Old record", "8"))
    assert simms.priority > CONFIG.priorities["franchise_first"]


@pytest.mark.db
def test_with_most_of_the_history_missing_nothing_is_claimed(loaded):
    book = records.read(loaded)
    assert book.lines and not book.complete  # two box scores out of a whole season
    assert book.for_game(210) == ()


@pytest.mark.db
def test_the_page_and_the_banner(loaded):
    from undertow.web import app as web_app

    client = TestClient(web_app.create_app())
    page = client.get("/pwhl/records")
    assert page.status_code == 200 and "isn't ready yet" in page.text
    assert 'id="record-strip"' not in page.text

    start = datetime.now(UTC) - timedelta(days=1)
    old = Mark(
        "team_goals", 8, 210, start - timedelta(days=300), "Minnesota", 2, "MIN", "Boston", "BOS"
    )
    new = Mark("team_goals", 10, 227, start, "Toronto", 6, "TOR", "Hamilton", "HAM")
    records._cached = (time.monotonic() + 60, build([old, new], [210, 227]))
    page = client.get("/pwhl/records")
    assert "Just broken" in page.text and "Before that: 8" in page.text
    assert "Toronto scored 10 goals against Hamilton, the most by one team" in page.text
    for path in ("/pwhl/records", "/", "/pwhl/games"):
        text_ = client.get(path).text
        assert 'id="record-strip"' in text_ and 'href="/pwhl/games/227"' in text_
    # The notice belongs to the PWHL: pages about something else do not carry it.
    for path in ("/about", "/fantasy", "/login"):
        assert 'id="record-strip"' not in client.get(path).text


def test_a_tie_counts_every_earlier_time_even_by_the_same_team():
    book = book_of(
        [
            mark("team_goals", 8, 1, "Minnesota"),
            mark("team_goals", 8, 2, "Minnesota"),
            mark("team_goals", 8, 3),
        ]
    )
    (tied,) = book.for_game(3)
    assert records.sentence(tied).endswith("It has now been done 3 times.")
    both = book_of(
        [
            mark("points", 4, 1, "Hilary Knight", 10),
            mark("points", 4, 2, "Hannah Miller", 11),
            mark("points", 4, 2, "Jenn Gardiner", 12),
        ]
    )
    assert all(records.sentence(e).endswith("done 3 times.") for e in both.for_game(2))


def test_a_stale_book_still_feeds_the_banner_and_load_reads_once(monkeypatch):
    from undertow.web import records as web_records

    start = datetime.now(UTC) - timedelta(days=1)
    long_ago = start - timedelta(days=300)
    old = Mark("team_goals", 8, 1, long_ago, "Minnesota", 2, "MIN", "Boston", "BOS")
    new = Mark("team_goals", 10, 2, start, "Toronto", 6, "TOR", "Hamilton", "HAM")
    book = build([old, new], [1, 2])
    records._cached = (time.monotonic() - 1, book)  # just gone stale
    assert records.peek() == (book, False) and records.cached() is None
    assert web_records.banner()["href"] == "/pwhl/games/2"  # no database, no wait

    reads = []
    monkeypatch.setattr(records, "read", lambda session: reads.append(1) or book)
    assert records.load(None) is book and records.load(None) is book
    assert reads == [1]


@pytest.mark.db
def test_a_review_is_not_kept_long_while_the_record_book_is_not_ready(loaded, monkeypatch):
    from undertow.content import game_facts, game_review

    facts = game_facts.load_facts(loaded, 210)
    assert facts.records == () and not facts.records_settled  # most of the history is missing
    game_review.get_review(loaded, 210)
    assert game_review._cache[210][0] - time.monotonic() <= game_review.UNSETTLED_TTL_SECONDS

    def broken(session):
        raise KeyError(123)

    game_review.clear_cache()
    monkeypatch.setattr(records, "read", broken)
    assert game_facts.load_facts(loaded, 210) is not None  # the review survives a bad book
