# Visit prep: design

Status: design for 0.4.0. Two schema steps, each the next free step when it lands: **PREP-1** (tables) and
**PREP-2** (moving the visit summary's questions drafts in, and dropping `summary_drafts`).
Related: visit summary (#48, #219), follow-ups (#1138), journal (#49, #161), calendar feed (#51), the visit summary's
conditions and allergies (#1373, `2026-12-11-visit-summary-conditions-design.md`), what's new since import, records
that need a look.

## 1. Intent and why

Before an appointment people collect what they want to ask and what they want to mention: "is the new rash from the
methotrexate?", "ferritin was low again", "the knee since September". After it they want to know what got answered
and what they were told to do. Caregivers (a parent for a child, a partner for a patient) do the same and need to see
each other's lists.

Today Sanguity has one place for this: the visit summary's "My questions" box, one free-text draft per person and
profile (`server/summary.py:113-159`, `summary_drafts`, `docs/database.md:616-640`). It is not tied to an
appointment (the summary picks an appointment by index, `server/summary.py:468-487`), it is overwritten for the next
visit, it can't carry a journal entry or a result by reference, nothing records which were asked, and a caregiver
can't see it. Follow-ups (`server/followups.py`) cover "what I was told", but nothing links a question to the
follow-up it became.

## 2. Goals, non-goals, anti-goals

Goals
- A prep per upcoming appointment (the records' `upcoming` list, imported or typed in), plus one "not for a particular
  appointment" prep: questions and notes, each in order, each private to its writer or shared with the profile.
- Pull in, by reference: journal entries since the last visit, lab results new since the last visit (as the visit
  summary's since point has it), open follow-ups. Shown live from the records, never copied.
- Printed with the visit summary: the summary for an appointment prints that appointment's prep (questions numbered
  with a tick box to mark on paper, notes, things to mention).
- After the appointment: tick each item asked or not, write the answer in the person's own words, turn an item into a
  follow-up, carry what wasn't asked to the next appointment, mark the prep done.

Non-goals
- Suggesting questions, ranking them, or writing any text for the person.
- Sending the prep to a clinic or portal.
- Reminders: the appointment is already in the calendar feed; prep adds no notification (designer's call).
- A prep in a share link (the person's own words, as the journal; could be a later share-link section).

Anti-goals
- Any generated text about what a result or symptom means ("ask about your low ferritin, which may mean..."). A
  pulled-in result shows its value, date and the report's own flag, exactly as the visit summary does.
- One person's private question shown to anyone else, in a page, a print another person makes, an export another
  person makes, or the activity log.
- Losing what someone typed when an appointment is rescheduled, cancelled, or its import undone.
- Two places to type questions for a visit (the old box and the prep) that disagree.

## 3. How it works today

- **Appointments**: each import's meta `upcoming` list, `{t, title, who, where, key?, dx?, procs?}`
  (`server/importers/fhir.py:1133-1155`, `:1222`; typed in, `server/manual_items.py:125`, `:505-511`, keyed by
  `_hkey("upcoming", t, title)`), assembled into `DATA.upcoming`. Identity: the calendar uses `u.key` or
  `"t|title|where"` (`server/calendar.py:337-359`). Up next lists them (`www/js/overview.js:105-121`); the drawer
  `openUpcoming` (`:123-133`) links to the visit summary.
- **Visit summary**: `options()` and `build()` (`server/summary.py:450-571`); appointment chosen by index into
  `_upcoming(data, now)`; since point = last past visit, else a chosen visit, else 90 days (`:480-489`);
  `questions` section prints `question_list(text)` (`:150-159`, `:555-556`); routes and the draft in
  `server/routes_summary.py` (viewer may make one; the PDF logs counts only, `:96-108`); page `www/js/summary.js`
  (draft save/undo `:42-73`, preview `:244-246`). PDF limited to `MAX_PAGES = 2`.
- **Drafts**: `summary_drafts(profile_id, user_id, sealed, changed)` with trigger `summary_drafts_unshared` on
  memberships (`server/db.py:607-620`), in atrest FIELDS (`server/atrest.py:54`) and backup `WITH_ACCESS_TRIGGERS`
  (`server/backup.py:895-901`); never exported.
- **Journal**: `journal.listing()` (`server/journal.py:284-300`), entries `{id, kind, t, title, severity, note, med,
  where, photos}`.
- **Results since**: `summary._series(data)` and the since point give the results after it (`server/summary.py:342`,
  `:497-511`).
- **Follow-ups**: `followups` table (schema 56), `about: {id, title, t}`, routes `server/routes_followups.py`
  (editor writes; activity "followup").

## 4. Approaches considered

A. **Extend the questions draft**: key `summary_drafts` by appointment as well. Smallest change, but stays free text
   (no references, no per-item asked/answer, no sharing), and the per-person rule makes caregivers' lists invisible to
   each other.

B. **Prep as items, per appointment, each item private or shared (recommended)**. A prep row per appointment and
   items under it. Each item is a question, a note, or a reference (journal entry, result, follow-up), with its own
   visibility, order, state and answer. The summary prints from it; the old draft moves in. More schema, but every
   goal falls out naturally, and private/shared per item keeps #219's guarantee for whoever wants it.

C. **Prep as journal entries** of a new kind "question" linked to an appointment. Reuses the journal's storage,
   export and share-link exclusion, but the journal is per profile and readable by every member (no private items),
   share links can include the journal (questions would leak into a link ticked for the journal), and the
   timeline/body map machinery doesn't fit.

Recommended: B.

## 5. The design

### 5.1 Concepts

- **Appointment identity**: `visitprep.ident(u) = "upcoming|" + (u.key or f"{u.t}|{u.title}|{u.where}")`, the
  calendar's rule moved into one function (calendar.py calls it). A prep keeps a snapshot `{ident, t, title, who,
  where}` so it reads after the appointment leaves the list.
- **The general prep**: one per profile, "Not for a particular appointment": the items with no prep row
  (`prep_id` NULL). Where the old drafts go, and what the summary prints when no appointment is chosen.
- **Item kinds**: `question`, `note` (typed text, at most 1,000 characters each, 60 items per prep);
  `journal` (`ref: {id}`), `result` (`ref: {name, unit, d}`: a lab name, unit and day, as `_series` keys them),
  `followup` (`ref: {id}`). A reference item has an optional typed line of its own ("ask whether this is the
  methotrexate").
- **Visibility**: `private_to = uid` (only its writer sees it, anywhere) or `null` (shared: everyone who can see the
  profile reads it; owners and editors write shared items). Viewers may add private items only (as they keep a
  questions draft today). Default for a new item: see owner decision 1.
- **State after the visit**: `open` (before), then `asked` / `not asked`, with `answer` (the person's words, at most
  2,000 characters); `done` on the prep when the person says so.

### 5.2 Data: steps PREP-1 and PREP-2

Step PREP-1 (tables):
```sql
-- version PREP-1 (the next free step): visit prep (visitprep.py). A prep per profile and upcoming appointment. body, encrypted: {appt: {ident,
-- t, title, who, where}, visit: {id, t, title} | null (the visit record it's matched to, once confirmed), done: bool,
-- done_at}. Items: questions, notes and references in order, under a prep, or with prep_id NULL under the profile's
-- general prep ("not for a particular appointment", which has no row); private_to: the account only it is for (NULL:
-- shared with the profile). body, encrypted: {kind, text, ref, state: "open" | "asked" | "not_asked", answer,
-- followup: the follow-up id made from it, carried_from: an item id}; or, for a draft moved in by step PREP-2, the
-- draft's text as a JSON string (read as its lines, one question each, and written back as items on its first change).
CREATE TABLE visit_preps(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_name TEXT NOT NULL,
    created INTEGER NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_name TEXT,
    changed INTEGER);
CREATE INDEX visit_preps_profile ON visit_preps(profile_id);
CREATE TABLE visit_prep_items(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prep_id INTEGER REFERENCES visit_preps(id) ON DELETE CASCADE,   -- NULL: the general prep
    profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    private_to INTEGER REFERENCES users(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    body TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_name TEXT NOT NULL,
    created INTEGER NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_name TEXT,
    changed INTEGER);
CREATE INDEX visit_prep_items_prep ON visit_prep_items(profile_id, prep_id, position);
CREATE INDEX visit_prep_items_private ON visit_prep_items(profile_id, private_to);
CREATE TRIGGER visit_prep_items_unshared AFTER DELETE ON memberships BEGIN
    DELETE FROM visit_prep_items WHERE profile_id=OLD.profile_id AND private_to=OLD.user_id;
END;
```
The appointment's ident is inside the encrypted body (it may hold a title); lookups decrypt the profile's preps (a
handful). `private_to` is plain: that a person has private items is not health data, and the trigger and queries
need it. An account deleted takes its private items (CASCADE); its shared items stay (created_by SET NULL).

Step PREP-2 (the drafts move in, in the PR that switches the summary page to the prep, slice 5). Schema steps are SQL
run by `db.upgrade` (`server/db.py:1506-1527`), which can't decrypt, so the draft moves sealed, as version 31 moved
drafts: one private item per draft, its body the draft's own sealed JSON string, which `visitprep` reads as the
draft's lines (`summary.question_list`), one question each, and rewrites as separate items the first time that
person changes the general prep.
```sql
INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
    SELECT NULL, d.profile_id, d.user_id, 0, d.sealed, d.user_id, COALESCE(u.username, ''), d.changed
    FROM summary_drafts d LEFT JOIN users u ON u.id = d.user_id;
DROP TRIGGER summary_drafts_unshared;
DROP TABLE summary_drafts;
```
(`created_name` as `followups.add` fills it from the session: the username here.)
Joins: `atrest.FIELDS` gains `("visit_preps", "id", "body"), ("visit_prep_items", "id", "body")` and loses
`summary_drafts`; `backup.WITH_ACCESS_TRIGGERS` swaps `summary_drafts_unshared` for
`visit_prep_items_unshared: ("visit_prep_items", "memberships", ("profile_id", "private_to"))` (check the helper
handles a column named other than user_id; `_keep_access` maps by these names); a restore of an older backup runs
steps PREP-1 and PREP-2 on it like any other. `docs/database.md`: a "Visit prep" section replaces "Visit summary drafts"; the
deletion table says "visit prep (its private items go with the account or its access)".

### 5.3 Server module (server/visitprep.py, new)

- `ident(u)`, `preps(db, pid, uid, today)`: the person's view: each prep with the items they may see (shared + their
  private), references resolved live: a journal entry's kind, day, title (and severity) from `journal.listing`; a
  result's newest value on that day with unit, the report's range and flag via `summary._series`/`value_text`/
  `out_of_range` (the same rules as the summary, #752); a follow-up's text, date and done. A reference whose target is
  gone reads "No longer in the records" (journal: "in the journal"), kept so the person can remove it.
- Each prep says its appointment's status: `upcoming` (ident in today's list from today on), `past` (its day before
  today), `missing` (not in the list, its day not passed: cancelled, rescheduled or its import undone).
- `since(data, appt_day)`: the last visit before the appointment's day, as `summary._visits` does, else 90 days.
- `candidates(db, pid, uid, prep)`: what may be pulled in: journal entries since then (newest first, at most 50),
  results since then (one row per lab and unit, newest, with the report's flag; the out-of-range ones first, as the
  summary orders), open follow-ups. Each says if it's already in the prep.
- `match_visit(data, prep)`: after the day, the visit record (`k == "visit"`, not hidden) on the appointment's day, or
  within 1 day with the same provider or place: offered, not set until the person confirms (designer's call: a
  wrong match is worse than none).
- `print_rows(db, pid, uid, ident)`: what the summary prints (5.6).
- `carry(db, pid, uid, item_ids, to_prep)`: copies not-asked items to another prep (`carried_from` kept), the
  originals stay as they were.

### 5.4 Routes (server/routes_prep.py, new) and roles

| Route | Role | What |
|---|---|---|
| `GET /api/profiles/{pid}/prep` | viewer | every prep the person may see, with items and statuses |
| `GET /api/profiles/{pid}/prep/{prep_id}/candidates` | viewer | journal entries, results, follow-ups since the last visit |
| `POST /api/profiles/{pid}/prep` | viewer | `{appt_ident}`: get-or-make that appointment's prep (idempotent); the general prep is `general` in the item routes' `{prep_id}` |
| `PUT /api/profiles/{pid}/prep/{prep_id}` | editor | `{appt_ident}` (move to another appointment), `{done}`, `{visit: {id}}` (confirm match) |
| `DELETE /api/profiles/{pid}/prep/{prep_id}` | editor | only when it holds no shared items, or owner (see below) |
| `POST /api/profiles/{pid}/prep/{prep_id}/items` | viewer (private) / editor (shared) | `{kind, text, ref, private}` |
| `PUT /api/profiles/{pid}/prep/{prep_id}/items/{iid}` | writer of a private item; editor for shared | `{text, state, answer, private, position}` |
| `DELETE .../items/{iid}` | same as PUT | reply has `removed` for Undo |
| `POST .../items/{iid}/followup` | editor | makes a follow-up via `followups.add` with `about` the matched visit (else the appointment snapshot), stores its id on the item |
| `POST /api/profiles/{pid}/prep/{prep_id}/carry` | as PUT per item | `{items: [ids], to: prep_id}` |

Rules: an item private to someone else is a 404 to everyone else, owners included (it doesn't exist for them).
Making a shared item private is allowed only to its writer; making a private one shared needs editor. A viewer's
private item is theirs; a viewer can tick their own items asked/answer them; they can't change shared ones. A prep
whose shared items another person wrote can be deleted by an owner only (designer's call). `appt_ident` must be one of
the profile's upcoming idents (404 otherwise). References are checked against the profile (a journal id of another
profile is 404). Bounds by pydantic: text 1,000, answer 2,000, 60 items per prep, 200 preps per profile.

Activity log `"prep"` with `{change: "add" | "change" | "asked" | "remove" | "carry" | "followup" | "done", kind,
private: bool}`: never the text, the appointment's title or the referenced record. Private items' changes are logged
too (that someone changed a private item is visible to owners reading the log, its words never; designer's call,
consistent with "every change logged").

Each write replies with the prep as `preps()` gives it, so the page updates in place.

### 5.5 Pages

**Upcoming appointment's drawer** (`openUpcoming`, overview.js): a "Prepare" section under the facts:
```
Prepare for this visit                                      3 questions · 1 note
  1. Is the rash from the methotrexate?                       Shared · Ana    [⋯]
  2. Can I stop the vitamin D in winter?                      Only me         [⋯]
  Note: knee pain since September, worse on stairs            Shared · Ana
  Journal · Nov 28 · Rash, left forearm (severity 4)          Shared
  Result · Nov 30 · Ferritin 12 ng/mL, low (report 15-150)    Shared
  [Add a question] [Add a note] [Add from since the last visit]
  [ ] Only me (for the next one you add)
  Prepare a visit summary for this visit →
```
`[⋯]` is a menu button (Edit, Move up, Move down, Only me / Shared, Remove), keyboard operable, each labelled with the
item ("Question 1: more"). Reordering also by Move up/down (no drag-only control). "Add from since the last visit"
opens a list in the drawer: three groups (Journal since Oct 2, Results since Oct 2, Open follow-ups), each row a tick
box; Add adds those ticked. Empty groups say "Nothing in the journal since Oct 2".

**Up next card** (overview.js): each row with a prep shows "3 to ask" after its when-text. For 14 days after an
appointment with an open prep that isn't done: a row "After Dec 3, Dr Lee: 3 questions to tick off" that opens the
after view (designer's call: 14 days).

**After view** (same drawer, the appointment past):
```
After your visit on Dec 3 (Dr Lee)                          Matched: Office visit, Dec 3 [Change]
  1. Is the rash from the methotrexate?      (•) Asked ( ) Not asked
     Answer (your words): [ Not likely; photo it if it spreads ]   [Make a follow-up]
  2. Can I stop the vitamin D in winter?      ( ) Asked (•) Not asked
  [Carry 1 not asked to the next appointment (Jan 14, Dr Patel)]   [Done with this prep]
```
"Make a follow-up" opens the follow-up form prefilled with the item's text (the person edits it); once made, the item
says "Follow-up: Repeat ferritin by Feb 1". The matched visit's drawer (timeline) shows "Visit prep: 2 asked, 1 not
asked" opening the same view. A `missing` prep says "This appointment isn't in the records any more" with "Move to
another appointment" (a select of upcoming ones), "Keep as it is" and "Remove".

**Visit summary page** (`www/summary.html`, `www/js/summary.js`): the "My questions" textarea and its draft save go;
in their place "Questions and notes for this visit" shows the chosen appointment's prep (or the general prep when no
appointment is chosen) as a list with the same add/edit controls, saving per item (no draft, no Undo-of-everything:
each item's own Undo). The section id becomes `prep` (label "Questions and notes"); `summary.build` accepts the old
`questions` id as `prep` for one release so a saved Settings default or an open page still works. The page says which
items are only yours: "2 of these are only yours; they print on your summary, not anyone else's."

All new controls: labels, `aria-live` messages through `sayIn`, focus returned after add/remove, 44 px targets on a
phone, no colour-only state (Asked/Not asked are words and radio buttons), reflow at 320 px.

### 5.6 Printing (server/summary.py)

`SECTIONS` replaces `("questions", "My questions")` with `("prep", "Questions and notes")`. `build()` takes
`opts.appointment` as today and finds that appointment's prep by ident (else the general prep), and lays out
`out["prep"] = {"questions": [...], "notes": [...], "mention": [...]}` from `visitprep.print_rows` for the person
making it: shared items plus their own private ones, never another's. References print as the page shows them (a
result with its report's flag; a journal entry with its kind, day, title and severity; a follow-up's text and date).
Photos are never printed. The PDF draws questions numbered with an empty tick box (a square, drawn, not a font glyph)
and a ruled line under each for writing; notes as a list; "To mention" as a list. A prep after the visit prints the
answer under each asked question (only in the person's own print). Fit: the existing `left_out` mechanism; prep comes
after appointments as questions did.

`routes_summary.make_pdf` stops saving a draft; activity "summary" logs `{"prep": n items}` instead of
`questions`. `options()` returns `prep` (the chosen appointment's) instead of `questions`.

### 5.7 Export, backup, share links, demo, key rotation, deletion

- **Export everything**: a new part `"prep"`: preps with their shared items, and the exporting account's own private
  items marked `private: true`. Another person's private items are never exported. Restore (`export.restore`) makes
  the preps (matched by ident to an existing prep, else new), shared items shared, private items private to the
  account loading the export. Counts in the restore's report.
- **Backup**: preps and shared items are the profile's (records-side). Private items go with access through the
  trigger, handled by `WITH_ACCESS_TRIGGERS` as the drafts were.
- **Share links**: nothing (non-goal). A test asserts no prep text appears in any share-link page.
- **Demo**: `demo/generate.py` gives the demo's next appointment a shared prep (two questions, a note, a journal entry
  and an out-of-range result referenced) and a past appointment a done prep with an answer and a follow-up made from
  it. Read-only demo mode refuses the writes; slice 5 takes `PUT …/summary/questions` out of `route_policy.DEMO` with the
  route (reviewer).
- **Key rotation**: through `atrest.FIELDS`.
- **Deletion**: profile -> both tables cascade; account -> its private items cascade, shared items stay; membership
  ended -> its private items for that profile (trigger); import undone -> nothing (preps keep their snapshot; a
  reference to a removed result reads "No longer in the records").

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A private item seen by another member (page, print, export, log) | Every query filters `private_to IS NULL OR private_to = uid`; one helper (`visitprep._visible`) used by every read; tests per surface (GET, candidates count, summary preview/PDF, export, activity) with two accounts |
| An owner deletes the account of someone to read their items | Cascade deletes them; nothing to read |
| Reference to another profile's record | Each ref checked against the profile's data on write; resolved only within the profile on read |
| Appointment title leaked in plain columns | Snapshot and ident are inside the encrypted body |
| Viewer writes shared content | Shared writes need editor; viewer private only; tested |
| Prep words in the calendar or notifications | None added; the feed's appointment events unchanged |
| Generated interpretation creeping in | No server text but labels; results printed by the summary's own functions; a wording test as the summary's |
| Step PREP-2 loses a draft | Migration test: drafts with bullets, numbers, blank lines and Unicode read as the same questions in order, private to the same account, and are rewritten as items on first change; the step runs in the upgrade's transaction |
| Large or many items | Bounds on text, items per prep, preps per profile |

## 7. Testing

Unit (`tests/test_visitprep.py`, new): ident rule (key, fallback, same as the calendar's: the calendar tests pass
unchanged); status upcoming/past/missing; since point; candidates (journal since, results since with flags, open
follow-ups, already-in marked); references resolve and read "No longer in the records" when gone; carry keeps
`carried_from`; match_visit offers same day, not a 3-day-off visit.
Visibility (the important set): account A's private item absent from B's GET, candidates, preview, PDF text (render
and extract), export, and the activity detail; present in A's. Owner can't PUT/DELETE B's private item (404).
Roles: viewer private add ok, viewer shared add 403, viewer change shared 403, editor ok; outsider 404.
Migration (`tests/test_db.py` style): step PREP-2 moves drafts; trigger deletes private items when a membership goes;
backup restore keeps today's private items with today's access (`tests/test_backups.py` trigger check).
Summary (`tests/test_summary*.py`): the `prep` section prints questions with boxes, notes, mentions; old `questions`
id accepted; another's private items never printed; answers printed after the visit only in the person's own.
Follow-up made from an item links both ways.
browser_check (the part that checks the summary page and `#ovUpcoming`): add a question and a note in the drawer as
an editor, pull in a journal entry and a result, reorder by keyboard, mark one Only me; the summary preview shows
them; a second account (viewer) sees the shared ones only; after-view radio buttons and answer; Make a follow-up;
axe AA on the drawer, after view and summary section; 320 px reflow. Failure cases: text too long shows the message
by the field; a stale page changing a removed item gets 404 and says "It was removed".

## 8. Slices (one PR each, in order)

1. **ident()**: move the calendar's appointment identity into a shared function. Done when: calendar tests pass
   unchanged.
2. **Step PREP-1 and visitprep.py core**: tables, trigger, atrest, backup trigger map, `preps()`, visibility helper,
   unit tests. Done when: visibility and migration tests pass.
3. **Routes**: prep and item CRUD, roles, activity. Done when: role matrix and visibility route tests pass.
4. **Drawer UI before the visit**: Prepare section, add/edit/reorder/private, Up next counts. Done when: browser_check
   block passes with AA.
5. **Summary switch and step PREP-2**: the summary page's list, `prep` section in preview and PDF, draft migration and
   drop, README's visit summary text. Done when: summary tests and migration test pass.
6. **Pull-ins**: candidates route and the "Add from since the last visit" list. Done when: candidates tests and the
   browser block pass.
7. **After the visit**: asked/answer, match visit, make a follow-up, carry, done, the visit drawer's line, Up next's
   after row. Done when: tests and browser block pass.
8. **Export/restore, demo, docs** (database.md, README, guide). Done when: export round trip (with private items of
   two accounts) passes and the demo shows a prep before and after.

## 9. Owner decisions

1. **A new item's default visibility.** (a) Shared with the profile, "Only me" ticked to keep one private; (b) Only
   me by default, "Share" to show it. (a) suits the caregiver case the feature is for and matches follow-ups (shared);
   (b) matches #219's per-person drafts and is safer for a teen's or a partner's sensitive question. Recommend (b) for
   viewers (they can only make private ones anyway) and (a) for owners and editors, with the tick remembered per
   person per profile.
2. **The old drafts.** (a) Move each into the general prep as private items and drop `summary_drafts` (step PREP-2);
   (b) keep the old box beside the prep. (b) means two places for questions. Recommend (a). (reviewer: answered by this design's own anti-goal, "two places
   to type questions for a visit"; (a), no longer a question.)

Designer's calls made above: no notifications or feed changes; 14 days of "after" prompt on Up next; visit match
offered, never automatic; owners only delete a prep with others' shared items; private item changes are logged
without words; viewers may answer their own items; old `questions` section id accepted for one release.
