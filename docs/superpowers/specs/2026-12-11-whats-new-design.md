# What's new since the last import (design)

Status: design for 0.4.0, 2026-12-11. Takes one schema step (**NEWS** here: the next free step when it lands; `news_seen`).

## 1. Intent and why

**Who it is for.** Anyone who can see a profile (owners, editors, viewers), and especially the person who didn't do
the import: a partner who uploaded the lab portal's export, a connected source's overnight pull, a caregiver typing
in results from paper.

**The problem today.**
- After an upload the import card says what was saved, by kind ("Imported. Read as …", counts, "See them on the
  timeline": www/js/import-jobs.js:670 `showDone`), then a toast. Once the card is gone nothing says what arrived;
  the Import history lists counts per import (server/history.py `_entry`), not what's in them.
- Labs → Latest marks lab results "New" since this account last left Latest (server/latest_seen.py, #1259), but
  only lab results, only on Latest, and nothing says which of them came back flagged.
- Someone who didn't do the import isn't told it happened. The notification kind `results` exists but fires only for
  a connected source's pull (server/sync.py:1160 → server/notify.py:430 `new_results`), and its switch is shown only
  while connected sources are on (www/js/notify.js:145); connected sources are hidden for 0.3.x.

**What today's notifications send** (checked, server/notify.py:57-66, :289-305): a POST to the person's own
unguessable topic on the admin's own ntfy server, body exactly `TEXTS[kind].format(name=<profile name, at most 60
characters>)` ("Sanguity: new results for Ben", "Sanguity: a dose is due for Ben"), header `Title: Sanguity`,
`Click:` the install's public address, and the bearer token when one is set for that origin. No result, medication,
amount or time. Failures are logged as `notify.fail` without the words or topic. This design keeps that contract.

## 2. Goals, non-goals, anti-goals

**Goals**
- After any import (upload, typed in, Health Link, a connected pull, `manage import`), a summary of what arrived:
  counts by kind, the date range it covers, and the lab results that came back flagged against their own report's
  range (High/Low as the report or its range says; a "range from settings" flag labelled as such).
- "Since you last looked": an Overview card per account per profile, covering every import since the person last
  dismissed it, by anyone else.
- Optionally, a notification "new records" when someone else's import is saved, with no health details.
- The same counts for Household (sibling spec).

**Non-goals**
- No interpretation: no "abnormal", "concerning", "improved", "worse", no trend words, no comparison to the
  previous value beyond what Latest already shows (its change column, #995, stays on Latest).
- No email, no push other than the existing ntfy route.
- No re-design of the import card or the Import history; they gain a link.

**Anti-goals**
- A notification that says anything about the results (count, flag, test name) unless the person explicitly chose
  that (owner decision 1).
- A flag Sanguity made up: anything flagged that the report (or a range from settings, labelled) didn't flag.
- Telling the person who did the import what they just did, again, every time (noise).
- A second "new" marker that disagrees with Latest's in a way people notice (see 5, "Two markers").

## 3. How it works today

| What | Where |
|---|---|
| Import saved, job counts | server/jobs.py:425 `_save`; :753 `summarise`; activity `import` :536 |
| Import card's Saved | www/js/import-jobs.js:670-700 `showDone` |
| Typed-in save | server/routes_manual.py:370 (activity `import`) |
| Connected pull | server/sync.py:1160-1161 (`notify.new_results`, activity `import`) |
| Imports' rows, by whom | `imports.created_by` (typed in, #325); jobs' `confirmed_by` for uploads (server/jobs.py:587) |
| Latest's New | server/latest_seen.py (marker per account/profile, `state`, `leave`), server/routes_latest.py, www/js/latest.js |
| One rule for a flag | server/ranges.py:174 `read_flag`, :185 `judge`; page: www/js/ranges.js `FLAG_OF`; `SOURCE`/`REPORT` :54-55 |
| Notifications | server/notify.py (kinds :57, `TEXTS` :61, `message` :289, `request` :297, `new_results` :430, `wanting` :383); routes server/routes_notify.py; page www/js/notify.js:111-161 |
| Records cache | server/records.py:1045 |

## 4. Approaches considered

**A. Page-only: compute from the records the page already loaded.** Series carry `imp`; the page could list the
points of imports newer than a marker. Cheap, but Household (cross-profile) and the notification can't use it, and
the flag rule would run only in the browser.

**B. A server summary per import, computed on demand from the stored rows, plus a per-account marker (recommended).**
`whats_new.py` reads the assembled records (cached) and returns, for a set of imports, counts by kind and the flagged
lab results, using `ranges.judge` (the one rule). The page, Household and the import card all ask it. The marker is
a small table like `latest_seen`.

**C. Store a digest at save time.** Fast reads, but a digest goes stale when an import is undone, a result is linked
as the same as another (crossmatch), edited or hidden, and it would be a second encrypted copy of results. Rejected.

Recommended: **B**.

## 5. The design

### Data: step NEWS

```sql
-- version NEWS (the next free step): what's new since each account last looked at a profile's Overview (whats_new.py). Its marker: the
-- newest import it had been shown when it dismissed What's new, and when. An import is new to the account when its
-- id is greater and someone else brought it. Kept across a restore with today's access (backup.ACCESS_TABLES), and
-- gone when the account's access to the profile ends (accounts.end_lost_access).
CREATE TABLE news_seen(
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    import_id INTEGER NOT NULL,      -- no reference: an undone import's id stays the marker
    at INTEGER NOT NULL,
    PRIMARY KEY(user_id, profile_id));
CREATE INDEX news_seen_profile ON news_seen(profile_id);
-- every account with access now starts at the profile's newest import: nothing old is "new" on the day of the update
INSERT INTO news_seen(user_id, profile_id, import_id, at)
    SELECT m.user_id, m.profile_id, COALESCE((SELECT MAX(id) FROM imports i WHERE i.profile_id = m.profile_id), 0),
           strftime('%s','now') FROM memberships m;
```

No encrypted column. A membership made later starts with a row at the newest import (`whats_new.start`, called where
memberships are made: the share route server/main.py:1672 and profiles.create_profile :514), so a newly shared caregiver isn't shown ten years
as "new" (designer's call; Latest instead starts with nothing new, which agrees).

"Someone else brought it": not `imports.created_by = me` (typed in) and not a job `confirmed_by = me` (upload). A
connected pull, a `manage import`, the setup build's rebuild (only when it brought new records: its counts), and
another member's upload or typing are new.

**Two markers.** Latest's (`latest_seen`) moves when the person leaves Labs → Latest; this one moves when they
dismiss What's new. They answer different questions ("which lab results haven't I looked at on Latest" and "what
arrived since I last acknowledged it"). Designer's call: keep both, and when What's new is dismissed **with its lab
results opened** ("See on Labs → Latest", which shows the same results marked New) nothing else changes; Latest's
marker is not moved by What's new, nor the reverse. The words differ on purpose: Latest says "New", What's new says
"since you last looked at What's new".

### Server: `server/whats_new.py`, `server/routes_news.py`

- `new_imports(db, uid, pid)`: ids of active imports with id > marker, not brought by uid, with any row (events,
  series, results, documents, watch data) — an import of nothing is not news.
- `summary(db, pid, ids)`: from `records.served(db, pid)` (cached) and the imports' rows:
  ```
  {"imports": [{"id", "label", "at", "by": username | "a connected source" | "the setup build", "origin",
                "counts": {kind: n}, "range": {"from", "to"}}],
   "flagged": [{"series": name as charted, "t", "value", "unit", "flag": "H"|"L"|"A", "range": words,
                "source": "report"|"settings", "imp"}],      // at most FLAGGED_MOST = 50, newest day first
   "flagged_more": n,
   "dated_ahead": n}                                           // results dated after today (#1356), counted only
  ```
  Flagged results: each point of a series in those imports whose flag by `ranges.judge` (report's range or flag) is
  H, L or a printed abnormal flag ("A", said "flagged by the report"), plus those flagged by a range from settings,
  each with `source: "settings"` (labelled "range from settings" wherever shown, as ranges.py requires). A point
  shown once as the same result as an older import's (crossmatch "same") is not listed (it isn't new). Hidden events
  and their results (edits.hide) are not listed.
- `count(db, uid, pid)`: `{"imports": n, "results_flagged": n}` for Household and the Overview badge, computed from
  the same summary (cached per records revision and marker).
- Routes:
  - `GET /api/profiles/{pid}/news` (viewer): `{"since": {"import", "at"}, ...summary(new_imports)}`.
  - `GET /api/profiles/{pid}/news/import/{iid}` (viewer): `summary` for one import, for the import card and the
    Import history ("What it brought"). 404 for an import not of this profile.
  - `PUT /api/profiles/{pid}/news/seen` `{"import": n}` (viewer): the marker moves to n, never back, never past the
    profile's newest import (as `latest_seen.leave`). Logged? No (designer's call: Latest's marker isn't either; it
    records what one person looked at, which isn't a change to the profile).
  All check `need(db, s, pid, "viewer")`.

### Notification

Extend the existing `results` kind; no new kind (so existing opt-ins keep working):
- **When:** any import saved into a profile with new records, brought by someone other than the recipient: upload
  confirmed (jobs._save), typed in (routes_manual), Health Link (routes_shl), a connected pull (sync.py, as today),
  `manage import`. Not the setup build's rebuild (designer's call: it rebuilds on start with the same sources; a
  rebuild bringing new records is rare and admin-driven).
- **To whom:** `wanting(db, pid, "results")` less the person who brought it.
- **Words:** `TEXTS["results"]` becomes "Sanguity: new records for {name}" (an upload may bring visits or claims, not
  only results). Still made by `message()` from the kind and the profile's name only.
- **Coalescing:** key stays `results:<import id>:<user>`; additionally, if that person has an unsent `results` row for
  the same profile made in the last `RESULTS_QUIET = 10` minutes, no new one is made (an upload in three files, or a
  pull plus a typed result, is one ping).
- **The switch:** Settings → You → Notifications shows "New records" for every profile, whether or not connected
  sources are on (www/js/notify.js:145 loses its condition), described "when someone else's import or a connected
  portal brings new records".
- **Detail:** none. Owner decision 1 covers whether a person may opt in to more.

### Pages

**Overview card "What's new"** (www/js/overview.js, a new `ovNews()` placed after the headline, before Today), shown
only when `new_imports` is non-empty:

```
What's new since you last looked                                   [Done]
  2 imports since Dec 3: MyChart export (uploaded by Sam, Dec 9), Typed in (by Sam, Dec 10)
  14 lab results, 2 visits, 1 letter · records from Nov 28 to Dec 9
  Flagged by their report's range (3)
    Hemoglobin       10.9 g/dL  ▼ Low   range 12.0–15.5   Dec 9
    Platelets        455 K/µL   ▲ High  range 150–450     Dec 9
    Vitamin D, 25-OH 18 ng/mL   ▼ Low   range from settings 30–100   Dec 9
  See these on Labs → Latest · See them on the timeline
  These are the flags each report printed or its range gives. Sanguity doesn't say what they mean.
```

- Values in the person's units (units.js, the reported value kept beside a converted one, #1540), flags with ▲ ▼
  and words (never colour alone), the range said as `refWords` says it.
- **Done** moves the marker to the newest import shown (PUT news/seen) and hides the card; focus to the next card's
  heading. Viewers have Done too (the marker is theirs).
- No card for an account whose only new imports are its own.
- Phone: the same card, flagged list collapsed to the first 3 with "Show all 7".

**Import card's Saved** (www/js/import-jobs.js `showDone`): one more line from `news/import/{iid}` when it flagged
anything: "3 results came back flagged against their report's range. See them" (link to Labs → Latest filtered to
that import's day, or the Overview card). The person who imported sees this here, not later on the Overview.

**Import history** (www/js/import-history.js): each entry gets "What it brought" opening the same summary in the
drawer.

**Typed in**: the save line (www/js/import-manual.js:246-260) gets the same flagged line.

### Activity log

No new entry. The notification send/fail entries are as today (`notify.fail`, Install activity).

### Export, backup, share links, demo, key rotation, deletion

- `news_seen` joins `backup.ACCESS_TABLES` (server/backup.py:891) beside `latest_seen`: a restore keeps today's
  markers; restored imports keep their ids under them. tests/test_backups.py's table coverage check must list it.
- Export everything: not included (per account, like `latest_seen`; database.md says so).
- Deletion: cascades with the profile and the user; `accounts.end_lost_access` deletes rows whose membership ended
  (`whats_new.drop_without_access`, as latest_seen.py:43).
- Share links: never show What's new (a link shows chosen sections only).
- Demo mode (#1176): GET works; PUT news/seen is a per-visitor marker, so the read-only demo keeps it in the
  browser's storage instead (designer's call), the server refusing the PUT as it refuses every write there.
- Key rotation: nothing encrypted is added.
- Diagnostic report (#1118): may count rows of `news_seen`, never their content.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| Notification lock-screen disclosure | Words unchanged in kind: kind and profile name only, made by `message()`; a test asserts the request body for every trigger path |
| A notification to someone who lost access | Unchanged: `wanting` joins memberships and enabled accounts; queued rows dropped (notify.py `drop_without_access`) |
| Interpretation creeping in | Only flags from `ranges.judge`; fixed words; a test greps the card's strings for a deny list ("abnormal", "normal", "concerning", "improv", "worse", "good", "bad") |
| A viewer moving someone else's marker | Marker keyed by the caller's own id; no user id accepted |
| An import id from another profile | `news/import/{iid}` checks the import's profile; 404 otherwise |
| Timing/ordering leaks of other profiles | Counts and summaries per profile only after `need` |
| Coalescing hiding a later import | The card always lists every new import; only the ping is coalesced |

## 7. Testing

Unit (tests/test_whats_new.py, tests/test_notify.py additions):
- Upgrade to step NEWS: every membership gets a row at the newest import; a profile with no imports gets 0.
- New member: starts at the newest import; nothing new.
- An import by me (typed in; upload confirmed by me) is not new to me, new to my co-editor.
- A connected pull and `manage import` are new to everyone.
- Undo a new import: it leaves the summary; its id stays below the marker after Done.
- Flags: H/L from the report's flag; from the report's range without a flag (judge); "<15" against low 15 is L
  (ranges rule); a range from settings flag has `source: "settings"`; a result with no range and no flag isn't
  listed; a value with a printed "A" flag is listed as "flagged by the report".
- A result linked as the same as an older import's isn't listed; a hidden lab event's results aren't listed.
- 60 flagged: 50 listed, `flagged_more` 10.
- Marker: never moves back; never past the newest import; another profile's import id refused.
- Notification: an upload confirmed by A notifies B (opted in) and not A; typed in by A likewise; a pull notifies
  both; three imports within 10 minutes make one row for B; the POST body is exactly
  "Sanguity: new records for Ben" and carries no other header than today's.
- A viewer can GET and PUT; a non-member gets 404.

browser_check parts ("whats-new"):
- Account B sees the Overview card after A uploads the fixture lab CSV with one H and one L result; the flagged list
  shows both with ▲/▼ and words; Done hides it, reload keeps it hidden.
- A sees no card for their own upload, but the import card's Saved line names the 2 flagged results.
- Import history's "What it brought" opens the drawer with the same list.
- Range from settings: a result with no report range flagged by a settings range is labelled so.
- Units: a result shown converted keeps "(reported …)".
- Failure cases: the news GET failing hides the card (no error shown on the Overview, logged to console); PUT
  failing keeps the card and says "Couldn't save that: try again"; axe-core clean; keyboard reaches Done and links.
- Notifications page: "New records" switch present with connected sources off.

## 8. Slices (one PR each)

1. **Marker and summary on the server.** Step NEWS, whats_new.py, routes_news.py, ACCESS_TABLES, end_lost_access,
   membership start, unit tests. Done when the unit tests pass and the backup table check passes.
2. **Overview card.** ovNews, Done, units and flags as on Latest, About words, phone layout. Done when browser_check
   "whats-new" Overview parts pass with axe.
3. **Import card, typed-in line and Import history.** Done when the three entry points show the same flagged
   results as the summary for the fixture.
4. **Notification widened.** Triggers on every import path, coalescing, new words, the switch always shown, README
   Notifications paragraph. Done when the notify tests pass, including the exact-body assertion per path.
5. **Docs.** README "What you get" (Overview line), Notifications, docs/database.md (step NEWS's version), CHANGELOG.

## 9. Owner decisions

1. **May a person opt in to details in the "new records" notification?**
   - (a) Never: "Sanguity: new records for Ben" only (today's contract). Safest; lock screens and ntfy's own
     upstream relay (an iPhone reaching a self-hosted ntfy goes through ntfy.sh's poll relay) see nothing.
   - (b) A per-person, per-profile opt-in "Say how many records and how many flagged" ("Sanguity: 14 new records
     for Ben, 2 flagged"), off by default, with a warning that notifications show on lock screens. Useful, but it is
     the first health detail any notification would carry.
   - (c) As (b) but counts only, never flags.
   **Recommended: (a) for 0.4.0**; revisit with the push relay idea (#160). (reviewer: if (b) or (c), it uses the
   per-person, per-profile detail opt-in the refill design sets up, 5.6 there, as a `results_counts` opt-in row: no
   new mechanism.)

2. **Does the "results" notification's wording change to "new records"?** Existing subscribers have seen "new
   results" (connected sources only, hidden in 0.3.x, so few). (a) Change to "new records" (accurate for uploads of
   visits and claims); (b) keep "new results". **Recommended: (a).**
