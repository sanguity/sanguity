#!/usr/bin/env python3
"""JSON from outside nested too deeply is refused in words wherever it's read: server/nesting.py counts the levels before
anything parses it, and every thread has the stack server/__init__.py sets. Everything here is fictional.

  python3 tests/test_nesting.py
"""
import atexit, json, os, re, shutil, subprocess, sys, tempfile, textwrap, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-nesting-")
atexit.register(shutil.rmtree, TMP, True)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_BUILD=os.path.join(TMP, "no-build"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"),
                  SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("data", "records", "keys", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from server import nesting   # noqa: E402

DEEP = 30_000


def nested(n):
    return "[" * n + "]" * n


class Counting(unittest.TestCase):
    def test_a_string_s_brackets_arent_levels(self):
        for text, n in (("", 0), ("1", 0), ("[]", 1), ('{"a":[{}],"b":[]}', 3), (json.dumps({"a": "[[[{{{"}), 1),
                        (json.dumps({"a": 'x"[[', 'b\\': ["\\"]}), 2), ('"[[[', 0), (nested(DEEP), DEEP)):
            self.assertEqual(nesting.depth(text), n, text[:40])

    def test_read_as_json_loads_reads_it_up_to_the_most(self):
        doc = {"é": ["\U0001f600", {"x": 1.5}]}
        text = json.dumps(doc, ensure_ascii=False)
        for data in (text, *(text.encode(e) for e in ("utf-8", "utf-8-sig", "utf-16", "utf-32"))):
            self.assertEqual(nesting.loads(data), doc)
        self.assertEqual(nesting.depth(json.dumps(nesting.loads(nested(nesting.MAX_DEPTH)))), nesting.MAX_DEPTH)
        for enc in ("utf-8", "utf-16"):
            with self.assertRaises(nesting.TooDeep) as e:
                nesting.loads(nested(nesting.MAX_DEPTH + 1).encode(enc), "file.json")
            self.assertEqual(str(e.exception), "file.json is nested more than 100 levels deep, so it wasn't read.")
        self.assertFalse(nesting.too_deep(b"\xff\xfe\x00"), "not text: the parser's to refuse")


# Run in a process of its own, on threads with a small stack, so the levels are seen to be counted before anything is
# parsed: the server, and each reader of what comes from outside.
SMALL_STACK = r"""
import base64, json, os, sys, threading, time, urllib.error, urllib.request
import uvicorn
from server import connections, main, nesting, oidc, passkeys, shl, smart
from server.importers import carespace, common, fhir
threading.stack_size(1 << 20)
DEEP = "[" * 30_000 + "]" * 30_000
OBJECTS = '{"a":' * 9_000 + "1" + "}" * 9_000
b64 = lambda s: base64.urlsafe_b64encode(s.encode()).rstrip(b"=").decode()
said = {}

def refused(name, fn):
    def run():
        try:
            said[name] = ["read", repr(fn())[:80]]
        except Exception as e:
            said[name] = [type(e).__name__, str(e)]
    t = threading.Thread(target=run)
    t.start()
    t.join()

server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0, log_level="error"))
threading.Thread(target=server.run, daemon=True).start()
until = time.monotonic() + 60
while not server.started:
    assert time.monotonic() < until, "the server didn't start"
    time.sleep(0.05)
base = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]

def ask(path, body=None, method=None):
    r = urllib.request.Request(base + path, data=body, method=method, headers={"X-Sanguity": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as a:
            return [a.status, a.read().decode()]
    except urllib.error.HTTPError as e:
        return [e.code, e.read().decode()]

for name, text in (("lists", DEEP), ("objects", OBJECTS)):
    said["sign-in " + name] = ask("/api/login", text.encode())
said["a profile's"] = ask("/api/profiles/1/emergency", DEEP.encode(), "PUT")
said["a line break in its path"] = ask("/api/profiles/1/journal/pho%0Atos", DEEP.encode(), "PUT")
said["JSON at a photo's address"] = ask("/api/profiles/1/insurance/read", DEEP.encode(), "PUT")
said["a share link's"] = ask("/api/share/view", ("[" * 500 + "]" * 500).encode())
said["still answers"] = ask("/api/healthz")[:1]

refused("link text", lambda: shl.parse("shlink:/" + b64("[" * 12_000)))
refused("link file", lambda: shl.json_loads(DEEP.encode()))
refused("link file's header", lambda: shl.decrypt(b64(DEEP) + "....", b"0" * 32))
refused("card", lambda: shl._jws_payload(b64('{"alg":"ES256"}') + "." + b64(DEEP) + "."))
refused("card's header", lambda: shl._jws_parts(b64(DEEP) + ".."))
refused("answer", lambda: smart.Response(200, {}, DEEP.encode()).json())
refused("ID token", lambda: oidc.verify(b64("[" * 12_000) + "..", None, "i", "c", "n"))
refused("access token", lambda: connections._claims("." + b64(DEEP) + "."))
refused("passkey", lambda: passkeys._nested_too_deeply({"response": {"clientDataJSON": b64(DEEP)}}))

path = os.path.join(os.environ["SANGUITY_DATA"], "deep.json")
with open(path, "w") as f:
    f.write('{"resourceType":"Bundle","entry":%s}' % DEEP)
lines = os.path.join(os.environ["SANGUITY_DATA"], "deep.ndjson")
with open(lines, "w") as f:
    f.write('{"resourceType":"Patient","x":%s}\n' % DEEP)
refused("a file", lambda: common.load_json(path, "deep.json"))
refused("FHIR", lambda: fhir._load({"deep.json": path}, []))
refused("FHIR lines", lambda: fhir._load({"deep.ndjson": lines}, []))
refused("CareSpace", lambda: carespace._json({"deep.json": path}, "deep.json"))
print(json.dumps(said), flush=True)
os._exit(0)
"""


class SmallStack(unittest.TestCase):
    def test_every_reader_of_json_from_outside_refuses_it(self):
        r = subprocess.run([sys.executable, "-c", textwrap.dedent(SMALL_STACK)], cwd=ROOT, env={**os.environ, "PYTHONPATH": ROOT},
                           capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, f"it stopped: {r.returncode}\n{r.stderr[-2000:]}")
        said = json.loads(r.stdout.strip().splitlines()[-1])
        body = [400, '{"detail":"That request is nested too deeply to be read."}']
        file = "is nested more than 100 levels deep, so it wasn't read."
        self.assertEqual(said, {
            "sign-in lists": body, "sign-in objects": body, "a profile's": body, "a line break in its path": body,
            "JSON at a photo's address": body,
            "a share link's": said["a share link's"], "still answers": [204],
            **{k: ["Refused", "What this link brings " + file] for k in ("link text", "link file", "link file's header", "card", "card's header")},
            "answer": ["read", "None"], "access token": ["read", "{}"], "passkey": ["read", "True"],
            "ID token": ["OidcError", "The sign-in provider's ID token was refused: its header isn't JSON."],
            "a file": ["TooDeep", "deep.json " + file], "FHIR": ["TooDeep", "deep.json " + file],
            "FHIR lines": ["read", "[]"], "CareSpace": ["TooDeep", "deep.json " + file]})
        self.assertEqual(said["a share link's"][0], 404, said["a share link's"])

    def test_every_way_the_app_starts_gives_its_threads_the_same_stack(self):
        """Set as the package is imported, before a thread is made."""
        code = ("import json, sys, threading\n{}\n"
                "def run():\n"
                "    try:\n        json.loads('[' * 200_000)\n"
                "    except RecursionError:\n        print(threading.stack_size() >> 20, flush=True)\n"
                "t = threading.Thread(target=run); t.start(); t.join()")
        rx = "sys.path.insert(0, 'watch'); import receiver"
        for how in ("import server.__main__", "import server.manage", rx):
            r = subprocess.run([sys.executable, "-c", code.format(how)], cwd=ROOT, env={**os.environ, "DATA": os.path.join(TMP, "data")},
                               capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "4"), (how, r.stderr[-800:]))


class Bodies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient
        from server import main
        cls.main = main
        cls.web = TestClient(main.app, base_url="https://testserver")
        cls.web.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.web.__exit__(None, None, None)

    def test_a_body_as_deep_as_the_most_reaches_its_route(self):
        send = lambda n: self.web.post("/api/login", content='{"username":%s}' % nested(n),
                                       headers={"X-Sanguity": "1", "Content-Type": "application/json"}).status_code
        self.assertEqual((send(nesting.MAX_DEPTH - 1), send(nesting.MAX_DEPTH)), (422, 400))

    def test_a_422_names_the_field_and_repeats_nothing_sent(self):
        """NaN or Infinity where a word belongs: 422, not a 500; and the answer never holds the value, a password's too."""
        send = lambda body: self.web.post("/api/login", content=body, headers={"X-Sanguity": "1", "Content-Type": "application/json"})
        for word in ("NaN", "Infinity", "-Infinity", "1e999"):
            r = send('{"username":%s,"password":"x"}' % word)
            self.assertEqual((r.status_code, r.json()), (422, {"detail": [
                {"type": "string_type", "msg": "Input should be a valid string", "loc": ["body", "username"]}]}), word)
        r = send('{"username":{"a":"fictional-word"},"password":["fictional-secret"]}')
        self.assertEqual([e["loc"] for e in r.json()["detail"]], [["body", "username"], ["body", "password"]])
        self.assertNotIn("fictional", r.text)
        self.assertEqual(send("{not json").status_code, 422)

    def test_every_route_that_parses_a_body_is_asked_first(self):
        """Each JSON route, asked at an ordinary address of its own, then with each word of the app's own addresses in each
        parameter's place, where an address that takes a photo or an upload by another method is met too: nesting is
        refused, and JSON gets no more room there than anywhere else. A route that takes a file parses no JSON."""
        from server import https_guard, route_policy
        app, ordinary = self.main.app, {"side": "front", "name": "deu.traineddata", "part": "a/b"}
        routes = route_policy.api_routes(app)
        words = sorted({w for r in routes for w in r.path.split("/") if w and "{" not in w} | {*ordinary.values(), "back", "7"})
        head = {"X-Sanguity": "1", "Content-Type": "application/json"}
        goes_to = lambda m, path: route_policy.route_of({"type": "http", "method": m, "path": path, "root_path": "", "headers": [], "app": app})
        param, asked, roomy = re.compile(r"\{(\w+)(?::\w+)?\}"), set(), set()
        for r in (r for r in routes if r.body_field is not None):
            names = param.findall(r.path)
            fill = lambda **given: param.sub(lambda m: {**ordinary, **given}.get(m[1], "7"), r.path)
            for m in r.methods:
                self.assertEqual(goes_to(m, fill()), (m, r.path), "its ordinary address")
                asked.add((m, fill()))
                more = {(m, p) for n in names for w in words if https_guard.rule(p := fill(**{n: w}))[1] != https_guard.WHOLE}
                roomy |= {(m, p) for m, p in more if goes_to(m, p) == (m, r.path)}
        self.assertGreater(len(asked), 100)
        self.assertIn(("PUT", "/api/profiles/7/insurance/read"), roomy)
        for m, path in sorted(asked | roomy):
            a = self.web.request(m, path, content=nested(nesting.MAX_DEPTH + 1), headers=head)
            self.assertEqual((a.status_code, a.json()), (400, {"detail": "That request is nested too deeply to be read."}), f"{m} {path}")
        for m, path in sorted(roomy):
            a = self.web.request(m, path, content='"%s"' % ("x" * https_guard.WHOLE), headers=head)
            self.assertEqual((a.status_code, a.json()), (413, {"detail": "That's more than this address takes."}), f"{m} {path}")

    def test_json_is_read_no_further_than_its_most_at_a_photo_s_address(self):
        import asyncio
        from starlette.requests import Request
        from server import https_guard

        def answer(method, size, parts):
            got = []

            async def receive():
                got.append(1)
                return {"type": "http.request", "body": b" " * size, "more_body": len(got) < parts}
            request = Request({"type": "http", "method": method, "path": "/api/profiles/7/insurance/read", "root_path": "",
                               "headers": [], "query_string": b"", "app": self.main.app}, receive)
            refused = asyncio.run(self.main._body_refused(request))
            return refused and refused.status_code, len(got)
        self.assertEqual(answer("PUT", https_guard.WHOLE // 2, 2), (None, 2), "its most")
        self.assertEqual(answer("PUT", https_guard.WHOLE // 2, 100), (413, 3))
        self.assertEqual(answer("POST", https_guard.WHOLE // 2, 100), (None, 0), "a card's photo: its route's to read")


class Files(unittest.TestCase):
    def test_one_deep_file_beside_a_good_one_is_named(self):
        from server.importers import fhir
        paths = {}
        for name, text in (("deep.json", '{"resourceType":"Bundle","entry":%s}' % nested(DEEP)),
                           ("good.json", '{"resourceType":"Patient","id":"1"}')):
            paths[name] = os.path.join(TMP, name)
            with open(paths[name], "w") as f:
                f.write(text)
        warnings = []
        self.assertEqual([r["id"] for r, _ in fhir._load(paths, warnings)], ["1"])
        self.assertEqual(warnings, ["deep.json is nested more than 100 levels deep, so it wasn't read."])

    def test_an_export_loaded_on_the_command_line(self):
        from server import export
        path = os.path.join(TMP, "deep.zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("data.json", '{"events":%s}' % nested(DEEP))
        with self.assertRaises(ValueError) as e:
            export._import_archive(None, 1, path, os.path.join(TMP, "unpacked"))
        self.assertEqual(str(e.exception), "this zip's data.json is nested more than 100 levels deep, so it wasn't read.")

    def test_on_the_command_line_its_one_sentence(self):
        """server.manage import's refusal, and the release check's: the sentence, then what follows, one full stop each."""
        from unittest import mock
        from server import db as dbm, manage, profiles, updates
        folder = os.path.join(TMP, "deep-folder")
        os.makedirs(folder)
        with open(os.path.join(folder, "data.json"), "w") as f:
            f.write('{"events":%s}' % nested(DEEP))
        dbm.init()
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = profiles.create_profile(db, "Fictional Person", None)
        db.commit()
        with self.assertRaises(SystemExit) as e:
            manage.run(["import", str(pid), folder])
        self.assertRegex(str(e.exception), r"^Couldn't import .* is nested more than 100 levels deep, so it wasn't read\. Nothing was changed\.$")
        conn = mock.Mock()
        conn.getresponse.return_value = mock.Mock(status=200, read=lambda n: nested(DEEP).encode())
        with mock.patch.object(updates.net, "connection", return_value=conn):   # weakened: GitHub's answer, made up
            kept = updates.check(db)
        self.assertEqual(kept["problem"], "The answer couldn't be read: it is nested more than 100 levels deep, so it wasn't read.")

    def test_a_line_nested_too_deeply_is_told_apart_from_one_that_isnt_json(self):
        from server.importers import fhir
        path = os.path.join(TMP, "mixed.ndjson")
        deep = '{"resourceType":"Patient","id":"2","x":%s}\n' % nested(150)
        with open(path, "w") as f:
            f.write('{"resourceType":"Patient","id":"1"}\n' + deep + "{cut short\n" + deep)
        warnings = []
        self.assertEqual([r["id"] for r, _ in fhir._load({"mixed.ndjson": path}, warnings)], ["1"])
        self.assertEqual(warnings, ["mixed.ndjson: skipped 1 line that weren't valid JSON.",
                                    "mixed.ndjson: skipped 2 lines nested more than 100 levels deep."])


if __name__ == "__main__":
    unittest.main(verbosity=2)
