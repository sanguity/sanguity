"""A phone upload with values that aren't numbers (0.3.0 security pass): watch/receiver.py keeps only finite numbers
from an upload (readings, hourly buckets, a day's totals, sleep and its stages, a workout's length; Health Auto
Export's the same), and a summary is written from a store an older version filled with such values. A profile whose
summary can't be written doesn't stop the receiver at its start, nor the cycle sweep for the other profiles; and a
cycle deletion says it's done in cycle.json even when that profile's summary fails. An upload that fails part-way
leaves nothing behind, nor does reading it again at each restart (#1577). A profile whose watch.db can't be read is
set aside and its uploads folded in again, the others started as they were; a first start with demo data leaves
its summary (#596); a zero-filled one, or one whose seal fails under an older key, too, while one sealed with a key
the key file lacks, or a readable one the tables can't be made in, stays where it is; one set aside goes with a
deletion of cycle data asked for (#1728). An upload's sequence that isn't a whole number from 0 to 2^53 - 1 is read as
none, as the Life Dashboard Protocol's R31 says: its days apply, and the next upload's replace them (#1701). All data
here is fictional.

  python tests/test_receiver_poison.py
"""
import hashlib, importlib.util, json, math, os, shutil, socket, sqlite3, subprocess, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-rx-poison-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "app"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("app", "records", "keys"):
    os.makedirs(os.path.join(TMP, d), exist_ok=True)

from server import crypto   # noqa: E402

crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])
crypto.keyring.load()
spec = importlib.util.spec_from_file_location("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
rx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rx)

T = "2026-12-01T10:00:00Z"
GOOD = {"uuid": "h-good", "bpm": 61, "time": T}
Z = "-0600"


def hc(**parts):
    return {"source": "health_connect", "timezone": "UTC", "heart_rate": [GOOD], **parts}


def hae(*metrics, workouts=()):
    return {"data": {"metrics": [{"name": "heart_rate", "units": "count/min",
                                  "data": [{"date": f"2026-12-01 09:00:00 {Z}", "qty": 62, "source": "Fictional Phone"}]},
                                 *metrics], "workouts": list(workouts)}}


# (what the phone sent, a payload with it): each alone stopped the profile's summary, or its upload being folded in
POISON = {
    "a heart rate that's a word": hc(heart_rate=[GOOD, {"uuid": "h2", "bpm": "x", "time": T}]),
    "a heart rate that's a list, true, NaN or past the largest number": hc(heart_rate=[
        GOOD, {"uuid": "h3", "bpm": [1], "time": T}, {"uuid": "h4", "bpm": True, "time": T},
        {"uuid": "h5", "bpm": float("nan"), "time": T}, {"uuid": "h6", "bpm": float("inf"), "time": T}]),
    "a blood pressure's diastolic that's a word": hc(blood_pressure=[{"uuid": "b1", "systolic": 120, "diastolic": "low", "time": T}]),
    "a day's steps in words": hc(daily_totals=[{"date": "2026-12-01", "steps": "lots"}]),
    "a day's total without a date": hc(daily_totals=[{"date": None, "steps": 5}, {"date": ["2026-12-01"], "steps": 6},
                                                     {"date": "first of December", "steps": 7}]),
    "an upload's sequence in words": hc(sequence="x", daily_totals=[{"date": "2026-12-01", "steps": 800}]),
    "Health Auto Export's sleep hours past a day": hae({"name": "sleep_analysis", "units": "hr", "data": [
        {"date": f"2026-12-01 00:00:00 {Z}", "sleepEnd": f"2026-12-01 07:00:00 {Z}", "deep": 1e300, "rem": 1.5, "source": "Fictional Phone"}]}),
    "a day's distance in words": hc(daily_totals=[{"date": "2026-12-01", "steps": 900, "distance_meters": "far",
                                                   "active_calories": "some", "total_calories": [1]}]),
    "an hourly bucket in words": hc(heart_rate=[GOOD, {"bucket_start": T, "bucket_end": "2026-12-01T11:00:00Z",
                                                       "avg": "x", "min": "x", "max": "x", "sample_count": "x", "complete": True}],
                                    steps=[{"bucket_start": T, "bucket_end": "2026-12-01T11:00:00Z", "total": "lots", "complete": True}]),
    "a sleep stage that isn't an object": hc(sleep=[{"uuid": "s1", "session_end_time": T, "duration_seconds": 100, "stages": ["deep"]}]),
    "sleep stages that are an object": hc(sleep=[{"uuid": "s2", "session_end_time": T, "duration_seconds": 100, "stages": {"deep": 1}}]),
    "a sleep stage named by a list": hc(sleep=[{"uuid": "s3", "session_end_time": T, "stages": [{"stage": ["deep"], "duration_seconds": 60}]}]),
    "a night's length in words": hc(sleep=[{"uuid": "s4", "session_end_time": T, "duration_seconds": "long"}]),
    "a stage's length in words": hc(sleep=[{"uuid": "s5", "session_end_time": T, "stages": [{"stage": "deep", "duration_seconds": "long"}]}]),
    "a workout's length in words": hc(exercise=[{"uuid": "e1", "start_time": T, "end_time": "2026-12-01T10:30:00Z",
                                                 "type": 56, "name": "running", "duration_seconds": "x"}]),
    "Health Auto Export's steps as NaN": hae({"name": "step_count", "units": "count",
                                              "data": [{"date": f"2026-12-01 09:00:00 {Z}", "qty": "nan", "source": "Fictional Phone"}]}),
    "Health Auto Export's heart rate past the largest number": hae({"name": "resting_heart_rate", "units": "count/min",
                                                                    "data": [{"date": f"2026-12-01 08:00:00 {Z}", "qty": "1e999", "source": "Fictional Phone"}]}),
    "Health Auto Export's sleep past the largest number": hae({"name": "sleep_analysis", "units": "hr", "data": [
        {"date": f"2026-12-01 00:00:00 {Z}", "sleepEnd": f"2026-12-01 07:00:00 {Z}", "deep": "inf", "rem": 1.5, "source": "Fictional Phone"}]}),
    "Health Auto Export's workout length past the largest number": hae(workouts=[
        {"name": "Running", "start": f"2026-12-01 07:00:00 {Z}", "end": f"2026-12-01 07:30:00 {Z}", "duration": "inf"},
        {"name": "Walking", "start": f"2026-12-01 08:00:00 {Z}", "end": f"2026-12-01 08:30:00 {Z}",
         "duration": {"qty": "1e999", "units": "min"}}]),
}

# what a store holds, column by column: each a number (or nothing), never a word
NUMBERS = {"samples": ("v", "v2", "v3"), "buckets": ("n", "avg", "min", "max", "total"), "sleep": ("duration",),
           "exercise": ("duration",), "totals": ("steps", "distance", "active_cal", "total_cal"), "hae_points": ("v", "mn", "mx")}


def finite(v):
    return v is None or (isinstance(v, (int, float)) and math.isfinite(v))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rx-", dir=TMP)
        self.keys = os.path.join(self.dir, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(self.keys))
        self.old = rx.DATA, rx.KEYS_FILE, rx.SECRET_FILE
        rx.DATA, rx.KEYS_FILE, rx.SECRET_FILE = self.dir, self.keys, os.path.join(self.dir, "no-legacy-secret")
        rx._keys.update(sig=False, doc=None)

    def tearDown(self):
        rx.DATA, rx.KEYS_FILE, rx.SECRET_FILE = self.old
        rx._keys.update(sig=False, doc=None)

    def new_key(self):
        """A new key put first in the key file, the older ones kept (rotation), as it was again after the test."""
        key_file = os.environ["SANGUITY_KEY_FILE"]
        with open(key_file, encoding="ascii") as f:
            keys = f.read()

        def put_back():
            with open(key_file, "w", encoding="ascii") as f:
                f.write(keys)
            crypto.keyring.reset()
        self.addCleanup(put_back)
        crypto.add_key(key_file)
        crypto.keyring.reset()

    def sealed_keys(self, **doc):
        crypto.write_file(self.keys, json.dumps({"legacy": False, **doc}).encode())
        rx._keys.update(sig=False, doc=None)

    def ingest(self, store, p):
        b = json.dumps(p).encode()
        return store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())

    def daily(self, slot=""):
        return json.loads(crypto.read_file(rx.summary_file(slot)))

    def pts(self, doc, key):
        return dict(next((m["pts"] for m in doc["metrics"] if m["key"] == key), []))

    def poisoned(self, slot=""):
        """A store as a receiver from before kept such uploads: each value as sent."""
        store = rx.Store(slot)
        q = store.db.execute
        q("INSERT INTO samples(type, uuid, t, day, v, v2, src, v3, app) VALUES('heart_rate', 'g', 1764583200, '2026-12-01', 61, NULL, NULL, NULL, NULL)")
        q("INSERT INTO samples(type, uuid, t, day, v, v2, src, v3, app) VALUES('heart_rate', 'p', 1764583200, '2026-12-01', 'x', NULL, NULL, NULL, NULL)")
        q("INSERT INTO samples(type, uuid, t, day, v, v2, src, v3, app) VALUES('weight', 'w', 1764583200, '2026-12-01', 'heavy', NULL, NULL, NULL, NULL)")
        q("INSERT INTO buckets VALUES('heart_rate', 1764583200, 1764586800, '2026-12-01', 'x', 'x', 'x', 'x', 'x')")
        q("INSERT INTO totals VALUES('2026-12-01', 'health_connect', 'x', 'lots', 'far', 'some', 'many')")
        q("INSERT INTO totals VALUES(NULL, 'health_connect', 0, 5, NULL, NULL, NULL)")
        q("INSERT INTO sleep VALUES('s1', 1764583200, '2026-12-01', 100, '[\"deep\"]', NULL)")
        q("INSERT INTO sleep VALUES('s2', 1764583200, '2026-11-30', 'long', '{\"deep\": 1}', NULL)")
        q("INSERT INTO sleep VALUES('s3', 1764583200, '2026-11-29', 0, '[{\"stage\": [\"deep\"], \"duration_seconds\": 60}]', NULL)")
        q("INSERT INTO exercise(uuid, start_t, end_t, day, type, name, title, duration, src, hr) "
          "VALUES('e1', 1764583200, 1764585000, '2026-12-01', '56', 'running', NULL, 'x', NULL, NULL)")
        q("INSERT INTO hae_points VALUES('steps', 'Fictional Phone', 1764583200, '2026-12-01', NULL, NULL, NULL)")
        q("INSERT INTO hae_points VALUES('hr_rest', 'Fictional Phone', 1764583200, '2026-12-01', 'x', NULL, NULL)")
        store.save()
        return store


class Ingest(Base):
    def test_each_value_that_isnt_a_number_is_left_out_and_the_summary_written(self):
        for what, payload in POISON.items():
            with self.subTest(what):
                rx.DATA = tempfile.mkdtemp(prefix="rx-", dir=TMP)
                store = rx.Store("")
                res = self.ingest(store, payload)
                self.assertTrue(res.endswith("records"), res)
                for table, cols in NUMBERS.items():
                    for row in store.db.execute(f"SELECT {', '.join(cols)} FROM {table}"):
                        self.assertTrue(all(finite(v) for v in row), f"{table} keeps {row!r}")
                for day, seq in store.db.execute("SELECT day, seq FROM totals"):
                    self.assertRegex(day, r"^\d{4}-\d\d-\d\d$")
                    self.assertIsInstance(seq, int)
                for (stages,) in store.db.execute("SELECT stages FROM sleep"):
                    st = json.loads(stages)
                    self.assertIsInstance(st, list)
                    self.assertTrue(all(isinstance(s, dict) and finite(s.get("duration_seconds"))
                                        and isinstance(s.get("stage"), (str, type(None))) for s in st), stages)
                store.save()
                store.write_summary()
                doc = self.daily()
                self.assertEqual(self.pts(doc, "hr_avg").get("2026-12-01"), 61 if "heart_rate" in payload else 62, "the good reading beside it kept")

    def test_the_rest_of_a_day_and_a_workout_are_kept(self):
        store = rx.Store("")
        self.ingest(store, POISON["a day's distance in words"])
        self.ingest(store, POISON["a workout's length in words"])
        store.write_summary()
        doc = self.daily()
        self.assertEqual(self.pts(doc, "steps"), {"2026-12-01": 900})
        self.assertNotIn("distance_km", [m["key"] for m in doc["metrics"]])
        self.assertEqual([w["minutes"] for w in doc["exercise"]], [30], "its start and end give its length")

    def test_a_later_upload_of_the_same_day_after_a_sequence_in_words(self):
        store = rx.Store("")
        self.ingest(store, POISON["an upload's sequence in words"])
        self.assertTrue(self.ingest(store, hc(sequence=2, daily_totals=[{"date": "2026-12-01", "steps": 900}])).endswith("records"))
        store.write_summary()
        self.assertEqual(self.pts(self.daily(), "steps"), {"2026-12-01": 900})

    def test_health_auto_export_sleep_hours_past_a_day(self):
        store = rx.Store("")
        self.ingest(store, POISON["Health Auto Export's sleep hours past a day"])
        self.assertEqual(sorted(s for (s,) in store.db.execute("SELECT stage FROM hae_sleep")), ["rem"])

    def test_health_auto_export_sleep_and_workouts_past_the_largest_number(self):
        store = rx.Store("")
        self.ingest(store, POISON["Health Auto Export's sleep past the largest number"])
        self.ingest(store, POISON["Health Auto Export's workout length past the largest number"])
        self.assertEqual(sorted(s for (s,) in store.db.execute("SELECT stage FROM hae_sleep")), ["rem"], "the stage that is a number kept")
        self.assertEqual(sorted(d for (d,) in store.db.execute("SELECT duration FROM exercise")), [1800, 1800], "from start and end")


class Sequence(Base):   # #1701: the Life Dashboard Protocol's R31
    def steps(self, store):
        return store.db.execute("SELECT steps FROM totals WHERE day = '2026-12-01'").fetchone()[0]

    def day(self, steps, **seq):
        return hc(**seq, daily_totals=[{"date": "2026-12-01", "steps": steps}])

    def test_an_upload_without_a_sequence_applies_its_days(self):
        store = rx.Store("")
        self.ingest(store, self.day(1530, sequence=1843))
        self.ingest(store, self.day(1204))   # an older app's upload, without one: not known to be older
        self.assertEqual(self.steps(store), 1204)
        self.ingest(store, self.day(1300, sequence=1))   # what came without one is replaced by what comes next
        self.assertEqual(self.steps(store), 1300)

    def test_a_sequence_that_isnt_a_whole_number_from_0_to_2_53_less_1_is_read_as_none(self):
        for seq in (2 ** 53, 1850.5, "1850", -1, True):
            with self.subTest(seq=seq):
                rx.DATA = tempfile.mkdtemp(prefix="rx-", dir=TMP)
                store = rx.Store("")
                self.ingest(store, self.day(1000, sequence=1849))
                self.ingest(store, self.day(2000, sequence=seq))
                self.assertEqual(self.steps(store), 2000, "applied, as an upload without a sequence")
                self.ingest(store, self.day(3000, sequence=5))
                self.assertEqual(self.steps(store), 3000, "and replaced by the next")
                self.assertEqual({type(s) for (s,) in store.db.execute("SELECT seq FROM totals")}, {int})

    def test_a_whole_number_written_with_a_decimal_point_counts_by_its_value(self):
        store = rx.Store("")
        self.ingest(store, self.day(1000, sequence=1849))
        self.ingest(store, self.day(2000, sequence=1850.0))
        self.assertEqual(self.steps(store), 2000)
        self.ingest(store, self.day(3000, sequence=1845.0))   # older than 1850: the day stays
        self.assertEqual(self.steps(store), 2000)


class Deletions(Base):   # #1483
    def test_a_deletions_uuid_is_matched_as_it_is_never_as_a_pattern(self):
        """A deletion takes its sample and the series' samples ("<uuid>#<n>"); "%" or "_" in it are just characters."""
        store = rx.Store()
        self.ingest(store, hc(heart_rate=[{"uuid": "a#1", "bpm": 61, "time": T}, {"uuid": "b#1", "bpm": 62, "time": T},
                                          {"uuid": "a", "bpm": 63, "time": T}]))
        left = lambda: sorted(u for (u,) in store.db.execute("SELECT uuid FROM samples WHERE type='heart_rate'"))
        for u in ("%", "_", "_#%", "%#1"):
            self.ingest(store, {"source": "health_connect", "timezone": "UTC", "deleted_records": [{"type": "heart_rate", "uuid": u}]})
            self.assertEqual(left(), ["a", "a#1", "b#1"], u)
        self.ingest(store, {"source": "health_connect", "timezone": "UTC", "deleted_records": [{"type": "heart_rate", "uuid": "a"}]})
        self.assertEqual(left(), ["b#1"])


class FailedUpload(Base):
    """(#1577) An upload that fails part-way leaves nothing behind: not in the store that took it, and not after each
    restart that reads it again from raw/."""
    def state(self, store):
        q = store.db.execute
        return (q("SELECT * FROM buckets ORDER BY type, start").fetchall(),
                q("SELECT seq, digest FROM processed ORDER BY digest").fetchall())

    def test_an_upload_that_fails_part_way_leaves_nothing(self):
        self.sealed_keys(slots=["1"], profiles=[{"slot": "1", "secret": "fictional-secret-1"}])
        bucket = lambda avg, n: {"bucket_start": T, "bucket_end": "2026-12-01T11:00:00Z", "avg": avg, "min": avg,
                                 "max": avg, "sample_count": n}
        store = rx.Store("1")
        self.ingest(store, hc(heart_rate=[bucket(60, 10)]))
        store.save()
        before = self.state(store)
        bad = json.dumps(hc(heart_rate=[bucket(120, 30)], sleep=[{"uuid": "s1", "duration_seconds": 100}])).encode()
        digest, path = rx._archive(bad, "1")   # archived as the receiver does, then folded in
        self.assertFalse(rx.fold({"1": store}, ("1", path, digest)))
        self.assertEqual(self.state(store), before, "the bucket before the bad record isn't kept")
        store.save()   # as the next good upload's snapshot would
        for restart in (1, 2):
            again = rx.Store("1")
            self.assertEqual(again.catch_up(), 0)
            self.assertEqual(self.state(again), before, f"restart {restart} adds nothing")
            again.save()

    def test_a_new_stores_first_upload_that_fails_leaves_nothing_after_a_restart(self):
        """What a new store notes as it's made (its ECGs, doses and workouts' heart rate are folded in as they come)
        isn't taken back with the upload: else the next start reads them all from raw/ again, the failed one's too."""
        self.sealed_keys(slots=["1"], profiles=[{"slot": "1", "secret": "fictional-secret-1"}])
        store = rx.Store("1")
        dose = {"displayText": "Fictional Tablet", "start": f"2026-12-01 08:00:00 {Z}", "status": "Taken"}
        bad = json.dumps({"data": {"metrics": [], "workouts": 5, "medications": [dose]}}).encode()   # workouts not a list
        digest, path = rx._archive(bad, "1")
        self.assertFalse(rx.fold({"1": store}, ("1", path, digest)))
        store.save()   # as the next good upload's snapshot, or the cycle sweep, would
        for restart in (1, 2):
            again = rx.Store("1")
            again.catch_up()
            self.assertEqual(again.db.execute("SELECT count(*) FROM hae_doses").fetchone()[0], 0, f"restart {restart}")
            self.assertEqual(again.db.execute("SELECT count(*) FROM processed").fetchone()[0], 0)
            again.save()


class FarDates(Base):   # #1486
    def test_a_time_at_the_calendars_end_leaves_out_only_its_record(self):
        """A time in year 9999 (or 1) whose offset carries it past the calendar's end can't be put on a day: that
        record is left out, counted in one log line, and the rest of the upload kept."""
        far, first = "9999-12-31T23:00:00-10:00", "0001-01-01T01:00:00+14:00"
        said = []
        real, rx.log = rx.log, lambda *a: said.append(" ".join(map(str, a)))
        self.addCleanup(setattr, rx, "log", real)
        store = rx.Store()
        self.ingest(store, hc(heart_rate=[GOOD, {"uuid": "h-far", "bpm": 70, "time": far},
                                          {"bucket_start": first, "bucket_end": "0001-01-01T02:00:00+14:00", "avg": 70, "sample_count": 3}],
                              sleep=[{"uuid": "s-far", "session_end_time": far, "duration_seconds": 3600}],
                              exercise=[{"uuid": "e-far", "start_time": first, "end_time": far, "name": "running"}],
                              blood_glucose=[{"uuid": "g-far", "time": far, "milligrams_per_deciliter": 100}]))
        self.assertEqual(store.db.execute("SELECT uuid FROM samples").fetchall(), [("h-good",)])
        self.assertEqual(store.db.execute("SELECT count(*) FROM buckets").fetchone()[0], 0)
        self.assertEqual(store.db.execute("SELECT count(*) FROM sleep").fetchone()[0], 0)
        self.assertEqual(store.db.execute("SELECT count(*) FROM exercise").fetchone()[0], 0)
        self.assertEqual(self.pts(store.summary(), "hr_avg"), {"2026-12-01": 61})
        self.assertEqual([x for x in said if "on a day" in x], ["left out 4 records whose time can't be put on a day"])
        self.ingest(store, hae(workouts=[{"name": "Running", "start": "9999-12-31 20:00:00 -1000", "end": "9999-12-31 23:00:00 -1000"}]))
        self.assertEqual(store.db.execute("SELECT count(*) FROM exercise").fetchone()[0], 0, "nor Health Auto Export's")


class PoisonedStore(Base):
    def test_a_store_an_older_version_filled_is_summarised(self):
        self.poisoned().write_summary()
        doc = self.daily()
        self.assertIn("2026-12-01", self.pts(doc, "hr_avg"))
        for m in doc["metrics"]:
            self.assertTrue(all(isinstance(v, (int, float)) and math.isfinite(v) for _, v in m["pts"]), m["key"])
        self.assertEqual(len(doc["exercise"]), 1)
        self.assertEqual(doc["exercise"][0]["minutes"], 30)

    def test_an_older_stores_sequence_in_words_doesnt_stop_the_next_upload(self):
        store = self.poisoned()
        self.assertTrue(self.ingest(store, hc(sequence=3, daily_totals=[{"date": "2026-12-01", "steps": 900}])).endswith("records"))
        store.write_summary()
        self.assertEqual(self.pts(self.daily(), "steps"), {"2026-12-01": 900})


class StartUp(Base):
    """The receiver itself, started as Docker starts it."""
    def start(self):
        port = free_port()
        env = {**os.environ, "DATA": self.dir, "KEYS_FILE": self.keys, "PORT": str(port),
               "SECRET_FILE": os.path.join(self.dir, "no-legacy-secret")}
        p = subprocess.Popen([sys.executable, "-I", os.path.join(ROOT, "watch", "receiver.py")], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        up = False
        for _ in range(300):
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                up = True
                break
            except OSError:
                if p.poll() is not None:
                    break
                time.sleep(0.1)
        if p.poll() is None:
            p.terminate()
        out = p.communicate(timeout=30)[0]
        return up, out

    def two_profiles(self, **more):
        self.sealed_keys(slots=["1", "2"], profiles=[{"slot": "1", "secret": "fictional-secret-1"},
                                                     {"slot": "2", "secret": "fictional-secret-2"}], **more)
        good = rx.Store("1")
        self.ingest(good, hc())
        good.save()

    def test_a_poisoned_store_without_a_summary_starts_and_is_summarised(self):
        self.two_profiles()
        self.poisoned("2")
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertTrue(os.path.isfile(rx.summary_file("1")))
        self.assertIn("2026-12-01", self.pts(self.daily("2"), "hr_avg"))
        self.assertNotIn("Traceback", out)

    def test_uploads_newer_than_the_snapshot_read_again_at_start(self):
        self.two_profiles()
        store = self.poisoned("2")
        os.makedirs(os.path.dirname(rx.summary_file("2")), exist_ok=True)
        crypto.write_file(rx.summary_file("2"), b'{"metrics": [], "exercise": []}')
        rx.archive(json.dumps(POISON["a day's steps in words"]).encode(), "2")   # newer than the snapshot
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertIn("folded in 1 uploads of 2", out)
        self.assertEqual(self.pts(self.daily("2"), "steps"), {})

    def test_the_first_start_after_an_update_cleans_cycle_records_of_a_poisoned_store(self):
        self.two_profiles(cycle=[])
        store = self.poisoned("2")
        store.db.execute("DELETE FROM meta WHERE k='cycle_left_out'")   # as 0.2.1 left every store
        store.save()
        os.makedirs(os.path.dirname(rx.summary_file("2")), exist_ok=True)
        crypto.write_file(rx.summary_file("2"), b'{"metrics": [], "exercise": []}')
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertEqual(rx.Store("2").meta("cycle_left_out"), rx.cycle.LEFT_OUT)

    def test_a_summary_that_fails_for_any_reason_doesnt_stop_the_start(self):
        self.two_profiles()
        store = rx.Store("2")
        store.db.execute("INSERT INTO exercise(uuid, start_t, end_t, day, type, name, title, duration, src, hr) "
                         "VALUES('e1', 1764583200, 1764585000, '2026-12-01', NULL, 'running', NULL, 1800, NULL, '{')")
        store.save()   # a workout's heart rate that can't be read: the summary stops at it
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertTrue(os.path.isfile(rx.summary_file("1")), "the other profile's is written")
        self.assertIn("FAILED", out)
        self.assertNotIn("Traceback", out)

    # (#596) a slot whose watch.db can't be read is set aside, and its uploads are folded in again from raw/
    def damaged_slot(self, damage, plain=None):
        self.two_profiles()
        store = rx.Store("2")
        body = json.dumps(hc()).encode()
        rx.archive(body, "2")   # as the receiver keeps each upload
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        store.save()
        db = os.path.join(rx.slot_dir("2"), "watch.db")
        damage(db)
        with open(db, "rb") as f:
            bad = f.read()
        rows = lambda slot: rx.Store(slot).db.execute("SELECT * FROM samples ORDER BY type, uuid").fetchall()
        other = rows("1")
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertNotIn("Traceback", out)
        aside = [n for n in os.listdir(rx.slot_dir("2")) if n.startswith("watch.db.unreadable-")]
        self.assertEqual(len(aside), 1, os.listdir(rx.slot_dir("2")))
        with open(os.path.join(rx.slot_dir("2"), aside[0]), "rb") as f:
            kept = f.read()
        if plain is None:
            self.assertEqual(kept, bad, "set aside as it was")
        else:   # not sealed: sealed as it is, so nothing is left unsealed
            self.assertTrue(crypto.encrypted(kept))
            self.assertEqual(crypto.unseal(kept), plain)
        said = [l for l in out.splitlines() if os.path.join(rx.slot_dir("2"), aside[0]) in l]
        self.assertEqual(len(said), 1, out)
        self.assertIn("profile 2", said[0], "one line naming the slot and the file")
        self.assertEqual(rx.Store("2").db.execute("SELECT uuid FROM samples").fetchall(), [("h-good",)], "folded in again")
        self.assertEqual(self.pts(self.daily("2"), "hr_avg"), {"2026-12-01": 61})
        self.assertEqual(rows("1"), other, "the other slot's untouched")
        self.assertEqual(self.pts(self.daily("1"), "hr_avg"), {"2026-12-01": 61})
        self.assertEqual([n for n in os.listdir(rx.slot_dir("1")) if "unreadable" in n], [])
        from server import backup
        self.assertEqual([n for n, _ in backup._watch_files(self.dir) if "unreadable" in n], [], "not in a backup")
        self.assertEqual(rx.slots_on_disk(), ["", "1", "2"])

    def test_a_watch_db_sqlite_cant_read_is_set_aside_and_its_uploads_folded_in_again(self):
        self.damaged_slot(lambda db: crypto.write_file(db, b"not a database " * 300))   # sealed garbage

    def test_a_watch_db_whose_seal_fails_its_check_is_set_aside_and_its_uploads_folded_in_again(self):
        def flip(db):
            with open(db, "r+b") as f:
                f.seek(100)
                b = f.read(1)
                f.seek(100)
                f.write(bytes([b[0] ^ 1]))
        self.damaged_slot(flip)

    def test_a_watch_db_of_zeros_is_set_aside_sealed(self):
        zeros = bytes(8192)

        def write(db):
            with open(db, "wb") as f:
                f.write(zeros)
            for ext, data in (("-wal", b"fictional journal page"), ("-shm", b"fictional index")):
                with open(db + ext, "wb") as f:
                    f.write(data)
        self.damaged_slot(write, plain=zeros)
        names = os.listdir(rx.slot_dir("2"))
        self.assertFalse({"watch.db-wal", "watch.db-shm"} & set(names), names)
        for n in names:   # nothing of it left unsealed (its -wal set aside sealed, or gone)
            if n != "raw":
                with open(os.path.join(rx.slot_dir("2"), n), "rb") as f:
                    self.assertTrue(crypto.encrypted(f.read(4)), n)

    def test_a_watch_db_whose_seal_fails_under_an_older_key_is_set_aside(self):
        def flip_then_rotate(db):
            with open(db, "r+b") as f:
                f.seek(100)
                b = f.read(1)
                f.seek(100)
                f.write(bytes([b[0] ^ 1]))
            self.new_key()   # the key it's sealed with is now an older one, still in the key file
        self.damaged_slot(flip_then_rotate)

    def test_a_watch_db_sealed_with_a_key_the_key_file_doesnt_have_still_stops_the_receiver(self):
        self.two_profiles()
        db = os.path.join(rx.slot_dir("1"), "watch.db")
        with open(db, "rb") as f:
            sealed = f.read()
        with open(db, "wb") as f:
            f.write(crypto.MAGIC + b"\0\0\0\0" + sealed[8:])
        up, out = self.start()
        self.assertFalse(up, out[-3000:])
        self.assertEqual(os.listdir(rx.slot_dir("1")), ["watch.db"], "nothing set aside")

    def test_a_first_start_with_demo_data_leaves_its_summary(self):
        self.sealed_keys(slots=[""], profiles=[{"slot": "", "secret": "fictional-secret"}])
        demo = json.dumps({"metrics": [{"key": "hr_avg", "pts": [["2026-12-01", 64]]}], "exercise": []}).encode()
        os.makedirs(os.path.dirname(rx.summary_file("")), exist_ok=True)
        crypto.write_file(rx.summary_file(""), demo)   # as demo/generate.py --watch writes it
        up, out = self.start()
        self.assertTrue(up, out[-3000:])
        self.assertEqual(crypto.read_file(rx.summary_file("")), demo)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "watch.db")), "nothing of its own kept either")


class DamagedFirstProfile(Base):
    """(#596) Slot "": its database set aside goes with the rest of what it keeps when its profile is deleted."""
    def test_set_aside_and_deleted_with_the_slot(self):
        db = os.path.join(self.dir, "watch.db")
        crypto.write_file(db, b"not a database " * 300)
        store = rx.Store("")
        self.assertFalse(store.loaded)
        aside = [os.path.join(self.dir, n) for n in os.listdir(self.dir) if n.startswith("watch.db.unreadable-")]
        self.assertEqual(len(aside), 1)
        self.assertIn(aside[0], rx.slot_paths(""))
        rx._delete_slot({"": store}, "")
        self.assertFalse(os.path.exists(aside[0]))
        self.assertEqual([n for n in os.listdir(self.dir) if "watch.db" in n], [])

    def test_set_aside_it_doesnt_keep_an_older_key_from_going(self):
        from unittest import mock
        from server import atrest, config
        crypto.write_file(os.path.join(self.dir, "watch.db"), b"not a database " * 300)
        rx.Store("").save()
        self.new_key()   # the receiver re-encrypts what it keeps as it starts
        rx.migrate()
        with mock.patch.object(config, "WATCH_STORE", self.dir):
            self.assertEqual(atrest.receiver_on_older_keys(), 0, "it can't be read anyway: no reason to keep the key")


class SetAsideCycle(Base):
    """(#1728) A deletion of cycle data asked for (tracking turned off, or Delete all cycle data) reached only the
    slot's live database and archived uploads: a watch.db set aside as unreadable kept its cycle records until the
    profile was deleted, to be read back with the key and SQLite's recovery. Now every file set aside goes with the
    deletion: it can't be opened to take them out, and the rest of what it held is folded in again from raw/. With no
    deletion asked (a profile that never tracked its cycle) it stays as it was."""
    FLOW = "flow-fictional-1728"

    def set_aside(self, on):
        self.sealed_keys(slots=["3"], profiles=[{"slot": "3", "secret": "fictional-secret-3"}], cycle=["3"] if on else [])
        store = rx.Store("3")
        body = json.dumps(hc(menstruation_flow=[{"uuid": self.FLOW, "flow": 2, "time": T}] if on else [])).encode()
        rx.archive(body, "3")
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        store.save()
        db = os.path.join(rx.slot_dir("3"), "watch.db")
        plain = crypto.read_file(db)
        crypto.write_file(db, bytes(16) + plain[16:])   # its header damaged: SQLite can't open it, its pages still hold it all
        for ext in ("-wal", "-shm"):
            crypto.write_file(db + ext, b"fictional " + ext.encode())
        store = rx.Store("3")
        self.assertFalse(store.loaded, "set aside")
        aside = rx.unreadable("3")
        self.assertEqual(len(aside), 3, os.listdir(rx.slot_dir("3")))
        self.assertEqual(self.FLOW.encode() in crypto.read_file(aside[0]), on, "the records are still in its pages")
        store.catch_up()
        store.save()
        return store, aside

    def assert_gone(self):
        self.assertEqual(rx.unreadable("3"), [])
        self.assertEqual([n for n in os.listdir(rx.slot_dir("3")) if "unreadable" in n], [], "nothing of it left")
        self.assertTrue(os.path.isfile(os.path.join(rx.slot_dir("3"), "watch.db")), "the live database stays")
        self.assertEqual(rx.Store("3").db.execute("SELECT uuid FROM samples").fetchall(), [("h-good",)],
                         "the rest is kept, folded in again from raw/")

    def test_turning_tracking_off_deletes_the_set_aside_copies(self):
        store, _ = self.set_aside(on=True)
        self.sealed_keys(slots=["3"], profiles=[{"slot": "3", "secret": "fictional-secret-3"}], cycle=[], cycle_purge={"3": "tok-off"})
        rx.cycle_sweep({"3": store})
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file("3")))["purged"], "tok-off")
        self.assert_gone()

    def test_deleting_all_cycle_data_deletes_the_set_aside_copies(self):
        store, _ = self.set_aside(on=True)
        self.sealed_keys(slots=["3"], profiles=[{"slot": "3", "secret": "fictional-secret-3"}], cycle=["3"], cycle_purge={"3": "tok-all"})
        rx.cycle_sweep({"3": store})
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file("3")))["purged"], "tok-all")
        self.assert_gone()

    def test_with_no_deletion_asked_they_stay(self):
        store, aside = self.set_aside(on=False)
        rx.cycle_sweep({"3": store})   # tracking never on: the sweep cleans raw/ of cycle records, nothing asked
        self.assertEqual(rx.unreadable("3"), aside)

    def test_one_that_cant_be_removed_doesnt_stop_the_rest_and_isnt_said_done(self):
        """A set-aside name that can't be removed (here a folder) stopped the deletion before the live database and
        raw/: they kept the records too. Now those are cleaned all the same, the deletion isn't said done while it's
        there (tried again at each sweep), and the log says so once, naming neither the profile nor the file."""
        from unittest import mock
        keys = dict(slots=["3"], profiles=[{"slot": "3", "secret": "fictional-secret-3"}])
        self.sealed_keys(**keys, cycle=["3"])
        store = rx.Store("3")
        body = json.dumps(hc(menstruation_flow=[{"uuid": self.FLOW, "flow": 2, "time": T}])).encode()
        rx.archive(body, "3")
        store.ingest(json.loads(body), hashlib.sha256(body).hexdigest())
        store.save()
        stuck = os.path.join(rx.slot_dir("3"), "watch.db.unreadable-20261201100000000000")
        os.mkdir(stuck)
        self.sealed_keys(**keys, cycle=[], cycle_purge={"3": "tok-stuck"})
        said = []
        with mock.patch.object(rx, "log", lambda *a: said.append(" ".join(map(str, a)))):
            rx.cycle_sweep({"3": store})
            rx.cycle_sweep({"3": store})   # tried again: said once
        self.assertEqual(store.db.execute("SELECT count(*) FROM cycle").fetchone()[0], 0)
        self.assertEqual(rx.Store("3").db.execute("SELECT count(*) FROM cycle").fetchone()[0], 0, "nor on disk")
        self.assertFalse(any(self.FLOW.encode() in rx.read_raw(p) for _, p in rx.raw_files("3")), "raw/ rewritten")
        self.assertIsNone(store.meta("cycle_purged"), "not said done")
        self.assertNotEqual((json.loads(crypto.read_file(rx.cycle_file("3"))) if os.path.exists(rx.cycle_file("3")) else {})
                            .get("purged"), "tok-stuck")
        stuck_said = [l for l in said if "set aside" in l]
        self.assertEqual(len(stuck_said), 1, said)
        self.assertNotIn("3", stuck_said[0].replace("#1728", ""), "not which profile")
        self.assertNotIn(stuck, stuck_said[0])
        os.rmdir(stuck)   # what kept it there is gone: the next sweep does it
        rx.cycle_sweep({"3": store})
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file("3")))["purged"], "tok-stuck")


class UnsealedSetAside(Base):
    """(#596) A plaintext watch.db that isn't a database, met by Store itself (--reprocess runs no migrate): it and its
    -wal and -shm are set aside sealed, and nothing of them is left unsealed."""
    def test_a_zero_filled_watch_db_with_its_journal_files(self):
        d = rx.slot_dir("6")
        os.makedirs(d)
        db = os.path.join(d, "watch.db")
        for path, data in ((db, bytes(8192)), (db + "-wal", b"fictional journal page"), (db + "-shm", b"fictional index")):
            with open(path, "wb") as f:
                f.write(data)
        store = rx.Store("6")
        self.assertFalse(store.loaded)
        names = sorted(os.listdir(d))
        self.assertEqual([n for n in names if not n.startswith("watch.db.unreadable-")], [], names)
        got = {}
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                self.assertTrue(crypto.encrypted(f.read(4)), n)
            got[n[n.rindex("-") + 1:] if n.endswith(("-wal", "-shm")) else "db"] = crypto.read_file(os.path.join(d, n))
        self.assertEqual(got, {"db": bytes(8192), "wal": b"fictional journal page", "shm": b"fictional index"})
        self.assertEqual(sorted(rx.unreadable("6")), [os.path.join(d, n) for n in names])


class NotSetAside(Base):
    """(#596) What isn't damage leaves watch.db where it is."""
    def test_a_key_the_key_file_doesnt_have(self):
        db = os.path.join(rx.slot_dir("4"), "watch.db")
        rx.Store("4").save()
        with open(db, "rb") as f:
            sealed = f.read()
        with open(db, "wb") as f:
            f.write(crypto.MAGIC + b"\0\0\0\0" + sealed[8:])
        with self.assertRaises(crypto.KeyError_):
            rx.Store("4")
        self.assertEqual(os.listdir(rx.slot_dir("4")), ["watch.db"])

    def test_a_readable_database_the_tables_cant_be_made_in(self):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE samples(type TEXT, uuid TEXT)")   # no day: its index can't be made
        os.makedirs(rx.slot_dir("5"))
        crypto.write_file(os.path.join(rx.slot_dir("5"), "watch.db"), con.serialize())
        with self.assertRaises(sqlite3.OperationalError):
            rx.Store("5")
        self.assertEqual(os.listdir(rx.slot_dir("5")), ["watch.db"])


class Settle(Base):   # #1481
    def test_settled_at_least_every_minute_while_uploads_keep_coming(self):
        """An upload every 3 seconds, without end, never leaves the queue empty for 5: the cycle sweep and the
        summaries still run within SETTLE_EVERY (60 seconds) of the last time."""
        from unittest import mock
        clock, settled = [0.0], []

        class Stop(Exception):
            pass

        def get(timeout=None):
            if clock[0] >= 300:
                raise Stop
            clock[0] += 3
            return ("", b"{}", "fictional-digest")
        with mock.patch.object(rx.work, "get", get), mock.patch.object(rx, "fold", lambda stores, item: True), \
                mock.patch.object(rx, "settle", lambda stores, dirty: settled.append(clock[0])), \
                mock.patch.object(rx.time, "monotonic", lambda: clock[0]):
            with self.assertRaises(Stop):
                rx.worker({})
        self.assertTrue(settled, "never settled while uploads kept coming")
        gaps = [b - a for a, b in zip([0.0] + settled, settled)]
        self.assertLessEqual(max(gaps), 60, settled)
        self.assertGreaterEqual(min(gaps), 57, "not after every upload")


class Forgotten(Base):   # #1481
    def test_a_slot_forgets_the_uploads_it_had_when_its_archive_is_rewritten_or_deleted(self):
        """What a slot had no longer stands for what it keeps once its archive is rewritten without cycle records, or
        deleted with its profile: an upload sent again then is taken again."""
        self.sealed_keys(slots=["1", "2"], profiles=[{"slot": "1", "secret": "fictional-secret-1"},
                                                     {"slot": "2", "secret": "fictional-secret-2"}])
        b = json.dumps(hc(menstruation_flow=[{"uuid": "f1", "time": T, "flow": 2}])).encode()
        digest = rx.archive(b, "1")
        self.assertTrue(rx.first_time("1", digest))
        self.assertTrue(rx.first_time("2", digest))
        rx.Store("1").cycle_purge()   # tracking off: its archive rewritten without them
        self.assertTrue(rx.first_time("1", digest), "forgotten when its archive was rewritten")
        self.assertFalse(rx.first_time("2", digest), "another profile's kept")
        rx._delete_slot({}, "2")
        self.assertTrue(rx.first_time("2", digest), "forgotten with its profile")


class CycleSweep(Base):
    @staticmethod
    def boom(*_):
        raise ValueError("fictional reading 'x'")

    def test_a_deletion_says_done_when_the_summary_fails(self):
        self.sealed_keys(slots=["2"], profiles=[{"slot": "2", "secret": "s2"}], cycle=["2"])
        store = rx.Store("2")
        self.ingest(store, hc(menstruation_flow=[{"uuid": "f1", "flow": 2, "time": T}]))
        store.write_summary()
        self.assertTrue(json.loads(crypto.read_file(rx.cycle_file("2")))["records"])
        store.write_summary = self.boom   # as a poisoned store's did
        self.sealed_keys(slots=["2"], profiles=[{"slot": "2", "secret": "s2"}], cycle=[], cycle_purge={"2": "tok-1"})
        rx.cycle_sweep({"2": store})
        doc = json.loads(crypto.read_file(rx.cycle_file("2")))
        self.assertEqual((doc["on"], doc["purged"], doc["records"]), (False, "tok-1", []))

    def test_the_sweep_goes_on_past_a_profile_that_fails(self):
        self.sealed_keys(slots=["1", "2"], profiles=[], cycle=[], cycle_purge={"1": "tok-1", "2": "tok-2"})
        stores = {"1": rx.Store("1"), "2": rx.Store("2")}
        stores["1"].save = self.boom
        rx.cycle_sweep(stores)
        self.assertEqual(json.loads(crypto.read_file(rx.cycle_file("2")))["purged"], "tok-2")
        self.assertEqual(rx.Store("2").meta("cycle_purged"), "tok-2")


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, True)
