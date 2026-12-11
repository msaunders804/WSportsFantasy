# Major League Volleyball (MLV): data check

Checked 2026-12-11. **No reader is built.** This records what is known so one can be written
quickly once Megan decides (permission from the league, or reading at her own risk as with LOVB).

## The league

- Site: `mlvb.com` (`provolleyball.com` redirects there). 12 teams in two conferences.
- 2027 season: January 7 to April 24, 156 matches.
- The site's own ids: season `102`, schedule `107` (both titled "2027").

## Rules

- `robots.txt` allows everything.
- The site runs on WMT's platform, and WMT's terms (`https://wmt.digital/terms`) prohibit "any
  data mining, robots or similar data gathering or extraction methods designed to scrape",
  "applications that interact with our Site without our prior written consent", use beyond
  "personal, noncommercial use", and logos "without our prior written permission".

## Where the data is

The site is an Inertia (Vue) app. Pages arrive without matches in them; the browser then asks a
JSON feed on the same host. Paths named in the site's script (none of them requested by us):

- `/api/schedules/`, `/api/schedule-events/`, `/api/schedule-events/{id}`
- `/api/standings/`, `/api/teams`, `/api/rosters/{id}/player-rosters`, `/api/players/`
- Box scores come from VolleyStation: `/api/volley-station/match-stats-sheet`,
  `/api/volley-station/team-stats`, `/api/volley-station/player-stats`

Not yet known: the parameters each path takes, what a finished match looks like (set scores),
and whether last season is served. As of this check the 2027 schedule page showed no matches.

## What was fetched

Four pages (schedule, home, one team schedule, standings) and the site's script, all on
2026-12-10 and 11, identified as Undertow. The JSON feed itself has not been read.

## When a reader is written

Follow the LOVB pattern: one module `ingest/mlv.py`, stored through `ingest/league_store.py`,
spec in `leagues/mlv.py` with `menu="Volleyball"`, recorded fixtures, no logos, a light
schedule (daily schedule read, results after matches).
