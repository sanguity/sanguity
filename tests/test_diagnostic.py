#!/usr/bin/env python3
"""The diagnostic report (server/diagnostic.py, issue #1118): a report built only from typed fields (bools, whole
numbers, versions, days, sizes, quarters and words from fixed lists), checked before it leaves the server, so nothing
typed in by a person, no name, address, path or host can reach it. check() refuses anything else and names only the
section and field, never the value. Fictional data only.

  python3 tests/test_diagnostic.py
"""
import base64, contextlib, glob, importlib.util, json, logging, os, re, shutil, subprocess, sys, tempfile, threading, time, traceback, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-diagnostic-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from server import main   # noqa: E402,F401  (first: the route modules import it)
from server import (accounts, clock, crypto, db as dbm, diagnostic, general, journal, notify, oidc, outside, profiles as prof,   # noqa: E402
                    records, server_settings, settings, share_links, twofactor)


CTX = None


def setUpModule():   # the app's start-up once (database, key, pepper), for every test here
    global CTX
    from fastapi.testclient import TestClient
    CTX = TestClient(main.app, base_url="http://testserver").__enter__()


def tearDownModule():
    CTX.__exit__(None, None, None)


PEOPLE = {"ada": True, "bea": True, "vic": False}   # name: an admin
PASSWORD, ADA_SECRET = "a fictional long passphrase", "JBSWY3DPEHPK3PXP"
H = {"X-Sanguity": "1"}
CANARY = "Zq7Canary"


def boom(msg=CANARY):
    """An error whose message is a record's text (here the canary). Its frame is outside server/: <library>."""
    raise KeyError(msg)


def logged(thread=None, logger="sanguity.jobs"):
    """boom() logged as the app logs a failed job, the canary also as the log's argument; on a thread of that name."""
    def run():
        try:
            boom()
        except KeyError:
            logging.getLogger(logger).exception("import job %s", CANARY)
    if thread is None:
        run()
    else:
        t = threading.Thread(target=run, name=thread)
        t.start()
        t.join()


def client():
    from fastapi.testclient import TestClient
    return TestClient(main.app, base_url="http://testserver")


def signed_in(username, secret=None, base=""):
    """A client signed in as username (with the authenticator app's code now when it has one), under the URL base."""
    c = client()
    r = c.post(base + "/api/login", json={"username": username, "password": PASSWORD}, headers=H)
    assert r.status_code == 200, r.text
    if secret:
        code = twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        r = c.post(base + "/api/login/code", json={"ticket": r.json()["ticket"], "code": code}, headers=H)
        assert r.status_code == 200, r.text
    return c


def people(db):
    """ada (an admin with an authenticator app), bea (an admin without a second factor) and vic, made once: with two
    admins the install has several accounts, so an admin needs a second factor of their own (main.admin)."""
    for name, admin in PEOPLE.items():
        if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            accounts.create(db, name, password=PASSWORD, is_admin=admin)
    db.execute("UPDATE users SET totp_secret=? WHERE username='ada'", (crypto.enc(ADA_SECRET),))


class People(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = dbm.connect()
        people(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def session(self, name):
        """The users row as main hands it to a route (the session's own columns: none from a provider's sign-in)."""
        return {**dict(self.db.execute("SELECT * FROM users WHERE username=?", (name,)).fetchone()), "sid": None, "idp_mfa": 0}


class Check(unittest.TestCase):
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
        self.assertEqual(set(diagnostic.PAYMENT_KINDS), {m.CHOOSES for m in importers.importers() if getattr(m, "CHOOSES", None)})

    GOOD_ERROR = {"hour_utc": "2026-12-12T14", "route": "PUT /api/profiles/{pid}/costs/mark", "thread": "request",
                  "type": "server.crypto.KeyError_", "frames": ["server/main.py:390 in guard", "<library>", "server/records.py:84 in _dec"]}

    def test_an_error_section_passes(self):
        r = {"errors": [self.GOOD_ERROR, {**self.GOOD_ERROR, "route": "GET /api/profiles/{pid}/documents/{doc}/{part:path}", "type": "KeyError"}],
             "server": {"role": "admin"}}
        self.assertIs(diagnostic.check(r), r)
        diagnostic.check({"errors": []})

    def test_error_rejects(self):
        bad = [{"hour_utc": "2026-12-12T24"}, {"hour_utc": "2026-02-30T01"}, {"hour_utc": "2026-12-12 14"},
               {"route": "GET /api/x?name=Zq7Canary"}, {"route": "GET /records/1"}, {"route": "FETCH /api/x"},
               {"type": "KeyError: 'Zq7Canary'"}, {"type": "a b"}, {"type": "x" * 121}, {"thread": "sanguity-jobs"},
               {"frames": []}, {"frames": ["<library>"] * 13}, {"frames": "server/main.py:1 in f"},
               {"frames": ["/home/zq7canary/server/main.py:1 in f"]}, {"frames": ["server/main.py:1 in f x"]},
               {"frames": ["server/main.py:1"]}, {"frames": ["server/../x.py:1 in f"]}, {"message": "x"}]
        for b in bad:
            with self.subTest(b=b), self.assertRaises(diagnostic.Invalid):
                diagnostic.check({"errors": [{**self.GOOD_ERROR, **b}]})
        for path in ("GET /api/profiles/1/documents/{doc}", "GET /api/profiles/{pid}/documents/letter.pdf",
                     "GET /api/profiles/{pid}/documents/Zq7Canary", "GET /api/profiles/{pid}/journal/2026-12-12",
                     "GET /api/me/2fa2", "GET /api/profiles/{pid}/letter.ics", "GET /api/profiles/{pid}/x/{a b}", "GET /api/profiles/{pid}/"):   # a real path, not a template
            with self.subTest(path=path), self.assertRaises(diagnostic.Invalid):
                diagnostic.check({"errors": [{**self.GOOD_ERROR, "route": path}]})
        with self.assertRaises(diagnostic.Invalid):
            diagnostic.check({"errors": self.GOOD_ERROR})        # a list, never one section
        with self.assertRaises(diagnostic.Invalid):
            diagnostic.check({"error": self.GOOD_ERROR})         # the field list's name, not a section

    def test_every_route_template_passes(self):   # the route kind refuses a real path, never one of the app's templates
        def walk(rs):   # (FastAPI keeps an included router as one entry, as test_security_refresh walks it)
            for r in rs:
                yield from walk(r.original_router.routes) if hasattr(r, "original_router") else (r,)
        got = [(m, r.path) for r in walk(main.app.routes) if getattr(r, "path", "").startswith("/api/")
               for m in sorted(getattr(r, "methods", None) or ()) if m in ("GET", "POST", "PUT", "PATCH", "DELETE")]
        self.assertGreater(len(got), 100)
        self.assertIn(("GET", "/api/me/2fa"), got)   # (the literal words with a digit or a dot: these alone)
        self.assertIn(("GET", "/api/profiles/{pid}/calendar.ics"), got)
        self.assertIn(("GET", "/api/import/templates/lab-results.csv"), got)   # (#1383's template)
        self.assertEqual([f"{m} {p}" for m, p in got if not diagnostic._ok(diagnostic.ROUTE, f"{m} {p}")], [])

    def test_public_fields_is_json(self):
        json.dumps(diagnostic.public_fields())
        self.assertIsInstance(diagnostic.public_fields()["server"]["role"], list)


class Settings(unittest.TestCase):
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

    def test_today_s_classification(self):   # (2026-12-18: 36 + 24 in, 13 + 12 out, 85 in all; #1339 sharing-port 2; #156 offsite 3)
        self.assertEqual((len(diagnostic.SETTINGS_IN), len(diagnostic.SETTINGS_OUT)), (60, 25))   # owner OK 2026-12-18
        self.assertIn("security.cookieSecure", diagnostic.SETTINGS_IN)
        for k in ("instance.name", "TZ", "OUTBOUND_PROXY_USER", "ocr.languages", "sync.attachTypes"):
            self.assertIn(k, diagnostic.SETTINGS_OUT)

    def test_off_site_settings_never_report_where_copies_go(self):   # (#156)
        where = {"offsite.endpoint", "offsite.region", "offsite.bucket", "offsite.prefix", "offsite.user"}
        self.assertEqual(where & set(diagnostic.SETTINGS_OUT), where)
        self.assertFalse(where & diagnostic.SETTINGS_IN)
        self.assertLessEqual({"offsite.kind", "offsite.deletes", "offsite.escrow"}, diagnostic.SETTINGS_IN)
        self.assertEqual({k for k in diagnostic.SETTINGS_IN if k.startswith("offsite.")},
                         {"offsite.kind", "offsite.addressing", "offsite.send", "offsite.keepDaily", "offsite.keepWeekly",
                          "offsite.keepMonthly", "offsite.deletes", "offsite.lockDays", "offsite.check", "offsite.limitKbps",
                          "offsite.escrow"})
        self.assertEqual(diagnostic.FIELDS["settings"]["offsite.kind"], ("off", "s3", "sftp", "webdav"))
        self.assertEqual(diagnostic.SETTINGS_OUT["offsite.endpoint"], "An address.")


class Build(People):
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
        self.assertFalse({"accounts", "backups", "settings", "settings_default"} & set(r))

    def test_made_is_on_the_app_s_clock(self):
        clock.start("2026-11-15T12:00:00+00:00")
        try:
            self.assertEqual(diagnostic.build(self.db, self.session("vic"))["sanguity"]["made"], "2026-11-15")
        finally:
            clock.start(None)

    def test_versions(self):
        for env, want in (("0.4.0-rc.1", "0.4.0-rc.1"), ("nightly", "unknown"), ("0.4.0 Zq7", "unknown")):
            with mock.patch.dict(os.environ, SANGUITY_IMAGE_VERSION=env, SANGUITY_DEPLOYMENT="release"):
                self.assertEqual(diagnostic.build(self.db, self.session("vic"))["sanguity"]["version"], want)

    def test_settings_and_defaults(self):
        settings.put(self.db, "security.sessionDays", 7)
        try:
            r = diagnostic.build(self.db, self.session("ada"))
        finally:
            settings.clear(self.db, ["security.sessionDays"], "install")
        self.assertEqual((r["settings"]["security.sessionDays"], r["settings_default"]["security.sessionDays"]), (7, False))
        self.assertTrue(r["settings_default"]["LOG_LEVEL"])

    def test_derived_host_and_outside_facts(self):
        real = server_settings.in_force
        with mock.patch.object(server_settings, "in_force", lambda: {**real(), "FORWARDED_ALLOW_IPS": "*", "URL_BASE": "/sg",
                                                                      "OUTBOUND_PROXY": "socks5://10.0.0.2:1080"}):
            s = diagnostic.build(self.db, self.session("ada"))["server"]
        self.assertEqual((s["trusted_proxies"], s["url_base_set"], s["proxy_set"], s["proxy_scheme"]), ("all", True, True, "socks5"))

    def test_the_sharing_port_named_never_its_address(self):   # sharing-port 2, #1339
        real = server_settings.in_force
        on = {"SHARING_PORT": 8444, "SHARING_ADDRESS": "https://zq7share.example.org", "SHARING_TLS": "builtin",
              "SHARING_TRUSTED_PROXIES": "203.0.113.79"}
        with mock.patch.object(server_settings, "in_force", lambda: {**real(), **on}):   # weakened: the settings in force, with only the named ones switched on
            r = diagnostic.build(self.db, self.session("ada"))
        diagnostic.check(r)
        self.assertEqual((r["server"]["sharing_port"], r["server"]["sharing_proxies"]), (True, True))
        self.assertEqual((r["settings"]["SHARING_TLS"], r["settings_default"]["SHARING_TLS"]), ("builtin", False))
        self.assertNotIn("zq7share", json.dumps(r))
        self.assertNotIn("203.0.113.79", json.dumps(r))
        r = diagnostic.build(self.db, self.session("ada"))
        self.assertEqual((r["server"]["sharing_port"], r["server"]["sharing_proxies"], r["settings"]["SHARING_TLS"]), (False, False, "off"))

    def test_a_number_is_its_check_s_whole_number(self):   # a value read back as a float, or one a check now refuses
        real = settings.install_values
        for stored, want in ((7.0, 7), (7.5, None), ("7", None)):
            with self.subTest(stored=stored), mock.patch.object(settings, "install_values",
                                                                lambda db: {**real(db), "security.sessionDays": stored}):
                r = diagnostic.build(self.db, self.session("ada"))
            self.assertEqual(r["settings"].get("security.sessionDays"), want)
            self.assertIs(type(r["settings"].get("security.sessionDays")), int if want else type(None))

    def test_accounts_and_backups(self):
        r = diagnostic.build(self.db, self.session("ada"))
        self.assertEqual((r["accounts"]["accounts"], r["accounts"]["admins"], r["accounts"]["second_factor"]), (3, 2, 1))
        self.assertIs(r["backups"]["encrypted"], True)

    def test_off_site_in_the_backups_group(self):   # (#156) whether off-site copies are late, and how many are there
        r = diagnostic.build(self.db, self.session("ada"))
        self.assertEqual((r["backups"]["offsite_late"], r["backups"]["offsite_copies"]), (False, 0))
        self.assertIs(diagnostic.check(r), r)
        with mock.patch.object(diagnostic.offsite_jobs, "late", return_value=True), \
                mock.patch.object(diagnostic.offsite_jobs, "copies", return_value=3):   # weakened: their own tests are test_offsite_jobs'; here only that the report carries them
            r = diagnostic.build(self.db, self.session("ada"))
        self.assertEqual((r["backups"]["offsite_late"], r["backups"]["offsite_copies"]), (True, 3))
        self.assertIs(diagnostic.check(r), r)
        self.assertEqual(diagnostic.FIELDS["backups"]["offsite_late"], diagnostic.BOOL)
        self.assertEqual(diagnostic.FIELDS["backups"]["offsite_copies"], diagnostic.INT)


# a fictional person's records: a visit, a lab result's event, an event of a kind no importer makes, one lab of two results
P1_DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
           "events": [{"id": 1, "t": "2026-10-01T09:00:00", "k": "visit", "title": "Annual physical Zq7Canary", "sub": ""},
                      {"id": 2, "t": "2026-10-01T08:00:00", "k": "labitem", "title": "Hemoglobin", "sub": ""},
                      {"id": 3, "t": "2026-10-02", "k": "zq7canary", "title": "Something else", "sub": ""}],
           "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 2, "txt": [],
                     "pts": [["2026-10-01T08:00:00", 13.1, 12, 16, ""], ["2025-10-01T08:00:00", 13.5, 12, 16, ""]]}]}


class Profiles(People):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = cls.db
        uid = {r["username"]: r["id"] for r in db.execute("SELECT id, username FROM users")}
        cls.p1 = prof.create_profile(db, "Zq7Canary Example (fictional)", owner_id=uid["vic"])
        cls.p2 = prof.create_profile(db, "Pat Example (fictional)", owner_id=uid["bea"])
        cls.p3 = prof.create_profile(db, "Sam Example (fictional)", owner_id=uid["bea"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["vic"], cls.p2))
        with dbm.transaction(db):
            records.store(db, cls.p1, P1_DATA, "dataset")
            share_links.create(db, cls.p1, {"id": uid["vic"], "username": "vic"}, "Zq7Canary", {"sections": []}, 24)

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

    def test_only_an_owners_report_counts_share_links(self):
        got = {p["role"]: p for p in diagnostic.build(self.db, self.session("vic"))["profiles"]}
        self.assertEqual(got["owner"]["share_links"], 1)
        self.assertNotIn("share_links", got["viewer"])

    def test_prep_counts_leave_out_others_private_items(self):   # visit-prep 2 (#1668), F6
        from server import visitprep
        db, uid = self.db, {r["username"]: r["id"] for r in self.db.execute("SELECT id, username FROM users")}
        p = db.execute("INSERT INTO visit_preps(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'bea', 1)",
                       (self.p2, visitprep._seal({"appt": {"ident": "upcoming|x", "t": "2027-01-14", "title": "Zq7Canary visit", "who": "", "where": ""}}), uid["bea"])).lastrowid
        for to in (None, uid["bea"], uid["bea"], uid["vic"]):
            db.execute("""INSERT INTO visit_prep_items(prep_id, profile_id, private_to, position, body, created_by, created_name, created)
                          VALUES(?, ?, ?, 0, ?, ?, 'n', 1)""", (p, self.p2, to, visitprep._seal({"kind": "question", "text": "Zq7Canary?"}), to or uid["bea"]))
        self.addCleanup(lambda: db.execute("DELETE FROM visit_preps WHERE id=?", (p,)))
        vic = next(x for x in diagnostic.build(db, self.session("vic"))["profiles"] if x["role"] == "viewer")
        bea = next(x for x in diagnostic.build(db, self.session("bea"))["profiles"] if x["visit_preps"] == 1)
        self.assertEqual([(x["visit_preps"], x["visit_prep_items"]) for x in (vic, bea)], [(1, 2), (1, 3)])

    def test_supply_counts(self):   # refill 3 (#1667), F6: rows, and how many have Remind me; never a medication
        from server import med_supply
        db, uid = self.db, {r["username"]: r["id"] for r in self.db.execute("SELECT id, username FROM users")}
        with dbm.transaction(db):
            for med, remind in (("zq7canary", True), ("examplomab", False)):
                med_supply.put(db, self.p2, {"id": uid["bea"], "username": "bea"},
                               med_supply.clean({"med": med, "name": f"{med} 5 mg (fictional)", "remind": remind}))
        self.addCleanup(lambda: db.execute("DELETE FROM med_supply WHERE profile_id=?", (self.p2,)))
        vic = next(x for x in diagnostic.build(db, self.session("vic"))["profiles"] if x["role"] == "viewer")
        bea = next(x for x in diagnostic.build(db, self.session("bea"))["profiles"] if x["medication_supply"] == 2)
        self.assertEqual([(x["medication_supply"], x["medication_supply_remind"]) for x in (vic, bea)], [(2, 1), (2, 1)])
        self.assertNotIn("zq7canary", json.dumps(diagnostic.build(db, self.session("bea"))).lower())

    def test_no_field_names_a_profile(self):
        for p in diagnostic.build(self.db, self.session("vic"))["profiles"]:
            self.assertFalse({"id", "name", "uid", "pid"} & set(p))
            self.assertLessEqual(set(p), set(diagnostic.FIELDS["profile"]))

    def test_news_seen_says_only_whether_the_account_has_a_marker(self):   # whats-new 1 (#1670), F6
        got = {p["role"]: p["news_seen"] for p in diagnostic.build(self.db, self.session("vic"))["profiles"]}
        self.assertEqual(got, {"owner": True, "viewer": False})   # p1 made with vic its owner (whats_new.start); p2 shared by hand
        self.assertEqual(diagnostic.FIELDS["profile"]["news_seen"], diagnostic.BOOL)

    def test_payment_choices_say_only_whether_one_is_remembered(self):   # #1164, finance 6, F6
        from server import settings
        db = self.db
        settings.put(db, "costs.paymentChoices", {"firefly": {"categories": ["Zq7Canary"]}, "csv": {"words": ["zq7canary"]}}, pid=self.p1)
        self.addCleanup(lambda: settings.clear(db, ["costs.paymentChoices"], "profile", pid=self.p1))
        vic = diagnostic.build(db, self.session("vic"))
        owner = next(p for p in vic["profiles"] if p["role"] == "owner")
        viewer = next(p for p in vic["profiles"] if p["role"] == "viewer")
        self.assertEqual({k: owner[k] for k in owner if k.startswith("payment_choices.")},
                         {"payment_choices.csv": True, "payment_choices.firefly": True,
                          "payment_choices.ofx": False, "payment_choices.qif": False})
        self.assertEqual([k for k in viewer if k.startswith("payment_choices.")], [])
        self.assertNotIn("zq7canary", json.dumps(vic).lower())
        self.assertEqual(diagnostic.FIELDS["profile"]["payment_choices.ofx"], diagnostic.BOOL)

    def test_order_is_shuffled(self):
        with mock.patch.object(diagnostic.random.SystemRandom, "shuffle", side_effect=lambda x: x.reverse()) as sh:
            diagnostic.build(self.db, self.session("vic"))
        sh.assert_called_once()

    def test_an_empty_profile_and_the_viewer_s_count(self):   # nothing imported: every count 0, and the owner beside
        p = next(p for p in diagnostic.build(self.db, self.session("vic"))["profiles"] if p["role"] == "viewer")
        self.assertEqual((p["events.visit"], p["lab_series"], p["payments"], p["shared_with"], p["imports.format.other"]), (0, 0, 0, 1, 0))
        self.assertNotIn("zq7canary", json.dumps(diagnostic.build(self.db, self.session("vic"))).lower())

    def test_working_links(self):
        self.assertEqual((share_links.working(self.db, self.p1), share_links.working(self.db, self.p3)), (1, 0))


class Unreadable(People):
    """A profile whose records can't be read (a key rotated by hand, a torn write) is its role and readable: no, the
    rest of the report as ever; the log names the exception's class, never its message or the profile."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        db = cls.db
        bea = db.execute("SELECT id FROM users WHERE username='bea'").fetchone()[0]
        cls.pid = prof.create_profile(db, "Damaged Example (fictional)", owner_id=bea)
        with dbm.transaction(db):
            records.store(db, cls.pid, P1_DATA, "dataset")
        cls.bodies = db.execute("SELECT id, body FROM events WHERE profile_id=?", (cls.pid,)).fetchall()
        damaged = crypto.FIELD + base64.b64encode(b"\x00" * 40).decode()   # a key id no key file has
        db.execute("UPDATE events SET body=? WHERE profile_id=?", (damaged, cls.pid))

    @classmethod
    def tearDownClass(cls):
        for r in cls.bodies:
            cls.db.execute("UPDATE events SET body=? WHERE id=?", (r["body"], r["id"]))
        super().tearDownClass()

    def test_a_damaged_profile_is_one_line(self):
        with self.assertLogs("sanguity", level="WARNING") as logs:
            got = diagnostic.build(self.db, self.session("bea"))["profiles"]
        bad = [p for p in got if p["readable"] is False]
        self.assertEqual(bad, [{"role": "owner", "readable": False}])
        self.assertTrue(all(p["readable"] is True and "events.visit" in p for p in got if p not in bad))
        said = "\n".join(logs.output)
        self.assertIn("KeyError_", said)
        self.assertNotIn("damaged", said.lower())   # never the profile's name, nor the exception's message

    def test_the_route_answers(self):
        r = signed_in("bea").get("/api/diagnostic")
        self.assertEqual(r.status_code, 200)
        self.assertIn({"role": "owner", "readable": False}, r.json()["report"]["profiles"])

    def test_readable_is_a_field(self):
        self.assertEqual(diagnostic.FIELDS["profile"]["readable"], diagnostic.BOOL)


JS = os.path.join(ROOT, "www", "js", "report.js")


def node(expr, data):
    """expr's value, run in node against report.js's pure half, with DATA the JSON of data."""
    js = ("const vm = require('vm'), fs = require('fs'); const ctx = vm.createContext({});"
          "vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx, {filename: 'report.js'});"
          "ctx.DATA = JSON.parse(fs.readFileSync(0, 'utf8'));"
          "console.log(JSON.stringify(vm.runInContext(process.argv[2], ctx)));")
    r = subprocess.run(["node", "-e", js, JS, expr], input=json.dumps(data), capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


F = json.loads(json.dumps(diagnostic.public_fields()))


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_cardcrop)
class Page(unittest.TestCase):
    """www/js/report.js's pure half: the types as the server's, and the browser part from fixed lists, never the user
    agent or anything else a browser could say about the person."""
    def test_types_match_the_server_s(self):   # (no x.0 floats: JSON can't tell 2.0 from 2)
        cases = [("bool", True), ("bool", 1), ("int", 0), ("int", -1), ("int", True), ("int", 1.5), ("version", "0.4.0-rc.1"),
                 ("version", "checkout"), ("version", "0.4 x"), ("version", "٠.٤"), ("day", "2026-02-30"), ("day", "2026-12-12"),
                 ("size", "320x568"), ("size", "5x568"), ("size", "320 x 568"), ("quarter", 2.75), ("quarter", 2.6),
                 ("quarter", 0), ("quarter", 17), ("quarter", True), (["light", "dark"], "dark"), (["light", "dark"], "Dark")]
        got = node("DATA.map(([k, v]) => diagOk(k, v))", cases)
        self.assertEqual(got, [diagnostic._ok(tuple(k) if isinstance(k, list) else k, v) for k, v in cases])

    def test_error_kinds_match_the_server_s(self):
        cases = [("hour", "2026-12-12T14"), ("hour", "2026-12-12T24"), ("hour", "2026-02-30T01"), ("hour", "2026-12-12 14"),
                 ("route", "PUT /api/profiles/{pid}/costs/mark"), ("route", "GET /api/x?y=1"), ("route", "GET /api/" + "a" * 200),
                 ("route", "GET /api/profiles/1/labs"), ("route", "GET /api/profiles/{pid}/documents/a.pdf"), ("route", "POST /api/me/2fa/start"), ("route", "GET /api/profiles/{pid}/calendar.ics"), ("route", "GET /api/x/calendarxics"),
                 ("route", "GET /api/profiles/{pid}/documents/{doc}/{part:path}"), ("route", "GET /api/Zq7Canary"),
                 ("exception", "server.crypto.KeyError_"), ("exception", "KeyError: 'x'"), ("exception", "other"), ("exception", "x" * 121),
                 ("frames", ["server/main.py:390 in guard", "<library>"]), ("frames", []), ("frames", ["<library>"] * 13),
                 ("frames", ["/home/x/server/main.py:1 in f"]), ("frames", ["server/main.py:1 in <module>"]), ("frames", "<library>")]
        got = node("DATA.map(([k, v]) => diagOk(k, v))", cases)
        self.assertEqual(got, [diagnostic._ok(k, v) for k, v in cases])

    def test_browsers(self):
        UA = {"ff-win": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0",
              "safari-iphone": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1",
              "ipad-desktop": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 Safari/605.1.15",
              "samsung": "Mozilla/5.0 (Linux; Android 14; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/28.0 Chrome/130.0.0.0 Mobile Safari/537.36",
              "opera": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36 OPR/120.0.0.0",
              "crios": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/138.0.7204.119 Mobile/15E148 Safari/604.1",
              "cros": "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36",
              "empty": ""}
        envs = {k: {"ua": ua, "brands": None, "platform": None, "touchPoints": 5 if k == "ipad-desktop" else 0} for k, ua in UA.items()}
        envs["edge-brands"] = {"ua": UA["opera"], "brands": [{"brand": "Not)A;Brand", "version": "8"}, {"brand": "Chromium", "version": "138"},
                               {"brand": "Microsoft Edge", "version": "138"}], "platform": "Windows", "touchPoints": 0}
        envs["brave-brands"] = {**envs["edge-brands"], "brands": [{"brand": "Chromium", "version": "138"}, {"brand": "Brave", "version": "138"}], "platform": "Linux"}
        want = {"ff-win": ("Firefox", 140, "Windows"), "safari-iphone": ("Safari", 18, "iOS"), "ipad-desktop": ("Safari", 18, "iPadOS"),
                "samsung": ("Samsung Internet", 28, "Android"), "opera": ("other", None, "Windows"), "crios": ("Chrome", 138, "iOS"),
                "cros": ("Chrome", 138, "ChromeOS"), "empty": ("other", None, "other"), "edge-brands": ("Edge", 138, "Windows"),
                "brave-brands": ("other", None, "Linux")}
        got = node("Object.fromEntries(Object.entries(DATA.envs).map(([k, e]) => { const b = diagBrowser(e, DATA.F.browser);"
                   " return [k, [b.browser, b.browser_major ?? null, b.os]]; }))", {"envs": envs, "F": F})
        self.assertEqual({k: tuple(v) for k, v in got.items()}, want)

    def test_the_rest_and_what_fails_is_left_out(self):
        e = {"ua": "", "brands": None, "platform": None, "touchPoints": 0, "viewport": [320, 568], "screen": [5, 900], "dpr": 2.6,
             "touch": True, "scheme": "dark", "theme": None, "reducedMotion": False, "forcedColors": True, "contrast": "more",
             "standalone": False, "serviceWorker": True, "cookies": True, "offlineRecords": False}
        b = node("diagBrowser(DATA.e, DATA.F.browser)", {"e": e, "F": F})
        self.assertEqual((b["viewport"], b["pixel_ratio"], b["theme"], b["color_scheme"], b["contrast"]), ("320x568", 2.5, "system", "dark", "more"))
        self.assertNotIn("screen", b)   # 5 px wide fails its type: left out (Ruling 4)
        diagnostic.check({"browser": b})

    def test_a_user_agent_never_reaches_it(self):
        e = {"ua": "Zq7Canary/1.0 (canary@example.org; 203.0.113.77)", "brands": [{"brand": "Zq7Canary", "version": "9"}],
             "platform": "Zq7Canary OS", "touchPoints": 0}
        b = node("diagBrowser(DATA.e, DATA.F.browser)", {"e": e, "F": F})
        self.assertNotIn("zq7canary", json.dumps(b).lower())
        self.assertEqual((b["browser"], b["os"]), ("other", "other"))

    ANSWER = {"fields": F, "issue_template": "bug-report.yml",
              "report": {"sanguity": {"version": "0.4.0", "stage": "beta", "made": "2026-12-12", "connected_sources": False},
                         "server": {"role": "admin", "https_builtin": True, "nickname": "Zq7Canary"},   # nickname: not a field, never shown
                         "settings": {"security.sessionDays": 7, "LOG_LEVEL": "info"},
                         "settings_default": {"security.sessionDays": False, "LOG_LEVEL": True},
                         "profiles": [{"role": "owner", "readable": True, "events.visit": 2, "events.lab": 0},
                                      {"role": "viewer", "readable": False}]}}
    BROWSER = {"browser": "Firefox", "browser_major": 140, "os": "Windows", "touch": False}

    def test_the_text(self):
        t = node("diagText(DATA.a, DATA.b)", {"a": self.ANSWER, "b": self.BROWSER})
        self.assertTrue(t.startswith("# Sanguity diagnostic report\nMade 2026-12-12 by a signed-in person, for a GitHub issue."))
        self.assertTrue(t.endswith("\n") and not t.endswith("\n\n"))
        for line in ("## Sanguity\nversion: 0.4.0\nstage: beta\nmade: 2026-12-12\nconnected_sources: no\n",
                     "## This server\nrole: admin\nhttps_builtin: yes\n",
                     "security.sessionDays: 7 (changed)\n", "LOG_LEVEL: info\n",
                     "## What you can see\nprofiles: 2\nCounts not listed are 0.\n\n### Profile A\nrole: owner\nreadable: yes\nevents.visit: 2\n",
                     "### Profile B\nrole: viewer\nreadable: no\n", "## This browser\nbrowser: Firefox\nbrowser_major: 140\nos: Windows\ntouch: no\n"):
            self.assertIn(line, t)
        self.assertNotIn("events.lab", t); self.assertNotIn("Zq7Canary", t); self.assertNotIn("settings_default", t)
        self.assertLess(t.index("## Settings that aren't secret"), t.index("## What you can see"))

    def test_the_errors_section(self):
        e = {"hour_utc": "2026-12-12T14", "route": "GET /api/diagnostic", "thread": "request", "type": "KeyError",
             "frames": ["server/routes_diagnostic.py:28 in report", "<library>"], "message": "Zq7Canary"}   # message: no field, never shown
        a = {**self.ANSWER, "report": {**self.ANSWER["report"], "errors": [e, {**e, "thread": "jobs", "route": None}]}}
        t = node("diagText(DATA, {})", a)
        self.assertIn("\n\n## Recent errors\nerrors: 2\nNewest first, since the server last started. Each says where in Sanguity's code "
                      "it happened, never what it was reading.\n\n### Error 1\nhour_utc: 2026-12-12T14\nroute: GET /api/diagnostic\n"
                      "thread: request\ntype: KeyError\nframes:\n  server/routes_diagnostic.py:28 in report\n  <library>\n\n### Error 2\n", t)
        self.assertNotIn("Zq7Canary", t)
        self.assertNotIn("route: null", t)
        self.assertLess(t.index("## Settings that aren't secret"), t.index("## Recent errors"))
        self.assertLess(t.index("## Recent errors"), t.index("## What you can see"))
        none = node("diagText(DATA, {})", {**a, "report": {**a["report"], "errors": []}})
        self.assertIn("## Recent errors\nerrors: 0\nNone logged since the server last started.\n", none)
        self.assertNotIn("Recent errors", node("diagText(DATA, {})", self.ANSWER))

    def test_letters_name_and_link(self):
        self.assertEqual(node("[0, 25, 26, 27].map(diagLetters)", None), ["A", "Z", "AA", "AB"])
        self.assertEqual(node("diagFileName(DATA)", self.ANSWER["report"]), "sanguity-diagnostic-0.4.0-2026-12-12.txt")
        self.assertEqual(node("diagIssueUrl(DATA.a, DATA.b)", {"a": self.ANSWER, "b": self.BROWSER}),
                         "https://github.com/sanguity/sanguity/issues/new?template=bug-report.yml&version=0.4.0&browser=Firefox%20140%20on%20Windows")
        self.assertEqual(node("diagBrowserWords(DATA)", {"browser": "other", "os": "Linux"}), "other browser on Linux")


FORM = os.path.join(ROOT, ".github", "ISSUE_TEMPLATE")


def form():
    try:
        import yaml
    except ImportError:
        raise AssertionError("PyYAML is missing: install the dev requirements (uv pip install -r requirements-dev.txt)")
    from server import routes_diagnostic
    with open(os.path.join(FORM, routes_diagnostic.ISSUE_TEMPLATE), encoding="utf-8") as f:
        return {b["id"]: b for b in yaml.safe_load(f)["body"] if "id" in b}


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as Page)
class IssueForm(unittest.TestCase):
    """(#1118) GitHub's bug form, as the page's Open an issue on GitHub opens it: what the link fills in is the form's
    own inputs, and the form has a place for the report and says where it's made."""

    def test_the_link_fills_the_form_s_inputs(self):
        from urllib.parse import urlsplit, parse_qs
        url = node("diagIssueUrl(DATA.a, DATA.b)", {"a": Page.ANSWER, "b": Page.BROWSER})
        q = parse_qs(urlsplit(url).query)
        self.assertEqual(q.pop("template"), ["bug-report.yml"])
        ids = form()
        self.assertEqual(set(q), {"version", "browser"})
        for k in q:
            self.assertEqual(ids[k]["type"], "input", k)   # GitHub fills inputs and textareas from the query, never a dropdown

    def test_the_form_takes_the_report(self):
        ids = form()
        d = ids["diagnostic"]
        self.assertEqual((d["type"], d["attributes"]["label"]), ("textarea", "Diagnostic report"))
        self.assertFalse(d.get("validations", {}).get("required", False))
        self.assertEqual(list(ids)[-1], "diagnostic")          # last: describe first, then drag the file in
        for k in ("version", "diagnostic"):
            self.assertIn("Settings → You → Report a problem", " ".join(ids[k]["attributes"]["description"].split()), k)


def flat(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return " ".join(f.read().split())


class Words(unittest.TestCase):
    """(#1118) where people are told about the report: the README (what beta means, privacy), CONTRIBUTING's bug line
    and the guide's end. Which places exist is tests/test_doc_places.py's; this says these name it."""

    PLACE = "Settings → You → Report a problem"

    def test_readme_and_contributing_name_it(self):
        readme = flat("README.md")
        beta = readme[readme.index("## What beta means"):readme.index("## What you get")]
        privacy = readme[readme.index("## Privacy and security"):readme.index("### Passkeys")]
        for where, text in (("What beta means", beta), ("Privacy and security", privacy), ("CONTRIBUTING", flat("CONTRIBUTING.md"))):
            self.assertIn(self.PLACE, text.replace("**", ""), where)
        self.assertIn("never a message", privacy)        # the error ring as the code keeps it (Ruling 4 of slice 3)
        self.assertIn("nothing is sent from the server", privacy)

    def test_the_guide_s_end_links_to_it(self):
        html = flat("www/guide.html")
        done = html[html.index('id="step-done"'):html.index('id="step-view"')]
        self.assertIn('<a href="settings.html#report">Report a problem</a>', done)
        self.assertNotIn("settings.html#report", html[html.index('id="step-view"'):])   # Ruling 5: the end step only

    def test_the_changelog_says_so(self):
        path = os.path.join(ROOT, "changelog.d", "1118.added.md")
        if not os.path.exists(path):   # a release folded it into CHANGELOG.md
            path = os.path.join(ROOT, "CHANGELOG.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Report a problem", text)
        self.assertIn("(#1118)", text)


class Route(People):
    """GET /api/diagnostic: anyone signed in with nothing left to set up (main.user), logged without its content."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.c = {"ada": signed_in("ada", ADA_SECRET), "vic": signed_in("vic")}

    def setUp(self):
        diagnostic.ERRORS.clear()

    @contextlib.contextmanager
    def held_at_password_change(self, name):
        self.db.execute("UPDATE users SET must_change_pw=1 WHERE username=?", (name,))
        try:
            yield
        finally:
            self.db.execute("UPDATE users SET must_change_pw=0 WHERE username=?", (name,))

    @contextlib.contextmanager
    def two_factor_required(self):
        dbm.meta_set(self.db, "require_2fa", "1")
        try:
            yield
        finally:
            dbm.meta_set(self.db, "require_2fa", None)

    def test_gates(self):
        self.assertEqual(client().get("/api/diagnostic").status_code, 401)
        with self.held_at_password_change("vic"):
            self.assertEqual(self.c["vic"].get("/api/diagnostic").status_code, 403)
        with self.two_factor_required():   # vic has no second factor: held at its setup, as at every user route
            self.assertEqual(self.c["vic"].get("/api/diagnostic").status_code, 403)
        self.assertEqual(self.c["vic"].get("/api/diagnostic").status_code, 200)

    def test_answer(self):
        r = self.c["vic"].get("/api/diagnostic")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["cache-control"], "no-store")
        j = r.json()
        self.assertEqual((j["issue_template"], j["report"]["server"]), ("bug-report.yml", {"role": "not an admin"}))
        self.assertIn("browser", j["fields"])
        self.assertEqual(j["fields"], diagnostic.public_fields())
        self.assertEqual(self.c["ada"].get("/api/diagnostic").json()["report"]["server"]["role"], "admin")

    def test_activity_entry_without_content(self):
        self.c["ada"].get("/api/diagnostic")
        row = self.db.execute("SELECT * FROM activity WHERE action='diagnostic' ORDER BY id DESC").fetchone()
        self.assertIsNone(row["profile_id"])
        self.assertEqual(row["actor"], "ada")
        self.assertEqual(json.loads(crypto.dec(row["detail"])), {"errors": False})

    def test_errors_for_an_admin_who_asks(self):
        logged(thread="sanguity-sync")
        j = self.c["ada"].get("/api/diagnostic?errors=1").json()
        self.assertEqual([(e["thread"], e["type"]) for e in j["report"]["errors"]], [("sync", "KeyError")])
        self.assertRegex(j["report"]["errors"][0]["hour_utc"], r"^\d{4}-\d{2}-\d{2}T\d{2}$")
        self.assertIn("error", j["fields"])
        self.assertNotIn("errors", self.c["ada"].get("/api/diagnostic").json()["report"])
        row = self.db.execute("SELECT detail FROM activity WHERE action='diagnostic' ORDER BY id DESC").fetchone()
        self.assertEqual(json.loads(crypto.dec(row["detail"])), {"errors": False})

    def test_errors_are_for_admins_alone(self):
        logged()
        r = self.c["vic"].get("/api/diagnostic?errors=1")
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only an admin can do that."))
        r = signed_in("bea").get("/api/diagnostic?errors=1")   # an admin without a second factor, several accounts
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"))
        self.assertEqual(self.c["ada"].get("/api/diagnostic?errors=2").status_code, 422)
        self.assertNotIn("errors", diagnostic.build(self.db, self.session("bea"), errors=True))

    def test_newest_first_and_the_activity_says_so(self):
        logged(thread="sanguity-jobs")
        logged(thread="sanguity-backups")
        j = self.c["ada"].get("/api/diagnostic?errors=1").json()
        self.assertEqual([e["thread"] for e in j["report"]["errors"]], ["backups", "jobs"])
        row = self.db.execute("SELECT detail FROM activity WHERE action='diagnostic' ORDER BY id DESC").fetchone()
        self.assertEqual(json.loads(crypto.dec(row["detail"])), {"errors": True})

    def test_a_bad_value_is_a_500_without_it(self):
        # weakened: _sanguity is replaced only to make build() return a value check() refuses; no real input can, which is the point of check
        with mock.patch.object(diagnostic, "_sanguity", lambda now: {"version": "Zq7Canary"}), \
                self.assertLogs(level="ERROR") as logs:
            r = client_as(self.c["vic"], raise_server_exceptions=False).get("/api/diagnostic")
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("Zq7Canary", r.text + "\n".join(logs.output))
        self.assertIn("sanguity.version", "\n".join(logs.output))


def client_as(c, **kw):
    """A new client with c's cookies (its session), made with kw."""
    from fastapi.testclient import TestClient
    out = TestClient(main.app, base_url="http://testserver", **kw)
    out.cookies.update(c.cookies)
    return out


class Ring(People):
    """diagnostic.ERRORS: the last 20 errors logged, in memory only, as the log filter (main.QuietTracebacks) sees them:
    the route's template or the thread, the exception's class and its server/ frames, never its message."""
    def setUp(self):
        diagnostic.ERRORS.clear()

    def test_a_logged_error_is_noted_without_its_message(self):
        logged(thread="sanguity-jobs")
        e = list(diagnostic.ERRORS)[-1]
        self.assertEqual((e["thread"], e["type"], e["frames"]), ("jobs", "KeyError", ["<library>"]))
        self.assertNotIn("zq7canary", json.dumps(e).lower())
        self.assertNotIn("route", e)

    def test_a_route_error_has_its_template(self):   # logged as uvicorn logs it (h11_impl.py:415-416)
        c = client_as(signed_in("vic"))
        # weakened: _sanguity is made to fail only so a request raises through a real route; guard and the filter are real
        with mock.patch.object(diagnostic, "_sanguity", side_effect=KeyError(CANARY)):
            try:
                c.get("/api/diagnostic?zq7canary=1")
            except KeyError as exc:
                logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=exc)
        e = list(diagnostic.ERRORS)[-1]
        self.assertEqual((e["route"], e["thread"], e["type"]), ("GET /api/diagnostic", "request", "KeyError"))
        self.assertTrue(any(f.startswith("server/routes_diagnostic.py:") and f.endswith(" in report") for f in e["frames"]))
        self.assertTrue(any(f.startswith("server/diagnostic.py:") and f.endswith(" in build") for f in e["frames"]))
        self.assertNotIn("zq7canary", json.dumps(e).lower())

    def test_frames_outside_server_are_library(self):
        d = tempfile.mkdtemp(prefix="zq7canary-home-")
        os.makedirs(os.path.join(d, "server"))
        p = os.path.join(d, "server", "main.py")   # named like ours, outside the package
        with open(p, "w") as f:
            f.write("def f():\n    raise ValueError('Zq7Canary')\n")
        spec = importlib.util.spec_from_file_location("zq7canary_main", p)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        try:
            m.f()
        except ValueError:
            logging.getLogger("sanguity").exception("x")
        self.assertEqual(list(diagnostic.ERRORS)[-1]["frames"], ["<library>"])

    def test_runs_of_library_collapse_and_twelve_are_kept(self):
        def deep(n):
            return diagnostic.check(None) if n == 0 else deep(n - 1)   # raises Invalid inside server/diagnostic.py
        try:
            deep(30)
        except diagnostic.Invalid:
            logging.getLogger("sanguity").exception("x")
        e = list(diagnostic.ERRORS)[-1]
        self.assertEqual((e["type"], e["frames"]), ("server.diagnostic.Invalid", ["<library>", e["frames"][-1]]))
        self.assertRegex(e["frames"][-1], r"^server/diagnostic\.py:\d+ in check$")

    def test_at_most_twelve_frames_the_innermost(self):
        here = lambda n, i: traceback.FrameSummary(os.path.join(diagnostic.SERVER_DIR, n), i, "f")   # noqa: E731
        lib = traceback.FrameSummary("/home/zq7canary/venv/site.py", 1, "g")
        got = diagnostic._frames([lib, lib] + [here("records.py", i) for i in range(1, 21)] + [lib, here("importers/pdf_layouts/a.py", 7)])
        self.assertEqual(len(got), diagnostic.MAX_FRAMES)
        self.assertEqual(got[-3:], ["server/records.py:20 in f", "<library>", "server/importers/pdf_layouts/a.py:7 in f"])

    def test_twenty_are_kept(self):
        for _ in range(21):
            logged()
        self.assertEqual(len(diagnostic.ERRORS), 20)

    def test_warnings_and_plain_errors_are_not_errors(self):
        try:
            boom()
        except KeyError:
            logging.getLogger("sanguity").warning("re-read", exc_info=True)
        logging.getLogger("sanguity").error("no exception here")
        self.assertEqual(len(diagnostic.ERRORS), 0)

    def test_names(self):
        import sqlite3
        from fastapi.exceptions import FastAPIError

        class Local(Exception):
            pass
        for e, want in ((KeyError(), "KeyError"), (sqlite3.OperationalError(), "sqlite3.OperationalError"),
                        (crypto.KeyError_(), "server.crypto.KeyError_"), (Local(), "other"), (FastAPIError(), "other")):
            self.assertEqual(diagnostic._exc_name(e), want)

    def test_every_named_thread_is_classified(self):
        names = set()
        for path in glob.glob(os.path.join(ROOT, "server", "**", "*.py"), recursive=True):
            with open(path, encoding="utf-8") as f:
                names |= set(re.findall(r'threading\.Thread\((?:[^()]|\([^()]*\))*name="([^"]+)"', f.read()))   # args=(q,) too
        self.assertTrue({"sanguity-jobs", "https", "settings-watch"} <= names)
        self.assertLessEqual(names, set(diagnostic.THREAD_NAMES), "a new thread: name its kind in diagnostic.THREAD_NAMES")
        self.assertLessEqual(set(diagnostic.THREAD_NAMES.values()), set(diagnostic.THREADS))

    def test_a_failing_note_never_breaks_logging(self):
        try:
            boom()
        except KeyError as exc:
            r = logging.LogRecord("sanguity", logging.ERROR, __file__, 1, "x", None, (KeyError, exc, exc.__traceback__))
        # weakened: forces the one failure the filter must swallow (no real traceback makes _frames fail)
        with mock.patch.object(diagnostic, "_frames", side_effect=RuntimeError):
            self.assertTrue(main.QuietTracebacks().filter(r))
        self.assertIn("KeyError", r.exc_text)
        self.assertEqual(len(diagnostic.ERRORS), 0)

    def test_noted_when_the_log_already_has_a_handler(self):   # (one set up before main, as a host's logging could)
        code = ("import io, logging, sys\n"
                "out = io.StringIO(); logging.getLogger('sanguity').addHandler(logging.StreamHandler(out))\n"
                "from server import main, diagnostic\n"
                "try:\n    raise KeyError('Zq7Canary')\n"
                "except KeyError:\n    logging.getLogger('sanguity.jobs').exception('x')\n"
                "print(len(diagnostic.ERRORS), [e['thread'] for e in diagnostic.ERRORS], 'Zq7Canary' in out.getvalue())")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=os.environ, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip().splitlines()[-1:], ["1 ['main'] False"], out.stderr)

    def test_a_new_process_starts_empty(self):
        out = subprocess.run([sys.executable, "-c", "from server import main, diagnostic; print(len(diagnostic.ERRORS))"],
                             cwd=ROOT, env=os.environ, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip(), "0", out.stderr)


# a fictional install filled with the canary in every free-text place there is (#1118, the issue's "done when")
CANARY_DATA = {
    "built": "2026-11-01T00:00:00+00:00", "source": "fictional",
    "events": [{"id": 1, "t": "1913-04-05T09:00:00", "k": "visit", "title": "Zq7Canary visit", "sub": "Dr. Zq7Canary"},
               {"id": 2, "t": "1913-04-05", "k": "claim", "title": "Zq7Canary Clinic", "sub": "Zq7Canary Clinic"},
               {"id": 3, "t": "1913-04-05T08:00:00", "k": "labitem", "title": "Zq7Canary lab", "sub": ""}],
    "details": {"2": {"type": "claim", "provider": "Zq7Canary Clinic", "billed": 120.0}},
    "labs": [{"name": "Zq7Canary lab", "unit": "g/dL", "panel": "Zq7Canary panel", "n": 1, "txt": [],
              "pts": [["1913-04-05T08:00:00", 13.1, 12, 16, ""]]}],
    "outOfPocket": {"payments": [{"date": "1913-04-05", "amount": 25.0, "payee": "Zq7Canary Pharmacy",
                                  "memo": "canary@example.org"}]}}
CANARY_RESTART = {"URL_BASE": "/zq7canary", "FORWARDED_ALLOW_IPS": "203.0.113.77", "RECEIVER_TRUSTED_PROXIES": "203.0.113.78",
                  "TZ": "America/Chicago", "OUTBOUND_PROXY": "http://zq7canary-proxy.example.org:3128",
                  "OUTBOUND_PROXY_USER": "zq7canary-user", "OUTBOUND_PROXY_BYPASS": "zq7canary-bypass.example.org",
                  "SHARING_ADDRESS": "https://zq7canary-share.example.org", "SHARING_TRUSTED_PROXIES": "203.0.113.79", "SHARING_PORT": 8444}
CANARY_INSTALL = {"instance.name": "Zq7Canary", "host.publicOrigins": ["https://zq7canary.example.org"],
                  "phone.uploadUrl": "https://zq7canary-phone.example.org", "notify.url": "https://zq7canary-notify.example.org",
                  "outside.blocked": ["zq7canary-blocked.example.org"], "ocr.languages": ["deu", "zqcanary"]}
CANARY_SECRET = "KRUGS4ZANFZSAYJA"
BASE = CANARY_RESTART["URL_BASE"]
CANARY_DAY = "2026-11-15"   # the report's day in Canary: a fixed clock at its noon, so no run straddles UTC midnight


@contextlib.contextmanager
def fixed_clock():
    """The app's clock at CANARY_DAY's noon (UTC) for the while: the report's made and each error's hour fall on it."""
    clock.start(CANARY_DAY + "T12:00:00+00:00")
    try:
        yield
    finally:
        clock.start(None)


class Canary(unittest.TestCase):
    """Every place a person or an admin types text holds the canary; the report, an admin's and a viewer's, has none
    of it, nor an address, a host, a time zone, a date other than today's or an IP."""
    @classmethod
    def setUpClass(cls):
        db = cls.db = dbm.connect()
        uid = {}
        for who, admin in (("ada", True), ("vic", False)):
            uid[who] = accounts.create(db, f"zq7canary-{who}", password=PASSWORD, is_admin=admin)[0]
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(CANARY_SECRET), uid["ada"]))
        cls.uid = uid
        cls.pids = [prof.create_profile(db, "Zq7Canary Example", owner_id=uid["vic"]),
                    prof.create_profile(db, "Zq7Canary Other", owner_id=uid["ada"])]
        p = cls.pids[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (uid["ada"], p))
        for k, v in CANARY_INSTALL.items():
            assert settings.put(db, k, v) == v, k   # stored as given: its own check took it
        for k, v in (("labNicknames", {"Hemoglobin": "Zq7Canary Hgb"}), ("milestones", [{"date": "1913-04-05", "label": CANARY}]),
                     ("overview.keyLabs", ["Zq7Canary lab"])):
            settings.put(db, k, v, pid=p)
        oidc.save(db, oidc.clean(oidc.load(db), {"issuer": "https://zq7canary-idp.example.org", "client_id": "zq7canary-client"}),
                  secret="zq7canary-secret")
        notify.set_token(db, "zq7canary-token")
        outside.set_proxy_password(db, "zq7canary-pass", for_proxy=CANARY_RESTART["OUTBOUND_PROXY"])
        vic = dict(db.execute("SELECT * FROM users WHERE id=?", (uid["vic"],)).fetchone())
        with dbm.transaction(db):
            iid = records.store(db, p, CANARY_DATA, "dataset")
            records.rename_import(db, p, iid, "Zq7Canary import")
            journal.add(db, p, vic, journal.check(db, p, {"kind": "note", "t": "1913-04-05", "title": CANARY, "note": CANARY}))
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, ?)",
                       ("zq7canary-document", p, crypto.enc("zq7canary/Zq7Canary letter.pdf"), "pdf"))
            share_links.create(db, p, vic, "Zq7Canary link", {"sections": []}, 24)
        real = server_settings.in_force
        cls.restart = mock.patch.object(server_settings, "in_force", lambda: {**real(), **CANARY_RESTART})
        cls.restart.start()   # (signed in under the URL base: its cookie is named and kept for it)
        cls.c = {"ada": signed_in("zq7canary-ada", CANARY_SECRET, BASE), "vic": signed_in("zq7canary-vic", base=BASE)}

    @classmethod
    def tearDownClass(cls):   # the install's settings back as they were, for the other classes
        cls.restart.stop()
        settings.clear(cls.db, list(CANARY_INSTALL), "install")
        oidc.save(cls.db, {**oidc.load(cls.db), "issuer": "", "client_id": ""}, secret="")
        notify.set_token(cls.db, "") if settings.install_value("notify.url") else None
        outside.set_proxy_password(cls.db, "", for_proxy=None)
        cls.db.close()

    def test_the_canary_is_in_place(self):   # so the test below isn't passing on an empty install
        r = self.c["ada"].get(BASE + "/api/diagnostic").json()["report"]
        s = r["server"]
        self.assertEqual((s["public_addresses"], s["public_https"], s["blocked_hosts"], s["ocr_languages"]), (1, True, 1, 2))
        self.assertEqual((s["url_base_set"], s["proxy_set"], s["proxy_scheme"], s["trusted_proxies"]), (True, True, "http", "some"))
        self.assertTrue(s["sign_in_provider"] and s["notification_server"])
        mine = [p for p in self.c["vic"].get(BASE + "/api/diagnostic").json()["report"]["profiles"] if p["role"] == "owner"]
        self.assertEqual(len(mine), 1)
        p = mine[0]
        self.assertEqual((p["events.visit"], p["events.claim"], p["lab_results"], p["payments"], p["journal"], p["documents"],
                          p["share_links"], p["shared_with"]), (1, 1, 1, 1, 1, 1, 1, 1))

    def clean(self, text):
        self.assertNotIn(CANARY.lower(), text.lower())
        for bad in ("@", "://", "1913", "Chicago", "203.0.113", "Example"):
            self.assertNotIn(bad, text)
        self.assertNotRegex(text, r"\b\d{1,3}(\.\d{1,3}){3}\b")
        self.assertNotRegex(text, r"[0-9a-f]{1,4}(:[0-9a-f]{0,4}){2,}")
        self.assertEqual(set(re.findall(r"\d{4}-\d{2}-\d{2}", text)), {CANARY_DAY})   # the fixed clock's day alone (fixed_clock)

    def test_nothing_identifying(self):
        for who in ("ada", "vic"):
            with self.subTest(who=who), fixed_clock():
                self.clean(json.dumps(self.c[who].get(BASE + "/api/diagnostic").json()["report"]))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_cardcrop)
    def test_the_rendered_text_too(self):
        for who in ("ada", "vic"):
            with self.subTest(who=who), fixed_clock():
                self.clean(node("diagText(DATA, {})", self.c[who].get(BASE + "/api/diagnostic").json()))

    def test_errors_hold_no_canary(self):
        with fixed_clock():
            self.errors_hold_no_canary()

    def errors_hold_no_canary(self):
        diagnostic.ERRORS.clear()
        for thread in ("sanguity-jobs", None):
            logged(thread=thread)   # KeyError("Zq7Canary"), the canary also as the log's %s argument
        try:
            raise ValueError(f"{CANARY} canary@example.org 203.0.113.77 1913-04-05")
        except ValueError:
            logging.getLogger("sanguity.sync").exception("pull of connection %s", CANARY)
        # a route whose path holds the canary ({doc}): its template is kept, never the path (main.guard reads
        # scope["route"], not request.url); logged as uvicorn logs it
        # weakened: _document is made to fail only so a request through a route with a path parameter raises; the route, guard and filter are real
        with mock.patch.object(main, "_document", side_effect=KeyError(CANARY)):
            try:
                self.c["ada"].get(BASE + f"/api/profiles/{self.pids[0]}/documents/{CANARY}-letter.pdf")
            except KeyError as exc:
                logging.getLogger("uvicorn.error").error("Exception in ASGI application\n", exc_info=exc)
        j = self.c["ada"].get(BASE + "/api/diagnostic?errors=1").json()
        self.assertEqual(len(j["report"]["errors"]), 4)
        doc = j["report"]["errors"][0]
        self.assertEqual((doc.get("route"), doc["thread"]), ("GET /api/profiles/{pid}/documents/{doc}", "request"))
        self.assertIn("server/main.py:", " ".join(doc["frames"]))
        self.clean(json.dumps(j["report"]))
        if shutil.which("node") or os.environ.get("CI"):
            self.clean(node("diagText(DATA, {})", j))
            self.assertIn("## Recent errors\nerrors: 4\n", node("diagText(DATA, {})", j))


if __name__ == "__main__":
    unittest.main()
