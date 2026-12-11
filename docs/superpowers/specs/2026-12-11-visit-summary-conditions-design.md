# Visit summary: conditions and allergies (#1373): design

Status: design for 0.4.0. No schema step (block 83-85 is used by refill running low and visit prep).
Related: visit prep (`2026-12-11-visit-prep-design.md`, which changes the questions section of the same page),
emergency card (#1126, which already reads allergies and active problems), share links (#47).

## 1. Intent and why

A visit summary is handed to a clinician. Today it has no conditions and no allergies: "What to include" offers
out-of-range results, trends, current medications, family history, appointments, questions and the measures
(`server/summary.py:54-56`, `SECTIONS`; `www/js/summary.js`), so the summary for an oncology follow-up doesn't say
"Hodgkin lymphoma, in remission" and wouldn't list a penicillin allergy (#1373, found in the 2026-12-05 UI pass,
D-F2). Allergies are the single most safety-relevant line a patient brings; their absence next to a current
medications table is a gap.

The rows exist: the records' `problems` list (`type: "Allergy"` for allergies, else a problem or diagnosis), shown on
the Overview's Problems and Allergies cards (`www/js/overview.js:461-499`) and read by the emergency card
(`server/emergency.py:119-147`).

## 2. Goals, non-goals, anti-goals

Goals
- Two sections in "What to include", both ticked by default: **Conditions** and **Allergies**, in the preview and the
  PDF, from the same rows the Overview shows.
- Conditions: the active ones, then the others the records list (resolved, inactive, in remission) with the status as
  the record words it, each with since and source. Allergies: substance, reactions, severity/criticality, as recorded,
  or the record's own "No known allergies".
- The person can leave out a particular condition for this summary.

Non-goals
- Any judgement of a condition ("controlled", "serious"), ranking by importance, or merging diagnoses by meaning.
- Adding conditions or allergies to share links (they have their own sections, separate decision).
- Editing problems from the summary page.

Anti-goals
- Allergies dropped from a PDF to make room without saying so.
- A condition the person left out appearing anywhere in that summary (preview, PDF, its activity entry).
- Words that aren't the record's ("Active" when the record says "Recurrence").

## 3. How it works today

- `server/summary.py:54-56` `SECTIONS`, `:81-82` `sections()`, `:450-466` `options()` (every section offered, the
  measures `off` unless ticked in Settings), `:468-571` `build()` (fills `out[sid]` per wanted section), `:948-1110`
  `render()`/`_render()` (a branch per section id; what doesn't fit within `MAX_PAGES = 2` is counted in `left_out`
  and the page says what was left out, `www/js/summary.js:208-210`).
- The order in the PDF is the order of `sections`, as the page sends the ticked boxes (`www/js/summary.js:19`), which
  is `sections()`'s order.
- `server/emergency.py:119-147`: `_allergies(data)` (skips ended statuses, finds a "no known allergies" record by
  SNOMED code or words, merges the same substance from two sources, keeps reactions and severity) and `_problems(data)`
  (active only, merged by name).
- `www/js/overview.js:467-499`: Problems: everything not `entered in error`, active first, status pill, "Since", source.
  Allergies: not ended (`resolved|inactive|refuted|entered in error`), substance, date, reactions, severity,
  criticality, status.
- `server/routes_summary.py:96-108`: the PDF's activity entry logs section ids and counts only.

## 4. Approaches considered

A. **One section "Conditions and allergies"** (the issue's proposal). One tick, one heading with two tables. Simple;
   but a person seeing a dentist or a physiotherapist may want allergies printed and not their diagnoses (HIV, a
   psychiatric diagnosis): one tick forces all or nothing.

B. **Two sections, Conditions and Allergies, both ticked by default, conditions individually untickable
   (recommended)**. Same data work, one more checkbox, and the privacy choice is the person's. The per-condition untick
   is a short list under the Conditions box, not saved (designer's call: saving would store condition names in
   settings for a convenience).

C. **Reuse emergency.py's lists as they are** (active problems only). Fails the issue's own example: "in remission" is
   often recorded as inactive or remission, which active-only drops.

Recommended: B, with shared helpers moved out of emergency.py so the card and the summary read problems one way.

## 5. The design

### 5.1 Server

New module `server/problems.py` (moved from emergency.py, which then imports it; no behaviour change for the card):
- `allergies(data) -> (rows, nka)`: `emergency._allergies` as it is, plus `criticality` and the newest `src` kept.
- `conditions(data) -> rows`: every non-allergy problem whose status isn't `entered in error` or `refuted`, merged by
  name (case-folded) across sources (statuses differ: the newest dated record's status wins; sources joined), each
  `{name, status (as recorded, or ""), since (date as given: YYYY, YYYY-MM or YYYY-MM-DD), source, active: status is
  active/recurrence/relapse or empty}`. Sorted active first, then by name. Designer's call: an empty status counts as
  current, as the Overview treats it.
- `emergency._problems` becomes `[c for c in conditions(data) if status active]` (same result as today; tested).

`server/summary.py`:
- `SECTIONS` gains `("allergies", "Allergies")` and `("conditions", "Conditions")`, placed **first**, before
  out-of-range results (designer's call: the PDF lays sections out in order and drops what doesn't fit at the end, so
  the shortest, most safety-relevant facts go first and are never the ones cut; a clinician reads them first).
- `options()` adds `conditions: [{name, status}]` (the list the page offers to untick).
- `build()`:
  - `out["allergies"] = {"rows": [...], "nka": "No known allergies" | ""}` when wanted.
  - `out["conditions"] = {"current": [...], "other": [...]}` when wanted, leaving out names in `opts.leave_out`
    (a list of condition names, at most 200, each at most 300 characters, compared case-folded; unknown names ignored).
    `other` capped at 15 rows in the PDF with a line "and 7 more in the records" (designer's call: two pages).
  - `notes`: under Conditions, "As the records list them, with the status each gives." Under Allergies, "As
    recorded; none listed doesn't mean none." when there are no rows and no NKA record.
- `render()`: two branches:
  - Allergies: heading "Allergies (2)"; table SUBSTANCE (150), REACTIONS (170), SEVERITY (80), SOURCE; NKA: one line
    "No known allergies (as recorded by <source>)"; none: "No allergies in the records."
  - Conditions: heading "Conditions (5)"; table CONDITION (220), STATUS (90), SINCE (70), SOURCE; active rows first,
    then a sub-heading "Not active, as recorded" for the rest. None: "No conditions in the records."
  Allergies and conditions are never dropped silently: if even they don't fit (they come first, so only with absurd
  lists), `left_out` names them as for any section.
- `routes_summary.Options` gains `leave_out: List[str] = Field(default_factory=list, max_length=200)`. The activity
  entry logs `{"left_out_conditions": n}` (a count, never names).

### 5.2 Page (www/js/summary.js, www/summary.html)

"What to include":
```
[x] Allergies
[x] Conditions
      [x] Hodgkin lymphoma · In remission
      [x] Hypothyroidism · Active
      [ ] HIV · Active                     <- the person unticked this one
      Untick any you'd rather leave out of this summary. Not saved.
[x] Out-of-range results
...
```
The per-condition list is a `fieldset` with a legend "Conditions to include", shown under the Conditions box while it's
ticked, collapsed behind "Choose which (5)" when longer than 6. Preview: "Allergies (2)" table, "Conditions (4)"
table, "Not active, as recorded" sub-table, the notes. Keyboard and screen-reader order follow the visual order;
nothing by colour alone; reflow at 320 px.

### 5.3 Settings, export, share links, demo, key rotation, deletion

- Both sections ticked by default; no Settings entry (designer's call: "ticked at first" in Settings exists for the
  measures because they're off by default; these are on).
- No stored data: nothing for export, backup, key rotation or deletion.
- Share links unchanged.
- Demo: the fictional profile already has problems and allergies (check `demo/generate.py`); add one inactive
  condition and one allergy with a reaction if missing, so the preview shows both parts.
- README's visit summary line gains "conditions and allergies".

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| A sensitive diagnosis printed to a clinician the person didn't want to tell | Separate Conditions tick and per-condition untick; the page says plainly what will print |
| An unticked condition leaks | Filtered in `build()` before anything else; preview, PDF and the activity count tested |
| Activity log names a diagnosis | Logs section ids and a count only |
| Words beyond the record | Status printed as recorded; no labels invented other than the "Not active, as recorded" heading |
| Large inputs | `leave_out` bounded; conditions merged; PDF capped |

## 7. Testing

Unit (`tests/test_summary*.py`, `tests/test_emergency.py`):
- `problems.conditions`: merges two sources' same condition, newest status wins, entered-in-error and refuted left
  out, empty status counts as current, order active first.
- `problems.allergies`: as emergency's today (existing tests move), plus criticality.
- emergency card output unchanged on the existing fixtures.
- `build()` with conditions and allergies: rows; NKA; none; `leave_out` removes a condition case-insensitively; an
  unknown name ignored; 16 inactive conditions print 15 and "and 1 more".
- `render()`: PDF text (extracted) has "Allergies", the substance and reaction, "Conditions", "In remission"; with
  the condition left out its name is absent from the PDF bytes' text; allergies come before out-of-range results.
- Route: `leave_out` over 200 -> 422; activity detail has a count and no name.
browser_check (the part that opens summary.html): the two boxes ticked by default; untick one condition and the
preview drops it; the PDF request carries `leave_out`; the fieldset's legend and labels pass axe AA; 320 px reflow.

## 8. Slices (one PR each, in order)

1. **problems.py**: move `_allergies`/`_problems` out of emergency.py, add `conditions()`. Done when: emergency tests
   pass unchanged and the new unit tests pass.
2. **Summary sections**: `SECTIONS`, `build()`, `render()`, `Options.leave_out`, preview branches, the per-condition
   list, README line. Done when: summary tests and the browser_check block pass, and #1373's "Done when" holds
   (What to include offers conditions and allergies, in the preview and the PDF).

## 9. Owner decisions

1. **One section or two.** (a) One "Conditions and allergies" tick as #1373 proposes; (b) two ticks plus a
   per-condition untick. (a) is simpler; (b) lets someone print allergies without diagnoses. Recommend (b).

Designer's calls made above: both first in the order; non-active conditions shown under their own heading, capped at
15 in the PDF; per-condition choice not saved; no Settings entry; shared `problems.py` for the card and the summary.
