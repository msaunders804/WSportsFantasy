"""Every threshold, weight and priority the game review uses, in one place.

Tune these here, not in the detectors. Priorities decide which storylines lead a page: higher
shows first. Revisit after about 30 games, once it is clear how often each detector fires.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ReviewConfig:
    # Goalie steal: the winning goalie's save percentage, while her team was outshot by this many.
    steal_min_save_pct: float = 0.940
    steal_min_shot_gap: int = 8
    # A strong night in goal that is not a steal or a shutout.
    goalie_min_save_pct: float = 0.930
    goalie_min_shots: int = 20
    # Comeback (winner) and "built a lead" (the other side of the same game).
    comeback_min_deficit: int = 2
    # Late heroics: the go-ahead goal came this close to the end of the third period.
    late_goal_seconds: int = 120
    # Multi-point nights.
    hat_trick_goals: int = 3
    big_night_points: int = 3
    two_goal_goals: int = 2
    two_point_points: int = 2
    # Shot edge: outshooting the opponent by at least this many shots on goal.
    shot_edge_min_gap: int = 8
    # Special teams: this many more power-play goals than the opponent.
    pp_goal_gap: int = 2
    # A perfect penalty kill needs at least this many kills to be worth a line.
    perfect_kill_min: int = 2
    # "Biggest crowd of the season so far" needs this many finished games to mean anything.
    big_crowd_min_games: int = 4
    # A debut's priority grows with what she did: per goal (up to 3), per assist (up to 2),
    # and for scoring the game-winner. One goal is 58, two goals with the winner is 68.
    debut_goal_bonus: int = 8
    debut_assist_bonus: int = 3
    debut_winner_bonus: int = 2
    # How many storylines lead the page, and how many more are listed below them.
    top_storylines: int = 3
    more_storylines: int = 4

    # Validation.
    shot_tolerance: int = 1  # play-by-play shots vs box score, per team
    shot_map_max_wrong_side: float = 0.10  # share of shots plotted in the shooter's own half
    shot_map_min_located: float = 0.95  # share of shots that have coordinates
    # Territory: fewer located events than this (or no faceoffs and hits at all) and it is not
    # shown; a period needs its own minimum to be named in the takeaway.
    territory_min_events: int = 80
    territory_min_period_events: int = 25
    territory_even_gap: int = 4  # percentage points; closer than this is "evenly split"
    territory_period_gap: int = 15  # a period tilted at least this much gets a sentence

    # Skater standouts: a simple, explainable game score.
    standout_weights: dict[str, float] = field(
        default_factory=lambda: {
            "goals": 3.0,
            "assists": 2.0,
            "shots": 0.5,
            "blocks": 0.5,
            "hits": 0.25,
        }
    )
    standouts_per_team: int = 3

    priorities: dict[str, int] = field(
        default_factory=lambda: {
            "league_record": 96,
            "franchise_first": 92,
            "goalie_steal": 90,
            "comeback": 88,
            "overtime_winner": 86,
            "shutout": 85,
            "late_winner": 84,
            "hat_trick": 82,
            "shootout_win": 80,
            "third_period_winner": 63,
            "debut": 50,  # plus the debut bonuses below
            "league_record_tied": 72,
            "big_night": 70,
            "shot_edge_in_loss": 66,
            "special_teams": 64,
            "two_goals": 62,
            "goalie_night": 60,
            "goalie_debut": 58,
            "built_lead": 55,
            "first_goal": 50,
            "shot_edge": 45,
            "perfect_kill": 42,
            "two_points": 40,
            "big_crowd": 35,
            "first_game": 30,
            "team_leader": 10,
        }
    )


CONFIG = ReviewConfig()
