"""The reference recorder's frame (tools/recorder/record.py, still.py) and its read and review layers: the same
recording every time, every upload case found, nothing that failed passed over in silence, and no new use of the real
clock or of randomness in the server that the recorder doesn't know of."""
import ast, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, types, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDER = os.path.join(ROOT, "tools", "recorder")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
sys.path.insert(0, RECORDER)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import made, make_samples, record, still

# one of each: a file chosen from before it's saved, the reader with the real clock of its own, and XML
THREE = ("upload/payments-ofx/sgml-102", "upload/apple-health/health-records", "upload/ccda/maple-grove-ccd")
LAYERS = sorted(n[:-3] for n in os.listdir(os.path.join(RECORDER, "layers")) if n.endswith(".py"))   # each has its own test file


def recorded(out, *args, code=ROOT, seed="0", flags=("-B",), recorder=RECORDER, pinned=False, extra=()):
    """record.py run in a process of its own: its CompletedProcess. Whatever packages are installed here, unless
    pinned: these tests are of what repeats, and the refusal of other versions has a test of its own."""
    env = dict(os.environ, PYTHONHASHSEED=seed, **dict(extra))
    return subprocess.run([sys.executable, *flags, os.path.join(recorder, "record.py"), "--code", code,
                           "--fixtures", FIXTURES, "--out", out, *args, *([] if pinned else ["--any-versions"])],
                          env=env, capture_output=True, text=True, timeout=600)


def tree(folder):
    """{path: bytes} of every file under folder."""
    found = {}
    for d, _, names in os.walk(folder):
        for name in names:
            with open(os.path.join(d, name), "rb") as f:
                found[os.path.relpath(os.path.join(d, name), folder)] = f.read()
    return found


def value(out, case, name):
    with open(os.path.join(out, case, name + ".json"), encoding="ascii") as f:
        return json.load(f)


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="sanguity-rec-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)


class Cases(Temp):
    def test_the_upload_cases_are_the_sample_packs(self):
        ids = [c.id for c in record.all_cases(FIXTURES) if c.id.startswith("upload/") and "@" not in c.id]
        self.assertEqual(sorted(ids), sorted(f"upload/{imp}/{case}" for imp, case, _ in make_samples.CASES))
        self.assertEqual(len(ids), 40)

    def test_a_fixture_folder_in_neither_fails(self):
        os.makedirs(self.path("importers"))
        for imp in os.listdir(os.path.join(FIXTURES, "importers")):
            if os.path.isdir(os.path.join(FIXTURES, "importers", imp)):
                shutil.copytree(os.path.join(FIXTURES, "importers", imp), self.path("importers", imp))
        record.all_cases(self.tmp)
        os.makedirs(self.path("importers", "ccda", "left-out"))
        with self.assertRaisesRegex(ValueError, "ccda/left-out"):
            record.all_cases(self.tmp)


class Recording(Temp):
    def test_the_same_twice(self):
        trees = []
        for seed in ("1", "2"):
            out = self.path(seed)
            os.makedirs(out)
            for case in THREE:
                run = recorded(os.path.join(out, case.replace("/", "_")), "--case", case, seed=seed)
                self.assertEqual(run.returncode, 0, run.stderr)
            trees.append(tree(out))
        self.assertEqual(sorted(trees[0]), sorted(trees[1]))
        for name in trees[0]:
            self.assertEqual(trees[0][name], trees[1][name], name)
        for name, data in trees[0].items():
            self.assertNotIn(b"sanguity-rec-", data, name)   # the work folder is <data>

        out = self.path("1", THREE[0].replace("/", "_"))
        review = value(out, THREE[0], "review")
        first, chosen = review["reviews"]   # before the choice, and after it
        self.assertTrue(first["choices"])
        self.assertIsNone(first["choice"])
        self.assertTrue(chosen["choice"])
        self.assertEqual(review["saved"]["state"], "done")
        case = value(out, THREE[0], "case")
        self.assertEqual((case["zone"], case["instant"]), ("UTC", "2026-11-15T12:00:00Z"))
        self.assertTrue(case["files"] and case["random"])
        self.assertEqual(case["choices"], [{"whole": ["861fd558e9186efc", "cd15a427d16747ab"],
                                            "words": ["clinic", "dental", "pharmacy"]}])
        self.assertNotIn("logged", case)
        read = value(out, THREE[0], "read")
        self.assertIn("data", read["payments-ofx"]["cycle off"])
        self.assertIn("data", read["payments-ofx"]["cycle on"])
        about = value(out, ".", "made")
        self.assertEqual((about["format"], about["cases"], about["done"]), (1, {THREE[0]: LAYERS}, True))
        self.assertNotIn("private", about)

        health = self.path("1", THREE[1].replace("/", "_"))
        self.assertEqual(value(health, THREE[1], "read")["apple-health"]["cycle off"]["data"]["watch"]["updated"],
                         "2026-11-15T12:00:00+00:00")

    def test_runs_isolated(self):
        run = recorded(self.path("out"), "--case", THREE[2], "--layer", "review", flags=("-I", "-B"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(sorted(tree(self.path("out"))),
                         ["made.json", THREE[2] + "/case.json", THREE[2] + "/review.json"])

    def code(self):
        """A copy of this checkout's server, to change."""
        code = self.path("code")
        shutil.copytree(os.path.join(ROOT, "server"), os.path.join(code, "server"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for name in os.listdir(ROOT):
            if name.endswith(".json") or name == "requirements.txt":
                shutil.copy(os.path.join(ROOT, name), code)
        return code

    def test_an_importer_that_raises(self):
        code = self.code()
        with open(os.path.join(code, "server", "importers", "payments_ofx.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef parse(files, *args, **kwargs):\n    raise RuntimeError('made to raise')\n")
        out = self.path("out")
        run = recorded(out, "--case", "upload/*/[sm][ga]*", code=code)   # sgml-102 and maple-grove-ccd
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(value(out, THREE[0], "read")["payments-ofx"]["cycle off"],
                         {"~refused": ["RuntimeError", "made to raise"]})
        self.assertEqual(value(out, THREE[0], "review")["saved"]["state"], "failed")
        self.assertIn("failed", value(out, THREE[0], "case"))
        self.assertEqual(value(out, THREE[2], "review")["saved"]["state"], "done")
        self.assertTrue(value(out, ".", "made")["done"])   # it finished, though with a failure in it

    def test_a_case_whose_process_dies(self):
        code = self.code()
        with open(os.path.join(code, "server", "importers", "payments_ofx.py"), "a", encoding="utf-8") as f:
            f.write("\n\n_parse = parse\n\n\ndef parse(files, *args, **kwargs):\n    if any(name.endswith('.ofx') for name in files):\n"
                    "        import os\n        os._exit(9)\n    return _parse(files, *args, **kwargs)\n")
        out = self.path("out")
        run = recorded(out, "--case", "upload/*/[sm][ga]*", code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        about = value(out, ".", "made")
        self.assertEqual(about["cases"], {THREE[2]: LAYERS, THREE[0]: LAYERS})
        self.assertNotIn("done", about)
        self.assertNotIn(THREE[0] + "/case.json", tree(out))
        self.assertIn(THREE[2] + "/case.json", tree(out))

    def test_made_json_of_a_private_recording(self):
        made.write(self.tmp, ROOT, {"keys": ["b", "a"]}, private=True)
        about = value(self.tmp, ".", "made")
        self.assertEqual((about["private"], about["cases"]), (True, {"keys": ["b", "a"]}))
        self.assertNotIn("done", about)
        made.write(self.tmp, ROOT, {"keys": ["b", "a"]}, done=True)
        self.assertEqual(list(tree(self.tmp)), ["made.json"])
        self.assertTrue(value(self.tmp, ".", "made")["done"])

    def test_refuses_other_packages_than_the_codes_pins(self):
        code = self.code()
        with open(os.path.join(code, "requirements.txt"), "w", encoding="utf-8") as f:   # made up
            f.write("pypdf==0.0.1 \\\n    --hash=sha256:00\nno-such-package==2.0\n"
                    "for-another-system==1.0 ; sys_platform == 'nowhere'\n")
        run = recorded(self.path("out"), "--case", THREE[2], code=code, pinned=True)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertRegex(run.stderr, r"pypdf \S+ \(pinned 0\.0\.1\), no-such-package missing \(pinned 2\.0\)\.")
        self.assertNotIn("for-another-system", run.stderr)
        self.assertFalse(os.path.exists(self.path("out")))
        run = recorded(self.path("out"), "--case", THREE[2], code=code)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_refuses_a_folder_that_isnt_empty(self):
        os.makedirs(self.path("out"))
        with open(self.path("out", "kept"), "w") as f:
            f.write("x")
        run = recorded(self.path("out"), "--case", THREE[2])
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(os.listdir(self.path("out")), ["kept"])


# made-up layers: two that write, both named to sort before read, and two that don't, each drawing a random value
LAYER = """import os, secrets
NAME = {name!r}
WRITES = {writes}


def record(run):
    mine = os.path.join(run.folder, "written")
    name = run.db.execute("SELECT name FROM profiles WHERE id=?", (run.pid,)).fetchone()[0]
    seen = {{"name": name, "file": os.path.exists(mine), "token": secrets.token_hex(8), "job": run.job["state"]}}
    if WRITES:
        run.db.execute("UPDATE profiles SET name=? WHERE id=?", (NAME, run.pid))
        open(mine, "w").close()
        run.job["state"] = NAME
    return seen
"""


class Writing(Temp):
    def recorder(self):
        """A copy of the recorder with the made-up layers in it."""
        folder = self.path("tools", "recorder")
        shutil.copytree(RECORDER, folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), self.path("tools"))
        for name, writes in (("aaa", True), ("aab", True), ("b_reads", False), ("zzz", False)):
            with open(os.path.join(folder, "layers", name + ".py"), "w", encoding="utf-8") as f:
                f.write(LAYER.format(name=name, writes=writes))
        return folder

    def test_no_layer_sees_anothers_writes_and_one_alone_is_as_in_a_full_run(self):
        recorder = self.recorder()
        run = recorded(self.path("full"), "--case", THREE[2], recorder=recorder)
        self.assertEqual(run.returncode, 0, run.stderr)
        layers = ("aaa", "aab", "b_reads", "zzz")
        seen = {name: value(self.path("full"), THREE[2], name) for name in layers}
        for name, got in seen.items():
            self.assertEqual((got["name"], got["file"], got["job"]), ("Fictional", False, "done"), name)
        random = value(self.path("full"), THREE[2], "case")["random"]
        for got in seen.values():
            self.assertIn(got["token"], random)
        self.assertEqual(len({got["token"] for got in seen.values()}), len(layers))
        full = tree(self.path("full"))
        for name in (*layers, "read", "review"):
            run = recorded(self.path(name), "--case", THREE[2], "--layer", name, recorder=recorder)
            self.assertEqual(run.returncode, 0, run.stderr)
            file = f"{THREE[2]}/{name}.json"
            self.assertEqual(tree(self.path(name))[file], full[file], name)

    def test_a_writing_layer_that_raises_or_dies(self):
        recorder = self.recorder()
        with open(os.path.join(recorder, "layers", "aaa.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef record(run):\n    raise KeyError('made to raise')\n")
        out = self.path("raises")
        run = recorded(out, "--case", THREE[2], recorder=recorder)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(value(out, THREE[2], "aaa")["~refused"][0], "KeyError")
        self.assertEqual(list(value(out, THREE[2], "case")["failed"]), ["aaa"])
        self.assertEqual(value(out, THREE[2], "aab")["name"], "Fictional")
        with open(os.path.join(recorder, "layers", "aaa.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef record(run):\n    os._exit(9)\n")
        out = self.path("dies")
        run = recorded(out, "--case", THREE[2], recorder=recorder)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertNotIn(THREE[2] + "/case.json", tree(out))
        self.assertNotIn("done", value(out, ".", "made"))

    def test_a_case_that_ends_in_an_error_of_its_own_is_not_done(self):
        recorder = self.recorder()
        with open(os.path.join(recorder, "layers", "zzz.py"), "a", encoding="utf-8") as f:
            f.write("\nNAME = 'other'\n")   # stops the case's process with exit code 1, nothing written
        out = self.path("out")
        run = recorded(out, "--case", THREE[2], recorder=recorder)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertNotIn("done", value(out, ".", "made"))


class Choosing(unittest.TestCase):
    def test_everything_offered_is_chosen(self):
        offered = {"lists": [{"key": "categories", "items": [{"name": "a", "n": 2}, {"name": "b", "n": 1}]}],
                   "flags": [{"key": "all", "on": False}, {"key": "deposits", "on": True}],
                   "words": {"suggested": [{"word": "clinic", "n": 2}]}}
        self.assertEqual(record._everything(offered), {"categories": ["a", "b"], "all": True, "deposits": True,
                                                       "words": ["clinic"]})
        self.assertEqual(record._everything({"lists": [], "flags": [], "words": None}), {})


class Big(unittest.TestCase):
    def test_a_big_layer_is_counts_and_hashes(self):
        big = {"Observation": ["x" * 1000] * 2000, "Patient": {"a": 1}, "note": "n"}
        short = json.loads(record.written(big, None, False, "/nowhere"))
        self.assertEqual(short["sha256"], hashlib.sha256(record.canon.dumps(big).encode()).hexdigest())
        self.assertEqual([(k, v["count"]) for k, v in short["summarised"].items()],
                         [("Observation", 2000), ("Patient", 1), ("note", None)])
        self.assertEqual(len(short["summarised"]["note"]["sha256"]), 64)
        self.assertEqual(json.loads(record.written(big, None, True, "/nowhere")), big)
        own = json.loads(record.written(big, lambda v: {"all": v["Observation"]}, False, "/nowhere"))
        self.assertEqual(list(own["summarised"]), ["all"])


class Still(Temp):
    def test_the_childs_clock(self):
        folder, module = still.child(self.tmp, 1_800_000_000.0)
        check = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
                 "from datetime import datetime, timezone\n"
                 f"import {module} as m; m.install()\n"
                 "from server import clock\n"
                 "from server.importers import apple_health as a\n"
                 "assert a.datetime.now(timezone.utc) == datetime.fromtimestamp(1_800_000_000, timezone.utc)\n"
                 "assert isinstance(datetime(2026, 1, 1), a.datetime)\n"
                 "assert clock.time() == 1_800_000_000\n")
        run = subprocess.run([sys.executable, "-I", "-B", "-c", check, folder, ROOT], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)


# ---------------------------------------------------------------- what a recording must not be silent about

class Silent(Temp):
    code = Recording.code

    def append(self, code, module, text):
        with open(os.path.join(code, "server", "importers", module), "a", encoding="utf-8") as f:
            f.write(text)

    def test_a_detect_that_raises(self):
        code = self.code()
        self.append(code, "payments_ofx.py", "\n\ndef detect(files):\n    raise RuntimeError('made to raise')\n")
        out = self.path("out")
        run = recorded(out, "--case", THREE[2], code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(value(out, THREE[2], "read")["payments-ofx"]["score"],
                         {"~refused": ["RuntimeError", "made to raise"]})
        case = value(out, THREE[2], "case")
        self.assertEqual(sorted(case["failed"]), ["logged", "read"])
        self.assertIn({"logger": "sanguity.importers", "level": "ERROR", "message": "importer %s: detect failed",
                       "exception": "RuntimeError"}, case["logged"])

    def test_what_the_process_a_file_is_read_in_logs(self):
        code = self.code()
        self.append(code, "payments_ofx.py", "\n\ndef detect(files):\n    raise RuntimeError('made to raise')\n")
        out = self.path("out")   # no read layer: only the job's own child calls detect
        run = recorded(out, "--case", THREE[2], "--layer", "review", code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        case = value(out, THREE[2], "case")
        self.assertEqual(list(case["failed"]), ["logged"])
        self.assertEqual({e["message"] for e in case["logged"]}, {"importer %s: detect failed"})
        self.assertEqual(value(out, THREE[2], "review")["saved"]["state"], "done")

    def test_an_importer_that_does_not_load(self):
        code = self.code()
        self.append(code, "claims_uhc.py", "\n\nraise RuntimeError('made to raise')\n")
        out = self.path("out")
        run = recorded(out, "--case", THREE[2], code=code)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertEqual(value(out, THREE[2], "read")["claims_uhc"],
                         {"loaded": {"~refused": ["RuntimeError", "made to raise"]}})
        self.assertIn("read", value(out, THREE[2], "case")["failed"])

    def test_a_warning_is_written_and_fails_nothing(self):
        code = self.code()
        self.append(code, "claims_uhc.py", "\n\nNAME = 'Not A Name'\n")
        out = self.path("out")
        run = recorded(out, "--case", THREE[2], "--layer", "review", code=code)
        self.assertEqual(run.returncode, 0, run.stderr)
        case = value(out, THREE[2], "case")
        self.assertEqual({(e["level"], e["exception"]) for e in case["logged"]}, {("WARNING", None)})
        self.assertNotIn("failed", case)


# ---------------------------------------------------------------- what the recorder's processes are like

# made-up cases and a layer that says what it finds around it, here and in the process a file is read in
CASES = """import datetime, os

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()


def cases(fixtures):
    def ccda(run):
        run.upload(os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd"))

    def twice(run):
        ccda(run)
        run.upload(os.path.join(fixtures, "importers", "csv", "us_comma"))

    def refused(run):
        run.upload(os.path.join(fixtures, "ccda", "truncated.xml"))

    def ofx(run):
        run.upload(os.path.join(fixtures, "importers", "payments-ofx", "sgml-102"))
    return [Case("made/refused", "UTC", AT, refused), Case("made/ofx", "UTC", AT, ofx),
            Case("made/new-york", "America/New_York", AT, ccda), Case("made/nowhere", "Nowhere/City", AT, ccda),
            Case("made/twice", "UTC", AT, twice)]
"""

PROBE = """import os, secrets, socket, sys, tempfile, time


def look(send=None):
    from server import clock, ocr
    from server.importers import apple_health, pdf_labs
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    connect = []
    for reach in (lambda: socket.socket().connect(("127.0.0.1", 9)), lambda: socket.getaddrinfo("localhost", 9),
                  lambda: socket.gethostbyname("localhost"), lambda: udp.sendto(b"x", ("127.0.0.1", 9))):
        try:
            reach()
            connect.append("reached")
        except Exception as e:
            connect.append(str(e))
    udp.close()
    return {"time": clock.time(), "today": str(clock.today()), "apple": apple_health.datetime.now().isoformat(),
            "connect": connect, "temporary": tempfile.gettempdir(), "name": os.path.basename(tempfile.mkdtemp()),
            "pdf": [pdf_labs.DETECT_TIMEOUT, pdf_labs.TIMEOUT], "ocr": ocr.binary()}
"""

AROUND = """import os, secrets, time, uuid

NAME = "around"


def record(run):
    from server import config, db as dbm, sandbox
    with open(os.path.join(config.DATA_DIR, "probe.py"), "w") as f:
        f.write({probe!r})
    sandbox.PRELOAD.append((config.DATA_DIR, "probe"))
    import probe
    refused = []
    for draw in (lambda: secrets.choice("ab"), lambda: secrets.randbelow(2), lambda: secrets.SystemRandom(),
                 uuid.uuid4):
        try:
            draw()
        except RuntimeError:
            refused.append(True)
    job = run.db.execute("SELECT created FROM jobs ORDER BY id").fetchall()
    return {{"here": probe.look(), "child": sandbox.run("probe:look"), "now": dbm.now(), "refused": len(refused),
            "jobs": [row[0] for row in job], "zone": time.tzname[0]}}
"""

AT = 1_794_744_000.0   # 2026-11-15T12:00:00Z


class Processes(Temp):
    def recorder(self):
        folder = self.path("tools", "recorder")
        shutil.copytree(RECORDER, folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "tools", "make_samples.py"), self.path("tools"))
        with open(os.path.join(folder, "cases", "made_up.py"), "w", encoding="utf-8") as f:
            f.write(CASES)
        with open(os.path.join(folder, "layers", "around.py"), "w", encoding="utf-8") as f:
            f.write(AROUND.format(probe=PROBE))
        return folder

    def around(self, case, **kwargs):
        out = self.path(case.replace("/", "_") + str(len(os.listdir(self.tmp))))
        run = recorded(out, "--case", case, "--layer", "around", recorder=self.path("tools", "recorder"), **kwargs)
        self.assertEqual(run.returncode, 0, run.stderr)
        return value(out, case, "around"), tree(out)

    def test_the_clock_the_zone_and_what_is_held_or_refused(self):
        self.recorder()
        got, _ = self.around("made/new-york")
        self.assertEqual((got["zone"], got["now"], got["refused"], got["jobs"]), ("EST", AT, 4, [AT]))
        for where in ("here", "child"):
            at = got[where]
            self.assertEqual((at["time"], at["today"], at["apple"]), (AT, "2026-11-15", "2026-11-15T07:00:00"), where)
            self.assertEqual(at["connect"], ["the recorder reaches no network"] * 4, where)
            self.assertEqual(at["temporary"], "<data>/tmp", where)
            self.assertGreater(min(at["pdf"]), record.TIME_LIMIT, where)   # the case's own limit comes first
            self.assertIsNone(at["ocr"])
        again, _ = self.around("made/new-york")
        self.assertEqual(again["here"]["name"], got["here"]["name"])
        self.assertEqual(again["child"]["name"], got["child"]["name"])

    def test_a_file_the_server_refuses_fails_nothing(self):
        self.recorder()
        out = self.path("out")
        run = recorded(out, "--case", "made/refused", "--layer", "review", recorder=self.path("tools", "recorder"))
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(value(out, "made/refused", "review")["saved"]["state"], "failed")
        case = value(out, "made/refused", "case")
        self.assertNotIn("failed", case)
        self.assertEqual([(e["logger"], e["level"], e["message"]) for e in case["logged"]],
                         [("sanguity.jobs", "ERROR", record.JOB_FAILED)])
        self.assertIn(case["logged"][0]["exception"], record.REFUSALS)

    def test_a_crash_on_a_file_fails_the_case(self):
        self.recorder()
        code = Recording.code(self)
        with open(os.path.join(code, "server", "importers", "payments_ofx.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef parse(files, *args, **kwargs):\n    raise RuntimeError('made to raise')\n")
        out = self.path("out")
        run = recorded(out, "--case", "made/ofx", "--layer", "review", code=code,
                       recorder=self.path("tools", "recorder"))
        self.assertEqual(run.returncode, 1, run.stderr)
        case = value(out, "made/ofx", "case")
        self.assertEqual(list(case["failed"]), ["logged"])
        self.assertEqual([e["exception"] for e in case["logged"]], ["Crashed"])
        self.assertIn("server.sandbox.Crashed", run.stderr)   # where it happened, without its words
        self.assertIn("payments_ofx.py", run.stderr)
        self.assertNotIn("RuntimeError: made to raise", run.stderr)

    def test_the_line_jobs_logs_for_a_failed_file_is_still_that_one(self):
        with open(os.path.join(ROOT, "server", "jobs.py"), encoding="utf-8") as f:
            tree_ = ast.parse(f.read())
        logged = [node for node in ast.walk(tree_) if isinstance(node, ast.Call) and ast.unparse(node.func) == "log.error"
                  and node.args and getattr(node.args[0], "value", None) == record.JOB_FAILED]
        self.assertEqual([[k.arg for k in node.keywords] for node in logged], [["exc_info"]])
        self.assertIn(f'logging.getLogger("{record.JOB_LOGGER}")', ast.unparse(tree_).replace("'", '"'))

    def test_the_callers_settings_do_not_reach_a_case(self):
        self.recorder()
        clean = self.around("made/new-york")[1]
        nowhere = self.path("nowhere")
        hostile = {name: nowhere for name in (
            "SANGUITY_DATA", "SANGUITY_BUILD", "SANGUITY_RECORDS", "SANGUITY_LEGACY_WWW", "SANGUITY_WATCH_FILE",
            "SANGUITY_KEY_FILE", "SANGUITY_BACKUPS", "SANGUITY_WATCH_KEYS", "SANGUITY_WATCH_STORE",
            "SANGUITY_LAB_ALIASES", "TMPDIR")}
        hostile.update(TZ="Asia/Tokyo", SANGUITY_DEMO="1", UPLOAD_MAX_FILES="0", SANGUITY_TESSERACT="tesseract")
        os.makedirs(nowhere)
        self.assertEqual(self.around("made/new-york", extra=hostile)[1], clean)
        self.assertEqual(os.listdir(nowhere), [])

    def test_a_folder_outside_the_work_folder_is_named(self):
        names = ("DATA_DIR", "BUILD_DIR", "RECORDS_DIR", "LEGACY_WWW", "WATCH_FILE", "KEY_FILE", "BACKUP_DIR",
                 "WATCH_KEYS", "WATCH_STORE")
        inside = dict.fromkeys(names, self.path("work", "x"), )
        inside["DATA_DIR"] = self.path("work")
        self.assertEqual(record.outside(types.SimpleNamespace(**inside), self.path("work")), [])
        for name in names:
            for bad in (self.path("workshop"), ""):
                config = types.SimpleNamespace(**{**inside, name: bad})
                self.assertEqual(record.outside(config, self.path("work")), [name])

    def test_an_unknown_zone_stops_the_case(self):
        self.recorder()
        out = self.path("out")
        run = recorded(out, "--case", "made/nowhere", recorder=self.path("tools", "recorder"))
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("Nowhere/City", run.stderr)
        self.assertNotIn("done", value(out, ".", "made"))
        self.assertEqual(sorted(tree(out)), ["made.json"])

    def test_the_clock_moves_on_between_uploads(self):
        self.recorder()
        got, _ = self.around("made/twice")
        self.assertEqual((got["jobs"], got["now"]), ([AT, AT + record.STEP], AT + record.STEP))
        self.assertEqual((got["here"]["time"], got["child"]["time"]), (AT + record.STEP, AT + record.STEP))

    def test_a_case_past_its_time_has_died(self):
        folder = self.recorder()
        with open(os.path.join(folder, "layers", "around.py"), "a", encoding="utf-8") as f:
            f.write("\n\ndef record(run):\n    time.sleep(600)\n")
        out = self.path("out")
        run = recorded(out, "--case", "made/twice", "--layer", "around", "--time-limit", "10", recorder=folder)
        self.assertEqual(run.returncode, 1, run.stderr)
        self.assertIn("died", run.stderr)
        self.assertNotIn("done", value(out, ".", "made"))


class Made(Temp):
    def test_the_json_files_the_server_reads_are_part_of_the_code(self):
        code = self.path("code")
        os.makedirs(os.path.join(code, "server"))
        for name in ("server/a.py", "lab-aliases.json", ".gitignore"):
            with open(os.path.join(code, name), "w") as f:
                f.write("/corrections.json\n" if name == ".gitignore" else "{}\n")

        def git(*args):
            subprocess.run(["git", "-C", code, "-c", "user.name=t", "-c", "user.email=t@example.org",
                            "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

        def said():
            made.write(self.tmp, code, {})
            return value(self.tmp, ".", "made")["code"]
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "made up")
        self.assertIn("commit", said())
        seen = []
        for name in ("lab-aliases.json", "corrections.json"):   # one changed, one git is told to leave out
            with open(os.path.join(code, name), "w") as f:
                f.write('{"a": 1}\n')
            seen.append(said()["digest"])
        self.assertNotEqual(seen[0], seen[1])


class Held(unittest.TestCase):
    def test_hold(self):
        check = ("import sys; sys.path[:0] = sys.argv[1:]\n"
                 "import datetime, secrets, still\n"
                 "given = still.hold(1_800_000_000.5, 1)\n"
                 "from server import clock, db\n"
                 "assert clock.time() == 1_800_000_000.5 and db.now() == 1_800_000_000\n"
                 "assert clock.today() == datetime.date.fromtimestamp(1_800_000_000)\n"
                 "a, b, c = secrets.token_hex(4), secrets.token_urlsafe(6), secrets.token_bytes(3)\n"
                 "assert given.values == [a, b, c.hex()] and len(a) == 8\n"
                 "given.at(1_800_000_060.0)\n"
                 "assert clock.time() == 1_800_000_060 and db.now() == 1_800_000_060\n")
        run = subprocess.run([sys.executable, "-I", "-B", "-c", check, RECORDER, ROOT], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)


# ---------------------------------------------------------------- the server's own clock and randomness

USES = re.compile(r"(?:^|\.)(datetime\.(?:now|today|utcnow)|date\.today|utcnow|"
                  r"time\.(?:time|time_ns|strftime|ctime|asctime|clock_gettime|clock_gettime_ns)|localtime|gmtime|"
                  r"secrets\.\w+|random\.\w+|os\.(?:urandom|getrandom)|uuid\.uuid[14]|uuid4|uuid1|"
                  r"tempfile\.(?:mkstemp|mkdtemp|mktemp|NamedTemporaryFile|TemporaryDirectory|TemporaryFile|"
                  r"SpooledTemporaryFile))$")
SQL = re.compile(r"randomblob\(|\brandom\(\)|\bcurrent_(?:timestamp|time|date)\b|'now'|"
                 r"\b(?:date|datetime|unixepoch|julianday)\(\s*\)", re.IGNORECASE)
BARE = {"secrets": None, "random": None, "time": {"time", "time_ns"}, "uuid": {"uuid1", "uuid4"},
        "os": {"urandom", "getrandom"}}


def aliases(tree_):
    """{the name a file uses: what it is}, for every import that isn't relative."""
    found = {}
    for node in ast.walk(tree_):
        if isinstance(node, ast.Import):
            found.update({a.asname: a.name for a in node.names if a.asname})
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            found.update({a.asname or a.name: f"{node.module}.{a.name}" for a in node.names})
    return found


def uses(tree_, where="<module>", names=None):
    """(the function it's in, what is used) for every use of the clock or of randomness."""
    names = aliases(tree_) if names is None else names
    for node in ast.iter_child_nodes(tree_):
        inside = where
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            inside = node.name if where == "<module>" else f"{where}.{node.name}"
        if isinstance(node, (ast.Attribute, ast.Name)):
            parts, at = [], node
            while isinstance(at, ast.Attribute):
                parts.append(at.attr)
                at = at.value
            if isinstance(at, ast.Name):
                parts.append(names.get(at.id, at.id))
            if found := USES.search(".".join(reversed(parts))):
                yield where, found.group(1)
                continue   # its own parts aren't uses of their own
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in BARE:
            for alias in node.names:
                if BARE[node.module] is None or alias.name in BARE[node.module]:
                    yield where, f"from {node.module} import {alias.name}"
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            for found in SQL.finditer(node.value):
                yield where, found.group(0).lower()
        yield from uses(node, inside, names)


class Scan(unittest.TestCase):
    def test_every_clock_and_random_call_is_known(self):
        found = {}
        for d, _, names in os.walk(os.path.join(ROOT, "server")):
            for name in names:
                if name.endswith(".py"):
                    path = os.path.join(d, name)
                    with open(path, encoding="utf-8") as f:
                        for where, what in uses(ast.parse(f.read())):
                            place = f"{os.path.relpath(path, ROOT).replace(os.sep, '/')} {where} {what}"
                            found[place] = found.get(place, 0) + 1
        known = {place: n for place, (n, _) in still.KNOWN.items()}
        self.assertEqual({p: n for p, n in found.items() if known.get(p) != n}, {}, "not in still.KNOWN, or more of them")
        self.assertEqual({p: n for p, n in known.items() if found.get(p) != n}, {}, "in still.KNOWN, and gone")
        self.assertTrue(all(reason for _, reason in still.KNOWN.values()))

    def test_the_scan_sees_a_use(self):
        code = "from secrets import token_hex\nclass A:\n    def f(self):\n        return _dt.datetime.now(), 'x random()'\n"
        self.assertEqual(list(uses(ast.parse(code))),
                         [("<module>", "from secrets import token_hex"), ("A.f", "datetime.now"), ("A.f", "random()")])

    def test_the_scan_sees_through_other_names(self):
        code = ("import time as _t0, tempfile, os, uuid\nfrom datetime import date as Day\n"
                "def f():\n    _t0.time(), Day.today(), _t0.strftime('%Y'), _t0.ctime(), _t0.clock_gettime(0)\n"
                "    uuid.uuid1(), os.getrandom(4), tempfile.mkstemp()\n"
                "    return 'SELECT date(), UNIXEPOCH(), RANDOM(), current_timestamp'\n"
                "def g(day):\n    return day.strftime('%Y')\n")
        self.assertEqual([what for _, what in uses(ast.parse(code))],
                         ["time.time", "date.today", "time.strftime", "time.ctime", "time.clock_gettime", "uuid.uuid1",
                          "os.getrandom", "tempfile.mkstemp", "date()", "unixepoch()", "random()", "current_timestamp"])


class Renamed(unittest.TestCase):
    def test_a_function_the_server_no_longer_has_fails_loudly(self):
        """still.hold notes what the server's own functions make: one renamed mustn't just go unnoted."""
        script = ("import importlib, sys, types\n"
                  f"sys.path[:0] = [{ROOT!r}, {RECORDER!r}]\n"
                  "import still\n"
                  "name, gone = sys.argv[1:]\n"
                  "module = importlib.import_module(name)\n"
                  "delattr(module.Bundle if gone == 'rid' else module, gone)\n"
                  "still.hold(1_800_000_000.0, 1)\n")
        for module, gone in (("server.notify", "_refill_tag"), ("server.fhir_export", "rid")):
            with self.subTest(gone):
                run = subprocess.run([sys.executable, "-B", "-c", script, module, gone], capture_output=True,
                                     text=True, timeout=120)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(f"AttributeError", run.stderr)
                self.assertIn(gone, run.stderr)


if __name__ == "__main__":
    unittest.main()
