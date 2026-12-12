# Diagnostic report, slice 1: typed fields, `check`, `SETTINGS_IN`/`SETTINGS_OUT`, the server report — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `GET /api/diagnostic` returns, to anyone signed in, a report built only from typed fields (bools, whole numbers, versions, days, sizes, words from fixed lists), checked before it leaves the server, and every install setting is classified in `SETTINGS_IN` or `SETTINGS_OUT` so a setting added later fails a test until it is (overview F6).

**Architecture:** One new module, `server/diagnostic.py`: the field list (`FIELDS`, by section), the fixed lists the counts are keyed by, the settings classification, `check(report)` and `build(db, s)`. One new router, `server/routes_diagnostic.py`, with the single route, which builds, checks, logs an account activity entry `diagnostic` and answers. No page, no error ring, no words in the README (slices 2-4), no schema step.

**Tech Stack:** Python 3.12 standard library, FastAPI, `unittest` scripts with `fastapi.testclient.TestClient`.

**Spec:** `docs/superpowers/specs/2026-12-11-diagnostic-report-design.md` (§3, §5.1, §5.3, §6, §7 "Unit", §8 slice 1, "Fields other 0.4.0 designs add"); `docs/superpowers/specs/2026-12-11-0.4.0-overview.md` §2 F1 and F6, §4 Wave 0 item 3.

## Precondition

Overview §4 lands demo-mode 1 (`server/route_policy.py`) before this slice. Check `test -f server/route_policy.py`. If present, Task 5 gives the new route its DEMO verdict (F1). If absent, do everything else and tell the lead that the route still needs its DEMO verdict when demo-mode 1 lands.

## Drift from the design (checked against `dev` at 52c9ff29 on 2026-12-12, after 0.3.1-0.3.7)

| Design says | Today | Handling |
|---|---|---|
| `general.version()` :163, `about()` :172, `/api/me` main.py:1080, `outside.switches()` :475, `backup_jobs.late/status` :181-186 | :207 (now also returns `label`, e.g. "0.3.7-dev (abc1234)"), :222, :1147, :511, :182/:187. `QuietTracebacks` still main.py:30; `Setting` still settings.py:46 | Line numbers only. `label` is never reported (it holds a commit hash); a checkout reports `checkout` |
| `importers.NAMES`, the importers' fixed names | Doesn't exist; names come from `importers.importers()` at run time | `diagnostic.IMPORT_FORMATS`, a fixed tuple in code; a test fails when an importer's `NAME`, `records.FORMAT` or `routes_manual.NAME` is missing from it |
| "the fixed list of event kinds" | No constant in code; the list is docs/importers.md's `k` row (16 kinds) | `diagnostic.EVENT_KINDS` copies that row; unknown → `other` |
| Install-setting kinds: toggle, number, choice (safe); text, url, origins, hosts (not) | Also `choices` (`sync.attachTypes`) and `languages` (`ocr.languages`). Restart kinds (`server_settings.DEFS`): number, choice, text, path, zone; no bool | `choices`, `languages`, `path`, `zone` are OUT; the safe kinds are install {toggle, number, choice} and restart {number, choice} |
| "Any install setting added since must be classified" | None added since 0.3.0: 33 install settings + 31 restart settings, the same keys at v0.3.0 and at HEAD | All 64 are classified by name in Task 2, each OUT with its reason |
| Route gate `any_user` "after the must-change-password and 2FA gates" | Those gates are `main.user` (`settled` + two-factor); `any_user` has neither | The route uses `Depends(user)`; `ROUTES` lists it `USER` |
| Field types bool, int, version, enum, size | The report's own day (§5.1 Sanguity) and the device pixel ratio "rounded to 0.25" (This browser) fit none | Two more types: `day` and `quarter` |
| `version`: `^\d+\.\d+(\.\d+)?$|^checkout$` | Release candidates are tagged (`v0.2.0-rc.1`) and the image takes the tag's version; `SANGUITY_IMAGE_VERSION` is whatever a build passed | Also `-rc.N`; a version matching neither becomes `unknown` (never the raw string) |
| "offline records on for this account (bool)" | The offline copy is per device, kept by the page (`www/js/offline.js`); the server can't know | Not in this slice: slice 2's browser part reads it |
| "per format, whether a payments-file choice is remembered (#1164)" | #1164's formats aren't built | Not in this slice: finance's slice adds them (design's "Fields other 0.4.0 designs add") |
| Outside connections lists each kind's switch, update check on, text-recognition downloads on; Sanguity lists connected sources | Those are install toggles (`outside.*`, `updates.check`, `ocr.downloads`, `experimental.connectedSources`) | Each setting is reported once: toggles in the Settings section; `experimental.connectedSources` as `sanguity.connected_sources` (everyone sees it, as in `/api/me`) and so OUT. Sections hold only facts derived from settings that can't be shown (addresses → counts and bools) |
| `check()` "rejects a string field with spaces" | Fixed-list words have spaces ("needs reconnect", "not an admin") | The test uses `version` and `size` fields for this |
| Canary: no "http" in the report | The proxy scheme's fixed list is `http`/`socks5` | The test asserts no `://` |
| "share links active" | Counted only inside `share_links.create` (:199) | `share_links.working(db, pid) -> int`, used by both |
| Admins get This server | `main.admin` refuses an admin without a second factor on a multi-account install | Such an admin gets `role: admin, second factor needed` and no admin sections, as for a non-admin |

## Global Constraints

- A report value is only: `bool`; `int` ≥ 0 (never a bool); `version` (`^\d+\.\d+(\.\d+)?(-rc\.\d+)?$` or `checkout` or `unknown`); `day` (`YYYY-MM-DD`, a real date); `size` (`^\d{2,5}x\d{2,5}$`); `quarter` (a number > 0 and ≤ 16, a multiple of 0.25, not a bool); or a word from the field's fixed tuple in code.
- `check()` runs on every report before it's returned. An `Invalid` error names the section and field, never the value.
- No profile's name, id or uid, no username, address, path, host, time zone or IP reaches a report. A count that points at a condition is never made: nothing about cycle records or cycle tracking, condition presets, key labs, home tiles, milestones, targets or ranges.
- The profiles part lists only profiles the caller has a membership on, admins included, in a random order (`random.SystemRandom().shuffle`).
- Non-admins (and admins who still need a second factor) get only `sanguity`, `server: {"role": ...}` and `profiles`.
- Standard library only; no outside request; no schema step.
- Tests: plain `python3 tests/test_x.py` unittest scripts, fictional data only. The new `tests/test_diagnostic.py` goes into the `Python files compile` step and as its own step `if: matrix.shard == 3` in `.github/workflows/check.yml`, and into CONTRIBUTING.md's test list.
- Commits: no Co-Authored-By trailer or other Claude attribution (project rule). Run no full suites and no browser check for this slice.

## Review Focus

1. **An admin without a second factor on a multi-account install** gets `server: {"role": "admin, second factor needed"}` and no `accounts`, `backups`, `settings` sections: the report shows no more than `main.admin` would. Pinned in Task 3 `test_admin_needing_a_second_factor_gets_the_short_report`.
2. **A value that fails `check`** (a setting saved before a check tightened, a float) makes the route answer 500 whose body and log hold neither the value nor a canary. Pinned in Task 1 `test_invalid_never_says_the_value` and Task 5 `test_a_bad_value_is_a_500_without_it`.
3. **A fresh install**: no backups, no profiles, no imports. Fields with nothing to say are left out, never `None`, and the report passes `check`. Pinned in Task 3 `test_fresh_install_passes_check`.
4. **A release candidate or an odd image version** (`0.4.0-rc.1`, `nightly`, `0.4.0 Zq7`): reported as itself, `unknown`, `unknown`. Pinned in Task 3 `test_versions`.
5. **A person held at a password change or required two-factor setup** gets 403 like every `user` route, not a partial report. Pinned in Task 5 `test_gates`.

---

### Task 1: The types, `FIELDS` (fixed sections) and `check`

**Files:**
- Create: `server/diagnostic.py`
- Create: `tests/test_diagnostic.py` (environment set-up as `tests/test_insurance.py`'s first 20 lines: its own `TMP`, `SANGUITY_*` paths, `sys.path`)
- Modify: `.github/workflows/check.yml` (add `tests/test_diagnostic.py` to the compile list; new step `name: "Diagnostic report (#1118): typed fields only, every install setting classified, nothing identifying in it"`, `if: matrix.shard == 3`, `run: python tests/test_diagnostic.py`)
- Modify: `CONTRIBUTING.md` (after the `test_security_refresh.py` line: `python tests/test_diagnostic.py         # the diagnostic report (#1118): typed fields only, every install setting classified`)

**Interfaces:**
- Produces, in `server/diagnostic.py`:
  - `BOOL, INT, VERSION, DAY, SIZE, QUARTER = "bool", "int", "version", "day", "size", "quarter"`; an enum type is a `tuple[str, ...]`
  - `ARCHES = ("x86_64", "aarch64", "armv7l", "other")`; `STAGES = ("beta", "none")`; `ROLES = ("admin", "admin, second factor needed", "not an admin")`; `PROFILE_ROLES = ("owner", "editor", "viewer")`
  - `EVENT_KINDS = ("lab", "labitem", "imaging", "study", "procedure", "immunization", "visit", "stay", "med", "document", "letter", "message", "appt_msg", "auto_msg", "claim", "rx")`
  - `IMPORT_ORIGINS = ("build", "dataset", "upload", "manual", "sync")`
  - `IMPORT_FORMATS = ("apple-health", "bcbs", "carespace", "ccda", "claims-csv", "csv", "epic-mychart", "fhir", "manual", "payments-csv", "pdf-labs", "sanguity", "sanguity-data", "uhc")`
  - `FIELDS: dict[str, dict[str, str | tuple]]` with sections `sanguity`, `server`, `accounts`, `backups`, `profile`, `browser` (Task 2 adds `settings`, `settings_default`)
  - `class Invalid(ValueError)`; `check(report: dict) -> dict` (returns `report`)
  - `public_fields() -> dict` (FIELDS with tuples as lists, for JSON)

FIELDS (field names exactly):
- `sanguity`: `version` VERSION, `stage` STAGES, `schema` INT, `deployment` tuple(`general.KINDS`), `python` VERSION, `sqlite` VERSION, `arch` ARCHES, `made` DAY, `connected_sources` BOOL
- `server`: `role` ROLES, `https_builtin` BOOL, `url_base_set` BOOL, `public_addresses` INT, `public_https` BOOL, `trusted_proxies` `("none", "some", "all")`, `proxy_set` BOOL, `proxy_scheme` `("http", "socks5")`, `blocked_hosts` INT, `sign_in_provider` BOOL, `oidc_only` BOOL, `notification_server` BOOL, `ocr_languages` INT, `connections.<state>` INT for each of `connections.STATES`, `demo_profile` BOOL
- `accounts`: `accounts`, `admins`, `second_factor` INT; `two_factor_required` BOOL
- `backups`: `scheduled` BOOL, `keep` INT, `late` BOOL, `last_ok` BOOL, `days_since_last` INT, `encrypted` BOOL
- `profile`: `role` PROFILE_ROLES; `shared_with`, `share_links` INT; `events.<k>` INT for each of EVENT_KINDS + `other`; `lab_series`, `lab_results`, `medications_own`, `payments`, `bills`, `plan_years`, `journal`, `followups`, `records_requests`, `documents`, `insurance_cards`, `imports_undone` INT; `imports.origin.<o>` INT for IMPORT_ORIGINS + `other`; `imports.format.<f>` INT for IMPORT_FORMATS + `other`; `phone_watch` BOOL; `phone_watch_days` INT; `connections.<state>` INT
- `browser` (filled by the page in slice 2; defined now so the route serves it): `browser` `("Firefox", "Chrome", "Edge", "Safari", "Samsung Internet", "other")`, `browser_major` INT, `os` `("Windows", "macOS", "iOS", "iPadOS", "Android", "Linux", "ChromeOS", "other")`, `viewport` SIZE, `screen` SIZE, `pixel_ratio` QUARTER, `touch` BOOL, `color_scheme` `("light", "dark", "no-preference")`, `theme` `("system", "light", "dark")`, `reduced_motion` BOOL, `forced_colors` BOOL, `contrast` `("no-preference", "more", "less", "custom")`, `standalone` BOOL, `service_worker` BOOL, `cookies` BOOL, `offline_records` BOOL

Report shape `check` accepts: a dict whose keys are sections of FIELDS other than `profile`, plus optionally `"profiles"`: a list of dicts, each checked against `FIELDS["profile"]`. A field may be missing; an unknown section or field, or a value not of its type, raises `Invalid(f"{section}.{field}")` (or `Invalid(section)`).

- [ ] **Step 1: Write the failing tests** in `tests/test_diagnostic.py`, class `Check`:

```python
def test_a_good_report_passes(self):
    r = {"sanguity": {"version": "0.4.0", "stage": "beta", "schema": 63, "made": "2026-12-12", "arch": "x86_64"},
         "server": {"role": "not an admin"}, "profiles": [{"role": "viewer", "events.visit": 3, "events.other": 0}]}
    self.assertIs(diagnostic.check(r), r)

def test_rejects(self):
    bad = [{"sanguity": {"version": "3.12 Zq7Canary"}}, {"browser": {"viewport": "1400 x 900"}},
           {"accounts": {"accounts": -1}}, {"accounts": {"accounts": True}}, {"accounts": {"two_factor_required": 1}},
           {"server": {"role": "superuser"}}, {"server": {"nickname": "x"}}, {"secrets": {}},
           {"sanguity": {"made": "1913-02-30"}}, {"browser": {"pixel_ratio": 1.1}}, {"browser": {"pixel_ratio": True}},
           {"profiles": [{"name": "Zq7Canary"}]}, {"profiles": {"role": "owner"}}, {"profile": {"role": "owner"}},
           {"backups": {"days_since_last": None}}, {"sanguity": {"version": 4}}]
    for r in bad:
        with self.subTest(r=r), self.assertRaises(diagnostic.Invalid):
            diagnostic.check(r)

def test_types_accept(self):
    for v in ("0.4.0", "0.4", "0.4.0-rc.1", "checkout", "unknown", "3.45.1"):
        diagnostic.check({"sanguity": {"version": v}})
    for v in (1, 1.25, 2.75, 16):
        diagnostic.check({"browser": {"pixel_ratio": v}})
    diagnostic.check({"browser": {"viewport": "320x568", "screen": "14000x9000"}})

def test_invalid_never_says_the_value(self):
    with self.assertRaises(diagnostic.Invalid) as e:
        diagnostic.check({"sanguity": {"version": "Zq7Canary"}})
    self.assertEqual(str(e.exception), "sanguity.version")

def test_fixed_lists_hold_today_s_names(self):
    from server import importers, records, routes_manual
    for name in [m.NAME for m in importers.importers()] + [records.FORMAT, routes_manual.NAME]:
        self.assertIn(name, diagnostic.IMPORT_FORMATS)
    self.assertEqual(set(diagnostic.FIELDS["sanguity"]["deployment"]), set(general.KINDS))

def test_public_fields_is_json(self):
    json.dumps(diagnostic.public_fields())
    self.assertIsInstance(diagnostic.public_fields()["server"]["role"], list)
```

- [ ] **Step 2: Run to see them fail**

Run: `python3 tests/test_diagnostic.py`
Expected: ERROR, `ImportError: cannot import name 'diagnostic'`

- [ ] **Step 3: Implement** `FIELDS`, the fixed tuples, `Invalid`, `check(report) -> dict` and `public_fields() -> dict` in `server/diagnostic.py`. A module docstring says what the report is for and the rule (typed fields only; a new field or setting is added here in the slice that brings it). One `_ok(kind, value) -> bool` per type; `day` also parses with `datetime.date.fromisoformat`. Import only `general`, `connections` (for `STATES`) and the standard library at module level.

- [ ] **Step 4: Run to see them pass**

Run: `python3 tests/test_diagnostic.py`
Expected: OK

- [ ] **Step 5: Commit**

```bash
git add server/diagnostic.py tests/test_diagnostic.py .github/workflows/check.yml CONTRIBUTING.md
git commit -m "Diagnostic report (#1118): its typed fields and check, nothing but bools, counts, versions and fixed words"
```

---

### Task 2: `SETTINGS_IN` and `SETTINGS_OUT` (F6)

**Files:**
- Modify: `server/diagnostic.py`
- Modify: `tests/test_diagnostic.py`

**Interfaces:**
- Consumes: `FIELDS`, `BOOL`, `INT` (Task 1); `settings.SETTINGS` (scope `"install"`), `settings.CHOICES`, `server_settings.DEFS` (`.kind`, `.check.choices`, `.default`)
- Produces: `SETTINGS_IN: frozenset[str]`; `SETTINGS_OUT: dict[str, str]` (key → why, one sentence); `SAFE_KINDS = {"install": {"toggle", "number", "choice"}, "restart": {"number", "choice"}}`; `setting_type(key) -> str | tuple`; `FIELDS["settings"] = {key: setting_type(key)}` and `FIELDS["settings_default"] = {key: BOOL}` for every key of `SETTINGS_IN`

The classification (all 64 today; keys exactly):

**IN (install, 25):** `sync.attachAuto`, `sync.attachMaxMB`, `sync.attachBudgetMB`, `sync.staleDays`, `security.sessionDays`, `security.sessionHours`, `security.idleMinutes`, `security.profiles`, `security.passwordMin`, `security.passwordMin2fa`, `security.tempPasswordDays`, `security.reauthMinutes`, `security.cookieSecure`, `security.triesHere`, `security.triesAddress`, `security.triesAccount`, `directory.weekly`, `ocr.downloads`, `activity.days`, `updates.check`, `outside.none`, `outside.healthLinks`, `outside.signIn`, `outside.notifications`, `outside.directory`

**IN (restart, 22):** `UPLOAD_MAX_FILE_MB`, `UPLOAD_MAX_TOTAL_MB`, `UPLOAD_MAX_FILES`, `UPLOAD_MAX_ZIP_RATIO`, `JOURNAL_PHOTO_MAX_MB`, `SYNC_HOURS`, `SYNC_MAX_RESOURCES`, `SYNC_MAX_ATTACHMENT_MB`, `SHL_MAX_MB`, `SHL_MAX_FILES`, `CONNECT_TIMEOUT`, `SHL_TIMEOUT`, `OIDC_TIMEOUT`, `NOTIFY_TIMEOUT`, `DIRECTORY_TIMEOUT`, `DOWNLOAD_TIMEOUT`, `HASH_PARALLEL`, `SLOT_GRACE_DAYS`, `RESTORE_KEEP_DAYS`, `HTTPS_PORT`, `HTTPS_HSTS`, `LOG_LEVEL`

**OUT (8 install, 9 restart), with the reason as the value:**
- `experimental.connectedSources`: "Reported to everyone as sanguity.connected_sources, as /api/me already says."
- `sync.attachTypes`: "A list (kind choices), not one of the report's types."
- `host.publicOrigins`: "Addresses; their count and whether one is https are in This server."
- `phone.uploadUrl`, `notify.url`: "An address." (notify.url: "…; whether one is set is in This server.")
- `ocr.languages`: "Language codes typed in by an admin; their count is in This server."
- `instance.name`: "Free text the admin typed."
- `outside.blocked`: "Hosts; their count is in This server."
- `FORWARDED_ALLOW_IPS`: "Addresses; reported as none, some or all in This server."
- `RECEIVER_TRUSTED_PROXIES`, `OUTBOUND_PROXY_BYPASS`: "Addresses."
- `TZ`: "A time zone says where someone lives."
- `URL_BASE`: "A path; whether one is set is in This server."
- `HTTPS_CERT`, `HTTPS_KEY`: "Paths; whether built-in HTTPS is on is in This server."
- `OUTBOUND_PROXY`: "An address; whether one is set and its scheme are in This server."
- `OUTBOUND_PROXY_USER`: "A user name for the proxy."

- [ ] **Step 1: Write the failing tests**, class `Settings`:

```python
def every(self):
    return {k for k, d in settings.SETTINGS.items() if d.scope == "install"} | set(server_settings.DEFS)

def test_every_install_setting_is_classified(self):
    self.assertEqual(diagnostic.SETTINGS_IN | set(diagnostic.SETTINGS_OUT), self.every(),
                     "a new install or restart setting: add it to diagnostic.SETTINGS_IN or SETTINGS_OUT (with why)")
    self.assertEqual(diagnostic.SETTINGS_IN & set(diagnostic.SETTINGS_OUT), set())
    self.assertEqual(set(settings.SETTINGS) & set(server_settings.DEFS), set(), "the two registries' names never meet")

def test_in_is_of_a_safe_kind_and_out_says_why(self):
    for k in diagnostic.SETTINGS_IN:
        kind, where = (settings.SETTINGS[k].kind, "install") if k in settings.SETTINGS else (server_settings.DEFS[k].kind, "restart")
        self.assertIn(kind, diagnostic.SAFE_KINDS[where], k)
    for k, why in diagnostic.SETTINGS_OUT.items():
        self.assertRegex(why, r"^[A-Z].{8,}\.$", k)

def test_defaults_pass_their_type(self):
    for k in diagnostic.SETTINGS_IN:
        d = settings.SETTINGS[k].default if k in settings.SETTINGS else server_settings.DEFS[k].default
        diagnostic.check({"settings": {k: d}, "settings_default": {k: True}})

def test_today_s_classification(self):   # (2026-12-12: 25 + 22 in, 8 + 9 out, 64 in all)
    self.assertEqual((len(diagnostic.SETTINGS_IN), len(diagnostic.SETTINGS_OUT)), (47, 17))
    self.assertIn("security.cookieSecure", diagnostic.SETTINGS_IN)
    for k in ("instance.name", "TZ", "OUTBOUND_PROXY_USER", "ocr.languages", "sync.attachTypes"):
        self.assertIn(k, diagnostic.SETTINGS_OUT)
```

- [ ] **Step 2: Run to see them fail**

Run: `python3 tests/test_diagnostic.py Settings`
Expected: FAIL / AttributeError `SETTINGS_IN`

- [ ] **Step 3: Implement** `SETTINGS_IN`, `SETTINGS_OUT`, `SAFE_KINDS`, `setting_type(key)` (toggle → BOOL, number → INT, install choice → `tuple(settings.CHOICES[key])`, restart choice → `tuple(DEFS[key].check.choices)`) and the two FIELDS sections, in `server/diagnostic.py`. Import `settings` and `server_settings` at module level (both are already imported by `main` before any router).

- [ ] **Step 4: Run to see them pass**

Run: `python3 tests/test_diagnostic.py Settings`
Expected: OK

- [ ] **Step 5: Commit**

```bash
git add server/diagnostic.py tests/test_diagnostic.py
git commit -m "Diagnostic report (#1118): every install and restart setting is in SETTINGS_IN or SETTINGS_OUT with why, and a test keeps it so"
```

---

### Task 3: `build`: Sanguity, This server, accounts, backups, settings

**Files:**
- Modify: `server/diagnostic.py`
- Modify: `tests/test_diagnostic.py`

**Interfaces:**
- Consumes: Tasks 1-2; `general.version()`, `general.deployment()`, `general.STAGE`, `len(db.SCHEMA)`, `settings.connected_sources()`, `settings.install_values(db)`, `settings.install_value(key)`, `server_settings.value(name)`, `server_settings.https_files()`, `config.setting("PUBLIC_ORIGINS")`, `outside.blocked()`, `oidc.load/configured/only`, `demo.profile_id`, `accounts.is_admin/admin_needs_second_factor/has_second_factor/two_factor_required`, `backup_jobs.schedule/late/files`
- Produces: `build(db, s, now: int | None = None) -> dict` (calls `check` on what it returns; Task 4 adds `"profiles"`); `role_of(db, s) -> str` (one of ROLES)

Values:
- `sanguity.version`: `general.version()["version"]` if `checkout` is false and it matches the version pattern; `checkout` when `checkout` is true; else `unknown`. `stage`: `general.STAGE or "none"`. `python`: `"%d.%d" % sys.version_info[:2]`. `sqlite`: `sqlite3.sqlite_version`. `arch`: `platform.machine()` with `amd64` → `x86_64`, `arm64` → `aarch64`, not in ARCHES → `other`. `made`: the UTC day of `now`.
- `server.role`: `role_of`: `admin` when `is_admin` and not `admin_needs_second_factor`; `admin, second factor needed` when `is_admin` and it does; else `not an admin`. Only `admin` gets the rest of `server` and the `accounts`, `backups`, `settings`, `settings_default` sections.
- `server`: `https_builtin` = `https_files() is not None`; `url_base_set` = `bool(value("URL_BASE"))`; `public_addresses` = count, `public_https` = any starts `https://`; `trusted_proxies` from `value("FORWARDED_ALLOW_IPS")`: blank → `none`, `*` → `all`, else `some`; `proxy_set`, and `proxy_scheme` = the part before `://` only when set; `blocked_hosts` = `len(outside.blocked())`; `sign_in_provider` = `oidc.configured(oidc.load(db))`; `oidc_only` = `oidc.only(db)`; `notification_server` = `bool(install_value("notify.url"))`; `ocr_languages` = `len(install_value("ocr.languages") or [])`; `connections.<state>` from `SELECT state, COUNT(*) FROM connections GROUP BY state` (every state present, 0 when none); `demo_profile`.
- `accounts`: counts over `users`; `second_factor` counts users for whom `has_second_factor` holds.
- `backups`: `scheduled` = schedule ≠ `off`; `keep`; `late`; `last_ok` = state of the newest `backup_runs` row with `kind='backup' AND state IN ('done','failed')` is `done` (left out with none); `days_since_last` = `(now - files()[0]["at"]) // 86400`, at least 0 (left out with no file); `encrypted: True`.
- `settings[k]`: `install_values(db)[k]` for install keys, `server_settings.value(k)` for restart keys; `settings_default[k]` = that value equals the setting's default.

- [ ] **Step 1: Write the failing tests**, class `Build` (accounts `ada` admin with a TOTP secret set after signing in, as `tests/test_security_refresh.py:342`, `bea` admin without one, `vic` plain; a second admin makes the install multi-account):

```python
def test_fresh_install_passes_check(self):
    r = diagnostic.build(self.db, self.session("ada"))
    self.assertEqual(r["server"]["role"], "admin")
    self.assertNotIn("days_since_last", r["backups"]); self.assertNotIn("last_ok", r["backups"])
    self.assertEqual(set(r["settings"]), diagnostic.SETTINGS_IN)

def test_non_admin_gets_the_short_report(self):
    r = diagnostic.build(self.db, self.session("vic"))
    self.assertEqual(r["server"], {"role": "not an admin"})
    self.assertFalse({"accounts", "backups", "settings", "settings_default"} & set(r))
    self.assertEqual(set(r["sanguity"]), set(diagnostic.FIELDS["sanguity"]))

def test_admin_needing_a_second_factor_gets_the_short_report(self):
    r = diagnostic.build(self.db, self.session("bea"))
    self.assertEqual(r["server"], {"role": "admin, second factor needed"})
    self.assertNotIn("settings", r)

def test_versions(self):
    for env, want in (("0.4.0-rc.1", "0.4.0-rc.1"), ("nightly", "unknown"), ("0.4.0 Zq7", "unknown")):
        with mock.patch.dict(os.environ, SANGUITY_IMAGE_VERSION=env, SANGUITY_DEPLOYMENT="release"):
            self.assertEqual(diagnostic.build(self.db, self.session("vic"))["sanguity"]["version"], want)

def test_settings_and_defaults(self):
    settings.put(self.db, "security.sessionDays", 7)
    r = diagnostic.build(self.db, self.session("ada"))
    self.assertEqual((r["settings"]["security.sessionDays"], r["settings_default"]["security.sessionDays"]), (7, False))
    self.assertTrue(r["settings_default"]["LOG_LEVEL"])

def test_derived_host_and_outside_facts(self):
    real = server_settings.in_force
    with mock.patch.object(server_settings, "in_force", lambda: {**real(), "FORWARDED_ALLOW_IPS": "*", "URL_BASE": "/sg",
                                                                  "OUTBOUND_PROXY": "socks5://10.0.0.2:1080"}):
        s = diagnostic.build(self.db, self.session("ada"))["server"]
    self.assertEqual((s["trusted_proxies"], s["url_base_set"], s["proxy_set"], s["proxy_scheme"]), ("all", True, True, "socks5"))
```

(`self.session(name)` reads the `users` row as the dict `main` hands a route: `dict(db.execute("SELECT * FROM users WHERE username=?", ...))` plus `"sid": None`; check which keys `accounts.admin_needs_second_factor` reads and add what it needs.)

- [ ] **Step 2: Run to see them fail**

Run: `python3 tests/test_diagnostic.py Build`
Expected: FAIL, `AttributeError: ... 'build'`

- [ ] **Step 3: Implement** `role_of` and `build` (sections as private helpers `_sanguity(now)`, `_server(db)`, `_accounts(db)`, `_backups(db, now)`, `_settings(db)`), ending `return check(report)`.

- [ ] **Step 4: Run to see them pass**

Run: `python3 tests/test_diagnostic.py Build`
Expected: OK

- [ ] **Step 5: Commit**

```bash
git add server/diagnostic.py tests/test_diagnostic.py
git commit -m "Diagnostic report (#1118): the install's part, versions and switches and counts, admins' alone"
```

---

### Task 4: `build`: What you can see (profiles)

**Files:**
- Modify: `server/diagnostic.py`
- Modify: `server/share_links.py` (add `working(db, pid) -> int`; `create` uses it at :199)
- Modify: `tests/test_diagnostic.py`

**Interfaces:**
- Consumes: Task 3's `build`; `records.assemble(db, pid)` (`events`, `outOfPocket.payments`); tables `memberships`, `series`, `results`, `med_entries`, `cost_bills`, `cost_plans`, `journal`, `followups`, `records_requests`, `documents`, `insurance_plans`, `imports` (`origin`, `format`), `import_undos`, `connections` (`profile_id`, `state`); `watch_store.has(db, pid)`, `watch_store.load(db, pid)`
- Produces: `build(...)["profiles"]`: a list, one dict per membership of `s["id"]`, shuffled; `share_links.working(db, pid) -> int` (links that open now: `_working_sql()` with `now`)

Per profile: `role` (the membership's); `shared_with` (other memberships); `share_links`; `events.<k>` over `assemble(...)["events"]` by `k`, any `k` not in EVENT_KINDS counted in `events.other`, every kind present (0 when none); `lab_series`, `lab_results` (`COUNT(*)` by `profile_id`); `medications_own` (`med_entries`); `payments` (`len(assemble(...).get("outOfPocket", {}).get("payments") or [])`); `bills`, `plan_years`, `journal`, `followups`, `records_requests`, `documents`, `insurance_cards` (row counts); `imports.origin.*` and `imports.format.*` (unknown → `other`, every key present); `imports_undone`; `phone_watch` = `watch_store.has`; `phone_watch_days` = the distinct days (first 10 characters of each point's day) across `load(...)["metrics"][*]["pts"]`, left out without data; `connections.<state>`. Never cycle data, settings, names or ids.

- [ ] **Step 1: Write the failing tests**, class `Profiles` (profile `P1` owned by `vic`, `P2` where `vic` is viewer, `P3` `vic` isn't on; `ada` admin on none; `P1` has a stored import with a visit, a `labitem`, an event of `k: "zq7canary"`, one series with two results, one share link):

```python
def test_only_memberships_even_for_an_admin(self):
    self.assertEqual(diagnostic.build(self.db, self.session("ada"))["profiles"], [])
    got = diagnostic.build(self.db, self.session("vic"))["profiles"]
    self.assertEqual(sorted(p["role"] for p in got), ["owner", "viewer"])

def test_counts(self):
    p = next(p for p in diagnostic.build(self.db, self.session("vic"))["profiles"] if p["role"] == "owner")
    self.assertEqual((p["events.visit"], p["events.labitem"], p["events.other"], p["events.claim"]), (1, 1, 1, 0))
    self.assertEqual((p["lab_series"], p["lab_results"], p["share_links"], p["shared_with"]), (1, 2, 1, 0))
    self.assertEqual((p["imports.origin.dataset"], p["imports.format.sanguity-data"]), (1, 1))
    self.assertFalse(p["phone_watch"]); self.assertNotIn("phone_watch_days", p)

def test_no_field_names_a_profile(self):
    for p in diagnostic.build(self.db, self.session("vic"))["profiles"]:
        self.assertFalse({"id", "name", "uid", "pid"} & set(p))
        self.assertLessEqual(set(p), set(diagnostic.FIELDS["profile"]))

def test_order_is_shuffled(self):
    with mock.patch.object(diagnostic.random.SystemRandom, "shuffle", side_effect=lambda x: x.reverse()) as sh:
        diagnostic.build(self.db, self.session("vic"))
    sh.assert_called_once()
```

- [ ] **Step 2: Run to see them fail**

Run: `python3 tests/test_diagnostic.py Profiles`
Expected: FAIL, `KeyError: 'profiles'`

- [ ] **Step 3: Implement** `_profile(db, pid, role) -> dict`, the list in `build`, and `share_links.working`.

- [ ] **Step 4: Run to see them pass**

Run: `python3 tests/test_diagnostic.py Profiles && python3 tests/test_share_links.py`
Expected: OK, OK

- [ ] **Step 5: Commit**

```bash
git add server/diagnostic.py server/share_links.py tests/test_diagnostic.py
git commit -m "Diagnostic report (#1118): what you can see, counts by kind of the profiles you're on, unnamed and shuffled"
```

---

### Task 5: `GET /api/diagnostic`, its activity entry, the route tables and the canary test

**Files:**
- Create: `server/routes_diagnostic.py`
- Modify: `server/main.py` (include the router after `routes_latest`'s line, comment `# the diagnostic report (#1118)`)
- Modify: `server/activity.py` (`"diagnostic"` in `ACCOUNT_ACTIONS`; the docstring's account list: `diagnostic {"errors"}: made a diagnostic report (diagnostic.py; never its content)`)
- Modify: `www/js/activity.js` (label `"diagnostic": () => "made a diagnostic report"`, beside `notify.test`'s)
- Modify: `tests/test_security_refresh.py` (`ROUTES`: `("GET", "/api/diagnostic"): (USER, None)`; `Reach.test_the_access_table`'s `U` list gains `"/api/diagnostic"`)
- Modify: `docs/security-review.md` (a row in "Who can reach what": `| The diagnostic report (#1118): `GET /api/diagnostic`, typed fields only; the install's part to admins alone; the profiles part only for the profiles one is on, an admin's too | Their own | Their own | Their own | The install's part; no profile they aren't on | No | No |`)
- Modify: `server/route_policy.py` only if it exists (Precondition): `("GET", "/api/diagnostic")` → ALLOW in the DEMO table (§5.5: available in demo mode, read-only)
- Modify: `tests/test_diagnostic.py`

**Interfaces:**
- Consumes: `diagnostic.build`, `diagnostic.public_fields`; `main.get_db`, `main.user`, `main._client_ip`; `activity.log`
- Produces: `GET /api/diagnostic` → `{"fields": public_fields(), "report": build(db, s), "issue_template": "bug-report.yml"}`, `Cache-Control: no-store` (from `main.guard`); one activity row `action="diagnostic"`, `profile_id NULL`, detail `{"errors": False}`. No `errors` parameter yet (slice 3).

- [ ] **Step 1: Write the failing tests**, class `Route` (TestClient sign-ins as `tests/test_insurance.py`):

```python
def test_gates(self):
    self.assertEqual(client().get("/api/diagnostic").status_code, 401)
    self.held_at_password_change("vic")             # UPDATE users SET must_change_pw=1, then back in a finally
    self.assertEqual(self.c["vic"].get("/api/diagnostic").status_code, 403)

def test_answer(self):
    r = self.c["vic"].get("/api/diagnostic")
    self.assertEqual(r.status_code, 200); self.assertEqual(r.headers["cache-control"], "no-store")
    j = r.json()
    self.assertEqual((j["issue_template"], j["report"]["server"]), ("bug-report.yml", {"role": "not an admin"}))
    self.assertIn("browser", j["fields"])

def test_activity_entry_without_content(self):
    self.c["ada"].get("/api/diagnostic")
    row = self.db.execute("SELECT * FROM activity WHERE action='diagnostic' ORDER BY id DESC").fetchone()
    self.assertIsNone(row["profile_id"])
    self.assertEqual(json.loads(crypto.dec(row["detail"])), {"errors": False})

def test_a_bad_value_is_a_500_without_it(self):
    with mock.patch.object(diagnostic, "_sanguity", lambda now: {"version": "Zq7Canary"}), self.assertLogs(level="ERROR") as logs:
        r = self.c["vic"].get("/api/diagnostic")
    self.assertEqual(r.status_code, 500)
    self.assertNotIn("Zq7Canary", r.text + "\n".join(logs.output))
```

…and class `Canary`, the issue's "done when" (§7): fill every free-text place, then build as admin `ada` and as viewer `vic` through the route, and assert on the JSON text of `report`:

```python
CANARY = "Zq7Canary"
def test_nothing_identifying(self):
    for who in ("ada", "vic"):
        text = json.dumps(self.c[who].get("/api/diagnostic").json()["report"])
        with self.subTest(who=who):
            self.assertNotIn(CANARY.lower(), text.lower())
            for bad in ("@", "://", "1913", "Chicago", "203.0.113", "Example"):
                self.assertNotIn(bad, text)
            self.assertNotRegex(text, r"\b\d{1,3}(\.\d{1,3}){3}\b")
            self.assertNotRegex(text, r"[0-9a-f]{1,4}(:[0-9a-f]{0,4}){2,}")
            self.assertEqual(set(re.findall(r"\d{4}-\d{2}-\d{2}", text)), {time.strftime("%Y-%m-%d", time.gmtime())})
```

Canary set-up (all fictional; each value must pass its setting's check):
- usernames `zq7canary-ada`, `zq7canary-vic`; profile names `Zq7Canary Example`, `Zq7Canary Other`
- `settings.put(db, k, v)`: `instance.name` "Zq7Canary", `host.publicOrigins` ["https://zq7canary.example.org"], `phone.uploadUrl` "https://zq7canary-phone.example.org", `notify.url` "https://zq7canary-notify.example.org", `outside.blocked` ["zq7canary-blocked.example.org"], `ocr.languages` as its check takes (a code list)
- `oidc.save(db, {issuer "https://zq7canary-idp.example.org", client_id "zq7canary-client", ...}, secret="zq7canary-secret")`; `notify.set_token(db, "zq7canary-token")`; `outside.set_proxy_password(db, "zq7canary-pass", for_proxy=...)`
- restart values through `mock.patch.object(server_settings, "in_force", ...)`: `URL_BASE` "/zq7canary", `FORWARDED_ALLOW_IPS` "203.0.113.77", `RECEIVER_TRUSTED_PROXIES` "203.0.113.78", `TZ` "America/Chicago", `OUTBOUND_PROXY` "http://zq7canary-proxy.example.org:3128", `OUTBOUND_PROXY_USER` "zq7canary-user", `OUTBOUND_PROXY_BYPASS` "zq7canary-bypass.example.org"
- profile settings: `labNicknames` {"Hemoglobin": "Zq7Canary Hgb"}, `milestones` [{"date": "1913-04-05", "label": "Zq7Canary"}], `overview.keyLabs` ["Zq7Canary lab"]
- records stored for `Zq7Canary Example` (origin `dataset`): a visit titled "Zq7Canary visit" sub "Dr. Zq7Canary" on 1913-04-05, a claim with provider "Zq7Canary Clinic", a lab "Zq7Canary lab" value 13.1, `outOfPocket.payments` with payee "Zq7Canary Pharmacy" and memo "canary@example.org"; the import renamed "Zq7Canary import" (`records.rename_import`); a journal entry body "Zq7Canary"; a document row
(If a setter's signature differs from the above, use the one in the module; the values are what matters.)

- [ ] **Step 2: Run to see them fail**

Run: `python3 tests/test_diagnostic.py Route Canary && python3 tests/test_security_refresh.py Routes`
Expected: 404s in `Route`/`Canary`; `Routes` FAIL "routes listed here that no longer exist"

- [ ] **Step 3: Implement** `server/routes_diagnostic.py`: docstring naming the route and its rule; `@router.get("/api/diagnostic") def report(request: Request, s=Depends(user), db=Depends(get_db))` builds, logs `activity.log(db, "diagnostic", s, detail={"errors": False}, ip=_client_ip(request))`, returns the dict. Include the router in `main.py`; the activity words; the security-review row; the DEMO verdict if `route_policy.py` exists.

- [ ] **Step 4: Run to see them pass**

Run: `python3 tests/test_diagnostic.py && python3 tests/test_security_refresh.py`
Expected: OK, OK (and, if `route_policy.py` exists, its own test file named in its module docstring: OK)

- [ ] **Step 5: Commit**

```bash
git add server/routes_diagnostic.py server/main.py server/activity.py www/js/activity.js tests/test_diagnostic.py tests/test_security_refresh.py docs/security-review.md
git add server/route_policy.py 2>/dev/null || true
git commit -m "Diagnostic report (#1118): GET /api/diagnostic for anyone signed in, logged without its content; a canary install yields none of its names"
```

## Owner's decision

**Owner's decision (2026-12-12): keep them IN, as recommended.** The question as it was put:

1. **Sign-in limits in a public report.** `SETTINGS_IN` holds `security.triesHere/Address/Account`, `security.passwordMin*`, session lengths and `HASH_PARALLEL`: an issue is public, so these say how hard a server is to guess into. The report names no server (no address, name or host), so the reader can't tell which one. **Recommended: keep them IN** (they explain most sign-in bugs); the alternative is to move the three `tries*` to OUT, one line each.
