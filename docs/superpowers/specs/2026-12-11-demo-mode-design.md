# Public demo mode (#1176): design

Status: design for 0.4.0: this design needs no schema step (meta keys only, 5.1 and 5.6). Owner, 2026-12-11: demo
mode stays read-only as designed (a per-visitor sandbox was turned down as too costly; ROADMAP idea). Hosting (the VPS,
Cloudflare, the compose file on it) is out of scope: this is the app's part.

Shares a mechanism with the sharing-only port (#1339, `2026-12-11-sharing-port-design.md`): **route allow-lists by
mode**, one module (`server/route_policy.py`) and one exhaustive route test. (reviewer) This design owns it; its
slice 1 lands before any other 0.4.0 slice that adds a route (overview foundation F1), and the sharing port and the
updater's freeze add their modes to it. See "Shared with the sharing port" below.

## 1. Intent and why

People deciding whether to install Sanguity want to try the real app before they give it real records. The owner
wants that at demo.sanguity.com: the real app, on the fictional demo profile, signed straight in, nothing anyone can
change, reset nightly so "Today" and "Upcoming" look current. It runs on its own small server, never on an install
that holds real records.

Today the only way for a stranger to see Sanguity is a share link (a reduced page, at most 90 days, `share_links.py`)
or screenshots. The pieces a demo needs exist but aren't joined:

- the fictional dataset: `demo/generate.py` (stdlib only, deterministic per `--end`), loaded as a profile by
  `server/demo.py:90` (`add`) and removed by `server/demo.py:120` (`remove`);
- sign-in and sessions: `main.py:437` (`_session`), `main.py:544` (`_start_session`);
- a role check per route: `main.py:522` (`need`), with `tests/test_security_refresh.py` listing every API route and
  the gate and role it needs (`ROUTES`, `api_routes()` at :246, `gate_of` at :256);
- one way out to the network: `server/net.py` (`connection`, :419), every permit made in `server/outside.py`.

## 2. Goals, non-goals, anti-goals

Goals
- Opening the demo shows the Overview of the demo profile, signed in, with no form and no account.
- Every records page, tab, chart, the drawer, Compare, the heatmap, the command palette, the visit summary and
  emergency card previews and their PDFs work as for a viewer.
- Anything that would change something is refused with "This is a read-only demo: nothing you change is saved", not
  an error, and the database is provably unchanged by anything a visitor does.
- Read-only **by construction**: deny by default per route, and a database connection that can't write.
- No admin, sign-in or setup surface reachable from the internet; the install is managed with `python -m server.manage`.
- No outside contact at all; nothing kept about visitors (no IP address, no user agent).
- The demo data covers every page (today several are empty in the demo profile, see 3.6) and is current every day.

Non-goals
- Hosting, Cloudflare, cron on the VPS, a `deploy/demo/` compose file (can follow later).
- A multi-tenant "try with your own file" sandbox. Visitors never upload anything.
- Showing the owner/admin screens (Settings → Install, Admin, share-link making) in the demo.

Anti-goals (failure even if it works)
- Demo mode switchable on an install with real records, or from a page or the settings file.
- A visitor's action visible to another visitor (a setting, a draft, a "seen" marker).
- A route added later that writes in the demo because nobody listed it.
- Visitor IP addresses in sessions, the activity log or the security log of a site that calls its counts anonymous.
- A demo that pretends to save (a "Saved" toast followed by the old value).
- Any code path where the cookieless visitor (section 5.2) applies outside demo mode.

## 3. How it works today (verified against dev, 2026-12-11)

### 3.1 Routes and roles
- `tests/test_security_refresh.py` lists **264** (method, path) pairs: 80 GET, 98 POST, 40 PUT, 35 DELETE, 10 PATCH,
  1 HEAD. So **183** routes change something by method. The proposal's "about 147" is out of date.
- 13 routes need no session (gate `none`): `/api/healthz`, `/api/setup` (GET, POST), `/api/login`,
  `/api/login/code`, `/api/login/passkey(/options)`, `/api/login/oidc` (GET), `/api/login/oidc/start`, `/return`,
  `/api/logout`, `/api/share/view`, `/api/profiles/{pid}/calendar.ics`.
- **Writes a viewer may make** (so `need(...)` alone can't make a viewer read-only): calendar feed make/rotate/change/
  revoke (`routes_calendar.py:66-115`), the profile's personal-scope settings (`routes_settings.py:184` PUT, :209
  DELETE, reset), `PUT …/latest/seen` (`routes_latest.py:29`), `PUT …/summary/questions` (`routes_summary.py:78`),
  `/api/me/notify` (PUT, topic, test), `/api/settings/user/{key}`, every `/api/me/*` account route (password, 2FA,
  passkeys, OIDC links, reauth), `/api/sessions` revoke, `POST /api/profiles` (create a profile).
- **GETs that write** (so "allow GET and HEAD" is not read-only, contrary to the proposal's point 3):
  - a document opened logs activity with the viewer's IP once per session (`main.py:1846` `_opened`, used by
    `GET …/documents/{doc}`, `…/{part}`, `…/document-text/{doc}`);
  - `GET …/costs/tax-report` logs activity (`routes_costs.py`);
  - `GET …/export` logs activity (editor only);
  - `prof.sync_build` on data, details, summary, emergency, links (writes only for a build-linked profile; the demo
    profile isn't one);
  - `_session` updates `sessions.last_seen` and deletes an expired session (`main.py:452-456`).
- POSTs that change nothing: `…/summary/preview`, `…/summary/pdf`, `…/summary/lab-day`, `…/emergency/preview`,
  `…/emergency/pdf`, `…/emergency/image`, `…/documents/search` (all viewer). The PDF/image ones log activity with
  the IP (`routes_summary.py:104,127`, `routes_emergency.py:51-53`).

### 3.2 Sessions and privacy
- `_start_session` (`main.py:544`) stores `ip` and `agent` in `sessions`; `_audit` (`main.py:279`) writes `ip` into
  every security-log line; `activity.log` (`activity.py:154`) stores `ip` per entry.
- `GET /api/sessions` lists the account's sessions with their addresses: with one shared visitor account every
  visitor would see every other visitor's sessions.

### 3.3 Outside contact
- There is no single "outside off" switch (the proposal's `outside.none`). Each contact is opt-in and goes through a
  permit made in `outside.py` (connected sources, Health Links, OIDC, notifications, directory lists, update check,
  OCR downloads), all through `net.connection` (`net.py:419`) / `net.open_socket` (:324).
- Background threads started in the lifespan (`main.py:188-194`): jobs, sync, backup_jobs, notify, directory update, ocr.

### 3.4 Pages
- In Docker, nginx serves `www/` itself (`nginx.conf`: `login.html`, `setup.html`, `admin.html`... by name) and passes
  only `/api/` to the app; the app serves pages itself only with `SANGUITY_SERVE_STATIC=1` or built-in HTTPS
  (`main.py:2196-2229`, `PAGES` at :2232). So a page-level 404 in demo mode needs the app to serve the pages.
- On a 401 every page goes to `login.html` (`app.js:284` first asks `/api/setup`; `details.js:23`, `drawer.js:648`,
  `import.js:24`… directly).

### 3.5 The demo profile
- `demo.add` (`demo.py:90`) creates a profile owned by the admin who asked, generates into an unpacking folder
  (`_generate`, :47, a subprocess with a 300 s timeout), loads it as one import, keeps the watch summary as that
  import's (`watch_store.save_import`), and restores the demo's schedule and four weeks of doses (`own_parts`, :63).
- `own_parts(renew=True)` already supports regenerating with dates moving forward (used for the old build-is-demo
  install, `profiles.sync_build` → `_demo_own`, `profiles.py:329`).
- `import_dataset` (`profiles.py:94`) with origin "dataset" **replaces every import** of the profile, keeping
  document ids for the same file.

### 3.6 What the demo profile has and lacks
`demo/generate.py:649` writes events, details, labs, upcoming, problems, familyHistory, costs, outOfPocket payments,
milestones, clinicWeights, reminders, doses; a settings.json (visit workouts); one PDF; the watch/scale summary.
`own_parts` passes on only "events", "reminders", "doses" to `export.restore`, which can also restore "journal"
(with photos), "medEntries", "costPlans", "costBills", "familyEntries", "insurance" (with card photos), "followups",
"requests" (`export.py:388`, `check_parts` :566). So in a demo today the **Journal, Insurance cards, Follow-ups,
Records requests, own medications, Costs plan years and bills, About this person, the emergency card and key
documents are empty**. A demo meant to show every page has to fill them.

## 4. Approaches considered

### 4.1 How a visitor is signed in
A. **Cookie session per visit for one shared visitor account** (the proposal): a session row per visitor, short,
   capped, swept. Needs a session-start route open to the internet, a cap and an eviction policy (a bot can fill the
   cap), IP-free session rows, `/api/sessions` filtered, and writes to the database on every visit.
B. **An ephemeral account per visit**: full isolation of personal state, but it opens account creation to the
   internet and needs deletion sweeps; more writes, more surface.
C. **Cookieless visitor (recommended)**: in demo mode every request is the one built-in visitor account; no cookie,
   no session row, nothing written per visit. `_session` returns a fixed, synthetic session for the visitor.
   Nothing to cap, sweep or evict; nothing kept about anyone; the database can be opened read-only for every
   request. The cost is that visitors can't have personal state, which the demo refuses anyway (4.3).

C is the smallest surface and is what makes "read-only by construction" literal. Its one risk, the synthetic session
applying outside demo mode, is closed by three independent conditions (5.2).

### 4.2 How writes are refused
A. Per-route checks (`need(...)` plus a demo flag in each handler): 183 places, and a new route is open by default.
B. A method filter (refuse all but GET/HEAD plus an allow-list): misses the GETs that write (3.1) and lets every new
   GET through unreviewed.
C. **A per-route table for the mode, deny by default, plus a read-only database connection (recommended)**: every
   (method, route) has a verdict in `route_policy.DEMO`; a route not in it is refused (404 for GET, 403 for others); the
   exhaustive test fails until a new route is classified. Behind it, every request's connection is opened with
   `PRAGMA query_only=ON`, so a handler that tries to write raises instead of writing. Two walls, each enough alone.

### 4.3 Personal settings (theme, units...)
A. **Refused, like every write (recommended)**: the Settings page shows values and a note; the theme toggle keeps
   working, since it is already this browser's own (`localStorage` "ht-theme", `nav.js:589-613`, `theme.js`).
B. The proposal's localStorage shim: `util.js` intercepts settings writes and merges them on reads. But settings are
   also applied on the server (units in the visit summary PDF, `server/units.py`; merged settings in
   `GET …/settings`), so a shim gives a page that says one unit and a PDF that says another.
C. Per-visit accounts (4.1 B) so settings really save. Rejected with 4.1 B.

This is owner decision 2.

## 5. The design

### 5.1 The switch
- `SANGUITY_DEMO=1`: a container variable (`config.CONTAINER`, `config.py:85`), read once at import into
  `config.DEMO`. Never a setting, never in the settings file, never on a page. Settings → Install → About is
  unreachable in demo, so nothing shows it; the start log says "Demo mode: read-only, fictional records only."
- **Start refuses** (lifespan, after `dbm.init()`, before anything else) when `config.DEMO` and the install holds
  anything but the demo: an account other than the two built-ins, a profile other than the demo profile, a linked
  setup build (`profiles.linked_build=1`), an upload or job. Message: "Demo mode runs only on an install with no
  records of its own. Start it on an empty data folder." Exit code 1. So demo mode can't be turned on over real
  records, by construction.
- On the first demo start (empty data folder) it creates, in one transaction:
  - `demo-owner`: `disabled=1`, a `pw_hash` of a random 32-byte secret that is then discarded, never admin. Owner of
    the demo profile (`demo.add(db, owner_id)`). It can never sign in: disabled accounts have no sessions
    (`_session` joins `u.disabled=0`).
  - `demo`: the visitor, same unusable password, not disabled, **viewer** of the demo profile only (owner
    decision 1). Named in meta `demo_visitor` (as `demo.META` names the profile).
- Without `SANGUITY_DEMO`, start deletes any session of the account meta `demo_visitor` names (there are none,
  4.1 C) and `/api/login` refuses that account and `demo-owner` with the usual wrong-password answer, so an install
  that was once a demo and then started normally has no way in through them.

### 5.2 The visitor (cookieless)
- `main._session(request, db)`: when `config.DEMO`, return `demo.visitor_session(db)` and read no cookie. The row is
  the visitor's `users` row with the session columns filled: `sid=0`, `s_created=last_seen=now`,
  `expires=now+7200`, `verified_at=None`, `idp_mfa=0`, `stepped_at=None`, `device_hash=None`. Nothing is written.
- Three conditions must all hold, each checked in `visitor_session`: `config.DEMO` (environment, read once); meta
  `demo_visitor` names an existing, enabled account; that account is not admin and has a membership only on the
  profile meta `demo_profile` names. Otherwise it raises (500) rather than fall back to signed-out, so a broken demo
  is loud. `tests/test_demo_mode.py` asserts a request with no cookie is 401 on every session route when
  `config.DEMO` is false, whatever the database holds.
- `/api/me` adds `"demo": true` (only in demo mode). `may_create_profiles` is false. `session_left` is two hours, so
  idle sign-out (pwa.js `SgIdle`) never fires.
- `login.html` in demo: `login.js` sees `/api/login/oidc` 404 and `/api/me` answering, and goes to `index.html`
  (`location.replace`). So every page's existing "on 401 go to login.html" path still lands on the Overview, without
  touching the 15 call sites.

### 5.3 Route policy (shared module `server/route_policy.py`)
```
route_of(scope) -> (method, path template) | None     # matched against main.app's API routes (APIRoute.matches)
verdict(mode, method, template) -> Verdict              # the mode's table; absent = HIDDEN for GET/HEAD, READ_ONLY else
class Verdict: ALLOW | PREVIEW | READ_ONLY | HIDDEN
DEMO = {("GET", "/api/profiles/{pid}/data"): ALLOW, ...}            # every API route, exhaustively
SHARING = {("POST", "/api/share/view"): ALLOW, ("GET", ".../calendar.ics"): ALLOW}   # (#1339)
pages(mode) -> set of www paths served in that mode
```
Applied in `main.guard` (`main.py:330`), after the host check and before the cross-site check: the mode is
`scope.get("sanguity.listener")` (the sharing listener sets "sharing") else "demo" when `config.DEMO` else none.
- ALLOW: passes. PREVIEW: passes, under the heavy-request limit (5.7). READ_ONLY: 403
  `{"detail": "This is a read-only demo: nothing you change is saved.", "code": "demo_read_only"}`. HIDDEN: 404
  `{"detail": "Not found."}`, as for a route that doesn't exist.
- The demo table, by class (the code lists every route; the test keeps it exhaustive):
  - ALLOW (GET/HEAD): `/api/me`, `/api/healthz`, `/api/lab-names`, `/api/lab-test-pages`, `/api/settings/user`,
    `/api/settings/user/sections`, and the viewer reads of a profile: data, details, watch, watch/ecg, documents
    (GET, HEAD, parts), document-text, imports, labmaps (the profile's), settings, settings/sections, calendar
    (its state, so the page shows "make a feed", whose POST is refused), journal, journal photos, summary,
    emergency, costs/tax-report, person, medications reminders/doses/entries, insurance, insurance photos,
    requests, latest/seen, members.
  - PREVIEW (POST, change nothing): summary preview, pdf and lab-day; emergency preview, pdf and image;
    documents/search.
  - ALLOW (POST): `/api/logout` (answers ok, does nothing: there is no session).
  - HIDDEN: every admin-gated route; `/api/setup`; every `/api/login*` and OIDC route; `/api/me/2fa`,
    `/api/me/passkeys`, `/api/me/oidc`, `/api/me/notify` (GET too), `/api/sessions`; `/api/outside`,
    `/api/outside/log`; `/api/directory*`, `/api/provider-directory*`; connected-source routes; the share-link
    holder's view and the calendar feed (there are none in a demo); every route that needs editor or owner,
    GET included (export, edits, jobs, uploads, condition-presets, cycle, insurance suggestions, watch receiver,
    links, activity), which a viewer gets 403 for anyway.
  - READ_ONLY: every other non-GET route.
- Pages in demo mode (`pages("demo")`), plus css/, js/, fonts/, icons/, the manifest and sw.js:
  - served: `index.html`, `account.html` (the You page; its sign-in and security section hidden by `"demo": true`),
    `settings.html` (personal and profile sections only: Install is admin-only and absent), `summary.html`,
    `guide.html`, `providers.html`, `sharing.html` (a viewer's own calendar feed; making one is refused), and
    `login.html` (the redirect above);
  - 404: `setup.html`, `admin.html`, `import.html`, `sources.html`, `connect.html`, `/connect/return`, `share.html`.
  **Routes and pages other 0.4.0 designs add** (reviewer): each gets its DEMO verdict in the PR that adds it (the
  exhaustive test fails otherwise). Reads a viewer may make are ALLOW (Documents' listing, zip and doc-tags, appeals,
  explanations, news, supply, prep, household, diagnostic without errors); every write READ_ONLY; admin and
  editor-only routes HIDDEN (look, offsite, updates, scanned-lab reads). `household.html` is served.
  `PUT …/news/seen` is a background call, as `latest/seen` is. Visit prep removes `PUT …/summary/questions`; its PR
  takes the route out of the table. The updater's freeze is a third mode in the same hook, after this one.
  The demo must run with the app serving the pages (`SANGUITY_SERVE_STATIC=1`, or built-in HTTPS); start refuses
  demo mode without one of them, so nginx can't serve `setup.html` around the policy.

### 5.4 The database can't be written
- `main.get_db` (`main.py:376`): in demo mode, `PRAGMA query_only=ON` on the request's connection.
- `_session` writes nothing in demo (5.2), `activity.log` and `activity.once` return at once in demo mode (nobody can
  read the activity log there, and it would hold visitors' actions), and `prof.sync_build` doesn't apply (the demo
  profile isn't build-linked).
- An exception handler for `sqlite3.OperationalError` "attempt to write a readonly database" (demo only) answers the
  READ_ONLY 403 and logs `log.error("demo: a write reached the database: %s %s", method, template)`: a write that got
  past the table is a bug, loud in the log, harmless to the data.
- The demo's own writers (start-up, the nightly reset, the OCR worker reading the demo's documents) use their own
  connections, which are writable.

### 5.5 No outside contact
- `net.connection` and `net.open_socket` raise `net.Refused("Demo mode makes no outside contact.")` when
  `config.DEMO`, before any lookup. One place, so every permit (present and future: updater #1598, off-site backups
  #156) is covered by construction.
- The lifespan starts only `jobs` (idle: nobody can upload), `ocr` and the demo reset thread in demo mode; not
  `sync`, `notify`, `directory_update`, `backup_jobs`.
- `tests/test_outside.py` already checks nothing else opens a socket.

### 5.6 Nightly reset
- `demo.reset(db)`: generate with `--end` today into a new unpacking folder (`_generate`), then in **one
  transaction**: clear the demo profile's own rows (a new `profiles.clear_profile(db, pid)`, factored out of
  `delete_profile` so its table list is the same one: a table added to profile deletion is cleared by the reset too,
  by construction), load the new dataset with `import_dataset(..., origin="dataset", unpacked=True, then=...)`, the
  watch summary as the import's own, and all the demo's own parts (5.8) through `export.restore`. The profile id
  stays the same, so a visitor's open page keeps working; SQLite readers see the old or the new data, never a mix.
- Run: at start when the demo's last day isn't today (meta `demo_built` holds the `--end` date), and by a thread at
  00:05 in the server's time zone (`TZ`) every day. `python -m server.manage demo reset` runs it by hand (with the
  app running: it takes the same lock as `demo.add`, `demo._lock`). Hosting needs no cron.
- A failed reset keeps yesterday's data and logs the generator's last line; the next day tries again.

### 5.7 Abuse limits (demo only)
- Per address, in memory, keyed by `sha256(per-process random salt + address)` so no address is ever held in clear:
  600 requests per 5 minutes; PREVIEW routes 6 per minute; past either, 429 with Retry-After and "The demo is busy
  for this address. Try again in a minute." (designer's call: generous for a person clicking every tab, small for a
  crawler).
- PREVIEW routes server-wide: at most 2 rendering at once; a third waits up to 5 s, then 503 "The demo is busy".
- Addresses come from the connection as today (`_client_ip`): behind Cloudflare the hosting must make nginx or
  uvicorn see the visitor's address (trusted proxies, `FORWARDED_ALLOW_IPS`, with `CF-Connecting-IP` mapped by the
  proxy). Written in the hosting notes; without it everyone shares one limit, which fails safe (busy, not open).

### 5.8 The demo data covers every page
`demo/generate.py` adds, still fictional and deterministic per `--end`, in data.json's export shapes (so
`export.check_parts` checks them): a journal (notes, symptoms, side effects through treatment, two photos made by the
generator as small PNGs, stdlib `zlib` + `struct`), own medications (one over-the-counter), Costs plan years and two
bills, family entries, one insurance plan with a generated card image front and back, follow-ups (one done, one due
next month), records requests (one received, one waiting), and in settings.json: About this person (birth date,
sex, heights), the emergency card's fields, a key document mark on the demo report. `demo.own_parts` passes every
`export.PARTS` part plus "insurance", not only three. The setup-build demo (`docker/setup.py`) and Settings → Demo
profile get the fuller demo too. 0.4.0 features that add pages (Documents #1398-#1402, scanned lab reports, claim
appeals, visit prep, household view) each add their fictional data here as part of their own slices; so do refill
running low, visit summary conditions, What's new and records that need a look; payments from finance-app and bank
exports (#1164) add a few fictional payments under their source keys. Off-site, updater and the sharing port add none
(off in demo). (reviewer: this design owns the demo data; its slice 5 lands early, overview
F4, so later features extend the fuller generator.)

### 5.9 What a visitor sees
```
┌ Sanguity · Demo (fictional) ───────────────────────────── [☾] [You] ┐
│ Demo with fictional records: nothing you do is saved.  About Sanguity →│   banner, every page
├──────────────────────────────────────────────────────────────────────┤
│ Overview · Timeline · Labs · Body and activity · Costs · Meds · More  │
│ ...the demo profile as any viewer sees it...                          │
└──────────────────────────────────────────────────────────────────────┘
 a refused change:  toast "This is a read-only demo: nothing you change is saved." (polite)
```
- The banner: `nav.js` (the shared shell) adds a `<p class="notice demo-banner">` as the first child of `<main>`
  when `/api/me` says `demo`: a plain paragraph, not `role=alert`, so it isn't re-announced on every page; its link
  goes to https://sanguity.com (an ordinary link, no contact by the server). Contrast checked with
  `tools/contrast.py` in both themes.
- Refusals: `util.js` `api()` reads a 403 with `code: "demo_read_only"` and shows the existing toast
  (`util.js:1363`, `aria-live=polite`) once per 10 s, unless the request was a background one
  (`X-Sanguity-Background`, util.js `background()`): `PUT …/latest/seen` and the summary questions' autosave are made
  background calls, so leaving Labs → Latest doesn't toast. The form's own error spot shows the same words.
- Settings: values shown; each control's change refused with the message; a note at the top "Settings can't be
  changed in the demo. The light/dark switch works in this browser."
- You page: name "demo", the sign-in and security sections absent.

### 5.10 Activity, export, backup, share links, key rotation
- Activity log: not written in demo (5.4). The security log: `_audit` omits `ip` in demo mode; `login.*` events
  can't happen.
- Export everything, backups, share links, calendar feeds: unreachable (HIDDEN/READ_ONLY); no backup schedule.
- Key rotation: the demo's data is sealed like any (`crypto.write_file` in `_generate`); `server.manage reencrypt`
  works as usual. The demo key protects only fictional data.
- Deletion: removing demo mode = stop the container and delete its data folder.

### 5.11 Docs
README: a short "Public demo mode" paragraph (env var, empty data folder, the app serves pages, no outside contact).
docs/security-review.md: a "Demo mode (#1176)" section: what's exposed (viewer reads of fictional data, PDF/image
rendering), the two walls, the start refusal, no visitor data kept, the limits. docs/database.md: meta keys
`demo_visitor`, `demo_built`.

## 6. Security and privacy review

| Threat | Mitigation |
|---|---|
| Demo mode on a real install exposes real records to the internet | Environment-only switch; start refuses unless the install holds only the demo (5.1); the visitor is a member of the demo profile only, and `visitor_session` checks that on each request |
| Synthetic visitor applies outside demo mode (auth bypass) | Three conditions in `visitor_session`; outside demo `_session` never calls it; test: no cookie = 401 on every session route in normal mode with demo accounts present |
| A route added later writes | Table is deny-by-default; exhaustive test fails on an unclassified route; `query_only` connection refuses the write anyway |
| A GET that writes (activity, last_seen) | `query_only`; activity no-op and `_session` write-free in demo; test hashes every table before/after a full crawl |
| Admin/sign-in/setup brute force from the internet | Those routes are HIDDEN; the built-ins can't sign in (disabled / unusable password); no admin account exists |
| Visitor tracking | No cookie, no session row, no activity, no IP in the security log; limits keyed by a salted hash in memory |
| CPU exhaustion via PDFs | PREVIEW limits per address and 2 at once server-wide |
| Outside contact (SSRF via Health Link paste, OIDC...) | Routes refused, and `net` refuses everything in demo |
| Cross-site pages using a visitor's browser | No cookie, so nothing ambient; CSRF header check stays for POSTs; data is fictional |
| Stored XSS via the demo data | Generated by our own script, fixed strings; pages already escape |
| Pages served by nginx around the policy | Demo start requires the app to serve pages (5.3) |

## 7. Testing

Unit (`tests/test_demo_mode.py`, TestClient with `config.DEMO` patched, a demo install made by the start path):
- `test_every_route_has_a_demo_verdict`: `set(route_policy.DEMO) == set(test_security_refresh.ROUTES)`.
- `test_refused_routes`: for every READ_ONLY route, a request with a plausible body is 403 with `demo_read_only`;
  every HIDDEN route 404; with and without a cookie (a forged session cookie is ignored).
- `test_nothing_a_visitor_does_changes_the_database`: hash every table's rows, call every ALLOW and PREVIEW route
  (ids from the demo profile), and every READ_ONLY route, then hash again: identical. Includes
  `GET …/documents/{doc}` and `…/tax-report`, which write outside demo.
- `test_query_only_catches_a_write`: a test-only route that writes, marked ALLOW, gets 403 and the error log line.
- `test_start_refuses_real_data`: a data folder with a normal account, another profile, or a linked build: start
  exits with the message; with only the demo: starts.
- `test_visitor_only_in_demo`: demo accounts present, `config.DEMO` false: no cookie is 401 everywhere; `/api/login`
  as `demo` or `demo-owner` fails.
- `test_no_outside_contact`: `net.connection` with any permit raises `Refused` in demo.
- `test_reset`: two resets with `--end` a day apart: same profile id, dates end on the new day, row counts the same
  (no accumulation of journal, doses, watch summaries), documents' ids kept.
- `test_demo_data_fills_every_page`: after `demo.add`, each part in `export.PARTS`, insurance, person, emergency card
  and key documents is non-empty.
- `test_limits`: the 601st request in 5 minutes from one address is 429; the 7th PDF in a minute is 429; a third
  concurrent render waits then 503.
- `test_security_log_has_no_address`: a refused request's `_audit` line has no `ip`.

Browser (`tests/browser_check.py`, new part `demo`, its own app start with `SANGUITY_DEMO=1` and
`SANGUITY_SERVE_STATIC=1`): opening `/` lands on the Overview with the banner; each tab draws (no console errors);
the drawer opens a lab; Compare and the heatmap draw; the command palette opens; the visit summary preview and PDF
download; a change on Settings shows the read-only toast and the value stays; leaving Labs → Latest shows no toast;
`setup.html` and `admin.html` are 404; `login.html` goes to the Overview; axe passes on the banner and the toast in
both themes.

## 8. Slices (one PR each, in order)

1. **route_policy + demo table + query_only** (or reuse it if #1339's slice 1 landed): `route_policy.py`, the guard
   hook, `config.DEMO`, the exhaustive test. Done when: with `config.DEMO` patched, every non-allowed route is
   refused and the database hash test passes (using a demo made by `demo.add`).
2. **Visitor and start checks**: built-in accounts, `visitor_session`, start refusal, `/api/me` demo flag, login
   refusals in normal mode, `_audit` without ip, activity no-op. Done when: the start, visitor-only-in-demo and
   security-log tests pass.
3. **No outside contact and threads**: `net` refusal, lifespan threads, pages required. Done when: the outside test
   passes and demo start without page serving is refused.
4. **Nightly reset**: `clear_profile` factored from `delete_profile`, `demo.reset`, the thread, `manage demo reset`,
   meta `demo_built`. Done when: the reset test passes and `delete_profile`'s existing tests still do.
5. **Demo data for every page**: generator parts, `own_parts` passing them all. Done when: the fill test passes,
   `tests/test_performance.py` budgets unchanged for `--big`.
6. **The pages**: banner, refusal toast, background calls, Settings note, You page, login redirect. Done when: the
   `demo` browser_check part passes, axe clean.
7. **Limits and docs**: the limiter, README, security review, database.md. Done when: the limits test passes and the
   docs name every verdict class.

## 9. Owner decisions

1. **The visitor's role.** (a) Viewer, as proposed: the pages show what a viewer sees, edit buttons hidden; two walls
   (role and table) against writes. (b) Editor: forms and buttons visible so visitors see how adding things works,
   every save refused by the table; one wall fewer, more "refused" moments, and editor-only reads (export, edits,
   watch receiver secret) to classify. **Pick: (a) viewer.** (reviewer: answered by the owner on 2026-12-11, "read-only as designed".)
2. **Personal settings in the demo.** (a) Refused like every write; the light/dark switch still works per browser.
   (b) The proposal's browser-only settings: a shim in `util.js`, but the server applies some (units in the PDFs), so
   page and PDF would disagree. (c) An ephemeral account per visit so settings save for that visit: account creation
   open to the internet, sweeps, more writes. **Pick: (a).** (reviewer: answered by the owner on 2026-12-11; (c) went
   to ROADMAP as an idea.)

Designer's calls (not questions): cookieless visitor instead of per-visit sessions (4.1 C; the proposal's session
cap, two-hour sessions and sweep become unnecessary); in-app daily reset instead of an external cron; `login.html`
redirects instead of 404; the limit numbers in 5.7; generated PNGs for journal and card photos.

## Shared with the sharing port (#1339)

Both features are "a mode in which only a listed set of routes and pages answers". They share
`server/route_policy.py`: one matcher (`route_of`, from the app's own routes, so templates match
`test_security_refresh.ROUTES` keys), one Verdict type, a table per mode, `pages(mode)`, and one test helper that
asserts each table against `api_routes()`. The sharing table is tiny (two routes, ALLOW; everything else HIDDEN);
the demo table is exhaustive. Demo mode refuses to start with the sharing port set (no share links exist in a demo).
