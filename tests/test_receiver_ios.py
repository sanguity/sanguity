"""Life Dashboard for iPhone (2026-12-06): watch/receiver.py takes its uploads as it takes the Android app's. The
iPhone app sends the Android app's payload, signed the same way, with "source": "healthkit_ios"; what it sends shows
as the Android app's would, but an iPhone's HRV is Apple Health's SDNN, kept off Health Connect's RMSSD line, and its
readings say Apple Health. All data here is fictional, written for these tests.

  python tests/test_receiver_ios.py
"""
import hashlib, importlib.util, json, os, sqlite3, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-ios-")
os.environ["SANGUITY_KEY_FILE"] = os.path.join(TMP, "keys", "data_key")

from server import crypto   # noqa: E402

crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])
crypto.keyring.load()
spec = importlib.util.spec_from_file_location("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
rx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rx)

TZ = "America/Chicago"
WATCH, CUFF = "Fictional Watch", "Fictional Cuff"
D1, D2 = "2024-03-09", "2024-03-10"


def upload(source, seq=1, **keys):
    return {"source": source, "timezone": TZ, "sequence": seq, "timestamp": "2024-03-10T20:00:00Z", "app_version": "1.13.0", **keys}


def ios(seq=1, **keys):
    return upload("healthkit_ios", seq, **keys)


def android(seq=1, **keys):
    return upload("health_connect", seq, **keys)


def everyday():
    """A day of the types both phones send: heart rate, weight, a night's sleep with stages, a workout, the day's steps."""
    return {
        "heart_rate": [{"uuid": "hr-1", "bpm": 64, "time": "2024-03-09T14:00:00Z", "source": WATCH},
                       {"uuid": "hr-2", "bpm": 80, "time": "2024-03-09T18:00:00Z", "source": WATCH}],
        "weight": [{"uuid": "w-1", "kilograms": 70.5, "time": "2024-03-09T13:00:00Z", "source": "Fictional Scale"}],
        "sleep": [{"uuid": "sl-1", "session_end_time": "2024-03-09T13:00:00Z", "duration_seconds": 25200, "source": WATCH,
                   "stages": [{"stage": "light", "start_time": "2024-03-09T06:00:00Z", "end_time": "2024-03-09T10:00:00Z", "duration_seconds": 14400},
                              {"stage": "deep", "start_time": "2024-03-09T10:00:00Z", "end_time": "2024-03-09T12:00:00Z", "duration_seconds": 7200},
                              {"stage": "rem", "start_time": "2024-03-09T12:00:00Z", "end_time": "2024-03-09T13:00:00Z", "duration_seconds": 3600}]}],
        "exercise": [{"uuid": "ex-1", "type": "running", "start_time": "2024-03-09T15:00:00Z", "end_time": "2024-03-09T15:30:00Z",
                      "duration_seconds": 1800, "source": WATCH}],
        "daily_totals": [{"date": D1, "steps": 8421, "distance_meters": 6210.4}],
    }


def hrv(day_utc, ms):
    return [{"uuid": f"hrv-{day_utc}", "heart_rate_variability_millis": ms, "time": f"{day_utc}T14:00:00Z", "source": WATCH}]


def pts(summary, key):
    return dict(next((m["pts"] for m in summary["metrics"] if m["key"] == key), []))


def names(summary):
    return {m["key"]: m["name"] for m in summary["metrics"]}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rx-", dir=TMP)
        rx.DATA = self.dir
        self.store = rx.Store()

    def ingest(self, p, store=None):
        b = json.dumps(p).encode()
        return (store or self.store).ingest(json.loads(b), hashlib.sha256(b).hexdigest())


class IPhone(Base):
    def test_iphone_upload_is_taken(self):
        self.assertNotIn(self.ingest(ios(**everyday())), ("skipped", "duplicate"))
        other = rx.Store("9")
        self.ingest(android(**everyday()), other)
        a, b = self.store.summary(), other.summary()
        for k in ("hr_avg", "weight", "sleep_h", "sleep_deep_min", "steps", "distance_km"):
            self.assertEqual(pts(a, k), pts(b, k), k)
        self.assertTrue(pts(a, "steps"), "nothing came in")
        self.assertEqual(a["exercise"], b["exercise"])

    def test_iphone_hrv_is_sdnn(self):
        """Alone, an iPhone's HRV is on hrv, the line Body and activity's Heart card draws, named SDNN (as Health Auto
        Export's always was)."""
        self.ingest(ios(heart_rate_variability=hrv(D1, 42)))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 42}, {}))
        self.assertEqual(names(s)["hrv"], "HRV (SDNN)")

    def test_android_then_iphone_hrv(self):
        self.ingest(android(heart_rate_variability=hrv(D1, 30)))
        self.ingest(ios(seq=2, heart_rate_variability=hrv(D2, 48)))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 30}, {D2: 48}))
        self.assertEqual((names(s)["hrv"], names(s)["hrv_sdnn"]), ("HRV (RMSSD)", "HRV (SDNN)"))

    def test_iphone_and_hae_hrv_one_line(self):
        """Health Auto Export's HRV is SDNN too: beside an iPhone's Life Dashboard HRV it's on the same line, not a
        second one called the same."""
        self.ingest(ios(heart_rate_variability=hrv(D1, 42)))
        self.ingest({"data": {"metrics": [{"name": "heart_rate_variability", "units": "ms", "data": [
            {"date": "2024-03-10 08:00:00 -0600", "qty": 50, "source": WATCH}]}]}})
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 42, D2: 50}, {}))

    def test_a_deleted_iphone_hrv_goes(self):
        self.ingest(ios(heart_rate_variability=hrv(D1, 42)))
        self.ingest(ios(seq=2, deleted_records=[{"type": "heart_rate_variability", "uuid": f"hrv-{D1}"}]))
        self.assertEqual(pts(self.store.summary(), "hrv"), {})

    def test_iphone_hrv_buckets_are_sdnn(self):
        self.ingest(ios(heart_rate_variability=[{"bucket_start": "2024-03-09T14:00:00Z", "bucket_end": "2024-03-09T15:00:00Z",
                                                 "sample_count": 4, "avg": 40, "min": 35, "max": 46, "sources": [WATCH]}]))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 40}, {}))

    def test_a_workout_from_both_iphone_apps_counts_once(self):
        """Health Auto Export's Workouts automation kept beside Life Dashboard: the same run from both is listed once,
        Life Dashboard's; a workout only Health Auto Export sent stays."""
        self.ingest(ios(exercise=[{"uuid": "ex-1", "type": "running", "start_time": "2024-03-09T13:00:00Z", "end_time": "2024-03-09T13:30:00Z",
                                   "duration_seconds": 1800, "source": WATCH}]))
        self.ingest({"data": {"workouts": [
            {"id": "FICTIONAL-RUN", "name": "Outdoor Run", "start": "2024-03-09 07:00:30 -0600", "end": "2024-03-09 07:30:10 -0600", "duration": 1780},
            {"id": "FICTIONAL-WALK", "name": "Outdoor Walk", "start": "2024-03-10 17:00:00 -0600", "end": "2024-03-10 17:40:00 -0600", "duration": 2400}]}})
        got = [(x["start"][:16], x["kind"]) for x in self.store.summary()["exercise"]]
        self.assertEqual(got, [("2024-03-09T13:00", "running"), ("2024-03-10T23:00", "outdoor_walk")])

    def test_iphone_readings_say_apple_health(self):
        self.ingest(ios(blood_pressure=[{"uuid": "bp-1", "systolic": 121, "diastolic": 79, "time": "2024-03-09T13:05:00Z", "source": CUFF}]))
        rows = self.store.summary()["bp_readings"]
        self.assertEqual([r[5] for r in rows], ["Apple Health"])

    def test_android_readings_still_say_health_connect(self):
        self.ingest(android(blood_pressure=[{"uuid": "bp-1", "systolic": 121, "diastolic": 79, "time": "2024-03-09T13:05:00Z", "source": CUFF}]))
        self.assertEqual([r[5] for r in self.store.summary()["bp_readings"]], ["Health Connect"])

    def test_iphone_and_hae_same_day_counts_once(self):
        self.ingest(ios(heart_rate=[{"uuid": "hr-1", "bpm": 70, "time": "2024-03-09T14:00:00Z", "source": WATCH}]))
        self.ingest({"data": {"metrics": [{"name": "heart_rate", "units": "count/min", "data": [
            {"date": "2024-03-09 08:00:00 -0600", "Avg": 90, "Min": 90, "Max": 90, "source": WATCH}]}]}})
        self.assertEqual(pts(self.store.summary(), "hr_avg"), {D1: 70})

    def test_iphone_test_ping_is_skipped(self):
        self.assertEqual(self.ingest({"source": "healthkit_ios", "test": True, "message": "Test ping from Life Dashboard",
                                      "timestamp": "2024-03-10T20:00:00Z"}), "skipped")

    def test_iphone_only_keys_ignored(self):
        p = ios(daily_totals=[{"date": D1, "steps": 5000}],
                activity_rings=[{"date": D1, "move_kcal": 420, "move_goal_kcal": 500, "exercise_minutes": 31,
                                 "exercise_goal_minutes": 30, "stand_hours": 10, "stand_goal_hours": 12}],
                walking_speed=[{"uuid": "ws-1", "meters_per_second": 1.3, "start_time": "2024-03-09T15:00:00Z",
                                "end_time": "2024-03-09T15:10:00Z", "source": WATCH}])
        self.assertNotIn(self.ingest(p), ("skipped", "duplicate"))
        self.assertEqual(pts(self.store.summary(), "steps"), {D1: 5000})

    def test_reprocess_gives_the_same(self):
        for p in (android(heart_rate_variability=hrv(D1, 30)), ios(seq=2, **everyday(), heart_rate_variability=hrv(D2, 48),
                  blood_pressure=[{"uuid": "bp-1", "systolic": 121, "diastolic": 79, "time": "2024-03-09T13:05:00Z", "source": CUFF}])):
            b = json.dumps(p).encode()
            rx.archive(b)
            self.store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())
        want = self.store.summary()
        fresh = rx.Store()
        self.assertEqual(fresh.catch_up(), 2)
        got = fresh.summary()
        self.assertEqual((got["metrics"], got["bp_readings"]), (want["metrics"], want["bp_readings"]))

    def test_a_store_from_before_gets_the_app_column(self):
        self.ingest(android(heart_rate=[{"uuid": "hr-1", "bpm": 70, "time": "2024-03-09T14:00:00Z", "source": WATCH}]))
        self.store.save() if hasattr(self.store, "save") else None
        cols = [r[1] for r in self.store.db.execute("PRAGMA table_info(samples)")]
        self.assertIn("app", cols)


OTHER = "com.example.fictionalband"   # (#1701) another sender of the Life Dashboard Protocol, with a source of its own


def other(seq=1, **keys):
    return upload(OTHER, seq, **keys)


def hrv_by(day_utc, ms, method=None):
    return [{**r, **({"method": method} if method is not None else {})} for r in hrv(day_utc, ms)]


def hrv_bucket(day_utc, avg, method=None):
    return [{"bucket_start": f"{day_utc}T14:00:00Z", "bucket_end": f"{day_utc}T15:00:00Z", "sample_count": 4, "avg": avg,
             "min": avg - 5, "max": avg + 5, **({"method": method} if method is not None else {})}]


class AnotherSender(Base):
    """(#1701, R4) An upload from another sender, whatever its source, is folded in as the Android app's is (owner,
    2026-12-18). Its HRV is read by its own "method" (R28); without one it is kept as neither RMSSD nor SDNN, on no
    line. An iPhone's HRV stays SDNN and Health Connect's RMSSD."""

    def test_its_upload_shows_as_the_android_apps_would(self):
        self.assertNotIn(self.ingest(other(**everyday())), ("skipped", "duplicate"))
        android_store = rx.Store("9")
        self.ingest(android(**everyday()), android_store)
        a, b = self.store.summary(), android_store.summary()
        for k in ("hr_avg", "weight", "sleep_h", "sleep_deep_min", "steps", "distance_km"):
            self.assertEqual(pts(a, k), pts(b, k), k)
        self.assertTrue(pts(a, "steps"), "nothing came in")
        self.assertEqual(a["exercise"], b["exercise"])

    def test_a_screen_time_upload_isnt_a_health_upload(self):
        """The protocol's Screen Time payload ("source": "screen_time", the Android app's): not health data, so it's left
        out as before, and moves neither the time zone, nor the last upload, nor "watch synced" (a store's fold)."""
        self.ingest(android(daily_totals=[{"date": D1, "steps": 4321}]))
        before = (self.store.meta("tz"), self.store.meta("last_payload"))
        screen = {"source": "screen_time", "timezone": "Europe/Amsterdam", "sequence": 9, "timestamp": "2024-03-11T07:15:04Z",
                  "app_version": "1.36.0", "screen_time": [{"date": D2, "total_screen_time_minutes": 6, "apps": [
                      {"package": "org.example.fictional", "name": "Fictional", "minutes": 6}]}],
                  "daily_totals": [{"date": D1, "steps": 1}]}
        self.assertEqual(self.ingest(screen), "skipped")
        self.assertEqual((self.store.meta("tz"), self.store.meta("last_payload")), before)
        self.assertEqual(pts(self.store.summary(), "steps"), {D1: 4321})

    def test_its_test_upload_is_still_skipped(self):
        self.assertEqual(self.ingest(other(test=True, **everyday())), "skipped")
        self.assertEqual(pts(self.store.summary(), "steps"), {})

    def test_its_hrv_without_a_method_is_kept_on_no_line(self):
        self.ingest(android(heart_rate_variability=hrv(D1, 30)))
        self.ingest(other(seq=2, heart_rate_variability=hrv_by(D2, 50)))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 30}, {}))   # not RMSSD's, nor SDNN's
        self.assertEqual(self.store.db.execute("SELECT v FROM samples WHERE uuid=?", (f"hrv-{D2}",)).fetchall(), [(50,)])

    def test_alone_its_hrv_without_a_method_makes_no_line(self):
        self.ingest(other(heart_rate_variability=hrv_by(D1, 50) + hrv_bucket(D2, 44)))
        s = self.store.summary()
        self.assertNotIn("hrv", names(s))
        self.assertNotIn("hrv_sdnn", names(s))
        self.assertEqual(self.store.db.execute("SELECT type, avg FROM buckets").fetchall(), [(rx.HRV_UNKNOWN, 44)])

    def test_its_hrv_buckets_without_a_method_are_kept_on_no_line(self):
        self.ingest(android(heart_rate_variability=hrv_bucket(D1, 30)))
        self.ingest(other(seq=2, heart_rate_variability=hrv_bucket(D2, 44)))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 30}, {}))

    def test_its_hrv_with_a_method_is_read_by_it(self):
        self.ingest(android(heart_rate_variability=hrv(D1, 30)))
        self.ingest(other(seq=2, heart_rate_variability=hrv_by("2024-03-08", 34, "rmssd") + hrv_by(D2, 48, "sdnn")))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({"2024-03-08": 34, D1: 30}, {D2: 48}))

    def test_its_hrv_buckets_with_a_method_are_read_by_it(self):
        self.ingest(android(heart_rate_variability=hrv_bucket(D1, 30)))
        self.ingest(other(seq=2, heart_rate_variability=hrv_bucket("2024-03-08", 34, "rmssd") + hrv_bucket(D2, 48, "sdnn")))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({"2024-03-08": 34, D1: 30}, {D2: 48}))

    def test_a_method_that_isnt_rmssd_or_sdnn_is_none(self):
        self.ingest(other(heart_rate_variability=hrv_by(D1, 50, "RMSSD") + hrv_bucket(D2, 44, ["sdnn"])))
        self.ingest(android(seq=2, heart_rate_variability=hrv_by("2024-03-08", 30, "x")))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({"2024-03-08": 30}, {}))   # Health Connect's: by its source

    def test_its_hrv_stays_off_the_iphones_line(self):
        """(#1943) Its samples keep its own source as their app, never an iPhone's, even one that reads as an iPhone's
        once its invisible characters are left out: its HRV without a method stays on no line."""
        self.ingest(other(heart_rate_variability=hrv_by(D1, 50)))
        self.ingest(upload("health\u200bkit_ios", seq=2, heart_rate_variability=hrv_by(D2, 48)))
        s = self.store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({}, {}))
        self.assertEqual(sorted(self.store.db.execute("SELECT app, method FROM samples")), [("", "unknown"), (OTHER, "unknown")])

    def test_a_deleted_hrv_of_its_goes(self):
        self.ingest(other(heart_rate_variability=hrv_by(D1, 42, "rmssd")))
        self.ingest(other(seq=2, deleted_records=[{"type": "heart_rate_variability", "uuid": f"hrv-{D1}"}]))
        self.assertEqual(pts(self.store.summary(), "hrv"), {})

    def test_a_database_from_before_reads_its_hrv_by_the_phone_that_sent_it(self):
        """A watch.db from before #1701: its HRV samples have no method. They load, read as before: an iPhone's SDNN,
        an Android's RMSSD; new ones keep their method."""
        old = sqlite3.connect(":memory:")
        old.executescript("""
            CREATE TABLE processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
            CREATE TABLE samples(type TEXT, uuid TEXT, t INTEGER, day TEXT, v REAL, v2 REAL, src TEXT, v3 REAL, app TEXT,
                PRIMARY KEY(type, uuid));
            CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);""")
        old.execute("INSERT INTO samples VALUES('heart_rate_variability', 'hrv-a', 1710000000, ?, 30, NULL, ?, NULL, NULL)", (D1, WATCH))
        old.execute("INSERT INTO samples VALUES('heart_rate_variability', 'hrv-i', 1710086400, ?, 48, NULL, ?, NULL, ?)", (D2, WATCH, rx.IOS))
        old.execute("INSERT INTO meta VALUES('saved', '20240310000000000000')")
        old.commit()
        crypto.write_file(os.path.join(self.dir, "watch.db"), old.serialize())
        store = rx.Store()
        self.assertIn("method", {r[1] for r in store.db.execute("PRAGMA table_info(samples)")})
        s = store.summary()
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 30}, {D2: 48}))
        self.ingest(other(heart_rate_variability=hrv_by("2024-03-08", 50)), store)
        store.save()
        s = rx.Store().summary()   # saved and loaded again
        self.assertEqual((pts(s, "hrv"), pts(s, "hrv_sdnn")), ({D1: 30}, {D2: 48}))


class TotalsPerSender(Base):
    """(#1944) Each sender's daily totals are kept apart, each upload's sequence compared only with its own sender's
    (every install counts its own). A day's figures are one sender's for each total, never two added: Health Connect's,
    else the iPhone's, else another sender's (of several, the one whose name sorts first)."""

    def day(self, steps=None, distance=None, date=D1):
        return {"date": date, **({"steps": steps} if steps is not None else {}),
                **({"distance_meters": distance} if distance is not None else {})}

    def test_another_senders_far_higher_sequence_doesnt_keep_the_phones_later_uploads_out(self):
        self.ingest(android(seq=5, daily_totals=[self.day(1000)]))
        self.ingest(other(seq=90000, daily_totals=[self.day(400), self.day(500, date=D2)]))
        self.ingest(android(seq=6, daily_totals=[self.day(1500), self.day(2500, date=D2)]))
        self.assertEqual(pts(self.store.summary(), "steps"), {D1: 1500, D2: 2500})
        self.ingest(other(seq=90001, daily_totals=[self.day(450, date=D2)]))   # its own later upload still applies to its own
        self.ingest(android(seq=7, daily_totals=[self.day(2600, date=D2)]))
        self.assertEqual(pts(self.store.summary(), "steps"), {D1: 1500, D2: 2600})

    def test_another_senders_lower_sequence_is_still_applied_to_its_own_days(self):
        self.ingest(android(seq=90000, daily_totals=[self.day(1000)]))   # the phone sends no distance that day
        self.ingest(other(seq=3, daily_totals=[self.day(700, 5000)]))
        s = self.store.summary()
        self.assertEqual((pts(s, "steps"), pts(s, "distance_km")), ({D1: 1000}, {D1: 5.0}))
        self.ingest(other(seq=4, daily_totals=[self.day(720, 5200)]))   # its own newer upload replaces its own day
        self.ingest(other(seq=2, daily_totals=[self.day(10, 1)]))   # and its own older one doesn't (R31, per sender)
        s = self.store.summary()
        self.assertEqual((pts(s, "steps"), pts(s, "distance_km")), ({D1: 1000}, {D1: 5.2}))

    def test_a_day_both_sent_shows_the_android_apps(self):
        self.ingest(other(seq=50, daily_totals=[self.day(800, 900, date=d) for d in ("2024-03-07", "2024-03-08", D1)]))
        self.ingest(ios(seq=40, daily_totals=[self.day(900, 800, date=d) for d in ("2024-03-08", D1)]))
        self.ingest(android(seq=1, daily_totals=[self.day(1000, 700)]))
        self.ingest(upload("com.example.another", 9, daily_totals=[self.day(600, 600, date="2024-03-07")]))
        s = self.store.summary()
        self.assertEqual(pts(s, "steps"), {"2024-03-07": 600, "2024-03-08": 900, D1: 1000}, "never two senders' added")
        self.assertEqual(pts(s, "distance_km"), {"2024-03-07": 0.6, "2024-03-08": 0.8, D1: 0.7})

    def test_a_day_only_another_sender_sent_shows_its(self):
        self.ingest(android(seq=10, daily_totals=[self.day(1000)]))
        self.ingest(other(seq=1, daily_totals=[self.day(600, 450, date=D2)]))
        s = self.store.summary()
        self.assertEqual((pts(s, "steps"), pts(s, "distance_km")), ({D1: 1000, D2: 600}, {D2: 0.45}))

    def test_a_source_that_reads_as_the_android_apps_is_another_senders(self):
        """A source that, cleaned, would be the Android app's key (#1943: "") keeps its own row, never the phone's."""
        self.ingest(android(seq=1, daily_totals=[self.day(1000)]))
        self.ingest(upload("health_connect​", 99999, daily_totals=[self.day(5, 5)]))
        self.ingest(android(seq=2, daily_totals=[self.day(1200)]))
        s = self.store.summary()
        self.assertEqual((pts(s, "steps"), pts(s, "distance_km")), ({D1: 1200}, {D1: 0.01}))
        self.assertEqual(sorted(self.store.db.execute("SELECT sender, seq FROM totals")), [("", 99999), (rx.ANDROID, 2)])

    def test_a_database_from_before_keeps_its_totals_as_the_android_apps(self):
        """A watch.db from before #1944: one totals row a day, without a sender. Each row is kept, as the Android
        app's, with its sequence; another sender's upload for the same day is kept beside it."""
        old = sqlite3.connect(":memory:")
        old.executescript("""
            CREATE TABLE processed(seq INTEGER, digest TEXT PRIMARY KEY, at TEXT);
            CREATE TABLE totals(day TEXT PRIMARY KEY, seq INTEGER, steps REAL, distance REAL, active_cal REAL, total_cal REAL);
            CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);""")
        old.execute("INSERT INTO totals VALUES(?, 30, 1000, 800, 50, 2000)", (D1,))
        old.execute("INSERT INTO totals VALUES(?, 31, 1100, NULL, NULL, NULL)", (D2,))
        old.execute("INSERT INTO meta VALUES('saved', '20240310000000000000')")
        old.commit()
        crypto.write_file(os.path.join(self.dir, "watch.db"), old.serialize())
        store = rx.Store()
        self.assertEqual(store.db.execute("SELECT day, sender, seq, steps, distance, active_cal, total_cal FROM totals ORDER BY day").fetchall(),
                         [(D1, rx.ANDROID, 30, 1000, 800, 50, 2000), (D2, rx.ANDROID, 31, 1100, None, None, None)])
        self.ingest(android(seq=29, daily_totals=[self.day(5)]), store)   # older than the row it kept: not applied
        self.ingest(other(seq=1, daily_totals=[self.day(600, 450, date=D2)]), store)
        store.save()
        store = rx.Store()   # saved and loaded again
        s = store.summary()
        self.assertEqual((pts(s, "steps"), pts(s, "distance_km")), ({D1: 1000, D2: 1100}, {D1: 0.8, D2: 0.45}))
        self.assertEqual(store.db.execute("SELECT count(*) FROM totals").fetchone(), (3,))


if __name__ == "__main__":
    unittest.main()
