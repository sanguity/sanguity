#!/usr/bin/env python3
"""The diagnostic report (server/diagnostic.py, issue #1118): a report built only from typed fields (bools, whole
numbers, versions, days, sizes, quarters and words from fixed lists), checked before it leaves the server, so nothing
typed in by a person, no name, address, path or host can reach it. check() refuses anything else and names only the
section and field, never the value. Fictional data only.

  python3 tests/test_diagnostic.py
"""
import json, os, sys, tempfile, unittest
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
from server import accounts, crypto, db as dbm, diagnostic, general, server_settings, settings   # noqa: E402


CTX = None


def setUpModule():   # the app's start-up once (database, key, pepper), for every test here
    global CTX
    from fastapi.testclient import TestClient
    CTX = TestClient(main.app, base_url="http://testserver").__enter__()


def tearDownModule():
    CTX.__exit__(None, None, None)


PEOPLE = {"ada": True, "bea": True, "vic": False}   # name: an admin


def people(db):
    """ada (an admin with an authenticator app), bea (an admin without a second factor) and vic, made once: with two
    admins the install has several accounts, so an admin needs a second factor of their own (main.admin)."""
    for name, admin in PEOPLE.items():
        if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            accounts.create(db, name, password="a fictional long passphrase", is_admin=admin)
    db.execute("UPDATE users SET totp_secret=? WHERE username='ada'", (crypto.enc("JBSWY3DPEHPK3PXP"),))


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

    def test_today_s_classification(self):   # (2026-12-12: 25 + 22 in, 8 + 9 out, 64 in all)
        self.assertEqual((len(diagnostic.SETTINGS_IN), len(diagnostic.SETTINGS_OUT)), (47, 17))
        self.assertIn("security.cookieSecure", diagnostic.SETTINGS_IN)
        for k in ("instance.name", "TZ", "OUTBOUND_PROXY_USER", "ocr.languages", "sync.attachTypes"):
            self.assertIn(k, diagnostic.SETTINGS_OUT)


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
        self.assertNotIn("settings", r)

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


if __name__ == "__main__":
    unittest.main()
