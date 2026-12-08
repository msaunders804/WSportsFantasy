"""Shared setup for the prediction tests that need Postgres."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from undertow.data import get_engine

SEASON = 11
HOME, AWAY = 6, 11  # real team ids, so the committed preseason ratings cover them
FUTURE, STARTED, LIVE, PLAYED = 9_800_001, 9_800_002, 9_800_003, 9_800_004
HOCKEY = "skater_game_stats, goalie_game_stats, game, player, pro_team, season"


def wipe_analytics(conn):
    """Tests may clear the append-only tables; nothing else should. The table owner switches the
    guards off for the moment it takes."""
    for table in ("game_prediction", "team_rating", "season_odds", "model_run"):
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
    """Season 11 with two real teams and three games: one in three days, one that started five
    minutes ago (the feed still says scheduled), and one the feed already calls live."""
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
        add_game(conn, STARTED, now - timedelta(minutes=5))
        add_game(conn, LIVE, now + timedelta(hours=1), status="live")
    yield sessionmaker(engine, expire_on_commit=False)
    with engine.begin() as conn:
        wipe_analytics(conn)
        conn.execute(text(f"TRUNCATE {HOCKEY} RESTART IDENTITY CASCADE"))
