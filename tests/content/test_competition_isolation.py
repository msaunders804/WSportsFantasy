"""A second competition in the same tables must change nothing the hockey site reads."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from undertow.content import game_review, records, team_profile
from undertow.data.models import Game, Player, ProTeam, Season
from undertow.data.models.competition import PWHL_ID, Competition
from undertow.data.scope import competition_id, next_id
from undertow.fantasy import leagues, rankings, season_stats
from undertow.ingest import jobs
from undertow.predict import read
from undertow.web import accounts
from undertow.web import games as games_web

pytestmark = pytest.mark.db

NOW = datetime(2026, 1, 20, 18, tzinfo=UTC)


def hockey_view(session) -> dict:
    """Everything the hockey site reads without naming a season, in a comparable form."""
    game_review.clear_cache()
    return {
        "teams": sorted(game_review._teams(session)),
        "upcoming": [g.game_id for day in game_review.upcoming(session, NOW) for g in day.games],
        "results": [g.game_id for day in game_review.results(session).days for g in day.games],
        "nights": [
            (n.day, len(n.games))
            for n in game_review.nights(session, NOW.date() - timedelta(days=60), NOW)
        ],
        "records": (records.load(session).games, len(records.load(session).events)),
        "clubs": sorted(team_profile.clubs(session)),
        "race_teams": sorted(r.id for r in session.execute(read._TEAMS)),
        "logos": sorted(games_web.logos_by_code(session)),
        "logos_by_id": sorted(games_web.team_logos(session)),
        "pool": leagues.active_player_pool(session),
        "stat_seasons": season_stats.regular_seasons_with_stats(session),
        "ranking_seasons": rankings.history_season_ids(session),
        "current": accounts.current_season_id(session),
        "live": sorted(jobs.live_game_ids(session, NOW)),
    }


def add_other_competition(session) -> int:
    """A volleyball league with a current "Regular Season", two teams, a player and three games
    (one final, one live now, one tomorrow), named and timed to collide with hockey reads."""
    comp = competition_id(session, "testball")
    if comp is None:
        row = Competition(slug="testball", sport="volleyball", name="Testball")
        session.add(row)
        session.flush()
        comp = row.id
    season = Season(
        id=next_id(session),
        competition_id=comp,
        source_id="s1",
        name="2026 Regular Season",
        is_playoff=False,
        is_current=True,
    )
    home = ProTeam(
        id=next_id(session), competition_id=comp, source_id="t1", name="Alpha", code="TOR",
        city="Alpha", logo_url="https://example.test/a.svg",
    )  # fmt: skip
    away = ProTeam(
        id=next_id(session), competition_id=comp, source_id="t2", name="Beta", code="BET",
        city="Beta", logo_url="https://example.test/b.svg",
    )  # fmt: skip
    session.add_all([season, home, away])
    session.flush()
    session.add(
        Player(
            id=next_id(session),
            competition_id=comp,
            source_id="p1",
            first_name="Ann",
            last_name="Other",
            pro_team_id=home.id,
            status="active",
        )  # fmt: skip
    )
    for source, start, status, final_at in (
        ("g1", NOW - timedelta(days=1), "final", NOW - timedelta(hours=20)),
        ("g2", NOW - timedelta(minutes=30), "live", None),
        ("g3", NOW + timedelta(days=1), "scheduled", None),
    ):
        session.add(
            Game(
                id=next_id(session),
                competition_id=comp,
                source_id=source,
                season_id=season.id,
                home_team_id=home.id,
                away_team_id=away.id,
                start_utc=start,
                status=status,
                home_score=3,
                away_score=1,
                final_at=final_at,
            )  # fmt: skip
        )
    session.flush()
    return comp


def test_hockey_reads_ignore_another_competition(loaded):
    session = loaded
    session.execute(text("UPDATE season SET is_current = (id = 8)"))
    before = hockey_view(session)
    assert before["teams"] and before["results"] and before["current"] == 8

    comp = add_other_competition(session)
    assert comp != PWHL_ID
    assert session.scalar(text("SELECT count(*) FROM game WHERE competition_id = :c"), {"c": comp})

    assert hockey_view(session) == before


def test_new_ids_start_far_above_the_feed_ids(loaded):
    session = loaded
    assert next_id(session) >= 10_000_000
    assert session.scalar(text("SELECT max(id) FROM game")) < 10_000_000


def test_existing_rows_are_pwhl_and_carry_their_feed_id(loaded):
    session = loaded
    for table in ("season", "pro_team", "game"):
        wrong = session.scalar(
            text(
                f"SELECT count(*) FROM {table} "
                f"WHERE competition_id <> {PWHL_ID} OR source_id IS DISTINCT FROM id::text"
            )
        )
        assert wrong == 0, table


def test_game_score_is_the_same_column_under_both_names(loaded):
    game = loaded.get(Game, 210)
    assert (game.home_score, game.away_score) == (game.home_goals, game.away_goals)
