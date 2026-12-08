"""What the model reads from the hockey tables: team totals and most recent starting goalies.

Reads through `undertow.data` only, never the feed. Only finished games count, and only games
whose box score is stored for both teams, so a missing box score is skipped rather than read as
"zero shots".
"""

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from undertow.predict.game_model import TeamStats

_GAME_TOTALS = text(
    """
    SELECT g.id, g.start_utc, g.home_team_id, g.away_team_id, g.home_goals, g.away_goals,
           g.result_type,
           sum(s.shots) FILTER (WHERE s.team_id = g.home_team_id) AS home_shots,
           sum(s.shots) FILTER (WHERE s.team_id = g.away_team_id) AS away_shots,
           sum(s.goals) FILTER (WHERE s.team_id = g.home_team_id) AS home_skater_goals,
           sum(s.goals) FILTER (WHERE s.team_id = g.away_team_id) AS away_skater_goals
    FROM game g JOIN skater_game_stats s ON s.game_id = g.id
    WHERE g.season_id = :season AND g.status = 'final'
    GROUP BY g.id
    HAVING sum(s.shots) FILTER (WHERE s.team_id = g.home_team_id) > 0
       AND sum(s.shots) FILTER (WHERE s.team_id = g.away_team_id) > 0
    ORDER BY g.start_utc, g.id
    """
)


def finished_games(session: Session, season_id: int) -> list[dict]:
    """One dict per finished game with a stored box score, oldest first. Goals are the skaters'
    goals, which leaves out the shootout-winner goal the final score includes."""
    return [dict(r) for r in session.execute(_GAME_TOTALS, {"season": season_id}).mappings()]


def add_game(stats: dict[int, TeamStats], game: dict) -> None:
    home = stats.setdefault(game["home_team_id"], TeamStats())
    away = stats.setdefault(game["away_team_id"], TeamStats())
    home.gp += 1
    away.gp += 1
    home.shots_for += game["home_shots"]
    home.shots_against += game["away_shots"]
    away.shots_for += game["away_shots"]
    away.shots_against += game["home_shots"]
    home.goals_for += game["home_skater_goals"]
    home.goals_against += game["away_skater_goals"]
    away.goals_for += game["away_skater_goals"]
    away.goals_against += game["home_skater_goals"]


def season_team_stats(
    session: Session, season_id: int
) -> tuple[dict[int, TeamStats], datetime | None, int]:
    """(totals by team, start time of the latest game used, number of games used)."""
    stats: dict[int, TeamStats] = {}
    games = finished_games(session, season_id)
    for game in games:
        add_game(stats, game)
    return stats, (games[-1]["start_utc"] if games else None), len(games)


def recent_starters(session: Session, season_id: int) -> dict[int, dict]:
    """Each team's starting goalie in its most recent finished game this season:
    {team id: {player_id, name, game_id}}. Teams reliably start the same goalie as their last
    game or announce a change, so this is the default assumption."""
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (s.team_id) s.team_id, s.player_id, s.game_id,
                   p.first_name || ' ' || p.last_name AS name
            FROM goalie_game_stats s
            JOIN game g ON g.id = s.game_id
            JOIN player p ON p.id = s.player_id
            WHERE g.season_id = :season AND g.status = 'final' AND s.toi_seconds > 0
            ORDER BY s.team_id, g.start_utc DESC, s.started DESC, s.toi_seconds DESC
            """
        ),
        {"season": season_id},
    ).mappings()
    return {
        r["team_id"]: {"player_id": r["player_id"], "name": r["name"], "game_id": r["game_id"]}
        for r in rows
    }
