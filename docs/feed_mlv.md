# Major League Volleyball (MLV): the feed

Checked 2026-12-11. Reader: `src/undertow/ingest/mlv.py`. Spec and jobs: `leagues/mlv.py`.

## The league

- Site: `mlvb.com` (`provolleyball.com` redirects there). 12 clubs in 2027, East and West.
- 2027 season: January 7 to April 24 (Eastern), 156 matches. Earlier seasons are titled 2024,
  2025 and 2026 (the league was the Pro Volleyball Federation until 2026).

## Rules

- `robots.txt` allows everything.
- The site runs on WMT's platform, and WMT's terms (`https://wmt.digital/terms`) prohibit "any
  data mining, robots or similar data gathering or extraction methods designed to scrape",
  "applications that interact with our Site without our prior written consent", use beyond
  "personal, noncommercial use", and logos "without our prior written permission".
- Megan emailed the league for permission on 2026-12-11 and chose to read lightly meanwhile,
  and to stop if asked. No league logos are shown.

## What we read

The site is an Inertia (Vue) app that asks a JSON feed on its own host. Every list reply is
`{"data": [...], "meta": {"last_page": n, ...}}`; `per_page=100` is honoured.

| Path | Used for | How often |
|---|---|---|
| `/api/schedules/` | a season's schedule id (titled by year: "2027" is 107) | once a day |
| `/api/teams?per_page=100` | names and slugs by team id | once a day |
| `/api/schedule-events/?filter[schedule_id]=107&per_page=100&page=n` | every match | each read, two pages |

A match row: `id`, `title`, `start_datetime` (UTC), `location` (the arena), `status`
(`scheduled`, `completed`, `postponed`), `venue_type`, `first_team_id`, `second_team_id`,
`first_team_score`, `second_team_score` (sets won), `volley_station_match_id`.

## Quirks

- **Home and away:** the first team is the host, except when `venue_type` is `away` (27 rows
  in 2025), where the first team is the visitor.
- **Names can be missing** from a match row (`first_team_name: null`); the team list has them.
- **Not clubs:** the team list also holds all-star sides and stand-ins ("No. 1 seed"). They
  have no abbreviation, which is how they are told apart; matches involving them are skipped.
- **Postseason** has no flag. Titles mark it: "No. 1 Indy Ignite vs. No. 4 Omaha Supernovas",
  "2026 MLV Championship", "Semi Finals ...", "Finals ...".
- **Postponed** matches stay as a row with status `postponed`; the replay is a new row.
- **No points per set.** Only sets won. Box scores are served from VolleyStation through
  `/api/volley-station/match-stats-sheet`, `/team-stats` and `/player-stats`, keyed by
  `volley_station_match_id`. Not read yet.
- Also present and not read: `/api/standings/`, `/api/rosters/{id}/player-rosters`,
  `/api/players/`.

## What was fetched while building this

On 2026-12-10 and 11: four pages and the site's script to find the feed, then about 16 feed
requests (schedules, teams, and the 2025, 2026 and 2027 matches), all identified as Undertow.
