#!/usr/bin/env python3
"""API tests: setup, sign-in, sessions, roles and sharing, and that records and documents only reach the accounts
a profile is shared with. Uses the fictional demo data in a temporary folder.

  pip install -r requirements-dev.txt
  python3 tests/test_api.py
"""
import ast, atexit, base64, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-test-")
atexit.register(shutil.rmtree, TMP, True)   # after every test class (Backups uses what Api left)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), PUBLIC_ORIGINS="https://health.example.com/",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))   # outside the data folder, as in Docker
os.makedirs(os.path.join(TMP, "records"))
subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), os.path.join(TMP, "build"),
                "--end", "2026-11-15", "--watch", os.path.join(TMP, "watch")], check=True, stdout=subprocess.DEVNULL)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402
from starlette.datastructures import Headers   # noqa: E402

from server import db as dbm, main, security as sec   # noqa: E402
import given   # noqa: E402  (#1158: a setting as the app holds it)
from tests.whole_records import whole   # noqa: E402  records with every record's details (#217)
from tests.softkey import SoftKey   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)   # quiet here; assertLogs turns it on where it's checked
H = {"X-Sanguity": "1"}


class other_key:
    """Point the app at a different key file for a while (missing, or holding a key that didn't write the data)."""
    def __init__(self, make=True):
        self.path, self.make = os.path.join(TMP, "keys", "other_key"), make

    def __enter__(self):
        from server import config, crypto
        if os.path.exists(self.path):
            os.remove(self.path)
        if self.make:
            crypto.make_key_file(self.path)
        self.saved = (config.KEY_FILE, crypto.keyring.path)
        config.KEY_FILE = crypto.keyring.path = self.path
        crypto.keyring.reset()

    def __exit__(self, *exc):
        from server import config, crypto
        config.KEY_FILE, crypto.keyring.path = self.saved
        crypto.keyring.reset()
        if os.path.exists(self.path):
            os.remove(self.path)
PW = {"ben": "kettle orbit marsh velvet", "alex": "purple monkey dishwasher", "sam": "seven wild otters dancing"}
CODE = "TEST-CODE-1234"
O = {**H, "Origin": SoftKey.ORIGIN}   # passkeys need an HTTPS origin
KEYS = {}   # name -> SoftKey, for accounts whose sign-in finishes with a passkey (Ben: admins need a second factor)


def same_records(data):
    """Records without the event ids the database gave them, which a re-import changes: the details, costs and
    lab-day lists in event order instead. Without the import each record came from (#100), which a re-import
    changes too. Without the conversions the page may show values in and each series' unit in one form (#41, #1102, units.annotate), the out-of-pocket costs worked out
    (#55, oop.annotate), each result row's series (#782, records._row_series) and Sanguity's names for the labs (#1332,
    records._lab_names), added as they're served."""
    data = json.loads(json.dumps(data))
    data.pop("imports", None)
    data.pop("unitConv", None)
    data.pop("labNames", None)
    data.pop("medications", None)   # #50: worked out from the events as they're served, naming their ids
    data.pop("oop", None)   # out-of-pocket costs worked out as they're served (#55, oop.py)
    data.pop("reminders", None)   # (#1286) the demo's schedule and logged doses: the profile's own, served from their
    data.pop("doses", None)       # tables in their own shape (records.SERVED; test_first_run checks the demo's)
    for x in data["events"] + data.get("labs", []):
        x.pop("imp", None)
        x.pop("doc", None)   # (#1401) the record's catalogue entry, added as served (doccat.annotate); owner OK 2026-12-14
        x.pop("conv", None)
        x.pop("uk", None)   # each series' unit in one form, added as it's served (#1102, units.annotate)
    order = {e["id"]: n for n, e in enumerate(data["events"])}
    pos = lambda i: order.get(i, -1)
    details = [data["details"].get(str(e["id"])) for e in data["events"]]
    for d in details:
        if d:
            d.pop("series", None)
        if d and isinstance(d.get("ids"), list):
            d["ids"] = [pos(i) for i in d["ids"]]
    return {**data, "events": [{k: v for k, v in e.items() if k != "id"} for e in data["events"]], "details": details,
            "costs": [{**c, "id": pos(c["id"])} for c in data["costs"]]}


def db_count(sql, *args):
    db = dbm.connect()
    try:
        return db.execute(sql, args).fetchone()[0]
    finally:
        db.close()


def client():
    return TestClient(main.app, base_url="http://testserver")


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = client().__enter__()   # runs startup: database, demo build into profile 1, setup code
        with open(os.path.join(TMP, "setup-code.txt"), encoding="utf-8") as f:   # also written to a private file
            assert len(f.read().strip()) == 14, "setup-code.txt doesn't hold a code"
        db = dbm.connect()
        dbm.meta_set(db, "setup_code", sec.token_hash(CODE))
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        sec.throttle.clear(*list(sec.throttle._fails))

    def login(self, name, pw=None):
        c = client()
        r = c.post("/api/login", json={"username": name, "password": pw or PW[name]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        if r.json().get("two_factor") and name in KEYS:   # the second step, with the account's passkey
            ticket = r.json()["ticket"]
            o = c.post("/api/login/passkey/options", json={"ticket": ticket}, headers=O).json()
            r = c.post("/api/login/passkey", json={"state": o["state"], "credential": KEYS[name].get(o["options"]), "ticket": ticket}, headers=O)
            self.assertEqual(r.status_code, 200, r.text)
        return c

    def add_passkey(self, c, pw, key, name="Phone"):
        o = c.post("/api/me/passkeys/options", json={"password": pw}, headers=O)
        self.assertEqual(o.status_code, 200, o.text)
        o = o.json()
        r = c.post("/api/me/passkeys", json={"state": o["state"], "credential": key.create(o["options"]), "name": name}, headers=O)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def make_user(self, admin_c, name):
        """Admin creates an account; its owner signs in with the one-time password and sets their own."""
        r = admin_c.post("/api/users", json={"username": name}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        c = self.login(name, r.json()["temporary_password"])
        self.assertEqual(c.get("/api/me").json()["user"]["must_change_pw"], True)
        self.assertEqual(c.get("/api/profiles/1/data").status_code, 403)   # nothing until the password is changed
        r = c.post("/api/me/password", json={"current": r.json()["temporary_password"], "new": PW[name]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return c

    def version_root(self, git):
        """A copy of the source's top with a CHANGELOG and the given .git files, in place of the real one."""
        d = tempfile.mkdtemp(prefix="sanguity-root-")
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "CHANGELOG.md"), "w", encoding="utf-8") as f:
            f.write("# Changelog\n\n## [Unreleased]\n\n## [0.3.0] - 2026-12-07\n\n## [0.2.1] - 2026-11-30\n")
        os.makedirs(os.path.join(d, ".git", "refs", "heads"))
        for name, text in git.items():
            with open(os.path.join(d, ".git", *name.split("/")), "w", encoding="utf-8") as f:
                f.write(text)
        return d

    def version_label(self, root, image=""):
        from server import general
        with mock.patch.object(general, "ROOT", root), mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": image}):  # weakened: ROOT points at a made-up checkout so the version said for it can be checked; nothing checked is skipped
            return general.version()["label"]

    def test_version_a_checkout_says_its_last_release_and_commit(self):
        sha = "abc1234def5678" + "0" * 26
        self.assertEqual(self.version_label(self.version_root({"HEAD": "ref: refs/heads/dev\n", "refs/heads/dev": sha + "\n"})), "0.3.0-dev (abc1234)")
        self.assertEqual(self.version_label(self.version_root({"HEAD": sha + "\n"})), "0.3.0-dev (abc1234)")   # detached
        self.assertEqual(self.version_label(self.version_root({"HEAD": "ref: refs/heads/x\n", "packed-refs": f"# pack-refs\n{sha} refs/heads/x\n"})),
                         "0.3.0-dev (abc1234)")
        self.assertEqual(self.version_label(self.version_root({"HEAD": "ref: refs/heads/gone\n"})), "0.3.0-dev")   # no commit found
        self.assertEqual(self.version_label(tempfile.gettempdir() + "/sanguity-no-such-root"), "a checkout")   # neither
        self.assertEqual(self.version_label(self.version_root({"HEAD": "ref: refs/heads/dev\n", "refs/heads/dev": sha}), "dev"), "0.3.0-dev (abc1234)")

    def test_version_the_image_says_its_own_version(self):
        self.assertEqual(self.version_label(self.version_root({"HEAD": "0" * 40}), "0.3.0"), "0.3.0")

    def test_version_me_and_the_command_agree_for_everyone_signed_in(self):
        import contextlib, io
        from server import manage
        sha = "abc1234def5678" + "0" * 26
        root = self.version_root({"HEAD": sha})
        from server import general
        with mock.patch.object(general, "ROOT", root):  # weakened: ROOT points at a made-up checkout so the version said for it can be checked; nothing checked is skipped
            for name in ("ben",):
                me = self.login(name).get("/api/me").json()
                self.assertEqual(me["label"], "0.3.0-dev (abc1234)", name)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                manage.run(["version"])
        self.assertEqual(out.getvalue().strip(), me["label"])
        self.assertEqual(client().get("/api/me").status_code, 401)   # signed out: no version to see

    def test_a_flow(self):   # runs first: it does the first-run setup the other tests rely on
        anon = client()
        self.assertTrue(anon.get("/api/setup").json()["needed"])
        self.assertEqual(anon.get("/api/setup").json()["password_min"], main.config.setting("PASSWORD_MIN_LENGTH"))   # setup's live count (#290)
        self.assertTrue(anon.get("/api/setup").json()["records"])   # the setup build's, which the first account will own (#498)
        self.assertEqual(anon.get("/api/me").status_code, 401)
        self.assertEqual(anon.get("/api/profiles/1/data").status_code, 401)

        # ---- first-run setup: wrong code, weak password, then the real thing
        bad = {"code": "NOPE-NOPE-NOPE", "username": "ben", "password": PW["ben"], "profile_name": "Ben"}
        self.assertEqual(anon.post("/api/setup", json=bad, headers=H).status_code, 403)
        weak = {**bad, "code": CODE, "password": "short"}
        self.assertEqual(anon.post("/api/setup", json=weak, headers=H).status_code, 400)
        # each refusal names its field (#501): the username's words in a password refusal mark the password
        for body, field in ((weak, "password"), ({**weak, "password": "benbenbenbenbenben"}, "password"),
                            ({**weak, "username": "b e n"}, "username")):
            r = anon.post("/api/setup", json=body, headers=H)
            self.assertEqual((r.status_code, r.json()["field"]), (400, field), r.text)
        # (#1428) the code typed without its dashes, or with spaces, is the code; a wrong one says where the real one is,
        # in the words of the way this server is deployed (TrueNAS: its app's Logs, not docker compose)
        with mock.patch.dict(os.environ, {"SANGUITY_DEPLOYMENT": "truenas"}):
            st = anon.get("/api/setup").json()
            self.assertIn("TrueNAS: Apps, Sanguity, then the Logs of its app container", st["where_code"])
            self.assertIn("setup-code.txt", st["where_code"])
            r = anon.post("/api/setup", json=bad, headers=H)
            self.assertIn("TrueNAS: Apps, Sanguity", r.json()["detail"])
            self.assertNotIn("docker compose", r.json()["detail"])
        for typed in (CODE.replace("-", "x"), CODE.replace("-", "")[:-1]):   # (not the code: still refused)
            self.assertEqual(anon.post("/api/setup", json={**weak, "code": typed}, headers=H).status_code, 403, typed)
        for typed in (CODE.replace("-", ""), CODE.replace("-", " ").lower(), " " + CODE + " "):
            r = anon.post("/api/setup", json={**weak, "code": typed}, headers=H)
            self.assertEqual(r.status_code, 400, typed)   # past the code, to the (weak) password
        r = anon.post("/api/setup", content=json.dumps({**bad, "code": CODE, "profile_name": "bad\ud800name"}).encode("ascii"),
                      headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400, r.text)   # #1569: lone surrogate in profile_name never 500s
        ben = client()
        r = ben.post("/api/setup", json={**bad, "code": CODE.lower()}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(anon.post("/api/setup", json={**bad, "code": CODE}, headers=H).status_code, 409)
        self.assertFalse(os.path.exists(os.path.join(TMP, "setup-code.txt")))   # the code's file is gone with it
        self.assertEqual([anon.get("/api/setup").json()[k] for k in ("needed", "records")], [False, False])

        me = ben.get("/api/me").json()
        self.assertTrue(me["user"]["is_admin"])
        self.assertEqual([(p["id"], p["name"], p["role"]) for p in me["profiles"]], [(1, "Ben", "owner")])

        # ---- the existing records came across, with documents behind the API
        data = whole(ben, 1)
        self.assertGreater(len(data["events"]), 100)
        urls = [d["url"] for d in data["details"].values() if isinstance(d, dict) and d.get("type") == "file"]
        self.assertTrue(urls and all(u.startswith("api/profiles/1/documents/") for u in urls), urls[:3])
        doc = ben.get("/" + urls[0])
        self.assertEqual(doc.status_code, 200)
        self.assertEqual(doc.headers["content-type"], "application/pdf")
        self.assertIn("script-src 'none'", doc.headers["content-security-policy"])
        self.assertIn("default-src 'none'", doc.headers["content-security-policy"])   # nothing fetched from elsewhere
        self.assertEqual(ben.get("/api/profiles/1/watch").status_code, 200)
        self.assertIn("visitWorkouts", ben.get("/api/profiles/1/settings").json())

        # ---- admins need a second factor of their own, except on a one-person install (issue #75)
        self.assertFalse(me["user"]["admin_needs_two_factor"])
        self.assertEqual(ben.get("/api/users").status_code, 200)   # the only account: no second factor needed
        self.assertTrue(ben.get("/api/outside").json()["admin"])   # (#1542) solo admin without 2FA still gets admin view
        self.assertIn("security", ben.get("/api/profiles/1/settings").json())
        self.assertTrue(ben.get("/api/profiles/1/labmaps").json()["can_change_every"])
        self.assertTrue(me["may_create_profiles"])
        r = ben.post("/api/users", json={"username": "alex"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["admin_needs_two_factor"])   # not alone any more
        alex_temp = r.json()["temporary_password"]
        self.assertEqual(ben.get("/api/users").json()["detail"], "admin_two_factor_required")
        self.assertTrue(ben.get("/api/me").json()["user"]["admin_needs_two_factor"])
        self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)   # only admin actions wait for it
        KEYS["ben"] = SoftKey()
        self.add_passkey(ben, PW["ben"], KEYS["ben"])
        self.assertEqual(ben.get("/api/users").status_code, 200)
        self.assertFalse(ben.get("/api/me").json()["user"]["admin_needs_two_factor"])

        # ---- two more accounts; a second profile; sharing
        # (#1430) a one-time password is easy to read aloud: four groups of four, lowercase letters and digits, none of
        # the look-alikes (l 1 o 0 i); and the first sign-in's own password isn't asked again while that sign-in is fresh
        self.assertRegex(alex_temp, r"^[a-hjkmnp-z2-9]{4}(-[a-hjkmnp-z2-9]{4}){3}$")
        # read aloud and typed in capitals, or with spaces for its dashes, it's the one-time password (the review of #1430)
        for typed in (alex_temp.upper(), alex_temp.replace("-", " ")):
            self.assertEqual(client().post("/api/login", json={"username": "alex", "password": typed}, headers=H).status_code, 200, typed)
        alex = self.login("alex", alex_temp)
        stale = self.login("alex", alex_temp)
        x = dbm.connect()
        x.execute("UPDATE sessions SET verified_at=? WHERE id=(SELECT MAX(id) FROM sessions)", (dbm.now() - 3600,))   # stale's: an hour ago
        x.close()
        r = stale.post("/api/me/password", json={"new": PW["alex"]}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Type the one-time password you signed in with, as Current password."))
        r = alex.post("/api/me/password", json={"new": PW["alex"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(alex.post("/api/me/password", json={"new": PW["alex"] + " 2"}, headers=H).status_code, 403)   # chosen: asked again
        sam = self.make_user(ben, "sam")
        self.assertEqual(alex.get("/api/me").json()["profiles"], [])
        self.assertEqual(alex.get("/api/profiles/1/data").status_code, 404)   # not shared: reported as not found
        self.assertEqual(alex.get("/" + urls[0]).status_code, 404)
        self.assertEqual(alex.get("/api/users").status_code, 403)              # not an admin

        r = alex.post("/api/profiles", json={"name": "Alex"}, headers=H)
        alex_pid = r.json()["id"]
        self.assertEqual(ben.get(f"/api/profiles/{alex_pid}/data").status_code, 404)   # admin sees no one else's records
        self.assertEqual(alex.get(f"/api/profiles/{alex_pid}/data").status_code, 204)  # exists, but no records yet

        # Ben shares his profile with Alex as viewer: Alex sees it, Sam still doesn't
        r = ben.put("/api/profiles/1/members", json={"username": "nobody-here", "role": "viewer"}, headers=H)   # no such account
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "No active account with that username. An admin can create it under Settings → Install → Accounts and sign-in."))
        self.assertEqual(ben.put("/api/profiles/1/members", json={"username": "alex", "role": "viewer"}, headers=H).status_code, 200)
        self.assertEqual(sorted(p["id"] for p in alex.get("/api/me").json()["profiles"]), sorted([1, alex_pid]))
        self.assertEqual(alex.get("/api/profiles/1/data").status_code, 200)
        self.assertEqual(alex.get("/" + urls[0]).status_code, 200)
        self.assertEqual(sam.get("/api/me").json()["profiles"], [])
        self.assertEqual(sam.get("/api/profiles/1/data").status_code, 404)
        self.assertEqual(sam.get("/" + urls[0]).status_code, 404)

        # a viewer can't share or rename, but sees who has access and as what (#168); someone without access doesn't;
        # a document id from another profile doesn't work
        self.assertEqual(alex.put("/api/profiles/1/members", json={"username": "sam", "role": "viewer"}, headers=H).status_code, 403)
        self.assertEqual(alex.patch("/api/profiles/1", json={"name": "x"}, headers=H).status_code, 403)
        self.assertEqual([(m["username"], m["role"]) for m in alex.get("/api/profiles/1/members").json()], [("alex", "viewer"), ("ben", "owner")])
        self.assertEqual(sam.get("/api/profiles/1/members").status_code, 404)
        doc_id = urls[0].rsplit("/", 1)[1]
        self.assertEqual(alex.get(f"/api/profiles/{alex_pid}/documents/{doc_id}").status_code, 404)
        # its size without its bytes, for the drawer's "Open the PDF" (#1113): the size it's sent at, and not logged as
        # opened; nothing for someone without access
        def opened():
            c = dbm.connect()
            try:
                return c.execute("SELECT COUNT(*) FROM activity WHERE action='document'").fetchone()[0]
            finally:
                c.close()
        before, head = opened(), alex.head("/" + urls[-1])
        self.assertEqual((head.status_code, head.headers["content-type"], head.content, opened()), (200, "application/pdf", b"", before))
        self.assertEqual(head.headers["content-length"], str(len(alex.get("/" + urls[-1]).content)))
        self.assertEqual(sam.head("/" + urls[0]).status_code, 404)

        # the last owner can't leave or be demoted
        self.assertEqual(ben.delete("/api/profiles/1/members/1", headers=H).status_code, 409)
        self.assertEqual(ben.put("/api/profiles/1/members", json={"username": "ben", "role": "viewer"}, headers=H).status_code, 409)
        # promote Alex to owner; then Alex can manage it and Ben may step down
        ben.put("/api/profiles/1/members", json={"username": "alex", "role": "owner"}, headers=H)
        self.assertEqual(len(alex.get("/api/profiles/1/members").json()), 2)
        self.assertEqual(ben.put("/api/profiles/1/members", json={"username": "ben", "role": "editor"}, headers=H).status_code, 200)
        self.assertEqual(ben.put("/api/profiles/1/members", json={"username": "sam", "role": "viewer"}, headers=H).status_code, 403)
        self.assertEqual(ben.get("/api/profiles/1/members").status_code, 200)   # an editor still sees who has access
        self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)
        alex.put("/api/profiles/1/members", json={"username": "ben", "role": "owner"}, headers=H)
        # a viewer may leave on their own
        alex.put("/api/profiles/1/members", json={"username": "sam", "role": "viewer"}, headers=H)
        self.assertEqual(sam.delete("/api/profiles/1/members/3", headers=H).status_code, 200)
        self.assertEqual(sam.get("/api/profiles/1/data").status_code, 404)

        # ---- sessions: list, revoke one, revoke others
        ben2 = self.login("ben")
        sess = ben.get("/api/sessions").json()
        self.assertEqual(len(sess), 2)
        other = next(s for s in sess if not s["current"])
        self.assertEqual(ben.delete(f"/api/sessions/{other['id']}", headers=H).status_code, 200)
        self.assertEqual(ben2.get("/api/me").status_code, 401)
        self.assertEqual(alex.delete(f"/api/sessions/{sess[0]['id']}", headers=H).status_code, 404)   # not Alex's
        ben3 = self.login("ben")
        self.assertEqual(ben.post("/api/sessions/revoke-others", headers=H).json()["revoked"], 1)
        self.assertEqual(ben3.get("/api/me").status_code, 401)

        # ---- admin: disabling signs the account out at once; reset gives a one-time password
        sam_id = next(u["id"] for u in ben.get("/api/users").json() if u["username"] == "sam")
        ben.patch(f"/api/users/{sam_id}", json={"disabled": True}, headers=H)
        self.assertEqual(sam.get("/api/me").status_code, 401)
        self.assertEqual(client().post("/api/login", json={"username": "sam", "password": PW["sam"]}, headers=H).status_code, 401)
        r = ben.patch(f"/api/users/{sam_id}", json={"disabled": False, "reset_password": True}, headers=H).json()
        self.assertEqual(self.login("sam", r["temporary_password"]).get("/api/me").json()["user"]["must_change_pw"], True)
        self.assertEqual(ben.patch("/api/users/1", json={"is_admin": False}, headers=H).status_code, 400)   # not on yourself

        # ---- password change signs out other devices and needs the current password
        alex2 = self.login("alex")
        self.assertEqual(alex.post("/api/me/password", json={"current": "wrong wrong wrong wrong", "new": "another long passphrase"}, headers=H).status_code, 403)
        r = alex.post("/api/me/password", json={"current": PW["alex"], "new": "another long passphrase"}, headers=H)
        self.assertEqual(r.json()["signed_out_elsewhere"], 1)
        self.assertEqual(alex2.get("/api/me").status_code, 401)
        self.assertEqual(alex.get("/api/me").status_code, 200)

        # ---- logout ends the session on the server
        self.assertEqual(ben.post("/api/logout", headers=H).status_code, 200)
        self.assertEqual(ben.get("/api/me").status_code, 401)

    def test_b_settings_seeded_by_the_build_once(self):   # after test_a_flow: profile 1 is Ben's and linked to the build
        ben = self.login("ben")
        built = os.path.join(TMP, "build", "settings.json")
        before = ben.get("/api/profiles/1/settings").json()
        self.assertTrue(before["visitWorkouts"])   # from the build's settings.json, the first time it was loaded
        with open(built, "w", encoding="utf-8") as f:
            f.write('{"sources": {"EXT": "Outside lab"}}')
        later = os.path.getmtime(built) + 5
        os.utime(built, (later, later))   # only settings.json changed, not data.json
        ben.get("/api/profiles/1/data")   # the rebuild is loaded, and settings changed in the app are kept (#35)
        self.assertEqual(ben.get("/api/profiles/1/settings").json(), before)
        data_file = os.path.join(TMP, "build", "data.json")   # a data.json restored with an older date is noticed too
        from server import crypto
        d = json.loads(crypto.read_file(data_file))   # the app encrypts the build at start-up
        d["source"] = "Restored copy"
        with open(data_file, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.utime(data_file, (later - 100000, later - 100000))
        self.assertEqual(ben.get("/api/profiles/1/data").json()["source"], "Restored copy")
        os.remove(built)                  # removing it changes nothing either
        self.assertEqual(ben.get("/api/profiles/1/settings").json(), before)

    def test_c_bad_build_keeps_app_up(self):   # after test_b: profile 1 is Ben's, linked to the build
        from server import profiles as prof
        built = os.path.join(TMP, "build", "data.json")
        with open(built, "rb") as f:
            good = f.read()
        ben = self.login("ben")
        db = dbm.connect()
        fresh = prof.create_profile(db, "Fresh", owner_id=1, linked_build=True)   # linked, no copy yet
        try:
            with open(built, "w", encoding="utf-8") as f:
                f.write("[1, 2, 3]")   # valid JSON, wrong shape
            later = os.path.getmtime(built) + 10
            os.utime(built, (later, later))
            with client() as restarted:   # startup with a bad build still comes up and serves sign-in
                self.assertEqual(restarted.get("/api/setup").status_code, 200)
            self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)   # keeps its last good copy
            r = ben.get(f"/api/profiles/{fresh}/data")
            self.assertEqual(r.status_code, 500)
            self.assertIn("isn't a Sanguity data file", r.json()["detail"])
            from server import manage
            with self.assertRaises(SystemExit) as e:   # `manage sync` says so and fails, instead of "up to date"
                manage.run(["sync"])
            self.assertIn("couldn't load the setup build", str(e.exception.code))
        finally:
            with open(built, "wb") as f:
                f.write(good)
            later = os.path.getmtime(built) + 20
            os.utime(built, (later, later))
            db.execute("DELETE FROM profiles WHERE id=?", (fresh,))
            db.close()
        self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)   # a fixed rebuild is picked up again

    def test_activity_log(self):   # after test_a_flow: Ben owns profile 1, which he shared along the way
        from server import accounts, activity
        ben = self.login("ben")
        log = lambda c, q="": c.get("/api/profiles/1/activity" + q).json()
        start = log(ben)[0]["id"] if log(ben) else 0
        newer = lambda entries: [e for e in entries if e["id"] > start]
        # viewing: once per session for the records, once per session for each document
        data = whole(ben, 1)
        ben.get("/api/profiles/1/data")
        doc = next(d["url"] for d in data["details"].values() if isinstance(d, dict) and d.get("type") == "file")
        ben.get("/" + doc)
        ben.get("/" + doc)
        mine = newer(log(ben))
        self.assertEqual([e["action"] for e in mine].count("view"), 1)
        self.assertEqual([e["action"] for e in mine].count("document"), 1)
        opened = next(e for e in mine if e["action"] == "document")
        self.assertEqual((opened["actor"], opened["detail"]), ("ben", {"title": "Prior authorization approved (PDF)"}))   # its record's title (#342); the demo's first file since documents 3 (owner OK 2026-12-14)
        self.login("ben").get("/api/profiles/1/data")   # a new session is a new view
        self.assertEqual([e["action"] for e in newer(log(ben))].count("view"), 2)
        # sharing and renaming are recorded with what changed
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='vic'").fetchone():
            accounts.create(db, "vic", password="vic has a long passphrase")
        db.close()
        ben.put("/api/profiles/1/members", json={"username": "vic", "role": "viewer"}, headers=H)
        ben.put("/api/profiles/1/members", json={"username": "vic", "role": "viewer"}, headers=H)   # no change, no entry
        ben.patch("/api/profiles/1", json={"name": "Ben (renamed)"}, headers=H)
        ben.patch("/api/profiles/1", json={"name": "Ben"}, headers=H)
        recent = newer(log(ben))
        shares = [e for e in recent if e["action"] == "share" and e["detail"]["username"] == "vic"]
        self.assertEqual([e["detail"] for e in shares], [{"username": "vic", "role": "viewer"}])
        self.assertEqual([e["detail"] for e in recent if e["action"] == "rename"],
                         [{"from": "Ben (renamed)", "to": "Ben"}, {"from": "Ben", "to": "Ben (renamed)"}])   # newest first
        # filters and paging
        self.assertTrue(all(e["action"] == "view" for e in log(ben, "?action=view")))
        self.assertTrue(all(e["actor_id"] == 1 for e in log(ben, "?actor=1")))
        page = log(ben, "?limit=2")
        self.assertEqual(len(page), 2)
        self.assertTrue(all(e["id"] < page[-1]["id"] for e in log(ben, f"?before={page[-1]['id']}")))
        # who may read it: owners of the profile; a viewer can't, and admins see account events only
        vic = self.login("vic", "vic has a long passphrase")
        self.assertEqual(vic.get("/api/profiles/1/activity").status_code, 403)
        self.assertEqual(vic.get("/api/activity").status_code, 403)
        accounts_log = ben.get("/api/activity").json()
        self.assertTrue(accounts_log and all(e["profile_id"] is None for e in accounts_log))
        self.assertTrue({"setup", "account.create", "password"} <= {e["action"] for e in accounts_log})
        self.assertFalse({"view", "document"} & {e["action"] for e in accounts_log})
        # old entries are pruned (at most once a day, when something is logged)
        db = dbm.connect()
        db.execute("INSERT INTO activity(at, actor, action) VALUES(?, 'old', 'password')", (dbm.now() - 400 * 86400,))
        dbm.meta_set(db, "activity_pruned", "0")
        activity.log(db, "password", actor="test")
        self.assertIsNone(db.execute("SELECT 1 FROM activity WHERE actor='old'").fetchone())
        db.close()

    def test_repair_ownerless(self):
        from server import accounts, profiles as prof
        db = dbm.connect()
        ids = {}
        for name in ("ola", "mia"):
            row = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = row[0] if row else accounts.create(db, name, password=f"{name} keeps a long passphrase")[0]
        pid = prof.create_profile(db, "Ola's", owner_id=ids["ola"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (ids["mia"], pid))
        ben = self.login("ben")
        ben.patch(f"/api/users/{ids['ola']}", json={"disabled": True, "force": True}, headers=H)   # now nobody can manage it
        listed = next(p for p in ben.get("/api/ownerless").json() if p["id"] == pid)
        self.assertEqual(set(listed), {"id", "name", "members"})   # names and members only, never records
        self.assertEqual([(m["username"], m["role"], m["disabled"]) for m in listed["members"]], [("mia", "viewer", 0), ("ola", "owner", 1)])
        self.assertNotIn(1, [p["id"] for p in ben.get("/api/ownerless").json()])   # profile 1 has an active owner
        # admins only, and only for profiles with no active owner
        mia = self.login("mia", "mia keeps a long passphrase")
        self.assertEqual(mia.get("/api/ownerless").status_code, 403)
        self.assertEqual(mia.post(f"/api/ownerless/{pid}/owner", json={"username": "mia"}, headers=H).status_code, 403)
        self.assertEqual(ben.post("/api/ownerless/1/owner", json={"username": "mia"}, headers=H).status_code, 409)
        self.assertEqual(ben.post(f"/api/ownerless/{pid}/owner", json={"username": "ola"}, headers=H).status_code, 404)   # disabled
        # repaired: the member is owner and can manage it again; it's off the list; both logs say so
        self.assertEqual(ben.post(f"/api/ownerless/{pid}/owner", json={"username": "mia"}, headers=H).status_code, 200)
        self.assertEqual(mia.get(f"/api/profiles/{pid}/members").status_code, 200)
        self.assertNotIn(pid, [p["id"] for p in ben.get("/api/ownerless").json()])
        shared = mia.get(f"/api/profiles/{pid}/activity?action=share").json()[0]
        self.assertEqual((shared["actor"], shared["detail"]), ("ben", {"username": "mia", "role": "owner", "from": "viewer", "repair": True}))
        self.assertEqual(ben.get("/api/activity").json()[0]["action"], "profile.repair")
        self.assertEqual(ben.get(f"/api/profiles/{pid}/data").status_code, 404)   # the admin still can't see its records
        # #314: its owners see whose account is disabled (ola: an owner who doesn't count as one), so the page knows that
        # mia changing her own role would be refused; someone who isn't an owner isn't told
        members = mia.get(f"/api/profiles/{pid}/members").json()
        self.assertEqual([(m["username"], m["role"], m["disabled"]) for m in members], [("mia", "owner", False), ("ola", "owner", True)])
        self.assertEqual(mia.put(f"/api/profiles/{pid}/members", json={"username": "mia", "role": "editor"}, headers=H).status_code, 409)
        row = db.execute("SELECT id FROM users WHERE username='nia'").fetchone()
        nia = row[0] if row else accounts.create(db, "nia", password="nia keeps a long passphrase")[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (nia, pid))
        listed = self.login("nia", "nia keeps a long passphrase").get(f"/api/profiles/{pid}/members").json()
        self.assertEqual([sorted(m) for m in listed], [["role", "user_id", "username"]] * 3)
        db.close()

    def test_remove_account(self):
        from server import accounts, manage, profiles as prof
        db = dbm.connect()
        ids = {}
        for name in ("rita", "kai", "lou"):
            row = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = row[0] if row else accounts.create(db, name, password=f"{name} keeps a long passphrase")[0]
        pid = prof.create_profile(db, "Rita's", owner_id=ids["rita"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (ids["kai"], pid))
        rita = self.login("rita", "rita keeps a long passphrase")
        rita.patch(f"/api/profiles/{pid}", json={"name": "Rita's records"}, headers=H)   # something in the log
        ben = self.login("ben")
        # only admins, and not themselves
        self.assertEqual(rita.request("DELETE", f"/api/users/{ids['kai']}", json={"confirm_name": "kai"}, headers=H).status_code, 403)
        self.assertEqual(ben.request("DELETE", "/api/users/1", json={"confirm_name": "ben"}, headers=H).status_code, 400)
        # its username typed exactly (#287): missing, or not quite it, removes nothing
        self.assertEqual(ben.request("DELETE", f"/api/users/{ids['rita']}", json={}, headers=H).status_code, 422)
        r = ben.request("DELETE", f"/api/users/{ids['rita']}", json={"confirm_name": "Rita"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, "Type the account's username exactly to confirm."))
        # a sole owner: asked first, then their profile is handed over in the same step
        r = ben.request("DELETE", f"/api/users/{ids['rita']}", json={"confirm_name": " rita "}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]["sole_owner_of"]), (409, ["Rita's records"]))
        self.assertEqual(ben.request("DELETE", f"/api/users/{ids['rita']}", json={"confirm_name": "rita", "hand_to": "nobody-here"}, headers=H).status_code, 404)
        r = ben.request("DELETE", f"/api/users/{ids['rita']}", json={"confirm_name": "rita", "hand_to": "kai"}, headers=H)
        self.assertEqual((r.status_code, r.json()["handed_over"]), (200, ["Rita's records"]))
        # gone: can't sign in, signed out, not in sharing lists; the other member is unaffected and now owns it
        self.assertEqual(client().post("/api/login", json={"username": "rita", "password": "rita keeps a long passphrase"}, headers=H).status_code, 401)
        self.assertEqual(rita.get("/api/me").status_code, 401)
        kai = self.login("kai", "kai keeps a long passphrase")
        self.assertEqual([(m["username"], m["role"]) for m in kai.get(f"/api/profiles/{pid}/members").json()], [("kai", "owner")])
        self.assertNotIn("rita", [u["username"] for u in ben.get("/api/users").json()])
        # their past activity stays, marked as removed
        renamed = next(e for e in kai.get(f"/api/profiles/{pid}/activity").json() if e["action"] == "rename")
        self.assertEqual((renamed["actor"], renamed["actor_removed"]), ("rita", True))
        event = ben.get("/api/activity").json()[0]
        self.assertEqual((event["action"], event["detail"]["username"]), ("account.remove", "rita"))
        # --force leaves the profile without an owner; the command line works too
        pid2 = prof.create_profile(db, "Lou's", owner_id=ids["lou"])
        with self.assertRaises(SystemExit):
            manage.run(["remove-user", "lou"])   # asks for --hand-to or --force
        manage.run(["remove-user", "lou", "--force"])
        self.assertIsNone(db.execute("SELECT 1 FROM users WHERE username='lou'").fetchone())
        self.assertEqual(db.execute("SELECT COUNT(*) FROM memberships WHERE profile_id=?", (pid2,)).fetchone()[0], 0)
        db.close()

    def test_delete_profile(self):
        from server import accounts, manage, profiles as prof
        db = dbm.connect()
        ben = self.login("ben")
        for name in ("edna", "otto"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, password=f"{name} has quite a long passphrase")
        # a profile with records and a document from a folder outside the data folder (like real exports)
        src = os.path.join(TMP, "delete-src")
        os.makedirs(os.path.join(src, "docs"), exist_ok=True)
        with open(os.path.join(src, "docs", "letter.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 letter")
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": 1, "t": "2025-01-01T00:00:00", "k": "document", "title": "L"}],
                       "details": {"1": {"type": "file", "url": "docs/letter.pdf", "ext": "pdf"}}}, f)
        # one cut off before it's anybody's isn't there at all: nobody could open it, or delete it
        before = db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        db.execute("CREATE TEMP TRIGGER cut_off BEFORE INSERT ON main.memberships BEGIN SELECT RAISE(ABORT, 'cut off'); END")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "cut off"):
            prof.create_profile(db, "Half made", owner_id=1)
        db.execute("DROP TRIGGER cut_off")
        self.assertFalse(db.in_transaction)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], before)
        pid = prof.create_profile(db, "To be deleted", owner_id=1)
        prof.import_dataset(db, pid, src)
        ben.put(f"/api/profiles/{pid}/members", json={"username": "edna", "role": "editor"}, headers=H)
        ben.put(f"/api/profiles/{pid}/members", json={"username": "otto", "role": "viewer"}, headers=H)
        ben.get(f"/api/profiles/{pid}/data")   # something in its activity log
        # only an owner, and only with the exact name
        for who in ("edna", "otto"):
            c = self.login(who, f"{who} has quite a long passphrase")
            self.assertEqual(c.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": "To be deleted"}, headers=H).status_code, 403)
        self.assertEqual(ben.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": "to be deleted"}, headers=H).status_code, 400)
        r = ben.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": " To be deleted "}, headers=H)
        self.assertEqual((r.status_code, r.json()["unlinked_build"]), (200, False))
        # gone from disk and the database; the original files and other profiles are untouched
        self.assertFalse(os.path.exists(prof.profile_dir(pid)))
        for table in ("profiles WHERE id", "memberships WHERE profile_id", "documents WHERE profile_id", "activity WHERE profile_id",
                      "imports WHERE profile_id", "events WHERE profile_id", "series WHERE profile_id", "results WHERE profile_id"):
            self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}=?", (pid,)).fetchone()[0], 0, table)
        self.assertTrue(os.path.isfile(os.path.join(src, "docs", "letter.pdf")))
        self.assertEqual(ben.get(f"/api/profiles/{pid}/data").status_code, 404)
        self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)
        event = ben.get("/api/activity").json()[0]
        self.assertEqual((event["action"], event["detail"]), ("profile.delete", {"name": "To be deleted", "members": 3}))
        # a profile showing the setup build: deleting it unlinks the build, so the next start won't recreate it;
        # link-build loads it into a profile again on purpose
        linked = prof.create_profile(db, "Build copy", owner_id=1, linked_build=True)
        prof.sync_build(db, linked)
        r = ben.request("DELETE", f"/api/profiles/{linked}", json={"confirm_name": "Build copy"}, headers=H)
        self.assertTrue(r.json()["unlinked_build"])
        self.assertEqual(dbm.meta_get(db, "build_unlinked"), "1")
        again = prof.create_profile(db, "Build again", owner_id=1)
        manage.run(["link-build", str(again)])
        self.assertIsNone(dbm.meta_get(db, "build_unlinked"))
        self.assertGreater(len(ben.get(f"/api/profiles/{again}/data").json()["events"]), 100)
        ben.request("DELETE", f"/api/profiles/{again}", json={"confirm_name": "Build again"}, headers=H)
        dbm.meta_set(db, "build_unlinked", None)
        db.close()

    def test_export_and_import(self):
        import io, zipfile
        from server import accounts, manage, profiles as prof
        ben = self.login("ben")
        r = ben.get("/api/profiles/1/export")
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers["content-type"], "application/zip")
        self.assertRegex(r.headers["content-disposition"], r'attachment; filename="sanguity-[a-z0-9-]+-\d{8}\.zip"')
        z = zipfile.ZipFile(io.BytesIO(r.content))
        names = set(z.namelist())
        self.assertTrue({"data.json", "README.txt", "activity.json", "watch/daily.json"} <= names, names)
        self.assertIn("settings.json", names)   # always, so loading it back in restores them exactly (#35)
        data = json.loads(z.read("data.json"))
        links = [d["url"] for d in data["details"].values() if isinstance(d, dict) and d.get("type") == "file" and d.get("url")]
        self.assertTrue(links and all(u.split("#")[0] in names for u in links), links)   # every link points into the zip
        self.assertEqual(z.read(links[0].split("#")[0]), ben.get("/" + whole(ben, 1)["details"][
            next(k for k, d in data["details"].items() if isinstance(d, dict) and d.get("url") == links[0])]["url"]).content)
        self.assertIn("health records", z.read("README.txt").decode())
        self.assertEqual(ben.get("/api/profiles/1/activity?action=export").json()[0]["actor"], "ben")
        # who may: owners and editors, not viewers
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='vera'").fetchone():
            accounts.create(db, "vera", password="vera reads but never exports")
        ben.put("/api/profiles/1/members", json={"username": "vera", "role": "viewer"}, headers=H)
        vera = self.login("vera", "vera reads but never exports")
        self.assertEqual(vera.get("/api/profiles/1/export").status_code, 403)
        ben.put("/api/profiles/1/members", json={"username": "vera", "role": "editor"}, headers=H)
        self.assertEqual(vera.get("/api/profiles/1/export").status_code, 200)
        # an HTML record goes with the pictures and stylesheet it uses, and nothing else from its folder
        src = os.path.join(TMP, "export-html")
        os.makedirs(os.path.join(src, "docs", "v_files"), exist_ok=True)
        for rel, body in {"docs/v.htm": b'<link href="v_files/s.css" rel=stylesheet><img src="v_files/a%20b.png">',
                          "docs/v_files/s.css": b"p{}", "docs/v_files/a b.png": b"\x89PNG", "docs/private.txt": b"no"}.items():
            with open(os.path.join(src, *rel.split("/")), "wb") as f:
                f.write(body)
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": 1, "t": "2025-01-01T00:00:00", "k": "document", "title": "V"}],
                       "details": {"1": {"type": "file", "url": "docs/v.htm", "ext": "htm"}}}, f)
        hp = prof.create_profile(db, "HTML export", owner_id=1)
        prof.import_dataset(db, hp, src)
        hz = zipfile.ZipFile(io.BytesIO(ben.get(f"/api/profiles/{hp}/export").content))
        docs = sorted(n for n in hz.namelist() if n.startswith("documents/"))
        self.assertEqual([n.split("/", 2)[2] for n in docs], ["v.htm", "v_files/a b.png", "v_files/s.css"])
        # round trip: load the export into a new profile with the command line; everything matches
        archive = os.path.join(TMP, "export-1.zip")
        with open(archive, "wb") as f:
            f.write(r.content)
        manage.run(["create-profile", "Copy of Ben", "ben"])
        copy = db.execute("SELECT id FROM profiles WHERE name='Copy of Ben'").fetchone()[0]
        manage.run(["import", str(copy), archive])
        original, copied = whole(ben, 1), whole(ben, copy)
        self.assertEqual(len(copied["events"]), len(original["events"]))
        self.assertEqual(ben.get(f"/api/profiles/{copy}/settings").json(), ben.get("/api/profiles/1/settings").json())
        self.assertEqual(ben.get(f"/api/profiles/{copy}/watch").status_code, 200)
        doc_copy = next(d["url"] for d in copied["details"].values() if isinstance(d, dict) and d.get("type") == "file" and d.get("url"))
        self.assertEqual(ben.get("/" + doc_copy).content, z.read(links[0].split("#")[0]))
        # a zip with anything unexpected is refused
        bad = os.path.join(TMP, "bad.zip")
        with zipfile.ZipFile(bad, "w") as bz:
            bz.writestr("data.json", "{}")
            bz.writestr("../escape.txt", "x")
        with self.assertRaises(ValueError):
            from server import export
            export.import_archive(db, copy, bad)
        db.close()

    def test_pepper(self):
        """Password and recovery-code hashes can't be checked without the pepper (which the database holds only
        encrypted with the data key); hashes from before it still work, and passwords are upgraded at sign-in."""
        import hashlib, secrets, time
        from server import accounts, atrest, crypto, twofactor
        db = dbm.connect()
        stored = dbm.meta_get(db, "pepper")
        self.assertTrue(stored.startswith(crypto.FIELD))   # not readable from the database alone
        pepper = sec._pepper
        self.assertEqual(len(pepper), 32)
        self.assertEqual(atrest.load_pepper(db), pepper)   # made once, the same at every start
        # a password hash: Argon2id of HMAC(pepper, password); neither the password nor another pepper checks it
        pw = "pepper grinder on the windowsill"
        if not db.execute("SELECT 1 FROM users WHERE username='pep'").fetchone():
            accounts.create(db, "pep", password=pw)
        h = db.execute("SELECT pw_hash FROM users WHERE username='pep'").fetchone()[0]
        self.assertTrue(h.startswith(sec.PEPPERED + "$argon2id$"))
        self.assertTrue(sec.verify_password(h, pw))
        self.assertFalse(sec.needs_rehash(h))
        self.assertFalse(sec.verify_password(h[len(sec.PEPPERED):], pw))   # the Argon2 part alone, cracked as usual
        code = twofactor.new_recovery_codes()[0]
        ch = twofactor.recovery_hash(code)
        self.assertNotEqual(ch, twofactor.recovery_hash(code))   # a unique salt per code
        self.assertTrue(twofactor.recovery_matches(ch, code.upper()))
        self.assertFalse(twofactor.recovery_matches(ch, "abcd-efgh"))
        sec.set_pepper(secrets.token_bytes(32))
        try:
            self.assertFalse(sec.verify_password(h, pw))
            self.assertFalse(twofactor.recovery_matches(ch, code))
            sec.set_pepper(None)   # nothing is hashed without it
            with self.assertRaises(RuntimeError):
                sec.hash_password(pw)
            with self.assertRaises(RuntimeError):
                twofactor.recovery_hash(code)
        finally:
            sec.set_pepper(pepper)
        # a password hashed before the pepper still signs in, and is replaced by a peppered one as it does
        db.execute("UPDATE users SET pw_hash=? WHERE username='pep'", (sec._ph.hash(pw),))
        self.assertTrue(sec.needs_rehash(db.execute("SELECT pw_hash FROM users WHERE username='pep'").fetchone()[0]))
        self.assertEqual(client().post("/api/login", json={"username": "pep", "password": "not the password at all"}, headers=H).status_code, 401)
        self.login("pep", pw)
        h = db.execute("SELECT pw_hash FROM users WHERE username='pep'").fetchone()[0]
        self.assertTrue(h.startswith(sec.PEPPERED))
        self.login("pep", pw)
        # recovery codes from before the pepper (plain SHA-256) work until new ones are made, which are peppered
        uid = db.execute("SELECT id FROM users WHERE username='pep'").fetchone()[0]
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(secret), uid))
        old = ["ab2c-de3f", "gh4j-km5n"]
        db.execute("DELETE FROM recovery_codes WHERE user_id=?", (uid,))
        db.executemany("INSERT INTO recovery_codes(user_id, code_hash) VALUES(?, ?)",
                       [(uid, hashlib.sha256(c.replace("-", "").encode()).hexdigest()) for c in old])

        def with_code(code):
            t = client().post("/api/login", json={"username": "pep", "password": pw}, headers=H).json()["ticket"]
            return client().post("/api/login/code", json={"ticket": t, "code": code}, headers=H)
        r = with_code(old[1])
        self.assertEqual((r.status_code, r.json().get("recovery_codes_left")), (200, 1))
        self.assertEqual(with_code(old[1]).status_code, 401)   # once only
        new = accounts.new_recovery_codes(db, uid)
        rows = [r[0] for r in db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=?", (uid,))]
        self.assertTrue(len(rows) == 10 and all(r.startswith("h1:") for r in rows))
        self.assertEqual(with_code(old[0]).status_code, 401)   # replaced
        r = with_code(new[3])
        self.assertEqual((r.status_code, r.json().get("recovery_codes_left")), (200, 9))
        sec.throttle.clear(*list(sec.throttle._fails))
        # losing the pepper row never silently makes a new one that would lock everyone out
        db.execute("DELETE FROM meta WHERE k='pepper'")
        try:
            with self.assertRaises(SystemExit) as e:
                atrest.load_pepper(db)
            self.assertIn("missing", str(e.exception))
        finally:
            dbm.meta_set(db, "pepper", stored)
        self.assertEqual(atrest.load_pepper(db), pepper)
        db.execute("DELETE FROM users WHERE id=?", (uid,))
        db.close()

    def test_two_factor(self):
        import time
        from server import accounts, manage, twofactor
        step = lambda: int(time.time() // twofactor.PERIOD)
        code = lambda secret, ahead=0: twofactor._code(secret, step() + ahead)
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='tess'").fetchone():
            accounts.create(db, "tess", password="tess keeps a long passphrase")
        tess_id = db.execute("SELECT id FROM users WHERE username='tess'").fetchone()[0]
        tess = self.login("tess", "tess keeps a long passphrase")
        other = self.login("tess", "tess keeps a long passphrase")   # a second device, signed in before 2FA
        # turning it on: a secret to scan, confirmed with a first code, then 10 recovery codes shown once
        self.assertFalse(tess.get("/api/me/2fa").json()["on"])
        started = tess.post("/api/me/2fa/start", json={"password": "tess keeps a long passphrase"}, headers=H).json()
        secret = started["secret"]
        self.assertTrue(started["uri"].startswith("otpauth://totp/Sanguity:tess?") and "qr" not in started)   # the page draws it (qr.js, #495)
        # (#1435) started again before it's confirmed (the page reloaded): the same key, so the one scanned still works
        again = tess.post("/api/me/2fa/start", json={"password": "tess keeps a long passphrase"}, headers=H).json()
        self.assertEqual((again["secret"], again["uri"]), (secret, started["uri"]))
        # …but only while it's new (PENDING_KEEP): one waiting longer, which someone else may have seen, isn't given again
        from server import crypto as crypto1435
        x = dbm.connect()
        x.execute("UPDATE users SET totp_pending=? WHERE id=?", (crypto1435.enc(f"{secret}@{dbm.now() - main.PENDING_KEEP - 1}"), tess_id))
        x.close()
        secret = tess.post("/api/me/2fa/start", json={"password": "tess keeps a long passphrase"}, headers=H).json()["secret"]
        self.assertNotEqual(secret, again["secret"])
        self.assertEqual(tess.post("/api/me/2fa/confirm", json={"code": "000000", "password": "tess keeps a long passphrase"}, headers=H).status_code, 400)
        first_code = code(secret)   # kept: the same code must not work again
        r = tess.post("/api/me/2fa/confirm", json={"code": first_code, "password": "tess keeps a long passphrase"}, headers=H)
        recovery = r.json()["recovery_codes"]
        self.assertEqual(len(recovery), 10)
        self.assertTrue(tess.get("/api/me").json()["user"]["two_factor"])
        self.assertEqual(tess.get("/api/me").json()["password_min"], 8)
        # signing in: the password alone gives a ticket, not a session
        c = client()
        first = c.post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase"}, headers=H).json()
        self.assertTrue(first["two_factor"])
        self.assertEqual(c.get("/api/me").status_code, 401)
        self.assertEqual(c.post("/api/login/code", json={"ticket": first["ticket"], "code": first_code}, headers=H).status_code, 401)   # already used
        self.assertEqual(c.post("/api/login/code", json={"ticket": "made-up", "code": code(secret, 1)}, headers=H).status_code, 401)
        self.assertEqual(c.post("/api/login/code", json={"ticket": first["ticket"], "code": code(secret, 1)}, headers=H).status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 200)
        # five wrong codes and the ticket is gone, even before the throttle
        c2 = client()
        t = c2.post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase"}, headers=H).json()["ticket"]
        for _ in range(5):
            c2.post("/api/login/code", json={"ticket": t, "code": "123456"}, headers=H)
        self.assertIn(c2.post("/api/login/code", json={"ticket": t, "code": code(secret, 1)}, headers=H).status_code, (401, 429))
        sec.throttle.clear(*list(sec.throttle._fails))
        # a recovery code: works once, signs out every other session, says how many are left
        c3 = client()
        t = c3.post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase"}, headers=H).json()["ticket"]
        r = c3.post("/api/login/code", json={"ticket": t, "code": recovery[0].upper().replace("-", " ")}, headers=H)
        self.assertEqual((r.status_code, r.json().get("recovery_codes_left")), (200, 9))
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(tess.get("/api/me").status_code, 401)
        t = client().post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase"}, headers=H).json()["ticket"]
        self.assertEqual(client().post("/api/login/code", json={"ticket": t, "code": recovery[0]}, headers=H).status_code, 401)
        # with 2FA on, an 8-character password is allowed; turning 2FA off then asks for a 12-character one
        tess = c3
        r = tess.post("/api/me/password", json={"current": "tess keeps a long passphrase", "new": "kq7 zv3m"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(tess.post("/api/me/2fa/off", json={"password": "wrong password!!"}, headers=H).status_code, 403)
        # every other device signed out, and the reply says how many, so the page can say it (#1198)
        x = dbm.connect()
        uid = x.execute("SELECT id FROM users WHERE username='tess'").fetchone()[0]
        for t in ("tess-1198-a", "tess-1198-b"):
            x.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, verified_at) VALUES(?, ?, ?, ?, ?, ?)",
                       (t, uid, dbm.now(), dbm.now(), dbm.now() + 86400, dbm.now()))
        x.close()
        r = tess.post("/api/me/2fa/off", json={"password": "kq7 zv3m"}, headers=H)
        self.assertEqual((r.status_code, r.json()["must_change_pw"], r.json().get("signed_out_elsewhere")), (200, True, 2), r.text)
        self.assertTrue(tess.get("/api/me").json()["user"]["must_change_pw"])
        # held for a short password (not a one-time one): asked for, it's "your current password" (the review of #1430)
        x = dbm.connect()
        x.execute("UPDATE sessions SET verified_at=0 WHERE user_id=?", (tess_id,))
        x.close()
        r = tess.post("/api/me/password", json={"new": "kq7 zv3m and more words"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "Type your current password, as Current password."))
        x = dbm.connect()
        x.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now(), tess_id))   # (fresh again, as the checks after expect)
        x.close()
        r = tess.post("/api/me/password", json={"current": "kq7 zv3m", "new": "kq7 zv3m ok"}, headers=H)
        self.assertEqual(r.status_code, 400)   # 12 characters again without the second factor (11 here)
        tess.post("/api/me/password", json={"current": "kq7 zv3m", "new": "tess keeps a long passphrase 2"}, headers=H)
        self.assertEqual(client().post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase 2"},
                                       headers=H).json(), {"must_change_pw": False})   # no second step any more
        # require it for everyone: only an admin who has it on can (any admin action needs it, with other accounts
        # around); others must set it up before seeing records
        ben = self.login("ben")
        if not db.execute("SELECT 1 FROM users WHERE username='uma'").fetchone():
            accounts.create(db, "uma", password="uma keeps a long passphrase")
        uma = self.login("uma", "uma keeps a long passphrase")
        db.execute("UPDATE users SET is_admin=1 WHERE id=?", (tess_id,))
        self.assertEqual(tess.patch("/api/settings", json={"require_2fa": True}, headers=H).json()["detail"], "admin_two_factor_required")
        secret = tess.post("/api/me/2fa/start", json={"password": "tess keeps a long passphrase 2"}, headers=H).json()["secret"]
        tess.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "tess keeps a long passphrase 2"}, headers=H)
        self.assertEqual(tess.patch("/api/settings", json={"require_2fa": True}, headers=H).status_code, 200)
        try:
            self.assertEqual(uma.get("/api/profiles/1/data").json()["detail"], "two_factor_required")
            self.assertTrue(uma.get("/api/me").json()["user"]["needs_two_factor"])
            self.assertEqual(uma.post("/api/me/2fa/start", json={"password": "uma keeps a long passphrase"}, headers=H).status_code, 200)   # setting it up is still allowed
            # (#1435) a key waiting to be confirmed goes with a password change, and with an admin's reset
            pending = lambda: dbm.connect().execute("SELECT totp_pending FROM users WHERE username='uma'").fetchone()[0]   # noqa: E731
            self.assertIsNotNone(pending())
            r = uma.post("/api/me/password", json={"current": "uma keeps a long passphrase", "new": "uma keeps another passphrase"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNone(pending())
            from server import crypto as crypto1435
            x = dbm.connect()   # an admin's reset of another account, vic, with one waiting
            vid = accounts.create(x, "vic1435")[0]
            x.execute("UPDATE users SET totp_pending=? WHERE id=?", (crypto1435.enc(f"ABCDEFGHIJKLMNOP@{dbm.now()}"), vid))
            accounts.set_temp_password(x, vid)
            self.assertIsNone(x.execute("SELECT totp_pending FROM users WHERE id=?", (vid,)).fetchone()[0])
            x.close()
            self.assertEqual(ben.get("/api/profiles/1/data").status_code, 200)   # Ben's passkey counts
            self.assertEqual(tess.post("/api/me/2fa/off", json={"password": "tess keeps a long passphrase 2"}, headers=H).status_code, 409)
        finally:
            tess.patch("/api/settings", json={"require_2fa": False}, headers=H)
        self.assertEqual(uma.get("/api/profiles/1/data").status_code, 404)   # past the gate: just not shared
        # an admin's list says which second factor each has, for what turning it off removes (#536)
        listed = {u["username"]: (u["two_factor"], u["authenticator_app"], u["passkeys"]) for u in ben.get("/api/users").json()}
        self.assertEqual(listed["tess"], (1, 1, 0))
        self.assertEqual(listed["ben"][::2], (1, 1))
        # an admin, or the command line, can turn someone's off (lost phone and codes): signed out everywhere
        self.assertEqual(ben.patch(f"/api/users/{tess_id}", json={"disable_2fa": True}, headers=H).status_code, 200)
        self.assertEqual(next(u for u in ben.get("/api/users").json() if u["username"] == "tess")["authenticator_app"], 0)
        self.assertEqual(tess.get("/api/me").status_code, 401)
        self.assertEqual(client().post("/api/login", json={"username": "tess", "password": "tess keeps a long passphrase 2"},
                                       headers=H).json(), {"must_change_pw": False})
        manage.run(["disable-2fa", "tess"])
        actions = {r[0] for r in db.execute("SELECT action FROM activity WHERE profile_id IS NULL")}
        self.assertTrue({"2fa.on", "2fa.off", "2fa.recovery", "2fa.reset", "settings.require_2fa"} <= actions)
        db.execute("UPDATE users SET is_admin=0 WHERE id=?", (tess_id,))
        db.close()

    def test_admin_second_factor_and_fresh_check(self):   # ASVS 4.3.1 and 4.3.3 (issue #75)
        import time
        from server import accounts, config, manage, twofactor
        code = lambda secret, ahead=0: twofactor._code(secret, int(time.time() // twofactor.PERIOD) + ahead)
        db = dbm.connect()
        for name, admin in (("ada", True), ("ivo", False)):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, is_admin=admin, password=f"{name} keeps a long passphrase")
        ada_id, ivo_id = (db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone()[0] for n in ("ada", "ivo"))
        ivo = self.login("ivo", "ivo keeps a long passphrase")   # a passkey before Ada resets the password, below
        self.add_passkey(ivo, "ivo keeps a long passphrase", ivo_key := SoftKey())
        ada = self.login("ada", "ada keeps a long passphrase")
        # an admin without a second factor can't use any admin action, and is told to set one up
        self.assertTrue(ada.get("/api/me").json()["user"]["admin_needs_two_factor"])
        with self.assertLogs("sanguity.security", "WARNING") as logged:
            for method, path, body in (("GET", "/api/users", None), ("POST", "/api/users", {"username": "nobody-new"}),
                                       ("PATCH", f"/api/users/{ivo_id}", {"disabled": True}), ("GET", "/api/activity", None),
                                       ("GET", "/api/ownerless", None), ("GET", "/api/settings", None),
                                       ("PATCH", "/api/settings", {"require_2fa": False}), ("GET", "/api/security/notice", None),
                                       ("DELETE", f"/api/users/{ivo_id}", {})):
                r = ada.request(method, path, json=body, headers=H)
                self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"), path)
        self.assertIn('"need":"admin second factor"', logged.output[0])
        self.assertEqual(ada.get("/api/profiles/1/data").status_code, 404)   # the rest of the account works
        # an authenticator app is enough
        secret = ada.post("/api/me/2fa/start", json={"password": "ada keeps a long passphrase"}, headers=H).json()["secret"]
        self.assertEqual(ada.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "ada keeps a long passphrase"}, headers=H).status_code, 200)
        self.assertEqual(ada.get("/api/users").status_code, 200)
        self.assertFalse(ada.get("/api/me").json()["user"]["admin_needs_two_factor"])

        # the most powerful actions need a fresh check; signing in counts, for REAUTH_MINUTES
        stale = lambda: db.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now() - config.setting("REAUTH_MINUTES") * 60 - 1, ada_id))
        stale()
        powerful = ({"reset_password": True}, {"disable_2fa": True}, {"is_admin": True})
        for body in powerful:
            r = ada.patch(f"/api/users/{ivo_id}", json=body, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"), body)
        r = ada.post("/api/users", json={"username": "new-admin", "is_admin": True}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertIsNone(db.execute("SELECT 1 FROM users WHERE username='new-admin'").fetchone())
        self.assertFalse(db.execute("SELECT is_admin FROM users WHERE id=?", (ivo_id,)).fetchone()[0])   # nothing changed
        # disabling a non-sole-owner still doesn't ask; enabling a disabled account does (#1564)
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"disabled": True}, headers=H).status_code, 200)
        r = ada.patch(f"/api/users/{ivo_id}", json={"disabled": False}, headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, "reauth_required"))
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ivo_id,)).fetchone()[0], 1)
        # the password renews it
        with self.assertLogs("sanguity.security", "WARNING") as logged:
            self.assertEqual(ada.post("/api/me/reauth", json={"secret": "not my password at all"}, headers=H).status_code, 403)
        self.assertIn('"event":"reauth.fail"', logged.output[0])
        r = ada.post("/api/me/reauth", json={"secret": "ada keeps a long passphrase"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["until"], dbm.now() + config.setting("REAUTH_MINUTES") * 60, delta=5)
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"disabled": False}, headers=H).status_code, 200)
        r = ada.patch(f"/api/users/{ivo_id}", json={"reset_password": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("temporary_password", r.json())
        # so does a code from the app, once
        stale()
        c = code(secret, 1)
        self.assertEqual(ada.post("/api/me/reauth", json={"secret": "000000"}, headers=H).status_code, 403)
        self.assertEqual(ada.post("/api/me/reauth", json={"secret": c}, headers=H).status_code, 200)
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"is_admin": True}, headers=H).status_code, 200)
        stale()
        r = ada.patch(f"/api/users/{ivo_id}", json={"is_admin": False}, headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, "reauth_required"))   # taking admin away asks (#1564)
        self.assertEqual(db.execute("SELECT is_admin FROM users WHERE id=?", (ivo_id,)).fetchone()[0], 1)
        self.assertEqual(ada.post("/api/me/reauth", json={"secret": "ada keeps a long passphrase"}, headers=H).status_code, 200)
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"is_admin": False}, headers=H).status_code, 200)
        stale()
        self.assertEqual(ada.post("/api/me/reauth", json={"secret": c}, headers=H).status_code, 403)   # already used
        # and a passkey of the account's own
        key = SoftKey()
        self.add_passkey(ada, "ada keeps a long passphrase", key)
        stale()
        o = ada.post("/api/me/reauth/passkey/options", headers=O).json()
        r = ada.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": SoftKey().get(o["options"])}, headers=O)
        from server import passkeys
        # a passkey Sanguity doesn't know: refused with why, 403 and not 401, which the pages take for signed out (#1224)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, passkeys.STALE), r.text)
        self.assertEqual(ada.get("/api/me").status_code, 200)   # still signed in
        # it must verify the person (#930): the options ask for it, and a bare tap (user verification clear) isn't taken
        o = ada.post("/api/me/reauth/passkey/options", headers=O).json()
        self.assertEqual(o["options"]["userVerification"], "required")
        r = ada.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": key.get(o["options"], verified=False)}, headers=O)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("check it's you", r.json()["detail"])
        self.assertEqual(ada.post("/api/users", json={"username": "new-admin-930", "is_admin": True}, headers=H).json()["detail"], "reauth_required")
        # nor with a sign-in's challenge, which after the password asks for it only where the passkey can
        t = client().post("/api/login", json={"username": "ada", "password": "ada keeps a long passphrase"}, headers=H).json()["ticket"]
        o = client().post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
        self.assertEqual(o["options"]["userVerification"], "preferred")
        r = ada.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": key.get(o["options"], verified=False)}, headers=O)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(ada.post("/api/users", json={"username": "new-admin-930", "is_admin": True}, headers=H).json()["detail"], "reauth_required")
        o = ada.post("/api/me/reauth/passkey/options", headers=O).json()
        r = ada.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": key.get(o["options"])}, headers=O)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(ada.post("/api/users", json={"username": "new-admin", "is_admin": True}, headers=H).status_code, 200)
        # someone else's passkey doesn't renew this session
        stale()
        o = ada.post("/api/me/reauth/passkey/options", headers=O).json()
        self.assertEqual(ada.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": ivo_key.get(o["options"])},
                                  headers=O).status_code, 403)
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"disable_2fa": True}, headers=H).json()["detail"], "reauth_required")
        # a session from before the fresh check existed asks too; a new sign-in doesn't
        db.execute("UPDATE sessions SET verified_at=NULL WHERE user_id=?", (ada_id,))
        self.assertEqual(ada.patch(f"/api/users/{ivo_id}", json={"disable_2fa": True}, headers=H).json()["detail"], "reauth_required")
        c2 = client()
        t = c2.post("/api/login", json={"username": "ada", "password": "ada keeps a long passphrase"}, headers=H).json()["ticket"]
        o = c2.post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
        self.assertEqual(c2.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]), "ticket": t},
                                 headers=O).status_code, 200)
        self.assertEqual(c2.patch(f"/api/users/{ivo_id}", json={"disable_2fa": True}, headers=H).status_code, 200)
        # the command line stays the way back in: no second factor, no fresh check
        manage.run(["disable-2fa", "ada"])
        self.assertFalse(accounts.has_second_factor(db, db.execute("SELECT * FROM users WHERE id=?", (ada_id,)).fetchone()))
        for name in ("ada", "ivo", "new-admin"):   # leave the others' tests as they were
            db.execute("UPDATE users SET is_admin=0 WHERE username=?", (name,))
        db.execute("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE username IN ('ada', 'ivo', 'new-admin'))")
        db.close()

    def test_admin_without_second_factor_gets_member_view(self):   # #1542: non-admin routes don't leak admin view or powers
        import json, time
        from unittest import mock
        from server import accounts, crypto, labmap, outside, profiles as prof, settings, twofactor, updates
        code = lambda secret: twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        db = dbm.connect()
        ben = self.login("ben")
        ben_id = db.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
        no2fa_pw = "no2fa keeps a long passphrase"
        no2fa_id, _ = accounts.create(db, "no2fa1542", is_admin=True, password=no2fa_pw)
        own_pid = prof.create_profile(db, "Own Profile 1542", owner_id=no2fa_id)
        other_pid = prof.create_profile(db, "Other Profile 1542", owner_id=ben_id)
        c = self.login("no2fa1542", no2fa_pw)
        now = dbm.now()
        # Seed outside contacts for own profile, another profile, and install-level
        outside.record(db, own_pid, "own-1542.example.org", outside.LINK, actor="no2fa1542")
        outside.record(db, other_pid, "other-1542.example.org", outside.LINK, actor="ben")
        outside.record(db, None, "install-1542.example.org", outside.UPDATES, actor="ben")
        # Seed two global (every-profile) labmaps: one unrelated, one filing own_pid's saved series
        other_lm_id = db.execute(
            """INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            (labmap.lookup("manual", "Secret Other Test 1542", "mg/dL", ""), "manual",
             crypto.enc(json.dumps({"name": "Secret Other Test 1542", "unit": "mg/dL", "loinc": ""})),
             crypto.enc("Glucose"), ben_id, "ben", now, now)).lastrowid
        own_lm_id = db.execute(
            """INSERT INTO labmaps(lookup, importer, source, target, created_by, created_name, created, checked)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            (labmap.lookup("manual", "Own Filed Test 1542", "mg/dL", ""), "manual",
             crypto.enc(json.dumps({"name": "Own Filed Test 1542", "unit": "mg/dL", "loinc": ""})),
             crypto.enc("Glucose"), ben_id, "ben", now, now)).lastrowid
        own_imp_id = db.execute(
            "INSERT INTO imports(profile_id, at, origin, format) VALUES(?, ?, ?, ?)",
            (own_pid, now, "manual", "manual")).lastrowid
        db.execute(
            "INSERT INTO series(profile_id, import_id, body) VALUES(?, ?, ?)",
            (own_pid, own_imp_id,
             crypto.enc(json.dumps({"name": "Glucose", "reported": "Own Filed Test 1542", "unit": "mg/dL"}))))
        prev_profiles = settings.stored(db, "install").get("security.profiles")
        prev_updates = settings.stored(db, "install").get("updates.check")
        prev_cs = settings.stored(db, "install").get("experimental.connectedSources")
        prev_latest = dbm.meta_get(db, updates.META)
        made_pids = []
        try:
            settings.put(db, "security.profiles", "admins", by=ben_id)
            settings.put(db, "updates.check", True, by=ben_id)
            settings.put(db, "experimental.connectedSources", True, by=ben_id)
            dbm.meta_set(db, updates.META, json.dumps({"checked": now, "latest": "9.9.9", "url": updates.RELEASES_PAGE + "tag/v9.9.9"}))

            # 1. /api/me still flags is_admin + admin_needs_two_factor for the UI, but denies admin-only powers/views
            with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": "0.2.0"}):
                me = c.get("/api/me").json()
                ben_me = ben.get("/api/me").json()
            self.assertTrue(me["user"]["is_admin"])
            self.assertTrue(me["user"]["admin_needs_two_factor"])
            self.assertFalse(me["may_create_profiles"])
            self.assertIsNone(me["update"])
            self.assertTrue(ben_me["may_create_profiles"])
            self.assertEqual(ben_me["update"]["version"], "9.9.9")

            # Profile creation refused while security.profiles == "admins"
            r = c.post("/api/profiles", json={"name": "Refused 1542"}, headers=H)
            self.assertEqual(r.status_code, 403, r.text)
            r = ben.post("/api/profiles", json={"name": "Allowed 1542"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            made_pids.append(r.json()["id"])

            # 2. Outside connections (/api/outside and /api/outside/log): member's view only
            v = c.get("/api/outside").json()
            self.assertFalse(v["admin"])
            self.assertNotIn("switches", v)
            self.assertNotIn("updates", v)
            self.assertNotIn("directory", v)
            hl_hosts = {x["host"] for x in v["health_links"]}
            self.assertIn("own-1542.example.org", hl_hosts)
            self.assertNotIn("other-1542.example.org", hl_hosts)
            self.assertTrue(all(x["profile_name"] != "Other Profile 1542" for x in v["health_links"]))
            log = c.get("/api/outside/log").json()["contacts"]
            log_hosts = {x["host"] for x in log}
            self.assertIn("own-1542.example.org", log_hosts)
            self.assertNotIn("other-1542.example.org", log_hosts)
            self.assertNotIn("install-1542.example.org", log_hosts)
            self.assertTrue(all(x["profile"] not in (None, other_pid) for x in log))
            # Admin with 2FA sees the whole install
            bv = ben.get("/api/outside").json()
            self.assertTrue(bv["admin"])
            self.assertIn("switches", bv)
            self.assertIn("other-1542.example.org", {x["host"] for x in bv["health_links"]})
            blog_hosts = {x["host"] for x in ben.get("/api/outside/log").json()["contacts"]}
            self.assertTrue({"other-1542.example.org", "install-1542.example.org"} <= blog_hosts)

            # 3. Settings via own profile: no install-only values leaked on view, change, rename, reset
            merged = c.get(f"/api/profiles/{own_pid}/settings").json()
            self.assertNotIn("security", merged)
            self.assertNotIn("activity", merged)
            secs = c.get(f"/api/profiles/{own_pid}/settings/sections").json()["sections"]
            shown_keys = {s["key"]: s for sec in secs for s in sec["settings"]}
            self.assertNotIn("security.profiles", shown_keys)
            self.assertNotIn("activity.keepDays", shown_keys)
            for k, item in shown_keys.items():
                if settings.SETTINGS[k].scope == "install":
                    self.assertFalse(item["can_change"], k)
            r = c.put(f"/api/profiles/{own_pid}/settings/overview.keyLabs", json={"value": ["Glucose"]}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("security", r.json())
            r = c.put(f"/api/profiles/{own_pid}/settings/labNicknames/name", json={"name": "Glucose", "to": "Sugar"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("security", r.json())
            r = c.delete(f"/api/profiles/{own_pid}/settings/overview.keyLabs", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("security", r.json())
            r = c.post(f"/api/profiles/{own_pid}/settings/reset", json={"section": "overview"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("security", r.json()["settings"])
            # Direct install setting mutation via profile route still returns admin_two_factor_required
            r = c.put(f"/api/profiles/{own_pid}/settings/security.profiles", json={"value": "everyone"}, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"))
            r = c.delete(f"/api/profiles/{own_pid}/settings/security.profiles", headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"))
            r = c.post(f"/api/profiles/{own_pid}/settings/reset", json={"section": "security"}, headers=H)
            self.assertEqual(r.status_code, 403)
            # Admin with 2FA sees install settings
            self.assertIn("security", ben.get("/api/profiles/1/settings").json())
            ben_keys = {s["key"]: s for sec in ben.get("/api/profiles/1/settings/sections").json()["sections"] for s in sec["settings"]}
            self.assertTrue(ben_keys["security.profiles"]["can_change"])

            # 4. Labmaps via own profile: only matches filing own_pid, and without created_by / changed_by
            lm = c.get(f"/api/profiles/{own_pid}/labmaps").json()
            self.assertFalse(lm["can_change_every"])
            every_by_id = {m["id"]: m for m in lm["every"]}
            self.assertNotIn(other_lm_id, every_by_id)
            self.assertIn(own_lm_id, every_by_id)
            self.assertNotIn("created_by", every_by_id[own_lm_id])
            self.assertNotIn("changed_by", every_by_id[own_lm_id])
            # Admin with 2FA sees all every-profile labmaps and who made them
            blm = ben.get("/api/profiles/1/labmaps").json()
            self.assertTrue(blm["can_change_every"])
            b_every = {m["id"]: m for m in blm["every"]}
            self.assertIn(other_lm_id, b_every)
            self.assertEqual(b_every[other_lm_id]["created_by"], "ben")

            # 5. Connections list admin flag
            self.assertFalse(c.get(f"/api/profiles/{own_pid}/connections").json()["admin"])
            self.assertTrue(ben.get("/api/profiles/1/connections").json()["admin"])

            # 6. Once no2fa adds a second factor on the multi-account server, they get the admin view
            secret = c.post("/api/me/2fa/start", json={"password": no2fa_pw}, headers=H).json()["secret"]
            self.assertEqual(c.post("/api/me/2fa/confirm", json={"code": code(secret), "password": no2fa_pw}, headers=H).status_code, 200)
            self.assertTrue(c.get("/api/outside").json()["admin"])
            self.assertIn("other-1542.example.org", {x["host"] for x in c.get("/api/outside/log").json()["contacts"]})
            self.assertIn("security", c.get(f"/api/profiles/{own_pid}/settings").json())
            lm2 = c.get(f"/api/profiles/{own_pid}/labmaps").json()
            self.assertTrue(lm2["can_change_every"])
            self.assertIn(other_lm_id, {m["id"] for m in lm2["every"]})
            self.assertEqual({m["id"]: m for m in lm2["every"]}[other_lm_id]["created_by"], "ben")
            self.assertTrue(c.get("/api/me").json()["may_create_profiles"])
            self.assertTrue(c.get(f"/api/profiles/{own_pid}/connections").json()["admin"])
            r = c.post("/api/profiles", json={"name": "Allowed After 2FA 1542"}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            made_pids.append(r.json()["id"])
        finally:
            for key, prev in (("security.profiles", prev_profiles), ("updates.check", prev_updates),
                              ("experimental.connectedSources", prev_cs)):
                if prev is None:
                    settings.clear(db, [key], "install")
                else:
                    settings.put(db, key, prev, by=ben_id)
            dbm.meta_set(db, updates.META, prev_latest)
            db.execute("DELETE FROM labmaps WHERE id IN (?, ?)", (other_lm_id, own_lm_id))
            db.execute("DELETE FROM outside_contacts WHERE profile_id IN (?, ?) OR (profile_id IS NULL AND purpose=?)",
                       (own_pid, other_pid, outside.UPDATES))
            db.execute("DELETE FROM activity WHERE action=? AND (profile_id IN (?, ?) OR profile_id IS NULL)",
                       (outside.ACTION, own_pid, other_pid))
            for pid in (*made_pids, own_pid, other_pid):
                prof.delete_profile(db, pid)
            db.execute("DELETE FROM users WHERE id=?", (no2fa_id,))
            db.close()

    def test_admin_ways_into_records_need_the_fresh_check(self):   # #590: each gives an admin, or whoever they name, a profile
        from server import accounts, config, profiles as prof
        db = dbm.connect()
        ids = {}
        for name in ("wes", "zia"):
            row = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = row[0] if row else accounts.create(db, name, password=f"{name} keeps a long passphrase")[0]
        pid = prof.create_profile(db, "Wes's (590)", owner_id=ids["wes"])
        ben = self.login("ben")
        ben_id = db.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
        stale = lambda: db.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now() - config.setting("REAUTH_MINUTES") * 60 - 1, ben_id))
        refused = lambda r: self.assertEqual((r.status_code, r.json().get("detail")), (403, "reauth_required"), r.text)
        renew = lambda: self.assertEqual(ben.post("/api/me/reauth", json={"secret": PW["ben"]}, headers=H).status_code, 200)
        # disabling a profile's only owner (force): asked first as before, then the fresh check
        stale()
        self.assertEqual(ben.patch(f"/api/users/{ids['wes']}", json={"disabled": True}, headers=H).status_code, 409)
        refused(ben.patch(f"/api/users/{ids['wes']}", json={"disabled": True, "force": True}, headers=H))
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ids["wes"],)).fetchone()[0], 0)
        renew()
        self.assertEqual(ben.patch(f"/api/users/{ids['wes']}", json={"disabled": True, "force": True}, headers=H).status_code, 200)
        # giving the profile left without an owner a new one: oneself, or an account one may have just made
        stale()
        for who in ("ben", "zia"):
            refused(ben.post(f"/api/ownerless/{pid}/owner", json={"username": who}, headers=H))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM memberships WHERE profile_id=? AND user_id<>?", (pid, ids["wes"])).fetchone()[0], 0)
        self.assertEqual(ben.get(f"/api/profiles/{pid}/data").status_code, 404)
        renew()
        self.assertEqual(ben.post(f"/api/ownerless/{pid}/owner", json={"username": "zia"}, headers=H).status_code, 200)
        # removing an account and handing its profiles over
        stale()
        refused(ben.request("DELETE", f"/api/users/{ids['zia']}", json={"confirm_name": "zia", "hand_to": "ben"}, headers=H))
        self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["zia"],)).fetchone())
        self.assertIsNone(main.role_of(db, ben_id, pid))
        renew()
        r = ben.request("DELETE", f"/api/users/{ids['zia']}", json={"confirm_name": "zia", "hand_to": "ben"}, headers=H)
        self.assertEqual((r.status_code, r.json()["handed_over"]), (200, ["Wes's (590)"]))
        # enabling a disabled account, and removing an account that hands nothing over, also ask (#1564)
        stale()
        refused(ben.patch(f"/api/users/{ids['wes']}", json={"disabled": False}, headers=H))
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ids["wes"],)).fetchone()[0], 1)
        renew()
        self.assertEqual(ben.patch(f"/api/users/{ids['wes']}", json={"disabled": False}, headers=H).status_code, 200)
        db.execute("DELETE FROM profiles WHERE id=?", (pid,))
        stale()
        refused(ben.request("DELETE", f"/api/users/{ids['wes']}", json={"confirm_name": "wes", "hand_to": "ben"}, headers=H))
        self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["wes"],)).fetchone())
        renew()
        r = ben.request("DELETE", f"/api/users/{ids['wes']}", json={"confirm_name": "wes", "hand_to": "ben"}, headers=H)
        self.assertEqual((r.status_code, r.json()["handed_over"]), (200, []))
        db.close()

    def test_deleting_a_profile_needs_the_fresh_check(self):
        """An owner's delete, its name typed, asks them to confirm it's them; the wrong name is said first, and someone
        who isn't its owner is refused as before. Confirmed, it's deleted."""
        from server import config, profiles as prof
        db = dbm.connect()
        ben = self.login("ben")
        ben_id = db.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
        pid = prof.create_profile(db, "To confirm (fictional)", owner_id=ben_id)
        db.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now() - config.setting("REAUTH_MINUTES") * 60 - 1, ben_id))
        ask = lambda name: ben.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": name}, headers=H)
        there = lambda: db.execute("SELECT COUNT(*) FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        try:
            self.assertEqual(ask("another name").status_code, 400)
            r = ask("To confirm (fictional)")
            self.assertEqual((r.status_code, r.json().get("detail"), there()), (403, "reauth_required", 1))
            db.execute("UPDATE memberships SET role='editor' WHERE profile_id=?", (pid,))
            self.assertIn("owner role", ask("To confirm (fictional)").json()["detail"])
            db.execute("UPDATE memberships SET role='owner' WHERE profile_id=?", (pid,))
            self.assertEqual(ben.post("/api/me/reauth", json={"secret": PW["ben"]}, headers=H).status_code, 200)
            self.assertEqual((ask("To confirm (fictional)").status_code, there()), (200, 0))
        finally:
            db.close()

    def test_removing_demoting_and_enabling_accounts_need_the_fresh_check(self):   # #1564
        """Removing any account (plain, sole owner with force, or handing over), taking an admin's role away, and
        enabling a disabled account (including a disabled admin) all need a fresh check; invalid or sole-owner 409
        requests still fail before prompting."""
        from server import accounts, config, profiles as prof
        db = dbm.connect()
        ids = {}
        for name, is_admin in (("nora1564", False), ("omar1564", False), ("paul1564", True)):
            row = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = row[0] if row else accounts.create(db, name, is_admin=is_admin, password=f"{name} keeps a long passphrase")[0]
        pid = prof.create_profile(db, "Omar's (1564)", owner_id=ids["omar1564"])
        ben = self.login("ben")
        ben_id = db.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
        stale = lambda: db.execute("UPDATE sessions SET verified_at=? WHERE user_id=?", (dbm.now() - config.setting("REAUTH_MINUTES") * 60 - 1, ben_id))
        refused = lambda r: self.assertEqual((r.status_code, r.json().get("detail")), (403, "reauth_required"), r.text)
        renew = lambda: self.assertEqual(ben.post("/api/me/reauth", json={"secret": PW["ben"]}, headers=H).status_code, 200)
        try:
            # invalid removal requests fail before prompting for reauth
            stale()
            self.assertEqual(ben.request("DELETE", f"/api/users/{ben_id}", json={"confirm_name": "ben"}, headers=H).status_code, 400)
            self.assertEqual(ben.request("DELETE", f"/api/users/{ids['nora1564']}", json={"confirm_name": "wrong"}, headers=H).status_code, 400)
            self.assertEqual(ben.request("DELETE", "/api/users/999999", json={"confirm_name": "nobody"}, headers=H).status_code, 404)
            # removing an account that owns no profiles still needs the fresh check
            refused(ben.request("DELETE", f"/api/users/{ids['nora1564']}", json={"confirm_name": "nora1564"}, headers=H))
            self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["nora1564"],)).fetchone())
            renew()
            self.assertEqual(ben.request("DELETE", f"/api/users/{ids['nora1564']}", json={"confirm_name": "nora1564"}, headers=H).status_code, 200)
            self.assertIsNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["nora1564"],)).fetchone())
            # removing a sole owner: 409 sole_owner_of still comes before reauth; force needs the fresh check
            stale()
            r = ben.request("DELETE", f"/api/users/{ids['omar1564']}", json={"confirm_name": "omar1564"}, headers=H)
            self.assertEqual((r.status_code, r.json()["detail"]["sole_owner_of"]), (409, ["Omar's (1564)"]))
            refused(ben.request("DELETE", f"/api/users/{ids['omar1564']}", json={"confirm_name": "omar1564", "force": True}, headers=H))
            self.assertIsNotNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["omar1564"],)).fetchone())
            renew()
            self.assertEqual(ben.request("DELETE", f"/api/users/{ids['omar1564']}", json={"confirm_name": "omar1564", "force": True}, headers=H).status_code, 200)
            self.assertIsNone(db.execute("SELECT 1 FROM users WHERE id=?", (ids["omar1564"],)).fetchone())
            # disabling an admin and turning them back on both need the fresh check
            stale()
            refused(ben.patch(f"/api/users/{ids['paul1564']}", json={"disabled": True}, headers=H))   # (owner OK 2026-12-24)
            self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ids["paul1564"],)).fetchone()[0], 0)
            renew()   # (owner OK 2026-12-24)
            self.assertEqual(ben.patch(f"/api/users/{ids['paul1564']}", json={"disabled": True}, headers=H).status_code, 200)   # (owner OK 2026-12-24): once confirmed, where an old sign-in did before
            stale()
            refused(ben.patch(f"/api/users/{ids['paul1564']}", json={"disabled": False}, headers=H))
            self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ids["paul1564"],)).fetchone()[0], 1)
            renew()
            self.assertEqual(ben.patch(f"/api/users/{ids['paul1564']}", json={"disabled": False}, headers=H).status_code, 200)
            self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (ids["paul1564"],)).fetchone()[0], 0)
            # taking an admin's role away needs the fresh check
            stale()
            refused(ben.patch(f"/api/users/{ids['paul1564']}", json={"is_admin": False}, headers=H))
            self.assertEqual(db.execute("SELECT is_admin FROM users WHERE id=?", (ids["paul1564"],)).fetchone()[0], 1)
            renew()
            self.assertEqual(ben.patch(f"/api/users/{ids['paul1564']}", json={"is_admin": False}, headers=H).status_code, 200)
            self.assertEqual(db.execute("SELECT is_admin FROM users WHERE id=?", (ids["paul1564"],)).fetchone()[0], 0)
        finally:
            db.execute("DELETE FROM profiles WHERE id=?", (pid,))
            db.execute("DELETE FROM users WHERE username IN ('nora1564', 'omar1564', 'paul1564')")
            db.close()

    def test_concurrent_admins_cannot_leave_install_without_admin(self):   # #1565
        """Two admins who demote, disable or remove each other at the same moment can't both succeed and leave the
        install with no active admin: one succeeds (200), the other is refused (403/409), and multi-field edits stay
        atomic."""
        import threading
        from server import accounts, crypto, twofactor
        db = dbm.connect()
        other_admins = [r[0] for r in db.execute("SELECT id FROM users WHERE is_admin=1")]
        real_fresh, real_sole = main.fresh, accounts.sole_owned

        def active_admins():
            return db.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND disabled=0").fetchone()[0]

        def make_pair():
            db.execute("DELETE FROM users WHERE username IN ('adm1565a', 'adm1565b')")
            db.execute("UPDATE users SET is_admin=0")
            ids, clients = {}, {}
            for name in ("adm1565a", "adm1565b"):
                pw = f"{name} keeps a long passphrase"
                ids[name] = accounts.create(db, name, is_admin=True, password=pw)[0]
                clients[name] = self.login(name, pw)
                db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), ids[name]))
            self.assertEqual(active_admins(), 2)
            return ids, clients

        def together(send):
            """Hold each of two concurrent admin requests right before its write until the other is there too."""
            met, seen, lock = threading.Barrier(2), set(), threading.Lock()

            def wait_once():
                tid = threading.get_ident()
                with lock:
                    hold = tid not in seen and len(seen) < 2
                    if hold:
                        seen.add(tid)
                if hold:
                    met.wait(timeout=5)

            def wrapped_fresh(*a, **kw):
                r = real_fresh(*a, **kw)
                wait_once()
                return r

            def wrapped_sole(*a, **kw):
                r = real_sole(*a, **kw)
                wait_once()
                return r

            out = [None, None]
            with mock.patch.object(main, "fresh", wrapped_fresh), mock.patch.object(accounts, "sole_owned", wrapped_sole):   # weakened: barrier wrapper calls real fresh/sole_owned unchanged to align both threads before the write
                threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, send(i))) for i in (0, 1)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            return out

        try:
            # 1. Mutual demotion
            ids, c = make_pair()
            got = together(lambda i: (c["adm1565a"].patch(f"/api/users/{ids['adm1565b']}", json={"is_admin": False}, headers=H)
                                      if i == 0 else c["adm1565b"].patch(f"/api/users/{ids['adm1565a']}", json={"is_admin": False}, headers=H)).status_code)
            self.assertEqual(got.count(200), 1, got)
            self.assertIn(max(got), (403, 409), got)
            self.assertEqual(active_admins(), 1)

            # 2. Mutual disable
            ids, c = make_pair()
            got = together(lambda i: (c["adm1565a"].patch(f"/api/users/{ids['adm1565b']}", json={"disabled": True}, headers=H)
                                      if i == 0 else c["adm1565b"].patch(f"/api/users/{ids['adm1565a']}", json={"disabled": True}, headers=H)).status_code)
            self.assertEqual(got.count(200), 1, got)
            self.assertIn(max(got), (403, 409), got)
            self.assertEqual(active_admins(), 1)

            # 3. Mutual removal
            ids, c = make_pair()
            got = together(lambda i: (c["adm1565a"].request("DELETE", f"/api/users/{ids['adm1565b']}", json={"confirm_name": "adm1565b"}, headers=H)
                                      if i == 0 else c["adm1565b"].request("DELETE", f"/api/users/{ids['adm1565a']}", json={"confirm_name": "adm1565a"}, headers=H)).status_code)
            self.assertEqual(got.count(200), 1, got)
            self.assertIn(max(got), (403, 409), got)
            self.assertEqual(active_admins(), 1)

            # 4. Mixed: one demotes while the other disables
            ids, c = make_pair()
            got = together(lambda i: (c["adm1565a"].patch(f"/api/users/{ids['adm1565b']}", json={"is_admin": False}, headers=H)
                                      if i == 0 else c["adm1565b"].patch(f"/api/users/{ids['adm1565a']}", json={"disabled": True}, headers=H)).status_code)
            self.assertEqual(got.count(200), 1, got)
            self.assertIn(max(got), (403, 409), got)
            self.assertEqual(active_admins(), 1)

            # 5. Atomic multi-field edit: a rejected demotion + password reset must not partially reset the winner's password
            ids, c = make_pair()
            got = together(lambda i: (c["adm1565a"].patch(f"/api/users/{ids['adm1565b']}", json={"is_admin": False}, headers=H)
                                      if i == 0 else c["adm1565b"].patch(f"/api/users/{ids['adm1565a']}", json={"is_admin": False, "reset_password": True}, headers=H)).status_code)
            self.assertEqual(got.count(200), 1, got)
            self.assertIn(max(got), (403, 409), got)
            self.assertEqual(active_admins(), 1)
            a_row = db.execute("SELECT is_admin, must_change_pw FROM users WHERE id=?", (ids["adm1565a"],)).fetchone()
            if got[0] == 200:
                self.assertEqual((a_row["is_admin"], a_row["must_change_pw"]), (1, 0))
            else:
                self.assertEqual((a_row["is_admin"], a_row["must_change_pw"]), (0, 1))
        finally:
            db.execute("DELETE FROM users WHERE username IN ('adm1565a', 'adm1565b')")
            for aid in other_admins:
                db.execute("UPDATE users SET is_admin=1 WHERE id=?", (aid,))
            db.close()

    def test_a_phone_secret_ends_with_its_makers_access(self):   # #929
        """The profile's phone upload secret, made by an editor, is taken away when they lose access to change the
        profile: removed, made a viewer, or their account disabled; the receiver is no longer given it, so their phone
        can't upload; the profile's activity says so, and Sharing's Remove can say it beforehand (members' phone_secret).
        A secret someone else made stays; one an older version left (its maker without access) goes at start-up."""
        from unittest import mock
        from server import accounts, crypto, watch_keys
        db = dbm.connect()
        ids = {}
        for name in ("tova", "ugo"):
            row = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = row[0] if row else accounts.create(db, name, password=f"{name} keeps a long passphrase")[0]
        tova, ugo = (self.login(n, f"{n} keeps a long passphrase") for n in ("tova", "ugo"))
        pid = tova.post("/api/profiles", json={"name": "Tova's (929)"}, headers=H).json()["id"]
        keys = os.path.join(TMP, "watch-keys-929", "keys.json")
        os.makedirs(os.path.dirname(keys), exist_ok=True)
        with mock.patch.object(main.config, "WATCH_KEYS", keys):
            listed = lambda: {x["profile"]: x["secret"] for x in json.loads(crypto.read_file(keys))["profiles"]}
            role = lambda r: self.assertEqual(tova.put(f"/api/profiles/{pid}/members", json={"username": "ugo", "role": r}, headers=H).status_code, 200)
            made = lambda c: c.post(f"/api/profiles/{pid}/watch/receiver/rotate", headers=H).json()["secret"]
            has = lambda: tova.get(f"/api/profiles/{pid}/watch/receiver").json()["has_secret"]
            # removed: the secret ugo made goes, and the receiver no longer takes it
            role("editor")
            secret = made(ugo)
            self.assertEqual(listed().get(pid), secret)
            self.assertEqual({m["username"]: m.get("phone_secret") for m in tova.get(f"/api/profiles/{pid}/members").json()},
                             {"tova": None, "ugo": True})
            self.assertTrue(next(m for m in ugo.get(f"/api/profiles/{pid}/members").json() if m["username"] == "ugo")["phone_secret"])
            self.assertEqual(tova.delete(f"/api/profiles/{pid}/members/{ids['ugo']}", headers=H).status_code, 200)
            self.assertFalse(has())
            self.assertNotIn(pid, listed())
            log = tova.get(f"/api/profiles/{pid}/activity?action=watch.secret").json()
            rows = log if isinstance(log, list) else log.get("entries", log.get("items", []))
            self.assertEqual([e["detail"].get("ended") for e in rows][:1], [True])
            self.assertEqual(rows[0]["detail"]["maker"], "ugo")
            # one the owner made stays when the editor goes
            role("editor")
            own = made(tova)
            self.assertEqual(tova.delete(f"/api/profiles/{pid}/members/{ids['ugo']}", headers=H).status_code, 200)
            self.assertEqual((has(), listed().get(pid)), (True, own))
            # made a viewer: it goes; given editor back, it stays gone
            role("editor")
            made(ugo)
            role("viewer")
            self.assertFalse(has())
            role("editor")
            self.assertFalse(has())
            # their account disabled: it goes
            made(ugo)
            ben = self.login("ben")
            self.assertEqual(ben.patch(f"/api/users/{ids['ugo']}", json={"disabled": True}, headers=H).status_code, 200)
            self.assertFalse(has())
            self.assertNotIn(pid, listed())
            self.assertEqual(ben.patch(f"/api/users/{ids['ugo']}", json={"disabled": False}, headers=H).status_code, 200)
            # one an older version left, made by someone without access now: gone at start-up (as main.lifespan does)
            with dbm.transaction(db):
                watch_keys.rotate(db, pid, ids["ugo"])
                db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (ids["ugo"], pid))
            self.assertTrue(has())
            with dbm.transaction(db):
                accounts.end_lost_access(db)
            self.assertFalse(has())
            self.assertNotIn(pid, listed())
        db.execute("DELETE FROM profiles WHERE id=?", (pid,))
        db.close()

    def test_turning_on_two_factor_needs_the_password(self):   # #590: a session left open can't lock its person out
        import time
        from server import accounts, twofactor
        code = lambda secret: twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='gus'").fetchone():
            accounts.create(db, "gus", password="gus keeps a long passphrase")
        gus = self.login("gus", "gus keeps a long passphrase")
        self.assertEqual(gus.post("/api/me/2fa/start", headers=H).status_code, 422)
        with self.assertLogs("sanguity.security", "WARNING") as logged:
            self.assertEqual(gus.post("/api/me/2fa/start", json={"password": "not the password at all"}, headers=H).status_code, 403)
        self.assertIn('"event":"reauth.fail"', logged.output[0])
        secret = gus.post("/api/me/2fa/start", json={"password": "gus keeps a long passphrase"}, headers=H).json()["secret"]
        # the code alone doesn't turn it on, nor the code with a wrong password: a secret left pending is no way in
        self.assertEqual(gus.post("/api/me/2fa/confirm", json={"code": code(secret)}, headers=H).status_code, 422)
        self.assertEqual(gus.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "not the password at all"},
                                  headers=H).status_code, 403)
        self.assertFalse(gus.get("/api/me/2fa").json()["on"])
        r = gus.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "gus keeps a long passphrase"}, headers=H)
        self.assertEqual((r.status_code, len(r.json()["recovery_codes"])), (200, 10))
        self.assertTrue(gus.get("/api/me/2fa").json()["on"])
        db.close()

    def test_turning_on_a_second_factor_signs_out_other_password_only_sessions(self):   # #1568
        """Turning on the authenticator app, or adding the account's first passkey, ends its other sessions and forgets
        its other known browsers: someone holding a session made with the password alone doesn't keep it, nor on a
        server requiring two-factor pass without a second step. This one stays; other accounts' sessions stay; a
        second factor added beside one already there ends nothing."""
        import time
        from server import accounts, twofactor
        code = lambda secret: twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        db = dbm.connect()
        for name in ("ivy1568", "jem1568", "ola1568"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, password=f"{name} keeps a long passphrase")
        uid = lambda name: db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
        known = lambda name: db.execute("SELECT COUNT(*) FROM devices WHERE user_id=?", (uid(name),)).fetchone()[0]
        ola = self.login("ola1568", "ola1568 keeps a long passphrase")   # another account's session
        # (a) the authenticator app: the other device signed out and forgotten, this one kept
        ivy = self.login("ivy1568", "ivy1568 keeps a long passphrase")
        ivy_other = self.login("ivy1568", "ivy1568 keeps a long passphrase")
        self.assertEqual(known("ivy1568"), 2)
        secret = ivy.post("/api/me/2fa/start", json={"password": "ivy1568 keeps a long passphrase"}, headers=H).json()["secret"]
        r = ivy.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "ivy1568 keeps a long passphrase"}, headers=H)
        self.assertEqual((r.status_code, r.json().get("signed_out_elsewhere")), (200, 1), r.text)
        self.assertEqual(ivy_other.get("/api/me").status_code, 401)
        self.assertEqual(ivy.get("/api/me").status_code, 200)
        self.assertEqual(known("ivy1568"), 1)
        # (c) a passkey beside the authenticator app ends nothing
        db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid("ivy1568"),))   # (each code once)
        c = client()
        t = c.post("/api/login", json={"username": "ivy1568", "password": "ivy1568 keeps a long passphrase"}, headers=H).json()["ticket"]
        self.assertEqual(c.post("/api/login/code", json={"ticket": t, "code": code(secret)}, headers=H).status_code, 200)
        o = ivy.post("/api/me/passkeys/options", json={"password": "ivy1568 keeps a long passphrase"}, headers=O).json()
        r = ivy.post("/api/me/passkeys", json={"state": o["state"], "credential": SoftKey().create(o["options"]), "name": "Phone"}, headers=O)
        self.assertEqual((r.status_code, r.json().get("signed_out_elsewhere")), (200, 0), r.text)
        self.assertEqual(c.get("/api/me").status_code, 200)
        # (b) the account's first passkey: the other device signed out and forgotten, this one kept
        jem = self.login("jem1568", "jem1568 keeps a long passphrase")
        jem_other = self.login("jem1568", "jem1568 keeps a long passphrase")
        key = SoftKey()
        o = jem.post("/api/me/passkeys/options", json={"password": "jem1568 keeps a long passphrase"}, headers=O).json()
        r = jem.post("/api/me/passkeys", json={"state": o["state"], "credential": key.create(o["options"]), "name": "Phone"}, headers=O)
        self.assertEqual((r.status_code, r.json().get("signed_out_elsewhere")), (200, 1), r.text)
        self.assertEqual(jem_other.get("/api/me").status_code, 401)
        self.assertEqual(jem.get("/api/me").status_code, 200)
        self.assertEqual(known("jem1568"), 1)
        # (c) a second passkey ends nothing
        KEYS["jem1568"] = key
        try:
            jem_again = self.login("jem1568", "jem1568 keeps a long passphrase")   # (its second step with the first passkey)
        finally:
            KEYS.pop("jem1568")
        o = jem.post("/api/me/passkeys/options", json={"password": "jem1568 keeps a long passphrase"}, headers=O).json()
        r = jem.post("/api/me/passkeys", json={"state": o["state"], "credential": SoftKey().create(o["options"]), "name": "Key"}, headers=O)
        self.assertEqual((r.status_code, r.json().get("signed_out_elsewhere")), (200, 0), r.text)
        self.assertEqual(jem_again.get("/api/me").status_code, 200)
        # (c) the authenticator app beside a passkey ends nothing: the sessions made since passed a second step
        secret = jem.post("/api/me/2fa/start", json={"password": "jem1568 keeps a long passphrase"}, headers=H).json()["secret"]
        r = jem.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "jem1568 keeps a long passphrase"}, headers=H)
        self.assertEqual((r.status_code, r.json().get("signed_out_elsewhere")), (200, 0), r.text)
        self.assertEqual(jem_again.get("/api/me").status_code, 200)
        self.assertEqual(known("jem1568"), 2)
        # (d) the other account's session through all of it
        self.assertEqual(ola.get("/api/me").status_code, 200)
        self.assertEqual(known("ola1568"), 1)
        db.close()

    def test_password_sign_in_racing_a_first_second_factor_asks_for_the_second_step(self):   # #1568's review
        """A sign-in that read the account before the authenticator app was turned on, and finishes its slow password
        check after, asks for the second step: it starts no session the sign-out of other devices never ended."""
        import time
        from server import accounts, crypto, twofactor
        PWR = "rae1568 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='rae1568'").fetchone():
            accounts.create(db, "rae1568", password=PWR)
        uid = db.execute("SELECT id FROM users WHERE username='rae1568'").fetchone()[0]
        secret, real = twofactor.new_secret(), main._password_right

        def meanwhile(*a, **k):   # the authenticator turned on (from another session) during the password's hash
            ok = real(*a, **k)
            x = dbm.connect()
            x.execute("UPDATE users SET totp_secret=?, totp_last_step=0 WHERE id=?", (crypto.enc(secret), uid))
            x.close()
            return ok
        c = client()
        with mock.patch.object(main, "_password_right", meanwhile):   # weakened: stands in for the slow password check so the second factor lands mid-sign-in; the second-step decision is what is tested
            r = c.post("/api/login", json={"username": "rae1568", "password": PWR}, headers=H)
        self.assertEqual((r.status_code, r.json().get("two_factor")), (200, True), r.text)
        self.assertEqual(c.get("/api/me").status_code, 401)
        r = c.post("/api/login/code", json={"ticket": r.json()["ticket"],
                                            "code": twofactor._code(secret, int(time.time() // twofactor.PERIOD))}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)   # the second step, then signed in
        db.close()

    def _password_change_during_sign_in(self, name, old, new, pre_pepper=False):
        """(#1727) Someone signs in with account name's old password while its owner, signed in elsewhere, changes it
        to new: the owner's change lands while the old password is being checked. pre_pepper: the stored hash is one
        from before the pepper, which a sign-in replaces. -> (the sign-in's answer, its client, the owner's client)"""
        from server import accounts
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
            accounts.create(db, name, password=old)
        owner = self.login(name, old)
        if pre_pepper:
            db.execute("UPDATE users SET pw_hash=? WHERE username=?", (sec._ph.hash(old), name))
        db.close()
        real, changed = main._password_right, []

        def meanwhile(*a, **k):
            ok = real(*a, **k)
            if not changed:   # (once: the change checks a password too)
                changed.append(None)
                changed[0] = owner.post("/api/me/password", json={"current": old, "new": new}, headers=H)
            return ok
        other = client()
        with mock.patch.object(main, "_password_right", meanwhile):   # weakened: stands in for the slow password check so the change lands mid-sign-in; the session start's check is what is tested
            r = other.post("/api/login", json={"username": name, "password": old}, headers=H)
        self.assertEqual(changed[0].status_code, 200, changed[0].text)
        return r, other, owner

    def test_a_sign_in_checked_as_the_password_changes_starts_no_session(self):   # #1727
        """A sign-in with the old password whose check straddles a password change is refused as a wrong password
        would be: it starts no session that the change's sign-out of other devices never ended."""
        old, new = "uma1727 keeps a long passphrase", "uma1727 chose another passphrase"
        r, other, owner = self._password_change_during_sign_in("uma1727", old, new)
        self.assertEqual((r.status_code, r.json().get("detail")), (401, "Wrong username or password."), r.text)
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertEqual(owner.get("/api/me").status_code, 200)
        self.assertEqual(client().post("/api/login", json={"username": "uma1727", "password": old}, headers=H).status_code, 401)
        self.login("uma1727", new)

    def test_a_pre_pepper_rehash_doesnt_undo_a_password_change(self):   # #1727
        """A sign-in that replaces a hash from before the pepper, checked as the password changes, doesn't write the
        old password's hash over the new one: the new password signs in, the old one doesn't."""
        old, new = "vic1727 keeps a long passphrase", "vic1727 chose another passphrase"
        r, other, owner = self._password_change_during_sign_in("vic1727", old, new, pre_pepper=True)
        self.assertEqual(client().post("/api/login", json={"username": "vic1727", "password": new}, headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login", json={"username": "vic1727", "password": old}, headers=H).status_code, 401)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(other.get("/api/me").status_code, 401)

    def test_a_passkey_sign_in_as_its_passkey_is_removed_starts_no_session(self):   # #1727
        """A passkey sign-in (on its own, or as the second step) checked as that passkey is removed from another
        session is refused as a passkey not registered here is: it starts no session the removal's sign-out never
        ended. On its own the removal lands right after the passkey's check; as the second step, right after its
        ticket is taken, as the removal drops a ticket it finds (#1566)."""
        from server import accounts, passkeys
        pw = "wes1727 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='wes1727'").fetchone():
            accounts.create(db, "wes1727", password=pw)
        db.close()
        owner = self.login("wes1727", pw)
        for second_step in (False, True):
            key = SoftKey()
            pk = self.add_passkey(owner, pw, key)
            removed = []
            where = (main._tickets, "consume") if second_step else (passkeys, "authenticate")
            real = getattr(*where)

            def meanwhile(*a, **k):
                out = real(*a, **k)
                if out and not removed:   # the owner removes it while its sign-in is under way
                    removed.append(owner.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": pw}, headers=H))
                return out
            other = client()
            ticket = other.post("/api/login", json={"username": "wes1727", "password": pw}, headers=H).json()["ticket"] if second_step else None
            o = other.post("/api/login/passkey/options", json={"ticket": ticket} if ticket else {}, headers=O).json()
            with mock.patch.object(*where, meanwhile):   # weakened: the removal lands between the passkey's check (or its ticket's taking) and the session's start; that start's check is what is tested
                r = other.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]),
                                                           **({"ticket": ticket} if ticket else {})}, headers=O)
            self.assertEqual(removed[0].status_code, 200, removed[0].text)
            self.assertEqual((r.status_code, r.json().get("detail")), (401, passkeys.STALE), (second_step, r.text))
            self.assertEqual(other.get("/api/me").status_code, 401, second_step)
            self.assertEqual(owner.get("/api/me").status_code, 200)

    def test_a_sign_in_checked_as_its_account_is_disabled_starts_no_session(self):   # #1727
        """An account disabled while its right password is being checked, or right after its passkey second step's
        ticket is taken, is refused: no session is started for it."""
        from server import accounts
        pw = "xan1727 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='xan1727'").fetchone():
            accounts.create(db, "xan1727", password=pw)
        uid = db.execute("SELECT id FROM users WHERE username='xan1727'").fetchone()[0]
        owner = self.login("xan1727", pw)
        key = SoftKey()
        sessions = lambda: db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)).fetchone()[0]   # noqa: E731
        for second_step in (False, True):
            db.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))
            if second_step:   # (the password alone first, with no second factor yet)
                self.add_passkey(owner, pw, key)
            where = (main._tickets, "consume") if second_step else (main, "_password_right")
            real, done = getattr(*where), []

            def meanwhile(*a, **k):
                out = real(*a, **k)
                if out and not done:   # an admin disables the account meanwhile
                    done.append(dbm.connect().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,)))
                return out
            other, before = client(), sessions()
            with mock.patch.object(*where, meanwhile):   # weakened: the account is disabled between the check and the session's start; that start's check is what is tested
                r = other.post("/api/login", json={"username": "xan1727", "password": pw}, headers=H)
                if second_step:
                    t = r.json()["ticket"]
                    o = other.post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
                    r = other.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]), "ticket": t}, headers=O)
            self.assertTrue(done, second_step)
            self.assertEqual(r.status_code, 401, (second_step, r.text))
            self.assertEqual(sessions(), before, second_step)
        db.close()

    def test_a_second_step_whose_password_changed_starts_no_session(self):   # #1727's review
        """A second step (an authenticator code, a passkey or a recovery code) whose ticket is taken just before the
        password its first step checked is changed starts no session: it's refused as a ticket that took too long is,
        and a recovery code it brought stays unused."""
        import time
        from server import accounts, crypto, twofactor
        pws = ["yul1727 keeps a long passphrase", "yul1727 chose another passphrase", "yul1727 picked a third passphrase",
               "yul1727 settled on a fourth passphrase"]
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='yul1727'").fetchone():
            accounts.create(db, "yul1727", password=pws[0])
        uid = db.execute("SELECT id FROM users WHERE username='yul1727'").fetchone()[0]
        secret, recovery = twofactor.new_secret(), twofactor.new_recovery_codes()[0]
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0 WHERE id=?", (crypto.enc(secret), uid))
        db.execute("INSERT INTO recovery_codes(user_id, code_hash) VALUES(?, ?)", (uid, twofactor.recovery_hash(recovery)))

        def code():
            db.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            return twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        owner = client()
        t = owner.post("/api/login", json={"username": "yul1727", "password": pws[0]}, headers=H).json()["ticket"]
        self.assertEqual(owner.post("/api/login/code", json={"ticket": t, "code": code()}, headers=H).status_code, 200)
        key = SoftKey()
        self.add_passkey(owner, pws[0], key)   # (beside the app: ends nothing)
        for n, step in enumerate(("code", "passkey", "recovery code")):
            now, then = pws[n], pws[n + 1]
            other = client()
            t = other.post("/api/login", json={"username": "yul1727", "password": now}, headers=H).json()["ticket"]
            real, done = main._tickets.consume, []

            def meanwhile(*a, **k):
                out = real(*a, **k)
                if out and not done:   # the owner changes the password meanwhile
                    done.append(owner.post("/api/me/password", json={"current": now, "new": then}, headers=H))
                return out
            with mock.patch.object(main._tickets, "consume", meanwhile):   # weakened: the change lands between the ticket's taking and the session's start; that start's check is what is tested
                if step == "passkey":
                    o = other.post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
                    r = other.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]), "ticket": t}, headers=O)
                else:
                    r = other.post("/api/login/code", json={"ticket": t, "code": code() if step == "code" else recovery}, headers=H)
            self.assertEqual(done[0].status_code, 200, done[0].text)
            self.assertEqual((r.status_code, r.json().get("detail")), (401, "That took too long. Enter your password again."), (step, r.text))
            self.assertEqual(other.get("/api/me").status_code, 401, step)
            self.assertEqual(owner.get("/api/me").status_code, 200, step)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (uid,)).fetchone()[0], 1)
        db.close()

    def test_an_account_disabled_during_its_code_step_starts_no_session(self):   # #1727's review
        """An account disabled (by an admin) right after its authenticator code step's ticket is taken: the code step
        is refused as a ticket gone stale, and no session is started for it."""
        import time
        from server import accounts, crypto, twofactor
        pw = "ned1727 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='ned1727'").fetchone():
            accounts.create(db, "ned1727", password=pw)
        uid = db.execute("SELECT id FROM users WHERE username='ned1727'").fetchone()[0]
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0, disabled=0 WHERE id=?", (crypto.enc(secret), uid))
        c = client()
        t = c.post("/api/login", json={"username": "ned1727", "password": pw}, headers=H).json()["ticket"]
        real, done = main._tickets.consume, []

        def meanwhile(*a, **k):
            out = real(*a, **k)
            if out and not done:   # an admin disables the account meanwhile
                done.append(dbm.connect().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,)))
            return out
        before = db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)).fetchone()[0]
        with mock.patch.object(main._tickets, "consume", meanwhile):   # weakened: the account is disabled between the ticket's taking and the session's start; that start's check is what is tested
            r = c.post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, int(time.time() // twofactor.PERIOD))}, headers=H)
        self.assertTrue(done)
        self.assertEqual((r.status_code, r.json().get("detail")), (401, "That took too long. Enter your password again."), r.text)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=?", (uid,)).fetchone()[0], before)
        db.close()

    def test_two_sign_ins_racing_a_rehash_both_start(self):   # #1727's review
        """Two sign-ins with the right password on a hash from before the pepper, the second checked and started while
        the first is being checked: the first finds the hash replaced by the second's rehash, checks the password
        against the new one, and starts too."""
        from server import accounts
        pw = "gus1727 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='gus1727'").fetchone():
            accounts.create(db, "gus1727", password=pw)
        db.execute("UPDATE users SET pw_hash=? WHERE username='gus1727'", (sec._ph.hash(pw),))   # (from before the pepper)
        db.close()
        real, other = main._password_right, []
        first, second = client(), client()

        def meanwhile(*a, **k):
            ok = real(*a, **k)
            if not other:   # the person's other device signs in meanwhile
                other.append(None)   # (marked first: that sign-in checks a password too)
                other[0] = second.post("/api/login", json={"username": "gus1727", "password": pw}, headers=H)
            return ok
        with mock.patch.object(main, "_password_right", meanwhile):   # weakened: stands in for the slow password check so the other sign-in's rehash lands mid-check; the session start's check is what is tested
            r = first.post("/api/login", json={"username": "gus1727", "password": pw}, headers=H)
        self.assertEqual(other[0].status_code, 200, other[0].text)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((first.get("/api/me").status_code, second.get("/api/me").status_code), (200, 200))

    def test_a_password_change_over_an_admins_reset_mid_check_is_refused(self):   # #1727's review
        """A password change whose current password is checked as an admin resets the account (which ends that
        session) doesn't land over the one-time password: it's refused as from a session that has ended."""
        from server import accounts
        old, mine = "zed1727 keeps a long passphrase", "zed1727 wanted this passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='zed1727'").fetchone():
            accounts.create(db, "zed1727", password=old)
        uid = db.execute("SELECT id FROM users WHERE username='zed1727'").fetchone()[0]
        db.close()
        c = self.login("zed1727", old)
        real, temp = main._password_right, []

        def meanwhile(*a, **k):
            ok = real(*a, **k)
            if not temp:   # an admin's reset meanwhile
                x = dbm.connect()
                temp.append(accounts.set_temp_password(x, uid))
                x.close()
            return ok
        with mock.patch.object(main, "_password_right", meanwhile):   # weakened: stands in for the slow password check so the reset lands mid-check; the change's own check is what is tested
            r = c.post("/api/me/password", json={"current": old, "new": mine}, headers=H)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(client().post("/api/login", json={"username": "zed1727", "password": temp[0]}, headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login", json={"username": "zed1727", "password": mine}, headers=H).status_code, 401)

    def test_two_factor_off_from_a_session_ended_mid_check_is_refused(self):   # #1727's review
        """Turning the authenticator app off, with the password checked as the owner changes it from another session
        (which ends this one), is refused: two-factor stays on and no fresh session is started for it."""
        import time
        from server import accounts, crypto, twofactor
        old, new = "abe1727 keeps a long passphrase", "abe1727 chose another passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='abe1727'").fetchone():
            accounts.create(db, "abe1727", password=old)
        uid = db.execute("SELECT id FROM users WHERE username='abe1727'").fetchone()[0]
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0 WHERE id=?", (crypto.enc(secret), uid))

        def signed_in():
            c = client()
            t = c.post("/api/login", json={"username": "abe1727", "password": old}, headers=H).json()["ticket"]
            db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))
            r = c.post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, int(time.time() // twofactor.PERIOD))}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            return c
        owner, other = signed_in(), signed_in()
        real, done = main._password_right, []

        def meanwhile(*a, **k):
            ok = real(*a, **k)
            if not done:   # the owner changes the password meanwhile (marked first: the change checks one too)
                done.append(None)
                done[0] = owner.post("/api/me/password", json={"current": old, "new": new}, headers=H)
            return ok
        with mock.patch.object(main, "_password_right", meanwhile):   # weakened: stands in for the slow password check so the change lands mid-check; the turning off's own check is what is tested
            r = other.post("/api/me/2fa/off", json={"password": old}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(other.get("/api/me").status_code, 401)
        self.assertIsNotNone(db.execute("SELECT totp_secret FROM users WHERE id=?", (uid,)).fetchone()[0])
        self.assertEqual(owner.get("/api/me").status_code, 200)
        db.close()

    def _during_password_check(self, action):
        """(#1727's review) A patch of main._password_right that runs action() once, right after the next check returns;
        -> (the patch, the list action's answer goes in)"""
        real, done = main._password_right, []

        def checked(*a, **k):
            ok = real(*a, **k)
            if not done:
                done.append(None)   # (marked first: action may check a password too)
                done[0] = action()
            return ok
        return mock.patch.object(main, "_password_right", checked), done   # weakened: stands in for the slow password check so another request lands mid-check; the checks after it are what is tested

    def test_a_password_change_racing_a_rehash_goes_on(self):   # #1727's review
        """A password change whose current password is checked as another device's sign-in replaces the hash from
        before the pepper (the same password, hashed anew) goes on: its session stays, and the new password signs in."""
        from server import accounts
        old, new = "ivo1727 keeps a long passphrase", "ivo1727 chose another passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='ivo1727'").fetchone():
            accounts.create(db, "ivo1727", password=old)
        me = self.login("ivo1727", old)
        db.execute("UPDATE users SET pw_hash=? WHERE username='ivo1727'", (sec._ph.hash(old),))   # (from before the pepper)
        db.close()
        patch, done = self._during_password_check(lambda: client().post("/api/login", json={"username": "ivo1727", "password": old}, headers=H))
        with patch:
            r = me.post("/api/me/password", json={"current": old, "new": new}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(me.get("/api/me").status_code, 200)
        self.login("ivo1727", new)

    def test_a_password_change_sent_twice_keeps_its_session(self):   # #1727's review
        """The password form sent twice from one session (a double-click, or two tabs): the second, whose current
        password was checked as the first changed it, is refused with 403, saying so, never 401, which the pages read as
        signed out (#1224); the session stays, and the first's password is the one that signs in."""
        from server import accounts
        old, one, two = "jan1727 keeps a long passphrase", "jan1727 tab one's passphrase", "jan1727 tab two's passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='jan1727'").fetchone():
            accounts.create(db, "jan1727", password=old)
        db.close()
        me = self.login("jan1727", old)
        patch, done = self._during_password_check(lambda: me.post("/api/me/password", json={"current": old, "new": one}, headers=H))
        with patch:
            r = me.post("/api/me/password", json={"current": old, "new": two}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("changed", r.json()["detail"])
        self.assertEqual(me.get("/api/me").status_code, 200)
        self.login("jan1727", one)
        self.assertEqual(client().post("/api/login", json={"username": "jan1727", "password": two}, headers=H).status_code, 401)

    def test_two_factor_start_from_a_session_ended_mid_check_is_refused(self):   # #1727's review
        """Starting the authenticator app's setup, with the password checked as the owner changes it from another
        session (which ends this one), is refused: no secret is given out or kept waiting, so the owner's own setup
        doesn't hand out one the ended session holds."""
        from server import accounts
        old, new = "kai1727 keeps a long passphrase", "kai1727 chose another passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='kai1727'").fetchone():
            accounts.create(db, "kai1727", password=old)
        owner, other = self.login("kai1727", old), self.login("kai1727", old)
        patch, done = self._during_password_check(lambda: owner.post("/api/me/password", json={"current": old, "new": new}, headers=H))
        with patch:
            r = other.post("/api/me/2fa/start", json={"password": old}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIsNone(db.execute("SELECT totp_pending FROM users WHERE username='kai1727'").fetchone()[0])
        self.assertEqual(owner.post("/api/me/2fa/start", json={"password": new}, headers=H).status_code, 200)
        db.close()

    def test_two_factor_confirm_from_an_account_disabled_mid_check_is_refused(self):   # #1750
        """Confirming the authenticator app, with the password checked as an admin disables the account (without a
        reset, so its session row stays), is refused as from a session that has ended: two-factor stays off."""
        import time
        from server import accounts, twofactor
        pw = "lou1750 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='lou1750'").fetchone():
            accounts.create(db, "lou1750", password=pw)
        uid = db.execute("SELECT id FROM users WHERE username='lou1750'").fetchone()[0]
        me = self.login("lou1750", pw)
        secret = me.post("/api/me/2fa/start", json={"password": pw}, headers=H).json()["secret"]
        patch, done = self._during_password_check(lambda: dbm.connect().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,)))
        with patch:
            r = me.post("/api/me/2fa/confirm", json={"code": twofactor._code(secret, int(time.time() // twofactor.PERIOD)), "password": pw}, headers=H)
        self.assertTrue(done)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIsNone(db.execute("SELECT totp_secret FROM users WHERE id=?", (uid,)).fetchone()[0])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM recovery_codes WHERE user_id=?", (uid,)).fetchone()[0], 0)
        db.close()

    def test_new_recovery_codes_from_an_account_disabled_mid_check_are_refused(self):   # #1750's review
        """New recovery codes, with the code checked as an admin disables the account (without a reset, so its session
        row stays), are refused as from a session that has ended: the codes there stay as they were."""
        import time
        from server import accounts, twofactor
        pw = "ora1750 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='ora1750'").fetchone():
            accounts.create(db, "ora1750", password=pw)
        uid = db.execute("SELECT id FROM users WHERE username='ora1750'").fetchone()[0]
        me = self.login("ora1750", pw)
        code = lambda: twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        secret = me.post("/api/me/2fa/start", json={"password": pw}, headers=H).json()["secret"]
        self.assertEqual(me.post("/api/me/2fa/confirm", json={"code": code(), "password": pw}, headers=H).status_code, 200)
        db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))   # (each code once)
        before = db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=? ORDER BY code_hash", (uid,)).fetchall()
        real, done = main._code_checked, []

        def meanwhile(*a, **k):
            out = real(*a, **k)
            if not done:   # an admin disables the account meanwhile
                done.append(dbm.connect().execute("UPDATE users SET disabled=1 WHERE id=?", (uid,)))
            return out
        with mock.patch.object(main, "_code_checked", meanwhile):   # weakened: stands in for the code's check so the disabling lands right after it; the new codes' own check is what is tested
            r = me.post("/api/me/2fa/recovery-codes", json={"code": code()}, headers=H)
        self.assertTrue(done)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=? ORDER BY code_hash", (uid,)).fetchall(), before)
        db.close()

    def test_removing_a_passkey_from_a_session_ended_mid_check_is_refused(self):   # #1750
        """Removing a passkey, with the password checked as the owner changes it from another session (which ends this
        one), is refused: the passkey stays, and the owner's session isn't signed out by it."""
        from server import accounts
        old, new = "mia1750 keeps a long passphrase", "mia1750 chose another passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='mia1750'").fetchone():
            accounts.create(db, "mia1750", password=old)
        uid = db.execute("SELECT id FROM users WHERE username='mia1750'").fetchone()[0]
        key = SoftKey()
        pk = self.add_passkey(self.login("mia1750", old), old, key)
        KEYS["mia1750"] = key
        try:
            owner, other = self.login("mia1750", old), self.login("mia1750", old)   # (each with the passkey's second step)
        finally:
            KEYS.pop("mia1750")
        patch, done = self._during_password_check(lambda: owner.post("/api/me/password", json={"current": old, "new": new}, headers=H))
        with patch:
            r = other.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": old}, headers=H)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM passkeys WHERE id=? AND user_id=?", (pk, uid)).fetchone()[0], 1)
        self.assertEqual(owner.get("/api/me").status_code, 200)
        db.close()

    def test_a_passkey_whose_attestation_is_nested_too_deeply_is_refused(self):
        """An attestation can hold JSON of its own, read by the WebAuthn library: 400, and no passkey is added."""
        import cbor2
        from server import accounts
        pw = "una keeps a long passphrase"
        db = dbm.connect()
        self.addCleanup(db.close)
        if not db.execute("SELECT 1 FROM users WHERE username='una'").fetchone():
            accounts.create(db, "una", password=pw)
        una, key = self.login("una", pw), SoftKey()
        o = una.post("/api/me/passkeys/options", json={"password": pw}, headers=O).json()
        c = key.create(o["options"])
        att = cbor2.loads(key.unb64(c["response"]["attestationObject"]))
        token = ".".join(key.b64(x) for x in (b"[" * 20_000, b"{}", b"x")).encode()
        c["response"]["attestationObject"] = key.b64(cbor2.dumps({**att, "fmt": "android-safetynet", "attStmt": {"ver": "1", "response": token}}))
        r = una.post("/api/me/passkeys", json={"state": o["state"], "credential": c, "name": "Phone"}, headers=O)
        self.assertEqual((r.status_code, r.json()), (400, {"detail": "The passkey couldn't be checked."}))
        self.assertEqual(una.get("/api/me/passkeys").json()["passkeys"], [])

    def test_a_passkey_the_library_runs_out_of_depth_on_gets_our_own_words(self):
        """The WebAuthn library may raise an error of its own from a RecursionError: adding a passkey and signing in
        with one answer the plain sentence, without the library's words."""
        from unittest import mock
        from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
        from server import accounts, passkeys
        pw = "vida keeps a long passphrase"
        db = dbm.connect()
        self.addCleanup(db.close)
        if not db.execute("SELECT 1 FROM users WHERE username='vida'").fetchone():
            accounts.create(db, "vida", password=pw)
        u = dict(db.execute("SELECT id, username FROM users WHERE username='vida'").fetchone())
        key = SoftKey()
        self.add_passkey(self.login("vida", pw), pw, key)

        def add():
            state, options = passkeys.registration_options(db, u, SoftKey.ORIGIN)
            passkeys.register(db, u, state, SoftKey().create(options), "Phone")

        def sign_in():
            state, options = passkeys.authentication_options(db, SoftKey.ORIGIN)
            passkeys.authenticate(db, state, key.get(options))

        def chained(error, *links):
            """error, with links behind it in turn, each as the cause or only the context of the one before."""
            at = error
            for how, behind in links:
                setattr(at, how, behind)
                at = behind
            return error

        deep = lambda: RecursionError("maximum recursion depth exceeded")   # noqa: E731
        for name, act, status, kind in (("verify_registration_response", add, 400, InvalidRegistrationResponse),
                                        ("verify_authentication_response", sign_in, 401, InvalidAuthenticationResponse)):
            for how, error in (("itself", deep()),
                               ("cause", chained(kind("The library's words"), ("__cause__", deep()))),
                               ("context", chained(kind("The library's words"), ("__context__", deep()))),
                               ("further back", chained(kind("The library's words"), ("__cause__", ValueError("between")),
                                                        ("__context__", deep()))),
                               ("beside a cause", chained(chained(kind("The library's words"), ("__context__", deep())),
                                                          ("__cause__", ValueError("another"))))):
                with self.subTest(name=name, how=how):
                    with mock.patch.object(passkeys.webauthn, name, side_effect=error), \
                            self.assertRaises(passkeys.PasskeyError) as no:
                        act()
                    self.assertEqual((no.exception.status, str(no.exception)), (status, "The passkey couldn't be checked."))

    def test_adding_a_passkey_from_a_session_ended_mid_request_is_refused(self):   # #1750
        """Adding a passkey from a session ended (Sign out all other devices, from the owner's other session) after
        the request's session was read is refused as from a session that has ended: no passkey is added, and the
        owner's session isn't signed out by it as a first passkey would sign it out."""
        from server import accounts
        pw = "noa1750 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='noa1750'").fetchone():
            accounts.create(db, "noa1750", password=pw)
        uid = db.execute("SELECT id FROM users WHERE username='noa1750'").fetchone()[0]
        owner, other = self.login("noa1750", pw), self.login("noa1750", pw)
        o = other.post("/api/me/passkeys/options", json={"password": pw}, headers=O).json()
        done = []

        def settled(s=main.Depends(main.any_user), db=main.Depends(main.get_db)):
            s = main.settled(s, db)
            if not done and s["sid"] != owner_sid[0]:   # the owner signs out every other device meanwhile
                done.append(owner.post("/api/sessions/revoke-others", headers=H))
            return s
        owner_sid = [next(x["id"] for x in owner.get("/api/sessions").json() if x["current"])]
        main.app.dependency_overrides[main.settled] = settled   # weakened: stands in for the request's session check so the sign-out lands right after it; the adding's own check is what is tested
        try:
            r = other.post("/api/me/passkeys", json={"state": o["state"], "credential": SoftKey().create(o["options"]), "name": "Phone"}, headers=O)
        finally:
            main.app.dependency_overrides.pop(main.settled)
        self.assertEqual(done[0].status_code, 200, done[0].text)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (uid,)).fetchone()[0], 0)
        self.assertEqual(owner.get("/api/me").status_code, 200)
        db.close()

    def test_first_second_factor_drops_in_flight_sign_in_tickets(self):   # #1568's review
        """A ticket made by a password step before the authenticator app or a first passkey was turned on (from
        another session) no longer finishes its sign-in; a new one, after, does."""
        import time
        from server import accounts, twofactor
        code = lambda secret: twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        db = dbm.connect()
        for name in ("sol1568", "tam1568"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, password=f"{name} keeps a long passphrase")
        uid = lambda name: db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
        # the authenticator app: a ticket from before it, refused with a right code; one made after takes it
        sol = self.login("sol1568", "sol1568 keeps a long passphrase")
        old = main._tickets.issue(uid("sol1568"))   # (a password step made it as the app was being turned on)
        secret = sol.post("/api/me/2fa/start", json={"password": "sol1568 keeps a long passphrase"}, headers=H).json()["secret"]
        r = sol.post("/api/me/2fa/confirm", json={"code": code(secret), "password": "sol1568 keeps a long passphrase"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid("sol1568"),))   # (each code once)
        c = client()
        self.assertEqual(c.post("/api/login/code", json={"ticket": old, "code": code(secret)}, headers=H).status_code, 401)
        self.assertEqual(c.get("/api/me").status_code, 401)
        t = c.post("/api/login", json={"username": "sol1568", "password": "sol1568 keeps a long passphrase"}, headers=H).json()["ticket"]
        self.assertEqual(c.post("/api/login/code", json={"ticket": t, "code": code(secret)}, headers=H).status_code, 200)
        # a first passkey: a ticket from before it can't start its passkey step; one made after can
        tam, key = self.login("tam1568", "tam1568 keeps a long passphrase"), SoftKey()
        old = main._tickets.issue(uid("tam1568"))
        self.add_passkey(tam, "tam1568 keeps a long passphrase", key)
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": old}, headers=O).status_code, 401)
        KEYS["tam1568"] = key
        try:
            self.assertEqual(self.login("tam1568", "tam1568 keeps a long passphrase").get("/api/me").status_code, 200)
        finally:
            KEYS.pop("tam1568")
        db.close()

    def test_wrong_codes_since_the_last_right_one_stop_code_sign_in(self):   # #928
        """Someone who knows the password guesses the authenticator code, a new ticket every five codes: each wrong
        code counts towards the account's own limit, since its last right one (a right one starts it again), and at
        100 sign-in with a code stops, a right code refused too, until a recovery code is used or an admin resets
        two-factor sign-in. The person is told at sign-in and on Account, the admins in their notice, the accounts
        list and the install's log; the fresh check and new recovery codes take no code meanwhile."""
        import time
        from server import accounts, crypto, twofactor
        PWW = "wyn keeps a long passphrase"
        step = lambda: int(time.time() // twofactor.PERIOD)
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='wyn'").fetchone():
            accounts.create(db, "wyn", password=PWW)
        uid = db.execute("SELECT id FROM users WHERE username='wyn'").fetchone()[0]
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0 WHERE id=?", (crypto.enc(secret), uid))
        recovery = accounts.new_recovery_codes(db, uid)
        fails = lambda: db.execute("SELECT totp_fails FROM users WHERE id=?", (uid,)).fetchone()[0]
        wrong = lambda: "%06d" % ((int(twofactor._code(secret, step())) + 500000) % 1000000)   # never the code of a step near now

        def ticket():
            r = client().post("/api/login", json={"username": "wyn", "password": PWW}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        def tries(n):   # n wrong codes, a new ticket every five, the sign-in throttle's window gone by each time
            out = None
            for i in range(n):
                if i % 5 == 0:
                    sec.throttle.clear(*list(sec.throttle._fails))
                    t = ticket()["ticket"]
                out = client().post("/api/login/code", json={"ticket": t, "code": wrong()}, headers=H)
            return out

        def right(c=None):
            db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))   # (each code once: the same step again)
            sec.throttle.clear(*list(sec.throttle._fails))
            return (c or client()).post("/api/login/code", json={"ticket": ticket()["ticket"], "code": twofactor._code(secret, step())}, headers=H)

        keep = client()   # a device signed in before the guessing
        self.assertEqual(right(keep).status_code, 200)
        self.assertEqual(fails(), 0)
        self.assertEqual(tries(12).status_code, 401)
        self.assertEqual(fails(), 12)
        self.assertEqual(right().status_code, 200)   # a right code: counted from nought again
        self.assertEqual(fails(), 0)
        db.execute("UPDATE users SET totp_fails=96 WHERE id=?", (uid,))   # (as after 96 more wrong ones)
        self.assertEqual(tries(3).status_code, 401)
        self.assertFalse(ticket()["methods"].get("codes_stopped"))
        with self.assertLogs("sanguity.security", "WARNING"):
            r = tries(1)   # the 100th
        self.assertEqual(r.status_code, 401)
        self.assertIn("stopped", r.json()["detail"])
        self.assertEqual(fails(), 100)
        # stopped: a right code is refused, the sign-in says so at once, the fresh check takes no code either
        r = right()
        self.assertEqual(r.status_code, 401)
        self.assertIn("recovery code", r.json()["detail"])
        self.assertEqual(fails(), 100)
        self.assertTrue(ticket()["methods"]["codes_stopped"])
        self.assertTrue(keep.get("/api/me/2fa").json()["codes_stopped"])
        db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))
        r = keep.post("/api/me/reauth", json={"secret": twofactor._code(secret, step())}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertIn("stopped", r.json()["detail"])
        self.assertEqual(keep.post("/api/me/2fa/recovery-codes", json={"code": twofactor._code(secret, step())}, headers=H).status_code, 409)
        self.assertEqual(keep.post("/api/me/reauth", json={"secret": PWW}, headers=H).status_code, 200)   # the password still does
        # the admins: in their notice, the accounts list and the install's log
        ben = self.login("ben")
        self.assertEqual([x["username"] for x in ben.get("/api/security/notice").json()["codes_stopped"]], ["wyn"])
        self.assertTrue(next(u for u in ben.get("/api/users").json() if u["username"] == "wyn")["codes_stopped"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM activity WHERE action='2fa.stopped' AND actor_id=?", (uid,)).fetchone()[0], 1)
        # a recovery code signs in and lets codes work again
        sec.throttle.clear(*list(sec.throttle._fails))
        r = client().post("/api/login/code", json={"ticket": ticket()["ticket"], "code": recovery[0]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(fails(), 0)
        self.assertEqual(right().status_code, 200)
        self.assertEqual(ben.get("/api/security/notice").json()["codes_stopped"], [])
        # stopped again; an admin's reset of two-factor sign-in starts it afresh
        db.execute("UPDATE users SET totp_fails=99 WHERE id=?", (uid,))
        with self.assertLogs("sanguity.security", "WARNING"):
            self.assertIn("stopped", tries(1).json()["detail"])
        self.assertEqual(ben.patch(f"/api/users/{uid}", json={"disable_2fa": True}, headers=H).status_code, 200)
        self.assertEqual(fails(), 0)
        self.assertFalse(next(u for u in ben.get("/api/users").json() if u["username"] == "wyn")["codes_stopped"])
        db.close()

    def test_removing_a_passkey_needs_the_password_and_signs_out_elsewhere(self):   # #590
        from server import accounts
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='hal'").fetchone():
            accounts.create(db, "hal", password="hal keeps a long passphrase")
        hal = self.login("hal", "hal keeps a long passphrase")
        key = SoftKey()
        pk = self.add_passkey(hal, "hal keeps a long passphrase", key)
        KEYS["hal"] = key   # another device, signed in after the passkey (a first passkey signs out the others: #1568)
        try:
            other = self.login("hal", "hal keeps a long passphrase")
        finally:
            KEYS.pop("hal")
        gone = lambda: db.execute("SELECT COUNT(*) FROM passkeys WHERE id=?", (pk,)).fetchone()[0] == 0
        self.assertEqual(hal.delete(f"/api/me/passkeys/{pk}", headers=H).status_code, 422)
        with self.assertLogs("sanguity.security", "WARNING") as logged:
            r = hal.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": "not the password at all"}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertIn('"event":"reauth.fail"', logged.output[0])
        self.assertFalse(gone())
        self.assertEqual(other.get("/api/me").status_code, 200)
        r = hal.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": "hal keeps a long passphrase"}, headers=H)
        self.assertEqual((r.status_code, r.json()["left"], r.json()["signed_out_elsewhere"]), (200, 0, 1), r.text)
        self.assertTrue(gone())
        self.assertEqual(other.get("/api/me").status_code, 401)   # every other session ends, as turning off two-factor does
        self.assertEqual(hal.get("/api/me").status_code, 200)     # this one stays
        db.close()

    def test_one_code_sent_twice_together_signs_in_once(self):   # #1213.2
        """Two sign-ins (two tickets) with the same authenticator code at the same moment: one gets in, the other is
        told the code was used; and the same for two fresh checks. Each request is held after its code is checked
        until the other's is too, so both read the account before either saves the code's step."""
        import threading, time
        from server import accounts, crypto, twofactor
        PWW = "twin1213 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='twin1213'").fetchone():
            accounts.create(db, "twin1213", password=PWW)
        uid = db.execute("SELECT id FROM users WHERE username='twin1213'").fetchone()[0]
        keep = [self.login("twin1213", PWW), self.login("twin1213", PWW)]   # two devices, signed in before two-factor was on
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0, totp_fails=0 WHERE id=?", (crypto.enc(secret), uid))
        real = twofactor.verify

        def together(send):
            """send(i) for i in 0 and 1 at once, each held after checking its code until the other has checked its own"""
            met, held, lock = threading.Barrier(2), [0], threading.Lock()

            def verify(*a, **kw):
                step = real(*a, **kw)
                with lock:
                    held[0] += 1
                    hold = held[0] <= 2
                if hold:
                    met.wait(timeout=5)
                return step
            out = [None, None]
            with mock.patch.object(twofactor, "verify", verify):
                threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, send(i))) for i in (0, 1)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            return out

        code = twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        tickets = [client().post("/api/login", json={"username": "twin1213", "password": PWW}, headers=H).json()["ticket"] for _ in (0, 1)]
        got = together(lambda i: client().post("/api/login/code", json={"ticket": tickets[i], "code": code}, headers=H).status_code)
        self.assertEqual(sorted(got), [200, 401], got)
        # the fresh check: one code confirms one session, not both
        sec.throttle.clear(*list(sec.throttle._fails))
        db.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
        got = together(lambda i: keep[i].post("/api/me/reauth", json={"secret": code}, headers=H).status_code)
        self.assertEqual(sorted(got), [200, 403], got)
        db.execute("UPDATE users SET totp_secret=NULL, totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
        db.close()

    def test_two_confirms_of_the_authenticator_sent_together_turn_it_on_once(self):   # batch 2 review, I2
        """Confirm pressed twice (a double click): both requests read the pending secret before either saves it. One
        turns two-factor sign-in on and gets the recovery codes that are stored; the other is told it's already on,
        and two-factor sign-in stays on (it used to copy the emptied pending secret over the new one)."""
        import threading, time
        from server import accounts, twofactor
        PWW = "conf2fa keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='conf2fa'").fetchone():
            accounts.create(db, "conf2fa", password=PWW)
        uid = db.execute("SELECT id FROM users WHERE username='conf2fa'").fetchone()[0]
        me = self.login("conf2fa", PWW)
        r = me.post("/api/me/2fa/start", json={"password": PWW}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        secret = r.json()["secret"]
        code = twofactor._code(secret, int(time.time() // twofactor.PERIOD))
        real, met = twofactor.verify, threading.Barrier(2)

        def verify(*a, **kw):   # each held after checking its code until the other has checked its own
            step = real(*a, **kw)
            met.wait(timeout=5)
            return step
        out = [None, None]
        with mock.patch.object(twofactor, "verify", verify):
            threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, me.post(
                "/api/me/2fa/confirm", json={"password": PWW, "code": code}, headers=H))) for i in (0, 1)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(r.status_code for r in out), [200, 409], [r.text for r in out])
        ok, other = sorted(out, key=lambda r: r.status_code)
        self.assertIn("already on", other.json()["detail"])
        self.assertTrue(me.get("/api/me/2fa", headers=H).json()["on"])
        stored = [row[0] for row in db.execute("SELECT code_hash FROM recovery_codes WHERE user_id=?", (uid,))]
        shown = ok.json()["recovery_codes"]
        self.assertEqual(len(stored), len(shown))
        self.assertTrue(stored and all(any(twofactor.recovery_matches(h, c) for h in stored) for c in shown))
        db.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL WHERE id=?", (uid,))
        db.execute("DELETE FROM recovery_codes WHERE user_id=?", (uid,))
        db.close()

    def test_unicode_digits_in_authenticator_codes(self):   # #1562
        """Full-width and Arabic-Indic digits work wherever an authenticator code is checked (turning 2FA on, sign-in,
        fresh check, new recovery codes) without 500ing or counting as a wrong code; non-ASCII non-digits such as
        superscripts, fractions, and lone surrogates are cleanly refused and never 500."""
        import hashlib, time
        from server import accounts, twofactor
        PWW = "uni1562 keeps a long passphrase"
        fw = lambda s: s.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
        ar = lambda s: s.translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))
        step = lambda: int(time.time() // twofactor.PERIOD)
        bad_non_digits = ("²²²²²²", "¹²³⁴⁵⁶", "½½½½½½", "日本語コード")

        # direct unit checks on twofactor helpers (including lone surrogates)
        s0, now = twofactor.new_secret(), 1_700_000_000
        c0 = twofactor._code(s0, now // twofactor.PERIOD)
        self.assertTrue(twofactor.looks_like_code(c0))
        self.assertTrue(twofactor.looks_like_code(fw(c0)))
        self.assertTrue(twofactor.looks_like_code(fw(c0[:3]) + "\u3000" + fw(c0[3:])))
        self.assertTrue(twofactor.looks_like_code(ar(c0)))
        self.assertTrue(twofactor.looks_like_code(ar(c0[:3]) + " " + ar(c0[3:])))
        for nope in (*bad_non_digits, "\ud800" * 6, "１２３４５", "１２３４５６７", "", None):
            self.assertFalse(twofactor.looks_like_code(nope), repr(nope))
            self.assertIsNone(twofactor.verify(s0, nope, now=now), repr(nope))
        self.assertEqual(twofactor.verify(s0, fw(c0[:3]) + "\u3000" + fw(c0[3:]), now=now), now // twofactor.PERIOD)
        self.assertEqual(twofactor.verify(s0, ar(c0), now=now), now // twofactor.PERIOD)
        wrong0 = next(f"{n:06d}" for n in range(10) if f"{n:06d}" != c0)
        self.assertIsNone(twofactor.verify(s0, fw(wrong0), now=now))
        self.assertIsNone(twofactor.verify(s0, ar(wrong0), now=now))
        self.assertFalse(twofactor.recovery_matches(twofactor.recovery_hash("abcd-efgh"), "\ud800" * 6))
        self.assertFalse(twofactor.recovery_matches(hashlib.sha256(b"abcdefgh").hexdigest(), "\ud800" * 6))

        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='uni1562'").fetchone():
            accounts.create(db, "uni1562", password=PWW)
        uid = db.execute("SELECT id FROM users WHERE username='uni1562'").fetchone()[0]
        fails = lambda: db.execute("SELECT totp_fails FROM users WHERE id=?", (uid,)).fetchone()[0]
        try:
            me = self.login("uni1562", PWW)

            # 1. Turning 2FA on (/api/me/2fa/confirm): full-width and Arabic-Indic work; wrong / non-digits 400
            r = me.post("/api/me/2fa/start", json={"password": PWW}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            secret = r.json()["secret"]
            wrong = lambda: next(f"{n:06d}" for n in range(10)
                                 if f"{n:06d}" not in {twofactor._code(secret, s) for s in range(step() - 2, step() + 3)})
            for bad in (*bad_non_digits, fw(wrong()), ar(wrong())):
                sec.throttle.clear(*list(sec.throttle._fails))
                r = me.post("/api/me/2fa/confirm", json={"password": PWW, "code": bad}, headers=H)
                self.assertEqual(r.status_code, 400, f"confirm {bad!r}: {r.status_code} {r.text}")
            self.assertFalse(me.get("/api/me/2fa").json()["on"])
            sec.throttle.clear(*list(sec.throttle._fails))
            code = twofactor._code(secret, step())
            r = me.post("/api/me/2fa/confirm", json={"password": PWW, "code": fw(code[:3]) + "\u3000" + fw(code[3:])}, headers=H)
            self.assertEqual((r.status_code, len(r.json()["recovery_codes"])), (200, 10), r.text)
            self.assertTrue(me.get("/api/me/2fa").json()["on"])
            # also confirm with Arabic-Indic digits
            db.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            secret = me.post("/api/me/2fa/start", json={"password": PWW}, headers=H).json()["secret"]
            code = twofactor._code(secret, step())
            r = me.post("/api/me/2fa/confirm", json={"password": PWW, "code": ar(code)}, headers=H)
            self.assertEqual((r.status_code, len(r.json()["recovery_codes"])), (200, 10), r.text)

            # 2. Sign-in code step (/api/login/code)
            def ticket():
                sec.throttle.clear(*list(sec.throttle._fails))
                r = client().post("/api/login", json={"username": "uni1562", "password": PWW}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                return r.json()["ticket"]

            db.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            code = twofactor._code(secret, step())
            r = client().post("/api/login/code", json={"ticket": ticket(), "code": fw(code)}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(fails(), 0)
            # reusing the same step in full-width digits answers 401 (never 500) and counts as 1 fail
            r = client().post("/api/login/code", json={"ticket": ticket(), "code": fw(code)}, headers=H)
            self.assertEqual(r.status_code, 401, r.text)
            self.assertEqual(fails(), 1)
            # Arabic-Indic right code signs in and resets fails to 0
            db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))
            code = twofactor._code(secret, step())
            r = client().post("/api/login/code", json={"ticket": ticket(), "code": ar(code)}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(fails(), 0)
            # wrong Arabic-Indic code answers 401 and increments fails
            r = client().post("/api/login/code", json={"ticket": ticket(), "code": ar(wrong())}, headers=H)
            self.assertEqual(r.status_code, 401, r.text)
            self.assertEqual(fails(), 1)
            # non-ASCII non-digits answer 401 (recovery path), never 500, and don't increment totp_fails
            for bad in bad_non_digits:
                r = client().post("/api/login/code", json={"ticket": ticket(), "code": bad}, headers=H)
                self.assertEqual(r.status_code, 401, f"login/code {bad!r}: {r.status_code} {r.text}")
            self.assertEqual(fails(), 1)

            # 3. Fresh check (/api/me/reauth)
            db.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            sec.throttle.clear(*list(sec.throttle._fails))
            r = me.post("/api/me/reauth", json={"secret": fw(twofactor._code(secret, step()))}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(fails(), 0)
            db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))
            sec.throttle.clear(*list(sec.throttle._fails))
            r = me.post("/api/me/reauth", json={"secret": ar(twofactor._code(secret, step()))}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(fails(), 0)
            sec.throttle.clear(*list(sec.throttle._fails))
            r = me.post("/api/me/reauth", json={"secret": fw(wrong())}, headers=H)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(fails(), 1)
            for bad in bad_non_digits:
                sec.throttle.clear(*list(sec.throttle._fails))
                r = me.post("/api/me/reauth", json={"secret": bad}, headers=H)
                self.assertEqual(r.status_code, 403, f"reauth {bad!r}: {r.status_code} {r.text}")
            self.assertEqual(fails(), 1)

            # 4. New recovery codes (/api/me/2fa/recovery-codes)
            db.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            sec.throttle.clear(*list(sec.throttle._fails))
            r = me.post("/api/me/2fa/recovery-codes", json={"code": fw(twofactor._code(secret, step()))}, headers=H)
            self.assertEqual((r.status_code, len(r.json()["recovery_codes"])), (200, 10), r.text)
            self.assertEqual(fails(), 0)
            db.execute("UPDATE users SET totp_last_step=0 WHERE id=?", (uid,))
            sec.throttle.clear(*list(sec.throttle._fails))
            r = me.post("/api/me/2fa/recovery-codes", json={"code": ar(twofactor._code(secret, step()))}, headers=H)
            self.assertEqual((r.status_code, len(r.json()["recovery_codes"])), (200, 10), r.text)
            self.assertEqual(fails(), 0)
            for bad in (*bad_non_digits, ar(wrong())):
                sec.throttle.clear(*list(sec.throttle._fails))
                r = me.post("/api/me/2fa/recovery-codes", json={"code": bad}, headers=H)
                self.assertEqual(r.status_code, 400, f"recovery-codes {bad!r}: {r.status_code} {r.text}")
        finally:
            db.execute("UPDATE users SET totp_secret=NULL, totp_pending=NULL, totp_last_step=0, totp_fails=0 WHERE id=?", (uid,))
            db.execute("DELETE FROM recovery_codes WHERE user_id=?", (uid,))
            db.close()

    def test_wrong_passwords_sent_together_are_throttled_after_the_free_tries(self):   # #1213.3
        """Twelve wrong passwords sent at once, each check slowed so all are in flight together: only the free tries
        (5, this account at this address) are checked, the rest wait, at sign-in and wherever a signed-in session is
        asked for its password. A right password isn't counted against the next tries."""
        import threading, time
        from server import accounts
        PWW = "tru1213 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='tru1213'").fetchone():
            accounts.create(db, "tru1213", password=PWW)
        db.close()
        me = self.login("tru1213", PWW)
        real = sec.verify_password

        def slow(*a):
            time.sleep(0.4)
            return real(*a)

        def together(send, n=12):
            sec.throttle.clear(*list(sec.throttle._fails))
            out = [None] * n
            with mock.patch.object(sec, "verify_password", slow):
                threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, send(i).status_code)) for i in range(n)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
            return sorted(out)

        bad = "not the right passphrase"
        checked = [401] * 5 + [429] * 7
        self.assertEqual(together(lambda i: client().post("/api/login", json={"username": "tru1213", "password": bad}, headers=H)), checked)
        checked = [403] * 5 + [429] * 7
        self.assertEqual(together(lambda i: me.post("/api/me/reauth", json={"secret": bad}, headers=H)), checked)
        self.assertEqual(together(lambda i: me.post("/api/me/password", json={"current": bad, "new": "a brand new long passphrase"}, headers=H)), checked)
        self.assertEqual(together(lambda i: me.post("/api/me/2fa/start", json={"password": bad}, headers=H)), checked)
        # a right password one after another is never held up, nor are the wrong ones after it
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertEqual([me.post("/api/me/reauth", json={"secret": PWW}, headers=H).status_code for _ in range(7)], [200] * 7)
        self.assertEqual([me.post("/api/me/reauth", json={"secret": bad}, headers=H).status_code for _ in range(6)], [403] * 5 + [429])
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertEqual([client().post("/api/login", json={"username": "tru1213", "password": PWW}, headers=H).status_code
                          for _ in range(7)], [200] * 7)

    def test_a_short_password_hold_always_asks_for_the_current_one(self):   # 0.3.0's security pass of #1430
        """Held for its own short password (no one-time password): even a fresh password sign-in types it as Current."""
        from server import accounts
        pw = "sid keeps a long passphrase"
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username='short1430'")
        uid, _ = accounts.create(db, "short1430", password=pw)
        db.execute("UPDATE users SET must_change_pw=1, temp_pw_expires=NULL WHERE id=?", (uid,))
        db.close()
        c = self.login("short1430", pw)
        r = c.post("/api/me/password", json={"new": "sid chose a longer passphrase"}, headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, "Type your current password, as Current password."))
        r = c.post("/api/me/password", json={"current": pw, "new": "sid chose a longer passphrase"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)

    def test_a_held_accounts_passkey_alone_cant_choose_its_password(self):   # 0.3.0's security pass of #1430
        """After an admin's reset, which keeps the account's passkeys (it may follow a lost phone), a passkey sign-in
        is asked for the one-time password as Current password, as is anyone after it expired; only a sign-in that
        typed the one-time password (here with the passkey as its second step) chooses a new one without it."""
        from server import accounts
        pw, asked = "pia keeps a long passphrase", "Type the one-time password you signed in with, as Current password."
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username='pk1430'")
        uid, _ = accounts.create(db, "pk1430", password=pw)
        db.close()
        key = SoftKey()
        self.add_passkey(self.login("pk1430", pw), pw, key, "Old phone")

        def passkey_alone():
            c = client()
            o = c.post("/api/login/passkey/options", json={}, headers=O).json()
            r = c.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"])}, headers=O)
            self.assertEqual((r.status_code, r.json()["must_change_pw"]), (200, True), r.text)
            return c

        def reset():
            x = dbm.connect()
            temp = accounts.set_temp_password(x, uid)
            x.close()
            return temp

        temp = reset()
        thief = passkey_alone()
        r = thief.post("/api/me/password", json={"new": "the thief chose this one"}, headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, asked))
        r = thief.post("/api/me/password", json={"current": "not the one-time one", "new": "the thief chose this one"}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(client().post("/api/login", json={"username": "pk1430", "password": temp}, headers=H).status_code, 200,
                         "the one-time password the admin gave out still works")
        # typed as Current password, read aloud (in capitals, spaced) as at sign-in, it chooses one
        r = thief.post("/api/me/password", json={"current": temp.upper().replace("-", " "), "new": "pia chose this one first"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        # expired: a passkey sign-in chooses none, without it or with it
        temp = reset()
        x = dbm.connect()
        x.execute("UPDATE users SET temp_pw_expires=? WHERE id=?", (dbm.now() - 60, uid))
        x.close()
        late = passkey_alone()
        for body in ({"new": "chosen after it expired"}, {"current": temp, "new": "chosen after it expired"}):
            r = late.post("/api/me/password", json=body, headers=H)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertIn("expired", r.json()["detail"])
        # the one-time password typed at sign-in, the passkey its second step: not asked again (#1430's first change)
        temp = reset()
        c = client()
        t = c.post("/api/login", json={"username": "pk1430", "password": temp}, headers=H).json()["ticket"]
        o = c.post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
        r = c.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]), "ticket": t}, headers=O)
        self.assertEqual(r.status_code, 200, r.text)
        r = c.post("/api/me/password", json={"new": "pia chose this one herself"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get("/api/me").json()["user"]["must_change_pw"], False)
        self.assertIn("ticket", client().post("/api/login", json={"username": "pk1430", "password": "pia chose this one herself"},
                                              headers=H).json())

    def test_one_time_password_tries_are_held_like_any_other(self):   # #1213.3 with #1430
        """A one-time password read aloud (in capitals, or spaced) is checked as the form it's stored in, one hash a
        try (0.3.0's security pass: two, as typed and read aloud, timed apart an account with one waiting): twelve
        sent at once still get only the free tries (5), and a right one isn't counted against the next. A password
        change that checks no password (a first sign-in's own, or the one asked to type it) uses up no try."""
        import threading, time
        from server import accounts
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username='otp1213'")
        uid, temp = accounts.create(db, "otp1213")
        db.close()
        real, calls = sec.verify_password, []

        def slow(*a):
            calls.append(a[1])
            time.sleep(0.4)
            return real(*a)

        sec.throttle.clear(*list(sec.throttle._fails))
        bad = "abcd efgh jkmn pqrs"   # read aloud: a second form to check, still wrong
        out = [None] * 12
        with mock.patch.object(sec, "verify_password", slow):
            send = lambda i: client().post("/api/login", json={"username": "otp1213", "password": bad}, headers=H).status_code   # noqa: E731
            threads = [threading.Thread(target=lambda i=i: out.__setitem__(i, send(i))) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(out), [401] * 5 + [429] * 7)
        self.assertEqual(len(calls), 5)   # five tries, one hash each
        self.assertEqual(set(calls), {accounts.temp_password_said(bad)})   # in the form it's stored in
        # a right one read aloud is given back: never held up, nor are the wrong ones after it
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertEqual([client().post("/api/login", json={"username": "otp1213", "password": temp.upper()}, headers=H).status_code
                          for _ in range(7)], [200] * 7)
        # a stored hash made new at a sign-in read aloud is the form it's stored in, so it still signs in as given out
        with mock.patch.object(sec, "needs_rehash", lambda h: True):
            r = client().post("/api/login", json={"username": "otp1213", "password": temp.upper().replace("-", " ")}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(client().post("/api/login", json={"username": "otp1213", "password": temp}, headers=H).status_code, 200)
        self.assertEqual([client().post("/api/login", json={"username": "otp1213", "password": bad}, headers=H).status_code
                          for _ in range(6)], [401] * 5 + [429])
        # a password change that checks none: 4 wrong ones, then ones with none to check, and the fifth wrong is still free
        sec.throttle.clear(*list(sec.throttle._fails))
        fresh, stale = self.login("otp1213", temp), self.login("otp1213", temp)
        x = dbm.connect()
        x.execute("UPDATE sessions SET verified_at=? WHERE id=(SELECT MAX(id) FROM sessions)", (dbm.now() - 3600,))   # stale's
        x.close()
        sec.throttle.clear(*list(sec.throttle._fails))
        wrong = lambda: stale.post("/api/me/password", json={"current": "not it at all", "new": "a brand new long passphrase"}, headers=H).status_code   # noqa: E731
        self.assertEqual([wrong() for _ in range(4)], [403] * 4)
        for _ in range(3):
            r = stale.post("/api/me/password", json={"new": "a brand new long passphrase"}, headers=H)   # none typed: asked for it
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "Type the one-time password you signed in with, as Current password."))
            self.assertEqual(fresh.post("/api/me/password", json={"new": "short"}, headers=H).status_code, 400)   # the first change's, not asked
        self.assertEqual([wrong(), wrong()], [403, 429])

    def test_breached_and_context_passwords_are_refused(self):
        from server import accounts
        breached = ("correct horse battery staple", "Correct Horse Battery Staple 1!", "iloveyouiloveyou", "passwordpassword1")
        for pw in breached:
            self.assertIn("breached passwords", sec.password_problem(pw, "someone") or "", pw)
        self.assertIn("Sanguity", sec.password_problem("sanguity sanguity 2026", "x"))
        self.assertIn("username", sec.password_problem("benjamin benjamin 12", "benjamin"))
        self.assertIsNone(sec.password_problem("kettle orbit marsh velvet", "ben"))
        # refused wherever a password is chosen: a password change (setup and accounts.create use the same check)
        ben = self.login("ben")
        r = ben.post("/api/me/password", json={"current": PW["ben"], "new": "correct horse battery staple"}, headers=H)
        self.assertEqual(r.status_code, 400)
        self.assertIn("breached passwords", r.json()["detail"])
        db = dbm.connect()
        with self.assertRaises(accounts.AccountError):
            accounts.create(db, "famous", password="Correct Horse Battery Staple")
        db.close()
        self.assertEqual(self.login("ben").get("/api/me").status_code, 200)   # the old password still works

    def test_csrf(self):
        c = client()
        self.assertEqual(c.post("/api/login", json={"username": "x", "password": "y"}).status_code, 403)   # no header
        r = c.post("/api/login", json={"username": "x", "password": "y"}, headers={**H, "Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)
        r = c.post("/api/login", json={"username": "x", "password": "y"}, headers={**H, "Origin": "http://testserver"})
        self.assertEqual(r.status_code, 401)
        # behind a reverse proxy that rewrites Host: its X-Forwarded-Host, or an address in PUBLIC_ORIGINS
        r = c.post("/api/login", json={"username": "x", "password": "y"},
                   headers={**H, "Origin": "https://nas.home:8443", "X-Forwarded-Host": "nas.home:8443"})
        self.assertEqual(r.status_code, 401)
        r = c.post("/api/login", json={"username": "x", "password": "y"}, headers={**H, "Origin": "https://health.example.com"})
        self.assertEqual(r.status_code, 401)
        r = c.post("/api/login", json={"username": "x", "password": "y"},   # a proxy that spells out the default port
                   headers={**H, "Origin": "https://nas.home", "X-Forwarded-Host": "nas.home:443"})
        self.assertEqual(r.status_code, 401)
        r = c.post("/api/login", json={"username": "x", "password": "y"},
                   headers={**H, "Origin": "https://evil.example", "X-Forwarded-Host": "nas.home:8443"})
        self.assertEqual(r.status_code, 403)

    def test_throttle(self):
        c = client()
        codes = [c.post("/api/login", json={"username": "nobody", "password": "wrong password here"}, headers=H).status_code for _ in range(7)]
        self.assertEqual(codes[:5], [401] * 5)
        self.assertEqual(codes[-1], 429)

    def test_known_device_isnt_locked_out(self):
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='kim'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('kim', ?, 0)", (sec.hash_password(PW["sam"]),))
        kim_id = db.execute("SELECT id FROM users WHERE username='kim'").fetchone()[0]
        db.close()
        kim = client()   # Kim's own browser signs in once and is remembered
        self.assertEqual(kim.post("/api/login", json={"username": "kim", "password": PW["sam"]}, headers=H).status_code, 200)
        self.assertTrue(any(c.name == "sg_device" for c in kim.cookies.jar))
        stranger = client()   # same address (as behind a reverse proxy), no device cookie
        codes = [stranger.post("/api/login", json={"username": "kim", "password": "not kim's password"}, headers=H).status_code for _ in range(8)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(client().post("/api/login", json={"username": "kim", "password": PW["sam"]}, headers=H).status_code, 429)
        self.assertEqual(kim.post("/api/login", json={"username": "kim", "password": PW["sam"]}, headers=H).status_code, 200)
        # a device cookie only counts for its own account, and an admin reset forgets every device
        db = dbm.connect()
        token = next(c.value for c in kim.cookies.jar if c.name == "sg_device")
        self.assertIsNone(main._known_device(type("R", (), {"headers": Headers({"cookie": f"sg_device={token}"})})(), db, {"id": kim_id + 999}))
        db.execute("DELETE FROM devices WHERE user_id=?", (kim_id,))
        db.close()
        self.assertEqual(kim.post("/api/login", json={"username": "kim", "password": PW["sam"]}, headers=H).status_code, 429)

    def test_one_account_guessed_at_from_ever_changing_addresses_gets_no_more_than_100_wrong_passwords_an_hour(self):
        """(batch 2 review, I1; ASVS 4.0.3 2.2.1) A guesser sends one wrong password for one account each time it may,
        each from a new address, for three hours on a made-up clock: no more than 100 are checked in any hour,
        the first included, and the stop is lifted by time (the third hour's are checked too). While it holds, a
        right password from a new browser waits, and the browser the person signed in from before still gets in."""
        import types
        from fastapi.testclient import TestClient
        from server import accounts
        PWW = "cap100 keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='cap100'").fetchone():
            accounts.create(db, "cap100", password=PWW)
        db.close()
        mine = client()   # the person's own browser, signed in before
        self.assertEqual(mine.post("/api/login", json={"username": "cap100", "password": PWW}, headers=H).status_code, 200)
        sec.throttle.clear(*list(sec.throttle._fails))
        start = now = __import__("time").time()
        clock = types.SimpleNamespace(time=lambda: now)
        checked = []

        def verify(stored, pw):   # a wrong one reaching the hash, when (the hash itself is slow, and not what's tested)
            if pw != PWW:
                checked.append(now)
            return pw == PWW
        last_hour = lambda: sum(1 for t in checked if now - 3600 < t <= now)  # noqa: E731
        held, n = False, 0
        with mock.patch.object(sec, "time", clock), mock.patch.object(sec, "verify_password", verify):
            while now < start + 3 * 3600:
                n += 1
                stranger = TestClient(main.app, base_url="http://testserver", client=(f"10.{n >> 16 & 255}.{n >> 8 & 255}.{n & 255}", 50000))
                r = stranger.post("/api/login", json={"username": "cap100", "password": "not the right passphrase"}, headers=H)
                self.assertIn(r.status_code, (401, 429), r.text)
                if r.status_code == 429:
                    self.assertIn("Too many", r.json()["detail"])
                if not held and last_hour() >= 100:   # the stop holds: a new browser waits; the person's own gets in
                    held = True
                    n += 1
                    other = TestClient(main.app, base_url="http://testserver", client=(f"10.{n >> 16 & 255}.{n >> 8 & 255}.{n & 255}", 50000))
                    self.assertEqual(other.post("/api/login", json={"username": "cap100", "password": PWW}, headers=H).status_code, 429)
                    self.assertEqual(mine.post("/api/login", json={"username": "cap100", "password": PWW}, headers=H).status_code, 200)
                now += int(r.headers.get("Retry-After") or 1) if r.status_code == 429 else 1
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertTrue(held)
        worst = max(sum(1 for u in checked if t <= u < t + 3600) for t in checked)
        first = sum(1 for t in checked if t < start + 3600)
        self.assertLessEqual(max(first, worst), 100, f"wrong passwords checked: {first} in the first hour, {worst} in the worst")
        self.assertTrue(any(t >= start + 2 * 3600 for t in checked))   # lifted by time: no admin needed

    def test_a_shared_browser_counts_each_account_apart(self):   # #1187: the known-browser key names its account
        db = dbm.connect()
        for n in ("tab1187a", "tab1187b"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (n,)).fetchone():
                db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, ?, 0)", (n, sec.hash_password(PW["sam"])))
        db.close()
        tablet = client()   # one browser both have signed in from, so it's known to each
        for n in ("tab1187a", "tab1187b"):
            self.assertEqual(tablet.post("/api/login", json={"username": n, "password": PW["sam"]}, headers=H).status_code, 200)
        wrong = lambda: tablet.post("/api/login", json={"username": "tab1187a", "password": "not the password"}, headers=H).status_code  # noqa: E731
        self.assertEqual([wrong() for _ in range(4)], [401] * 4)
        # the other account's right password clears only its own count, never the one guessed at
        self.assertEqual(tablet.post("/api/login", json={"username": "tab1187b", "password": PW["sam"]}, headers=H).status_code, 200)
        self.assertEqual(wrong(), 401)
        self.assertEqual(wrong(), 429)
        self.assertEqual(tablet.post("/api/login", json={"username": "tab1187a", "password": PW["sam"]}, headers=H).status_code, 429)
        # and that account's wait never holds up the other's sign-in from the same browser
        self.assertEqual(tablet.post("/api/login", json={"username": "tab1187b", "password": PW["sam"]}, headers=H).status_code, 200)

    def test_no_typed_username_spells_another_steps_throttle_key(self):   # #1187
        import time
        from server import accounts, crypto, twofactor
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='vic1187'").fetchone():
            accounts.create(db, "vic1187", password="vic keeps a long passphrase")
        uid = db.execute("SELECT id FROM users WHERE username='vic1187'").fetchone()[0]
        secret = twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0 WHERE id=?", (crypto.enc(secret), uid))
        db.close()
        stranger = client()   # no account, from the same address (as behind a reverse proxy)
        for name in (f"2fa|{uid}", "pw|vic1187", "setup"):
            codes = [stranger.post("/api/login", json={"username": name, "password": "not a password here"}, headers=H).status_code
                     for _ in range(6)]
            self.assertEqual(codes[-1], 429, name)   # (held back on its own keys)
        c = client()
        t = c.post("/api/login", json={"username": "vic1187", "password": "vic keeps a long passphrase"}, headers=H).json()["ticket"]
        r = c.post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, int(time.time() // twofactor.PERIOD))}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)   # her code step isn't held back by "2fa|<her id>"'s tries
        r = c.post("/api/me/reauth", json={"secret": "vic keeps a long passphrase"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)   # nor her password checks by "pw|vic1187"'s
        self.assertEqual(client().post("/api/setup", json={"code": "WRONG-CODE", "username": "x", "password": "y" * 16},
                                       headers=H).status_code, 409)   # nor setup by "setup"'s (set up already: 409, not 429)

    def test_made_up_passkey_answers_dont_count_and_a_known_browser_counts_on_its_own(self):   # #1187's review
        """As a return from the sign-in provider: everyone behind one reverse proxy has its address, so a passkey's
        answer whose state matches nothing isn't counted (nor kept as a failed sign-in), a browser that has signed in
        here before counts its own failures, and the fresh check counts on the signed-in account."""
        from server import accounts
        pw = "kim keeps a long passphrase too"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='kim1187'").fetchone():
            accounts.create(db, "kim1187", password=pw)
        db.close()
        kim, key = client(), SoftKey()
        self.assertEqual(kim.post("/api/login", json={"username": "kim1187", "password": pw}, headers=H).status_code, 200)
        self.add_passkey(kim, pw, key)   # her browser is known now (sg_device), and her second step is the passkey
        sec.throttle.clear(*list(sec.throttle._fails))
        failures = lambda: dbm.connect().execute("SELECT COUNT(*) FROM signin_failures").fetchone()[0]  # noqa: E731
        kept, stranger = failures(), client()
        for i in range(25):
            r = stranger.post("/api/login/passkey", json={"state": f"made-up-{i}", "credential": {}}, headers=O)
            self.assertEqual(r.status_code, 401, r.text)
        self.assertEqual(failures(), kept, "not kept as failed sign-ins: anyone could add them without limit")
        self.assertEqual(sec.throttle._fails, {}, "nor counted")
        for _ in range(20):   # real states, answered by a passkey not registered here: counted with the address
            o = stranger.post("/api/login/passkey/options", json={}, headers=O).json()
            r = stranger.post("/api/login/passkey", json={"state": o["state"], "credential": SoftKey().get(o["options"])}, headers=O)
            self.assertEqual(r.status_code, 401, r.text)
        o = client().post("/api/login/passkey/options", json={}, headers=O).json()
        self.assertEqual(client().post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"])},
                                       headers=O).status_code, 429, "a browser not known here: held up with its address")
        t = kim.post("/api/login", json={"username": "kim1187", "password": pw}, headers=H).json()["ticket"]
        o = kim.post("/api/login/passkey/options", json={"ticket": t}, headers=O).json()
        r = kim.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"]), "ticket": t}, headers=O)
        self.assertEqual(r.status_code, 200, "her own browser's second step: counted on its own")
        o = kim.post("/api/login/passkey/options", json={}, headers=O).json()
        r = kim.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"])}, headers=O)
        self.assertEqual(r.status_code, 200, "and a passkey on its own")
        o = kim.post("/api/me/reauth/passkey/options", headers=O).json()
        r = kim.post("/api/me/reauth/passkey", json={"state": o["state"], "credential": key.get(o["options"])}, headers=O)
        self.assertEqual(r.status_code, 200, "and the fresh check, on her account")
        for _ in range(5):   # her own browser's failures still wait
            o = kim.post("/api/login/passkey/options", json={}, headers=O).json()
            self.assertEqual(kim.post("/api/login/passkey", json={"state": o["state"], "credential": SoftKey().get(o["options"])},
                                      headers=O).status_code, 401)
        o = kim.post("/api/login/passkey/options", json={}, headers=O).json()
        self.assertEqual(kim.post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"])},
                                  headers=O).status_code, 429)
        sec.throttle.clear(*list(sec.throttle._fails))

    def test_lone_surrogate_auth_is_refused_and_counted(self):   # #1569
        """A lone UTF-16 surrogate (\\ud800) in any auth input never causes a 500: login refuses it with 401 and
        counts it against the throttle, and code, passkey, reauth, password change and OIDC return refuse with 4xx."""
        from server import accounts, twofactor
        pw = "surrogate account long passphrase"
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username='sur1569'")
        uid, _ = accounts.create(db, "sur1569", password=pw)
        secret = twofactor.new_secret()
        from server import crypto
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(secret), uid))
        accounts.new_recovery_codes(db, uid)
        db.close()

        def post_raw(c, path, payload, headers=H):
            return c.post(path, content=json.dumps(payload).encode("ascii"),
                          headers={**headers, "Content-Type": "application/json"})

        # lone surrogate username: 401 and counted (6th try waits with 429)
        sec.throttle.clear(*list(sec.throttle._fails))
        for _ in range(5):
            r = post_raw(client(), "/api/login", {"username": "\ud800", "password": "not a real password"})
            self.assertEqual(r.status_code, 401, r.text)
        r = post_raw(client(), "/api/login", {"username": "\ud800", "password": "not a real password"})
        self.assertEqual(r.status_code, 429, r.text)
        self.assertIn("retry-after", {k.lower() for k in r.headers})

        # lone surrogate password for an existing account: 401 and counted (6th try waits even with right password)
        sec.throttle.clear(*list(sec.throttle._fails))
        for _ in range(5):
            r = post_raw(client(), "/api/login", {"username": "sur1569", "password": "\ud800"})
            self.assertEqual(r.status_code, 401, r.text)
        r = client().post("/api/login", json={"username": "sur1569", "password": pw}, headers=H)
        self.assertEqual(r.status_code, 429, r.text)

        # lone surrogate password for a missing account: 401 and counted
        sec.throttle.clear(*list(sec.throttle._fails))
        for _ in range(5):
            r = post_raw(client(), "/api/login", {"username": "nobody1569", "password": "\ud800"})
            self.assertEqual(r.status_code, 401, r.text)
        r = post_raw(client(), "/api/login", {"username": "nobody1569", "password": "\ud800"})
        self.assertEqual(r.status_code, 429, r.text)

        # /api/login/code, /api/login/passkey/options, /api/login/passkey, /api/login/oidc/return with surrogates
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertEqual(post_raw(client(), "/api/login/code", {"ticket": "\ud800", "code": "123456"}).status_code, 401)
        t = client().post("/api/login", json={"username": "sur1569", "password": pw}, headers=H).json()["ticket"]
        self.assertEqual(post_raw(client(), "/api/login/code", {"ticket": t, "code": "\ud800"}).status_code, 401)
        self.assertEqual(post_raw(client(), "/api/login/passkey/options", {"ticket": "\ud800"}, headers=O).status_code, 401)
        self.assertEqual(post_raw(client(), "/api/login/passkey", {"state": "\ud800", "credential": {}}, headers=O).status_code, 401)
        self.assertEqual(post_raw(client(), "/api/login/passkey", {"state": "x", "ticket": "\ud800", "credential": {}}, headers=O).status_code, 401)
        o = client().post("/api/login/passkey/options", json={}, headers=O).json()
        self.assertEqual(post_raw(client(), "/api/login/passkey", {"state": o["state"], "credential": {"id": "\ud800", "response": {}}}, headers=O).status_code, 401)
        self.assertEqual(post_raw(client(), "/api/login/oidc/return", {"state": "\ud800", "code": "\ud800"}).status_code, 401)

        # signed-in routes: reauth and change_password, plus username_problem / password_problem
        sec.throttle.clear(*list(sec.throttle._fails))
        c = client()
        t = c.post("/api/login", json={"username": "sur1569", "password": pw}, headers=H).json()["ticket"]
        self.assertEqual(c.post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, int(__import__("time").time() // 30))}, headers=H).status_code, 200)
        self.assertEqual(post_raw(c, "/api/me/reauth", {"secret": "\ud800"}).status_code, 403)
        self.assertEqual(post_raw(c, "/api/me/password", {"current": "\ud800", "new": "another long passphrase here"}).status_code, 403)
        self.assertEqual(post_raw(c, "/api/me/password", {"current": pw, "new": "long enough \ud800 password"}).status_code, 400)
        self.assertIsNotNone(sec.username_problem("bad\ud800name"))
        self.assertIsNotNone(sec.password_problem("long enough \ud800 password"))
        sec.throttle.clear(*list(sec.throttle._fails))

    def test_a_username_is_kept_without_invisible_characters(self):
        """A control or direction character in a new account's name is left out, as in a profile's: the name of one there
        already is taken, one of such characters alone is no name. Letters of any script are kept."""
        ben = self.login("ben")
        make = lambda name: ben.post("/api/users", json={"username": name}, headers=H)
        for typed, kept in (("\u202eabc", "abc"), ("a\x00b", "ab"), ("no\u200bra\ufeff", "nora"), ("أح\u200fمد", "أحمد"), ("דנה", "דנה")):
            r = make(typed)
            self.assertEqual((r.status_code, r.json().get("username")), (200, kept), r.text)
            self.assertIn(kept, [u["username"] for u in ben.get("/api/users").json()])
            again = make(kept + "\u2069")
            self.assertEqual((again.status_code, again.json()["detail"]), (409, "That username is taken."))
            self.assertEqual(ben.request("DELETE", f"/api/users/{r.json()['id']}", json={"confirm_name": kept}, headers=H).status_code, 200)
        self.assertEqual((make("\u202e\u2066").status_code, make("\u202e\u2066").json()["detail"]), (400, "Usernames are 1 to 64 characters."))

    def test_an_account_is_found_by_its_name_as_it_was_typed(self):
        """A name typed with a joiner, as ordinary Persian spelling has, is kept without it, and finds its account both
        ways: to sign in, to share with, to hand a profile to, to give one an owner and on the command line. An older
        account whose name was kept with one is found by that name, and never taken for the other. Tries under any
        spelling of a name count together."""
        from server import accounts, crypto, manage, profiles as prof, twofactor
        typed, kept, older = "علی\u200cرضا", "علیرضا", "علی\u200cاکبر"
        pw, db = "twelve humble otters singing", dbm.connect()
        self.addCleanup(db.close)
        before = [r["id"] for r in db.execute("SELECT id FROM users")], [r["id"] for r in db.execute("SELECT id FROM profiles")]

        def tidy():
            for table, ids in zip(("profiles", "users"), reversed(before)):
                db.execute(f"DELETE FROM {table} WHERE id NOT IN ({','.join('?' * len(ids))})", ids)
        self.addCleanup(tidy)
        mine = accounts.create(db, "namer3", is_admin=True, password=pw)[0]
        namer = self.login("namer3", pw)
        db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc(twofactor.new_secret()), mine))   # (an admin's pages ask for one)
        uid = accounts.create(db, typed, password=pw)[0]
        old = db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, ?, ?)", (older, sec.hash_password(pw), dbm.now())).lastrowid
        gone = accounts.create(db, "leaving3", password=pw)[0]
        sign_in = lambda name, p=pw: client().post("/api/login", json={"username": name, "password": p}, headers=H).status_code
        sec.throttle._fails.clear()
        self.addCleanup(sec.throttle._fails.clear)
        self.assertEqual([sign_in(n) for n in (typed, kept, older, older.replace("\u200c", ""))], [200, 200, 200, 401])
        self.assertIsNone(accounts.named(db, "\ud800"), "text that can't be kept names nobody")
        # shared with, by either name
        pid = prof.create_profile(db, "Shared by name (fictional)", owner_id=mine)
        share = lambda name: namer.put(f"/api/profiles/{pid}/members", json={"username": name, "role": "viewer"}, headers=H).status_code
        members = lambda p: {m["user_id"] for m in db.execute("SELECT user_id FROM memberships WHERE profile_id=?", (p,))}
        self.assertEqual((share(typed), share(older), share("nobody\u200chere")), (200, 200, 404))
        self.assertEqual(members(pid) & {uid, old}, {uid, old})
        # handed over, and given to an owner
        left = prof.create_profile(db, "Handed over (fictional)", owner_id=gone)
        r = namer.request("DELETE", f"/api/users/{gone}", json={"confirm_name": "leaving3", "hand_to": typed}, headers=H)
        self.assertEqual((r.status_code, members(left)), (200, {uid}), r.text)
        lost = prof.create_profile(db, "Without an owner (fictional)")
        r = namer.post(f"/api/ownerless/{lost}/owner", json={"username": typed}, headers=H)
        self.assertEqual((r.status_code, members(lost)), (200, {uid}), r.text)
        self.assertEqual([manage._user(db, n)["id"] for n in (typed, kept, older)], [uid, uid, old])
        # an account disabled under the very name typed isn't passed over for another
        db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, ?, ?)", (older.replace("\u200c", ""), sec.hash_password(pw), dbm.now()))
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (old,))
        self.assertEqual((share(older), sign_in(older)), (404, 401))
        # wrong tries under any spelling count against the one account
        sec.throttle._fails.clear()
        got = [sign_in(kept[:i] + "\u200c" + kept[i:], "wrong") for i in range(1, 6)]
        self.assertEqual((got, sign_in(kept, "wrong")), ([401] * 5, 429))

    OLDER = ("kaj\u200csa", "nils\u200b", "\u200flea", "a\u200cb" * 21 + "z", "\u200d", "Olafur3", "Émile", "علی\u200cاکبر")

    def older_accounts(self, *names):
        """Accounts as they were saved before names were kept without invisible characters; gone after the test."""
        from server import accounts
        db, pw = dbm.connect(), "twelve humble otters singing"
        before = [r["id"] for r in db.execute("SELECT id FROM users")]

        def tidy():
            db.execute(f"DELETE FROM users WHERE id NOT IN ({','.join('?' * len(before))})", before)
            db.close()
            sec.throttle._fails.clear()
        self.addCleanup(tidy)
        for n in names:
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, ?, ?)", (n, sec.hash_password(pw), dbm.now()))
        sec.throttle._fails.clear()
        return accounts, db, pw

    def test_an_older_account_still_signs_in_by_its_own_name(self):
        """Whatever its name holds, typed as ever: with spaces round it, in capitals, or with more after 64 characters.
        One whose plain spelling is another account's name is still told from it."""
        _, db, pw = self.older_accounts(*self.OLDER, "kajsa")
        db.execute("UPDATE users SET pw_hash=? WHERE username='kajsa'", (sec.hash_password("eleven brisk foxes humming"),))
        sign_in = lambda name, p=pw: client().post("/api/login", json={"username": name, "password": p}, headers=H).status_code   # noqa: E731
        for name in self.OLDER:
            with self.subTest(name=ascii(name)):
                self.assertEqual([sign_in(n) for n in (name, f"  {name} ", name.upper() if name.isascii() else name)], [200] * 3)
        self.assertEqual(len(self.OLDER[3]), 64)
        self.assertEqual(sign_in(self.OLDER[3] + "more"), 200)
        self.assertEqual((sign_in("kajsa", "eleven brisk foxes humming"), sign_in("kajsa"), sign_in("kaj\u200csa", "eleven brisk foxes humming")), (200, 401, 401))

    def test_a_new_account_never_gets_an_older_ones_name(self):
        """However the older one's is stored: typed the same, without its invisible characters, with others, or in capitals.
        A name is at most 64 characters as it's typed, so it can be typed again to sign in."""
        accounts, db, pw = self.older_accounts(*self.OLDER)
        for name in ("kaj\u200csa", "kajsa", "k\u200dajsa", "KAJ\u200cSA", "Kajsa", "nils", "nils\u200b", "lea", "olafur3\u200b", "علی\u200cاکبر", "علیاکبر"):
            with self.subTest(name=ascii(name)):
                with self.assertRaises(accounts.AccountError) as e:
                    accounts.create(db, name, password=pw)
                self.assertEqual((str(e.exception), e.exception.status), ("That username is taken.", 409))
        with self.assertRaises(accounts.AccountError) as e:
            accounts.create(db, "\u200d" * 5 + "b" * 62, password=pw)
        self.assertEqual(str(e.exception), "Usernames are 1 to 64 characters.")
        accounts.create(db, "kajsa2", password=pw)

    def test_the_wait_after_wrong_tries_is_the_same_for_a_name_nobody_has(self):
        """Five wrong tries with one spelling of a name, then two with another: the same answers whether or not there's an
        account, older, new or disabled. On a browser that has signed in to an account, its tries are that account's own."""
        from unittest import mock
        accounts, db, pw = self.older_accounts("kaj\u200csa", "eri\u200cka", "erika", "nils\u200b", "marta3", "ingrid3")
        db.execute("UPDATE users SET disabled=1 WHERE username='ingrid3'")
        spell = (lambda n: n, lambda n: n.replace("\u200c", "").replace("\u200b", ""), lambda n: n[:1] + "\u200d" + n[1:], lambda n: n.upper())

        def tries(name, first, then):
            sec.throttle._fails.clear()
            got = [client().post("/api/login", json={"username": s(name), "password": "surely a wrong one"}, headers=H) for s in [first] * 5 + [then] * 2]
            return [(r.status_code, "retry-after" in r.headers, r.status_code == 401 and r.text) for r in got]
        with mock.patch.object(sec, "verify_password", lambda *a: False):   # weakened: each is wrong: only the counting is looked at
            for there, nobody in (("kaj\u200csa", "maj\u200cna"), ("eri\u200cka", "eli\u200cna"), ("nils\u200b", "lars\u200b"), ("marta3", "petra3"), ("ingrid3", "sigrid3")):
                for i, first in enumerate(spell):
                    for j, then in enumerate(spell):
                        with self.subTest(name=ascii(there), first=i, then=j):
                            self.assertEqual(tries(there, first, then), tries(nobody, first, then))
        sec.throttle._fails.clear()
        c = client()
        sign_in = lambda name, p: c.post("/api/login", json={"username": name, "password": p}, headers=H).status_code   # noqa: E731
        self.assertEqual((sign_in("eri\u200cka", pw), sign_in("erika", pw)), (200, 200))
        self.assertEqual([sign_in("eri\u200cka", "wrong") for _ in range(5)], [401] * 5)
        self.assertEqual((sign_in("erika", pw), sign_in("eri\u200cka", pw)), (200, 429), "one's right password doesn't clear the other's tries")

    def test_malformed_passkey_answer_and_options_flood_throttled(self):   # #1569
        """A passkey answer whose response isn't an object is refused with 4xx (never 500) for an existing credential
        at sign-in, reauth and registration; and flooding /api/login/passkey/options is throttled with 429 while
        legitimate sign-ins (and known browsers behind the same address) keep working."""
        from server import accounts, passkeys
        pw = "passkey hardening long passphrase"
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username='pk1569'")
        accounts.create(db, "pk1569", password=pw)
        db.close()
        user_c, key = client(), SoftKey()
        self.assertEqual(user_c.post("/api/login", json={"username": "pk1569", "password": pw}, headers=H).status_code, 200)
        self.add_passkey(user_c, pw, key)

        # malformed response for an existing credential: 401 STALE (never 500)
        for bad_resp in (["x"], [], "not-an-object", 123, True, None, {"userHandle": [1]}):
            sec.throttle.clear(*list(sec.throttle._fails))
            o = client().post("/api/login/passkey/options", json={}, headers=O).json()
            r = client().post("/api/login/passkey",
                              json={"state": o["state"], "credential": {"id": SoftKey.b64(key.cid), "response": bad_resp}},
                              headers=O)
            self.assertEqual((r.status_code, r.json()["detail"]), (401, passkeys.STALE), f"response={bad_resp!r}: {r.text}")

        # same on reauth/passkey: 403 STALE (never 500)
        sec.throttle.clear(*list(sec.throttle._fails))
        o = user_c.post("/api/me/reauth/passkey/options", headers=O).json()
        r = user_c.post("/api/me/reauth/passkey",
                        json={"state": o["state"], "credential": {"id": SoftKey.b64(key.cid), "response": ["x"]}},
                        headers=O)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, passkeys.STALE), r.text)

        # malformed registration credential (non-object response, non-list transports, surrogate name): never 500
        o = user_c.post("/api/me/passkeys/options", json={"password": pw}, headers=O).json()
        r = user_c.post("/api/me/passkeys", json={"state": o["state"], "credential": {"id": "x", "response": ["x"]}, "name": "Bad"}, headers=O)
        self.assertEqual(r.status_code, 400, r.text)
        o = user_c.post("/api/me/passkeys/options", json={"password": pw}, headers=O).json()
        cred = SoftKey().create(o["options"])
        cred["response"]["transports"] = [["usb"]]
        r = user_c.post("/api/me/passkeys", json={"state": o["state"], "credential": cred, "name": "OddTransports"}, headers=O)
        self.assertEqual(r.status_code, 200, r.text)
        o = user_c.post("/api/me/passkeys/options", json={"password": pw}, headers=O).json()
        r = user_c.post("/api/me/passkeys",
                        content=json.dumps({"state": o["state"], "credential": SoftKey().create(o["options"]), "name": "bad\ud800name"}).encode("ascii"),
                        headers={**O, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400, r.text)
        # renaming a passkey with a lone surrogate: 400 (never 500)
        pk_id = user_c.get("/api/me/passkeys").json()["passkeys"][0]["id"]
        r = user_c.patch(f"/api/me/passkeys/{pk_id}",
                         content=json.dumps({"name": "bad\ud800rename"}).encode("ascii"),
                         headers={**H, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 400, r.text)

        # /api/login/passkey/options flood from an unknown browser is throttled with 429
        sec.throttle.clear(*list(sec.throttle._fails))
        stranger = client()
        for i in range(20):
            r = stranger.post("/api/login/passkey/options", json={}, headers=O)
            self.assertEqual(r.status_code, 200, f"call {i}: {r.text}")
        r = stranger.post("/api/login/passkey/options", json={}, headers=O)
        self.assertEqual(r.status_code, 429, r.text)
        self.assertIn("retry-after", {k.lower() for k in r.headers})

        # behind the same address, an unknown browser that passed the password step (ticket) is NOT locked out,
        # and an invalid/expired ticket still answers 401 before throttling
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": "bogus-ticket"}, headers=O).status_code, 401)
        ticket_c = client()
        t = ticket_c.post("/api/login", json={"username": "pk1569", "password": pw}, headers=H).json()["ticket"]
        o = ticket_c.post("/api/login/passkey/options", json={"ticket": t}, headers=O)
        self.assertEqual(o.status_code, 200, f"ticketed options while anon IP throttled: {o.text}")
        r = ticket_c.post("/api/login/passkey",
                          json={"state": o.json()["state"], "credential": key.get(o.json()["options"]), "ticket": t},
                          headers=O)
        self.assertEqual(r.status_code, 200, f"ticketed login while anon IP throttled: {r.text}")

        # a known browser behind the same address can still sign in repeatedly without premature throttling
        for i in range(6):
            o = user_c.post("/api/login/passkey/options", json={}, headers=O)
            self.assertEqual(o.status_code, 200, f"legit options {i}: {o.text}")
            r = user_c.post("/api/login/passkey", json={"state": o.json()["state"], "credential": key.get(o.json()["options"])}, headers=O)
            self.assertEqual(r.status_code, 200, f"legit login {i}: {r.text}")

        # unanswered options calls from the known browser get the same 20 free tries as an unknown one (never stricter),
        # and are throttled with 429 after that
        for i in range(20):
            self.assertEqual(user_c.post("/api/login/passkey/options", json={}, headers=O).status_code, 200, f"known browser try {i}")
        r = user_c.post("/api/login/passkey/options", json={}, headers=O)
        self.assertEqual(r.status_code, 429, r.text)

        # IPv6 /64 flood across distinct addresses in the same /64 is throttled and does NOT evict another user's pending challenge
        from fastapi.testclient import TestClient
        sec.throttle.clear(*list(sec.throttle._fails))
        passkeys.challenges._c.clear()
        with mock.patch.object(passkeys.challenges, "MAX", 15):
            victim = TestClient(main.app, base_url="http://testserver", client=("198.51.100.7", 50000))
            vo = victim.post("/api/login/passkey/options", json={}, headers=O)
            self.assertEqual(vo.status_code, 200, vo.text)
            for i in range(20):
                flooder = TestClient(main.app, base_url="http://testserver", client=(f"2001:db8:1:2::{i + 1:x}", 50000))
                r = flooder.post("/api/login/passkey/options", json={}, headers=O)
                self.assertEqual(r.status_code, 200, f"ipv6 flood {i}: {r.text}")
            flooder = TestClient(main.app, base_url="http://testserver", client=("2001:db8:1:2::15", 50000))
            r = flooder.post("/api/login/passkey/options", json={}, headers=O)
            self.assertEqual(r.status_code, 429, r.text)
            self.assertIn("retry-after", {k.lower() for k in r.headers})
            r = victim.post("/api/login/passkey",
                            json={"state": vo.json()["state"], "credential": key.get(vo.json()["options"])},
                            headers=O)
            self.assertEqual(r.status_code, 200, f"victim challenge evicted by /64 flood: {r.text}")
        sec.throttle.clear(*list(sec.throttle._fails))

    def test_short_idle_timeout_keeps_active_sessions(self):
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='idle'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('idle', ?, 0)", (sec.hash_password(PW["ben"]),))
        c = self.login("idle", PW["ben"])
        env = given.settings(SESSION_IDLE_MINUTES="1")   # read at each request (config.setting)
        env.__enter__()
        try:
            db.execute("UPDATE sessions SET last_seen=? WHERE user_id=(SELECT id FROM users WHERE username='idle')", (dbm.now() - 50,))
            self.assertEqual(c.get("/api/me").status_code, 200)   # used 50 s ago: still signed in, and that use counts...
            db.execute("UPDATE sessions SET last_seen=last_seen-20 WHERE user_id=(SELECT id FROM users WHERE username='idle')")
            self.assertEqual(c.get("/api/me").status_code, 200)   # ...so 20 s later it isn't judged idle from the older time
            db.execute("UPDATE sessions SET last_seen=? WHERE user_id=(SELECT id FROM users WHERE username='idle')", (dbm.now() - 61,))
            self.assertEqual(c.get("/api/me").status_code, 401)   # unused for over a minute: signed out
        finally:
            env.__exit__(None, None, None)
            db.close()

    def test_me_says_when_idle_sign_out_ends_it(self):   # #1202
        """An open page leaves when idle sign-out ends its sign-in (pwa.js SgIdle), from /api/me's session_ends and
        session_left (the seconds to it, by the server's clock). Both from the sign-in's last use: a page asking on its
        own (background, #1063) hears the time the server will end it, not a fresh idle length from now."""
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='idle-ends'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('idle-ends', ?, 0)", (sec.hash_password(PW["ben"]),))
        who = "user_id=(SELECT id FROM users WHERE username='idle-ends')"
        c = self.login("idle-ends", PW["ben"])
        polled = {"X-Sanguity-Background": "1"}
        env = given.settings(SESSION_IDLE_MINUTES="5")
        env.__enter__()
        try:
            db.execute(f"UPDATE sessions SET last_seen=? WHERE {who}", (dbm.now() - 200,))
            j = c.get("/api/me", headers=polled).json()
            self.assertLessEqual(abs(j["session_ends"] - (dbm.now() + 100)), 2, j["session_ends"])   # unused 200 s of 300
            self.assertLessEqual(abs(j["session_left"] - 100), 2, j["session_left"])
            j = c.get("/api/me").json()   # the person: use, so the whole length again
            self.assertLessEqual(abs(j["session_left"] - 300), 2, j["session_left"])
            self.assertLessEqual(abs(j["session_ends"] - (dbm.now() + 300)), 2)
            # (box #90) with the test clock started, the end goes out on the page's clock, the same length from its now
            from server import clock
            clock.start("2026-11-15T12:00:00+00:00")
            j = c.get("/api/me").json()
            self.assertLessEqual(abs(j["session_ends"] - clock.time() - j["session_left"]), 2, j)
            self.assertLessEqual(abs(j["session_left"] - 300), 2, j["session_left"])
        finally:
            from server import clock
            clock.start(None)
            env.__exit__(None, None, None)
            db.execute(f"DELETE FROM sessions WHERE {who}")
            db.close()

    def test_me_says_whether_use_moves_the_end(self):   # #1593
        """A page warns two minutes before its sign-in ends (pwa.js SgIdle, WCAG 2.2.1): with Stay signed in where use
        moves the end (idle sign-out's), and with the time and no Stay where it can't (the sign-in's own length, 12 hours
        or 30 days). /api/me's session_idle_end says which one session_ends is."""
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='idle-which'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('idle-which', ?, 0)", (sec.hash_password(PW["ben"]),))
        who = "user_id=(SELECT id FROM users WHERE username='idle-which')"
        c = self.login("idle-which", PW["ben"])
        try:
            j = c.get("/api/me").json()
            self.assertIs(j["session_idle_end"], False, j)   # idle sign-out off: the sign-in's own end
            env = given.settings(SESSION_IDLE_MINUTES="5")
            env.__enter__()
            try:
                j = c.get("/api/me").json()
                self.assertIs(j["session_idle_end"], True, j)   # 5 minutes unused ends it first: use moves it
                db.execute(f"UPDATE sessions SET expires=? WHERE {who}", (dbm.now() + 60,))
                j = c.get("/api/me").json()
                self.assertIs(j["session_idle_end"], False, j)   # its own end in a minute, before the idle one
                self.assertLessEqual(abs(j["session_left"] - 60), 2, j["session_left"])
            finally:
                env.__exit__(None, None, None)
        finally:
            db.execute(f"DELETE FROM sessions WHERE {who}")
            db.close()

    def test_a_page_polling_doesnt_keep_an_idle_sign_in(self):   # #1063
        """Every authenticated request counted as use, so a page that polls (Phone and watch, every 30 s) kept a sign-in
        left open past idle sign-out for its whole length. What the page asks on its own is marked (util-app.js background(),
        X-Sanguity-Background) and doesn't extend it; a person's request does. Sessions leaves out the sign-ins idle
        sign-out has ended."""
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='idle-poll'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('idle-poll', ?, 0)", (sec.hash_password(PW["ben"]),))
        who = "user_id=(SELECT id FROM users WHERE username='idle-poll')"
        c, other = self.login("idle-poll", PW["ben"]), self.login("idle-poll", PW["ben"])
        polled = {"X-Sanguity-Background": "1"}
        env = given.settings(SESSION_IDLE_MINUTES="1")
        env.__enter__()
        try:
            seen = lambda: db.execute(f"SELECT last_seen FROM sessions WHERE {who} ORDER BY id LIMIT 1").fetchone()[0]   # noqa: E731
            db.execute(f"UPDATE sessions SET last_seen=? WHERE {who}", (dbm.now() - 50,))
            was = seen()
            self.assertEqual(c.get("/api/me", headers=polled).status_code, 200)   # a poll: answered, not use
            self.assertEqual(seen(), was)
            self.assertEqual(c.get("/api/me").status_code, 200)   # the person: use
            self.assertGreater(seen(), was)
            db.execute(f"UPDATE sessions SET last_seen=? WHERE {who}", (dbm.now() - 50,))
            for _ in range(3):   # polls every 30 s don't keep it
                self.assertEqual(c.get("/api/me", headers=polled).status_code, 200)
            db.execute(f"UPDATE sessions SET last_seen=last_seen-11 WHERE {who}")
            # the other sign-in, used just now, lists only itself: the first has been idle past the minute
            db.execute(f"UPDATE sessions SET last_seen=? WHERE {who} AND id=(SELECT MAX(id) FROM sessions WHERE {who})", (dbm.now(),))
            listed = other.get("/api/sessions").json()
            self.assertEqual([s_["current"] for s_ in listed], [True], listed)
            self.assertEqual(c.get("/api/me", headers=polled).status_code, 401)   # signed out by idle, poll or not
        finally:
            env.__exit__(None, None, None)
            db.execute(f"DELETE FROM sessions WHERE {who}")
            db.close()

    def test_session_lifetime_follows_second_factor(self):
        from server import config, twofactor
        import time
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='lasting'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('lasting', ?, 0)", (sec.hash_password(PW["ben"]),))
        who = "user_id=(SELECT id FROM users WHERE username='lasting')"
        try:
            # without a second factor: 12 hours from sign-in, in the session row and the cookie
            c = client()
            r = c.post("/api/login", json={"username": "lasting", "password": PW["ben"]}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("Max-Age=43200", r.headers["set-cookie"])
            r = db.execute(f"SELECT created, expires FROM sessions WHERE {who}").fetchone()
            self.assertEqual(r["expires"] - r["created"], 12 * 3600)
            db.execute(f"UPDATE sessions SET created=created-11*3600 WHERE {who}")
            self.assertEqual(c.get("/api/me").status_code, 200)   # 11 hours in: still signed in
            db.execute(f"UPDATE sessions SET created=created-3600 WHERE {who}")
            self.assertEqual(c.get("/api/me").status_code, 401)   # 12 hours in: signed out, though used just now
            # with an authenticator app: 30 days
            secret = twofactor.new_secret()
            db.execute("UPDATE users SET totp_secret=? WHERE username='lasting'", (secret,))
            c = client()
            t = c.post("/api/login", json={"username": "lasting", "password": PW["ben"]}, headers=H).json()["ticket"]
            r = c.post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, int(time.time() // twofactor.PERIOD))}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("Max-Age=2592000", r.headers["set-cookie"])
            r = db.execute(f"SELECT created, expires FROM sessions WHERE {who}").fetchone()
            self.assertEqual(r["expires"] - r["created"], 30 * 86400)
            db.execute(f"UPDATE sessions SET created=created-13*3600 WHERE {who}")
            self.assertEqual(c.get("/api/me").status_code, 200)   # 13 hours in: fine with a second factor
            self.assertEqual(len(c.get("/api/sessions").json()), 1)
            # the second factor gone without a sign-out (or a session from before this limit): it ends at 12 hours too
            db.execute("UPDATE users SET totp_secret=NULL, totp_last_step=0 WHERE username='lasting'")
            self.assertEqual(c.get("/api/me").status_code, 401)
            # SESSION_HOURS_WITHOUT_2FA=0: SESSION_DAYS for everyone, as before
            env = given.settings(SESSION_HOURS_WITHOUT_2FA="0")
            env.__enter__()
            try:
                r = client().post("/api/login", json={"username": "lasting", "password": PW["ben"]}, headers=H)
                self.assertIn("Max-Age=2592000", r.headers["set-cookie"])
                self.assertEqual(client().get("/api/setup").json()["session"], {"days": 30, "hours_without_2fa": 0, "idle_minutes": 0})
            finally:
                env.__exit__(None, None, None)
            self.assertEqual(client().get("/api/setup").json()["session"]["hours_without_2fa"], 12)
        finally:
            db.execute("UPDATE users SET totp_secret=NULL, totp_last_step=0 WHERE username='lasting'")
            db.close()

    def test_disabling_the_only_owner_asks_first(self):
        from server import accounts, profiles as prof
        admin_c = self.login("ben")
        db = dbm.connect()
        lee, _ = accounts.create(db, "lee", password="lee's long passphrase")
        moe, _ = accounts.create(db, "moe", password="moe's long passphrase")
        pid = prof.create_profile(db, "Lee's mum", owner_id=lee)
        r = admin_c.patch(f"/api/users/{lee}", json={"disabled": True}, headers=H)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["sole_owner_of"], ["Lee's mum"])
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE id=?", (lee,)).fetchone()[0], 0)   # nothing changed
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (moe, pid))
        self.assertEqual(admin_c.patch(f"/api/users/{lee}", json={"disabled": True}, headers=H).status_code, 200)   # Moe co-owns
        r = admin_c.patch(f"/api/users/{moe}", json={"disabled": True}, headers=H)   # Lee is disabled, so Moe is now the only active owner
        self.assertEqual(r.status_code, 409)
        self.assertEqual(admin_c.patch(f"/api/users/{moe}", json={"disabled": True, "force": True}, headers=H).status_code, 200)
        db.close()

    def test_shared_browser_keeps_everyone_known(self):
        from server import accounts
        db = dbm.connect()
        for name in ("pat", "sky"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, password=f"{name}'s long passphrase here")
        db.close()
        tablet = client()   # one browser, two people signing in on it in turn
        for name in ("pat", "sky"):
            self.assertEqual(tablet.post("/api/login", json={"username": name, "password": f"{name}'s long passphrase here"}, headers=H).status_code, 200)
        stranger = client()
        for _ in range(8):
            stranger.post("/api/login", json={"username": "pat", "password": "a wrong guess, again"}, headers=H)
        self.assertEqual(client().post("/api/login", json={"username": "pat", "password": "pat's long passphrase here"}, headers=H).status_code, 429)
        r = tablet.post("/api/login", json={"username": "pat", "password": "pat's long passphrase here"}, headers=H)
        self.assertEqual(r.status_code, 200)   # Sky signing in after Pat didn't make the tablet a stranger to Pat

    def test_password_hashing_runs_a_few_at_a_time(self):
        import threading, time
        from server import config
        running, peak, lock = [0], [0], threading.Lock()
        real = sec._ph

        class Slow:   # stands in for the hasher and records how many checks overlap
            def verify(self, *a):
                with lock:
                    running[0] += 1
                    peak[0] = max(peak[0], running[0])
                time.sleep(0.05)
                with lock:
                    running[0] -= 1
                return real.verify(*a)
        sec._ph = Slow()
        try:
            threads = [threading.Thread(target=sec.verify_password, args=(None, "x")) for _ in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        finally:
            sec._ph = real
        self.assertGreater(peak[0], 0)
        self.assertLessEqual(peak[0], config.setting("HASH_PARALLEL"))
        # when every slot stays taken, a sign-in waits briefly and then hears "busy" instead of tying up a worker
        old_wait, held = config.HASH_WAIT, 0
        config.HASH_WAIT = 0.2
        try:
            while sec._slots.acquire(blocking=False):
                held += 1
            r = client().post("/api/login", json={"username": "ben", "password": PW["ben"]}, headers=H)
            self.assertEqual(r.status_code, 503)
            self.assertIn("busy", r.json()["detail"])
        finally:
            for _ in range(held):
                sec._slots.release()
            config.HASH_WAIT = old_wait

    def test_owner_rule_counts_only_active_owners(self):
        from server import accounts, profiles as prof
        admin_c = self.login("ben")
        db = dbm.connect()
        ids = {}
        for name in ("ana", "bo", "cy"):
            ids[name] = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()
            ids[name] = ids[name][0] if ids[name] else accounts.create(db, name, password=f"{name} long passphrase ok")[0]
        pid = prof.create_profile(db, "Shared", owner_id=ids["ana"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (ids["bo"], pid))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (ids["cy"], pid))
        admin_c.patch(f"/api/users/{ids['ana']}", json={"disabled": True}, headers=H)   # Bo still owns it, so no question
        bo = self.login("bo", "bo long passphrase ok")
        self.assertEqual(bo.delete(f"/api/profiles/{pid}/members/{ids['bo']}", headers=H).status_code, 409)   # Ana is disabled
        self.assertEqual(bo.put(f"/api/profiles/{pid}/members", json={"username": "bo", "role": "viewer"}, headers=H).status_code, 409)
        self.assertEqual(bo.put(f"/api/profiles/{pid}/members", json={"username": "cy", "role": "owner"}, headers=H).status_code, 200)
        self.assertEqual(bo.delete(f"/api/profiles/{pid}/members/{ids['bo']}", headers=H).status_code, 200)   # Cy owns it now
        # a profile already left with no active owner can still be changed (repaired), not frozen
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (ids["cy"],))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (ids["bo"], pid))
        self.assertEqual(bo.delete(f"/api/profiles/{pid}/members/{ids['bo']}", headers=H).status_code, 200)
        db.execute("UPDATE users SET disabled=0 WHERE id IN (?, ?)", (ids["ana"], ids["cy"]))
        db.close()

    def test_html_record_loads_its_own_pictures_and_styles(self):
        from server import profiles as prof
        src = os.path.join(TMP, "html-export")
        os.makedirs(os.path.join(src, "docs", "visit_files"), exist_ok=True)
        files = {"docs/visit summary.htm": b"<link rel=stylesheet href=style.css><img src='visit_files/logo.png'>",
                 "docs/style.css": b"body{}", "docs/visit_files/logo.png": b"\x89PNG", "docs/notes.json": b"{}",
                 "docs/report.pdf": b"%PDF-1.4", "secret.png": b"\x89PNG"}
        for rel, body in files.items():
            with open(os.path.join(src, *rel.split("/")), "wb") as f:
                f.write(body)
        with open(os.path.join(src, "docs", "no-extension"), "wb") as f:
            f.write(b"<link rel=stylesheet href=style.css>")
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump({"events": [{"id": i, "t": f"2026-01-0{i}T09:00:00", "k": "document", "title": t, "sub": ""}
                                  for i, t in ((1, "Visit summary"), (2, "Report"), (3, "Bare"))],
                       "details": {"1": {"type": "file", "url": "docs/visit summary.htm", "ext": "htm"},
                                   "2": {"type": "file", "url": "docs/report.pdf", "ext": "pdf"},
                                   "3": {"type": "file", "url": "docs/no-extension", "ext": "html"},
                                   "4": {"type": "file", "url": "docs/style.css", "ext": "css"}}}, f)   # 4: no event
        db = dbm.connect()
        pid = prof.create_profile(db, "HTML", owner_id=1)
        prof.import_dataset(db, pid, src)
        db.close()
        ben = self.login("ben")
        data = whole(ben, pid)
        det = {e["title"]: data["details"][str(e["id"])] for e in data["events"]}   # ids are the database's own
        self.assertEqual(len(data["details"]), 3)   # a detail no event shows isn't kept, nor its document
        self.assertEqual(db_count("SELECT COUNT(*) FROM documents WHERE profile_id=?", pid), 3)
        html_url, pdf_url = det["Visit summary"]["url"], det["Report"]["url"]
        self.assertTrue(html_url.endswith("/visit%20summary.htm"), html_url)
        self.assertEqual(ben.get("/" + html_url).headers["content-type"], "text/html; charset=utf-8")
        # (#221) an HTML record is sandboxed even in a tab of its own, so a refresh in it can't move the tab; a PDF and
        # the record's pictures and stylesheets aren't (a sandbox would stop a PDF rendering)
        csp = lambda url: ben.get(url).headers["content-security-policy"]   # noqa: E731
        self.assertTrue(csp("/" + html_url).endswith("; sandbox allow-same-origin"), csp("/" + html_url))
        self.assertIn("script-src 'none'", csp("/" + html_url))
        self.assertIn("sandbox allow-same-origin", csp("/" + det["Bare"]["url"]), "described as HTML")
        base = "/" + html_url.rsplit("/", 1)[0]
        for url in ("/" + pdf_url, base + "/style.css", base + "/visit_files/logo.png"):
            self.assertNotIn("sandbox", csp(url), url)
            self.assertIn("script-src 'none'", csp(url), url)
        self.assertEqual(ben.get(base + "/style.css").headers["content-type"], "text/css; charset=utf-8")
        self.assertEqual(ben.get(base + "/visit_files/logo.png").status_code, 200)
        self.assertEqual(ben.get(base + "/notes.json").status_code, 404)          # pictures and stylesheets only
        self.assertEqual(ben.get(base + "/../secret.png").status_code, 404)        # nothing outside its folder
        self.assertEqual(ben.get(base + "/..%2Fsecret.png").status_code, 404)
        self.assertEqual(ben.get("/" + pdf_url + "/style.css").status_code, 404)   # only HTML records have parts
        bare = det["Bare"]["url"]   # described as HTML in data.json though its name has no extension
        self.assertTrue(bare.endswith("/no-extension"), bare)
        self.assertEqual(ben.get("/" + bare.rsplit("/", 1)[0] + "/style.css").status_code, 200)
        self.assertEqual(self.login("alex", "another long passphrase").get(base + "/style.css").status_code, 404)   # not shared

    def test_throttle_flood_keeps_blocking_keys(self):
        t = sec.Throttle()
        t.MAX_KEYS = 100
        for _ in range(8):
            t.fail(*sec.login_keys("ben", "10.9.9.9"))
        self.assertGreater(t.wait(*sec.login_keys("ben", "10.9.9.9")), 0)
        for i in range(300):   # a flood of one-off keys from other addresses
            t.fail(f"pair:u{i}|10.8.{i // 250}.{i % 250}")
        self.assertLessEqual(len(t._fails), 100)
        self.assertGreater(t.wait(*sec.login_keys("ben", "10.9.9.9")), 0)   # still held back

    def test_throttle_flood_keeps_the_hourly_stop(self):
        # a guesser with many addresses stays just under the account's free tries each minute, then floods made-up
        # usernames so the store overflows: the account's count (its hourly stop with it) must not be dropped
        t = sec.Throttle()
        t.MAX_KEYS = 300
        clock, n, checked = [1_000_000.0], [0], 0

        def guess(user):
            n[0] += 1
            w = t.take(*sec.login_keys(user, f"10.{n[0] // 65536}.{n[0] // 256 % 256}.{n[0] % 256}"))
            clock[0] += 0.05
            return w == 0
        with mock.patch.object(sec.time, "time", lambda: clock[0]):
            for minute in range(60):
                checked += sum(guess("victim") for _ in range(29))
                for i in range(400):
                    guess(f"fake{minute}-{i}")
                clock[0] = 1_000_000.0 + (minute + 1) * 60
        self.assertLessEqual(len(t._fails), 300)
        self.assertLessEqual(checked, sec.Throttle.HOURLY["user"])

    def test_rehash_keeps_the_password_that_was_checked(self):
        from server import accounts
        long_pw = ("correct horse battery staple " * 10)[:256]
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='longpw'").fetchone():
            accounts.create(db, "longpw", password=long_pw)
        db.close()
        real = sec.needs_rehash
        sec.needs_rehash = lambda stored: True
        try:   # a password manager adds a trailing newline: the first 256 characters are checked and rehashed
            self.assertEqual(client().post("/api/login", json={"username": "longpw", "password": long_pw + "\n"}, headers=H).status_code, 200)
        finally:
            sec.needs_rehash = real
        self.assertEqual(client().post("/api/login", json={"username": "longpw", "password": long_pw}, headers=H).status_code, 200)

    def test_manage_reports_and_keeps_disabled(self):
        from server import accounts, manage
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='gone'").fetchone():
            accounts.create(db, "gone", password="gone away long passphrase")
        db.execute("UPDATE users SET disabled=1 WHERE username='gone'")
        manage.run(["reset-password", "gone"])
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE username='gone'").fetchone()[0], 1)
        manage.run(["reset-password", "gone", "--enable"])
        self.assertEqual(db.execute("SELECT disabled FROM users WHERE username='gone'").fetchone()[0], 0)
        db.close()

    def test_duplicate_username_race(self):
        from server import accounts

        class Racing:   # the "is it free?" check sees nothing, as if another request inserted just after it
            def __init__(self, db): self.db = db
            def execute(self, sql, args=()):
                if sql.startswith("SELECT 1 FROM users"):
                    return type("C", (), {"fetchone": lambda self: None})()
                return self.db.execute(sql, args)
        db = dbm.connect()
        accounts.create(db, "twin")
        with self.assertRaises(accounts.AccountError) as e:
            accounts.create(Racing(db), "Twin")
        self.assertEqual(e.exception.status, 409)
        db.close()

    def test_throttle_keys(self):
        t = sec.Throttle()
        # a stranger's guesses from their own address don't lock the owner out on theirs
        for _ in range(10):
            t.fail(*sec.login_keys("ben", "10.0.0.9"))
        self.assertGreater(t.wait(*sec.login_keys("ben", "10.0.0.9")), 0)
        self.assertEqual(t.wait(*sec.login_keys("ben", "10.0.0.2")), 0)
        # many addresses guessing at one account are slowed once the account's own count is used up
        for i in range(25):
            t.fail(*sec.login_keys("ben", f"10.1.0.{i}"))
        self.assertGreater(t.wait(*sec.login_keys("ben", "10.0.0.2")), 0)
        # one address guessing at many accounts is slowed after 20 tries
        for i in range(20):
            t.fail(*sec.login_keys(f"user{i}", "10.2.0.1"))
        self.assertGreater(t.wait(*sec.login_keys("someone-else", "10.2.0.1")), 0)
        # (#1187) a browser known to two accounts counts each apart: one's sign-in never clears the other's count
        for _ in range(5):
            t.fail(*sec.login_keys("ben", "10.4.0.1", device="d" * 64))
        t.clear(sec.login_keys("zoe", "10.4.0.1", device="d" * 64)[0])
        self.assertGreater(t.wait(*sec.login_keys("ben", "10.4.0.1", device="d" * 64)), 0)
        self.assertEqual(t.wait(*sec.login_keys("zoe", "10.4.0.1", device="d" * 64)), 0)
        # (#1187) each step's keys are its own: no typed name spells another step's (its delimiter is escaped)
        others = set(sec.password_keys("demo", "10.5.0.1") + sec.code_keys(1, "10.5.0.1")
                     + (sec.key("pair", "setup", "10.5.0.1"), sec.key("ip", "passkey", "10.5.0.1"), sec.key("ip", "oidc", "10.5.0.1")))
        for name in ("2fa|1", "2fa|1|10.5.0.1", "pw|demo", "in|demo", "setup", "dev|" + "d" * 64, "demo|10.5.0.1", "demo%7C"):
            mine = set(sec.login_keys(name, "10.5.0.1")) | set(sec.login_keys(name, "10.5.0.1", device="d" * 64))
            self.assertFalse(mine & others, name)
        self.assertNotEqual(sec.login_keys("a|b", "10.5.0.1"), sec.login_keys("a%7Cb", "10.5.0.1"))
        self.assertEqual(sec.password_keys(" Demo ", "10.5.0.1"), sec.password_keys("demo", "10.5.0.1"))
        # a flood of made-up usernames can't grow memory without bound
        t2 = sec.Throttle()
        t2.MAX_KEYS = 100
        for i in range(500):
            t2.fail(*sec.login_keys(f"u{i}", f"10.3.{i // 250}.{i % 250}"))
        self.assertLessEqual(len(t2._fails), 100)

    def test_cookie_flags(self):
        r = client().post("/api/login", json={"username": "nobody", "password": "x"}, headers=H)
        self.assertNotIn("set-cookie", r.headers)
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='cookie'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('cookie', ?, 0)", (sec.hash_password(PW["ben"]),))
        db.close()
        r = client().post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H)
        ck = r.headers["set-cookie"].lower()
        for flag in ("httponly", "samesite=strict", "path=/"):
            self.assertIn(flag, ck)
        self.assertNotIn("secure", ck)   # plain http here; https sets it
        r = TestClient(main.app, base_url="https://testserver").post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H)
        self.assertIn("secure", r.headers["set-cookie"].lower())
        # over HTTPS the session cookie carries the __Host- prefix (Secure, Path=/, no Domain); it signs in, and
        # signing out ends it
        s = TestClient(main.app, base_url="https://testserver")
        s.cookies.set("sg_session", "left over from plain http")
        r = s.post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H)
        ck = r.headers["set-cookie"].lower()
        self.assertIn("__host-sg_session=", ck)
        self.assertNotIn("domain=", ck)
        self.assertRegex(ck, r'sg_session=""; ')   # the unprefixed one is cleared
        self.assertEqual(s.get("/api/me").status_code, 200)
        self.assertEqual(s.post("/api/logout", headers=H).status_code, 200)
        self.assertEqual(s.get("/api/me").status_code, 401)

    def test_session_cookie_follows_scheme(self):   # #1560
        """Over HTTPS a planted plain sg_session is ignored; over HTTP an ended __Host- cookie doesn't hide a live
        sg_session (for auth or idempotency); and an HTTPS sign-in removes both the plain cookie and its session row."""
        from server import profiles as prof, server_settings
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='cookie'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('cookie', ?, 0)", (sec.hash_password(PW["ben"]),))
        uid = db.execute("SELECT id FROM users WHERE username='cookie'").fetchone()["id"]
        if not db.execute("SELECT 1 FROM users WHERE username='cookie_other'").fetchone():
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('cookie_other', ?, 0)", (sec.hash_password(PW["ben"]),))
        pid = prof.create_profile(db, "Cookie1560", owner_id=uid)
        db.close()
        try:
            # 1. Plain-HTTP sign-in produces a live sg_session; over HTTPS without __Host-sg_session, it is signed out.
            plain = client()
            self.assertEqual(plain.post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H).status_code, 200)
            plain_tok = plain.cookies.get("sg_session")
            self.assertTrue(plain_tok)
            self.assertEqual(plain.get("/api/me").status_code, 200)
            self.assertEqual(db_count("SELECT COUNT(*) FROM sessions WHERE token_hash=?", sec.token_hash(plain_tok)), 1)

            planted = TestClient(main.app, base_url="https://testserver")
            planted.cookies.set("sg_session", plain_tok)
            self.assertEqual(planted.get("/api/me").status_code, 401, "HTTPS must not accept a plain sg_session cookie")

            with given.settings(COOKIE_SECURE="always"):
                self.assertEqual(plain.get("/api/me").status_code, 401, "COOKIE_SECURE=always must not accept plain sg_session")

            # 2. Over plain HTTP, an ended __Host-sg_session must not hide a live sg_session (nor share its Once key).
            host_c = TestClient(main.app, base_url="https://testserver")
            self.assertEqual(host_c.post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H).status_code, 200)
            ended_host = host_c.cookies.get("__Host-sg_session")
            self.assertTrue(ended_host)
            self.assertEqual(host_c.post("/api/logout", headers=H).status_code, 200)

            both = client()
            both.cookies.set("__Host-sg_session", ended_host)
            both.cookies.set("sg_session", plain_tok)
            me = both.get("/api/me")
            self.assertEqual(me.status_code, 200, "ended __Host- cookie must not hide live sg_session over HTTP")
            self.assertEqual(me.json()["user"]["username"], "cookie")

            # guard's X-Sanguity-Once key must follow the active HTTP cookie (sg_session), not the stale __Host- cookie.
            other = client()
            self.assertEqual(other.post("/api/login", json={"username": "cookie_other", "password": PW["ben"]}, headers=H).status_code, 200)
            other.cookies.set("__Host-sg_session", ended_host)
            once_h = {**H, "X-Sanguity-Once": "cookie-1560-once"}
            entry = {"kind": "note", "t": "2026-11-10", "note": "private note"}
            self.assertEqual(both.post(f"/api/profiles/{pid}/journal", json=entry, headers=once_h).status_code, 201)
            r_other = other.post(f"/api/profiles/{pid}/journal", json=entry, headers=once_h)
            self.assertEqual(r_other.status_code, 404, "stale __Host- cookie must not share X-Sanguity-Once across HTTP sessions")
            self.assertNotIn("x-sanguity-repeat", r_other.headers)

            # 3. An HTTPS sign-in removes the plain cookie AND deletes its session row from sessions.
            upgrade = TestClient(main.app, base_url="https://testserver")
            upgrade.cookies.set("sg_session", plain_tok)
            r = upgrade.post("/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H)
            self.assertEqual(r.status_code, 200)
            ck = r.headers["set-cookie"].lower()
            self.assertIn("__host-sg_session=", ck)
            self.assertRegex(ck, r'sg_session=""; ')
            self.assertEqual(db_count("SELECT COUNT(*) FROM sessions WHERE token_hash=?", sec.token_hash(plain_tok)), 0,
                             "HTTPS sign-in must delete the replaced plain cookie's session row")
            self.assertEqual(plain.get("/api/me").status_code, 401, "deleted plain session must no longer work over HTTP")
            self.assertEqual(upgrade.get("/api/me").status_code, 200)

            # 4. Same rules hold under a URL base (suffixed cookie names and paths).
            with mock.patch.object(server_settings, "in_force", lambda: {"URL_BASE": "/sanguity"}):
                sfx = main.config.cookie_suffix("/sanguity")
                p_name, h_name = "sg_session" + sfx, "__Host-sg_session" + sfx
                bp = client()
                self.assertEqual(bp.post("/sanguity/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H).status_code, 200)
                bp_tok = bp.cookies.get(p_name)
                self.assertTrue(bp_tok)
                bh = TestClient(main.app, base_url="https://testserver")
                bh.cookies.set(p_name, bp_tok)
                self.assertEqual(bh.get("/sanguity/api/me").status_code, 401, "HTTPS under URL_BASE must reject plain cookie")
                bh_both = client()
                bh_both.cookies.set(h_name, ended_host)
                bh_both.cookies.set(p_name, bp_tok)
                self.assertEqual(bh_both.get("/sanguity/api/me").status_code, 200, "HTTP under URL_BASE must use plain cookie")
                r = bh.post("/sanguity/api/login", json={"username": "cookie", "password": PW["ben"]}, headers=H)
                self.assertEqual(r.status_code, 200)
                self.assertTrue(any(c.startswith(f'{p_name}=""; ') and "Path=/sanguity/" in c for c in r.headers.get_list("set-cookie")))
                self.assertEqual(db_count("SELECT COUNT(*) FROM sessions WHERE token_hash=?", sec.token_hash(bp_tok)), 0,
                                 "HTTPS sign-in under URL_BASE must delete the plain cookie's session row")
        finally:
            db = dbm.connect()
            db.execute("DELETE FROM profiles WHERE id=?", (pid,))
            db.execute("DELETE FROM users WHERE username='cookie_other'")
            db.close()

    def test_cookie_names_are_read_exactly(self):
        """A cookie is read by its exact name: only a space or a tab round the name is left out."""
        db = dbm.connect()
        for name in ("cookie_exact", "cookie_padded"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                db.execute("INSERT INTO users(username, pw_hash, created) VALUES(?, ?, 0)", (name, sec.hash_password(PW["ben"])))
        db.close()

        def token(name):
            c = TestClient(main.app, base_url="https://testserver")
            self.assertEqual(c.post("/api/login", json={"username": name, "password": PW["ben"]}, headers=H).status_code, 200)
            return c.cookies.get("__Host-sg_session")

        mine, padded = token("cookie_exact"), token("cookie_padded")

        def who(*headers):
            async def as_sent(scope, receive, send):   # the header's bytes as a browser sends them (TestClient re-encodes)
                if scope["type"] == "http":
                    scope = {**scope, "headers": [*scope["headers"], *((b"cookie", h.encode("latin-1")) for h in headers)]}
                await main.app(scope, receive, send)

            r = TestClient(as_sent, base_url="https://testserver").get("/api/me")
            return r.json()["user"]["username"] if r.status_code == 200 else r.status_code

        n = "__Host-sg_session"
        # every character of a header (latin-1) that str.strip takes, but for space and tab
        others = [chr(i) for i in range(256) if chr(i).isspace() and chr(i) not in " \t"]
        self.assertIn("\x85", others)
        self.assertIn("\xa0", others)
        for ch in others:
            for other_name in (ch + n, n + ch, " " + ch + n, n + ch + " "):
                with self.subTest(name=other_name):
                    self.assertEqual(who(f"{n}={mine}; {other_name}={padded}"), "cookie_exact")
                    self.assertEqual(who(f"{n}={mine}", f"{other_name}={padded}"), "cookie_exact")
                    self.assertEqual(who(f"{other_name}={padded}"), 401)
        # several cookies, odd spacing, a quoted value, and more than one Cookie header
        for headers in ((f"{n}={mine}",), (f"{n}=\xa0{mine}\x85",), (f"a=1;{n}={mine};b=2",), (f"a=1;  \t{n} \t= {mine} \t; junk; =x; b=2;",),
                        (f'{n}="{mine}"',), ("a=1", f"b=2; {n}={mine}"), (f"{n}={mine}", "a=1")):
            with self.subTest(headers=headers):
                self.assertEqual(who(*headers), "cookie_exact")
        # of two with the same name, the last one, within a header and across two
        self.assertEqual(who(f"{n}={padded}; {n}={mine}"), "cookie_exact")
        self.assertEqual(who(f"{n}={padded}", f"{n}={mine}"), "cookie_exact")
        db = dbm.connect()
        db.execute("DELETE FROM users WHERE username IN ('cookie_exact', 'cookie_padded')")
        db.close()

    def test_every_cookie_is_read_in_one_place(self):
        """The server reads cookies through config.cookie alone."""
        server = os.path.dirname(os.path.abspath(main.__file__))
        found = []
        for folder, _, files in os.walk(server):
            for f in files:
                if not f.endswith(".py"):
                    continue
                with open(os.path.join(folder, f), encoding="utf-8") as fh:
                    tree = ast.parse(fh.read())
                for node in ast.walk(tree):
                    word = (node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name)
                            else node.name if isinstance(node, ast.alias) else None)
                    if word in ("cookies", "cookie_parser", "SimpleCookie", "Cookie"):
                        found.append((f, node.lineno, word))
                    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.lower() == "cookie":
                        found.append((f, node.lineno, "headers"))   # the header itself, however it is asked for
        self.assertEqual([x for x in found if not (x[0] == "config.py" and x[2] == "headers")], [])
        self.assertEqual([x[0] for x in found], ["config.py"])

    def test_security_log(self):
        """Sign-ins, refused second steps and refused access go to the app's log, without passwords or codes."""
        import time
        from server import accounts, twofactor
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='logged'").fetchone():
            accounts.create(db, "logged", password="logged keeps a long passphrase")
        db.close()
        with self.assertLogs("sanguity.security", "INFO") as cm:
            client().post("/api/login", json={"username": "logged", "password": "a wrong password typed"}, headers=H)
            client().post("/api/login", json={"username": "my secret passphrase", "password": "x"}, headers=H)
            c = self.login("logged", "logged keeps a long passphrase")
            c.get("/api/profiles/1/data")   # not shared with this account
            client().post("/api/login", json={"username": "x", "password": "y"})   # no X-Sanguity header
        out = "\n".join(cm.output)
        lines = [json.loads(o.split("security ", 1)[1]) for o in cm.output]
        events = [(e["event"], e.get("user"), e.get("reason")) for e in lines]
        self.assertIn(("login.fail", "logged", "password"), events)
        self.assertIn(("login.fail", None, "no such account"), events)
        self.assertIn(("login.ok", "logged", None), events)
        self.assertIn(("access.denied", "logged", None), events)
        self.assertIn(("csrf.refused", None, None), events)
        for secret in ("a wrong password typed", "my secret passphrase", "logged keeps a long passphrase"):
            self.assertNotIn(secret, out)
        # a code used a second time is refused and logged as reuse
        db = dbm.connect()
        secret = twofactor.new_secret()
        step = int(time.time() // twofactor.PERIOD)
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=? WHERE username='logged'", (secret, step + 1))
        db.close()
        t = client().post("/api/login", json={"username": "logged", "password": "logged keeps a long passphrase"}, headers=H).json()["ticket"]
        with self.assertLogs("sanguity.security", "INFO") as cm:
            r = client().post("/api/login/code", json={"ticket": t, "code": twofactor._code(secret, step)}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertIn('"reason":"code already used"', cm.output[-1])
        db = dbm.connect()
        db.execute("UPDATE users SET totp_secret=NULL, totp_last_step=0 WHERE username='logged'")
        db.close()

    def test_one_time_password_expires(self):
        from server import accounts, config
        ben = self.login("ben")
        r = ben.post("/api/users", json={"username": "late"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["temporary_days"], config.setting("TEMP_PASSWORD_DAYS"))
        temp = r.json()["temporary_password"]
        db = dbm.connect()
        db.execute("UPDATE users SET temp_pw_expires=? WHERE username='late'", (dbm.now() - 1,))
        r = client().post("/api/login", json={"username": "late", "password": temp}, headers=H)
        self.assertEqual(r.status_code, 401)
        self.assertIn("expired", r.json()["detail"])
        # an admin's reset gives a fresh one, which works and is cleared once replaced
        uid = db.execute("SELECT id FROM users WHERE username='late'").fetchone()[0]
        r = ben.patch(f"/api/users/{uid}", json={"reset_password": True}, headers=H)
        temp = r.json()["temporary_password"]
        c = self.login("late", temp)
        self.assertEqual(c.post("/api/me/password", json={"current": temp, "new": "late but a long passphrase"}, headers=H).status_code, 200)
        self.assertIsNone(db.execute("SELECT temp_pw_expires FROM users WHERE id=?", (uid,)).fetchone()[0])
        db.execute("UPDATE users SET must_change_pw=1, temp_pw_expires=NULL WHERE id=?", (uid,))   # their own password,
        self.login("late", "late but a long passphrase")   # to be replaced (e.g. a second factor went): no expiry
        db.close()
        self.assertTrue(accounts.temp_password_expired({"temp_pw_expires": 1}))

    def test_api_answers_download_and_pages_run_no_inline_script(self):
        r = self.login("ben").get("/api/me")
        self.assertEqual(r.headers["content-disposition"], 'attachment; filename="api.json"')
        # nginx sends the same CSP as the dev server (main.PAGE_CSP), and it allows no inline script
        import re
        conf = open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8").read()
        csp = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', conf).group(1)
        self.assertEqual(csp, main.PAGE_CSP)
        script = next(d for d in csp.split(";") if d.strip().startswith("script-src"))
        self.assertNotIn("unsafe", script)
        for page in ("index", "login", "setup", "account", "import"):
            html = open(os.path.join(ROOT, "www", page + ".html"), encoding="utf-8").read()
            self.assertNotRegex(html, r"<script(?![^>]*\bsrc=)", page)
            self.assertNotRegex(html, r"\son[a-z]+\s*=", page)

    def test_import_refuses_an_oversized_zip(self):
        import io, zipfile
        from server import export
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("data.json", '{"events": []}' + " " * 5000)
        old = export.MAX_BYTES
        export.MAX_BYTES = 1000
        try:
            db = dbm.connect()
            with self.assertRaisesRegex(ValueError, "too big"):
                export.import_archive(db, 1, io.BytesIO(buf.getvalue()))
            db.close()
        finally:
            export.MAX_BYTES = old

    def test_document_paths(self):
        from server import profiles as prof
        base = os.path.join(TMP, "build")
        self.assertIsNone(prof.resolve_document("../sanguity.db", base))
        self.assertIsNone(prof.resolve_document("records/../../etc/passwd", base))
        self.assertIsNone(prof.resolve_document("https://example.com/x.pdf", base))
        self.assertTrue(prof.resolve_document("records/export-1/doc.pdf", base).startswith(os.path.realpath(os.path.join(TMP, "records"))))
        self.assertTrue(prof.resolve_document("files/demo-report.pdf#page=2", base).endswith("demo-report.pdf"))
        # a sources.json "files" prefix from an install before accounts: found in the old www/files*/
        old = os.path.join(TMP, "www", "files-mychart", "letter.pdf")
        os.makedirs(os.path.dirname(old), exist_ok=True)
        open(old, "wb").close()
        self.assertEqual(prof.resolve_document("files-mychart/letter.pdf", base), os.path.realpath(old))
        self.assertIsNone(prof.resolve_document("files-mychart/../../sanguity.db", base))
        # "files" only as a real folder name: files/../ can't reach the rest of the old www/
        open(os.path.join(TMP, "www", "data.json"), "w").close()
        self.assertEqual(prof.resolve_document("files-mychart/../data.json", base), os.path.realpath(os.path.join(base, "data.json")))
        self.assertIsNone(prof.resolve_document("files-mychart/../../www/data.json", base))

    def test_a_database_with_no_pepper_or_document_is_asked_by_its_other_fields(self):
        """An old one, from before there was a pepper: the first sealed value of any kind says whose key it is."""
        from server import atrest, crypto
        db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        for sql in dbm.SCHEMA:
            db.executescript(sql)
        with other_key():
            theirs = crypto.enc("{}")
        for detail, right in ((crypto.enc("{}"), True), (theirs, False)):
            db.execute("DELETE FROM activity")
            db.execute("INSERT INTO activity(at, actor, action, detail) VALUES(1, 'fictional', 'view', ?)", (detail,))
            if right:
                atrest.check_key(db)
            else:
                self.assertRaisesRegex(SystemExit, "isn't the one this install's records were encrypted with", atrest.check_key, db)

    def test_encryption_at_rest(self):   # after test_a_flow: profile 1 holds the demo build, Ben signs in
        import glob
        from server import atrest, config, crypto, manage, records as rec
        pepper = sec._pepper
        files = [p for p in glob.glob(os.path.join(TMP, "profiles", "**", "*"), recursive=True) if os.path.isfile(p)]
        for p in files:   # nothing Sanguity keeps is readable from the disk alone
            with open(p, "rb") as f:
                self.assertEqual(f.read(4), crypto.MAGIC, p)
        db = dbm.connect()
        for table, col in (("documents", "path"), ("activity", "detail"), ("imports", "meta"), ("events", "body"),
                           ("events", "detail"), ("events", "cost"), ("series", "body"), ("results", "body")):
            vals = [r[0] for r in db.execute(f"SELECT {col} FROM {table} WHERE {col} IS NOT NULL")]
            self.assertTrue(vals, table)
            self.assertTrue(all(v.startswith(crypto.FIELD) for v in vals), table)
        if os.name != "nt":
            self.assertEqual(os.stat(config.KEY_FILE).st_mode & 0o777, 0o600)
        ben = self.login("ben")
        records = ben.get("/api/profiles/1/data").json()
        # a missing key isn't replaced by a new one once data is encrypted; a different key is refused
        with other_key(make=False), self.assertRaises(SystemExit) as e:
            atrest.check_key(db)
        self.assertIn("encrypted", str(e.exception))
        self.assertFalse(os.path.exists(os.path.join(TMP, "keys", "other_key")))
        with other_key(), self.assertRaises(SystemExit) as e:
            atrest.check_key(db)
        self.assertIn("isn't the one", str(e.exception))
        # one damaged first document's path isn't another key: the key opens the pepper, so a server goes on
        doc, sealed = db.execute("SELECT id, path FROM documents WHERE path LIKE 'enc:%' LIMIT 1").fetchone()
        raw = bytearray(base64.b64decode(sealed[len(crypto.FIELD):]))
        raw[-1] ^= 1
        db.execute("UPDATE documents SET path=? WHERE id=?", (crypto.FIELD + base64.b64encode(raw).decode(), doc))
        atrest.check_key(db)
        db.execute("UPDATE documents SET path=? WHERE id=?", (sealed, doc))
        # nor an empty key file, which gets a key only where nothing is encrypted yet (a first start stopped halfway)
        with other_key(make=False):
            with open(config.KEY_FILE, "w"):
                pass
            with self.assertRaises(SystemExit) as e:
                atrest.check_key(db)
            self.assertIn("encrypted", str(e.exception))
            self.assertEqual(os.path.getsize(config.KEY_FILE), 0)
        # rotation: a new first key, re-encrypt, then the old line can go
        old = crypto.current_key_id()
        crypto.add_key(config.KEY_FILE)
        crypto.keyring.reset()
        rec.forget()   # read the rows again, not what the last request put together
        self.assertEqual(same_records(ben.get("/api/profiles/1/data").json()), same_records(records))   # old data still opens with the old line
        from server import backup
        if backup.fcntl:   # the app is running here: it would keep writing with the old key
            with self.assertRaises(SystemExit):
                manage.run(["reencrypt"])
            atrest.seal_everything(db)   # what the app does as it starts
        else:
            manage.run(["reencrypt"])
        # that covered the setup build too, which the tests above rewrote in plaintext (in Docker, setup seals it)
        files += glob.glob(os.path.join(TMP, "build", "*.json"))
        new = crypto.current_key_id()
        self.assertNotEqual(old, new)
        for p in files:
            with open(p, "rb") as f:
                self.assertEqual(f.read(8), crypto.MAGIC + new, p)
        self.assertEqual(atrest.seal_everything(db), {"files": 0, "fields": 0})   # nothing left on the old key
        with open(config.KEY_FILE, encoding="ascii") as f:
            lines = [l for l in f.read().splitlines() if l and not l.startswith("#")]
        with open(config.KEY_FILE, "w", encoding="ascii") as f:
            f.write(lines[0] + "\n")
        crypto.keyring.reset()
        rec.forget()
        self.assertEqual(same_records(ben.get("/api/profiles/1/data").json()), same_records(records))   # rebuilt: new ids
        doc = db.execute("SELECT id FROM documents WHERE profile_id=1 LIMIT 1").fetchone()[0]
        self.assertEqual(ben.get(f"/api/profiles/1/documents/{doc}").status_code, 200)
        # the pepper was re-encrypted with the new key, not replaced: after a restart, passwords still work
        stored = dbm.meta_get(db, "pepper")
        self.assertEqual(base64.b64decode(stored[len(crypto.FIELD):])[:4], new)
        self.assertEqual(atrest.load_pepper(db), pepper)
        self.login("ben")
        db.close()

    def test_encryption_key_rotation_keeps_the_setup_build(self):   # issue #1544
        """A new key re-encrypts the setup build's files without changing it: the next start keeps its import, its
        records' ids, the name given to it and a records request's link to it. A real rebuild keeps the name and link."""
        import datetime
        from server import atrest, config, crypto, profiles as prof, rec_requests, records as rec
        db = dbm.connect()
        try:
            atrest.seal_everything(db)   # the build as the setup service leaves it, sealed (the tests above write it plain)
            prof.sync_build(db)
            [iid] = rec.imports(db, 1, "build")
            who = dict(db.execute("SELECT id, username FROM users WHERE username='ben'").fetchone())
            with dbm.transaction(db):
                rec.rename_import(db, 1, iid, "Clinic exports")
                rid = rec_requests.add(db, 1, who, rec_requests.check({"to": "Example Clinic"}, datetime.date(2026, 11, 1)))
                self.assertTrue(rec_requests.link(db, 1, who, rid, iid))

            def state():
                [i] = rec.imports(db, 1, "build")
                name = db.execute("SELECT name FROM imports WHERE id=?", (i,)).fetchone()[0]
                return {"import": i, "name": name and crypto.dec(name),
                        "ids": [r[0] for r in db.execute("SELECT id FROM events WHERE import_id=? ORDER BY id", (i,))],
                        "request": db.execute("SELECT import_id FROM records_requests WHERE id=?", (rid,)).fetchone()[0]}
            before, version = state(), prof.build_version()
            self.assertEqual((before["import"], before["name"], before["request"]), (iid, "Clinic exports", iid))
            self.assertTrue(before["ids"])
            # a profile's own file, unlike the build's, gets a new time when it's re-encrypted: a mirror that skips
            # files by size and time (rsync's default) would otherwise keep its copy on the old key
            mine = os.path.join(prof.profile_dir(1), "rotation-check.bin")
            crypto.write_file(mine, b"profile file")
            os.utime(mine, ns=(10**18, 10**18))
            crypto.add_key(config.KEY_FILE)   # setup new-key, then the app's next start
            crypto.keyring.reset()
            self.assertGreater(atrest.seal_everything(db)["files"], 0)
            path = os.path.join(TMP, "build", "data.json")
            with open(path, "rb") as f:
                self.assertEqual(f.read(8), crypto.MAGIC + crypto.current_key_id())
            self.assertEqual(prof.build_version(), version)
            self.assertNotEqual(os.stat(mine).st_mtime_ns, 10**18)
            with open(mine, "rb") as f:
                self.assertEqual(f.read(8), crypto.MAGIC + crypto.current_key_id())
            os.remove(mine)
            prof.sync_build(db)
            self.assertEqual(state(), before)
            # a rebuild with changed records: a new import, with the old one's name and the request's link
            was = crypto.read_file(path)
            data = json.loads(was)
            data["events"].append({"id": max(e["id"] for e in data["events"]) + 1, "t": "2026-11-14T09:00:00", "k": "visit",
                                   "title": "Rebuild check", "sub": ""})
            crypto.write_file(path, json.dumps(data).encode())
            prof.sync_build(db)
            after = state()
            self.assertNotEqual(after["import"], iid)
            self.assertEqual((after["name"], after["request"]), ("Clinic exports", after["import"]))
            self.assertEqual(len(after["ids"]), len(before["ids"]) + 1)
            with dbm.transaction(db):   # as it was for the tests after this one
                rec_requests.remove(db, 1, rid)
                rec.rename_import(db, 1, after["import"], None)
            crypto.write_file(path, was)
            prof.sync_build(db)
        finally:
            db.close()

    def test_records_are_rows(self):   # issue #17
        from server import crypto, profiles as prof, records as rec
        src = os.path.join(TMP, "rows-src")
        os.makedirs(os.path.join(src, "docs"), exist_ok=True)
        with open(os.path.join(src, "docs", "scan.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 scan")
        data = {"built": "2026-01-02T03:04:05+00:00", "source": "rows test",
                "events": [{"id": 50, "t": "2026-01-01T08:00:00", "k": "labitem", "title": "CBC", "sub": "", "hidden": 1},
                           {"id": 51, "t": "2026-01-01T08:00:00", "k": "lab", "title": "1 lab result", "sub": "CBC"},
                           {"id": 60, "t": "2026-01-03T09:00:00", "k": "claim", "title": "Office visit", "sub": "Plan", "abn": 1},
                           {"id": 70, "t": "2026-01-04T10:00:00", "k": "document", "title": "Scan", "sub": ""}],
                "details": {"50": {"type": "result", "order": "CBC", "rows": [["Hemoglobin", "14.8", "g/dL", "13.5 - 17.5", ""]]},
                            "51": {"type": "labday", "ids": [50, 99]},   # 99: not an event, so not listed
                            "60": {"type": "claim", "billed": 120.0, "owe": 20.0},
                            "70": {"type": "file", "url": "docs/scan.pdf", "ext": "pdf"},
                            "80": {"type": "file", "url": "docs/scan.pdf", "ext": "pdf"}},   # no event: dropped
                "costs": [{"id": 60, "d": "2026-01-03", "billed": 120.0, "owe": 20.0, "title": "Office visit"},
                          {"id": 61, "d": "2026-01-05", "billed": 5.0, "owe": 5.0, "title": "No event of its own"}],
                "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 2, "loinc": "718-7", "txt": [],
                          "pts": [["2025-12-01T08:00:00", 15.1, 13.5, 17.5, "", "15.1"],
                                  ["2026-01-01T08:00:00", 14.8, 13.5, 17.5, "", "14.8", "EXT"]]}],
                "upcoming": [{"t": "2026-02-01", "title": "Follow-up"}], "problems": [], "milestones": [{"date": "2025-06-01", "label": "Diagnosis"}],
                "outOfPocket": {"payments": [{"d": "2026-01-06", "amount": 10.0}], "exported": "2026-01-07"}, "clinicWeights": []}
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        db = dbm.connect()
        pid = prof.create_profile(db, "Rows", owner_id=1)
        prof.import_dataset(db, pid, src)
        self.assertFalse(os.path.exists(os.path.join(prof.profile_dir(pid), "data.json")))   # rows, not a file
        counts = {t: db_count(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", pid) for t in ("imports", "events", "series", "results", "documents")}
        self.assertEqual(counts, {"imports": 1, "events": 4, "series": 1, "results": 2, "documents": 1})
        iid = db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
        for t in ("events", "series", "results", "documents"):   # every row belongs to the import that brought it
            self.assertEqual(db_count(f"SELECT COUNT(*) FROM {t} WHERE profile_id=? AND import_id IS NOT ?", pid, iid), 0, t)
        ben = self.login("ben")
        got = whole(ben, pid)
        ids = [e["id"] for e in got["events"]]
        lab, claim, doc = ids[1], ids[2], ids[3]
        self.assertEqual(got["details"][str(lab)]["ids"], [ids[0]])
        self.assertEqual(got["costs"][0]["id"], claim)   # in the order they came
        self.assertEqual(got["costs"][1], {**data["costs"][1], "id": None})   # kept for the Costs tab
        self.assertNotIn("80", got["details"])
        url = got["details"][str(doc)]["url"]
        self.assertRegex(url, rf"^api/profiles/{pid}/documents/[^/]+$")
        self.assertEqual(ben.get("/" + url).content, b"%PDF-1.4 scan")
        expect = json.loads(json.dumps(data))
        del expect["details"]["80"]
        expect["details"]["51"]["ids"] = [50]
        expect["details"]["70"]["url"] = url
        expect["costs"][1]["id"] = None
        self.assertEqual(same_records(got), same_records(expect))
        # #217: the page's data has a lab day's list of results, nothing else of details; the rest come when a record
        # is opened, any of the ids asked for that have details, with the records' revision
        page = ben.get(f"/api/profiles/{pid}/data")
        self.assertEqual(page.json()["details"], {str(lab): {"type": "labday", "ids": [ids[0]]}})
        r = ben.get(f"/api/profiles/{pid}/details", params={"ids": f"{ids[0]},{claim},{claim},{doc},999999"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["details"], {k: got["details"][k] for k in (str(ids[0]), str(claim), str(doc))})
        self.assertEqual(r.headers["x-records-rev"], page.headers["x-records-rev"])
        for bad in ("", "1,x", ",".join(map(str, range(rec.DETAILS_MAX + 1)))):
            self.assertEqual(ben.get(f"/api/profiles/{pid}/details", params={"ids": bad}).status_code, 400, bad[:20])
        self.assertEqual(ben.get(f"/api/profiles/{pid + 1000}/details", params={"ids": "1"}).status_code, 404)
        # replacing the records (server.manage import) leaves nothing of the old import behind
        data["events"], data["details"], data["costs"], data["labs"] = data["events"][:1], {}, [], []
        with open(os.path.join(src, "data.json"), "w", encoding="utf-8") as f:
            json.dump(data, f)
        prof.import_dataset(db, pid, src)
        counts = {t: db_count(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", pid) for t in ("imports", "events", "series", "results", "documents")}
        self.assertEqual(counts, {"imports": 1, "events": 1, "series": 0, "results": 0, "documents": 0})
        self.assertEqual(len(ben.get(f"/api/profiles/{pid}/data").json()["events"]), 1)   # not the cached copy
        self.assertNotEqual(ben.get(f"/api/profiles/{pid}/data").headers["x-records-rev"], page.headers["x-records-rev"])   # #217
        self.assertEqual(ben.get(f"/api/profiles/{pid}/details", params={"ids": str(claim)}).json(), {"details": {}})   # gone with them
        # several imports: lists are joined, events interleaved by time, single values from the newest
        with dbm.transaction(db):
            rec.store(db, pid, {"source": "second", "events": [{"id": 1, "t": "2025-01-01T00:00:00", "k": "visit", "title": "Earlier"}],
                                "upcoming": [{"t": "2026-03-01", "title": "Another"}], "outOfPocket": {"payments": [{"d": "2026-02-01", "amount": 1.0}]}}, "dataset")
        both = ben.get(f"/api/profiles/{pid}/data").json()
        self.assertEqual([e["title"] for e in both["events"]], ["Earlier", "CBC"])
        self.assertEqual((both["source"], len(both["upcoming"]), len(both["outOfPocket"]["payments"]), both["outOfPocket"]["exported"]),
                         ("second", 2, 2, "2026-01-07"))
        # a profile that takes a deleted one's id doesn't see the deleted one's records
        ben.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": "Rows"}, headers=H)
        again = prof.create_profile(db, "Rows again", owner_id=1)
        if again == pid:
            self.assertEqual(ben.get(f"/api/profiles/{again}/data").status_code, 204)
        ben.request("DELETE", f"/api/profiles/{again}", json={"confirm_name": "Rows again"}, headers=H)
        db.close()

    def test_build_is_served_as_built(self):   # issue #17: the demo build, through the rows, as the page always read it
        from server import crypto, profiles as prof
        ben = self.login("ben")
        db = dbm.connect()   # closed, not left to the garbage collector: an open one keeps sanguity.db locked on Windows
        prof.sync_build(db)
        db.close()
        got = whole(ben, 1)
        built = json.loads(crypto.read_file(os.path.join(TMP, "build", "data.json")))
        from server import encounters   # as the records load: chart activity, plain visit titles, reminders (#236)
        self.assertEqual(encounters.tidy(built["events"], built["details"]), 3)   # the demo's chart review, call and billed visit
        for e in built["events"]:
            e.pop("orig", None)
        own = ("journal", "medEntries", "costPlans", "costBills", "familyEntries", "insurance", "followups", "requests", "prep",
               "docCatalog", "docTags", "docLinks", "supply", "docRules", "appeals")   # (#1401) document catalogue and tags; (#1766) the demo's document links; owner OK 2026-12-14; visit-prep 8 (#1668): the demo's preps, owner OK 2026-12-18; (#1667, refill 3) the demo's supply settings; owner OK 2026-12-18; (#1402) the demo's document rule, owner OK 2026-12-18; claim appeals 1 (#1673): the demo's appeals, owner OK 2026-12-18
        self.assertFalse(any(k in got for k in own), [k for k in own if k in got])   # (#1176) the setup build serves no
        for k in own:                                                                # own parts, only the demo profile
            built.pop(k)
        for d in (got, built):
            for v in d["details"].values():
                if v.get("type") == "file":
                    v["url"] = "-"
        self.assertEqual(same_records(got), same_records(built))
        events = {e["id"]: e for e in got["events"]}
        for c in got["costs"]:
            self.assertEqual(events[c["id"]]["k"] in ("claim", "rx"), True, c)
        for v in got["details"].values():
            if v.get("type") == "labday":
                self.assertTrue(v["ids"] and all(events[i]["k"] == "labitem" for i in v["ids"]), v)

    def test_existing_data_json_moves_into_the_database(self):   # issue #17: an install from before schema version 10
        from server import crypto, profiles as prof
        db = dbm.connect()
        pid = prof.create_profile(db, "Old install", owner_id=1)
        os.makedirs(os.path.join(prof.profile_dir(pid), "imported"), exist_ok=True)
        pdf = os.path.join(prof.profile_dir(pid), "imported", "letter.pdf")
        crypto.write_file(pdf, b"%PDF-1.4 old")
        db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('olddoc', ?, ?, 'pdf')", (pid, crypto.enc(pdf)))
        url = f"api/profiles/{pid}/documents/olddoc"   # links were rewritten when the file was written
        old = {"source": "before v10", "events": [{"id": 1, "t": "2024-05-01T00:00:00", "k": "letter", "title": "Letter"}],
               "details": {"1": {"type": "file", "url": url, "ext": "pdf"}}, "labs": [], "costs": [], "milestones": []}
        crypto.write_file(prof.data_path(pid), json.dumps(old).encode())
        broken = prof.create_profile(db, "Broken", owner_id=1)
        crypto.write_file(prof.data_path(broken), b"[1]")
        self.assertEqual(prof.migrate_files(db), 1)   # the broken one is left for someone to look at
        self.assertTrue(os.path.isfile(prof.data_path(broken)))
        self.assertFalse(os.path.exists(prof.data_path(pid)))
        self.assertFalse(os.path.exists(os.path.join(prof.profile_dir(pid), prof.MIGRATED)), "not kept: undone, its records would stay in it (#934)")
        self.assertEqual(db.execute("SELECT origin FROM imports WHERE profile_id=?", (pid,)).fetchone()[0], "dataset")
        self.assertIsNotNone(db.execute("SELECT import_id FROM documents WHERE id='olddoc'").fetchone()[0])
        ben = self.login("ben")
        got = whole(ben, pid)
        self.assertEqual(same_records(got), same_records(old))
        self.assertEqual(ben.get("/" + url).content, b"%PDF-1.4 old")
        self.assertEqual(prof.migrate_files(db), 0)   # once
        for p in (pid, broken):
            ben.request("DELETE", f"/api/profiles/{p}", json={"confirm_name": "Old install" if p == pid else "Broken"}, headers=H)
        db.close()

    def test_encryption_format_is_unchanged(self):   # written by the pycryptodome version, read by this one
        from server import crypto
        with other_key(make=False):
            with open(crypto.keyring.path, "w", encoding="ascii") as f:
                f.write("AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=\n")   # bytes 0..31
            crypto.keyring.reset()
            field = "enc:1:Yw3NKRgA52TPXHy3iamfyRSp+vy/X3R9Ut//yB6JzcOV06RNHHVtMNf66qp5S5/bVDMUcQ=="
            self.assertEqual(crypto.dec(field), "Hemoglobin 14.8 g/dL")
            blob = base64.b64decode("U0dFMWMNzSkvYFQIP0/xBVZKiNAaqqwJyeQ+fD4t2h4bdAJHuWCDsh5guvTzj+5JBA==")
            self.assertEqual(crypto.unseal(blob), b'{"events":[]}')
            self.assertEqual(crypto.unseal(crypto.seal(b"round trip")), b"round trip")
            for bad in (blob[:-1] + bytes([blob[-1] ^ 1]), blob[:20]):   # a changed tag, or cut short
                with self.assertRaises(crypto.KeyError_):
                    crypto.unseal(bad)

    def test_passkeys(self):
        from server import accounts, manage
        db = dbm.connect()
        for name in ("pia", "quinn"):
            if not db.execute("SELECT 1 FROM users WHERE username=?", (name,)).fetchone():
                accounts.create(db, name, password=f"{name} keeps a long passphrase")
        pia_id = db.execute("SELECT id FROM users WHERE username='pia'").fetchone()[0]
        O = {**H, "Origin": SoftKey.ORIGIN}
        pia = self.login("pia", "pia keeps a long passphrase")

        def add(c, who, key, name="Phone"):
            o = c.post("/api/me/passkeys/options", json={"password": f"{who} keeps a long passphrase"}, headers=O)
            self.assertEqual(o.status_code, 200, o.text)
            o = o.json()
            self.assertEqual((o["options"]["authenticatorSelection"]["userVerification"], o["options"]["rp"]["id"]), ("required", "health.example.com"))
            return c.post("/api/me/passkeys", json={"state": o["state"], "credential": key.create(o["options"]), "name": name}, headers=O)

        # where passkeys can't work, it says why
        self.assertIn("IP address", pia.get("/api/me/passkeys", params={"origin": "http://192.168.1.20:8730"}).json()["problem"])
        for o in ("http://127.0.0.1:8730", "http://[::1]:8730"):   # this computer's own: its name works without HTTPS (#531)
            self.assertIn("Open Sanguity at http://localhost:8730 to use one.", pia.get("/api/me/passkeys", params={"origin": o}).json()["problem"])
        r = pia.post("/api/me/passkeys/options", json={"password": "pia keeps a long passphrase"}, headers={**H, "Origin": "http://testserver"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("HTTPS", r.json()["detail"])
        # adding one needs the password
        self.assertEqual(pia.post("/api/me/passkeys/options", json={"password": "wrong"}, headers=O).status_code, 403)
        key = SoftKey()
        r = add(pia, "pia", key)
        self.assertEqual((r.status_code, r.json()["name"]), (200, "Phone"))
        self.assertEqual(add(pia, "pia", key).status_code, 409)   # the same one twice
        listed = pia.get("/api/me/passkeys", params={"origin": SoftKey.ORIGIN}).json()
        self.assertEqual([(k["name"], k["here"], k["credential_id"]) for k in listed["passkeys"]], [("Phone", True, SoftKey.b64(key.cid))])
        self.assertEqual(listed["user_handle"], key.handle)   # what the page tells the device still counts
        self.assertTrue(pia.get("/api/me").json()["user"]["two_factor"])
        # a state is single-use, and only for the account it was made for
        o = pia.post("/api/me/passkeys/options", json={"password": "pia keeps a long passphrase"}, headers=O).json()
        quinn = self.login("quinn", "quinn keeps a long passphrase")
        r = quinn.post("/api/me/passkeys", json={"state": o["state"], "credential": SoftKey().create(o["options"])}, headers=O)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "That took too long. Try again."), r.text)   # (#1224: not 401, signed out)
        self.assertEqual(quinn.get("/api/me").status_code, 200)

        # after the password: the passkey is the second step; the password alone gives no session
        c = client()
        first = c.post("/api/login", json={"username": "pia", "password": "pia keeps a long passphrase"}, headers=H).json()
        self.assertEqual((first["two_factor"], first["methods"]), (True, {"code": False, "passkey": True, "sites": ["health.example.com"]}))
        # #535: at this computer's own address, Account points to where the passkeys were made, not to localhost
        self.assertIn("Open Sanguity at https://health.example.com to use one.",
                      pia.get("/api/me/passkeys", params={"origin": "http://127.0.0.1:8730"}).json()["problem"])
        self.assertEqual(c.get("/api/me").status_code, 401)
        self.assertEqual(c.post("/api/login/code", json={"ticket": first["ticket"], "code": "123456"}, headers=H).status_code, 401)
        # #540: at a name none was made at, the refusal says where they were, and no code, which pia hasn't got
        from server import passkeys
        with self.assertRaises(passkeys.PasskeyError) as no:
            passkeys.authentication_options(db, "http://localhost:8730", pia_id)
        self.assertEqual((no.exception.status, str(no.exception)),
                         (409, "None of your passkeys was made at this address. Open Sanguity at https://health.example.com to use one."))
        # #549: on plain HTTP, and at an IP that isn't this computer's, the refusal names where they were made too ("its
        # https:// address", "by its name"); localhost in words off this computer (it was https://localhost to a remote page)
        for o, want in (("http://sanguity.test", "Passkeys need HTTPS. Open Sanguity at https://health.example.com to use one."),
                        ("https://172.16.26.2", "Passkeys don't work at an IP address. Open Sanguity at https://health.example.com to use one.")):
            self.assertEqual(pia.get("/api/me/passkeys", params={"origin": o}).json()["problem"], want)
            with self.assertRaises(passkeys.PasskeyError) as no:
                passkeys.authentication_options(db, o, pia_id)
            self.assertEqual(str(no.exception), want)
        from urllib.parse import urlsplit as page
        self.assertEqual([passkeys.where("localhost", page(o)) for o in ("https://sanguity.test", "http://172.16.26.2:8730", "http://127.0.0.1:8730", "http://[::1]")],
                         ["localhost (on the computer it runs on)"] * 2 + ["http://localhost:8730", "http://localhost"])
        for o, want in (("http://sanguity.test", "Passkeys need HTTPS. Open Sanguity at localhost (on the computer it runs on) to use one."),
                        ("https://172.16.26.2", "Passkeys don't work at an IP address. Open Sanguity at localhost (on the computer it runs on) to use one.")):
            with self.assertRaises(passkeys.PasskeyError) as no:
                passkeys.site(o, ["localhost"])
            self.assertEqual(str(no.exception), want)
        # (#1065) the state issued after the password is that ticket's: finished without it (or with another), refused,
        # though presence alone would do with it
        for other in (None, client().post("/api/login", json={"username": "pia", "password": "pia keeps a long passphrase"}, headers=H).json()["ticket"]):
            o = c.post("/api/login/passkey/options", json={"ticket": first["ticket"]}, headers=O).json()
            r = client().post("/api/login/passkey", json={"state": o["state"], "credential": key.get(o["options"], verified=False),
                                                          **({"ticket": other} if other else {})}, headers=O)
            self.assertEqual(r.status_code, 401, r.text)
            self.assertIn("Enter your password again", r.json()["detail"])
        o = c.post("/api/login/passkey/options", json={"ticket": first["ticket"]}, headers=O).json()
        self.assertEqual([x["id"] for x in o["options"]["allowCredentials"]], [SoftKey.b64(key.cid)])
        answer = key.get(o["options"], verified=False)   # after a password, presence is enough
        r = c.post("/api/login/passkey", json={"state": o["state"], "credential": answer, "ticket": first["ticket"]}, headers=O)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get("/api/me").json()["user"]["username"], "pia")
        # the same answer again is refused (the state is used up)
        self.assertEqual(client().post("/api/login/passkey", json={"state": o["state"], "credential": answer}, headers=O).status_code, 401)

        def alone(k, **kw):
            c = client()
            o = c.post("/api/login/passkey/options", json={}, headers=O).json()
            self.assertEqual(o["options"]["userVerification"], "required")
            return c, c.post("/api/login/passkey", json={"state": o["state"], "credential": k.get(o["options"], **kw)}, headers=O)

        # on its own: needs the person verified (fingerprint, face, PIN), the right site, and a registered key
        c, r = alone(key)
        self.assertEqual((r.status_code, r.json()["username"]), (200, "pia"))
        self.assertEqual(c.get("/api/me").status_code, 200)
        self.assertEqual(alone(key, verified=False)[1].status_code, 401)
        self.assertEqual(alone(key, origin="https://evil.example")[1].status_code, 401)
        self.assertEqual(alone(key, rp_id="evil.example")[1].status_code, 401)
        r = alone(SoftKey())[1]   # a passkey the device has but Sanguity doesn't: says to delete it from the device
        self.assertEqual(r.status_code, 401)
        self.assertIn("Delete it from this device", r.json()["detail"])
        stale = SoftKey(); stale.key, stale.cid, stale.handle = key.key, key.cid, key.handle   # a cloned key: its count is behind
        self.assertEqual(alone(stale)[1].status_code, 401)
        # with someone else's ticket, pia's passkey doesn't sign in as them
        first = client().post("/api/login", json={"username": "quinn", "password": "quinn keeps a long passphrase"}, headers=H).json()
        self.assertNotIn("methods", first)   # no second step: quinn has none (signed straight in)

        # removing the last one can't lock anyone out: refused only where two-factor is required and it's the last
        pk = listed["passkeys"][0]["id"]
        dbm.meta_set(db, "require_2fa", "1")
        try:
            r = pia.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": "pia keeps a long passphrase"}, headers=H)
            self.assertEqual(r.status_code, 409)
            key2 = SoftKey()
            pk2 = add(pia, "pia", key2, "Laptop").json()["id"]
            self.assertEqual(pia.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": "pia keeps a long passphrase"}, headers=H).json()["left"], 1)
            # signing in with the one left still works, and counts as two-factor
            c, r = alone(key2)
            self.assertEqual(c.get("/api/profiles/1/data").status_code, 404)   # past the two-factor gate: just not shared
        finally:
            dbm.meta_set(db, "require_2fa", None)
        self.assertEqual(quinn.request("DELETE", f"/api/me/passkeys/{pk2}", json={"password": "quinn keeps a long passphrase"}, headers=H).status_code, 404)   # not theirs
        self.assertEqual(pia.patch(f"/api/me/passkeys/{pk2}", json={"name": "  Work  laptop "}, headers=H).json()["name"], "Work laptop")
        # an admin's reset (lost phone) takes the passkeys too
        manage.run(["disable-2fa", "pia"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (pia_id,)).fetchone()[0], 0)
        self.assertEqual(alone(key2)[1].status_code, 401)
        actions = {r[0] for r in db.execute("SELECT action FROM activity WHERE actor_id=?", (pia_id,))}
        self.assertTrue({"passkey.add", "passkey.remove"} <= actions)
        db.close()

    def test_watch_receiver_encrypts_at_rest(self):   # the real receiver, with the app's key
        import glob, gzip, hashlib, hmac, socket, sqlite3, time, urllib.request
        from server import config, crypto
        top = os.path.join(TMP, "watch-rx")
        os.makedirs(os.path.join(top, "raw", "2026", "11", "01"))
        os.makedirs(os.path.join(top, "public"))
        with open(os.path.join(TMP, "keys", "watch_secret"), "w") as f:
            f.write("test-watch-secret\n")
        env = {**os.environ, "DATA": top, "SECRET_FILE": os.path.join(TMP, "keys", "watch_secret"),
               "SANGUITY_KEY_FILE": config.KEY_FILE, "TZ_DEFAULT": "UTC"}
        receiver = os.path.join(ROOT, "watch", "receiver.py")

        def payload(day, kg, uuid):
            return json.dumps({"source": "health_connect", "timezone": "UTC", "timestamp": f"{day}T09:00:00Z",
                               "weight": [{"time": f"{day}T08:00:00Z", "kilograms": kg, "uuid": uuid}]}).encode()

        def weights():
            daily = json.loads(crypto.read_file(os.path.join(top, "public", "daily.json")))
            return dict(next((m["pts"] for m in daily["metrics"] if m["key"] == "weight"), []))

        lb = lambda kg: round(kg * 2.20462, 2)

        # an install from before encryption: a plaintext upload, an SQLite file in WAL mode, a plaintext summary
        with gzip.open(os.path.join(top, "raw", "2026", "11", "01", "080000000000-old.json.gz"), "wb") as f:
            f.write(payload("2026-11-01", 80.5, "w-old"))
        old = sqlite3.connect(os.path.join(TMP, "old-watch.db"))
        old.executescript("PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0; CREATE TABLE samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, "
                          "v2 REAL, src TEXT, PRIMARY KEY(type, uuid)); INSERT INTO samples VALUES('weight', 'w-db', 0, "
                          "'2026-10-31', 79.25, NULL, NULL);")   # only in the database (raw/ would have it too, really)
        with open(os.path.join(top, "public", "daily.json"), "w") as f:
            f.write('{"metrics": []}')

        def start():
            with socket.socket() as sk:
                sk.bind(("127.0.0.1", 0))
                port = sk.getsockname()[1]
            proc = subprocess.Popen([sys.executable, "-I", receiver], env={**env, "PORT": str(port)},
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for _ in range(100):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)
                    return proc, port
                except OSError:
                    time.sleep(0.1)
            proc.kill()
            self.fail("the receiver didn't start")

        def post(port, body):
            sig = "sha256=" + hmac.new(b"test-watch-secret", body, hashlib.sha256).hexdigest()
            r = urllib.request.Request(f"http://127.0.0.1:{port}/ingest", data=body, headers={"X-Signature": sig})
            self.assertEqual(urllib.request.urlopen(r, timeout=5).status, 200)

        def until(cond):
            for _ in range(200):
                if cond():
                    return
                time.sleep(0.1)
            self.fail("the receiver didn't write its summary")

        def all_sealed():
            for _ in range(50):
                files, gone = [p for p in glob.glob(os.path.join(top, "**", "*"), recursive=True) if os.path.isfile(p)], False
                self.assertTrue(files)
                for p in files:
                    try:
                        with open(p, "rb") as f:
                            self.assertEqual(f.read(8), crypto.MAGIC + crypto.current_key_id(), p)
                    except FileNotFoundError:   # a file the receiver was writing (x.tmp), renamed since it was listed: listed again
                        self.assertTrue(p.endswith(".tmp"), p)
                        gone = True
                if not gone:
                    return
                time.sleep(0.1)
            self.fail("a temporary file came and went in every listing")

        for ext in ("", "-wal"):   # copied while open, as after an unclean stop: the row is only in the -wal
            shutil.copyfile(os.path.join(TMP, "old-watch.db" + ext), os.path.join(top, "watch.db" + ext))
        old.close()
        proc, port = start()
        try:
            all_sealed()   # migrated as it started: the old WAL folded in, nothing left in plaintext
            self.assertFalse(os.path.exists(os.path.join(top, "watch.db-wal")))
            post(port, payload("2026-11-02", 81.234, "w-new"))
            until(lambda: "2026-11-02" in weights())
            self.assertEqual(weights(), {"2026-10-31": lb(79.25), "2026-11-02": lb(81.234)})   # the old database carried over
            all_sealed()
            # a crash before the next snapshot: the upload is in raw/, and folded in again on start
            post(port, payload("2026-11-03", 82.0, "w-late"))
        finally:
            proc.kill(); proc.wait()
        proc, port = start()
        try:
            self.assertEqual(weights(), {"2026-10-31": lb(79.25), "2026-11-02": lb(81.234), "2026-11-03": lb(82.0)})
        finally:
            proc.kill(); proc.wait()
        all_sealed()
        # --reprocess rebuilds from the sealed archive alone (and the old plaintext upload, now sealed)
        subprocess.run([sys.executable, "-I", receiver, "--reprocess"], env=env, check=True, stdout=subprocess.DEVNULL)
        self.assertEqual(weights(), {"2026-11-01": lb(80.5), "2026-11-02": lb(81.234), "2026-11-03": lb(82.0)})
        all_sealed()
        # the app shows the sealed summary
        db = dbm.connect()
        saved = db.execute("SELECT watch_file FROM profiles WHERE id=1").fetchone()[0]
        db.execute("UPDATE profiles SET watch_file=? WHERE id=1", (os.path.join(top, "public", "daily.json"),))
        db.commit()
        try:
            r = self.login("ben").get("/api/profiles/1/watch")
            self.assertEqual(r.status_code, 200)
            self.assertIn(["2026-11-03", lb(82.0)], next(m for m in r.json()["metrics"] if m["key"] == "weight")["pts"])
        finally:
            db.execute("UPDATE profiles SET watch_file=? WHERE id=1", (saved,))
            db.commit()
            db.close()

    def test_a_sessions_password_checks_are_limited_per_account(self):   # #931
        """A session left signed in guesses its person's password through the fresh check, a password change and the
        password turning on two-factor sign-in asks for, from a new address every five tries: after the account's 30
        free tries (as sign-in has), every address waits, the right password too; and the admins' notice counts them."""
        from server import accounts, alerts
        PWK = "kai keeps a long passphrase"
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='kai'").fetchone():
            accounts.create(db, "kai", password=PWK)
        dbm.meta_set(db, alerts.SEEN, str(dbm.now() - 1))   # (other tests fail sign-ins too)
        kai = self.login("kai", PWK)
        at = lambda n: TestClient(main.app, base_url="http://testserver", client=(f"198.51.100.{n}", 5000), cookies=kai.cookies)
        tries = (lambda g: ("/api/me/reauth", {"secret": g}), lambda g: ("/api/me/password", {"current": g, "new": g + " and more"}),
                 lambda g: ("/api/me/2fa/start", {"password": g}))
        wrong, waited = 0, None
        for n in range(1, 13):
            c = at(n)
            for _ in range(5):
                path, body = tries[wrong % 3](f"wrong guess number {wrong:04d} for kai")
                r = c.post(path, json=body, headers=H)
                if r.status_code == 429:
                    waited = r
                    break
                self.assertEqual(r.status_code, 403, r.text)
                wrong += 1
            if waited:
                break
        self.assertEqual(wrong, 30)   # the account's free tries, from any address
        self.assertEqual(at(99).post("/api/me/reauth", json={"secret": PWK}, headers=H).status_code, 429)
        n = self.login("ben").get("/api/security/notice").json()["notice"]
        self.assertGreaterEqual(n["checks"], 30)   # (a check another test just failed may be in the window too)
        self.assertEqual(next(a for a in n["accounts"] if a["username"] == "kai")["failures"], 30)
        sec.throttle.clear(*list(sec.throttle._fails))
        self.assertEqual(at(99).post("/api/me/reauth", json={"secret": PWK}, headers=H).status_code, 200)
        db.close()

    def test_failed_sign_in_notice(self):   # ASVS 8.1.4: admins see bursts of failed sign-ins
        from server import accounts, alerts
        db = dbm.connect()
        if not db.execute("SELECT 1 FROM users WHERE username='nora'").fetchone():
            accounts.create(db, "nora", password="nora keeps a long passphrase")
        nora_id = db.execute("SELECT id FROM users WHERE username='nora'").fetchone()[0]
        dbm.meta_set(db, alerts.SEEN, str(dbm.now() - 1))   # start from a clean slate (other tests fail sign-ins too)
        # failures are kept: the account when the name is real, never a typed name that isn't one
        before = db.execute("SELECT COUNT(*) FROM signin_failures").fetchone()[0]
        client().post("/api/login", json={"username": "nora", "password": "not it at all, nope"}, headers=H)
        client().post("/api/login", json={"username": "maybe-my-password", "password": "x"}, headers=H)
        rows = db.execute("SELECT user_id, step FROM signin_failures ORDER BY rowid DESC LIMIT 2").fetchall()
        self.assertEqual(db.execute("SELECT COUNT(*) FROM signin_failures").fetchone()[0], before + 2)
        self.assertEqual(sorted((r[0] or 0, r[1]) for r in rows), [(0, "password"), (nora_id, "password")])
        ben = self.login("ben")
        self.assertIsNone(ben.get("/api/security/notice").json()["notice"])   # two failures: nothing stands out
        for _ in range(9):
            alerts.record("203.0.113.9", None, "password")
        self.assertIsNone(ben.get("/api/security/notice").json()["notice"])   # 9 from one address: not yet
        alerts.record("203.0.113.9", nora_id, "password")
        n = ben.get("/api/security/notice").json()["notice"]
        self.assertEqual(n["addresses"][0], {**n["addresses"][0], "ip": "203.0.113.9", "failures": 10})
        self.assertIn("nora", [a["username"] for a in n["accounts"]])
        nora = self.login("nora", "nora keeps a long passphrase")
        self.assertEqual(nora.get("/api/security/notice").status_code, 403)   # admins only
        self.assertEqual(nora.post("/api/security/notice/dismiss", headers=H).status_code, 403)
        self.assertEqual(ben.post("/api/security/notice/dismiss", headers=H).status_code, 200)
        self.assertIsNone(ben.get("/api/security/notice").json()["notice"])
        self.assertEqual(ben.get("/api/activity").json()[0]["action"], "security.notice_dismissed")
        db.close()

    def test_manage_import_failure_keeps_link(self):
        from server import manage
        db = dbm.connect()
        pid = db.execute("INSERT INTO profiles(name, created, linked_build) VALUES('linked', 0, 1)").lastrowid
        with self.assertRaises(FileNotFoundError):
            manage.run(["import", str(pid), os.path.join(TMP, "no-such-dir")])
        self.assertEqual(db.execute("SELECT linked_build FROM profiles WHERE id=?", (pid,)).fetchone()[0], 1)
        db.close()

    def test_sign_out_others_forgets_other_known_browsers_only(self):
        """(#1566) Changing password, Sign out all other devices and removing a passkey forget every other known
        browser of the account while keeping this browser and leaving other accounts on a shared browser untouched."""
        from server import accounts, config
        pw_a, pw_b = "amber velvet compass harbor", "cobalt lantern meadow spruce"
        db = dbm.connect()
        uid_a = (db.execute("SELECT id FROM users WHERE username='dev1566a'").fetchone() or [None])[0]
        if uid_a is None:
            uid_a, _ = accounts.create(db, "dev1566a", password=pw_a)
        uid_b = (db.execute("SELECT id FROM users WHERE username='dev1566b'").fetchone() or [None])[0]
        if uid_b is None:
            uid_b, _ = accounts.create(db, "dev1566b", password=pw_b)
        db.close()

        def dev_hash(c):
            tok = next(ck.value for ck in c.cookies.jar if ck.name == config.DEVICE_COOKIE)
            return sec.token_hash(tok)

        def dev_hashes(uid):
            d = dbm.connect()
            try:
                return {r[0] for r in d.execute("SELECT token_hash FROM devices WHERE user_id=?", (uid,))}
            finally:
                d.close()

        def trip(name):
            stranger = client()
            codes = [stranger.post("/api/login", json={"username": name, "password": "wrong password guess"}, headers=H).status_code
                     for _ in range(8)]
            self.assertEqual(codes[-1], 429, f"throttle should trip for {name}")

        for action, next_pw in (("password", "crimson harbor pebble willow"), ("revoke-others", None), ("passkey-remove", None)):
            sec.throttle.clear(*list(sec.throttle._fails))
            d = dbm.connect()
            d.execute("DELETE FROM devices WHERE user_id IN (?, ?)", (uid_a, uid_b))
            d.close()
            mine, other = client(), client()
            self.assertEqual(mine.post("/api/login", json={"username": "dev1566a", "password": pw_a}, headers=H).status_code, 200)
            # shared browser: both accounts signed in on `other`
            self.assertEqual(other.post("/api/login", json={"username": "dev1566a", "password": pw_a}, headers=H).status_code, 200)
            self.assertEqual(other.post("/api/login", json={"username": "dev1566b", "password": pw_b}, headers=H).status_code, 200)
            mine_h, other_h = dev_hash(mine), dev_hash(other)
            self.assertNotEqual(mine_h, other_h)
            self.assertEqual(dev_hashes(uid_a), {mine_h, other_h}, action)
            self.assertEqual(dev_hashes(uid_b), {other_h}, action)

            if action == "password":
                r = mine.post("/api/me/password", json={"current": pw_a, "new": next_pw}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)
                pw_a = next_pw
            elif action == "revoke-others":
                r = mine.post("/api/sessions/revoke-others", headers=H)
                self.assertEqual(r.status_code, 200, r.text)
            else:
                pk = self.add_passkey(mine, pw_a, SoftKey())
                r = mine.request("DELETE", f"/api/me/passkeys/{pk}", json={"password": pw_a}, headers=H)
                self.assertEqual(r.status_code, 200, r.text)

            self.assertEqual(dev_hashes(uid_a), {mine_h}, f"{action}: only this browser stays known")
            self.assertEqual(dev_hashes(uid_b), {other_h}, f"{action}: other account on shared browser stays known")

            trip("dev1566a")
            self.assertEqual(other.post("/api/login", json={"username": "dev1566a", "password": pw_a}, headers=H).status_code, 429,
                             f"{action}: other browser no longer bypasses throttle")
            self.assertEqual(mine.post("/api/login", json={"username": "dev1566a", "password": pw_a}, headers=H).status_code, 200,
                             f"{action}: this browser still gets in")
            trip("dev1566b")
            self.assertEqual(other.post("/api/login", json={"username": "dev1566b", "password": pw_b}, headers=H).status_code, 200,
                             f"{action}: other account on shared browser still gets in")

        # session with no known device (e.g. pre-upgrade or setup): fails closed by forgetting every known browser of the account
        sec.throttle.clear(*list(sec.throttle._fails))
        d = dbm.connect()
        d.execute("DELETE FROM devices WHERE user_id IN (?, ?)", (uid_a, uid_b))
        d.close()
        other = client()
        self.assertEqual(other.post("/api/login", json={"username": "dev1566a", "password": pw_a}, headers=H).status_code, 200)
        self.assertEqual(other.post("/api/login", json={"username": "dev1566b", "password": pw_b}, headers=H).status_code, 200)
        tok, now = sec.new_token(), dbm.now()
        db = dbm.connect()
        db.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, verified_at) VALUES(?, ?, ?, ?, ?, ?)",
                   (sec.token_hash(tok), uid_a, now, now, now + 3600, now))
        db.close()
        plain = client()
        plain.cookies.set(config.session_cookie(False)[0], tok)
        self.assertEqual(plain.post("/api/sessions/revoke-others", headers=H).status_code, 200)
        self.assertEqual(dev_hashes(uid_a), set(), "no device on this session: all known browsers for the account forgotten")
        self.assertEqual(dev_hashes(uid_b), {dev_hash(other)}, "other account on shared browser still untouched")

    def test_in_flight_tickets_end_on_password_change_revoke_and_reset(self):
        """(#1566) In-flight second-step sign-in tickets stop working at /api/login/code, /api/login/passkey/options
        and /api/login/passkey (even with options fetched beforehand) after a password change, Sign out all other
        devices, passkey removal, recovery-code sign-in, or an admin reset/disable."""
        import time
        from server import accounts, crypto, twofactor
        pw, pw_new = "silver birch canyon kettle", "copper ridge lantern thistle"
        pw_b, pw_adm = "marble orchard cedar whistle", "quartz meadow anchor spruce"
        db = dbm.connect()
        uid = (db.execute("SELECT id FROM users WHERE username='tkt1566'").fetchone() or [None])[0]
        if uid is None:
            uid, _ = accounts.create(db, "tkt1566", password=pw)
        uid_b = (db.execute("SELECT id FROM users WHERE username='tkt1566b'").fetchone() or [None])[0]
        if uid_b is None:
            uid_b, _ = accounts.create(db, "tkt1566b", password=pw_b)
        uid_adm = (db.execute("SELECT id FROM users WHERE username='adm1566'").fetchone() or [None])[0]
        if uid_adm is None:
            uid_adm, _ = accounts.create(db, "adm1566", is_admin=True, password=pw_adm)
        secret_a, secret_b = twofactor.new_secret(), twofactor.new_secret()
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0, totp_fails=0 WHERE id=?", (crypto.enc(secret_a), uid))
        db.execute("UPDATE users SET totp_secret=?, totp_last_step=0, totp_fails=0 WHERE id=?", (crypto.enc(secret_b), uid_b))
        rec_codes = accounts.new_recovery_codes(db, uid)
        db.close()

        def fresh_code(who, secret):
            d = dbm.connect()
            d.execute("UPDATE users SET totp_last_step=0, totp_fails=0 WHERE id=?", (who,))
            d.close()
            return twofactor._code(secret, int(time.time() // twofactor.PERIOD))

        def issue_ticket(name, password):
            r = client().post("/api/login", json={"username": name, "password": password}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(r.json().get("two_factor"), r.text)
            return r.json()["ticket"]

        def pre_options(ticket):
            r = client().post("/api/login/passkey/options", json={"ticket": ticket}, headers=O)
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        # sign in on mine and register two passkeys (key1 stays, key2 will be removed); also set up adm1566 with a passkey
        mine = client()
        t0 = mine.post("/api/login", json={"username": "tkt1566", "password": pw}, headers=H).json()["ticket"]
        self.assertEqual(mine.post("/api/login/code", json={"ticket": t0, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 200)
        key1, key2 = SoftKey(), SoftKey()
        self.add_passkey(mine, pw, key1, "Laptop")
        pk2 = self.add_passkey(mine, pw, key2, "Phone")

        adm = client()
        self.assertEqual(adm.post("/api/login", json={"username": "adm1566", "password": pw_adm}, headers=H).status_code, 200)
        self.add_passkey(adm, pw_adm, SoftKey(), "AdminKey")

        # 1. password change invalidates all in-flight tickets (code, recovery, passkey options, pre-fetched passkey finish)
        t_code = issue_ticket("tkt1566", pw)
        t_rec = issue_ticket("tkt1566", pw)
        t_pk_opt = issue_ticket("tkt1566", pw)
        t_pk_fin = issue_ticket("tkt1566", pw)
        o_pre = pre_options(t_pk_fin)
        t_other_acct = issue_ticket("tkt1566b", pw_b)

        r = mine.post("/api/me/password", json={"current": pw, "new": pw_new}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        pw = pw_new

        self.assertEqual(client().post("/api/login/code", json={"ticket": t_code, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401,
                         "in-flight TOTP ticket must fail after password change")
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_rec, "code": rec_codes[0]}, headers=H).status_code, 401,
                         "in-flight recovery ticket must fail after password change")
        self.assertEqual(db_count("SELECT COUNT(*) FROM recovery_codes WHERE user_id=? AND used_at IS NULL", uid), len(rec_codes),
                         "refused ticket must not burn a recovery code")
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": t_pk_opt}, headers=O).status_code, 401,
                         "in-flight ticket must fail at passkey options after password change")
        self.assertEqual(client().post("/api/login/passkey", json={"state": o_pre["state"], "credential": key1.get(o_pre["options"]), "ticket": t_pk_fin},
                                       headers=O).status_code, 401,
                         "pre-fetched passkey options with in-flight ticket must fail after password change")
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_other_acct, "code": fresh_code(uid_b, secret_b)}, headers=H).status_code, 200,
                         "another account's in-flight ticket is unaffected")
        t_fresh = issue_ticket("tkt1566", pw)
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_fresh, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 200,
                         "a new ticket after password change still works")

        # 2. revoke-others invalidates in-flight tickets
        t_code = issue_ticket("tkt1566", pw)
        t_pk_opt = issue_ticket("tkt1566", pw)
        t_pk_fin = issue_ticket("tkt1566", pw)
        o_pre = pre_options(t_pk_fin)
        self.assertEqual(mine.post("/api/sessions/revoke-others", headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_code, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": t_pk_opt}, headers=O).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey", json={"state": o_pre["state"], "credential": key1.get(o_pre["options"]), "ticket": t_pk_fin},
                                       headers=O).status_code, 401)

        # 3. passkey removal invalidates in-flight tickets (even for a different passkey that remains registered)
        t_code = issue_ticket("tkt1566", pw)
        t_pk_opt = issue_ticket("tkt1566", pw)
        t_pk_fin = issue_ticket("tkt1566", pw)
        o_pre = pre_options(t_pk_fin)
        self.assertEqual(mine.request("DELETE", f"/api/me/passkeys/{pk2}", json={"password": pw}, headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_code, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": t_pk_opt}, headers=O).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey", json={"state": o_pre["state"], "credential": key1.get(o_pre["options"]), "ticket": t_pk_fin},
                                       headers=O).status_code, 401)

        # 4. admin password reset and disable invalidate in-flight tickets permanently
        t_code = issue_ticket("tkt1566", pw)
        t_pk_opt = issue_ticket("tkt1566", pw)
        t_pk_fin = issue_ticket("tkt1566", pw)
        o_pre = pre_options(t_pk_fin)
        r = adm.patch(f"/api/users/{uid}", json={"reset_password": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        temp_pw = r.json()["temporary_password"]
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_code, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": t_pk_opt}, headers=O).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey", json={"state": o_pre["state"], "credential": key1.get(o_pre["options"]), "ticket": t_pk_fin},
                                       headers=O).status_code, 401)

        t_temp = issue_ticket("tkt1566", temp_pw)
        o_temp = pre_options(t_temp)
        self.assertEqual(adm.patch(f"/api/users/{uid}", json={"disabled": True}, headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login/passkey/options", json={"ticket": t_temp}, headers=O).status_code, 401)
        self.assertEqual(client().post("/api/login/passkey", json={"state": o_temp["state"], "credential": key1.get(o_temp["options"]), "ticket": t_temp},
                                       headers=O).status_code, 401)
        self.assertEqual(adm.patch(f"/api/users/{uid}", json={"disabled": False}, headers=H).status_code, 200)
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_temp, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401,
                         "re-enabling the account must not revive a ticket invalidated on disable")

        # 5. recovery-code sign-in finishes its own ticket while dropping sibling in-flight tickets
        t_rec_use = issue_ticket("tkt1566", temp_pw)
        t_sibling = issue_ticket("tkt1566", temp_pw)
        r = client().post("/api/login/code", json={"ticket": t_rec_use, "code": rec_codes[0]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(client().post("/api/login/code", json={"ticket": t_sibling, "code": fresh_code(uid, secret_a)}, headers=H).status_code, 401,
                         "recovery-code sign-in drops other in-flight tickets for the account")


class Backups(unittest.TestCase):
    """Runs after Api (alphabetical class order doesn't apply to unittest.main's default loader across classes,
    so this class is listed explicitly below): it restores an older state, which the other tests don't expect."""

    def test_backup_verify_restore(self):
        import glob, io, tarfile
        from server import backup
        with client() as c:   # the app is running (and holds its lock) while the backup is taken
            if backup.fcntl:
                self.assertTrue(backup._app_is_running())
            path = backup.create(keep=2)
            self.assertTrue(backup.NAME.match(os.path.basename(path)))
            if os.name != "nt":
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)   # health data: the app's user only
            m = backup.verify(path)
            self.assertIn("sanguity.db", m["files"])
            self.assertTrue(any(n.startswith("profiles/") for n in m["files"]))
            if backup.fcntl:   # restoring under a running app is refused
                with self.assertRaises(backup.BackupError):
                    backup.restore(path)
            # after the backup: a profile, which restoring takes back, and an account, which it keeps (#917: records
            # only come back, today's access stays)
            db = dbm.connect()
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('after-backup', 'x', 0)")
            db.execute("INSERT INTO profiles(name, created) VALUES('after-backup', 0)")
            db.close()
        # damaged or doctored archives are refused
        with open(path, "rb") as f:
            good = f.read()
        bad = path.replace(".tar.gz", "-bad.tar.gz")
        with tarfile.open(path) as src, tarfile.open(bad, "w:gz") as dst:
            for mem in src.getmembers():
                data = src.extractfile(mem).read()
                if mem.name == "sanguity.db":
                    data = data[:-1] + b"x"
                mem.size = len(data)
                dst.addfile(mem, io.BytesIO(data))
        with self.assertRaises(backup.BackupError):
            backup.verify(bad)
        evil = path.replace(".tar.gz", "-evil.tar.gz")
        with tarfile.open(evil, "w:gz") as dst:
            for name in ("manifest.json", "../escape.txt"):
                info = tarfile.TarInfo(name); info.size = 2
                dst.addfile(info, io.BytesIO(b"{}"))
        with self.assertRaises(backup.BackupError):
            backup.verify(evil)
        # a backup another key wrote is refused before anything is replaced
        with other_key(), self.assertRaises(backup.BackupError) as e:
            backup.restore(path)
        self.assertIn("different key", str(e.exception))
        self.assertFalse(glob.glob(os.path.join(TMP, "before-restore-*")))
        # restore (app stopped): the state at backup time comes back, the replaced data is kept aside
        m, aside = backup.restore(path)
        self.assertTrue(os.path.isfile(os.path.join(aside, "sanguity.db")))
        db = dbm.connect()
        names = {r[0] for r in db.execute("SELECT username FROM users")}
        profiles = {r[0] for r in db.execute("SELECT name FROM profiles")}
        db.close()
        self.assertIn("ben", names)
        self.assertIn("after-backup", names, "today's accounts are kept (#917)")
        self.assertNotIn("after-backup", profiles, "the records are the backup's")
        self.assertEqual([n for _, n in m["access"]["gone"]], ["after-backup"])
        with client() as c:   # and the app starts on it
            self.assertEqual(c.post("/api/login", json={"username": "ben", "password": PW["ben"]}, headers=H).status_code, 200)
        self.assertEqual(good, open(path, "rb").read())   # verifying and restoring never change the archive
        self.assertEqual(len(backup.list_backups()), 1)   # the doctored copies don't count as backups


if __name__ == "__main__":
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(Api),
                                unittest.defaultTestLoader.loadTestsFromTestCase(Backups)])   # Backups last
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
