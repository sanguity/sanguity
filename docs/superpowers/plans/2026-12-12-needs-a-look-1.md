# Needs a look 1: Waiting for you as its own group, read-only (F3) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sources gets a group of its own, **Waiting for you**, drawn from one server list (`server/look.py`, `GET /api/profiles/{pid}/look` and `…/look/count`): imports to review, portals that need you, possibly the same result or payment, and dates that can't be right, each settled with routes that already exist; Add's count comes from the count route.

**Architecture:** `look.py` holds one small detector per kind. The record-derived ones (same results, same payments, dates) read the cached assembled records (`records.page`, as `routes_costs._oop` does) and are cached per (records revision, birth date, today); imports and portals are read fresh each time, as today's page reads them. `routes_look.py` serves the list and the count (editor). The page moves today's Waiting for you card out of All sources into a new script, `www/js/sources-waiting.js`, and adds the new sections; their buttons call `POST …/same` and `PUT …/costs/mark` unchanged. No schema step; no new write route.

**Tech Stack:** Python 3.12 / FastAPI / SQLite (server), plain JS with `el()` and `textContent` (www), unittest scripts, Playwright `tests/browser_check.py`.

**Spec:** `docs/superpowers/specs/2026-12-11-needs-a-look-design.md` (§5.1, §5.2, §8 slice 1), with `docs/superpowers/specs/2026-12-11-0.4.0-overview.md` §2 (F1, F3) and §4 (wave 0, item 4).

**Depends on:** demo-mode 1 (`server/route_policy.py`, its `DEMO` table and the exhaustive test against `test_security_refresh.ROUTES`). Land this slice after it; Task 3 adds this slice's two DEMO verdicts there.

## Drift: what the design cites against today's code (dev at 49d00b1d)

| Design says | Today | How this plan handles it |
|---|---|---|
| `www/sources.html:55`, a card | `#waiting` is `:53-57`, inside `#srcCols`' two columns (#1306) beside `#srcOverview` | Task 4 moves it out of `#srcCols` to a part of its own |
| `www/js/sources-overview.js:43-120` | Waiting for you is `:43-115` (`open` :48, `cancel` :60, `waitRow` :76, `FEW = 5` :96, `drawWaiting` :98); `cancel`'s focus is `:72-75` | Task 4 moves that code, unchanged, into `sources-waiting.js` |
| `groups.js:51`, add `{id: "waiting", …, part: "Overview"}` **first** | `sources:` is `:51`; `waiting` is a *part* of the `overview` group (`has: ["waiting", "srcOverview", "srcLatest"]`, `:52`) | Task 4 makes it a group. **Placed second, after All sources, with no `part`**: the first listed group is the page's default (`sidebar.js show`, `gs[0]`) and on a phone All sources is the hub that leads to every group (`app.css:2822`); "Overview" is the records tab's name, which #1273 kept off Sources |
| icon `inbox` | not in `www/icons/sprite.svg` (it holds only the icons the app uses, `tools/build_sprite.py ICONS`) | Task 4 adds it to `ICONS` and rebuilds the sprite |
| `nav.js:491` (Add's link), `:643-670` (`askWaiting`) | link `:506`; `waited` `:680`, `askWaiting` `:685` (jobs + connections), `waitingFor` `:695`; `sgWaiting` `:112` also drops previews with nothing in them (`sgNothing`, `:119`, #534), which the design doesn't mention | Task 2 ports `sgNothing` to `look.nothing`; Task 5 makes `askWaiting` one request. `sgWaiting`/`sgNothing` stay: `guide.js:162` uses them |
| `guide.js:166` | unchanged (`:166`, `sources.html?…#waiting`) | Opens the new group; no change |
| `routes_jobs.py:49` | unchanged | `look.imports` calls `jobs.recent(db, pid, state="preview")` as that route does (it also freshens the 5 latest, #490) |
| Same payment: `oop` `dup` with `marked` false is the open question | since #1193 (2026-11-29) `dup` is a payment counted once **on evidence**, and `twin` is the one with no evidence, counted twice until a person says (`oop._same_payments`); `marked` is true for **any** mark, an HSA tag too (#1410) | Task 1 lists both `twin` and `dup`, and asks the mark's own `same` field (`oop.marks`), not `marked` (owner question below) |
| `GET …/look` has no portals; the count includes them | connections come from `connections.for_profile` while `settings.connected_sources()` | Task 2 adds `"portals"` to the list (and to the counts) |
| events "not `upcoming`, not follow-ups" | upcoming appointments are the meta list `data["upcoming"]` and follow-ups their own table, never `data["events"]` | the dates detector reads `data["events"]` only; nothing to exclude |
| "Records cache `records.py:1045`" | `served` `:1177`, `page` `:1194`, `_entry` `:1097` | read `records.page(db, pid)` → `(json bytes, rev)` |
| `importers/__init__.py:140 ahead_of_today` | unchanged | its "after today + 1 day" rule is copied |
| `sources.html#waiting` for a viewer "says it's for owners and editors" | an address naming a group the role can't use shows All sources (`sidebar.js show`, `sources-page.js allowed`) | kept as today; the browser check pins it |
| "More than 20 … `FEW` pattern" | `FEW = 5` (#490: a dozen open pushed the ways in down, no longer a concern in a group of its own) | one `FEW = 20` per section |
| route_policy | `server/route_policy.py` doesn't exist yet | depends on demo-mode 1 |
| browser checks that find Waiting for you in All sources | `browser_check.py:23392, 23991, 24004-24007 (#513), 25404-25408, 25421, 25449-25459 (#490), 35628, 35817` | Task 6 updates each |

## Global Constraints

- No new write route and no schema step in this slice; actions use `POST /api/profiles/{pid}/same`, `DELETE …/same/{id}`, `PUT …/costs/mark`, `POST …/jobs/{id}/discard` unchanged.
- `GET …/look` and `…/look/count`: `need(db, s, pid, "editor")` (viewer 403, non-member 404, no session 401), as `jobs` is today.
- DEMO verdict for both: `HIDDEN` (demo-mode §5.3: "editor-only routes HIDDEN (look, …)").
- Each `ref` is a keyed hash (`security.pepper_mac`, 32 hex) of what identifies the item; a same-result item's `ref` is crossmatch's own (`POST …/same` takes it).
- One item per pair, per payment, per event, per (import, day) of lab results; never per result.
- Dates: `ahead` is day > today + 1 day; `before_birth` is day < birth date − 1 day, only with a birth date; `too_early` is day < `1900-01-01`. 1970-01-01 is never an item.
- Words: "Waiting for you", "Imports to review", "Possibly the same", "Dates that can't be right", "Portals", "Nothing is waiting for you."; lead "Imports and records Sanguity can't settle on its own. Nothing here changes until you choose." No medical wording ("wrong value", "suspicious").
- More than 20 items in a section: the first 20 and "Show N more".
- UI: `el()` and `textContent` only (`tests/test_firm_rules.py`); no raw colours or px sizes (`tests/test_css_tokens.py`); fits 375 px; axe clean.
- No Claude attribution in commits (project rule).

## Review Focus

- **A profile whose birth date is changed** after the list was cached: `before_birth` items must follow at once (the setting doesn't move the records revision). Cache key includes the birth date; Task 1 tests it.
- **An import with thousands of bad dates** (a placeholder 0001-01-01 on every row): the list stays bounded and the count stays true. Each section listed up to `LISTED = 500`, counts uncounted by the cap; Task 1 tests it.
- **A stale action** (the pair was decided in another tab, the payment marked on Costs): the server's 409/404 detail is said in the list's status line, the item stays, nothing else changes. Task 6's browser block.
- **A preview with nothing new in it** (#534): never counted, in the list or in Add's badge. `look.nothing`, Task 2 tests it.
- **Connected sources off**: no portal items and no connections request, whatever rows the table holds. Task 2 tests it.

---

### Task 1: `server/look.py`, the record-derived detectors

**Files:**
- Create: `server/look.py`
- Test: `tests/test_look.py`
- Modify: `.github/workflows/check.yml` (compile list `:89`; a step `python tests/test_look.py`, `if: matrix.shard == 3`, after "Same result from two sources" `:316-318`), `CONTRIBUTING.md` (the test list: `python tests/test_look.py           # Waiting for you: what's listed, counted, refused (needs-a-look)`)

**Interfaces:**
- Produces:
  - `LISTED = 500`
  - `ref(kind: str, *parts) -> str`: `sec.pepper_mac(b"sanguity look\x00" + "\x1e".join([kind, *map(str, parts)]).encode("utf-8")).hex()[:32]`
  - `same_results(data: dict) -> list[dict]`: from `data["possible"]`, each `{"ref": <its ref>, "kind": "result", "name", "a": {"label", "t", "value", "unit"}, "b": {…}}` (`label`: the import's `name` else `label`, from `data["imports"][str(imp)]`)
  - `same_payments(data: dict, said: dict) -> list[dict]`: `said` is `oop.marks(db, pid)`; each payment `p` of `data["oop"]["payments"]` with `p["twin"]` or `p["dup"]` not None and no `"same"` in `said.get(p["key"], {})`: `{"ref": ref("payment", key), "kind": "payment", "key", "amount", "payee", "d", "counted_once": dup is not None, "a": {"label", "src"}, "b": {"label", "src", "d"}}` (`b`: the payment its `dup`/`twin` names; `src` words from `oop.SRC_LABELS`; amount, payee, d from `data["outOfPocket"]["payments"][i]`)
  - `dates(data: dict, birth: str, today: datetime.date) -> list[dict]`: each `{"ref", "kind", "title", "t" (YYYY-MM-DD), "n", "why": "ahead"|"before_birth"|"too_early", "event": id|None, "imp": {"id", "label"}}`, oldest first
  - `records_part(db, pid, uid) -> dict` `{"rev", "same", "dates", "counts": {"same", "dates"}}`, cached

- [ ] **Step 1: Write the failing tests** in `tests/test_look.py` (setUp as `tests/test_costs.py`'s: a temp `SANGUITY_DATA`, an owner `robin`, a viewer `kim`, a stranger `lee`; imports made with `records.store` inside `dbm.transaction`). Record-derived ones:

```python
def test_a_possible_match_is_listed_by_its_own_ref(self):
    # two imports: Hemoglobin 718-7, 2025-03-04T09:45:00, 12.1 g/dL, and 121 g/L the same minute (crossmatch's rule)
    data = self.data()
    got = look.same_results(data)
    self.assertEqual([x["ref"] for x in got], [p["ref"] for p in data["possible"]])
    self.assertEqual(got[0]["kind"], "result")
    self.assertEqual({got[0]["a"]["label"], got[0]["b"]["label"]}, {"Lab file A", "Lab file B"})

def test_a_decided_pair_is_gone(self):   # after POST …/same {"ref", "same": false}
    ...
    self.assertEqual(look.records_part(db, self.pid, self.uid)["same"], [])

def test_payments_twin_and_dup_listed_until_a_same_mark(self):
    # twin: $40.00 to "Maple Grove", two "records" imports, Dec 2 and Dec 4 (no evidence: counted twice)
    # dup:  $25.00 to "Maple Grove", two imports, the same day (evidence: counted once)
    got = {x["amount"]: x for x in look.same_payments(data, {})}
    self.assertEqual((got[40.0]["counted_once"], got[25.0]["counted_once"]), (False, True))
    # an HSA tag alone is a mark but not an answer: still listed
    self.assertEqual(len(look.same_payments(data, {got[40.0]["key"]: {"hsa": "HSA"}})), 2)
    self.assertEqual(len(look.same_payments(data, {got[40.0]["key"]: {"same": False}})), 1)

def test_dates(self):
    today = date(2026, 12, 12)
    # events: 2026-12-13 (not), 2026-12-14 (ahead), 1900-01-01 (not), 0001-01-01 (too_early), 1970-01-01 (not),
    # 1979-12-30 with birth 1980-01-01 (before_birth), 1979-12-31 (not: one day's slack)
    # labs: one CSV import, 12 results on 2028-03-04 and 1 on 2026-01-05, and its lab day event on 2028-03-04
    got = look.dates(data, "1980-01-01", today)
    self.assertEqual([(x["t"], x["why"]) for x in got if x["kind"] != "lab"],
                     [("0001-01-01", "too_early"), ("1979-12-30", "before_birth"), ("2026-12-14", "ahead")])
    lab = [x for x in got if x["kind"] == "lab"]
    self.assertEqual([(x["t"], x["n"], x["why"]) for x in lab], [("2028-03-04", 12, "ahead")])
    self.assertIsNotNone(lab[0]["event"])                      # its lab day, to open
    self.assertNotIn("lab", {x["kind"] for x in got if x["event"] == lab[0]["event"] and x is not lab[0]})   # not twice
    self.assertNotIn("before_birth", {x["why"] for x in look.dates(data, "", today)})

def test_birth_date_change_reaches_a_cached_list(self):
    # records_part once with no birth date, then PUT …/person {"birthDate": "1980-01-01"}: the 1979 event is listed

def test_sections_are_bounded_counts_are_not(self):
    # 600 events dated 0001-01-01 in one import
    part = look.records_part(db, self.pid, self.uid)
    self.assertEqual((len(part["dates"]), part["counts"]["dates"]), (look.LISTED, 600))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `/opt/venv/bin/python3 tests/test_look.py`
Expected: FAIL, `ImportError: cannot import name 'look'`

- [ ] **Step 3: Implement the detectors in `server/look.py`**

A module docstring in the repo's style (what each kind is, where each decision is kept). Rules the tests leave open:
- `dates`: an event's day is `str(e["t"])[:10]` when it matches `\d{4}-\d{2}-\d{2}`, else skipped. Events of kind `lab` and `labitem` are not items of their own: results are, per (series `imp`, day) over each series' `pts` and `txt`, titled "Lab results", `event` the id of a `lab` event of that import on that day (else None). `why`: `too_early` first, then `before_birth`, then `ahead`. Event `ref`: `ref("date", edits.key_of(e))`; lab `ref`: `ref("date-lab", imp, day)`.
- `records_part`: `got = records.page(db, pid)`; `None` → empty lists; else `data = json.loads(got[0])`, birth from `person.of(settings.merged(db, pid, uid))["birthDate"]`, today `date.today()` (as `ahead_of_today`). Cache in a module dict under a lock, key `(got[1], birth, today.isoformat())`, at most `records.CACHED_PROFILES` profiles, as `records._entry` keeps its own. Lists cut to `LISTED`, counts from the whole.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `/opt/venv/bin/python3 tests/test_look.py`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add server/look.py tests/test_look.py .github/workflows/check.yml CONTRIBUTING.md
git commit -m "Waiting for you: look.py lists possibly the same results and payments, and dates that can't be right (needs-a-look 1)"
```

### Task 2: imports, portals, the whole list and its count

**Files:**
- Modify: `server/look.py`
- Test: `tests/test_look.py`

**Interfaces:**
- Consumes: Task 1's `records_part`, `ref`.
- Produces:
  - `nothing(job: dict) -> bool`: `sgNothing`'s rule (nav.js:119): `job["new"] is False and not job.get("stale") and not job.get("possible")` and none of `duplicates.events/results/other` and no `duplicates.watch` value > 0
  - `imports(db, pid) -> list[dict]`: `jobs.recent(db, pid, state="preview")` without `nothing` ones, each `{**job, "question": "review", "conn": {"id", "source"} | None}` (`conn`: a live connection whose `first_job` is the job, only while connected sources are on)
  - `portals(db, pid) -> list[dict]`: `[]` unless `settings.connected_sources()`; else each of `connections.for_profile(db, pid)` not `disconnected` and either `needs reconnect` or with a `warning`: `{"id", "source", "ended": state == "needs reconnect", "warning": warning text | None}`
  - `listing(db, pid, uid) -> dict`: `{"rev", "imports", "portals", "same", "dates", "counts": {"imports", "portals", "same", "dates", "total"}}`
  - `count(db, pid, uid) -> dict`: `{"total", "by": {"imports", "portals", "same", "dates"}}`, the same numbers as `listing`'s counts (Household will call this, F3)

- [ ] **Step 1: Write the failing tests**

```python
def test_nothing_is_sgNothing(self):
    self.assertTrue(look.nothing({"new": False, "stale": False, "possible": [], "duplicates": {"watch": {"steps": 0}}}))
    self.assertFalse(look.nothing({"new": None}))
    self.assertFalse(look.nothing({"new": False, "stale": True}))
    self.assertFalse(look.nothing({"new": False, "duplicates": {"results": 2}}))
    self.assertFalse(look.nothing({"new": False, "duplicates": {"watch": {"steps": 3}}}))

def test_previews_listed_and_counted(self):
    # two jobs inserted in state 'preview' (as test_jobs.test_previews_left_open_are_listed's rows), one whose sealed
    # summary is {"new": false, "stamp": jobs._stamp(db, pid)}: only the other is listed
    got = self.robin.get(f"/api/profiles/{self.pid}/look").json()
    self.assertEqual([j["id"] for j in got["imports"]], [self.open_job])
    self.assertEqual((got["imports"][0]["question"], got["imports"][0]["conn"]), ("review", None))

def test_portals_only_while_connected_sources_are_on(self):
    # a connections row in 'needs reconnect': with settings.connected_sources() patched False, portals == [] and the
    # count leaves it out; patched True, one {"ended": True}

def test_count_agrees_with_the_list(self):
    l = self.robin.get(f"/api/profiles/{self.pid}/look").json()
    c = self.robin.get(f"/api/profiles/{self.pid}/look/count").json()
    self.assertEqual(c["by"], {k: l["counts"][k] for k in ("imports", "portals", "same", "dates")})
    self.assertEqual(c["total"], sum(c["by"].values()))
```

(The two HTTP tests pass once Task 3's routes exist; write them here, run them after Task 3.)

- [ ] **Step 2: Run to verify they fail**

Run: `/opt/venv/bin/python3 tests/test_look.py`
Expected: FAIL, `AttributeError: module 'server.look' has no attribute 'nothing'`

- [ ] **Step 3: Implement `nothing`, `imports`, `portals`, `listing`, `count` in `server/look.py`**

`imports` and `portals` are read each time, never cached (jobs and connections change without the records revision). `connections.for_profile` is called once per `listing`, and only while connected sources are on.

- [ ] **Step 4: Run the non-HTTP tests to verify they pass**

Run: `/opt/venv/bin/python3 tests/test_look.py`
Expected: `test_nothing_is_sgNothing`, `test_portals_only_while_connected_sources_are_on` PASS; the HTTP ones still 404 until Task 3

- [ ] **Step 5: Commit**

```bash
git add server/look.py tests/test_look.py
git commit -m "Waiting for you: look.py lists imports to review and portals that need you, with one count (needs-a-look 1)"
```

### Task 3: the routes, their roles and their DEMO verdict

**Files:**
- Create: `server/routes_look.py`
- Modify: `server/main.py` (include the router after `routes_same`, `:2276`), `server/route_policy.py` (DEMO), `tests/test_security_refresh.py` (`ROUTES` after `:147`; `test_the_access_table`'s `E` list `:362`), `docs/security-review.md` (row `:80`), `docs/importers.md` (`:509`)
- Test: `tests/test_look.py`

**Interfaces:**
- Consumes: `look.listing(db, pid, uid)`, `look.count(db, pid, uid)`.
- Produces: `GET /api/profiles/{pid}/look` → `look.listing`; `GET /api/profiles/{pid}/look/count` → `look.count`; both `s=Depends(user)`, `need(db, s, pid, "editor")`.

- [ ] **Step 1: Write the failing tests**

```python
def test_roles(self):
    for path in ("/look", "/look/count"):
        url = f"/api/profiles/{self.pid}{path}"
        self.assertEqual(self.robin.get(url).status_code, 200)
        self.assertEqual(self.kim.get(url).status_code, 403)     # a viewer, as jobs
        self.assertEqual(self.lee.get(url).status_code, 404)     # not told it exists
        self.assertEqual(client().get(url).status_code, 401)
```

In `tests/test_security_refresh.py`: `("GET", "/api/profiles/{pid}/look"): (USER, "editor"), ("GET", "/api/profiles/{pid}/look/count"): (USER, "editor")`, and `p + "/look", p + "/look/count"` in the `E` list.

- [ ] **Step 2: Run to verify they fail**

Run: `/opt/venv/bin/python3 tests/test_look.py` and `/opt/venv/bin/python3 tests/test_security_refresh.py`
Expected: FAIL (404 for the routes; ROUTES names routes the app lacks)

- [ ] **Step 3: Implement `server/routes_look.py`**, its docstring listing both routes as `routes_same.py`'s does; include it in `main.py`. Add to `route_policy.DEMO`: `("GET", "/api/profiles/{pid}/look"): Verdict.HIDDEN, ("GET", "/api/profiles/{pid}/look/count"): Verdict.HIDDEN` (in the editor-only HIDDEN block demo-mode 1 made). `docs/security-review.md` `:80`: the row gains "Waiting for you (`GET …/look`, `…/look/count`, #1648)". `docs/importers.md` `:509`: "Sources' Waiting for you lists the previews left open this way" becomes "…lists them through `GET …/look` (look.py), with what else needs a look".

- [ ] **Step 4: Run the tests to verify they pass**

Run: `/opt/venv/bin/python3 tests/test_look.py`, `/opt/venv/bin/python3 tests/test_security_refresh.py`, and demo-mode 1's exhaustive DEMO test (the file it added, `tests/test_route_policy.py` in its plan)
Expected: PASS, all three

- [ ] **Step 5: Commit**

```bash
git add server/routes_look.py server/main.py server/route_policy.py tests/test_look.py tests/test_security_refresh.py docs/security-review.md docs/importers.md
git commit -m "Waiting for you: GET look and look/count, owners and editors, hidden in the demo (needs-a-look 1)"
```

### Task 4: Waiting for you, a group of its own on Sources

**Files:**
- Create: `www/js/sources-waiting.js`
- Modify: `www/js/groups.js:52` (the two groups), `www/sources.html` (`:47-58` the part; the script after `sources-overview.js`, `:241`), `www/js/sources-overview.js` (remove `:43-115` and the jobs request in `load`, `:217-230`; the sentence `:190-210`), `www/js/sidebar.js:189-190` (a link in the sentence), `www/js/palette.js` (its returned object), `www/css/app.css` (by `:2743-2752`), `tools/build_sprite.py` (`ICONS`) and `www/icons/sprite.svg`, `www/sw.js` (`SHELL` v29 → v30; `js/sources-waiting.js` in `FILES`), `README.md:118-119`, `CHANGELOG.md` (`[Unreleased]`, `### Changed`)
- Test: browser checks in Task 6

**Interfaces:**
- Consumes: `GET …/look` (Task 2's `listing` shape), `SgSources.{ready, pid, canEdit}`, `SgNav.waited(pid, n)`, `sanguityImport.{follow, fresh}`, `toast`, `ask`, `sayIn`, `emptyState`, `fmtD`, `dayTs`.
- Produces:
  - group `{id: "waiting", title: "Waiting for you", icon: "inbox", has: ["waiting"], needs: "editor", words: "waiting for you review cancel import fix sign in again needs a look possibly the same duplicate result payment counted once dates can't be right"}`, listed right after `overview`, whose `has` becomes `["srcOverview", "srcLatest"]` and whose words lose "waiting for you review"
  - markup: `<div id="waiting" hidden>` holding `<p class="hint">` (the lead), `<p id="lookMsg">` (status), and one `<section class="card">` per section: `#lookImports` (h2 "Imports to review", `ul#srcWait.src-wait`, `div#srcReview`), `#lookPortals` ("Portals"), `#lookSame` ("Possibly the same"), `#lookDates` ("Dates that can't be right"); `#lookNone`, an `emptyState("Nothing is waiting for you.")`. Each h2 is "<title> (<n>)"; a section with none is hidden
  - `SgPalette.openEvent(id)`: palette.js's `openEv`, added to its returned object
  - sidebar: a sentence part `{href, text}` drawn as `el("a", {href, text})`

- [ ] **Step 1: Rebuild the sprite with `inbox`**

Add `"inbox",                 # Sources' Waiting for you (needs-a-look)` to `tools/build_sprite.py`'s `ICONS`, then:
Run: `mkdir -p /tmp/lucide && cd /tmp/lucide && npm pack lucide-static@1.67.0 --ignore-scripts && tar -xzf lucide-static-1.67.0.tgz && cd - && python3 -I tools/build_sprite.py /tmp/lucide/package`
Expected: `git diff --stat www/icons/sprite.svg` shows one symbol added, `id="i-inbox"`

- [ ] **Step 2: Move the card and write `sources-waiting.js`**

`open`, `cancel`, `waitRow`, `drawWaiting` and "Show N more" move from sources-overview.js as they are (the portal rows now from `look.portals`, `{id, source, ended, warning}`, into `#lookPortals`, their links `#conn-<id>` as today). New in it:
- `load()`: `GET profiles/{pid}/look` when the group is shown (`sources:group` detail `"waiting"`), when the profile changes, and on `sg:imports` while `#waiting` isn't `grp-off`; a sequence number drops a late answer for another profile (sources-overview's `seq`); then `SgNav.waited(pid, counts.total)`.
- One `FEW = 20` for every section, with today's "Show N more" (focus on the first of the rest).
- Same result row: "<name> <a.value> <a.unit>, <fmtD(a.t)> · from "<a.label>" and from "<b.label>"", buttons **Same result** / **Not the same**, each `aria-label` "<button>: <name>, <date>"; `POST profiles/{pid}/same {ref, same}` → `toast("Linked: shown once now." | "Noted: not the same; not asked again.", {action: "Undo", onAction: () => DELETE …/same/{id}})`.
- Payment row: "Payment <amount> to <payee>, <date> · <a.src> and <b.src>" plus " (counted once)" when `counted_once`; buttons **Same payment** / **Two payments** → `PUT profiles/{pid}/costs/mark {payment: key, same: true|false}`, Undo `{payment: key, same: "auto"}`.
- Date row: "<title>, <date> · <n> results, from "<label>" · after today | before the birth date | before 1900"; button **Open** (`aria-label` "Open: <title>, <date>") when `event` is set, calling `SgPalette.openEvent(event)`.
- After an action: the list is read again; focus on the same section's next item's first button, else its h2, else `#groupTitle` (cancel's rule today). A refusal: the server's `detail` said in `#lookMsg` (`sayIn(…, true)`), the item kept.

- [ ] **Step 3: All sources without the card**

sources-overview.js's `load` asks `profiles/{pid}/look/count` (editors only, `.catch(() => null)`) in place of `jobs?state=preview`, gives `SgNav.waited(pid, count.total)`, and its sentence ends with `{href: "#waiting", text: "<n> thing(s) is/are waiting for you."}` when `total`, else "Nothing is waiting for you." (its warnings for portals and its "last brought" words as today).

- [ ] **Step 4: Check the firm rules, tokens and the service worker's list**

Run: `/opt/venv/bin/python3 tests/test_firm_rules.py && /opt/venv/bin/python3 tests/test_css_tokens.py && /opt/venv/bin/python3 tests/test_pwa.py && /opt/venv/bin/python3 tests/test_browser_parts.py`
Expected: PASS, all four

- [ ] **Step 5: README and CHANGELOG**

README `:118-119`: "an overview of every way records reach the profile…" gains "; **Waiting for you**, what Sanguity can't settle on its own (imports to review, possibly the same result or payment, dates that can't be right), for owners and editors". CHANGELOG `[Unreleased]` → `### Changed`: "Sources: Waiting for you is a group of its own, and lists results and payments that may be the same and dates that can't be right (after today, before the birth date, before 1900), each settled there; Add's count counts them too."

- [ ] **Step 6: Commit**

```bash
git add www/js/sources-waiting.js www/js/groups.js www/sources.html www/js/sources-overview.js www/js/sidebar.js www/js/palette.js www/css/app.css tools/build_sprite.py www/icons/sprite.svg www/sw.js README.md CHANGELOG.md
git commit -m "Sources: Waiting for you is a group of its own, with possibly the same results and payments and dates that can't be right (needs-a-look 1)"
```

### Task 5: Add's count from the count route

**Files:**
- Modify: `www/js/nav.js:673-700` (the comment and `askWaiting`)

**Interfaces:**
- Consumes: `GET …/look/count` → `{total}`.
- Produces: `askWaiting` makes one request, `api(\`profiles/${p.id}/look/count\`, polled ? background() : {})`, and calls `waited(p.id, j.total)`; no connections request and no `meRead` there any more. `sgWaiting` and `sgNothing` (`:112-121`) stay for guide.js; their comment says so.

- [ ] **Step 1: Change `askWaiting` and its comment**
- [ ] **Step 2: Run the static checks**

Run: `/opt/venv/bin/python3 tests/test_firm_rules.py && /opt/venv/bin/python3 tests/test_browser_parts.py`
Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add www/js/nav.js
git commit -m "Add's Waiting for you counts what the count route says: one request (needs-a-look 1)"
```

### Task 6: browser checks

**Files:**
- Modify: `tests/browser_check.py` (part `pages`, and the two `pages-5` checks)

**Interfaces:**
- Consumes: Tasks 4 and 5's ids and words.

- [ ] **Step 1: Point the existing checks at the new group**
  - `:23392`: `a[href='#overview']` → `js("SgSources.show('waiting')")`.
  - `:23991`: `SgSources.show('overview')` → `'waiting'`; `:24004-24007` (#513): All sources isn't shown during the review now: after the save and after the Undo, `SgSources.show('overview')` and wait for the hub's count; the check's words "without the Overview shown again" become "once All sources is shown again".
  - `:25404-25408` and `:25421`: Add's count compared with `fetch('api/profiles/2/look/count').then(r => r.json()).then(j => j.total)`, not with the rows of `#srcWait` (profile 2 may hold other items).
  - `:25445-25459` (#490): `range(22)` rows; `data-group=waiting`; expect `[20, f"Show {n490 - 20} more"]` and focus on `[20]`; the check says "the latest 20".
  - `:35628` and `:35817`: `data-group=waiting` for `#srcWait` and `#waiting`; then `data-group=overview` before reading `#srcOverview` and `#srcList`.

- [ ] **Step 2: Add the slice's block after #490's** (`# (needs-a-look 1) Waiting for you as a group of its own`), in a profile of its own made through the app as #497's is, with records brought through the app only:
  - upload a lab CSV holding `03/04/2025,Hemoglobin,121,g/L` and `03/04/2028,Glucose,99,mg/dL` and save it; type in Hemoglobin 12.1 g/dL on 2025-03-04 (Type records in's route) and save it;
  - `sources.html?profile=<pid>#waiting`: the sidebar marks Waiting for you, second after All sources; sections "Possibly the same (1)" and "Dates that can't be right (1)", the date row saying "after today" and "1 result";
  - **Same result** (by keyboard): the row goes, the toast says "Linked", focus on the next item's first button or the section's h2; the toast's **Undo** brings the row back;
  - a stale ref: decide the pair through `fetch('api/profiles/<pid>/same', …)` first, then press **Not the same** in the list: `#lookMsg` says "Reload the page", the row stays;
  - **Open** on the date row lands on the records page with that event's drawer open;
  - Add's count equals `look/count`'s total; All sources' sentence has the link "… waiting for you." to `#waiting`;
  - a viewer (`USER2` on profile 1) at `sources.html?profile=1#waiting`: All sources shown, no Waiting for you in the sidebar, `look` answers 403;
  - nothing waiting: "Nothing is waiting for you." and Add's link hidden (`data-none`);
  - at 375 px: `phone_fits(page, "Waiting for you")`, each row's buttons under its words; `axe_check(page, "Waiting for you")` in light and dark.

- [ ] **Step 3: Run the part (the lead's run, on the combined branch)**

Run: `/opt/venv/bin/python3 tests/browser_check.py --part pages` (and `--part pages-5` for the two connected-source checks)
Expected: no FAIL lines

- [ ] **Step 4: Commit**

```bash
git add tests/browser_check.py
git commit -m "browser check: Waiting for you as its own group, its sections and actions, a viewer, 375 px and axe (needs-a-look 1)"
```

## Owner's decision

**Owner's decision (2026-12-12): list both `dup` and `twin`, each labelled, as recommended.** The question as it was put:

**Payments already counted once (`dup`, on evidence since #1193): list them in Waiting for you, or only the undecided ones (`twin`, counted twice until someone says)?** The design (written before it noticed `twin`) lists `dup`s; `twin`s are the real open questions. Listing `dup`s lets a person confirm or undo Sanguity's own judgement, at the cost of items that change nothing when confirmed. **Recommended: list both, as the plan does** (each says "counted once" or not, so it reads as a check, not an alarm); if the owner says `twin` only, Task 1's `same_payments` drops the `dup` branch and its test line.
