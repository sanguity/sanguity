#!/usr/bin/env python3
"""Public demo mode (#1176): the route policy (server/route_policy.py).

- Every API route has a verdict in demo mode, written out in route_policy.DEMO: a new route fails here until it has one,
  and an entry for a route that's gone fails too.
- The verdicts themselves: what a visitor may read (ALLOW), what renders without saving (PREVIEW), what answers
  "read-only" (READ_ONLY); everything else HIDDEN.
- The policy fails closed: an unlisted GET is HIDDEN, an unlisted write READ_ONLY, an unknown mode HIDDEN for all.
- Which pages and folders of www/ the demo serves, and none other.
- The guard (main.guard) applies it: after the host check, before the cross-site check; a refusal carries the API's
  headers; the verdict of a request let through is kept in the scope; outside a mode nothing changes.
- The second wall: in demo mode a request's database connection can't write (query_only), so a write that gets past
  the table answers "read-only" and is logged; the reads and previews a visitor makes write nothing (activity, session
  use, a summary's questions), and signing out does nothing. Outside demo a write is saved as before.
- Start: demo mode starts only on an install that holds nothing but the demo; it makes the built-ins and the demo
  profile once.
- Visitor: every demo request is the built-in viewer, cookie or none, and a broken demo is a 500.
- Outside demo: no cookie is no one, and the built-ins never sign in.
- Security log: no address in demo.
- No outside contact: in demo every way out refuses before any lookup, and the outbound proxy isn't asked.
- Workers: only the import and OCR workers run in demo.
- Limits: per address 600 API requests in 5 minutes and 6 renders a minute, 2 renders at once server-wide, no address kept.
- Serving: demo mode starts only where the app serves its own pages, and a refused start writes nothing.
- Proxies: demo mode starts only when FORWARDED_ALLOW_IPS names addresses, never every address (*, also the
  default SANGUITY_DEPLOYMENT=release gives); outside demo mode * starts as before.

Fictional data only.

  python3 tests/test_demo_mode.py
"""
import asyncio, contextlib, hashlib, inspect, io, json, os, re, sqlite3, subprocess, sys, tempfile, time, unittest, zipfile
from datetime import date
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to classify


def data_env(tmp: str) -> dict[str, str]:
    """The environment that points the app at data folder tmp."""
    return dict(SANGUITY_DATA=tmp, SANGUITY_RECORDS=os.path.join(tmp, "records"), SANGUITY_BUILD=os.path.join(tmp, "no-build"),
                SANGUITY_WATCH_FILE=os.path.join(tmp, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(tmp, "www"),
                SANGUITY_BACKUPS=os.path.join(tmp, "backups"), SANGUITY_WATCH_KEYS=os.path.join(tmp, "watch-keys", "keys.json"),
                PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(tmp, "keys", "data_key"),
                SANGUITY_SERVE_STATIC="1")   # the app serves www/ itself, so the guard's page refusals are seen


os.environ.update(data_env(TMP))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import Depends, HTTPException, Request, Response                                      # noqa: E402
from fastapi.testclient import TestClient                        # noqa: E402

from server import accounts, alerts, clock, config, db as dbm, demo, demo_limits as dl, look, main, net, records, route_policy as rp, security as sec, server_settings, taxreport, visitprep, whats_new  # noqa: E402
import given   # noqa: E402  (#1158: a setting as the app holds it)

H = {"X-Sanguity": "1"}
PW = {"vera": "maple tunnel brisk saddle"}   # fictional
CTX = VERA = NOBODY = PID = VISITOR = None

P = "/api/profiles/{pid}"
EXPECTED_ALLOW = {("GET", p) for p in (
    "/api/me", "/api/healthz", "/api/lab-names", "/api/lab-test-pages", "/api/settings/user", "/api/settings/user/sections",
    "/api/diagnostic", "/api/explanations", "/api/household",
    *(P + x for x in ("/data", "/details", "/visit-workouts", "/watch", "/watch/ecg/{name}", "/documents", "/documents/{doc}",
                      "/documents/{doc}/{part:path}", "/document-text/{doc}", "/imports", "/labmaps", "/settings",
                      "/settings/sections", "/calendar", "/journal", "/journal/photos/{photo_id}", "/summary", "/emergency",
                      "/costs/tax-report", "/person", "/medications/reminders", "/medications/doses",
                      "/medications/entries", "/medications/supply", "/insurance", "/insurance/{iid}/{side}", "/requests", "/appeals", "/latest/seen",
                      "/members", "/doc-tags", "/doc-rules", "/doc-zip", "/prep", "/prep/{prep_id}/candidates", "/prep/{prep_id}/match",
                      "/news", "/news/import/{iid}")))} | {("HEAD", P + "/documents/{doc}"), ("POST", "/api/logout")}
EXPECTED_PREVIEW = {("POST", P + x) for x in ("/summary/preview", "/summary/pdf", "/summary/lab-day", "/emergency/preview",
                                              "/emergency/pdf", "/emergency/image", "/documents/search")}
EXPECTED_READ_ONLY = {
    ("POST", "/api/profiles"), ("POST", "/api/me/password"), ("POST", "/api/me/reauth"),
    ("POST", "/api/me/reauth/passkey/options"), ("POST", "/api/me/reauth/passkey"),
    ("PUT", "/api/settings/user/{key}"), ("POST", "/api/settings/user/reset"),
    ("PUT", P + "/settings/{key}"), ("DELETE", P + "/settings/{key}"), ("POST", P + "/settings/reset"),
    ("PUT", P + "/settings/{key}/name"),
    ("POST", P + "/calendar"), ("POST", P + "/calendar/rotate"), ("PATCH", P + "/calendar"), ("DELETE", P + "/calendar"),
    ("DELETE", P + "/calendar/{feed_id}"),
    ("PUT", P + "/latest/seen"), ("DELETE", P + "/members/{uid}"),   # (visit-prep 5, #1668: PUT …/summary/questions removed; owner OK 2026-12-17)
    ("POST", P + "/prep"), ("POST", P + "/prep/{prep_id}/items"), ("PUT", P + "/prep/{prep_id}/items/{iid}"),
    ("DELETE", P + "/prep/{prep_id}/items/{iid}"),
    ("POST", P + "/prep/{prep_id}/carry"), ("PUT", P + "/news/seen"),
    ("PUT", P + "/doc-views"),
    ("PUT", P + "/appeals/{aid}/show")}   # saved views of Documents, each account's own (documents 5, #1402)  # owner OK 2026-12-18; an appeal's feed choice, a viewer's own (claim appeals 2, #1673)  # owner OK 2026-12-18; visit prep: a viewer's own items and a prep row (visit-prep 3, #1668)  # owner OK 2026-12-17; carry (visit-prep 7, #1668)  # owner OK 2026-12-17; what's new's Done (whats-new 1, #1670)  # owner OK 2026-12-18


def setUpModule():   # the app's start-up once; the demo made by the start path, and vera, a viewer for normal mode
    global CTX, VERA, NOBODY, PID, VISITOR
    CTX = TestClient(main.app, raise_server_exceptions=False).__enter__()
    db = dbm.connect()
    with demo_on():
        demo.check_install(db)   # the test's own data folder holds nothing yet
        VISITOR = demo.start(db)
    PID = demo.profile_id(db)
    with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
        uid = accounts.create(db, "vera", password=PW["vera"])[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid, PID))
        db.close()
        VERA = TestClient(main.app, raise_server_exceptions=False)
        r = VERA.post("/api/login", json={"username": "vera", "password": PW["vera"]}, headers=H)
        assert r.status_code == 200, r.text
    NOBODY = TestClient(main.app, raise_server_exceptions=False)


def tearDownModule():
    CTX.__exit__(None, None, None)


@contextlib.contextmanager
def demo_on():
    # weakened: demo mode on for this test
    with mock.patch.object(config, "DEMO", True), \
            mock.patch.object(dl, "LIMITS", dl.Limits()):   # weakened: a count of its own, so the tests' many requests from one address don't add up to the limit
        yield


@contextlib.contextmanager
def extra_route(method: str, path: str, endpoint, verdict: rp.Verdict):
    """A route of the tests' own on main.app for the block, with its verdict in the demo's table."""
    main.app.add_api_route(path, endpoint, methods=[method])
    added = main.app.router.routes[-1]
    rp.forget_routes()
    try:
        with mock.patch.dict(rp.DEMO, {(method, path): verdict}):
            yield added
    finally:
        main.app.router.routes.remove(added)
        rp.forget_routes()


def fill(template): return re.sub(r"\{[^}:]+(:path)?\}", "1", template)
def scope(method, path, **more): return {"type": "http", "method": method, "path": path, "root_path": "", "app": main.app, **more}


class Table(unittest.TestCase):
    def test_every_route_has_a_demo_verdict(self):
        self.assertEqual(rp.unclassified("demo", main.app), (set(), set()))
        self.assertEqual(len(rp.DEMO), 337)   # result_day: POST …/edits/result-day and POST …/look/dates (HIDDEN, editors') (needs-a-look 8, #1671)  # owner OK 2026-12-22; unit choices: POST …/look/units and DELETE …/look/units/{cid} (HIDDEN, editors') (needs-a-look 4, #1648)  # owner OK 2026-12-18; refill 4 (#1667): …/medications/supply's read (ALLOW) and its three writes (HIDDEN)  # owner OK 2026-12-18; one-click update's four, HIDDEN (updater 2, #1598)  # owner OK 2026-12-18; a saved view of Documents (READ_ONLY) (documents 5, #1402)  # owner OK 2026-12-18; 266, Waiting for you's two (needs-a-look 1), explanations (#1520), the Documents tab's list (documents 1) Household's (household 1), a document's lab results read (scanned lab results 2), a scanned read's decisions and page pictures (scanned lab results 3), documents added and a document deleted (documents 2), a document's details, the document tags' five, the bulk change and the zip (documents 3), a document's links made and taken off (documents 3b, #1766), visit prep's seven: its read, a prep made and an item added, changed or removed (READ_ONLY), a prep moved or removed (HIDDEN) (visit-prep 3, #1668)  # owner OK 2026-12-14 (#1766): two HIDDEN link routes  # owner OK 2026-12-17 (#1668): visit prep's seven  # visit-prep 5 (#1668): PUT …/summary/questions removed (the drafts moved into visit prep), owner OK 2026-12-17  # visit prep's candidates: what may be pulled in since the last visit, a viewer's read (visit-prep 6, #1668)  # owner OK 2026-12-17  # visit prep after the visit: the visits offered (ALLOW), carry (READ_ONLY), a follow-up from an item (HIDDEN) (visit-prep 7, #1668)  # owner OK 2026-12-17  # what's new since the last import: what others' imports brought, all and one import's (ALLOW), Done's marker (READ_ONLY) (whats-new 1, #1670)  # owner OK 2026-12-18  # Waiting for you's answers: POST …/look/marks and DELETE …/look/marks/{mid} (HIDDEN, editors') (needs-a-look 2, #1671)  # owner OK 2026-12-18  # documents 4 (#1402): the rules' list (ALLOW), make, change, delete, apply and its undo (HIDDEN), owner OK 2026-12-18  # appeals of claims: the list (ALLOW), add, change, remove (HIDDEN) (claim appeals 1, #1673)  # owner OK 2026-12-18  # the lab spreadsheet template, HIDDEN as the upload limits: no uploads in demo (spreadsheet columns 1, #1383)  # owner OK 2026-12-18  # off-site copies' eleven, HIDDEN: an admin's, and nothing leaves the demo (off-site 4, #156)  # owner OK 2026-12-18

    def test_the_verdicts(self):
        by = lambda v: {k for k, x in rp.DEMO.items() if x is v}
        self.assertEqual(by(rp.ALLOW), EXPECTED_ALLOW)          # 49: refill 4's …/medications/supply read (#1667)  # owner OK 2026-12-18; the document tags read and the zip (documents 3, #1401; owner answer 1), visit prep's read (visit-prep 3, #1668)  # owner OK 2026-12-17; visit prep's candidates (visit-prep 6, #1668)  # owner OK 2026-12-17; visit prep's visits offered, GET …/prep/{prep_id}/match (visit-prep 7, #1668)  # owner OK 2026-12-17; what's new, GET …/news and …/news/import/{iid} (whats-new 1, #1670)  # owner OK 2026-12-18; the document rules read, GET …/doc-rules (documents 4, #1402)  # owner OK 2026-12-18; the appeals of claims read, GET …/appeals (claim appeals 1, #1673)  # owner OK 2026-12-18
        self.assertEqual(by(rp.PREVIEW), EXPECTED_PREVIEW)      # 7
        self.assertEqual(by(rp.READ_ONLY), EXPECTED_READ_ONLY)  # 26 (documents 5, #1402: PUT …/doc-views; owner OK 2026-12-18) (visit-prep 5, #1668: the drafts' PUT removed; owner OK 2026-12-17; whats-new 1, #1670: PUT …/news/seen; owner OK 2026-12-18; claim appeals 2, #1673: PUT …/appeals/{aid}/show; owner OK 2026-12-18)
        self.assertEqual(len(by(rp.HIDDEN)), 255)   # result_day: POST …/edits/result-day and POST …/look/dates, editors' (needs-a-look 8, #1671); unit choices: POST …/look/units and DELETE …/look/units/{cid}, editors' (needs-a-look 4, #1648)  # owner OK 2026-12-18; refill 4 (#1667): …/medications/supply's PUT and its counts' POST and DELETE  # owner OK 2026-12-18; one-click update's four, HIDDEN (updater 2, #1598)  # owner OK 2026-12-18; documents added and a document deleted (documents 2, #1400), a document's details, the four document tag writes and the bulk change (documents 3, #1401), a document's links made and taken off (documents 3b, #1766), a visit prep moved or removed (visit-prep 3, #1668)  # owner OK 2026-12-14 (#1766): two HIDDEN link routes  # owner OK 2026-12-17 (#1668): two HIDDEN prep routes  # a follow-up from a visit prep item (visit-prep 7, #1668)  # owner OK 2026-12-17  # Waiting for you's answers: POST …/look/marks and DELETE …/look/marks/{mid} (HIDDEN, editors') (needs-a-look 2, #1671)  # owner OK 2026-12-18  # documents 4 (#1402): the rules' list (ALLOW), make, change, delete, apply and its undo (HIDDEN), owner OK 2026-12-18  # an appeal of a claim added, changed or removed: an editor's (claim appeals 1, #1673)  # owner OK 2026-12-18  # the lab spreadsheet template, HIDDEN as the upload limits: no uploads in demo (spreadsheet columns 1, #1383)  # owner OK 2026-12-18  # off-site copies' eleven, HIDDEN: an admin's, and nothing leaves the demo (off-site 4, #156)  # owner OK 2026-12-18
        self.assertLessEqual({("GET", "/api/profiles/{pid}/look"), ("GET", "/api/profiles/{pid}/look/count"),
                              ("POST", "/api/profiles/{pid}/look/marks"), ("DELETE", "/api/profiles/{pid}/look/marks/{mid}"),
                              ("POST", "/api/profiles/{pid}/look/units"), ("DELETE", "/api/profiles/{pid}/look/units/{cid}")}, by(rp.HIDDEN),   # (needs-a-look 4, #1648) owner OK 2026-12-18
                             "Waiting for you is an editor's (demo-mode §5.3)")

    def test_route_of_finds_each_route(self):
        for m, t in rp.api_pairs(main.app):
            self.assertEqual(rp.route_of(scope(m, fill(t))), (m, t))
        self.assertIsNone(rp.route_of(scope("GET", "/api/nothing")))
        self.assertIsNone(rp.route_of(scope("HEAD", "/api/me")))   # a GET route answers no HEAD

    def test_verdict_fails_closed(self):
        self.assertIs(rp.verdict("demo", "GET", None), rp.HIDDEN)
        self.assertIs(rp.verdict("demo", "GET", "/api/not-a-route"), rp.HIDDEN)
        self.assertIs(rp.verdict("demo", "POST", "/api/not-a-route"), rp.READ_ONLY)
        self.assertIs(rp.verdict("no-such-mode", "GET", "/api/me"), rp.HIDDEN)

    def test_mode_of(self):
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertIsNone(rp.mode_of(scope("GET", "/")))
        with mock.patch.object(config, "DEMO", True):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertEqual(rp.mode_of(scope("GET", "/")), "demo")
            self.assertEqual(rp.mode_of(scope("GET", "/", **{"sanguity.listener": "sharing"})), "sharing")

    def test_pages(self):
        self.assertEqual({p for p in rp.pages("demo") if p.endswith(".html")}, {"index.html", "account.html", "settings.html", "summary.html", "guide.html",
                                            "providers.html", "sharing.html", "login.html", "household.html", "help.html"})
        for path in ("/", "/index.html", "/login.html", "/css/app.css", "/js/app.js", "/fonts/x.woff2", "/icons/i.svg",
                     "/manifest.webmanifest", "/sw.js"):
            self.assertTrue(rp.served("demo", path), path)
        for path in ("/setup.html", "/admin.html", "/import.html", "/sources.html", "/connect.html", "/share.html",
                     "/connect/return", "/ok.json", "/css/../setup.html"):
            self.assertFalse(rp.served("demo", path), path)
        self.assertFalse(rp.served("no-such-mode", "/"))
        self.assertEqual(rp.pages("no-such-mode"), frozenset())

    def test_help_is_served_in_the_demo(self):
        # (#1689) Help, in every visitor's menu, holds no records: the demo serves it and its script, as the app does
        self.assertTrue(rp.served("demo", "/help.html"))
        self.assertTrue(rp.served("demo", "/js/help.js"))
        self.assertIn("help.html", main.PAGES)



def copy_of_install():
    """The test install's database in memory, without vera: only the demo, to change without touching the shared one."""
    src, out = dbm.connect(), sqlite3.connect(":memory:", isolation_level=None)
    src.backup(out)
    src.close()
    out.row_factory = sqlite3.Row
    out.execute("DELETE FROM memberships WHERE user_id=(SELECT id FROM users WHERE username='vera')")
    out.execute("DELETE FROM users WHERE username='vera'")
    return out


def start_app(tmp, env, before=""):
    """The app's start-up (main.lifespan) in a process of its own on data folder tmp; inside, the threads' names."""
    for d in ("records", "keys", "backups", "watch-keys"):
        os.makedirs(os.path.join(tmp, d), exist_ok=True)
    script = (f"import asyncio, sys, threading; sys.path.insert(0, {ROOT!r})\n"
              "from server import db as dbm, main\n" + before +
              "async def go():\n    async with main.lifespan(main.app):\n"
              "        print('THREADS', *sorted(t.name for t in threading.enumerate()), flush=True)\n"
              "asyncio.run(go())\n")
    return subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp), **env},
                          capture_output=True, text=True, timeout=400)   # a demo start runs the generator (up to 300 s)


class Start(unittest.TestCase):
    def test_a_demo_install_has_its_built_ins(self):
        db = dbm.connect()
        v = db.execute("SELECT * FROM users WHERE username='demo'").fetchone()
        o = db.execute("SELECT * FROM users WHERE username='demo-owner'").fetchone()
        self.assertEqual((v["id"], v["is_admin"], v["disabled"], v["must_change_pw"]), (VISITOR, 0, 0, 0))
        self.assertEqual((o["is_admin"], o["disabled"]), (0, 1))
        self.assertEqual((dbm.meta_get(db, "demo_visitor"), dbm.meta_get(db, "demo_owner")), (str(VISITOR), str(o["id"])))
        role = lambda uid: [tuple(r) for r in db.execute("SELECT profile_id, role FROM memberships WHERE user_id=?", (uid,))]
        self.assertEqual(role(VISITOR), [(PID, "viewer")])
        self.assertEqual(role(o["id"]), [(PID, "owner")])
        self.assertEqual(dbm.meta_get(db, "demo_built"), clock.today().isoformat())   # start makes it for the app's today

    def test_start_again_adds_nothing(self):
        db = dbm.connect()
        count = lambda: [db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("users", "profiles", "memberships")]
        before = count()
        with demo_on():
            self.assertEqual(demo.start(db), VISITOR)
        self.assertEqual(count(), before)
        self.assertEqual(demo.profile_id(db), PID)

    def test_start_outside_demo_refuses(self):   # fail closed: start never makes the visitor on a normal install
        with mock.patch.object(config, "DEMO", False), self.assertRaises(RuntimeError):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            demo.start(dbm.connect())

    def test_only_the_demo_is_demo_only(self):
        self.assertEqual(demo.found(copy_of_install()), [])   # its own built-ins and profile are the demo
        for what, sql in (("an account", "INSERT INTO users(username, pw_hash, created) VALUES('olive', 'x', 0)"),
                          ("a profile", "INSERT INTO profiles(name, created) VALUES('Olive', 0)"),
                          ("a setup build", "UPDATE profiles SET linked_build=1"),
                          ("an upload", f"INSERT INTO uploads(profile_id, created, state) VALUES({PID}, 0, 'ready')")):
            db = copy_of_install()
            db.execute(sql)
            self.assertEqual(demo.found(db), [what], what)
        db = copy_of_install()
        up = db.execute(f"INSERT INTO uploads(profile_id, created, state) VALUES({PID}, 0, 'ready')").lastrowid
        db.execute("INSERT INTO jobs(profile_id, upload_id, state, created) VALUES(?, ?, 'done', 0)", (PID, up))
        self.assertEqual(demo.found(db), ["an upload", "a job"])
        with mock.patch.object(demo.prof, "build_version", lambda: "1:1|-"):   # a build on disk: bootstrap would load it
            self.assertEqual(demo.found(copy_of_install()), ["a setup build"])

    def test_check_install_stops_with_the_message(self):
        with demo_on(), self.assertRaises(SystemExit) as stop:
            demo.check_install(dbm.connect())   # the shared install holds vera
        self.assertEqual(str(stop.exception), demo.NOT_DEMO_ONLY_SAID)

    def test_a_demo_that_cant_be_made_stops_the_start(self):
        # weakened: start is made to fail only to prove on_start stops the process; no real input makes it fail on demand
        with demo_on(), mock.patch.object(demo, "start", side_effect=demo.DemoError("The demo couldn't be made: boom")), \
                self.assertRaises(SystemExit) as stop:
            demo.on_start(dbm.connect())
        self.assertEqual(str(stop.exception), "The demo couldn't be made: boom")

    def test_the_app_refuses_to_start_on_real_records(self):   # the lifespan's own call, exit code 1
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-start-")
        r = start_app(tmp, {"SANGUITY_DEMO": "1"}, before=(
            "dbm.init(); c = dbm.connect()\n"
            "c.execute(\"INSERT INTO users(username, pw_hash, created) VALUES('olive', 'x', 0)\"); c.close()\n"))
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(demo.NOT_DEMO_ONLY_SAID, r.stderr)
        self.assertNotIn(demo.STARTED_SAID, r.stdout)


class Guard(unittest.TestCase):
    def test_refused_routes(self):
        with demo_on():
            for c in (VERA, NOBODY):
                for (m, t), v in rp.DEMO.items():
                    if v not in (rp.READ_ONLY, rp.HIDDEN):
                        continue
                    r = c.request(m, fill(t), headers=H, json={} if m not in ("GET", "HEAD") else None)
                    self.assertEqual(r.status_code, 403 if v is rp.READ_ONLY else 404, (m, t))
                    self.assertEqual(r.headers["Cache-Control"], "no-store", (m, t))
                    if m != "HEAD":
                        self.assertEqual(r.json(), {"detail": rp.READ_ONLY_SAID, "code": "demo_read_only"} if v is rp.READ_ONLY
                                         else {"detail": "Not found."}, (m, t))

    def test_a_method_a_route_doesnt_answer_is_hidden(self):   # route_of matches nothing: fail closed
        with demo_on():
            for m, path in (("POST", "/api/me"), ("DELETE", "/api/healthz"), ("GET", "/api/no-such-route")):
                r = VERA.request(m, path, headers=H)
                self.assertEqual((r.status_code, r.json()), (404, {"detail": "Not found."}), (m, path))
                self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_refused_before_the_cross_site_check(self):
        with demo_on():
            r = VERA.put(f"/api/profiles/{PID}/latest/seen", json={})   # no X-Sanguity
            self.assertEqual(r.json()["code"], "demo_read_only")

    def test_allowed_routes_answer(self):
        with demo_on():
            self.assertEqual(VERA.get(f"/api/profiles/{PID}/members").status_code, 200)
            self.assertEqual(NOBODY.get("/api/me").status_code, 200)   # the visitor (slice 2)

    def test_the_verdict_is_kept_for_later(self):
        seen = []

        def endpoint(request: Request):
            seen.append(request.scope["sanguity.verdict"])
            return {}
        with demo_on(), extra_route("GET", "/api/test-only/verdict", endpoint, rp.PREVIEW):
            NOBODY.get("/api/test-only/verdict")
        self.assertEqual(seen, [rp.PREVIEW])

    def test_no_verdict_outside_a_mode(self):
        seen = []

        def endpoint(request: Request):
            seen.append(request.scope.get("sanguity.verdict", "absent"))
            return {}
        with mock.patch.object(config, "DEMO", False), extra_route("GET", "/api/test-only/verdict", endpoint, rp.PREVIEW):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            NOBODY.get("/api/test-only/verdict")
        self.assertEqual(seen, ["absent"])

    def test_pages_not_served_in_demo(self):
        with demo_on():
            for page in ("/setup.html", "/admin.html", "/share.html", "/connect/return"):
                self.assertEqual(NOBODY.get(page).json(), {"detail": "Not found."}, page)

    def test_a_folder_itself_is_no_listing(self):   # served("demo", "/js/") is True: the folder answers 404 all the same
        with demo_on():
            for path in ("/js/", "/css/", "/fonts/", "/icons/"):
                r = NOBODY.get(path)
                self.assertEqual(r.status_code, 404, path)
                self.assertNotIn("app.js", r.text, path)

    def test_under_a_url_base(self):   # (#1159) the guard sees the path without the base
        with demo_on(), mock.patch.object(server_settings, "in_force", lambda: {"URL_BASE": "/sanguity"}):
            self.assertEqual(NOBODY.get("/sanguity/setup.html").json(), {"detail": "Not found."})
            self.assertEqual(NOBODY.get("/sanguity/api/setup").json(), {"detail": "Not found."})
            self.assertEqual(NOBODY.get("/sanguity/api/healthz").status_code, 204)
            r = VERA.put(f"/sanguity/api/profiles/{PID}/latest/seen", json={}, headers=H)
            self.assertEqual((r.status_code, r.json()["code"]), (403, "demo_read_only"))
            self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_an_unknown_mode_refuses_everything(self):
        async def marked(scope, receive, send):
            await main.app({**scope, "sanguity.listener": "no-table-yet"}, receive, send)
        c = TestClient(marked)   # never `with`: that would run the app's start-up a second time
        self.assertEqual(c.get("/api/healthz").status_code, 404)
        self.assertEqual(c.get("/index.html").json(), {"detail": "Not found."})

    def test_normal_mode_is_untouched(self):
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertEqual(NOBODY.get("/api/setup").status_code, 200)
            self.assertEqual(NOBODY.get("/setup.html").status_code, 200)
            r = VERA.put(f"/api/profiles/{PID}/latest/seen", json={}, headers=H)
            self.assertNotEqual((r.json() or {}).get("code"), "demo_read_only")
            r = VERA.put(f"/api/profiles/{PID}/latest/seen", json={})   # the cross-site check as before
            self.assertEqual(r.json(), {"detail": "Request refused (cross-site check)."})


def fake_request(**scope):
    return Request({"type": "http", "method": "POST", "path": "/api/login", "headers": [], "query_string": b"",
                    "client": ("203.0.113.7", 50000), "scheme": "http", "server": ("testserver", 80), **scope})


class Visitor(unittest.TestCase):
    def test_every_request_is_the_visitor_in_demo(self):
        with demo_on():
            for c in (NOBODY, VERA):   # vera's cookie is never read in demo
                me = c.get("/api/me").json()
                self.assertEqual((me["user"]["username"], me["user"]["is_admin"], me["demo"]), ("demo", False, True))
                self.assertIs(me["may_create_profiles"], False)
                self.assertEqual([p["id"] for p in me["profiles"]], [PID])
                self.assertTrue(7190 <= me["session_left"] <= 7200, me["session_left"])
                self.assertIs(me["session_idle_end"], False)

    def test_visit_prep_candidates_are_read_and_an_appointments_prep_refused(self):   # (visit-prep 6, #1668): the list opens on the general prep; an appointment's needs its prep made, read-only here
        with demo_on():
            r = NOBODY.get(f"/api/profiles/{PID}/prep/general/candidates")
            self.assertEqual(r.status_code, 200, r.text[:200])
            self.assertEqual(set(r.json()), {"since", "journal", "journal_more", "results", "results_more", "followups"})
            r = NOBODY.post(f"/api/profiles/{PID}/prep", json={"appt_ident": "upcoming|fictional"}, headers=H)
            self.assertEqual((r.status_code, r.json()), (403, {"detail": rp.READ_ONLY_SAID, "code": "demo_read_only"}))

    def test_after_the_visit_reads_and_refusals(self):   # (visit-prep 7, #1668): the offers read reaches the route (ALLOW)
        with demo_on():
            r = NOBODY.get(f"/api/profiles/{PID}/prep/general/match")
            self.assertEqual((r.status_code, r.json()), (404, {"detail": visitprep.NO_PREP}), "ALLOW: the route's own answer")
            r = NOBODY.post(f"/api/profiles/{PID}/prep/general/carry", json={"items": [1], "to": "general"}, headers=H)
            self.assertEqual((r.status_code, r.json()), (403, {"detail": rp.READ_ONLY_SAID, "code": "demo_read_only"}))
            r = NOBODY.post(f"/api/profiles/{PID}/prep/general/items/1/followup", json={"text": "x"}, headers=H)
            self.assertEqual((r.status_code, r.json()), (404, {"detail": rp.NOT_FOUND_SAID}), "an editor's: HIDDEN")

    def test_saved_document_views_are_refused(self):   # (documents 5, #1402): every visitor is one account: read-only
        with demo_on():
            r = NOBODY.put(f"/api/profiles/{PID}/doc-views", json={"value": [{"name": "Mine (fictional)"}], "was": []}, headers=H)
            self.assertEqual((r.status_code, r.json()), (403, {"detail": rp.READ_ONLY_SAID, "code": "demo_read_only"}))
            r = NOBODY.get(f"/api/profiles/{PID}/settings")   # and the visitor's settings name none
            self.assertEqual((r.status_code, r.json()["documents"]), (200, {"views": []}))

    def test_whats_new_is_read_and_its_marker_refused(self):   # (whats-new 1, #1670): the visitor has no marker, so nothing is new
        with demo_on():
            r = NOBODY.get(f"/api/profiles/{PID}/news")
            self.assertEqual((r.status_code, r.json()["since"], r.json()["imports"]), (200, None, []), r.text[:200])
            r = NOBODY.get(f"/api/profiles/{PID}/news/import/999999999")
            self.assertEqual((r.status_code, r.json()), (404, {"detail": whats_new.NO_IMPORT}), "ALLOW: the route's own answer")
            db = dbm.connect()
            try:
                iid = db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (PID,)).fetchone()[0]
            finally:
                db.close()
            r = NOBODY.get(f"/api/profiles/{PID}/news/import/{iid}")   # the demo's own import: read on its read-only connection
            self.assertEqual((r.status_code, [i["id"] for i in r.json()["imports"]]), (200, [iid]), r.text[:200])
            r = NOBODY.put(f"/api/profiles/{PID}/news/seen", json={"import": 1}, headers=H)
            self.assertEqual((r.status_code, r.json()), (403, {"detail": rp.READ_ONLY_SAID, "code": "demo_read_only"}))

    def test_appeals_reads_and_refusals(self):   # (claim appeals 1, #1673): the list reaches the route (ALLOW), a write is an editor's
        with demo_on():
            r = NOBODY.get(f"/api/profiles/{PID}/appeals")
            self.assertEqual((r.status_code, sorted(a["ref"] for a in r.json()["appeals"])), (200, ["EX-AP-1001", "EX-AP-2207", "EX-BD-3310"]),
                             "ALLOW: the route's own answer, the demo's three")   # claim appeals 3 (#1673): the stay bill's dispute, owner OK 2026-12-18
            r = NOBODY.post(f"/api/profiles/{PID}/appeals", json={"claim": 1}, headers=H)
            self.assertEqual((r.status_code, r.json()), (404, {"detail": rp.NOT_FOUND_SAID}), "an editor's: HIDDEN")

    def test_medication_supply_is_read_and_its_numbers_hidden(self):   # (refill 4, #1667): the counts read (ALLOW); an editor's writes (HIDDEN)
        with demo_on():
            r = NOBODY.get(f"/api/profiles/{PID}/medications/supply")
            self.assertEqual((r.status_code, set(r.json())), (200, {"estimates", "today", "lead", "words"}), r.text[:200])
            for method, path, body in (("PUT", "", {"med": "fictorin", "usual_days": 30, "was": ""}),
                                       ("POST", "/counts", {"med": "fictorin", "day": "2026-12-10", "amount": 1, "unit": "tablets"}),
                                       ("DELETE", "/counts/0", {"med": "fictorin", "was": ""})):
                self.assertIsNotNone(rp.route_of(scope(method, f"/api/profiles/{PID}/medications/supply{path}")),
                                     f"{method}: no such route, so its 404 would prove nothing")
                r = NOBODY.request(method, f"/api/profiles/{PID}/medications/supply{path}", json=body, headers=H)
                self.assertEqual((r.status_code, r.json()), (404, {"detail": rp.NOT_FOUND_SAID}), method)

    def test_idle_sign_out_never_shortens_it(self):
        with demo_on(), given.settings(SESSION_IDLE_MINUTES="1"):
            me = NOBODY.get("/api/me").json()
        self.assertTrue(7190 <= me["session_left"] <= 7200)
        self.assertIs(me["session_idle_end"], False)

    def test_no_demo_flag_outside_demo(self):
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            me = VERA.get("/api/me").json()
        self.assertEqual(me["user"]["username"], "vera")
        self.assertNotIn("demo", me)

    def test_no_visitor_on_the_sharing_listener(self):
        db = dbm.connect()
        with demo_on():
            self.assertIsNone(main._session(fake_request(**{rp.LISTENER: rp.SHARING_MODE}), db))

    def test_visitor_session_only_in_demo(self):
        with mock.patch.object(config, "DEMO", False), self.assertRaises(demo.DemoBroken):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            demo.visitor_session(dbm.connect())

    def test_a_broken_demo_is_loud(self):   # 500 and an error line, never signed-out or someone else
        db = dbm.connect()
        other = db.execute("INSERT INTO profiles(name, created) VALUES('Olive', 0)").lastrowid
        self.addCleanup(db.execute, "DELETE FROM profiles WHERE id=?", (other,))
        breaks = [("UPDATE users SET is_admin=1 WHERE id=?", "UPDATE users SET is_admin=0 WHERE id=?", (VISITOR,)),
                  ("UPDATE users SET disabled=1 WHERE id=?", "UPDATE users SET disabled=0 WHERE id=?", (VISITOR,)),
                  ("UPDATE memberships SET role='editor' WHERE user_id=?", "UPDATE memberships SET role='viewer' WHERE user_id=?", (VISITOR,)),
                  ("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')",
                   "DELETE FROM memberships WHERE user_id=? AND profile_id=?", (VISITOR, other)),
                  ("DELETE FROM meta WHERE k='demo_visitor'", "INSERT INTO meta(k, v) VALUES('demo_visitor', ?)", ()),
                  ("DELETE FROM meta WHERE k='demo_profile'", "INSERT INTO meta(k, v) VALUES('demo_profile', ?)", ())]
        for do, undo, args in breaks:
            db.execute(do, args)
            try:
                with demo_on(), mock.patch.object(demo.log, "error") as said:
                    r = NOBODY.get("/api/me")
                self.assertEqual(r.status_code, 500, do)
                said.assert_called_once()
            finally:
                db.execute(undo, args or ((str(VISITOR),) if "demo_visitor" in undo else (str(PID),)))
        with demo_on():
            self.assertEqual(NOBODY.get("/api/me").status_code, 200)   # each break undone


def needs_session(route):
    todo = list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        if d.call is main.any_user:
            return True
        todo.extend(d.dependencies)
    return False


class OutsideDemo(unittest.TestCase):
    def test_no_cookie_is_401_on_every_session_route(self):   # the demo's built-ins present, the switch off
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            for route in rp.api_routes(main.app):
                if not needs_session(route):
                    continue
                for m in (route.methods - {"HEAD"}) or {"HEAD"}:
                    r = NOBODY.request(m, fill(route.path), headers=H, json=None if m in ("GET", "HEAD") else {})
                    self.assertEqual(r.status_code, 401, (m, route.path))

    def test_the_built_ins_never_sign_in(self):   # even after an admin gave them a password and enabled demo-owner
        db = dbm.connect()
        kept = [tuple(r) for r in db.execute("SELECT id, pw_hash, disabled FROM users WHERE username IN ('demo', 'demo-owner')")]
        self.addCleanup(lambda: [db.execute("UPDATE users SET pw_hash=?, disabled=? WHERE id=?", (h, d, i)) for i, h, d in kept])
        known = "a fictional password nobody holds"
        db.execute("UPDATE users SET pw_hash=?, disabled=0 WHERE username IN ('demo', 'demo-owner')", (sec.hash_password(known),))
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            for name in ("demo", "demo-owner"):
                r = TestClient(main.app, raise_server_exceptions=False).post(
                    "/api/login", json={"username": name, "password": known}, headers=H)
                self.assertEqual((r.status_code, r.json()["detail"]), (401, "Wrong username or password."), name)
        ids = tuple(i for i, _, _ in kept)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE user_id IN (?, ?)", ids).fetchone()[0], 0)

    def test_no_session_starts_for_a_built_in(self):   # code, passkey, OIDC, setup: every way in ends in _start_session
        db = dbm.connect()
        with mock.patch.object(config, "DEMO", False), self.assertRaises(HTTPException) as refused:   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            main._start_session(fake_request(), Response(), db, VISITOR, "password")
        self.assertEqual((refused.exception.status_code, refused.exception.detail), (401, "Wrong username or password."))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (VISITOR,)).fetchone()[0], 0)

    def test_start_forgets_the_built_ins_sessions(self):
        db = dbm.connect()
        now = dbm.now()
        db.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires) VALUES(?, ?, ?, ?, ?)",
                   ("f" * 64, VISITOR, now, now, now + 60))
        vera = lambda: db.execute("SELECT COUNT(*) FROM sessions s JOIN users u ON u.id=s.user_id WHERE u.username='vera'").fetchone()[0]
        before = vera()
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            demo.on_start(db)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (VISITOR,)).fetchone()[0], 0)
        self.assertEqual(vera(), before)


def table_hashes(db):
    return {t: hashlib.sha256(repr(sorted(map(tuple, db.execute(f'SELECT * FROM "{t}"')))).encode()).hexdigest()
            for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def latest_lab_day(db):
    days = [e["t"][:10] for e in (records.assemble(db, PID) or {}).get("events", []) if e.get("k") == "lab"]
    return max(days) if days else date.today().isoformat()   # any day: its 400 is fine


ASK = {"sections": ["out_of_range", "trends", "medications", "questions"], "questions": "What should I ask about my results?"}


class Wall(unittest.TestCase):
    def write(self, db=Depends(main.get_db)):
        dbm.meta_set(db, "demo_test_write", "1")
        return {"ok": True}

    def test_query_only_catches_a_write(self):
        with demo_on(), extra_route("POST", "/api/test-only/write", self.write, rp.ALLOW), \
                mock.patch.object(main.log, "error") as said:
            r = VERA.post("/api/test-only/write", headers=H)
        self.assertEqual((r.status_code, r.json()["code"]), (403, "demo_read_only"))
        said.assert_called_once_with("demo: a write reached the database: %s %s", "POST", "/api/test-only/write")
        db = dbm.connect()
        try:
            self.assertIsNone(dbm.meta_get(db, "demo_test_write"))
        finally:
            db.close()

    def test_outside_demo_a_write_is_saved(self):
        def clean():
            c = dbm.connect()
            try:
                dbm.meta_set(c, "demo_test_write", None)
            finally:
                c.close()
        self.addCleanup(clean)
        with mock.patch.object(config, "DEMO", False), extra_route("POST", "/api/test-only/write", self.write, rp.ALLOW):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertEqual(VERA.post("/api/test-only/write", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            self.assertEqual(dbm.meta_get(db, "demo_test_write"), "1")
        finally:
            db.close()

    def test_other_database_errors_are_not_read_only(self):   # the handler re-raises them: a 500, as before
        def broken(db=Depends(main.get_db)):
            db.execute("SELECT * FROM no_such_table")
        with demo_on(), extra_route("GET", "/api/test-only/broken", broken, rp.ALLOW), mock.patch.object(main.log, "error") as said:
            r = VERA.get("/api/test-only/broken", headers=H)
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("demo_read_only", r.text)
        said.assert_not_called()

    def test_nothing_a_visitor_does_changes_the_database(self):
        db = dbm.connect()
        db.execute("UPDATE sessions SET last_seen=last_seen-3600")   # so _session would note use, outside demo
        doc = db.execute("SELECT id FROM documents WHERE profile_id=?", (PID,)).fetchone()[0]
        before = table_hashes(db)
        year = date.today().year
        bodies = {P + "/summary/preview": ASK, P + "/summary/pdf": ASK, P + "/summary/lab-day": {"day": latest_lab_day(db)},
                  P + "/emergency/preview": {"card": {}}, P + "/emergency/pdf": {}, P + "/emergency/image": {},
                  P + "/documents/search": {"q": "report"}}
        queries = {P + "/details": ["?ids=1,2"], P + "/costs/tax-report": [f"?year={year}", f"?year={year}&preview=true"]}
        with demo_on():
            for (m, t), v in rp.DEMO.items():
                if (m, t) == ("POST", "/api/logout"):
                    continue
                path = fill(t).replace("/profiles/1/", f"/profiles/{PID}/").replace("/documents/1", f"/documents/{doc}") \
                              .replace("/document-text/1", f"/document-text/{doc}")
                body = bodies.get(t, {}) if m not in ("GET", "HEAD") else None
                for q in queries.get(t, [""]):
                    r = VERA.request(m, path + q, headers=H, json=body)
                    if v in (rp.ALLOW, rp.PREVIEW):
                        self.assertNotEqual(r.status_code, 500, (m, t, q))
                        self.assertFalse(r.status_code == 403 and "demo_read_only" in r.text, (m, t, q, r.text))
            VERA.post("/api/logout", headers=H)
            self.assertEqual(VERA.get("/api/me").status_code, 200)   # logout did nothing: still signed in
        self.assertEqual(table_hashes(db), before)


class SecurityLog(unittest.TestCase):
    def refused_line(self, client):   # a preview sent without X-Sanguity: refused as cross-site, and logged
        with self.assertLogs("sanguity.security", "WARNING") as got:
            client.post(f"/api/profiles/{PID}/summary/preview", json=ASK)
        return json.loads(got.records[-1].getMessage().split("security ", 1)[1])

    def test_security_log_has_no_address(self):
        with demo_on():
            line = self.refused_line(NOBODY)
        self.assertEqual(line["event"], "csrf.refused")
        self.assertNotIn("ip", line)
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertIn("ip", self.refused_line(VERA))

    def test_no_failed_sign_in_is_kept_in_demo(self):
        with demo_on(), mock.patch.object(main.alerts, "record") as kept:
            main._audit("login.fail", fake_request(), step="password")
        kept.assert_not_called()
        with mock.patch.object(config, "DEMO", False), mock.patch.object(main.alerts, "record") as kept:   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            main._audit("login.fail", fake_request(), step="password")
        kept.assert_called_once_with("203.0.113.7", None, "password")


@contextlib.contextmanager
def no_network():
    """Any name lookup or connection from net fails the test."""
    with mock.patch.object(net.socket, "getaddrinfo", side_effect=AssertionError("looked a name up")), \
            mock.patch.object(net.socket, "create_connection", side_effect=AssertionError("connected")):
        yield


class NoOutsideContact(unittest.TestCase):
    HOST = "records.example.org"   # fictional

    def test_no_outside_contact(self):   # every door, with a permit naming the host and every switch on
        recorded = []
        permit = net.Permit("Testing", {self.HOST}, record=lambda host, purpose: recorded.append(host))
        url = f"https://{self.HOST}/"
        doors = {"connection": lambda: net.connection(permit, url), "resolve": lambda: net.resolve(permit, url),
                 "probe": lambda: net.probe(permit, url), "open_socket": lambda: net.open_socket(self.HOST, 443),
                 "open_socket at an address": lambda: net.open_socket(self.HOST, 443, ip="198.51.100.7")}
        # weakened: POLICY and ADDRESS_POLICY are opened up so only demo mode's refusal can stop each door
        with demo_on(), no_network(), mock.patch.object(net, "POLICY", lambda purpose, host: None), \
                mock.patch.object(net, "ADDRESS_POLICY", lambda ip: None):   # weakened: as above, opened so only demo refuses
            for name, door in doors.items():
                with self.assertRaises(net.Refused, msg=name) as refused:
                    door()
                self.assertEqual(str(refused.exception), net.DEMO_SAID, name)
        self.assertEqual(recorded, [])   # nothing in the outside log either

    def test_an_outbound_proxy_is_not_asked(self):
        # weakened: a proxy is configured so the test shows demo mode never asks it (no_network() fails any contact)
        with demo_on(), no_network(), mock.patch.object(net, "PROXY", lambda: net.Proxy("http", "proxy.example.org", 3128)):
            self.assertIs(net.proxy_answers(), True)

    def test_outside_demo_the_outbound_proxy_is_asked_as_before(self):
        proxy = lambda: net.Proxy("http", "proxy.example.org", 3128)
        # weakened: config.DEMO is the switch under test, read at call time so tests set it
        with mock.patch.object(config, "DEMO", False):
            # weakened: a fictional proxy, and no real connection: create_connection stands in for the proxy answering
            with mock.patch.object(net, "PROXY", proxy), mock.patch.object(net.socket, "create_connection") as made:
                self.assertIs(net.proxy_answers(), True)
            made.assert_called_once_with(("proxy.example.org", 3128), 5)
            # weakened: create_connection stands in for a proxy that doesn't answer (OSError), with no real network
            with mock.patch.object(net, "PROXY", proxy), \
                    mock.patch.object(net.socket, "create_connection", side_effect=ConnectionRefusedError()) as made:
                self.assertIs(net.proxy_answers(), False)
            made.assert_called_once_with(("proxy.example.org", 3128), 5)

    def test_outside_demo_the_gateway_connects_as_before(self):
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            # weakened: no proxy and an open address policy, so the outside-demo path reaches the (mocked) socket
            with mock.patch.object(net, "PROXY", None), mock.patch.object(net, "ADDRESS_POLICY", lambda ip: None), \
                    mock.patch.object(net.socket, "create_connection", return_value="a socket") as made:
                self.assertEqual(net.open_socket(self.HOST, 443, ip="198.51.100.7"), "a socket")
        made.assert_called_once_with(("198.51.100.7", 443), 20)

    def test_outside_demo_a_permit_is_checked_and_recorded_as_before(self):
        recorded = []
        permit = net.Permit("Testing", {self.HOST}, record=lambda host, purpose: recorded.append(host))
        with mock.patch.object(config, "DEMO", False), mock.patch.object(net, "POLICY", lambda purpose, host: None):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            net.connection(permit, f"https://{self.HOST}/")   # not yet connected: nothing is sent
            with self.assertRaises(net.Refused) as refused:
                net.connection(permit, "https://other.example.org/")
        self.assertEqual(recorded, [self.HOST])
        self.assertNotEqual(str(refused.exception), net.DEMO_SAID)


class Workers(unittest.TestCase):
    def test_demo_runs_only_its_own_workers(self):   # nobody uploads; nothing syncs, notifies, backs up or downloads lists
        with demo_on():
            self.assertEqual([w.__name__ for w in main.background_workers()], ["server.jobs", "server.ocr", "server.demo_reset"])

    def test_outside_demo_every_worker_as_before(self):
        with mock.patch.object(config, "DEMO", False):   # weakened: config.DEMO is the switch under test, read at call time so tests set it
            self.assertEqual([w.__name__ for w in main.background_workers()],
                             ["server.jobs", "server.sync", "server.backup_jobs", "server.updater", "server.offsite_jobs",   # (#1598) one-click update's watcher  # owner OK 2026-12-18
                              "server.notify", "server.directory.update", "server.ocr"])   # owner OK 2026-12-18


class Limits(unittest.TestCase):
    def test_the_numbers(self):   # §5.7: generous for a person clicking every tab, small for a crawler
        self.assertEqual((dl.REQUESTS, dl.REQUESTS_SECONDS, dl.PREVIEWS, dl.PREVIEWS_SECONDS, dl.RENDERING, dl.RENDER_WAIT),
                         (600, 300, 6, 60, 2, 5.0))

    def test_the_window_counts_and_moves(self):
        lim = dl.Limits()
        self.assertEqual([lim.admit("198.51.100.7", False, now=0.0) for _ in range(600)], [0] * 600)
        self.assertEqual(lim.admit("198.51.100.7", False, now=10.0), 290)   # the first ages out at 300
        self.assertEqual(lim.admit("198.51.100.8", False, now=10.0), 0)     # another address, its own count
        self.assertEqual(lim.admit("198.51.100.7", False, now=300.5), 0)

    def test_previews_have_their_own_smaller_count(self):
        lim = dl.Limits()
        self.assertEqual([lim.admit("198.51.100.7", True, now=float(i)) for i in range(6)], [0] * 6)
        self.assertEqual(lim.admit("198.51.100.7", True, now=6.0), 54)
        self.assertEqual(lim.admit("198.51.100.7", False, now=6.0), 0)   # a read still goes through

    def test_a_busy_answer_isnt_counted(self):
        lim = dl.Limits()
        for _ in range(600):
            lim.admit("198.51.100.7", False, now=0.0)
        for t in range(1, 100):
            lim.admit("198.51.100.7", False, now=float(t))
        self.assertEqual(lim.admit("198.51.100.7", False, now=300.5), 0)

    def test_no_address_is_kept(self):
        lim = dl.Limits()
        lim.admit("198.51.100.7", False, now=0.0)
        keys = list(lim._seen)
        self.assertEqual(len(keys), 1)
        self.assertRegex(keys[0], r"^[0-9a-f]{64}$")
        self.assertNotIn("198.51.100.7", repr(vars(lim)))

    def test_each_process_has_its_own_salt(self):
        self.assertNotEqual(dl.Limits().key("198.51.100.7"), dl.Limits().key("198.51.100.7"))

    def test_at_most_max_addresses(self):
        lim = dl.Limits()
        with mock.patch.object(dl, "MAX_ADDRESSES", 3):   # weakened: a small cap stands in for 10,000 addresses
            for i in range(5):
                lim.admit(f"198.51.100.{i}", False, now=float(i))
            self.assertEqual(lim.addresses(), 3)
            self.assertNotIn(lim.key("198.51.100.0"), lim._seen)   # the least recently seen went first
            self.assertIn(lim.key("198.51.100.4"), lim._seen)

    def test_a_third_render_waits_then_is_busy(self):
        lim = dl.Limits()
        async def go():
            async with lim.rendering(), lim.rendering():
                t = time.monotonic()
                with self.assertRaises(dl.Busy):
                    async with lim.rendering():
                        pass
                return time.monotonic() - t
        with mock.patch.object(dl, "RENDER_WAIT", 0.3):   # weakened: a short wait stands in for 5 s
            waited = asyncio.run(go())
        self.assertGreaterEqual(waited, 0.25)
        async def again():
            async with lim.rendering():
                return True
        self.assertTrue(asyncio.run(again()))   # both slots back

    def test_a_cancelled_wait_leaks_no_slot(self):
        lim = dl.Limits()
        async def go():
            async with lim.rendering(), lim.rendering():
                waiter = asyncio.ensure_future(lim.rendering().__aenter__())
                await asyncio.sleep(0.1)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
            await asyncio.sleep(0.1)
            async with lim.rendering(), lim.rendering():
                return True
        self.assertTrue(asyncio.run(go()))

    def test_an_ipv6_network_shares_one_count(self):
        lim = dl.Limits()
        self.assertEqual(lim.key("2001:db8:1:2::1"), lim.key("2001:db8:1:2:ffff::9"))   # one /64
        self.assertNotEqual(lim.key("2001:db8:1:2::1"), lim.key("2001:db8:1:3::1"))
        self.assertNotEqual(lim.key("198.51.100.7"), lim.key("198.51.100.8"))
        self.assertNotEqual(lim.key("testclient"), lim.key("other"))
        with mock.patch.object(dl, "REQUESTS", 2):   # weakened: a small count stands in for 600
            self.assertEqual([lim.admit(f"2001:db8:1:2::{i}", False, now=0.0) for i in (1, 2)], [0, 0])
            self.assertEqual(lim.admit("2001:db8:1:2::3", False, now=1.0), 299)
            self.assertEqual(lim.admit("2001:db8:1:3::1", False, now=1.0), 0)

    def test_an_ipv4_mapped_address_is_keyed_as_the_ipv4_address(self):
        lim = dl.Limits()
        self.assertEqual(lim.key("::ffff:1.2.3.4"), lim.key("1.2.3.4"))
        self.assertNotEqual(lim.key("::ffff:1.2.3.4"), lim.key("::ffff:5.6.7.8"))

    def test_both_windows_full_the_larger_wait_wins(self):
        lim = dl.Limits()
        with mock.patch.object(dl, "REQUESTS", 6):   # weakened: a small count stands in for 600
            for _ in range(6):
                lim.admit("198.51.100.7", True, now=0.0)
            self.assertEqual(lim.admit("198.51.100.7", True, now=10.0), 290)   # 290 for all, 50 for previews

    def test_a_render_that_raises_gives_its_slot_back(self):
        lim = dl.Limits()
        async def fail():
            async with lim.rendering():
                raise ValueError("a PDF that couldn't be made")
        for _ in range(3):
            with self.assertRaises(ValueError):
                asyncio.run(fail())
        async def ok():
            async with lim.rendering(), lim.rendering():
                return True
        self.assertTrue(asyncio.run(ok()))

    def fresh(self):   # a Limits of its own, so no other test's requests count
        return mock.patch.object(dl, "LIMITS", dl.Limits())   # weakened: each test counts from nothing

    def test_the_601st_request_in_five_minutes_is_busy(self):
        with demo_on(), self.fresh():
            codes = [CTX.get("/api/healthz").status_code for _ in range(600)]   # /api/healthz answers 204
            r = CTX.get("/api/healthz")
        self.assertEqual(set(codes), {204})
        self.assertEqual((r.status_code, r.json()), (429, {"detail": dl.BUSY_SAID, "code": dl.BUSY_CODE}))
        self.assertTrue(1 <= int(r.headers["Retry-After"]) <= 300, r.headers["Retry-After"])

    def test_the_7th_preview_in_a_minute_is_busy(self):
        path = f"/api/profiles/{PID}/documents/search"
        with demo_on(), self.fresh():
            codes = [CTX.post(path, json={"q": "scan"}, headers=H).status_code for _ in range(7)]
            read = CTX.get(f"/api/profiles/{PID}/data").status_code
        self.assertEqual((codes, read), ([200] * 6 + [429], 200))

    def test_refused_and_missing_routes_count_too(self):   # a crawler asking HIDDEN routes is counted
        with demo_on(), self.fresh(), mock.patch.object(dl, "REQUESTS", 3):   # weakened: a small count stands in for 600
            codes = [CTX.get("/api/users").status_code for _ in range(3)] + [CTX.get("/api/no-such-route").status_code]
        self.assertEqual(codes, [404, 404, 404, 429])

    def test_pages_and_files_are_not_counted(self):
        with demo_on(), self.fresh(), mock.patch.object(dl, "REQUESTS", 1):   # weakened: one request's room shows any count
            codes = [CTX.get(p).status_code for p in ("/", "/index.html", "/js/util.js", "/css/app.css", "/index.html")]
            api = CTX.get("/api/healthz").status_code
        self.assertEqual((set(codes), api), ({200}, 204))

    def test_outside_demo_nothing_is_counted(self):
        with self.fresh() as lim:
            for _ in range(3):
                VERA.get("/api/me")
            self.assertEqual(lim.addresses(), 0)

    def test_the_busy_answer_has_the_apis_headers(self):
        with demo_on(), self.fresh(), mock.patch.object(dl, "REQUESTS", 0):   # weakened: every request over the count
            r = CTX.get("/api/me")
        self.assertEqual(r.status_code, 429)
        self.assertEqual((r.headers["Cache-Control"], r.headers["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertEqual(r.headers["Content-Disposition"], 'attachment; filename="api.json"')

    def test_a_render_with_no_slot_is_503(self):
        async def none_free(self_):
            raise dl.Busy()
            yield
        with demo_on(), self.fresh() as lim, \
                mock.patch.object(type(lim), "rendering", contextlib.asynccontextmanager(none_free)):   # weakened: both slots taken stands in for two slow PDFs
            r = CTX.post(f"/api/profiles/{PID}/summary/preview", json={}, headers=H)
            read = CTX.get(f"/api/profiles/{PID}/summary").status_code   # not a render: no slot needed
        self.assertEqual((r.status_code, r.json()["detail"], r.headers["Retry-After"], read), (503, dl.FULL_SAID, "10", 200))
        self.assertEqual((r.headers["Cache-Control"], r.headers["X-Content-Type-Options"], r.headers["Content-Disposition"]),
                         ("no-store", "nosniff", 'attachment; filename="api.json"'))

    def test_the_tax_report_downloads_whole_in_demo(self):   # START :30: the one demo route that streams writes nothing as it streams
        self.assertNotIn("db", inspect.signature(taxreport.stream).parameters)
        year = date.today().year   # as test_nothing_a_visitor_does_changes_the_database asks it
        with demo_on(), self.fresh():
            r = CTX.get(f"/api/profiles/{PID}/costs/tax-report?year={year}")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(zipfile.ZipFile(io.BytesIO(r.content)).namelist())   # read whole: the stream finished


class Serving(unittest.TestCase):
    def test_serves_pages(self):
        cases = [("1", None, True), ("0", None, False), ("true", None, False), ("", ("c.pem", "k.pem"), True)]
        for static, https, serves in cases:
            with mock.patch.dict(os.environ, {"SANGUITY_SERVE_STATIC": static}), \
                    mock.patch.object(main.restart_settings, "https_files", return_value=https):
                self.assertIs(main.serves_pages(), serves, (static, https))
        with mock.patch.dict(os.environ, {"SANGUITY_SERVE_STATIC": "1"}), \
                mock.patch.object(main, "WWW", os.path.join(TMP, "no-www")):   # weakened: a missing www/ folder is the case under test
            self.assertIs(main.serves_pages(), False)   # no www/ to serve
        self.assertIs(main.SERVES_PAGES, True)   # this test's app serves them (data_env)

    def test_check_serving(self):
        with self.assertRaises(SystemExit) as stop:
            demo.check_serving(False)
        self.assertEqual(str(stop.exception), demo.PAGES_SAID)
        self.assertIsNone(demo.check_serving(True))

    def test_the_app_refuses_demo_mode_without_its_pages(self):   # nginx would serve setup.html around the policy
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-pages-")
        r = start_app(tmp, {"SANGUITY_DEMO": "1", "SANGUITY_SERVE_STATIC": "0"})
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(demo.PAGES_SAID, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(tmp, "sanguity.db")))   # refused before anything was written

    def test_a_demo_starts_with_only_its_workers(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-ok-")
        r = start_app(tmp, {"SANGUITY_DEMO": "1"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn(demo.STARTED_SAID, r.stdout)
        threads = next(l for l in r.stdout.splitlines() if l.startswith("THREADS ")).split()[1:]
        self.assertLessEqual({"sanguity-jobs", "sanguity-ocr", "sanguity-demo-reset"}, set(threads))
        self.assertEqual({"sanguity-sync", "sanguity-notify", "sanguity-backups", "sanguity-directory", "sanguity-offsite"}
                         & set(threads), set())

    def test_outside_demo_a_start_without_its_pages_runs_every_worker(self):   # nginx serving the pages, as before
        tmp = tempfile.mkdtemp(prefix="sanguity-normal-start-")
        r = start_app(tmp, {"SANGUITY_DEMO": "", "SANGUITY_SERVE_STATIC": "0"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn(demo.PAGES_SAID, r.stderr)
        threads = next(l for l in r.stdout.splitlines() if l.startswith("THREADS ")).split()[1:]
        self.assertLessEqual({"sanguity-jobs", "sanguity-sync", "sanguity-backups", "sanguity-notify", "sanguity-directory",
                              "sanguity-ocr", "sanguity-offsite"}, set(threads))


class Proxies(unittest.TestCase):
    """Demo mode refuses to start while FORWARDED_ALLOW_IPS trusts every address: anyone could then claim any address in
    X-Forwarded-For, and the per-address limits would count nothing."""
    def test_everyone_is_refused(self):
        for text in ("*", " * ", "0.0.0.0/0", "::/0", "10.0.0.1, *", "0.0.0.0/1, 128.0.0.0/1"):
            with self.assertRaises(SystemExit, msg=text) as stop:
                demo.check_proxies(text)
            self.assertEqual(str(stop.exception), demo.PROXIES_SAID, text)

    def test_the_release_default_is_refused(self):   # SANGUITY_DEPLOYMENT=release, as compose.release.yaml sets it
        with self.assertRaises(SystemExit) as stop:
            demo.check_proxies(server_settings.proxy_default("release"))
        self.assertEqual(str(stop.exception), demo.PROXIES_SAID)

    def test_any_one_of_them_trusting_everyone_is_refused(self):   # the setting in force and the environment's
        with self.assertRaises(SystemExit):
            demo.check_proxies("172.18.0.2", "*")
        with self.assertRaises(SystemExit):
            demo.check_proxies("*", "")

    def test_every_real_client_is_refused(self):   # with HOST=:: IPv4 clients arrive as ::ffff:a.b.c.d
        for text in ("::ffff:0:0/96", "::/64", "::ffff:0.0.0.0/97", "2000::/3", "::/1", "8000::/1", "0.0.0.0/2",
                     "192.0.0.0/3", "::ffff:0.0.0.0/98", "172.18.0.2, 2000::/3"):
            with self.assertRaises(SystemExit, msg=text) as stop:
                demo.check_proxies(text)
            self.assertEqual(str(stop.exception), demo.PROXIES_SAID, text)

    def test_proxy_networks_are_accepted(self):
        for text in ("172.16.0.0/12", "2001:db8::/32", "::ffff:172.18.0.1", "::ffff:172.18.0.0/112", "fe80::/10", "100.64.0.0/10"):
            self.assertIsNone(demo.check_proxies(text), text)

    def settings_start(self, tmp, env, before=""):
        """server_settings.start() alone, as python -m server runs it first, in a process of its own on data folder tmp."""
        script = (f"import sys; sys.path.insert(0, {ROOT!r})\nfrom server import server_settings\n" + before +
                  "server_settings.start()\nprint('IN FORCE', server_settings.value('FORWARDED_ALLOW_IPS'), flush=True)\n")
        return subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp), **env},
                              capture_output=True, text=True, timeout=120)

    def test_a_refused_start_takes_nothing_so_following_the_words_works(self):   # python -m server's first step
        for refused in ({"FORWARDED_ALLOW_IPS": "*"}, {"SANGUITY_DEPLOYMENT": "release", "FORWARDED_ALLOW_IPS": ""}):
            tmp = tempfile.mkdtemp(prefix="sanguity-demo-take-")
            r = self.settings_start(tmp, {"SANGUITY_DEMO": "1", **refused})
            self.assertEqual(r.returncode, 1, (refused, r.stderr[-2000:]))
            self.assertIn(demo.PROXIES_SAID, r.stderr, refused)
            if os.path.exists(os.path.join(tmp, server_settings.FILE_NAME)):
                with open(os.path.join(tmp, server_settings.FILE_NAME), encoding="utf-8") as f:
                    self.assertNotIn("taken", json.load(f), refused)   # the environment wasn't recorded as taken
            r = self.settings_start(tmp, {"SANGUITY_DEMO": "1", **refused, "FORWARDED_ALLOW_IPS": "172.18.0.2"})
            self.assertEqual(r.returncode, 0, (refused, r.stderr[-2000:]))
            self.assertIn("IN FORCE 172.18.0.2", r.stdout, refused)

    def test_a_value_set_for_the_next_start_clears_the_refusal(self):   # what config set does, for a value taken before
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-set-")
        env = {"SANGUITY_DEMO": "1", "SANGUITY_DEPLOYMENT": "release", "FORWARDED_ALLOW_IPS": ""}
        self.assertEqual(self.settings_start(tmp, env).returncode, 1)
        r = self.settings_start(tmp, env, before="server_settings.change({'FORWARDED_ALLOW_IPS': '172.18.0.2'}, by='the command line')\n")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("IN FORCE 172.18.0.2", r.stdout)

    def test_the_words_say_how_to_change_it(self):
        self.assertIn("python -m server.manage config set FORWARDED_ALLOW_IPS", demo.PROXIES_SAID)

    def test_named_addresses_are_accepted(self):
        for text in ("127.0.0.1", "172.18.0.2", "10.0.0.0/8, ::1", "fd00::/8"):
            self.assertIsNone(demo.check_proxies(text), text)
        self.assertIsNone(demo.check_proxies("172.18.0.2", ""))   # no environment variable: the setting alone

    def test_the_app_refuses_demo_mode_trusting_everyone(self):
        for env in ({"FORWARDED_ALLOW_IPS": "*"}, {"SANGUITY_DEPLOYMENT": "release"}):
            tmp = tempfile.mkdtemp(prefix="sanguity-demo-proxies-")
            r = start_app(tmp, {"SANGUITY_DEMO": "1", "FORWARDED_ALLOW_IPS": "", **env})
            self.assertEqual(r.returncode, 1, (env, r.stderr[-2000:]))
            self.assertIn(demo.PROXIES_SAID, r.stderr, env)
            self.assertFalse(os.path.exists(os.path.join(tmp, "sanguity.db")), env)   # refused before anything was written

    def test_the_app_takes_a_named_proxy_in_demo_mode(self):   # past the proxies' check to the next one, the pages'
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-named-")
        r = start_app(tmp, {"SANGUITY_DEMO": "1", "FORWARDED_ALLOW_IPS": "172.18.0.2", "SANGUITY_SERVE_STATIC": "0"})
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertNotIn(demo.PROXIES_SAID, r.stderr)
        self.assertIn(demo.PAGES_SAID, r.stderr)

    def test_outside_demo_trusting_everyone_starts(self):   # a template's own default, as before
        tmp = tempfile.mkdtemp(prefix="sanguity-normal-proxies-")
        r = start_app(tmp, {"SANGUITY_DEMO": "", "SANGUITY_DEPLOYMENT": "release", "FORWARDED_ALLOW_IPS": "*"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn(demo.PROXIES_SAID, r.stderr + r.stdout)


class SharingPortRefused(unittest.TestCase):
    """(#1339, sharing-port 3) Demo mode refuses to start with a sharing port set, in the setting in force or the
    environment: the sharing listener's mark wins over demo mode (route_policy.mode_of), so the two never run together."""
    DEMO = {"SANGUITY_DEMO": "1", "FORWARDED_ALLOW_IPS": "172.18.0.2"}

    def test_the_words(self):
        self.assertEqual(demo.SHARING_SAID, "Demo mode doesn't run with a sharing port: the demo is a site of its own. "
                         "Take SHARING_PORT out of the environment; where this install took one in before, also run "
                         "python -m server.manage config reset SHARING_PORT.")
        for value in (8444, "8444", " 8444 "):
            with self.assertRaises(SystemExit) as stop:
                demo.check_sharing("", value)
            self.assertEqual(str(stop.exception), demo.SHARING_SAID, value)
        self.assertIsNone(demo.check_sharing("", ""))
        self.assertIsNone(demo.check_sharing("", "  "))

    def settings_start(self, tmp, env, before=""):
        """server_settings.start() alone, as python -m server runs it first, in a process of its own on data folder tmp."""
        script = (f"import sys; sys.path.insert(0, {ROOT!r})\nfrom server import server_settings\n" + before +
                  "server_settings.start()\nprint('IN FORCE', repr(server_settings.value('SHARING_PORT')), flush=True)\n")
        return subprocess.run([sys.executable, "-c", script], env={**os.environ, **data_env(tmp), **env},
                              capture_output=True, text=True, timeout=120)

    def test_python_m_servers_first_step_refuses_it_and_takes_nothing(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-sharing-")
        r = self.settings_start(tmp, {**self.DEMO, "SHARING_PORT": "8444", "SHARING_ADDRESS": "https://share.example.test"})
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(demo.SHARING_SAID, r.stderr)
        if os.path.exists(os.path.join(tmp, server_settings.FILE_NAME)):
            with open(os.path.join(tmp, server_settings.FILE_NAME), encoding="utf-8") as f:
                self.assertNotIn("taken", json.load(f))   # the environment wasn't recorded as taken
        r = self.settings_start(tmp, self.DEMO)   # SHARING_PORT taken out of the environment, as the words say
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("IN FORCE ''", r.stdout)

    def test_a_value_set_for_the_next_start_is_refused_until_reset(self):   # config set, then config reset
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-sharing-set-")
        self.assertEqual(self.settings_start(tmp, self.DEMO).returncode, 0)
        r = self.settings_start(tmp, self.DEMO, before="server_settings.change({'SHARING_PORT': 8444, 'SHARING_ADDRESS': "
                                "'https://share.example.test'}, by='the command line')\n")
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(demo.SHARING_SAID, r.stderr)
        r = self.settings_start(tmp, self.DEMO, before="server_settings.reset(['SHARING_PORT'])\n")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("IN FORCE ''", r.stdout)

    def test_the_app_refuses_it_too(self):   # main.lifespan, under python -m server and uvicorn alike
        tmp = tempfile.mkdtemp(prefix="sanguity-demo-sharing-app-")
        r = start_app(tmp, {**self.DEMO, "SHARING_PORT": "8444"})
        self.assertEqual(r.returncode, 1, r.stderr[-2000:])
        self.assertIn(demo.SHARING_SAID, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(tmp, "sanguity.db")))   # refused before anything was written
        tmp = tempfile.mkdtemp(prefix="sanguity-normal-sharing-")
        r = start_app(tmp, {"SANGUITY_DEMO": "", "SHARING_PORT": "8444"})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertNotIn(demo.SHARING_SAID, r.stderr + r.stdout)


def section(path, heading):
    """The text under a Markdown heading, to the next heading of the same or a higher level."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    level = len(heading) - len(heading.lstrip("#"))
    out, inside = [], False
    for line in lines:
        if inside:
            m = re.match(r"(#+) ", line)
            if m and len(m.group(1)) <= level:
                break
            out.append(line)
        elif line.startswith(heading):
            inside = True
    return "\n".join(out)


class WaitingForYou(unittest.TestCase):
    """The generated demo includes one unconvertible unit item, one duplicate payment, and one message dated ahead so an
    owner viewing the demo profile sees Waiting for you populated (while the demo visitor still gets 404 on /look)."""
    def test_demo_has_waiting_for_you_items(self):
        db = dbm.connect()
        try:
            owner_id = int(dbm.meta_get(db, demo.OWNER_META))
            got = look.listing(db, PID, owner_id)
        finally:
            db.close()
        self.assertEqual(got["counts"], {"imports": 0, "portals": 0, "units": 1, "same": 1, "dates": 1, "total": 3})
        (unit,) = got["units"]
        self.assertEqual((unit["test"], unit["unit"], unit["to_unit"], unit["may_alias"]),
                         ("Total Bilirubin", "umol/L", "mg/dL", False))
        (same,) = got["same"]
        self.assertEqual((same["kind"], same["counted_once"]), ("payment", True))
        (dt,) = got["dates"]
        self.assertEqual((dt["kind"], dt["why"]), ("auto_msg", "ahead"))


class Docs(unittest.TestCase):
    def test_the_security_review_names_every_verdict(self):
        s = section(os.path.join(ROOT, "docs", "security-review.md"), "### Public demo mode (#1176)")
        for v in rp.Verdict:
            self.assertIn(f"**{v.name}**", s, v)
        for words in (rp.READ_ONLY_SAID, "query_only", str(dl.REQUESTS), "demo_limits", "taxreport.stream"):
            self.assertIn(words, s)

    def test_the_review_no_longer_says_it_isnt_built(self):
        with open(os.path.join(ROOT, "docs", "security-review.md"), encoding="utf-8") as f:
            self.assertNotIn("#1176 isn't built", f.read())

    def test_the_readme_says_how_to_host_it(self):
        s = section(os.path.join(ROOT, "docs", "demo-mode.md"), "# Public demo mode")   # (owner OK 2026-12-24)
        for words in ("SANGUITY_DEMO=1", "SANGUITY_SERVE_STATIC=1", "FORWARDED_ALLOW_IPS", "python -m server.manage demo reset",
                      "00:05", "create-user", demo.STARTED_SAID):
            self.assertIn(words, s)

    def test_the_database_doc_names_the_demos_keys(self):   # slices 2 and 4 wrote them
        with open(os.path.join(ROOT, "docs", "database.md"), encoding="utf-8") as f:
            text = f.read()
        for key in ("demo_visitor", "demo_owner", demo.BUILT_META):
            self.assertIn(f"`{key}`", text)


class PlainPort(unittest.TestCase):
    """Demo mode's plain port is reached by visitors with no nginx in front: it has built-in HTTPS's limits (the size of
    a body, the time to send it), so a large or unfinished body reaches no route and holds no render slot."""
    OPTS = {"host": "127.0.0.1", "forwarded_allow_ips": "127.0.0.1", "port": 0}

    def serve(self, demo_on):
        import socket, threading
        from starlette.responses import PlainTextResponse
        from server import __main__ as M
        reached = []

        async def behind(scope, receive, send):
            reached.append((scope["method"], scope["path"]))
            await PlainTextResponse("behind")(scope, receive, send)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = M.plain_server(behind, {**self.OPTS, "port": port}, demo_on)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started)
        self.addCleanup(lambda: (setattr(server, "should_exit", True), thread.join(10)))
        return server, port, reached

    @staticmethod
    def send(port, raw, wait=5):
        import socket
        with socket.create_connection(("127.0.0.1", port), timeout=wait) as c:
            c.sendall(raw)
            c.settimeout(wait)
            try:
                return c.recv(65536)
            except OSError:   # weakened: a connection closed without an answer is the answer
                return b""

    def test_a_large_body_is_refused_before_any_route(self):
        server, port, reached = self.serve(True)
        body = b'{"q":"x","junk":[' + b"[]," * (22 * 1024) + b"[]]}"   # more than 64 KB
        raw = (b"POST /api/profiles/1/documents/search HTTP/1.1\r\nHost: d\r\nX-Sanguity: 1\r\nContent-Type: application/json\r\n"
               b"Content-Length: %d\r\n\r\n" % len(body)) + body
        self.assertIn(b" 413 ", self.send(port, raw).split(b"\r\n", 1)[0] + b" ")
        self.assertEqual(reached, [])

    def test_a_body_that_never_finishes_reaches_no_route(self):
        server, port, reached = self.serve(True)
        import socket
        held = []
        for _ in range(2):   # two that are sent a little of and then left
            c = socket.create_connection(("127.0.0.1", port), timeout=5)
            c.sendall(b"POST /api/profiles/1/documents/search HTTP/1.1\r\nHost: d\r\nX-Sanguity: 1\r\nContent-Type: application/json\r\n"
                      b"Content-Length: 60\r\n\r\n{")
            held.append(c)
        time.sleep(0.5)
        for c in held:
            self.addCleanup(c.close)
        self.assertEqual(reached, [], "a body not all here is no request yet")
        self.assertIn(b"200", self.send(port, b"GET /api/healthz HTTP/1.1\r\nHost: d\r\n\r\n").split(b"\r\n", 1)[0])
        self.assertEqual(reached, [("GET", "/api/healthz")], "another visitor is answered meanwhile")

    def test_the_listener_has_the_time_limits_of_built_in_https(self):
        from server import __main__ as M
        server, _, _ = self.serve(True)
        self.assertIs(server.config.http, M.HeadInTime)
        self.assertEqual(server.config.limit_concurrency, M.MOST_CONNECTIONS + 1)

    def test_outside_demo_nginx_is_the_limit(self):   # behind nginx, the plain port is as it was
        from server import __main__ as M
        server, port, reached = self.serve(False)
        self.assertIsNot(server.config.http, M.HeadInTime)
        body = b"x" * (70 * 1024)
        raw = (b"POST /api/profiles/1/documents/search HTTP/1.1\r\nHost: d\r\nContent-Length: %d\r\n\r\n" % len(body)) + body
        self.assertIn(b" 200 ", self.send(port, raw).split(b"\r\n", 1)[0] + b" ")


if __name__ == "__main__":
    unittest.main(verbosity=2)
