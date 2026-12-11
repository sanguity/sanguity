# Refill running low: design

Status: design for 0.4.0. One schema step (SUP here: the next free step when it lands).
Related: visit prep (`2026-12-11-visit-prep-design.md`), notifications (#1130), calendar feed (#51, #162),
medication schedule (#1094, #1095), medication log (#235), own medications (#1091-#1093).

## 1. Intent and why

Someone who takes a medication every day wants to know, without counting pills, roughly when the last fill runs out,
and wants a nudge a few days before. A caregiver keeping a parent's or a child's profile wants the same for each person
they look after.

The records already hold most of what is needed:

- Pharmacy fills are `rx` events with a days' supply when the source gives one: FHIR `MedicationDispense.daysSupply`
  and `quantity` (`server/importers/fhir.py:1110-1130`), Blue Button pharmacy claims' `dayssupply` supporting info
  (`server/importers/_fhir_claims.py:294-299`, no quantity), typed fills' `supply` (`server/manual_items.py:120`,
  `:394`), and a "30-day supply" in the event's sub line (`server/medications.py:134-146`).
- `medications.history()` groups fills under each medication with `supply` (`server/medications.py:148-224`), and the
  Medications tab's Current row already says "last fill (Nov 2, 2026) for 30 days" (`www/js/medications.js:205-212`).
- The schedule says how much is taken each day (`server/med_reminders.py:1-30`: times, amounts with units, days,
  from/until, paused, As needed), and the log says what was taken (`server/med_log.py:1-25`: amount, unit, status).

Nothing puts them together. Today the person has to do the arithmetic: the last fill's day plus its days' supply,
adjusted by hand for an early refill, a dose change or a missed week.

## 2. Goals, non-goals, anti-goals

Goals
- For each current medication, a supply estimate: the day the counted supply ends ("counted to Dec 17") and about how
  many days that is from today, with the basis said in words ("from the Nov 17 fill's 30-day supply").
- Shown on the Medications tab (a Supply card beside Today, and in each Current row), on the Overview's Today's doses
  card only when one is running low, and in the medication's drawer with the working.
- An optional reminder per medication, a set number of days before the counted end: as an all-day event in the
  person's calendar feed, and as a notification through the install's own notification server, each opted into as the
  existing ones are.
- Handles: fills without a days' supply, As-needed medications, dose changes (records and schedule), early refills,
  the same fill from two sources, denied or replaced pharmacy claims, a count the person types ("I have 12 left").

Non-goals
- Ordering a refill, contacting a pharmacy, or reading refills-remaining from a prescription.
- Reading instructions text ("1 tab bid") to work out an amount: the records' words are never parsed into a dose.
- Supply for medications that are not current (stopped in the records, or hidden).
- Insurance refill-too-soon rules.

Anti-goals (failure even if it works)
- Any wording that tells the person to take, skip, change or stop a dose, or that a dose is due. It counts supply.
  "Running low" is about the count, never about the person's health. No "you should refill", no red alarm colours
  for a medical state; the low state uses the same neutral "attention" pill the app uses for a date that has passed.
- An estimate shown with more confidence than its basis: every number says what it is counted from, and when the
  basis is weak (a dose change since the fill, doses logged in another unit) the page says so.
- A count that errs late. Where the inputs disagree, the earlier end day is shown: being told a few days early is a
  nuisance; being told late is a missed medication.
- A medication's name in a notification unless that person opted in for their own (5.6), a calendar event's minimal wording, a plain database column, a log line or
  the notify_sent key.

## 3. How it works today

- `server/medications.py:134-146` `_supply()`: days' supply from `daysSupply`/`supply` (number or digit string) or the
  sub line. `history()` (`:148-170`) keeps per fill `{t, id, title, pharmacy, supply}`; it keeps no quantity, and it
  keeps denied and replaced pharmacy claims and the same fill sent by two sources as separate fills.
- `server/importers/fhir.py:1110-1130`: `MedicationDispense` gives `daysSupply` (number) and `quantity` as text
  ("60 TAB", "30 {tbl}").
- `server/importers/_fhir_claims.py:294-299`: a pharmacy claim's detail has `daysSupply` from supporting info (may be a
  string), `denied` on the header, `replacedBy` when a later claim replaces it.
- `server/med_reminders.py`: schedule lines, `listing()`, `current()`; `med_log.scheduled(lines, day, stop, gaps,
  start)` (used by `notify.due_doses`, `server/notify.py:458-492`) gives the doses a line gives on a day, already
  honouring paused lines, until, stop days and gaps.
- `server/med_log.py`: logged doses with `amount`, `unit`, `status`; the phone's doses come with watch data
  (`WATCH.med_doses`, `www/js/medlog.js:1-12`), not in the records.
- `server/notify.py:61` `KINDS = ("results", "doses")`; `notify_optins.kind` is free text (schema 54,
  `server/db.py:1331-1337`), so a new kind needs no schema step. `message()` (`:289`) is the only place words are made.
- `server/calendar.py:1-40`: the feed lists appointments, expected labs, follow-ups, records requests and medication
  reminders (`meds` on by default), minimal or full wording, UIDs as keyed hashes (`_uid`, `:439`).
- `www/js/medications.js:182-244` renders Today (medlog.js `todayDoses`), Current, Past, Over time and Schedules.
- `server/medications.py:30-40` `follow()`: what hangs on a medication's key (reminders, doses, entries, side effects)
  follows it through a rename; any new per-medication state must join it.
- `server/atrest.py:40-66` lists encrypted columns for key rotation; `server/export.py:388` `PARTS` lists the person's
  own parts in an export.

## 4. Approaches considered

A. **Days' supply only.** End day = last fill day + its days' supply, with carry-over from earlier fills. Simple and
   matches what the pharmacy assumed. Fails for fills without a days' supply (FHIR dispenses from some portals,
   typed fills), ignores dose changes after the fill, and says nothing for As-needed medications.

B. **Units only (quantity minus use).** Quantity dispensed minus the schedule's amounts and logged doses. Accurate when
   it works, but only FHIR dispenses carry a quantity, units must match the schedule's ("60 TAB" vs "tablets"), and it
   needs a schedule.

C. **Both, earlier wins, with the person's own numbers as a fallback (recommended).** Work out a days basis (A) and a
   units basis (B) wherever each is possible, show the earlier end day and name its basis, show both in the drawer.
   Where neither is possible, the person may give a usual days' supply or quantity for that medication, or type a
   count today, which the estimate then uses. Covers every case the task names, errs early, and says why.

D. (Rejected) Compute in the browser only. The calendar feed and notifications need the same number server-side; two
   implementations would drift. The server computes; the pages show its answer.

Recommended: C, computed server-side in one module.

## 5. The design

### 5.1 The count (server/supply.py, new)

`supply.estimate(db, pid, today, meds=None, phone_doses=None) -> {key: Estimate}` for each current, not-hidden
medication (latest span open, or an own medication not stopped; `med_reminders.current()` already gives "current").

Inputs per medication, by its grouping key:
- **Fills**: `history()`'s fills, extended to keep `quantity` (the detail's text) and to drop (a) a pharmacy claim
  whose detail has `denied` or `replacedBy`, (b) a fill dated after today. Then **merged across sources**: two fills
  within 3 days of each other whose days' supply agree (or one has none) and whose quantities agree (or one has none)
  are one fill, keeping the earlier day and every field either gives (designer's call: a dispense and its claim are
  usually the same day; 3 days covers claim adjudication dates). The merged fill lists its sources.
  The `history()` change (quantity kept, denied/replaced claims marked `void: true` rather than dropped, so the
  Timeline can still draw them if it wants) is its own slice; the Timeline's ticks are unchanged.
- **Schedule**: the medication's lines, through `med_log.scheduled(lines, day, stop, gaps, start)` for each day, giving
  `(time, amount, unit)`; paused lines give nothing (correct: nothing taken, supply lasts).
- **Doses logged**: typed (`med_doses`) and the phone's (the watch summary's `med_doses`, read through
  `watch_store` the way the records page gets them), status taken or late, with amount and unit.
- **The person's own numbers** (`med_supply`, 5.2): a usual days' supply, a usual quantity, counts typed on a day.

Units are compared after normalising: `tab tabs tablet tablets {tbl} tbl` -> tablet; `cap caps capsule capsules
{cap}` -> capsule; `ea each {each} unit units` -> each; `ml mL` -> ml; `puff puffs actuation {actuat}` -> puff.
Anything else compares as its lower-case text. Units match only when equal after this (no conversions: no mg to
tablets). Designer's call.

**Days basis** (when the latest fill, or the person's usual days' supply, gives days):
```
end = None
for fill in fills (oldest first, only those from the last 400 days):
    days = fill.supply or usual_days or skip
    start = max(end, fill.day) if end else fill.day      # an early refill carries over
    end = start + days
```
A carried-over balance is capped at one fill's days (designer's call: a replacement fill for a lost bottle otherwise
pushes the end weeks late; the cap errs early). Result: `{end, from_fill, days}`.
Notes added: "The dose changed on Dec 2, after this fill" when the records list a change (`m.changes`) or a schedule
line starts, ends or is changed after the fill day: the pharmacy's days were for the dose before.

**Units basis** (when the latest fill, or the person's usual quantity, or a count gives an amount in a unit the
schedule's amounts use; or for As-needed with logged doses in that unit):
```
balance, day = the latest of (the latest fill's quantity + carried balance, the latest count) and its day
for d from day to today - 1:                  # what's gone
    balance -= max(scheduled(d), logged_taken(d))
project forward from today with scheduled(d) until balance <= 0 or 400 days -> end
```
`max(scheduled, logged)` per day errs early: an extra dose logged counts, a skipped one does not add back (the person
may have taken it and not logged it). The fill day counts as a day of use. A count typed by the person resets the
balance on its day (fills after it add to it). Result: `{end, left: units left today, unit, basis}`.

**As needed** (no line with times, or every line As needed): the units basis gives "about 18 tablets left, by the
doses logged" with no end day; the days basis, if the fill gives days, gives the pharmacy's end day labelled "the
fill's 30-day supply runs to Dec 17". No projection from a rate of use (designer's call: a guess about future use).

**Which is shown**: the earlier end of the two; both in the drawer. Estimate:
```
{key, name, basis: "days" | "units" | "count" | "none",
 end: YYYY-MM-DD | null, days_left: int | null (end - today), left: number | null, unit,
 fill: {t, supply, quantity, sources}, low: bool (days_left <= lead), lead: int,
 other: the other basis's {end, ...} or null, notes: ["The dose changed on Dec 2, after this fill", ...],
 why_none: "No fill in the records" | "The fills don't give a days' supply or quantity" | null,
 remind: bool}
```
`low` when `days_left <= lead` (lead: the medication's own, else the profile setting, 5.4). An end more than 30 days
past is not "low" but "count ended": a fill elsewhere or a stop the records don't show; it leaves the cards and stays
in the drawer as "Counted to Nov 2; no fill in the records since". Designer's call.

`estimate` reads the records through `records.served` (outside a transaction) and is pure given its inputs; the
arithmetic lives in pure functions (`days_basis`, `units_basis`, `merge_fills`, `norm_unit`) for unit tests.

### 5.2 Data: step SUP

```sql
-- version SUP (the next free step): a medication's supply (refill running low; supply.py). One row per profile and medication, found by
-- the medication's grouping key inside body, as med_reminders are. body, encrypted: {med: the key, name: what it was
-- called when set, usual_days: int | null, usual_qty: {amount, unit} | null, counts: [{day, amount, unit}] (the last
-- 20), lead: int | null (days before the end to say it's low; null: the profile's setting), remind: bool (Remind me,
-- in the calendar feed and to notifications), off: bool (don't count this one)}. Who set it and when are plain.
CREATE TABLE med_supply(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_name TEXT NOT NULL,
    created INTEGER NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_name TEXT,
    changed INTEGER);
CREATE INDEX med_supply_profile ON med_supply(profile_id);
```
(As `followups`, version 56: AUTOINCREMENT alone; a restore keeps sequences past today's, `server/backup.py:1090`.)

Joins: `server/atrest.py` FIELDS `("med_supply", "id", "body")`; `medications.follow()`/`back()` move rows with the
medication's key, as reminders do, and `sync_changes` records it; `records._assemble` lists them as `"supply"`
(`[{id, med, name, usual_days, usual_qty, counts, lead, remind, off, by, at}]`) only when there are some, so the page
has the settings; `docs/database.md` gets a section and the deletion table a mention ("medication supply settings"
beside reminders and doses).

Notification kind `refills` needs no schema step (`notify_optins.kind` is text).

### 5.3 Routes and roles (server/routes_meds.py)

| Route | Role | What |
|---|---|---|
| `GET /api/profiles/{pid}/medications/supply` | viewer | `{estimates: [Estimate], today, lead}` for the person's today (`settings.local_now`) |
| `PUT /api/profiles/{pid}/medications/supply/{key}` | editor | `{usual_days, usual_qty, lead, remind, off}`; upsert the row; reply carries the records' `supply` and the new estimate |
| `POST /api/profiles/{pid}/medications/supply/{key}/counts` | editor | `{day, amount, unit}`: "I have 12 left" (day no later than today, amount 0-100000, unit from the schedule's or typed, 40 chars) |
| `DELETE /api/profiles/{pid}/medications/supply/{key}/counts/{i}` | editor | remove a count (Undo re-adds) |

`key` is the grouping key, URL-encoded, checked against the profile's medications (404 otherwise), as
`routes_meds` checks `med` today. CSRF via `main.guard` like every change. Pydantic bounds on every field
(usual_days 1-400, lead 0-60). Each change is logged in activity as `"medication"` with `{"what": "supply",
"change": "usual" | "count" | "remind" | "off"}`: never the medication, an amount or a day.

The GET is computed per request (cheap: one profile's records, a few hundred days of arithmetic per current
medication). It is not added to the cached records body because it depends on today and on watch data, which don't
bump `records_rev`.

### 5.4 Settings

A profile setting in the registry (`server/settings.py`), in a "Medications" section (new, or the existing nearest
section if one fits): `meds.refill_lead`, "Days before a supply ends to say it's running low", integer 1-60,
default 7. All settings on the page (config model); per-medication `lead` overrides it.

### 5.5 Pages

**Medications tab** (`www/js/medications.js`, new `www/js/supply.js` loaded after medlog.js):

Supply card, in the right column under Today (one column: after Today):
```
Supply                                                        (i)
Counted from fills and schedules. Not a prescription.
  Lisinopril 10 mg      about 5 days left · to Dec 16     [Running low]
                        from the Nov 16 fill's 30-day supply
  Metformin 500 mg      about 24 days left · to Jan 4
                        from 60 tablets on Nov 20, 2 a day as scheduled
  Albuterol inhaler     about 140 puffs left, by the doses logged (as needed)
  Levothyroxine         not counted: the fills don't give a days' supply   [Set a usual supply]
```
Rows sorted by end day, low ones first; "Running low" is a pill with text (never colour alone). A row's name opens the
drawer at its Supply section. A medication with `off` isn't listed; a footer "2 not counted (turned off)" links to
them. Viewers see the card without buttons. With no current medication, no card.

Current list row: the existing `r` text gains "· about 5 days left" after "last fill (...) for 30 days", from the same
estimate.

**Overview, Today's doses card** (`todayDoses`): only when one or more estimates are `low`, one line under the card's
heading: "Running low by the count: Lisinopril (about 5 days)", a link to the Medications tab's Supply card. Nothing
when none is low (designer's call: the Overview stays quiet).

**Drawer, a medication's Supply section** (meds.js `openMedication`, after Schedule):
```
Supply
  Counted to Dec 16, about 5 days from today.
  From the fill on Nov 16 (CVS, and the pharmacy claim): 30-day supply, 30 tablets.
  By the schedule (1 tablet a day) and doses logged: 6 tablets left, to Dec 20.   (the other basis)
  The dose changed on Dec 2, after this fill: the pharmacy's 30 days were for the dose before.
  [ ] Remind me 7 days before   (lead: [7] days)
  Usual supply when a fill doesn't say: [30] days  or  [  ] [tablets]
  I counted [  ] [tablets] today   [Save count]
  Don't count this medication  [ ]
  Counted from the records and what you log. It never says when to take a dose.
```
Owners/editors edit; viewers read. Every form control labelled; errors through the drawer's existing message area
(`sayIn`), announced. Undo toast for a count removed.

**Settings → You → Notifications** (`www/js/notify.js`): a third tick per profile, "Running low", beside Dose
reminders and New results, and under it "Say which medication" (off; 5.6).

**Sharing → Calendar feed**: no new control. Refill events are listed while the feed's existing "Medication reminders"
(`meds`) is on; the hint there gains "and supply running low, for medications with Remind me on under Supply".
Designer's call: a separate toggle would need a `calendar_feeds` column for little gain.

### 5.6 Reminders

**Calendar feed** (`server/calendar.py` `build`): for each medication whose supply row has `remind` and whose
estimate has an `end`, an all-day event on `end - lead` (or today if that has passed and end hasn't): minimal "Sanguity
refill" (no name); full "Supply: <name>, counted to Dec 16". UID: `_uid(secret, pid, "supply|" + key)`, so a later
fill moves the event rather than adding one. Never a dose, amount or instruction in it. Listed while the end is today
or later.

**Notifications** (`server/notify.py`): `KINDS = ("results", "doses", "refills")`; `TEXTS["refills"] =
"Sanguity: a supply is running low for {name}"` (the profile's name only). `due_refills(db, now)` beside
`due_doses`: for each profile with a `refills` opt-in, at most once an hour per profile (kept in memory with the
records' revision and the day), work out estimates for medications with `remind`; for each whose `end - lead` is
today in the profile's zone (the same `_zone` fallback as doses) and the local time is past 09:00 (designer's call: no
night pings), make `notify_sent` key `refills:<pid>:<h>:<end>:<uid>` where `h` is the first 16 hex of an HMAC of the
medication key with the calendar's UID secret: the key column is plain, so the medication's name never goes in it.
One per end day per person: a later fill makes a new end day and so at most one new notification. Dropped like doses
if not sent within a day (`REFILL_LATE = 86400`).

**Naming the medication: a per-person opt-in, off by default (reviewer).** The words above, which name no
medication, are the default for everyone. Under the Running low tick a person may tick **Say which medication** for
that profile. It is stored as one more `notify_optins` row of kind `refills_named` (the kind is free text: no schema
step; accepted only beside `refills` and removed with it; ended with the person's access as every opt-in is). Its help
says: "The medication's name then shows on your lock screen and passes through the notification server (and, for an
iPhone, ntfy's upstream relay)." With it, that person's notification says `TEXTS["refills_named"] = "Sanguity: {med}
is running low for {name}"`, `{med}` the medication's name as the page shows it, control and direction characters
removed, at most 60 characters. `message()` stays the only place words are made and takes a medication's name for
this kind only. Nobody else's notification changes; the `notify_sent` key stays name-free. The README's
Notifications paragraph says which notification can carry a medication's name, and only when its person chose it.
This is the notifications pattern for 0.4.0 (overview: notifications foundation): generic words by default, a
detail only by a per-person, per-profile opt-in.

### 5.7 Export, backup, share links, demo, key rotation, deletion

- **Export everything**: `med_supply` rows as a new part `"supply"` in `export.PARTS` and data.json, restored by
  `export.restore` (keyed by med key, matched as reminders are). Activity counts it.
- **Backup**: the table is records-side (the profile's), so it's the backup's on restore; not an ACCESS_TABLE.
  `notify_optins` with `refills` is already access-side.
- **Share links**: no supply section (non-goal; a share link shows records, this is a count of the person's own).
- **Demo** (#1176 and `server/demo.py`): `demo/generate.py` gives two current medications fills with days' supply and
  one with a quantity matching its schedule's unit, so the card shows a days basis, a units basis and one low. The
  read-only demo mode refuses the PUT/POST/DELETE routes like every other write.
- **Key rotation**: through `atrest.FIELDS`.
- **Deletion**: a profile's deletion cascades; an account's deletion leaves rows (created_by SET NULL); an import's
  undo leaves them (they belong to the profile). `docs/database.md`'s deletion table updated.
- **FHIR export** (`server/fhir_export.py`): nothing new; usual supply is a setting, not a record.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| Medication names leak through notifications or calendar clouds | Notification words come only from `message()` with the profile's name, and the medication's only for a person who ticked Say which medication for their own; minimal feed wording "Sanguity refill"; full only when the person chose full details for their own feed |
| The plain `notify_sent.key` reveals a drug | Key holds an HMAC prefix of the med key, not the key |
| A viewer changes supply settings | Writes need `editor`; tested per role |
| Wrong count harms someone (late reminder) | Errs early by construction (carry-over cap, max of scheduled and logged, earlier basis wins); the basis and caveats are shown; the page says it's a count, not advice |
| Wording strays into advice | One place for the words (`supply.words`), a test that greps every string the module and supply.js can show against a deny list ("take", "should", "must", "need to", "overdue", "missed", "refill now") |
| Huge inputs (amount 1e999, 5,000-digit supply) | `_supply`'s existing guards; pydantic bounds; projection capped at 400 days; counts list capped at 20 |
| Activity log leaks | Logs only what kind of change |
| Cross-profile reads | `need(db, s, pid, ...)` on each route; key checked against that profile's medications |
| Timing/compute DoS on GET | One profile's arithmetic, bounded days; the route is behind sign-in and the normal rate limits |

## 7. Testing

Unit (`tests/test_supply.py`, new):
- days basis: one fill; early refill carries over; carry-over capped; gap between fills restarts at the later fill;
  usual days used for a fill without supply; no fill -> `why_none`.
- units basis: quantity "60 TAB" with "tablets" schedule 2/day; mismatched units ("60 mL" vs tablets) -> no units
  basis; logged extra doses shorten; skipped doses don't lengthen; paused line; a line ending (until) then another
  starting (dose change); a count resets the balance; As needed gives `left` with no `end`.
- earlier of the two shown; notes for a records dose change after the fill and a schedule change after the fill.
- merge: dispense + claim same day merged with both sources; two fills 10 days apart kept; denied claim dropped;
  `replacedBy` claim dropped; future-dated fill ignored.
- `norm_unit` table.
- `low` at exactly `lead` days; "count ended" past 30 days; stopped and hidden medications absent.
- wording deny-list test over every string the module produces.
Routes (`tests/test_api.py` or `tests/test_medications.py`): role matrix (viewer GET ok, viewer PUT 403, editor ok,
outsider 404); bad key 404; bounds 422; activity detail has no medication.
Follow: a rename moves the supply row and undo moves it back (beside the reminders' test).
Calendar (`tests/test_calendar.py`): minimal and full wording, UID stable across a new fill, not listed with meds off.
Notify (`tests/test_notify.py`, fakentfy): one notification on the lead day after 09:00, none twice, a new end day
makes one more, key has no med name, the body names no medication without `refills_named` and names it (cleaned, cut
to 60) with it, `refills_named` refused without `refills`, dropped after a day, none without the opt-in or the access.
Export/restore round trip with `supply`; key rotation re-seals `med_supply.body`.
browser_check (in the part that already opens `#medToday`): the Supply card's rows and pill text, the Overview line
only when low, the drawer's Supply section saving a usual supply and a count as an editor, its controls absent for a
viewer, axe/AA checks on the card and drawer, keyboard reach for Remind me and Save count, 400% zoom/320 px reflow.
Failure cases: a save refused (bad number) shows the message by the field and keeps the value.

## 8. Slices (one PR each, in order)

1. **Fills as the count needs them**: `history()` keeps `quantity`, marks denied/replaced claims `void`, the Timeline
   and Current row skip void fills for "last fill". Done when: tests for void and quantity pass and pages are unchanged
   otherwise.
2. **supply.py, the count**: pure functions and `estimate()`, unit tests, no route. Done when: the unit tests above pass.
3. **Step SUP and settings**: `med_supply`, atrest, follow/back, records `"supply"`, export part, `meds.refill_lead`,
   database.md. Done when: migration test, rename follow test, export round trip, key rotation test pass.
4. **Routes**: GET/PUT/counts with roles and activity. Done when: role matrix and bounds tests pass.
5. **Pages**: supply.js, Supply card, Current row words, drawer section, Overview line. Done when: browser_check block
   passes with AA checks.
6. **Calendar feed events**. Done when: calendar tests pass and the feed hint is updated.
7. **Notifications kind `refills`**: opt-in tick, `due_refills`, README Notifications section. Done when: notify tests
   pass.
8. **Demo and docs**: demo generator fills, README (Medications, Calendar reminders, Notifications), guide page.
   Done when: the demo shows all three bases and README says what the count is and isn't.

## 9. Owner decisions

1. **Notification wording.** Options: (a) "Sanguity: a supply is running low for Ben"; (b) "Sanguity: a reminder for
   Ben" (says nothing about medications at all). (a) tells the person what to open; (b) leaks less to a lock screen
   or ntfy server operator. Recommend (a): "a dose is due" already names medications as a category. (reviewer: settled: (a) is the default,
   and naming the medication is the per-person opt-in in 5.6; no longer a question.)
2. **Show the estimate to viewers?** Options: (a) viewers see the Supply card read-only; (b) owners/editors only.
   Viewers can already see fills, schedule and log, from which it follows; a caregiver with view access is a main
   user. Recommend (a). (reviewer: answered by the roles as they are: a viewer already reads every input, so the
   count shows them nothing new; (a), no longer a question.)

Designer's calls made above: 3-day merge window; carry-over cap of one fill; earlier basis wins; no rate-of-use
projection for As-needed; 09:00 earliest notification; reuse the feed's `meds` toggle; Overview line only when low;
"count ended" after 30 days; unit normalisation table with no conversions.
