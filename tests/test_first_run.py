#!/usr/bin/env python3
"""A fresh install starts empty, and the demo is a profile of its own, on request (#1101): the Docker setup
(docker/setup.py) without a sources.json builds nothing; first-run setup makes the person's own profile, empty (so the
getting-started guide opens), and with "demo" a separate profile, "Demo (fictional)", beside it; Settings → Install →
General adds one and Remove demo deletes it whole, and nothing of any other profile.

  pip install -r requirements-dev.txt
  python3 tests/test_first_run.py
"""
import atexit, contextlib, importlib.util, io, json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-first-run-")
atexit.register(shutil.rmtree, TMP, True)
DATA, WATCH = os.path.join(TMP, "data"), os.path.join(TMP, "watch")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(WATCH, "public", "daily.json"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "auth", "data_key"))
SETUP_ENV = {**os.environ, "SANGUITY_APP": ROOT, "SANGUITY_AUTH": os.path.join(TMP, "auth"), "SANGUITY_CONFIG": os.path.join(TMP, "config"),
             "SANGUITY_BACKUPS": os.path.join(TMP, "backups"), "SANGUITY_WATCH": WATCH, "PUID": str(os.getuid()), "PGID": str(os.getgid())}
os.makedirs(os.path.join(TMP, "config"))
sys.path.insert(0, ROOT)


def setup_py(env=None):
    """docker/setup.py's start, as the setup service runs it (here outside Docker, on this test's folders)."""
    r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "docker", "setup.py")], env={**SETUP_ENV, **(env or {})},
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


SETUP_SAID = setup_py()   # before the app starts: a fresh install's folders, key and (no) build

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, config, crypto, db as dbm, demo, main, manage, profiles as prof, records, security as sec   # noqa: E402

H = {"X-Sanguity": "1"}
CODE, PW = "ABCD-EFGH-JKLM", "a long first run passphrase"


def client():
    return TestClient(main.app, base_url="http://testserver")


AIO_IMAGE = {"SANGUITY_DATA": "/data", "SANGUITY_AUTH": "/run/secrets/sanguity", "SANGUITY_BACKUPS": "/backups",
             "SANGUITY_WATCH": "/watch", "PUID": "99", "PGID": "100"}


def allinone(env=None):
    """docker/allinone.py loaded as the image starts it: its paths the image's, PUID:PGID 99:100 or env's."""
    with mock.patch.dict(os.environ, {**AIO_IMAGE, **(env or {})}):
        spec = importlib.util.spec_from_file_location("allinone_1539", os.path.join(ROOT, "docker", "allinone.py"))
        aio = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(aio)
    return aio


def start_allinone(aio, mounted=(), mountinfo=None):
    """Its main() as root, with the folders in mounted mounts to os.path.ismount and mountinfo as its mount table
    (/proc/self/mountinfo; None: none to read). Returns (its exit, what it said, whether setup ran); setup "fails"."""
    ran, out = [], io.StringIO()
    table = os.path.join(TMP, "mountinfo-1539")
    if mountinfo is None:
        with contextlib.suppress(FileNotFoundError):
            os.remove(table)
    else:
        with open(table, "w", encoding="utf-8") as f:
            f.write(mountinfo)
    with mock.patch("os.getuid", return_value=0), mock.patch("os.path.ismount", lambda p: p in mounted), \
            mock.patch.object(aio, "MOUNTINFO", table, create=True), \
            mock.patch.object(aio.subprocess, "run", lambda cmd, **kw: ran.append(cmd) or subprocess.CompletedProcess(cmd, 3)), \
            contextlib.redirect_stdout(out), unittest.TestCase().assertRaises(SystemExit) as stop:
        aio.main()
    return stop.exception.code, out.getvalue(), bool(ran)


class FirstRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": "9.9.1"}):   # (#1597) as a released image runs
            cls.ctx = client().__enter__()   # start-up: the database; no build, so no profile
        db = dbm.connect()
        dbm.meta_set(db, "setup_code", sec.token_hash(CODE))
        db.close()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def test_1_fresh_install_starts_empty(self):
        build = os.path.join(DATA, "build")
        self.assertFalse(os.path.exists(os.path.join(build, "data.json")), "setup built the demo on a fresh install")
        self.assertFalse(os.path.exists(os.path.join(WATCH, "public", "daily.json")), "setup wrote the demo's watch data")
        self.assertTrue(os.path.isdir(os.path.join(DATA, "web")), "(#1548) the web container's folder, for the app to write the URL base in")
        self.assertIn("starting empty", SETUP_SAID)
        self.assertIn("add a demo profile", SETUP_SAID)
        self.assertNotIn("showing the fictional demo", SETUP_SAID)
        self.assertNotIn("showing the fictional demo", setup_py())   # and again at the next start
        st = client().get("/api/setup").json()
        self.assertTrue(st["needed"])
        self.assertFalse(st["records"])   # nothing here for the first account to own
        # (#1597) a start with no account yet marks the version it starts on, so an admin made on the command line
        # (server.manage create-user --admin) isn't told it was updated to it
        from server import updates
        db = dbm.connect()
        try:
            self.assertEqual(dbm.meta_get(db, updates.SEEN), "9.9.1")
            db.execute("DELETE FROM meta WHERE k=?", (updates.SEEN,))   # (test_2: first-run setup marks it too)
        finally:
            db.close()

    def test_1b_a_first_start_stopped_as_it_made_the_key_can_start_again(self):
        """The key file made and the key not yet written: that start leaves an empty file, which the next one gives its
        key, Docker's setup and the app on its own alike."""
        start = ("from server import atrest, crypto, db as dbm; dbm.init(); db = dbm.connect(); atrest.check_key(db); "
                 "print(len(crypto.keyring.load()[1]), 'key')")
        for name, run in (("setup", lambda env: setup_py(env)),
                          ("app", lambda env: subprocess.run([sys.executable, "-c", start], env={**SETUP_ENV, **env}, cwd=ROOT,
                                                             capture_output=True, text=True))):
            top = os.path.join(TMP, "key-half-made", name)
            env = {k: os.path.join(top, d) for k, d in (("SANGUITY_DATA", "data"), ("SANGUITY_AUTH", "auth"), ("SANGUITY_CONFIG", "config"),
                                                        ("SANGUITY_BACKUPS", "backups"), ("SANGUITY_WATCH", "watch"))}
            for folder in env.values():
                os.makedirs(folder)
            env["SANGUITY_KEY_FILE"] = key = os.path.join(top, "auth", "data_key")
            open(key, "w").close()
            r = run(env)
            if name == "app":
                self.assertEqual((r.returncode, r.stdout.splitlines()[-1:]), (0, ["1 key"]), r.stdout + r.stderr)
            self.assertEqual(len(crypto.Keyring(key).load()[1]), 1, name)
        # beside a database, an empty key file has lost its key: setup makes no new one to back up in its place
        open(key, "w").close()
        self.assertTrue(os.path.isfile(os.path.join(env["SANGUITY_DATA"], "sanguity.db")))
        self.assertNotIn("encryption key", setup_py(env))
        self.assertEqual(os.path.getsize(key), 0)

    def test_2_setup_with_the_demo(self):
        # the receiver writes an empty summary for its own slot as it starts (watch/receiver.py): it isn't the first
        # profile's, so that profile still has no records and the guide opens
        os.makedirs(os.path.join(WATCH, "public"), exist_ok=True)
        with open(os.path.join(WATCH, "public", "daily.json"), "w") as f:
            json.dump({"metrics": [], "exercise": []}, f)
        c = client()
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": "9.9.1"}):
            r = c.post("/api/setup", json={"code": CODE, "username": "ada", "password": PW, "profile_name": "Ada", "demo": True}, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            me = c.get("/api/me").json()
        self.assertIsNone(me["updated"], "(#1597) a fresh install has nothing to say it was updated to")
        profiles = me["profiles"]
        # the person's own first (shown first, so the guide opens there), then the demo, labelled
        self.assertEqual([(p["name"], p["role"], p["demo"]) for p in profiles],
                         [("Ada", "owner", False), ("Demo (fictional)", "owner", True)])
        own, shown = profiles[0]["id"], profiles[1]["id"]
        self.assertEqual(c.get(f"/api/profiles/{own}/data").status_code, 204)   # empty: the guide opens
        # (#1103) no phone set up: the install's single receiver secret (from before each profile had its own) isn't
        # counted for the first profile, which doesn't read the receiver's own summary, nor taken by the receiver
        rec = c.get(f"/api/profiles/{own}/watch/receiver").json()
        self.assertEqual((rec["has_secret"], rec["legacy"], rec["last"]), (False, False, None))
        db = dbm.connect()
        try:
            from server import watch_keys
            self.assertFalse(watch_keys.legacy_in_use(db))
        finally:
            db.close()
        data = c.get(f"/api/profiles/{shown}/data").json()
        self.assertGreater(len(data["events"]), 100)
        self.assertEqual(data["source"], "Sanguity demo data (fictional)")   # said under the records, too
        self.assertEqual(c.get(f"/api/profiles/{shown}/watch").status_code, 200)   # its watch and scale data
        # (#1286) its current medications' schedule and four weeks of logged doses, as the profile's own
        self.assertEqual(sorted((r["med"], r["asneeded"]) for r in data["reminders"]),
                         [("acyclovir", False), ("allopurinol", False), ("ondansetron", True)])
        self.assertGreater(len(data["doses"]), 80)
        self.assertEqual({d["status"] for d in data["doses"]}, {"taken", "late", "skipped"})
        self.assertTrue({d["med"] for d in data["doses"]} <= {m["key"] for m in data["medications"]})
        self.check_renew(shown)
        # its document opens, from the profile's own folder, sealed there like everything it keeps
        ids = ",".join(str(e["id"]) for e in data["events"])
        details = c.get(f"/api/profiles/{shown}/details?ids={ids}").json()["details"]
        docs = [d["url"] for d in details.values() if isinstance(d, dict) and d.get("type") == "file" and d.get("url")]
        self.assertTrue(docs)
        r = c.get("/" + docs[0].split("#")[0])
        self.assertEqual((r.status_code, r.content[:5]), (200, b"%PDF-"))
        folder = prof.profile_dir(shown)
        kept = [os.path.join(r_, n) for r_, _, fs in os.walk(folder) for n in fs]
        self.assertTrue(kept)
        for p in kept:
            with open(p, "rb") as f:
                self.assertEqual(f.read(4), b"SGE1", p)
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"],
                         {"shared": True, "id": shown, "name": "Demo (fictional)", "role": "owner"})
        # asked again, the one there is
        r = c.post("/api/settings/install/demo", headers=H)
        self.assertEqual(r.json()["id"], shown)

    def check_renew(self, pid):
        """(#1286) a setup build that is the demo, made again a day later (docker/setup.py regenerates it on each
        start): the doses and lines the demo wrote are replaced by the new build's, so they move forward with its
        dates; a dose a person logged and a line they changed stay, and that medication gets no second line."""
        from datetime import date, timedelta
        from server import export, med_log
        out = os.path.join(TMP, "demo-later")
        subprocess.run([sys.executable, "-I", demo.GENERATOR, out, "--end", (date.today() + timedelta(days=1)).isoformat(),
                        "--watch", os.path.join(out, "watch")], check=True, capture_output=True)
        with open(os.path.join(out, "data.json"), encoding="utf-8") as f:
            later = json.load(f)
        db = dbm.connect()
        try:
            mine = med_log.add(db, pid, {"id": None, "username": "ada"}, {"med": "acyclovir", "name": "Acyclovir 400 mg tablet",
                               "t": "2026-01-01T09:00", "status": "taken", "note": "", "slot": None})
            line = db.execute("SELECT id, body FROM med_reminders WHERE profile_id=? ORDER BY id LIMIT 1", (pid,)).fetchone()
            db.execute("UPDATE med_reminders SET changed=1, changed_name='ada' WHERE id=?", (line["id"],))
            n = lambda: db.execute("SELECT COUNT(*) FROM med_doses WHERE profile_id=?", (pid,)).fetchone()[0]   # noqa: E731
            before = n()
            demo.own_parts(db, pid, later, renew=True)
            db.commit()
            self.assertEqual(n(), len(later["doses"]) + 1)   # the new build's, and the one logged here
            self.assertNotEqual(before, 0)
            self.assertTrue(db.execute("SELECT 1 FROM med_doses WHERE id=?", (mine,)).fetchone())
            self.assertEqual(db.execute("SELECT MAX(created) FROM med_doses WHERE profile_id=? AND created_name=?",
                                        (pid, demo.DEMO_BY)).fetchone()[0], max(d["at"] for d in later["doses"]))
            meds = sorted(export._dec(r[0])["med"] for r in db.execute("SELECT body FROM med_reminders WHERE profile_id=?", (pid,)))
            self.assertEqual(meds, ["acyclovir", "allopurinol", "ondansetron"])   # the changed line kept, none beside it
            self.assertTrue(db.execute("SELECT 1 FROM med_reminders WHERE id=?", (line["id"],)).fetchone())
        finally:
            db.close()

    def test_3_remove_demo_removes_only_it(self):
        c = client()
        self.assertEqual(c.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200)
        own, shown = [p["id"] for p in c.get("/api/me").json()["profiles"]]
        # the person's own profile, with records, a setting and a file in its folder
        # its records from a sources.json added after setup (setup rebuild): the first profile picks them up, the
        # demo doesn't
        with open(os.path.join(DATA, "build", "data.json"), "w") as f:
            json.dump({"events": [{"id": 1, "t": "2026-01-05T09:00:00", "k": "visit", "title": "Checkup", "sub": "Dr. Example"}]}, f)
        db = dbm.connect()
        try:
            self.assertEqual(prof.sync_build(db), {})
            self.assertEqual(len(records.imports(db, own, "build")), 1)
            self.assertEqual(records.imports(db, shown, "build"), [])
        finally:
            db.close()
        self.assertEqual([e["title"] for e in c.get(f"/api/profiles/{own}/data").json()["events"]], ["Checkup"])
        self.assertEqual(c.put(f"/api/profiles/{own}/settings/sync.staleDays", json={"value": 9}, headers=H).status_code, 200)
        mine = os.path.join(prof.profile_dir(own), "keep-me")
        with open(mine, "w") as f:
            f.write("x")
        before = c.get(f"/api/profiles/{own}/data").json()
        # (#1208) it deletes a whole profile, so it needs the fresh check: refused past it, then done after one
        db = dbm.connect()
        try:
            db.execute("UPDATE sessions SET verified_at=0")
        finally:
            db.close()
        r = c.delete("/api/settings/install/demo", headers=H)
        self.assertEqual((r.status_code, r.json().get("detail")), (403, "reauth_required"), r.text)
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"],
                         {"shared": True, "id": shown, "name": "Demo (fictional)", "role": "owner"})
        self.assertEqual(c.post("/api/me/reauth", json={"secret": PW}, headers=H).status_code, 200)
        r = c.delete("/api/settings/install/demo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual([p["id"] for p in c.get("/api/me").json()["profiles"]], [own])
        self.assertFalse(os.path.exists(prof.profile_dir(shown)))
        self.assertEqual(c.get(f"/api/profiles/{shown}/data").status_code, 404)
        self.assertEqual(c.get(f"/api/profiles/{own}/data").json(), before)   # the person's own, untouched
        self.assertTrue(os.path.isfile(mine))
        self.assertEqual(c.get(f"/api/profiles/{own}/settings").json()["sync"]["staleDays"], 9)
        db = dbm.connect()
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE profile_id=?", (shown,)).fetchone()[0], 0)
            self.assertEqual(len(records.imports(db, own)), 1)
            self.assertIsNone(demo.profile_id(db))
        finally:
            db.close()
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"], None)
        self.assertEqual(c.delete("/api/settings/install/demo", headers=H).status_code, 404)   # nothing else is removed
        self.assertEqual([p["id"] for p in c.get("/api/me").json()["profiles"]], [own])

        # added again from Settings → Install → General: a new profile, not the person's own
        r = c.post("/api/settings/install/demo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(r.json()["id"], (own, shown))
        self.assertEqual(r.json()["name"], "Demo (fictional)")
        self.assertEqual(c.get(f"/api/profiles/{own}/data").json(), before)
        # deleted as any profile can be, it's no demo any more
        self.assertEqual(c.request("DELETE", f"/api/profiles/{r.json()['id']}", json={"confirm_name": "Demo (fictional)"}, headers=H).status_code, 200)
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"], None)

        # someone who isn't an admin can't add one, nor remove it
        self.assertEqual(c.post("/api/settings/install/demo", headers=H).status_code, 200)
        db = dbm.connect()
        try:
            accounts.create(db, "bo", password=PW)
        finally:
            db.close()
        bo = client()
        self.assertEqual(bo.post("/api/login", json={"username": "bo", "password": PW}, headers=H).status_code, 200)
        self.assertEqual(bo.delete("/api/settings/install/demo", headers=H).status_code, 403)
        self.assertEqual(bo.post("/api/settings/install/demo", headers=H).status_code, 403)
        self.assertEqual(bo.get("/api/settings/install/demo").status_code, 403)

    def test_3b_only_its_members_see_the_demo_and_only_its_owner_removes_it(self):   # #1474
        """The demo profile is a profile like any other: an admin it isn't shared with is told there is one, never its
        id or name, can't add another nor remove it (404, as any profile not shared with them reads); a member who isn't
        its owner sees it and can't remove it; its owner removes it."""
        c = client()
        self.assertEqual(c.post("/api/login", json={"username": "ada", "password": PW}, headers=H).status_code, 200)
        db = dbm.connect()
        try:
            cy = accounts.create(db, "cy", password=PW, is_admin=True)[0]
        finally:
            db.close()
        other = client()
        self.assertEqual(other.post("/api/login", json={"username": "cy", "password": PW}, headers=H).status_code, 200)
        db = dbm.connect()
        try:   # admins with a second factor of their own, as an install with more than one account needs (main.admin)
            from server import crypto, twofactor
            db.execute("UPDATE users SET totp_secret=? WHERE username IN ('ada', 'cy')", (crypto.enc(twofactor.new_secret()),))
        finally:
            db.close()
        if c.get("/api/settings/install/demo").json()["profile"] is None:
            self.assertEqual(c.post("/api/settings/install/demo", headers=H).status_code, 200)
        pid = c.get("/api/settings/install/demo").json()["profile"]["id"]
        self.assertEqual(c.patch(f"/api/profiles/{pid}", json={"name": "Ada's try-out (fictional)"}, headers=H).status_code, 200)
        r = other.get("/api/settings/install/demo")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"available": True, "name": demo.NAME, "profile": {"shared": False}})
        self.assertNotIn("try-out", r.text)
        r = other.post("/api/settings/install/demo", headers=H)   # nor its id or name by asking for one
        self.assertEqual(r.status_code, 409, r.text)
        self.assertNotIn(str(pid), r.text)
        self.assertNotIn("try-out", r.text)
        r = other.delete("/api/settings/install/demo", headers=H)
        self.assertEqual(r.status_code, 404, r.text)
        self.assertNotIn("try-out", r.text)
        db = dbm.connect()
        try:
            self.assertEqual(demo.profile_id(db), pid, "kept")
            self.assertEqual(db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Ada's try-out (fictional)")
            self.assertFalse(db.execute("SELECT 1 FROM activity WHERE action='profile.delete' AND actor='cy'").fetchone())
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (cy, pid))
        finally:
            db.close()
        # shared with them as an editor: they see it, and still can't remove it
        self.assertEqual(other.get("/api/settings/install/demo").json()["profile"],
                         {"shared": True, "id": pid, "name": "Ada's try-out (fictional)", "role": "editor"})
        self.assertEqual(other.delete("/api/settings/install/demo", headers=H).status_code, 403)
        db = dbm.connect()
        try:
            self.assertEqual(demo.profile_id(db), pid, "kept")
        finally:
            db.close()
        # its owner removes it
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"],
                         {"shared": True, "id": pid, "name": "Ada's try-out (fictional)", "role": "owner"})
        r = c.delete("/api/settings/install/demo", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get("/api/settings/install/demo").json()["profile"], None)
        self.assertEqual(other.get("/api/settings/install/demo").json()["profile"], None)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
    def test_3c_the_demo_card_says_what_it_may(self):   # #1474
        """Settings → Install → General's Demo profile card (www/js/gen-demo.js), drawn from each answer: not shared
        with you, a line saying there's one and nothing of it, no Open or Remove; a member's, its name and Open, and
        Remove demo for its owner alone."""
        js = r"""
const vm = require('vm'), fs = require('fs');
const node = (tag, attrs, kids) => ({tag, attrs: attrs || {}, kids: kids.flat().filter(k => k != null)});
const text = n => n == null ? "" : typeof n === "string" ? n : (n.attrs && n.attrs.text || "") + (n.kids || []).map(text).join("");
const ids = n => n && typeof n === "object" ? [n.attrs && n.attrs.id, ...(n.kids || []).flatMap(ids)].filter(Boolean) : [];
const out = {};
(async () => {
  for (const [k, profile] of Object.entries(JSON.parse(process.argv[2]))) {
    const box = {replaceChildren(...k) { this.kids = k; }, kids: []}, msg = {kids: []};
    const ctx = vm.createContext({
      $: s => s === "#genDemo" ? box : s === "#genDemoMsg" ? msg : {},
      el: (tag, attrs, ...kids) => node(tag, attrs, kids),
      setRow: (...kids) => node("row", {}, kids),
      call: async () => ({available: true, name: "Demo (fictional)", profile}),
      sayIn: () => {}, ask: async () => false, fresh: async () => {}, forgetProfiles: () => {},
    });
    vm.runInContext(fs.readFileSync(process.argv[1], "utf8") + ";globalThis.loadGenDemo = loadGenDemo;", ctx);
    await ctx.loadGenDemo();
    out[k] = {text: box.kids.map(text).join(" "), ids: box.kids.flatMap(ids)};
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });
"""
        cases = {"none": {"shared": False},
                 "editor": {"shared": True, "id": 7, "name": "Ada's try-out (fictional)", "role": "editor"},
                 "owner": {"shared": True, "id": 7, "name": "Ada's try-out (fictional)", "role": "owner"}}
        r = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "gen-demo.js"), json.dumps(cases)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertIn("There's a demo profile, not shared with you", got["none"]["text"])
        self.assertNotIn("undefined", got["none"]["text"])
        self.assertEqual(got["none"]["ids"], [])
        self.assertIn("Ada's try-out (fictional)", got["editor"]["text"])
        self.assertEqual(got["editor"]["ids"], ["demoOpen"])
        self.assertIn("Ada's try-out (fictional)", got["owner"]["text"])
        self.assertEqual(got["owner"]["ids"], ["demoOpen", "demoRemove"])

    def test_5_every_install_has_the_generator(self):
        """A checkout's compose.yaml runs the app on the image's Python with only some of the checkout mounted: the demo
        generator is one of them, or Add a demo profile has nothing to run (the released image copies it in)."""
        with open(os.path.join(ROOT, "compose.yaml"), encoding="utf-8") as f:
            app = f.read().split("\n  app:\n", 1)[1].split("\n  web:\n", 1)[0]
        self.assertIn("- ./demo/generate.py:/app/demo/generate.py:ro", app)
        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            self.assertIn("COPY demo/generate.py /app/demo/generate.py", f.read())
        self.assertEqual(demo.GENERATOR, os.path.join(ROOT, "demo", "generate.py"))   # /app/demo/generate.py in the image

    def test_4_a_demo_build_from_before_stays(self):
        """An install set up before #1101, whose build is the demo, keeps it (regenerated, so its dates stay current)."""
        build = os.path.join(TMP, "old", "data", "build")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), build, "--end", "2026-01-15",
                        "--watch", os.path.join(TMP, "old", "watch", "public")], check=True, stdout=subprocess.DEVNULL)
        said = setup_py({"SANGUITY_DATA": os.path.join(TMP, "old", "data"), "SANGUITY_WATCH": os.path.join(TMP, "old", "watch")})
        self.assertIn("showing the fictional demo data this install started with", said)
        from server import crypto
        self.assertNotEqual(json.loads(crypto.read_file(os.path.join(build, "data.json")))["built"][:10], "2026-01-15")

    def test_4_a_start_with_the_same_sources_keeps_the_build(self):
        """(#1544) With a sources.json, setup builds data.json again at every start: when its records are the same (only
        its "built" time differs) the file it had stays, as do settings.json and corrections.json when theirs are, so
        the build's times, and with them the app's build_version, don't change and the app doesn't load it again."""
        top = os.path.join(TMP, "kept")
        conf, build = os.path.join(top, "config"), os.path.join(top, "data", "build")
        os.makedirs(conf)
        shutil.copy(os.path.join(ROOT, "tests", "fixtures", "build", "sources.json"), conf)
        for n, text in (("settings.json", '{"sync": {"staleDays": 5}}'), ("corrections.json", '{"events": {}}')):
            with open(os.path.join(conf, n), "w", encoding="utf-8") as f:
                f.write(text)
        env = {"SANGUITY_DATA": os.path.join(top, "data"), "SANGUITY_WATCH": os.path.join(top, "watch"), "SANGUITY_CONFIG": conf,
               "SANGUITY_RECORDS": os.path.join(ROOT, "tests", "fixtures", "build")}
        times = lambda: {n: os.stat(os.path.join(build, n)).st_mtime_ns for n in ("data.json", "settings.json", "corrections.json")}
        setup_py(env)
        first = times()
        setup_py(env)
        self.assertEqual(times(), first)
        self.assertEqual([n for n in os.listdir(build) if n.endswith(".tmp")], [])
        # a changed settings.json is written again, the records kept; changed records are written again
        with open(os.path.join(conf, "settings.json"), "w", encoding="utf-8") as f:
            f.write('{"sync": {"staleDays": 6}}')
        setup_py(env)
        self.assertEqual(times()["data.json"], first["data.json"])
        self.assertNotEqual(times()["settings.json"], first["settings.json"])
        from server import crypto
        self.assertEqual(json.loads(crypto.read_file(os.path.join(build, "settings.json"))), {"sync": {"staleDays": 6}})
        with open(os.path.join(conf, "sources.json"), encoding="utf-8") as f:
            sources = f.read()
        with open(os.path.join(conf, "sources.json"), "w", encoding="utf-8") as f:
            f.write(sources.replace("Example Health System", "Another Health System"))
        setup_py(env)
        self.assertNotEqual(times()["data.json"], first["data.json"])
        self.assertIn("Another Health System", crypto.read_file(os.path.join(build, "data.json")).decode())
        # a value whose JSON type differs (1 and 1.0, or 1 and true, are equal in Python) is a change too
        kept = json.loads(crypto.read_file(os.path.join(build, "data.json")))
        kept["events"][0]["id"] = float(kept["events"][0]["id"])
        crypto.write_file(os.path.join(build, "data.json"), json.dumps(kept).encode())
        os.utime(os.path.join(build, "data.json"), ns=(10**18, 10**18))
        setup_py(env)
        self.assertNotEqual(times()["data.json"], 10**18)
        self.assertIsInstance(json.loads(crypto.read_file(os.path.join(build, "data.json")))["events"][0]["id"], int)
        self.assertEqual([n for n in os.listdir(build) if n.endswith(".tmp")], [])

    def test_5_setup_refuses_root_for_puid_but_allows_group_0(self):
        """(#1548) Every service runs without capabilities, so one run as root couldn't hand its work to another user
        (nginx's workers among them): setup refuses PUID 0 in plain words before it makes or writes anything. PGID 0
        with another user is fine (an install whose records are readable only through group root)."""
        data = os.path.join(TMP, "as-root-PUID", "data")
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "docker", "setup.py")],
                           env={**SETUP_ENV, "SANGUITY_DATA": data, "PUID": "0"}, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Set PUID to a user other than root", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertFalse(os.path.exists(data))
        data = os.path.join(TMP, "group-0", "data")
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "docker", "setup.py")],
                           env={**SETUP_ENV, "SANGUITY_DATA": data, "PUID": str(os.getuid() or 950), "PGID": "0"},
                           capture_output=True, text=True)
        self.assertNotIn("other than root", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(os.path.isdir(data), r.stderr)
    def test_6_only_the_first_account_made_on_the_command_line_takes_the_profiles_nobody_has(self):   # #1575
        """manage create-user --admin finishes first-time setup: the install's first account owns the profiles nobody has
        access to (the records already here), said as it's made and in each one's activity. A later admin made there
        owns none: admin gives no access to records, so a profile kept with no members is left to Profiles without an
        owner or `share`."""
        db = dbm.connect()
        try:
            kept = prof.create_profile(db, "Kept (fictional)")   # a relative's, kept with nobody on it
        finally:
            db.close()

        def create(name):
            out = io.StringIO()
            locked = []

            def hashing(pw, real=sec.hash_password):   # the slow hash, with the write lock free for the app's writers
                con = sqlite3.connect(config.DB_PATH, timeout=0, isolation_level=None)
                try:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute("ROLLBACK")
                except sqlite3.OperationalError as e:
                    locked.append(str(e))
                finally:
                    con.close()
                return real(pw)
            with contextlib.redirect_stdout(out), mock.patch.object(sec, "hash_password", hashing):
                manage.run(["create-user", name, "--admin"])
            self.assertEqual(locked, [], "the password hashed outside the transaction (#1575)")
            db = dbm.connect()
            try:
                uid = db.execute("SELECT id FROM users WHERE username=?", (name,)).fetchone()[0]
                owns = [r[0] for r in db.execute("SELECT profile_id FROM memberships WHERE user_id=? ORDER BY profile_id", (uid,))]
                log = [(e["actor"], e["detail"]) for e in activity.for_profile(db, kept, action="share")]
            finally:
                db.close()
            return out.getvalue(), owns, log

        said, owns, log = create("eve")
        self.assertEqual((owns, log), ([], []), "a second admin owns nothing it wasn't given")
        self.assertNotIn("Kept (fictional)", said)
        self.assertIn("Profiles without an owner", said, "where an admin gives such a profile an owner")
        # an install whose accounts are all gone (as one a restore brought back with nobody on its profiles): the first
        # account made here takes them, and says so
        db = dbm.connect()
        try:
            db.execute("DELETE FROM users")
            unowned = [r[0] for r in db.execute("SELECT id FROM profiles ORDER BY id")]
        finally:
            db.close()
        said, owns, log = create("first")
        self.assertEqual(owns, unowned)
        self.assertIn(kept, owns)
        self.assertIn(f"profile {kept} (Kept (fictional))", said)
        self.assertEqual(log, [(activity.COMMAND_LINE, {"username": "first", "role": "owner", "claimed": True})])


    def test_7_the_all_in_one_container_stops_without_its_data_or_key_mounted(self):   # #1539
        """docker/allinone.py, as the image starts it: before setup writes anything, it stops with a sentence naming
        what to mount when /data or the key's folder isn't a mount (a host folder or a named volume), since what it
        would keep there goes with the container at the next update; /backups and /watch not mounted is only warned
        about (backups and phone data, not the records). The image says when it's healthy (the app, nginx and the
        receiver), and the compose files' one-shot setup services, from the same image, turn that check off."""
        aio = allinone()

        def start(mounted):   # (with no mount table to read: os.path.ismount decides)
            return start_allinone(aio, mounted)

        code, said, setup = start(set())
        self.assertFalse(setup, "nothing written")
        self.assertIsInstance(code, str)
        self.assertIn("-v <folder>:/data", code)
        self.assertIn("-v <folder>:/run/secrets/sanguity", code)
        code, said, setup = start({"/data", "/backups", "/watch"})
        self.assertFalse(setup)
        self.assertIn("-v <folder>:/run/secrets/sanguity", code)
        self.assertNotIn("-v <folder>:/data", code)
        code, said, setup = start({"/run/secrets/sanguity"})
        self.assertFalse(setup)
        self.assertIn("-v <folder>:/data", code)
        self.assertNotIn("-v <folder>:/run/secrets/sanguity", code)
        # the records and the key mounted: it goes on, with a warning for each of the others
        code, said, setup = start({"/data", "/run/secrets/sanguity"})
        self.assertTrue(setup)
        self.assertEqual(code, 3, "setup's own exit")
        self.assertIn("-v <folder>:/backups", said)
        self.assertIn("-v <folder>:/watch", said)
        code, said, setup = start({"/data", "/run/secrets/sanguity", "/backups", "/watch"})
        self.assertTrue(setup)
        self.assertNotIn("<folder>", said)

        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            release = f.read().split(" AS release\n", 1)[1].split("\nFROM ", 1)[0]
        check = release.split("\nHEALTHCHECK ", 1)[1].split("\n\n", 1)[0] if "\nHEALTHCHECK " in release else ""
        for url in ("http://127.0.0.1:8000/api/healthz", "8080/healthz", "8081/healthz"):
            self.assertIn(url, check)
        for path in ("compose.release.yaml", os.path.join("deploy", "casaos", "Sanguity", "docker-compose.yml")):
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                setup = f.read().split("\n  setup:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("    healthcheck:\n      disable: true\n", setup + "\n", path)
        with open(os.path.join(ROOT, "deploy", "truenas", "sanguity", "templates", "docker-compose.yaml"), encoding="utf-8") as f:
            template = f.read()
        # owner OK 2026-12-18 (#1758): was assertIn("{% do setup.healthcheck.disable() %}"); setup is the app library's
        # one-shot helper now, which turns the health check off itself (library 2.3.23 container.py:318-320), and nothing
        # after it touches setup's health check (use_built_in() would bring the image's own back)
        self.assertIn('{% do setup.setup_as_helper(profile="") %}', template)
        self.assertNotRegex(template, r"\bsetup\.healthcheck\.")

    def test_7b_a_folder_is_mounted_when_the_mount_table_lists_it(self):   # #1539
        """A bind mount on the same device as its parent (the host folder of /run/secrets mounted too, or Docker's vfs
        driver) looks like no mount to os.path.ismount: the container's mount table, /proc/self/mountinfo, lists it,
        and that decides (its octal escapes read as the characters they stand for)."""
        aio = allinone({"SANGUITY_BACKUPS": "/my backups"})
        table = ("1 0 0:50 / / rw,relatime - overlay overlay rw\n"
                 "2 1 8:1 /srv/secrets /run/secrets rw - ext4 /dev/sda1 rw\n"
                 "3 1 8:1 /srv/secrets/sanguity /run/secrets/sanguity rw - ext4 /dev/sda1 rw\n"
                 "4 1 8:1 /srv/data /data rw - ext4 /dev/sda1 rw\n"
                 "5 1 8:1 /srv/backups /my\\040backups rw - ext4 /dev/sda1 rw\n")
        code, said, setup = start_allinone(aio, mounted=(), mountinfo=table)
        self.assertTrue(setup, code)
        self.assertNotIn("/my backups", said)
        self.assertIn("-v <folder>:/watch", said)
        # one that lists neither: stopped, whatever os.path.ismount says
        code, said, setup = start_allinone(aio, mounted={"/data", "/run/secrets/sanguity"},
                                           mountinfo="1 0 0:50 / / rw - overlay overlay rw\n4 1 8:1 /srv/data /data/sub rw - ext4 /dev/sda1 rw\n")
        self.assertFalse(setup)
        self.assertIn("-v <folder>:/data -v <folder>:/run/secrets/sanguity", code)

    def test_7c_the_all_in_one_container_allows_group_0_but_not_user_0(self):   # #1539, as setup does since #1548
        mounted = {"/data", "/run/secrets/sanguity", "/backups", "/watch"}
        code, said, setup = start_allinone(allinone({"PGID": "0"}), mounted)
        self.assertTrue(setup, code)
        code, said, setup = start_allinone(allinone({"PUID": "0"}), mounted)
        self.assertFalse(setup)
        self.assertIn("Set PUID to a user other than root", code)

    def test_7d_the_images_health_check_goes_to_its_own_services_never_through_a_proxy(self):   # #1539
        """The health check opens 127.0.0.1 directly: an HTTP_PROXY in the container's environment (the outbound
        proxy) would otherwise take the check's requests."""
        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            release = f.read().split(" AS release\n", 1)[1].split("\nFROM ", 1)[0]
        check = release.split("\nHEALTHCHECK ", 1)[1].split("\n#", 1)[0]
        self.assertIn("build_opener(u.ProxyHandler({}))", check)
        self.assertNotIn("u.urlopen(", check)

    def test_8_a_profile_name_is_kept_without_direction_controls(self):   # #1818
        """A profile's name typed with a right-to-left override (or another direction control) is kept without it, so
        it shows as typed: named at first-run setup (the records already here), made, renamed, and made on the command
        line. One only of controls is no name. Right-to-left letters themselves are kept. (Last: it starts setup again.)"""
        o = "\u202e"
        db = dbm.connect()
        try:
            db.execute("DELETE FROM users")
            if not db.execute("SELECT 1 FROM profiles").fetchone():
                prof.create_profile(db, "Kept (fictional)")
            dbm.meta_set(db, "setup_code", sec.token_hash(CODE))
        finally:
            db.close()
        sec.throttle.clear(*list(sec.throttle._fails))
        c = client()
        r = c.post("/api/setup", json={"code": CODE, "username": "rob", "password": PW, "profile_name": f"Ro{o}bin \u20661818\u2069"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        names = lambda: {p["id"]: p["name"] for p in c.get("/api/me").json()["profiles"]}   # noqa: E731
        self.assertIn("Robin 1818", names().values(), "named at setup")
        r = c.post("/api/profiles", json={"name": f"Kim{o} 1818"}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        pid = r.json()["id"]
        self.assertEqual(names()[pid], "Kim 1818")
        self.assertEqual(c.post("/api/profiles", json={"name": o + "\u200f"}, headers=H).status_code, 400, "only controls: no name")
        self.assertEqual(c.patch(f"/api/profiles/{pid}", json={"name": f"\u0643\u064a\u0645{o} 1818"}, headers=H).status_code, 200)
        self.assertEqual(names()[pid], "\u0643\u064a\u0645 1818", "renamed; right-to-left letters kept")
        self.assertEqual(c.patch(f"/api/profiles/{pid}", json={"name": "\u2067"}, headers=H).status_code, 400, "only controls: no name")
        with contextlib.redirect_stdout(io.StringIO()):
            manage.run(["create-profile", f"Lee{o} 1818", "rob"])
        self.assertIn("Lee 1818", names().values(), "made on the command line")
        # (review) no name given at setup: the records here are named after the username, without its controls
        db = dbm.connect()
        try:
            db.execute("DELETE FROM users")
            db.execute("UPDATE profiles SET name=?", (prof.DEFAULT_NAME,))   # the setup build's name: setup names them
            dbm.meta_set(db, "setup_code", sec.token_hash(CODE))
        finally:
            db.close()
        c = client()
        r = c.post("/api/setup", json={"code": CODE, "username": f"{o}2bor", "password": PW}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("2bor", names().values(), "named after the username, as typed")

    def test_9_setup_makes_the_updaters_mailbox(self):   # #1598
        """setup makes DATA_DIR/updater, the folder the app and the optional updater share: PUID's, chmod 700, put right
        again at each start. A link or a file at that name is left as it is (never followed), and setup says so."""
        import stat
        p = os.path.join(DATA, "updater")
        setup_py()
        st = os.lstat(p)
        self.assertTrue(stat.S_ISDIR(st.st_mode), "a folder, not a link")
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o700)
        self.assertEqual(st.st_uid, os.getuid())
        os.chmod(p, 0o755)
        setup_py()
        self.assertEqual(stat.S_IMODE(os.lstat(p).st_mode), 0o700, "put right again at the next start")
        os.rmdir(p)
        elsewhere = os.path.join(TMP, "elsewhere-1598")
        os.mkdir(elsewhere)
        os.chmod(elsewhere, 0o755)
        os.symlink(elsewhere, p)
        said = setup_py()
        self.assertTrue(os.path.islink(p), "the link is left as it is")
        self.assertEqual(stat.S_IMODE(os.stat(elsewhere).st_mode), 0o755, "what it points at is never changed")
        self.assertIn("DATA_DIR/updater isn't a folder", said)
        os.remove(p)
        with open(p, "w") as f:
            f.write("not a folder")
        said = setup_py()
        self.assertTrue(os.path.isfile(p) and not os.path.islink(p), "the file is left as it is")
        with open(p) as f:
            self.assertEqual(f.read(), "not a folder")
        self.assertIn("DATA_DIR/updater isn't a folder", said)
        os.remove(p)
        setup_py()
        self.assertEqual(stat.S_IMODE(os.lstat(p).st_mode), 0o700, "made again")


    def hard_install(self, name, sources=False):
        """A fresh install's folders of its own (data, watch, config), set up once; returns (env, data, watch, conf)."""
        top = os.path.join(TMP, name)
        conf = os.path.join(top, "config")
        os.makedirs(conf)
        env = {"SANGUITY_DATA": os.path.join(top, "data"), "SANGUITY_WATCH": os.path.join(top, "watch"), "SANGUITY_CONFIG": conf,
               "SANGUITY_RECORDS": os.path.join(ROOT, "tests", "fixtures", "build")}
        if sources:
            shutil.copy(os.path.join(ROOT, "tests", "fixtures", "build", "sources.json"), conf)
        setup_py(env)
        return env, env["SANGUITY_DATA"], env["SANGUITY_WATCH"], conf

    def setup_raw(self, env):
        return subprocess.run([sys.executable, "-I", os.path.join(ROOT, "docker", "setup.py")], env={**SETUP_ENV, **env},
                               capture_output=True, text=True)

    def test_10_a_link_in_the_data_or_watch_folder_is_never_followed(self):
        """A link where one of the install's folders belongs stops setup, in words, before it changes anything there; a link among the build's files is left as it is, and what it points at
        is neither read into the build, handed over nor written."""
        env, data, watch, conf = self.hard_install("links-1", sources=True)
        other = os.path.join(TMP, "links-1-other")
        os.mkdir(other)
        secret = os.path.join(other, "secret.txt")
        with open(secret, "w") as f:
            f.write("plain words")
        build = os.path.join(data, "build")
        # a file link in the build: not sealed through, still a link
        os.symlink(secret, os.path.join(build, "leak.json"))
        # data.json.tmp as a link: the build's output is not written through it
        os.symlink(secret, os.path.join(build, "data.json.tmp"))
        r = self.setup_raw(env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.islink(os.path.join(build, "leak.json")), "a link in the build is left as it is")
        with open(secret) as f:
            self.assertEqual(f.read(), "plain words", "what a link points at is never written")
        self.assertFalse(os.path.lexists(os.path.join(build, "data.json.tmp")))
        # a folder of the install that is a link: refused in words, nothing changed behind it
        for rel, base in (("build", data), ("web", data), ("public", watch), ("keys", watch)):
            path = os.path.join(base, rel)
            shutil.rmtree(path)
            os.symlink(other, path)
            before = sorted(os.listdir(other))
            r = self.setup_raw(env)
            self.assertNotEqual(r.returncode, 0, rel)
            self.assertIn("is a link or a file where a folder belongs", r.stdout + r.stderr, rel)
            self.assertIn(path, r.stdout + r.stderr)
            self.assertIn(f"mount that disk's folder at {path} in the compose file", r.stdout + r.stderr, rel)
            self.assertEqual(sorted(os.listdir(other)), before, f"{rel}: nothing written behind the link")
            os.remove(path)
            setup_py(env)

    def test_11_the_demo_build_and_the_files_beside_it_are_put_in_by_name_never_through_a_link(self):
        """The demo regenerated at each start (an install from before #1101) is made apart and put into the build file by
        file; a link among its files is replaced by the new file, and what it pointed at is not written."""
        env = {"SANGUITY_DATA": os.path.join(TMP, "links-2", "data"), "SANGUITY_WATCH": os.path.join(TMP, "links-2", "watch")}
        build = os.path.join(env["SANGUITY_DATA"], "build")
        subprocess.run([sys.executable, "-I", demo.GENERATOR, build, "--end", "2026-01-15",
                        "--watch", os.path.join(TMP, "links-2", "watch", "public")], check=True, stdout=subprocess.DEVNULL)
        other = os.path.join(TMP, "links-2-other")
        os.mkdir(other)
        victim = os.path.join(other, "victim.pdf")
        with open(victim, "w") as f:
            f.write("not to be written")
        os.symlink(victim, os.path.join(build, "files", "demo-report.pdf.tmp"))
        os.remove(os.path.join(build, "files", "demo-report.pdf"))
        os.symlink(victim, os.path.join(build, "files", "demo-report.pdf"))
        os.symlink(victim, os.path.join(TMP, "links-2", "watch", "public", "daily.json.1"))
        setup_py(env)
        with open(victim) as f:
            self.assertEqual(f.read(), "not to be written")
        self.assertFalse(os.path.islink(os.path.join(build, "files", "demo-report.pdf")), "replaced, not written through")

    def test_12_the_all_in_one_containers_nginx_folder_is_made_again_when_a_link_is_there(self):   # (M5)
        aio = allinone()
        other = os.path.join(TMP, "nginx-other")
        os.mkdir(other)
        with open(os.path.join(other, "kept"), "w") as f:
            f.write("x")
        folder = os.path.join(TMP, "nginx-tmp")
        os.symlink(other, folder)
        aio.NGINX_TMP = folder
        aio.UID, aio.GID = os.getuid(), os.getgid()
        asked = []
        real = os.chown

        def chown(path, uid, gid, **kw):   # weakened: records what it was asked, then does it (the same user's own ids)
            asked.append((path, kw))
            return real(path, uid, gid, **kw)
        aio.nginx_folder()
        self.assertTrue(os.path.isdir(folder) and not os.path.islink(folder), "a folder of its own again")
        self.assertEqual(os.listdir(other), ["kept"], "what the link pointed at is untouched")
        os.symlink(other, os.path.join(folder, "inner"))
        with mock.patch("os.chown", chown):
            aio.nginx_folder()
        self.assertTrue(asked and all(kw.get("follow_symlinks") is False for _p, kw in asked), asked)
        self.assertTrue(os.path.islink(os.path.join(folder, "inner")))


    def test_14_an_empty_key_file_that_is_a_link_is_left_as_it_is(self):   # (#1523) an empty one gets a key only in its own place
        folder = tempfile.mkdtemp(dir=TMP)
        key, target = os.path.join(folder, "data_key"), os.path.join(folder, "elsewhere")
        os.symlink(target, key)
        handed = []
        self.assertFalse(crypto.make_key_file(key, handed.append), "a link to nothing")
        self.assertFalse(os.path.exists(target), "nothing made at its end")
        open(target, "w").close()
        os.chmod(target, 0o644)
        self.assertFalse(crypto.make_key_file(key, handed.append), "a link to an empty file")
        self.assertEqual((os.path.getsize(target), os.stat(target).st_mode & 0o777, handed), (0, 0o644, []))
        os.unlink(key)
        os.rename(target, key)
        self.assertTrue(crypto.make_key_file(key, handed.append), "an empty file of its own still gets its key")
        self.assertEqual((os.stat(key).st_mode & 0o777, handed), (0o600, [key]))

    def test_13_a_new_key_is_written_under_a_fresh_name_not_through_a_link_left_in_the_key_folder(self):
        from server import crypto
        folder = os.path.join(TMP, "keys-13")
        os.mkdir(folder)
        key = os.path.join(folder, "data_key")
        crypto.make_key_file(key)
        target = os.path.join(folder, "elsewhere")
        with open(target, "w") as f:
            f.write("not to be written")
        os.symlink(target, key + ".tmp")
        crypto.add_key(key)
        with open(target) as f:
            self.assertEqual(f.read(), "not to be written")
        with open(key) as f:
            self.assertEqual(len([l for l in f.read().splitlines() if l and not l.startswith("#")]), 2)

    def test_9_the_first_account_signs_in_by_its_name_as_typed(self):
        """Its name typed with a joiner, as ordinary Persian spelling has: signed out, the same name and password sign
        in again. (It starts setup again.)"""
        name, db = "علی\u200cرضا", dbm.connect()
        try:
            db.execute("DELETE FROM users")
            dbm.meta_set(db, "setup_code", sec.token_hash(CODE))
        finally:
            db.close()
        sec.throttle.clear(*list(sec.throttle._fails))
        c = client()
        self.assertEqual(c.post("/api/setup", json={"code": CODE, "username": name, "password": PW}, headers=H).status_code, 200)
        self.assertEqual(c.post("/api/logout", headers=H).status_code, 200)
        r = c.post("/api/login", json={"username": name, "password": PW}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
