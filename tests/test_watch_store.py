"""The watch summary store (server/watch_store.py): Apple Health imports saved per profile, merged with a receiver's
daily.json, served by /api/profiles/{pid}/watch, included in "Export everything", and the manage command.

  python3 -m pytest tests/test_watch_store.py
"""
import atexit, base64, contextlib, errno, io, json, os, shutil, sys, tempfile, unittest, unittest.mock, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
if "server.config" not in sys.modules:   # alone; run with tests/test_api.py, the app is already set up there
    TMP = tempfile.mkdtemp(prefix="sanguity-watch-test-")
    atexit.register(shutil.rmtree, TMP, True)
    os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"),
                      SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), PASSWORD_MIN_LENGTH="12",
                      SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
    os.makedirs(os.path.join(TMP, "records"), exist_ok=True)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, atrest, config, crypto, cycle_tracking, db as dbm, ecg, export, history, main, manage, profiles as prof, ready, records, watch_store   # noqa: E402
from server.importers import apple_health   # noqa: E402

EXPORT_XML = os.path.join(ROOT, "tests", "fixtures", "apple_health", "apple_health_export", "export.xml")
H = {"X-Sanguity": "1"}
PW = "copper lantern harbor quietly"
WREN, OTTO = "watchstore-wren", "watchstore-otto"   # not names tests/test_api.py uses, when both run together


def summary(metrics=None, exercise=None, **top):
    return {"updated": "2024-01-01T00:00:00+00:00", "tz": "UTC", "last_payload": None, **top,
            "metrics": [{"key": k, "name": k, "unit": "u", "group": "Activity", "pts": sorted(p.items())}
                        for k, p in (metrics or {}).items()],
            "exercise": exercise or []}


def pts(s, key):
    return dict(next((m["pts"] for m in s["metrics"] if m["key"] == key), []))


def workout(start, key=None, minutes=30, kind="running"):
    x = {"start": start, "end": start, "name": kind.capitalize(), "kind": kind, "minutes": minutes}
    return {**x, "key": key} if key else x


class Store(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TestClient(main.app).__enter__()   # app start-up: database, key, pepper
        cls.db = dbm.connect()
        cls.uid, _ = accounts.create(cls.db, WREN, password=PW)
        accounts.create(cls.db, OTTO, password=PW)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        cls.ctx.__exit__(None, None, None)

    def profile(self, watch_file=None, viewer=None):
        pid = prof.create_profile(self.db, "Watch test", owner_id=None if viewer else self.uid, watch_file=watch_file)
        if viewer:
            self.db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (self.uid, pid, viewer))
        return pid

    def receiver_file(self, data):
        d = tempfile.mkdtemp(prefix="receiver-", dir=config.DATA_DIR)
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "daily.json")
        crypto.write_file(path, json.dumps(data).encode())
        return path

    def watch_file(self, pid):
        return self.db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0]

    # ---------------------------------------------------------------- saving
    def test_first_import_into_a_profile_without_a_watch_file(self):
        pid = self.profile()
        self.assertIsNone(watch_store.load(self.db, pid))
        imported = apple_health.parse({"export.xml": EXPORT_XML})["data"]["watch"]
        stored = watch_store.save_import(self.db, pid, imported)
        self.assertEqual(stored["path"], watch_store.own_path(pid))
        self.assertEqual(self.watch_file(pid), watch_store.own_path(pid))
        self.assertFalse(os.path.exists(watch_store.side_path(pid)))
        got = watch_store.load(self.db, pid)
        self.assertEqual(got["metrics"], imported["metrics"])
        self.assertEqual(got["exercise"], imported["exercise"])
        self.assertEqual((stored["days"], stored["workouts"]), (5, 2))   # 9, 10, 11 (home readings, #223), 12 and 13 March

    def test_file_on_disk_is_encrypted(self):
        pid = self.profile()
        watch_store.save_import(self.db, pid, summary({"steps": {"2024-03-09": 1234}}))
        path = watch_store.own_path(pid)
        self.assertTrue(crypto.file_is_encrypted(path))
        with open(path, "rb") as f:
            raw = f.read()
        self.assertNotIn(b"steps", raw)
        self.assertNotIn(b"2024-03-09", raw)
        self.assertEqual(pts(json.loads(crypto.read_file(path)), "steps"), {"2024-03-09": 1234})
        # inside the profile's folder: what encryption at rest re-seals, backups copy and deletion removes
        self.assertIn(path, list(atrest._files()))

    def test_beside_a_receiver_file_the_receiver_wins(self):
        rx = self.receiver_file(summary({"steps": {"2024-03-09": 5000, "2024-03-10": 6000}, "hr_rest": {"2024-03-10": 52}},
                                        [workout("2024-03-10T11:00:00+00:00", minutes=31)], last_payload="2024-03-11T08:00:00+00:00"))
        pid = self.profile(watch_file=rx)
        imported = summary({"steps": {"2024-03-08": 4000, "2024-03-09": 1200}, "weight": {"2024-03-09": 176.37}},
                           [workout("2024-03-10T07:00:00-04:00", "apple-health:workout:aaaa", 32),   # the same run
                            workout("2024-03-12T18:00:00-07:00", "apple-health:workout:bbbb", 45, "strength")])
        stored = watch_store.save_import(self.db, pid, imported)
        self.assertEqual(stored["path"], watch_store.side_path(pid))
        self.assertEqual(self.watch_file(pid), rx)   # still the receiver's
        self.assertFalse(os.path.exists(watch_store.own_path(pid)))
        got = watch_store.load(self.db, pid)
        self.assertEqual(pts(got, "steps"), {"2024-03-08": 4000, "2024-03-09": 5000, "2024-03-10": 6000})
        self.assertEqual(pts(got, "weight"), {"2024-03-09": 176.37})
        self.assertEqual(pts(got, "hr_rest"), {"2024-03-10": 52})
        self.assertEqual([(x["start"], x["minutes"]) for x in got["exercise"]],
                         [("2024-03-10T11:00:00+00:00", 31), ("2024-03-12T18:00:00-07:00", 45)])   # not twice
        self.assertEqual(got["last_payload"], "2024-03-11T08:00:00+00:00")
        with open(rx, "rb") as f:   # the receiver's file is never written to
            self.assertEqual(json.loads(crypto.unseal(f.read()))["exercise"][0]["minutes"], 31)

    def test_a_later_overlapping_import_replaces(self):
        pid = self.profile()
        watch_store.save_import(self.db, pid, summary(
            {"steps": {"2024-03-01": 100, "2024-03-02": 200}},
            [workout("2024-03-01T10:00:00+00:00", "apple-health:workout:1111", 20),
             workout("2024-03-02T10:00:00+00:00", "apple-health:workout:2222", 25)]))
        watch_store.save_import(self.db, pid, summary(
            {"steps": {"2024-03-02": 250, "2024-03-03": 300}},
            [workout("2024-03-02T10:00:00+00:00", "apple-health:workout:2222", 26),
             workout("2024-03-03T10:00:00+00:00", "apple-health:workout:3333", 40)]))
        got = watch_store.load(self.db, pid)
        self.assertEqual(pts(got, "steps"), {"2024-03-01": 100, "2024-03-02": 250, "2024-03-03": 300})
        self.assertEqual([(x["key"][-4:], x["minutes"]) for x in got["exercise"]], [("1111", 20), ("2222", 26), ("3333", 40)])

    def test_the_same_export_twice_changes_nothing(self):
        pid = self.profile()
        files = {"export.xml": EXPORT_XML}
        watch_store.save_import(self.db, pid, apple_health.parse(files)["data"]["watch"])
        first = watch_store.load(self.db, pid)
        watch_store.save_import(self.db, pid, apple_health.parse(files)["data"]["watch"])
        again = watch_store.load(self.db, pid)
        self.assertEqual((again["metrics"], again["exercise"]), (first["metrics"], first["exercise"]))

    def test_import_counts_days_of_activity_only(self):
        """#556: an import's own counts (for its history entry, with no job to say them) count days of activity data
        only, as jobs._watch_counts does (#534): a home reading's daily summary is counted as its reading, not as a day."""
        pid = self.profile()
        with dbm.transaction(self.db):
            iid = records.store(self.db, pid, {"events": [], "labs": [], "details": {}, "costs": []}, "manual", fmt="manual")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-03-03": 4000}, "bp_sys": {"2024-03-04": 118},
                                                           "body_temp": {"2024-03-05": 98.4}},
                                                          bp_readings=[["2024-03-04T08:00:00", 118, 76, None, "", "Typed in"]]), import_id=iid)
        self.assertEqual(watch_store.import_counts(pid, iid), {"watch_days": 1, "readings": 1})

    def test_an_undo_stopped_half_way(self):
        """The app ended before the undo was committed, or the disk was full as it was put back: the import keeps its days from the next
        start on. One that was committed doesn't."""
        real = crypto.write_file
        for how in ("ended", "full", "committed"):
            with self.subTest(how):
                pid = self.profile()
                with dbm.transaction(self.db):
                    ids = [records.store(self.db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload") for _ in range(2)]
                for iid, day in zip(ids, ("2024-01-01", "2024-01-02")):
                    watch_store.save_import(self.db, pid, summary({"steps": {day: 10}}), import_id=iid)
                was = watch_store.load(self.db, pid)
                self.db.execute("BEGIN IMMEDIATE")
                self.db.execute("DELETE FROM imports WHERE id=?", (ids[1],))
                finish = watch_store.forget_import(self.db, pid, ids[1])
                self.db.execute("COMMIT" if how == "committed" else "ROLLBACK")
                if how == "full":
                    crypto.write_file = lambda path, data: (_ for _ in ()).throw(OSError(28, "no room"))
                    try:
                        self.assertRaises(OSError, finish, False)
                    finally:
                        crypto.write_file = real
                watch_store.migrate(self.db)
                self.assertEqual(watch_store.load(self.db, pid), was if how != "committed" else {**was, "metrics": [{**was["metrics"][0], "pts": [["2024-01-01", 10]]}]})
                self.assertEqual(sorted(os.listdir(watch_store.imports_dir(pid))), [f"{i}.json" for i in (ids if how != "committed" else ids[:1])])

    def test_a_name_that_is_no_number(self):
        """A file called "²", which counts as a digit and is no number, stops neither a start nor a read."""
        pid = self.profile()
        for d in (watch_store.imports_dir(pid), cycle_tracking.imported_dir(pid)):
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "².json"), "w", encoding="utf-8") as f:
                f.write("{}")
        self.assertEqual(watch_store.layers(self.db, pid), [])
        watch_store.migrate(self.db)

    def test_what_a_save_that_failed_wrote_is_removed(self):
        """Its own summary and cycle records, the merged file as before; what an undo under way set aside stays."""
        from server import cycle_tracking
        pid = self.profile()
        with dbm.transaction(self.db):
            a = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-06-01": 100}}), import_id=a)
        before = watch_store.load(self.db, pid)
        os.makedirs(cycle_tracking.imported_dir(pid), exist_ok=True)
        undoing = cycle_tracking.imported_path(pid, a) + watch_store.UNDOING + "ab12"
        with self.assertRaises(OSError), dbm.transaction(self.db):
            b = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-06-02": 200}}), import_id=b)
            for p in (cycle_tracking.imported_path(pid, b), undoing):
                crypto.write_file(p, b"[]")
            raise OSError("made up for the test")
        watch_store.tidy_unsaved(self.db, pid)
        self.assertEqual(watch_store.load(self.db, pid), before)
        self.assertFalse(watch_store.has_import(pid, b))
        self.assertEqual(os.listdir(cycle_tracking.imported_dir(pid)), [os.path.basename(undoing)])
        self.assertTrue(watch_store.has_import(pid, a))

    def test_a_tidy_that_failed_is_done_at_the_next_start(self):
        """The merged file couldn't be written without a failed save's days: they aren't the next import's, and go at the next start."""
        pid = self.profile()

        def saved(day, fails=False):
            with dbm.transaction(self.db):
                iid = records.store(self.db, pid, {"events": []}, "upload", fmt="apple-health")
                if day:
                    watch_store.save_import(self.db, pid, summary({"steps": {day: 100}}), import_id=iid)
                if fails:
                    raise OSError("made up for the test")
            return iid
        saved("2024-06-01")
        before = watch_store.load(self.db, pid)
        with self.assertRaises(OSError):
            saved("2024-06-02", fails=True)
        # weakened: the failure is injected; the test is what the next start finds
        with unittest.mock.patch.object(watch_store, "rebuild", side_effect=OSError("made up for the test")), self.assertRaises(OSError):
            watch_store.tidy_unsaved(self.db, pid)
        self.assertFalse(watch_store.has_import(pid, saved(None)), "not the next import's, whose id is the same")
        watch_store.migrate(self.db)
        self.assertEqual(watch_store.load(self.db, pid), before)
        self.assertEqual([n for n in os.listdir(watch_store.imports_dir(pid)) if n.startswith(".")], [])

    def test_days_typed_in_are_marked(self):
        """#783: a daily measure's days typed in on Sources (an import of origin "manual") are listed as its "typed", so
        a weight typed in is never judged as a scale's: rebuild marks them from the import's origin, and a merge keeps
        the mark with the day's value. #822: a day typed in is the one shown, over the receiver's of that day and a later
        import's (the receiver's won, and a later import's took the mark away: the weight typed was shown nowhere). At
        start-up, a merged file from before is marked, once."""
        def imp(origin, s):   # an import of its own, as jobs.py and routes_manual save one
            with dbm.transaction(self.db):
                iid = records.store(self.db, pid, {"events": [], "labs": [], "details": {}, "costs": []}, origin, fmt=origin)
                watch_store.save_import(self.db, pid, s, import_id=iid)
        typed = lambda key="weight": next((m.get("typed") for m in watch_store.load(self.db, pid)["metrics"] if m["key"] == key), None)
        pid = self.profile(watch_file=self.receiver_file(summary({"weight": {"2024-03-05": 180.0}})))
        imp("upload", summary({"weight": {"2024-03-01": 176.0, "2024-03-02": 176.2}}))
        imp("manual", summary({"weight": {"2024-03-02": 150.0, "2024-03-03": 151.0, "2024-03-05": 152.0}, "steps": {"2024-03-03": 4000}}))
        self.assertEqual(pts(watch_store.load(self.db, pid), "weight"), {"2024-03-01": 176.0, "2024-03-02": 150.0, "2024-03-03": 151.0, "2024-03-05": 152.0})
        self.assertEqual((typed(), typed("steps")), (["2024-03-02", "2024-03-03", "2024-03-05"], ["2024-03-03"]), "over the receiver's day too")
        imp("upload", summary({"weight": {"2024-03-03": 177.0, "2024-03-04": 177.2}}))
        self.assertEqual(typed(), ["2024-03-02", "2024-03-03", "2024-03-05"], "a later import's day leaves a typed one")
        self.assertEqual(pts(watch_store.load(self.db, pid), "weight"),
                         {"2024-03-01": 176.0, "2024-03-02": 150.0, "2024-03-03": 151.0, "2024-03-04": 177.2, "2024-03-05": 152.0})
        # a merged file from before #783, its days not marked: at start-up they're marked, once
        side = watch_store.side_path(pid)
        old = watch_store._read(side)
        old["metrics"] = [{k: v for k, v in m.items() if k != "typed"} for m in old["metrics"]]
        watch_store._write(side, old)
        dbm.meta_set(self.db, watch_store.TYPED_MARKED, None)
        self.assertIsNone(typed())
        watch_store.migrate(self.db)
        self.assertEqual((typed(), dbm.meta_get(self.db, watch_store.TYPED_MARKED)), (["2024-03-02", "2024-03-03", "2024-03-05"], "1"))
        watch_store._write(side, old)
        watch_store.migrate(self.db)
        self.assertIsNone(typed(), "once only")
        watch_store.rebuild(self.db, pid)

    # ---------------------------------------------------------------- the API and export
    def client(self, name=WREN):
        c = TestClient(main.app, base_url="http://testserver")
        r = c.post("/api/login", json={"username": name, "password": PW}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        return c

    def test_api_needs_the_viewer_role(self):
        pid = self.profile(viewer="viewer")
        wren, otto = self.client(WREN), self.client(OTTO)
        self.assertEqual(wren.get(f"/api/profiles/{pid}/watch").status_code, 204)   # nothing yet
        rx = self.receiver_file(summary({"steps": {"2024-03-09": 5000}}))
        self.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (rx, pid))
        watch_store.save_import(self.db, pid, summary({"steps": {"2024-03-08": 4000, "2024-03-09": 1}}))
        r = wren.get(f"/api/profiles/{pid}/watch")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/json")
        self.assertEqual(pts(r.json(), "steps"), {"2024-03-08": 4000, "2024-03-09": 5000})
        self.assertIn(otto.get(f"/api/profiles/{pid}/watch").status_code, (403, 404))   # not shared with otto
        self.assertEqual(TestClient(main.app).get(f"/api/profiles/{pid}/watch").status_code, 401)

    def test_export_includes_the_merged_summary(self):
        rx = self.receiver_file(summary({"steps": {"2024-03-09": 5000}}, [workout("2024-03-10T11:00:00+00:00")]))
        pid = self.profile(watch_file=rx)
        watch_store.save_import(self.db, pid, summary({"weight": {"2024-03-09": 170.5}},
                                                      [workout("2024-03-12T10:00:00+00:00", "apple-health:workout:cccc")]))
        z = zipfile.ZipFile(io.BytesIO(b"".join(export.stream(export.plan(self.db, pid), WREN))))
        w = json.loads(z.read("watch/daily.json"))
        self.assertEqual(pts(w, "steps"), {"2024-03-09": 5000})
        self.assertEqual(pts(w, "weight"), {"2024-03-09": 170.5})
        self.assertEqual(len(w["exercise"]), 2)
        self.assertNotIn("watch and scale summary (none)", z.read("README.txt").decode())

    # ---------------------------------------------------------------- the manage command
    def zip_of(self, entries):
        d = tempfile.mkdtemp(prefix="ah-zip-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "export.zip")
        with zipfile.ZipFile(path, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        return path

    def manage(self, *args):
        manage._command(self.db, list(args))

    def test_manage_imports_the_zip(self):
        pid = self.profile()
        with open(EXPORT_XML, "rb") as f:
            xml = f.read()
        path = self.zip_of({"apple_health_export/export.xml": xml, "apple_health_export/export_cda.xml": b"<x/>",
                            "apple_health_export/workout-routes/route_1.gpx": b"<gpx/>"})
        self.manage("import-apple-health", str(pid), path)
        self.assertEqual(pts(watch_store.load(self.db, pid), "steps")["2024-03-09"], 1200)
        log = self.db.execute("SELECT action, detail FROM activity WHERE profile_id=? ORDER BY id DESC", (pid,)).fetchone()
        self.assertEqual(log["action"], "import")
        self.assertEqual(json.loads(crypto.dec(log["detail"]))["source"], "apple-health")
        self.manage("import-apple-health", str(pid), EXPORT_XML)   # export.xml on its own too

    def test_manage_rejects_paths_outside_export_xml(self):
        pid = self.profile()
        with open(EXPORT_XML, "rb") as f:
            xml = f.read()
        for bad in ("../evil.xml", "/etc/evil", "apple_health_export/../../evil", "C:/evil", "a\\..\\evil", "a//b"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit) as e:
                self.manage("import-apple-health", str(pid), self.zip_of({"apple_health_export/export.xml": xml, bad: b"x"}))
            self.assertIn("unexpected entry", str(e.exception.code))
        with self.assertRaises(SystemExit) as e:
            self.manage("import-apple-health", str(pid), self.zip_of({"notes/readme.txt": b"x"}))
        self.assertIn("no export.xml", str(e.exception.code))
        self.assertIsNone(watch_store.load(self.db, pid))   # nothing was stored
        self.assertFalse(os.path.exists(os.path.join(prof.profile_dir(pid), "evil.xml")))

    def test_manage_enforces_the_size_cap(self):
        pid = self.profile()
        path = self.zip_of({"apple_health_export/export.xml": b"<HealthData>" + b" " * 4096 + b"</HealthData>"})
        saved, manage.APPLE_HEALTH_MAX_BYTES = manage.APPLE_HEALTH_MAX_BYTES, 1024
        try:
            with self.assertRaises(SystemExit) as e:
                self.manage("import-apple-health", str(pid), path)
        finally:
            manage.APPLE_HEALTH_MAX_BYTES = saved
        self.assertIn("GB unpacked", str(e.exception.code))


def flip(path):
    with open(path, "r+b") as f:
        f.seek(-3, 2)
        x = f.read(1)
        f.seek(-3, 2)
        f.write(bytes([x[0] ^ 4]))


class Damaged(unittest.TestCase):
    """A file of watch data that's damaged, cut short, empty, gone or can't be read stops no start, whatever was cut short beside it,
    and leaves nothing behind an undo that can't be done for it."""
    DAYS, KEY = {"a": "2024-03-01", "b": "2024-03-02"}, "ecg:" + "a" * 16
    WAYS = {"one wrong bit": flip, "cut short": lambda p: os.truncate(p, os.path.getsize(p) // 2), "empty": lambda p: os.truncate(p, 0),
            "unreadable": lambda p: os.chmod(p, 0), "gone": os.remove}

    @classmethod
    def setUpClass(cls):
        cls.ctx, cls.db = TestClient(main.app).__enter__(), dbm.connect()
        cls.uid, _ = accounts.create(cls.db, "watchstore-piet", password=PW)

    tearDownClass = Store.__dict__["tearDownClass"]

    def two(self):
        """(a profile, its two imports), each with a day of steps and cycle records, and one with a recording."""
        pid, ids = prof.create_profile(self.db, "Watch test", owner_id=self.uid), []
        cycle_tracking.turn(self.db, pid, True, self.uid)
        for n, day in enumerate(self.DAYS.values()):
            with dbm.transaction(self.db):
                ids.append(records.store(self.db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload", fmt="apple-health"))
                waves = {self.KEY: {"key": self.KEY, "samples": [1, 2]}} if not n else None
                watch_store.save_import(self.db, pid, summary({"steps": {day: 1000}}, ecg=[{"key": self.KEY, "start": day}] if not n else [], ecg_waves=waves,
                                                              cycle=[{"kind": "flow", "day": day, "value": "light", "app": "Apple Health", "source": "Test"}]), import_id=ids[-1])
        return pid, *ids

    def files(self, pid, a):
        mark = os.path.join(watch_store.imports_dir(pid), watch_store.STALE + "0a1b2c3d")
        crypto.write_file(mark, b"")
        return {"merged": watch_store.own_path(pid), "one import's": watch_store.layer_path(pid, a), "a mark": mark,
                "cycle records": cycle_tracking.imported_path(pid, a), "a recording": os.path.join(watch_store.waves_dir(pid), ecg.file_name(self.KEY))}

    def shown(self, pid):
        return "".join(c for c, day in self.DAYS.items() if day in pts(watch_store.load(self.db, pid) or {"metrics": []}, "steps"))

    def started(self):
        """The server stopped and started again."""
        type(self).ctx.__exit__(None, None, None)
        type(self).ctx = TestClient(main.app).__enter__()
        self.assertEqual(self.ctx.get("/api/me").status_code, 401)

    def left(self, pid):
        return [n for n in os.listdir(watch_store.imports_dir(pid)) if n.startswith(".")]

    def undo(self, pid, iid):
        return history.undo(self.db, pid, iid, {"id": self.uid, "username": "watchstore-piet"})

    def cut_short(self, pid, iid):
        """The server stopped in the middle of the undo."""
        with mock.patch.object(watch_store, "rebuild", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):   # weakened: the server's end there
            self.undo(pid, iid)
        os.rename(watch_store.layer_path(pid, iid), os.path.join(watch_store.imports_dir(pid), f"{watch_store.UNDOING}{iid}-0a1b2c3d"))   # (as it was then)

    def test_a_start_and_an_undo(self):
        those = []
        for way, damage in self.WAYS.items():
            for what in ("merged", "one import's", "a mark", "cycle records", "a recording"):
                pid, a, b = self.two()
                path = self.files(pid, a)[what]
                with open(path, "rb") as f:
                    whole = f.read()
                damage(path)
                those.append(((what, way), pid, a, b, path, whole))
        olive, _, hers = self.two()   # what was cut short of someone else's is put right all the same
        self.cut_short(olive, hers)
        self.started()
        self.assertEqual((self.shown(olive), self.left(olive)), ("ab", []))
        refused = {("one import's", way) for way in self.WAYS if way != "gone"}
        for name, pid, a, b, path, whole in those:
            with self.subTest(name):
                if name in refused:   # (the other's days would be lost by it)
                    with self.assertRaises(watch_store.BAD):
                        self.undo(pid, b)
                    self.assertEqual(self.shown(pid), "ab")
                    self.assertTrue(os.path.exists(path))
                    self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0], 2)
                else:
                    self.undo(pid, b)
                    self.assertEqual(self.shown(pid), "" if name == ("one import's", "gone") else "a")
        self.started()
        for name, pid, a, b, path, whole in those:
            with self.subTest(name, when="after"):
                if name in refused:
                    self.assertEqual(self.shown(pid), "ab")
                    self.assertEqual(self.left(pid), [n for n in self.left(pid) if n.startswith(watch_store.STALE)])
                    os.path.exists(path) and os.chmod(path, 0o600)
                    with dbm.transaction(self.db):   # the damaged one itself can be
                        self.db.execute("DELETE FROM imports WHERE id=?", (a,))
                        finish = watch_store.forget_import(self.db, pid, a)
                    finish(True)
                    self.assertEqual(self.shown(pid), "b")
                    self.assertEqual(self.left(pid), [n for n in self.left(pid) if n.startswith(watch_store.STALE)])
        self.started()
        for name, pid, *_ in those:
            with self.subTest(name, when="last"):
                self.assertEqual(self.left(pid), [])

    def test_an_undo_cut_short_beside_one(self):
        """The start goes on, and the one at which the file can be read again puts all of it right."""
        for way, damage in self.WAYS.items():
            if way == "gone":
                continue
            with self.subTest(way):
                pid, a, b = self.two()
                self.cut_short(pid, b)
                path = watch_store.layer_path(pid, a)
                with open(path, "rb") as f:
                    whole = f.read()
                damage(path)
                self.started()
                self.assertTrue(self.left(pid))
                self.assertEqual(self.shown(pid), "ab")
                os.chmod(path, 0o600)
                with open(path, "wb") as f:
                    f.write(whole)
                self.started()
                self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))

    def test_an_undo_taken_back_beside_one(self):
        """The damaged import's own undo, which isn't saved in the end: only the merged file has its days, and it keeps them."""
        pid, a, _ = self.two()
        flip(watch_store.layer_path(pid, a))
        finish = []
        with self.assertRaises(ZeroDivisionError), dbm.transaction(self.db):
            self.db.execute("DELETE FROM imports WHERE id=?", (a,))
            finish.append(watch_store.forget_import(self.db, pid, a))
            self.assertEqual(self.shown(pid), "b")
            1 / 0
        finish[0](False)
        self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid, a)))

    def test_a_full_disk(self):
        """A start that can't write the merged file stops, as a server's always has (only what can't be read is passed
        over), and the next one that can does it."""
        pid, a, b = self.two()
        self.cut_short(pid, b)
        real = crypto.write_file

        def full(path, data):
            if path == watch_store.own_path(pid):
                raise OSError(errno.ENOSPC, "full")
            real(path, data)
        with mock.patch.object(crypto, "write_file", full), self.assertRaises(OSError):   # weakened: a full disk's own error
            watch_store.migrate(self.db)
        self.started()
        self.assertEqual((self.shown(pid), self.left(pid), self.watch_row()), ("ab", [], (False, 0)))

    def set_aside(self, pid, a):
        """Import a's cycle records as an undo that never ended left them (a backup made during it, restored)."""
        path = cycle_tracking.imported_path(pid, a)
        os.replace(path, path + ".undoing-ab12cd34")

    def cycle_files(self, pid):
        d = cycle_tracking.imported_dir(pid)
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def watch_row(self):
        """(whether watch data is owed, how many of it was left), as the last start noted them."""
        row = json.loads(dbm.meta_get(self.db, ready.ROW))
        return "watch data" in row["owed"], row["left"].get("watch data", 0)

    def test_deleted_cycle_records_an_undo_set_aside_stay_deleted(self):
        for how in ("a restore's deletion", "a start alone"):
            with self.subTest(how):
                pid, a, b = self.two()
                self.set_aside(pid, a)
                cycle_tracking.turn(self.db, pid, False, self.uid)
                if how == "a restore's deletion":
                    with dbm.transaction(self.db):
                        cycle_tracking._set_note(self.db, cycle_tracking.RESTORED, [pid])
                    cycle_tracking.restored(self.db, start=False)
                    self.assertEqual(self.cycle_files(pid), [])
                self.started()
                self.assertEqual(self.cycle_files(pid), [])

    def test_a_deletion_up_to_an_import_takes_whats_set_aside_of_those(self):
        pid, a, b = self.two()
        self.set_aside(pid, a)
        self.set_aside(pid, b)
        cycle_tracking._drop_files(cycle_tracking.imported_dir(pid), a)
        self.assertEqual(self.cycle_files(pid), [f"{b}.json.undoing-ab12cd34"])

    def test_cycle_records_stay_set_aside_while_the_setting_cant_be_read(self):
        pid, a, b = self.two()
        self.set_aside(pid, a)
        was = self.cycle_files(pid)
        with mock.patch.object(cycle_tracking, "setting", side_effect=cycle_tracking.Unreadable("made up")):   # weakened: a damaged setting
            self.started()
        self.assertEqual(self.cycle_files(pid), was)
        self.started()   # read again, with tracking on: given back
        self.assertEqual(self.cycle_files(pid), sorted(f"{i}.json" for i in (a, b)))

    def test_a_failed_rebuild_is_counted(self):
        pid, a, _ = self.two()
        self.files(pid, a)   # (a mark: the start merges again)
        path = watch_store.layer_path(pid, a)
        with open(path, "rb") as f:
            whole = f.read()
        flip(path)
        self.started()
        self.assertEqual(self.watch_row(), (False, 1))
        with open(path, "wb") as f:
            f.write(whole)
        self.started()

    def test_cycle_records_that_cant_be_removed_stop_the_start(self):
        pid, a, _ = self.two()
        with dbm.transaction(self.db):
            self.db.execute("DELETE FROM imports WHERE id=?", (a,))
        real = os.remove

        def no(path):
            if path == cycle_tracking.imported_path(pid, a):
                raise PermissionError(13, "no")
            real(path)
        with mock.patch.object(os, "remove", no), self.assertRaises(PermissionError):   # weakened: one file that can't be removed
            watch_store.migrate(self.db)
        self.started()
        self.assertNotIn(f"{a}.json", self.cycle_files(pid))

    def test_a_server_says_and_counts_the_one_it_passes_over(self):
        pid, a, _ = self.two()
        path = watch_store.layer_path(pid, a)
        os.chmod(path, 0)
        with self.assertLogs("sanguity", "ERROR") as said:
            self.started()
        self.assertIn("a file of watch data couldn't be looked at: PermissionError", "\n".join(said.output))
        self.assertEqual(json.loads(dbm.meta_get(self.db, ready.ROW))["left"].get("encryption"), 1)
        os.chmod(path, 0o600)
        self.started()
        self.assertNotIn("encryption", json.loads(dbm.meta_get(self.db, ready.ROW))["left"])

    def test_a_key_that_isnt_whole_still_stops_the_start(self):
        """Two files of watch data sealed with a key the key file lacks: it's the key file that isn't whole. One alone is left and counted."""
        pid, a, b = self.two()
        paths = [watch_store.layer_path(pid, i) for i in (a, b)]
        whole = []
        for path in paths:
            with open(path, "rb") as f:
                whole.append(f.read())
        lacked = crypto.MAGIC + b"\0\1\2\3" + whole[0][8:]
        with open(paths[0], "wb") as f:
            f.write(lacked)
        atrest.seal_everything(self.db, True)
        self.assertEqual(atrest.repair_state(self.db)["left"], 1)
        with open(paths[1], "wb") as f:
            f.write(lacked)
        with self.assertRaisesRegex(SystemExit, "isn't in the key file"):
            atrest.seal_everything(self.db, True)
        for path, was in zip(paths, whole):
            with open(path, "wb") as f:
                f.write(was)

    def an_old_key(self):
        """A second key in the key file, not the one used now: a file sealed with it is one on an old key."""
        with open(config.KEY_FILE, "rb") as f:
            was = f.read()

        def back():
            with open(config.KEY_FILE, "wb") as f:
                f.write(was)
            crypto.keyring.reset()
        self.addCleanup(back)
        key = os.urandom(32)
        with open(config.KEY_FILE, "ab") as f:
            f.write(base64.b64encode(key) + b"\n")
        crypto.keyring.reset()
        return key

    def test_a_server_doesnt_start_over_watch_data_it_cant_write(self):
        """Readable, so it must not stay in plain or on an old key with a row that says ready."""
        for how in ("plain", "on an old key"):
            with self.subTest(how):
                pid, a, _ = self.two()
                path = watch_store.layer_path(pid, a)
                data = crypto.read_file(path)
                if how == "plain":
                    with open(path, "wb") as f:
                        f.write(data)
                    full = mock.patch.object(crypto, "write_file", side_effect=OSError(errno.ENOSPC, "full"))   # weakened: a full disk's own error
                else:
                    with crypto.StreamWriter(path, key=self.an_old_key()) as w:
                        w.write(data)
                    full = mock.patch.object(crypto.StreamWriter, "write", side_effect=OSError(errno.ENOSPC, "full"))   # weakened: a full disk's own error
                with open(path, "rb") as f:
                    whole = f.read()
                type(self).ctx.__exit__(None, None, None)
                try:
                    with full, self.assertRaises(OSError):
                        TestClient(main.app).__enter__()
                    self.assertIsNone(dbm.meta_get(self.db, ready.ROW))
                    with open(path, "rb") as f:
                        self.assertEqual(f.read(), whole)
                finally:
                    type(self).ctx = TestClient(main.app).__enter__()
                self.assertTrue(crypto.file_is_current(open(path, "rb").read(8)))

    def test_a_server_passes_over_watch_data_it_cant_read_through(self):
        """Opened, then an error as it's read: left and counted, as one that can't be opened."""
        pid, a, _ = self.two()
        path = watch_store.layer_path(pid, a)
        with open(path, "wb") as f:
            f.write(b"{}")
        real = crypto.read_file

        def no(p, *args, **kw):
            if p == path:
                raise OSError(errno.EIO, "made up")
            return real(p, *args, **kw)
        with mock.patch.object(crypto, "read_file", no):   # weakened: one file's own read error
            atrest.seal_everything(self.db, True)
        self.assertEqual(atrest.repair_state(self.db)["left"], 1)
        os.remove(path)

    def test_an_undo_that_fails_after_its_cycle_records_went(self):
        """Tracking turned off meanwhile: the undo's own error is what's raised."""
        pid, a, _ = self.two()

        def rebuild(*args, **kw):
            shutil.rmtree(cycle_tracking.imported_dir(pid))
            raise OSError(errno.ENOSPC, "full")
        with mock.patch.object(watch_store, "rebuild", rebuild), self.assertRaises(OSError) as raised, dbm.transaction(self.db):   # weakened: a full disk
            self.db.execute("DELETE FROM imports WHERE id=?", (a,))
            watch_store.forget_import(self.db, pid, a)
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertTrue(os.path.isfile(watch_store.layer_path(pid, a)))

    def test_only_a_profiles_own_watch_folder_is_watch_data(self):
        inside = lambda *p: os.path.join(config.DATA_DIR, *p)   # noqa: E731
        self.assertTrue(atrest._is_watch(inside("profiles", "1", "watch", "imports", "2.json")))
        self.assertFalse(atrest._is_watch(inside("profiles", "1", "imported", "1", "profiles", "3", "watch", "scan.pdf")))

    def test_what_isnt_sealed_yet(self):
        """A file from before encryption that can't be read: a start passes it over, the command that seals all with a new key doesn't."""
        pid, a, _ = self.two()
        path = watch_store.layer_path(pid, a)
        with open(path, "wb") as f:
            f.write(b"{}")
        os.chmod(path, 0)
        self.started()
        with self.assertRaises(OSError):
            atrest.seal_everything(self.db)
        os.chmod(path, 0o600)
        self.started()
        self.assertTrue(crypto.file_is_encrypted(path))


    def kept(self, pid):
        """Every file of the profile's watch data, by its name, as it is."""
        top, out = os.path.dirname(watch_store.own_path(pid)), {}
        for root, _, files in os.walk(top):
            for n in files:
                with open(os.path.join(root, n), "rb") as f:
                    out[os.path.relpath(os.path.join(root, n), top)] = f.read()
        return out

    def leftover(self, pid, n=100, name=".undoing-999999-0a1b2c3d"):
        """What an undo that was committed, and stopped then, left of an import nobody has any more."""
        with open(os.path.join(watch_store.imports_dir(pid), name), "wb") as f:
            f.write(crypto.seal(b"x" * n))

    # an import's own files are in the first two, and those in the last
    FOLDERS = (watch_store.imports_dir, cycle_tracking.imported_dir, lambda pid: os.path.dirname(watch_store.own_path(pid)))

    @contextlib.contextmanager
    def mode(self, folder, to):
        os.chmod(folder, to)
        try:
            yield
        finally:
            os.chmod(folder, 0o700)

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_a_folder_that_cant_be_entered(self):
        """Its start stops with nothing of anyone's touched; and what's in it isn't taken for gone, whatever looks there."""
        for to in (0o400, 0o100, 0):
            for of in self.FOLDERS[:2]:
                for looks in (True, False):
                    with self.subTest(oct(to), folder=os.path.basename(of(1)), looks=looks):
                        olive, *_ = self.two()
                        pid, *_ = self.two()
                        for p in (olive, pid):
                            self.leftover(p)
                        was = [self.kept(p) for p in (olive, pid)]
                        with self.mode(of(pid), to):
                            if looks:
                                self.assertRaises(PermissionError, watch_store.migrate, self.db)
                            else:
                                with mock.patch.object(watch_store, "_look_in"), contextlib.suppress(PermissionError):   # weakened: the rest, without that look
                                    watch_store.migrate(self.db)
                        now = [self.kept(p) for p in (olive, pid)]
                        if looks:
                            self.assertEqual(now, was)
                        self.assertEqual({n for n in was[1] if ".undoing-" not in n} - set(now[1]), set())
                        watch_store.migrate(self.db)
                        self.assertEqual((self.shown(pid), self.left(pid), len(self.cycle_files(pid))), ("ab", [], 2))
                        self.assertIn(os.path.join("ecg", ecg.file_name(self.KEY)), self.kept(pid))

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_the_whole_folder_that_cant_be_entered(self):
        """A server starts all the same, does the others', and leaves all that's in it for the start that can look."""
        for to in (0o400, 0):
            with self.subTest(oct(to)):
                pid, a, b = self.two()
                self.db.execute("UPDATE imports SET origin=? WHERE id=?", (watch_store.TYPED_ORIGIN, b))
                dbm.meta_set(self.db, watch_store.TYPED_MARKED, None)
                self.merged_without(pid, a)
                self.leftover(pid)
                was, row = self.kept(pid), self.db.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()
                olive, *_ = self.two()
                self.leftover(olive)
                with self.mode(self.FOLDERS[2](pid), to):
                    if to:   # (one that lists has its files opened before, by atrest, which stops there)
                        watch_store.migrate(self.db)
                    else:
                        self.started()
                        self.assertEqual(self.watch_row(), (False, 1))
                    self.assertEqual(self.left(olive), [])
                self.assertEqual((self.kept(pid), self.db.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()), (was, row))
                self.assertIsNone(dbm.meta_get(self.db, watch_store.TYPED_MARKED))
                self.started()
                self.assertEqual((self.watch_row(), self.shown(pid), self.left(pid)), ((False, 0), "ab", []))
                self.assertEqual(watch_store.load(self.db, pid)["metrics"][0]["typed"], [self.DAYS["b"]])

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_an_undo_while_the_whole_folder_cant_be_entered(self):
        """Done, as ever, with no file touched; the next start takes that import's away, and nothing else."""
        for to in (0o400, 0):
            with self.subTest(oct(to)):
                pid, a, b = self.two()
                was = self.kept(pid)
                with self.mode(self.FOLDERS[2](pid), to):
                    self.undo(pid, b)
                self.assertEqual(self.kept(pid), was)
                self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports WHERE id=?", (b,)).fetchone()[0], 0)
                self.started()
                self.assertEqual((self.shown(pid), self.left(pid), self.cycle_files(pid)), ("a", [], [f"{a}.json"]))
                self.assertIn(os.path.join("ecg", ecg.file_name(self.KEY)), self.kept(pid))

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_a_folder_of_recordings_that_cant_be_listed(self):
        """Stops the start that merges again, as it always has: only a file is passed over."""
        pid, *_ = self.two()
        self.leftover(pid)
        was = self.kept(pid)
        with self.mode(watch_store.waves_dir(pid), 0):
            self.assertRaises(PermissionError, watch_store.migrate, self.db)
        self.assertEqual(self.kept(pid), was)
        watch_store.migrate(self.db)
        self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_an_undo_at_a_folder_that_cant_be_entered(self):
        """Refused, with all as it was: not said to be done, with the import's days there still."""
        for to in (0o400, 0, 0o500):
            for of in self.FOLDERS[:3 if to == 0o500 else 2]:
                with self.subTest(oct(to), folder=os.path.basename(of(1))):
                    pid, a, _ = self.two()
                    was = self.kept(pid)
                    with self.mode(of(pid), to):
                        self.assertRaises(PermissionError, self.undo, pid, a)
                    self.assertEqual(self.kept(pid), was)
                    self.assertEqual(self.db.execute("SELECT COUNT(*) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0], 2)

    @contextlib.contextmanager
    def no_room(self, pid, free=10):
        """The disk has this many bytes free now, as watch data's folder is."""
        size = lambda: sum(map(len, self.kept(pid).values()))   # noqa: E731
        most, write, seal = size() + free, crypto.write_file, crypto.seal

        def fits(n):
            if size() + n > most:
                raise OSError(errno.ENOSPC, "full")

        def write_file(path, data):
            if path.startswith(prof.profile_dir(pid) + os.sep):
                fits(len(seal(data)))   # (beside the one it takes the place of)
            write(path, data)

        def sealed(data, *a):
            out = seal(data, *a)
            data or fits(len(out))
            return out
        with mock.patch.object(crypto, "write_file", write_file), mock.patch.object(crypto, "seal", sealed):   # weakened: a full disk's own error
            yield

    def merged_without(self, pid, a):
        """The merged file as import a alone makes it."""
        shutil.copyfile(watch_store.layer_path(pid, a), watch_store.own_path(pid))

    def test_a_full_disk_with_something_nobody_needs_on_it(self):
        """That goes first, and the merge is made in its room."""
        for how in ("a merge", "an undo to put back"):
            with self.subTest(how):
                pid, a, b = self.two()
                if how == "a merge":
                    self.merged_without(pid, a)
                else:
                    self.cut_short(pid, b)
                    for n in self.left(pid):
                        if n.startswith(watch_store.STALE):
                            os.remove(os.path.join(watch_store.imports_dir(pid), n))
                self.leftover(pid, 50_000)
                with self.no_room(pid):
                    watch_store.migrate(self.db)
                self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))

    def test_a_full_disk_that_stays_full(self):
        """A server goes on where only the merge is still to be made, which is owed until a start has room for it."""
        for how in ("a mark alone", "a mark, once what nobody needs is gone"):
            with self.subTest(how):
                pid, a, b = self.two()
                self.merged_without(pid, a)
                if how == "a mark alone":
                    watch_store._mark(pid, watch_store.STALE + "0a1b2c3d")
                else:
                    self.leftover(pid)
                with self.no_room(pid):
                    for _ in range(2):
                        with self.assertLogs("sanguity", "ERROR") as said:
                            self.started()
                        self.assertIn(f"profile {pid}: there's no room to merge its watch data again, so the next start does: OSError", "\n".join(said.output))
                        self.assertEqual([n[:len(watch_store.STALE)] for n in self.left(pid)], [watch_store.STALE])
                        self.assertEqual((self.watch_row(), self.shown(pid), len(self.cycle_files(pid))), ((True, 0), "a", 2))
                if how == "a mark alone":   # an import saved meanwhile merges them all, once there's room
                    with dbm.transaction(self.db):
                        iid = records.store(self.db, pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload")
                        watch_store.save_import(self.db, pid, summary({"steps": {"2024-03-09": 9}}), import_id=iid)
                    self.assertEqual(sorted(pts(watch_store.load(self.db, pid), "steps")), [*self.DAYS.values(), "2024-03-09"])
                self.started()
                self.assertEqual((self.shown(pid), self.left(pid), self.watch_row()), ("ab", [], (False, 0)))

    def test_a_full_disk_and_an_undo_to_put_back(self):
        """With no room for its mark either, and nothing to make room with, no start goes on without that import."""
        pid, _, b = self.two()
        self.cut_short(pid, b)
        aside = f"{watch_store.UNDOING}{b}-0a1b2c3d"
        for n in self.left(pid):
            if n != aside:
                os.remove(os.path.join(watch_store.imports_dir(pid), n))
        type(self).ctx.__exit__(None, None, None)
        try:
            with self.no_room(pid):
                for _ in range(2):
                    with self.assertRaises(OSError):
                        TestClient(main.app).__enter__()
                    self.assertEqual((self.left(pid), dbm.meta_get(self.db, ready.ROW)), ([aside], None))
        finally:
            type(self).ctx = TestClient(main.app).__enter__()
        self.assertEqual((self.shown(pid), self.left(pid), self.watch_row()), ("ab", [], (False, 0)))

    @unittest.skipIf(os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_an_empty_folder_that_cant_be_entered(self):
        """There's nothing in it to miss: the start goes on."""
        for of in self.FOLDERS[:2]:
            with self.subTest(os.path.basename(of(1))):
                pid = prof.create_profile(self.db, "Watch test", owner_id=self.uid)
                os.makedirs(of(pid))
                with self.mode(of(pid), 0o400):
                    self.started()
                    self.assertEqual(self.watch_row(), (False, 0))

    def test_a_file_that_cant_be_looked_at_isnt_written_over(self):
        """An import's own, beside what an undo set aside of it: the start stops, and both stay."""
        pid, a, _ = self.two()
        self.leftover(pid, name=f"{watch_store.UNDOING}{a}-0a1b2c3d")
        was, path, real = self.kept(pid), watch_store.layer_path(pid, a), os.stat

        def no(p, *args, **kw):
            if p == path:
                raise PermissionError(13, "no")
            return real(p, *args, **kw)
        with mock.patch.object(os, "stat", no), self.assertRaises(PermissionError):   # weakened: one file that can't be looked at
            watch_store.migrate(self.db)
        self.assertEqual(self.kept(pid), was)
        self.started()
        self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))

    def test_a_failed_saves_number_given_again(self):
        """Beside a damaged file, where the start can't merge: the next import, which gets the number, has nothing of that save."""
        pid, a, _ = self.two()
        nothing = {"events": [], "details": {}, "labs": [], "costs": []}
        with self.assertRaises(ZeroDivisionError), dbm.transaction(self.db):
            failed = records.store(self.db, pid, nothing, "manual")
            watch_store.save_import(self.db, pid, summary({"steps": {"2024-03-09": 9}}), import_id=failed)
            1 / 0
        path = watch_store.layer_path(pid, a)
        with open(path, "rb") as f:
            whole = f.read()
        flip(path)
        self.started()
        with dbm.transaction(self.db):
            self.assertEqual(records.store(self.db, pid, nothing, "manual"), failed)
        self.assertEqual((watch_store.has_import(pid, failed), watch_store.shows(pid, failed), watch_store.import_counts(pid, failed)), (False, False, {}))
        with open(path, "wb") as f:
            f.write(whole)
        self.started()
        self.assertEqual((sorted(pts(watch_store.load(self.db, pid), "steps")), self.left(pid)), (sorted(self.DAYS.values()), []))
        self.assertFalse(watch_store.has_import(pid, failed))

    def test_what_an_undo_set_aside_that_cant_be_put_back_stops_the_start(self):
        real, seal = os.replace, crypto.seal

        def no(src, dst):
            if watch_store.UNDOING in os.path.basename(src):
                raise PermissionError(13, "no")
            real(src, dst)

        def full(data, *a):
            if data == b"":
                raise OSError(errno.ENOSPC, "full")
            return seal(data, *a)
        for how, fails in (("the rename", mock.patch.object(os, "replace", no)), ("its mark", mock.patch.object(crypto, "seal", full))):   # weakened: a file's and a full disk's own errors
            with self.subTest(how):
                pid, _, b = self.two()
                self.cut_short(pid, b)
                aside = f"{watch_store.UNDOING}{b}-0a1b2c3d"
                for n in self.left(pid):
                    if n != aside:
                        os.remove(os.path.join(watch_store.imports_dir(pid), n))
                with fails:
                    self.assertRaises(OSError, watch_store.migrate, self.db)
                self.assertIn(aside, self.left(pid))
                self.started()
                self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))

    def test_typed_days_not_marked_yet_beside_a_damaged_file(self):
        """An install from before they were marked: what can't be read is left, not owed, and the days are marked once it can be."""
        pid, a, b = self.two()
        self.db.execute("UPDATE imports SET origin=? WHERE id=?", (watch_store.TYPED_ORIGIN, b))
        dbm.meta_set(self.db, watch_store.TYPED_MARKED, None)
        path = watch_store.layer_path(pid, a)
        with open(path, "rb") as f:
            whole = f.read()
        flip(path)
        self.started()
        self.assertEqual((self.watch_row(), dbm.meta_get(self.db, watch_store.TYPED_MARKED), self.shown(pid)), ((False, 1), None, "ab"))
        with open(path, "wb") as f:
            f.write(whole)
        self.started()
        self.assertEqual((self.watch_row(), dbm.meta_get(self.db, watch_store.TYPED_MARKED)), ((False, 0), "1"))
        self.assertEqual(watch_store.load(self.db, pid)["metrics"][0]["typed"], [self.DAYS["b"]])

    def taken_back(self, pid, a, meanwhile=lambda: None):
        """Import a's undo, not saved in the end; meanwhile: what someone else does before its files are back."""
        self.db.execute("BEGIN IMMEDIATE")
        self.db.execute("DELETE FROM imports WHERE id=?", (a,))
        finish = watch_store.forget_import(self.db, pid, a)
        self.db.execute("ROLLBACK")
        meanwhile()
        finish(False)

    def test_an_undo_taken_back_writes_the_merged_file_as_it_was(self):
        """Under the write lock, also of an import whose file can't be opened."""
        pid, a, _ = self.two()
        path, real, held = watch_store.layer_path(pid, a), crypto.write_file, []
        flip(path)

        def write_file(p, data):
            held.append(self.db.in_transaction)
            real(p, data)
        with mock.patch.object(crypto, "write_file", write_file):   # weakened: the same writes, with whether the lock is held
            self.taken_back(pid, a)
        self.assertEqual((self.shown(pid), self.left(pid), set(held)), ("ab", [], {True}))
        if os.geteuid():
            pid, a, _ = self.two()
            os.chmod(path := watch_store.layer_path(pid, a), 0)
            self.taken_back(pid, a)
            self.assertEqual((self.shown(pid), self.left(pid)), ("ab", []))
            os.chmod(path, 0o600)

    def test_an_undo_taken_back_brings_back_nothing_undone_meanwhile(self):
        pid, a, b = self.two()
        flip(path := watch_store.layer_path(pid, a))
        with self.assertRaises(watch_store.BAD):
            self.taken_back(pid, a, lambda: self.undo(pid, b))
        self.assertNotIn("b", self.shown(pid))
        flip(path)   # (as it was: the next start merges it)
        self.started()
        self.assertEqual((self.shown(pid), self.left(pid)), ("a", []))


if __name__ == "__main__":
    unittest.main()
