#!/usr/bin/env python3
"""The server as a program of its own (tests/serving.py) and the client that talks to it (tests/client.py): started on a
data folder, its log kept, stopped with nothing left running; its clock and the rest of its hooks; and what a request
looks like when it arrives, the same as TestClient's. The program is Python's here, whatever SANGUITY_TEST_SERVER says.
Fictional data only.

  python3 tests/test_serving.py
"""
import contextlib, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
TMP = tempfile.mkdtemp(prefix="sanguity-serving-test-")

import uvicorn   # noqa: E402
import yaml   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from tests import serving   # noqa: E402
from tests.client import Client   # noqa: E402

H = {"X-Sanguity": "1"}
PW = "harbour lantern pebble crow"


def tearDownModule():
    shutil.rmtree(TMP, True)


def folder(name):
    d = os.path.join(TMP, name)
    os.makedirs(d, exist_ok=True)
    return d


def signed_in(served):
    """A client signed in as the first account, made with the setup code the program's log gives, and its profile."""
    code = next(m[1] for m in map(re.compile(r"Setup code: (\S+)").search, served.log) if m)
    c = Client(served)
    r = c.post("/api/setup", json={"code": code, "username": "robin", "password": PW, "profile_name": "Sam"}, headers=H)
    assert r.status_code == 200, r.text
    return c, c.get("/api/me").json()["profiles"][0]["id"]


class Program(unittest.TestCase):
    def serve(self, name, **kw):
        served = serving.serve(folder(name), which="python", **kw)
        self.addCleanup(served.stop)
        return served

    def test_python_as_a_program_answers_healthz(self):
        served = self.serve("healthz")
        self.assertNotEqual(served.pid, os.getpid())
        self.assertRegex(served.base, r"^http://127\.0\.0\.1:\d+$")
        self.assertEqual(Client(served).get("/api/healthz").status_code, 204)

    def test_the_log_is_kept(self):
        served = self.serve("log")
        self.assertTrue([line for line in served.log if "Setup code: " in line], served.log)
        served.stop()
        self.assertTrue([line for line in served.log if "Setup code: " in line], "after it stopped too")

    def test_stop_leaves_no_program(self):
        served = self.serve("stop")
        pid, port = served.pid, int(served.base.rsplit(":", 1)[1])
        served.stop()
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        with self.assertRaises(ProcessLookupError):   # nor any it started itself
            os.killpg(pid, 0)
        with socket.socket() as s:
            self.assertNotEqual(s.connect_ex(("127.0.0.1", port)), 0)
        served.stop()   # again: nothing to do

    def test_restart_keeps_the_address_and_the_data(self):
        served = self.serve("restart")
        c, _ = signed_in(served)
        base, pid = served.base, served.pid
        served.restart()
        self.assertEqual(served.base, base)
        self.assertNotEqual(served.pid, pid)
        self.assertEqual(c.get("/api/me").json()["user"]["username"], "robin")

    def test_one_that_stops_itself_to_restart_is_started_again(self):
        """Restart now ends the program, for what runs it to start it again; one that fails stays down."""
        served = self.serve("itself")
        pid, seen = served.pid, []
        served.before_restart = lambda: seen.append(1)
        os.kill(pid, signal.SIGTERM)
        served.until(lambda: served.pid not in (None, pid) and served.up())
        self.assertEqual(seen, [1])
        pid = served.pid
        os.kill(pid, signal.SIGKILL)
        served.until(lambda: not served.running())
        time.sleep(0.5)
        self.assertFalse(served.running())

    def test_one_that_cant_start_says_why(self):
        d = folder("newer")
        import sqlite3
        with contextlib.closing(sqlite3.connect(os.path.join(d, "sanguity.db"))) as db:
            db.execute("PRAGMA user_version = 99999")
        with self.assertRaisesRegex(serving.NotServed, "written by a newer Sanguity"):
            self.serve("newer")

    def test_the_rust_one_missing_is_said(self):
        gone = os.path.join(TMP, "no-such-binary")
        with mock.patch.dict(os.environ, {"SANGUITY_TEST_BINARY": gone}):
            with self.assertRaises(serving.NotServed) as got:
                serving.serve(folder("rust"), which="rust")
        self.assertIn(gone, str(got.exception))
        self.assertIn("SANGUITY_TEST_BINARY", str(got.exception))

    def test_an_unknown_server_is_refused(self):
        with self.assertRaisesRegex(serving.NotServed, "python or rust"):
            serving.serve(folder("unknown"), which="ruby")


class Hooks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.served = serving.serve(folder("hooks"), which="python", env={"TZ": "UTC"})
        cls.addClassCleanup(cls.served.stop)
        cls.c, cls.pid = signed_in(cls.served)

    def day(self):
        """The server's day, as an export's file name has it."""
        with self.c.stream("GET", f"/api/profiles/{self.pid}/export") as r:
            return re.search(r"-(\d{8})\.zip", r.headers["Content-Disposition"])[1]

    def test_the_clock_is_the_hooks(self):
        self.addCleanup(self.served.hook, now=None)
        self.served.hook(now="2031-03-04T23:59:57+00:00", runs_on=False)
        self.assertEqual(self.day(), "20310304")
        time.sleep(3.5)
        self.assertEqual(self.day(), "20310304", "stopped")
        self.served.hook(now="2031-03-04T23:59:57+00:00", runs_on=True)
        time.sleep(3.5)
        self.assertEqual(self.day(), "20310305", "running on")
        self.served.restart()
        self.assertEqual(self.day(), "20310305", "from where it was, not from its start again")
        self.served.hook(now=None)
        self.assertEqual(self.day()[:2], time.strftime("%Y")[:2])
        self.assertLess(self.day(), "20310304", "the real one again")

    def test_throttle_clear(self):
        wrong = lambda: Client(self.served).post("/api/login", json={"username": "robin", "password": "not it"}, headers=H).status_code
        self.assertIn(429, [wrong() for _ in range(20)])
        self.served.hook(throttle_clear=1)
        self.assertEqual(wrong(), 401)
        self.served.hook(throttle_clear=2)

    def test_slow_settings(self):
        def took():
            began = time.monotonic()
            self.assertEqual(self.c.get(f"/api/profiles/{self.pid}/settings").status_code, 200)
            return time.monotonic() - began
        self.addCleanup(self.served.hook, slow_settings=None)
        self.served.hook(slow_settings=1.5)
        self.assertGreater(took(), 1.4)
        self.served.hook(slow_settings=None)
        self.assertLess(took(), 1.4)

    def test_assembled_is_counted(self):
        self.addCleanup(self.served.hook, assembled=None)
        self.served.hook(assembled=0)
        self.c.get(f"/api/profiles/{self.pid}/medications/supply")
        before = self.served.hooked("assembled")
        self.served.hook(throttle_clear=3)   # what's set beside it doesn't put the count back
        self.assertEqual(self.served.hooked("assembled"), before)
        self.served.hook(now="2031-03-04T12:00:00+00:00")
        self.served.hook(now=None)
        with self.c.stream("GET", f"/api/profiles/{self.pid}/export") as r:
            r.read()
        self.assertGreater(self.served.hooked("assembled"), before)

    def test_what_stands_in_inside_the_program(self):
        """What no plain request shows, asked of the modules in a program with the hooks put in."""
        code = ("import json, os, sys; sys.path.insert(0, os.getcwd()); from tests import serving; h = serving.Hooks(sys.argv[1]); h.install(); from server import main; h.look()\n"
                "from server import config, demo_limits, ocr, server_settings, shl, updater\n"
                "a, b = ocr.layout('x', 'png'), ocr.layout('x', 'png')\n"
                "print(json.dumps([shl.ALLOW_PRIVATE, shl.CA_FILE, demo_limits.REQUESTS, demo_limits.PREVIEWS, a['why'], b['pages'][0]['picture'][1].decode(),"
                " server_settings.sharing_warning({}), updater.frozen(), os.environ.get('SANGUITY_IMAGE_VERSION'), os.environ.get('SANGUITY_DEPLOYMENT')]))")
        path = os.path.join(folder("inside"), "hooks.json")
        frozen = {"run": "r1", "to": "9.0.1", "at": 5}
        serving.write_hooks(path, {
            "ca": "/x/cert.pem", "demo_limits": 1000, "sharing_state": "A fictional note.", "frozen": frozen,
            "env": {"SANGUITY_IMAGE_VERSION": "9.0.0", "SANGUITY_DEPLOYMENT": None},
            "tesseract_answers": [{"state": "failed", "why": "missing"},
                                  {"state": "read", "why": None, "pages": [{"n": 1, "picture": ["image/png", "cGljdHVyZQ=="]}]}]})
        p = subprocess.run([sys.executable, "-c", code, path], cwd=ROOT, capture_output=True, text=True, timeout=60,
                           env={**os.environ, "SANGUITY_DATA": folder("inside"), "SANGUITY_DEPLOYMENT": "release"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), [True, "/x/cert.pem", 1000, 1000, "missing", "picture", "A fictional note.", frozen, "9.0.0", None])

    def test_a_hook_nobody_knows_is_refused(self):
        with self.assertRaisesRegex(ValueError, "nonsense"):
            self.served.hook(nonsense=1)


# ---------------------------------------------------------------- what the client sends

async def echo(scope, receive, send):
    """Answers with the request as it arrived: its method, path, query, headers and body."""
    if scope["type"] != "http":
        return
    body = b""
    while True:
        part = await receive()
        body += part.get("body", b"")
        if not part.get("more_body"):
            break
    headers = [(b"content-type", b"application/json")]
    status = 200
    if scope["path"] == "/away":
        status, headers = 307, headers + [(b"location", b"/landed?x=1")]
    if scope["path"] == "/cookie":
        headers.append((b"set-cookie", b"kept=yes; Path=/"))
    seen = {"method": scope["method"], "path": scope["path"], "raw": scope["raw_path"].decode(), "query": scope["query_string"].decode(),
            "headers": sorted([k.decode("latin-1"), v.decode("latin-1")] for k, v in scope["headers"]), "body": body.hex()}
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": json.dumps(seen).encode()})


class TheClient(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = uvicorn.Server(uvicorn.Config(echo, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        while not cls.server.started:
            time.sleep(0.02)
        cls.base = f"http://127.0.0.1:{cls.server.servers[0].sockets[0].getsockname()[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(10)

    def both(self, ask, **kw):
        """ask's answers from a TestClient on the echo app and from a Client on it served."""
        out = []
        for c in (TestClient(echo, **kw), Client(self.base, **kw)):
            r = ask(c)
            out.append([r.status_code, r.json(), str(r.url), dict(c.cookies)])
        return out

    def test_the_client_sends_what_testclient_sends(self):
        boundary = {"Content-Type": "multipart/form-data; boundary=fictional"}
        asks = {
            "get": lambda c: c.get("/a/b", params={"q": "two words", "n": 1}, headers=H),
            "a path as written": lambda c: c.get("/a%2Fb/caf\u00e9 x?y=%20z"),
            "post json": lambda c: c.post("/p", json={"name": "Sam \u00e9"}, headers=H),
            "put bytes": lambda c: c.put("/u?path=a.zip", content=b"\x00\x01zip"),
            "put in parts": lambda c: c.put("/u", content=iter([b"one", b"two"])),
            "patch a form": lambda c: c.patch("/f", data={"a": "1"}),
            "delete": lambda c: c.delete("/d", headers={"Origin": "http://testserver", "Host": "nas.local:8730"}),
            "request": lambda c: c.request("DELETE", "/d", json={"why": "x"}),
            "a file": lambda c: c.post("/f", files={"file": ("a.txt", b"text")}, headers=boundary),
            "nothing posted": lambda c: c.post("/n"),
            "redirected": lambda c: c.post("/away", json={"a": 1}),
            "a cookie of the answer": lambda c: (c.get("/cookie"), c.get("/after"))[1],
            "its own headers": lambda c: (c.headers.update({"User-Agent": "a phone", "X-One": "1"}), c.get("/h"))[1],
            "a cookie set": lambda c: (c.cookies.set("sg_session", "abc"), c.get("/h"))[1],
        }
        for name, ask in asks.items():
            with self.subTest(name):
                theirs, ours = self.both(ask)
                self.assertEqual(ours, theirs)
        for kw in ({"cookies": {"a": "b"}}, {"headers": {"X-Two": "2"}}, {"base_url": "http://localhost:8730"}, {"follow_redirects": False}):
            with self.subTest(kw):
                theirs, ours = self.both(lambda c: c.post("/away", json={"a": 1}), **kw)
                self.assertEqual(ours, theirs)

    def test_stream(self):
        for c in (TestClient(echo), Client(self.base)):
            with c.stream("GET", "/s") as r:
                self.assertEqual(json.loads(b"".join(r.iter_bytes()))["path"], "/s")

    def test_https_is_said_as_a_proxy_in_front_says_it(self):
        """A program answers plain HTTP: that the address is an https one goes in the header its own nginx would send."""
        theirs, ours = self.both(lambda c: c.get("/x"), base_url="https://testserver")
        self.assertEqual(ours[1]["headers"], sorted(theirs[1]["headers"] + [["x-forwarded-proto", "https"]]))
        self.assertEqual([ours[0], ours[2]], [theirs[0], theirs[2]])


# ---------------------------------------------------------------- the checks that start their server this way

def ran(*command, **env):
    return subprocess.run([sys.executable, *command], cwd=ROOT, capture_output=True, text=True, timeout=120, env={**os.environ, **env})


class TheBrowserCheck(unittest.TestCase):
    """start_app of tests/browser_check.py with SANGUITY_TEST_SERVER set; the pages themselves are the check's own."""
    STARTED = """
import json, os, sys, urllib.request
sys.path[:0] = [os.path.join(os.getcwd(), "tests"), os.getcwd()]
import browser_check as b
b.SLIM = True
srv, base = b.start_app()
from server import clock, server_settings as ss, updater, db as dbm, settings
get = lambda path: urllib.request.urlopen(base + path).read().decode()
out = {"pid": srv.pid not in (None, os.getpid()), "log": any("Uvicorn running" in x for x in b.APP_LOG), "now": srv.hooked("now")["at"][:10],
       "ca": srv.hooked("ca") == b.SHL.cert, "origins": os.environ["PUBLIC_ORIGINS"] == base, "joined": "js/joined-" in get("/"),
       "whole": get("/login.html") == open("www/login.html", encoding="utf-8").read()}
os.environ["SANGUITY_IMAGE_VERSION"] = "9.0.0"
out["env"] = srv.hooked("env")
del os.environ["SANGUITY_IMAGE_VERSION"]
out["env gone"] = srv.hooked("env")
real, ss.sharing_warning = ss.sharing_warning, lambda values: "A fictional note."
out["said"] = srv.hooked("sharing_state")
ss.sharing_warning = real
out["said after"] = srv.hooked("sharing_state")
db = dbm.connect()
updater.freeze(db, "r1", "9.0.1", now=5)
out["frozen"] = [srv.hooked("frozen"), updater.frozen()]
updater.thaw(db)
out["thawed"] = [srv.hooked("frozen"), updater.frozen()]
clock.start("2027-01-01T12:00:00+00:00")
out["moved"] = srv.hooked("now")["at"][:10]
pid, stops = srv.pid, []
ss.change({"UPLOAD_MAX_FILE_MB": 2048}, by="a test")
ss.stop_soon = lambda *a, **k: (stops.append(1), ss.start(say=lambda m: None))
os.kill(pid, 15)   # as Restart now has the program do
srv.until(lambda: srv.pid not in (None, pid) and srv.up())
from server import config
out["restarted"] = [stops, config.setting("UPLOAD_MAX_FILE_MB"), json.load(open(ss.path()))["pending"]["UPLOAD_MAX_FILE_MB"], any("fell back" in x for x in srv.log)]
srv.should_exit = True
out["stopped"] = srv.pid is None
b.SHL.stop()
b.shutil.rmtree(b.TMP, ignore_errors=True)
print(json.dumps(out))
"""

    def test_start_app_starts_a_program_and_passes_on_what_is_changed(self):
        p = ran("-W", "ignore", "-c", self.STARTED, SANGUITY_TEST_SERVER="python")
        self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-3000:])
        frozen = {"run": "r1", "to": "9.0.1", "at": 5}
        self.assertEqual(json.loads(p.stdout.splitlines()[-1]), {
            "pid": True, "log": True, "now": "2026-12-11", "ca": True, "origins": True, "joined": True, "whole": True,
            "env": {"SANGUITY_IMAGE_VERSION": "9.0.0"}, "env gone": {"SANGUITY_IMAGE_VERSION": None},
            "said": "A fictional note.", "said after": None, "frozen": [frozen, frozen], "thawed": [None, None],
            "moved": "2027-01-01", "restarted": [[1], 2048, 2048, False], "stopped": True})

    def test_ci_runs_smoke_with_a_program(self):
        with open(os.path.join(ROOT, ".github", "workflows", "check.yml"), encoding="utf-8") as f:
            steps = yaml.safe_load(f)["jobs"]["browser"]["steps"]
        step = next(st for st in steps if "tests/browser_check.py --part" in str(st.get("run")))
        self.assertEqual(step["env"], {"SANGUITY_TEST_SERVER": "${{ matrix.part == 'smoke' && 'python' || '' }}"})


class TheReceiver(unittest.TestCase):
    HARNESS = os.path.join("tests", "protocol", "receiver_harness.py")

    def start(self, name, binary):
        return ran("-I", self.HARNESS, "--port", "8731", "--db", os.path.join(TMP, name), LIFE_DASHBOARD_SECRET="fictional",
                   SANGUITY_TEST_SERVER="rust", SANGUITY_TEST_BINARY=binary)

    def test_the_rust_one_missing_is_said(self):
        gone = os.path.join(TMP, "no-such-binary")
        p = self.start("rx-none", gone)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn(f"there is no program at {gone}", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(TMP, "rx-none")))

    def test_the_rust_one_gets_what_pythons_has(self):
        stand_in = os.path.join(folder("rx-bin"), "sanguity")
        with open(stand_in, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho "$1 $PORT $DATA"\ntest -s "$KEYS_FILE" && test -s "$SANGUITY_KEY_FILE" && echo sealed\n')
        os.chmod(stand_in, 0o755)
        p = self.start("rx", stand_in)
        self.assertEqual(p.stdout.splitlines(), [f"receiver 8731 {os.path.join(TMP, 'rx')}", "sealed"], p.stderr)


class TheMethods(unittest.TestCase):
    """tests/serving_methods.py: which of the other files' tests can ask a program, and the running of them."""
    TOOL = os.path.join("tests", "serving_methods.py")
    HEAD = ("from unittest import mock\nimport unittest.mock\nimport unittest\nfrom fastapi.testclient import TestClient\n"
            "from server import accounts, config, db as dbm, jobs, main, records, security as sec\nimport help_planted\n")
    PLAIN = "class A(unittest.TestCase):\n    def setUp(self):\n        self.c = TestClient(main.app)\n    def test_a(self):\n        self.c.get('/api/me')\n"

    def planted(self, more, listed=None):
        """The tool on a folder whose one test file holds PLAIN and more: what it says, and the list it wrote before more."""
        root = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(root, "tests"))
        path = os.path.join(root, "tests", "test_planted.py")
        with open(os.path.join(root, "tests", "help_planted.py"), "w", encoding="utf-8") as f:
            f.write("from unittest import mock\nfrom server import config\ndef moved():\n    return mock.patch.object(config, 'DATA_DIR', 'x')\n")
        for text, args in ((self.HEAD + self.PLAIN, ["--write"]), (self.HEAD + more(self.PLAIN), [])):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            p = ran("-W", "ignore", self.TOOL, "--root", root, *args)
        return p

    def test_the_list_is_up_to_date(self):
        p = ran("-W", "ignore", self.TOOL)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def test_a_listed_method_that_patches_the_app_fails_it(self):
        line = "        self.c.get('/api/me')\n"
        for name, more in {
            "a patch": lambda s: s + "        with mock.patch.object(config, 'DATA_DIR', 'x'):\n            pass\n",
            "its whole name": lambda s: s + "        unittest.mock.patch.object(config, 'DATA_DIR', 'x').start()\n",
            "a name set": lambda s: s + "        config.DATA_DIR = 'x'\n",
            "setattr": lambda s: s + "        setattr(config, 'DATA_DIR', 'x')\n",
            "in its set-up": lambda s: s.replace("        self.c =", "        config.DATA_DIR = 'x'\n        self.c ="),
            "as the file is read": lambda s: "config.DATA_DIR = 'x'\n" + s,
            "a function of the file's": lambda s: "def other():\n    config.DATA_DIR = 'x'\n" + s + "        other()\n",
            "another file's": lambda s: s + "        with help_planted.moved():\n            pass\n",
            "a dependency": lambda s: s + "        main.app.dependency_overrides[main.user] = None\n",
            "another app": lambda s: s + "        TestClient(other_app).get('/')\n",
            "another address": lambda s: s + "        TestClient(main.app, client=('10.0.0.1', 1)).get('/')\n",
            "a worker's turn": lambda s: s + "        jobs.run(1)\n",
            "its memory": lambda s: s + "        records.forget(1)\n",
            "its log": lambda s: s + "        with self.assertLogs('sanguity'):\n" + "    " + line,
        }.items():
            with self.subTest(name):
                p = self.planted(more)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("tests/test_planted.py A.test_a: ", p.stdout)

    def test_what_a_program_sees_too_is_no_patch(self):
        for more in (lambda s: s, lambda s: s.replace("        self.c =", "        sec.throttle.clear(*list(sec.throttle._fails))\n        self.c =")):
            p = self.planted(more)
            self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        p = self.planted(lambda s: s + "    def test_b(self):\n        dbm.connect().execute('SELECT 1')\n        self.c.get('/api/me')\n")
        self.assertEqual(p.returncode, 1)
        self.assertIn("+ tests/test_planted.py A.test_b database", p.stdout)

    def test_the_listed_methods_of_these_files_pass_against_a_program(self):
        """Their bodies as they are, the client swapped. (test_forms.py asks the pages' scripts only.)"""
        files = [os.path.join("tests", f"test_{n}.py") for n in ("host_check", "forms", "sources", "error_codes")]
        p = ran("-W", "ignore", self.TOOL, "--run", *files, SANGUITY_TEST_SERVER="python")
        self.assertEqual(p.returncode, 0, p.stdout[-3000:] + p.stderr[-3000:])
        self.assertNotIn("on the list, and not passed", p.stdout)
        for path, least in zip(files, (5, 0, 6, 3)):
            self.assertGreaterEqual(int(re.search(rf"^{re.escape(path)}: (\d+) tests ask the program", p.stdout, re.M)[1]), least, path)


if __name__ == "__main__":
    unittest.main(verbosity=1)
