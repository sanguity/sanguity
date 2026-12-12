# Sharing port, slice 1: the SHARING table and the listener mode — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A request whose ASGI scope carries the sharing listener's mark (`scope["sanguity.listener"] == "sharing"`) reaches only `POST /api/share/view` and `GET|HEAD /api/profiles/{pid}/calendar.ics`; every other path, API or page, gets the share route's bare `Not found.` 404, before routing, with no session and no security-log line.

**Architecture:** Adds the sharing mode to `server/route_policy.py`, which demo-mode slice 1 creates (overview F1): a `SHARING` table (ALLOW entries only; anything absent is HIDDEN for every method), `pages("sharing")` (the share page and exactly the files it loads, for slice 3's listener to serve), and the mark read by `mode_of(scope)`. `main.guard` answers a sharing-mode refusal with `routes_share_links._bare()` through its usual `/api/` header tail, so a refused route and a wrong token are indistinguishable; `_session` and the once-only replay read no cookie in that mode. No listener, setting, schema step or page in this slice (those are slices 2-6).

**Tech Stack:** Python 3.12, FastAPI/Starlette middleware, `unittest` scripts with `fastapi.testclient.TestClient`.

**Spec:** `docs/superpowers/specs/2026-12-11-sharing-port-design.md` (§5.3 `Only` rules, §5.4 first two bullets, §7 first two tests, §8 slice 1, "Shared with demo mode"); `docs/superpowers/specs/2026-12-11-demo-mode-design.md` §5.3 and §8 slice 1 (the module this slice extends); `docs/superpowers/specs/2026-12-11-0.4.0-overview.md` §2 F1, §4 Wave 0 item 2.

## Precondition

demo-mode slice 1 has merged into `dev` (overview §4: Wave 0 item 1 before item 2). Before Task 1, check: `test -f server/route_policy.py && grep -n "def route_of\|class Verdict\|def verdict\|def pages" server/route_policy.py`. If it is absent, stop and tell the lead: this slice does not build the module (the demo design's "or reuse it if #1339's slice 1 landed" is overruled by the overview's landing order).

## Drift from the designs (checked against `dev` on 2026-12-12, after 0.3.1-0.3.7)

| Design says | Today | Handling |
|---|---|---|
| `main.guard` :330, `_foreign_host` :261, `_same_site` :227, `_session` :437, `get_db` :376, `need` :522 | Same lines | None |
| `_start_session` :544; `PAGES` :2232; static serving :2196-2229 (demo §3) | :557; :2365; :2329-2363 | Line numbers only; this slice touches none of them |
| `test_security_refresh.ROUTES` has 264 pairs, 10 PATCH (demo §3.1) | 265 pairs, 11 PATCH | No effect: the three sharing keys exist unchanged |
| `SHARING = {POST share/view, GET calendar.ics}` (two entries) | `calendar.ics` is one route with `methods=["GET", "HEAD"]` (`routes_calendar.py:138`); `ROUTES` lists only its GET because `test_every_route_is_listed_with_what_it_needs` drops HEAD from routes with another method | `SHARING` has three keys, HEAD explicit; the table test checks each key against the route's real methods, and its non-HEAD keys against `ROUTES` |
| demo's `verdict`: "absent = HIDDEN for GET/HEAD, READ_ONLY else" | (module not yet written) | Wrong for sharing: a POST outside the table would get demo's 403 "read-only demo" answer. Task 1 makes the absent verdict per mode: HIDDEN for every method in "sharing" |
| demo's HIDDEN answer: JSON `{"detail": "Not found."}` | `routes_share_links._bare()` (:85) is `text/plain` `Not found.\n`, `no-store` | In "sharing" mode guard answers with `_bare()` so a refused route equals a wrong token's 404 (spec §5.3 `Only`, §6 "Token enumeration") |
| demo's hook places the mode inline in `guard` | No named function in the design | Task 1 adds `route_policy.mode_of(scope)`; if demo's slice already has one under another name, use that name |
| `_ask` :93; `share_links.viewed` :253; `config.public_address/given_base` :346-359; `__main__.https_server` :81, `serve_once_started` :90; `https_guard.RULES` :23; `deploy/check.py` `OPTIONAL_PORTS` :148; `server_settings.RISKY` a set | :94; :261; :387/:396; :111/:122; :24; :153; `RISKY` is now a dict `{group: name}` (:429) | Later slices (2-4); recorded here so their plans start from it |
| share.html loads tokens/base/app.css, theme/util/dates/ranges/chartkit/units/lab-ledger/share.js, sprite, manifest, apple-touch-icon | Same list; the CSS names two fonts, `fonts/inter-v4.001-latin.woff2` and `-latin-ext.woff2` | Task 1's test derives the list from the files, so it holds as they change |
| (not in the design) | `manifest.webmanifest` has `start_url: "./"` and four icons; on the sharing port `/` is 404 by design and the icons aren't served | Open owner question 1 below; Task 1 implements the recommended answer (manifest not served) |

## Global Constraints

- Deny by default: a route or page is reachable in "sharing" mode only if it is in `SHARING` / `pages("sharing")`. Nothing new any other 0.4.0 slice adds goes there.
- The mark is set only by the listener (slice 3) in the scope, never read from a header.
- Refusal answer in "sharing" mode: status 404, body `Not found.\n`, `text/plain; charset=utf-8`, `Cache-Control: no-store` — byte-identical (status, body, headers but `date`) to a wrong token's `POST /api/share/view` answer.
- No security-log (`sanguity.security`) line for a refused path in "sharing" mode (spec §5.3: scanners would flood it).
- The guard order stays: host check, then route policy, then the cross-site check.
- Tests: plain `python3 tests/test_x.py` unittest scripts, fictional data only; a new test file is added to the `Python files compile` step and as its own step in `.github/workflows/check.yml` with an `if: matrix.shard == N` (CONTRIBUTING "Run the tests"; `tests/test_ci_changes.py` fails otherwise) and listed in CONTRIBUTING's test list.
- Commits: no Co-Authored-By or other Claude attribution (project rule). Run no full suites or browser checks for this slice.

## Review Focus

1. **HEAD of the feed** (calendar apps send it): `HEAD /api/profiles/{pid}/calendar.ics?token=` with a good token answers 200 in "sharing" mode, not 404. Pinned in Task 2 `test_the_feed_answers_get_and_head`.
2. **A refused POST without `X-Sanguity`** gets the bare 404, not the cross-site 403 (which would tell a scanner the route exists). Pinned in Task 2 `test_refused_before_the_cross_site_check`.
3. **A path that matches no route** (`/api/nope`, `/api/share/view/x`, `/api//me`) and **an OPTIONS** of an allowed path get the bare 404, not FastAPI's JSON 404/405. Pinned in Task 2 `test_unknown_paths_and_methods`.
4. **A valid session cookie** sent with a sharing-mode request gives no session and no once-only replay key. Pinned in Task 2 `test_a_session_cookie_is_ignored`.
5. **Unmarked requests are unchanged**: the main app's `/api/healthz`, `/api/me` (401) and a share view behave as before. Pinned in Task 2 `test_unmarked_requests_unchanged`.

---

### Task 1: The SHARING table, `pages("sharing")` and `mode_of`

**Files:**
- Modify: `server/route_policy.py` (created by demo-mode slice 1)
- Create: `tests/test_sharing_port.py`
- Modify: `.github/workflows/check.yml` (compile list; a new step `if: matrix.shard == 1`, named "The sharing port (#1339): only share links and calendar feeds answer there", `run: python tests/test_sharing_port.py`)
- Modify: `CONTRIBUTING.md` (test list, after `test_security_refresh.py`: `python tests/test_sharing_port.py         # the sharing port (#1339): only share links and calendar feeds answer there`)

**Interfaces:**
- Consumes (demo-mode slice 1, as designed in demo §5.3; if a landed name differs, use the landed name and keep this behaviour, never rename theirs): `Verdict` with `ALLOW`, `PREVIEW`, `READ_ONLY`, `HIDDEN`; `route_of(scope) -> tuple[str, str] | None` (method, path template, matched against `main.app`'s API routes); `verdict(mode: str, method: str, template: str) -> Verdict`; `pages(mode: str) -> frozenset[str]`; the walk over `main.app`'s API routes that `route_of` uses — exposed as `route_policy.api_routes() -> list[APIRoute]` (add that name here if demo's slice kept it private).
- Produces:
  - `LISTENER = "sanguity.listener"` — the scope key; `SHARING_MODE = "sharing"`.
  - `mode_of(scope: dict) -> str | None` — `"sharing"` when `scope.get(LISTENER) == "sharing"`, else `"demo"` when `config.DEMO`, else `None` (the order demo §5.3 fixes; the updater adds `"updating"` after these).
  - `SHARING: dict[tuple[str, str], Verdict]` — exactly `{("POST", "/api/share/view"): ALLOW, ("GET", "/api/profiles/{pid}/calendar.ics"): ALLOW, ("HEAD", "/api/profiles/{pid}/calendar.ics"): ALLOW}`.
  - `verdict("sharing", method, template)` — `SHARING.get((method, template), Verdict.HIDDEN)` for any method (the absent default is per mode; demo's stays as demo designed it).
  - `pages("sharing") -> frozenset[str]` — www-relative paths, no leading slash: `share.html`; the `src`/`href` it names that are files (no `data:`, fragment cut), except `manifest.webmanifest` (owner question 1); the `fonts/…` files its three stylesheets name. Today that is 16 paths. A literal frozenset in the module (the test keeps it equal to the files; the server never parses HTML).

- [ ] **Step 1: Write the failing tests** in `tests/test_sharing_port.py`

Module header as `tests/test_security_refresh.py` lines 1-36: a docstring saying what it checks and `python3 tests/test_sharing_port.py`; its own `TMP` and the same environment variables before `from server import …`; `setUpModule`/`tearDownModule` entering one `TestClient(main.app)` for start-up. Then `class Table(unittest.TestCase)`:

```python
def test_the_sharing_table_is_three_real_routes(self):
    routes = {(m, r.path) for r in route_policy.api_routes() for m in r.methods}
    self.assertEqual(set(route_policy.SHARING), {("POST", "/api/share/view"),
        ("GET", "/api/profiles/{pid}/calendar.ics"), ("HEAD", "/api/profiles/{pid}/calendar.ics")})
    self.assertLessEqual(set(route_policy.SHARING), routes)
    self.assertEqual(set(route_policy.SHARING.values()), {route_policy.Verdict.ALLOW})

def test_everything_else_is_hidden_whatever_the_method(self):
    for r in route_policy.api_routes():
        for m in r.methods:
            if (m, r.path) not in route_policy.SHARING:
                self.assertIs(route_policy.verdict("sharing", m, r.path), route_policy.Verdict.HIDDEN, (m, r.path))
    self.assertIs(route_policy.verdict("sharing", "GET", "/api/share/view"), route_policy.Verdict.HIDDEN)

def test_the_mark_is_the_mode(self):
    self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
    with mock.patch.object(config, "DEMO", True):   # the mark first (demo §5.3)
        self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
    self.assertIsNone(route_policy.mode_of({"type": "http", "headers": [(b"sanguity-listener", b"sharing")]}))
    self.assertIsNone(route_policy.mode_of({"type": "http", "sanguity.listener": "other"}))

def test_share_page_files_match_share_html(self):
    # www/share.html's src/href (script, link, svg use), data: dropped, #fragment cut; plus url("../fonts/…") in
    # each stylesheet it links; minus manifest.webmanifest (owner question 1)
    self.assertEqual(route_policy.pages("sharing"), share_page_files())
    self.assertIn("share.html", route_policy.pages("sharing"))
    for p in route_policy.pages("sharing"):
        self.assertTrue(os.path.isfile(os.path.join(ROOT, "www", p)), p)
    self.assertFalse({"index.html", "login.html", "sw.js", "js/pwa.js", "manifest.webmanifest"} & route_policy.pages("sharing"))
```

`share_page_files()` is a module function in the test: `html.parser.HTMLParser` over `www/share.html` collecting `src` and `href` attribute values, then a regex `url\(["']?\.\./(fonts/[^"')]+)` over each `css/*.css` the page links. The `config.DEMO` patch assumes demo's slice reads `config.DEMO` at call time; if it froze the mode elsewhere, patch that.

- [ ] **Step 2: Run them to see them fail**

Run: `/opt/venv/bin/python3 tests/test_sharing_port.py`
Expected: FAIL/ERROR — `AttributeError: module 'server.route_policy' has no attribute 'SHARING'` (and `mode_of`), `verdict("sharing", …)` not HIDDEN.

- [ ] **Step 3: Implement in `server/route_policy.py`**: `LISTENER`, `SHARING_MODE`, `mode_of`, `SHARING`, the per-mode absent default in `verdict`, the `"sharing"` entry of `pages`. A comment over `SHARING`: deny by default; adding a key here puts a route on the internet (#1339), so it needs the security review's sign-off. If demo's `guard` hook reads the mark inline, replace that expression with `mode_of(request.scope)` (no behaviour change for demo).

- [ ] **Step 4: Run them to see them pass**

Run: `/opt/venv/bin/python3 tests/test_sharing_port.py && /opt/venv/bin/python3 tests/test_demo_mode.py && /opt/venv/bin/python3 tests/test_ci_changes.py`
Expected: all OK (demo's own tests unchanged by the per-mode default; the CI step has its shard).

- [ ] **Step 5: Commit**

```bash
git add server/route_policy.py tests/test_sharing_port.py .github/workflows/check.yml CONTRIBUTING.md
git commit -m "Sharing port (#1339) slice 1: the SHARING table (share view, calendar feed GET and HEAD), pages(\"sharing\") from share.html's own files, mode_of with the listener's mark first; anything else hidden in that mode, whatever the method"
```

---

### Task 2: `main.guard`, `_session` and the once-only replay in "sharing" mode

**Files:**
- Modify: `server/route_policy.py` (`not_found(mode)`)
- Modify: `server/main.py` — `guard` (:330-372), `_session` (:437)
- Test: `tests/test_sharing_port.py` (`class Marked`)

**Interfaces:**
- Consumes: Task 1's `mode_of`, `verdict`, `SHARING_MODE`, `LISTENER`; `route_of`; `routes_share_links._bare(status=404, retry=None) -> Response` (:85, unchanged).
- Produces:
  - `route_policy.not_found(mode: str) -> starlette.responses.Response` — for `"sharing"`, `routes_share_links._bare()` (imported inside the function: `routes_share_links` imports `main`); demo's HIDDEN answer stays demo's.
  - In `guard`, with `mode_of(request.scope) == "sharing"`: after `_foreign_host`, before the cross-site check, a request passes only if its path starts with `/api/`, `route_of(request.scope)` is not None and `verdict(...)` is ALLOW; otherwise `resp = route_policy.not_found("sharing")`, no `_audit`, no `call_next`, and `resp` goes through the same `/api/` header tail as any answer (so its headers equal a wrong token's). The once-only replay gets `token=None` in that mode.
  - `_session(request, db)` returns `None` before reading the cookie when `mode_of(request.scope) == "sharing"`.
  - For slice 3: `sharing.sharing_app` sets `scope[route_policy.LISTENER] = "sharing"` and gets this behaviour from `main.app`. For slice 4: these tests' link and feed will need `internet=1` once that column exists.

- [ ] **Step 1: Write the failing tests** in `class Marked(unittest.TestCase)`

Test plumbing: `marked(scope, receive, send)` — an ASGI wrapper that adds `"sanguity.listener": "sharing"` to `http` scopes and passes every scope to `main.app`; `sharing = TestClient(marked)`, `plain = TestClient(main.app)`. `setUpClass`: an owner account and a profile with `DATA` (as `test_security_refresh.Reach.setUpClass`); signed in on a third client `cls.owner` (`/api/login`), make a share link (`POST /api/profiles/{pid}/links`, `{"sections": ["visits"]}`) and a feed (`POST /api/profiles/{pid}/calendar`, `{}`), keeping each token as that test does. `BARE = (404, b"Not found.\n")`; `wrong = sharing.post("/api/share/view", json={"token": "x" * 43}, headers=H)` is the reference answer; `same(r)` asserts `r.status_code`, `r.content` and `{k: v for k, v in r.headers.items() if k != "date"}` equal `wrong`'s.

```python
def test_only_the_listed_routes(self):
    for r in route_policy.api_routes():
        path = re.sub(r"\{[^}]+\}", "1", r.path)
        for m in r.methods:
            if (m, r.path) in route_policy.SHARING:
                continue
            with self.subTest(m=m, path=r.path), self.assertNoLogs("sanguity.security", logging.WARNING):
                self.same(sharing.request(m, path, headers=H))
    for page in ("/", "/share.html", "/login.html", "/setup.html", "/sw.js", "/js/share.js", "/robots.txt"):
        r = sharing.get(page)
        self.assertEqual((r.status_code, r.content), BARE, page)   # the app serves no page there; slice 3's Only does

def test_the_share_view_answers(self):
    r = sharing.post("/api/share/view", json={"token": self.link}, headers=H)
    self.assertEqual(r.status_code, 200)
    self.assertIn("visits", r.json())
    self.assertNotIn("set-cookie", r.headers)

def test_the_feed_answers_get_and_head(self):
    for m in ("GET", "HEAD"):
        r = sharing.request(m, f"/api/profiles/{self.pid}/calendar.ics", params={"token": self.feed})
        self.assertEqual(r.status_code, 200, m)
        self.assertTrue(r.headers["cache-control"].startswith("private"), m)

def test_refused_before_the_cross_site_check(self):
    for m, path in (("POST", "/api/login"), ("POST", f"/api/profiles/{self.pid}/links"), ("DELETE", "/api/sessions/1")):
        self.same(sharing.request(m, path))                                     # no X-Sanguity
        self.same(sharing.request(m, path, headers={**H, "Origin": "https://elsewhere.example"}))

def test_unknown_paths_and_methods(self):
    for m, path in (("GET", "/api/nope"), ("POST", "/api/share/view/x"), ("GET", "/api//me"),
                    ("OPTIONS", "/api/share/view"), ("GET", "/api/share/view"), ("PUT", "/api/share/view"),
                    ("POST", f"/api/profiles/{self.pid}/calendar.ics")):
        self.same(sharing.request(m, path, headers=H))

def test_a_session_cookie_is_ignored(self):
    cookie = dict(self.owner.cookies)                       # the signed-in owner's
    r = sharing.get("/api/me", cookies=cookie)
    self.same(r)
    req = starlette.requests.Request({"type": "http", "method": "GET", "path": "/api/me", "headers":
        [(b"cookie", "; ".join(f"{k}={v}" for k, v in cookie.items()).encode())], "sanguity.listener": "sharing"})
    self.assertIsNone(main._session(req, dbm.connect()))
    with mock.patch.object(main.once, "handle", wraps=main.once.handle) as h:
        sharing.post("/api/share/view", json={"token": self.link}, headers={**H, main.once.HEADER: "k1"}, cookies=cookie)
        self.assertIsNone(h.call_args.args[2])

def test_unmarked_requests_unchanged(self):
    self.assertEqual(plain.get("/api/healthz").status_code, 200)
    self.assertEqual(plain.get("/api/me").status_code, 401)
    self.assertEqual(plain.post("/api/share/view", json={"token": self.link}, headers=H).status_code, 200)
```

- [ ] **Step 2: Run them to see them fail**

Run: `/opt/venv/bin/python3 tests/test_sharing_port.py`
Expected: FAIL — refused routes answer 401/403/405/422 or JSON 404 instead of the bare 404; `_session` returns a session; the once-only handler gets the cookie's token. Task 1's tests still pass.

- [ ] **Step 3: Implement** `route_policy.not_found`, the "sharing" branch in `main.guard` (refusal falls through to the header tail; skipped `_audit`; `token=None` for `once.handle`) and the early `return None` in `main._session`, as the Interfaces block says. Extend `guard`'s docstring with one sentence: on the sharing listener (#1339) only `route_policy.SHARING` answers, everything else is the share link's bare 404, logged nowhere.

- [ ] **Step 4: Run them to see them pass, and the neighbours**

Run: `/opt/venv/bin/python3 tests/test_sharing_port.py && /opt/venv/bin/python3 tests/test_demo_mode.py && /opt/venv/bin/python3 tests/test_security_refresh.py && /opt/venv/bin/python3 tests/test_share_links.py && /opt/venv/bin/python3 tests/test_calendar.py && /opt/venv/bin/python3 tests/test_host_check.py`
Expected: all OK.

- [ ] **Step 5: Commit**

```bash
git add server/route_policy.py server/main.py tests/test_sharing_port.py
git commit -m "Sharing port (#1339) slice 1: in the sharing listener's mode the guard answers every route but the share view and the feed with the share link's bare 404, before the cross-site check and with no security-log line; no session or once-only key is read from a cookie there"
```

## Owner's decision

**Owner's decision (2026-12-12): the manifest is not served on the sharing port, as recommended.** The question as it was put:

1. **The share page's app manifest on the sharing port.** `share.html` links `manifest.webmanifest`, whose `start_url` is `./` and whose four icons live in `icons/`. On the sharing port `/` is a 404 by design, so a clinician who taps "Add to Home Screen" gets an app that opens "Not found." (a) Don't serve the manifest there (the link fails quietly; no install offer on someone else's share page). (b) Serve it and its four icons as the design lists. **Recommended: (a)**; this plan implements (a). If the owner picks (b), Task 1 adds `manifest.webmanifest` and the manifest's icons to `pages("sharing")` and drops the exclusion from the test.
