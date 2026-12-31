"""tools/import_speed.py, which measures the Rust reader of lab spreadsheets against the server's: an answer that
differs is never measured, a side or a file that wasn't measured fails the run, and a file 0.4.2 can't read is lowered.

The Rust reader is a stand-in here, a script that answers as the server does and can be told to answer wrong, so no
cargo is needed. The real one is run where the figures are (.github/workflows/import-speed.yml)."""
import contextlib, io, json, os, shutil, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), os.path.join(ROOT, "tests")]

import import_speed   # noqa: E402
import test_recorder_image as image   # noqa: E402
from test_recorder_record import Temp   # noqa: E402

SMALL = {"5000": 500, "200000": 900}   # in place of the real rows, which take minutes

STAND_IN = '''#!{python}
import json, os, sys, time
sys.path[:0] = [{root!r}, {recorder!r}]
import canon, importer
mode, counter = os.environ.get("STAND_IN", ""), {counter!r}
runs, folder = int(sys.argv[2]), sys.argv[3]
with open(os.path.join(folder, "request.json")) as f:
    request = json.load(f)
importer.setup({root!r})
said = importer.answer(request, {{"upload.csv": os.path.join(folder, "upload.csv")}})
with open(counter, "a") as f:
    f.write(".")
later = os.path.getsize(counter) == 3
if mode == "wrong" or mode == "wrong-later" and later:
    said["data"]["labs"][0]["name"] += "x"
if mode == "wrong-warning":
    said["warnings"] = said["warnings"] + ["another"]
if mode == "other-files":
    said["took"] = []
if mode == "refused":
    said = canon.Refused("ValueError", "too much")
if mode != "silent":
    sys.stdout.write(canon.dumps(said))
if mode == "fails":
    sys.exit(3)
reads = [0.001] * (runs if mode == "short" else runs + 1)
peak = 1234
if mode == "uneven":   # the first read and the first job, which aren't measured, are far slower and larger
    reads[0] = 9.0
    nth = os.path.getsize(counter)   # 1: the reads; from 2: a job each
    if nth == 2:
        time.sleep(5)
    peak = {{2: 9999, 3: 300}}.get(nth, 100)
print(json.dumps({{"reads": reads, "peak_kb": peak}}), file=sys.stderr)
'''


class Speed(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work)
        self.exe = os.path.join(self.work, "stand-in")
        with open(self.exe, "w", encoding="utf-8") as f:
            f.write(STAND_IN.format(python=sys.executable, root=ROOT, counter=os.path.join(self.work, "runs"),
                                    recorder=os.path.join(ROOT, "tools", "recorder")))
        os.chmod(self.exe, 0o755)
        self.largest = os.path.join(self.work, "made.json")
        with open(self.largest, "w", encoding="ascii") as f:
            json.dump({"largest": {"narrow": {"rows": 300}, "wide": {"rows": 40}}}, f)

    def run_tool(self, *args, mode="", sizes="us_comma", exe=None, rows=SMALL):
        out = os.path.join(self.work, "out")
        shutil.rmtree(out, ignore_errors=True)
        said, errors = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"STAND_IN": mode}), mock.patch.dict(import_speed.ROWS, rows), contextlib.redirect_stdout(said), \
                contextlib.redirect_stderr(errors):
            code = import_speed.main(["--code", ROOT, "--rust", exe or self.exe, "--out", out, "--runs", "2",
                                      *(["--sizes", sizes] if sizes else []), "--largest", self.largest, *args])
        found = None
        if os.path.exists(os.path.join(out, "speed.json")):
            with open(os.path.join(out, "speed.json"), encoding="ascii") as f:
                found = json.load(f)
        return code, said.getvalue(), errors.getvalue(), found

    def test_every_file_is_measured_on_both_sides(self):
        code, said, errors, found = self.run_tool(sizes="")
        self.assertEqual(code, 0, errors)
        self.assertEqual([r["name"] for r in found["results"]], list(import_speed.SIZES))
        rows = {r["name"]: r["rows"] for r in found["results"]}
        self.assertEqual(rows, {"us_comma": 11, "5000": 500, "200000": 900, "largest-narrow": 300,
                                "largest-wide": 40})
        for r in found["results"]:
            for side in ("python", "rust"):
                self.assertGreater(r[side]["peak_kb"], 0)
                for key in ("read", "job"):
                    self.assertGreaterEqual(r[side][key]["worst"], r[side][key]["median"])
                    self.assertGreater(r[side][key]["median"], 0)
            self.assertEqual(r["rust"]["peak_kb"], 1234)
            self.assertGreater(r["python"]["peak_kb"], 10_000)
        for name in import_speed.SIZES:
            self.assertEqual(said.count(f"| {name} |"), 3)

    def test_an_answer_that_differs_is_not_measured(self):
        for mode, words in (("wrong", "data differs"), ("wrong-later", "two answers"),
                            ("wrong-warning", "warnings"), ("other-files", "files read"), ("refused", "refused")):
            with self.subTest(mode):
                if os.path.exists(os.path.join(self.work, "runs")):
                    os.remove(os.path.join(self.work, "runs"))
                code, said, errors, found = self.run_tool(mode=mode)
                self.assertEqual(code, 1, errors)
                self.assertIn(words, errors)
                self.assertEqual(found["results"], [])
                self.assertEqual(found["missing"], ["us_comma"])
                self.assertIn("Not measured: us_comma.", said)

    def test_the_first_run_isnt_measured_and_the_highest_peak_is_kept(self):
        real, jobs = import_speed.Server.job, []

        def job(server, path):
            took, _, out = real(server, path)
            jobs.append(1)
            return (500.0 if len(jobs) == 1 else took), {1: 9_000_000, 2: 300}.get(len(jobs), 100), out

        with mock.patch.object(import_speed.Server, "job", job):
            code, _, errors, found = self.run_tool(mode="uneven")
        self.assertEqual(code, 0, errors)
        (r,) = found["results"]
        self.assertLess(r["rust"]["read"]["worst"], 9)
        self.assertLess(r["rust"]["job"]["worst"], 5)
        self.assertLess(r["python"]["job"]["worst"], 500)
        self.assertEqual((r["rust"]["peak_kb"], r["python"]["peak_kb"]), (300, 300))

    def test_the_servers_two_answers_must_be_one(self):
        real = import_speed.Server.job

        def job(server, path):
            took, peak, out = real(server, path)
            out["data"]["labs"][0]["name"] += "x"
            return took, peak, out

        with mock.patch.object(import_speed.Server, "job", job):
            code, _, errors, found = self.run_tool()
        self.assertEqual((code, found["results"]), (1, []), errors)
        self.assertIn("two answers", errors)

    def test_the_two_sides_jobs_take_turns(self):
        order, job, rust = [], import_speed.Server.job, import_speed.rust_run

        def python(server, path):
            order.append("0.4.2")
            return job(server, path)

        def other(exe, folder, runs, limits):
            if not runs:
                order.append("Rust")
            return rust(exe, folder, runs, limits)

        with mock.patch.object(import_speed.Server, "job", python), mock.patch.object(import_speed, "rust_run", other):
            code, _, errors, _ = self.run_tool()
        self.assertEqual(code, 0, errors)
        self.assertEqual(order, ["0.4.2", "Rust"] * 3)

    def test_what_is_said_beside_the_data_is_compared_by_type(self):
        alone = {"data": import_speed.data_digest({}), "rest": '{"n": 1}'}
        import_speed.same_as_server(b'{"data": {}, "n": 1}', alone)
        for other in (b"1.0", b"true"):
            with self.subTest(other), self.assertRaisesRegex(import_speed.Failed, "warnings"):
                import_speed.same_as_server(b'{"data": {}, "n": ' + other + b"}", alone)

    def test_a_side_that_wasnt_measured_fails_it(self):
        for mode in ("silent", "fails", "short"):
            with self.subTest(mode):
                code, _, errors, found = self.run_tool(mode=mode)
                self.assertEqual((code, found["results"], found["missing"]), (1, [], ["us_comma"]), errors)
        code, _, errors, found = self.run_tool(exe=os.path.join(self.work, "none"))
        self.assertEqual((code, found), (2, None), errors)

    def test_a_file_left_out_fails_it(self):
        figures = {"read": {}, "job": {}, "peak_kb": 1}
        both = {"name": "us_comma", "python": figures, "rust": figures}
        self.assertEqual(import_speed.incomplete([both], ["us_comma", "5000"]), ["5000"])
        for side in ("python", "rust"):
            self.assertEqual(import_speed.incomplete([{**both, side: {}}], ["us_comma"]), ["us_comma"])
        real = import_speed.file_of

        def file_of(name, *args):
            if name == "5000":
                raise import_speed.Failed("made to fail")
            return real(name, *args)

        with mock.patch.object(import_speed, "file_of", file_of):
            code, said, errors, found = self.run_tool(sizes="us_comma,5000")
        self.assertEqual((code, found["missing"]), (1, ["5000"]), errors)
        self.assertIn("Not measured: 5000.", said)

    def test_a_file_the_server_cant_read_is_lowered(self):
        code, said, errors, found = self.run_tool("--answer-mb", "1", sizes="200000", rows={"200000": 20000})
        self.assertEqual(code, 0, errors)
        (r,) = found["results"]
        self.assertLess(r["rows"], 20000)
        self.assertGreater(r["rows"], 1000)
        self.assertEqual(r["note"], "lowered from 20,000 rows: 0.4.2 stops by answer")
        self.assertIn(r["note"], said)

    def test_the_files_are_the_plans(self):
        self.assertEqual(import_speed.SIZES, ("us_comma", "5000", "200000", "largest-narrow", "largest-wide"))
        self.assertEqual(import_speed.ROWS, {"5000": 5000, "200000": 200000})
        path = os.path.join(self.work, "big.csv")
        import_speed.importer.write_rows(path, "labs", 200000)
        self.assertTrue(9_000_000 < os.path.getsize(path) < 11_000_000, os.path.getsize(path))

    def test_the_workflow_measures_the_published_image_against_the_musl_build(self):
        with open(os.path.join(ROOT, ".github", "workflows", "import-speed.yml"), encoding="utf-8") as f:
            text = f.read()
        with open(os.path.join(ROOT, ".github", "workflows", "recorder.yml"), encoding="utf-8") as f:
            image = next(line.split("#")[0].strip() for line in f if line.strip().startswith("IMAGE: "))
        self.assertIn(image, text)
        for path in ("tools/import_speed.py", "tools/recorder/importer.py", "tools/recorder/in_image.sh",
                     "crates/records/**", "crates/pycompat/**", "crates/Cargo.toml", "crates/Cargo.lock",
                     "crates/rust-toolchain.toml"):
            self.assertEqual(text.count(f'"{path}"'), 2, path)
        self.assertIn("--release --locked -p records --example import --target x86_64-unknown-linux-musl", text)
        self.assertIn('in_image.sh "$IMAGE" "$RECORDINGS/speed" --speed', text)
        self.assertIn("permissions:\n  contents: read\n", text)


class InTheImage(Temp):
    run_script = image.Image.run_script

    def test_the_command(self):
        done, calls = self.run_script(image.IMAGE, self.path("out"), "--speed", "--rust", "/repo/x", "--runs", "3")
        self.assertEqual(done.returncode, 7)
        self.assertEqual(calls, [[
            "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", f"{os.getuid()}:{os.getgid()}",
            "--entrypoint", "python3", "-v", f"{ROOT}:/repo:ro", "-v", f"{os.path.realpath(self.path('out'))}:/out",
            "-v", f"{os.path.realpath(self.path('out.inputs'))}:/out.inputs", image.IMAGE, "-I", "-B",
            "/repo/tools/import_speed.py", "--rust", "/repo/x", "--runs", "3",
            "--code", "/app", "--fixtures", "/repo/tests/fixtures", "--out", "/out"]])


if __name__ == "__main__":
    unittest.main()
