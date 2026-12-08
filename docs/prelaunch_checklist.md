# Pre-launch checklist

Written Nov 17, 2026. Key dates: leagues assigned from **Nov 20**, sign-ups close **Dec 1**, drafts **Nov 30 to Dec 4**, season opens **Dec 5**. Items marked **(you)** need you in Railway, DNS or email; the rest I can do. Older one-time setup steps live in [TODO_MANUAL.md](../TODO_MANUAL.md).

## 1. Deploy and data (before Nov 20)
- [ ] Merge PR #32 (matchup tab, standings, new dates). Confirm the deploy ran `alembic upgrade head` (migrations 0012 to 0014).
- [ ] **(you)** Worker log shows all jobs: `heartbeat`, `draft_clock`, `lineup_lock`, `calendar_sync`, `matchup_status`. A missing one means the worker is on old code.
- [ ] Worker log shows `calendar: season N has 18 fantasy weeks` for the 2026-27 season. If not, the schedule is not in production yet.
- [ ] Production has the 2026-27 regular-season schedule (games with dates). Without it there are no weeks, locks or scores.
- [ ] Production has 2025-26 box scores loaded (history backfill). Without them `/stats` is empty and the draft room warns "no history" and ranks nothing.
- [ ] Draft ratings sanity check: open a league's draft room and confirm the best available players are familiar names.
- [ ] Rosters: the daily roster sync has run since training camp cuts, so each player's current team is right (locks use it).

## 2. Accounts and email (before Nov 20)
- [ ] **(you)** `ACCOUNTS_ENABLED=true` on `web`; `BASE_URL`, `EMAIL_FROM`, `EMAIL_API_KEY`, `SECRET_KEY` set (see TODO_MANUAL "Turn on email and accounts").
- [ ] End-to-end test with your own email: sign up, welcome email arrives, set password, log in and out, forgot password.
- [ ] Make yourself staff: `python -m undertow.fantasy.staff` (see TODO_MANUAL step 7). Open `/admin` and confirm it loads.
- [ ] Register a throwaway private league, invite a second email, join it, and delete or ignore it afterward.
- [ ] Welcome email and landing page show the new dates (from Nov 20, sign-ups close Dec 1).
- [ ] **(you)** Existing waitlist: `railway run python -m undertow.fantasy.onboarding` to preview, then `--send`. Decide on consent wording first (TODO_MANUAL item 8).
- [ ] **(you)** Custom domain with TLS, `BASE_URL` points to it, `PREVIEW_ENABLED` unset, `CONTACT_EMAIL` set.

## 3. League assignment (Nov 20 to Dec 1)
- [ ] Decide house-league sizes and how waitlist people are placed (rolling, as they sign up).
- [ ] Create house leagues in `/leagues/new` (staff option). Set a draft time on each.
- [ ] Check `/admin` daily: flags show "No draft time set", "Draft time has passed" and "Full, draft not started".
- [ ] **Decide:** the page says drafts run Nov 30 to Dec 4 but sign-ups run to Dec 1. Either keep it (late sign-ups draft at the end) or change the wording.
- [ ] **Decide:** hard sign-up cutoff. Today Dec 1 is only text; the form stays open until you remove it.

## 4. Mock draft (Nov 28 to 29)
- [ ] Create a mock league with 6 to 12 real people. Run the full draft with the default 90 s clock.
- [ ] Test on phones as well as laptops: picking, queue, autopick when someone leaves, pause/resume, undo (commissioner).
- [ ] Watch for: clock drift, double picks, picks a roster cannot fit, slow polling at 12 teams.
- [ ] Confirm draft completion creates the schedule and every team lands in lineup slots (Team tab, Matchup tab).
- [ ] Known gap: no mock mode that resets. Use a league you can delete, or a new one each run.

## 5. Draft week (Nov 30 to Dec 4)
- [ ] Before each draft: league full, order seeded, everyone has an account (resend invites from the league page).
- [ ] Watch the worker while a draft is live: `draft_clock` must tick every second. `/admin` shows "Draft clock overdue" if it stops.
- [ ] After each draft finishes: league status is `in_season`, matchups exist (admin has no "No schedule yet" flag), every team has a full lineup.
- [ ] A league that finished a draft before the schedule code deployed: `python -m undertow.fantasy.schedule LEAGUE_ID`.
- [ ] Back up the database the night before Dec 5.

## 6. Opening night (Dec 5)
- [ ] Before puck drop: every league has Week 1 matchups; Matchup and Team tabs load for a real member.
- [ ] Worker health: `lineup_lock` running every 30 s (log or `job_run` rows), feed jobs succeeding.
- [ ] First game starts: confirm `lineup_lock` rows appear for that game's players on every team, and that benched players are frozen as benched.
- [ ] Live scores appear on the Matchup tab and move as the feed updates. Spot-check one player against the PWHL box score.
- [ ] After the first game finals: totals match a hand calculation for one skater and one goalie.
- [ ] Postponed or rescheduled game: feed has no "postponed" status, so check the schedule for games that moved and that locks released.
- [ ] Keep `/admin` open all night; keep the feed alert inbox visible.

## 7. First week of play (Dec 5 to 13)
- [ ] Daily: `job_run` failures, feed freshness, `/admin` flags, support email.
- [ ] Week 1 ends; 3 days later check that matchups finalized with stored totals and standings are no longer provisional.
- [ ] Mid-week: lineup changes by real users work and respect locks (a started player cannot be moved).
- [ ] Free agents and waivers must be live by Dec 13 (not built yet).

## 8. Operations
- [ ] **(you)** Off-site backup with one tested restore (TODO_MANUAL item 9).
- [ ] **(you)** Uptime monitor on `/healthz`.
- [ ] Feed down alert (not built); decide who gets it and whether to add a manual stat-entry fallback.
- [ ] Privacy page and "unofficial and unaffiliated" footer correct on every page.
- [ ] Support path: a contact address people can reach, and a plan for lost-password and wrong-email cases.

## Not built yet (dependencies for the dates above)
| Needed by | Item |
|---|---|
| Nov 28 | Personal auto-draft toggle, commissioner-chosen draft order, auto-start draft at league time |
| Dec 5 | Commissioner manual finalize, admin flag for stuck weeks |
| Dec 13 | Free agents and waivers |
| Before trade deadline (end of Week 11) | Trades |
| Before playoffs | Playoff seeding and bracket |
| Anytime | Notifications, profile pictures and favorite team (docs/backlog.md) |
