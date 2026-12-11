# Household: today across every profile you look after (design)

Status: design for 0.4.0, 2026-12-11. **This feature takes no schema step** (its one stored choice is a per-account setting, which needs none).

## 1. Intent and why

**Who it is for.** A caregiver whose account looks after several profiles: a parent with two children, an adult
child with a parent's profile as editor and their own as owner, a partner given view access. Sanguity was built for
this ("One account can look after several profiles (a parent and a child), and a profile can be shared with several
accounts (a caregiver)", README "Sharing and taking it with you").

**The problem today.** Everything is one profile at a time. To answer "what does everyone need today?" the caregiver
opens the profile menu, switches, reads the Overview's "Today's medication doses" and "What's up next", switches
again, and so on:

- The Overview's today panel is built in the browser from one profile's whole records: `ovToday()` and
  `ovUpcoming()` (www/js/overview.js:90, :109) read `DATA.upcoming`, `MEDS` and `DOSES`; the dose list is
  `todayDoses()` (www/js/medlog.js:318), which works out each scheduled dose from that profile's schedule lines.
- The profile list the shell switches between is `/api/me`'s `profiles` (server/main.py:1064 `_profiles_for`, :1089),
  each with the caller's `role`. Switching loads the next profile's whole records (`records.page`,
  server/records.py:1155), and the server keeps assembled records for only `CACHED_PROFILES = 4` profiles
  (server/records.py:1045).
- Doses due trigger at most a notification per profile ("Sanguity: a dose is due for Ben", server/notify.py:61),
  which says nothing about what; the person still has to open each profile.

So a family of three or four means three or four full page loads, every morning, to see a few lines.

## 2. Goals, non-goals, anti-goals

**Goals**
- One screen listing, for every profile the signed-in account can see: today's scheduled medication doses (and
  whether each is logged), the next appointments, follow-ups whose date is today, passed or within the next 14 days
  and not done, and one line each for "what's new" and "needs a look" counts (the sibling features).
- Each profile's section respects that account's role on it: owners and editors log a dose or tick a follow-up done
  right there; viewers see the same lines, read-only, and are told why.
- Fast: one request, no full record load per profile.
- Opening any line goes to that profile's own page for it (the dose on Medications → Today, the appointment's drawer,
  the follow-up's drawer), with the profile switched.
- Accessible (WCAG AA): a heading per profile, lists as lists, every control labelled with the profile's name.

**Non-goals**
- No new kind of record, schedule or reminder. Household reads what each profile already holds.
- Not a combined timeline, chart or lab view across people.
- No cross-profile notifications digest (each profile's dose notifications stay as they are).
- No household "group" object, no household admin, no sharing change. Who appears is exactly the account's
  memberships.

**Anti-goals (failure even if it works)**
- Showing anything of a profile the account can no longer see, even for a moment (a cached digest served after the
  membership ended).
- Letting a viewer change anything from Household that they couldn't change on the profile itself.
- Wording a dose as something that "should" be taken, or a follow-up as "overdue" (README: the medication log "never
  says a dose should be taken"; followups.py: "date passed", never "overdue").
- Household becoming the way one profile's details leak to another profile's people: it is per account, never shown
  through a share link, a calendar feed, a notification or an export.
- A slow page: if Household takes longer than switching profiles, it has failed its purpose.

## 3. How it works today

| What | Where |
|---|---|
| Profiles and role per account | server/main.py:1064 `_profiles_for` (id, name, role, members, demo, empty); `/api/me` :1079 |
| Role check | server/main.py:517 `role_of`, :522 `need` (404 for a profile not shared, 403 for a role too low; `access.denied` audited) |
| Today's doses, page side | www/js/medlog.js:318 `todayDoses` (schedule lines, logged doses, `zToday`, `mrStarted`; offline read-only) |
| Today's doses, server side | server/med_log.py:200 `scheduled(lines, day, stop, gaps, start)`; :231 `match(sched, doses)` (used for counts) |
| Schedule lines | server/med_reminders.py:198 `listing`; :223 `begins`, :249 `ends` |
| Logged doses | server/med_log.py:124 `listing`; route `POST /api/profiles/{pid}/medications/doses` (editor) server/routes_meds.py:159 |
| Next appointments | server/calendar.py:337 `appointments(db, pid, today, zone)` (the records' `upcoming`, imported or typed in) |
| Follow-ups | server/followups.py:125 `listing`; routes server/routes_followups.py:46-70 (editor to change) |
| Records cache | server/records.py:1042-1096 (`CACHED_PROFILES = 4`, keyed by `records_rev` and `created`) |
| "Viewed" log | server/main.py:1730, :1751 `activity.once(db, s, pid, "view", ip)`; server/activity.py:164 |
| Shell | www/js/nav.js (profile menu, Switch profile :238-300), www/js/groups.js `SG_PAGES` |

The medication `stop`/`start`/`gaps` that `scheduled()` needs come from `medications.history` over the assembled
records, which is why the page reads the whole records today.

## 4. Approaches considered

**A. The page loads every profile's records and reuses `todayDoses()`.** No server work; exact agreement with the
Overview. But it is N full record loads (ten years of records each), thrashes the 4-profile cache, and puts every
profile's whole records in one tab's memory. Fails "fast" for exactly the families it is for.

**B. One server route that returns a small digest per profile (recommended).** `GET /api/household` reads, for each
membership, the schedule lines, today's logged doses, the medications' start/stop/gaps, the upcoming appointments and
the follow-ups, and returns only today's lines. The medications' dates come from a small per-profile digest cache
keyed like the records cache, so no profile is assembled more than once per change of its records. The page draws
it with the same row components as Today. Risk: two implementations of "today's doses" (page and server). Mitigated
by `med_log.scheduled`/`match` already being the server's rule for counts, and by a browser_check part that compares
the two on the demo profile.

**C. A "household" pseudo-profile in the records page.** Reuses the Overview layout, but every tab, the period bar,
Add and the drawer assume one profile; it would need special cases everywhere. Rejected.

Recommended: **B**.

## 5. The design

### Data

No table and no schema step. One per-account setting in the settings registry (server/settings.py), plain JSON (no
health information: profile ids only):

- `household.left` (user setting): profile ids the person left off Household, default `[]`; the demo profile
  (`demo.profile_id`) counts as left off unless the person adds it. Stale ids (a profile no longer theirs) are
  ignored when read and dropped when the setting is next saved.
- `household.start` (user setting, boolean, default false): open Household instead of the last profile after
  sign-in, for accounts that see two or more profiles.

Both are "the person themself" settings, shown on Settings → You → Display (and on the Household page's own
"Choose profiles" dialog, which writes the same setting).

### Server

New module `server/household.py` and route file `server/routes_household.py`.

`GET /api/household` (any signed-in account; `Depends(user)`; must-change-password and second-factor gates as for
`/api/me`):

```
{"day": "2026-12-11", "zone": "America/New_York",
 "profiles": [
   {"id", "name", "role", "demo",
    "doses": [{"med": key, "name", "at": "08:00", "amount", "unit", "logged": {"id", "status", "t"} | null}],
    "asneeded": [{"med", "name"}],            // lines As needed: listed once, "log when taken"
    "doses_more": 0,                           // beyond MOST_DOSES (20) for one profile: "and 3 more on Medications"
    "appointments": [{"t", "title", "where", "who", "source"}],   // the next 3, from today on
    "followups": [{"id", "text", "due", "about": {"title"}?, "passed": bool}],   // not done; due <= today+14, or passed
    "news": {"imports": n, "results_flagged": n} | null,          // What's new (sibling spec), counts only
    "look": n | null}],                                            // Needs a look count; null for viewers
 "left": [{"id", "name"}]}                     // profiles left off, to add back
```

Rules (household.py):
- Profiles: `_profiles_for(db, uid)` order (by name, demo last), less `household.left`. Membership is read in the
  same request, never cached; the digest cache below is keyed by profile and filled only after `role_of` says the
  caller has a role.
- Day and zone: the caller's own (`dates.timeZone` user setting, server/settings.py:947; else the server's), as the page's `zToday()`. Each
  schedule line's times are its own wall-clock times (med_reminders: "Times are wall-clock times in the line's own
  zone") and are listed as written, as Today lists them.
- Doses: `med_log.scheduled(lines, day, stop, gaps, start)` per medication, then `med_log.match(sched, doses)` with
  that day's logged doses (and the evening before's that were logged for today, #1581, as medlog.js does). A
  medication not started (`mrStarted`'s rule, #1359) gives none. Paused lines give none (already in `scheduled`).
- Medication start, stop and gaps: from `medications.history` over the records, cached per profile in a small
  in-memory digest `{(records_rev, created): {med_key: {name, start, stop, gaps}}}`, unbounded by profile count
  (a few hundred bytes each), dropped with the records cache's invalidation (records.py:1198).
- Appointments: `calendar.appointments(db, pid, today, zone)[:3]`.
- Follow-ups: `followups.listing`, not done, with a due date on or before today + 14 days ("passed" when before
  today). Undated ones are not shown (they are on the profile's Overview).
- `news` and `look`: the sibling features' count functions (`whats_new.count`, `look.count`); `look` only for
  owners and editors, as Waiting for you is (server/routes_jobs.py:51 `need(..., "editor")`).
- Activity: `activity.once(db, s, pid, "view", ip, key="household")` for each profile returned, so the profile's
  owners see "viewed (Household)" in its activity like any opening of the records (one per session per profile).
- Cost bound: at most `HOUSEHOLD_MOST = 30` profiles per response (a person with more sees "and N more: choose which
  to show"); each profile's part is built in a try block, so one profile whose records can't be read (a key error)
  shows "Couldn't be read just now" rather than failing the page.

No new write route. The page logs a dose with `POST /api/profiles/{pid}/medications/doses` (editor) and ticks a
follow-up done with `PUT /api/profiles/{pid}/followups/{fid}` (editor), exactly as the profile's pages do; their
role checks, activity entries and CSRF guard apply unchanged.

`PUT /api/settings/me/household.left` and `household.start`: the existing per-user settings route, nothing new.

### Pages

New page `www/household.html` with the shared shell (nav.js, the sidebar/rail/phone bar), drawn by
`www/js/household.js`, reusing `lab-ledger`-style `.ov-row` rows, the dose row and log sheet from medlog.js
(factored into a function that takes a profile id and its role instead of reading `MEDS`/`DOSES` globals) and the
drawer for an appointment.

Where it is reached (designer's call):
- The profile menu, first item, "Household" (icon `users`), only when the account sees two or more profiles.
- On a phone, the same entry at the top of the profile sheet.
- With `household.start` on, sign-in and the app's root (`index.html` with no profile chosen) open Household.
- The palette (www/js/palette.js) finds it by "household family everyone today".

What a person sees (text sketch, wide screen):

```
Household                                               Thursday, December 11
Today for everyone you look after.                      [Choose profiles…]

── Ben (you're an owner) ─────────────────────────────── [Open Ben's profile]
  Today's medication doses
   08:00  Methotrexate 2.5 mg · 1 tablet        ✓ Taken 08:12      [Change]
   20:00  Folic acid · 1 tablet                 Not logged         [Log…]
   As needed: Ondansetron                                          [Log…]
  Next appointments
   Mon, Dec 15 · 9:30 AM  Oncology follow-up · Maple Grove Clinic
  Follow-ups you noted
   Repeat bloodwork · date passed Dec 8                            [Mark done]
  New since you last looked: 1 import, 2 results flagged against their report's range  → What's new
  Waiting for you: 3                                                                   → Sources

── Mum (you can view) ───────────────────────────────── [Open Mum's profile]
  Today's medication doses
   09:00  Levothyroxine · 1 tablet              Not logged
   (You can view Mum's profile only, so doses are logged by its owners and editors.)
  Next appointments
   None in the records.
  ...
```

- Each profile is a `<section>` with an `<h2>` naming it and the role in words; the sections are in the profile
  menu's order.
- Phone: one column, each profile collapsible (open by default for the first three), the doses first.
- Empty states: a profile with nothing today says "Nothing scheduled today, no appointments ahead and no follow-ups
  with a date"; an account with one profile visiting `household.html` sees that profile's part and "Household lists
  every profile you look after; you have one."
- Offline (offline.js `OFFLINE.on`): the page says "Household needs the server" and lists the profiles with links;
  it does not show a stale cross-profile copy (designer's call: offline copies are per profile and opt-in per
  device; aggregating them here would widen what a lost phone shows).
- The About words under the title (`aboutWords`, as elsewhere): "Household shows, for each profile you can see,
  what its records and schedules say for today. It records what you log, and never says a dose should be taken.
  This isn't medical advice."

### Notifications and activity

No new notification. The activity log gains the `view` entry's `item` "household" (server/activity.py's list says
so). No other entry: reading Household is a view, and a dose logged from it is the existing `dose` entry.

### Export, backup, share links, demo, key rotation, deletion

- Export everything: nothing new (the two settings are the account's, not a profile's; account settings aren't in a
  profile export today).
- Backups and restore: the settings rows are in the database as every user setting is; ACCESS_TABLES unchanged.
- Share links and calendar feeds: never include Household; no route reachable without a session.
- Sharing-only port (#1339): `/api/household` and `household.html` are on the main listener only: the sharing listener
  is deny-by-default, so nothing is added for them (reviewer).
- Demo mode (#1176): `household.html` is in `route_policy.pages("demo")` and `GET /api/household` is ALLOW. Household works read-only, as each profile does there (its write calls are the existing
  routes, which demo mode refuses).
- Key rotation: nothing new encrypted.
- Deletion: a deleted profile or an ended membership simply stops appearing (membership is read per request). The
  digest cache entry of a deleted profile is dropped with the records cache's (keyed by `created`, so an id given
  again can't hit it).

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A profile shown after access ended (stale cache) | Memberships read in the same request; the digest cache is keyed by profile and records revision, never by user, and only read after `role_of` returns a role |
| Viewer acting through Household | No new write route; writes use the existing editor-checked routes; the page hides controls for viewers and the server refuses anyway (tests prove the 403) |
| Enumerating profile ids | The route takes no profile id; `household.left` ids not the caller's are ignored |
| Disclosure on a shared screen | Same exposure as the Overview; nothing more than the profiles' own Today panels. Medication names show to anyone who can already see the profile |
| Owners not knowing a caregiver looked | Each profile shown is logged as a `view` (item "household") once per session |
| Heavy request as DoS | Bounded to 30 profiles, cached digests, one request; per-session rate is the app's usual |
| Demo profile mixed with real ones | Demo left off by default; labelled "(fictional)" when added back |

## 7. Testing

Unit (tests/test_household.py):
- Profiles: owner/editor/viewer memberships all listed with the right role; a profile with no membership never
  appears; one left off is listed under `left`; a stale id in `household.left` is ignored.
- Access ends between two requests: the second response omits the profile even though its digest is cached.
- Doses: a line every day at 08:00 and 20:00 gives two; a paused line none; a medication stopped yesterday none; one
  starting tomorrow none; a dose logged at 08:12 is matched to 08:00 (`match`); a dose logged the evening before for
  today (#1581) is matched; time zones: a line set in another zone is listed by its own wall-clock time.
- The day is the caller's zone: at 23:30 in New York and 04:30 UTC the day is still the 11th.
- Appointments: only from today on, at most three, sorted.
- Follow-ups: done ones left out; undated left out; date passed marked `passed`; 15 days ahead left out.
- `look` is null for a viewer, a number for an editor.
- A profile whose records can't be read gives its error part and the others still come.
- Activity: one `view` per profile per session with item "household"; a second GET adds none.
- Demo profile left off by default; listed after it's added back.

browser_check parts (tests/browser_check.py, "household"):
- Two profiles (owner and viewer): the profile menu offers Household; the page shows both sections with headings;
  the viewer's section has no Log buttons and says why.
- Log a dose from Household: it shows Taken; the profile's Medications → Today shows the same dose logged.
- **Agreement:** on the demo profile, the doses Household lists for today equal those `todayDoses()` draws on the
  Overview (times, names, amounts, logged state).
- Mark a follow-up done; it leaves Household and is done on the profile's Overview.
- Failure cases: the server refusing a dose log (forced 403) says so in the row's status line; offline shows the
  "needs the server" state; keyboard: every control reachable, focus stays on the row after logging; axe-core run
  clean on the page in light and dark.
- Phone width (390 px): no horizontal scroll; sections collapse and expand with the keyboard.

## 8. Slices (one PR each, in order)

1. **Server digest and route.** household.py, routes_household.py, the two user settings, activity item, tests.
   Done when `GET /api/household` returns the shape above for owner/editor/viewer fixtures and every unit test above
   passes.
2. **Dose row factored out.** medlog.js's row and log sheet take a profile id and role instead of globals; the
   Overview and Medications → Today unchanged (browser_check's existing Today parts pass).
   Done when no visible change and the existing parts pass.
3. **The page.** household.html, household.js, profile-menu entry (two or more profiles), palette words, phone
   layout, About words, offline state. Done when the browser_check "household" parts pass, including agreement and
   axe.
4. **Choose profiles and start on Household.** The dialog, Settings → You → Display, the sign-in redirect for
   `household.start`. Done when leaving a profile off removes it after reload and the start setting opens Household
   after sign-in in browser_check.
5. **Counts from the siblings.** Wire `news` and `look` once What's new slice 1 and Needs a look slice 1 have
   landed. Done when both lines show and link to the right pages.
6. **Docs.** README "What you get" and "Sharing and taking it with you" lines, docs/database.md (the two settings),
   CHANGELOG. Done when the docs check passes.

## 9. Owner decisions

1. **Should Household be where multi-profile accounts start?**
   - (a) Never automatic; a menu entry only. Least surprise; caregivers must find it.
   - (b) A per-account setting, off by default (designed above). Caregivers opt in once.
   - (c) On by default for accounts with two or more profiles. Most useful for families, but changes every
     existing multi-profile account's first screen after the update.
   **Recommended: (b).**

2. **Can doses be logged from Household, or is it read-only with links?**
   - (a) Log and mark done there (designed above): the point of a morning check; uses the existing checked routes.
   - (b) Read-only, each line a link to the profile's Today. Simpler; one more tap per dose.
   **Recommended: (a).**

Everything else above is marked or taken as the designer's call.
