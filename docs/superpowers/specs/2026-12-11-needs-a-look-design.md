# Records that need a look: one place for what Sanguity can't settle alone (design)

Status: design for 0.4.0, 2026-12-11. Covers #1648 (a result in a unit with no known conversion) and #1383 (a lab
spreadsheet with column names Sanguity doesn't know). Takes two schema steps, each the next free step when it lands: **LOOK-1** (`look_marks`, `csv_maps`, edits'
`result_day`) and **LOOK-2** (`unit_choices`).

## 1. Intent and why

**Who it is for.** A profile's owners and editors: the people who import and correct its records.

**The problem today.** Sanguity already asks some questions, each in its own corner, and stays silent on others:

- **Imports waiting** are gathered in Sources → All sources → **Waiting for you** (www/sources.html:55,
  www/js/sources-overview.js:43-120; Add's count www/js/nav.js:491, :643-670; `GET .../jobs?state=preview`,
  server/routes_jobs.py:49): imports left at their preview, a portal's first pull, portals whose access ended. That
  works and is the model to extend.
- **Possibly the same lab result from two sources** (server/crossmatch.py, #96) is flagged only in the drawer beside
  the result (www/js/same.js:75-95) and in the import review. Nothing lists the undecided ones.
- **Possibly the same payment** (server/oop.py `dup`) is counted once silently and only shown on Costs.
- **The same visit twice** (README "Correcting records": "the same appointment twice") is never detected; the person
  must notice it on the timeline and use Merge with….
- **A result in a unit with no known conversion** to its test's existing series starts a second series silently
  (#1648). Since #1540 an exact conversion joins the series (server/units.py:165 `annotate`, `join`); anything else
  doesn't, and `labmap.plan` (server/labmap.py:312) doesn't ask about a name the profile already charts.
- **A lab spreadsheet with other column names** dead-ends: "Sanguity didn't recognise these files. It looked for:
  [12 formats]…" (server/jobs.py:63 `no_match_message`, raised at :732). `csv_labs.detect` scores two-of-three known
  headers 0.1, "close enough to offer the mapper" (server/importers/csv_labs.py:194), below `THRESHOLD = 0.2`
  (server/importers/__init__.py:22), and no mapper exists, though `csv_labs.parse(files, mapping=None)` already takes
  one (:444) and `REQUIRED`, `DESCRIBE`, `TEMPLATE` (:74-80) are never shown (#1383).
- **Impossible dates**: an import's review warns about lab results dated after today (#1356,
  server/importers/__init__.py:140 `ahead_of_today`), but once saved nothing lists them, and nothing checks dates
  before the birth date (typed-in heights are refused for that, server/routes_manual.py:280) or placeholder dates.

## 2. Goals, non-goals, anti-goals

**Goals**
- One list per profile, **Waiting for you**, grown from today's: imports to review, spreadsheets whose columns to
  match, portals to sign in to again, results in a unit Sanguity can't convert, possibly the same result / payment /
  visit, and dates that can't be right. Each item says what Sanguity noticed, in plain words, and offers the actions
  that settle it right there.
- #1648: a result in a unit with no known exact conversion to its test's series leads to a question, at the import
  review, when typing results in, and (for a pull with no review) in Waiting for you. Never a guessed conversion.
- #1383: a CSV with unrecognised headers goes to a column-matching step instead of a dead end; the choice is
  remembered for the next file with the same headers; a file that can't be a lab spreadsheet gets a useful refusal
  (what's needed, the template, Type records in, "Still stuck?" with the issue link).
- Every decision is kept (survives re-import, undo of other imports, export and load) and can be undone.

**Non-goals**
- Not a data-quality score, not a "health check" of the records.
- No new duplicate rules for lab results or payments: their existing rules and decision tables are reused as they are.
- Not for viewers (they see the existing flags in the drawer, as today).
- No mapper for claims or payments spreadsheets, or for wide spreadsheets (one column per test) in 0.4.0
  (designer's call: those importers have their own headers and the issue is about lab spreadsheets).

**Anti-goals**
- Any conversion factor Sanguity didn't get from units.py's exact table, or a person's typed number (owner decision
  1).
- Acting on a "possibly the same" by itself. Everything is flagged; the person decides.
- A second list beside Waiting for you saying overlapping things.
- Noise: an item that comes back after the person said "that's right", or dozens of rows for one cause (one item per
  series, per pair, per import, not per result).
- Medical wording: "wrong value", "suspicious result". Items are about dates, units and duplicates, never values.

## 3. How it works today

| What | Where |
|---|---|
| Waiting for you list, Review, Cancel import… | www/js/sources-overview.js:43-120; www/sources.html:53-58 |
| Add's "Waiting for you" count | www/js/nav.js:491, :643-670 (`sgWaiting`, owners/editors, once idle and on opening Add) |
| Jobs and preview | server/jobs.py (states :1-30; `_import` :193; `_report` :265; `confirm` :572; `reread` :599, the #1199 pattern of reading a preview again with options) |
| Lab name questions | server/labmap.py:312 `plan` (listed/auto), :229 `suggest`, `labmaps` table (remembered, per profile, forgotten with its import's undo) |
| Exact unit joins | server/units.py:77 `exact_factor`, :88 `lab_factor`, :165 `annotate` (`join`), :155 `_code` |
| Same lab result | server/crossmatch.py (`possible`, `same_results` table), server/routes_same.py (`POST/DELETE .../same`, editor, activity `edit`) |
| Same payment | server/oop.py (`dup`, `twin`, `cost_marks`) |
| Corrections | server/edits.py (hide, rename, date, merge, …), server/routes_edits.py:61 |
| Dates ahead at review | server/importers/__init__.py:140 |
| Birth date | `person.birthDate` setting (server/person.py) |
| Spreadsheet detection | server/importers/csv_labs.py:39 `EXTENSIONS`, :60-80 `FIELDS`/`REQUIRED`/`TEMPLATE`, :157 `_header`, :179 `detect`, :444 `parse(files, mapping)` |
| Importers run in a child | server/importers/__init__.py `in_child` (#1186 sandbox) |
| Records cache | server/records.py:1045 |

## 4. Approaches considered

**A. Each question stays where it arises (drawer, review, Costs), plus a count.** Least work; still no place to see
what's open, and #1648/#1383 still need their own flows.

**B. One server-side list, `look.py`, reusing each question's own decision store, shown as the grown Waiting for you
(recommended).** The list is computed from the records (cached) and the jobs; each kind is a small detector with its
own actions; decisions go to the store that kind already has (same_results, cost_marks, edits, labmaps) or to two new
ones (unit_choices, look_marks). The page draws one list with sections.

**C. A stored "issues" table filled at import time.** Goes stale with every undo, edit and re-import, and duplicates
state already kept elsewhere. Rejected.

Recommended: **B**.

## 5. The design

### 5.1 The list and where it lives

**Waiting for you becomes a group of its own** on the Sources page (designer's call): `SG_PAGES.sources.groups`
(www/js/groups.js:51) gains `{id: "waiting", title: "Waiting for you", icon: "inbox", part: "Overview", needs:
"editor"}` first, holding today's card (moved from All sources) and the new sections. `sources.html#waiting`, Add's
link (nav.js:491) and the guide's link (guide.js:166) keep working unchanged, now opening the group. All sources keeps
one line in its status sentence ("5 things are waiting for you" linking there) instead of the card. The name stays
"Waiting for you" (people know it; designer's call). Its search words gain "needs a look duplicates units dates
columns".

```
Waiting for you                                                    Ben's profile
Imports and records Sanguity can't settle on its own. Nothing here changes until you choose.

Imports to review (2)
  ⬆ MyChart export · Ready to review · records from Nov 2 to Dec 9 · uploaded 2 h ago      [Review] [Cancel import…]
  ⬆ labs-2026.csv · Columns to match · uploaded 5 min ago                                    [Match columns]

Results in a unit Sanguity can't convert (1)
  Vitamin D, 25-OH · 3 results in nmol/L (Dec 9, from "MyChart export"); its chart is in ng/mL.
  Sanguity converts only by exact, fixed factors, and has none between these.
  ( ) Keep them as their own chart, "Vitamin D, 25-OH (nmol/L)"
  ( ) They're the same unit, written another way          [only offered when units.py can't tell them apart]
  ( ) They're another test…  [pick a series ▾]
                                                                                  [Save choice]

Possibly the same (3)
  Hemoglobin 13.1 g/dL, Dec 9 08:10 · from "MyChart export" and from "Typed in"         [Same result] [Not the same]
  Payment $40.00 to Maple Grove, Dec 2 · typed in, and in "payments.csv" (counted once)  [Same payment] [Two payments]
  Visit "Oncology follow-up", Dec 3 9:30 AM · from "MyChart export" and "C-CDA"          [Merge…] [Not the same]

Dates that can't be right (1)
  Lab draw, Mar 4 2028 · 12 results, from "labs-2026.csv" · after today                  [Fix the date…] [The date is right]

Portals (shown only while connected sources are on, as today)
```

- Each section is an `<h2>` with its count; each item a list item whose actions are buttons named with the item
  ("Same result: Hemoglobin, Dec 9"). After an action the item leaves with a status message ("Linked: shown once
  now. Undo") and focus goes to the next item, else the section heading (as `cancel()` does today,
  sources-overview.js:72-75).
- Phone: the same, each item's actions wrap under it.
- (reviewer) **This design owns Waiting for you for all of 0.4.0** (overview foundation F3). Other designs feed it
  rather than making lists of their own: a scanned lab report's read (scanned-lab-results design) is an import to
  review like any; the finance design's bank payments to look at are a section "Payments from your bank to look at",
  shown and counted for the link's maker only (owners only, as that design's routes are); Household shows
  `look.count`. Documents' Inbox is a filing state on the Documents page, not a section here.
- Nothing waiting: "Nothing is waiting for you." and the group hides from Add's menu (`data-none`, as today).
- More than 20 items in a section: the first 20 and "Show N more" (sources-overview.js's `FEW` pattern).

### 5.2 Server

`server/look.py`, `server/routes_look.py`.

`GET /api/profiles/{pid}/look` (editor; viewers 403 as `jobs` is today) →
```
{"rev": "<records rev>.<marks rev>",
 "imports": [job rows as jobs.recent(state="preview") gives, each with "question": "review" | "columns"],
 "units":   [{"ref", "test", "unit", "to_unit", "n", "imports": [{id, label}], "first", "last",
              "may_alias": bool, "targets": [{name, unit}]}],
 "same":    [{"ref", "kind": "result"|"payment"|"visit", "a": {...}, "b": {...}}],
 "dates":   [{"ref", "kind", "title", "t", "n", "why": "ahead"|"before_birth"|"too_early", "event": id | null,
              "imp": {id, label}}],
 "counts":  {"imports", "units", "same", "dates", "total"}}
```
`GET /api/profiles/{pid}/look/count` → `{"total", "by": {...}}` for Add's badge and Household; nav.js's
`askWaiting` calls this one route instead of jobs + connections (portals still counted in it while connected sources
are on).

Computed from `records.served` (cached) and the jobs table; the result cached per (records revision, the look marks'
revision, labmaps' `rev`, jobs' latest change). Each `ref` is a keyed hash (security.pepper_mac) of what identifies
the item, so the page never sends keys back.

**Detectors** (each a function in look.py, each with its unit tests):

1. **imports**: `jobs.recent(db, pid, state="preview")` as today, plus `question: "columns"` for a job waiting at
   column matching (5.4).
2. **units** (#1648): for each lab series in the assembled records, group by test (same name case-insensitive, or
   same `units._code`) and look at the first series with results (the one `annotate` joins to). A series of that
   test whose `common.unit_key` differs, that `annotate` gave no `join` (no exact factor), and for which no
   `unit_choices` row exists, is an item. One item per (test, unit). Two series of one test with different LOINC
   codes are two tests (`annotate`'s rule) and never an item. `may_alias`: true only when `units._scale` and the
   weight/temperature/length tables can't place both units (an unknown spelling: "mg per dL", "IU/L" against "U/L"),
   so a person can never say "mmol/L is mg/dL".
3. **same, results**: `data["possible"]` (crossmatch, undecided). Actions call the existing `POST .../same`.
4. **same, payments**: `data["oop"]["payments"]` with `dup` set and no mark (`marked` false). Actions write the
   existing cost mark (`{"same": true}` keeps it counted once and stops asking; `{"same": false}` makes two).
5. **same, visits** (new, strict; designer's call): two events of kind visit, stay, procedure or imaging, from
   different imports, neither hidden or merged, both with a time (not date-only: `common.iso`'s 00:00/12:00 rule),
   the same start to the minute, and titles equal once `labmap.even` evens them out. crossmatch.py's notes explain why
   anything looser (same day, same clinic) flags more than it finds; this rule only catches what a person would call
   "the same appointment twice". **Merge…** opens the existing Merge with… in the drawer of the older event with the
   other pre-chosen (edits `merge`, routes_edits.py:61); **Not the same** writes a look mark.
6. **dates**: events (not `upcoming`, not follow-ups) and lab results whose day is
   - after today + 1 day (`ahead`, #1356's slack), or
   - before `person.birthDate` by more than one day (`before_birth`; none when no birth date is set), or
   - before 1900-01-01 (`too_early`: placeholder dates such as 0001-01-01 and 1900-01-01 that some exports write
     when none is known).
   One item per event, and per (import, day) for lab results. Not 1970-01-01 (a real date for some people; designer's
   call). Actions: events get **Fix the date…** (the drawer's existing Fix date, edits `date`) and **Hide**; lab
   results get **Fix the date…** through the new edit action `result_day` (5.5); all get **The date is right** (a look
   mark).

**Write routes** (all editor, all in the profile's activity, all CSRF-guarded by `main.guard` as every change):
- `POST /api/profiles/{pid}/look/units` `{"ref", "choice": "apart"|"alias"|"other", "target"?}`: refused (400)
  when `alias` and `may_alias` is false, or `other` with a target not among `targets` (labmap's `check_sent` rule:
  never free text). `other` is stored as a labmaps choice for the series (labmap.set_matches, which re-files saved
  results, #1097); `apart` and `alias` as `unit_choices`. Activity `edit` `{"action": "unit", "choice"}` (no test
  name or unit in the plain detail; the sealed detail as edits' are).
- `DELETE /api/profiles/{pid}/look/units/{id}`: undo a unit choice.
- `POST /api/profiles/{pid}/look/marks` `{"ref", "kind": "date_ok"|"not_same_visit"}`; `DELETE .../marks/{id}`.
  Activity `edit` `{"action": "date_ok" | "not_same", "title"}` as routes_same logs.
- Results, payments, merges and event date fixes use their existing routes unchanged.

### 5.3 #1648: the unit question at every way in

Same choices everywhere, same store:

- **Keep apart** (`apart`): the series is charted on its own, named "<test> (<unit>)" wherever it's shown (the name
  is given when the records are assembled, `records._assemble` after `labmap.apply`, so every reader agrees: Labs,
  the visit summary, share links, the FHIR export's display name). Nothing is converted.
- **Same unit, written another way** (`alias`, only when `may_alias`): the series joins the test's chart with factor
  1, exactly as `annotate`'s `join` does for an exact conversion, and the readout and drawer say "(reported in
  <unit>; you said it's the same unit as <to_unit>)". The values are never changed.
- **Another test** (`other`): a labmaps choice to one of the offered series (labmap's own UI pieces).
- Not chosen yet: the series is still charted apart and named "<test> (<unit>)" (so it is never silently mixed), and
  the item stays in Waiting for you.

Where it is asked:
- **Import review**: `labmap.plan` (or a sibling `units_plan` called beside it in jobs._import :213) lists each
  import series that would be an item, `"units": [...]`, beside the lab names; the review shows the same three
  choices; `confirm` takes `"units": {ref: choice}` (checked against what the review offered, like `labs`); choices
  are stored with the import's id and forgotten by its Undo unless used since (labmap.forget's rule).
- **Within one import** (#1648's second paragraph): a test in two units in one spreadsheet, one typed-in save, or
  one C-CDA/FHIR/MyChart import ("<test> (<unit>)" or "<test> (<lab>)" names) is listed too. When the two units
  convert exactly, the review offers **Chart together** (the second series renamed to the test's name in this
  import by `labmap.apply`, its source key unchanged, so re-uploads still find it by key) or **Keep apart**; when they
  don't, the three choices above.
- **Type records in**: the row's check line (server/routes_manual.py:290, the check without save) says "Sanguity
  can't convert nmol/L to this test's ng/mL" with the choices as a small inline group; save is refused until each
  such row has a choice (400 with the rows named, as other checks), so nothing is saved silently.
- **A connected pull** (no review): saved apart, named so, and listed in Waiting for you.
- Remembered: a choice applies to the profile's later imports of the same (test, unit), so the question isn't asked
  again. A profile's own only (never another profile's, #927's rule).

### 5.4 #1383: matching a lab spreadsheet's columns

1. **Detection.** When `in_child` finds no importer (jobs._read :731), and every file is a `.csv/.tsv/.txt`
   (`csv_labs.EXTENSIONS`) with a header-like first non-empty row of at least three cells and at least one data
   row, the child also returns `csv_labs.sniff(files)`: per file, the header cells (each cut to 80 characters), up to
   five data rows (cells cut to 60), and `guess`: `{column: field}` for headers `_field` recognises plus any whose
   evened-out spelling is within `difflib` 0.85 of a `FIELDS` spelling (marked as a guess). Read in the sandboxed
   child, like every parse (#1186).
2. **The job waits** in state `preview` with `summary.columns = {file: {headers, sample, guess}}` and no records;
   Waiting for you lists it as "Columns to match". The preview file holds nothing; the summary is sealed
   (`crypto.enc`) as today.
3. **The review card** shows, per file, a table: each column's header, its sample values, and a select: Date, Time,
   Test, Value, Unit, Reference range, Low, High, Flag, Panel, Lab, LOINC code, Not used (designer's call: the fields
   `parse` takes, `FIELDS`' keys). Guesses are preselected and marked "guessed". A live line says what's missing
   ("Choose the column with the date, the test's name and the value"). Under it: "Or download the template
   (lab-results.csv)" and "Type them in instead" (Sources → Type records in, whose paste-from-a-spreadsheet takes
   rows). **Read with these columns** sends `POST .../jobs/{id}/reread {"columns": {file: {index: field}}}`.
4. **reread** (server/jobs.py:599) is widened: for a job whose summary has `columns`, `columns` is checked (files
   and indexes the review listed, fields in the list, date/test/value each chosen once) and passed as `_opts`;
   `_read` calls `csv_labs.parse(files, mapping)` in the child, and the job continues to its ordinary preview (lab
   names, unit questions, duplicates). A file still unreadable fails the job with `parse`'s plain message.
5. **Remembered.** At save, the mapping is kept in `csv_maps` keyed by a keyed hash of the file's evened-out header
   row. The next upload whose header row matches is read with it straight away (in `_read`, before `in_child`
   picks an importer: passed as `mapping` for csv-labs when no importer scores ≥ THRESHOLD), and its review says "Read
   with the columns you matched on Dec 9. [Match again]" (Match again → step 3, the previous choices preselected).
   Forgotten with the import's Undo unless another import used it since (labmaps' rule).
6. **A file that can't be a lab spreadsheet** (one column, no data rows, or another format altogether) gets the
   reworded refusal from `no_match_message`: for a CSV, "A lab spreadsheet needs a column for the date, the test's
   name and the value (and can have the unit and range). [Download the template] · Or type them in: Sources → Type
   records in." Then "Still stuck? Tell us where the file came from:" with the issue link. For other files, today's
   list of formats, the issue link under "Still stuck?".
7. **The template**: `GET /api/import/templates/lab-results.csv` (any signed-in account) serves `csv_labs.TEMPLATE`
   with `Content-Disposition: attachment`. Also linked from Upload files' About words.

### 5.5 Fixing a lab result's day: edit action `result_day`

A lab result's date can't be corrected today (edits act on events; series points have no edit). New action in
edits.py (designer's call, to finish #1356's story): `result_day` `{"day": "YYYY-MM-DD"}`, keyed by the result's
point key (crossmatch's: series source key, time and value as reported), applied in `records._assemble` before
crossmatch and lab days are made, moving the point's day (its time of day kept) and its row in the lab day. Shown as
**Edited** like any edit, undoable, in All edits, exported with the corrections. Offered from Waiting for you's date
items (all results of one (import, day) at once, one edit each, one `batch` as #237's similar edits) and from the
drawer's result row. The edits table's `CHECK` on `action` is widened in step LOOK-1 (the table made again as step 34
did, copying every row).

### 5.6 Data: schema steps

**Step LOOK-1: `look_marks`, `csv_maps`, and edits' `result_day`**
```sql
CREATE TABLE look_marks(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('date_ok', 'not_same_visit')),
    target TEXT NOT NULL,          -- keyed hash of the item's key (an event's source key, or both events' for a pair)
    value TEXT NOT NULL,           -- 🔒 JSON: what it was when decided (title, day, sources), for the listing
    created INTEGER NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX look_marks_target ON look_marks(profile_id, kind, target);

CREATE TABLE csv_maps(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    lookup TEXT NOT NULL,          -- keyed hash of the evened-out header row
    mapping TEXT NOT NULL,         -- 🔒 JSON {headers: [...], columns: {index: field}}
    import_id INTEGER, used INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX csv_maps_lookup ON csv_maps(profile_id, lookup);
-- edits made again with 'result_day' in its action CHECK, every row copied (as version 34 did)
```
**Step LOOK-2: `unit_choices`** (#1648)
```sql
CREATE TABLE unit_choices(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    lookup TEXT NOT NULL,          -- keyed hash of (evened-out test name or LOINC code, unit_key(unit))
    value TEXT NOT NULL,           -- 🔒 JSON {test, unit, loinc, choice: "apart"|"alias", to_unit}
    import_id INTEGER,             -- the import whose review made it; NULL from Waiting for you or typed in
    used INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL, created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed INTEGER, changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX unit_choices_lookup ON unit_choices(profile_id, lookup);
```

All three new tables use `AUTOINCREMENT` (ids never given again, #588) and belong to the profile, never an import
(like edits and same_results), except that a choice made at a review notes its import for Undo.

### 5.7 Export, backup, share links, demo, key rotation, deletion

- **Export everything**: `data.json`'s `corrections` gains `units` (unit_choices, by test and unit), `look`
  (look_marks, each by the key it finds its item by, as edits are exported) and `columns` (csv_maps, headers and
  columns); `export.restore` puts them back. `result_day` edits go with the other edits.
- **Backups**: records tables, so the backup's (not ACCESS_TABLES).
- **Key rotation**: `server/atrest.py` FIELDS (:36-48) gains `("unit_choices", "id", "value")`, `("look_marks", "id",
  "value")`, `("csv_maps", "id", "mapping")`; the jobs summary's `columns` is already under `("jobs", "id",
  "summary")`.
- **Deletion**: cascade with the profile; Undo of an import forgets its unit choices and column map unless used
  since (history.undo calls `look.forget(db, iid)` beside `labmap.forget`). `forget_profile` as labmap's.
- **Share links**: the "<test> (<unit>)" names and alias joins show as the records do; nothing else. Waiting for you
  is never on a share link.
- **Demo (#1176)**: read-only, so the list shows but the actions are refused as every write is; the demo generator
  should include one unit item, one possible duplicate and one date item so the demo shows the feature
  (demo/generate.py).
- **Diagnostic report (#1118)**: counts per kind only.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A viewer changing records through the list | Every route `need(..., "editor")`; the page hides the group for viewers |
| Free text into lab series or units | `other` targets checked against the offered list (labmap.check_sent's rule); `alias` only when `may_alias`; units never typed |
| A person-made conversion corrupting charts | No factors stored except 1 for aliases between units Sanguity can't tell apart; values never changed; the readout says it was the person's choice |
| Spreadsheet content in the column step | Header and sample cells are the person's own upload, shown only to the profile's owners and editors, sealed in jobs.summary, truncated, read in the sandboxed child (#1186); the job's summary keeps counts only once it ends (`counts_only`, jobs.py:667) |
| Malicious CSV (formula injection, huge rows, ReDoS) | Sample cells shown as text nodes only; csv_labs' existing linear-time patterns and size limits; header row ≤ `MAX_HEADER` |
| Item refs replayed for another profile | refs are keyed hashes checked against the profile's current list; a ref not in it is 409 "Reload the page" (routes_same's pattern) |
| Activity log leaking health details | Plain detail says the action only; test names and units only in the sealed detail |
| Template route | Static bytes, signed-in only, no profile data |

## 7. Testing

Unit:
- tests/test_look.py: each detector, positive and negative:
  - units: g/L hemoglobin beside g/dL is **not** an item (exact join); nmol/L vitamin D beside ng/mL is; two LOINC
    codes of one name are not; after `apart` it's gone and the series is named "Vitamin D, 25-OH (nmol/L)"; after
    `alias` (for "mg per dL" vs "mg/dL") it joins with factor 1; `alias` for mmol/L vs mg/dL refused (400); `other`
    with an unoffered target refused; remembered choice applies to the next import; Undo of the import that made it
    forgets it, unless used since.
  - same: crossmatch possible listed and gone after `POST .../same`; payment dup listed and gone after a mark; visits
    at the same minute with the same evened title from two imports listed; same day different minute not; same
    import not; hidden not; "Not the same" mark keeps it gone across re-import.
  - dates: after today+1 listed, today+1 not; before birth date listed only when a birth date is set; 0001-01-01
    listed; upcoming appointments never listed; "The date is right" keeps it gone.
  - count route agrees with the list's counts; viewer 403; non-member 404.
- tests/test_csv_mapper.py: "Drawn on, Lab test, Number, Unit" goes to columns, not failed; guess fills Test/Unit;
  reread with a mapping missing the value refused (400); with date/test/value parses to a normal preview; remembered
  map reads the next file automatically and the review says so; a one-column CSV fails with the new wording and no
  12-format list; a PDF still gets the format list with "Still stuck?"; the template route returns
  `csv_labs.TEMPLATE` exactly.
- tests/test_unit_question.py: the import review lists a unit question; confirm without a choice saves apart and
  named; typed-in save without a choice refused with the row named; within-one-import exact pair offers Chart
  together, which keeps the series' source key.
- tests/test_edits.py: `result_day` moves the point and its lab day row; undo restores; batch undo; export and load
  keep it.
- Upgrade tests for steps LOOK-1 (edits rows copied intact, CHECK widened) and LOOK-2; tests/test_backups.py table coverage;
  atrest rotation round-trip for the three new columns.

browser_check parts ("waiting"):
- Upload the "Drawn on, Lab test, Number, Unit" fixture: the card says Columns to match; choose columns by keyboard;
  read; review; save; Labs shows the results. Upload a second file with the same headers: read without asking.
- Upload a vitamin D file in nmol/L into a profile charting ng/mL: the review asks; choose Keep apart; Labs shows
  "Vitamin D, 25-OH (nmol/L)". Then Waiting for you after a forced pull (fixture) lists one; choose and it's gone.
- Possibly the same result: Same result from the list; the drawer shows it once with both sources; Undo.
- A visit twice: Merge… opens the drawer's merge with the other chosen.
- A 2028 lab day: Fix the date… to 2026; the result moves on Labs and says Edited.
- Failure cases: an action refused by the server (stale ref) says "Reload the page" and keeps the item; a viewer
  doesn't see the group and `sources.html#waiting` says it's for owners and editors; axe-core clean; focus moves to
  the next item after each action; phone width without horizontal scroll.

## 8. Slices (one PR each, in order)

1. **The list, read-only.** look.py detectors for imports, same (results, payments), dates; routes GET look and
   count; Waiting for you as its own group with sections (existing Review/Cancel and same-result buttons wired to
   existing routes); Add's badge from the count route. Done when the detector tests pass and browser_check shows the
   sections with existing actions working.
2. **Look marks.** Step LOOK-1: `look_marks`, `csv_maps` (unused yet) and edits' widened CHECK, marks routes, "The date is right", export,
   atrest. Done when marks survive re-import, export and load.
3. **Same visit detector and Merge… hand-off.** Done when the strict-rule tests pass and Merge… opens pre-chosen.
4. **Unit choices (#1648) store and Waiting for you's unit items.** Step LOOK-2, units detector, apart/alias/other,
   naming in `_assemble`, alias join in `annotate`, export, atrest, undo. Done when unit tests pass and Labs shows the
   named chart.
5. **Unit question at the import review and within one import.** Done when the review asks and confirm stores.
6. **Unit question when typing in.** Done when save without a choice is refused with the row named.
7. **Column matching (#1383).** sniff in the child, columns state, review card, reread with columns, remembered
   maps, new refusal wording, template route. Done when the csv mapper tests and browser_check parts pass; #1383's
   "done when" met.
8. **`result_day` edit.** Step LOOK-1's edits remake is in slice 2's migration (so the step lands once); this slice adds
   the action, drawer button and Waiting for you's Fix the date… for results. Done when the edits tests pass.
9. **Demo and docs.** Demo generator items; README (Uploading records, Correcting records, Sources), docs/database.md
   (steps LOOK-1 and LOOK-2), docs/importers.md (the mapper), CHANGELOG.

(Slice 2 brings LOOK-1 and slice 4 LOOK-2, each taking the next free step when it merges; 2026-12-11-0.4.0-overview.md orders them.)

## 9. Owner decisions

1. **May a person give a conversion factor for a unit Sanguity can't convert?** (#1648 "say how it relates")
   - (a) No; only Keep apart, Same unit written another way (when Sanguity can't tell the units apart), or Another
     test (designed above). Keeps the "exact conversions only" rule (units.py) with no exceptions.
   - (b) Yes, a typed factor, labelled "your conversion" everywhere. Joins more charts, but it is the first time a
     person's arithmetic changes shown values, and a wrong factor (molar mass) silently misplaces results against a
     range.
   **Recommended: (a).**

2. **Should the strict "same visit" detector ship?** crossmatch.py's notes judged visit matching unsafe in general.
   - (a) Ship the strict rule (same kind, same minute, same evened title, two imports): rarely wrong, only ever a
     suggestion, Merge is undoable.
   - (b) Leave visits out of 0.4.0 and keep only lab results and payments.
   **Recommended: (a).**

3. **Do viewers see Waiting for you (read-only)?** (a) No, as today (designed): it's a to-do list for those who can
   act. (b) Yes, read-only, so a caregiver with view access can tell the owner. **Recommended: (a).**
