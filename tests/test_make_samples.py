#!/usr/bin/env python3
"""tools/make_samples.py: the sample imports pack for testers holds every importer fixture's case folder and nothing
else, each zip as its folder is and picked by its importer, a README that names every zip, the same bytes from every
build; and a case folder it doesn't list (or one it lists that's gone) stops the build.

  python tests/test_make_samples.py
"""
import io, os, subprocess, sys, tempfile, unittest, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import make_samples as M              # noqa: E402
from server import importers as reg   # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "importers")
TOOL = os.path.join(ROOT, "tools", "make_samples.py")
PREFIX = M.NAME + "/"


def build(out):
    r = subprocess.run([sys.executable, "-I", TOOL, out], capture_output=True, text=True)
    return r, os.path.join(out, M.NAME + ".zip")


class Pack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="sanguity-samples-")
        r, cls.path = build(os.path.join(cls.tmp.name, "a"))
        assert r.returncode == 0, r.stderr
        with open(cls.path, "rb") as f:
            cls.blob = f.read()
        cls.zip = zipfile.ZipFile(io.BytesIO(cls.blob))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def inner(self, name):
        return zipfile.ZipFile(io.BytesIO(self.zip.read(PREFIX + name + ".zip")))

    def test_every_case_folder_and_nothing_else(self):
        folders = {(n, c) for n in os.listdir(FIX) if os.path.isdir(os.path.join(FIX, n))
                   for c in os.listdir(os.path.join(FIX, n))
                   if os.path.isdir(os.path.join(FIX, n, c)) and not c.startswith(("_", "."))}
        self.assertEqual(sorted((i, c) for i, c, _ in M.CASES), sorted(folders))
        self.assertEqual(self.zip.namelist(), [PREFIX + n + ".zip" for _, _, n in M.CASES] + [PREFIX + "README.md"])
        for name in self.zip.namelist():   # no .expected.json, generate.py or loose PDF beside the cases
            self.assertTrue(name.endswith(".zip") or name == PREFIX + "README.md", name)

    def test_each_zip_is_its_case_folder(self):
        for imp, case, name in M.CASES:
            folder = os.path.join(FIX, imp, case)
            want = {}
            for d, dirs, names in os.walk(folder):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for n in names:
                    with open(os.path.join(d, n), "rb") as f:
                        want[os.path.relpath(os.path.join(d, n), folder).replace(os.sep, "/")] = f.read()
            z = self.inner(name)
            self.assertEqual(z.namelist(), sorted(want), name)
            self.assertEqual({n: z.read(n) for n in z.namelist()}, want, name)
            self.assertFalse([n for n in z.namelist() if n.endswith(".expected.json") or "__pycache__" in n], name)

    def test_the_readme_is_the_tools_and_names_every_zip(self):
        readme = self.zip.read(PREFIX + "README.md").decode("utf-8")
        with open(M.README, encoding="utf-8") as f:
            self.assertEqual(readme, f.read())
        for _, _, name in M.CASES:
            self.assertIn(f"| {name} |", readme)

    def test_two_builds_are_byte_identical(self):
        r, path = build(os.path.join(self.tmp.name, "b"))
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.blob)
        self.assertEqual({i.date_time for i in self.zip.infolist()}, {M.STAMP})

    def test_each_zip_is_picked_by_its_importer(self):
        for imp, case, name in M.CASES:
            with self.subTest(name), tempfile.TemporaryDirectory(prefix="sanguity-sample-") as d:
                self.inner(name).extractall(d)
                hit = reg.match(reg.files_in(d))
                self.assertIsNotNone(hit["importer"], name)
                self.assertEqual(hit["importer"].NAME, imp, name)


class Refuses(unittest.TestCase):
    def test_a_case_folder_left_out_or_gone(self):
        self.assertEqual(M.problems(), [])
        left_out = M.problems(M.CASES[1:])
        self.assertEqual(len(left_out), 1)
        self.assertIn("epic-mychart/willowbrook-export: a case folder that CASES doesn't name", left_out[0])
        gone = M.problems(M.CASES + [("fhir", "no-such-case", "28-fhir-gone")], readme="| 28-fhir-gone |")
        self.assertTrue(any("fhir/no-such-case: in CASES but there's no such case folder" in p for p in gone), gone)
        self.assertTrue(any("01-epic-mychart-export: the README's table has no row" in p for p in gone), gone)

    def test_a_new_fixture_stops_the_build(self):
        with tempfile.TemporaryDirectory(prefix="sanguity-samples-") as d:
            fix = os.path.join(d, "importers")
            for imp, case, _ in M.CASES:
                os.makedirs(os.path.join(fix, imp, case))
            os.makedirs(os.path.join(fix, "fhir", "__pycache__"))   # not a case
            self.assertEqual(M.problems(fixtures=fix), [])
            os.makedirs(os.path.join(fix, "myportal", "minimal"))
            self.assertEqual(M.problems(fixtures=fix),
                             ["myportal/minimal: a case folder that CASES doesn't name (add it, and a row in the README's table)"])

    def test_the_command_exits_1_and_writes_nothing(self):
        with tempfile.TemporaryDirectory(prefix="sanguity-samples-") as d:
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import make_samples as M; "
                    "M.CASES.pop(); sys.exit(M.main(sys.argv[2]))")
            r = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(ROOT, "tools"), d],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stderr)
            # (finance 2, owner OK 2026-12-14) the case the command was run without, whichever is last in CASES
            sys.path.insert(0, os.path.join(ROOT, "tools"))
            import make_samples as M
            self.assertIn(f"{M.CASES[-1][0]}/{M.CASES[-1][1]}: a case folder that CASES doesn't name", r.stderr)
            self.assertEqual(os.listdir(d), [])


if __name__ == "__main__":
    unittest.main()
