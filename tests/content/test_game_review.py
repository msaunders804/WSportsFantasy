"""Game review: cross-checks, storyline detectors and the page structure.

The pure tests build a small made-up game by hand. The `db` tests run the real path on the two
recorded games (210: regulation with play-by-play; 227: shootout, box score only).
"""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from undertow.content import game_review as gr
from undertow.content import location_repair, review_charts, storylines
from undertow.content.game_facts import (
    GameFacts,
    Goal,
    Goalie,
    History,
    Shot,
    Skater,
    Spot,
    Summary,
    Team,
    load_facts,
    parse_summary,
)
from undertow.content.review_checks import check, wrong_side_share
from undertow.content.review_config import CONFIG

AWAY = Team(1, "AWY", "Away Anchors", "Awayville")
HOME = Team(2, "HOM", "Home Harbours", "Hometown")


def skater(pid, team, name, goals=0, assists=0, shots=0, **extra) -> Skater:
    base = dict(
        player_id=pid,
        name=name,
        pos="F",
        team_id=team.id,
        goals=goals,
        assists=assists,
        shots=shots,
        hits=0,
        blocks=0,
        toi_seconds=900,
        faceoff_wins=0,
        faceoff_attempts=0,
        pp_goals=0,
        gwg=0,
        en_goals=0,
    )
    return Skater(**{**base, **extra})


def goalie(pid, team, name, saves, against, decision) -> Goalie:
    return Goalie(
        player_id=pid,
        name=name,
        team_id=team.id,
        toi_seconds=3600,
        shots_against=against,
        saves=saves,
        goals_against=against - saves,
        decision=decision,
        shutout=saves == against,
        started=True,
    )


def goal(period, seconds, team, pid, scorer, away_score, home_score, **flags) -> Goal:
    return Goal(
        period,
        seconds,
        team.id,
        pid,
        scorer,
        (),
        away_score=away_score,
        home_score=home_score,
        **flags,
    )


def game(**changes) -> GameFacts:
    """Away 2, Home 3. Home trailed 2-0, tied it, and won in the last minute while being
    outshot 34-14. The home goalie stopped 32 of 34."""
    goals = [
        goal(1, 100, AWAY, 11, "Ava Away", 1, 0),
        goal(1, 400, AWAY, 12, "Bea Away", 2, 0),
        goal(2, 300, HOME, 21, "Hana Home", 2, 1),
        goal(2, 900, HOME, 21, "Hana Home", 2, 2),
        goal(3, 1150, HOME, 22, "Ida Home", 2, 3, game_winner=True),
    ]
    summary = Summary(
        goals=goals,
        attendance=9000,
        stars=[("Hana Home", "HOM")],
        shots_by_period={AWAY.id: [14, 10, 10], HOME.id: [4, 6, 4]},
        power_plays={AWAY.id: (0, 2), HOME.id: (0, 1)},
        team_shots={AWAY.id: 34, HOME.id: 14},
        shootout=None,
        fetched_at=datetime(2026, 12, 8, 12, tzinfo=UTC),
    )
    facts = GameFacts(
        game_id=1,
        season_id=11,
        season_name="2026-27 Regular Season",
        start_utc=datetime(2026, 12, 5, 20, tzinfo=UTC),
        away=AWAY,
        home=HOME,
        away_goals=2,
        home_goals=3,
        result_type="REG",
        venue="Harbour Rink",
        location="Hometown, ON",
        skaters=[
            skater(11, AWAY, "Ava Away", goals=1, shots=20),
            skater(12, AWAY, "Bea Away", goals=1, shots=14),
            skater(21, HOME, "Hana Home", goals=2, shots=8),
            skater(22, HOME, "Ida Home", goals=1, shots=6, gwg=1),
        ],
        goalies=[
            goalie(19, AWAY, "Gia Away", 11, 14, "L"),
            goalie(29, HOME, "Greta Home", 32, 34, "W"),
        ],
        summary=summary,
        shots=[],
        series=[],
        next_meeting=None,
        history=History(),
    )
    return replace(facts, **changes)


def keys(facts) -> list[str]:
    return [s.key for s in storylines.detect(facts, check(facts))]


def test_a_clean_game_passes_every_check_and_leads_with_its_three_best_storylines():
    facts = game()
    assert check(facts).problems == ()
    review = gr.build_review(facts)
    assert review.headline == "Hometown beat Awayville 3-2"
    assert [s.key for s in review.storylines] == ["comeback", "late_winner", "shot_edge"]
    # A good night on an ordinary number of shots (32 of 34) is not a storyline.
    assert not any("Greta Home" in s.sentence for s in review.storylines + review.more_storylines)
    # The team that lost still gets its bright spot in the top three.
    assert {s.team_id for s in review.storylines} == {AWAY.id, HOME.id}
    assert review.storylines[2].sentence == (
        "Awayville put 34 shots on goal and held Hometown to 14."
    )
    # One line per player: the late winner is Ida's, the two goals are Hana's.
    rest = [s.key for s in review.more_storylines]
    assert rest == ["two_goals", "built_lead", "perfect_kill"]
    assert review.goals is not None and review.goalies is not None and review.flow is None


def test_phrasing_is_stable_for_a_game_and_varies_between_games():
    first = storylines.detect(game(), check(game()))[0].sentence
    assert storylines.detect(game(), check(game()))[0].sentence == first
    other = game(game_id=2)
    assert storylines.detect(other, check(other))[0].sentence != first


def test_score_mismatch_hides_everything_built_from_player_lines():
    facts = game(home_goals=4)  # schedule says 4, player lines and goal list say 3
    checks = check(facts)
    assert {"box", "scoring"} <= checks.hidden
    review = gr.build_review(facts)
    assert review.goals is None and review.standouts is None and review.box is None
    assert review.storylines == [] and review.more_storylines == []
    assert (review.away_goals, review.home_goals) == (2, 4)  # the header still shows


def test_goal_list_mismatch_hides_the_scoring_summary_and_its_storylines():
    facts = game()
    short = replace(facts.summary, goals=facts.summary.goals[:-1])
    facts = replace(facts, summary=short)
    assert "scoring" in check(facts).hidden
    review = gr.build_review(facts)
    assert review.goals is None
    assert not {"comeback", "late_winner", "built_lead"} & {s.key for s in review.storylines}
    assert review.goalies is not None  # unaffected sections stay


def test_goalie_lines_that_do_not_add_up_hide_the_goalie_table_and_goalie_storylines():
    facts = game()
    bad = replace(facts.goalies[1], saves=33)
    facts = replace(facts, goalies=[facts.goalies[0], bad])
    assert "goalies" in check(facts).hidden
    review = gr.build_review(facts)
    assert review.goalies is None
    busy = replace(facts.goalies[1], saves=40, shots_against=41)  # would be a busy night
    facts = replace(facts, goalies=[facts.goalies[0], replace(busy, saves=41)])
    assert "goalies" in check(facts).hidden
    assert "goalie_busy" not in keys(facts)


def shots_for(facts, away, home, flip=0) -> list[Shot]:
    """Play-by-play shots on goal matching the goal list, with the home team at low x."""
    out = []
    for team, count, is_home in ((facts.away, away, False), (facts.home, home, True)):
        goal_times = [(g.period, g.seconds) for g in facts.summary.goals if g.team_id == team.id]
        for i in range(count):
            period, seconds = goal_times[i] if i < len(goal_times) else (1 + i % 3, 30 * i)
            x = 100 if is_home else 500
            if flip and not is_home and i >= count - flip:
                x = 100  # plotted in the shooter's own half
            out.append(
                Shot(
                    period, seconds, team.id, is_home, "Shooter", x, 150, True, i < len(goal_times)
                )
            )
    return out


def test_play_by_play_within_one_shot_draws_both_charts_but_prints_totals_only_when_exact():
    facts = game()
    exact = gr.build_review(replace(facts, shots=shots_for(facts, 34, 14)))
    assert exact.flow.show_totals and "finished with 34" in exact.flow.summary
    assert [line.total for line in exact.flow.lines] == [34, 14]
    assert sum(len(line.goals) for line in exact.flow.lines) == 5
    assert exact.shot_map is not None and len(exact.shot_map.dots) == 48

    one_off = gr.build_review(replace(facts, shots=shots_for(facts, 33, 14)))
    assert one_off.flow is not None and not one_off.flow.show_totals
    assert "33" not in one_off.flow.summary

    two_off = gr.build_review(replace(facts, shots=shots_for(facts, 32, 14)))
    assert two_off.flow is None and two_off.shot_map is None
    assert any("[flow]" in p for p in two_off.problems)


def test_shot_map_is_dropped_when_locations_look_wrong_but_the_flow_chart_stays():
    facts = game()
    review = gr.build_review(replace(facts, shots=shots_for(facts, 34, 14, flip=8)))
    assert review.flow is not None and review.shot_map is None
    assert any("[shot_map]" in p for p in review.problems)


def test_firsts_are_only_claimed_with_the_full_history_loaded():
    facts = game()
    assert not {"franchise_first", "debut", "first_goal"} & set(keys(facts))
    history = History(
        complete=True,
        team_games={AWAY.id: 0, HOME.id: 60},
        team_wins={AWAY.id: 0, HOME.id: 30},
        skater_games={12: 40, 21: 12, 22: 5},  # Ava (11) has never played
        skater_goals={12: 0, 21: 3, 22: 1},
        goalie_games={19: 3, 29: 80},
    )
    found = {s.key: s for s in storylines.detect(replace(facts, history=history), check(facts))}
    assert found["franchise_first"].sentence in (
        "Ava Away scored the first regular-season goal in Away Anchors history.",
        "The first regular-season goal in Away Anchors history belongs to Ava Away.",
    )
    # Ava's line is the franchise first, so her debut is not repeated; Bea's first goal is new.
    assert "debut" not in found
    assert found["first_goal"].sentence == (
        "Bea Away's first PWHL regular-season goal came in game number 41."
    )


def test_a_debut_is_reported_with_what_she_did():
    facts = game()
    history = History(
        complete=True, team_games={AWAY.id: 9, HOME.id: 9}, skater_games={11: 3, 12: 3, 22: 3}
    )
    found = {s.key: s for s in storylines.detect(replace(facts, history=history), check(facts))}
    assert found["debut"].sentence == "Hana Home's first PWHL regular-season game: 2 goals."
    assert found["debut"].priority == CONFIG.priorities["debut"] + 2 * CONFIG.debut_goal_bonus


def test_overtime_winner_shutout_and_power_play_winner():
    goals = [goal(4, 49, HOME, 22, "Ida Home", 0, 1, game_winner=True, power_play=True)]
    base = game()
    summary = replace(
        base.summary,
        goals=goals,
        shots_by_period={AWAY.id: [8, 8, 8, 0], HOME.id: [9, 9, 9, 1]},
        power_plays={AWAY.id: (0, 3), HOME.id: (1, 2)},
        team_shots={AWAY.id: 24, HOME.id: 28},
    )
    facts = replace(
        base,
        away_goals=0,
        home_goals=1,
        result_type="OT",
        summary=summary,
        skaters=[
            skater(11, AWAY, "Ava Away", shots=24),
            skater(22, HOME, "Ida Home", goals=1, shots=28, gwg=1, pp_goals=1),
        ],
        goalies=[
            goalie(19, AWAY, "Gia Away", 27, 28, "OTL"),
            goalie(29, HOME, "Greta Home", 24, 24, "W"),
        ],
    )
    assert check(facts).problems == ()
    review = gr.build_review(facts)
    assert review.headline == "Hometown beat Awayville 1-0 in overtime"
    top = {s.key: s.sentence for s in review.storylines}
    assert top["overtime_winner"] in (
        "Ida Home won it for Hometown 49 seconds into overtime.",
        "Ida Home scored the overtime winner for Hometown, 49 seconds into the extra period.",
    )
    assert "shutout" in top and "24" in top["shutout"]
    assert not any(
        "Gia Away" in sentence for sentence in top.values()
    )  # 23 of 24 is a normal night
    assert review.period_labels == ["1st", "2nd", "3rd", "OT"]
    assert [name for name, _ in review.periods] == [
        "1st period",
        "2nd period",
        "3rd period",
        "Overtime",
    ]


def test_biggest_crowd_needs_enough_games_and_must_be_the_single_largest():
    facts = game()
    few = replace(facts, history=History(season_crowds={1: 9000, 2: 5000}))
    assert "big_crowd" not in keys(few)
    most = replace(facts, history=History(season_crowds={1: 9000, 2: 5000, 3: 8000, 4: 7000}))
    assert "big_crowd" in keys(most)
    beaten = replace(facts, history=History(season_crowds={1: 9000, 2: 9500, 3: 8000, 4: 7000}))
    assert "big_crowd" not in keys(beaten)


def test_every_team_gets_a_line_even_on_a_quiet_night():
    base = game()
    summary = replace(
        base.summary,
        goals=[goal(2, 300, HOME, 21, "Hana Home", 0, 1, game_winner=True)],
        shots_by_period={AWAY.id: [5, 5, 5], HOME.id: [5, 5, 6]},
        power_plays={AWAY.id: (0, 0), HOME.id: (0, 0)},
        team_shots={AWAY.id: 15, HOME.id: 16},
        attendance=None,
    )
    facts = replace(
        base,
        away_goals=0,
        home_goals=1,
        summary=summary,
        skaters=[
            skater(11, AWAY, "Ava Away", shots=15),
            skater(21, HOME, "Hana Home", goals=1, shots=16, gwg=1),
        ],
        goalies=[
            goalie(19, AWAY, "Gia Away", 15, 16, "L"),
            goalie(29, HOME, "Greta Home", 15, 15, "W"),
        ],
    )
    review = gr.build_review(facts)
    by_team = {s.team_id: s for s in review.storylines}
    assert by_team[AWAY.id].key == "team_leader"
    assert by_team[AWAY.id].sentence == "Ava Away led Awayville with 15 shots on goal."


def test_no_upset_or_odds_storyline_exists():
    names = {d.__name__ for d in storylines.DETECTORS}
    assert not any("upset" in n or "odds" in n or "probab" in n for n in names)


@pytest.mark.db
def test_recorded_regulation_game_with_play_by_play(loaded):
    review = gr.get_review(loaded, 210)
    assert review.headline == "Toronto beat Minnesota 2-1"
    assert review.problems == ()
    assert (review.day, review.venue, review.attendance) == (
        "Friday, November 21, 2025",
        "Grand Casino Arena",
        9138,
    )
    assert [g.scorer for g in review.goals] == [
        "Kendall Coyne Schofield",
        "Ella Shelton",
        "Kiara Zanon",
    ]
    assert review.goals[-1].tags == ["GWG"] and review.goals[-1].time == "5:44"
    assert [(g.name, g.saves, g.shots_against, g.save_pct_text) for g in review.goalies] == [
        ("Raygan Kirk", 30, 31, ".968"),
        ("Maddie Rooney", 17, 19, ".895"),
    ]
    away, home = review.team_stats
    assert (away.team.code, away.shots, away.shots_by_period, away.power_play) == (
        "TOR",
        19,
        [6, 8, 5],
        (0, 3),
    )
    assert (home.team.code, home.shots, home.shots_by_period) == ("MIN", 31, [11, 8, 12])
    lead = review.storylines[0]
    assert lead.key == "control_in_loss" and lead.team_id == home.team.id
    assert "31" in lead.sentence and "19" in lead.sentence  # Minnesota outshot Toronto 31-19
    assert not any(s.key == "shot_edge" for s in review.storylines + review.more_storylines)
    assert {s.team_id for s in review.storylines} == {away.team.id, home.team.id}
    assert review.flow is not None and review.shot_map is not None
    assert [line.total for line in review.flow.lines] == [19, 31]
    # The test database has no earlier seasons loaded, so nobody is called a debutant.
    everything = review.storylines + review.more_storylines
    assert not {"debut", "first_goal", "franchise_first", "goalie_debut"} & {
        s.key for s in everything
    }


@pytest.mark.db
def test_recorded_shootout_game_without_play_by_play(loaded):
    review = gr.get_review(loaded, 227)
    assert review.headline == "Montréal beat Toronto 2-1 in a shootout"
    assert review.problems == ()
    assert len(review.goals) == 2  # the shootout winner is in the score, not the goal list
    assert review.storylines[0].sentence == (
        "Montréal won in a shootout after the teams finished overtime tied 1-1. "
        "Marie-Philip Poulin scored the deciding goal."
    )
    assert "scoring on 1 of 5 tries to Toronto's 0 of 5" in review.shootout_text
    assert review.flow is None and review.shot_map is None  # no play-by-play: no charts
    assert [t.goals for t in review.team_stats] == [1, 1]


@pytest.mark.db
def test_unknown_and_unfinished_games_have_no_review(loaded):
    from sqlalchemy import select

    from undertow.data.models import Game

    assert gr.get_review(loaded, 999_999) is None
    game_row = loaded.scalar(select(Game).where(Game.id == 211))
    game_row.status = "scheduled"
    loaded.flush()
    assert load_facts(loaded, 211) is None


@pytest.mark.db
def test_results_and_upcoming_lists(loaded):
    page = gr.results(loaded)
    ids = [r.game_id for day in page.days for r in day.games]
    assert ids == [227, 210]  # only games with a box score, newest first
    assert page.days[0].label == "Wednesday, December 17, 2025"

    from sqlalchemy import select

    from undertow.data.models import Game

    later = loaded.scalar(select(Game).where(Game.id == 300))
    later.status = "scheduled"
    loaded.flush()
    groups = gr.upcoming(loaded, now=later.start_utc.replace(hour=0))
    assert [g.game_id for day in groups for g in day.games] == [300]
    assert groups[0].games[0].home_win_probability is None  # the slot predictions will fill


def test_parse_summary_reads_running_score_and_flags():
    payload = {
        "details": {"attendance": 0},
        "hasShootout": False,
        "periods": [
            {
                "info": {"id": "1"},
                "stats": {"homeShots": "5", "visitingShots": "7"},
                "goals": [
                    {
                        "team": {"id": 2},
                        "time": "4:31",
                        "scoredBy": {"id": 21, "firstName": "Hana", "lastName": "Home"},
                        "assists": [{"id": 22, "firstName": "Ida", "lastName": "Home"}],
                        "properties": {"isPowerPlay": "1", "isGameWinningGoal": "1"},
                    }
                ],
            }
        ],
        "homeTeam": {"stats": {"shots": 5, "powerPlayGoals": 1, "powerPlayOpportunities": 2}},
        "visitingTeam": {"stats": {"shots": 7, "powerPlayGoals": 0, "powerPlayOpportunities": 1}},
    }
    summary = parse_summary(payload, home_id=2, away_id=1)
    only = summary.goals[0]
    assert (only.seconds, only.scorer, only.assists, only.tags) == (
        271,
        "Hana Home",
        ("Ida Home",),
        ["PP", "GWG"],
    )
    assert (only.away_score, only.home_score) == (0, 1)
    assert summary.attendance is None  # a zero crowd means "not recorded", not an empty arena
    assert summary.power_plays == {2: (1, 2), 1: (0, 1)}
    assert summary.shots_by_period == {2: [5], 1: [7]}


def attempts(team, is_home, period, times, on_goal=True):
    return [Shot(period, t, team.id, is_home, "Shooter", 300, 150, on_goal, False) for t in times]


def test_momentum_counts_every_attempt_around_each_minute_and_stays_inside_a_period():
    facts = game()
    shots = (
        # Away: five attempts (two of them blocked) between 5:00 and 6:00 of the 1st.
        attempts(facts.away, False, 1, [300, 310, 320])
        + attempts(facts.away, False, 1, [330, 340], on_goal=False)
        # Home: one attempt in the last minute of the 1st, two in the first minute of the 2nd.
        + attempts(facts.home, True, 1, [1190])
        + attempts(facts.home, True, 2, [10, 20])
    )
    gaps = review_charts.minute_gaps(shots, facts.away.id, 3600)
    assert len(gaps) == 60
    # Minute 5 holds the attempts; the window reaches two minutes back and two ahead.
    assert gaps[2] == 0 and gaps[3:8] == [5, 5, 5, 5, 5] and gaps[8] == 0
    # The intermission is a wall: late 1st sees only its own attempt, early 2nd only its two.
    assert gaps[17:20] == [-1, -1, -1] and gaps[20:23] == [-2, -2, -2] and gaps[23] == 0


def test_momentum_chart_puts_away_above_home_below_and_says_who_had_the_pressure():
    facts = game()
    shots = attempts(facts.away, False, 1, range(0, 1200, 50)) + attempts(
        facts.home, True, 3, [600, 610]
    )
    m = review_charts.momentum(replace(facts, shots=shots))
    assert (m.away_minutes, m.home_minutes, m.minutes) == (20, 5, 60)
    assert all(b.y + b.h <= m.mid_y + 0.1 for b in m.bars if b.side == "away")
    assert all(b.y >= m.mid_y for b in m.bars if b.side == "home")
    assert all(m.plot_top <= b.y and b.y + b.h <= m.plot_bottom for b in m.bars)
    assert all(m.plot_left <= b.x and b.x + b.w <= m.plot_right + 0.1 for b in m.bars)
    assert m.takeaway == (
        f"{facts.away.short} had more of the pressure in 20 of the game's 60 minutes, "
        f"{facts.home.short} in 5. The other 35 were even. The longest spell belonged to "
        f"{facts.away.short}: 20 minutes in a row, from 0:00 to 20:00 of the 1st period."
    )
    assert "possession" not in (m.takeaway + m.summary).lower()


def test_momentum_is_shared_when_close_and_absent_without_play_by_play():
    facts = game()
    shots = attempts(facts.away, False, 1, [300]) + attempts(facts.home, True, 2, [300])
    m = review_charts.momentum(replace(facts, shots=shots))
    assert m.takeaway.startswith("The pressure was shared:") and "spell" not in m.takeaway
    assert review_charts.momentum(replace(facts, shots=[])) is None
    review = gr.build_review(replace(facts, shots=shots_for(facts, 34, 14)))
    assert review.momentum is not None and len(review.momentum.goals) == 5


def spots(period, x, count, kind="faceoff"):
    return tuple(Spot(kind, period, x) for _ in range(count))


def test_territory_counts_everything_with_a_place_by_the_end_it_happened_in():
    facts = game()
    # Home attacks low x. 1st period: 40 events in the away end, 10 in the middle, 10 in the
    # home end. 2nd: an even 20 and 20.
    where = (
        spots(1, 100, 30) + spots(1, 300, 10) + spots(1, 500, 10, "hit")
        + spots(2, 150, 20) + spots(2, 450, 20, "hit")
    )  # fmt: skip
    shots = attempts(facts.home, True, 1, range(10))  # ten home attempts, plotted at x=300
    shots = [replace(s, x=100) for s in shots]
    t = review_charts.territory(replace(facts, shots=shots, spots=where))
    assert (t.game.home_attack, t.game.middle, t.game.away_attack, t.game.events) == (
        60,
        10,
        30,
        100,
    )
    first, second = t.periods
    assert (first.label, first.home_attack, first.middle, first.away_attack) == ("1st", 67, 17, 16)
    assert (second.home_attack, second.middle, second.away_attack) == (50, 0, 50)
    assert t.takeaway == (
        f"More of the game was played in {facts.away.short}'s end: 60% of the action was "
        f"there, against 30% in {facts.home.short}'s. The 1st period tilted the most, with "
        f"67% of it in {facts.away.short}'s end."
    )
    for row in [t.game, *t.periods]:
        assert row.home_attack + row.middle + row.away_attack == 100
    assert "possession" not in (t.takeaway + t.summary).lower()


def test_territory_is_even_when_close_and_hidden_without_faceoffs_or_enough_events():
    facts = game()
    even = spots(1, 100, 50) + spots(1, 500, 48, "hit")
    t = review_charts.territory(replace(facts, shots=[], spots=even))
    assert t.takeaway.startswith("The play was split almost evenly: 51%") and "tilted" not in (
        t.takeaway
    )
    assert review_charts.territory(replace(facts, shots=[], spots=spots(1, 100, 30))) is None
    # Shots alone are not territory: a game stored before faceoffs and hits were kept.
    shots = shots_for(facts, 60, 60)
    assert review_charts.territory(replace(facts, shots=shots, spots=())) is None
    review = gr.build_review(replace(facts, shots=shots_for(facts, 34, 14), spots=even))
    assert review.territory is not None


def wrong_end_shot(period, seconds, is_home):
    return Shot(period, seconds, 0, is_home, "Shooter", 500 if is_home else 100, 100, True, False)


def test_a_repaired_game_passes_the_check_and_the_page_says_what_was_done():
    facts = game()
    # The scorer forgot to switch ends late in the 3rd period.
    shots = shots_for(facts, 34, 14)
    late = [wrong_end_shot(3, 1000 + 5 * i, i % 2 == 0) for i in range(1, 11)]
    late = [replace(s, team_id=facts.home.id if s.is_home else facts.away.id) for s in late]
    broken = shots + late
    assert wrong_side_share(replace(facts, shots=broken)) > 0.10
    assert not check(replace(facts, shots=broken)).ok("shot_map")

    fixed, _, fixes = location_repair.repair(sorted(broken, key=lambda s: (s.period, s.seconds)))
    assert fixes and wrong_side_share(replace(facts, shots=fixed)) == 0
    assert gr.location_note(replace(facts, shots=fixed, location_fixes=fixes)).startswith(
        "Corrected: at the arena, "
    )
    assert gr.location_note(facts) == ""


def test_the_note_names_each_kind_of_stretch_in_plain_words():
    facts = game()
    fixes = (
        location_repair.Fix(1, 0, None, 20, 0),
        location_repair.Fix(2, 0, 602, 18, 0),
        location_repair.Fix(3, 217, 403, 6, 3),
        location_repair.Fix(4, 100, None, 1, 0),
    )
    note = gr.location_note(replace(facts, location_fixes=fixes))
    assert note == (
        "Corrected: at the arena, all of the 1st period, the first 10:02 of the 2nd period, "
        "the 3rd period from 3:37 to 6:43 and overtime from 1:40 on were entered at the wrong "
        "end of the ice, so we turned those 45 shot attempts, and the faceoffs and hits with "
        "them, around. Everything else is as recorded."
    )


def test_the_note_covers_a_goal_at_the_wrong_net_alone_and_with_a_stretch():
    facts = game()
    one = (location_repair.Fix(2, 755, 755, 1, 0, "goal"),)
    assert gr.location_note(replace(facts, location_fixes=one)) == (
        "Corrected: at the arena, the goal at 12:35 of the 2nd period was entered at the wrong "
        "net, so we turned it around. Everything else is as recorded."
    )
    both = (
        location_repair.Fix(1, 0, None, 20, 0),
        *one,
        location_repair.Fix(4, 60, 60, 1, 0, "goal"),
    )
    assert gr.location_note(replace(facts, location_fixes=both)) == (
        "Corrected: at the arena, all of the 1st period was entered at the wrong end of the "
        "ice, so we turned those 20 shot attempts around. Also, the goals at 12:35 of the 2nd "
        "period and 1:00 of overtime were entered at the wrong net, so we turned them around. "
        "Everything else is as recorded."
    )


def busy_game(saves, against, decision="W"):
    """The base game with the home goalie facing `against` shots (the away team's total)."""
    facts = game()
    summary = replace(
        facts.summary,
        team_shots={AWAY.id: against, HOME.id: 14},
        shots_by_period={AWAY.id: [against - 20, 10, 10], HOME.id: [4, 6, 4]},
    )
    skaters = [replace(s, shots=against - 14) if s.player_id == 11 else s for s in facts.skaters]
    goalies = [facts.goalies[0], goalie(29, HOME, "Greta Home", saves, against, decision)]
    return replace(facts, summary=summary, skaters=skaters, goalies=goalies)


def test_a_goalie_leads_only_for_a_shutout_or_an_unusually_busy_night():
    # 35 of 37 is an excellent night and still not a storyline: one shot short of "busy".
    assert "goalie_busy" not in keys(busy_game(35, 37))
    facts = busy_game(38, 40)
    assert check(facts).problems == ()
    story = next(s for s in storylines.detect(facts, check(facts)) if s.key == "goalie_busy")
    assert story.sentence in (
        "Greta Home faced 40 shots, far more than most nights, and stopped 38 of them in a "
        "Hometown win.",
        "Awayville put 40 shots on Greta Home. She stopped 38, and Hometown won.",
    )
    assert ("Saves", "38 of 40") in story.numbers
    assert story.priority < CONFIG.priorities["control"]
    # The old names are gone: nothing can bring back "the goalie did well" as a lead.
    assert not {"goalie_steal", "goalie_night"} & set(CONFIG.priorities)


def play(facts, away_end=20, home_end=60):
    """The base game with play-by-play: 34 away shots, 14 home shots, and faceoffs mostly in
    the home team's end (the away team attacks high x)."""
    where = spots(1, 500, home_end) + spots(2, 100, away_end, "hit")
    return replace(facts, shots=shots_for(facts, 34, 14), spots=where)


def test_a_team_ahead_on_shots_pressure_and_territory_carried_the_play():
    facts = play(game())
    assert check(facts).problems == ()
    found = storylines.detect(facts, check(facts))
    story = next(s for s in found if s.key == "control_in_loss")
    # Awayville dominated and lost: behind only the comeback and the last-minute winner.
    assert [s.key for s in found][:3] == ["comeback", "late_winner", "control_in_loss"]
    assert story.team_id == AWAY.id
    assert "34" in story.sentence and "14" in story.sentence and "Hometown's end" in story.sentence
    assert [label for label, _ in story.numbers] == [
        "Shots on goal",
        "Minutes with the pressure",
        "Share of the game in each end",
    ]
    assert story.tip == storylines.TIPS["control"]
    assert "shot_edge" not in [s.key for s in found]  # the shot count is not said twice
    assert "possession" not in story.sentence.lower()


def test_two_of_three_is_the_smaller_line_and_a_split_verdict_is_no_line_at_all():
    # Territory even: shots and pressure still say Awayville had more of the play.
    facts = play(game(), away_end=60, home_end=40)
    found = {s.key: s for s in storylines.detect(facts, check(facts))}
    assert "control_in_loss" not in found
    edge = found["play_edge_in_loss"]
    assert edge.sentence.startswith("Awayville had more of the play in a loss: they outshot")
    assert len(edge.numbers) == 2
    # Territory clearly the other way: the measures disagree, so we say nothing.
    facts = play(game(), away_end=140, home_end=0)
    assert not set(storylines.CONTROL_KEYS) & set(keys(facts))
    # Without play-by-play there is nothing to measure.
    assert not set(storylines.CONTROL_KEYS) & set(keys(game()))


def test_three_goals_in_one_period_is_a_storyline():
    facts = game()
    goals = [
        goal(1, 100, AWAY, 11, "Ava Away", 1, 0),
        goal(1, 400, AWAY, 12, "Bea Away", 2, 0),
        goal(2, 300, HOME, 21, "Hana Home", 2, 1),
        goal(2, 900, HOME, 21, "Hana Home", 2, 2),
        goal(2, 1150, HOME, 22, "Ida Home", 2, 3, game_winner=True),
    ]
    facts = replace(facts, summary=replace(facts.summary, goals=goals))
    story = next(s for s in storylines.detect(facts, check(facts)) if s.key == "big_period")
    assert story.team_id == HOME.id
    assert story.sentence in (
        "Hometown scored 3 times in the 2nd period.",
        "The 2nd period belonged to Hometown: all 3 of their goals came in it.",
    )
    assert "big_period" not in keys(game())  # two in a period is an ordinary night
