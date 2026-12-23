#!/usr/bin/env python3
"""The sharing port (#1339, docs/superpowers/specs/2026-12-11-sharing-port-design.md): the route policy's "sharing" mode
(server/route_policy.py).

- The SHARING table is three real routes, each ALLOW: a share link's view (POST /api/share/view) and a calendar feed
  (GET and HEAD /api/profiles/{pid}/calendar.ics). Deny by default: every other route is HIDDEN in that mode, whatever
  the method (demo mode's "an unlisted write is READ_ONLY" doesn't apply).
- The mode is the listener's mark in the ASGI scope (scope["sanguity.listener"] == "sharing"), which wins over demo
  mode; never a header. Any other mark is its own, unknown mode, refused for everything (fail closed).
- A refusal in that mode is the share route's own bare 404 (routes_share_links._bare()), so a refused route can't be
  told from a wrong token.
- pages("sharing") is the share page and exactly the files it loads (its src/href and its stylesheets' fonts), without
  the manifest (owner decision), so it stays equal to www/share.html as that changes.
- (sharing-port 2) With the sharing port's settings saved and in force, and an admin with a second factor signed in,
  the mark still serves nothing but those three: Settings' own routes and every page are the bare 404 (Configured).
  Step SHR adds share_links.internet and calendar_feeds.internet, 0 for every link and feed made before it (Schema).
- (sharing-port 3) The listener (server/sharing.py) as python -m server serves it on SHARING_PORT: only those routes,
  the share page's files and robots.txt answer, everything else the bare 404; no cookie in or out; only its trusted
  proxies name a visitor's address; 120 requests a minute an address; its address stands in for the public ones in
  the host and cross-site checks (Address, Listener, PeerAddress, PerAddress).
- (sharing-port 4) Only a share link or calendar feed marked for the internet answers there; any other is a wrong
  token, byte for byte, counted and logged as one. One is marked only while the port is in force and opens, and given at
  its address; a view there says "via": "internet"; a feed there links back only to the public address (Internet,
  LinkBack, Making).

Fictional data only.

  python3 tests/test_sharing_port.py
"""
import contextlib, html.parser, logging, os, re, sqlite3, sys, tempfile, time, unittest
from datetime import date, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-sharing-port-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to be hidden
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

import starlette.requests   # noqa: E402
from starlette.responses import PlainTextResponse   # noqa: E402
from starlette.websockets import WebSocketDisconnect   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from server import (accounts, activity, calendar as feeds, config, crypto, db as dbm, main, profiles as prof, records,   # noqa: E402
                    route_policy, routes_share_links, server_settings, settings, share_links, sharing as listener, twofactor)

CLIENT = None
H = {"X-Sanguity": "1"}
BARE = (404, b"Not found.\n")
PW = "harbour lantern pebble crow"
D = lambda n: (date.today() + timedelta(days=n)).isoformat()
DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
        "events": [{"id": 1, "t": D(-30) + "T09:00:00", "k": "visit", "title": "Annual physical", "sub": "Dr. Fictional Example"}],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 1, "txt": [], "pts": [[D(-30) + "T08:00:00", 13.1, 12, 16, ""]]}],
        "upcoming": [{"t": D(12) + "T10:30:00", "title": "Follow-up visit", "who": "Dr. Fictional Example", "where": "Riverside Clinic"}]}


def marking(mark):
    """main.app behind a listener that marks each http request with mark, as slice 3's sharing listener will."""
    async def app(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, route_policy.LISTENER: mark}
        await main.app(scope, receive, send)
    return app


marked = marking("sharing")
sharing = TestClient(marked)
plain = TestClient(main.app)


def setUpModule():
    global CLIENT
    CLIENT = TestClient(main.app)
    CLIENT.__enter__()   # start-up: the schema and the app's state, as a real start does


def tearDownModule():
    CLIENT.__exit__(None, None, None)


class _Refs(html.parser.HTMLParser):
    """Every src and href attribute value of a page (script, link, svg use, img...)."""
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        self.refs += [v for k, v in attrs if k in ("src", "href") and v]

    handle_startendtag = handle_starttag


def share_page_files() -> frozenset:
    """www/share.html and the files it loads: its src/href that are files (data: dropped, #fragment cut), the fonts its
    stylesheets name (url("../fonts/...")), minus manifest.webmanifest (not served on the sharing port: owner decision)."""
    www = os.path.join(ROOT, "www")
    p = _Refs()
    with open(os.path.join(www, "share.html"), encoding="utf-8") as f:
        p.feed(f.read())
    files = {"share.html"} | {r.split("#", 1)[0] for r in p.refs if not r.startswith("data:")}
    files.discard("")
    for css in sorted(f for f in files if f.startswith("css/") and f.endswith(".css")):
        with open(os.path.join(www, css), encoding="utf-8") as f:
            files |= set(re.findall(r"""url\(["']?\.\./(fonts/[^"')]+)""", f.read()))
    return frozenset(files - {"manifest.webmanifest"})


STEP = next((i for i, s in enumerate(dbm.SCHEMA) if "ALTER TABLE share_links ADD COLUMN internet" in s), None)


def built(upto):
    """An in-memory database built step by step through SCHEMA[:upto], as tests/test_visitprep.py does."""
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


class Schema(unittest.TestCase):
    """Step SHR (sharing-port 2): share_links.internet and calendar_feeds.internet, 1 where the link or feed may be
    opened through the sharing port; every one made before the step is 0, so turning the port on exposes none of them."""
    def test_the_step_is_two_columns_and_nothing_else(self):
        self.assertIsNotNone(STEP, "step SHR is in db.SCHEMA")
        said = [s.strip() for s in re.sub(r"--[^\n]*", "", dbm.SCHEMA[STEP]).split(";") if s.strip()]
        self.assertEqual(said, ["ALTER TABLE share_links ADD COLUMN internet INTEGER NOT NULL DEFAULT 0",
                                "ALTER TABLE calendar_feeds ADD COLUMN internet INTEGER NOT NULL DEFAULT 0"])

    def test_both_tables_have_it(self):
        db = built(len(dbm.SCHEMA))
        for t in ("share_links", "calendar_feeds"):
            col = {r[1]: r for r in db.execute(f"PRAGMA table_info({t})")}["internet"]
            self.assertEqual((col[2], col[3], col[4]), ("INTEGER", 1, "0"), t)

    def test_an_upgrade_leaves_every_link_and_feed_off_the_internet(self):
        db = built(STEP)
        self.assertNotIn("internet", [r[1] for r in db.execute("PRAGMA table_info(share_links)")])
        db.executescript("""
            INSERT INTO users(id, username, pw_hash, created) VALUES(1, 'ann', 'fictional', 0);
            INSERT INTO profiles(id, name, created) VALUES(1, 'Ann Example (fictional)', 0);
            INSERT INTO share_links(profile_id, created_by, created_name, token_hash, scope, created, expires)
                VALUES(1, 1, 'ann', 'h-link', 'sealed', 0, 9);
            INSERT INTO calendar_feeds(profile_id, user_id, token_hash, created) VALUES(1, 1, 'h-feed', 0);""")
        dbm.upgrade(db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(db.execute("SELECT internet FROM share_links").fetchall(), [(0,)])
        self.assertEqual(db.execute("SELECT internet FROM calendar_feeds").fetchall(), [(0,)])
        db.execute("INSERT INTO share_links(profile_id, created_by, created_name, token_hash, scope, created, expires) "
                   "VALUES(1, 1, 'ann', 'h-new', 'sealed', 0, 9)")   # as share_links.create writes one: 0 unless marked
        self.assertEqual(db.execute("SELECT internet FROM share_links WHERE token_hash='h-new'").fetchone(), (0,))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("UPDATE calendar_feeds SET internet=NULL")


class Table(unittest.TestCase):
    def test_the_sharing_table_is_three_real_routes(self):
        routes = {(m, r.path) for r in route_policy.api_routes(main.app) for m in r.methods}
        self.assertEqual(set(route_policy.SHARING), {("POST", "/api/share/view"),
                         ("GET", "/api/profiles/{pid}/calendar.ics"), ("HEAD", "/api/profiles/{pid}/calendar.ics")})
        self.assertLessEqual(set(route_policy.SHARING), routes)
        self.assertEqual(set(route_policy.SHARING.values()), {route_policy.Verdict.ALLOW})
        for k in route_policy.SHARING:
            self.assertIs(route_policy.verdict("sharing", *k), route_policy.Verdict.ALLOW, k)

    def test_everything_else_is_hidden_whatever_the_method(self):
        for r in route_policy.api_routes(main.app):
            for m in r.methods:
                if (m, r.path) not in route_policy.SHARING:
                    self.assertIs(route_policy.verdict("sharing", m, r.path), route_policy.Verdict.HIDDEN, (m, r.path))
        self.assertIs(route_policy.verdict("sharing", "GET", "/api/share/view"), route_policy.Verdict.HIDDEN)
        for m in ("POST", "PUT", "PATCH", "DELETE", "GET", "HEAD"):   # a route no table lists, and none matched
            self.assertIs(route_policy.verdict("sharing", m, "/api/no-such-route"), route_policy.Verdict.HIDDEN, m)
            self.assertIs(route_policy.verdict("sharing", m, None), route_policy.Verdict.HIDDEN, m)

    def test_the_mark_is_the_mode(self):
        self.assertEqual(route_policy.LISTENER, "sanguity.listener")
        self.assertEqual(route_policy.SHARING_MODE, "sharing")
        with mock.patch.object(config, "DEMO", False):
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
            self.assertIsNone(route_policy.mode_of({"type": "http", "headers": [(b"sanguity-listener", b"sharing")]}))
            # a mark no listener should set is its own mode, unknown, so refused: a mistyped listener serves nothing
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "other"}), "other")
            self.assertIs(route_policy.verdict("other", "GET", "/api/me"), route_policy.Verdict.HIDDEN)
            self.assertIsNone(route_policy.mode_of({"type": "http"}))
            # an empty mark is a mark too: its own unknown mode, refused, never the normal app
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": ""}), "")
            self.assertIs(route_policy.verdict("", "GET", "/api/me"), route_policy.Verdict.HIDDEN)
        with mock.patch.object(config, "DEMO", True):   # the mark first (demo §5.3)
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "other"}), "other")
            self.assertEqual(route_policy.mode_of({"type": "http"}), "demo")

    def test_on_sharing_is_the_mark_alone(self):   # (sharing-port 4)
        on = route_policy.on_sharing
        self.assertTrue(on({"type": "http", "sanguity.listener": "sharing"}))
        for scope in ({"type": "http"}, {"type": "http", "sanguity.listener": "other"}, {"type": "http", "sanguity.listener": ""},
                      {"type": "http", "headers": [(b"sanguity-listener", b"sharing")]}):
            self.assertFalse(on(scope), scope)
        with mock.patch.object(config, "DEMO", True):   # weakened: demo mode on for this assertion only
            self.assertFalse(on({"type": "http"}))

    def test_share_page_files_match_share_html(self):
        # www/share.html's src/href (script, link, svg use), data: dropped, #fragment cut; plus url("../fonts/…") in
        # each stylesheet it links; minus manifest.webmanifest (owner decision)
        self.assertEqual(route_policy.pages("sharing"), share_page_files())
        self.assertIn("share.html", route_policy.pages("sharing"))
        for p in route_policy.pages("sharing"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "www", p)), p)
        self.assertFalse({"index.html", "login.html", "sw.js", "js/pwa.js", "manifest.webmanifest"} & route_policy.pages("sharing"))
        self.assertEqual(route_policy.MODES["sharing"].dirs, ())   # no folder served whole: each file named

    def test_a_refusal_is_the_share_routes_bare_404(self):
        answer = route_policy.MODES["sharing"].answer
        self.assertIsNone(answer(route_policy.Verdict.ALLOW))
        bare = routes_share_links._bare()
        for v in (route_policy.Verdict.HIDDEN, route_policy.Verdict.READ_ONLY, route_policy.Verdict.PREVIEW):
            got = answer(v)
            self.assertIsNotNone(got, v)
            self.assertEqual(got.status_code, 404, v)
            self.assertEqual(got.body, bare.body, v)
            self.assertEqual(got.body, b"Not found.\n", v)
            self.assertEqual(got.media_type, bare.media_type, v)
            self.assertEqual(got.headers.get("content-type"), "text/plain; charset=utf-8", v)
            self.assertEqual(got.headers.get("cache-control"), "no-store", v)
            self.assertEqual(sorted(got.headers.items()), sorted(bare.headers.items()), v)



ADA_SECRET = "KRUGS4ZANFZSAYJB"   # a fictional authenticator app's secret
SETTINGS = {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test", "SHARING_TRUSTED_PROXIES": "172.18.0.0/16"}
DOES = {"/api/settings/install/restart/values": {"values": {"SHARING_PORT": None}, "confirm": "change it"}}   # served, it'd turn the port off


def same(tc, r, wrong):
    """r is a wrong token's answer (wrong): status, body (none for a HEAD, as HTTP says) and every header but date."""
    tc.assertEqual((wrong.status_code, wrong.content), BARE)
    tc.assertEqual(r.status_code, wrong.status_code)
    tc.assertEqual(r.content, b"" if r.request.method == "HEAD" else wrong.content)
    tc.assertEqual({k: v for k, v in r.headers.items() if k != "date"}, {k: v for k, v in wrong.headers.items() if k != "date"})


def signed_in(username, secret):
    """A client signed in as username with the authenticator app's code now: an admin with a second factor."""
    c = TestClient(main.app)
    r = c.post("/api/login", json={"username": username, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    code = twofactor._code(secret, int(time.time() // twofactor.PERIOD))
    r = c.post("/api/login/code", json={"ticket": r.json()["ticket"], "code": code}, headers=H)
    assert r.status_code == 200, r.text
    return c


def link_and_feed(username, name, internet=True):
    """A member's profile (fictional), signed in on the main port, with a share link of its visits and a calendar
    feed: (the member's client, the profile's id, the link's token, the feed's token). Both marked for the internet
    unless internet is False (then made with the sharing port's settings in force)."""
    db = dbm.connect()
    uid = accounts.create(db, username, password=PW)[0]
    pid = prof.create_profile(db, name, owner_id=uid)
    with dbm.transaction(db):
        records.store(db, pid, DATA, "dataset")
    db.close()
    c = TestClient(main.app)
    r = c.post("/api/login", json={"username": username, "password": PW}, headers=H)
    assert r.status_code == 200, r.text
    r = c.post(f"/api/profiles/{pid}/links", json={"sections": ["visits"], "internet": internet}, headers=H)
    assert r.status_code == 200, r.text
    link = r.json()["path"].split("#", 1)[1]
    r = c.post(f"/api/profiles/{pid}/calendar", json={"internet": internet}, headers=H)
    assert r.status_code == 200, r.text
    return c, pid, link, r.json()["path"].split("token=", 1)[1]


def in_force(values):
    """values saved as python -m server.manage config set saves them, then in force after a restart (in-process, as
    Configured's) that ran healthy."""
    server_settings.change(values, by="the command line")
    server_settings.start(say=lambda *a: None)
    server_settings.promote(say=lambda *a: None)


class Address(unittest.TestCase):
    """(sharing-port 3) On the sharing listener its own address stands in for the public addresses (design 5.4): the
    host check (#1064) passes its name, an IP address, a name without a dot and the network-only names, and refuses
    any other, the public addresses' included; the cross-site check takes an Origin equal to it."""
    @classmethod
    def setUpClass(cls):
        in_force(SETTINGS)
        cls.owner, cls.pid, cls.link, cls.feed = link_and_feed("pia", "Pia Example (fictional)")
        with contextlib.closing(dbm.connect()) as db:
            settings.put(db, "host.publicOrigins", ["https://health.example.test"])
        settings.forget_saved()

    @classmethod
    def tearDownClass(cls):
        server_settings.reset()
        with contextlib.closing(dbm.connect()) as db:
            settings.clear(db, ["host.publicOrigins"], "install")
        settings.forget_saved()

    def test_the_host_check_takes_the_sharing_address(self):
        for host in ("share.example.test", "SHARE.example.test.", "share.example.test:8444", "203.0.113.5",
                     "[2001:db8::5]:8444", "sanguity", "localhost", "box.lan"):
            r = sharing.get("/api/me", headers={"Host": host})
            self.assertEqual((r.status_code, r.content), BARE, host)   # past the host check, to the policy's 404
        for host in ("health.example.test", "rebind.example.net", "share.example.test.rebind.example.net"):
            with self.subTest(host=host), self.assertLogs("sanguity.security", logging.WARNING) as said:
                r = sharing.get("/api/me", headers={"Host": host})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": main.HOST_REFUSED}), host)
            self.assertIn('"event":"host.refused"', said.output[0])
        r = sharing.get("/api/me", headers={"Host": "share.example.test", "X-Forwarded-Host": "rebind.example.net"})
        self.assertEqual(r.status_code, 400, "a forwarded name too, where one reaches the app")

    def test_the_main_port_keeps_the_public_addresses(self):
        self.assertEqual(plain.get("/api/healthz", headers={"Host": "health.example.test"}).status_code, 204)
        self.assertEqual(plain.get("/api/healthz", headers={"Host": "share.example.test"}).status_code, 400)

    def test_the_cross_site_check_takes_the_sharing_address(self):
        def view(host, origin):
            return sharing.post("/api/share/view", json={"token": self.link}, headers={**H, "Host": host, "Origin": origin})
        self.assertEqual(view("share.example.test", "https://share.example.test").status_code, 200)
        self.assertEqual(view("sanguity:8444", "https://share.example.test").status_code, 200, "the address alone")
        for origin in ("https://health.example.test", "https://elsewhere.example", "https://share.example.test:8444"):
            with self.subTest(origin=origin):
                r = view("sanguity:8444", origin)
                self.assertEqual((r.status_code, r.json()), (403, {"detail": "Request refused (cross-site check)."}))


class Configured(unittest.TestCase):
    """(sharing-port 2) With the sharing port's settings saved and in force, and an admin with a second factor signed
    in, the listener's mark still serves only the three SHARING routes: every other route, Settings' own among them,
    and every page is the bare 404 whatever the cookie, and nothing is saved or restarted through it."""
    @classmethod
    def setUpClass(cls):
        db = dbm.connect()
        accounts.create(db, "ada", password=PW, is_admin=True)
        db.execute("UPDATE users SET totp_secret=? WHERE username='ada'", (crypto.enc(ADA_SECRET),))
        db.close()
        cls.admin = signed_in("ada", ADA_SECRET)
        r = cls.admin.put("/api/settings/install/restart/values", json={"values": SETTINGS, "confirm": "change it"}, headers=H)
        assert r.status_code == 200, r.text
        server_settings.start(say=lambda *a: None)   # (the restart, in-process, as tests/test_server_settings.py does)
        cls.wrong = sharing.post("/api/share/view", json={"token": "y" * 43}, headers=H)

    @classmethod
    def tearDownClass(cls):
        server_settings.reset()

    def test_the_settings_are_in_force_and_the_table_didnt_grow(self):
        self.assertEqual({n: server_settings.value(n) for n in SETTINGS}, SETTINGS)
        rows = {r["name"]: r for r in self.admin.get("/api/settings/install/restart").json()["settings"]}
        self.assertEqual(rows["SHARING_PORT"]["value"], 8444)   # (the app's own port: Settings as before)
        self.assertEqual(set(route_policy.SHARING), {("POST", "/api/share/view"), ("GET", "/api/profiles/{pid}/calendar.ics"),
                                                     ("HEAD", "/api/profiles/{pid}/calendar.ics")})

    def test_every_other_route_and_page_is_refused_with_an_admin_signed_in(self):
        c = TestClient(marked, cookies=dict(self.admin.cookies))
        before = server_settings.next_values()
        heads = {**H, "Origin": "http://testserver"}
        with mock.patch.object(server_settings, "stop_soon") as stop:   # weakened: no real stop is scheduled; the call is asserted
            for r in route_policy.api_routes(main.app):
                path = re.sub(r"\{[^}]+\}", "1", r.path)
                for m in r.methods:
                    if (m, r.path) in route_policy.SHARING:
                        continue
                    with self.subTest(m=m, path=r.path), self.assertNoLogs("sanguity.security", logging.WARNING):
                        same(self, c.request(m, path, headers=heads, json=DOES.get(r.path) if m in ("PUT", "POST", "PATCH") else None), self.wrong)
            for page in ("/", "/settings.html", "/js/restart.js", "/js/settings-nav.js", "/js/groups.js", "/login.html", "/sw.js"):
                r = c.get(page)
                self.assertEqual((r.status_code, r.content), BARE, page)
        stop.assert_not_called()
        self.assertEqual(server_settings.next_values(), before, "nothing saved through the sharing port")


class Listener(unittest.TestCase):
    """(sharing-port 3) sharing.sharing_app(main.app), as python -m server serves it on the sharing port with its
    settings in force: only the SHARING routes, the share page's files and robots.txt answer; everything else is the
    bare 404 the app gives a wrong token, logged nowhere but its method at Debug."""
    @classmethod
    def setUpClass(cls):
        in_force(SETTINGS)
        cls.owner, cls.pid, cls.link, cls.feed = link_and_feed("lena", "Lena Example (fictional)")
        cls.app = listener.sharing_app(main.app)

    @classmethod
    def tearDownClass(cls):
        server_settings.reset()

    def setUp(self):
        for patch in (mock.patch.object(listener, "LIMIT", listener.Window()),   # weakened: each test counts its requests from none
                      mock.patch.object(share_links, "throttle", share_links.ShareThrottle())):   # weakened: and its wrong tokens
            patch.start()
            self.addCleanup(patch.stop)
        self.c = self.client()
        self.wrong = self.c.post("/api/share/view", json={"token": "x" * 43}, headers=H)

    def client(self, peer=("203.0.113.5", 50000), app=None, **kw):
        return TestClient(app or self.app, base_url="http://share.example.test", client=peer, **kw)

    def same(self, r):
        same(self, r, self.wrong)

    def test_only_the_listed_routes_and_files(self):
        with mock.patch.object(listener, "REQUESTS", 10**6):   # weakened: the sweep sends more than one address's minute
            for r in route_policy.api_routes(main.app):
                path = re.sub(r"\{[^}]+\}", "1", r.path)
                for m in r.methods:
                    if (m, r.path) in route_policy.SHARING:
                        continue
                    with self.subTest(m=m, path=r.path), self.assertNoLogs("sanguity.security", logging.INFO):
                        self.same(self.c.request(m, path, headers=H))
            pages = [f"/{p}" for p in main.PAGES if p != "share.html"] + [
                "/", "/sw.js", "/manifest.webmanifest", "/connect/return", "/js/admin.js", "/css/summary.css",
                "/icons/icon-192.png", "/icons/lucide-LICENSE.txt", "/js/", "/fonts/", "/share.html/",
                "/%2e%2e/server/main.py", "/server/main.py", "/.env", "/api", "/robots.txt/"]
            for page in pages:
                with self.subTest(page=page), self.assertNoLogs("sanguity.security", logging.INFO):
                    r = self.c.get(page)
                    self.assertEqual((r.status_code, r.content), BARE, page)
                    self.assertNotIn("content-disposition", r.headers, "a page's refusal is shown, not downloaded")

    def test_the_share_page_and_its_files(self):
        for p in sorted(route_policy.pages("sharing")):
            with self.subTest(p=p):
                with open(os.path.join(main.WWW, p), "rb") as f:
                    body = f.read()
                r = self.c.get("/" + p)
                self.assertEqual((r.status_code, r.content), (200, body))
                self.assertEqual(r.headers["content-type"].split(";")[0], main.STATIC_TYPES[os.path.splitext(p)[1]])
                self.assertEqual(r.headers["cache-control"], main.FONT_CACHE if p.startswith("fonts/") else "no-store")
                self.assertEqual(r.headers["content-security-policy"], main.PAGE_CSP)
                h = self.c.head("/" + p)
                self.assertEqual((h.status_code, h.content, h.headers["content-length"]), (200, b"", str(len(body))))
        for m in ("POST", "PUT", "DELETE", "OPTIONS"):
            r = self.c.request(m, "/share.html")
            self.assertEqual((r.status_code, r.content), BARE, m)
        with mock.patch.object(main, "WWW", tempfile.mkdtemp(prefix="sanguity-no-www-")):   # weakened: a www/ without the files is the case under test
            r = self.c.get("/share.html")
        self.assertEqual((r.status_code, r.content), BARE, "a file that isn't there: the same 404, never an error")

    def test_robots_turns_every_crawler_away(self):
        r = self.c.get("/robots.txt")
        self.assertEqual((r.status_code, r.text, r.headers["content-type"]),
                         (200, "User-agent: *\nDisallow: /\n", "text/plain; charset=utf-8"))
        self.assertEqual(r.headers["x-robots-tag"], "noindex, nofollow")
        h = self.c.head("/robots.txt")
        self.assertEqual((h.status_code, h.content), (200, b""))
        for m in ("POST", "PUT"):
            r = self.c.request(m, "/robots.txt")
            self.assertEqual((r.status_code, r.content), BARE, m)

    def test_the_share_view_and_the_feed_answer(self):
        r = self.c.post("/api/share/view", json={"token": self.link}, headers={**H, "Origin": "https://share.example.test"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("visits", r.json())
        r = self.c.post("/api/share/view", json={"token": self.link}, headers={**H, "Origin": "https://elsewhere.example"})
        self.assertEqual(r.status_code, 403)
        for m in ("GET", "HEAD"):
            r = self.c.request(m, f"/api/profiles/{self.pid}/calendar.ics", params={"token": self.feed})
            self.assertEqual(r.status_code, 200, m)
            self.assertTrue(r.headers["cache-control"].startswith("private"), m)

    def test_only_refuses_whatever_the_app_behind_would_answer(self):
        seen = []

        async def behind(scope, receive, send):   # answers everything: only Only stands between
            seen.append(scope)
            await PlainTextResponse("behind")(scope, receive, send)
        c = self.client(app=listener.Only(behind, main.app, "https://share.example.test"))
        with mock.patch.object(listener, "REQUESTS", 10**6):   # weakened: the sweep sends more than one address's minute
            for r in route_policy.api_routes(main.app):
                path = re.sub(r"\{[^}]+\}", "1", r.path)
                for m in r.methods:
                    got = c.request(m, path, headers=H)
                    ok = (m, r.path) in route_policy.SHARING
                    self.assertEqual((got.status_code, got.content),
                                     (200 if ok else 404, b"" if m == "HEAD" else b"behind" if ok else b"Not found.\n"), (m, r.path))
            self.assertEqual(c.get("/login.html").status_code, 404)
            self.assertEqual(c.get("/share.html").status_code, 200)
        self.assertEqual({(s["method"], s["path"]) for s in seen},
                         {(m, p.replace("{pid}", "1")) for m, p in route_policy.SHARING})
        self.assertEqual({s[route_policy.LISTENER] for s in seen}, {"sharing"})

    def test_a_websocket_is_closed_unanswered(self):
        for path in ("/api/share/view", "/share.html", "/"):
            with self.subTest(path=path), self.assertRaises(WebSocketDisconnect) as closed:
                with self.c.websocket_connect(path):
                    pass
            self.assertEqual(closed.exception.code, 1008)

    def test_a_profile_id_that_is_no_number_is_the_bare_404(self):   # a feed's address needs a whole profile id
        for pid in ("abc", "9" * 30, "-1", "1.5", "\u0661"):
            for m in ("GET", "HEAD"):
                r = self.c.request(m, f"/api/profiles/{pid}/calendar.ics", params={"token": self.feed})
                nothing = self.c.request(m, "/api/nothing/here")   # what any address the port doesn't serve answers
                self.assertEqual((r.status_code, r.content, dict(r.headers)), (nothing.status_code, nothing.content, dict(nothing.headers)), (m, pid))
                self.assertEqual((r.status_code, r.content), (404, b"" if m == "HEAD" else b"Not found.\n"), (m, pid))

    def test_what_the_internet_sends_leaves_no_warning_in_the_log(self):
        """An upgrade request, or one that doesn't parse, sent to the port itself: refused with no line at Warning
        (the sharing port's connections log to a logger of their own that answers only errors, as quietly as any)."""
        import socket, threading
        from server import __main__ as M
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        server = M.sharing_server(self.app, port)
        server.config.host = "127.0.0.1"
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(server.started)
        self.addCleanup(lambda: (setattr(server, "should_exit", True), thread.join(10)))
        said = []

        class Catch(logging.Handler):
            def emit(self, record):
                said.append((record.levelno, record.name))
        catch = Catch()
        root = logging.getLogger("uvicorn.error")
        root.addHandler(catch)
        self.addCleanup(root.removeHandler, catch)
        upgrade = (b"GET /x HTTP/1.1\r\nHost: share.example.test\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n"
                   b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")
        for raw in (upgrade, b"\0junk\r\n\r\n", b"GET / HTTP/1.1\r\nHost\r\n\r\n"):
            for _ in range(3):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
                    c.sendall(raw)
                    c.settimeout(3)
                    try:
                        c.recv(65536)
                    except OSError:   # weakened: a refused or malformed request may be closed without an answer
                        pass
        self.assertEqual([x for x in said if x[0] >= logging.WARNING], [], "nothing at Warning or above for what is only refused")
        self.assertIs(server.config.http, M.HeadInTime)
        self.assertEqual(logging.getLogger(M.SHARING_LOG).level, logging.ERROR)

    def test_a_refusal_logs_its_method_alone_at_debug(self):
        with self.assertLogs("sanguity.sharing", logging.DEBUG) as said, self.assertNoLogs("sanguity.security", logging.INFO):
            self.c.post(f"/api/profiles/{self.pid}/calendar.ics?token={self.feed}", headers=H)
            self.c.get("/login.html?next=/settings.html")
        self.assertEqual(said.output, ["DEBUG:sanguity.sharing:request POST (not served) 404",
                                       "DEBUG:sanguity.sharing:request GET (not served) 404"])

    def test_a_cross_site_refusal_is_logged_nowhere(self):
        """(sharing-port 3's review) As Only's refusal of a foreign name: any request comes from the internet, and there's
        no session on this port for the cross-site check to protect, so its refusal is still 403 but no security-log
        line. The app's own port logs it as before."""
        refused = (403, {"detail": "Request refused (cross-site check)."})
        with self.assertNoLogs("sanguity.security", logging.INFO):
            r = self.c.post("/api/share/view", json={"token": self.link})   # without X-Sanguity
            self.assertEqual((r.status_code, r.json()), refused)
            r = self.c.post("/api/share/view", json={"token": self.link}, headers={**H, "Origin": "https://elsewhere.example"})
            self.assertEqual((r.status_code, r.json()), refused)
        with self.assertLogs("sanguity.security", logging.WARNING) as said:
            r = plain.post("/api/share/view", json={"token": self.link}, headers={**H, "Origin": "https://elsewhere.example"})
        self.assertEqual((r.status_code, r.json()), refused)
        self.assertIn('"event":"csrf.refused"', said.output[0])

    def test_wrong_tokens_count_by_the_address_its_trusted_proxies_name(self):
        def wrong(c, xff):
            return c.post("/api/share/view", json={"token": "w" * 43}, headers={**H, "X-Forwarded-For": xff}).status_code
        proxy = self.client(("172.18.0.9", 40000))   # in SHARING_TRUSTED_PROXIES
        self.assertEqual([wrong(proxy, "198.51.100.7") for _ in range(10)], [404] * 10)
        self.assertEqual(wrong(proxy, "198.51.100.7"), 429, "that visitor's own count")
        self.assertEqual(wrong(proxy, "192.0.2.1, 198.51.100.7"), 429, "a client's own entry, left of the proxy's, isn't believed")
        self.assertEqual(wrong(proxy, "198.51.100.8"), 404, "another visitor through the same proxy")
        stranger = self.client(("203.0.113.6", 50000))   # not a trusted proxy: what it forwards isn't read
        self.assertEqual([wrong(stranger, f"198.51.100.{n}") for n in range(20, 30)], [404] * 10)
        self.assertEqual(wrong(stranger, "198.51.100.99"), 429)

    def test_every_answer_has_nginxs_headers(self):
        answers = {"page": self.c.get("/share.html"), "font": self.c.get("/fonts/inter-v4.001-latin.woff2"),
                   "robots": self.c.get("/robots.txt"), "refused page": self.c.get("/login.html"),
                   "refused route": self.c.get("/api/me"), "wrong token": self.wrong,
                   "view": self.c.post("/api/share/view", json={"token": self.link}, headers=H),
                   "feed": self.c.get(f"/api/profiles/{self.pid}/calendar.ics", params={"token": self.feed}),
                   "cross-site": self.c.post("/api/share/view", json={"token": self.link},
                                             headers={**H, "Origin": "https://elsewhere.example"})}
        for what, r in answers.items():
            with self.subTest(what=what):
                for k in ("Content-Security-Policy", "X-Content-Type-Options", "X-Robots-Tag", "Referrer-Policy", "X-Frame-Options"):
                    self.assertEqual(r.headers.get(k), main.PAGE_HEADERS[k], k)
                self.assertIn("cache-control", r.headers)
                self.assertNotIn("set-cookie", r.headers)
                self.assertNotIn("strict-transport-security", r.headers, "plain HTTP: never HSTS")

    def test_a_session_cookie_is_neither_read_nor_set(self):
        cookie = dict(self.owner.cookies)
        self.assertTrue(cookie)
        self.same(self.client(cookies=cookie).get("/api/me"))
        r = self.client(cookies=cookie).post("/api/share/view", json={"token": self.link}, headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("set-cookie", r.headers)
        seen = []

        async def behind(scope, receive, send):
            seen.append(dict(scope["headers"]))
            await PlainTextResponse("behind", headers={"Set-Cookie": "s=fictional; Path=/"})(scope, receive, send)
        c = self.client(app=listener.Only(behind, main.app, "https://share.example.test"), cookies=cookie)
        r = c.post("/api/share/view", json={"token": self.link}, headers=H)
        self.assertEqual((r.status_code, r.headers.get("set-cookie")), (200, None))
        self.assertNotIn(b"cookie", seen[-1])

    def test_a_name_not_the_sharing_addresss_is_refused_unlogged(self):
        for path in ("/share.html", "/robots.txt", "/api/share/view", "/login.html"):
            with self.subTest(path=path), self.assertNoLogs("sanguity.security", logging.INFO):
                r = self.c.get(path, headers={"Host": "rebind.example.net"})
            self.assertEqual((r.status_code, r.json()), (400, {"detail": main.HOST_REFUSED}), path)
            self.assertEqual(r.headers["x-robots-tag"], "noindex, nofollow")
        for host in ("share.example.test", "203.0.113.5", "sanguity:8444"):
            self.assertEqual(self.c.get("/robots.txt", headers={"Host": host}).status_code, 200, host)
        r = self.c.get("/robots.txt", headers={"Host": "share.example.test", "X-Forwarded-Host": "rebind.example.net"})
        self.assertEqual(r.status_code, 200, "a forwarded name is dropped (Peer), never read")

    def test_nginxs_caps_on_what_it_serves(self):
        sent = {**H, "Content-Type": "application/json"}
        r = self.c.post("/api/share/view", content=b"x" * 2048, headers=sent)
        self.assertEqual((r.status_code, r.text), (413, "That's more than this address takes."))
        self.assertEqual(r.headers["x-robots-tag"], "noindex, nofollow")
        r = self.c.post("/api/share/view", content=(b"x" * 512 for _ in range(4)), headers=sent)
        self.assertEqual(r.status_code, 413, "sent without its length: refused as it arrives")
        r = self.c.request("GET", f"/api/profiles/{self.pid}/calendar.ics", params={"token": self.feed}, content=b"x" * 2048)
        self.assertEqual(r.status_code, 413)
        self.assertEqual(self.c.request("GET", "/share.html", content=b"x").status_code, 413, "a page takes nothing")
        self.assertEqual(self.c.post("/api/share/view", json={"token": self.link}, headers=H).status_code, 200, "within them")

    def test_a_body_cut_short_reaches_nothing_and_is_logged_nowhere(self):
        """(sharing-port 3's review) A visitor who sends less of a body than its Content-Length says, then goes, gets
        a plain 400 (request body limits, #1964) and the route never runs, as nginx reads a whole body before passing a
        request on: else every such request from the internet was an error in the log and in the diagnostic report's
        recent errors."""
        import asyncio
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/api/share/view", "raw_path": b"/api/share/view", "query_string": b"", "root_path": "",
                 "client": ("203.0.113.5", 50000), "server": ("share.example.test", 80),
                 "headers": [(b"host", b"share.example.test"), (b"x-sanguity", b"1"), (b"content-type", b"application/json"),
                             (b"content-length", b"100")]}

        def receiving(*parts):   # each (body, more to come), then the visitor gone
            left = [{"type": "http.request", "body": b, "more_body": more} for b, more in parts]

            async def receive():
                return left.pop(0) if left else {"type": "http.disconnect"}
            return receive

        def ask(app, receive):
            said, raised = [], []

            async def send(msg):
                said.append(msg)
            try:
                asyncio.run(app(scope, receive, send))
            except Exception as e:   # weakened: records what uvicorn would log as "Exception in ASGI application"; the test asserts none was raised
                raised.append(type(e).__name__)
            return said, raised
        said, raised = ask(self.app, receiving((b'{"token":"', True), (self.link[:10].encode(), True)))
        self.assertEqual((said[0]["status"], said[1]["body"], raised), (400, b"The request's body didn't all arrive.", []),
                         "(request body limits, #1964) a plain 400 from https_guard.Limits, read whole before the route")
        seen = []

        async def behind(scope, receive, send):
            seen.append(await starlette.requests.Request(scope, receive).body())
            await PlainTextResponse("behind")(scope, receive, send)
        only = listener.Only(behind, main.app, "https://share.example.test")
        said, raised = ask(only, receiving((b'{"token":"', True)))
        self.assertEqual((said[0]["status"], raised), (400, []), "(request body limits, #1964) Limits' plain 400")
        self.assertEqual(seen, [], "the route never ran")
        whole = b'{"token":"' + b"z" * 43 + b'"}'
        said, raised = ask(only, receiving((whole[:9], True), (whole[9:], False)))
        self.assertEqual((said[0]["status"], raised, seen), (200, [], [whole]), "a whole body reaches it as it was sent")

    def test_each_address_gets_120_requests_a_minute(self):
        self.assertEqual([self.c.get("/robots.txt").status_code for _ in range(119)], [200] * 119)   # (setUp's was the 1st)
        for path in ("/robots.txt", "/share.html", "/login.html", "/api/share/view"):
            r = self.c.get(path)
            self.assertEqual((r.status_code, r.content), (429, b"Too many requests. Try again later.\n"), path)
            self.assertTrue(1 <= int(r.headers["retry-after"]) <= 60, path)
            self.assertEqual(r.headers["x-robots-tag"], "noindex, nofollow", path)
        other = self.client(("198.51.100.50", 50000))
        self.assertEqual(other.get("/robots.txt").status_code, 200, "another address: its own count")
        for _ in range(10):
            other.post("/api/share/view", json={"token": "w" * 43}, headers=H)
        theirs = other.post("/api/share/view", json={"token": "w" * 43}, headers=H)   # the share route's own 429
        mine = self.c.post("/api/share/view", json={"token": "w" * 43}, headers=H)     # the listener's
        self.assertEqual((mine.status_code, mine.content), (theirs.status_code, theirs.content))
        strip = lambda r: {k: v for k, v in r.headers.items() if k not in ("date", "retry-after")}   # noqa: E731
        self.assertEqual(strip(mine), strip(theirs))


class Marked(unittest.TestCase):
    """main.app with the sharing listener's mark: only the SHARING routes answer, everything else is the bare 404."""
    @classmethod
    def setUpClass(cls):
        db = dbm.connect()
        uid = accounts.create(db, "olive", password=PW)[0]
        cls.pid = prof.create_profile(db, "Olive Example (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "dataset")
        db.close()
        cls.owner = TestClient(main.app)
        r = cls.owner.post("/api/login", json={"username": "olive", "password": PW}, headers=H)
        assert r.status_code == 200, r.text
        r = cls.owner.post(f"/api/profiles/{cls.pid}/links", json={"sections": ["visits"]}, headers=H)
        assert r.status_code == 200, r.text
        cls.link = r.json()["path"].split("#", 1)[1]
        r = cls.owner.post(f"/api/profiles/{cls.pid}/calendar", json={}, headers=H)
        assert r.status_code == 200, r.text
        cls.feed = r.json()["path"].split("token=", 1)[1]
        with contextlib.closing(dbm.connect()) as db, dbm.transaction(db):   # (sharing-port 4) only those marked for the internet answer there
            db.execute("UPDATE share_links SET internet=1 WHERE profile_id=?", (cls.pid,))
            db.execute("UPDATE calendar_feeds SET internet=1 WHERE profile_id=?", (cls.pid,))
        # the reference: a wrong token's answer (asked once: wrong tokens are rate-limited)
        cls.wrong = sharing.post("/api/share/view", json={"token": "x" * 43}, headers=H)

    def same(self, r):
        same(self, r, self.wrong)

    def test_only_the_listed_routes(self):
        for r in route_policy.api_routes(main.app):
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
            with self.subTest(m=m, path=path), self.assertNoLogs("sanguity.security", logging.WARNING):
                self.same(sharing.request(m, path))                                     # no X-Sanguity
                self.same(sharing.request(m, path, headers={**H, "Origin": "https://elsewhere.example"}))

    def test_unknown_paths_and_methods(self):
        for m, path in (("GET", "/api/nope"), ("POST", "/api/share/view/x"), ("GET", "/api//me"),
                        ("OPTIONS", "/api/share/view"), ("GET", "/api/share/view"), ("PUT", "/api/share/view"),
                        ("POST", f"/api/profiles/{self.pid}/calendar.ics")):
            with self.subTest(m=m, path=path):
                self.same(sharing.request(m, path, headers=H))

    def test_a_session_cookie_is_ignored(self):
        cookie = dict(self.owner.cookies)                       # the signed-in owner's
        self.assertTrue(cookie)
        r = sharing.get("/api/me", cookies=cookie)
        self.same(r)
        req = starlette.requests.Request({"type": "http", "method": "GET", "path": "/api/me", "headers":
            [(b"cookie", "; ".join(f"{k}={v}" for k, v in cookie.items()).encode())], "sanguity.listener": "sharing"})
        db = dbm.connect()
        try:
            self.assertIsNone(main._session(req, db))
            unmarked = starlette.requests.Request({k: v for k, v in req.scope.items() if k != "sanguity.listener"})
            self.assertIsNotNone(main._session(unmarked, db))   # the same cookie, unmarked: the owner's session
        finally:
            db.close()
        with mock.patch.object(main.once, "handle", wraps=main.once.handle) as h:
            r = sharing.post("/api/share/view", json={"token": self.link}, headers={**H, main.once.HEADER: "k1"}, cookies=cookie)
            self.assertEqual(r.status_code, 200)
            self.assertIsNone(h.call_args.args[2])

    def test_an_unknown_mark_is_refused(self):
        for mark in ("", "other"):
            c = TestClient(marking(mark))
            for m, path in (("GET", "/api/healthz"), ("POST", "/api/share/view"), ("GET", "/"), ("GET", "/share.html")):
                with self.subTest(mark=mark, m=m, path=path):
                    r = c.request(m, path, headers=H, json={"token": self.link} if m == "POST" else None)
                    self.assertEqual(r.status_code, 404)   # refused (demo's JSON 404, tests/test_demo_mode.py)
                    self.assertNotIn(b"Olive", r.content)

    def test_without_a_sharing_address_a_name_is_refused(self):   # (sharing-port 3) none set: no name is the port's
        self.assertEqual(server_settings.value("SHARING_ADDRESS"), "")
        with self.assertLogs("sanguity.security", logging.WARNING):
            r = sharing.get("/api/me", headers={"Host": "share.example.test"})
        self.assertEqual((r.status_code, r.json()), (400, {"detail": main.HOST_REFUSED}))
        for host in ("203.0.113.5", "sanguity", "localhost"):
            self.same(sharing.get("/api/me", headers={"Host": host}))

    def test_unmarked_requests_unchanged(self):
        self.assertEqual(plain.get("/api/healthz").status_code, 204)
        self.assertEqual(plain.get("/api/me").status_code, 401)
        self.assertEqual(plain.post("/api/share/view", json={"token": self.link}, headers=H).status_code, 200)
        self.assertEqual(plain.get("/api/nope").json(), {"detail": "Not Found"})   # FastAPI's own, as before


class Internet(unittest.TestCase):
    """(sharing-port 4) On the sharing port only a link or feed marked for the internet answers. Any other is answered,
    counted and logged as a wrong token is, byte for byte, and its view or fetch touches nothing. On the app's own port
    every working one answers, as before. A view through the sharing port says so in the profile's activity."""
    @classmethod
    def setUpClass(cls):
        in_force(SETTINGS)
        cls.out = link_and_feed("nina", "Nina Example (fictional)", internet=True)
        cls.home = link_and_feed("omar", "Omar Example (fictional)", internet=False)
        cls.app = listener.sharing_app(main.app)

    @classmethod
    def tearDownClass(cls):
        server_settings.reset()

    def setUp(self):
        for patch in (mock.patch.object(listener, "LIMIT", listener.Window()),   # weakened: each test counts its requests from none
                      mock.patch.object(share_links, "throttle", share_links.ShareThrottle()),   # weakened: and its wrong tokens
                      mock.patch.object(feeds, "throttle", feeds.FeedThrottle())):   # weakened: and its wrong feed tokens
            patch.start()
            self.addCleanup(patch.stop)
        self.c = TestClient(self.app, base_url="http://share.example.test", client=("203.0.113.5", 50000))

    def view(self, c, token, **more):
        return c.post("/api/share/view", json={"token": token, **more}, headers=H)

    def fetch(self, c, pid, token, method="GET"):
        return c.request(method, f"/api/profiles/{pid}/calendar.ics", params={"token": token})

    def test_a_link_not_marked_is_a_wrong_token_there(self):
        link = self.home[2]
        for c in (self.c, sharing):   # the listener, and the app behind it alone (its guard's mark)
            with self.subTest(c=c):
                wrong = self.view(c, "x" * 43)
                for more in ({}, {"section": "visits"}, {"photo": 1}, {"card": 1, "side": "front"}):
                    same(self, self.view(c, link, **more), wrong)
        self.assertEqual(self.view(plain, link).status_code, 200, "on the app's own port, as before")

    def test_a_marked_link_answers_on_both(self):
        for c in (self.c, sharing, plain):
            self.assertEqual(self.view(c, self.out[2]).status_code, 200)

    def test_a_feed_not_marked_is_a_wrong_token_there(self):
        _, pid, _, feed = self.home
        for c in (self.c, sharing):
            with self.subTest(c=c):
                wrong = self.fetch(c, pid, "z" * 43)
                for m in ("GET", "HEAD"):
                    same(self, self.fetch(c, pid, feed, m), wrong)
        self.assertEqual(self.fetch(plain, pid, feed).status_code, 200, "on the app's own port, as before")
        for c in (self.c, sharing, plain):
            self.assertEqual(self.fetch(c, self.out[1], self.out[3]).status_code, 200)

    def test_counted_as_a_wrong_token(self):
        strip = lambda r: {k: v for k, v in r.headers.items() if k not in ("date", "retry-after")}   # noqa: E731
        link = self.home[2]
        self.assertEqual([self.view(self.c, link).status_code for _ in range(share_links.ShareThrottle.FREE["bad"])], [404] * 10)
        mine, wrong = self.view(self.c, link), self.view(self.c, "x" * 43)
        self.assertEqual((mine.status_code, mine.content, strip(mine)), (429, wrong.content, strip(wrong)))
        self.assertEqual(wrong.status_code, 429, "the unmarked ones were counted as wrong ones")
        self.assertEqual(self.view(self.c, self.out[2]).status_code, 200, "a marked one still opens from there (#203)")
        _, pid, _, feed = self.home
        self.assertEqual([self.fetch(self.c, pid, feed).status_code for _ in range(feeds.FeedThrottle.FREE["bad"])], [404] * 10)
        mine, wrong = self.fetch(self.c, pid, feed), self.fetch(self.c, pid, "z" * 43)
        self.assertEqual((mine.status_code, mine.content, strip(mine)), (429, wrong.content, strip(wrong)))

    def test_nothing_counted_or_logged_for_it(self):
        _, pid, link, feed = self.home
        def now():
            with contextlib.closing(dbm.connect()) as db:
                return (tuple(db.execute("SELECT views, last_viewed FROM share_links WHERE profile_id=?", (pid,)).fetchone()),
                        db.execute("SELECT last_fetched FROM calendar_feeds WHERE profile_id=?", (pid,)).fetchone()[0],
                        len(activity.for_profile(db, pid, limit=500)))
        before = now()
        events = lambda said: [re.search(r'"event":"([^"]+)"', o).group(1) for o in said.output]   # noqa: E731
        with self.assertLogs("sanguity.security", logging.INFO) as said:
            self.view(self.c, link)
            self.view(self.c, "x" * 43)
        self.assertEqual(events(said), ["share.refused", "share.refused"], "logged as a wrong token is")
        with self.assertNoLogs("sanguity.security", logging.INFO):   # (a feed's wrong token is logged nowhere, nor this)
            self.fetch(self.c, pid, feed)
        self.assertEqual(now(), before)

    def test_a_view_through_the_sharing_port_says_so(self):
        owner, pid, link, _ = self.out
        lid = owner.get(f"/api/profiles/{pid}/links").json()["links"][0]["id"]
        for c in (plain, self.c, sharing):
            self.view(c, link)
        with contextlib.closing(dbm.connect()) as db:
            views = [e["detail"] for e in activity.for_profile(db, pid, limit=500) if e["detail"].get("change") == "view"]
        self.assertEqual(sorted(views[:3], key=lambda d: "via" in d),
                         [{"change": "view", "link": lid}] + [{"change": "view", "link": lid, "via": "internet"}] * 2)


class LinkBack(unittest.TestCase):
    """(sharing-port 4) A feed fetched through the sharing port links back to Sanguity only at its public address, and
    with none set has no link at all: never the sharing address (it serves no app page) nor the address asked."""
    @classmethod
    def setUpClass(cls):
        in_force(SETTINGS)
        _, cls.pid, _, cls.feed = link_and_feed("quinn", "Quinn Example (fictional)", internet=True)
        cls.c = TestClient(listener.sharing_app(main.app), base_url="http://share.example.test", client=("203.0.113.5", 50000))

    @classmethod
    def tearDownClass(cls):
        server_settings.reset()

    def setUp(self):
        for patch in (mock.patch.object(listener, "LIMIT", listener.Window()),   # weakened: each test counts its requests from none
                      mock.patch.object(feeds, "throttle", feeds.FeedThrottle())):   # weakened: and its fetches
            patch.start()
            self.addCleanup(patch.stop)

    def ics(self, c):
        r = c.get(f"/api/profiles/{self.pid}/calendar.ics", params={"token": self.feed})
        self.assertEqual(r.status_code, 200)
        return re.sub(r"\r\n[ \t]", "", r.text)

    def test_without_a_public_address_none(self):
        for c in (self.c, sharing):
            t = self.ics(c)
            self.assertIn("BEGIN:VEVENT", t)
            for word in ("URL:", "profile=", "share.example.test", "testserver", "Open Sanguity"):
                self.assertNotIn(word, t, word)
            self.assertIn("Details are in Sanguity.", t)
        self.assertIn(f"URL:http://testserver/?profile={self.pid}", self.ics(plain), "the app's own port, as before")

    def test_at_the_public_address_where_one_is_set(self):
        with contextlib.closing(dbm.connect()) as db:
            settings.put(db, "host.publicOrigins", ["http://sanguity.lan:8730", "https://health.example.test"])
        settings.forget_saved()
        try:
            t = self.ics(self.c)
            self.assertIn(f"URL:https://health.example.test/?profile={self.pid}", t)
            self.assertNotIn("sanguity.lan", t)
            self.assertNotIn("share.example.test", t)
        finally:
            with contextlib.closing(dbm.connect()) as db:
                settings.clear(db, ["host.publicOrigins"], "install")
            settings.forget_saved()


class Making(unittest.TestCase):
    """(sharing-port 4) A link (as it's made) or a feed (made, rotated or changed) is marked for the internet only while
    a sharing port is in force and opens; its address is then given at the sharing address. The listings say which
    are, and the sharing address."""
    @classmethod
    def setUpClass(cls):
        cls.owner, cls.pid, _, _ = link_and_feed("pat", "Pat Example (fictional)", internet=False)
        cls.p = f"/api/profiles/{cls.pid}"

    def setUp(self):
        self.owner.delete(self.p + "/calendar", headers=H)   # (each calendar test makes its own)

    def tearDown(self):
        server_settings.reset()

    def made(self, action, change):
        """The details of the profile's action entries ("link" or "calendar") with that change, newest first."""
        with contextlib.closing(dbm.connect()) as db:
            return [e["detail"] for e in activity.for_profile(db, self.pid, action=action, limit=500)
                    if e["detail"].get("change") == change]

    def test_refused_without_a_sharing_port_in_force(self):
        self.assertIsNone(server_settings.sharing_address_in_force())
        n = len(self.owner.get(self.p + "/links").json()["links"])
        for saved in (False, True):   # none; then one saved for the next start, not yet in force
            if saved:
                server_settings.change(SETTINGS, by="the command line")
            for path, body in (("/links", {"sections": ["visits"], "internet": True}), ("/calendar", {"internet": True})):
                r = self.owner.post(self.p + path, json=body, headers=H)
                self.assertEqual((r.status_code, r.json()), (400, {"detail": server_settings.NO_SHARING}), (saved, path))
        self.assertEqual(len(self.owner.get(self.p + "/links").json()["links"]), n, "nothing made")
        self.assertIsNone(self.owner.get(self.p + "/calendar").json()["mine"])
        for path in ("/links", "/calendar"):
            self.assertIsNone(self.owner.get(self.p + path).json()["sharing"], path)
        r = self.owner.post(self.p + "/links", json={"sections": ["visits"], "internet": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["link"]["internet"]), (200, False))

    def test_whoever_may_not_make_one_learns_nothing_of_the_port(self):
        """need() first: a viewer asking for a link, and someone the profile isn't shared with asking for a link or a
        feed, get the answer they get without "internet", with a sharing port on or not."""
        db = dbm.connect()
        for name in ("rae", "sol"):
            accounts.create(db, name, password=PW)
        db.execute("INSERT INTO memberships(user_id, profile_id, role) SELECT id, ?, 'viewer' FROM users WHERE username='rae'",
                   (self.pid,))
        db.close()
        viewer, stranger = (TestClient(main.app) for _ in range(2))
        for c, name in ((viewer, "rae"), (stranger, "sol")):
            self.assertEqual(c.post("/api/login", json={"username": name, "password": PW}, headers=H).status_code, 200)
        asks = [(viewer, "POST", "/links", {"sections": ["visits"]}, 403), (stranger, "POST", "/links", {"sections": ["visits"]}, 404),
                (stranger, "POST", "/calendar", {}, 404), (stranger, "POST", "/calendar/rotate", {}, 404),
                (stranger, "PATCH", "/calendar", {}, 404)]
        for on in (False, True):
            if on:
                in_force(SETTINGS)
            for c, m, path, body, status in asks:
                with self.subTest(on=on, m=m, path=path, status=status):
                    plain_r = c.request(m, self.p + path, json=body, headers=H)
                    marked_r = c.request(m, self.p + path, json={**body, "internet": True}, headers=H)
                    self.assertEqual((marked_r.status_code, marked_r.json()), (status, plain_r.json()))
        self.assertIn("sharing", viewer.get(self.p + "/calendar").json(), "a viewer's own feed: the address, as the page needs")

    def test_a_link_for_the_internet(self):
        in_force(SETTINGS)
        r = self.owner.post(self.p + "/links", json={"sections": ["visits"], "label": "Clinic", "internet": True}, headers=H)
        out = r.json()
        self.assertEqual((r.status_code, out["base"], out["link"]["internet"]), (200, "https://share.example.test/", True))
        self.assertTrue(out["path"].startswith("share.html#"))
        home = self.owner.post(self.p + "/links", json={"sections": ["visits"]}, headers=H).json()
        self.assertNotIn("base", home, "unmarked: the public address's, none here, as before")
        self.assertFalse(home["link"]["internet"])
        listing = self.owner.get(self.p + "/links").json()
        self.assertEqual(listing["sharing"], {"address": "https://share.example.test"})
        marks = {l["id"]: l["internet"] for l in listing["links"]}
        self.assertEqual((marks[out["link"]["id"]], marks[home["link"]["id"]]), (True, False))
        made = {d["link"]: d for d in self.made("link", "create")}
        self.assertIs(made[out["link"]["id"]]["internet"], True)
        self.assertNotIn("internet", made[home["link"]["id"]], "an unmarked one's entry as before")
        for bad in ("yes", 1, None):   # never coerced
            r = self.owner.post(self.p + "/links", json={"sections": ["visits"], "internet": bad}, headers=H)
            self.assertEqual(r.status_code, 422, bad)

    def test_a_feed_for_the_internet(self):
        in_force(SETTINGS)
        r = self.owner.post(self.p + "/calendar", json={"internet": True}, headers=H)
        j = r.json()
        self.assertEqual((r.status_code, j["base"], j["feed"]["internet"]), (200, "https://share.example.test/", True))
        state = self.owner.get(self.p + "/calendar").json()
        self.assertEqual((state["sharing"], state["mine"]["internet"]), ({"address": "https://share.example.test"}, True))
        self.assertEqual([f["internet"] for f in state["everyone"]], [True], "an owner sees the mark")
        self.assertIs(self.made("calendar", "create")[0]["internet"], True)   # (newest first: this one)
        r = self.owner.patch(self.p + "/calendar", json={"internet": False}, headers=H)
        self.assertEqual((r.status_code, r.json()["feed"]["internet"]), (200, False))
        self.assertIs(self.made("calendar", "change")[0]["internet"], False)
        self.owner.patch(self.p + "/calendar", json={"details": "full"}, headers=H)
        self.assertNotIn("internet", self.made("calendar", "change")[0], "a change of the rest: its entry as before")
        r = self.owner.post(self.p + "/calendar/rotate", headers=H)   # no body: the mark kept (off)
        self.assertEqual((r.status_code, "base" in r.json(), r.json()["feed"]["internet"]), (200, False, False))
        self.assertEqual(self.made("calendar", "rotate")[0], {"change": "rotate"})
        r = self.owner.post(self.p + "/calendar/rotate", json={"internet": True}, headers=H)
        self.assertEqual((r.json()["base"], r.json()["feed"]["internet"]), ("https://share.example.test/", True))
        self.assertEqual(self.made("calendar", "rotate")[0], {"change": "rotate", "internet": True})
        server_settings.reset()   # the port off again: the mark stays; nothing given at an address nothing answers
        self.assertIsNone(server_settings.sharing_address_in_force())
        r = self.owner.post(self.p + "/calendar/rotate", json={}, headers=H)
        self.assertEqual((r.status_code, "base" in r.json(), r.json()["feed"]["internet"]), (200, False, True))
        for m, path in (("PATCH", "/calendar"), ("POST", "/calendar/rotate")):
            r = self.owner.request(m, self.p + path, json={"internet": True}, headers=H)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": server_settings.NO_SHARING}), path)
        self.assertEqual(self.owner.patch(self.p + "/calendar", json={"internet": False}, headers=H).status_code, 200)
        for bad in ("yes", 1):
            self.assertEqual(self.owner.patch(self.p + "/calendar", json={"internet": bad}, headers=H).status_code, 422, bad)

    def test_a_refused_rotate_keeps_the_address(self):
        r = self.owner.post(self.p + "/calendar", json={}, headers=H)
        path = r.json()["path"]
        r = self.owner.post(self.p + "/calendar/rotate", json={"internet": True}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(plain.get("/" + path).status_code, 200, "the old address still works")


class PeerAddress(unittest.TestCase):
    """(sharing-port 3) Whose address a request on the sharing port counts as (sharing.client_of, sharing.Peer)."""
    T = "172.18.0.0/16, 10.0.0.5"

    def test_the_peer_unless_it_is_a_trusted_proxy(self):
        c = listener.client_of
        self.assertEqual(c("203.0.113.5", ["198.51.100.7"], self.T), "203.0.113.5")   # not ours: its header unread
        self.assertEqual(c("172.18.0.9", ["198.51.100.7"], ""), "172.18.0.9")         # none trusted
        self.assertEqual(c("172.18.0.9", ["198.51.100.7"], self.T), "198.51.100.7")
        self.assertEqual(c("172.18.0.9", ["192.0.2.1, 198.51.100.7"], self.T), "198.51.100.7")   # a client's own, left of it
        self.assertEqual(c("172.18.0.9", ["198.51.100.7, 10.0.0.5"], self.T), "198.51.100.7")   # through two of ours
        self.assertEqual(c("172.18.0.9", ["198.51.100.7", "10.0.0.5"], self.T), "198.51.100.7")   # the header twice: one list
        self.assertEqual(c("172.18.0.9", ["[2001:db8::7]:4711"], self.T), "2001:db8::7")
        self.assertEqual(c("172.18.0.9", ["198.51.100.7:4711"], self.T), "198.51.100.7")
        self.assertEqual(c("172.18.0.9", ["10.0.0.5, 172.18.0.3"], self.T), "10.0.0.5")   # every one ours: the first
        self.assertEqual(c("172.18.0.9", ["198.51.100.7, unknown"], self.T), "172.18.0.9")   # not an address: the peer
        self.assertEqual(c("172.18.0.9", [], self.T), "172.18.0.9")
        self.assertEqual(c("172.18.0.9", [" , "], self.T), "172.18.0.9")

    def test_peer_sets_the_client_and_drops_every_forwarded_header(self):
        seen = []

        async def behind(scope, receive, send):
            seen.append(scope)
            await PlainTextResponse("ok")(scope, receive, send)
        forwarded = {"X-Forwarded-For": "198.51.100.7", "X-Forwarded-Host": "rebind.example.net", "X-Forwarded-Proto": "http",
                     "X-Forwarded-Prefix": "/p", "Forwarded": "for=192.0.2.1"}
        TestClient(listener.Peer(behind, self.T), client=("172.18.0.9", 50000)).get("/x", headers=forwarded)
        self.assertEqual(seen[-1]["client"], ("198.51.100.7", 0))
        self.assertEqual([k for k, _ in seen[-1]["headers"] if k.startswith(b"x-forwarded-") or k == b"forwarded"], [])
        TestClient(listener.Peer(behind, self.T), client=("203.0.113.5", 50000)).get("/x", headers=forwarded)
        self.assertEqual(seen[-1]["client"], ("203.0.113.5", 50000))
        self.assertEqual([k for k, _ in seen[-1]["headers"] if k.startswith(b"x-forwarded-") or k == b"forwarded"], [])


class PerAddress(unittest.TestCase):
    """(sharing-port 3) sharing.Window: at most REQUESTS (120) a minute from one address, in memory, keyed as demo mode's
    limits are (a salted hash; an IPv6 address by its /64, an IPv4-mapped one as IPv4)."""
    def test_120_a_minute_then_the_seconds_left(self):
        self.assertEqual((listener.REQUESTS, listener.SECONDS, listener.MAX_ADDRESSES), (120, 60, 10_000))
        w = listener.Window()
        self.assertEqual([w.admit("203.0.113.5", now=100.0 + i / 10) for i in range(120)], [0] * 120)
        self.assertEqual(w.admit("203.0.113.5", now=112.0), 48)
        self.assertEqual(w.admit("203.0.113.5", now=159.5), 1)
        self.assertEqual(w.admit("198.51.100.7", now=112.0), 0)   # another address: its own count
        self.assertEqual(w.admit("203.0.113.5", now=160.0), 0)    # a new minute

    def test_keyed_as_demo_modes_limits(self):
        w = listener.Window()
        for _ in range(120):
            w.admit("2001:db8:1:2::1", now=0.0)
            w.admit("192.0.2.1", now=0.0)
        self.assertGreater(w.admit("2001:db8:1:2:ffff::9", now=1.0), 0, "one /64")
        self.assertEqual(w.admit("2001:db8:1:3::1", now=1.0), 0, "the next /64: its own")
        self.assertGreater(w.admit("::ffff:192.0.2.1", now=1.0), 0, "an IPv4-mapped address is its IPv4 one")
        self.assertNotIn("192.0.2.1", repr(w._seen))
        self.assertNotIn("2001:db8", repr(w._seen))

    def test_the_least_recently_seen_goes_first(self):
        with mock.patch.object(listener, "MAX_ADDRESSES", 2):   # weakened: a cap of 2 addresses instead of 10,000
            w = listener.Window()
            for _ in range(120):
                w.admit("192.0.2.1", now=0.0)
            w.admit("192.0.2.2", now=1.0)
            w.admit("192.0.2.3", now=2.0)   # a third: 192.0.2.1's count goes
            self.assertEqual(w.admit("192.0.2.1", now=3.0), 0)
            self.assertEqual(w.addresses(), 2)


if __name__ == "__main__":
    unittest.main()
