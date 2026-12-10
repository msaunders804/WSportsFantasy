# LOVB data check (Dec 10, 2026)

**Verdict: the match data is easy to read, but LOVB's terms do not allow reading it automatically. No LOVB results reader is to be built without written permission from LOVB.**

Checked with 19 requests to lovb.com, at least 2 s apart, generic User-Agent. Samples were kept outside the repo and are not committed.

## What the terms say

Terms and Conditions, effective August 1, 2022 (`/legal/terms-and-conditions`):

- The licence "does not include any right to ... (d) use any data mining, robots or similar data gathering or extraction methods; (e) download (other than page caching) any portion of the Services or Site Content, except as expressly permitted by us".
- Prohibited: "Use any robot, spider, site search/retrieval application, crawler, scraper, script, browser extension, offline reader or similar data mining, gathering or extraction tools or methods, whether automated, programmed or manual, not authorized by us".
- Marks: "You must not use such marks without the prior written permission of LOVB." That covers team logos.

`robots.txt` only disallows `/admin/*` and `/next/*`, so nothing is technically blocked. The terms are what matter.

## What is allowed, as far as we can tell

- **The calendar feed**: `GET /api/schedule/calendar.ics?season=2027` (no login, 111 events). It is the site's own "subscribe to calendar" feature, so reading it is a use the site intends. It has the schedule only: game id (`UID:game-157@lovb.com`), start and end in UTC, "Host vs Guest" team names, venue. No scores. Using it to show a schedule on Undertow is our reading of the terms, not LOVB's; it is Megan's call.
- **Facts typed in by a person.** Scores are facts; entering a final score by hand is not automated collection.
- **Asking.** The terms name info@lovb.com. Written permission is the clean route to results and box scores.

## If permission is given: how the data is laid out

- Next.js App Router. No `__NEXT_DATA__`; data is in `self.__next_f.push([1,"..."])` chunks. Join the decoded strings, split into `id:payload` rows, find rows by content (`"gameSlug"`, `"initialSnapshot"`, `"standings"`); row ids change per build.
- Stats come from VolleyStation (`volley_station_match_id`) through LOVB's own store.
- Seasons are named by end year: 2025, 2026, 2027. `/2027/schedule` → `/schedule/2026-27`. Past seasons work at `/2026/schedule`.
- **Ids.** Game: numeric string (`"157"`); key on this, slugs changed format between seasons. Team: numeric id plus slug. Player: numeric athlete id plus slug.
- **Schedule item**: `id, host{name,slug}, guest{name,slug}, startDate` (UTC ISO), `start_ms, game_status, week_number, tag, venue{name,city}, stats[]`. `stats[0]` when played: `won_set_host, won_set_guest, set1_host … set5_guest, golden_set_host, golden_set_guest`; unplayed sets are the string `"$undefined"`. `game_status` stayed `"scheduled"` on finished 2026 games: treat non-empty `stats` as final.
- **Match page** (`initialSnapshot`): `score{host,guest}, sets[{label,host,guest}], ended, boxScore{mainMatch[],goldenSet[]}, teamComparison[]`.
- **Player line keys**: `sets_played, points, attack_kills, attack_e, attack_att, attack_effic, reception_att, reception_error, reception_in_sys_percentage, serving_ace, serving_e, block_blks, defense_digs, setting_assist` and more.
- **Team totals keys**: `points, errors, side_out_percentage, kills, kills_percentage, attack_efficiency, blocks, digs, good_pass, aces, assists`.
- **Live**: `GET /api/live/game/{id}` (404 "No live snapshot" for a finished game).
- **Point by point**: a VolleyStation iframe, behind Cloudflare. Not available.

## Teams, 2026-27

East: Atlanta, Madison, Miami, Minnesota, Nebraska. West: Austin, Houston, Los Angeles (Orbit), Salt Lake, San Francisco (Signal). 22 matches each, 110 in all, Dec 16 to Apr 11.

## Standings rule (as LOVB states it)

Ranked by match win percentage within each conference. Two teams tied: head-to-head matches, then head-to-head set ratio, then head-to-head point ratio, then season set ratio, then season point ratio. Three or more: the same measures among the tied teams, dropping to the two-team steps once one separates.
