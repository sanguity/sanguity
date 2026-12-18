"""The phone receiver against the Life Dashboard Protocol's checker (#1701): release 1.3.0's check_receiver.py and
payloads.json, copied into tests/protocol/ unchanged; tests/protocol/receiver_harness.py starts watch/receiver.py as the
checker asks and prints what it kept. Status and storage, every MUST case. All data here is fictional.

  python tests/test_receiver_protocol.py
"""
import hashlib, hmac, importlib.util, json, os, re, socket, subprocess, sys, tempfile, time, unittest
import urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL = os.path.join(ROOT, "tests", "protocol")
CHECKER, VECTORS, HARNESS = (os.path.join(PROTOCOL, n) for n in ("check_receiver.py", "payloads.json", "receiver_harness.py"))
RELEASE = "1.3.0"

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


class Vendored(unittest.TestCase):
    def test_the_checker_and_vectors_are_release_1_3_0_unchanged(self):
        with open(os.path.join(PROTOCOL, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r"tag `1\.3\.0` \(commit `[0-9a-f]{40}`\)")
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
        self.assertEqual(self.dump(d), KEPT)   # from the archived upload
        snapshot, until = os.path.join(d, "profiles", "1", "watch.db"), time.monotonic() + 20
        while not os.path.isfile(snapshot):
            self.assertLess(time.monotonic(), until, "no snapshot in 20 s")
            time.sleep(0.2)
        self.assertEqual(self.dump(d), KEPT)   # the snapshot and the archive: the upload counted once
        out = stop()
        self.assertIn("listening on", out)
        self.assertNotIn(SECRET, out + self.said)


if __name__ == "__main__":
    unittest.main()
