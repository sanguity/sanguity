#!/usr/bin/env python3
"""One-click update, the app side (#1598; server/updater.py, docs/superpowers/specs/2026-12-11-updater-design.md §5):
step UPD (update_runs, and backup_runs taking origin 'update'); the mailbox the app shares with the updater, read and
written under strict rules; the freeze, which holds every write while an update backs up and applies; what one-click
update can do now and why not; Update now and Cancel; the backup before updating, checked and handed over; finishing a
run at start-up and on each poll; a silent updater's timeout; every background writer pausing; and
`restore --rollback`. Every case runs against mailbox files written by hand: no Docker, no network (tests/netguard.py),
no release and no updater. A release install is faked: SANGUITY_IMAGE_VERSION=9.0.0, SANGUITY_DEPLOYMENT=release, and
meta updates.latest set directly. Fictional data only.

  python3 tests/test_updater.py
"""
import contextlib, inspect, io, json, logging, os, re, shutil, sqlite3, stat, sys, tarfile, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-updater-test-")
DATA = os.path.join(TMP, "data")
os.environ.update(SANGUITY_DATA=DATA, SANGUITY_BACKUPS=os.path.join(TMP, "backups"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"),
                  SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_IMAGE_VERSION="9.0.0", SANGUITY_DEPLOYMENT="release", SANGUITY_SERVE_STATIC="1")
for d in ("records", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, activity, atrest, config, crypto, db as dbm, main, profiles as prof, settings   # noqa: E402
from tests import netguard   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
logging.getLogger("sanguity.updater").setLevel(logging.CRITICAL)   # refusals are expected here (assertLogs reads them)
H = {"X-Sanguity": "1"}
A = "sha256:" + "a" * 64
U = "sha256:" + "b" * 64
PW = {"ada": "a fictional admin's long passphrase", "olive": "harbour lantern pebble crow",
      "eddie": "seventeen quiet orange kites", "vera": "maple tunnel brisk saddle", "stan": "willow kettle amber stone"}
STATES = ("requested", "preparing", "backing_up", "applying", "rolling_back", "done", "rolled_back", "failed", "cancelled",
          "stuck")
UID, PID, C = {}, [None], {}
R = "1b4e28ba-2fa1-4d3b-a3f5-ef19b5a7633b"   # a run's id, as uuid4 gives them
R2 = "6fa459ea-ee8a-4ca4-894e-db77e160355e"


def client():
    return TestClient(main.app, base_url="http://testserver")


def setUpModule():
    netguard.install()
    dbm.init()   # the app's start-up, without its background threads: each test drives what it needs
    db = dbm.connect()
    try:
        atrest.check_key(db)
        atrest.load_pepper(db)
        for n, pw in PW.items():
            UID[n] = accounts.create(db, n, password=pw, is_admin=(n == "ada"))[0]
        PID[0] = prof.create_profile(db, "Olive (fictional)", owner_id=UID["olive"])
        for who, role in (("eddie", "editor"), ("vera", "viewer")):
            db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[who], PID[0], role))
    finally:
        db.close()
    for n in PW:
        c = client()
        r = c.post("/api/login", json={"username": n, "password": PW[n]}, headers=H)
        assert r.status_code == 200, r.text
        C[n] = c
    db = dbm.connect()   # the admin's own second factor, after signing in (main.admin needs one with several accounts)
    db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc("JBSWY3DPEHPK3PXP"), UID["ada"]))
    db.close()


def tearDownModule():
    netguard.uninstall()
    shutil.rmtree(TMP, ignore_errors=True)
    netguard.check()


def box(*names):
    return os.path.join(DATA, "updater", *names)


def mailbox():
    """The updater's folder, as slice 3's setup makes it: the app's user's, nobody else's to write."""
    os.makedirs(box(), mode=0o700, exist_ok=True)
    os.chmod(box(), 0o700)


def put(name, doc):
    """A mailbox file written by hand, as the updater (or the app) leaves it."""
    mailbox()
    with open(box(name), "w") as f:
        f.write(doc if isinstance(doc, str) else json.dumps(doc))
    os.chmod(box(name), 0o600)


def read(name):
    with open(box(name)) as f:
        return json.load(f)


def heartbeat(ready=True, at=None, why_not=None):
    doc = {"protocol": 1, "updater": "9.0.0", "at": dbm.now() if at is None else at, "project": "/srv/sanguity (fictional)",
           "ready": ready, "why_not": why_not}
    put("heartbeat.json", doc)
    return doc


def status(run, state, at=None, **kw):
    doc = {"protocol": 1, "id": run, "state": state, "at": dbm.now() if at is None else at, **kw}
    put("status.json", doc)
    return doc


def found(db, latest="9.0.1", digests=True):
    """What updates.check keeps when GitHub's latest release is `latest`, with its image digests (or without)."""
    from server import updates
    kept = {"checked": dbm.now(), "latest": latest, "url": updates.RELEASES_PAGE + "tag/v" + latest, "notes": None}
    if digests:
        kept["digests"] = {"app": A, "updater": U}
    dbm.meta_set(db, updates.META, json.dumps(kept))


def install(db, key, value):
    """An install setting saved in the app (None: back to its default), as Settings → Install saves it."""
    if value is None:
        settings.clear(db, [key], "install")
    else:
        settings.put(db, key, value, scope="install")


def row(db, state, run=R, created=None, **kw):
    """An update_runs row from 9.0.0 to 9.0.1, asked for by ada."""
    cols = {"run": run, "from_version": "9.0.0", "to_version": "9.0.1", "state": state, "created_by": UID["ada"],
            "created_name": "ada", "created": dbm.now() if created is None else created, **kw}
    db.execute(f"INSERT INTO update_runs({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", tuple(cols.values()))
    return db.execute("SELECT * FROM update_runs WHERE run=?", (run,)).fetchone()


def ready(db):
    """Everything one-click update needs: the check on, a newer release found with its digests, a fresh heartbeat
    saying ready, outside connections as by default."""
    install(db, "updates.check", True)
    install(db, "outside.none", None)
    found(db)
    return heartbeat()


def reset():
    """No run, no freeze, an empty mailbox (the folder as setup makes it)."""
    from server import updater
    if hasattr(updater, "thaw"):
        db = dbm.connect()
        try:
            updater.thaw(db)
            db.execute("DELETE FROM update_runs")
            db.execute("DELETE FROM backup_runs")
            db.execute("DELETE FROM activity WHERE action LIKE 'update.%' OR action LIKE 'backup.%' OR action='outside'")
            db.execute("DELETE FROM outside_contacts")
        finally:
            db.close()
    getattr(updater, "_work", {}).clear()
    getattr(updater, "_started_once", set()).clear()
    getattr(updater, "_cant_said", {}).clear()
    if hasattr(updater, "_pruned"):
        updater._pruned[0] = 2 ** 40   # (pruned now: Finish.test_run_files_go_a_week_on asks for it)
    if os.path.lexists(box()) and (os.path.islink(box()) or not os.path.isdir(box())):
        os.remove(box())
    if os.path.isdir(box()):
        os.chmod(box(), 0o700)
        shutil.rmtree(box())
    mailbox()
    db = dbm.connect()
    try:
        install(db, "updates.check", None)
        install(db, "outside.none", None)
        dbm.meta_set(db, "updates.latest", None)
        dbm.meta_set(db, "update.dismissed", None)
    finally:
        db.close()


def upd_step():
    """Step UPD's index in dbm.SCHEMA, found by its SQL (its position is the next free one when it lands)."""
    return next(i for i, sql in enumerate(dbm.SCHEMA) if "CREATE TABLE update_runs" in sql)


# ---------------------------------------------------------------- step UPD

class Schema(unittest.TestCase):
    def test_update_runs_takes_each_state_and_no_other(self):
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(db.execute, "DELETE FROM update_runs")
        ins = "INSERT INTO update_runs(run, from_version, to_version, state, created_name, created) VALUES(?, '9.0.0', '9.0.1', ?, ?, 1)"
        for s in STATES:
            db.execute(ins, (f"r-{s}", s, "ada"))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0], 10)
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-paused", "paused", "ada"))
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-done", "done", "ada"))   # a run named twice
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute(ins, ("r-nameless", "done", None))

    def test_backup_runs_keeps_every_row_and_takes_update(self):
        d = tempfile.mkdtemp(prefix="sanguity-upd-schema-", dir=TMP)
        con = sqlite3.connect(os.path.join(d, "short.db"), isolation_level=None)
        self.addCleanup(con.close)
        for v, sql in enumerate(dbm.SCHEMA[:upd_step()], 1):   # one step short of UPD
            con.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
        con.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ada', 'x', 1)")
        cols = ("id, kind, origin, state, file, size, stage, done, total, ok, message, result, created_by, created_name, "
                "created, started, finished")
        rows = [(7, "backup", "manual", "done", "sanguity-backup-20261218-031500.tar.gz", 10, "archiving", 1, 2, None,
                 "fictional message", '{"removed": []}', 3, "ada", 100, 101, 102),
                (9, "check", "schedule", "failed", "sanguity-backup-20261218-031500.tar.gz", 11, "checking", 3, 4, 0,
                 "fictional problem", '{"ok": false}', None, "scheduled backup", 200, 201, 202)]
        for r in rows:
            con.execute(f"INSERT INTO backup_runs({cols}) VALUES({', '.join('?' * 17)})", r)
        before = con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall()
        dbm.upgrade(con)
        self.assertEqual(con.execute("SELECT * FROM backup_runs ORDER BY id").fetchall(), before)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        con.execute("INSERT INTO backup_runs(kind, origin, state, created_name, created) VALUES('backup', 'update', 'queued', 'updater', 1)")
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("INSERT INTO backup_runs(kind, origin, state, created_name, created) VALUES('backup', 'other', 'queued', 'x', 1)")
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])


# ---------------------------------------------------------------- the mailbox

class Mailbox(unittest.TestCase):
    def setUp(self):
        reset()

    def test_reads_a_hand_written_heartbeat(self):
        from server import updater
        doc = heartbeat()
        self.assertEqual(updater._read(updater.HEARTBEAT), doc)
        text = json.dumps(doc)
        put("heartbeat.json", text + " " * (16384 - len(text)))
        self.assertEqual(os.path.getsize(box("heartbeat.json")), 16384)
        self.assertEqual(updater._read(updater.HEARTBEAT), doc, "16 KB exactly: read")
        put("heartbeat.json", text + " " * (16385 - len(text)))
        self.assertIsNone(updater._read(updater.HEARTBEAT), "a byte more: refused")

    def test_refuses_odd_files(self):
        from server import updater
        good = heartbeat()
        put("good.json", good)
        odd = {"a link": lambda: os.symlink(box("good.json"), box("heartbeat.json")),
               "a folder": lambda: os.mkdir(box("heartbeat.json")),
               "a FIFO": lambda: os.mkfifo(box("heartbeat.json"), 0o600),
               "not JSON": lambda: put("heartbeat.json", "{not json"),
               "a list": lambda: put("heartbeat.json", "[]"),
               "an unknown key": lambda: put("heartbeat.json", {**good, "x": 1}),
               "ready missing": lambda: put("heartbeat.json", {k: v for k, v in good.items() if k != "ready"}),
               "at a bool": lambda: put("heartbeat.json", {**good, "at": True}),
               "at text": lambda: put("heartbeat.json", {**good, "at": "1"}),
               "another protocol": lambda: put("heartbeat.json", {**good, "protocol": 2}),
               "an odd version": lambda: put("heartbeat.json", {**good, "updater": "9.0.0;rm"}),
               "deep nesting": lambda: put("heartbeat.json", "[" * 5000 + "]" * 5000)}
        for what, make in odd.items():
            with self.subTest(what):
                p = box("heartbeat.json")
                if os.path.isdir(p) and not os.path.islink(p):
                    os.rmdir(p)
                elif os.path.lexists(p):
                    os.remove(p)
                make()
                self.assertIsNone(updater._read(updater.HEARTBEAT))

    def test_refuses_an_unsafe_folder(self):
        from server import updater
        doc = {"protocol": 1, "id": R, "to": "9.0.1", "digest": A, "updater_digest": U, "at": 1}

        def unsafe(what):
            self.assertIsNone(updater._read(updater.HEARTBEAT), what)
            with self.assertRaises(OSError, msg=what):
                updater._write(updater.REQUEST, doc)
            self.assertFalse(os.path.exists(box("request.json")), what)
        shutil.rmtree(box())
        self.assertIsNone(updater._read(updater.HEARTBEAT), "no folder")
        with self.assertRaises(OSError):
            updater._write(updater.REQUEST, doc)
        heartbeat()
        for mode in (0o770, 0o702):
            os.chmod(box(), mode)
            unsafe(oct(mode))
            os.chmod(box(), 0o700)
        real = os.path.join(TMP, "real-updater-folder")
        os.makedirs(real, mode=0o700, exist_ok=True)
        shutil.rmtree(box())
        os.symlink(real, box())
        self.addCleanup(shutil.rmtree, real, True)
        with open(os.path.join(real, "heartbeat.json"), "w") as f:
            json.dump({"protocol": 1, "updater": "9.0.0", "at": dbm.now(), "project": "x", "ready": True, "why_not": None}, f)
        self.assertIsNone(updater._read(updater.HEARTBEAT), "a link to a good folder")
        with self.assertRaises(OSError):
            updater._write(updater.REQUEST, doc)
        self.assertFalse(os.path.exists(os.path.join(real, "request.json")))

    def test_refuses_a_file_of_another_owner(self):
        from server import updater
        heartbeat()
        # weakened: a file's owner can't be changed without root; the app's own uid made another
        with mock.patch.object(updater.os, "geteuid", return_value=os.geteuid() + 1):
            self.assertIsNone(updater._folder_ok(), "the folder another user's")
            self.assertIsNone(updater._read(updater.HEARTBEAT))
            # weakened: the folder's check set apart, to reach the file's own
            with mock.patch.object(updater, "_folder_ok", return_value=box()), \
                    self.assertLogs("sanguity.updater", "WARNING") as said:
                self.assertIsNone(updater._read(updater.HEARTBEAT), "the file another user's")
        self.assertIn("another owner", "\n".join(said.output))
        self.assertIsNotNone(updater._read(updater.HEARTBEAT), "as it is: read")

    def test_writes_atomically_and_privately(self):
        from server import updater
        doc = {"protocol": 1, "id": R, "to": "9.0.1", "digest": A, "updater_digest": U, "at": 5}
        updater._write(updater.REQUEST, doc)
        self.assertEqual(read("request.json"), doc)
        self.assertEqual(stat.S_IMODE(os.stat(box("request.json")).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(box()) if n.endswith(".tmp")], [])
        # weakened: a disk error, without a failing disk
        with mock.patch.object(updater.os, "fsync", side_effect=OSError(5, "fictional I/O error")):
            with self.assertRaises(OSError):
                updater._write(updater.REQUEST, {**doc, "at": 6})
        self.assertEqual(read("request.json"), doc, "the earlier one as it was")
        self.assertEqual(sorted(os.listdir(box())), ["request.json"], "nothing left")

    def test_a_planted_link_is_replaced_never_followed(self):
        from server import updater
        target = os.path.join(TMP, "target")
        with open(target, "w") as f:
            f.write("keep")
        self.addCleanup(os.remove, target)
        os.symlink(target, box("request.json"))
        updater._write(updater.REQUEST, {"protocol": 1, "id": R, "to": "9.0.1", "digest": A, "updater_digest": U, "at": 5})
        self.assertTrue(stat.S_ISREG(os.lstat(box("request.json")).st_mode))
        with open(target) as f:
            self.assertEqual(f.read(), "keep")

    def test_withdraw_and_taken(self):
        from server import updater
        handed = {"protocol": 1, "id": R, "name": "sanguity-backup-20261218-031500.tar.gz", "schema": 69, "ok": True, "at": 5}
        put("backup.json", handed)
        self.assertEqual(updater._withdraw(R), "withdrawn")
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertFalse(os.path.exists(box("backup.json")))
        os.remove(box("withdrawn.json"))
        put("taken.json", handed)
        self.assertEqual(updater._withdraw(R), "taken")
        os.remove(box("taken.json"))
        put("backup.json", {**handed, "id": R2})
        self.assertEqual(updater._withdraw(R), "none")
        self.assertTrue(os.path.exists(box("backup.json")), "another run's: left")

    def test_never_logs_what_a_file_holds(self):
        from server import updater
        status(R, "preparing", x="SECRET=fictional-1598")
        with self.assertLogs("sanguity.updater") as said:
            self.assertIsNone(updater._read(updater.STATUS))
        text = "\n".join(said.output)
        self.assertIn("status.json", text)
        self.assertIn("unknown keys", text)
        self.assertNotIn("fictional-1598", text)

    def test_clean(self):
        from server import updater
        self.assertEqual(updater.clean("Line one\nAPI_TOKEN=fictional\n  export X=1\nok\u202e", 2000), "Line one\nok")
        self.assertEqual(len(updater.clean("x" * 3000, 2000)), 2000)
        self.assertIsNone(updater.clean(None, 10))


# ---------------------------------------------------------------- the freeze

SAID = "Sanguity is updating to 9.0.1. Try again in a few minutes."


class Freeze(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)

    def freeze(self):
        from server import updater
        db = dbm.connect()
        try:
            updater.freeze(db, run=R, to="9.0.1")
        finally:
            db.close()

    def thaw(self):
        from server import updater
        db = dbm.connect()
        try:
            updater.thaw(db)
        finally:
            db.close()

    def test_mode_of_after_the_mark_and_demo(self):
        from server import route_policy as rp
        self.assertIsNone(rp.mode_of({"type": "http"}))
        self.freeze()
        self.assertEqual(rp.mode_of({"type": "http"}), "updating")
        self.assertEqual(rp.mode_of({"type": "http", rp.LISTENER: "sharing"}), "sharing", "the listener's mark wins")
        # weakened: config.DEMO is the switch, read at call time
        with mock.patch.object(config, "DEMO", True):
            self.assertEqual(rp.mode_of({"type": "http"}), "demo")
        self.thaw()
        self.assertIsNone(rp.mode_of({"type": "http"}))

    def test_every_write_waits_and_reads_go_on(self):
        from server import route_policy as rp
        self.freeze()
        ada, n = C["ada"], 0
        for m, t in sorted(rp.api_pairs(main.app)):
            if m in ("GET", "HEAD") or (m, t) in rp.UPDATING:
                continue
            r = ada.request(m, re.sub(r"{[^}]+}", "1", t), headers=H)
            self.assertEqual(r.status_code, 503, f"{m} {t}: {r.text[:200]}")
            self.assertEqual(r.headers.get("retry-after"), "60", t)
            self.assertEqual(r.json(), {"detail": SAID, "code": "updating"}, t)
            n += 1
        self.assertGreater(n, 100)
        for path in ("/api/me", "/api/healthz", "/api/settings/install/instance", "/"):
            self.assertIn(ada.get(path).status_code, (200, 204), path)
        r = client().post("/api/login", json={"username": "ada", "password": PW["ada"]}, headers=H)
        self.assertEqual((r.status_code, r.json()["code"]), (503, "updating"), "signing in waits: it writes a session")

    def test_the_freeze_lets_through_signing_out_and_proving_its_you(self):
        from server import route_policy as rp
        for path in ("/api/logout", "/api/me/reauth", "/api/me/reauth/passkey/options", "/api/me/reauth/passkey"):
            self.assertIs(rp.verdict("updating", "POST", path), rp.ALLOW, path)
        self.freeze()
        r = C["vera"].post("/api/me/reauth", json={"password": "not vera's (fictional)"}, headers=H)
        self.assertNotEqual(r.status_code, 503, r.text)
        self.assertNotEqual(r.json().get("code"), "updating")
        self.assertEqual(rp.unclassified("updating", main.app)[1], set(), "UPDATING names only the app's routes")

    def test_a_write_in_flight_is_waited_for(self):
        from server import updater
        self.assertTrue(updater.admit())
        self.freeze()
        self.assertEqual(updater.busy(), ["a change being saved"])
        self.assertFalse(updater.admit())
        self.assertTrue(updater.admit(exempt=True))
        updater.release()
        updater.release()
        self.assertEqual(updater.busy(), [])

    def test_pauses_and_hold(self):
        from server import updater
        seen = []

        @updater.pauses("a test turn", skipped=0)
        def turn():
            seen.append(updater.busy())
            return 1
        self.assertEqual(turn._pauses, "a test turn")
        self.freeze()
        self.assertEqual(turn(), 0)
        self.assertEqual(seen, [], "skipped while frozen")
        self.thaw()
        self.assertEqual(turn(), 1)
        self.assertEqual(seen, [["a test turn"]], "counted while it runs")
        self.assertEqual(updater.busy(), [])

        self.freeze()
        passed = threading.Event()

        def worker():
            with updater.hold("a test"):
                passed.set()
        t = threading.Thread(target=worker, daemon=True)
        t.start()
        self.assertFalse(passed.wait(0.3), "held while frozen")
        self.thaw()
        self.assertTrue(passed.wait(2), "goes on once thawed")
        t.join(2)
        self.assertEqual(updater.busy(), [])

    def test_an_exception_still_releases(self):
        from server import updater
        c = TestClient(main.app, base_url="http://testserver", raise_server_exceptions=False)
        # weakened: a route that fails, without breaking one
        with mock.patch.object(main, "_session", side_effect=RuntimeError("fictional failure")):
            r = c.post("/api/me/password", json={"current": "x", "new": "y"}, headers=H)
        self.assertEqual(r.status_code, 500)
        self.assertEqual(updater.busy(), [], "a write that raised isn't counted any more")

    def test_the_freeze_is_kept_in_meta(self):
        self.freeze()
        db = dbm.connect()
        self.addCleanup(db.close)
        kept = json.loads(dbm.meta_get(db, "update.freeze"))
        self.assertEqual(set(kept), {"run", "at"})
        self.assertEqual(kept["run"], R)
        self.assertIs(type(kept["at"]), int)
        self.thaw()
        self.assertIsNone(dbm.meta_get(db, "update.freeze"))


# ---------------------------------------------------------------- what one-click update can do now

WHY = {1: "One-click update is only for servers installed with the release's compose file: update this one by its steps.",
       2: "Checking for new versions is off: turn it on first.",
       3: "There's no newer release to update to.",
       4: "Sanguity {latest} isn't a full release (a number like 1.2.3), so it can't be installed with one click.",
       5: "Sanguity {latest}'s release doesn't list its image digests, so it can't be installed with one click.",
       7: "The updater's folder isn't as setup makes it (a folder of Sanguity's own that nobody else can write), so "
          "Sanguity doesn't read it.",
       8: "No updater is answering.",
       9: "The updater hasn't answered for over 3 minutes.",
       10: "The updater isn't ready.",
       11: "That isn't the newer release found ({latest}).",
       12: "A backup or a check is running already. Wait for it to finish, then try again.",
       13: "An import is running. Wait for it to finish, then try again.",
       14: "An update is already under way.",
       15: "Couldn't hand the request to the updater: its folder can't be written. Nothing was changed.",
       16: "The demo can't be updated."}
HAND_EDITED = "The compose file was changed by hand, so updates are made by the steps below."


class OneClick(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_each_case(self):
        from server import outside, updater
        db = self.db
        hb = ready(db)
        got = updater.oneclick(db)
        self.assertEqual((got["available"], got["why_not"]), (True, None))
        self.assertEqual(got["updater"], {"version": "9.0.0", "seen": hb["at"], "ready": True, "fresh": True})   # owner OK 2026-12-19

        def case(what, available, why, setup, undo=None):
            with self.subTest(what):
                with contextlib.ExitStack() as stack:
                    setup(stack)
                    got = updater.oneclick(db)
                    self.assertEqual((got["available"], got["why_not"]), (available, why))
                if undo:
                    undo()
                ready(db)
                return got
        # weakened: the deployment is the environment's
        case("a checkout", False, WHY[1], lambda st: st.enter_context(mock.patch.dict(os.environ, SANGUITY_DEPLOYMENT="compose")))
        case("the check off", False, WHY[2], lambda st: install(db, "updates.check", False))
        case("no newer release", False, None, lambda st: found(db, "9.0.0"))
        case("not a full release", False, WHY[4].format(latest="9.1"), lambda st: found(db, "9.1"))
        case("no digests", False, WHY[5].format(latest="9.0.1"), lambda st: found(db, digests=False))
        refusal = [None]

        def none_on(st):
            install(db, "outside.none", True)
            refusal[0] = outside.refusal(updater.PURPOSE, updater.REGISTRY)
        got = case("no outside connections", False, mock.ANY, none_on)
        self.assertIn("ghcr.io", refusal[0])
        install(db, "outside.none", True)
        self.assertEqual(updater.oneclick(db)["why_not"], refusal[0])
        install(db, "outside.none", None)
        case("the folder not as setup makes it", False, WHY[7], lambda st: os.chmod(box(), 0o770), lambda: os.chmod(box(), 0o700))
        got = case("no heartbeat", False, WHY[8], lambda st: os.remove(box("heartbeat.json")))
        shutil.rmtree(box())
        self.assertEqual(updater.oneclick(db)["why_not"], WHY[8], "no folder: no updater")
        self.assertIsNone(updater.oneclick(db)["updater"])
        mailbox()
        heartbeat()
        old = dbm.now() - 181
        got = case("a stale heartbeat", False, WHY[9], lambda st: heartbeat(at=old))
        heartbeat(at=old)
        self.assertEqual(updater.oneclick(db)["updater"], {"version": "9.0.0", "seen": old, "ready": False, "fresh": False})   # owner OK 2026-12-19
        heartbeat(ready=False, why_not=HAND_EDITED)
        self.assertEqual(updater.oneclick(db)["updater"]["ready"], False)
        self.assertEqual(updater.oneclick(db)["updater"]["fresh"], True)
        heartbeat()
        case("not ready, saying why", False, HAND_EDITED, lambda st: heartbeat(ready=False, why_not=HAND_EDITED))
        case("not ready, saying nothing", False, WHY[10], lambda st: heartbeat(ready=False))
        case("not ready, saying an environment line", False, "Can't write .env.",
             lambda st: heartbeat(ready=False, why_not="Can't write .env.\nPASSWORD=fictional-1598"))
        got = case("a run under way", False, None, lambda st: row(db, "requested"),
                   lambda: db.execute("DELETE FROM update_runs"))
        self.assertEqual(got["run"]["state"], "requested")

    def test_shapes(self):
        from server import updater
        db = self.db
        ready(db)
        got = updater.oneclick(db)
        self.assertEqual(set(got), {"available", "why_not", "updater", "run", "freeze"})
        self.assertIsNone(got["run"])
        self.assertIsNone(got["freeze"])
        for i, st in enumerate(STATES):
            row(db, st, run=f"r-{st}", created=i + 1)
            run = updater.oneclick(db)["run"]
            self.assertEqual(set(run), {"run", "from", "to", "state", "stage", "backup", "message", "by", "created",
                                        "finished", "cancel"})
            self.assertEqual((run["run"], run["from"], run["to"], run["by"]), (f"r-{st}", "9.0.0", "9.0.1", "ada"))
            self.assertIs(run["cancel"], st in ("requested", "preparing", "backing_up"), st)
            db.execute("DELETE FROM update_runs")


# ---------------------------------------------------------------- Update now

ADA_IP = "203.0.113.9"


def ada():
    return {"id": UID["ada"], "username": "ada"}


class Spy:
    """confirm: the fresh check apply and cancel ask for after their own checks."""
    def __init__(self):
        self.calls = 0

    def __call__(self):
        self.calls += 1


class Apply(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_one_at_a_time_never_taken_twice(self):   # (review M1)
        """step, apply and cancel share one lock that nothing takes twice: a re-entry (_fail calling step, say) hangs
        in a test, rather than running a step inside a step."""
        from server import updater
        with updater._steps:
            self.assertFalse(updater._steps.acquire(blocking=False), "not re-entrant")

    def test_refusals_write_no_request(self):
        from server import backup_jobs, outside, updater, uploads
        db = self.db

        def importing(st):
            up = uploads.create(db, PID[0], UID["olive"])
            db.execute("INSERT INTO jobs(profile_id, upload_id, created_by, state, created) VALUES(?, ?, ?, 'running', 1)",
                       (PID[0], up, UID["olive"]))
            st.callback(db.execute, "DELETE FROM jobs")
            st.callback(db.execute, "DELETE FROM uploads")
        cases = [
            # weakened: the deployment is the environment's
            ("not a release install", 409, WHY[1], lambda st: st.enter_context(mock.patch.dict(os.environ, SANGUITY_DEPLOYMENT="compose"))),
            ("the check off", 409, WHY[2], lambda st: install(db, "updates.check", False)),
            ("no newer release", 409, WHY[3], lambda st: found(db, "9.0.0")),
            ("another version", 400, WHY[11].format(latest="9.0.1"), "9.0.2"),
            ("no digests", 409, WHY[5].format(latest="9.0.1"), lambda st: found(db, digests=False)),
            ("a stale heartbeat", 409, WHY[9], lambda st: heartbeat(at=dbm.now() - 181)),
            ("not ready", 409, HAND_EDITED, lambda st: heartbeat(ready=False, why_not=HAND_EDITED)),
            ("no updater", 409, WHY[8], lambda st: os.remove(box("heartbeat.json"))),
            ("a backup queued", 409, WHY[12], lambda st: backup_jobs.submit(db, "backup", ada())),
            ("an import running", 409, WHY[13], importing),
            ("an update under way", 409, WHY[14], lambda st: row(db, "preparing", run=R2)),
            ("no outside connections", 409, "outside", lambda st: install(db, "outside.none", True)),
            # weakened: config.DEMO is the switch, read at call time
            ("the demo", 403, WHY[16], lambda st: st.enter_context(mock.patch.object(config, "DEMO", True))),
        ]
        for what, code, words, setup in cases:
            with self.subTest(what):
                reset()
                ready(db)
                confirm = Spy()
                with contextlib.ExitStack() as st:
                    version = "9.0.1"
                    if isinstance(setup, str):
                        version = setup
                    else:
                        setup(st)
                    if words == "outside":
                        words = outside.refusal(updater.PURPOSE, updater.REGISTRY)
                    with self.assertRaises(updater.Refused) as e:
                        updater.apply(db, version, ada(), ADA_IP, confirm)
                self.assertEqual((e.exception.status, str(e.exception)), (code, words))
                self.assertFalse(os.path.exists(box("request.json")))
                self.assertEqual(db.execute("SELECT COUNT(*) FROM update_runs WHERE run != ?", (R2,)).fetchone()[0], 0)
                self.assertEqual(confirm.calls, 0, "the fresh check only after every other")

    def test_success(self):
        from server import updater
        db = self.db
        ready(db)
        order = []
        real = updater._open

        def spy_open(d):
            order.append("checked")
            return real(d)
        confirm = Spy()
        # weakened: a spy around the last check, to see the fresh check comes after it
        with mock.patch.object(updater, "_open", spy_open):
            run = updater.apply(db, "9.0.1", ada(), ADA_IP, lambda: (order.append("confirm"), confirm())[1])
        self.assertEqual(order[-1], "confirm")
        self.assertIn("checked", order)
        self.assertEqual(confirm.calls, 1)
        self.assertTrue(updater.RUN_ID.fullmatch(run))
        r = db.execute("SELECT * FROM update_runs").fetchone()
        self.assertEqual((r["run"], r["from_version"], r["to_version"], r["state"], r["created_by"], r["created_name"]),
                         (run, "9.0.0", "9.0.1", "requested", UID["ada"], "ada"))
        req = read("request.json")
        self.assertEqual(req, {"protocol": 1, "id": run, "to": "9.0.1", "digest": A, "updater_digest": U, "at": mock.ANY})
        self.assertIs(type(req["at"]), int)
        self.assertEqual(stat.S_IMODE(os.stat(box("request.json")).st_mode), 0o600)
        self.assertEqual(updater._read(updater.REQUEST), req, "a request this version reads back")
        entries = activity.for_accounts(db, limit=5)
        asked = next(e for e in entries if e["action"] == "update.request")
        self.assertEqual((asked["detail"], asked["actor"], asked["ip"]), ({"from": "9.0.0", "to": "9.0.1"}, "ada", ADA_IP))
        contact = next(e for e in entries if e["action"] == "outside")
        self.assertEqual(contact["detail"], {"host": "ghcr.io", "purpose": "One-click update"})
        self.assertEqual([tuple(r) for r in db.execute("SELECT profile_id, purpose FROM outside_contacts")],
                         [(None, "One-click update")])
        db.execute("DELETE FROM outside_contacts")

    def test_an_unwritable_mailbox_fails_the_run(self):
        from server import updater
        db = self.db
        ready(db)
        os.chmod(box(), 0o500)
        self.addCleanup(os.chmod, box(), 0o700)
        with self.assertRaises(updater.Refused) as e:
            updater.apply(db, "9.0.1", ada(), ADA_IP, Spy())
        self.assertEqual((e.exception.status, str(e.exception)), (409, WHY[15]))
        r = db.execute("SELECT * FROM update_runs").fetchone()
        self.assertEqual((r["state"], r["message"]), ("failed", WHY[15]))
        self.assertIsNotNone(r["finished"])
        failed = next(e for e in activity.for_accounts(db, limit=5) if e["action"] == "update.fail")
        self.assertEqual((failed["actor"], failed["detail"]),
                         ("updater", {"from": "9.0.0", "to": "9.0.1", "stage": "requested", "why": WHY[15]}))
        db.execute("DELETE FROM outside_contacts")

    def test_rows_beyond_fifty_go(self):
        from server import updater
        db = self.db
        ready(db)
        for i in range(52):
            row(db, "done", run=f"r-{i:02}", created=i + 1)
        run = updater.apply(db, "9.0.1", ada(), ADA_IP, Spy())
        runs = [r[0] for r in db.execute("SELECT run FROM update_runs ORDER BY id")]
        self.assertEqual(runs, [f"r-{i:02}" for i in range(2, 52)] + [run], "the newest 50 ended, and the new one")
        db.execute("DELETE FROM outside_contacts")


# ---------------------------------------------------------------- the backup before updating

BACKUPS = os.path.join(TMP, "backups")


def clear_backups():
    for n in os.listdir(BACKUPS):
        p = os.path.join(BACKUPS, n)
        shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)


def last(db, action):
    return next((e for e in activity.for_accounts(db, limit=50) if e["action"] == action), None)


class Backup(unittest.TestCase):
    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_an_update_backup_is_the_updaters_and_named_first(self):
        from server import backup_jobs
        db = self.db
        row(db, "backing_up")
        rid = backup_jobs.submit(db, "backup", origin="update")
        backup_jobs.run(rid)
        b = db.execute("SELECT * FROM backup_runs WHERE id=?", (rid,)).fetchone()
        self.assertEqual((b["state"], b["origin"], b["created_name"], b["created_by"]), ("done", "update", "updater", None))
        self.assertEqual(db.execute("SELECT backup FROM update_runs WHERE run=?", (R,)).fetchone()[0], b["file"])
        made = last(db, "backup.create")
        self.assertEqual((made["actor"], made["detail"]["name"], made["detail"]["origin"]), ("updater", b["file"], "update"))
        with tarfile.open(os.path.join(BACKUPS, b["file"])) as tar:
            data = tar.extractfile("sanguity.db").read()
        copy = os.path.join(TMP, "update-backup.db")
        with open(copy, "wb") as f:
            f.write(data)
        self.addCleanup(os.remove, copy)
        con = sqlite3.connect(copy)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT backup, state FROM update_runs WHERE run=?", (R,)).fetchone(),
                         (b["file"], "backing_up"), "named in the backup's own database, before the copy")
        rid = backup_jobs.submit(db, "backup", ada())
        backup_jobs.run(rid)
        made = last(db, "backup.create")
        self.assertEqual(made["actor"], "ada")
        self.assertNotIn("origin", made["detail"], "a manual backup's as before")

    def test_prune_spares_an_open_runs_backup(self):
        from server import backup, updater
        db = self.db
        made = []
        for _ in range(3):
            made.append(os.path.basename(backup.create(name=backup.new_name())))
        oldest, middle, newest = made
        row(db, "backing_up", backup=oldest)
        self.assertEqual(updater.held(db), {oldest})
        self.assertEqual(updater.held(), {oldest}, "with a connection of its own")
        self.assertEqual(backup.prune(1, spare=updater.held(db)), [middle])
        self.assertEqual(sorted(os.listdir(BACKUPS)), [oldest, newest])
        import datetime
        later = backup.new_name(now=datetime.datetime.now() + datetime.timedelta(seconds=30))   # the newest by its name
        latest = os.path.basename(backup.create(keep=1, name=later))   # server.manage backup --keep 1 (cron)
        self.assertEqual(sorted(os.listdir(BACKUPS)), [oldest, latest], "the open run's spared, counted all the same")
        db.execute("UPDATE update_runs SET state='done'")
        self.assertEqual(updater.held(db), set())
        self.assertEqual(backup.prune(1, spare=updater.held(db)), [oldest])


STAGE = {"waiting": "Waiting for changes being saved to finish", "backing_up": "Backing up",
         "checking": "Checking the backup", "handed": "Backed up and checked: {name}"}


class BackupStep(unittest.TestCase):
    """From the updater's ready_for_backup to backup.json: the freeze, the drain, the backup, its check, the hand-over."""
    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        heartbeat()
        self.r = row(self.db, "preparing")
        status(R, "ready_for_backup")

    def runs(self):
        return self.db.execute("SELECT * FROM backup_runs ORDER BY id").fetchall()

    def state(self):
        return tuple(self.db.execute("SELECT state, stage, message FROM update_runs WHERE run=?", (R,)).fetchone())

    def test_ready_for_backup_freezes_backs_up_checks_and_hands_over(self):
        from server import backup_jobs, updater
        db = self.db
        self.assertTrue(updater.step(db))
        self.assertEqual(self.state()[:2], ("backing_up", STAGE["backing_up"]))
        self.assertEqual(updater.frozen()["run"], R)
        self.assertEqual(updater.frozen()["to"], "9.0.1")
        self.assertEqual(json.loads(dbm.meta_get(db, "update.freeze"))["run"], R)
        (b,) = self.runs()
        self.assertEqual((b["kind"], b["origin"], b["state"]), ("backup", "update", "queued"))
        backup_jobs.run(b["id"])
        updater.step(db)
        b, c = self.runs()
        name = b["file"]
        self.assertEqual((c["kind"], c["origin"], c["state"], c["file"]), ("check", "update", "queued", name))
        self.assertEqual(self.state()[:2], ("backing_up", STAGE["checking"]))
        backup_jobs.run(c["id"])
        updater.step(db)
        self.assertEqual(read("backup.json"), {"protocol": 1, "id": R, "name": name, "schema": len(dbm.SCHEMA), "ok": True,
                                               "at": mock.ANY})
        self.assertEqual(updater._read(updater.BACKUP)["name"], name, "one the runner reads back")
        self.assertEqual(self.state()[:2], ("backing_up", STAGE["handed"].format(name=name)))
        self.assertEqual(db.execute("SELECT backup FROM update_runs WHERE run=?", (R,)).fetchone()[0], name)
        made = os.stat(box("backup.json")).st_mtime_ns
        updater.step(db)
        self.assertEqual(len(self.runs()), 2, "nothing more made")
        self.assertEqual(os.stat(box("backup.json")).st_mtime_ns, made, "not written again")
        self.assertEqual(updater.frozen()["run"], R, "frozen until the update ends")

    def test_a_failed_check_fails_the_run_lifts_the_freeze_and_writes_no_backup_json(self):
        from server import backup, backup_jobs, updater
        db = self.db
        updater.step(db)
        backup_jobs.run(self.runs()[0]["id"])
        updater.step(db)
        bad = {"ok": False, "problems": ["fictional damage"], "files": 0, "counts": {}, "created": "2026-12-18T03:15:00"}
        # weakened: a damaged backup, without damaging one
        with mock.patch.object(backup, "check", return_value=bad):
            backup_jobs.run(self.runs()[1]["id"])
        self.assertFalse(updater.step(db))
        self.assertEqual(self.state()[::2], ("failed", "The backup before updating didn't check out: fictional damage"))
        self.assertIsNone(updater.frozen())
        self.assertIsNone(dbm.meta_get(db, "update.freeze"))
        self.assertFalse(os.path.exists(box("backup.json")))
        self.assertEqual(read("cancel.json"), {"protocol": 1, "id": R, "at": mock.ANY})
        failed = last(db, "update.fail")
        self.assertEqual((failed["actor"], failed["detail"]["stage"], failed["detail"]["why"]),
                         ("updater", "backing_up", "The backup before updating didn't check out: fictional damage"))

    def test_a_failed_backup_fails_the_run(self):
        from server import backup_jobs, updater
        db = self.db
        updater.step(db)
        not_a_folder = os.path.join(TMP, "not-a-folder")
        with open(not_a_folder, "w") as f:
            f.write("fictional")
        self.addCleanup(os.remove, not_a_folder)
        # weakened: a backups folder that can't be written
        with mock.patch.object(config, "BACKUP_DIR", not_a_folder):
            backup_jobs.run(self.runs()[0]["id"])
        self.assertFalse(updater.step(db))
        state, _, message = self.state()
        self.assertEqual(state, "failed")
        self.assertTrue(message.startswith("The backup before updating couldn't be made: "), message)
        self.assertGreater(len(message), len("The backup before updating couldn't be made: "))
        self.assertIsNone(updater.frozen())
        self.assertFalse(os.path.exists(box("backup.json")))

    def test_waits_for_writes_in_flight_then_gives_up_after_ten_minutes(self):
        from server import updater
        db = self.db
        T = dbm.now()
        self.assertTrue(updater.admit())   # a change being saved, begun before the freeze
        try:
            for t in (T, T + 599):
                self.assertTrue(updater.step(db, now=t))
                self.assertEqual(self.runs(), [], "no backup while a change is being saved")
                self.assertEqual(self.state()[:2], ("backing_up", STAGE["waiting"]))
                self.assertEqual(updater.frozen()["run"], R)
            self.assertFalse(updater.step(db, now=T + 601))
            self.assertEqual(self.state()[::2], ("failed", "Sanguity was busy for 10 minutes (a change being saved), so it "
                                                           "didn't update. Nothing was changed. Try again later."))
            self.assertIsNone(updater.frozen())
            self.assertEqual(self.runs(), [])
        finally:
            updater.release()

    def test_a_run_that_ends_first_drops_its_queued_backup(self):   # (review M4)
        from server import backup_jobs, updater
        db = self.db
        updater.step(db)
        (b,) = self.runs()
        self.assertEqual(b["state"], "queued")
        updater.cancel(db, ada(), ADA_IP, Spy())
        b = self.runs()[0]
        self.assertEqual((b["state"], b["message"]), ("failed", "The update ended before it ran."))
        self.assertIsNotNone(b["finished"])
        backup_jobs.run(b["id"])
        self.assertEqual(self.runs()[0]["state"], "failed", "not made after all")
        self.assertEqual(os.listdir(BACKUPS), [])
        self.assertIsNone(last(db, "backup.create"))

    def test_a_run_the_updater_ends_drops_its_queued_check(self):   # (review M4)
        from server import backup_jobs, updater
        db = self.db
        updater.step(db)
        backup_jobs.run(self.runs()[0]["id"])
        updater.step(db)
        b, c = self.runs()
        self.assertEqual((b["state"], c["state"]), ("done", "queued"))
        status(R, "failed", stage="Downloading", message="fictional")
        self.assertFalse(updater.step(db))
        b, c = self.runs()
        self.assertEqual((b["state"], c["state"], c["message"]), ("done", "failed", "The update ended before it ran."))
        manual = backup_jobs.submit(db, "backup", ada())   # nothing left queued in the way
        self.assertEqual(self.runs()[-1]["id"], manual)

    def test_waits_for_a_backup_already_running(self):
        from server import backup_jobs, updater
        db = self.db
        manual = backup_jobs.submit(db, "backup", ada())
        updater.step(db)
        self.assertEqual([r["origin"] for r in self.runs()], ["manual"], "the update's waits")
        self.assertEqual(self.state()[0], "backing_up")
        backup_jobs.run(manual)
        updater.step(db)
        self.assertEqual([(r["origin"], r["state"]) for r in self.runs()], [("manual", "done"), ("update", "queued")])
        self.assertEqual(self.state()[1], STAGE["backing_up"])


# ---------------------------------------------------------------- Cancel, and a silent updater

TOO_LATE = "Sanguity has started restarting on the new version, so the update can't be cancelled now."
NOTHING = "There's no update under way."
SILENT_SAID = "The updater stopped answering. Nothing was changed."


def handed_over(db, now=None):
    """Row R taken from preparing to backup.json written (frozen), as the updater asked: the backup and its check run
    here. Returns the backup's name."""
    from server import backup_jobs, updater
    heartbeat(at=now)
    row(db, "preparing", created=now)
    status(R, "ready_for_backup", at=now)
    updater.step(db, now=now)
    for kind in ("backup", "check"):
        (rid,) = db.execute("SELECT id FROM backup_runs WHERE kind=? AND state='queued'", (kind,)).fetchone()
        backup_jobs.run(rid)
        updater.step(db, now=now)
    assert os.path.exists(box("backup.json"))
    return read("backup.json")["name"]


class Cancel(unittest.TestCase):
    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_before_the_backup(self):
        from server import updater
        db = self.db
        row(db, "preparing")
        confirm = Spy()
        got = updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual(confirm.calls, 1)
        self.assertEqual((got["run"]["state"], got["run"]["message"], got["freeze"]), ("cancelled", "Cancelled by ada.", None))
        r = db.execute("SELECT * FROM update_runs").fetchone()
        self.assertEqual((r["state"], r["message"]), ("cancelled", "Cancelled by ada."))
        self.assertIsNotNone(r["finished"])
        self.assertEqual(read("cancel.json"), {"protocol": 1, "id": R, "at": mock.ANY})
        said = last(db, "update.cancel")
        self.assertEqual((said["actor"], said["ip"], said["detail"]), ("ada", ADA_IP, {"from": "9.0.0", "to": "9.0.1"}))

    def test_after_backup_json_withdraws(self):
        from server import updater
        db = self.db
        handed = read("backup.json") if handed_over(db) else None
        self.assertEqual(updater.frozen()["run"], R)
        updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertFalse(os.path.exists(box("backup.json")))
        self.assertEqual(read("cancel.json")["id"], R)
        self.assertIsNone(updater.frozen())
        self.assertIsNone(dbm.meta_get(db, "update.freeze"))
        self.assertEqual(db.execute("SELECT state FROM update_runs").fetchone()[0], "cancelled")

    def test_too_late_once_taken(self):
        from server import updater
        db = self.db
        handed_over(db)
        os.rename(box("backup.json"), box("taken.json"))   # the runner's rename won
        confirm = Spy()
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual((e.exception.status, str(e.exception)), (409, TOO_LATE))
        self.assertEqual(db.execute("SELECT state FROM update_runs").fetchone()[0], "applying")
        self.assertEqual(updater.frozen()["run"], R, "the freeze stays: the runner applies")
        self.assertFalse(os.path.exists(box("cancel.json")))
        self.assertIsNone(last(db, "update.cancel"))

    def test_too_late_when_applying(self):
        from server import updater
        db = self.db
        row(db, "backing_up")
        status(R, "applying", stage="Stopping the app")
        confirm = Spy()
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual((e.exception.status, str(e.exception)), (409, TOO_LATE))
        self.assertEqual(confirm.calls, 0)
        db.execute("UPDATE update_runs SET state='applying'")
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual(str(e.exception), TOO_LATE)

    def test_nothing_to_cancel(self):
        from server import updater
        db = self.db
        row(db, "failed")
        confirm = Spy()
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual((e.exception.status, str(e.exception)), (409, NOTHING))
        self.assertEqual(confirm.calls, 0, "the fresh check only after its own checks")
        self.assertFalse(os.path.exists(box("cancel.json")))
        db.execute("DELETE FROM update_runs")
        row(db, "preparing")
        status(R, "failed", stage="Downloading", message="fictional pull failure")
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, confirm)
        self.assertEqual((e.exception.status, str(e.exception)), (409, NOTHING))
        self.assertEqual(db.execute("SELECT state FROM update_runs").fetchone()[0], "failed", "finished first, as it ended")
        self.assertEqual(confirm.calls, 0)


class Timeouts(unittest.TestCase):
    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        self.T = dbm.now()

    def state(self):
        return self.db.execute("SELECT state, message FROM update_runs").fetchone()

    def test_a_silent_updater_fails_and_lifts(self):
        from server import updater
        db, T = self.db, self.T
        row(db, "requested", created=T)
        heartbeat(at=T)
        self.assertTrue(updater.step(db, now=T + 900))
        self.assertFalse(updater.step(db, now=T + 901))
        self.assertEqual(tuple(self.state()), ("failed", SILENT_SAID))
        self.assertEqual(read("cancel.json")["id"], R)
        failed = last(db, "update.fail")
        self.assertEqual(failed["detail"], {"from": "9.0.0", "to": "9.0.1", "stage": "requested", "why": SILENT_SAID})

    def test_silent_after_handover_withdraws(self):
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        self.assertTrue(updater.step(db, now=T + 900))
        self.assertFalse(updater.step(db, now=T + 901))
        self.assertTrue(os.path.exists(box("withdrawn.json")))
        self.assertFalse(os.path.exists(box("backup.json")))
        self.assertEqual(tuple(self.state()), ("failed", SILENT_SAID))
        self.assertIsNone(updater.frozen())

    def test_a_status_moving_is_not_silence(self):
        from server import updater
        db, T = self.db, self.T
        row(db, "requested", created=T)
        heartbeat(at=T + 800)
        status(R, "preparing", at=T + 800, stage="Downloading")
        self.assertTrue(updater.step(db, now=T + 1000))
        self.assertEqual(tuple(db.execute("SELECT state, stage FROM update_runs").fetchone()), ("preparing", "Downloading"))
        heartbeat(at=T)   # the updater itself silent since: silence too, whatever the runner last said
        self.assertFalse(updater.step(db, now=T + 1000))
        self.assertEqual(tuple(self.state()), ("failed", SILENT_SAID))

    def test_a_heartbeat_alone_is_not_progress(self):
        from server import updater
        db, T = self.db, self.T
        row(db, "preparing", created=T)
        status(R, "preparing", at=T)
        heartbeat(at=T + 950)   # the updater answering, its runner not
        self.assertFalse(updater.step(db, now=T + 1000))
        self.assertEqual(tuple(self.state()), ("failed", SILENT_SAID))

    def test_taken_is_not_a_timeout(self):
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        os.rename(box("backup.json"), box("taken.json"))
        self.assertTrue(updater.step(db, now=T + 5000))
        self.assertEqual(self.state()[0], "applying")
        self.assertEqual(updater.frozen()["run"], R)
        self.assertIsNone(last(db, "update.fail"))

    def test_no_timeout_while_the_app_backs_up(self):
        from server import updater
        db, T = self.db, self.T
        heartbeat(at=T)
        row(db, "preparing", created=T)
        status(R, "ready_for_backup", at=T)
        updater.step(db, now=T)
        db.execute("UPDATE backup_runs SET state='running'")
        self.assertTrue(updater.step(db, now=T + 5000))
        self.assertEqual(self.state()[0], "backing_up")
        self.assertEqual(updater.frozen()["run"], R)


CANT_WITHDRAW = ("Couldn't take the backup back from the updater: the updater's folder (DATA_DIR/updater), or a file in "
                 "it, isn't as setup makes it (a folder of the app's user's, chmod 700) or can't be changed, so the "
                 "update may still go ahead, and changes keep waiting. Put the folder right (the install's log says "
                 "what's wrong with it): then Cancel, or Sanguity itself when it next tries, takes the backup back, "
                 "unless the updater took it first. python -m server.manage update --end ends the update by hand, or "
                 "says what's still in the way.")


class FailClosed(unittest.TestCase):
    """(review I1) Once backup.json is handed over, a mailbox the app can't check means the runner may still take it:
    Cancel and the timeouts keep the run open and the freeze on, saying why, until the folder can be read again."""
    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        self.T = dbm.now()

    def odd(self):
        """The folder's mode changed after the hand-over (another owner, or missing from a mount, alike)."""
        os.chmod(box(), 0o770)
        self.addCleanup(os.chmod, box(), 0o700)

    def state(self):
        return tuple(self.db.execute("SELECT state, stage, message FROM update_runs WHERE run=?", (R,)).fetchone())

    def backups(self):
        return self.db.execute("SELECT COUNT(*) FROM backup_runs").fetchone()[0]

    def held(self, handed):
        from server import updater
        self.assertEqual(self.state()[0], "backing_up")
        self.assertEqual(updater.frozen()["run"], R, "the freeze kept")
        self.assertEqual(read("backup.json"), handed, "backup.json left as it was")
        self.assertFalse(os.path.exists(box("withdrawn.json")))
        self.assertIsNone(last(self.db, "update.fail"))
        self.assertIsNone(last(self.db, "update.cancel"))

    def test_cancel_keeps_the_freeze_while_the_folder_is_odd(self):
        from server import updater
        db = self.db
        handed_over(db)
        handed = read("backup.json")
        self.odd()
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual((e.exception.status, str(e.exception)), (409, CANT_WITHDRAW))
        self.held(handed)
        self.assertEqual(self.state()[1], CANT_WITHDRAW, "the page says why")
        self.assertFalse(os.path.exists(box("cancel.json")))
        os.chmod(box(), 0o700)   # the folder as setup makes it again: Cancel takes it back
        got = updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual((got["run"]["state"], got["freeze"]), ("cancelled", None))
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertFalse(os.path.exists(box("backup.json")))

    def test_the_timeout_keeps_the_freeze_while_the_folder_is_odd(self):
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        handed = read("backup.json")
        self.odd()
        for t in (T + 5000, T + 5002):
            self.assertTrue(updater.step(db, now=t))
            self.held(handed)
            self.assertEqual(self.state()[1], CANT_WITHDRAW)
            self.assertEqual(self.backups(), 2, "no backup made again")
        os.chmod(box(), 0o700)
        self.assertFalse(updater.step(db, now=T + 5004))
        self.assertEqual(self.state()[::2], ("failed", SILENT_SAID))
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertIsNone(updater.frozen())

    def test_a_rename_refused_otherwise_is_not_nothing_handed(self):
        from server import updater
        import errno
        db = self.db
        handed_over(db)
        handed = read("backup.json")
        # weakened: a rename the filesystem refuses (read-only, say), which a test can't otherwise make as the folder's owner
        with mock.patch.object(updater.os, "rename", side_effect=OSError(errno.EROFS, "fictional read-only")):
            with self.assertRaises(updater.Refused) as e:
                updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual(str(e.exception), CANT_WITHDRAW)
        self.held(handed)

    def test_the_log_says_where_what_is_wrong_how_to_fix_it_and_the_way_out(self):   # (re-review R2-1)
        """The install's log, once for each thing wrong: the folder's path, what's wrong with it, how to put it right,
        and update --end; never what a file holds."""
        from server import updater
        import errno
        db, T = self.db, self.T
        moved = box() + ".moved"
        self.addCleanup(shutil.rmtree, moved, True)
        uid = f"uid {os.geteuid()}"
        for kind, wrong, fix in (
                ("others can write", "can be written by others than its owner (mode 770)", "chmod 700"),
                ("moved away", "isn't there", "chmod 700"),
                ("a link", "is a link, not a folder", "chmod 700"),
                ("a file", "isn't a folder", "chmod 700"),
                ("a file it won't read", "holds backup.json, but not one Sanguity reads", "chmod 600"),
                ("a rename refused", "won't let Sanguity rename backup.json in it (fictional read-only)", "read-write")):
            with self.subTest(kind):
                reset()
                handed_over(db, now=T)
                handed = read("backup.json")
                if kind == "others can write":
                    self.odd()
                elif kind in ("moved away", "a link", "a file"):
                    os.rename(box(), moved)
                    if kind == "a link":
                        os.symlink(moved, box())
                    elif kind == "a file":
                        open(box(), "w").close()
                elif kind == "a file it won't read":
                    with open(box("backup.json"), "w") as f:
                        f.write("not JSON (fictional)")
                try:
                    with contextlib.ExitStack() as stack:
                        if kind == "a rename refused":
                            # weakened: a rename the filesystem refuses (read-only, say), which a test can't otherwise make as the folder's owner
                            stack.enter_context(mock.patch.object(updater.os, "rename", side_effect=OSError(
                                errno.EROFS, "fictional read-only")))
                        with self.assertLogs("sanguity.updater", logging.WARNING) as said:
                            self.assertTrue(updater.step(db, now=T + 5000))   # the timeout: it can't be taken back
                        lines = [l for l in said.output if "couldn't be taken back" in l]
                        self.assertEqual(len(lines), 1, said.output)
                        for words in (updater.folder(), wrong, fix, uid, "python -m server.manage update --end"):
                            self.assertIn(words, lines[0])
                        self.assertNotIn(handed["name"], lines[0], "never what a file holds")
                        with self.assertNoLogs("sanguity.updater", logging.WARNING):
                            self.assertTrue(updater.step(db, now=T + 5002))   # the same thing wrong: said once
                finally:
                    if os.path.isdir(moved):
                        if os.path.lexists(box()):
                            os.remove(box())
                        os.rename(moved, box())
                    os.chmod(box(), 0o700)

    def test_the_stage_names_the_updaters_folder_and_the_way_out(self):   # (re-review R2-1)
        """An install without DATA_DIR/updater (setup didn't make it) started on a run backing up: the stage the page
        shows, and Cancel's refusal, say it's the updater's folder, what setup makes, and the ways out."""
        from server import updater
        db, T = self.db, self.T
        row(db, "backing_up", created=T - 7200)
        db.execute("UPDATE update_runs SET stage='Backing up' WHERE run=?", (R,))
        updater.freeze(db, R, "9.0.1", now=T - 7200)
        shutil.rmtree(box())
        updater._work.clear()   # a restart
        updater._frozen = None
        updater.at_start(db, now=T)
        stage = self.state()[1]
        for words in ("the updater's folder (DATA_DIR/updater)", "chmod 700", "the install's log says what's wrong",
                      "Cancel", "python -m server.manage update --end"):
            self.assertIn(words, stage)
        self.assertEqual(updater.frozen()["run"], R)
        with self.assertRaises(updater.Refused) as e:
            updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual(str(e.exception), stage)

    def test_a_restart_with_the_folder_odd_waits_and_makes_no_backup(self):
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        handed = read("backup.json")
        self.odd()
        updater._work.clear()   # a restart: nothing of the run in memory, the freeze only in meta
        updater._frozen = None
        updater.at_start(db, now=T + 10)
        self.held(handed)
        self.assertEqual(self.state()[1], CANT_WITHDRAW)
        self.assertTrue(updater.step(db, now=T + 12))
        self.held(handed)
        self.assertEqual(self.backups(), 2, "no backup made again")
        os.chmod(box(), 0o700)
        self.assertFalse(updater.step(db, now=T + 14))
        self.assertEqual(self.state()[::2], ("failed", "Sanguity restarted while it was backing up before the update. "
                                                       "Nothing was changed."))
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertIsNone(updater.frozen())

    def test_handed_over_once(self):   # (review M10)
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        os.remove(box("backup.json"))   # gone before the next poll (taken and moved on, or deleted by hand)
        for t in (T + 2, T + 4):
            self.assertTrue(updater.step(db, now=t))
            self.assertFalse(os.path.exists(box("backup.json")), "never handed over a second time")
        self.assertEqual(self.backups(), 2, "no backup made again")
        self.assertTrue(updater.step(db, now=T + 900))
        self.assertFalse(updater.step(db, now=T + 901), "the silent timeout counts from the hand-over")
        self.assertEqual(self.state()[::2], ("failed", SILENT_SAID))
        self.assertIsNone(updater.frozen())

    def test_a_restart_trusts_no_stage_while_the_folder_is_odd(self):   # (re-review N2)
        """A row whose stage predates the hand-over (a crash between the two, or the pre-update backup restored), the
        folder odd at the next start: backup.json may be offered, so the freeze stays until the folder can be read."""
        from server import updater
        db, T = self.db, self.T
        handed_over(db, now=T)
        handed = read("backup.json")
        db.execute("UPDATE update_runs SET stage='Checking the backup' WHERE run=?", (R,))
        self.odd()
        updater._work.clear()   # a restart
        updater._frozen = None
        updater.at_start(db, now=T + 10)
        self.held(handed)
        self.assertEqual(self.backups(), 2, "no backup made again")
        os.chmod(box(), 0o700)
        self.assertFalse(updater.step(db, now=T + 12))
        self.assertEqual(self.state()[0], "failed")
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertIsNone(updater.frozen())

    def test_the_stage_says_handed_before_backup_json_is_offered(self):   # (re-review N2: a crash between leaves it said)
        from server import backup_jobs, updater
        db = self.db
        heartbeat()
        row(db, "preparing")
        status(R, "ready_for_backup")
        updater.step(db)
        backup_jobs.run(db.execute("SELECT id FROM backup_runs WHERE kind='backup'").fetchone()[0])
        updater.step(db)
        backup_jobs.run(db.execute("SELECT id FROM backup_runs WHERE kind='check'").fetchone()[0])
        seen, write = [], updater._write

        def watched(name, doc):
            if name == updater.BACKUP:
                seen.append(self.state()[1])
            return write(name, doc)
        # weakened: the mailbox write watched, to read the row's stage at that moment
        with mock.patch.object(updater, "_write", side_effect=watched):
            updater.step(db)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("Backed up and checked: "), seen)

    def test_backup_json_not_written_fails_the_run_saying_so(self):
        from server import backup_jobs, updater
        db = self.db
        heartbeat()
        row(db, "preparing")
        status(R, "ready_for_backup")
        updater.step(db)
        backup_jobs.run(db.execute("SELECT id FROM backup_runs WHERE kind='backup'").fetchone()[0])
        updater.step(db)
        backup_jobs.run(db.execute("SELECT id FROM backup_runs WHERE kind='check'").fetchone()[0])
        # weakened: a write the filesystem refuses (full, say), which a test can't otherwise make as the folder's owner
        with mock.patch.object(updater, "_write", side_effect=OSError(28, "fictional: no space left")):
            self.assertFalse(updater.step(db))
        state, stage, message = self.state()
        self.assertEqual((state, message), ("failed", "Couldn't hand the backup to the updater: its folder can't be "
                                                      "written. Nothing was changed."))
        self.assertFalse(stage.startswith("Backed up and checked"), stage)
        self.assertIsNone(updater.frozen())
        self.assertFalse(os.path.exists(box("backup.json")))

    def test_an_ended_run_keeps_no_waiting_words(self):   # (re-review N4)
        from server import updater
        db, T = self.db, self.T
        name = handed_over(db, now=T)
        self.odd()
        with self.assertRaises(updater.Refused):
            updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual(self.state()[1], CANT_WITHDRAW)
        os.chmod(box(), 0o700)
        got = updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual((got["run"]["state"], got["run"]["stage"]), ("cancelled", f"Backed up and checked: {name}"))
        reset()
        clear_backups()
        name = handed_over(db, now=T)
        self.odd()
        updater.step(db, now=T + 5000)
        self.assertEqual(self.state()[1], CANT_WITHDRAW)
        os.chmod(box(), 0o700)
        updater.step(db, now=T + 5002)
        self.assertEqual(self.state()[:2], ("failed", f"Backed up and checked: {name}"))

    def test_nothing_handed_over_is_nothing_to_take_back(self):
        from server import updater
        db = self.db
        row(db, "preparing")
        self.odd()
        got = updater.cancel(db, ada(), ADA_IP, Spy())
        self.assertEqual(got["run"]["state"], "cancelled", "before the hand-over there's nothing the runner could take")


# ---------------------------------------------------------------- how a run ends: at start-up and on each poll

HEALTH = "The app didn't answer its health check within 20 minutes."


def at_version(v):
    # weakened: the new (or old) image's version, as it sets it
    return mock.patch.dict(os.environ, SANGUITY_IMAGE_VERSION=v)


class Finish(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def frozen_run(self, state="backing_up", **kw):
        from server import updater
        r = row(self.db, state, backup="sanguity-backup-20261218-031500.tar.gz", **kw)
        updater.freeze(self.db, R, "9.0.1")
        updater._frozen = None   # as a new process finds it: in meta only
        return r

    def restart(self, version="9.0.0"):
        from server import updater
        with at_version(version):
            updater.at_start(self.db)

    def entries(self):
        return [e for e in activity.for_accounts(self.db, limit=50) if e["action"].startswith("update.")]

    def ended(self):
        return tuple(self.db.execute("SELECT state, message FROM update_runs WHERE run=?", (R,)).fetchone())

    def test_each_ending_at_start(self):
        from server import updater
        cases = [("done", {}, "9.0.1", ("done", None), "update.done",
                  {"from": "9.0.0", "to": "9.0.1", "backup": "sanguity-backup-20261218-031500.tar.gz"}),
                 ("rolled_back", {"message": HEALTH}, "9.0.0", ("rolled_back", HEALTH), "update.rollback",
                  {"from": "9.0.0", "to": "9.0.1", "why": HEALTH}),
                 ("failed", {"stage": "Downloading", "message": "x"}, "9.0.0", ("failed", "x"), "update.fail",
                  {"from": "9.0.0", "to": "9.0.1", "stage": "Downloading", "why": "x"}),
                 ("stuck", {}, "9.0.0", ("stuck", None), "update.stuck", {"from": "9.0.0", "to": "9.0.1"}),
                 ("cancelled", {}, "9.0.0", ("cancelled", "The updater stopped the update."), "update.cancel",
                  {"from": "9.0.0", "to": "9.0.1"})]
        for state, kw, version, ended, action, detail in cases:
            with self.subTest(state):
                reset()
                self.frozen_run()
                status(R, state, **kw)
                self.restart(version)
                self.assertEqual(self.ended(), ended)
                (e,) = self.entries()
                self.assertEqual((e["action"], e["actor"], e["detail"]), (action, "updater", detail))
                self.assertIsNone(updater.frozen())
                self.assertIsNone(dbm.meta_get(self.db, "update.freeze"))
                self.assertIsNotNone(self.db.execute("SELECT finished FROM update_runs").fetchone()[0])
                self.restart(version)
                self.assertEqual(len(self.entries()), 1, "a second start logs nothing new")

    def test_done_on_the_wrong_version_fails(self):
        from server import updater
        self.frozen_run()
        status(R, "done")
        self.restart("9.0.0")
        self.assertEqual(self.ended(), ("failed", "The updater said the update was done, but this server runs 9.0.0."))
        self.assertIsNone(updater.frozen())
        reset()
        self.frozen_run("rolling_back")
        status(R, "rolled_back")
        self.restart("9.0.1")
        self.assertEqual(self.ended(), ("failed", "The updater said it went back, but this server runs 9.0.1."))
        (e,) = self.entries()
        self.assertEqual((e["action"], e["detail"]["why"]), ("update.fail", "The updater said it went back, but this server runs 9.0.1."))

    def test_started_json_when_its_own_version(self):
        from server import updater
        self.frozen_run()
        status(R, "applying", stage="Starting the new version")
        self.restart("9.0.0")
        self.assertFalse(os.path.exists(box("started.json")), "the old version isn't the one starting")
        self.restart("9.0.1")
        self.assertEqual(read("started.json"), {"protocol": 1, "id": R, "version": "9.0.1", "schema": len(dbm.SCHEMA),
                                                "at": mock.ANY})
        self.assertEqual(updater._read(updater.STARTED)["version"], "9.0.1", "one the runner reads back")
        self.assertEqual(tuple(self.db.execute("SELECT state, stage FROM update_runs").fetchone()),
                         ("applying", "Starting the new version"))
        self.assertEqual(updater.frozen()["run"], R, "frozen until the runner says how it ended")
        os.remove(box("started.json"))
        status(R, "rolling_back")
        self.restart("9.0.0")
        self.assertEqual(read("started.json")["version"], "9.0.0", "the old version started again")
        self.assertEqual(self.db.execute("SELECT state FROM update_runs").fetchone()[0], "rolling_back")

    def test_started_json_unwritten_is_said_once(self):   # (review M3) not at every poll all through applying
        from server import updater
        self.frozen_run()
        status(R, "applying", stage="Starting the new version")
        os.chmod(box(), 0o500)   # (the folder as setup makes it, but not writable: an odd mount)
        self.addCleanup(os.chmod, box(), 0o700)
        with at_version("9.0.1"), self.assertLogs("sanguity.updater", logging.WARNING) as said:
            for _ in range(3):
                self.assertTrue(updater.step(self.db))
            logging.getLogger("sanguity.updater").warning("(the end)")
        self.assertEqual([m for m in said.output if "started.json" in m],
                         [f"WARNING:sanguity.updater:update {R}: started.json couldn't be written"], said.output)
        self.assertFalse(os.path.exists(box("started.json")))
        os.chmod(box(), 0o700)
        with at_version("9.0.1"):
            updater.step(self.db)
        self.assertEqual(read("started.json")["version"], "9.0.1", "written once it can be")

    def test_backing_up_at_start_fails_and_withdraws(self):
        from server import updater
        self.frozen_run()
        status(R, "ready_for_backup")
        handed = {"protocol": 1, "id": R, "name": "sanguity-backup-20261218-031500.tar.gz", "schema": len(dbm.SCHEMA),
                  "ok": True, "at": dbm.now()}
        put("backup.json", handed)
        self.restart()
        self.assertEqual(self.ended(), ("failed", "Sanguity restarted while it was backing up before the update. Nothing "
                                                  "was changed."))
        self.assertEqual(read("withdrawn.json"), handed)
        self.assertEqual(read("cancel.json")["id"], R)
        self.assertIsNone(updater.frozen())
        reset()
        self.frozen_run()
        status(R, "ready_for_backup")
        put("taken.json", handed)
        self.restart()
        self.assertEqual(self.ended()[0], "applying", "the runner took it: it applies")
        self.assertEqual(updater.frozen()["run"], R)

    def test_a_stale_freeze_is_lifted(self):
        from server import updater
        dbm.meta_set(self.db, "update.freeze", json.dumps({"run": R2, "at": 1}))
        row(self.db, "done")
        self.restart()
        self.assertIsNone(updater.frozen())
        self.assertIsNone(dbm.meta_get(self.db, "update.freeze"))
        dbm.meta_set(self.db, "update.freeze", "not JSON (fictional)")
        self.restart()
        self.assertIsNone(updater.frozen())
        self.assertIsNone(dbm.meta_get(self.db, "update.freeze"))

    def test_status_for_another_run_is_ignored(self):
        self.frozen_run("applying")
        status(R2, "done")
        self.restart("9.0.1")
        self.assertEqual(self.ended(), ("applying", None))
        self.assertEqual(self.entries(), [])

    def test_messages_are_cleaned(self):
        self.frozen_run("rolling_back")
        status(R, "rolled_back", message="Bad\nSECRET_KEY=fictional\n")
        self.restart("9.0.0")
        self.assertEqual(self.ended(), ("rolled_back", "Bad"))
        self.assertEqual(self.entries()[0]["detail"]["why"], "Bad")

    def test_run_files_go_a_week_on(self):
        from server import updater
        now = dbm.now()
        row(self.db, "done", run=R2)
        row(self.db, "applying")
        doc = lambda run: {"protocol": 1, "id": run, "at": 1}
        for name, run, days in (("request.json", R2, 8), ("cancel.json", R2, 6), ("started.json", R, 8)):
            put(name, {**doc(run), **({"to": "9.0.1", "digest": A, "updater_digest": U} if name == "request.json" else {}),
                       **({"version": "9.0.1", "schema": 1} if name == "started.json" else {})})
            os.utime(box(name), (now - days * 86400, now - days * 86400))
        heartbeat()
        status(R2, "done")
        for name in ("status.json", "heartbeat.json"):
            os.utime(box(name), (now - 30 * 86400, now - 30 * 86400))
        updater._pruned[0] = 0
        updater.step(self.db, now=now)
        self.assertEqual(sorted(os.listdir(box())), ["cancel.json", "heartbeat.json", "started.json", "status.json"],
                         "a week on, an ended run's files go; the updater's own and the open run's stay")

    def test_the_thread_starts_and_stops(self):
        from server import updater
        updater.start()
        try:
            self.assertIn("sanguity-updater", [t.name for t in threading.enumerate() if t.is_alive()])
        finally:
            updater.stop()
        self.assertNotIn("sanguity-updater", [t.name for t in threading.enumerate() if t.is_alive()])

    def test_the_lifespan_finishes_runs_after_backups_recover(self):
        from server import updater
        src = inspect.getsource(main.lifespan)
        self.assertLess(src.index("backup_jobs.recover(db)"), src.index("updater.at_start(db)"))
        # weakened: config.DEMO is the switch, read at call time
        with mock.patch.object(config, "DEMO", False):
            self.assertIn(updater, main.background_workers())
        # weakened: config.DEMO is the switch, read at call time (on, this time: nothing of the updater runs)
        with mock.patch.object(config, "DEMO", True):
            self.assertNotIn(updater, main.background_workers())
            self.frozen_run()
            status(R, "done")
            updater.at_start(self.db)
        self.assertIsNone(updater.frozen(), "in the demo nothing runs")
        self.assertEqual(self.ended()[0], "backing_up")


# ---------------------------------------------------------------- the routes

ONECLICK, APPLY = "/api/settings/install/updates/oneclick", "/api/settings/install/updates/apply"
CANCEL_PATH, RUN = "/api/settings/install/updates/cancel", "/api/settings/install/updates/run"
FOUR = [("GET", ONECLICK, None), ("POST", APPLY, {"version": "9.0.1"}), ("POST", CANCEL_PATH, None), ("GET", RUN, None)]


class Routes(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        ready(self.db)

    def test_roles(self):
        for m, path, body in FOUR:
            for who in ("olive", "eddie", "vera", "stan"):
                r = C[who].request(m, path, json=body, headers=H)
                self.assertEqual((r.status_code, r.json()["detail"]), (403, "Only an admin can do that."), f"{who} {m} {path}")
            r = client().request(m, path, json=body, headers=H)
            self.assertEqual(r.status_code, 401, f"no session {m} {path}")
        secret = self.db.execute("SELECT totp_secret FROM users WHERE id=?", (UID["ada"],)).fetchone()[0]
        self.db.execute("UPDATE users SET totp_secret=NULL WHERE id=?", (UID["ada"],))
        try:
            for m, path, body in FOUR:
                r = C["ada"].request(m, path, json=body, headers=H)
                self.assertEqual((r.status_code, r.json()["detail"]), (403, "admin_two_factor_required"), f"{m} {path}")
        finally:
            self.db.execute("UPDATE users SET totp_secret=? WHERE id=?", (secret, UID["ada"]))
        self.assertFalse(os.path.exists(box("request.json")))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0], 0)

    def test_not_fresh_is_reauth_required(self):
        db = self.db
        db.execute("UPDATE sessions SET verified_at = verified_at - 600 WHERE user_id=?", (UID["ada"],))
        self.addCleanup(db.execute, "UPDATE sessions SET verified_at = verified_at + 600 WHERE user_id=?", (UID["ada"],))
        r = C["ada"].post(APPLY, json={"version": "9.0.1"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertFalse(os.path.exists(box("request.json")))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM update_runs").fetchone()[0], 0)
        row(db, "preparing")
        r = C["ada"].post(CANCEL_PATH, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (403, "reauth_required"))
        self.assertEqual(db.execute("SELECT state FROM update_runs").fetchone()[0], "preparing")
        self.assertFalse(os.path.exists(box("cancel.json")))

    def test_cross_site_post_refused(self):
        for path, body in ((APPLY, {"version": "9.0.1"}), (CANCEL_PATH, None)):
            r = C["ada"].post(path, json=body)
            self.assertEqual((r.status_code, r.json()["detail"]), (403, "Request refused (cross-site check)."))
            r = C["ada"].post(path, json=body, headers={**H, "Origin": "https://elsewhere.example"})
            self.assertEqual(r.status_code, 403)
        self.assertFalse(os.path.exists(box("request.json")))

    def test_not_on_the_sharing_port_nor_in_the_demo(self):
        from server import route_policy as rp
        for m, path, _ in FOUR:
            self.assertIs(rp.verdict("sharing", m, path), rp.HIDDEN, path)
            self.assertIs(rp.DEMO[(m, path)], rp.HIDDEN, path)
        # weakened: config.DEMO is the switch, read at call time
        with mock.patch.object(config, "DEMO", True):
            for m, path, body in FOUR:
                r = C["ada"].request(m, path, json=body, headers=H)
                self.assertEqual(r.status_code, 404, f"{m} {path}")
        self.assertFalse(os.path.exists(box("request.json")))

    def test_apply_and_its_shape(self):
        from server import updater
        db = self.db
        self.assertEqual(C["ada"].post(APPLY, json={"version": "9.0.1", "x": 1}, headers=H).status_code, 422)
        self.assertEqual(C["ada"].post(APPLY, json={"version": "9" * 41}, headers=H).status_code, 422)
        self.assertEqual(C["ada"].post(APPLY, json={}, headers=H).status_code, 422)
        r = C["ada"].post(APPLY, json={"version": "9.0.2"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (400, WHY[11].format(latest="9.0.1")))
        self.assertFalse(os.path.exists(box("request.json")))
        r = C["ada"].post(APPLY, json={"version": "9.0.1"}, headers=H)
        self.assertEqual(r.status_code, 202, r.text)
        run = r.json()["run"]
        self.assertEqual(r.json(), {"run": run})
        self.assertEqual(read("request.json")["id"], run)
        r = C["ada"].post(APPLY, json={"version": "9.0.1"}, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, WHY[14]))
        got = C["ada"].get(ONECLICK).json()
        self.assertEqual(got, json.loads(json.dumps(updater.oneclick(db))))
        self.assertEqual((got["available"], got["run"]["run"], got["run"]["state"]), (False, run, "requested"))
        self.assertEqual(C["ada"].get("/api/settings/install/instance").json()["oneclick"]["run"]["run"], run)
        got = C["ada"].get(RUN).json()
        self.assertEqual(set(got), {"run", "freeze"})
        self.assertEqual((got["run"]["run"], got["run"]["state"], got["freeze"]), (run, "requested", None))
        status(run, "preparing", stage="Downloading the new version")
        self.assertEqual(C["ada"].get(RUN).json()["run"]["stage"], "Downloading the new version", "a poll moves it on")

    def test_cancel_goes_through_the_freeze(self):
        from server import updater
        db = self.db
        row(db, "backing_up")
        updater.freeze(db, R, "9.0.1")
        self.assertEqual(C["ada"].get(RUN).status_code, 200)
        self.assertEqual(C["ada"].get(RUN).json()["freeze"]["run"], R)
        self.assertEqual(C["ada"].post("/api/settings/install/updates.check", json={"value": False}, headers=H).status_code, 405)
        self.assertEqual(C["ada"].put("/api/settings/install/updates.check", json={"value": False}, headers=H).status_code, 503)
        # the freeze lets Cancel through, but only to an admin: everyone else is refused as always
        for c, code in ((C["vera"], 403), (C["olive"], 403), (client(), 401)):
            self.assertEqual(c.post(CANCEL_PATH, headers=H).status_code, code)
        self.assertEqual(C["ada"].post(CANCEL_PATH).status_code, 403, "the cross-site check too")
        self.assertEqual(db.execute("SELECT state FROM update_runs WHERE run=?", (R,)).fetchone()[0], "backing_up")
        self.assertFalse(os.path.exists(box("cancel.json")))
        r = C["ada"].post(CANCEL_PATH, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["run"]["state"], r.json()["freeze"]), ("cancelled", None))
        self.assertIsNone(updater.frozen())
        r = C["ada"].post(CANCEL_PATH, headers=H)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, NOTHING))


# ---------------------------------------------------------------- (F7) every background writer pauses

class Pauses(unittest.TestCase):
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_every_thread_is_classified(self):
        from server import diagnostic, updater
        self.assertEqual(set(updater.PAUSES) | set(updater.EXEMPT), set(diagnostic.THREAD_NAMES),
                         "a new thread pauses for an update's freeze (PAUSES) or says why it needn't (EXEMPT)")
        self.assertEqual(set(updater.PAUSES) & set(updater.EXEMPT), set())

    def test_each_pausing_thread_checks_the_freeze_where_it_writes(self):
        from server import updater
        for thread, path in updater.PAUSES.items():
            with open(os.path.join(ROOT, "server", path)) as f:
                src = f.read()
            self.assertTrue(any(x in src for x in ("updater.pauses(", "updater.hold(", "updater.frozen()")), f"{thread}: {path}")

    def test_the_loops_skip_while_frozen(self):
        from server import backup_jobs, notify, ocr, sync, updater, updates
        from server.directory import update as directory_update
        turns = {"sync": (sync.run_due, (), 0), "notify": (notify.tick, (), None), "ocr": (ocr._turn, (self.db,), ocr.TICK),
                 "backups": (backup_jobs._scheduled, (), None), "directory": (directory_update._turn, (), None)}
        for name, (fn, _, _) in turns.items():
            self.assertTrue(getattr(fn, "_pauses", None), f"{name}: a turn that pauses")
        updater.freeze(self.db, R, "9.0.1")
        install(self.db, "updates.check", True)
        dbm.meta_set(self.db, "updates.latest", json.dumps({"checked": 0}))   # a check due
        # weakened: each turn's first read of the database, made to fail, and OCR's two steps spied on: none may run
        with (mock.patch.object(dbm, "connect", side_effect=AssertionError("ran while frozen")),
              mock.patch.object(ocr.doc_sha, "step", return_value=False) as hashing,   # weakened: spied on, never to run
              mock.patch.object(ocr, "available", return_value=True),   # weakened: OCR as if installed: only the freeze stops it
              mock.patch.object(ocr, "step", return_value=False) as reading,   # weakened: spied on, never to run
              mock.patch.object(settings, "connected_sources", return_value=True)):   # weakened: sources on, so only the freeze stops it
            for name, (fn, args, skipped) in turns.items():
                self.assertEqual(fn(*args), skipped, name)
                self.assertEqual(updater.busy(), [], name)
            self.assertFalse(hashing.called or reading.called, "no document read or hashed while frozen")
            before = {t.ident for t in threading.enumerate()}
            updates.maybe_check(self.db)
        self.assertEqual([t.name for t in threading.enumerate() if t.ident not in before], [], "no update check while frozen")
        self.assertEqual(updates._running, [])

    def test_an_off_site_run_waits_for_the_freeze(self):   # (train 5: off-site 3, #156, under updater 2's freeze)
        from server import offsite_jobs, updater
        self.assertEqual(offsite_jobs._turn._pauses, "off-site copies")
        self.addCleanup(self.db.execute, "DELETE FROM offsite_runs")
        rid = offsite_jobs.submit(self.db, "list", actor="zq7 fictional admin")
        updater.freeze(self.db, R, "9.0.1")
        with mock.patch.object(offsite_jobs, "run", side_effect=AssertionError("ran while frozen")):   # weakened: a spy that fails if a run starts
            self.assertIsNone(offsite_jobs._turn())
            self.assertEqual(updater.busy(), [])
        self.assertEqual(self.db.execute("SELECT state FROM offsite_runs WHERE id=?", (rid,)).fetchone()[0], "queued",
                         "kept for the first look after the freeze")
        updater.thaw(self.db)
        with (mock.patch.object(offsite_jobs, "run") as ran,   # weakened: a spy: only whether the queued run starts
              mock.patch.object(offsite_jobs, "run_due", return_value=[])):   # weakened: nothing due, only what was queued
            offsite_jobs._turn()
        ran.assert_called_once_with(rid)

    def test_an_off_site_run_under_way_goes_back_to_the_queue(self):   # (off-site 4, Q5 a)
        """An upload under way when the freeze begins stops between parts (its multipart upload aborted) and goes back
        to the queue: no failure, no message, no try counted; sent at the first look after the thaw."""
        from server import backup, offsite, offsite_jobs, offsite_s3, updater
        from tests import fakes3
        fake = fakes3.FakeS3()
        fake.start()
        self.addCleanup(fake.stop)
        keys = [k for k in settings.SETTINGS if k.startswith("offsite.")]

        def tidy():
            settings.clear(self.db, keys, "install")
            settings.forget_saved()
            for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.KEYS_META, offsite.UID_META, offsite.LOCK_META):
                dbm.meta_set(self.db, k, None)
            for t in ("offsite_runs", "offsite_copies"):
                self.db.execute(f"DELETE FROM {t}")
            self.db.execute("DELETE FROM activity WHERE action LIKE 'offsite.%'")
            for p in backup.list_backups():
                os.remove(p)
        self.addCleanup(tidy)
        for k, v in {"kind": "s3", "endpoint": fake.url, "region": fakes3.REGION, "bucket": fakes3.BUCKET,
                     "prefix": "sanguity", "addressing": "path", "check": "off"}.items():
            settings.put(self.db, "offsite." + k, v)
        settings.forget_saved()
        offsite.set_storage_secret(self.db, {"access_key_id": fakes3.ACCESS_KEY_ID, "secret": fakes3.SECRET})
        offsite.set_recovery_entropy(self.db, bytes(range(16)))
        backup.create(config.BACKUP_DIR)

        def freeze_after_part_1(fake, bucket, key, query):
            if query.get("partNumber") == "1":
                db = dbm.connect()
                try:
                    updater.freeze(db, R, "9.0.1")
                finally:
                    db.close()
        fake.on_put = freeze_after_part_1
        rid = offsite_jobs.submit(self.db, "upload", actor="zq7 fictional admin")
        retry = offsite_jobs._retry_at(self.db)
        with (mock.patch.object(offsite_s3, "PART", 4 << 10),   # weakened: 16 MB parts are too slow for a unit test; the logic is the same
              mock.patch.object(offsite_s3, "SINGLE_MOST", 8 << 10)):   # weakened: as PART
            offsite_jobs._turn()
            self.assertIsNotNone(updater.frozen())
            r = self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone()
            self.assertEqual((r["state"], r["stage"], r["message"], r["started"], r["done"], r["total"], r["finished"]),
                             ("queued", None, None, None, None, None, None))
            self.assertEqual(len(fake.seen("PUT", "part")), 1, "stopped after the first part")
            self.assertEqual(len(fake.seen("DELETE", "abort")), 1, "the multipart upload aborted")
            self.assertEqual(fake.uploads, {})
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM activity WHERE action='offsite.fail'").fetchone()[0], 0)
            self.assertEqual(offsite_jobs._retry_at(self.db), retry)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM offsite_runs").fetchone()[0], 1, "nothing else ran")
            fake.on_put = None
            updater.thaw(self.db)
            offsite_jobs._turn()
        r = self.db.execute("SELECT * FROM offsite_runs WHERE id=?", (rid,)).fetchone()
        self.assertEqual((r["state"], r["message"]), ("done", None))
        name = os.path.basename(backup.list_backups()[-1])
        self.assertIn(f"sanguity/{name}.sge", fake.keys())

    def test_an_update_check_under_way_is_waited_for(self):   # (review M9) its write of what it found, counted
        from server import updater, updates
        install(self.db, "updates.check", True)
        dbm.meta_set(self.db, "updates.latest", json.dumps({"checked": 0}))   # a check due
        started, go = threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def held(db, *a, **kw):
            started.set()
            go.wait(10)
        before = {t.ident for t in threading.enumerate()}
        # weakened: the check's request to GitHub, held open (no network here)
        with mock.patch.object(updates, "check", side_effect=held):
            updates.maybe_check(self.db)
            self.assertTrue(started.wait(10))
            self.assertEqual(updater.busy(), ["the update check"], "the freeze's backup waits for it")
            go.set()
            for t in threading.enumerate():
                if t.ident not in before and t.name == "sanguity-update-check":
                    t.join(10)
        self.assertEqual(updater.busy(), [])

    def test_the_jobs_worker_waits(self):
        from server import jobs
        self.assertIn('updater.hold("an import")', inspect.getsource(jobs._work))


# ---------------------------------------------------------------- the way out by hand: server.manage update --end

ENDED_BY_HAND = "Ended by hand from the command line."
NAME = "sanguity-backup-20261218-031500.tar.gz"


class EndByHand(unittest.TestCase):
    """(Review I3, the lead's ruling) A run the runner took and never finished holds the freeze through restarts and
    restores: `python -m server.manage update --end` ends it as failed, lifts the freeze and clears what it left in
    the mailbox, after a typed yes; never while the runner shows a sign of work; one activity entry."""
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        self.T = dbm.now()

    def stuck(self, state="applying", quiet=3600):
        """Row R left in state, the freeze on, the runner's last sign quiet seconds ago: it took backup.json then,
        wrote its status, and went silent. The updater itself answers (a fresh heartbeat: no sign of the runner)."""
        from server import updater
        at = self.T - quiet
        row(self.db, state, created=at - 600, backup=NAME)
        updater.freeze(self.db, R, "9.0.1", now=at)
        handed = {"protocol": 1, "id": R, "name": NAME, "schema": len(dbm.SCHEMA), "ok": True, "at": at}
        put("request.json", {"protocol": 1, "id": R, "to": "9.0.1", "digest": A, "updater_digest": U, "at": at - 600})
        if state in ("applying", "rolling_back"):
            put("taken.json", handed)
            put("started.json", {"protocol": 1, "id": R, "version": "9.0.1", "schema": len(dbm.SCHEMA), "at": at})
            status(R, state, at=at, stage="Starting the new version")
        elif state == "backing_up":
            put("backup.json", handed)
            status(R, "ready_for_backup", at=at)
        heartbeat()

    def end(self, *flags, typed=None):
        """server.manage update --end with flags; typed: the answer at its prompt (on a terminal), else none."""
        from server import manage
        out = io.StringIO()
        # weakened: a terminal answering the prompt, which a test can't be
        with contextlib.redirect_stdout(out), mock.patch.object(sys.stdin, "isatty", return_value=typed is not None), \
                mock.patch("builtins.input", return_value=typed or ""):
            manage.run(["update", "--end", *flags])
        return out.getvalue()

    def refused(self, *flags, typed=None):
        with self.assertRaises(SystemExit) as stop:
            self.end(*flags, typed=typed)
        return str(stop.exception.code)

    def entries(self):
        return self.db.execute("SELECT COUNT(*) FROM activity").fetchone()[0]

    def unchanged(self, state="applying"):
        from server import updater
        self.assertEqual(self.db.execute("SELECT state FROM update_runs WHERE run=?", (R,)).fetchone()[0], state)
        self.assertEqual(updater.frozen()["run"], R)
        self.assertIsNotNone(dbm.meta_get(self.db, "update.freeze"))
        self.assertFalse(os.path.exists(box("cancel.json")))

    def test_ends_a_run_stuck_applying(self):
        from server import updater
        db = self.db
        self.stuck()
        before = self.entries()
        said = self.end("--yes")
        r = db.execute("SELECT state, message, finished FROM update_runs WHERE run=?", (R,)).fetchone()
        self.assertEqual(tuple(r[:2]), ("failed", ENDED_BY_HAND))
        self.assertIsNotNone(r[2])
        self.assertIsNone(dbm.meta_get(db, "update.freeze"), "the freeze lifted")
        self.assertIsNone(updater.frozen())
        self.assertEqual(self.entries(), before + 1, "one activity entry")
        e = last(db, "update.fail")
        self.assertEqual((e["actor"], e["detail"]), ("command line", {"from": "9.0.0", "to": "9.0.1", "stage": "applying",
                                                                       "why": ENDED_BY_HAND}))
        for name in ("request.json", "taken.json", "started.json", "backup.json", "withdrawn.json"):
            self.assertFalse(os.path.exists(box(name)), f"{name} cleared")
        self.assertEqual(read("cancel.json")["id"], R, "the updater told to stand down")
        self.assertEqual(read("status.json")["state"], "applying", "the updater's own files left to it")
        self.assertTrue(os.path.exists(box("heartbeat.json")))
        self.assertIn("Ended the update from 9.0.0 to 9.0.1 as failed", said)
        self.assertIn(NAME, said, "it names the backup made before it")
        # a running app (another process: its freeze in memory) lifts it at its next poll
        updater._frozen = {"run": R, "to": "9.0.1", "at": self.T}
        self.assertFalse(updater.step(db))
        self.assertIsNone(updater.frozen())

    def test_asks_for_a_typed_yes(self):
        self.stuck()
        self.assertIn("Nothing changed", self.refused())   # no terminal, no --yes
        self.unchanged()
        self.assertIn("Nothing changed", self.refused(typed="no"))
        self.unchanged()
        said = self.end(typed="yes")
        self.assertIn("Ended the update", said)
        self.assertEqual(self.db.execute("SELECT state FROM update_runs").fetchone()[0], "failed")

    def test_refuses_while_the_runner_shows_a_sign_of_work(self):
        self.stuck(quiet=240)   # its status 4 minutes ago
        said = self.refused("--yes")
        self.assertIn("4 minutes ago", said)
        self.assertIn("status.json", said, "how to tell")
        self.unchanged()
        self.assertTrue(os.path.exists(box("taken.json")))
        status(R, "applying", at=self.T - 3600)   # its status old, but the backup handed over a minute ago
        put("taken.json", {**read("taken.json"), "at": self.T - 60})
        self.assertIn("1 minute ago", self.refused("--yes"))
        self.unchanged()

    def test_applying_waits_out_the_runners_longest_silence(self):   # (re-review N1)
        """The runner writes applying, then waits up to 20 minutes for the new version (design §5.3 step 4: up --wait
        --wait-timeout 1200): once it applies or rolls back, 30 minutes, not 15."""
        for state in ("applying", "rolling_back"):
            with self.subTest(state):
                reset()
                self.stuck(state=state, quiet=25 * 60)
                said = self.refused("--yes")
                self.assertIn("25 minutes ago", said)
                self.assertIn("30 minutes", said)
                self.assertIn("its runner writes its status every minute", said)
                self.unchanged(state)
        reset()
        self.stuck(quiet=31 * 60)
        self.assertIn("Ended the update", self.end("--yes"))

    def test_before_it_applies_fifteen_minutes_are_enough(self):
        self.stuck(state="backing_up", quiet=16 * 60)   # the backup handed over 16 minutes ago, not taken
        self.assertIn("Ended the update", self.end("--yes"))

    def test_started_json_is_a_sign_of_life(self):   # (re-review N1) the new version started on it 10 minutes ago
        self.stuck(quiet=3600)
        put("started.json", {**read("started.json"), "at": self.T - 600})
        self.assertIn("10 minutes ago", self.refused("--yes"))
        self.unchanged()
        self.assertTrue(os.path.exists(box("started.json")), "left for the runner's verify step")

    def test_refuses_with_a_sign_it_cant_read(self):   # (re-review N1) never skipped
        self.stuck(quiet=3600)
        status(R, "applying", at=self.T - 60)
        os.chmod(box("status.json"), 0)   # a runner that didn't hand it to the app's user
        said = self.refused("--yes")
        self.assertIn("status.json", said)
        self.assertIn("not one Sanguity reads", said)
        self.unchanged()
        os.chmod(box("status.json"), 0o600)
        put("status.json", {"protocol": 1, "id": R, "state": "applying", "at": self.T - 60, "progress": 40})
        self.assertIn("not one Sanguity reads", self.refused("--yes"), "a key protocol 1 hasn't")
        self.unchanged()
        status(R, "applying", at=self.T - 3600)
        os.chmod(box("started.json"), 0)
        self.assertIn("started.json", self.refused("--yes"))
        self.unchanged()

    def test_refuses_without_the_folder(self):   # (re-review N1) moved away: its signs can't be read
        self.stuck(quiet=600)
        os.rename(box(), box() + ".elsewhere")
        self.addCleanup(shutil.rmtree, box() + ".elsewhere", True)
        said = self.refused("--yes")
        self.assertIn("isn't there", said)
        self.assertEqual(self.db.execute("SELECT state FROM update_runs").fetchone()[0], "applying")
        self.assertIsNotNone(dbm.meta_get(self.db, "update.freeze"))

    def test_a_time_ahead_of_the_clock_is_left_out_and_said(self):   # (re-review N1) never blocking for good
        self.stuck(quiet=3600)
        status(R, "applying", at=(self.T - 3600) * 1000)   # milliseconds: far ahead, read as seconds
        said = self.end("--yes")
        self.assertIn("ahead of this server's clock", said)
        self.assertIn("status.json", said)
        self.assertIn("Ended the update", said)

    def test_a_time_just_ahead_still_counts(self):   # (another clock a little ahead: within a minute, it's now)
        self.stuck(quiet=3600)
        status(R, "applying", at=self.T + 30)
        self.assertIn("1 minute ago", self.refused("--yes"))
        self.unchanged()

    def test_refuses_with_the_folder_odd(self):
        self.stuck()
        os.chmod(box(), 0o770)
        self.addCleanup(os.chmod, box(), 0o700)
        said = self.refused("--yes")
        self.assertIn("isn't as setup makes it", said)
        self.assertIn("chmod 700", said, "how to put it right")
        self.unchanged()

    def test_leaves_one_the_updater_said_ended_to_the_app(self):
        self.stuck()
        status(R, "rolled_back", at=self.T - 3600, message=HEALTH)
        said = self.refused("--yes")
        self.assertIn("The updater says this update ended (rolled back): start the app", said)
        self.unchanged()

    def test_withdraws_a_backup_handed_over(self):
        self.stuck(state="backing_up")
        self.end("--yes")
        self.assertFalse(os.path.exists(box("backup.json")), "the runner can't take it now")
        self.assertFalse(os.path.exists(box("request.json")))
        self.assertEqual(read("cancel.json")["id"], R)
        self.assertEqual(self.db.execute("SELECT state FROM update_runs").fetchone()[0], "failed")

    def test_nothing_under_way(self):
        from server import updater
        db = self.db
        row(db, "done")
        before = self.entries()
        self.assertIn("There's no update under way.", self.end("--yes"))
        self.assertEqual(self.entries(), before)
        updater.freeze(db, R, "9.0.1")   # a freeze no open run holds
        said = self.end("--yes")
        self.assertIn("There's no update under way.", said)
        self.assertIn("freeze", said)
        self.assertIsNone(dbm.meta_get(db, "update.freeze"))
        self.assertIsNone(updater.frozen())

    def test_the_usage_says_it(self):
        from server import manage
        self.assertIn("update --end [--yes]", manage.__doc__)
        for argv in (["update"], ["update", "--end", "--now"], ["update", "--stop"]):
            with self.assertRaises(SystemExit) as stop:
                manage.run(argv)
            self.assertEqual(stop.exception.code, manage.__doc__, argv)


# ---------------------------------------------------------------- restore --rollback

REFUSED = ("This backup wasn't made by a one-click update that's still under way, so --rollback won't restore it: "
           "restore it without --rollback.")
NOT_TODAY = ("Today's database doesn't have the update this backup was made for under way, nor as its newest update, "
             "stuck (it ended, or isn't there, or names another backup), so --rollback won't restore it: restore it "
             "without --rollback, which keeps today's accounts and access.")   # owner OK 2026-12-18 (updater 4, C1)
NO_TODAY = ("Today's database here can't be read as this install's (it's missing, damaged, empty or another install's), "
            "so --rollback can't tell whether the update this backup was made for is under way, and won't restore it: "
            "restore it without --rollback, which puts all of this backup in place, its accounts and access too, as "
            "disaster recovery does.")


class Rollback(unittest.TestCase):
    n = 0

    def setUp(self):
        reset()
        clear_backups()
        self.addCleanup(reset)
        self.addCleanup(clear_backups)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def made_before_update(self, state="backing_up", name_it=True):
        """The backup an update made just before it (row R, the freeze, the backup named first), and a data folder of
        its own holding today's database as the new version left it: a profile and a table of its own, an entry
        logged since, its schema a step on. Returns (that folder, the backup's path, its name)."""
        from server import backup, updater
        db = self.db
        row(db, state)
        updater.freeze(db, R, "9.0.1")
        name = backup.new_name()
        if name_it:
            db.execute("UPDATE update_runs SET backup=? WHERE run=?", (name, R))
        path = backup.create(name=name)
        Rollback.n += 1
        folder = os.path.join(TMP, f"rb-{Rollback.n}")
        os.makedirs(folder)
        self.addCleanup(shutil.rmtree, folder, True)
        src, dst = sqlite3.connect(os.path.join(DATA, "sanguity.db")), sqlite3.connect(os.path.join(folder, "sanguity.db"))
        src.backup(dst)
        src.close()
        dst.execute("INSERT INTO profiles(name, created) VALUES('Made by 9.0.1 (fictional)', 1)")
        dst.execute("INSERT INTO activity(at, profile_id, actor_id, actor, action) VALUES(?, ?, ?, 'ada', 'view')",
                    (dbm.now(), PID[0], UID["ada"]))
        dst.execute("CREATE TABLE made_by_9_0_1(x)")
        dst.execute(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")
        dst.commit()
        dst.close()
        return folder, path, name

    def rollback(self, folder, path, *flags):
        from server import backup, manage
        out = io.StringIO()
        # weakened: the app stopped there; a data folder of its own
        with mock.patch.object(backup, "_app_is_running", return_value=False), contextlib.redirect_stdout(out), \
                mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db")):
            manage.run(["restore", *(flags or ("--rollback",)), path, "--yes"])
        con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
        self.addCleanup(con.close)
        return out.getvalue(), con

    def test_rollback_restores_all_with_todays_data_aside(self):
        folder, path, name = self.made_before_update()
        said, con = self.rollback(folder, path)
        self.assertIn("Restored, going back from the update.", said)
        self.assertIn("Everyone was signed out", said)
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        names = [r[0] for r in con.execute("SELECT name FROM profiles")]
        self.assertIn("Olive (fictional)", names)
        self.assertNotIn("Made by 9.0.1 (fictional)", names)
        self.assertIsNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='made_by_9_0_1'").fetchone())
        self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT state, backup FROM update_runs WHERE run=?", (R,)).fetchone(), ("backing_up", name))
        self.assertEqual(json.loads(con.execute("SELECT v FROM meta WHERE k='update.freeze'").fetchone()[0])["run"], R,
                         "the freeze as it was: the old version, started, finishes the run")
        aside = [d for d in os.listdir(folder) if d.startswith("before-restore-")]
        self.assertEqual(len(aside), 1)
        old = sqlite3.connect(os.path.join(folder, aside[0], "sanguity.db"))
        self.addCleanup(old.close)
        self.assertEqual(old.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA) + 1, "today's, from the newer version")
        self.assertIn(os.path.join(folder, aside[0]), said)
        at, actor, action, detail = con.execute("SELECT at, actor, action, detail FROM activity ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((actor, action), ("command line", "backup.restore"))
        self.assertEqual(json.loads(crypto.dec(detail)), {"name": name, "kept": False, "rollback": R})

    def test_a_rollback_stopped_part_way_goes_on_when_run_again(self):
        """The updater restarted while its restore was moving files runs the same command again: today's database is put
        back first, so the update is seen to be under way and the restore goes on (it was refused: no database)."""
        from server import backup
        folder, path, name = self.made_before_update()
        aside = os.path.join(folder, "before-restore-20261218-031600")
        os.makedirs(aside)
        with mock.patch.object(config, "DATA_DIR", folder):   # as a kill leaves it, the database moved and none in its place
            backup._note({"backup": name, "aside": os.path.basename(aside), "existed": ["sanguity.db"], "moved": ["sanguity.db"]})
        os.rename(os.path.join(folder, "sanguity.db"), os.path.join(aside, "sanguity.db"))
        said, con = self.rollback(folder, path)
        self.assertIn("Restored, going back from the update.", said)
        self.assertIn("1 activity entries made since were kept", said)
        self.assertNotIn("Made by 9.0.1 (fictional)", [r[0] for r in con.execute("SELECT name FROM profiles")])
        self.assertFalse(os.path.exists(aside))
        [kept] = [d for d in os.listdir(folder) if d.startswith("before-restore-")]
        old = sqlite3.connect(os.path.join(folder, kept, "sanguity.db"))
        self.addCleanup(old.close)
        self.assertIn("Made by 9.0.1 (fictional)", [r[0] for r in old.execute("SELECT name FROM profiles")])

    def test_carries_todays_activity(self):
        folder, path, name = self.made_before_update()
        said, con = self.rollback(folder, path)
        rows = con.execute("SELECT profile_id, actor_id, actor, action FROM activity ORDER BY id DESC LIMIT 2").fetchall()
        self.assertEqual(rows[1], (PID[0], UID["ada"], "ada", "view"), "today's entry since the backup, before the restore's")
        self.assertEqual(rows[0][2:], ("command line", "backup.restore"))
        self.assertIn("1 activity entries made since were kept", said)

    def refused(self, folder, path, said=REFUSED):
        today = os.path.join(folder, "sanguity.db")
        before = None
        if os.path.exists(today):
            with open(today, "rb") as f:
                before = f.read()
        with self.assertRaises(SystemExit) as stop:
            self.rollback(folder, path)
        self.assertEqual(str(stop.exception.code), said)
        self.assertEqual([d for d in os.listdir(folder) if d.startswith("before-restore-")], [])
        if before is None:
            self.assertFalse(os.path.exists(today), "nothing restored")
        else:
            with open(today, "rb") as f:
                self.assertEqual(f.read(), before, "today's database untouched")

    def today(self, folder, sql, *args):
        con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
        con.execute(sql, args)
        con.commit()
        con.close()

    def test_refuses_once_the_update_ended(self):   # (review I2) the backup's own database names its run open, always
        folder, path, name = self.made_before_update()
        self.today(folder, "UPDATE update_runs SET state='done', finished=1 WHERE run=?", R)
        self.refused(folder, path, NOT_TODAY)

    def test_a_stuck_run_newest_today_is_gone_back_from(self):   # (updater 4, C1)
        """An app started on the new version read stuck and ended the run before the way back by hand: today's newest
        run, ended stuck, naming this backup, is gone back from as one under way."""
        folder, path, name = self.made_before_update()
        self.today(folder, "UPDATE update_runs SET state='stuck', finished=1 WHERE run=?", R)
        said, con = self.rollback(folder, path)
        self.assertIn("Restored, going back from the update.", said)
        self.assertEqual(con.execute("SELECT state, backup FROM update_runs WHERE run=?", (R,)).fetchone(), ("backing_up", name))
        self.assertEqual(len([d for d in os.listdir(folder) if d.startswith("before-restore-")]), 1, "today's moved aside")

    def test_a_stuck_run_not_the_newest_is_refused(self):
        folder, path, name = self.made_before_update()
        self.today(folder, "UPDATE update_runs SET state='stuck', finished=1 WHERE run=?", R)
        self.today(folder, "INSERT INTO update_runs(run, from_version, to_version, state, created_name, created, finished) "
                           "VALUES('1f0e0d0c-0b0a-4908-8706-050403020100', '9.0.0', '9.0.2', 'failed', 'ada', 2, 3)")
        self.refused(folder, path, NOT_TODAY)

    def test_a_stuck_run_naming_another_backup_is_refused(self):
        folder, path, name = self.made_before_update()
        self.today(folder, "UPDATE update_runs SET state='stuck', finished=1, backup='sanguity-backup-20261218-031500.tar.gz' "
                           "WHERE run=?", R)
        self.refused(folder, path, NOT_TODAY)

    def test_from_the_next_versions_database(self):   # (updater 4, R2-3)
        """A rollback runs the release before's code (this one) on the next version's database: its schema a step on, a
        table of its own, and its pepper sealed again (the same pepper, another text). Accepted; the backup's in place."""
        folder, path, name = self.made_before_update()
        con = sqlite3.connect(os.path.join(folder, "sanguity.db"))
        v = con.execute("SELECT v FROM meta WHERE k='pepper'").fetchone()[0]
        again = crypto.enc(crypto.dec(v))
        self.assertNotEqual(again, v)
        con.execute("UPDATE meta SET v=? WHERE k='pepper'", (again,))
        con.commit()
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA) + 1)
        self.assertIsNotNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='made_by_9_0_1'").fetchone())
        con.close()
        said, con = self.rollback(folder, path)
        self.assertIn("Restored, going back from the update.", said)
        self.assertIsNone(con.execute("SELECT 1 FROM sqlite_master WHERE name='made_by_9_0_1'").fetchone())
        self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))

    def test_the_pepper_is_sealed_as_the_release_before_reads_it(self):
        # (R2-3) a rollback runs the release before's code on this database: a new way of sealing the pepper makes
        # every automatic rollback refuse as another install's
        import base64
        v = dbm.meta_get(self.db, "pepper")
        self.assertTrue(v.startswith("enc:1:"), v[:8])
        self.assertEqual(crypto.FIELD, "enc:1:")
        self.assertEqual(len(base64.b64decode(crypto.dec(v))), 32)

    def test_refuses_when_today_names_another_backup(self):
        folder, path, name = self.made_before_update()
        self.today(folder, "UPDATE update_runs SET backup='sanguity-backup-20261218-031500.tar.gz' WHERE run=?", R)
        self.refused(folder, path, NOT_TODAY)

    def test_refuses_without_todays_run(self):
        folder, path, name = self.made_before_update()
        self.today(folder, "DELETE FROM update_runs WHERE run=?", R)
        self.refused(folder, path, NOT_TODAY)

    def test_refuses_without_a_database_of_today_it_can_read(self):
        folder, path, name = self.made_before_update()
        with open(os.path.join(folder, "sanguity.db"), "r+b") as f:
            f.write(b"not a database (fictional)" * 8)
        self.refused(folder, path, NO_TODAY)
        os.remove(os.path.join(folder, "sanguity.db"))
        self.refused(folder, path, NO_TODAY)

    def test_each_database_a_plain_restore_takes_as_none_is_said_so(self):   # (re-review N3)
        """Today's database in each form a restore without --rollback takes as none (_ready: damaged, empty, another
        install's): the refusal names disaster recovery, never "keeps today's accounts and access"."""
        def empty(p):
            open(p, "w").close()

        def no_tables(p):
            os.remove(p)
            c = sqlite3.connect(p)
            c.execute("PRAGMA user_version=1")
            c.commit()
            c.close()

        def unopenable(p):
            os.chmod(p, 0)

        def another_install(p):
            c = sqlite3.connect(p)
            c.execute("UPDATE meta SET v=? WHERE k='pepper'", (crypto.enc("another install's pepper (fictional)"),))
            c.commit()
            c.close()
        for form in (empty, no_tables, unopenable, another_install):
            with self.subTest(form.__name__):
                reset()
                folder, path, name = self.made_before_update()
                today = os.path.join(folder, "sanguity.db")
                form(today)
                with self.assertRaises(SystemExit) as stop:
                    self.rollback(folder, path)
                self.assertEqual(str(stop.exception.code), NO_TODAY)
                self.assertEqual([d for d in os.listdir(folder) if d.startswith("before-restore-")], [], "nothing moved")
                os.chmod(today, 0o600)
                said, con = self.rollback(folder, path, "--yes")   # the words' way
                self.assertIn("Restored.", said)
                self.assertNotIn("kept today's", said.lower())
                self.assertEqual(con.execute("SELECT state FROM update_runs WHERE run=?", (R,)).fetchone()[0], "backing_up",
                                 "all of it the backup's")
                con.close()

    def test_without_a_database_of_today_the_way_back_is_a_plain_restore(self):
        """The refusal's way back, end to end: restore without --rollback puts the backup made before the update in
        place, all of it the backup's (disaster recovery), whether today's database is unreadable or missing; and the
        app, started on it, finishes the run its backup cut short, lifting the freeze."""
        from server import updater
        for gone in ("unreadable", "missing"):
            with self.subTest(gone):
                reset()
                folder, path, name = self.made_before_update()
                today = os.path.join(folder, "sanguity.db")
                if gone == "unreadable":
                    with open(today, "r+b") as f:
                        f.write(b"not a database (fictional)" * 8)
                else:
                    os.remove(today)
                self.refused(folder, path, NO_TODAY)
                said, con = self.rollback(folder, path, "--yes")   # the words' way: without --rollback
                self.assertIn("Restored.", said)
                self.assertEqual(con.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
                names = [r[0] for r in con.execute("SELECT name FROM profiles")]
                self.assertIn("Olive (fictional)", names)
                self.assertNotIn("Made by 9.0.1 (fictional)", names)
                self.assertEqual(con.execute("SELECT username FROM users WHERE id=?", (UID["ada"],)).fetchone()[0], "ada",
                                 "the backup's accounts")
                self.assertEqual(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
                self.assertEqual(con.execute("SELECT state, backup FROM update_runs WHERE run=?", (R,)).fetchone(),
                                 ("backing_up", name))
                aside = [d for d in os.listdir(folder) if d.startswith("before-restore-")]
                self.assertEqual(len(aside), 1 if gone == "unreadable" else 0, "the unreadable one moved aside")
                con.close()
                # the app started on it (this data folder, its updater's folder as setup makes it, nothing offered
                # there): the run its backup cut short fails, the freeze lifts
                os.makedirs(os.path.join(folder, "updater"), mode=0o700)
                # weakened: a data folder of its own
                with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=today):
                    db = dbm.connect()
                    try:
                        updater._frozen = None
                        updater.at_start(db)
                        self.assertEqual(db.execute("SELECT state FROM update_runs WHERE run=?", (R,)).fetchone()[0],
                                         "failed")
                        self.assertIsNone(updater.frozen())
                        self.assertIsNone(dbm.meta_get(db, "update.freeze"))
                    finally:
                        db.close()

    def test_the_way_back_on_an_install_without_the_updaters_folder(self):   # (re-review R2-1)
        """The same way back on an install setup didn't make (no DATA_DIR/updater: a catalog app, a checkout): the app,
        started on it, keeps the freeze (backup.json may still be offered: a folder moved away keeps the updater's
        mount), the stage and the log saying where and how; once the folder is made as setup does, the next look ends
        the run and lifts the freeze."""
        from server import updater
        folder, path, name = self.made_before_update()
        today = os.path.join(folder, "sanguity.db")
        os.remove(today)
        said, con = self.rollback(folder, path, "--yes")   # the plain restore, as disaster recovery
        con.close()
        self.assertIn("Restored.", said)
        box_there = os.path.join(folder, "updater")
        self.assertFalse(os.path.lexists(box_there))
        # weakened: a data folder of its own
        with mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=today):
            db = dbm.connect()
            try:
                updater._frozen = None
                with self.assertLogs("sanguity.updater", logging.WARNING) as logged:
                    updater.at_start(db)
                self.assertEqual(updater.frozen()["run"], R, "frozen")
                self.assertEqual(tuple(db.execute("SELECT state, stage FROM update_runs WHERE run=?", (R,)).fetchone()),
                                 ("backing_up", CANT_WITHDRAW))
                lines = [l for l in logged.output if "couldn't be taken back" in l]
                self.assertEqual(len(lines), 1, logged.output)
                for words in (box_there, "isn't there", "chmod 700", "python -m server.manage update --end"):
                    self.assertIn(words, lines[0])
                os.makedirs(box_there, mode=0o700)   # made as setup does
                self.assertFalse(updater.step(db))
                self.assertEqual(db.execute("SELECT state FROM update_runs WHERE run=?", (R,)).fetchone()[0], "failed")
                self.assertIsNone(updater.frozen(), "lifted")
                self.assertIsNone(dbm.meta_get(db, "update.freeze"))
            finally:
                db.close()

    def test_refuses_another_backup(self):
        from server import backup
        folder, path, name = self.made_before_update()
        other = backup.create(name=backup.new_name())   # made since, no run names it
        self.refused(folder, other)

    def test_refuses_a_run_not_open(self):
        folder, path, name = self.made_before_update(state="failed")
        self.refused(folder, path)

    def test_refuses_a_backup_without_the_row(self):
        folder, path, name = self.made_before_update(name_it=False)
        self.refused(folder, path)

    def test_without_rollback_it_is_a_normal_restore(self):
        folder, path, name = self.made_before_update()
        try:
            said, con = self.rollback(folder, path, "--yes")
        except SystemExit as stop:
            said = str(stop.code)
        self.assertNotIn("going back", said.lower())
        from server import manage
        with self.assertRaises(SystemExit) as stop:
            manage.run(["restore", "--rolback", path, "--yes"])
        self.assertEqual(stop.exception.code, manage.__doc__, "a flag it doesn't know: refused, with what it takes")
        with self.assertRaises(SystemExit):
            manage.run(["restore", "--rollback", "--yes"])
        self.assertIn("restore --rollback ARCHIVE [--yes]", manage.__doc__)


class Page(unittest.TestCase):
    """What the page reads (#1598, updater 5): /api/me updating and update_ended, and dismissing the latter."""
    def setUp(self):
        reset()
        self.addCleanup(reset)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_me_says_updating_to_everyone(self):
        from server import updater
        db = self.db
        updater.freeze(db, R, "9.0.1")
        for n in PW:
            with self.subTest(n):
                r = C[n].get("/api/me")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["updating"], {"to": "9.0.1"})
        updater.thaw(db)
        for n in PW:
            with self.subTest(f"thawed {n}"):
                self.assertIsNone(C[n].get("/api/me").json()["updating"])

    def test_me_says_how_an_update_ended_to_admins_only(self):
        from server import updater
        db = self.db
        msg = "Sanguity 9.0.1 didn't start (fictional 1598). So Sanguity went back to 9.0.0."
        bk = "sanguity-backup-20261219-031500.tar.gz"
        r_row = row(db, "rolled_back", message=msg, backup=bk, finished=dbm.now())
        got = C["ada"].get("/api/me").json()["update_ended"]
        self.assertEqual(got, updater._public(r_row))
        self.assertEqual((got["state"], got["cancel"], got["message"]), ("rolled_back", False, msg))
        for n in ("olive", "eddie", "vera", "stan"):
            with self.subTest(n):
                self.assertIsNone(C[n].get("/api/me").json()["update_ended"])
        db.execute("UPDATE update_runs SET state='stuck' WHERE run=?", (R,))
        got = C["ada"].get("/api/me").json()["update_ended"]
        self.assertEqual(got["state"], "stuck")
        for st in ("done", "failed", "cancelled"):
            with self.subTest(st):
                db.execute("UPDATE update_runs SET state=? WHERE run=?", (st, R))
                self.assertIsNone(C["ada"].get("/api/me").json()["update_ended"])
        db.execute("UPDATE update_runs SET state='rolled_back' WHERE run=?", (R,))
        row(db, "requested", run=R2, created=dbm.now() + 1)
        self.assertIsNone(C["ada"].get("/api/me").json()["update_ended"], "a newer open run hides the older ended one")

    def test_seen_dismisses_it_for_every_admin(self):
        db = self.db
        row(db, "rolled_back", message="Went back (fictional 1598).", finished=dbm.now())
        r = C["ada"].post("/api/settings/install/updates/seen", json={"run": R}, headers=H)
        self.assertEqual((r.status_code, r.json()), (200, {"updated": None}))
        self.assertIsNone(C["ada"].get("/api/me").json()["update_ended"])
        self.assertEqual(dbm.meta_get(db, "update.dismissed"), R)
        row(db, "stuck", run=R2, message="Stuck (fictional 1598).", created=dbm.now() + 1, finished=dbm.now() + 1)
        self.assertEqual(C["ada"].get("/api/me").json()["update_ended"]["run"], R2)
        r = C["vera"].post("/api/settings/install/updates/seen", json={"run": R2}, headers=H)
        self.assertEqual(r.status_code, 403)
        self.assertEqual(dbm.meta_get(db, "update.dismissed"), R)

    def test_seen_with_nothing_ended_writes_nothing(self):
        db = self.db
        row(db, "done", finished=dbm.now())
        r = C["ada"].post("/api/settings/install/updates/seen", headers=H)
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(dbm.meta_get(db, "update.dismissed"))

    def test_seen_dismisses_only_the_shown_run(self):
        db = self.db
        now_t = dbm.now()
        row(db, "rolled_back", run=R, message="Went back (fictional 1598).", created=now_t, finished=now_t)
        row(db, "stuck", run=R2, message="Stuck (fictional 1598).", created=now_t + 1, finished=now_t + 1)
        r = C["ada"].post("/api/settings/install/updates/seen", json={"run": R}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(dbm.meta_get(db, "update.dismissed"))
        self.assertEqual(C["ada"].get("/api/me").json()["update_ended"]["run"], R2)
        r = C["ada"].post("/api/settings/install/updates/seen", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(dbm.meta_get(db, "update.dismissed"))
        self.assertEqual(C["ada"].get("/api/me").json()["update_ended"]["run"], R2)
        r = C["ada"].post("/api/settings/install/updates/seen", json={"run": R2}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(dbm.meta_get(db, "update.dismissed"), R2)
        self.assertIsNone(C["ada"].get("/api/me").json()["update_ended"])

    def test_a_restore_keeps_todays_dismissal(self):
        from server import backup
        self.assertIn("update.dismissed", backup.UPDATE_META)


class PageJS(unittest.TestCase):
    """www/js/gen-update.js poll ownership, duplicate-timer prevention, and refusal rendering."""

    PRE = r"""
var nextTimer = 1, TIMERS = new Map(), SAID = [], NODES = new Map();
var setTimeout = (fn, ms) => { const id = nextTimer++; TIMERS.set(id, {fn, ms}); return id; };
var clearTimeout = id => { TIMERS.delete(id); };
var requestAnimationFrame = () => {};
var location = {reload() {}};
var setRow = (a, b) => ({tag: 'row', kids: [a, b]});
var copyBtn = () => ({tag: 'button'});
var icon = n => ({tag: 'icon', n});
var present = (...k) => k.filter(Boolean);
var el = (tag, attrs, ...kids) => {
  attrs = attrs || {};
  const x = {tag, attrs, id: attrs.id || '', kids: kids.flat(Infinity).filter(Boolean),
    dataset: {}, childNodes: [], textContent: attrs.text || '', isConnected: true,
    contains() { return false; }, querySelector() { return null; }, focus() {},
    append(...c) {
      const flat = c.flat(Infinity).filter(Boolean);
      x.kids.push(...flat);
      const walk = n => { if (!n || typeof n !== 'object') return; if (n.id) NODES.set(n.id, n); for (const k of n.kids || []) walk(k); };
      for (const k of flat) walk(k);
    },
    replaceChildren(...c) {
      x.kids = c.flat(Infinity).filter(Boolean);
      if (x.id === 'guOne') {
        NODES.clear(); NODES.set('guOne', x);
        const walk = n => { if (!n || typeof n !== 'object') return; if (n.id) NODES.set(n.id, n); for (const k of n.kids || []) walk(k); };
        for (const k of x.kids) walk(k);
      }
    }};
  return x;
};
var guOne = el('div', {id: 'guOne'});
NODES.set('guOne', guOne);
document.getElementById = id => NODES.get(id) || null;
document.activeElement = null;
var $ = sel => sel.startsWith('#') && !sel.includes(' ') ? (NODES.get(sel.slice(1)) || null) : null;
var sayIn = (m, t, bad) => { if (m) SAID.push([m.id, t, !!bad]); };
var ask = async () => true;
var fresh = fn => fn();
var GI = {
  updates: {how: [{kind: 'release', title: 'Release', say: 's', commands: []}], latest: '9.0.1', current: '9.0.0'},
  oneclick: {available: true, updater: {fresh: true, version: '9.0.0'}, run: {run: 'r1', state: 'preparing', to: '9.0.1', from: '9.0.0', cancel: true}}
};
var CALL = null;
var call = (p, m, b) => CALL(p, m, b);
"""

    def test_no_duplicate_poll_timer(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          CALL = async () => ({run: {run: 'r1', state: 'preparing', to: '9.0.1', from: '9.0.0', cancel: true}, freeze: false});
          guPoll(true);
          await Promise.resolve();
          await Promise.resolve();
          return {timers: TIMERS.size, polling: GU.polling, hasTimer: GU.timer !== null, gen: GU.gen};
        })()""", ["gen-update.js"], self.PRE)
        self.assertEqual(out["timers"], 1)
        self.assertFalse(out["polling"])
        self.assertTrue(out["hasTimer"])
        self.assertGreaterEqual(out["gen"], 1)

    def test_stale_poll_does_not_clobber_cancel(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          let resolvePoll;
          CALL = async p => {
            if (p === 'settings/install/updates/run') return new Promise(r => { resolvePoll = r; });
            if (p === 'settings/install/updates/cancel') return {run: {run: 'r1', state: 'cancelled', to: '9.0.1', from: '9.0.0'}, freeze: false};
            if (p === 'settings/install/updates/oneclick') return {available: true, updater: {fresh: true, version: '9.0.0'}, run: {run: 'r1', state: 'cancelled', to: '9.0.1', from: '9.0.0'}};
            throw new Error('unexpected ' + p);
          };
          guPoll(true);
          const genBefore = GU.gen;
          await guCancel();
          const genAfter = GU.gen;
          resolvePoll({run: {run: 'r1', state: 'preparing', to: '9.0.1', from: '9.0.0', cancel: true}, freeze: true});
          await Promise.resolve();
          await Promise.resolve();
          return {
            state: GI.oneclick.run.state,
            said: GU.said && GU.said[0],
            watch: GU.watch,
            timers: TIMERS.size,
            genBumped: genAfter > genBefore,
          };
        })()""", ["gen-update.js"], self.PRE)
        self.assertEqual(out["state"], "cancelled")
        self.assertIn("was cancelled", out["said"] or "")
        self.assertIsNone(out["watch"])
        self.assertEqual(out["timers"], 0)
        self.assertTrue(out["genBumped"])

    def test_refused_apply_shows_msg_when_updater_is_null(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          CALL = async p => {
            if (p === 'settings/install/updates/apply') throw new Error('updater gone');
            if (p === 'settings/install/updates/oneclick') return {available: false, updater: null, run: null};
            throw new Error('unexpected ' + p);
          };
          await guApply('9.0.1');
          return {hasMsg: !!NODES.get('guMsg'), said: SAID};
        })()""", ["gen-update.js"], self.PRE)
        self.assertTrue(out["hasMsg"])
        self.assertIn(["guMsg", "Not updated: updater gone", True], out["said"])

    def test_offline_error_during_applying_enters_guWait(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          GI.oneclick.run.state = 'applying';
          NODES.set('guLive', el('div', {id: 'guLive'}));
          CALL = async () => { throw Object.assign(new Error("You're offline. This needs the server."), {offline: true}); };
          guPoll(true);
          await Promise.resolve();
          await Promise.resolve();
          const timers = [...TIMERS.values()].map(t => t.ms);
          return {
            waiting: GU.waiting,
            text: NODES.get('guWaiting')?.textContent || '',
            timers,
          };
        })()""", ["gen-update.js"], self.PRE)
        self.assertTrue(out["waiting"])
        self.assertEqual(out["text"], "Waiting for Sanguity to start again…")
        self.assertEqual(out["timers"], [5000])

    def test_offline_error_during_backing_up_enters_guWait_and_clears_cancel_and_msg(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          GI.oneclick.run.state = 'backing_up';
          NODES.set('guLive', el('div', {id: 'guLive'}));
          const cancelWrap = el('div', {id: 'guCancelWrap'}, el('button', {id: 'guCancel', text: 'Cancel'}));
          NODES.set('guCancelWrap', cancelWrap);
          NODES.set('guMsg', el('span', {id: 'guMsg', text: 'previous error'}));
          CALL = async () => { throw Object.assign(new Error("You're offline. This needs the server."), {offline: true}); };
          guPoll(true);
          await Promise.resolve();
          await Promise.resolve();
          const timers = [...TIMERS.values()].map(t => t.ms);
          return {
            waiting: GU.waiting,
            text: NODES.get('guWaiting')?.textContent || '',
            cancelKids: cancelWrap.kids.length,
            said: SAID,
            timers,
          };
        })()""", ["gen-update.js"], self.PRE)
        self.assertTrue(out["waiting"])
        self.assertEqual(out["text"], "Waiting for Sanguity to start again…")
        self.assertEqual(out["cancelKids"], 0)
        self.assertEqual(out["said"], [["guMsg", "", False]])
        self.assertEqual(out["timers"], [5000])

    def test_poll_error_cleared_after_good_poll(self):
        from tests.pagejs import page_js
        out = page_js(r"""(async () => {
          NODES.set('guMsg', el('span', {id: 'guMsg'}));
          let n = 0;
          CALL = async () => {
            n++;
            if (n === 1) throw new Error('temporary hiccup');
            return {run: {run: 'r1', state: 'preparing', to: '9.0.1', from: '9.0.0', cancel: true}, freeze: null};
          };
          guPoll(true);
          await Promise.resolve();
          await Promise.resolve();
          const afterErr = SAID.slice();
          const next = [...TIMERS.values()][0].fn;
          next();
          await Promise.resolve();
          await Promise.resolve();
          const afterOk = SAID.slice();
          guRefused = 'Not updated: busy';
          guDraw();
          SAID.length = 0;
          const next2 = [...TIMERS.values()][0].fn;
          next2();
          await Promise.resolve();
          await Promise.resolve();
          return {afterErr, afterOk, afterRefusedPoll: SAID.slice()};
        })()""", ["gen-update.js"], self.PRE)
        self.assertEqual(out["afterErr"], [["guMsg", "temporary hiccup", True]])
        self.assertEqual(out["afterOk"], [["guMsg", "temporary hiccup", True], ["guMsg", "", False]])
        self.assertEqual(out["afterRefusedPoll"], [])

    def test_updating_banner_removed_when_cancel_or_poll_ends(self):
        from tests.pagejs import page_js
        pre = self.PRE.replace(
            "contains() { return false; }, querySelector() { return null; }, focus() {},",
            "contains() { return false; }, querySelector() { return null; }, focus() {}, remove() { NODES.delete(this.id); },"
        ).replace(
            "NODES.clear(); NODES.set('guOne', x);",
            "const b = NODES.get('updatingBanner'); NODES.clear(); NODES.set('guOne', x); if (b) NODES.set('updatingBanner', b);"
        )
        out = page_js(r"""(async () => {
          NODES.set('updatingBanner', el('p', {id: 'updatingBanner'}));
          CALL = async p => {
            if (p === 'settings/install/updates/cancel') return {run: {run: 'r1', state: 'cancelled', to: '9.0.1', from: '9.0.0'}, freeze: null};
            if (p === 'settings/install/updates/oneclick') return {available: true, updater: {fresh: true, version: '9.0.0'}, run: {run: 'r1', state: 'cancelled', to: '9.0.1', from: '9.0.0'}, freeze: null};
            throw new Error('unexpected ' + p);
          };
          await guCancel();
          const afterCancel = !!NODES.get('updatingBanner');

          NODES.set('updatingBanner', el('p', {id: 'updatingBanner'}));
          GU.watch = 'r2';
          CALL = async p => {
            if (p === 'settings/install/updates/run') return {run: {run: 'r2', state: 'failed', to: '9.0.1', from: '9.0.0', message: 'nope'}, freeze: null};
            if (p === 'settings/install/updates/oneclick') return {available: true, updater: {fresh: true, version: '9.0.0'}, run: {run: 'r2', state: 'failed', to: '9.0.1', from: '9.0.0'}, freeze: null};
            throw new Error('unexpected ' + p);
          };
          guPoll(true);
          await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
          const afterFail = !!NODES.get('updatingBanner');

          NODES.set('updatingBanner', el('p', {id: 'updatingBanner'}));
          GU.watch = 'r3';
          CALL = async p => {
            if (p === 'settings/install/updates/run') return {run: {run: 'r3', state: 'failed', to: '9.0.1', from: '9.0.0', message: 'still frozen'}, freeze: {to: '9.0.1'}};
            if (p === 'settings/install/updates/oneclick') return {available: false, updater: {fresh: true, version: '9.0.0'}, run: {run: 'r3', state: 'failed', to: '9.0.1', from: '9.0.0'}, freeze: {to: '9.0.1'}};
            throw new Error('unexpected ' + p);
          };
          guPoll(true);
          await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
          const whileFrozen = !!NODES.get('updatingBanner');
          return {afterCancel, afterFail, whileFrozen};
        })()""", ["gen-update.js"], pre)
        self.assertFalse(out["afterCancel"])
        self.assertFalse(out["afterFail"])
        self.assertTrue(out["whileFrozen"])

    def test_nav_updating_banner_rechecks_me_each_minute(self):
        from tests.pagejs import page_js
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "www", "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        start = nav.find("let updatingTimer = null;")
        self.assertGreater(start, 0, "updatingBanner timer missing from www/js/nav.js")
        end = nav.index("document.addEventListener(\"DOMContentLoaded\"", start)
        snippet = nav[start:end]
        out = page_js(r"""(async () => {
          const NODES = new Map();
          const INTERVALS = new Map();
          const fetch = async () => ({ok: true}), background = () => ({});   // (healthz answers)
          let nextId = 1, calls = 0, answers = [{ok: true, updating: {to: '9.0.1'}}, {ok: false}, {ok: true, updating: null}];
          const el = (tag, attrs) => ({tag, id: attrs.id || '', textContent: attrs.text || '', remove() { NODES.delete(this.id); }});
          const main = {prepend(n) { NODES.set(n.id, n); }};
          const document = {querySelector: s => s === 'main' ? main : null, getElementById: id => NODES.get(id) || null};
          const setInterval = (fn, ms) => { const id = nextId++; INTERVALS.set(id, {fn, ms}); return id; };
          const clearInterval = id => INTERVALS.delete(id);
          const api = () => {
            const a = answers[calls++];
            if (!a.ok) return Promise.resolve({ok: false});
            return Promise.resolve({ok: true, json: async () => ({updating: a.updating})});
          };
        """ + snippet + r"""
          updatingBanner();
          const ms = [...INTERVALS.values()].map(x => x.ms);
          const fn = [...INTERVALS.values()][0].fn;
          const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
          fn(); await flush();
          const afterUpdating = !!NODES.get('updatingBanner');
          fn(); await flush();
          const afterErr = !!NODES.get('updatingBanner');
          fn(); await flush();
          const afterDone = !!NODES.get('updatingBanner');
          return {ms, calls, afterUpdating, afterErr, afterDone, left: INTERVALS.size};
        })()""", [])
        self.assertEqual(out["ms"], [60000])
        self.assertEqual(out["calls"], 3)
        self.assertTrue(out["afterUpdating"])
        self.assertTrue(out["afterErr"])
        self.assertFalse(out["afterDone"])
        self.assertEqual(out["left"], 0)

    def test_nav_updating_banner_asks_healthz_before_me(self):
        """An outage never asks me (a failed one turns the records page offline, offline.js); each me asked is marked a
        background request, so a page left open isn't use (#1063)."""
        from tests.pagejs import page_js
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "www", "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        start = nav.index("let updatingTimer = null;")
        snippet = nav[start:nav.index("document.addEventListener(\"DOMContentLoaded\"", start)]
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "www", "js", "util-app.js"), encoding="utf-8") as f:
            marked = next(line for line in f if line.startswith("const background = "))   # (the page's own)
        out = page_js(r"""(async () => {
          const NODES = new Map();
          let tick = null, health = null, answer = null, sent = [];
          const el = (tag, attrs) => ({tag, id: attrs.id, remove() { NODES.delete(this.id); }});
          const document = {querySelector: () => ({prepend(n) { NODES.set(n.id, n); }}), getElementById: id => NODES.get(id) || null};
          const setInterval = fn => { tick = fn; return 1; }, clearInterval = () => { tick = null; };
          const fetch = async (p, o) => { sent.push([p, o]); if (!health) throw new Error('down'); return health; };
          const api = async (p, o) => { sent.push([p, o]); return {ok: true, json: async () => answer}; };
        """ + marked + snippet + r"""
          updatingBanner();
          const round = async (h, a) => {
            health = h; answer = a; sent = [];
            tick?.();
            for (let i = 0; i < 12; i++) await Promise.resolve();
            return {bar: NODES.has('updatingBanner'), timer: !!tick, sent};
          };
          return {
            down: await round(null, {offline: true}),
            proxy: await round({ok: false}, {offline: true}),
            copy: await round({ok: true}, {offline: true}),
            updating: await round({ok: true}, {updating: {to: '9.0.1'}}),
            done: await round({ok: true}, {updating: null}),
          };
        })()""", [])
        health = ["api/healthz", {"cache": "no-store"}]
        me = ["me", {"headers": {"X-Sanguity-Background": "1"}}]
        self.assertEqual(out["down"], {"bar": True, "timer": True, "sent": [health]})
        self.assertEqual(out["proxy"], {"bar": True, "timer": True, "sent": [health]})
        self.assertEqual(out["copy"], {"bar": True, "timer": True, "sent": [health, me]})
        self.assertEqual(out["updating"], {"bar": True, "timer": True, "sent": [health, me]})
        self.assertEqual(out["done"], {"bar": False, "timer": False, "sent": [health, me]})

    def test_nav_update_ended_sends_shown_run_id(self):
        from tests.pagejs import page_js
        with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "www", "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        start = nav.index("function updateEnded(e) {")
        end = nav.index("/* nothing to go to but Log out", start)
        snippet = nav[start:end]
        out = page_js(r"""(async () => {
          let sent = null, removed = false, closeBtn = null;
          const el = (tag, attrs = {}, ...kids) => {
            const x = {tag, attrs, id: attrs.id || '', kids, onclick: attrs.onclick,
              contains: () => false, remove() { removed = true; }, append() {}};
            if (tag === 'button') closeBtn = x;
            return x;
          };
          const main = {prepend() {}, querySelector: () => null};
          const document = {querySelector: s => s === 'main' ? main : null, getElementById: () => null, activeElement: null};
          const MutationObserver = class { observe() {} disconnect() {} };
          const requestAnimationFrame = () => {};
          const sayIn = () => {};
          const api = (p, o) => { sent = {p, o}; return Promise.resolve({ok: true}); };
        """ + snippet + r"""
          updateEnded({run: 'run-abc', to: '9.0.1', state: 'rolled_back'});
          await closeBtn.onclick();
          return {sent, removed};
        })()""", [])
        self.assertEqual(out["sent"], {"p": "settings/install/updates/seen",
                                       "o": {"method": "POST", "body": '{"run":"run-abc"}'}})
        self.assertTrue(out["removed"])


if __name__ == "__main__":
    unittest.main()
