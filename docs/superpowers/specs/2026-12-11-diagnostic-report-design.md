# A diagnostic report a person downloads and attaches to an issue, anonymous (design)

2026-12-11. Issue #1118 (milestone 0.4.0). No schema step.

## 1. Intent and why

**Who it's for.** Anyone signed in who hits a problem and wants to report it on GitHub, and whoever reads that issue.

**The problem today.** The footer's "Report a problem" (www/index.html:187-190) opens GitHub's issues list. The bug
form (.github/ISSUE_TEMPLATE/bug-report.yml) asks for the version, the install type and the browser, typed by hand,
and warns not to paste health records. People don't know the version of a release install (it's on Install → About,
admins only: general.about, server/general.py:172, routes_settings.py:426), what deployment they're on, or which
experimental features are on; a non-admin can't see any of that. Logs hold where an error happened, not what
(tracebacks.py:6, main.py:30 `QuietTracebacks`), but reading them takes `docker compose logs app` on the server.

**The owner's decisions (#1118):** download, the person reads it and attaches it themselves, with an "Open an issue"
link that has the version filled in; nothing leaves the server on its own. Contents: version, deployment kind, schema,
browser and screen size, which features are on, settings that aren't secret, and counts (profiles, records by kind),
never values; no names, record text, addresses, account names, secrets or IPs. Recent errors and a record sample were
offered and not chosen then (this brief asks for recent errors: owner decision 1). Anyone signed in can make one for
what they see. Done when: a test that a profile full of identifying data yields none of it; a preview before
download; the issue link opens with the version; 320-1400 px, keyboard and screen reader.

## 2. Goals, non-goals, anti-goals

**Goals**
- One page section, **Report a problem**, that shows the whole report as text, then **Download**, **Copy** and **Open
  an issue on GitHub** (version and browser filled in).
- The report is built from a fixed list of fields whose values are booleans, whole numbers, version strings or words
  from fixed lists; it can't hold free text, so it can't hold a name or a value. A test proves it.
- Useful: enough to reproduce most setup bugs (version, schema, deployment, features, limits, browser, screen,
  colour scheme, reduced motion, forced colours, counts by kind, whether backups run).

**Non-goals**
- Sending anything anywhere. No upload, no telemetry, no "send to developers" button.
- A record sample, anonymised or not (not chosen; tools/anonymise.py remains for that, by hand).
- Log lines as they are (their text is not checked). Errors only in the form of decision 1.
- Translating it: the report's words are English like the rest of the app.

**Anti-goals**
- Any string the person, an admin or an import typed reaching the report: profile names, usernames, the server's
  name (instance.name), lab nicknames, condition presets, key labs, public addresses, the OIDC issuer, the
  notification server, the proxy, blocked hosts, file names, paths with a user's name, time zone, IPs.
- Counts that point at a sensitive condition: cycle records, condition presets chosen, which labs are key. Left out.
- A report that differs from its preview (the download must be byte-for-byte what was shown).
- A viewer learning install facts the page doesn't already give them, or an admin learning about records through it
  (admins manage accounts, not records: README "Admins manage accounts, not records").

## 3. How it works today

- Version: `general.version()` (server/general.py:163) → `{version, checkout, stage}`; already in `/api/me` for
  every signed-in person (server/main.py:1080, `"version"`, `"stage"`).
- Schema: `len(db.SCHEMA)` (general.py:191); deployment kind: `general.deployment()` (general.py:105, keys of
  `general.KINDS`: compose, release, truenas, unraid, casaos, allinone, other).
- Install settings: the registry in server/settings.py (`Setting`, :46: `scope`, `private`, `kind`); the restart
  settings in server/server_settings.py (`DEFS`). Kinds include toggle, number, choice (safe) and text, url, origins,
  hosts (not safe).
- Outside connections' switches: `outside.switches()` (server/outside.py:475); connected sources on/off
  `settings.connected_sources()`.
- Backups: `backup_jobs.late(db)`, `backup_jobs.status(db)` (server/backup_jobs.py:181-186).
- Errors: `QuietTracebacks` (main.py:30) turns every logged exception into `quiet_traceback` (tracebacks.py:6): each
  frame's file, line, function and line of code, and the exception's type, never its message. Not kept anywhere in
  the app: only stderr.
- The issue form's field ids: `version` (input), `install` (dropdown), `browser` (input). GitHub issue forms take
  `?template=bug-report.yml&version=...&browser=...` to fill inputs; a dropdown can't be filled that way.

## 4. Approaches considered

**A. Server builds everything, as a file download (GET returns an attachment).** Simple; but the browser facts would
have to be sent to the server first, and the preview would be a second request that might differ.

**B. Server builds its part as structured data; the page adds the browser part, renders the text once, shows it, and
downloads that same string (recommended).** The browser's facts never go to the server; one string is shown, copied
and downloaded, so the preview is exact. Both halves are checked against the same field list.

**C. Copy-to-clipboard only, no file.** Lightest, but the owner asked for a file to attach; Copy stays as an extra.

**Recommendation: B.**

## 5. The design

### 5.1 The report's fields (the only ones)

`server/diagnostic.py` defines `FIELDS`: each field's name, its section and its type: `bool`, `int` (≥ 0),
`version` (`^\d+\.\d+(\.\d+)?$|^checkout$`), `enum(<fixed list>)`, or `size` (`^\d{2,5}x\d{2,5}$`). `build(db, s)`
returns `{section: {field: value}}`; `check(report)` raises if any field isn't in FIELDS or its value isn't of its type.
`check` runs on every report before it's returned; the page runs the same check (the list served with it) on the
browser part.

**Sanguity** (everyone): version (or "checkout"), stage, schema, deployment kind, Python version (major.minor),
SQLite version, CPU architecture (enum: x86_64, aarch64, armv7l, other), the date the report was made (day only, UTC).

**This server** (admins; others get only `role: not an admin`):
- Host: built-in HTTPS on, HSTS on, a URL base set (bool, never the value), public addresses: how many and whether
  any is https (never the addresses), trusted proxies: "none", "some", "all" (`*`), Secure cookie (enum), log level
  (enum).
- Outside connections: "No outside connections at all" (bool), each kind's switch (bool, by kind key from
  outside.KINDS, including #156's off-site backups when it lands), how many hosts blocked
  (int), outbound proxy set (bool) and its scheme (enum http/socks5), a sign-in provider set (bool), OIDC only (bool),
  a notification server set (bool), update check on (bool), text-recognition downloads on (bool), languages in use
  (int).
- Experimental: connected sources (bool), connections by state (ints).
- Accounts: how many accounts, admins, accounts with a second factor (ints); two-factor required (bool).
- Settings that aren't secret: every install setting of kind toggle, number or choice and every restart setting in
  `server_settings.DEFS` that is a number, a bool or a choice, **named in `diagnostic.SETTINGS_IN`**, with its value
  and whether it's the default. Every install setting must be in `SETTINGS_IN` or `SETTINGS_OUT` (with why) or a test
  fails, as `PLAIN` does for columns (tests/test_security_refresh.py). Out from the start: instance.name, host.publicOrigins,
  phone.uploadUrl, notify.url, outside.blocked, ocr.languages' list (its count is in), every `url`/`origins`/`hosts`/
  `text` kind, every secret.
- Backups: scheduled (bool), last one worked (bool), days since the last (int), late (bool), encrypted (always true:
  said for completeness), keeping how many (int).
- Demo profile present (bool).

**What you can see** (everyone: only profiles the person has a membership on; an admin's report is the same, so an
admin learns nothing about profiles they aren't on): how many profiles, and for each, labelled "Profile A", "B"…
in a random order (never the name, id or uid):
- the person's role (enum owner/editor/viewer), how many people it's shared with (int), share links active (int);
- records by kind: events by `k` (visit, stay, lab, document, letter, claim, imaging, immunization, message,
  procedure… the fixed list of event kinds; an unknown kind counted as "other"), lab series and results, medications
  (records' and own), payments, bills, plan years, journal entries, followups, records requests, documents,
  insurance cards (ints);
- imports by origin (enum) and by format (the importers' fixed names, `importers.NAMES`; an unknown one is "other"),
  imports undone (int);
- phone and watch data present (bool) and days of it (int), offline records on for this account (bool);
- connections by state (ints); per format, whether a payments-file choice is remembered (bools, #1164).
Never: cycle records or whether cycle tracking is on, condition presets, key labs or home tiles chosen, milestones'
names, targets, ranges from settings (their count is left out too, designer's call: a count of "ranges of your own"
is harmless but adds nothing to a bug report).

**Recent errors** (decision 1; admins only, off unless ticked): the last 20 errors the server logged since it
started, each as: day and hour (UTC), the request's route **template** (`PUT /api/profiles/{pid}/costs/mark`, from
FastAPI's matched route, never the path sent) or the background thread's name (enum: jobs, sync, backups, notify,
finance…), the exception's type (a Python class name, from Sanguity's own modules or the standard library; an
unknown module's is "other"), and the stack as `server/<module>.py:<line> in <function>` frames only (no line of
code, which `quiet_traceback` keeps but which could quote a constant). Kept in memory in a ring buffer
(`diagnostic.ERRORS`, `collections.deque(maxlen=20)`) that `QuietTracebacks.filter` (main.py:30) appends to; nothing
written to disk, gone at restart. Frames outside `server/` are shown as `<library>`.

**This browser** (made by the page, never sent to the server): browser family and major version (enum: Firefox,
Chrome, Edge, Safari, Samsung Internet, other, from `navigator.userAgentData` where there is one, else the user
agent read against a fixed list; the raw user agent is never included), OS family (enum: Windows, macOS, iOS,
iPadOS, Android, Linux, ChromeOS, other), viewport and screen size (size), device pixel ratio (rounded to 0.25),
touch (bool), colour scheme preferred and theme chosen (enums), reduced motion (bool), forced colours (bool),
contrast preference (enum), installed as an app (`display-mode: standalone`, bool), the page's service worker active
(bool), cookies on (bool). Not the language, the time zone, fonts or anything fingerprint-grade beyond these.

### 5.2 Format

A plain-text file, `sanguity-diagnostic-<version|checkout>-<YYYY-MM-DD>.txt`, readable as Markdown (GitHub attaches
.txt), each section a heading and `field: value` lines, starting with:

```
# Sanguity diagnostic report
Made 2026-12-11 by a signed-in person, for a GitHub issue. It holds no names, records, values, addresses or secrets:
only versions, switches, numbers and counts. Read it before attaching it.
```

The issue link: `https://github.com/sanguity/sanguity/issues/new?template=bug-report.yml&version=<v>&browser=<Firefox
140 on Windows>`; both values come from the report's own fields (enums and versions), URL-encoded. The bug form's
version field description gains "or attach Sanguity's diagnostic report (Settings → Report a problem)", and a new
optional `textarea` id `diagnostic` saying "Drag the diagnostic report file here".

### 5.3 Routes and roles

- `GET /api/diagnostic?errors=0|1` — any signed-in account (`any_user`, after the must-change-password and 2FA
  gates, like /api/me's profiles); `errors=1` only for admins with a second factor where Install needs one
  (main.admin's checks), else 403. Returns `{"fields": FIELDS for the browser part (names and types),
  "report": {...}, "issue_template": "bug-report.yml"}`. Contacts nobody. Cache-Control: no-store.
- Logged in the account's activity as `diagnostic` `{"errors": bool}` (no content): someone made one. Admins see it
  in Install activity. (designer's call: harmless and shows a report was made if one turns up somewhere.)

### 5.4 What a person sees

**Settings → You → Report a problem** (new group after Display; also the footer's "Report a problem" now goes to
`settings.html#report`, and the getting-started guide's help line mentions it):

```
Report a problem
A diagnostic report tells whoever looks at your issue how this server is set up and how many records of each kind
you can see. It never holds what records say: no names, values, addresses, account names or secrets. Nothing is sent
from here: you download it and attach it yourself. Issues on GitHub are public.

[ ] Include recent errors (where in Sanguity's code they happened, not what it was reading)     ← admins only

┌ Diagnostic report (read it before you download it) ────────────────────────────┐
│ # Sanguity diagnostic report                                                    │
│ ...                                                                             │
└─────────────────────────────────────────────────────────────────────────────────┘
[Download the report]  [Copy]   Open an issue on GitHub ↗ (opens in a new tab)
Then describe what happened, and drag the file into the issue.
```

The preview is a `<pre>` in a region (`role="region"`, `aria-labelledby` its heading, `tabindex="0"` so a keyboard
can scroll it), wrapping long lines at 320 px (`white-space: pre-wrap`), with a "Report shown in full: N lines" note
for screen readers. Download makes a Blob of the shown string and clicks a temporary hidden `<a download>`, as the emergency
card and ECG downloads already do (www/js/emergency.js:296, www/js/ecg.js:128) under today's CSP (nginx.conf:45). Copy
uses the clipboard API with the shared toast ("Copied"). Ticking errors fetches again and replaces the text, keeping
focus on the box. A failure says so with Try again. The demo profile and demo mode (#1176) show it the same.

### 5.5 Notifications, export, backup, share links, demo, key rotation, deletion

None of them change: nothing is stored (the error ring is memory only), so there is nothing to export, back up,
rotate or delete. Share links never offer it. Demo mode: available (it's read-only). The README gains a line under
"What beta means" ("Found a problem? … attach a diagnostic report from Settings → Report a problem") and one under
Privacy and security ("The diagnostic report …: what it holds and doesn't").

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| Identifying text leaks into the report | Only typed fields; `check()` rejects any value not bool/int/version/size/enum before reply; enums are fixed lists in code; unknown values become "other"; the canary test (below) |
| A new setting or event kind silently included | Settings need an explicit IN/OUT entry (test fails otherwise); event kinds and importer names are fixed lists, unknown → "other" |
| Counts reveal health facts | Cycle data, presets, key labs, targets, ranges left out; counts only of profiles the person is on; profiles unlabelled and shuffled |
| An admin learns about records through it | The profiles section is membership-only for admins too |
| A non-admin learns install configuration | Server section is admins only; others get only what /api/me already gives (version, stage, connected sources on/off) plus deployment kind and schema (harmless, needed for bugs) (designer's call) |
| Errors carry record text | Only the exception's class and `server/` frames (file, line, function), route templates; no message, no code line; admins only, opt-in |
| Browser fingerprint | Coarse enums and sizes; no UA string, language, time zone, fonts, canvas |
| The preview and the file differ | One string, rendered once, used for both; a browser test compares the downloaded bytes with the `<pre>` text |
| The issue link leaks | It carries only the version and browser enum, which the report holds anyway; opened by the person |

Add to docs/security-review.md: V8 (data protection: what the report holds), V7 (logging: the error ring is memory
only, no messages).

## 7. Testing

Unit (tests/test_diagnostic.py):
- **Canary test** (the issue's "done when"): set up an install where every free-text place holds a canary: profile
  names, usernames, instance.name, public addresses, the upload address, OIDC issuer/client/secret, notification URL
  and token, proxy host/user/password, blocked hosts, lab nicknames, milestones, condition presets, key labs, a
  journal entry, document and import names, payees, claim providers, a record's values ("Zq7Canary", a fake birth
  date 1913-04-05, "203.0.113.77", "canary@example.org"), and an error whose message contains a canary. Build the
  report as an admin with errors and as a viewer: the JSON and the rendered text contain none of the canaries, no
  "@", no IPv4/IPv6 pattern, no "http", no date other than the report's own day.
- `check()` rejects: a string field with spaces, a negative int, an enum value off its list, an unknown field.
- Every install setting is in SETTINGS_IN or SETTINGS_OUT; every SETTINGS_IN is of a safe kind.
- Roles: signed out 401; `errors=1` as a non-admin 403; an admin's profile section lists only their memberships;
  a viewer's server section is the role line only.
- Error ring: a raised error in a route appears with its route template and `server/` frames, no message; 21 errors
  keep 20; a restart (new process) starts empty.
- Activity entry `diagnostic` written without content.

browser_check part (tests/browser_check.py, "Report a problem"):
- Settings → You → Report a problem shows the report; the downloaded file's bytes equal the `<pre>`'s text.
- The issue link's query has `version=` the footer's version and a browser value.
- Keyboard only: tab to the box, scroll it, reach Download, Copy, the link; screen reader names; 320 px (no
  horizontal scroll, the box wraps), 1400 px, 200 % text, light, dark and forced colours.
- An admin's errors tick changes the text and keeps focus; a non-admin has no tick.
- Failure: the route answering 500 shows the error message and Try again, no partial report.

## 8. Slices (one PR each, in order)

1. **Server report and checks.** diagnostic.py (FIELDS, build, check, SETTINGS_IN/OUT), `GET /api/diagnostic`
   without errors, activity entry. *Done when:* the canary test, the settings-classification test and the role tests
   pass.
2. **The page.** Settings → You → Report a problem: browser part, render, preview, Download, Copy, the issue link;
   footer link to it. *Done when:* the browser_check part passes at 320-1400 px, keyboard and screen reader, and the
   downloaded bytes equal the preview.
3. **Recent errors** (only if decision 1 is yes). The ring buffer in QuietTracebacks and the background threads,
   route templates, the admin tick. *Done when:* the error tests and the canary test with an error pass.
4. **Words.** README lines, the bug form's version hint and `diagnostic` field, docs/security-review.md, CHANGELOG.
   *Done when:* the form opened from the link shows the version filled in.

## 9. Owner decisions

1. **Recent errors in the report.** #1118 chose to leave them out; this pass's brief lists them.
   - (a) Leave them out, as decided in #1118: the report stays the simplest possible.
   - (b) Include them, admins only, off unless ticked, as route template + exception class + `server/` frames only
     (no message, no code line), from a memory-only ring of the last 20. Makes "it said Something went wrong" bugs
     fixable without asking for `docker compose logs`.
   **Recommended: (b).** The quiet-traceback rule already keeps messages out of the logs; this shows less than the
   logs do, and only when an admin asks.

## Fields other 0.4.0 designs add (reviewer: this design owns the list)

Each lands with the feature's own slice, as bools, ints and fixed enums only, and each install setting a feature adds
goes in `SETTINGS_IN` or `SETTINGS_OUT` in that slice (the test forces it):
- **Server (admins):** sharing port on, its TLS mode (enum), trusted proxies set (bool), never the address
  (#1339); off-site kind (enum s3/sftp/webdav/off), escrow on, who deletes (enum), late, copies (int), never the
  host, bucket or secret (#156); updater present and ready (bools), last run's state (enum of `update_runs.state`)
  (#1598); the `offsite` outside kind's switch;
  demo mode on (bool, #1176); `explanations.json` entry counts and its hash (#1520).
- **What you can see (per profile):** documents, catalogue rows, tags, rules, Inbox count (Documents); appeals by
  status (enum counts); supply rows and how many have Remind me (refill); preps and items, never private ones'
  counts of other accounts (visit prep); `news_seen` present (bool); Waiting for you counts by section (records that
  need a look); household profiles shown (int, the account's own). New event kinds and import formats (Documents'
  `documents`, `scan-labs`; #1164's `payments-firefly`, `payments-actual`, `payments-ofx`, `payments-qif`) join the
  fixed lists.

## Overlaps with other 0.4.0 work

- **Payments from finance-app and bank exports (#1164)**: its import formats join the fixed list and
  `costs.paymentChoices` goes in SETTINGS_OUT (sealed, personal). **Off-site backups (#156)**: its switch and counts
  join the report (bools and ints only; never addresses or secrets). Each adds its settings to SETTINGS_IN/OUT, which
  the test forces.
- **Updater (#1598)**: the report's version and "update check on"; if the updater keeps a "last update failed"
  state, it can join as an enum.
- **Sharing-only port (#1339)**: one bool (on/off), never its address.
- **Documents (#1398-#1402)** and **scanned lab reports**: new event kinds and import formats join the fixed lists
  (else counted as "other").
- **Demo (#1176)**: works in demo mode; nothing to turn off.
