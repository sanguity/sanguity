"""The reference recorder's acts (tools/recorder/acts.py and cases/acts_<area>.py): each step holds the request, its
answer and the rows and files it changed; two recordings are the same and the committed one is the server's; and each
area's cases try every writing route as every role and reach every refusal of its modules, or say why they can't.

  python3 tests/test_recorder_acts.py
"""
import ast, asyncio, importlib.util, io, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
ACTS = os.path.join(FIXTURES, "recorded", "acts")
LIMIT = 5 * 1024 ** 2   # all the committed recordings together
ROLES = {"owner", "editor", "viewer", "none"}   # (none: signed in, the profile not shared with them)
AREAS = sorted(n[5:-3] for n in os.listdir(os.path.join(RECORDER, "cases")) if n.startswith("acts_") and n.endswith(".py"))


def recorder(name):
    sys.path[:0] = [p for p in (ROOT, RECORDER) if p not in sys.path]
    return importlib.import_module(name)


def case_module(area):
    recorder("acts")
    spec = importlib.util.spec_from_file_location(f"test_acts_{area}", os.path.join(RECORDER, "cases", f"acts_{area}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(*path):
    with open(os.path.join(*path), encoding="ascii") as f:
        return json.load(f)


def compared(a, b):
    return subprocess.run([sys.executable, "-I", "-B", os.path.join(RECORDER, "compare.py"), a, b],
                          capture_output=True, text=True, timeout=300)


def refusals(module):
    """[("module.function: the line", its line number)] of every raise in server/<module>.py."""
    with open(os.path.join(ROOT, "server", module + ".py"), encoding="utf-8") as f:
        source = f.read()
    lines, found = source.split("\n"), []

    def walk(node, function):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Raise):
                found.append((f"{module}.{function}: {lines[child.lineno - 1].strip()}", child.lineno))
            walk(child, inner)
    walk(ast.parse(source), "<module>")
    return found


def writing_routes(routes):
    """[(method, path pattern)] of the routes of server/routes_<routes>.py that may write: each POST, PUT, PATCH and
    DELETE, and a GET whose function logs an activity or opens a transaction."""
    with open(os.path.join(ROOT, "server", f"routes_{routes}.py"), encoding="utf-8") as f:
        source = f.read()
    found = []
    for node in ast.parse(source).body:
        for made in getattr(node, "decorator_list", ()):
            at = ast.get_source_segment(source, made)
            said = re.match(r'router\.(get|post|put|patch|delete)\("([^"]+)"', at)
            if said and (said[1] != "get" or re.search(r"activity\.log\(|\.transaction\(", ast.get_source_segment(source, node))):
                found.append((said[1].upper(), said[2]))
    return found


class Acts(unittest.TestCase):
    """Each area recorded twice, once for all the tests here."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="sanguity-rec-acts-test-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.runs = {}
        for area in AREAS:
            runs = []
            for seed, extra in (("0", ["--lines", os.path.join(cls.tmp, area + ".lines")]), ("1", [])):
                command = [sys.executable, "-B", os.path.join(RECORDER, "acts.py"), "--code", ROOT, "--fixtures", FIXTURES,
                           "--out", os.path.join(cls.tmp, area + seed), "--area", area, "--jobs", "1", "--any-versions", *extra]
                runs.append(subprocess.Popen(command, env=dict(os.environ, PYTHONHASHSEED=seed),
                                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
            cls.runs[area] = [(run.communicate(timeout=900)[0], run.returncode) for run in runs]

    def steps(self, area):
        """Every step of the area's first recording, in the order of its cases."""
        out = os.path.join(self.tmp, area + "0")
        for case in read(out, "made.json")["cases"]:
            yield from read(out, case, "acts.json")

    def test_there_are_areas_and_every_case_recorded(self):
        self.assertIn("own", AREAS)
        for area, runs in self.runs.items():
            for said, code in runs:
                self.assertEqual(code, 0, f"{area}: {said}")

    def test_a_step_holds_answer_rows_and_files(self):
        steps = list(self.steps("own"))
        for step in steps:
            if "method" in step:
                self.assertLessEqual({"by", "method", "path", "body", "status", "answer", "answer_headers", "rows", "files"},
                                     set(step))
                self.assertIn("content-type", step["answer_headers"])
                self.assertFalse({"content-length", "date"} & set(step["answer_headers"]))
        photo = next(s for s in steps if s.get("path", "").endswith("/journal/photos") and s["status"] == 201)
        (row,) = photo["rows"]["journal_photos"]["new"]
        (kept,) = photo["files"]
        self.assertTrue(kept["path"].endswith(row["file"]))
        self.assertTrue(kept["sealed"] and kept["base64"])
        added = next(s for s in steps if s.get("path", "").endswith("/journal") and s["status"] == 201)
        self.assertEqual([r["body"]["kind"] for r in added["rows"]["journal"]["new"]], [added["body"]["kind"]])
        self.assertIn("activity", added["rows"])
        removed = next(s for s in steps if s.get("method") == "DELETE" and "/journal/" in s["path"]
                       and s["status"] == 200 and any(f.get("gone") for f in s["files"]))
        self.assertIn("gone", removed["rows"]["journal"])
        shown = next(s for s in steps if s.get("method") == "GET" and "/journal/photos/" in s["path"] and s["status"] == 200)
        self.assertLessEqual({"content-security-policy", "x-frame-options", "content-disposition"}, set(shown["answer_headers"]))
        self.assertTrue(any(s.get("answer_headers", {}).get("x-records-rev") not in (None, "", "0") for s in steps))
        report = next(s for s in steps if "/costs/tax-report" in s.get("path", "") and s["status"] == 200
                      and s["answer_headers"]["content-type"] == "application/zip")
        self.assertTrue(report["answer"]["entries"])
        self.assertIn("activity", report["rows"])

    def test_a_refused_request_writes_nothing(self):
        for area in AREAS:
            named = getattr(case_module(area), "REFUSED_WRITES", ())   # ((status, path pattern, why),)
            used = set()
            refused = [s for s in self.steps(area) if s.get("status", 200) >= 400]
            self.assertTrue(refused)
            for s in refused:
                wrote = (s["rows"], s["files"], [n for n in s.get("unwatched", ()) if n != "sessions"])
                if wrote == ({}, [], []):
                    continue
                fits = [n for n in named if n[0] == s["status"] and re.search(n[1], s["path"])]
                self.assertTrue(fits, f"{area}: {s['by']} {s['method']} {s['path']} {s['status']} wrote {wrote[0].keys()} {wrote[2]}")
                used.update(fits)
            self.assertEqual(used, set(named), area)

    def test_a_case_is_in_a_time_zone_of_its_own(self):
        out = os.path.join(self.tmp, "own0")
        zones = {read(out, case, "case.json")["zone"] for case in read(out, "made.json")["cases"]}
        self.assertIn("America/New_York", zones)

    def test_the_same_twice(self):
        for area in AREAS:
            one, two = (os.path.join(self.tmp, area + seed) for seed in "01")
            said = compared(one, two)
            self.assertEqual(said.returncode, 0, f"{area}: {said.stdout}")

    def test_the_committed_recording_is_the_servers(self):
        self.assertEqual(sorted(os.listdir(ACTS)), AREAS)
        for area in AREAS:
            said = compared(os.path.join(ACTS, area), os.path.join(self.tmp, area + "0"))
            self.assertEqual(said.returncode, 0, f"{area}: {said.stdout}")

    def test_the_committed_recordings_are_small(self):
        sizes = [os.path.getsize(os.path.join(folder, n)) for folder, _, names in os.walk(ACTS) for n in names]
        self.assertTrue(sizes)
        self.assertLess(sum(sizes), LIMIT)

    def test_every_role_is_tried(self):
        for area in AREAS:
            steps = [s for s in self.steps(area) if "method" in s]
            for routes in case_module(area).ROUTES:
                found = writing_routes(routes)
                self.assertTrue(found, routes)
                for method, pattern in found:
                    asked = re.compile(re.sub(r"\{[^}]+\}", "[^/]+", pattern) + r"(\?.*)?")
                    # a fixed path is no other route's parameter: /journal/group isn't /journal/{jid}
                    fixed = [re.compile(re.sub(r"\{[^}]+\}", "[^/]+", p)) for m, p in found
                             if m == method and p.count("{") < pattern.count("{")]
                    by = {s["by"] for s in steps if s["method"] == method and asked.fullmatch(s["path"])
                          and not any(x.fullmatch(s["path"].partition("?")[0]) for x in fixed)}
                    self.assertLessEqual(ROLES, by, f"{area}: {method} {pattern}")

    def test_every_refusal_of_the_module_is_reached(self):
        for area in AREAS:
            module = case_module(area)
            lines = set()
            folder = os.path.join(self.tmp, area + ".lines")
            for name in os.listdir(folder):
                lines |= {tuple(x) for x in read(folder, name)}
            missed = {key for name in module.MODULES for key, number in refusals(name) if (name, number) not in lines}
            told = {key for keys in module.UNREACHED.values() for key in keys}
            self.assertEqual(sorted(missed - told), [], f"{area}: not reached, and no reason given")
            self.assertEqual(sorted(told - missed), [], f"{area}: listed as not reached, but is (or is no longer there)")


class Runner(unittest.TestCase):
    """acts.py's own pieces."""

    def test_a_streamed_answer_is_read_to_its_end(self):
        from starlette.responses import StreamingResponse

        async def pieces():
            for piece in (b"one ", b"two"):
                await asyncio.sleep(0.01)
                yield piece
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        scope = {"type": "http", "asgi": {"version": "3.0"}, "method": "GET", "path": "/", "headers": []}

        async def app(scope, receive, send):
            await StreamingResponse(pieces())(scope, receive, send)
        status, _, body = recorder("acts").call(loop, app, scope, b"")
        self.assertEqual((status, body), (200, b"one two"))

    def test_an_answers_headers_are_kept_but_a_few(self):
        got = recorder("acts").headers_kept({"content-length": "3", "date": "today", "x-records-rev": "4",
                                             "set-cookie": "a=secret; Path=/\nb=other; HttpOnly"})
        self.assertEqual(got, {"x-records-rev": "4", "set-cookie": ["a=*; Path=/", "b=*; HttpOnly"]})

    def test_a_long_list_is_written_by_its_ends(self):
        shortened = recorder("acts").shortened
        self.assertEqual(shortened({"a": list(range(60))}), {"a": list(range(60))})
        self.assertEqual(shortened({"a": [list(range(61))]}),
                         {"a": [{"list_of": 61, "first": [0, 1, 2], "last": [58, 59, 60]}]})

    def test_a_zip_is_written_as_its_entries(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as zf:
            zf.writestr("a.txt", "made up")
        got = recorder("acts").answer_of("application/zip", data.getvalue())
        self.assertEqual([e[:2] for e in got["entries"]], [["a.txt", "made up"]])

    def test_everything_in_the_data_folder_and_the_database_is_watched(self):
        acts = recorder("acts")
        from server import config
        work = tempfile.mkdtemp(prefix="sanguity-rec-acts-test-")
        self.addCleanup(shutil.rmtree, work, True)
        for name in ("top.txt", "records/a.txt", "keys/data_key", "tmp/t", os.path.basename(config.DB_PATH),
                     os.path.basename(config.DB_PATH) + "-wal", "recorder_child.py", recorder("still").CHILD + ".py"):
            path = os.path.join(work, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as f:
                f.write(b"made up")
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("CREATE TABLE users(id INTEGER PRIMARY KEY, username, is_admin, disabled, created, pw_hash, "
                         "must_change_pw, totp_secret, totp_pending, totp_last_step, totp_fails, pw_short, "
                         "webauthn_handle, temp_pw_expires); CREATE TABLE devices(id INTEGER PRIMARY KEY, name);"
                         "INSERT INTO users(id, username, pw_hash) VALUES(1, 'made', 'one')")
        s = acts.Session(work, None, None, 0, None, None, db, 1, {})
        found = sorted(os.path.relpath(p, work).replace(os.sep, "/") for p in s._kept())
        self.assertEqual(found, ["recorder_child.py", "records/a.txt", "top.txt"])
        was = s._unwatched()
        self.assertEqual(acts.changed_names(was, s._unwatched()), [])
        db.execute("UPDATE users SET pw_hash='two'")
        db.execute("INSERT INTO devices(name) VALUES('made')")
        self.assertEqual(acts.changed_names(was, s._unwatched()), ["devices", "users.pw_hash"])


class Workflow(unittest.TestCase):
    def test_the_image_records_each_area_and_compares_it_with_the_committed_one(self):
        with open(os.path.join(ROOT, ".github", "workflows", "recorder.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn('bash tools/recorder/in_image.sh "$IMAGE" "$RECORDINGS/acts-$area" --acts --area "$area"', text)
        self.assertIn('compare.py "tests/fixtures/recorded/acts/$area" "$RECORDINGS/acts-$area"', text)
        self.assertIn('> "$RECORDINGS/compare-acts.txt" 2>&1', text)


if __name__ == "__main__":
    unittest.main()
