"""The phone receiver against the Life Dashboard Protocol's checker (#1701): release 1.4.0's check_receiver.py and
payloads.json, copied into tests/protocol/ unchanged; tests/protocol/receiver_harness.py starts watch/receiver.py as the
checker asks and prints what it kept. Status and storage, every MUST case. All data here is fictional.

  python tests/test_receiver_protocol.py
"""
import hashlib, hmac, importlib.util, json, os, re, shlex, socket, subprocess, sys, tempfile, time, unittest
import urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL = os.path.join(ROOT, "tests", "protocol")
CHECKER, VECTORS, HARNESS = (os.path.join(PROTOCOL, n) for n in ("check_receiver.py", "payloads.json", "receiver_harness.py"))
RELEASE = "1.4.0"
RESULT = "Result: status and storage. This receiver passes the MUST cases"   # the checker's own line on a pass

TMP = tempfile.mkdtemp(prefix="sanguity-protocol-")
os.environ["SANGUITY_KEY_FILE"] = os.path.join(TMP, "keys", "data_key")
sys.path.insert(0, ROOT)
from server import crypto, glucose   # noqa: E402

crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"])
crypto.keyring.load()


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rx = _load("watch_receiver", os.path.join(ROOT, "watch", "receiver.py"))
harness = _load("receiver_harness", HARNESS)
SECRET, WATCH = "fictional-protocol-secret-1701", "Fictional Watch (1701)"


def hc(seq=1, **keys):
    return {"source": "health_connect", "timezone": "UTC", "sequence": seq, "timestamp": "2026-12-01T20:00:00Z",
            "app_version": "1.13.0", **keys}


def free_port():   # as tests/test_receiver_poison.py
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


STEPS = [{"bucket_start": "2026-12-01T08:00:00Z", "bucket_end": "2026-12-01T09:00:00Z", "total": 900, "sample_count": 3,
          "complete": True}]
UPLOAD = hc(heart_rate=[{"uuid": "hr-1701a", "bpm": 61, "time": "2026-12-01T08:00:00Z", "source": WATCH}], steps=STEPS,
            daily_totals=[{"date": "2026-12-01", "steps": 4321, "distance_meters": 3100.5}])
STEPS_KEPT = {"steps": {"2026-12-01T08:00:00Z": {"bucket_start": "2026-12-01T08:00:00Z", "bucket_end": "2026-12-01T09:00:00Z",
                                                 "sample_count": 3, "total": 900}}}
KEPT = {"records": {"heart_rate": {"hr-1701a": {"uuid": "hr-1701a", "time": "2026-12-01T08:00:00Z", "bpm": 61, "source": WATCH}}},
        "days": {"daily_totals": {"2026-12-01": {"date": "2026-12-01", "steps": 4321, "distance_meters": 3100.5}}},
        "buckets": STEPS_KEPT, "hrv": {}}
# every type the receiver keeps, printed even when it holds none of it: the checker compares what's printed (README)
RECORD_TYPES = {*rx.SAMPLE_TYPES, "sleep", "exercise", "blood_glucose", *rx.cycle.HC}
BUCKET_TYPES = {*rx.SAMPLE_TYPES, "steps", "distance", "active_calories", "total_calories"}


def held(state):
    """A dump without the types it prints empty."""
    return {part: {k: v for k, v in kinds.items() if v} if part != "hrv" else kinds for part, kinds in state.items()}


class Vendored(unittest.TestCase):
    def test_the_checker_and_vectors_are_release_1_4_0_unchanged(self):
        with open(os.path.join(PROTOCOL, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r"tag `1\.4\.0` \(commit `[0-9a-f]{40}`\)")
        pinned = dict(re.findall(r"^\| `(check_receiver\.py|payloads\.json)` \| `([0-9a-f]{64})` \|$", text, re.M))
        self.assertEqual(set(pinned), {"check_receiver.py", "payloads.json"})
        for name, want in sorted(pinned.items()):
            with open(os.path.join(PROTOCOL, name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), want,
                                 f"{name} isn't release {RELEASE}'s as tests/protocol/README.md gives it: copy it again, unchanged")


class Harness(unittest.TestCase):
    def test_the_secrets_file_is_one_profiles_as_the_app_writes_it(self):
        self.assertEqual(harness.keys_doc(SECRET), {
            "version": 1, "legacy": False, "profiles": [{"profile": 1, "slot": "1", "secret": SECRET}],
            "cycle": ["1"], "cycle_purge": {}, "deleted": {}, "slots": ["1"]})
        self.assertEqual(rx._from(harness.keys_doc(SECRET)), [("1", SECRET.encode())])
        self.assertEqual(rx._from(harness.keys_doc("")), [])   # an empty secret: none, every upload refused
        self.assertEqual(harness.paths("/x/db"), {
            "DATA": "/x/db", "KEYS_FILE": "/x/db/keys/receiver-secrets.json",
            "SECRET_FILE": "/x/db/keys/no-shared-secret", "SANGUITY_KEY_FILE": "/x/db/keys/data_key"})

    def test_without_the_secret_variable_nothing_starts(self):
        d = os.path.join(tempfile.mkdtemp(dir=TMP), "db")
        env = {k: v for k, v in os.environ.items() if k != "LIFE_DASHBOARD_SECRET"}
        p = subprocess.run([sys.executable, "-I", HARNESS, "--port", str(free_port()), "--db", d], env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("LIFE_DASHBOARD_SECRET isn't set", p.stderr)
        self.assertFalse(os.path.exists(d))

    def post(self, url, data, **headers):   # as tests/test_receiver_hae.py
        try:
            return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=10).status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def dump(self, d):
        p = subprocess.run([sys.executable, "-I", HARNESS, "--db", d, "--dump"], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.said += p.stdout + p.stderr
        return json.loads(p.stdout)   # stdout is the JSON alone

    def test_it_serves_signed_uploads_and_dumps_what_it_kept(self):
        d, port, self.said = os.path.join(tempfile.mkdtemp(dir=TMP), "db"), free_port(), ""
        server = subprocess.Popen([sys.executable, "-I", HARNESS, "--port", str(port), "--db", d],
                                  env={**os.environ, "LIFE_DASHBOARD_SECRET": SECRET},
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

        def stop():
            if server.poll() is None:
                server.terminate()
                server.wait(10)
            return server.stdout.read()
        self.addCleanup(server.stdout.close)
        self.addCleanup(lambda: server.poll() is None and stop())
        base, until = f"http://127.0.0.1:{port}", time.monotonic() + 15
        while True:
            self.assertIsNone(server.poll(), f"the receiver ended: {server.stdout.read() if server.poll() is not None else ''}")
            try:
                if urllib.request.urlopen(base + "/healthz", timeout=2).status == 204:
                    break
            except OSError:
                pass
            self.assertLess(time.monotonic(), until, "the receiver didn't answer /healthz in 15 s")
            time.sleep(0.2)
        body = json.dumps(UPLOAD).encode()
        sign = lambda key: "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
        self.assertEqual(self.post(base + "/ingest", body, **{"X-Signature": sign(SECRET.encode())}), 200)
        self.assertEqual(self.post(base + "/ingest", body, **{"X-Signature": sign(b"a-guess")}), 401)
        self.assertEqual(self.post(base + "/ingest", body), 401)
        self.assertEqual(held(self.dump(d)), KEPT)   # from the archived upload
        snapshot, until = os.path.join(d, "profiles", "1", "watch.db"), time.monotonic() + 20
        while not os.path.isfile(snapshot):
            self.assertLess(time.monotonic(), until, "no snapshot in 20 s")
            time.sleep(0.2)
        self.assertEqual(held(self.dump(d)), KEPT)   # the snapshot and the archive: the upload counted once
        out = stop()
        self.assertIn("listening on", out)
        self.assertNotIn(SECRET, out + self.said)


class State(unittest.TestCase):
    """What the dump lists of each kind the receiver keeps, by the protocol's names: through the receiver's own Store."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.old = rx.DATA, rx.KEYS_FILE
        rx.DATA, rx.KEYS_FILE = self.dir, os.path.join(self.dir, "keys", "receiver-secrets.json")
        os.makedirs(os.path.dirname(rx.KEYS_FILE))
        crypto.write_file(rx.KEYS_FILE, json.dumps(harness.keys_doc(SECRET)).encode())
        rx._keys.update(sig=False, doc=None)
        self.store = rx.Store(harness.SLOT)

    def tearDown(self):
        rx.DATA, rx.KEYS_FILE = self.old
        rx._keys.update(sig=False, doc=None)

    def ingest(self, p):   # as tests/test_receiver_ios.py, with the cycle records the receiver archives (_keep)
        b = rx.cycle.keep(json.dumps(p).encode(), rx.cycle_on(harness.SLOT))
        return self.store.ingest(json.loads(b), hashlib.sha256(b).hexdigest())

    def kept(self):
        return held(harness.state(rx, self.store))

    def test_every_type_it_keeps_is_printed_even_when_it_holds_none(self):
        state = harness.state(rx, self.store)
        self.assertEqual(state, {"records": {t: {} for t in RECORD_TYPES}, "days": {"daily_totals": {}},
                                 "buckets": {t: {} for t in BUCKET_TYPES}, "hrv": {}})

    def test_samples_buckets_and_totals_by_the_protocols_names(self):
        self.ingest(hc(heart_rate=[{"uuid": "hr-1701a", "bpm": 61, "time": "2026-12-01T08:00:00Z", "source": WATCH},
                                   {"uuid": "hr-1701b#0", "bpm": 64, "time": "2026-12-01T08:05:00.250Z", "source": WATCH}],
                       weight=[{"uuid": "w-1701", "kilograms": 70.4, "time": "2026-12-01T07:00:00Z"}], steps=STEPS,
                       daily_totals=[{"date": "2026-12-01", "steps": 4321, "distance_meters": 3100.5, "active_calories": 210}]))
        kept = self.kept()
        self.assertEqual(kept["records"], {   # each to the second; no source sent, none listed
            "heart_rate": {"hr-1701a": {"uuid": "hr-1701a", "time": "2026-12-01T08:00:00Z", "bpm": 61, "source": WATCH},
                           "hr-1701b#0": {"uuid": "hr-1701b#0", "time": "2026-12-01T08:05:00Z", "bpm": 64, "source": WATCH}},
            "weight": {"w-1701": {"uuid": "w-1701", "time": "2026-12-01T07:00:00Z", "kilograms": 70.4}}})
        self.assertEqual(kept["days"], {"daily_totals": {"2026-12-01": {
            "date": "2026-12-01", "steps": 4321, "distance_meters": 3100.5, "active_calories": 210}}})
        self.assertEqual(kept["buckets"], STEPS_KEPT)
        self.assertEqual(kept["hrv"], {})

    def test_sleep_and_exercise_as_kept(self):
        self.ingest(hc(sleep=[{"uuid": "sl-1701", "session_end_time": "2026-12-01T13:00:00Z", "duration_seconds": 28800,
                               "source": WATCH,
                               "stages": [{"stage": "light", "start_time": "2026-12-01T05:00:00Z",
                                           "end_time": "2026-12-01T09:00:00Z", "duration_seconds": 14400},
                                          {"stage": "deep", "start_time": "2026-12-01T09:00:00Z",
                                           "end_time": "2026-12-01T13:00:00Z", "duration_seconds": 14400}]}],
                       exercise=[{"uuid": "ex-1701", "type": "running", "title": "Morning run (fictional)",
                                  "start_time": "2026-12-01T15:00:00Z", "end_time": "2026-12-01T15:30:00Z",
                                  "duration_seconds": 1800, "source": WATCH}]))
        self.assertEqual(self.kept()["records"], {   # the stages' times aren't kept (README)
            "sleep": {"sl-1701": {"uuid": "sl-1701", "session_end_time": "2026-12-01T13:00:00Z", "duration_seconds": 28800,
                                  "stages": [{"stage": "light", "duration_seconds": 14400},
                                             {"stage": "deep", "duration_seconds": 14400}], "source": WATCH}},
            "exercise": {"ex-1701": {"uuid": "ex-1701", "start_time": "2026-12-01T15:00:00Z", "end_time": "2026-12-01T15:30:00Z",
                                     "type": "running", "title": "Morning run (fictional)", "duration_seconds": 1800,
                                     "source": WATCH}}})

    def test_blood_pressure_and_glucose_in_mg_dl(self):
        self.ingest(hc(blood_pressure=[{"uuid": "bp-1701", "systolic": 118, "diastolic": 76, "time": "2026-12-01T14:05:00Z",
                                        "source": "Fictional Cuff (1701)"}],
                       blood_glucose=[{"uuid": "bg-1701", "millimoles_per_liter": 5.5, "time": "2026-12-01T14:10:00Z",
                                       "source": "Fictional Meter (1701)"}]))
        self.assertEqual(self.kept()["records"], {
            "blood_pressure": {"bp-1701": {"uuid": "bp-1701", "time": "2026-12-01T14:05:00Z", "systolic": 118, "diastolic": 76,
                                           "source": "Fictional Cuff (1701)"}},
            "blood_glucose": {"bg-1701": {"uuid": "bg-1701", "time": "2026-12-01T14:10:00Z",
                                          "milligrams_per_deciliter": glucose.to_mgdl(5.5, "mmol/L"),
                                          "source": "Fictional Meter (1701)"}}})

    def test_hrv_read_by_the_phone_that_sent_it(self):
        start, end = "2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z"
        self.ingest({**hc(heart_rate_variability=[{"bucket_start": start, "bucket_end": end, "sample_count": 4, "avg": 40,
                                                   "min": 35, "max": 46},
                                                  {"uuid": "hrv-1701i", "heart_rate_variability_millis": 52,
                                                   "time": "2026-12-01T07:00:00Z", "source": WATCH}]),
                     "source": "healthkit_ios"})
        self.ingest(hc(seq=2, heart_rate_variability=[{"uuid": "hrv-1701a", "heart_rate_variability_millis": 31,
                                                       "time": "2026-12-01T06:00:00Z", "source": WATCH}]))
        kept = self.kept()
        self.assertEqual(kept["buckets"], {"heart_rate_variability": {start: {
            "bucket_start": start, "bucket_end": end, "sample_count": 4, "avg": 40, "min": 35, "max": 46}}})
        self.assertEqual(set(kept["records"]["heart_rate_variability"]), {"hrv-1701i", "hrv-1701a"})
        self.assertEqual(kept["hrv"], {start: "sdnn", "hrv-1701i": "sdnn", "hrv-1701a": "rmssd"})
        self.assertEqual(self.store.db.execute("SELECT type FROM buckets").fetchall(), [(rx.SDNN,)])   # kept apart

    def test_deleted_records_and_their_series_are_gone(self):
        self.ingest(hc(heart_rate=[{"uuid": u, "bpm": 60 + i, "time": f"2026-12-01T08:0{i}:00Z", "source": WATCH}
                                   for i, u in enumerate(("hr-a", "hr-b#0", "hr-b#1"))],
                       sleep=[{"uuid": "sl-x", "session_end_time": "2026-12-01T13:00:00Z", "duration_seconds": 3600,
                               "stages": [], "source": WATCH}]))
        self.ingest(hc(seq=2, deleted_records=[{"type": "heart_rate", "uuid": "hr-b"}, {"type": "sleep", "uuid": "sl-x"}]))
        self.assertEqual(set(self.kept()["records"]), {"heart_rate"})
        self.assertEqual(set(self.kept()["records"]["heart_rate"]), {"hr-a"})

    def test_another_senders_upload_is_listed_its_hrv_by_its_method(self):
        """(#1701, R4) Folded in whatever its source (owner, 2026-12-18); its HRV read by its "method", else unknown (R28)."""
        start, end = "2026-12-01T08:00:00Z", "2026-12-01T09:00:00Z"
        self.ingest({**UPLOAD, "source": "com.example.fictional", "heart_rate_variability": [
            {"uuid": "hrv-1701o", "heart_rate_variability_millis": 44, "time": "2026-12-01T05:00:00Z", "source": WATCH},
            {"uuid": "hrv-1701s", "heart_rate_variability_millis": 38, "method": "sdnn", "time": "2026-12-01T06:00:00Z",
             "source": WATCH},
            {"bucket_start": start, "bucket_end": end, "sample_count": 4, "avg": 40, "min": 35, "max": 46}]})
        kept = self.kept()
        self.assertEqual({part: kept[part] for part in ("days", "buckets")},
                         {"days": KEPT["days"], "buckets": {**STEPS_KEPT, "heart_rate_variability": {start: {
                             "bucket_start": start, "bucket_end": end, "sample_count": 4, "avg": 40, "min": 35, "max": 46}}}})
        self.assertEqual(set(kept["records"]), {"heart_rate", "heart_rate_variability"})
        self.assertEqual(kept["hrv"], {"hrv-1701o": "unknown", "hrv-1701s": "sdnn", start: "unknown"})
        self.assertEqual(self.store.db.execute("SELECT type FROM buckets WHERE type != 'steps'").fetchall(),
                         [(rx.HRV_UNKNOWN,)])   # kept apart, on no line

    def test_a_test_upload_and_health_auto_export_list_nothing(self):
        keys = {"heart_rate": [{"uuid": "hr-1701a", "bpm": 61, "time": "2026-12-01T08:00:00Z", "source": WATCH}],
                "steps": STEPS, "daily_totals": [{"date": "2026-12-01", "steps": 4321}]}
        self.ingest(hc(test=True, **keys))
        self.ingest({**hc(seq=2, **keys), "source": "com.example.fictional", "test": True})
        self.ingest({"data": {"metrics": [{"name": "step_count", "units": "count", "data": [
            {"date": "2026-12-01 08:00:00 +0000", "qty": 500, "source": WATCH}]}], "workouts": [
            {"id": "FICTIONAL-1701", "name": "Outdoor Run", "start": "2026-12-01 09:00:00 +0000",
             "end": "2026-12-01 09:30:00 +0000", "duration": 1800}]}})
        self.assertEqual(self.kept(), {"records": {}, "days": {}, "buckets": {}, "hrv": {}})

    def test_cycle_records_listed_by_uuid_and_source(self):
        self.ingest(hc(menstruation_flow=[{"uuid": "mf-1701", "time": "2026-12-01T12:00:00Z", "flow": 2, "source": WATCH}],
                       sexual_activity=[{"uuid": "sa-1701", "time": "2026-12-01T12:00:00Z"}]))
        self.assertEqual(self.kept()["records"], {"menstruation_flow": {"mf-1701": {"uuid": "mf-1701", "source": WATCH}}})
        self.ingest(hc(seq=2, deleted_records=[{"type": "menstruation_flow", "uuid": "mf-1701"}]))
        self.assertEqual(self.kept()["records"], {})

    def test_records_sent_without_a_uuid_arent_the_protocols(self):
        self.ingest(hc(heart_rate=[{"bpm": 61, "time": "2026-12-01T08:00:00Z"}],
                       exercise=[{"type": "running", "start_time": "2026-12-01T15:00:00Z", "end_time": "2026-12-01T15:30:00Z"}],
                       sleep=[{"session_end_time": "2026-12-01T13:00:00Z", "duration_seconds": 3600}],
                       blood_glucose=[{"milligrams_per_deciliter": 99, "time": "2026-12-01T14:10:00Z"}],
                       menstruation_flow=[{"time": "2026-12-01T12:00:00Z", "flow": 2}]))
        for table in ("samples", "sleep", "exercise", "glucose", "cycle"):   # kept, by their time
            self.assertEqual(self.store.db.execute(f"SELECT count(*) FROM {table}").fetchone(), (1,), table)
        self.assertEqual(self.kept()["records"], {})


class Checker(unittest.TestCase):
    def test_status_and_storage_every_must_case_passes(self):
        py, h = shlex.quote(sys.executable), shlex.quote(HARNESS)
        cmd = [sys.executable, "-I", CHECKER, "http://127.0.0.1:{port}/ingest", "--vectors", VECTORS,
               "--start", f"{py} -I {h} --port {{port}} --db {{dir}}/db",
               "--state-command", f"{py} -I {h} --db {{dir}}/db --dump"]
        env = {k: v for k, v in os.environ.items() if k != "LIFE_DASHBOARD_SECRET"}   # the checker sets it each case
        began = time.monotonic()
        p = subprocess.run(cmd, cwd=tempfile.mkdtemp(dir=TMP), env=env, capture_output=True, text=True, timeout=600)
        sys.stderr.write(f"{p.stdout}{p.stderr}(the checker took {time.monotonic() - began:.1f} s)\n")   # its report, in CI's log
        # the secrets the receiver was started with, the vectors' own: printed by none of it (the checker quotes the
        # receiver's log when it can't start it, and the dump's values where they differ); named by the checker's letter
        with open(VECTORS, encoding="utf-8") as f:
            secrets = list(dict.fromkeys(case["secret"] for case in json.load(f)["cases"]))
        self.assertTrue(secrets)
        self.assertEqual([chr(ord("A") + i) for i, s in enumerate(secrets) if s in p.stdout + p.stderr], [],
                         "a secret the receiver was given, printed")
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-6000:])
        self.assertIn(RESULT, p.stdout)

if __name__ == "__main__":
    unittest.main()
