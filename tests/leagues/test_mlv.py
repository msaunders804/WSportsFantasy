"""MLV: reading the feed, storing it, the pages, and how often we ask."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from mlv_fixture import SCHEDULES, TEAMS, event, opening_week, reply
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from undertow.content import league_view
from undertow.data import get_engine
from undertow.data.scope import competition_id
from undertow.ingest import mlv as site
from undertow.leagues import mlv
from undertow.web import app as web_app

BEFORE = datetime(2026, 12, 11, 12, tzinfo=UTC)
CLUBS = site.parse_teams(TEAMS)

# ---- reading the feed (pure) ----


def test_only_real_clubs_and_real_matches_are_kept():
    assert set(CLUBS) == {4, 5, 6, 9}  # the all-star sides and seed stand-ins are not clubs
    matches = site.parse_matches(opening_week(), CLUBS, BEFORE)
    assert [m.source_id for m in matches] == ["673", "674", "675"]
    first = matches[0]
    # The row had no name for its first team; the team list supplies it.
    assert (first.home_slug, first.home_name) == ("grand-rapids-rise", "Grand Rapids Rise")
    assert (first.away_slug, first.status, first.sets) == ("orlando-valkyries", "scheduled", ())
    assert first.start_utc == datetime(2027, 1, 8, tzinfo=UTC) and first.venue == "Van Andel Arena"


def test_the_visitor_listed_first_is_still_the_away_team():
    rows = opening_week(first=(3, 1), second=(2, 3))
    first, second, _ = site.parse_matches(rows, CLUBS, datetime(2027, 1, 10, tzinfo=UTC))
    assert (first.status, first.home_sets, first.away_sets) == ("final", 3, 1)
    # Row 674 is "away": Vegas, listed first, visited Omaha and lost 2-3.
    assert (second.home_slug, second.away_slug) == ("omaha-supernovas", "vegas-thrill")
    assert (second.status, second.home_sets, second.away_sets) == ("final", 3, 2)


def test_a_match_is_final_only_with_a_result_and_live_only_near_its_start():
    start = "2027-01-08T00:00:00.000000Z"
    during = datetime(2027, 1, 8, 2, tzinfo=UTC)
    (live,) = site.parse_matches([event(1, 4, 6, start)], CLUBS, during)
    assert (live.status, live.home_sets, live.away_sets) == ("live", 0, 0)
    no_score = event(1, 4, 6, start, status="completed")  # marked done before the score is in
    assert site.parse_matches([no_score], CLUBS, during)[0].status == "live"
    assert site.parse_matches([no_score], CLUBS, BEFORE)[0].status == "scheduled"


def test_the_postseason_is_known_by_its_title_and_a_season_by_its_schedule():
    rows = [
        event(1, 4, 5, "2027-05-07T23:00:00.000000Z", (2, 3), title="No. 1 Rise vs. No. 4 Omaha"),
        event(2, 6, 5, "2027-05-09T19:00:00.000000Z", (3, 2), title="2027 MLV Championship"),
        event(3, 4, 6, "2025-05-10T00:00:00.000000Z", (3, 0), title="Semi Finals Rise vs Orlando"),
        event(4, 4, 6, "2027-02-01T00:00:00.000000Z", (3, 0)),
    ]
    matches = {m.source_id: m for m in site.parse_matches(rows, CLUBS, BEFORE)}
    assert [matches[k].postseason for k in "1234"] == [True, True, True, False]
    assert matches["2"].label == "2027 MLV Championship" and matches["4"].label == ""
    assert site.parse_schedule_id(SCHEDULES, 2027) == 107
    with pytest.raises(site.MlvError):
        site.parse_schedule_id(SCHEDULES, 2030)


# ---- asking the site ----


def fake_site(pages=1, status=200):
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if status != 200:
            return httpx.Response(status, text="no")
        path, page = request.url.path, int(request.url.params.get("page", 1))
        if path.startswith("/api/schedules"):
            return httpx.Response(200, json=reply(SCHEDULES))
        if path.startswith("/api/teams"):
            return httpx.Response(200, json=reply(TEAMS))
        rows = opening_week()
        half = len(rows) // 2
        part = rows if pages == 1 else (rows[:half] if page == 1 else rows[half:])
        return httpx.Response(200, json=reply(part, page, pages))

    client = httpx.Client(
        transport=httpx.MockTransport(handler), headers={"User-Agent": "UndertowSports/test"}
    )
    return site.MlvSite(client=client, min_interval=0), asked


def test_every_page_is_read_and_the_slow_lists_are_asked_for_once():
    source, asked = fake_site(pages=2)
    url, matches = mlv.read(source, 2027, BEFORE)
    assert len(matches) == 3 and url.endswith("filter[schedule_id]=107")
    assert [r.url.path for r in asked] == [
        "/api/schedules/", "/api/teams", "/api/schedule-events/", "/api/schedule-events/",
    ]  # fmt: skip
    assert asked[2].url.params["filter[schedule_id]"] == "107"
    assert [r.url.params["page"] for r in asked[2:]] == ["1", "2"]
    assert all(r.headers["user-agent"] == "UndertowSports/test" for r in asked)
    mlv.read(source, 2027, BEFORE)
    assert len(asked) == 6  # a second read asks only for the matches


def test_a_refusal_or_a_changed_reply_fails_loudly():
    source, _ = fake_site(status=403)
    with pytest.raises(site.MlvError):
        mlv.read(source, 2027, BEFORE)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    with pytest.raises(site.MlvError):
        site.MlvSite(client=client, min_interval=0).schedules()


# ---- storing and the pages ----


@pytest.fixture
def db():
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE shot_event, penalty_event, skater_game_stats, goalie_game_stats, game, "
                "player, pro_team, season, raw_snapshot, job_run RESTART IDENTITY CASCADE"
            )
        )
    yield engine
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE game, player, pro_team, season, raw_snapshot CASCADE"))
        conn.execute(text("DELETE FROM competition WHERE slug = 'mlv'"))


class FakeFeed:
    def __init__(self, rows):
        self.by_schedule, self.asked = {107: rows}, []

    def schedules(self):
        return SCHEDULES

    def teams(self):
        return TEAMS

    def events(self, schedule_id):
        self.asked.append(schedule_id)
        return self.by_schedule[schedule_id]


@pytest.mark.db
def test_a_season_is_stored_once_and_results_are_asked_for_only_when_due(db):
    sf = sessionmaker(db)
    source = FakeFeed(opening_week())
    assert mlv.sync(sf, source, 2027, BEFORE) == "matches=3 final=0 teams=4"
    mlv.sync(sf, source, 2027, BEFORE)
    with Session(db) as s:
        comp = competition_id(s, "mlv")
        teams = s.execute(
            text("SELECT code, city, nickname, conference FROM pro_team WHERE competition_id = :c"),
            {"c": comp},
        ).all()
        assert sorted(tuple(t) for t in teams) == [
            ("GR", "Grand Rapids", "Rise", "East"),
            ("LV", "Vegas", "Thrill", "West"),
            ("OMA", "Omaha", "Supernovas", "West"),
            ("ORL", "Orlando", "Valkyries", "East"),
        ]
        games = s.execute(text("SELECT count(*) FROM game WHERE competition_id = :c"), {"c": comp})
        assert games.scalar() == 3
        # Four weeks before opening night nothing is within two weeks, so the page shows the
        # season's first week instead of nothing.
        data = league_view.load(s, comp, "America/New_York")
        opening = [m.home.code for day in data.upcoming(BEFORE) for m in day.matches]
        assert opening == ["GR", "OMA"]  # the third match is eight days after the first
        late = data.upcoming(datetime(2027, 1, 9, 12, tzinfo=UTC))
        assert [m.home.code for day in late for m in day.matches] == ["OMA"]

    start = datetime(2027, 1, 8, tzinfo=UTC)
    source.asked.clear()
    assert mlv.check_results(sf, source, 2027, start + timedelta(minutes=60)) == "nothing due"
    assert source.asked == []
    source.by_schedule[107] = opening_week(first=(3, 1))
    assert "final=1" in mlv.check_results(sf, source, 2027, start + timedelta(minutes=95))
    assert mlv.check_results(sf, source, 2027, start + timedelta(hours=3)) == "nothing due"


@pytest.mark.db
def test_the_pages_show_sets_won_and_volleyball_holds_both_leagues(db, monkeypatch):
    sf = sessionmaker(db)
    rows = opening_week(first=(3, 1), second=(2, 3))
    mlv.sync(sf, FakeFeed(rows), 2027, datetime(2027, 1, 10, tzinfo=UTC))
    with Session(db) as s:
        data = league_view.load(s, competition_id(s, "mlv"), "America/New_York")
    assert data.season_name == "2027"
    first = next(m for m in data.matches if m.home.code == "GR" and m.final)
    assert first.headline == "Grand Rapids beat Orlando 3-1" and first.segments == ()
    assert [(r.team.code, r.row.wins) for r in data.standings()["West"]] == [("OMA", 1), ("LV", 0)]

    monkeypatch.setenv("LEAGUES", "pwhl,lovb,mlv")
    from undertow.config import get_settings

    get_settings.cache_clear()
    try:
        client = TestClient(web_app.create_app(), follow_redirects=False)
        games = client.get("/mlv/games")
        assert games.status_code == 200 and "Grand Rapids beat Orlando 3-1." in games.text
        assert '<span class="tag">4 sets</span>' in games.text
        menu = games.text.split('data-menu="volleyball"')[1].split("</details>")[0]
        assert 'data-group="lovb">LOVB<' in menu and 'href="/lovb/games"' in menu
        assert '<p class="nav-group is-current" data-group="mlv">MLV</p>' in menu
        assert games.text.count('class="nav-menu"') == 2  # PWHL and Volleyball
        assert '<small class="wordmark-sport">volleyball</small>' in games.text
        match = client.get(f"/mlv/games/{first.id}")
        assert match.status_code == 200 and "Sets won" in match.text
        assert "Set by set" not in match.text
        assert "<img" not in match.text.split("<main")[1].split("</main>")[0]  # no league marks
        standings = client.get("/mlv/standings")
        assert standings.status_code == 200 and "Eastern Conference" in standings.text
        assert ">Points<" not in standings.text and "rules may differ" in standings.text
        assert client.get("/mlv/teams/gr").status_code == 200
    finally:
        monkeypatch.delenv("LEAGUES")
        get_settings.cache_clear()
        web_app.create_app()


@pytest.mark.db
def test_earlier_seasons_are_loaded_once_with_their_playoffs_apart(db):
    sf = sessionmaker(db)
    source = FakeFeed(opening_week())
    source.by_schedule[74] = [
        event(1, 4, 6, "2026-01-10T00:00:00.000000Z", (3, 0)),
        event(2, 6, 5, "2026-05-09T19:00:00.000000Z", (3, 2), title="2026 MLV Championship"),
    ]
    mlv.sync(sf, source, 2027, BEFORE)
    source.asked.clear()
    assert mlv.fill_history(sf, source, [2026], BEFORE).startswith("2026: matches=2 final=2")
    assert mlv.fill_history(sf, source, [2026], BEFORE) == "nothing to load"
    assert source.asked == [74]
    with Session(db) as s:
        seasons = s.execute(
            text(
                "SELECT s.name, s.is_current, s.is_playoff, count(g.id) FROM season s "
                "JOIN competition c ON c.id = s.competition_id AND c.slug = 'mlv' "
                "LEFT JOIN game g ON g.season_id = s.id GROUP BY 1, 2, 3 ORDER BY 1"
            )
        ).all()
        assert [tuple(r) for r in seasons] == [
            ("2026", False, False, 1),
            ("2026 Playoffs", False, True, 1),
            ("2027", True, False, 3),
        ]


def test_the_job_schedule_is_light_and_settings_choose_the_seasons():
    from undertow.worker.main import build_scheduler

    jobs = {j.id: j for j in build_scheduler(groups=["mlv"]).get_jobs()}
    assert set(jobs) == {"mlv_schedule", "mlv_results", "mlv_history"}
    assert jobs["mlv_results"].trigger.interval == timedelta(minutes=20)

    class S:
        mlv_season = 2027
        mlv_past_seasons = "2026, 2025,2027,,x"

    assert mlv.past_seasons(S) == [2025, 2026]
    assert mlv.team_in("new-club", "Tulsa Twisters").code == "TUL"
    assert mlv.team_in("la", "Los Angeles Thunder").city == "Los Angeles"
