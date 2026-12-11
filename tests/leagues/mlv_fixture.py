"""Small replies in the shape of mlvb.com's feed, built in code.

The same field names and quirks as the real one: a team's name missing from a match row, the
visitor listed first when `venue_type` is "away", a postponed row beside its replay, an all-star
match between sides that are not clubs, and a postseason marked only by its title.
"""

SCHEDULES = [
    {"id": 74, "title": "2026", "season_id": 36},
    {"id": 107, "title": "2027", "season_id": 102},
]


def team(team_id, name, abbreviation, slug):
    return {"id": team_id, "name": name, "abbreviation": abbreviation, "slug": slug, "logo_id": 1}


TEAMS = [
    team(4, "Grand Rapids Rise", "GR", "grand-rapids-rise"),
    team(5, "Omaha Supernovas", "OMA", "omaha-supernovas"),
    team(6, "Orlando Valkyries", "ORL", "orlando-valkyries"),
    team(9, "Vegas Thrill", "Vegas Thrill", "vegas-thrill"),
    team(50, "Team Launiere", None, "team-Launiere"),
    team(51, "Team Meske", None, "team-Meske"),
    team(84, "No. 1 seed", None, "no-1-seed"),
]


def event(event_id, first, second, start, score=None, status=None, venue_type="home", title=None):
    """`first` and `second` are team ids. `score` is (first's sets, second's sets)."""
    names = {t["id"]: t["name"] for t in TEAMS}
    return {
        "id": event_id,
        "title": title or f"{names[second]} at {names[first]}",
        "start_datetime": start,
        "location": "Van Andel Arena",
        "status": status or ("completed" if score else "scheduled"),
        "game_result": "win" if score else "no_result",
        "venue_type": venue_type,
        "first_team_id": first,
        "first_team_name": None,  # the feed leaves this out for some rows
        "first_team_score": score[0] if score else None,
        "second_team_id": second,
        "second_team_name": names[second],
        "second_team_score": score[1] if score else None,
        "schedule_id": 107,
        "volley_station_match_id": None,
    }


def opening_week(first=None, second=None):
    """Three matches of 2027, a postponed one, an all-star match and a seeded placeholder."""
    return [
        event(673, 4, 6, "2027-01-08T00:00:00.000000Z", first),
        event(674, 9, 5, "2027-01-09T03:00:00.000000Z", second, venue_type="away"),
        event(675, 5, 4, "2027-01-15T01:00:00.000000Z"),
        event(676, 6, 9, "2027-01-16T00:00:00.000000Z", status="postponed"),
        event(700, 50, 51, "2027-03-27T16:00:00.000000Z", title="2027 MLV All-Star Match"),
        event(790, 84, 5, "2027-05-06T23:00:00.000000Z", title="No. 1 seed vs. No. 4 seed"),
    ]


def reply(rows, page=1, last_page=1):
    return {"data": rows, "meta": {"current_page": page, "last_page": last_page}}
