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

Fictional data only.

  python3 tests/test_demo_mode.py
"""
import contextlib, os, re, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to classify
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_SERVE_STATIC="1")   # the app serves www/ itself, so the guard's page refusals are seen
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import Request                                       # noqa: E402
from fastapi.testclient import TestClient                        # noqa: E402

from server import accounts, config, db as dbm, demo, main, route_policy as rp, server_settings   # noqa: E402

H = {"X-Sanguity": "1"}
PW = {"ada": "harbour lantern pebble crow", "vera": "maple tunnel brisk saddle"}   # fictional
CTX = VERA = NOBODY = PID = None

P = "/api/profiles/{pid}"
EXPECTED_ALLOW = {("GET", p) for p in (
    "/api/me", "/api/healthz", "/api/lab-names", "/api/lab-test-pages", "/api/settings/user", "/api/settings/user/sections",
    *(P + x for x in ("/data", "/details", "/visit-workouts", "/watch", "/watch/ecg/{name}", "/documents/{doc}",
                      "/documents/{doc}/{part:path}", "/document-text/{doc}", "/imports", "/labmaps", "/settings",
                      "/settings/sections", "/calendar", "/journal", "/journal/photos/{photo_id}", "/summary", "/emergency",
                      "/costs/tax-report", "/person", "/medications/reminders", "/medications/doses",
                      "/medications/entries", "/insurance", "/insurance/{iid}/{side}", "/requests", "/latest/seen",
                      "/members")))} | {("HEAD", P + "/documents/{doc}"), ("POST", "/api/logout")}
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
    ("PUT", P + "/latest/seen"), ("PUT", P + "/summary/questions"), ("DELETE", P + "/members/{uid}")}


def setUpModule():   # the app's start-up once; a viewer of the fictional demo profile, signed in
    global CTX, VERA, NOBODY, PID
    CTX = TestClient(main.app, raise_server_exceptions=False).__enter__()
    with mock.patch.object(config, "DEMO", False):
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=pw, is_admin=(n == "ada"))[0] for n, pw in PW.items()}
        PID = demo.add(db, uid["ada"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["vera"], PID))
        db.close()
        VERA = TestClient(main.app, raise_server_exceptions=False)
        r = VERA.post("/api/login", json={"username": "vera", "password": PW["vera"]}, headers=H)
        assert r.status_code == 200, r.text
    NOBODY = TestClient(main.app, raise_server_exceptions=False)


def tearDownModule():
    CTX.__exit__(None, None, None)


def demo_on():
    return mock.patch.object(config, "DEMO", True)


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
        self.assertEqual(len(rp.DEMO), 265)

    def test_the_verdicts(self):
        by = lambda v: {k for k, x in rp.DEMO.items() if x is v}
        self.assertEqual(by(rp.ALLOW), EXPECTED_ALLOW)          # 35
        self.assertEqual(by(rp.PREVIEW), EXPECTED_PREVIEW)      # 7
        self.assertEqual(by(rp.READ_ONLY), EXPECTED_READ_ONLY)  # 19
        self.assertEqual(len(by(rp.HIDDEN)), 204)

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
        with mock.patch.object(config, "DEMO", False):
            self.assertIsNone(rp.mode_of(scope("GET", "/")))
        with mock.patch.object(config, "DEMO", True):
            self.assertEqual(rp.mode_of(scope("GET", "/")), "demo")
            self.assertEqual(rp.mode_of(scope("GET", "/", **{"sanguity.listener": "sharing"})), "sharing")

    def test_pages(self):
        self.assertEqual({p for p in rp.pages("demo") if p.endswith(".html")}, {"index.html", "account.html", "settings.html", "summary.html", "guide.html",
                                            "providers.html", "sharing.html", "login.html"})
        for path in ("/", "/index.html", "/login.html", "/css/app.css", "/js/app.js", "/fonts/x.woff2", "/icons/i.svg",
                     "/manifest.webmanifest", "/sw.js"):
            self.assertTrue(rp.served("demo", path), path)
        for path in ("/setup.html", "/admin.html", "/import.html", "/sources.html", "/connect.html", "/share.html",
                     "/connect/return", "/ok.json", "/css/../setup.html"):
            self.assertFalse(rp.served("demo", path), path)
        self.assertFalse(rp.served("no-such-mode", "/"))
        self.assertEqual(rp.pages("no-such-mode"), frozenset())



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
            self.assertEqual(NOBODY.get("/api/me").status_code, 401)   # no visitor yet: slice 2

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
        with mock.patch.object(config, "DEMO", False), extra_route("GET", "/api/test-only/verdict", endpoint, rp.PREVIEW):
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
        with mock.patch.object(config, "DEMO", False):
            self.assertEqual(NOBODY.get("/api/setup").status_code, 200)
            self.assertEqual(NOBODY.get("/setup.html").status_code, 200)
            r = VERA.put(f"/api/profiles/{PID}/latest/seen", json={}, headers=H)
            self.assertNotEqual((r.json() or {}).get("code"), "demo_read_only")
            r = VERA.put(f"/api/profiles/{PID}/latest/seen", json={})   # the cross-site check as before
            self.assertEqual(r.json(), {"detail": "Request refused (cross-site check)."})


if __name__ == "__main__":
    unittest.main(verbosity=2)
