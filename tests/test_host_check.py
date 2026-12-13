#!/usr/bin/env python3
"""The Host check (#1064, DNS rebinding): once public addresses are set, a request sent to a name that is none of this
server's is refused, on every route, signed in or not; an IP address (v4 or v6, any port), localhost and the
network-only names still pass, and with none set any name does, as before. General → Host refuses a list that would
refuse the name its own page is open at. Fictional data only.

  python3 tests/test_host_check.py
"""
import contextlib, io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-host-check-test-")
for name in ("PUBLIC_ORIGINS", "SANGUITY_SAVED_SETTINGS"):
    os.environ.pop(name, None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch", "keys.json"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "build", "watch"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, config, db as dbm, main, settings   # noqa: E402
import logging   # noqa: E402


def origins(text):
    """(#1158) The public addresses, saved in the app: the environment no longer sets them."""
    with contextlib.closing(dbm.connect()) as db:
        if text:
            settings.put(db, "host.publicOrigins", text.split(","))
        else:
            settings.clear(db, ["host.publicOrigins"], "install")
    settings.forget_saved()

H = {"X-Sanguity": "1"}
PW = "an admin of the fictional install"
PUBLIC = "https://health.example.test"
LISTED = ("health.example.test", "Health.Example.Test:443", "health.example.test.")
IPS = ("192.168.1.20:8730", "10.0.0.5", "[::1]:8000", "[fd00::20]:8730", "[::1]", "192.168.1.5.", "192.168.1.5.:8730")   # (a final dot too, #1086)
LOCAL = ("localhost", "localhost:8730", "127.0.0.1:8000", "nas.local:8730", "nas.lan", "nas.home:8443", "nas.home.arpa", "app.internal",
         "app:8000", "testserver", "dev.localhost")
UNLISTED = ("rebind.example.net", "rebind.example.net:8730", "evil.ts.net:8443", "health.example.test.evil.example")


class Logged(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


class HostCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with contextlib.redirect_stdout(io.StringIO()):
            cls.ctx = TestClient(main.app).__enter__()
        db = dbm.connect()
        accounts.create(db, "ada", password=PW, is_admin=True)
        db.close()
        cls.c = TestClient(main.app)
        r = cls.c.post("/api/login", json={"username": "ada", "password": PW}, headers=H)
        assert r.status_code == 200, r.text
        cls.log = Logged()
        sec = logging.getLogger("sanguity.security")
        sec.addHandler(cls.log)
        sec.propagate = False

    @classmethod
    def tearDownClass(cls):
        origins("")
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def tearDown(self):
        origins("")

    def login(self, host, **headers):
        """The unauthenticated route a rebinding page would guess passwords at: "in" when let in (a wrong password's 401,
        or 429 once the guesses are throttled), else the status."""
        r = self.c.post("/api/login", json={"username": "ada", "password": "a wrong guess"},
                           headers={**H, "Host": host, "Origin": "http://" + host, **headers})
        return "in" if r.status_code in (401, 429) else r.status_code

    def me(self, host, **headers):
        """A signed-in route."""
        return self.c.get("/api/me", headers={"Host": host, **headers}).status_code

    def test_a_none_set_any_name_passes(self):
        for host in LISTED + IPS + LOCAL + UNLISTED:
            self.assertEqual((host, self.login(host), self.me(host)), (host, "in", 200))

    def test_b_listed_ip_and_local_pass(self):
        origins(PUBLIC)
        for host in LISTED + IPS + LOCAL:
            self.assertEqual((host, self.login(host), self.me(host)), (host, "in", 200))

    def test_c_unlisted_name_refused(self):
        origins(PUBLIC + ",http://192.168.1.20:8730")
        self.log.lines.clear()
        for host in UNLISTED:
            self.assertEqual((host, self.login(host), self.me(host)), (host, 400, 400))
        r = self.c.get("/api/me", headers={"Host": "rebind.example.net", "Cookie": "x=a-secret-of-theirs"})
        self.assertEqual(r.json()["detail"], "This address isn't one of this server's.", "(#1592) its public address not named")
        line = json.loads(self.log.lines[-1].split(" ", 1)[1])
        self.assertEqual({k: line[k] for k in ("event", "host", "path")},
                         {"event": "host.refused", "host": "rebind.example.net", "path": "/api/me"})
        self.assertNotIn("a-secret-of-theirs", self.log.lines[-1])
        # a page can add X-Forwarded-Host itself: a listed one doesn't let an unlisted Host in, nor the other way round
        self.assertEqual(self.me("rebind.example.net", **{"X-Forwarded-Host": "health.example.test"}), 400)
        self.assertEqual(self.me("192.168.1.20:8730", **{"X-Forwarded-Host": "rebind.example.net"}), 400)
        self.assertEqual(self.me("app:8000", **{"X-Forwarded-Host": "health.example.test"}), 200)   # behind a proxy

    def test_d_ts_net_listed_like_any_name(self):
        origins("https://nas.tail1234.ts.net:8443")
        self.assertEqual((self.me("nas.tail1234.ts.net:8443"), self.me("other.tail1234.ts.net:8443")), (200, 400))

    def test_e_host_guard_refuses_a_list_without_this_page(self):
        """General → Host: a list that leaves out the name this page is open at is refused, as the cross-site one is."""
        page = {**H, "Host": "nas.example.org:8730", "Origin": "http://nas.example.org:8730"}
        e = self.c.post("/api/settings/install/host.publicOrigins/effects", json={"value": [PUBLIC]}, headers=page).json()
        self.assertEqual((e["accepted"], e["refused_host"]), (True, "nas.example.org"))
        r = self.c.put("/api/settings/install/host.publicOrigins", json={"value": [PUBLIC], "confirm": "change addresses"},
                       headers=page)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("nas.example.org", r.json()["detail"])
        self.assertEqual(config.setting("PUBLIC_ORIGINS"), ())
        e = self.c.post("/api/settings/install/host.publicOrigins/effects", json={"value": [PUBLIC, "http://nas.example.org:8730"]},
                        headers=page).json()
        self.assertIsNone(e["refused_host"])

    def unreadable(self):
        """(#1748) The saved public addresses' row, made not to read back (it takes write access to the database)."""
        bad = '"not a list of addresses'
        with contextlib.closing(dbm.connect()) as db, db:
            where = "key = 'host.publicOrigins' AND profile_id IS NULL AND user_id IS NULL"
            if db.execute(f"SELECT 1 FROM settings WHERE {where}").fetchone():
                db.execute(f"UPDATE settings SET value = ? WHERE {where}", (bad,))
            else:
                db.execute("INSERT INTO settings (key, value, changed) VALUES ('host.publicOrigins', ?, 0)", (bad,))
        settings.forget_saved()

    def test_f_unreadable_row_keeps_the_addresses_last_read(self):
        """(#1748) A row that doesn't read back read as none set, and the Host check was off: the addresses last read
        stay in force, said once in the log."""
        origins(PUBLIC)
        self.assertEqual(self.me("rebind.example.net"), 400)   # (read once, as set)
        self.unreadable()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            for host in UNLISTED:
                self.assertEqual((host, self.login(host), self.me(host)), (host, 400, 400))
            for host in LISTED + IPS + LOCAL:
                self.assertEqual((host, self.login(host), self.me(host)), (host, "in", 200))
            settings.forget_saved()
            self.assertEqual(self.me("rebind.example.net"), 400)
            self.assertEqual(list(config.setting("PUBLIC_ORIGINS")), [PUBLIC])
            self.assertIsNone(self.c.get("/api/setup", headers={"Host": "localhost"}).json().get("origins_unread"))
        said = [line for line in out.getvalue().splitlines() if "host.publicOrigins" in line]
        self.assertEqual(len(said), 1, out.getvalue())
        self.assertIn("last read", said[0])
        self.assertNotIn("not a list of addresses", said[0])

    def test_g_unreadable_row_with_none_read_refuses_other_names(self):
        """(#1748) None read yet (none were set): names other than localhost, an IP address and this network's own are
        refused until it's saved again, and the sign-in page says why."""
        self.assertEqual(self.me("rebind.example.net"), 200)   # (read as none set)
        self.unreadable()
        with contextlib.redirect_stdout(io.StringIO()):
            for host in UNLISTED + ("health.example.test",):
                self.assertEqual((host, self.login(host), self.me(host)), (host, 400, 400))
            for host in IPS + LOCAL:
                self.assertEqual((host, self.login(host), self.me(host)), (host, "in", 200))
            said = self.c.get("/api/setup", headers={"Host": "localhost"}).json().get("origins_unread")
        self.assertIsInstance(said, str)
        self.assertIn("public addresses", said)
        self.assertIn("couldn't be read", said)
        origins(PUBLIC)   # saved again: as set
        self.assertEqual((self.me("health.example.test"), self.me("rebind.example.net")), (200, 400))
        self.assertIsNone(self.c.get("/api/setup", headers={"Host": "localhost"}).json()["origins_unread"])
        origins("")   # cleared (no row): any name, as before
        self.assertEqual(self.me("rebind.example.net"), 200)

    def test_h_settings_unreadable_with_none_read_refuses_other_names(self):
        """(#1748's review) The saved settings not read at all (busy past the timeout, a corrupt database) and none read
        before: their strictest are in force, with no public addresses, so names other than this server's own are
        refused until they read, and the sign-in page says why."""
        def fails(why=None):
            (why if why is not None else []).append("OperationalError")
        with (mock.patch.object(settings, "_read_saved", side_effect=fails),  # weakened: a read that fails, as a busy or corrupt database does
              mock.patch.dict(settings._saved, {"good": None, "origins": None, "values": None}),
              contextlib.redirect_stdout(io.StringIO())):
            self.assertTrue(settings.saved_unreadable())
            for host in UNLISTED:
                self.assertEqual((host, self.me(host)), (host, 400))
            for host in IPS + LOCAL:
                self.assertEqual((host, self.me(host)), (host, 200))
            self.assertIsInstance(self.c.get("/api/setup", headers={"Host": "localhost"}).json()["origins_unread"], str)
        settings.forget_saved()
        self.assertEqual(self.me("rebind.example.net"), 200)   # read again: none set


if __name__ == "__main__":
    unittest.main(verbosity=1)
