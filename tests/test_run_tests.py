#!/usr/bin/env python3
"""tools/run_tests.py: one command that runs any test file, Python or Rust. Every file named is run, those
after a failure too, and a file it can't run, or no cargo, is never exit 0. A fake cargo in a temporary folder stands in for the
real one, and writes down the arguments and the folder it was started with.

  python3 tests/test_run_tests.py
"""
import json, os, shutil, subprocess, sys, tempfile, threading, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "run_tests.py")

PASSED = "test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s"
FAILED = "test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s"
NONE_RAN = "test result: ok. 0 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out; finished in 0.00s"

# Each writes a line to $RAN. cargo doesn't build the test named in $CARGO_FAILS, with a compiler's words on stderr; else
# it prints $CARGO_SAYS, or that one test passed, and exits $CARGO_EXIT. With $CARGO_WAITS it ends once that file is there.
FAKE_CARGO = f"""#!{sys.executable}
import json, os, sys, time
with open(os.environ["RAN"], "a") as f:
    f.write(json.dumps([sys.argv[0], sys.argv[1:], os.getcwd()]) + "\\n")
if sys.argv[-1] == os.environ.get("CARGO_FAILS"):
    print("error[E0425]: cannot find value `dose` in this scope", file=sys.stderr)
    sys.exit(101)
print("running 1 test")
print(os.environ.get("CARGO_SAYS", {PASSED!r}), flush=True)
waits = os.environ.get("CARGO_WAITS")
end = time.monotonic() + 30
while waits and not os.path.exists(waits):
    if time.monotonic() > end:
        sys.exit("the line above was never shown")
    time.sleep(0.01)
sys.exit(int(os.environ.get("CARGO_EXIT", 0)))
"""
PY_TEST = """import json, os, sys
with open(os.environ["RAN"], "a") as f:
    f.write(json.dumps([sys.executable, sys.argv, os.getcwd()]) + "\\n")
sys.exit({code})
"""

NO_TEST = "ran no test: crates/units/tests/convert.rs"   # proofmark reads this line


class RunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sanguity-run-tests-")
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.repo = os.path.join(self.tmp, "repo")
        self.home = os.path.join(self.tmp, "home")
        self.empty = os.path.join(self.tmp, "empty")
        self.ran_file = os.path.join(self.tmp, "ran")
        for d in (self.repo, self.home, self.empty):
            os.mkdir(d)
        self.cargo = self.fake_cargo(os.path.join(self.tmp, "bin", "cargo"))
        for path in ("crates/units/tests/convert.rs", "crates/units/tests/parse_it.rs", "crates/x/src/a.rs",
                     "crates/x/tests/common/mod.rs", "notes.txt"):
            self.write(os.path.join(self.repo, path), "")
        self.write(os.path.join(self.repo, "tests/test_good.py"), PY_TEST.format(code=0))
        self.write(os.path.join(self.repo, "tests/test_bad.py"), PY_TEST.format(code=1))
        self.write(os.path.join(self.tmp, "x.py"), PY_TEST.format(code=0))   # beside the repository: ../x.py

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def fake_cargo(self, path):
        self.write(path, FAKE_CARGO)
        os.chmod(path, 0o755)
        return path

    def env(self, **env):
        """No cargo but what env gives (CARGO, PATH, or one in HOME)."""
        clean = {k: v for k, v in os.environ.items() if not k.startswith("CARGO")}
        return {**clean, "HOME": self.home, "PATH": self.empty, "RAN": self.ran_file, **env}

    def run_tool(self, *files, **env):
        """The tool run in the made-up repository."""
        return subprocess.run([sys.executable, TOOL, *files], cwd=self.repo, capture_output=True, text=True, timeout=60,
                              env=self.env(**env))

    def ran(self):
        """[program, arguments, folder] of each test started, in order"""
        if not os.path.exists(self.ran_file):
            return []
        with open(self.ran_file, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def cargo_call(self, name, cargo=None):
        return [cargo or self.cargo,
                ["test", "--locked", "--manifest-path", "units/Cargo.toml", "--test", name],
                os.path.join(self.repo, "crates")]

    def python_call(self, path):
        return [sys.executable, [path], self.repo]

    def test_rust_file_becomes_a_cargo_test(self):
        r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran(), [self.cargo_call("convert")])

    def test_every_file_runs_after_a_failure(self):
        r = self.run_tool("tests/test_bad.py", "tests/test_good.py")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.ran(), [self.python_call("tests/test_bad.py"), self.python_call("tests/test_good.py")])
        self.assertIn("failed: tests/test_bad.py", r.stderr)
        self.assertNotIn("failed: tests/test_good.py", r.stderr)

    def test_mixed_files_all_run(self):
        files = ["crates/units/tests/convert.rs", "tests/test_good.py", "crates/units/tests/parse_it.rs"]
        calls = [self.cargo_call("convert"), self.python_call("tests/test_good.py"), self.cargo_call("parse_it")]
        r = self.run_tool(*files, CARGO=self.cargo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran(), calls)
        r = self.run_tool(*files, CARGO=self.cargo, CARGO_FAILS="convert")
        self.assertEqual(r.returncode, 1, "a Rust failure isn't lost to the passes after it")
        self.assertEqual(self.ran(), calls * 2)

    def test_cargo_on_path_and_the_CARGO_variable_first(self):
        on_path = self.fake_cargo(os.path.join(self.tmp, "path", "cargo"))
        self.fake_cargo(os.path.join(self.home, ".cargo", "bin", "cargo"))
        path = os.path.dirname(on_path)
        self.assertEqual(self.run_tool("crates/units/tests/convert.rs", PATH=path).returncode, 0)
        self.assertEqual(self.run_tool("crates/units/tests/convert.rs", PATH=path, CARGO=self.cargo).returncode, 0)
        self.assertEqual(self.ran(), [self.cargo_call("convert", on_path), self.cargo_call("convert")])

    def test_cargo_found_in_home_when_not_on_path(self):
        cargo = self.fake_cargo(os.path.join(self.home, ".cargo", "bin", "cargo"))
        r = self.run_tool("crates/units/tests/convert.rs")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran(), [self.cargo_call("convert", cargo)])

    def test_no_cargo_fails_in_words(self):
        r = self.run_tool("tests/test_good.py", "crates/units/tests/convert.rs")
        self.assertEqual(r.returncode, 2)
        self.assertIn("cargo not found", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.ran(), [], "said before anything runs")
        self.assertEqual(self.run_tool("tests/test_good.py").returncode, 0, "Python files alone need no cargo")

    def test_a_CARGO_that_isnt_there_fails_in_words(self):
        self.fake_cargo(os.path.join(self.home, ".cargo", "bin", "cargo"))
        r = self.run_tool("crates/units/tests/convert.rs", CARGO=os.path.join(self.tmp, "gone"))
        self.assertEqual((r.returncode, self.ran()), (2, []), "not another cargo than the one asked for")
        self.assertIn("cargo not found", r.stderr)

    def test_a_cargo_that_cant_start_is_exit_2_and_the_rest_still_run(self):
        self.write(self.cargo, "#!/no/such/interpreter\n")
        r = self.run_tool("crates/units/tests/convert.rs", "tests/test_bad.py", CARGO=self.cargo)
        self.assertEqual(r.returncode, 2)
        self.assertIn("can't run crates/units/tests/convert.rs", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.ran(), [self.python_call("tests/test_bad.py")])

    def test_unknown_or_missing_file_is_refused(self):
        os.symlink(os.path.join(self.tmp, "x.py"), os.path.join(self.repo, "tests", "test_link.py"))
        self.write(os.path.join(self.repo, "-h.py"), PY_TEST.format(code=0))   # python -h.py would print help, exit 0
        for bad in ("crates/x/src/a.rs", "tests/test_missing.py", "crates/units/tests/missing.rs", "../x.py",
                    os.path.join(self.tmp, "x.py"), "tests/test_link.py", "crates/x/tests/common/mod.rs", "notes.txt",
                    "tests", "-h.py", "", "tests/../tests/test_good.py", "crates/x/../units/tests/convert.rs"):
            with self.subTest(bad):
                r = self.run_tool("tests/test_good.py", bad, "crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(f"can't run {bad}", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(self.ran(), [], "nothing run")

    def test_no_files_is_not_a_pass(self):
        r = self.run_tool()
        self.assertEqual(r.returncode, 2)
        self.assertIn("no test file given", r.stderr)

    def test_a_build_failures_words_reach_the_output(self):
        r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo, CARGO_FAILS="convert")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[E0425]: cannot find value `dose` in this scope", r.stderr)
        self.assertIn("failed: crates/units/tests/convert.rs", r.stderr)
        self.assertIn(NO_TEST, r.stderr.splitlines(), "told from a test that failed")

    def manifest(self, text, package='\n[package]\nname = "units"\n'):
        self.write(os.path.join(self.repo, "crates/units/Cargo.toml"), text + package)

    def test_a_manifest_without_a_package_is_refused(self):
        """cargo would run a test of that name in one of the workspace's members instead"""
        for text in ('[workspace]\nmembers = ["m"]\n', "", 'package = "units"\n'):
            with self.subTest(text):
                self.manifest(text, package="")
                r = self.run_tool("tests/test_good.py", "crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual((r.returncode, self.ran()), (2, []), r.stderr)
                self.assertIn("can't run crates/units/tests/convert.rs: its Cargo.toml has no [package]", r.stderr)

    def test_a_manifest_with_a_workspace_of_its_own_is_refused(self):
        """cargo would run a default member's test of that name instead"""
        for text in ('[workspace]\nmembers = ["m"]\ndefault-members = ["m"]\n', "[workspace]\n"):
            with self.subTest(text):
                self.manifest(text)
                r = self.run_tool("tests/test_good.py", "crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual((r.returncode, self.ran()), (2, []), r.stderr)
                self.assertIn("can't run crates/units/tests/convert.rs: its Cargo.toml has a [workspace]", r.stderr)
        self.manifest("", package='[package]\nname = "units"\nworkspace = ".."\n')   # the one it belongs to: fine
        r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo)
        self.assertEqual((r.returncode, self.ran()), (0, [self.cargo_call("convert")]), r.stderr)

    def test_a_name_the_manifest_gives_to_another_file_is_refused(self):
        for path in ("tests/parse_it.rs", "src/convert.rs", "../x/tests/convert.rs"):
            with self.subTest(path):
                self.manifest(f'[[test]]\nname = "parse_it"\n\n[[test]]\nname = "convert"\npath = "{path}"\n')
                r = self.run_tool("tests/test_good.py", "crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual((r.returncode, self.ran()), (2, []), r.stderr)
                self.assertIn("can't run crates/units/tests/convert.rs", r.stderr)
                self.assertIn(path, r.stderr)

    def test_a_manifest_that_names_the_file_itself_runs(self):
        entries = ['name = "convert"', 'name = "convert"\npath = "tests/convert.rs"',
                   'name = "convert"\npath = "./tests/../tests/convert.rs"', 'name = "other"\npath = "tests/parse_it.rs"']
        for entry in entries:
            with self.subTest(entry):
                self.manifest(f"[[test]]\n{entry}\n")
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ran(), [self.cargo_call("convert")] * len(entries))

    def test_a_manifest_it_cant_read_is_left_to_cargo_but_is_never_a_pass(self):
        """cargo reads newer TOML than Python's tomllib, so it can pass where the entries couldn't be checked"""
        for text in ('test = [{\n name = "convert",\n path = "tests/parse_it.rs",\n}]\n', "[[test]\n"):
            with self.subTest(text):
                self.manifest(text)
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo, CARGO_FAILS="convert")
                self.assertEqual(r.returncode, 1, "cargo's own failure")
                self.assertIn(NO_TEST, r.stderr.splitlines())
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo)
                self.assertEqual(r.returncode, 2)
                self.assertIn("crates/units/Cargo.toml", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.ran(), [self.cargo_call("convert")] * 4)

    def test_odd_test_entries_are_left_to_cargo(self):
        for text in ('test = "convert"', "test = [1]", '[test]\nname = "convert"', '[[test]]\nname = "convert"\npath = 3'):
            with self.subTest(text):
                self.manifest(text)
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo, CARGO_FAILS="convert")
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_a_rust_file_in_which_no_test_ran_fails(self):
        for says in ("", NONE_RAN, NONE_RAN + "\n" + NONE_RAN, "words: " + PASSED, NONE_RAN.replace("ok", "\x1b[32mok\x1b[0m")):
            for code in ("0", "101"):
                with self.subTest(says=says, code=code):
                    r = self.run_tool("crates/units/tests/convert.rs", "tests/test_good.py", CARGO=self.cargo,
                                      CARGO_SAYS=says, CARGO_EXIT=code)
                    self.assertEqual(r.returncode, 1, r.stderr)
                    self.assertIn(NO_TEST, r.stderr.splitlines())
                    self.assertEqual(self.ran()[-1], self.python_call("tests/test_good.py"), "the rest still run")

    def test_a_failing_test_isnt_said_to_have_run_none(self):
        for says in (FAILED, FAILED.replace("FAILED", "\x1b[31mFAILED\x1b[0m")):
            with self.subTest(says):
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo, CARGO_SAYS=says, CARGO_EXIT="101")
                self.assertEqual(r.returncode, 1)
                self.assertIn("failed: crates/units/tests/convert.rs", r.stderr)
                self.assertNotIn("ran no test", r.stderr)

    def test_one_test_run_in_any_result_line_is_enough(self):
        coloured = "\x1b[1mtest result\x1b[0m: \x1b[32mok\x1b[0m. " + PASSED.split("ok. ")[1]
        for says in (NONE_RAN + "\n" + PASSED, PASSED + "\n" + NONE_RAN, coloured):
            with self.subTest(says):
                r = self.run_tool("crates/units/tests/convert.rs", CARGO=self.cargo, CARGO_SAYS=says)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("ran no test", r.stderr)
                self.assertEqual(r.stdout, f"running 1 test\n{says}\n", "all of cargo's output, as it came")

    def test_cargos_lines_are_shown_as_they_come(self):
        go = os.path.join(self.tmp, "go")
        p = subprocess.Popen([sys.executable, TOOL, "crates/units/tests/convert.rs"], cwd=self.repo, text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=self.env(CARGO=self.cargo, CARGO_WAITS=go))
        guard = threading.Timer(60, p.kill)
        guard.start()
        self.addCleanup(guard.cancel)
        with p.stdout:
            self.assertEqual([p.stdout.readline(), p.stdout.readline()], ["running 1 test\n", PASSED + "\n"])
            self.write(go, "")   # cargo ends only now, its lines already read
            self.assertEqual(p.stdout.read(), "")
        self.assertEqual(p.wait(), 0)


def unit_call_filter(*filters):
    return ["test", "--locked", "--manifest-path", "units/Cargo.toml", "--lib", *filters]


def lines(*tests, ended="ok"):
    """cargo's lines for these tests of the library, and its count of them"""
    return "\n".join([f"test {t} ... {ended}" for t in tests] + [PASSED])


class RunUnitTests(unittest.TestCase):
    """crates/<dir>/tests/unit/<name>.rs: a module of the crate's library, named by a file in src/"""
    UNIT = "crates/units/tests/unit/waits.rs"
    NONE = "ran no test: " + UNIT
    write, fake_cargo, env, run_tool, ran = (RunTests.write, RunTests.fake_cargo, RunTests.env, RunTests.run_tool,
                                             RunTests.ran)

    def setUp(self):
        RunTests.setUp(self)
        self.write(os.path.join(self.repo, self.UNIT), "#[test]\nfn it_waits() {}\n\n#[test]\nfn it_ends() {}\n")

    def src(self, **files):
        """The crate's src/, a__b for a/b.rs"""
        for name, text in files.items():
            self.write(os.path.join(self.repo, "crates/units/src", name.replace("__", "/") + ".rs"), text)

    def names(self, value="../tests/unit/waits.rs", mod="wait_tests"):
        return f'fn open() {{}}\n\n#[cfg(test)]\n#[path = "{value}"]\nmod {mod};\n'

    def unit(self, *tests, ended="ok", **env):
        return self.run_tool(self.UNIT, CARGO=self.cargo, CARGO_SAYS=lines(*tests, ended=ended), **env)

    def assert_filtered(self, *filters):
        self.assertEqual(self.ran()[-1], [self.cargo, unit_call_filter(*filters), os.path.join(self.repo, "crates")])

    def test_the_library_runs_narrowed_to_the_files_module(self):
        self.src(lib="mod file;\n", file=self.names())
        r = self.unit("file::wait_tests::it_waits")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_filtered("file::wait_tests::")

    def test_the_module_is_found_from_the_root_and_from_folders(self):
        self.src(lib=self.names())
        self.assertEqual(self.unit("wait_tests::it_waits").returncode, 0)
        self.assert_filtered("wait_tests::")
        self.src(lib="pub mod a;\n", a__mod="pub(crate) mod b;\n",
                 a__b=self.names("../../tests/unit/waits.rs"))
        r = self.unit("a::b::wait_tests::inner::it_waits - should panic")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_filtered("a::b::wait_tests::")

    def test_a_failed_test_of_the_file_is_a_failure_not_a_build_failure(self):
        self.src(lib=self.names())
        r = self.unit("wait_tests::it_waits", ended="FAILED", CARGO_EXIT="101")
        self.assertEqual(r.returncode, 1)
        self.assertIn("failed: " + self.UNIT, r.stderr)
        self.assertNotIn("ran no test", r.stderr)

    def test_a_pass_needs_a_test_of_the_file(self):
        self.src(lib="mod file;\nmod keyfile;\n", file=self.names(), keyfile="")
        for tests, ended in (((), "ok"), (("keyfile::wait_tests::it_waits",), "ok"), (("file::other::it_waits",), "ok"),
                             (("file::wait_tests::it_waits",), "ignored")):
            with self.subTest(tests=tests, ended=ended):
                r = self.unit(*tests, ended=ended)
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertIn(self.NONE, r.stderr.splitlines())

    def test_a_module_that_cant_be_placed_runs_the_whole_library(self):
        indented = "mod outer {\n    " + self.names("../../tests/unit/waits.rs").replace("\n", "\n    ") + "\n}\n"
        cases = {"inside another module": dict(lib=indented),
                 "a file no mod line declares": dict(lib="", loose=self.names()),
                 "a file declared by its path": dict(lib='#[path = "loose.rs"]\nmod other;\n', loose=self.names()),
                 "named twice": dict(lib="mod file;\n" + self.names(), file=self.names())}
        for case, files in cases.items():
            with self.subTest(case):
                shutil.rmtree(os.path.join(self.repo, "crates/units/src"), ignore_errors=True)
                self.src(**files)
                r = self.unit("x::wait_tests::it_ends")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assert_filtered()
                for other in ("x::wait_tests::another", "x::other::it_ends", "it_ends"):
                    r = self.unit(other)
                    self.assertEqual(r.returncode, 1, other)
                    self.assertIn(self.NONE, r.stderr.splitlines())

    def test_a_file_no_src_file_names_is_refused(self):
        cases = ["", "mod waits;\n", "// " + '#[path = "../tests/unit/waits.rs"]\n// mod wait_tests;\n',
                 self.names("../tests/unit/other.rs"), self.names("tests/unit/waits.rs")]
        for text in cases:
            with self.subTest(text):
                self.src(lib=text)
                r = self.run_tool("tests/test_good.py", self.UNIT, CARGO=self.cargo)
                self.assertEqual((r.returncode, self.ran()), (2, []), r.stderr)
                self.assertIn("can't run " + self.UNIT, r.stderr)
                self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
