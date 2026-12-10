"""The weekly playoff-chances job and the public page that shows its snapshots."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from prediction_fixtures import SEASON, add_game
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from undertow.data import get_engine
from undertow.predict import read, season_job
from undertow.web import app as web_app

pytestmark = pytest.mark.db

BETTING_WORDS = re.compile(r"\b(odds|bets?|betting line|wager|picks?|locks?|stake|parlay)\b", re.I)
EAST = {1: "BOS", 3: "MTL", 4: "NY", 5: "OTT", 6: "TOR", 11: "HAM"}
WEST = {2: "MIN", 8: "SEA", 9: "VAN", 10: "DET", 12: "VGS", 13: "SJ"}
RUNS = 150


@pytest.fixture
def league(db):
    """All twelve teams in two conferences, a round of games still to play, and one final:
    Toronto beat Hamilton 3-1 in regulation."""
    now = datetime.now(UTC)
    with get_engine().begin() as conn:
        conn.execute(text("DELETE FROM game"))
        for conference, teams in (("East", EAST), ("West", WEST)):
            for team_id, code in teams.items():
                conn.execute(
                    text(
                        "INSERT INTO pro_team (id, name, code, city, nickname, logo_url, "
                        "conference) VALUES (:i, :n, :c, '', '', '', :conf) "
                        "ON CONFLICT (id) DO UPDATE SET conference = :conf, name = :n"
                    ),
                    {"i": team_id, "n": f"{code} Team", "c": code, "conf": conference},
                )
        ids = [*EAST, *WEST]
        game_id = 9_810_000
        for i, home in enumerate(ids):
            for away in ids[i + 1 :]:
                game_id += 1
                add_game(conn, game_id, now + timedelta(days=3), home=home, away=away)
        add_game(conn, 9_819_999, now - timedelta(days=1), status="final", home=6, away=11)
        conn.execute(
            text(
                "UPDATE game SET home_goals = 3, away_goals = 1, result_type = 'REG' "
                "WHERE id = 9819999"
            )
        )
    return db


def store(league, now=None, runs=RUNS):
    return season_job.store_season_odds(league, [SEASON], now=now, runs=runs)


def test_week_starts_on_monday_morning_eastern():
    tuesday = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    assert season_job.week_start(tuesday).isoformat() == "2026-12-07T06:00:00-05:00"
    early_monday = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)  # 05:00 Eastern, before the cut
    assert season_job.week_start(early_monday).isoformat() == "2026-11-30T06:00:00-05:00"


def test_one_snapshot_a_week(league):
    assert "teams=12" in store(league)
    assert "not due" in store(league)
    assert "teams=12" in store(league, now=datetime.now(UTC) + timedelta(days=8))
    with league() as s:
        runs = s.execute(
            text("SELECT count(DISTINCT model_run_id), count(*) FROM analytics.season_odds")
        ).one()
        assert tuple(runs) == (2, 24)
        total = s.execute(
            text(
                "SELECT sum(playoff_pct) FROM analytics.season_odds "
                "GROUP BY model_run_id, conference"
            )
        ).scalars()
        assert all(abs(t - 4) < 1e-6 for t in total)  # four spots a conference


def test_snapshots_cannot_be_changed_or_removed(league):
    store(league)
    for statement in (
        "UPDATE analytics.season_odds SET playoff_pct = 1",
        "DELETE FROM analytics.season_odds",
        "TRUNCATE analytics.season_odds",
    ):
        with league() as s, pytest.raises(DBAPIError):
            s.execute(text(statement))


def test_storing_playoff_chances_does_not_disturb_game_predictions(league):
    from undertow.predict import job

    store(league)
    assert "stored=" in job.store_pregame_predictions(league, [SEASON])
    assert "nothing due" in job.store_pregame_predictions(league, [SEASON])


def test_the_race_view_joins_the_snapshot_to_todays_standings(league):
    store(league)
    with league() as s:
        race = read.playoff_race(s, SEASON)
    assert len(race.rows) == 12 and race.conferences == ("East", "West")
    assert [r.playoff_pct for r in race.rows] == sorted(
        (r.playoff_pct for r in race.rows), reverse=True
    )
    by_code = {r.code: r for r in race.rows}
    tor, ham = by_code["TOR"], by_code["HAM"]
    assert (tor.points, tor.games_played, tor.record) == (3, 1, "1-0-0-0")
    assert tor.conference_place == 1 and tor.league_place == 1
    assert (ham.points, ham.record, ham.conference_place) == (0, "0-0-0-1", 6)
    assert tor.change is None  # nothing to compare with yet
    assert race.snapshot_games == race.games_now == 1
    assert len(race.in_conference("West")) == 6


def test_the_page_shows_the_charts_and_the_change_since_last_week(league):
    client = TestClient(web_app.create_app(), follow_redirects=False)
    empty = client.get("/pwhl/playoff-race")
    assert empty.status_code == 200 and "haven't saved" in empty.text

    store(league)
    store(league, now=datetime.now(UTC) + timedelta(days=8))
    page = client.get("/pwhl/playoff-race")  # no login
    assert page.status_code == 200
    assert "public, max-age=300" in page.headers["cache-control"]
    body = page.text[page.text.index("<main") : page.text.index("</main>")]
    text_ = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "The whole league" in text_
    assert "Eastern Conference" in text_ and "Western Conference" in text_
    assert body.count("last-in") == 2 and "the top 4 in each conference make it" in text_
    assert body.count('class="race-row') == 24  # twelve overall, six in each conference
    assert "1st East" in text_ and 'href="/pwhl/teams/tor"' in body
    assert "It's early" in text_ and "near 67%" in text_
    assert "since last week" in text_  # two snapshots with few runs always differ somewhere
    assert not BETTING_WORDS.search(text_), BETTING_WORDS.search(text_)
    assert 'href="/pwhl/playoff-race"' in client.get("/").text


def test_team_pages_show_the_season_and_every_logo_leads_to_one(league):
    store(league)
    client = TestClient(web_app.create_app(), follow_redirects=False)
    index = client.get("/pwhl/teams")  # no login
    assert index.status_code == 200
    assert index.text.count('class="team-tile"') == 12
    assert "Eastern Conference" in index.text and 'href="/pwhl/teams/tor"' in index.text

    page = client.get("/pwhl/teams/tor")
    assert page.status_code == 200
    body = page.text[page.text.index("<main") : page.text.index("</main>")]
    text_ = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert "TOR Team" in text_ and "How they're playing" in text_
    assert (
        "Winning" in text_ and "1 win and 0 losses (3 points from 1 game), 1st in the East" in text_
    )
    assert "It's only 1 game" in text_
    assert "chance to make the playoffs" in text_ and 'href="/pwhl/playoff-race"' in body
    assert "Won 3-1" in text_ and "Game in Review" in text_ and "Coming up" in text_
    assert not BETTING_WORDS.search(text_), BETTING_WORDS.search(text_)

    assert client.get("/pwhl/teams/TOR").headers["location"] == "/pwhl/teams/tor"
    assert client.get("/pwhl/teams/nope").status_code == 404
    # A logo on another page is a link to its team; inside a card it carries the address.
    assert 'href="/pwhl/teams/tor"' in client.get("/pwhl/playoff-race").text
    assert 'href="/pwhl/teams"' in client.get("/").text
