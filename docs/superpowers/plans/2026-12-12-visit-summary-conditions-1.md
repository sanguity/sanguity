# Visit summary conditions, slice 1: problems.py Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One module, `server/problems.py`, reads the records' problem list for both the emergency card and (in slice
2) the visit summary: allergies as the card reads them today plus criticality and source, and a new `conditions()`
that keeps every condition the records list with its status as recorded.

**Architecture:** `emergency._allergies` and its constants move to `problems.py` unchanged in what they decide;
`problems.conditions()` is new. `emergency.py` imports `problems`; `problems.py` imports nothing from `server`, so
`summary.py` can import it in slice 2 without a cycle (`emergency` already imports `summary`). No route, page, schema
or stored data changes in this slice.

**Tech Stack:** Python 3.12 standard library (`re`); tests are plain `unittest` scripts.

**Spec:** `docs/superpowers/specs/2026-12-11-visit-summary-conditions-design.md` (§5.1 `problems.py`, §7, §8 slice 1),
with `docs/superpowers/specs/2026-12-11-0.4.0-overview.md` §2 F8 and §4 (wave 0, item 6).

## Global Constraints

- Firm rule: "Not medical advice": status printed as the record words it; no label invented, no judgement of a condition.
- Fictional data only in tests.
- `problems.py` imports only the standard library (it sits under `summary.py` and `emergency.py`).
- Tests are plain scripts, one file per process: `/opt/venv/bin/python3 tests/test_emergency.py` (a class or test
  name after it runs just that). No new test file (a new one needs `check.yml`'s compile step and a shard); the new
  tests go in `tests/test_emergency.py`, which CI already runs (shard 3).
- No full suites, no browser_check in this slice (no page changes).
- Commits carry no Co-Authored-By trailer (project rule).
- One PR for this slice, `--base dev`.

## Drift from the design (checked against dev at 52c9ff29, 2026-12-12)

| Design says | Today | Plan |
|---|---|---|
| `server/emergency.py:119-147` `_allergies`, `_problems` | Same place: `_allergies` 119-138, `_problems` 141-147; constants `NKA_CODES`, `_NKA`, `_ENDED` at 38-40, used only by `_allergies`; callers only `suggestions()` (209, 223) and `tests/test_emergency.py:136-143` | Moved as described (Task 1) |
| `allergies(data) -> (rows, nka)` | Slice 2 prints "No known allergies (as recorded by <source>)", but `(rows, nka)` carries no source for the NKA record | Returns `(rows, nka, nka_src)` (Task 1) |
| "existing tests move" (§7) vs "emergency tests pass unchanged" (§8) | `test_allergies` calls `emergency._allergies` directly | It moves into a new `Problems` class in the same file, its assertions kept, the call and the tuple's third item changed; every other emergency test unchanged |
| `emergency._problems` = active rows of `conditions()`, "same result as today" | Not the same: today only status exactly "active" is suggested, and any active record keeps a name; `conditions()` also counts Recurrence, Relapse and no status as current, and lets the newest record's status win (an older Active record with a newer Resolved one is no longer current) | Owner question (below). Plan follows the design's intent, one reading for card and summary (Task 3, isolated so it can be dropped) |
| "an empty status counts as current, as the Overview treats it" (`www/js/overview.js:461-499`) | Now 468-504; the Overview sorts only "active" first, a row with no status goes with the rest (with no pill) | Keep the designer's call for `conditions()` (no status = current), noted in its docstring; the Overview is not changed here |
| `overview.js` allergies filter | Same as `_ENDED` (resolved, inactive, refuted, entered in error) | Unchanged |
| Importers | FHIR drops entered-in-error/refuted Conditions by verificationStatus and writes clinicalStatus through `cap()` ("Entered in error", "Remission", "Recurrence"); C-CDA's status may be `None` (unknown statusCode); typed problems default "Active"; Carespace takes the table's words | `conditions()` normalises case, whitespace and hyphens before comparing, and takes `None` as "" (Review Focus) |
| For slice 2 (not handled here) | `summary.py` lines still hold (SECTIONS 54-56, `sections()` 81, `options()` 450, `build()` 468, `render()` 948, `MAX_PAGES` 64); `routes_summary` activity entry is now 99-108 and also logs a questions count; `summary.js` `chosen()` 17-19, left-out text 211; `sections()` has 18 ids and `Options.sections` is `max_length=20`, so two more is exactly the cap; the demo has two problems and **no allergy** | Slice 2's plan: raise the `sections` bound, add a demo allergy. visit-prep only swaps `questions` for `prep` and does not touch `problems.py` |

**Owner's decision (2026-12-12): yes, the card's suggestions follow `conditions()`; Task 3 is in.** The question was: should the emergency card's condition suggestions follow `conditions()` (Recurrence, Relapse and
no status count as current; the newest record's status wins)? Recommended: yes; a relapse is the case an emergency
card most needs, and suggestions never change a saved card. If no, skip Task 3 and in Task 1 also move `_problems`
verbatim to `problems.active_problems(data)`.

## Review Focus

- Status words in other shapes ("ENTERED IN ERROR", "Entered-in-error", " active ", `None`, a number): compared after
  normalising, never crash; `None` reads as "" (current). Test in Task 2.
- Malformed rows (`problems` missing or `None`, a non-dict entry, a name of only spaces, an allergy row in the list):
  skipped, never raised. Test in Task 2.
- The same condition from two sources spelled with other case or spacing ("Type 2 diabetes", "type 2  diabetes"): one
  row, the first spelling, both sources. Test in Task 2.
- Dates of mixed precision ("2015", "2015-04", "2015-04-02") and undated rows: `since` is the earliest given; the
  status of a dated record beats an undated one's. Test in Task 2.
- Two records with the same newest date and different statuses: the current one wins, so a condition one source still
  calls current is never shown as not active. Test in Task 2.

---

### Task 1: `problems.allergies()` moved out of emergency.py

**Files:**
- Create: `server/problems.py`
- Modify: `server/emergency.py:36-40` (constants out), `:119-138` (`_allergies` out), `:209-213` (caller)
- Test: `tests/test_emergency.py:136-143` (moves into a new class `Problems`)

**Interfaces:**
- Produces: `problems.allergies(data: dict | None) -> tuple[list[dict], str, str]`: rows
  `{"name": str, "reactions": list[str], "severity": str, "criticality": str, "date": "YYYY-MM-DD" | "", "src": str}`
  sorted by name case-folded; the NKA record's words (or "No known allergies" for a coded one) or ""; that record's
  `src` or "". Constants `NKA_CODES`, `_NKA`, `_ENDED` live here now.

- [ ] **Step 1: Write the failing test.** Add `class Problems(unittest.TestCase)` after `Rules`; move `test_allergies`
  into it, calling `problems.allergies` (import `problems` with the other `server` modules), and extend:

```python
def test_allergies(self):
    allergies, nka, nka_src = problems.allergies(DATA)
    self.assertEqual([(a["name"], a["reactions"], a["severity"]) for a in allergies], [("Penicillin", ["Hives", "Wheezing"], "Severe")],
                     "one per substance, its reactions together; a resolved one left out")
    self.assertEqual((nka, nka_src), ("", ""))
    none = {"problems": [{**ALLERGY, "name": "Allergy: No known allergies", "substance": "No known allergies", "code": "716186003"}]}
    self.assertEqual(problems.allergies(none), ([], "No known allergies", "Maple Street Clinic"), "a record that says so, in its words, and who")
    self.assertEqual(problems.allergies({"problems": [{**ALLERGY, "name": "Allergy: NKDA", "substance": "NKDA"}]}), ([], "NKDA", "Maple Street Clinic"))

def test_allergies_criticality_and_newest_source(self):
    rows, _, _ = problems.allergies({"problems": [
        {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2016-01-01", "src": "Clinic A"},
        {**ALLERGY, "name": "Allergy: peanut", "substance": "peanut", "date": "2021-05-05", "src": "Clinic B", "criticality": "High"},
        {**ALLERGY, "name": "Allergy: Peanut", "substance": "Peanut", "date": "2019-01-01", "src": "Clinic C", "criticality": "Low"}]})
    self.assertEqual([(r["name"], r["criticality"], r["src"], r["date"]) for r in rows], [("Peanut", "High", "Clinic B", "2021-05-05")],
                     "merged; the first criticality given, as severity; the newest record's source")
```

- [ ] **Step 2: Run it to see it fail.** `/opt/venv/bin/python3 tests/test_emergency.py Problems` → ImportError
  (`cannot import name 'problems'`).

- [ ] **Step 3: Implement.** Create `server/problems.py` with a module docstring (what it reads, who uses it: the
  emergency card's suggestions, the visit summary), its own `_text(v)` (as emergency's), the three constants moved
  verbatim, and `allergies(data)`: `_allergies`'s body with two keys added per row: `criticality` first non-empty in
  record order (as `severity`), `src` the source of the newest-dated record (strictly newer replaces; an empty one is
  filled by the first non-empty); the NKA's `src` taken from the record whose words become `nka`. In `emergency.py`:
  delete the constants and `_allergies`, add `problems` to the `from . import` line, and in `suggestions()` unpack
  `allergies, nka, _ = problems.allergies(data)`. `re` stays imported there (the blood-type patterns use it).

- [ ] **Step 4: Run the file.** `/opt/venv/bin/python3 tests/test_emergency.py` → OK, every test (the card's
  suggestions still "Penicillin (Hives, Wheezing), severe").

- [ ] **Step 5: Commit.**

```bash
git add server/problems.py server/emergency.py tests/test_emergency.py
git commit -m "problems.py: the emergency card's allergy reading moved out, with criticality and the source kept (#1373)"
```

### Task 2: `problems.conditions()`

**Files:**
- Modify: `server/problems.py`
- Test: `tests/test_emergency.py` (class `Problems`)

**Interfaces:**
- Consumes: `problems._text` (Task 1).
- Produces: `problems.conditions(data: dict | None) -> list[dict]`, each
  `{"name": str, "status": str (as recorded, "" when none), "since": str (date as given: YYYY, YYYY-MM or YYYY-MM-DD, or ""),
  "source": str (sources joined ", "), "active": bool}`, active rows first, then by name case-folded. Slice 2's
  `summary.build()` splits on `active`; Task 3's card filters on it.

- [ ] **Step 1: Write the failing tests** in `Problems`, with a module-level `COND = {"type": "Diagnosis"}` beside `ALLERGY`:

```python
def test_conditions(self):
    got = problems.conditions({"problems": [
        {**COND, "name": "Hodgkin lymphoma", "status": "Active", "date": "2015-04-02", "src": "Clinic A"},
        {**COND, "name": "hodgkin  lymphoma", "status": "In remission", "date": "2019-06-01", "src": "Clinic B"},
        {**COND, "name": "Hypothyroidism", "status": None, "date": "2018", "src": "Clinic A"},
        {**COND, "name": "Asthma", "status": "Recurrence", "src": "Clinic A"},
        {**COND, "name": "Gout", "status": "Entered-in-error", "src": "Clinic A"},
        {**COND, "name": "Lupus", "status": "REFUTED", "src": "Clinic A"},
        {**ALLERGY, "name": "Allergy: Latex", "substance": "Latex"},
        "not a row", {**COND, "name": "   ", "status": "Active"}]})
    self.assertEqual([(c["name"], c["status"], c["since"], c["source"], c["active"]) for c in got], [
        ("Asthma", "Recurrence", "", "Clinic A", True),
        ("Hypothyroidism", "", "2018", "Clinic A", True),
        ("Hodgkin lymphoma", "In remission", "2015-04-02", "Clinic A, Clinic B", False)],
        "merged by name; the newest record's status; since the earliest; entered in error, refuted, allergies and junk out; current first")

def test_conditions_status_ties_and_dates(self):
    got = problems.conditions({"problems": [
        {**COND, "name": "Anemia", "status": "Resolved", "date": "2020-01-01", "src": "Clinic A"},
        {**COND, "name": "Anemia", "status": " active ", "date": "2020-01-01", "src": "clinic a"},
        {**COND, "name": "Migraine", "status": "Active", "src": "Clinic A"},
        {**COND, "name": "Migraine", "status": "Resolved", "date": "2010", "src": "Clinic B"}]})
    self.assertEqual([(c["name"], c["active"], c["source"]) for c in got], [("Anemia", True, "Clinic A"), ("Migraine", False, "Clinic A, Clinic B")],
                     "a tie goes to the current status; a dated record beats an undated one; a source once, case aside")
    self.assertEqual(problems.conditions(None), [])
    self.assertEqual(problems.conditions({"problems": None}), [])
```

- [ ] **Step 2: Run to see them fail.** `/opt/venv/bin/python3 tests/test_emergency.py Problems` →
  `AttributeError: module 'server.problems' has no attribute 'conditions'`.

- [ ] **Step 3: Implement `conditions(data)`** in `server/problems.py`. Values pinned by the spec and Review Focus:
  rows are dicts whose `type` isn't "Allergy" and whose `_text(name)` isn't empty; a status is compared as
  `_text(status).replace("-", " ").casefold()`; left out when that is `entered in error` or `refuted`; current
  (`active`) when it is one of `active`, `recurrence`, `relapse` or `""`; merged by `_text(name).casefold()`, the
  first spelling kept; `status` is the `_text` of the winning record's status, the winner being the greatest `date`
  string (`str(date or "")[:10]`; "" loses to any date), a tie going to a current status, else the first seen;
  `since` the smallest non-empty date; `source` the distinct non-empty `src` values (case-folded for the check, first
  spelling kept) in order seen, joined ", ". Docstring says: an empty status counts as current (designer's call), and
  the words are the record's.

- [ ] **Step 4: Run the file.** `/opt/venv/bin/python3 tests/test_emergency.py` → OK.

- [ ] **Step 5: Commit.**

```bash
git add server/problems.py tests/test_emergency.py
git commit -m "problems.conditions: every condition the records list, merged by name, the newest status as recorded (#1373)"
```

### Task 3: the emergency card suggests the current conditions (the owner said yes, 2026-12-12)

**Files:**
- Modify: `server/emergency.py:141-147` (`_problems` removed), `:223-224` (caller), module docstring line "the active
  problems as conditions"
- Modify: `tests/test_emergency.py` module docstring ("the active problems" → "the current conditions") and a new test
  in `Problems`
- Modify: `CHANGELOG.md` `## [Unreleased]`

**Interfaces:**
- Consumes: `problems.conditions(data)` (Task 2).

- [ ] **Step 1: Write the failing test** in `Problems`:

```python
def test_card_suggests_the_current_conditions(self):
    data = {"problems": [{**COND, "name": "Hodgkin lymphoma", "status": "Relapse", "date": "2024-02-01"},
                         {**COND, "name": "Hypothyroidism", "status": ""},
                         {**COND, "name": "Asthma", "status": "Active", "date": "2010-06-01"},
                         {**COND, "name": "Asthma", "status": "Resolved", "date": "2022-03-01"}]}
    self.assertEqual(emergency.condition_lines(data), ["Hodgkin lymphoma", "Hypothyroidism"],
                     "relapse and no status are current; asthma resolved since")
    self.assertEqual(emergency.condition_lines(DATA), ["Asthma"], "the card's fixture as before")
```

- [ ] **Step 2: Run to see it fail.** `/opt/venv/bin/python3 tests/test_emergency.py Problems.test_card_suggests_the_current_conditions`
  → `AttributeError: ... 'condition_lines'`.

- [ ] **Step 3: Implement `emergency.condition_lines(data) -> list[str]`**: the names of `problems.conditions(data)`
  rows with `active` true, in its order. Delete `_problems`; `suggestions()` loops over `condition_lines(data)`.
  Module docstring: "the current conditions (problems.conditions: active, recurrence, relapse or no status, the newest
  record's status)". CHANGELOG `[Unreleased]` gets `### Changed` with: "Emergency card: the conditions it suggests
  now include those the records call a recurrence or relapse, or give no status, and leave out one a newer record
  says has resolved (#1373)."

- [ ] **Step 4: Run.** `/opt/venv/bin/python3 tests/test_emergency.py` → OK;
  `python3 .github/scripts/changelog.py check` → no error.

- [ ] **Step 5: Commit.**

```bash
git add server/emergency.py tests/test_emergency.py CHANGELOG.md
git commit -m "Emergency card: conditions suggested as the visit summary will read them (problems.conditions, #1373)"
```

### Slice done when

`tests/test_emergency.py` passes with every pre-existing test except the moved `test_allergies` unchanged, the new
`Problems` tests pass, `python -m py_compile server/problems.py` is clean, and `grep -n "_allergies\|_problems\|NKA_CODES" server/emergency.py`
finds nothing. Then proofmark's gates (`proofmark:gates`) and the post-mortem, per the project's rules.
