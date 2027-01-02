#!/usr/bin/env python3
"""The settings that need a restart (#1121, server/server_settings.py): changed on Settings → Install, each in its section (#1173), kept in
data/server-settings.json (0600), and read as the server starts, a restart simulated by calling the start-up path
(server_settings.start) in-process. Each applies only after a restart, the environment's is taken in once and
ignored after (#1158), a value past its
bounds is refused, a pending value that doesn't come up healthy falls back to the last good one and says so,
Restart now asks for the fresh check, is logged and copies the receiver's for it, and server.manage config reset puts
the defaults back. Fictional data only.

  python3 tests/test_server_settings.py
"""
import contextlib, importlib.util, io, json, os, re, shutil, sqlite3, stat, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-server-settings-test-")
RESTARTS = ("UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES", "UPLOAD_MAX_ZIP_RATIO", "JOURNAL_PHOTO_MAX_MB", "SYNC_HOURS",
            "SYNC_MAX_RESOURCES", "SYNC_MAX_ATTACHMENT_MB", "CONNECT_TIMEOUT", "SHL_MAX_MB", "SHL_MAX_FILES", "SHL_TIMEOUT",
            "HASH_PARALLEL", "FORWARDED_ALLOW_IPS", "TZ", "SLOT_GRACE_DAYS", "RESTORE_KEEP_DAYS", "OIDC_TIMEOUT", "NOTIFY_TIMEOUT",
            "DIRECTORY_TIMEOUT", "DOWNLOAD_TIMEOUT", "URL_BASE", "HTTPS_CERT", "HTTPS_KEY", "HTTPS_PORT", "HTTPS_HSTS", "LOG_LEVEL",
            "OUTBOUND_PROXY", "OUTBOUND_PROXY_USER", "OUTBOUND_PROXY_BYPASS", "RECEIVER_TRUSTED_PROXIES",
            "SHARING_PORT", "SHARING_ADDRESS", "SHARING_TLS", "SHARING_TRUSTED_PROXIES")
for name in RESTARTS + ("SANGUITY_SAVED_SETTINGS", "TZ_DEFAULT", "PUBLIC_ORIGINS", "SANGUITY_DEPLOYMENT"):
    os.environ.pop(name, None)
os.environ["CONNECTED_SOURCES"] = "1"
KEYS = os.path.join(TMP, "watch-rx", "keys")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch-rx", "public", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_KEYS=os.path.join(KEYS, "receiver-secrets.json"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "build", KEYS, os.path.join("watch-rx", "public")):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, config, db as dbm, main, manage, server_settings as ss, settings, settings_import   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = "an admin of the fictional install"
QUIET = lambda *a, **k: None   # noqa: E731
# a value for each that isn't its default, and one past its bounds (or not one it takes)
GOOD = {"UPLOAD_MAX_FILE_MB": 2048, "UPLOAD_MAX_TOTAL_MB": 8192, "UPLOAD_MAX_FILES": 5000, "UPLOAD_MAX_ZIP_RATIO": 100, "JOURNAL_PHOTO_MAX_MB": 10,
        "SYNC_HOURS": 6, "SYNC_MAX_RESOURCES": 5000, "SYNC_MAX_ATTACHMENT_MB": 100, "CONNECT_TIMEOUT": 60, "SHL_MAX_MB": 32,
        "SHL_MAX_FILES": 20, "SHL_TIMEOUT": 40, "HASH_PARALLEL": 4, "FORWARDED_ALLOW_IPS": "172.16.0.0/12, 10.0.0.5",
        "TZ": "America/Chicago", "SLOT_GRACE_DAYS": 14, "RESTORE_KEEP_DAYS": 60, "OIDC_TIMEOUT": 30, "NOTIFY_TIMEOUT": 20,
        "DIRECTORY_TIMEOUT": 120, "DOWNLOAD_TIMEOUT": 90, "URL_BASE": "/sanguity", "HTTPS_CERT": "tls/cert.pem",
        "HTTPS_KEY": "tls/key.pem", "HTTPS_PORT": 9443, "HTTPS_HSTS": "on", "LOG_LEVEL": "debug", "OUTBOUND_PROXY": "http://proxy.lan:3128",
        "OUTBOUND_PROXY_USER": "sanguity", "OUTBOUND_PROXY_BYPASS": ".example.org, 10.0.0.0/8",
        "RECEIVER_TRUSTED_PROXIES": "172.18.0.2, 10.0.0.0/8", "SHARING_PORT": 8444, "SHARING_ADDRESS": "https://share.example.test",
        "SHARING_TLS": "builtin", "SHARING_TRUSTED_PROXIES": "172.18.0.0/16"}
BAD = {"UPLOAD_MAX_FILE_MB": 5000, "UPLOAD_MAX_TOTAL_MB": 0, "UPLOAD_MAX_FILES": 10**6, "UPLOAD_MAX_ZIP_RATIO": 5, "JOURNAL_PHOTO_MAX_MB": 26,
       "SYNC_HOURS": 0, "SYNC_MAX_RESOURCES": 10, "SYNC_MAX_ATTACHMENT_MB": 2048, "CONNECT_TIMEOUT": 1, "SHL_MAX_MB": 1000,
       "SHL_MAX_FILES": 0, "SHL_TIMEOUT": 600, "HASH_PARALLEL": 64, "FORWARDED_ALLOW_IPS": "proxy.example.test",
       "TZ": "Mars/Olympus_Mons", "SLOT_GRACE_DAYS": 0, "RESTORE_KEEP_DAYS": 1.5, "OIDC_TIMEOUT": 61, "NOTIFY_TIMEOUT": 2,
       "DIRECTORY_TIMEOUT": 9, "DOWNLOAD_TIMEOUT": 301, "URL_BASE": "/api/x", "HTTPS_CERT": "../elsewhere.pem",
       "HTTPS_KEY": "/etc/ssl/private/key.pem", "HTTPS_PORT": 80, "HTTPS_HSTS": "yes", "LOG_LEVEL": "verbose", "OUTBOUND_PROXY": "ftp://proxy.lan:21",
       "OUTBOUND_PROXY_USER": "two words", "OUTBOUND_PROXY_BYPASS": "not a host!",
       "RECEIVER_TRUSTED_PROXIES": "*", "SHARING_PORT": 80, "SHARING_ADDRESS": "http://share.example.org", "SHARING_TLS": "acme",
       "SHARING_TRUSTED_PROXIES": "*"}
CHANGE_IT = "change it"   # (#1159) typed to confirm the URL base, built-in HTTPS and the proxy


def make_certificate(name, days=90, names=("health.example.test",)):
    """A self-signed certificate and its key in the data folder's tls/ (fictional names): (cert, key) relative paths."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([x509.NameAttribute(x509.oid.NameOID.COMMON_NAME, names[0])])
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=2))
            .not_valid_after(now + datetime.timedelta(days=days))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False).sign(key, hashes.SHA256()))
    os.makedirs(os.path.join(TMP, "tls"), exist_ok=True)
    with open(os.path.join(TMP, "tls", name + ".pem"), "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(os.path.join(TMP, "tls", name + "-key.pem"), "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return f"tls/{name}.pem", f"tls/{name}-key.pem"


def free_port():
    import socket
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def restart(**kw):
    """The start-up path, as python -m server runs it: what this process uses from the file."""
    return ss.start(say=QUIET, **kw)


def signed_in():
    """RestartSettings's admin, for another class; made as it makes it where that class hasn't run (one class run alone)."""
    if not hasattr(RestartSettings, "c"):
        RestartSettings.setUpClass()
        RestartSettings.tearDownClass()   # (its app closed, as after its own tests)
    return RestartSettings.c


class RestartSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with contextlib.redirect_stdout(io.StringIO()):
            cls.ctx = TestClient(main.app).__enter__()
        if hasattr(cls, "c"):
            return   # (made for another class, signed_in, run before this one)
        db = dbm.connect()
        accounts.create(db, "ada", password=PW, is_admin=True)
        db.close()
        cls.c = TestClient(main.app)
        r = cls.c.post("/api/login", json={"username": "ada", "password": PW}, headers=H)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        for p in (ss.path(), ss.receiver_path()):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
        ss.forget()
        restart()

    def test_the_first_start_makes_the_data_folder_for_what_it_takes_in(self):
        said, folder = [], os.path.join(tempfile.mkdtemp(dir=TMP), "not", "there", "yet")
        own = os.path.join(folder, "server-settings.json")
        with mock.patch.dict(os.environ, {"SHL_TIMEOUT": "31"}):
            with mock.patch.object(ss, "path", lambda: own):   # weakened: a folder of the test's own; start() runs unmocked
                ss.forget()
                ss.start(say=said.append)
        self.addCleanup(restart)
        self.assertEqual([s for s in said if "couldn't write" in s], [])
        self.assertTrue(os.path.isfile(os.path.join(folder, "server-settings.json")))

    def relogin(self):
        """Signed in again (a new URL base names the cookie anew), over HTTPS: its cookie at /, whatever the base."""
        self.c = TestClient(main.app, base_url="https://testserver")
        r = self.c.post("/api/login", json={"username": "ada", "password": PW}, headers=H)
        assert r.status_code == 200, r.text

    def put(self, values, confirm=None):
        return self.c.put("/api/settings/install/restart/values", json={"values": values, "confirm": confirm}, headers=H)

    def state(self):
        return self.c.get("/api/settings/install/restart").json()

    def row(self, name):
        return next(r for r in self.state()["settings"] if r["name"] == name)

    def test_a_the_registry(self):
        """Every variable of config.RESTART is defined here, with its config.VARS default; none is one an install
        setting saved in the database stands for (that one applies at once instead)."""
        self.assertEqual(set(config.RESTART), set(ss.DEFS) & set(config.VARS))
        self.assertEqual(set(ss.DEFS), set(RESTARTS))
        from server import settings
        for name in config.RESTART:
            self.assertIsNone(config.VARS[name].setting, name)
            self.assertEqual(ss.DEFS[name].default, config.VARS[name].default, name)
        self.assertEqual(set(GOOD), set(ss.DEFS))
        self.assertTrue(settings.SETTINGS)

    def test_b_each_applies_after_a_restart(self):
        """Saved, each waits for a restart (Restart needed, its next value shown) and the running server keeps the one
        it started with; after the start-up path, each is the one in force where it's used."""
        before = {n: ss.lookup(n)[1] for n in ss.DEFS}
        cert, key = make_certificate("cert")
        os.replace(os.path.join(TMP, cert), os.path.join(TMP, GOOD["HTTPS_CERT"]))
        os.replace(os.path.join(TMP, key), os.path.join(TMP, GOOD["HTTPS_KEY"]))
        self.assertEqual(self.put(GOOD).status_code, 409, "the URL base, HTTPS and the proxy are asked first")
        r = self.put(GOOD, CHANGE_IT)
        self.assertEqual(r.status_code, 200, r.text)
        st = r.json()
        self.assertTrue(st["restart_needed"])
        self.assertEqual({x["name"]: x["next"] for x in st["settings"]}, GOOD)
        self.assertEqual({n: ss.lookup(n)[1] for n in ss.DEFS}, before, "nothing changes until a restart")
        restart()
        self.relogin()   # (#1159's re-review) the URL base names the cookie: a new base, a new sign-in
        for name, v in GOOD.items():
            self.assertEqual(ss.lookup(name), ("file", v), name)
        for name in config.RESTART:   # where the server reads them: config.setting
            self.assertEqual(config.setting(name), GOOD[name], name)
        self.assertEqual(ss.uvicorn_options()["forwarded_allow_ips"], "172.16.0.0/12, 10.0.0.5")   # uvicorn's, at start
        phone = self.c.get("/api/settings/phone").json()
        self.assertEqual((phone["tz"], phone["slot_grace_days"]), ("America/Chicago", 14))
        rows = {x["name"]: x for x in self.c.get("/api/settings/install/restart").json()["settings"]}   # (#1119: no longer on Host)
        self.assertEqual((rows["FORWARDED_ALLOW_IPS"]["value"], rows["FORWARDED_ALLOW_IPS"]["from"]), ("172.16.0.0/12, 10.0.0.5", "file"))
        about = {l["name"]: l for g in self.c.get("/api/settings/install/about").json()["limits"] for l in g["limits"]}
        self.assertEqual((about["UPLOAD_MAX_FILE_MB"]["value"], about["UPLOAD_MAX_FILE_MB"]["from"]), (2048, "file"))
        st = self.state()
        self.assertFalse(st["restart_needed"])
        self.assertTrue(st["trying"], "being tried until it has run healthy")
        self.assertTrue(ss.promote(say=QUIET))
        self.assertFalse(self.state()["trying"])
        restart()   # and kept at the next start
        self.assertEqual({n: ss.lookup(n)[1] for n in ss.DEFS}, GOOD)
        self.assertIsNone(self.state()["fell_back"])
        self.assertEqual(config.url_base(), "/sanguity")
        ss.reset(["URL_BASE"])   # (the rest of the tests at the root)
        self.relogin()
        r = self.put({n: None for n in GOOD})   # back to the defaults, at the next start
        self.assertTrue(r.json()["restart_needed"])
        restart()
        ss.promote(say=QUIET)
        self.assertEqual({n: ss.lookup(n) for n in ss.DEFS}, {n: ("default", d.default) for n, d in ss.DEFS.items()})

    def test_c_the_environment_taken_in_once(self):
        """(#1158) The first start of this version copies what the environment sets into the file, as it was in force
        (over the file's own, pending ones too), records it, and says so; a value these checks don't take isn't copied
        (said). After that the environment changes nothing: the page changes each one, a later change to it is ignored
        with a warning naming it, and the file is never overwritten by it again."""
        self.put({"UPLOAD_MAX_FILE_MB": 2048, "TZ": "Europe/Paris"})   # pending, before the upgrade
        doc = json.load(open(ss.path()))
        doc.pop("taken")   # as a file from before this version
        ss.write_doc(doc)
        env = {"UPLOAD_MAX_FILE_MB": "1024", "FORWARDED_ALLOW_IPS": "10.0.0.0/8", "TZ": "Asia/Tokyo", "SHL_TIMEOUT": "forty",
               "HASH_PARALLEL": "2"}
        said = []
        with mock.patch.dict(os.environ, env):
            ss.forget()
            ss.start(say=said.append)
            ss.promote(say=QUIET)   # (it ran healthy)
            self.assertEqual(ss.lookup("UPLOAD_MAX_FILE_MB"), ("file", 1024))
            self.assertEqual(ss.uvicorn_options()["forwarded_allow_ips"], "10.0.0.0/8")
            self.assertEqual(self.c.get("/api/settings/phone").json()["tz"], "Asia/Tokyo")
            self.assertEqual(ss.lookup("SHL_TIMEOUT"), ("default", 20))
            self.assertEqual(ss.taken()["names"], ["UPLOAD_MAX_FILE_MB", "FORWARDED_ALLOW_IPS", "TZ"], "the default isn't one taken")
            self.assertTrue(any("SHL_TIMEOUT" in s and "couldn't be taken in" in s and "forty" in s for s in said), said)
            self.assertTrue(any("UPLOAD_MAX_FILE_MB, FORWARDED_ALLOW_IPS, TZ" in s for s in said), said)
            with open(ss.receiver_path()) as f:
                self.assertEqual(json.load(f), {"TZ": "Asia/Tokyo"}, "the receiver's copy, as it starts")
            self.assertNotIn("1024", json.dumps(json.load(open(ss.path()))["taken"]), "a fingerprint, not the text")
            row = self.row("UPLOAD_MAX_FILE_MB")
            self.assertEqual((row["value"], row["from"], row["can_change"]), (1024, "file", True))
            self.assertEqual(self.put({"UPLOAD_MAX_FILE_MB": 3000}).status_code, 200, "the page changes it")
        later = {**env, "UPLOAD_MAX_FILE_MB": "512", "SYNC_HOURS": "3"}   # .env changed later
        said = []
        with mock.patch.dict(os.environ, later):
            ss.forget()
            ss.start(say=said.append)
            ss.promote(say=QUIET)
            self.assertEqual(ss.lookup("UPLOAD_MAX_FILE_MB"), ("file", 3000), "the page's, never the environment's again")
            self.assertEqual(ss.lookup("SYNC_HOURS"), ("default", 12))
            warned = sorted(n for n in later if any(f"{n} is set in the environment" in s and "ignored" in s for s in said))
            self.assertEqual(warned, ["SYNC_HOURS", "UPLOAD_MAX_FILE_MB"], said)
            self.assertFalse(ss.take_late(say=QUIET), "once")
        ss.reset(["UPLOAD_MAX_FILE_MB"])
        with mock.patch.dict(os.environ, env):
            ss.forget()
            restart()
            self.assertEqual(ss.lookup("UPLOAD_MAX_FILE_MB"), ("default", 4096), "a reset isn't undone by the environment")

    def test_d_bounds_refused(self):
        """A value past its bounds (or not one it takes) is refused, 400, and nothing is saved."""
        for name, v in BAD.items():
            r = self.put({name: v})
            self.assertEqual(r.status_code, 400, (name, v, r.text))
        for v in ("", "*, 10.0.0.1", "::/0, 10.0.0.1", "10.0.0.1/40", ["10.0.0.1"] * 21):
            self.assertEqual(self.put({"FORWARDED_ALLOW_IPS": v}).status_code, 400 if v else 200, v)
        r = self.put({"RECEIVER_TRUSTED_PROXIES": "0.0.0.0/0"})   # (#1221.3) the receiver's port is published
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("every address", r.json()["detail"])
        self.assertEqual(self.put({"RECEIVER_TRUSTED_PROXIES": ""}).status_code, 200, "none, as before")
        self.assertEqual(self.put({"NOT_A_SETTING": 1}).status_code, 404)
        self.assertEqual(self.put({"SESSION_DAYS": 3}).status_code, 404, "one that applies at once isn't changed here")
        self.assertEqual(ss.next_values(), {})
        self.assertEqual(ss.clean({"HASH_PARALLEL": 64, "TZ": "Mars/Olympus_Mons", "SHL_TIMEOUT": 30}), {"SHL_TIMEOUT": 30},
                         "a value no longer taken, read from the file, is left at its default")

    def test_d_a_number_that_is_not_finite_is_refused_not_a_500(self):   # #1579
        for word in ("NaN", "Infinity", "-Infinity"):
            r = self.c.put("/api/settings/install/restart/values", content=b'{"values": {"HASH_PARALLEL": %s}, "confirm": null}' % word.encode(),
                           headers={**H, "Content-Type": "application/json"})
            self.assertEqual(r.status_code, 400, (word, r.text))
            self.assertIn("must be a whole number from", r.json()["detail"])

    def test_a_number_too_large_or_a_path_no_file_has_is_refused_in_words(self):
        for v in (10 ** 400, "9" * 5000):
            r = self.put({"SHL_TIMEOUT": v}, CHANGE_IT)
            self.assertEqual(r.status_code, 400, r.text)
            self.assertIn("must be a whole number from ", r.json()["detail"])
        r = self.put({"HTTPS_CERT": "tls/\0.pem"}, CHANGE_IT)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("must be a file in the data folder", r.json()["detail"])

    def refused_whatever_its_type(self, name, words):
        """(sharing-port 2's review, I1) A choice sent as a list, a dict, a number or true: refused in its own words,
        400, never a 500 (one_of tried it as a dict key), and nothing saved."""
        for v in ([], {}, ["on"], {"on": 1}, 1, True):
            r = self.put({name: v}, CHANGE_IT)
            self.assertEqual(r.status_code, 400, (name, v, r.text))
            self.assertEqual(r.json()["detail"], words, (name, v))
        self.assertEqual(ss.next_values(), {})

    def test_d_hsts_sent_as_a_list_or_dict_is_refused_not_a_500(self):
        self.refused_whatever_its_type("HTTPS_HSTS", "HSTS is one of: Off, On.")

    def test_d_the_log_level_sent_as_a_list_or_dict_is_refused_not_a_500(self):
        self.refused_whatever_its_type("LOG_LEVEL", "The log level is one of: Info, Debug, Trace.")

    def test_d_the_sharing_ports_https_sent_as_a_list_or_dict_is_refused_not_a_500(self):   # #1339
        self.refused_whatever_its_type("SHARING_TLS", "The sharing port's HTTPS is one of: Off, Built-in certificate.")

    def test_e_a_pending_value_that_fails_falls_back(self):
        """Tried at start, a value that never runs healthy (the server stopped before PROMOTE_SECONDS, a crash) is
        dropped at the next start, the good ones used, and why said on General and in the install log."""
        self.put({"UPLOAD_MAX_FILE_MB": 2048})
        restart()
        ss.promote(say=QUIET)   # 2048 is good now
        self.put({"HASH_PARALLEL": 8, "FORWARDED_ALLOW_IPS": "10.0.0.5"})
        self.assertEqual(restart(), {"UPLOAD_MAX_FILE_MB": 2048, "HASH_PARALLEL": 8, "FORWARDED_ALLOW_IPS": "10.0.0.5"})
        # ...and it stops before it has answered its health check for long enough: started again
        self.assertEqual(restart(), {"UPLOAD_MAX_FILE_MB": 2048})
        self.assertEqual(config.setting("HASH_PARALLEL"), 2)
        self.assertEqual(ss.uvicorn_options()["forwarded_allow_ips"], "127.0.0.1")
        st = self.state()
        self.assertFalse(st["restart_needed"], "the values that failed aren't tried again")
        self.assertIn("stopped before it had run healthy", st["fell_back"]["why"])
        self.assertEqual(st["fell_back"]["values"], {"UPLOAD_MAX_FILE_MB": 2048, "HASH_PARALLEL": 8, "FORWARDED_ALLOW_IPS": "10.0.0.5"})
        db = dbm.connect()
        try:
            ss.log_start(db)
            row = db.execute("SELECT actor, detail FROM activity WHERE action='server.restart' ORDER BY id DESC").fetchone()
        finally:
            db.close()
        from server import crypto
        detail = json.loads(crypto.dec(row["detail"]))
        self.assertEqual(row["actor"], "start-up")
        self.assertEqual({c["setting"]: (c["from"], c["to"]) for c in detail["changes"]},
                         {"HASH_PARALLEL": (8, 2), "FORWARDED_ALLOW_IPS": ("10.0.0.5", "127.0.0.1")})
        self.put({"SHL_TIMEOUT": 30})   # a change made after says no more of it
        self.assertIsNone(self.state()["fell_back"])

    def test_f_watch_promotes_or_gives_up(self):
        """python -m server's watch: healthy for PROMOTE_SECONDS, the values tried are kept; not healthy within
        GIVE_UP_SECONDS, the server is stopped and the next start falls back, saying why."""
        with mock.patch.multiple(ss, POLL=0.01, PROMOTE_SECONDS=0, GIVE_UP_SECONDS=5):
            self.put({"SHL_TIMEOUT": 30})
            restart()
            ss.watch(lambda: True).join(5)
        self.assertFalse(self.state()["trying"])
        restart()
        self.assertEqual(ss.lookup("SHL_TIMEOUT"), ("file", 30))
        stopped = []
        with mock.patch.multiple(ss, POLL=0.01, GIVE_UP_SECONDS=0):
            self.put({"SHL_TIMEOUT": 50})
            restart()
            with contextlib.redirect_stdout(io.StringIO()):
                ss.watch(lambda: False, stop=lambda: stopped.append(1)).join(5)
        self.assertEqual(stopped, [1])
        restart()
        self.assertEqual(ss.lookup("SHL_TIMEOUT"), ("file", 30))
        self.assertIn("wasn't up and serving", self.state()["fell_back"]["why"])
        self.assertIsNone(ss.watch(lambda: True), "nothing to watch while nothing is tried")

    def test_g_the_file(self):
        """Mode 0600, written whole; one that can't be read keeps the values in force (#1713), and says so, and a
        start that can't write its marker doesn't try pending values (it could never fall back from them)."""
        self.put({"SHL_MAX_FILES": 20})
        self.assertEqual(stat.S_IMODE(os.stat(ss.path()).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(TMP) if n.startswith(".server-settings")], [], "no temporary file left")
        restart()
        ss.promote(say=QUIET)
        with open(ss.path(), "w") as f:
            f.write("{not json")
        restart()
        self.assertEqual(ss.lookup("SHL_MAX_FILES"), ("file", 20))
        self.assertIn("can't be read", self.state()["unreadable"])
        os.unlink(ss.path())
        self.put({"SHL_MAX_FILES": 30})
        with mock.patch.object(ss, "write_doc", side_effect=PermissionError("read-only")):
            self.assertEqual(restart(), {})
        self.assertFalse(ss.read_doc()[0].get("trying"))

    def test_g_an_unreadable_file_never_loosens_them(self):   # #1713
        """A settings file that can't be read after a good one keeps the last good values in force (the outbound
        proxy, the lower upload limits, the receiver's copy), through a start in the same process and a fresh lookup;
        a change or Restart now is refused meanwhile, so nothing replaces the file with the defaults. And a server
        starting with no good copy refuses to start, in a plain sentence saying why and what to do."""
        kept = {"OUTBOUND_PROXY": "http://proxy.lan:3128", "UPLOAD_MAX_FILE_MB": 100, "UPLOAD_MAX_FILES": 50,
                "RECEIVER_TRUSTED_PROXIES": "172.18.0.2"}
        self.assertEqual(self.put(kept, CHANGE_IT).status_code, 200)
        restart()
        ss.promote(say=QUIET)
        with open(ss.receiver_path()) as f:
            receiver = json.load(f)
        self.assertEqual(receiver.get("RECEIVER_TRUSTED_PROXIES"), "172.18.0.2")
        for damage in (b"{not json", b"[]", b"\xff\xfe not text"):
            with self.subTest(damage):
                with open(ss.path(), "wb") as f:
                    f.write(damage)
                said = []
                ss.start(say=said.append)   # a start in this process, after a good one
                self.assertEqual({n: ss.lookup(n) for n in kept}, {n: ("file", v) for n, v in kept.items()})
                self.assertTrue(any("can't be read" in x and "kept" in x for x in said), said)
                ss.forget()   # read again at the next lookup: still the last good ones
                self.assertEqual({n: config.setting(n) if n in config.VARS else ss.value(n) for n in kept}, kept)
                with open(ss.receiver_path()) as f:
                    self.assertEqual(json.load(f), receiver, "the receiver's copy left as it was")
                r = self.put({"SHL_MAX_FILES": 30})
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn("can't be read", r.json()["detail"])
                with mock.patch.object(ss, "stop_soon") as stop:   # weakened: Restart now's stop, which would end the test process
                    r = self.c.post("/api/settings/install/restart", headers=H)
                    self.assertEqual(r.status_code, 409, r.text)
                    self.assertFalse(stop.called)
                with self.assertRaises(SystemExit) as no, contextlib.redirect_stdout(io.StringIO()):
                    manage.run(["config", "reset", "SHL_MAX_FILES"])   # one name's reset would drop the others too
                self.assertIn("Not reset", str(no.exception.code))
                with open(ss.path(), "rb") as f:
                    self.assertEqual(f.read(), damage, "never replaced by the defaults")
                self.assertIn("can't be read", self.state()["unreadable"])
        # a server starting with no good copy of them: refused, in a sentence; nothing is served
        import subprocess
        env = {**os.environ, "HOST": "127.0.0.1", "PORT": str(free_port()), "PYTHONPATH": ROOT}
        p = subprocess.run([sys.executable, "-m", "server"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(f"{ss.path()} can't be read", p.stderr)
        self.assertIn("so the server won't start", p.stderr)
        self.assertIn("outbound proxy", p.stderr)
        self.assertIn("move it aside", p.stderr)
        self.assertIn("chown it to the PUID:PGID the app runs as", p.stderr, "the permission fix")
        way_out = "docker compose run --rm app python -m server.manage config reset --all"
        self.assertIn(way_out, p.stderr, "the Docker way out, named")
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("proxy.lan", p.stdout + p.stderr)
        # the way out it names works while the server refuses: the command line doesn't need the file
        q = subprocess.run([sys.executable, "-m", "server.manage", *way_out.split()[-3:]], cwd=ROOT, env=env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(q.returncode, 0, q.stdout + q.stderr)
        self.assertEqual(ss.read_doc()[1], None, "readable again: the next start starts")
        self.assertEqual(ss.read_doc()[0].get("good"), {}, "with the defaults")

    def test_h_restart_now(self):
        """Restart now: the fresh check (403 reauth_required), logged with what the next start tries, the receiver's
        copied for it, then the app stops (after answering)."""
        self.put({"SHL_MAX_MB": 32})
        restart()   # still being checked: a stop now would drop them, so it's refused until they're kept
        with mock.patch.object(ss, "stop_soon") as stop:
            r = self.c.post("/api/settings/install/restart", headers=H)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertFalse(stop.called)
        ss.promote(say=QUIET)
        self.put({"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 10, "UPLOAD_MAX_FILES": 900})
        db = dbm.connect()
        db.execute("UPDATE sessions SET verified_at=0")
        db.close()
        with mock.patch.object(ss, "stop_soon") as stop:
            self.assertEqual(self.c.post("/api/settings/install/restart", headers=H).json()["detail"], "reauth_required")
            self.assertEqual(self.put({"SHL_TIMEOUT": 30}).json()["detail"], "reauth_required")
            self.assertFalse(stop.called)
            self.assertEqual(self.c.post("/api/me/reauth", json={"secret": PW}, headers=H).status_code, 200)
            r = self.c.post("/api/settings/install/restart", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(stop.called)
        self.assertEqual({c["setting"]: c["to"] for c in r.json()["changes"]},
                         {"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 10, "UPLOAD_MAX_FILES": 900})
        with open(ss.receiver_path()) as f:
            self.assertEqual(json.load(f), {"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 10})
        self.assertEqual(stat.S_IMODE(os.stat(ss.receiver_path()).st_mode), 0o600)
        db = dbm.connect()
        try:
            rows = [r["action"] for r in db.execute("SELECT action FROM activity WHERE action IN ('server.restart', 'settings.install') ORDER BY id")]
        finally:
            db.close()
        self.assertEqual(rows[-4:], ["settings.install"] * 3 + ["server.restart"])

    def test_i_the_receiver_reads_its_copy(self):
        """The receiver takes the app's copy as it starts, never its own environment's (#1158), a zone it doesn't know
        left at UTC; and it sees the copy change (then restarts)."""
        ss.write_receiver({"TZ": "Europe/Paris", "SLOT_GRACE_DAYS": 10, "RESTORE_KEEP_DAYS": 60,
                           "RECEIVER_TRUSTED_PROXIES": "172.18.0.2, 10.0.0.0/8"}, say=QUIET)

        def receiver(**env):
            with mock.patch.dict(os.environ, {"KEYS_FILE": os.path.join(KEYS, "receiver-secrets.json"), "DATA": TMP, **env}):
                spec = importlib.util.spec_from_file_location("rx_settings", os.path.join(ROOT, "watch", "receiver.py"))
                rx = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(rx)
                return rx
        rx = receiver()
        self.assertEqual((rx.DEFAULT_TZ, rx.SLOT_GRACE, rx.RESTORE_KEEP), ("Europe/Paris", 10 * 86400, 60 * 86400))
        self.assertEqual([str(n) for n in rx.PROXIES], ["172.18.0.2/32", "10.0.0.0/8"], "(#1221.3) its reverse proxies")
        self.assertFalse(rx.settings_changed())
        rx2 = receiver(TZ_DEFAULT="Asia/Tokyo", TZ="Asia/Tokyo", SLOT_GRACE_DAYS="3", RESTORE_KEEP_DAYS="5")
        self.assertEqual((rx2.DEFAULT_TZ, rx2.SLOT_GRACE, rx2.RESTORE_KEEP), ("Europe/Paris", 10 * 86400, 60 * 86400))
        ss.write_receiver({"SLOT_GRACE_DAYS": 11, "HASH_PARALLEL": 4}, say=QUIET)
        self.assertTrue(rx.settings_changed())
        with open(ss.receiver_path()) as f:
            self.assertEqual(json.load(f), {"SLOT_GRACE_DAYS": 11}, "only the receiver's")
        with open(ss.receiver_path(), "w") as f:
            json.dump({"TZ": "Mars/Olympus_Mons"}, f)
        self.assertEqual(receiver().DEFAULT_TZ, "UTC")
        self.assertEqual(receiver().PROXIES, [], "(#1221.3) none named: every upload counted by its own peer, as before")

    def test_j_manage_config_reset(self):
        """server.manage config show lists them (and the value after a restart); config reset NAME, or --all, puts
        the defaults back for the next start, the pending ones included, logged by the command line."""
        self.put({"UPLOAD_MAX_FILE_MB": 2048, "TZ": "Europe/Paris"})
        restart()
        ss.promote(say=QUIET)
        self.put({"UPLOAD_MAX_FILE_MB": 1024, "SHL_TIMEOUT": 30})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["config", "show"])
        line = next(x for x in out.getvalue().splitlines() if x.startswith("UPLOAD_MAX_FILE_MB"))
        self.assertIn("2048", line)
        self.assertIn("after a restart: 1024", line)
        self.assertTrue(any(x.startswith("TZ ") and "Europe/Paris" in x for x in out.getvalue().splitlines()))
        with contextlib.redirect_stdout(io.StringIO()):
            manage.run(["config", "reset", "UPLOAD_MAX_FILE_MB"])
        self.assertEqual(ss.next_values(), {"TZ": "Europe/Paris", "SHL_TIMEOUT": 30})
        self.assertEqual(ss.read_doc()[0]["good"], {"TZ": "Europe/Paris"})
        with contextlib.redirect_stdout(io.StringIO()):
            manage.run(["config", "reset", "--all"])
        self.assertEqual(ss.next_values(), {})
        restart()
        self.assertEqual({n: ss.lookup(n)[0] for n in ss.DEFS}, {n: "default" for n in ss.DEFS})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["config", "reset", "SHL_TIMEOUT"])
        self.assertIn("nothing to reset", out.getvalue())

    def test_j2_reset_all_says_it_replaced_an_unreadable_settings_file(self):   # #1741
        """config reset --all on a settings file that can't be read replaces it with the defaults, and says so, not
        that there was nothing to reset."""
        self.put({"UPLOAD_MAX_FILE_MB": 2048})
        with open(ss.path(), "wb") as f:
            f.write(b"{broken")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            manage.run(["config", "reset", "--all"])
        self.assertNotIn("Nothing to reset", out.getvalue())
        self.assertIn("couldn't be read, so it was replaced with the defaults", out.getvalue())
        doc, err = ss.read_doc()
        self.assertIsNone(err)
        self.assertEqual(doc["good"], {})

    def test_k_what_the_page_wouldnt_take_is_never_taken_weaker(self):
        """(#1158's review, #1131's) A value the environment sets that these checks wouldn't take is never taken in weaker
        than it was set: a number past its bounds is the nearest bound; the trusted proxies keep the entries that pass (a
        network with host bits set, which uvicorn trusted nobody for, more than 20, or * among others, left out: never
        widened), and with none this machine's own, never * (a template's default); a zone or a number it can't read at
        all isn't taken. Each is said, left out of "seen" and named with what was used, and said again at every start."""
        cloudflare = [f"198.51.{i}.0/24" for i in range(22)]
        d = ss.DEFS["FORWARDED_ALLOW_IPS"]
        for env, want in ((", ".join(cloudflare), ", ".join(cloudflare[:20])), ("172.18.0.5/16", "127.0.0.1"),
                          ("172.18.0.5/16, 10.0.0.1", "10.0.0.1"), ("*, 10.0.0.1", "10.0.0.1"), ("unix:/run/proxy.sock", "127.0.0.1")):
            os.unlink(ss.path())
            said = []
            with mock.patch.dict(os.environ, {"FORWARDED_ALLOW_IPS": env, "TZ": "Mars/Olympus_Mons", "SLOT_GRACE_DAYS": "soon",
                                              "UPLOAD_MAX_FILE_MB": "99999", "SHL_TIMEOUT": "2"}), mock.patch.object(d, "default", "*"):
                ss.forget()
                ss.start(say=said.append)
                self.assertEqual(ss.lookup("FORWARDED_ALLOW_IPS")[1], want, env)
                self.assertEqual(ss.uvicorn_options()["forwarded_allow_ips"], want)
                self.assertEqual((ss.lookup("UPLOAD_MAX_FILE_MB"), ss.lookup("SHL_TIMEOUT")), (("default", 4096), ("file", 5)))
                self.assertEqual((ss.lookup("TZ"), ss.lookup("SLOT_GRACE_DAYS")), (("default", "UTC"), ("default", 7)))
                t = ss.taken()
                self.assertEqual(sorted(t["adjusted"]), ["FORWARDED_ALLOW_IPS", "SHL_TIMEOUT", "SLOT_GRACE_DAYS", "TZ", "UPLOAD_MAX_FILE_MB"])
                self.assertIn("4096 is used", t["adjusted"]["UPLOAD_MAX_FILE_MB"])
                self.assertEqual(json.load(open(ss.path()))["taken"]["seen"], {}, "none of them seen: said at every start")
                said = []
                ss.forget()
                ss.start(say=said.append)
                self.assertTrue(any("UPLOAD_MAX_FILE_MB in the environment couldn't be taken in as it's set" in s for s in said), said)
        self.assertEqual({k: ss.proxy_default(k) for k in ("compose", "release", "truenas", "casaos", "unraid", "allinone", "", "other", "k8s")},
                         {"compose": "*", "release": "*", "truenas": "*", "casaos": "*", "unraid": "*", "allinone": "*",
                          "": "127.0.0.1", "other": "127.0.0.1", "k8s": "127.0.0.1"}, "* only under Sanguity's own templates")

    def test_l_trusting_everyone_and_the_proxy_in_between(self):
        """#1131's review: 0.0.0.0/0 and ::/0 are *; trusting everyone is typed to confirm first (the one rule's 409); a
        list that leaves out the proxy the saving request came through is refused."""
        self.assertEqual(ss.proxies("0.0.0.0/0"), "*")
        self.assertEqual(ss.proxies("::/0"), "*")
        with self.assertRaises(ss.Refused):
            ss.proxies("0.0.0.0/0, 10.0.0.1")
        for v in ("*", "0.0.0.0/0"):
            r = self.put({"FORWARDED_ALLOW_IPS": v})
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["detail"]["code"], "confirm")
            self.assertIn("any address", r.json()["detail"]["confirm"]["message"])
        self.assertEqual(ss.next_values(), {})
        r = self.c.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": "*"}, "confirm": "trust everyone"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(ss.next_values(), {"FORWARDED_ALLOW_IPS": "*"})
        self.put({"FORWARDED_ALLOW_IPS": None})
        # through a proxy at 10.0.0.5 that the server trusts now (python -m server's app: PeerKept keeps the peer)
        via = TestClient(ss.asgi_app(main.app, "10.0.0.5"), client=("10.0.0.5", 50000))
        self.assertEqual(via.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200)
        fwd = {**H, "X-Forwarded-For": "203.0.113.9"}
        r = via.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": "172.16.0.0/12"}}, headers=fwd)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("10.0.0.5", r.json()["detail"])
        r = via.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": None}}, headers=fwd)
        self.assertEqual(r.status_code, 409, "the default, 127.0.0.1, leaves it out too")
        r = via.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": "10.0.0.0/8"}}, headers=fwd)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(ss.next_values(), {"FORWARDED_ALLOW_IPS": "10.0.0.0/8"})
        direct = TestClient(ss.asgi_app(main.app, "127.0.0.1"), client=("192.0.2.7", 50000))   # no proxy in between: no guard
        self.assertEqual(direct.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200)
        r = direct.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": "172.16.0.0/12"}}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)

    def test_m_restart_now_says_who_starts_it_again(self):
        """#1131's review: Restart now's question says Sanguity starts again only where its container restarts it; on an
        install no template names, that nothing is known to."""
        with mock.patch.dict(os.environ, {"SANGUITY_DEPLOYMENT": "compose"}):
            self.assertIn("starts again only because its container restarts it automatically", self.state()["restart_says"])
        with mock.patch.dict(os.environ, {"SANGUITY_DEPLOYMENT": ""}):
            says = self.state()["restart_says"]
        self.assertIn("nothing is known to start it again", says)
        self.assertIn("stays stopped until you start it yourself", says)

    def test_m2_each_in_its_section(self):
        """#1173, the owner's decision: no section named after restarts. Each setting is in a section of Settings →
        Install (its group's, else its own section=), a card on the page that groups.js lists under Install, said by
        the server to the page; a new one of a group is placed with it unasked, and one of no known place is refused."""
        with open(os.path.join(ROOT, "www", "settings.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(ROOT, "www", "js", "groups.js"), encoding="utf-8") as f:
            groups = f.read()
        install = set(re.findall(r'"([\w-]+)"', " ".join(re.findall(r'part: "Install"[^\n]*?has: \[([^\]]*)\]', groups))))
        rows = {r["name"]: r["section"] for r in self.state()["settings"]}
        for name, d in ss.DEFS.items():
            self.assertIn(d.section, ss.SECTIONS, name)
            self.assertIn(f'id="{d.section}"', html, name)
            self.assertIn(d.section, install, name)
            self.assertEqual(rows.get(name, d.section), d.section, name)   # (connected sources': only while they're on)
            self.assertTrue(ss.where(name).startswith("Settings → Install → "), name)
        self.assertNotIn('id="gen-restart"', html)
        self.assertNotIn("Needs a restart", html + groups)
        try:
            ss.define("X_FICTIONAL_1173", "Built-in HTTPS", "A fictional one", ss.whole(1, 2, "It"), default=1)
            self.assertEqual(ss.DEFS["X_FICTIONAL_1173"].section, "gen-host")
            with self.assertRaises(ValueError):
                ss.define("X_FICTIONAL_1173B", "Somewhere new", "Another", ss.whole(1, 2, "It"), default=1)
        finally:
            ss.DEFS.pop("X_FICTIONAL_1173", None)

    def test_n_proxies_exactly_as_given(self):
        """#1131's re-review: on the page a network with host bits set is refused, saying which it's in (never widened:
        10.0.0.5/8 isn't made 10.0.0.0/8); networks that
        together are every IPv4 or IPv6 address are refused (* says so, and is confirmed); the typed confirmation
        matches whatever its case."""
        with self.assertRaisesRegex(ss.Refused, r"10\.0\.0\.0/8"):
            ss.proxies("10.0.0.5/8")
        r = self.put({"FORWARDED_ALLOW_IPS": "10.0.0.5/8"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("10.0.0.0/8", r.json()["detail"])
        for v in ("0.0.0.0/1, 128.0.0.0/1", "::/1, 8000::/1", "10.0.0.1, 0.0.0.0/2, 64.0.0.0/2, 128.0.0.0/1"):
            r = self.put({"FORWARDED_ALLOW_IPS": v})
            self.assertEqual(r.status_code, 400, v)
            self.assertIn("every IPv", r.json()["detail"])
        self.assertEqual(ss.proxies("0.0.0.0/1, 10.0.0.1"), "0.0.0.0/1, 10.0.0.1", "half isn't all")
        r = self.c.put("/api/settings/install/restart/values", json={"values": {"FORWARDED_ALLOW_IPS": "*"}, "confirm": "  Trust Everyone "}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(ss.next_values(), {"FORWARDED_ALLOW_IPS": "*"})


class SharingListener(unittest.TestCase):
    """(#1339, sharing-port 3) python -m server's sharing port (server/__main__.py): opened with its settings, beside
    the app's own port, once the app's start-up is done; healthy only once it listens too."""
    ADDRESS = "https://share.example.test"

    def setUp(self):
        for p in (ss.path(), ss.receiver_path()):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
        ss.forget()
        restart()

    tearDown = setUp

    def in_force(self, values):
        """values saved as config set saves them, in force after a restart that ran healthy."""
        ss.change(values, by="the command line")
        restart()
        ss.promote(say=QUIET)

    def test_a_off_without_a_port(self):
        from server import __main__ as entry
        self.assertEqual(ss.value("SHARING_PORT"), "")
        self.assertIsNone(entry.sharing_listener(main.app))

    def test_b_not_opened_without_its_address_or_its_certificate(self):
        from server import __main__ as entry, sharing
        self.in_force({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS})
        ss.reset(["SHARING_ADDRESS"])   # (a reset is never refused: the port is left without its address)
        restart()
        self.assertEqual((ss.value("SHARING_PORT"), ss.value("SHARING_ADDRESS")), (8444, ""))
        with self.assertLogs("sanguity.sharing", logging.WARNING) as said:
            self.assertIsNone(entry.sharing_listener(main.app))
        self.assertEqual(said.output, ["WARNING:sanguity.sharing:" + sharing.NOT_OPENED_ADDRESS])
        self.assertIn(ss.where("SHARING_ADDRESS"), sharing.NOT_OPENED_ADDRESS)
        cert, key = make_certificate("sharing-b", names=("share.example.test",))
        self.in_force({"SHARING_ADDRESS": self.ADDRESS, "HTTPS_CERT": cert, "HTTPS_KEY": key, "SHARING_TLS": "builtin"})
        ss.reset(["HTTPS_CERT", "HTTPS_KEY"])
        restart()
        self.assertEqual((ss.value("SHARING_TLS"), ss.https_files()), ("builtin", None))
        with self.assertLogs("sanguity.sharing", logging.WARNING) as said:
            self.assertIsNone(entry.sharing_listener(main.app))
        self.assertEqual(said.output, ["WARNING:sanguity.sharing:" + sharing.NOT_OPENED_CERT])

    def test_h_links_and_feeds_are_marked_only_while_it_opens(self):   # (sharing-port 4)
        from server import __main__ as entry
        def both():
            with mock.patch.object(logging.getLogger("sanguity.sharing"), "warning"):   # weakened: sharing_listener's not-opened lines, asserted in test_b
                return ss.sharing_address_in_force(), entry.sharing_listener(main.app) is not None
        self.assertEqual(both(), (None, False))
        ss.change({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}, by="the command line")
        self.assertEqual(both(), (None, False), "saved for the next start: not yet")
        restart()
        ss.promote(say=QUIET)
        self.assertEqual(both(), (self.ADDRESS, True))
        self.assertEqual(ss.sharing_state(), {"address": self.ADDRESS})
        self.assertEqual((ss.sharing_base(True), ss.sharing_base(False)), ({"base": self.ADDRESS + "/"}, {}))
        ss.reset(["SHARING_ADDRESS"])
        restart()
        self.assertEqual(both(), (None, False))
        self.assertIsNone(ss.sharing_state())
        self.assertEqual(ss.sharing_base(True), {}, "no address: the public one's, as before (none here)")
        cert, key = make_certificate("sharing-h", names=("share.example.test",))
        self.in_force({"SHARING_ADDRESS": self.ADDRESS, "HTTPS_CERT": cert, "HTTPS_KEY": key, "SHARING_TLS": "builtin"})
        self.assertEqual(both(), (self.ADDRESS, True))
        ss.reset(["HTTPS_CERT", "HTTPS_KEY"])
        restart()
        self.assertEqual(both(), (None, False))

    def test_c_its_server_is_built_like_built_in_https(self):
        from server import __main__ as entry
        plain = entry.sharing_server(main.app, 8444)
        https = entry.https_server(main.app, ("c.pem", "k.pem"), 8443)
        alike = ("host", "proxy_headers", "server_header", "access_log", "lifespan", "http", "limit_concurrency")
        self.assertEqual({k: getattr(plain.config, k) for k in alike}, {k: getattr(https.config, k) for k in alike})
        c = plain.config
        self.assertEqual((c.host, c.port, c.proxy_headers, c.server_header, c.access_log, c.lifespan, c.http, c.limit_concurrency),
                         ("0.0.0.0", 8444, False, False, False, "off", entry.HeadInTime, entry.MOST_CONNECTIONS + 1))
        self.assertEqual((c.ws, c.ssl_certfile, c.ssl_keyfile), ("none", None, None), "no WebSocket; plain HTTP")
        tls = entry.sharing_server(main.app, 8444, ("c.pem", "k.pem")).config
        self.assertEqual((tls.ssl_certfile, tls.ssl_keyfile, tls.ws), ("c.pem", "k.pem", "none"))

    def test_d_with_built_in_https_it_serves_https_and_hsts_when_on(self):
        import socket, ssl, threading, time
        from server import __main__ as entry, sharing
        cert, key = make_certificate("sharing-d", names=("share.example.test",))
        port = free_port()
        self.in_force({"SHARING_PORT": port, "SHARING_ADDRESS": self.ADDRESS, "HTTPS_CERT": cert, "HTTPS_KEY": key,
                       "SHARING_TLS": "builtin", "HTTPS_HSTS": "on"})
        with self.assertLogs("sanguity.sharing", logging.INFO) as said:
            server = entry.sharing_listener(main.app)
        self.assertEqual(said.output, [f"INFO:sanguity.sharing:The sharing port is open on {port} (HTTPS): only share "
                                       "links and calendar feeds answer there."])
        self.assertEqual((server.config.ssl_certfile, server.config.ssl_keyfile), ss.https_files())
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        self.addCleanup(t.join, 10)
        self.addCleanup(setattr, server, "should_exit", True)
        until = time.monotonic() + 20
        while not server.started:
            self.assertTrue(t.is_alive(), "the listener stopped")
            self.assertLess(time.monotonic(), until)
            time.sleep(0.05)
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

        def ask(path):
            with socket.create_connection(("127.0.0.1", port), timeout=10) as raw, \
                    ctx.wrap_socket(raw, server_hostname="share.example.test") as s:
                s.sendall(f"GET {path} HTTP/1.1\r\nHost: share.example.test\r\nConnection: close\r\n\r\n".encode())
                got = b""
                while (part := s.recv(65536)):
                    got += part
                return got
        hsts = b"\r\nstrict-transport-security: " + ss.HSTS_HEADER.encode() + b"\r\n"
        got = ask("/robots.txt")
        self.assertTrue(got.startswith(b"HTTP/1.1 200 ") and got.endswith(b"\r\n\r\nUser-agent: *\nDisallow: /\n"), got[:300])
        self.assertIn(hsts, got)
        self.assertNotIn(b"\r\nserver:", got.lower())
        got = ask("/api/healthz")
        self.assertTrue(got.startswith(b"HTTP/1.1 404 ") and got.endswith(b"\r\n\r\nNot found.\n"), got[:300])
        self.assertIn(hsts, got)
        self.in_force({"SHARING_TLS": "off"})   # HTTPS_HSTS still on: plain HTTP never sends it
        r = TestClient(sharing.sharing_app(main.app), base_url="http://share.example.test").get("/robots.txt")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("strict-transport-security", r.headers)

    def test_e_healthy_needs_every_listener_started(self):
        from server import __main__ as entry
        up = mock.Mock(started=True, should_exit=False)   # weakened: a server's two flags alone
        down = mock.Mock(started=False, should_exit=False)   # weakened: a server's two flags alone
        self.assertTrue(entry.running(up))
        self.assertTrue(entry.running(up, None, None), "neither HTTPS nor the sharing port opened")
        self.assertTrue(entry.running(up, up, up))
        self.assertFalse(entry.running(up, None, down), "the sharing port not listening yet")
        self.assertFalse(entry.running(up, down, None))
        self.assertFalse(entry.running(down, None, None))
        self.assertFalse(entry.running(mock.Mock(started=True, should_exit=True), None, None), "stopping")   # weakened: as above

    def test_f_its_thread_is_named_and_classified(self):
        import threading
        from server import __main__ as entry, diagnostic
        ran = []
        listener = mock.Mock(run=lambda: ran.append(threading.current_thread().name))   # weakened: stands in for a uvicorn server
        up = mock.Mock(started=True, should_exit=False)   # weakened: a server's two flags alone
        entry.serve_once_started(up, listener, poll=0.01, sharing=True).join(5)
        entry.serve_once_started(up, listener, poll=0.01).join(5)
        self.assertEqual(ran, ["sharing", "https"])
        self.assertEqual(diagnostic.THREAD_NAMES["sharing"], "main")

    def test_g_python_m_server_opens_it_once_start_up_is_done(self):
        """As test_b7 for built-in HTTPS: the sharing port doesn't listen while the app's start-up is held at its
        database step, then answers only what it serves, while the app's own port answers as before."""
        import signal, socket, time
        data = tempfile.mkdtemp(prefix="sanguity-sharing-start-")
        self.addCleanup(shutil.rmtree, data, True)
        for d in ("records", "keys", "build"):
            os.makedirs(os.path.join(data, d))
        port, sharing_port = free_port(), free_port()
        env = {**os.environ, "SANGUITY_DATA": data, "SANGUITY_RECORDS": os.path.join(data, "records"),
               "SANGUITY_BUILD": os.path.join(data, "build"), "SANGUITY_KEY_FILE": os.path.join(data, "keys", "data_key"),
               "SANGUITY_LEGACY_WWW": os.path.join(data, "www"), "SANGUITY_WATCH_FILE": os.path.join(data, "watch", "daily.json"),
               "SANGUITY_WATCH_KEYS": os.path.join(data, "watch-keys", "keys.json"), "HOST": "127.0.0.1", "PORT": str(port),
               "SHARING_PORT": str(sharing_port), "SHARING_ADDRESS": self.ADDRESS}
        flag = os.path.join(data, "start-up")
        script = (   # the start-up's database step held until the test says go (as test_b7's)
            "import os, runpy, sys, time\n"
            "from server import db\n"
            "init, flag = db.init, sys.argv[1]\n"
            "def held():\n"
            "    open(flag + '.reached', 'w').close()\n"
            "    while not os.path.exists(flag + '.go'):\n"
            "        time.sleep(0.05)\n"
            "    init()\n"
            "db.init = held\n"
            "runpy.run_module('server', run_name='__main__', alter_sys=True)\n")
        log_path = os.path.join(data, "log.txt")
        with open(log_path, "w") as out:
            proc = subprocess.Popen([sys.executable, "-c", script, flag], cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        self.addCleanup(stop)

        def ask(at, path, extra=""):
            with socket.create_connection(("127.0.0.1", at), timeout=5) as s:
                s.sendall(f"GET {path} HTTP/1.1\r\nHost: share.example.test\r\n{extra}Connection: close\r\n\r\n".encode())
                got = b""
                while (part := s.recv(65536)):
                    got += part
                return got
        until = time.monotonic() + 90
        while not os.path.exists(flag + ".reached"):
            self.assertIsNone(proc.poll(), "the server stopped before its start-up")
            self.assertLess(time.monotonic(), until, "the start-up's database step never reached")
            time.sleep(0.1)
        for _ in range(15):   # held there: nothing on the sharing port
            with contextlib.closing(socket.socket()) as s:
                s.settimeout(1)
                self.assertNotEqual(s.connect_ex(("127.0.0.1", sharing_port)), 0, "it listens while the start-up runs")
            time.sleep(0.1)
        open(flag + ".go", "w").close()
        until = time.monotonic() + 90
        while True:
            self.assertIsNone(proc.poll(), "the server stopped")
            try:
                got = ask(sharing_port, "/robots.txt")
                break
            except OSError:
                self.assertLess(time.monotonic(), until, "the sharing port never answered once the start-up was done")
                time.sleep(0.2)
        self.assertTrue(got.startswith(b"HTTP/1.1 200 ") and got.endswith(b"User-agent: *\nDisallow: /\n"), got[:300])
        self.assertNotIn(b"\r\nserver:", got.lower())
        self.assertTrue(ask(sharing_port, "/api/healthz").endswith(b"\r\n\r\nNot found.\n"))
        self.assertTrue(ask(port, "/api/healthz").startswith(b"HTTP/1.1 204 "), "the app's own port as before")
        upgrade = "Connection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        self.assertTrue(ask(sharing_port, "/api/share/view", upgrade).startswith(b"HTTP/1.1 404 "),
                        "no WebSocket: answered as a request, and refused")
        with open(log_path, encoding="utf-8") as f:
            self.assertIn(f"The sharing port is open on {sharing_port} (HTTP): only share links and calendar feeds answer "
                          "there.", f.read())


class SharingPort(unittest.TestCase):
    """(#1339, sharing-port 2) The sharing port's four settings, on Settings → Install → General → Sharing port."""
    c = None
    ADDRESS = "https://share.example.test"
    FOUR = ["SHARING_PORT", "SHARING_ADDRESS", "SHARING_TLS", "SHARING_TRUSTED_PROXIES"]

    @classmethod
    def setUpClass(cls):
        cls.c = signed_in()

    def setUp(self):
        for p in (ss.path(), ss.receiver_path()):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
        ss.forget()
        restart()

    def put(self, values, confirm=CHANGE_IT):
        return self.c.put("/api/settings/install/restart/values", json={"values": values, "confirm": confirm}, headers=H)

    def refused(self, values, words):
        r = self.put(values)
        self.assertEqual(r.status_code, 400, (values, r.text))
        self.assertIn(words, r.json()["detail"])

    def state_sharing(self):
        return self.c.get("/api/settings/install/restart").json()["sharing"]

    def test_a_the_four_in_their_card(self):
        names = list(ss.DEFS)
        self.assertEqual(names[names.index("SHARING_PORT"):names.index("SHARING_PORT") + 4], self.FOUR, "in the page's order")
        rows = {r["name"]: r for r in self.c.get("/api/settings/install/restart").json()["settings"]}
        got = {n: (rows[n]["label"], rows[n]["kind"], rows[n]["default"], rows[n]["group"], rows[n]["section"]) for n in self.FOUR}
        self.assertEqual(got, {"SHARING_PORT": ("Sharing port", "number", "", "Sharing port", "gen-sharing"),
                               "SHARING_ADDRESS": ("Sharing address", "text", "", "Sharing port", "gen-sharing"),
                               "SHARING_TLS": ("Sharing port's HTTPS", "choice", "off", "Sharing port", "gen-sharing"),
                               "SHARING_TRUSTED_PROXIES": ("Sharing port's trusted proxies", "text", "", "Sharing port", "gen-sharing")})
        self.assertEqual((rows["SHARING_PORT"]["min"], rows["SHARING_PORT"]["max"]), (1024, 65535))
        self.assertEqual(rows["SHARING_TLS"]["choices"], {"off": "Off", "builtin": "Built-in certificate"})
        self.assertTrue(rows["SHARING_PORT"]["help"].startswith("Only share links and calendar feeds you mark for the internet "
                        "answer on this port; the sign-in page, Settings and the rest of the app don't."))
        self.assertIn("Use 8444 in a container: it's the port every template can publish.", rows["SHARING_PORT"]["help"])
        self.assertEqual(ss.where("SHARING_PORT"), "Settings → Install → General → Sharing port")
        self.assertEqual(ss.RISKY["Sharing port"], "SHARING_PORT")
        self.assertIsNone(self.state_sharing())

    def test_b_the_port_whole_and_in_bounds_or_off(self):
        for v in (1023, 65536, 0, -1, 8444.5, "84 44", "port", True):
            self.refused({"SHARING_PORT": v, "SHARING_ADDRESS": self.ADDRESS}, "or empty for off")
        self.assertEqual(ss.DEFS["SHARING_PORT"].check(""), "")
        self.assertEqual(ss.DEFS["SHARING_PORT"].check(" 8444 "), 8444)
        self.assertEqual(self.put({"SHARING_PORT": "8444", "SHARING_ADDRESS": self.ADDRESS}).status_code, 200)
        self.assertEqual(ss.next_values()["SHARING_PORT"], 8444)
        self.assertEqual(self.put({"SHARING_PORT": None, "SHARING_ADDRESS": None}).status_code, 200)
        self.assertNotIn("SHARING_PORT", ss.next_values(), "empty: off, its default")

    def test_b2_not_the_apps_port_nor_https(self):
        a = self.ADDRESS
        self.refused({"SHARING_PORT": 8000, "SHARING_ADDRESS": a}, "The sharing port can't be 8000: the app itself listens there")
        with mock.patch.dict(os.environ, {"PORT": "8090"}):
            self.refused({"SHARING_PORT": 8090, "SHARING_ADDRESS": a}, "can't be 8090: the app itself listens there")
        self.refused({"SHARING_PORT": 8443, "SHARING_ADDRESS": a}, "built-in HTTPS's port can't both be 8443")   # (HTTPS_PORT's default)
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": a}).status_code, 200)
        self.refused({"HTTPS_PORT": 8444}, "can't both be 8444")   # (touched from the other side)
        self.assertEqual(self.put({"HTTPS_PORT": 9443}).status_code, 200)

    def test_c2_the_port_needs_its_address_on_the_page_and_the_command_line(self):
        self.refused({"SHARING_PORT": 8444}, "The sharing port needs a sharing address")
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}).status_code, 200)
        self.refused({"SHARING_ADDRESS": None}, "needs a sharing address")   # (the port is still set)
        self.assertEqual(self.put({"SHARING_PORT": None, "SHARING_ADDRESS": None}).status_code, 200)
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            manage.run(["config", "set", "SHARING_PORT", "8444"])
        self.assertIn("Not saved: The sharing port needs a sharing address", str(stop.exception.code))
        with contextlib.redirect_stdout(io.StringIO()):
            manage.run(["config", "set", "SHARING_ADDRESS", self.ADDRESS])
            manage.run(["config", "set", "SHARING_PORT", "8444"])
        self.assertEqual({k: ss.next_values().get(k) for k in ("SHARING_PORT", "SHARING_ADDRESS")},
                         {"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS})

    def test_d_built_in_certificate(self):
        self.refused({"SHARING_TLS": "builtin"}, "The sharing port's Built-in certificate is built-in HTTPS's own")
        cert, key = make_certificate("share", names=("share.example.test",))
        self.assertEqual(self.put({"HTTPS_CERT": cert, "HTTPS_KEY": key}).status_code, 200)
        self.assertEqual(self.put({"SHARING_TLS": "builtin"}).status_code, 200)
        self.assertIsNone(self.state_sharing(), "port off: nothing to say")
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}).status_code, 200)
        self.assertIsNone(self.state_sharing(), "the certificate names the address's host")
        self.refused({"HTTPS_CERT": None, "HTTPS_KEY": None}, "Built-in certificate is built-in HTTPS's own")
        other = make_certificate("other", names=("health.example.test",))
        self.assertEqual(self.put({"HTTPS_CERT": other[0], "HTTPS_KEY": other[1]}).status_code, 200)
        self.assertEqual(self.state_sharing(), {"warn": "The built-in certificate is for health.example.test, not share.example.test: "
                                                         "browsers will warn on the sharing address until it names share.example.test."})
        wild = make_certificate("wild", names=("*.example.test",))
        self.assertEqual(self.put({"HTTPS_CERT": wild[0], "HTTPS_KEY": wild[1]}).status_code, 200)
        self.assertIsNone(self.state_sharing(), "a wildcard covers one label")
        self.assertFalse(ss.names_cover(["*.example.test"], "a.share.example.test"))
        self.assertFalse(ss.names_cover(["*.example.test"], "example.test"))
        self.assertTrue(ss.names_cover(["192.168.1.20"], "192.168.1.20"))
        self.assertTrue(ss.names_cover(["Share.Example.Test."], "share.example.test"))

    def test_f_asked_first_and_off_not_asked(self):
        r = self.put({"SHARING_PORT": 8444}, confirm=None)
        self.assertEqual(r.status_code, 400, "a combination it won't take is refused before the question")
        r = self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}, confirm=None)
        self.assertEqual(r.status_code, 409, r.text)
        said = r.json()["detail"]["confirm"]["message"]
        self.assertIn("After the restart the sharing port answers anyone who can reach it, for share links and calendar feeds "
                      "marked for the internet and nothing else.", said)
        self.assertIn("python -m server.manage config reset SHARING_PORT", said)
        self.assertEqual(ss.next_values(), {})
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}).status_code, 200)
        self.assertEqual(self.put({"SHARING_PORT": None, "SHARING_ADDRESS": None}, confirm=None).status_code, 200, "turning it off isn't asked")

    def test_g_from_the_environment_never_refused_never_widened(self):
        said = []
        with mock.patch.dict(os.environ, {"SHARING_PORT": "80", "SHARING_ADDRESS": "https://Share.Example.Test",
                                          "SHARING_TRUSTED_PROXIES": "*"}):
            os.unlink(ss.path())
            ss.forget()
            ss.start(say=said.append)
        self.assertEqual(ss.lookup("SHARING_PORT"), ("default", ""), "never 1024: a port isn't a limit")
        self.assertEqual(ss.lookup("SHARING_ADDRESS"), ("file", "https://share.example.test"))
        self.assertEqual(ss.lookup("SHARING_TRUSTED_PROXIES"), ("default", ""))
        t = ss.taken()
        self.assertEqual(t["names"], ["SHARING_ADDRESS"])
        self.assertEqual(t["adjusted"]["SHARING_PORT"], "not taken: '80' isn't a value it takes, so it's empty (its default)")
        with mock.patch.dict(os.environ, {"SHARING_PORT": "8444"}):   # alone: taken, and the card says what's missing
            os.unlink(ss.path())
            ss.forget()
            ss.start(say=QUIET)
        self.assertEqual(ss.lookup("SHARING_PORT"), ("file", 8444))
        self.assertEqual(self.state_sharing(), {"warn": "The sharing port is set without a sharing address: give the address "
                                                         "people will open links at, or empty the port."})

    def test_c_the_address(self):
        took = {"https://share.example.test": "https://share.example.test", " HTTPS://Share.Example.Test/ ": "https://share.example.test",
                "https://share.example.test:8443": "https://share.example.test:8443", "http://share.lan": "http://share.lan",
                "http://192.168.1.20:8444": "http://192.168.1.20:8444", "http://[fd00::5]:8444": "http://[fd00::5]:8444",
                "http://nas": "http://nas", "": "", None: ""}
        for v, want in took.items():
            self.assertEqual(ss.sharing_address(v), want, v)
        for v in ("http://share.example.test", "https://share.example.test/sanguity", "https://ann:pw@share.example.test",
                  "https://share.example.test?x=1", "https://share.example.test?", "https://share.example.test#x", "ftp://share.example.test",
                  "share.example.test", "https://", "https://share.example.test:99999", "https://share example.test", "x" * 301, 42):
            with self.assertRaises(ss.Refused, msg=repr(v)):
                ss.sharing_address(v)
        self.refused({"SHARING_ADDRESS": "http://share.example.test"}, "unencrypted over the internet")
        self.refused({"SHARING_ADDRESS": "https://ann:pw@share.example.test"}, "without a username or password")

    def test_c3_an_address_that_isnt_one_is_refused_never_a_500(self):
        """(sharing-port 2's actors review) The host is a name or an address a browser reads the same way, never with a
        backslash, a NUL, a percent sign, an empty label or a zone; one urllib can't split (an unclosed [) is refused in
        words on the page and the command line, not a 500 or a traceback; it's given back as the origin it is."""
        for v, want in {"https://share.example.test:08443": "https://share.example.test:8443",
                        "https://Share.Example.Test:": "https://share.example.test", "http://[FD00:0::5]:8444": "http://[fd00::5]:8444",
                        "https://203.0.113.9": "https://203.0.113.9", "http://share_app:8444": "http://share_app:8444"}.items():
            self.assertEqual(ss.sharing_address(v), want, v)
        for v in ("https://[::1", "https://[zz]", "https://share.example.test\\x", "https://share.example.test\x00",
                  "https://%41.example", "https://a..b", "https://share.example.test.", "https://shäre.example",
                  "http://[fe80::1%25eth0]:8444", "https://share.example.test:0", "https://-"):
            with self.assertRaises(ss.Refused, msg=repr(v)):
                ss.sharing_address(v)
        for v in ("https://[::1", "https://share.example.test\\x"):
            self.refused({"SHARING_ADDRESS": v}, "The sharing address is an address like https://share.example.org")
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stdout(io.StringIO()):
            manage.run(["config", "set", "SHARING_ADDRESS", "https://[::1"])
        self.assertIn("Not saved: The sharing address is an address like", str(stop.exception.code))
        self.assertEqual(ss.next_values(), {})

    def test_c4_a_host_a_browser_reads_as_another_is_refused(self):
        """(sharing-port 2's review, M1) A name whose last label is a number (all digits, or 0x and hex) is an address
        to a browser, read as IPv4 in its own way (http://134744072 opens 8.8.8.8, https://1.2.3 opens 1.2.0.3, octal
        0177 is 127): refused unless it is an address as written; one in [] is an IPv6 address, kept in its brackets,
        or refused (https://[v1.x] isn't the name v1.x)."""
        for v in ("http://134744072", "https://1.2.3", "https://share.123", "http://0x7f000001", "http://0177.0.0.1",
                  "http://010.0.0.1", "https://a.0x", "https://share.0x1F", "https://[v1.x]", "https://[v1.x]:8443"):
            with self.assertRaises(ss.Refused, msg=repr(v)):
                ss.sharing_address(v)
        for v, want in {"https://203.0.113.9": "https://203.0.113.9", "http://192.168.1.20:8444": "http://192.168.1.20:8444",
                        "http://[fd00::5]": "http://[fd00::5]", "https://[2001:DB8::1]:8443": "https://[2001:db8::1]:8443",
                        "https://123share.example.test": "https://123share.example.test", "https://share.test1": "https://share.test1",
                        "https://0x.example.test": "https://0x.example.test", "http://nas": "http://nas"}.items():
            self.assertEqual(ss.sharing_address(v), want, v)
        self.refused({"SHARING_ADDRESS": "http://134744072"}, "The sharing address is an address like https://share.example.org")

    def test_c5_the_schemes_own_port_isnt_kept(self):
        """(sharing-port 2's review, M2) https's 443 and http's 80 are left out, as a browser's origin and Host header
        leave them out; any other port is kept, the other scheme's default among them."""
        for v, want in {"https://share.example.test:443": "https://share.example.test", "http://share.lan:80": "http://share.lan",
                        "https://share.example.test:0443": "https://share.example.test", "http://[fd00::5]:80": "http://[fd00::5]",
                        "https://share.example.test:80": "https://share.example.test:80", "http://share.lan:443": "http://share.lan:443",
                        "https://share.example.test:8443": "https://share.example.test:8443"}.items():
            self.assertEqual(ss.sharing_address(v), want, v)
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": "HTTPS://Share.Example.Test:443/"}).status_code, 200)
        self.assertEqual(ss.next_values()["SHARING_ADDRESS"], "https://share.example.test")

    def test_e_trusted_proxies_never_every_address(self):
        for v in ("*", "0.0.0.0/0", "::/0", "0.0.0.0/1, 128.0.0.0/1", "10.0.0.1, *"):
            self.refused({"SHARING_TRUSTED_PROXIES": v}, "The sharing port's trusted proxies can't be every address")
        self.refused({"SHARING_TRUSTED_PROXIES": "10.0.0.5/8"}, "10.0.0.0/8")   # (proxies()' own: never widened)
        self.assertEqual(self.put({"SHARING_TRUSTED_PROXIES": "172.18.0.0/16, 10.0.0.2"}).status_code, 200)
        self.assertEqual(ss.next_values()["SHARING_TRUSTED_PROXIES"], "172.18.0.0/16, 10.0.0.2")
        self.assertEqual(self.put({"SHARING_TRUSTED_PROXIES": ""}).status_code, 200, "none")
        with self.assertRaisesRegex(ss.Refused, "The receiver's trusted proxies can't be every address"):
            ss.receiver_proxies("*")   # (the receiver's words, as before the refactor)

    def test_e2_trusted_proxies_never_a_network_wider_than_a_proxys(self):
        """(request body limits) The sharing port's and the receiver's trusted proxies, in front of ports anyone can
        reach, take no network wider than an IPv4 /8 or an IPv6 /29 (the widest of Cloudflare's published ranges), nor
        networks that together are one, but a private IPv6 network (inside fc00::/7) at any width, as IPv4's 10.0.0.0/8;
        an IPv4-mapped or NAT64 IPv6 network counts as its IPv4 one, and one holding them all as every IPv4 address. The
        app's own trusted proxies, behind nginx, keep their rule. A value saved before that they don't take now doesn't
        stop a start: it keeps the entries that pass, one by one in its order (none when none does), never more than
        it held; the log says at each start what's left out and where to set it again, and the receiver's copy is
        written with what's kept."""
        for v, words in (("0.0.0.0/7", "can't include 0.0.0.0/7"), ("10.0.0.1, 128.0.0.0/2", "can't include 128.0.0.0/2"),
                         ("2000::/16", "can't include 2000::/16"), ("2a00::/28", "can't include 2a00::/28"),
                         ("::ffff:0.0.0.0/103", "can't include ::ffff:0.0.0.0/103"), ("::/80", "can't include ::/80"),
                         ("1.0.0.0/8, 0.0.0.0/8", "can't include networks that together make 0.0.0.0/7"),
                         ("64:ff9b::/96", "can't include 64:ff9b::/96"), ("64:ff9b::/97", "can't include 64:ff9b::/97"),
                         ("64:ff9b::/64", "can't include 64:ff9b::/64"), ("fc00::/7, fe00::/7", "can't include fe00::/7"),
                         ("::ffff:0.0.0.0/104, 64:ff9b::100:0/104", "can't include networks that together make 0.0.0.0/7"),
                         ("fd00::/8, 2a06:98c0::/29, 2a06:98c8::/29", "can't include networks that together make 2a06:98c0::/28")):
            self.refused({"SHARING_TRUSTED_PROXIES": v}, "The sharing port's trusted proxies " + words)
            self.refused({"RECEIVER_TRUSTED_PROXIES": v}, "The receiver's trusted proxies " + words)
            self.refused({"SHARING_TRUSTED_PROXIES": v}, "no wider than /8 for IPv4 or /29 for IPv6")
        for v in ("10.0.0.0/8", "172.16.0.0/12, 192.168.0.0/16", "2a06:98c0::/29", "fd12:3456:789a::/48",
                  "::ffff:10.0.0.0/104", "104.16.0.0/13, 2400:cb00::/32, 10.0.0.2", "64:ff9b::a00:0/104", "fd00::/8",
                  "fc00::/7", "fc00::/8, fd00::/8", "10.0.0.5, 172.16.0.0/12, fd00::/8"):
            self.assertEqual(self.put({"SHARING_TRUSTED_PROXIES": v, "RECEIVER_TRUSTED_PROXIES": v}).status_code, 200, v)
            self.assertEqual((ss.next_values()["SHARING_TRUSTED_PROXIES"], ss.next_values()["RECEIVER_TRUSTED_PROXIES"]), (v, v))
        self.assertEqual(ss.proxies("0.0.0.0/7, 10.0.0.1"), "0.0.0.0/7, 10.0.0.1", "the app's own keep their rule")
        with open(ss.path()) as f:   # saved before this rule, as the good values
            doc = json.load(f)
        doc.pop("pending", None)
        saved = "10.0.0.2, 128.0.0.0/2, fd00::/8"
        doc["good"] = {"SHL_TIMEOUT": 30, "SHARING_TRUSTED_PROXIES": "0.0.0.0/1", "RECEIVER_TRUSTED_PROXIES": saved}
        ss.write_doc(doc)
        ss.write_receiver({"RECEIVER_TRUSTED_PROXIES": saved}, say=QUIET)   # its copy, as written then
        for _ in range(2):   # said at each start, until it's set again
            said = []
            ss.forget()
            self.assertEqual(ss.start(say=said.append), {"SHL_TIMEOUT": 30, "RECEIVER_TRUSTED_PROXIES": "10.0.0.2, fd00::/8"},
                             "it starts, with what passes of each")
            self.assertEqual((ss.lookup("SHARING_TRUSTED_PROXIES"), ss.lookup("RECEIVER_TRUSTED_PROXIES")),
                             (("default", ""), ("file", "10.0.0.2, fd00::/8")))
            for name, first, words in (
                    ("SHARING_TRUSTED_PROXIES", "isn't taken any more, so it's empty (its default) until",
                     "can't include 0.0.0.0/1"),
                    ("RECEIVER_TRUSTED_PROXIES", "isn't all taken any more: 128.0.0.0/2 is left out, so it's "
                                                 "10.0.0.2, fd00::/8 until", "can't include 128.0.0.0/2")):
                self.assertTrue(any(s.startswith(f"[settings] {name}'s saved value {first} it's set again on {ss.where(name)}.")
                                    and words in s for s in said), said)
            with open(ss.receiver_path()) as f:
                self.assertEqual(json.load(f), {"RECEIVER_TRUSTED_PROXIES": "10.0.0.2, fd00::/8"},
                                 "the receiver's copy written again with what's kept")
        for v, kept in (("1.0.0.0/8, 0.0.0.0/8, 10.0.0.2", "1.0.0.0/8, 10.0.0.2"), ("*, 10.0.0.2", "10.0.0.2"),
                        ("10.0.0.2, 0.0.0.0/1, 128.0.0.0/1", "10.0.0.2"), ("0.0.0.0/1, 64:ff9b::/96", None),
                        (["10.0.0.2", "0.0.0.0/7"], "10.0.0.2"), (7, None)):
            for name in ("SHARING_TRUSTED_PROXIES", "RECEIVER_TRUSTED_PROXIES"):
                self.assertEqual(ss.clean({name: v}), {name: kept} if kept else {}, (name, v))
        self.assertEqual(ss.clean({"FORWARDED_ALLOW_IPS": "10.0.0.5/8, 10.0.0.2"}), {}, "every other setting as before: "
                         "a value its check refuses is left at its default")

    def test_h_the_local_network_is_notifys_rule_and_never_needs_security(self):
        from server import settings
        self.assertIs(settings.local_host, ss.local_host)
        for h in ("share.lan", "nas", "localhost", "a.localhost", "share.home.arpa", "192.168.1.20", "fd00::5", "[fd00::5]",
                  "100.64.0.1", "share.example.test", "8.8.8.8", ""):
            self.assertEqual(ss.local_host(h), settings.local_host(h), h)
        code = (f"import sys; sys.path.insert(0, {ROOT!r}); from server import server_settings as s; "
                "s.sharing_address('http://share.lan'); s.local_host('nas'); print('server.security' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=os.environ, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)

    def test_i_the_page_is_told_the_address_in_force(self):   # (sharing-port 5) General's Check now
        state = lambda: self.c.get("/api/settings/install/restart").json()   # noqa: E731
        self.addCleanup(lambda: (ss.reset(self.FOUR), restart()))
        self.assertIsNone(state()["sharing_open"])
        self.assertEqual(self.put({"SHARING_PORT": 8444, "SHARING_ADDRESS": self.ADDRESS}).status_code, 200)
        self.assertIsNone(state()["sharing_open"], "saved for the next start: nothing answers there yet")
        restart()
        ss.promote(say=QUIET)
        self.assertEqual(state()["sharing_open"], {"address": self.ADDRESS})
        self.assertIsNone(state()["sharing"], "the next start's note keeps its own key and shape")


class UrlBaseHttpsLogProxy(unittest.TestCase):
    """(#1159) The URL base, built-in HTTPS's certificate, the log level, and the outbound proxy's password."""
    c = None

    @classmethod
    def setUpClass(cls):
        cls.c = signed_in()

    def setUp(self):
        for p in (ss.path(), ss.receiver_path()):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(p)
        ss.forget()
        restart()

    def put(self, values, confirm=CHANGE_IT):
        return self.c.put("/api/settings/install/restart/values", json={"values": values, "confirm": confirm}, headers=H)

    def test_a_a_certificate_is_checked_before_its_saved_and_its_names_and_expiry_shown(self):
        good, soon = make_certificate("good", 200, ("health.example.test", "sanguity.example.test")), make_certificate("soon", 20)
        other = make_certificate("other")
        r = self.put({"HTTPS_CERT": good[0]})
        self.assertEqual(r.status_code, 400, "both, or neither")
        r = self.put({"HTTPS_CERT": good[0], "HTTPS_KEY": other[1]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("don't load together", r.json()["detail"])
        self.assertEqual(self.put({"HTTPS_CERT": "tls/none.pem", "HTTPS_KEY": good[1]}).status_code, 400)
        self.assertEqual(self.put({"HTTPS_CERT": good[0], "HTTPS_KEY": good[1]}, confirm=None).status_code, 409, "asked first")
        r = self.put({"HTTPS_CERT": good[0], "HTTPS_KEY": good[1]})
        self.assertEqual(r.status_code, 200, r.text)
        h = r.json()["https"]
        self.assertEqual((h["names"], h["warn"]), (["health.example.test", "sanguity.example.test"], False))
        self.assertTrue(195 <= h["days_left"] <= 200, h)
        h = self.put({"HTTPS_CERT": soon[0], "HTTPS_KEY": soon[1]}).json()["https"]
        self.assertEqual((h["days_left"] <= 20, h["warn"]), (True, True), "warned 30 days before it expires")
        expired = make_certificate("expired", -1)
        self.assertIn("expired", self.put({"HTTPS_CERT": expired[0], "HTTPS_KEY": expired[1]}).json()["detail"])
        self.assertEqual(ss.https_files(ss.next_values()), (os.path.join(TMP, soon[0]), os.path.join(TMP, soon[1])))

    def test_b_the_url_base_everywhere(self):
        """Under /sanguity: requests with it reach the app, its cookies are at it (over HTTPS __Host- at /, as without a
        base: #1159's review), the cross-site check and the API's headers apply under it, and every address the app
        gives out has it."""
        self.assertEqual(self.put({"URL_BASE": "sanguity/"}).status_code, 200)
        restart()
        try:
            self.assertEqual(config.url_base(), "/sanguity")
            web = TestClient(main.app, base_url="https://health.example.test")
            self.assertEqual(web.get("/sanguity/api/healthz").status_code, 204)
            r = web.post("/sanguity/api/login", json={"username": "ada", "password": PW}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            cookies = r.headers.get_list("set-cookie")
            sfx = config.cookie_suffix("/sanguity")
            self.assertRegex(sfx, r"^-[0-9a-f]{6}$")
            self.assertNotEqual(sfx, config.cookie_suffix("/other"), "two bases on one host: two cookies (#1159's re-review)")
            self.assertTrue(any(c.startswith(f"__Host-sg_session{sfx}=") and "Path=/;" in c and "Secure" in c for c in cookies), cookies)
            other = TestClient(main.app, base_url="https://health.example.test")
            other.cookies.set(f"__Host-sg_session{config.cookie_suffix('/other')}", web.cookies.get(f"__Host-sg_session{sfx}"), domain="health.example.test")
            self.assertEqual(other.get("/sanguity/api/me").status_code, 401, "another base's cookie isn't this one's")
            self.assertTrue(any(c.startswith("sg_device=") and "Path=/sanguity/api/login" in c for c in cookies), cookies)
            me = web.get("/sanguity/api/me")
            self.assertEqual(me.status_code, 200, "signed in under the base")
            self.assertEqual((me.headers.get("cache-control"), me.headers.get("x-frame-options"), me.headers.get("x-content-type-options")),
                             ("no-store", "DENY", "nosniff"), "the API's headers under the base")
            for path in ("/sanguity/api/logout", "/api/logout"):   # (#1159's review: under the base, guard was skipped)
                r = web.post(path, headers={"Origin": "https://health.example.test"})
                self.assertEqual(r.status_code, 403, (path, "no X-Sanguity: the cross-site check"))
                r = web.post(path, headers={**H, "Origin": "https://evil.example"})
                self.assertEqual(r.status_code, 403, (path, "another site"))
            self.assertEqual(web.get("/sanguity/api/me").status_code, 200, "still signed in")
            self.assertEqual(config.public_address(["https://health.example.test"]), "https://health.example.test/sanguity")
            from server import oidc, routes_oidc
            from starlette.requests import Request
            req = Request({"type": "http", "scheme": "https", "path": "/", "headers": [(b"host", b"health.example.test")],
                           "server": ("health.example.test", 443), "query_string": b""})
            self.assertEqual(routes_oidc._cookie(req), (f"__Host-sanguity_oidc{sfx}", "/"))
            self.assertEqual(oidc.redirect_uri(routes_oidc._page_origin(req)), "https://health.example.test/sanguity/login.html")
            from server import routes_calendar
            self.assertEqual(routes_calendar._base_url(req), "https://health.example.test/sanguity")
            # (#1178) the built-in HTTPS listener sends the base alone and / to <base>/, as nginx does under docker/web.py
            from server import https_guard
            tls = TestClient(https_guard.https_app(main.app), base_url="https://health.example.test", follow_redirects=False)
            for path, where in (("/sanguity", "/sanguity/"), ("/sanguity?x=1", "/sanguity/?x=1"), ("/", "/sanguity/")):
                r = tls.get(path)
                self.assertEqual((r.status_code, r.headers.get("location")), (302, where), path)
            self.assertNotEqual(tls.get("/", headers={"X-Forwarded-Prefix": "/sanguity"}).status_code, 302, "a proxy took the base off")
            self.assertNotEqual(tls.post("/sanguity", headers=H).status_code, 302, "GET and HEAD only")
            self.assertEqual(tls.get("/sanguity/api/healthz").status_code, 204)
            plain = TestClient(main.app, base_url="http://health.example.test")
            r = plain.post("/sanguity/api/login", json={"username": "ada", "password": PW}, headers=H)
            self.assertTrue(any(c.startswith(f"sg_session{sfx}=") and "Path=/sanguity/" in c for c in r.headers.get_list("set-cookie")))
            r = plain.post("/sanguity/api/logout", headers=H)
            self.assertTrue(any(c.startswith(f"sg_session{sfx}=") and "Path=/sanguity/" in c for c in r.headers.get_list("set-cookie")))
        finally:
            ss.reset(["URL_BASE"])
        self.assertEqual((config.cookie_suffix(), config.session_cookie(True)), ("", ("__Host-sg_session", "/")), "no base: the plain name")
        self.assertEqual(web.get("/api/me").status_code, 401, "the base changed: its cookie is ignored, and its person signs in again")
        for bad in ("/api", "/a b", "/../x", "x" * 101):
            self.assertEqual(self.put({"URL_BASE": bad}).status_code, 400, bad)

    def test_b1_nginx_is_given_the_url_base_alone_in_a_folder_of_its_own(self):
        """(#1548) The web container (nginx, docker/web.py) mounts only data/web, never the rest of the data folder: each
        start writes there the URL base it runs with (the one tried, the good one after a fall back) and nothing else
        of the settings, as server.manage config reset does, and docker/web.py reads it from there. Without the folder
        (docker/setup.py makes it) none is made."""
        spec = importlib.util.spec_from_file_location("sanguity_web", os.path.join(ROOT, "docker", "web.py"))
        web = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(web)
        folder = os.path.dirname(ss.web_path())
        self.assertEqual(os.path.relpath(web.FILE, web.DATA), os.path.relpath(ss.web_path(), config.DATA_DIR),
                         "the file the app writes is the one nginx reads")
        self.assertEqual(os.path.relpath(folder, config.DATA_DIR), "web")
        shutil.rmtree(folder, ignore_errors=True)
        restart()
        self.assertFalse(os.path.exists(folder), "no folder: none made")
        os.makedirs(folder)
        try:
            restart()
            self.assertEqual(web.read_base(), "")
            r = self.put({"URL_BASE": "/sanguity", "HASH_PARALLEL": 4, "OUTBOUND_PROXY_USER": "fictional"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(web.read_base(), "", "saved, not yet in force")
            restart()   # tried
            self.assertEqual(web.read_base(), "/sanguity")
            with open(ss.web_path(), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"URL_BASE": "/sanguity"}, "the URL base alone")
            self.assertEqual(stat.S_IMODE(os.stat(ss.web_path()).st_mode), 0o600)
            restart()   # it stopped before it ran healthy: the good one again
            self.assertEqual(web.read_base(), "")
            self.put({"URL_BASE": "/sanguity"})
            restart()
            ss.promote(say=QUIET)
            restart()
            self.assertEqual(web.read_base(), "/sanguity", "kept once good")
            ss.reset(["URL_BASE"])   # server.manage config reset, the way back in
            self.assertEqual(web.read_base(), "")
        finally:
            ss.reset(["URL_BASE"])
            shutil.rmtree(folder, ignore_errors=True)

    def test_b2_the_https_listener_believes_no_forwarded_header_and_keeps_nginxs_limits(self):
        """(#1159's review) Built-in HTTPS is reached by clients directly: a forwarded address is never believed (the
        peer is), and nginx.conf's caps apply: a body past a location's most refused before it's read, a method a
        location doesn't take refused."""
        from server import https_guard
        lines = io.StringIO()
        h = logging.StreamHandler(lines)
        audit = logging.getLogger("sanguity.security")
        audit.addHandler(h)
        audit.setLevel(logging.INFO)
        try:
            c = TestClient(https_guard.https_app(main.app), base_url="https://health.example.test", client=("192.0.2.7", 50000))
            r = c.post("/api/login", json={"username": "ada", "password": "not the passphrase"},
                       headers={**H, "X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "http"})
            self.assertEqual(r.status_code, 401, r.text)
        finally:
            audit.removeHandler(h)
            audit.setLevel(logging.ERROR)
        self.assertIn('"ip":"192.0.2.7"', lines.getvalue())
        self.assertNotIn("203.0.113.9", lines.getvalue())
        big = b"x" * (5 * 1024 * 1024)
        r = c.post("/api/login", content=big, headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 413, "said by its length, before it's read")
        r = c.post("/api/login", content=(big[i:i + 65536] for i in range(0, len(big), 65536)), headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 413, "sent without its length: refused as it arrives")
        self.assertEqual(c.post("/api/share/view", content=b"x" * 2048, headers=H).status_code, 413)
        self.assertEqual(c.get("/api/share/view").status_code, 405)
        self.assertEqual(c.post("/index.html", content=b"", headers=H).status_code, 405)
        self.assertEqual(c.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200, "within them")
        self.assertEqual(https_guard.rule("/api/profiles/3/uploads/4/files")[1], 4 * 1024 ** 3)
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            caps = re.findall(r"client_max_body_size (\w+);", f.read())
        self.assertEqual(caps, ["64k", "1k", "1k", "4g", "25m", "65m"], "nginx.conf's caps, as https_guard.RULES has them")

    def test_b3_nginx_and_the_https_listener_cap_every_route_alike(self):
        """(#1177) Every API route the app has gets the same most and methods from nginx.conf's location (chosen as nginx
        does: an exact one, else the first regex that matches, else the longest prefix) as from https_guard.rule, each
        of the route's own methods is taken, and every route whose request body is a file has room for it: Read the
        card's photo too (64k at /api/ answered it 413)."""
        from server import https_guard
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        size = lambda v: int(v[:-1]) * {"k": 1024, "m": 1024 ** 2, "g": 1024 ** 3}[v[-1]] if v[-1] in "kmg" else int(v)
        locs = []
        for m in re.finditer(r'^\s*location\s+(=|~\*|~|\^~)?\s*("[^"]*"|\S+)\s*\{', conf, re.M):
            depth, i = 1, m.end()
            while depth:
                depth += {"{": 1, "}": -1}.get(conf[i], 0)
                i += 1
            body = conf[m.end():i]
            cap = re.search(r"client_max_body_size (\w+);", body)
            only = re.search(r"limit_except ([A-Z ]+)\{", body)
            methods = None if not only else set(only.group(1).split()) | ({"HEAD"} if "GET" in only.group(1) else set())
            locs.append((m.group(1) or "", m.group(2).strip('"'), size(cap.group(1)) if cap else 1024 ** 2, methods))

        def nginx(path):
            for kind, pat, cap, methods in locs:
                if kind == "=" and pat == path:
                    return cap, methods
            prefix = max((l for l in locs if l[0] in ("", "^~") and path.startswith(l[1])), key=lambda l: len(l[1]), default=None)
            if not (prefix and prefix[0] == "^~"):
                for kind, pat, cap, methods in locs:
                    if kind in ("~", "~*") and re.search(pat, path, re.I if kind == "~*" else 0):
                        return cap, methods
            return prefix[2], prefix[3]

        sample = {"side": "front", "name": "deu.traineddata", "part": "a/b"}
        seen = {}

        def walk(rs):
            for r in rs:
                yield from walk(r.original_router.routes) if hasattr(r, "original_router") else (r,)   # an included router
        for r in walk(main.app.routes):
            if not getattr(r, "path", "").startswith("/api/") or not getattr(r, "methods", None):
                continue
            path = re.sub(r"\{(\w+)(:\w+)?\}", lambda m: sample.get(m.group(1), "7"), r.path)
            cap, methods = nginx(path)
            g_methods, g_cap = https_guard.rule(path)
            self.assertEqual(g_cap, cap, f"{r.path}: https_guard's most, as nginx.conf's")
            self.assertEqual(set(g_methods) if g_methods else None, methods, f"{r.path}: the methods, as nginx.conf's")
            self.assertTrue(methods is None or set(r.methods) <= methods, f"{r.path}: its own methods taken")
            for m in r.methods:
                seen[(m, r.path)] = cap
        self.assertGreater(len(seen), 200, "every route, those of the included routers too")
        files = {("PUT", "/api/profiles/{pid}/uploads/{upload_id}/files"): 4 * 1024 ** 3,
                 ("PUT", "/api/profiles/{pid}/journal/photos"): 25 * 1024 ** 2,
                 ("PUT", "/api/profiles/{pid}/insurance/{iid}/{side}"): 25 * 1024 ** 2,
                 ("POST", "/api/profiles/{pid}/insurance/read"): 25 * 1024 ** 2,
                 ("PUT", "/api/settings/install/ocr/languages/{name}"): 65 * 1024 ** 2}
        for k, most in files.items():
            self.assertEqual(seen.get(k), most, f"{k}: room for its file")
        streamed = {k[1] for k, v in seen.items() if v > 64 * 1024}
        self.assertEqual(streamed, {k[1] for k in files}, "the paths given more than 64k: those that take a file, no other")

    def test_b3b_the_https_listener_serves_every_page_nginx_names(self):
        """(#1188) Built-in HTTPS serves www/ itself: every page nginx.conf serves by name answers there too, with the
        pages' headers, /connect/return (the return address a vendor is given on such an install) and the old
        /connect.html among them; they 404'd, served only in development. Run in a server of its own, started with
        built-in HTTPS's files set and without SANGUITY_SERVE_STATIC, as the image starts it."""
        import subprocess
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = re.sub(r"#[^\n]*", "", f.read())
        named = re.search(r"location ~ \^/\(([\w|]+)\)\\\.html\$", conf).group(1).split("|")
        pages = sorted({"/"} | {f"/{n}.html" for n in named}
                       | {p for p in re.findall(r"location = (/\S*)", conf) if not p.startswith(("/api/", "/healthz", "/manifest", "/sw."))})
        self.assertTrue({"/connect/return", "/connect.html", "/share.html", "/sources.html"} <= set(pages), pages)
        data = tempfile.mkdtemp(prefix="sanguity-https-pages-")
        self.addCleanup(shutil.rmtree, data, True)
        for d in ("records", "keys", "build"):
            os.makedirs(os.path.join(data, d))
        env = {**os.environ, "SANGUITY_DATA": data, "SANGUITY_RECORDS": os.path.join(data, "records"),
               "SANGUITY_BUILD": os.path.join(data, "build"), "SANGUITY_KEY_FILE": os.path.join(data, "keys", "data_key"),
               "SANGUITY_LEGACY_WWW": os.path.join(data, "www"), "SANGUITY_WATCH_FILE": os.path.join(data, "watch", "daily.json"),
               "SANGUITY_WATCH_KEYS": os.path.join(data, "watch-keys", "keys.json")}
        env.pop("SANGUITY_SERVE_STATIC", None)
        script = (
            "import json, sys\n"
            "from server import server_settings as ss\n"
            "ss.https_files = lambda values=None: ('tls/cert.pem', 'tls/key.pem')   # built-in HTTPS on, as main.py starts\n"
            "from fastapi.testclient import TestClient\n"
            "from server import https_guard, main\n"
            "c = TestClient(https_guard.https_app(main.app), base_url='https://health.example.test')\n"
            "out = {}\n"
            "for p in json.loads(sys.argv[1]):\n"
            "    r = c.get(p)\n"
            "    out[p] = [r.status_code, r.headers.get('content-type', '').split(';')[0], r.headers.get('content-security-policy') == main.PAGE_CSP,\n"
            "              r.headers.get('referrer-policy'), r.headers.get('cache-control')]\n"
            "print(json.dumps(out))\n")
        r = subprocess.run([sys.executable, "-c", script, json.dumps(pages)], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        got = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(got, {p: [200, "text/html", True, "no-referrer", "no-store"] for p in pages})

    def test_b4_hsts_is_opt_in_and_only_built_in_https_sends_it(self):
        """(#1177, the owner's decision) HSTS is a setting beside built-in HTTPS's, off by default, its help saying it
        holds the whole host name to HTTPS, its plain-http port too. Turned on (confirmed first, said as it is), it's
        sent by the built-in HTTPS listener on every answer, its own refusals too, after the restart; never by the
        plain-http port."""
        from server import https_guard, routes_settings
        row = next(r for r in self.c.get("/api/settings/install/restart").json()["settings"] if r["name"] == "HTTPS_HSTS")
        self.assertEqual((row["group"], row["value"], row["kind"], row["choices"]), ("Built-in HTTPS", "off", "choice", {"off": "Off", "on": "On"}))
        for words in ("whole host name", "plain-http port", "doesn't undo it", "send HSTS from the proxy instead"):
            self.assertIn(words, row["help"])
        hsts = lambda c, *a: c.get(*a).headers.get("strict-transport-security")   # noqa: E731
        tls = lambda: TestClient(https_guard.https_app(main.app), base_url="https://health.example.test")   # noqa: E731
        self.assertIsNone(hsts(tls(), "/api/healthz"), "off by default")
        r = self.put({"HTTPS_HSTS": "on"}, confirm=None)
        self.assertEqual(r.status_code, 409)
        self.assertIn(routes_settings.HSTS_SAYS, r.json()["detail"]["message"])
        self.assertNotIn(routes_settings.RISKY_SAYS["Built-in HTTPS"], r.json()["detail"]["message"], "no certificate changed")
        self.assertIn("config reset HTTPS_CERT, HTTPS_HSTS", r.json()["detail"]["message"])
        self.assertEqual(self.put({"HTTPS_HSTS": "on"}).status_code, 200)
        self.assertIsNone(hsts(tls(), "/api/healthz"), "after the restart")
        restart()
        ss.promote(say=QUIET)
        try:
            c = tls()
            self.assertEqual(hsts(c, "/api/healthz"), "max-age=31536000")
            self.assertEqual(c.get("/api/share/view").status_code, 405)
            self.assertEqual(hsts(c, "/api/share/view"), "max-age=31536000", "its own refusals too")
            self.assertIsNone(hsts(TestClient(main.app, base_url="https://health.example.test"), "/api/healthz"),
                              "the plain-http port never")
        finally:
            ss.reset()
            restart()

    def test_b5_the_https_listener_drops_forwarded_headers(self):
        """(#1518) Built-in HTTPS believes no forwarded header: an X-Forwarded-Host a client sends straight to it changes
        neither the cross-site check (its Origin isn't taken as this site's) nor an address the app gives out where no
        public address is set (the sign-in provider's return)."""
        from server import https_guard
        c = TestClient(https_guard.https_app(main.app), base_url="https://health.example.test")
        self.assertEqual(c.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200)
        evil = {"X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "http", "X-Forwarded-For": "203.0.113.9"}
        r = c.get("/api/settings/install/oidc", headers=evil)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["redirect_uri"], "https://health.example.test/login.html", "the address it was reached at")
        r = c.post("/api/logout", headers={**H, **evil, "Origin": "https://evil.example"})
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Request refused (cross-site check)."))
        self.assertEqual(c.get("/api/me").status_code, 200, "still signed in")
        seen = []

        async def probe(scope, receive, send):
            seen.append({k for k, _ in scope["headers"]})
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})
        TestClient(https_guard.https_app(probe), base_url="https://health.example.test").get("/api/x", headers=evil)
        self.assertFalse(seen[0] & {b"x-forwarded-host", b"x-forwarded-proto", b"x-forwarded-for"}, seen)

    def test_b6_every_https_answer_has_nginxs_headers(self):
        """(#1587) Every built-in HTTPS answer carries the headers nginx.conf sets on the whole server: the pages' and
        an address with nothing there, and the refusals (the host guard's 400, the cross-site 403, a method's 405);
        an answer that sets its own (a font's cache, a document's framing) keeps it."""
        from server import https_guard, settings
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            conf = f.read()
        server_level = conf[conf.index("server {"):re.search(r"^\s*location ", conf, re.M).start()]
        nginx = {k.lower(): v for k, v in re.findall(r'add_header (\S+) "([^"]*)" always;', server_level)}
        self.assertEqual(set(nginx), {"cache-control", "x-robots-tag", "x-content-type-options", "referrer-policy",
                                      "x-frame-options", "content-security-policy"})
        c = TestClient(https_guard.https_app(main.app), base_url="https://health.example.test")
        has = lambda r: {k: r.headers.get(k) for k in nginx}   # noqa: E731
        # a real page, served without a header of its own (this process doesn't mount www/): nginx.conf's all the same
        from starlette.responses import FileResponse
        page = lambda scope, receive, send: FileResponse(os.path.join(ROOT, "www", "index.html"), media_type="text/html")(scope, receive, send)   # noqa: E731
        r = TestClient(https_guard.https_app(page), base_url="https://health.example.test").get("/index.html")
        self.assertEqual((r.status_code, r.headers.get("content-type", "").split(";")[0], has(r)), (200, "text/html", nginx), "a page")
        self.assertIn(b"<html", r.content)
        for what, r in (("a 404: a page's address this process doesn't serve", c.get("/index.html")), ("a 404: nothing there", c.get("/nowhere")),
                        ("cross-site", c.post("/api/logout", headers={**H, "Origin": "https://evil.example"})),
                        ("a method", c.post("/index.html", content=b"", headers=H))):
            self.assertEqual(has(r), nginx, (what, r.status_code))
        with contextlib.closing(dbm.connect()) as db:
            settings.put(db, "host.publicOrigins", ["https://health.example.test"])
        settings.forget_saved()
        try:
            r = c.get("/index.html", headers={"Host": "rebind.example.net"})
            self.assertEqual((r.status_code, has(r)), (400, nginx), "the host guard's refusal")
        finally:
            with contextlib.closing(dbm.connect()) as db:
                settings.clear(db, ["host.publicOrigins"], "install")
            settings.forget_saved()
        own = [(b"cache-control", b"public, max-age=31536000, immutable"), (b"x-frame-options", b"SAMEORIGIN"),
               (b"content-security-policy", b"default-src 'none'; frame-ancestors 'self'")]

        async def doc(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": own})
            await send({"type": "http.response.body", "body": b""})
        r = TestClient(https_guard.https_app(doc), base_url="https://health.example.test").get("/fonts/x.woff2")
        self.assertEqual([r.headers.get_list(k.decode()) for k, _ in own], [[v.decode()] for _, v in own], "its own kept, once")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

    def test_b7_built_in_https_listens_only_once_start_up_is_done(self):
        """(#1576) python -m server with built-in HTTPS on: its port doesn't listen while the app's start-up (schema
        upgrade, key and pepper, re-encryption) is still running, here held at its database step, and answers once
        it's done. Run as the image runs it, in a process of its own."""
        import signal, socket, ssl, subprocess, time
        data = tempfile.mkdtemp(prefix="sanguity-https-start-")
        self.addCleanup(shutil.rmtree, data, True)
        for d in ("records", "keys", "build", "tls"):
            os.makedirs(os.path.join(data, d))
        cert, key = make_certificate("start")
        shutil.copy(os.path.join(TMP, cert), os.path.join(data, "tls", "cert.pem"))
        shutil.copy(os.path.join(TMP, key), os.path.join(data, "tls", "key.pem"))
        port, tls_port = free_port(), free_port()
        env = {**os.environ, "SANGUITY_DATA": data, "SANGUITY_RECORDS": os.path.join(data, "records"),
               "SANGUITY_BUILD": os.path.join(data, "build"), "SANGUITY_KEY_FILE": os.path.join(data, "keys", "data_key"),
               "SANGUITY_LEGACY_WWW": os.path.join(data, "www"), "SANGUITY_WATCH_FILE": os.path.join(data, "watch", "daily.json"),
               "SANGUITY_WATCH_KEYS": os.path.join(data, "watch-keys", "keys.json"), "HOST": "127.0.0.1", "PORT": str(port),
               "HTTPS_CERT": "tls/cert.pem", "HTTPS_KEY": "tls/key.pem", "HTTPS_PORT": str(tls_port)}
        flag = os.path.join(data, "start-up")
        script = (   # the start-up's database step held until the test says go
            "import os, runpy, sys, time\n"
            "from server import db\n"
            "init, flag = db.init, sys.argv[1]\n"
            "def held():\n"
            "    open(flag + '.reached', 'w').close()\n"
            "    while not os.path.exists(flag + '.go'):\n"
            "        time.sleep(0.05)\n"
            "    init()\n"
            "db.init = held\n"
            "runpy.run_module('server', run_name='__main__', alter_sys=True)\n")
        proc = subprocess.Popen([sys.executable, "-c", script, flag], cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        self.addCleanup(stop)

        def listening():
            with contextlib.closing(socket.socket()) as s:
                s.settimeout(1)
                return s.connect_ex(("127.0.0.1", tls_port)) == 0
        until = time.monotonic() + 90
        while not os.path.exists(flag + ".reached"):
            self.assertIsNone(proc.poll(), "the server stopped before its start-up")
            self.assertLess(time.monotonic(), until, "the start-up's database step never reached")
            time.sleep(0.1)
        for _ in range(15):   # held there: nothing on the HTTPS port
            self.assertFalse(listening(), "the HTTPS port listens while the start-up is still running")
            time.sleep(0.1)
        open(flag + ".go", "w").close()
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        until = time.monotonic() + 90
        while True:
            self.assertIsNone(proc.poll(), "the server stopped")
            try:
                with socket.create_connection(("127.0.0.1", tls_port), timeout=5) as raw, ctx.wrap_socket(raw) as s:
                    s.sendall(b"GET /api/healthz HTTP/1.1\r\nHost: health.example.test\r\nConnection: close\r\n\r\n")
                    got = s.recv(64)
                    self.assertTrue(got.startswith(b"HTTP/1.1 204"), got)
                    break
            except OSError:
                self.assertLess(time.monotonic(), until, "the HTTPS port never answered once the start-up was done")
                time.sleep(0.2)
        from server import __main__ as entry
        ran, stopped = [], mock.Mock(started=False, should_exit=True)
        entry.serve_once_started(stopped, mock.Mock(run=lambda: ran.append(1)), poll=0.01).join(5)
        self.assertEqual(ran, [], "a server stopped before it started: never served over HTTPS")

    def test_b8_built_in_https_closes_an_unfinished_request_head_and_caps_connections(self):
        """(#1519) The built-in HTTPS listener, as python -m server builds it, closes a connection whose request head
        hasn't all arrived within a minute (nginx's client_header_timeout; a second here), the first request's or a
        later one's on a kept-alive connection, and caps its connections at nginx's worker_connections. A head that
        arrives in parts in time is answered, and so is a request its app takes longer than that to answer."""
        import asyncio, socket, ssl, threading, time
        from server import __main__ as entry

        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            if scope["path"] == "/slow":
                await asyncio.sleep(1.5)
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
            await send({"type": "http.response.body", "body": b"ok"})
        cert, key = make_certificate("head")
        port = free_port()
        https = entry.https_server(app, (os.path.join(TMP, cert), os.path.join(TMP, key)), port)
        with mock.patch.object(entry, "HEAD_SECONDS", 1, create=True):   # weakened: a 1 s head timeout instead of 60 s so the test runs fast; the timer logic is what is tested
            t = threading.Thread(target=https.run, daemon=True)
            t.start()
            self.addCleanup(t.join, 10)
            self.addCleanup(setattr, https, "should_exit", True)
            until = time.monotonic() + 20
            while not https.started:
                self.assertTrue(t.is_alive(), "the listener stopped")
                self.assertLess(time.monotonic(), until)
                time.sleep(0.05)
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

            def connect():
                s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=10))
                self.addCleanup(s.close)
                return s

            def closed_after(s, began):   # seconds from began until the server closed it (TimeoutError if it never does)
                try:
                    while s.recv(1024):
                        pass
                except (ConnectionError, ssl.SSLError):
                    pass
                return time.monotonic() - began

            def answer(s):
                got = b""
                while b"ok" not in got:
                    chunk = s.recv(1024)
                    self.assertTrue(chunk, got)
                    got += chunk
                return got
            began = time.monotonic()   # before the connection: its timer starts as it's made
            s = connect()
            s.sendall(b"GET / HTTP/1.1\r\nHost: health.example.test\r\n")   # no blank line: never finished
            took = closed_after(s, began)
            self.assertTrue(0.9 <= took < 3, f"an unfinished head closed after the timeout, not before ({took:.2f} s)")
            s = connect()
            began, gone = time.monotonic(), None
            try:   # a line now and then doesn't keep it open: the whole head in time, as nginx
                for part in [b"GET / HTTP/1.1\r\n", b"Host: health.example.test\r\n"] + [b"X-Pad: a\r\n"] * 10:
                    s.sendall(part)
                    time.sleep(0.3)
            except (ConnectionError, ssl.SSLError):
                gone = time.monotonic() - began
            self.assertLess(gone or 99, 2.2, "a head trickled in closed after the timeout")
            s = connect()
            time.sleep(0.8)   # a first head late in its time, so the connection's first timer would fire during the next
            s.sendall(b"GET / HTTP/1.1\r\nHost: health.example.test\r\n\r\n")
            self.assertTrue(answer(s).startswith(b"HTTP/1.1 200"))
            began = time.monotonic()
            s.sendall(b"GET / HTTP/1.1\r\n")   # kept alive, then a second head that never finishes
            took = closed_after(s, began)
            self.assertTrue(0.9 <= took < 3, f"a later head on a kept-alive connection: timed afresh ({took:.2f} s)")
            s = connect()
            s.sendall(b"GET / HTTP/1.1\r\n")
            time.sleep(0.4)
            s.sendall(b"Host: health.example.test\r\n\r\n")
            self.assertTrue(answer(s).startswith(b"HTTP/1.1 200"), "a head in parts, all in time")
            s = connect()
            s.sendall(b"GET /slow HTTP/1.1\r\nHost: health.example.test\r\n\r\n")
            self.assertTrue(answer(s).startswith(b"HTTP/1.1 200"), "the head arrived: the app may take its time")
        self.assertEqual(entry.HEAD_SECONDS, 60, "nginx's client_header_timeout")
        self.assertEqual(entry.MOST_CONNECTIONS, 1024, "docker/nginx-main.conf's worker_connections")
        with open(os.path.join(ROOT, "docker", "nginx-main.conf"), encoding="utf-8") as f:
            self.assertIn("worker_connections 1024;", f.read())

    def test_b9_built_in_https_closes_a_body_that_stops_arriving_and_aborts_a_connection_past_the_cap(self):
        """(#1640) A request body that stops arriving for a minute (nginx's client_body_timeout; a second here) is
        closed, each part that arrives restarting the wait, as nginx's, but not while the app hasn't read what came (the
        wait is then its own); and a connection past the cap (two here) is closed at once without an answer, rather
        than held for uvicorn's own 503 that carries none of the app's headers, while the connections within it are
        answered."""
        import asyncio, socket, ssl, threading, time
        from server import __main__ as entry

        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            if scope["path"] == "/later":   # the app takes its time before reading: reading paused, the wait is ours
                await asyncio.sleep(1.5)
            got = b""
            while True:   # the whole body read before answering, as the app's routes do
                message = await receive()
                got += message.get("body", b"")
                if not message.get("more_body"):
                    break
            body = b"%d" % len(got)
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"%d" % len(body))]})
            await send({"type": "http.response.body", "body": body})
        cert, key = make_certificate("body")
        port = free_port()
        # weakened: a 1 s body timeout instead of 60 s and a cap of 2 instead of 1024 so the test runs fast; the timer
        # and the count are what is tested
        with (mock.patch.object(entry, "BODY_SECONDS", 1),   # weakened: 1 s so the test reaches it quickly; server code unmocked
              mock.patch.object(entry, "MOST_CONNECTIONS", 2)):   # weakened: a cap of 2 so the test reaches it quickly
            https = entry.https_server(app, (os.path.join(TMP, cert), os.path.join(TMP, key)), port)
            t = threading.Thread(target=https.run, daemon=True)
            t.start()
            self.addCleanup(t.join, 10)
            self.addCleanup(setattr, https, "should_exit", True)
            until = time.monotonic() + 20
            while not https.started:
                self.assertTrue(t.is_alive(), "the listener stopped")
                self.assertLess(time.monotonic(), until)
                time.sleep(0.05)
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

            def connect():
                s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=10))
                self.addCleanup(s.close)
                return s

            def rest(s):   # what the server sends until it closes (TimeoutError if it never does)
                got = b""
                try:
                    while (chunk := s.recv(1024)):
                        got += chunk
                except (ConnectionError, ssl.SSLError):
                    pass
                return got

            def answer(s):
                got = b""
                while not re.search(rb"\r\n\r\n\d+$", got):
                    chunk = s.recv(1024)
                    self.assertTrue(chunk, got)
                    got += chunk
                return got
            head = b"POST /upload HTTP/1.1\r\nHost: health.example.test\r\nContent-Length: 1000\r\n\r\n"
            s = connect()
            s.sendall(head + b"x" * 10)   # then the rest never comes
            began = time.monotonic()
            got = rest(s)
            took = time.monotonic() - began
            self.assertEqual(got, b"", "closed without an answer")
            self.assertTrue(0.9 <= took < 3, f"a body that stopped arriving closed after the timeout, not before ({took:.2f} s)")
            s = connect()
            s.sendall(head)
            for _ in range(10):   # 100 bytes each 0.4 s: longer than the timeout in all, each part within it
                time.sleep(0.4)
                s.sendall(b"x" * 100)
            got = answer(s)
            self.assertTrue(got.startswith(b"HTTP/1.1 200") and got.endswith(b"\r\n\r\n1000"), got)
            s.close()
            s = connect()   # more than uvicorn buffers before pausing its reading, sent at once
            s.sendall(b"POST /later HTTP/1.1\r\nHost: health.example.test\r\nContent-Length: 200000\r\n\r\n" + b"x" * 200000)
            got = answer(s)
            self.assertTrue(got.startswith(b"HTTP/1.1 200") and got.endswith(b"\r\n\r\n200000"), got[:200])
            s.close()
            time.sleep(0.3)   # the server sees it gone
            first, second = connect(), connect()
            third = connect()   # past the cap: closed at once, its request never answered
            began = time.monotonic()
            try:
                third.sendall(b"GET / HTTP/1.1\r\nHost: health.example.test\r\n\r\n")
            except (ConnectionError, ssl.SSLError):
                pass
            self.assertEqual(rest(third), b"", "past the cap: no answer, uvicorn's 503 included")
            self.assertLess(time.monotonic() - began, 0.9, "closed at once, not after a timeout")
            for s in (first, second):   # the two within the cap are answered, not given uvicorn's 503
                s.sendall(b"GET / HTTP/1.1\r\nHost: health.example.test\r\n\r\n")
                self.assertTrue(answer(s).startswith(b"HTTP/1.1 200"), "a connection within the cap")
            first.close()
            time.sleep(0.3)
            again = connect()   # one closed: room for one more
            again.sendall(b"GET / HTTP/1.1\r\nHost: health.example.test\r\n\r\n")
            self.assertTrue(answer(again).startswith(b"HTTP/1.1 200"), "a connection once one has closed")
            self.assertEqual(https.config.limit_concurrency, entry.MOST_CONNECTIONS + 1,
                             "uvicorn's own 503 only past the cap, for requests still running after their connections closed")
        self.assertEqual(entry.BODY_SECONDS, 60, "nginx's client_body_timeout")

    def test_b9b_built_in_https_gives_a_whole_body_its_time_and_closes_once_its_past(self):
        """(request body limits) Built-in HTTPS gives a request body a time in all, however its parts arrive: a minute
        (a second here) and a second for each BODY_RATE bytes its Content-Length says, at most its route's cap
        (https_guard.rule), the cap's without a length. Past it the connection is closed without an answer; a body
        within it is answered. Once a request is answered, the rest of its body is waited for LINGER_SECONDS at most
        (nginx's lingering_time; a second here), and https_guard's 413 says Connection: close and closes it at once, as
        nginx's does. The wait between two parts (BODY_SECONDS) is left at its minute here, so only these close it."""
        import socket, ssl, threading, time
        from server import __main__ as entry, https_guard

        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            got, status = b"", 200
            if "/uploads/" in scope["path"]:   # answered before its body is read, as a refusal is
                status = 401
            else:
                while True:
                    message = await receive()
                    got += message.get("body", b"")
                    if not message.get("more_body"):
                        break
            body = b"%d" % len(got)
            await send({"type": "http.response.start", "status": status, "headers": [(b"content-length", b"%d" % len(body))]})
            await send({"type": "http.response.body", "body": body})
        cert, key = make_certificate("whole")
        port = free_port()
        with (mock.patch.object(entry, "BODY_LEAST_SECONDS", 1, create=True),   # weakened: 1 s instead of 60 so the test reaches it quickly; server code unmocked
              mock.patch.object(entry, "BODY_RATE", 1000, create=True),   # weakened: 1,000 bytes a second, so a small body's time is seconds
              mock.patch.object(entry, "LINGER_SECONDS", 1, create=True)):   # weakened: 1 s instead of 30
            https = entry.https_server(https_guard.Limits(app), (os.path.join(TMP, cert), os.path.join(TMP, key)), port)
            t = threading.Thread(target=https.run, daemon=True)
            t.start()
            self.addCleanup(t.join, 10)
            self.addCleanup(setattr, https, "should_exit", True)
            until = time.monotonic() + 20
            while not https.started:
                self.assertTrue(t.is_alive(), "the listener stopped")
                self.assertLess(time.monotonic(), until)
                time.sleep(0.05)
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

            def connect():
                s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=10))
                self.addCleanup(s.close)
                return s

            def response(s):   # one answer: its head and its body, as long as its Content-Length says
                got = b""
                while b"\r\n\r\n" not in got:
                    chunk = s.recv(4096)
                    self.assertTrue(chunk, got)
                    got += chunk
                head, _, body = got.partition(b"\r\n\r\n")
                n = int(re.search(rb"(?i)\r\ncontent-length: *(\d+)", head).group(1))
                while len(body) < n:
                    chunk = s.recv(4096)
                    self.assertTrue(chunk, got)
                    body += chunk
                return head, body

            def until_closed(s, part, every, times, began=None):
                """part sent every `every` seconds, at most `times` times, while the connection is open: the seconds
                from began (else now) until the server closed it, or None if it never did. Nothing may come back but
                its close."""
                began = time.monotonic() if began is None else began
                for _ in range(times):
                    s.settimeout(every)   # (not select: TLS's own records, a session ticket, wake it with nothing to read)
                    try:
                        left = s.recv(1024)
                    except TimeoutError:   # still open: the next part
                        left = None
                    except (ConnectionError, ssl.SSLError):
                        left = b""
                    finally:
                        s.settimeout(10)
                    if left is not None:
                        self.assertEqual(left, b"", "nothing but its close")
                        return time.monotonic() - began
                    try:
                        s.sendall(part)
                    except (ConnectionError, ssl.SSLError):
                        return time.monotonic() - began
                return None

            def post(path, length):
                return b"POST %s HTTP/1.1\r\nHost: health.example.test\r\nContent-Length: %d\r\n\r\n" % (path, length)
            s = connect()
            s.sendall(post(b"/api/x", 1000) + b"x" * 100)   # its time: 1 s and 1,000 bytes at 1,000 a second
            took = until_closed(s, b"x" * 50, 0.25, 24)   # each part in time, all of it in 4.5 s
            self.assertTrue(took is not None and 1.6 <= took < 3.5, f"closed once its whole time was past ({took})")
            s = connect()
            s.sendall(post(b"/api/x", 1000))
            for _ in range(10):
                time.sleep(0.1)
                s.sendall(b"x" * 100)
            self.assertEqual(response(s)[1], b"1000", "a body within its time is answered")
            s = connect()
            s.sendall(post(b"/api/x", 3000))   # a longer body, a longer time: 4 s
            for _ in range(10):
                time.sleep(0.25)
                s.sendall(b"x" * 300)
            self.assertEqual(response(s)[1], b"3000", "a body its length gives more time is answered")
            s = connect()   # without a length: its route's cap's time, 1 s and 1 KB at 1,000 bytes a second
            s.sendall(b"POST /api/share/view HTTP/1.1\r\nHost: health.example.test\r\nTransfer-Encoding: chunked\r\n\r\n")
            took = until_closed(s, b"1\r\nx\r\n", 0.25, 16)
            self.assertTrue(took is not None and 1.6 <= took < 3.5, f"a body without its length: its cap's time ({took})")
            s = connect()   # answered before its body: the rest is waited for a second at most, not the hours its length gives
            began = time.monotonic()   # (its answer comes at once: the second is timed from the request)
            s.sendall(b"PUT /api/profiles/1/uploads/2/files HTTP/1.1\r\nHost: health.example.test\r\n"
                      b"Content-Length: 10000000\r\n\r\n" + b"x" * 100)
            self.assertTrue(response(s)[0].startswith(b"HTTP/1.1 401"))
            took = until_closed(s, b"x" * 100, 0.2, 20, began)
            self.assertTrue(took is not None and 0.7 <= took < 2.5, f"closed a second after its answer ({took})")
            s = connect()
            s.sendall(post(b"/api/share/view", 5000) + b"x" * 100)   # past the route's 1 KB, said by its length
            head, _ = response(s)
            self.assertTrue(head.startswith(b"HTTP/1.1 413") and b"\r\nconnection: close" in head.lower(), head)
            took = until_closed(s, b"x" * 100, 0.2, 10)
            self.assertTrue(took is not None and took < 0.6, f"closed with its 413, the rest not waited for ({took})")
        self.assertEqual((entry.BODY_LEAST_SECONDS, entry.BODY_RATE, entry.LINGER_SECONDS), (60, 16 * 1024, 30),
                         "a minute, 16 KB a second (the receiver's own floor), and nginx's lingering_time")
        largest = https_guard.rule("/api/profiles/3/uploads/4/files")[1]
        self.assertGreater(entry.BODY_LEAST_SECONDS + largest / entry.BODY_RATE, largest * 8 / 256_000,
                           "the largest body, a 4 GB upload, sent at 256 kbit/s, arrives in its time")

    def test_b9c_a_body_cut_short_reaches_no_route_and_is_no_error(self):
        """(request body limits) Built-in HTTPS reads a body of 64 KB or less whole before the route runs, as nginx does:
        one cut short gets a plain 400 (sent to nobody when its client is gone) and the route never runs, so it's no
        "Exception in ASGI application", no ERROR in the log, and nothing in the diagnostic report's recent errors. A
        whole one reaches the route as it was sent. A larger body (a photo's, an upload's) reaches its route as it
        arrives, as before, and one cut short there is no error either."""
        import asyncio, socket, ssl, threading, time
        import starlette.requests
        from starlette.responses import PlainTextResponse
        from server import __main__ as entry, diagnostic, https_guard
        cert, key = make_certificate("cut")
        port = free_port()
        https = entry.https_server(https_guard.https_app(main.app), (os.path.join(TMP, cert), os.path.join(TMP, key)), port)
        t = threading.Thread(target=https.run, daemon=True)
        t.start()
        self.addCleanup(t.join, 10)
        self.addCleanup(setattr, https, "should_exit", True)
        until = time.monotonic() + 20
        while not https.started:
            self.assertTrue(t.is_alive(), "the listener stopped")
            self.assertLess(time.monotonic(), until)
            time.sleep(0.05)
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        logged, before = [], list(diagnostic.ERRORS)
        seen = logging.Handler(logging.ERROR)
        seen.emit = logged.append
        for name in ("uvicorn.error", "sanguity"):
            logging.getLogger(name).addHandler(seen)
            self.addCleanup(logging.getLogger(name).removeHandler, seen)
        for _ in range(3):   # the share link's view: its body cut short, its client gone
            s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port), timeout=10))
            s.sendall(b"POST /api/share/view HTTP/1.1\r\nHost: health.example.test\r\nX-Sanguity: 1\r\n"
                      b"Content-Type: application/json\r\nContent-Length: 100\r\n\r\n" + b'{"token":"')
            time.sleep(0.2)
            s.close()
        until = time.monotonic() + 10
        while https.server_state.connections or https.server_state.tasks:   # each one's end handled, its request's too
            self.assertLess(time.monotonic(), until)
            time.sleep(0.05)
        self.assertEqual([r.getMessage() for r in logged], [], "no Exception in ASGI application, no ERROR")
        self.assertEqual(list(diagnostic.ERRORS), before, "nothing in the diagnostic report's recent errors")

        def scope(method, path, length):
            return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https",
                    "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
                    "client": ("203.0.113.5", 50000), "server": ("health.example.test", 443),
                    "headers": [(b"host", b"health.example.test"), (b"x-sanguity", b"1"),
                                (b"content-type", b"application/json"), (b"content-length", b"%d" % length)]}

        def receiving(*parts):   # each (body, more to come), then the client gone
            left = [{"type": "http.request", "body": b, "more_body": more} for b, more in parts]

            async def receive():
                return left.pop(0) if left else {"type": "http.disconnect"}
            return receive

        def ask(app, sc, receive):
            said, raised = [], []

            async def send(msg):
                said.append(msg)
            try:
                asyncio.run(app(sc, receive, send))
            except Exception as e:   # weakened: records what uvicorn would log as "Exception in ASGI application"; the test asserts none was raised
                raised.append(type(e).__name__)
            return said, raised
        said, raised = ask(https_guard.https_app(main.app), scope("POST", "/api/share/view", 100), receiving((b'{"token":"', True)))
        self.assertEqual(raised, [], "nothing raised for uvicorn to log")
        self.assertEqual((said[0]["status"], said[1]["body"]), (400, b"The request's body didn't all arrive."), "a plain 400")
        self.assertIn((b"connection", b"close"), said[0]["headers"])
        self.assertEqual(list(diagnostic.ERRORS), before)
        ran = []

        async def route(scope, receive, send):   # reads its body as the app's routes do
            ran.append([c async for c in starlette.requests.Request(scope, receive).stream() if c])
            await PlainTextResponse("read")(scope, receive, send)
        app = https_guard.https_app(route)
        self.assertEqual(ask(app, scope("POST", "/api/share/view", 100), receiving((b'{"token":"', True)))[1], [])
        self.assertEqual(ran, [], "the route never ran")
        whole = b'{"token":"' + b"z" * 43 + b'"}'
        said, raised = ask(app, scope("POST", "/api/share/view", len(whole)), receiving((whole[:9], True), (whole[9:], False)))
        self.assertEqual((said[0]["status"], raised, ran), (200, [], [[whole]]), "a whole body reaches it as it was sent")
        ran.clear()
        photo = scope("PUT", "/api/profiles/1/journal/photos", 200_000)   # past 64 KB: its route reads it as it arrives
        said, raised = ask(app, photo, receiving((b"a" * 100_000, True), (b"b" * 100_000, False)))
        self.assertEqual((said[0]["status"], raised, ran), (200, [], [[b"a" * 100_000, b"b" * 100_000]]))
        ran.clear()
        said, raised = ask(app, photo, receiving((b"a" * 100_000, True)))
        self.assertEqual((said, raised, ran), ([], [], []), "cut short there: nothing to answer, nothing raised")
        self.assertEqual(https_guard.WHOLE, 64 * 1024, "nginx's client_body_buffer_size on /api/: a body kept in memory")

    def test_b9d_built_in_https_gives_sending_an_answer_a_time_of_its_own(self):
        """(request body limits) Built-in HTTPS gives sending an answer a time of its own, as nginx's send_timeout: a
        connection whose answer waits SEND_SECONDS (a minute; a second here) with its client taking none of it is
        closed, with nothing logged as an error; one whose client keeps taking some is sent it whole, however long
        the whole takes, and however long one part of it (a megabyte, as an export's) takes."""
        import socket, ssl, threading, time
        from server import __main__ as entry
        big, steady, part = 64 * 1024 * 1024, 4 * 1024 * 1024, b"x" * (1024 * 1024)

        async def app(scope, receive, send):   # a large answer, as a big file or an export is
            if scope["type"] != "http":
                return
            size = big if scope["path"] == "/big" else steady
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"%d" % size)]})
            for at in range(0, size, len(part)):
                await send({"type": "http.response.body", "body": part, "more_body": at + len(part) < size})
        cert, key = make_certificate("send")
        listening = socket.socket()   # (each connection's own send buffer as a slow client's: small, so what it takes shows
        self.addCleanup(listening.close)   # within the second here, not only once a third of loopback's megabytes is free)
        listening.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 * 1024)
        listening.bind(("127.0.0.1", 0))
        listening.listen(16)
        port = listening.getsockname()[1]
        logged = []
        seen = logging.Handler(logging.ERROR)
        seen.emit = logged.append
        with mock.patch.object(entry, "SEND_SECONDS", 1, create=True):   # weakened: 1 s instead of 60 so the test reaches it quickly; server code unmocked
            https = entry.https_server(app, (os.path.join(TMP, cert), os.path.join(TMP, key)), port)
            logging.getLogger("uvicorn.error").addHandler(seen)
            self.addCleanup(logging.getLogger("uvicorn.error").removeHandler, seen)
            t = threading.Thread(target=https.run, kwargs={"sockets": [listening]}, daemon=True)
            t.start()
            self.addCleanup(t.join, 10)
            self.addCleanup(setattr, https, "should_exit", True)
            until = time.monotonic() + 20
            while not https.started:
                self.assertTrue(t.is_alive(), "the listener stopped")
                self.assertLess(time.monotonic(), until)
                time.sleep(0.05)
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

            def connect():
                raw = socket.socket()
                raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 16 * 1024)   # takes little before it's full
                raw.settimeout(10)
                raw.connect(("127.0.0.1", port))
                s = ctx.wrap_socket(raw)
                self.addCleanup(s.close)
                return s

            def read_all(s, every=0.0):   # (bytes until the server closed it, whether it did)
                got = 0
                try:
                    while (chunk := s.recv(256 * 1024)):
                        got += len(chunk)
                        time.sleep(every)
                except (ConnectionError, ssl.SSLError):
                    return got, True
                except TimeoutError:
                    return got, False
                return got, True
            s = connect()
            s.sendall(b"GET /big HTTP/1.1\r\nHost: health.example.test\r\nConnection: close\r\n\r\n")
            time.sleep(3)   # takes none of it: the server's buffers fill, and its time runs out
            got, closed = read_all(s)
            self.assertTrue(closed and got < big, f"closed with the answer unsent ({got:,} of {big:,} bytes)")
            s = connect()
            s.sendall(b"GET /steady HTTP/1.1\r\nHost: health.example.test\r\nConnection: close\r\n\r\n")
            began = time.monotonic()
            got, closed = read_all(s, every=0.025)   # a TLS record at a time, about 600 KB a second: a part in 1.7 s
            self.assertTrue(closed and got > steady, f"a client that keeps taking some gets it whole ({got:,} bytes)")
            self.assertGreater(time.monotonic() - began, 3, "longer in all than the time to send on")
        self.assertEqual([r.getMessage() for r in logged], [], "nothing logged as an error")
        self.assertEqual(entry.SEND_SECONDS, 60, "nginx's send_timeout")

    def test_b9e_a_closing_connection_whose_answer_isnt_taken_is_closed_in_its_send_time(self):
        """(request body limits) A connection closing with some of its answer still unsent, too little of it to pause
        the app's writing (an answer whose end is left over once the client's and the server's buffers are full), as
        it's answered with Connection: close or once its keep-alive runs out: its send time holds while it closes, so
        a client that never takes it doesn't keep it open, nor counted against the most connections; nor does one
        that takes some as it closes, until writing would resume, then stops. On a plain
        listener using HeadInTime (as the sharing port's, with its own TLS off) and on built-in HTTPS alike, for a
        sweep of answer sizes, so some end in that leftover however large the buffers are. On built-in HTTPS one whose
        answer was all sent may still wait for TLS's own close, which asyncio ends in 30 seconds (as before)."""
        import socket, ssl, threading, time
        import uvicorn
        from server import __main__ as entry
        part = b"x" * (8 * 1024)

        async def app(scope, receive, send):   # an answer of the size its path says, in parts; /whole, in one
            if scope["type"] != "http":
                return
            size = 256 * 1024 if scope["path"] == "/whole" else int(scope["path"].strip("/"))
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"%d" % size)]})
            if scope["path"] == "/whole":
                return await send({"type": "http.response.body", "body": b"x" * size})
            for at in range(0, size, len(part)):
                await send({"type": "http.response.body", "body": part[:size - at], "more_body": at + len(part) < size})
        cert, key = make_certificate("closing")
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        logged = []
        seen = logging.Handler(logging.ERROR)
        seen.emit = logged.append
        logging.getLogger("uvicorn.error").addHandler(seen)
        self.addCleanup(logging.getLogger("uvicorn.error").removeHandler, seen)
        sizes = range(16 * 1024, 512 * 1024 + 1, 8 * 1024)
        with mock.patch.object(entry, "SEND_SECONDS", 1, create=True):   # weakened: 1 s instead of 60 so the test reaches it quickly; server code unmocked
            for name, server, tls in (
                    ("a plain listener", uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, http=entry.HeadInTime,
                                                                       lifespan="off", access_log=False)), False),
                    ("built-in HTTPS", entry.https_server(app, (os.path.join(TMP, cert), os.path.join(TMP, key)), 0), True)):
                listening = socket.socket()
                self.addCleanup(listening.close)
                listening.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 16 * 1024)   # each connection's own: small, so the sweep is short
                listening.bind(("127.0.0.1", 0))
                listening.listen(256)
                port = listening.getsockname()[1]
                t = threading.Thread(target=server.run, kwargs={"sockets": [listening]}, daemon=True)
                t.start()
                self.addCleanup(t.join, 10)
                self.addCleanup(setattr, server, "should_exit", True)
                until = time.monotonic() + 20
                while not server.started:
                    self.assertTrue(t.is_alive(), "the listener stopped")
                    self.assertLess(time.monotonic(), until)
                    time.sleep(0.05)
                if not tls:   # an answer written in one part (as an export's megabyte), so it closes with writing paused
                    raw = socket.socket()
                    raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024)
                    raw.settimeout(10)
                    raw.connect(("127.0.0.1", port))
                    self.addCleanup(raw.close)
                    raw.sendall(b"GET /whole HTTP/1.1\r\nHost: health.example.test\r\nConnection: close\r\n\r\n")
                    until = time.monotonic() + 10
                    while not (open_ := list(server.server_state.connections)) or not open_[0].transport.is_closing():
                        self.assertLess(time.monotonic(), until)
                        time.sleep(0.01)
                    p = open_[0]
                    self.assertTrue(p.flow.write_paused, "it closes with writing paused")
                    while p.flow.write_paused:   # its client takes some, until writing would resume, then no more
                        self.assertTrue(raw.recv(4096))
                        time.sleep(0.002)
                    self.assertNotEqual(p.unsent(), (0, 0), "some of it is still unsent")
                    began = time.monotonic()
                    while p in server.server_state.connections and time.monotonic() - began < 10:
                        time.sleep(0.05)
                    self.assertNotIn(p, server.server_state.connections, f"{name}: what's left is timed as it closes")
                for size in sizes:
                    for close in (b"Connection: close\r\n", b""):   # closed once answered, or once its keep-alive runs out
                        raw = socket.socket()
                        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024)   # takes little, and never reads
                        raw.settimeout(10)
                        raw.connect(("127.0.0.1", port))
                        c = ctx.wrap_socket(raw) if tls else raw
                        self.addCleanup(c.close)
                        c.sendall(b"GET /%d HTTP/1.1\r\nHost: health.example.test\r\n%s\r\n" % (size, close))

                def held(p, tls=tls):   # open past its send time: on built-in HTTPS, unless its answer is all sent and
                    shutdown = getattr(p.transport, "_ssl_protocol", None)   # only TLS's close waits, on asyncio's own time
                    return not (tls and p.transport.is_closing() and p.unsent() == (0, 0)
                                and getattr(shutdown, "_shutdown_timeout_handle", None) is not None)
                began, most_left = time.monotonic(), 0
                while any(held(p) for p in list(server.server_state.connections)) and time.monotonic() - began < 15:
                    most_left = max(most_left, sum(1 for p in list(server.server_state.connections) if p.transport.is_closing()
                                                   and p.unsent() != (0, 0) and not p.flow.write_paused))
                    time.sleep(0.05)
                self.assertGreater(most_left, 0, f"{name}: some answers' ends are left unsent as their connections close")
                self.assertEqual([p.unsent() for p in list(server.server_state.connections) if held(p)], [],
                                 f"{name}: each closed within its keep-alive and its send time, its client taking none of it")
        self.assertEqual([r.getMessage() for r in logged], [], "nothing logged as an error")

    def test_c_the_log_level_help_says_the_security_lines_name_accounts(self):   # #1594
        from server import server_settings as ss
        h = ss.DEFS["LOG_LEVEL"].help
        self.assertIn("username", h)
        self.assertNotRegex(h, r"a name, a value typed in")

    def test_c_no_record_text_at_trace(self):
        """At the log level Trace, the app's log has each request's route and status, but never a record's text, a
        profile's name, a value typed in or a password."""
        from server import profiles as prof
        out = io.StringIO()
        h = logging.StreamHandler(out)
        lg = logging.getLogger("sanguity")
        lg.addHandler(h)
        main.set_log_level("trace")
        try:
            db = dbm.connect()
            uid = db.execute("SELECT id FROM users WHERE username='ada'").fetchone()[0]
            pid = prof.create_profile(db, "Wren Quillfeather (fictional)", owner_id=uid)
            db.close()
            secret = "Marmalade-coloured rash on the left elbow"
            r = self.c.post(f"/api/profiles/{pid}/journal", json={"kind": "symptom", "t": "2026-11-20", "title": secret,
                                                                   "severity": 3, "note": "Quillfeather note text"}, headers=H)
            self.assertEqual(r.status_code, 201, r.text)
            self.assertEqual(self.c.get(f"/api/profiles/{pid}/journal").status_code, 200)
            self.c.get("/api/directory", params={"q": "Marmalade elbow"})
            self.c.post(f"/api/profiles/{pid}/documents/search", json={"q": "Marmalade elbow"}, headers=H)
            self.c.post("/api/login", json={"username": "ada", "password": "a wrong passphrase Quillfeather"}, headers=H)
        finally:
            main.set_log_level("info")
            lg.removeHandler(h)
        text = out.getvalue()
        self.assertIn("request POST /api/profiles/{pid}/journal 201", text)
        self.assertIn("fields=q", text, "the names of the query's fields at Trace")
        for word in ("Marmalade", "elbow", "Quillfeather", "Wren", "wrong passphrase"):
            self.assertNotIn(word, text)

    def test_c2_a_query_field_name_cant_forge_a_log_line(self):
        """(#1578) At Trace, each query field's name is written escaped: one holding a line break (any caller can send
        one, signed in or not) stays on its request's line and can't start a line of its own."""
        out = io.StringIO()
        h = logging.StreamHandler(out)
        lg = logging.getLogger("sanguity")
        lg.addHandler(h)
        main.set_log_level("trace")
        try:
            TestClient(main.app).get("/api/healthz", params={"a\r\nsecurity {\"event\":\"forged\"}": "1", " b": "2"})
        finally:
            main.set_log_level("info")
            lg.removeHandler(h)
        lines = [ln for ln in out.getvalue().splitlines() if "/api/healthz" in ln or "forged" in ln]
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertIn("fields=a\\r\\nsecurity {\"event\":\"forged\"},\\u2028b", lines[0])

    def test_d_the_proxy_password_is_write_only_and_kept_for_its_proxy(self):
        from server import outside
        self.assertEqual(self.c.put("/api/outside/proxy-password", json={"value": "lantern"}, headers=H).status_code, 409,
                         "no proxy yet")
        self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080", "OUTBOUND_PROXY_USER": "sg"}).status_code, 200)
        r = self.c.put("/api/outside/proxy-password", json={"value": "harbour lantern"}, headers=H)
        self.assertEqual(r.json(), {"source": "install"})
        st = self.c.get("/api/settings/install/restart").json()
        self.assertEqual(st["proxy_password"]["source"], "install")
        self.assertNotIn("harbour lantern", json.dumps(st))
        self.assertIsNone(outside.proxy(), "none in force until the restart")
        restart()
        ss.promote(say=QUIET)
        p = outside.proxy()
        self.assertEqual((p.scheme, p.host, p.port, p.user, p.password), ("socks5", "proxy.lan", 1080, "sg", "harbour lantern"))
        with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "from the environment"}):
            self.assertEqual(outside.proxy().password, "from the environment", "managed by the environment, opt-in")
            self.assertEqual(self.c.put("/api/outside/proxy-password", json={"value": "x"}, headers=H).status_code, 409)
        self.assertEqual(self.put({"OUTBOUND_PROXY": "http://other.lan:3128"}).status_code, 200)
        restart()
        self.assertEqual(outside.proxy().password, "", "never sent to another proxy")
        ss.reset()

    def test_d_the_environments_proxy_password_goes_to_the_first_proxy_alone(self):   # #1553
        """OUTBOUND_PROXY_PASSWORD is kept for the proxy it was first sent to: another proxy gets none, said on the page,
        until the environment's password is changed, when the next proxy it goes to is the one it's kept for."""
        from server import outside
        db = dbm.connect()
        dbm.meta_set(db, "outside.proxy_password_env", None)
        try:
            self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080", "OUTBOUND_PROXY_USER": "sg"}).status_code, 200)
            restart()
            ss.promote(say=QUIET)
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "from the environment"}):
                self.assertEqual(outside.proxy().password, "from the environment")
                self.assertEqual(self.put({"OUTBOUND_PROXY": "http://other.lan:3128"}).status_code, 200)
                pw = self.c.get("/api/settings/install/restart").json()["proxy_password"]
                self.assertEqual((pw["source"], pw["elsewhere"]), ("environment", True), "said before the restart")
                restart()
                ss.promote(say=QUIET)
                self.assertEqual(outside.proxy().password, "", "never sent to another proxy")
                self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080"}).status_code, 200)
                restart()
                ss.promote(say=QUIET)
                self.assertEqual(outside.proxy().password, "from the environment", "its own proxy again")
                self.assertFalse(self.c.get("/api/settings/install/restart").json()["proxy_password"]["elsewhere"])
                self.assertEqual(self.put({"OUTBOUND_PROXY": "http://other.lan:3128"}).status_code, 200)
                restart()
                ss.promote(say=QUIET)
                self.assertEqual(outside.proxy().password, "")
            # the binding follows the proxy, not the value (the lead's ruling): a changed password isn't sent to the
            # proxy an admin set either, until the server's command line binds it again to the one in force
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "a new one"}):   # changed there after the move
                self.assertEqual(outside.proxy().password, "", "a new password: still bound to the first proxy")
                from server import manage
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    manage.run(["secrets-rebind"])
                self.assertIn("OUTBOUND_PROXY_PASSWORD", out.getvalue())
                self.assertIn("socks5://proxy.lan:1080", out.getvalue(), "says what it cleared")
                self.assertEqual(outside.proxy().password, "a new one", "bound to the one in force")
                self.assertFalse(self.c.get("/api/settings/install/restart").json()["proxy_password"]["elsewhere"])
        finally:
            dbm.meta_set(db, "outside.proxy_password_env", None)
            db.close()
            ss.reset()

    def test_d_the_environments_proxy_password_is_kept_for_the_proxy_in_force_when_its_changed(self):   # #1553
        """Changing the proxy before the environment's password was ever sent (an install just upgraded): it's kept for
        the proxy in force then, not for the one an admin points it at."""
        from server import outside
        db = dbm.connect()
        dbm.meta_set(db, "outside.proxy_password_env", None)
        try:
            self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080", "OUTBOUND_PROXY_USER": "sg"}).status_code, 200)
            restart()
            ss.promote(say=QUIET)
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "never sent yet"}):
                self.assertEqual(self.put({"OUTBOUND_PROXY": "http://other.lan:3128"}).status_code, 200)
                self.assertTrue(self.c.get("/api/settings/install/restart").json()["proxy_password"]["elsewhere"])
                restart()
                ss.promote(say=QUIET)
                self.assertEqual(outside.proxy().password, "", "not for the new proxy")
        finally:
            dbm.meta_set(db, "outside.proxy_password_env", None)
            db.close()
            ss.reset()

    def test_d_the_environments_proxy_password_first_bound_beside_a_write_and_unreadable(self):   # #1553
        """Its first use from an outbound connection made while another connection holds the write lock doesn't wait
        on it or fail ("database is locked"); a binding the keys can't open is said once in the log and the password
        sent nowhere, the binding left as it is."""
        import base64, time as tm
        from server import crypto, outside
        db = dbm.connect()
        dbm.meta_set(db, "outside.proxy_password_env", None)
        try:
            self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080", "OUTBOUND_PROXY_USER": "sg"}).status_code, 200)
            restart()
            ss.promote(say=QUIET)
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "from the environment"}):
                holder = dbm.connect()
                try:
                    with dbm.transaction(holder):
                        t = tm.monotonic()
                        self.assertEqual(outside.proxy().password, "from the environment")
                        self.assertLess(tm.monotonic() - t, 3, "didn't wait on the other connection's write")
                finally:
                    holder.close()
                bad = crypto.FIELD + base64.b64encode(b"\0\0\0\0" + b"x" * 40).decode()
                dbm.meta_set(db, "outside.proxy_password_env", bad)
                with self.assertLogs("sanguity.outside", "WARNING") as logs:
                    self.assertEqual(outside.proxy().password, "")
                    self.assertEqual(outside.proxy().password, "")
                self.assertEqual(len(logs.output), 1, "said once")
                self.assertNotIn("from the environment", logs.output[0])
                self.assertEqual(dbm.meta_get(db, "outside.proxy_password_env"), bad, "not bound again unasked")
        finally:
            dbm.meta_set(db, "outside.proxy_password_env", None)
            db.close()
            ss.reset()

    def test_d_an_admins_proxy_change_is_refused_when_the_binding_cant_be_written(self):   # #1553
        """keep_env_password, on the admin's own request, binds the proxy in force before the change; a write it can't
        make (the database locked) refuses the change, never skipped: else the next proxy would be the first it went to."""
        import sqlite3
        from server import outside
        db = dbm.connect()
        dbm.meta_set(db, "outside.proxy_password_env", None)
        try:
            self.assertEqual(self.put({"OUTBOUND_PROXY": "socks5://proxy.lan:1080", "OUTBOUND_PROXY_USER": "sg"}).status_code, 200)
            restart()
            ss.promote(say=QUIET)
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_PASSWORD": "from the environment"}):
                holder, mine = dbm.connect(), dbm.connect()
                try:
                    mine.execute("PRAGMA busy_timeout=0")
                    with dbm.transaction(holder):
                        with self.assertRaises(sqlite3.OperationalError):
                            outside.keep_env_password(mine)
                finally:
                    holder.close()
                    mine.close()
                self.assertIsNone(dbm.meta_get(db, "outside.proxy_password_env"))
                real = dbm.meta_set

                def locked(con, k, v):
                    if k == "outside.proxy_password_env":
                        raise sqlite3.OperationalError("database is locked")
                    return real(con, k, v)

                with mock.patch.object(outside.dbm, "meta_set", locked), self.assertRaises(sqlite3.OperationalError):
                    self.put({"OUTBOUND_PROXY": "http://other.lan:3128"})
                self.assertEqual(ss.next_values().get("OUTBOUND_PROXY"), "socks5://proxy.lan:1080", "nothing saved")
                self.assertIsNone(dbm.meta_get(db, "outside.proxy_password_env"))
                self.assertEqual(outside.proxy().password, "from the environment", "bound to the one in force at its use")
        finally:
            dbm.meta_set(db, "outside.proxy_password_env", None)
            db.close()
            ss.reset()

    def test_e_the_proxy_password_through_a_key_rotation(self):
        """(#1177) A key rotation reseals the proxy's password with the new key, so it's read once the old one is
        removed; one sealed with a key no longer there reads as none saved (said in the log), never an error."""
        from server import atrest, crypto, outside
        db = dbm.connect()
        try:
            outside.set_proxy_password(db, "harbour lantern", "socks5://proxy.lan:1080")
            before = dbm.meta_get(db, outside.PROXY_PASSWORD_META)
            crypto.add_key(config.KEY_FILE)
            crypto.keyring.reset()
            atrest.seal_everything(db)
            self.assertFalse(crypto.field_needs_resealing(dbm.meta_get(db, outside.PROXY_PASSWORD_META)), "resealed")
            with open(config.KEY_FILE, encoding="ascii") as f:
                lines = f.read().splitlines()
            keys = [l for l in lines if l.strip() and not l.startswith("#")]
            with open(config.KEY_FILE, "w", encoding="ascii") as f:   # the old key removed
                f.write("\n".join([l for l in lines if l.startswith("#")] + keys[:1]) + "\n")
            crypto.keyring.reset()
            outside._password.clear()
            self.assertEqual(outside._saved_password(db, "socks5://proxy.lan:1080"), "harbour lantern")
            dbm.meta_set(db, outside.PROXY_PASSWORD_META, before)   # one sealed with the removed key
            outside._password.clear()
            with self.assertLogs("sanguity.outside", "WARNING"):
                self.assertIsNone(outside._saved_password(db, "socks5://proxy.lan:1080"))
            self.assertIsNone(outside.proxy_password_source(db, "socks5://proxy.lan:1080"))
        finally:
            dbm.meta_set(db, outside.PROXY_PASSWORD_META, None)
            outside._password.clear()
            db.close()

    def test_outbound_proxy_words_name_no_connected_sources(self):   # #1442
        from server import routes_settings
        for text in (ss.DEFS["OUTBOUND_PROXY"].help, routes_settings.RISKY_SAYS["Outbound proxy"]):
            self.assertNotIn("connected source", text.lower())
            self.assertIn("Health Links", text)


class NotesRepeatNoValue(unittest.TestCase):
    """A note about a setting that wasn't taken names it and says why. For an address, a name, a key or any other text
    it repeats nothing of the value, in the log, the file, the database or the settings page; for a number or a choice it
    does, as before. Made-up values."""

    SECRET = "lantern"
    USERINFO = "https://ann%40home:lantern@share.example.test"
    RESTARTS = {"OUTBOUND_PROXY": "http://ann:lantern@proxy.example.test:3128", "OUTBOUND_PROXY_USER": "ann:lantern",
                "SHARING_ADDRESS": USERINFO, "HTTPS_KEY": "lantern " * 60, "HTTPS_CERT": "lantern " * 60,
                "URL_BASE": "https://ann:lantern@host.example.test", "OUTBOUND_PROXY_BYPASS": "ann:lantern@proxy",
                "FORWARDED_ALLOW_IPS": "ann:lantern@proxy, 10.0.0.1", "RECEIVER_TRUSTED_PROXIES": "ann:lantern@proxy",
                "SHARING_TRUSTED_PROXIES": "ann:lantern@proxy"}
    INSTALLS = {"PUBLIC_ORIGINS": "https://ann:lantern@health.example.test",
                "WATCH_UPLOAD_URL": "https://ann:lantern@health.example.test/ingest"}

    @classmethod
    def setUpClass(cls):
        cls.c = signed_in()

    def setUp(self):
        db = dbm.connect()
        mark = dbm.meta_get(db, settings_import.MARK)
        had = settings.stored(db, "install")

        def back():
            settings.clear(db, [k for k in settings.stored(db, "install") if k not in had], "install")
            for k, v in had.items():
                settings.put(db, k, v)
            dbm.meta_set(db, settings_import.MARK, mark)
            settings.forget_saved()
            with contextlib.suppress(FileNotFoundError):
                os.unlink(ss.path())
            ss.forget()
            db.close()
        self.addCleanup(back)
        self.db = db
        dbm.meta_set(db, settings_import.MARK, None)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(ss.path())
        ss.forget()

    def start(self):
        said = []
        ss.forget()
        ss.start(say=said.append)
        settings_import.take(self.db, say=said.append)
        return said

    def everywhere(self, said):
        with open(ss.path(), encoding="utf-8") as f:
            kept = f.read()
        page = self.c.get("/api/settings/install")
        self.assertEqual(page.status_code, 200, page.text)
        return {"log": "\n".join(said), "file": kept, "database": dbm.meta_get(self.db, settings_import.MARK),
                "page": page.text,
                "activity": str([dict(r) for r in self.db.execute("SELECT * FROM activity WHERE action='settings.install'")])}

    def test_a_new_note_repeats_nothing_of_the_value(self):
        with mock.patch.dict(os.environ, {**self.RESTARTS, **self.INSTALLS}):
            first = self.start()
            again = self.start()
            for where, text in (*self.everywhere(first).items(), ("the next start's log", "\n".join(again))):
                with self.subTest(where):
                    self.assertNotIn(self.SECRET, text)
        for name in (*self.RESTARTS, *self.INSTALLS):
            with self.subTest(name):
                self.assertTrue(any(f"{name} in the environment couldn't be taken in as it's set" in s for s in again), again)
        notes = {n["name"]: n.get("note", "") for n in self.c.get("/api/settings/install").json()["taken"]["names"]}
        self.assertTrue(notes["OUTBOUND_PROXY"].startswith("not taken: it isn't a value it takes"), notes)
        self.assertTrue(notes["WATCH_UPLOAD_URL"].endswith("so what it had stays"), notes)
        self.assertIn("10.0.0.1 is used", notes["FORWARDED_ALLOW_IPS"])

    def test_a_number_or_a_choice_is_still_repeated(self):
        with mock.patch.dict(os.environ, {"SHARING_PORT": "80", "SHL_TIMEOUT": "forty", "COOKIE_SECURE": "sometimes",
                                          "TZ": "Mars/Olympus_Mons"}):
            said = "\n".join(self.start())
        for value in ("'80'", "'forty'", "'sometimes'", "'Mars/Olympus_Mons'"):
            self.assertIn(value, said)

    def old(self, name):
        return f"not taken: 'ann:lantern@{name.lower()}' isn't a value it takes, so what it had stays"

    def old_file(self, names=("OUTBOUND_PROXY_USER", "SHL_TIMEOUT")):
        ss.write_doc({"good": {}, "taken": {"at": 1000, "names": [], "seen": {},
                                            "adjusted": {n: self.old(n) for n in names}}})
        ss.forget()

    def test_an_old_note_in_the_file_is_reworded_at_start(self):
        for start in (lambda say: ss.start(say=say), lambda say: ss.take_late(say=say)):
            self.old_file()
            said = []
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_USER": "ann:lantern"}):
                start(said.append)
            with open(ss.path(), encoding="utf-8") as f:
                taken = json.load(f)["taken"]
            self.assertNotIn(self.SECRET, "\n".join(said) + taken["adjusted"]["OUTBOUND_PROXY_USER"])
            self.assertEqual(taken["adjusted"]["SHL_TIMEOUT"], self.old("SHL_TIMEOUT"), "a number's stays")
            self.assertEqual((taken["at"], taken["names"], taken["seen"]), (1000, [], {}))
            self.assertNotIn(self.SECRET, ss.taken()["adjusted"]["OUTBOUND_PROXY_USER"])

    def test_an_old_note_in_the_database_is_reworded_at_start(self):
        # judged by the setting: this one's text looks like nothing in particular
        notes = {"PUBLIC_ORIGINS": "https://a.example.test is used: lantern", "OUTBOUND_PROXY": self.old("OUTBOUND_PROXY"),
                 "SESSION_DAYS": self.old("SESSION_DAYS")}
        for shown in (True, False):
            record = {"at": 1000, "names": ["SHL_TIMEOUT"], "shown": shown, "adjusted": notes, "seen": {"TZ": "abc"}}
            dbm.meta_set(self.db, settings_import.MARK, json.dumps(record))
            if not shown:   # (a database restored while the app runs: the page shows none of it before a start either)
                page = self.c.get("/api/settings/install").text
                self.assertNotIn("lantern@outbound", page)
                self.assertNotIn("is used: lantern", page)
            said = []
            with mock.patch.dict(os.environ, {"OUTBOUND_PROXY": "ann:lantern"}):
                settings_import.take(self.db, say=said.append)
            m = json.loads(dbm.meta_get(self.db, settings_import.MARK))
            self.assertNotIn(self.SECRET, "\n".join(said) + m["adjusted"]["PUBLIC_ORIGINS"] + m["adjusted"]["OUTBOUND_PROXY"])
            self.assertEqual(m["adjusted"]["SESSION_DAYS"], notes["SESSION_DAYS"], "a number's stays")
            self.assertEqual(m["adjusted"]["OUTBOUND_PROXY"], "check the value in use")
            self.assertEqual({k: m[k] for k in ("at", "names", "shown", "seen")},
                             {k: record[k] for k in ("at", "names", "shown", "seen")})

    def old_record(self, shown=False):
        return {"at": 1000, "names": [], "shown": shown, "seen": {},
                "adjusted": {"OUTBOUND_PROXY_USER": self.old("OUTBOUND_PROXY_USER")}}

    def test_an_old_note_in_a_file_that_cannot_be_written(self):
        self.old_file(["OUTBOUND_PROXY_USER"])
        refused = mock.patch.object(ss, "write_doc", side_effect=PermissionError)   # weakened: a folder that can't be written
        with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_USER": "ann:lantern"}), refused:
            said = self.start()   # (no record in the database yet: it is made from the file's)
        self.assertNotIn(self.SECRET, "\n".join(said) + dbm.meta_get(self.db, settings_import.MARK))
        lines = [s for s in said if "couldn't write" in s]
        self.assertEqual(len(lines), 1, said)
        self.assertNotIn("this time only", lines[0])

    def test_one_line_for_a_file_that_cannot_be_written_with_new_values_waiting(self):
        self.old_file()
        doc = ss.read_doc()[0]
        ss.write_doc({**doc, "pending": {"SHL_TIMEOUT": 40}})
        said = []
        with mock.patch.object(ss, "write_doc", side_effect=PermissionError):   # weakened: a folder that can't be written
            ss.forget()
            ss.start(say=said.append)
        self.assertEqual(len([s for s in said if "couldn't write" in s]), 1, said)

    def test_marking_the_notes_read_keeps_no_old_one(self):
        dbm.meta_set(self.db, settings_import.MARK, json.dumps(self.old_record()))
        with dbm.transaction(self.db):
            settings_import.seen(self.db)
        m = json.loads(dbm.meta_get(self.db, settings_import.MARK))
        self.assertTrue(m["shown"])
        self.assertNotIn(self.SECRET, m["adjusted"]["OUTBOUND_PROXY_USER"])

    def test_a_database_that_cannot_be_written_stops_no_start(self):
        dbm.meta_set(self.db, settings_import.MARK, json.dumps(self.old_record()))
        said = []
        locked = mock.patch.object(dbm, "meta_set", side_effect=sqlite3.OperationalError)   # weakened: a database in use
        with mock.patch.dict(os.environ, {"OUTBOUND_PROXY_USER": "ann:lantern"}), locked:
            self.assertEqual(settings_import.take(self.db, say=said.append), [])
        self.assertTrue(any("OperationalError" in s for s in said), said)
        self.assertNotIn(self.SECRET, "\n".join(said))

    def test_notes_marked_read_while_they_are_reworded_stay_read(self):
        dbm.meta_set(self.db, settings_import.MARK, json.dumps(self.old_record()))
        read, calls = settings_import._mark, []

        def then_read_elsewhere(db):
            m = read(db)
            if not calls:
                dbm.meta_set(db, settings_import.MARK, json.dumps(self.old_record(shown=True)))
            calls.append(1)
            return m
        with mock.patch.object(settings_import, "_mark", then_read_elsewhere):   # weakened: another request's write in between
            settings_import.take(self.db, say=QUIET)
        m = json.loads(dbm.meta_get(self.db, settings_import.MARK))
        self.assertTrue(m["shown"])
        self.assertNotIn(self.SECRET, m["adjusted"]["OUTBOUND_PROXY_USER"])

    def test_a_file_variable_is_repeated_only_where_it_is_a_whole_path(self):
        missing = os.path.join(TMP, "no-such-secret")
        for value, repeated in (("lantern", False), ("https://ann:lantern@id.example.test", False), (missing, True)):
            config._managed_warned.clear()
            out = io.StringIO()
            with mock.patch.dict(os.environ, {"NOTIFY_TOKEN_FILE": value}), contextlib.redirect_stdout(out):
                self.assertIsNone(config.managed("NOTIFY_TOKEN"))
            with self.subTest(value):
                self.assertIn("NOTIFY_TOKEN_FILE", out.getvalue())
                self.assertEqual(value in out.getvalue(), repeated, out.getvalue())
                self.assertEqual("names something other than a whole path, which" in out.getvalue(), not repeated)
        config._managed_warned.clear()


def tearDownModule():
    shutil.rmtree(TMP, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
