#!/usr/bin/env python3
"""tools/app_test_accounts.py: on a throwaway install (the demo seed, laid out as .proofmark.toml's [app_test] lays it
out), one command makes what the app tests sign in with, which the seed doesn't: an admin, a member (editor) and a
viewer, each with a one-time password; a second profile; a share link and a phone (watch) secret. It prints them all,
derives the four SANGUITY_* paths from the data folder (or takes them), and run again it says what's there and
makes nothing twice.

Fictional data only.

  python3 tests/test_app_test_accounts.py
"""
import atexit, os, re, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-app-test-accounts-")
atexit.register(shutil.rmtree, TMP, True)
DATA = os.path.join(TMP, "dev-data", "app-test")
KEY = os.path.join(TMP, "dev-keys", "app-test", "data_key")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_KEY_FILE=KEY, SANGUITY_RECORDS=os.path.join(DATA, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(DATA, "watch", "daily.json"),
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"))

TOOL = os.path.join(ROOT, "tools", "app_test_accounts.py")
sys.path.insert(0, os.path.join(ROOT, "tools"))


def seed(data):
    subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), os.path.join(data, "build"),
                    "--watch", os.path.join(data, "watch"), "--end", "2026-11-14"], check=True, capture_output=True)


def tool(*args, env=None):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("SANGUITY_")}   # the tool sets its own
    return subprocess.run([sys.executable, "-I", TOOL, *args], capture_output=True, text=True, env={**clean, **(env or {})},
                          cwd=TMP)


def said(out, pattern):
    m = re.search(pattern, out, re.M)
    if not m:
        raise AssertionError(f"{pattern!r} not in:\n{out}")
    return m.group(1)


class Paths(unittest.TestCase):
    def test_the_four_paths_come_from_the_data_folder_as_app_test_start_lays_them_out(self):
        import app_test_accounts as t
        got = t.paths("dev-data/app-test")
        self.assertEqual(got, {"SANGUITY_DATA": os.path.abspath("dev-data/app-test"),
                               "SANGUITY_KEY_FILE": os.path.abspath("dev-keys/app-test/data_key"),
                               "SANGUITY_RECORDS": os.path.abspath("dev-data/app-test/records"),
                               "SANGUITY_WATCH_FILE": os.path.abspath("dev-data/app-test/watch/daily.json")})
        # CONTRIBUTING.md's own layout: dev-data with its key at dev-keys/data_key
        self.assertEqual(t.paths("dev-data")["SANGUITY_KEY_FILE"], os.path.abspath("dev-keys/data_key"))

    def test_each_path_can_be_given_and_a_key_with_no_dev_data_folder_must_be(self):
        import app_test_accounts as t
        got = t.paths("/x/data", key_file="/k/key", records="/r", watch_file="/w/daily.json")
        self.assertEqual(got, {"SANGUITY_DATA": "/x/data", "SANGUITY_KEY_FILE": "/k/key", "SANGUITY_RECORDS": "/r",
                               "SANGUITY_WATCH_FILE": "/w/daily.json"})
        with self.assertRaises(SystemExit) as e:
            t.paths("/x/data")
        self.assertIn("--key-file", str(e.exception.code))


class OnTheSeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        seed(DATA)
        cls.first = tool(os.path.join("dev-data", "app-test"))   # relative to the checkout's root, as .proofmark.toml has it
        cls.second = tool(os.path.join("dev-data", "app-test"))

    def db(self):
        from server import atrest, db as dbm
        db = dbm.connect()
        atrest.check_key(db)
        atrest.load_pepper(db)
        self.addCleanup(db.close)
        return db

    def test_a_first_run_makes_and_prints_every_account_profile_link_and_secret(self):
        r = self.first
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(KEY), "the key is made where app_test.start reads it")
        from server import security as sec, share_links, watch_keys
        db = self.db()
        users = {u["username"]: u for u in db.execute("SELECT * FROM users")}
        self.assertEqual(set(users), {"admin", "member", "viewer"})
        self.assertEqual([n for n, u in users.items() if u["is_admin"]], ["admin"])
        for name in users:
            pw = said(r.stdout, rf"^\s*{name}\b.*one-time password: (\S+)")
            self.assertTrue(sec.verify_password(users[name]["pw_hash"], pw), name)
            self.assertTrue(users[name]["must_change_pw"], name)
        profiles = {p["id"]: p["name"] for p in db.execute("SELECT id, name FROM profiles")}
        self.assertEqual(len(profiles), 2, profiles)
        first, second = sorted(profiles)
        roles = {(u, p): role for u, p, role in db.execute(
            "SELECT u.username, m.profile_id, m.role FROM memberships m JOIN users u ON u.id=m.user_id")}
        self.assertEqual(roles, {("admin", first): "owner", ("admin", second): "owner",
                                 ("member", first): "editor", ("viewer", first): "viewer"})
        for pid, name in profiles.items():
            self.assertIn(f'{pid} "{name}"', r.stdout)
        token = said(r.stdout, r"share\.html#([A-Za-z0-9_-]+)")
        link = share_links.find(db, token)
        self.assertIsNotNone(link, "the printed link opens")
        self.assertEqual(link["profile_id"], first)
        secret = said(r.stdout, r"[Pp]hone secret.*: (\S+)\s*$")
        self.assertEqual(watch_keys._row(db, first)["secret"], secret)

    def test_a_second_run_says_what_is_there_and_makes_nothing_twice(self):
        r = self.second
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for name in ("admin", "member", "viewer"):
            self.assertRegex(r.stdout, rf"(?m)^\s*{name}\b.*already")
        self.assertNotIn("one-time password:", r.stdout)
        self.assertRegex(r.stdout, r"(?i)share link.*already")
        self.assertRegex(r.stdout, r"(?i)phone secret.*already")
        db = self.db()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 3)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], 2)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM share_links").fetchone()[0], 1)
        from server import share_links, watch_keys
        self.assertIsNotNone(share_links.find(db, said(self.first.stdout, r"share\.html#([A-Za-z0-9_-]+)")),
                             "the first run's link still opens")
        pid = min(r[0] for r in db.execute("SELECT id FROM profiles"))
        self.assertEqual(watch_keys._row(db, pid)["secret"], said(self.first.stdout, r"[Pp]hone secret.*: (\S+)\s*$"),
                         "the phone secret isn't replaced")


class GivenPaths(unittest.TestCase):
    def test_paths_given_outside_a_dev_data_folder_are_used(self):
        data = os.path.join(TMP, "elsewhere", "data")
        seed(data)
        key = os.path.join(TMP, "elsewhere", "keys", "k")
        r = tool(data, "--key-file", key, "--records", os.path.join(data, "records"),
                 "--watch-file", os.path.join(data, "watch", "daily.json"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.isfile(key))
        self.assertTrue(os.path.isfile(os.path.join(data, "sanguity.db")))
        self.assertIn("share.html#", r.stdout)

    def test_no_key_file_and_no_dev_data_folder_stops_before_anything_is_made(self):
        data = os.path.join(TMP, "nokey", "data")
        r = tool(data)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--key-file", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(data, "sanguity.db")))


if __name__ == "__main__":
    unittest.main()
