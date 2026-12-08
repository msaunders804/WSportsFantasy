"""The prediction job, the integrity triggers and the read function, against a real Postgres."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from undertow.data import get_engine
from undertow.predict import job, read

pytestmark = pytest.mark.db

SEASON = 11
HOME, AWAY = 6, 11  # real team ids, so the committed preseason ratings cover them
FUTURE, STARTED, LIVE, PLAYED = 9_800_001, 9_800_002, 9_800_003, 9_800_004
HOCKEY = "skater_game_stats, goalie_game_stats, game, player, pro_team, season"


def wipe_analytics(conn):
    """Tests may clear the append-only tables; nothing else should. The table owner switches the
    guards off for the moment it takes."""
    for table in ("game_prediction", "team_rating", "model_run"):
        conn.execute(text(f"ALTER TABLE analytics.{table} DISABLE TRIGGER USER"))
        conn.execute(text(f"DELETE FROM analytics.{table}"))
        conn.execute(text(f"ALTER TABLE analytics.{table} ENABLE TRIGGER USER"))


def add_game(conn, game_id, start, status="scheduled", home=HOME, away=AWAY):
    conn.execute(
        text(
            "INSERT INTO game (id, season_id, home_team_id, away_team_id, start_utc, status, "
            "status_text, home_goals, away_goals, venue_name, venue_location, notes, "
            "feed_last_modified) VALUES (:id, :s, :h, :a, :t, :st, '', 0, 0, '', '', '', '')"
        ),
        {"id": game_id, "s": SEASON, "h": home, "a": away, "t": start, "st": status},
    )


@pytest.fixture
def db():
    engine = get_engine()
    now = datetime.now(UTC)
    with engine.begin() as conn:
        wipe_analytics(conn)
        conn.execute(text(f"TRUNCATE {HOCKEY} RESTART IDENTITY CASCADE"))
        conn.execute(
            text(
                "INSERT INTO season (id, name, is_playoff, is_current) "
                "VALUES (:s, '2026-27 Regular Season', false, true)"
            ),
            {"s": SEASON},
        )
        for team_id, code in ((HOME, "TOR"), (AWAY, "HAM")):
            conn.execute(
                text(
                    "INSERT INTO pro_team (id, name, code, city, nickname, logo_url) "
                    "VALUES (:i, :c, :c, '', '', '')"
                ),
                {"i": team_id, "c": code},
            )
        add_game(conn, FUTURE, now + timedelta(days=3))
        add_game(conn, STARTED, now - timedelta(minutes=5))  # feed still says scheduled
        add_game(conn, LIVE, now + timedelta(hours=1), status="live")
    yield sessionmaker(engine, expire_on_commit=False)
    with engine.begin() as conn:
        wipe_analytics(conn)
        conn.execute(text(f"TRUNCATE {HOCKEY} RESTART IDENTITY CASCADE"))


def rows(sf, sql, **params):
    with sf() as s:
        return s.execute(text(sql), params).mappings().all()


def insert_prediction(sf, game_id, made_at=None):
    """A hand-made insert that bypasses the job, as a careless or dishonest script might."""
    with sf() as s:
        run_id = s.execute(
            text(
                "INSERT INTO analytics.model_run (model_name, model_version, code_ref, params) "
                "VALUES ('manual', '0', '', '{}') RETURNING id"
            )
        ).scalar()
        s.execute(
            text(
                "INSERT INTO analytics.game_prediction (model_run_id, game_id, made_at, "
                "p_home_reg_win, p_home_ot_so_win, p_away_ot_so_win, p_away_reg_win, "
                "exp_goals_home, exp_goals_away, p_home_win_lo, p_home_win_hi, top_scores, "
                "lineup_assumptions) VALUES (:r, :g, coalesce(:m, now()), 0.4, 0.14, 0.13, 0.33, "
                "2.4, 2.2, 0.45, 0.6, '[]', '{}')"
            ),
            {"r": run_id, "g": game_id, "m": made_at},
        )
        s.commit()


def test_job_stores_only_for_games_that_have_not_started_and_is_idempotent(db):
    assert "stored=1" in job.store_pregame_predictions(db, [SEASON])
    stored = rows(db, "SELECT * FROM analytics.game_prediction")
    assert [r["game_id"] for r in stored] == [FUTURE]
    p = stored[0]
    total = (
        p["p_home_reg_win"] + p["p_home_ot_so_win"] + p["p_away_ot_so_win"] + p["p_away_reg_win"]
    )
    assert total == pytest.approx(1.0)
    assert 0.35 < p["p_home_reg_win"] + p["p_home_ot_so_win"] < 0.65
    assert 0.2 < p["p_home_ot_so_win"] + p["p_away_ot_so_win"] < 0.35
    assert p["made_at"] < datetime.now(UTC) + timedelta(seconds=5)
    # With no games played, the goalie is the projected starter and the ratings are the prior.
    assert "preseason" in p["lineup_assumptions"]["home_goalie"]["basis"]
    assert len(rows(db, "SELECT * FROM analytics.team_rating")) == 2
    run = rows(db, "SELECT * FROM analytics.model_run")[0]
    assert run["data_through"] is None and run["params"]["games_used"] == 0

    assert "nothing due" in job.store_pregame_predictions(db, [SEASON])
    assert len(rows(db, "SELECT * FROM analytics.game_prediction")) == 1
    assert len(rows(db, "SELECT * FROM analytics.model_run")) == 1


def test_a_second_row_is_stored_on_game_day_and_only_one(db):
    job.store_pregame_predictions(db, [SEASON])
    start = rows(db, "SELECT start_utc FROM game WHERE id = :g", g=FUTURE)[0]["start_utc"]
    day_of = job.game_day_start(start)
    # The day before, and early on game day before the overnight syncs: nothing new.
    for quiet in (day_of - timedelta(hours=20), day_of - timedelta(minutes=1)):
        if quiet < start:
            assert "nothing due" in job.store_pregame_predictions(db, [SEASON], now=quiet)
    game_day = max(day_of + timedelta(minutes=1), start - timedelta(hours=1))
    if game_day >= day_of:
        assert "stored=1" in job.store_pregame_predictions(db, [SEASON], now=game_day)
        assert len(rows(db, "SELECT * FROM analytics.game_prediction")) == 2


def test_an_unknown_season_or_missing_history_does_nothing_harmful(db):
    assert "nothing stored" in job.store_pregame_predictions(db, [8])
    assert job.store_pregame_predictions(db, []) == "no seasons configured"
    assert rows(db, "SELECT * FROM analytics.model_run") == []


def test_finished_games_move_the_ratings_and_name_the_starter(db):
    engine = get_engine()
    with engine.begin() as conn:
        add_game(conn, PLAYED, datetime.now(UTC) - timedelta(days=2), status="final")
        for pid, team, pos in (
            (9_800_011, HOME, "F"),
            (9_800_012, AWAY, "F"),
            (9_800_013, HOME, "G"),
        ):
            conn.execute(
                text(
                    "INSERT INTO player (id, first_name, last_name, position, raw_position, "
                    "pro_team_id, feed_status, status) VALUES (:i, 'Test', 'Player', :p, :p, :t, "
                    "'', 'active')"
                ),
                {"i": pid, "p": pos, "t": team},
            )
        for pid, team, shots, goals in ((9_800_011, HOME, 35, 1), (9_800_012, AWAY, 20, 3)):
            conn.execute(
                text(
                    "INSERT INTO skater_game_stats (game_id, player_id, team_id, goals, assists, "
                    "shots, hits, blocks, penalty_minutes, plus_minus, toi_seconds, faceoff_wins, "
                    "faceoff_attempts, pp_goals, pp_assists, sh_goals, sh_assists, gwg) VALUES "
                    "(:g, :p, :t, :goals, 0, :shots, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)"
                ),
                {"g": PLAYED, "p": pid, "t": team, "goals": goals, "shots": shots},
            )
        conn.execute(
            text(
                "INSERT INTO goalie_game_stats (game_id, player_id, team_id, toi_seconds, "
                "shots_against, goals_against, saves, shutout, started) VALUES "
                "(:g, 9800013, :t, 3600, 20, 3, 17, false, true)"
            ),
            {"g": PLAYED, "t": HOME},
        )
    job.store_pregame_predictions(db, [SEASON])
    ratings = {r["pro_team_id"]: r for r in rows(db, "SELECT * FROM analytics.team_rating")}
    assert ratings[HOME]["games_played"] == 1
    assert ratings[HOME]["inputs"]["shots_for"] == 35
    # Outshot 35-20 but lost 3-1: the home side's attack goes up from its prior, a little.
    prior_attack = ratings[HOME]["inputs"]["prior_attack"]
    assert 0 < ratings[HOME]["attack"] - (prior_attack - 1) < 0.1
    p = rows(db, "SELECT * FROM analytics.game_prediction")[0]
    assert p["lineup_assumptions"]["home_goalie"]["player_id"] == 9_800_013
    assert rows(db, "SELECT data_through FROM analytics.model_run")[0]["data_through"] is not None


def test_database_refuses_a_prediction_for_a_game_that_has_started(db):
    for game_id in (STARTED, LIVE):
        with pytest.raises(DBAPIError, match="prediction refused"):
            insert_prediction(db, game_id)
    # Backdating does not help: the database sets the time itself.
    with pytest.raises(DBAPIError, match="prediction refused"):
        insert_prediction(db, STARTED, made_at=datetime.now(UTC) - timedelta(days=1))
    assert rows(db, "SELECT * FROM analytics.game_prediction") == []


def test_made_at_is_always_the_database_clock(db):
    insert_prediction(db, FUTURE, made_at=datetime(2020, 1, 1, tzinfo=UTC))
    made = rows(db, "SELECT made_at FROM analytics.game_prediction")[0]["made_at"]
    assert abs(made - datetime.now(UTC)) < timedelta(minutes=1)


def test_predictions_cannot_be_changed_deleted_or_truncated(db):
    job.store_pregame_predictions(db, [SEASON])
    for sql in (
        "UPDATE analytics.game_prediction SET p_home_reg_win = 0.9, p_away_reg_win = 0",
        "DELETE FROM analytics.game_prediction",
        "TRUNCATE analytics.game_prediction",
        "TRUNCATE game CASCADE",
        "UPDATE analytics.team_rating SET attack = 1",
        "DELETE FROM analytics.model_run",
        "UPDATE analytics.model_run SET model_version = '9'",
    ):
        with pytest.raises(DBAPIError, match="append-only|only published"):
            with db() as s:
                s.execute(text(sql))
                s.commit()
    assert len(rows(db, "SELECT * FROM analytics.game_prediction")) == 1


def test_probabilities_must_add_up(db):
    with pytest.raises(DBAPIError, match="probabilities"):
        with db() as s:
            run_id = s.execute(
                text(
                    "INSERT INTO analytics.model_run (model_name, model_version, code_ref, "
                    "params) VALUES ('manual', '0', '', '{}') RETURNING id"
                )
            ).scalar()
            s.execute(
                text(
                    "INSERT INTO analytics.game_prediction (model_run_id, game_id, "
                    "p_home_reg_win, p_home_ot_so_win, p_away_ot_so_win, p_away_reg_win, "
                    "exp_goals_home, exp_goals_away, p_home_win_lo, p_home_win_hi, top_scores, "
                    "lineup_assumptions) "
                    "VALUES (:r, :g, 0.6, 0.2, 0.2, 0.3, 2, 2, 0, 1, '[]', '{}')"
                ),
                {"r": run_id, "g": FUTURE},
            )


def test_read_returns_the_latest_published_pregame_prediction(db):
    with db() as s:
        assert read.latest_pregame_predictions(s, [FUTURE, STARTED]) == {}
        assert read.latest_pregame_prediction(s, FUTURE) is None
    job.store_pregame_predictions(db, [SEASON])
    insert_prediction(db, FUTURE)  # a later row: 54% home
    with db() as s:
        got = read.latest_pregame_predictions(s, [FUTURE, STARTED, LIVE])
    assert set(got) == {FUTURE}
    p = got[FUTURE]
    assert p.model_version == "0" and p.p_home_win == pytest.approx(0.54)
    assert p.p_away_win == pytest.approx(0.46) and p.p_overtime == pytest.approx(0.27)

    # Withdrawing the later run brings back the earlier one; publishing is the one allowed edit.
    with db() as s:
        s.execute(
            text("UPDATE analytics.model_run SET published = false WHERE model_name = 'manual'")
        )
        s.commit()
        assert read.latest_pregame_prediction(s, FUTURE).model_version == "1.0.0"

    # If the schedule later moves a game earlier than a stored prediction, it stops counting.
    with db() as s:
        s.execute(
            text("UPDATE game SET start_utc = now() - interval '1 hour' WHERE id = :g"),
            {"g": FUTURE},
        )
        s.commit()
        assert read.latest_pregame_prediction(s, FUTURE) is None
