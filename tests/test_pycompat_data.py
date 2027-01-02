"""tools/pycompat_data.py, which writes the tables that hold the Rust in crates/ to what Python does: it finds each
table's module in tools/pycompat_tables/, writes it where its crate reads it, and refuses one this Python's Unicode
can't write. Each table has a test of its own, tests/test_table_<name>.py.

  python3 tests/test_pycompat_data.py
"""
import contextlib, glob, gzip, io, os, re, subprocess, sys, tempfile, unicodedata, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data
import pycompat_tables

FLOATS = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "float_repr.tsv")


@contextlib.contextmanager
def made_up_table(name="made_up", **says):
    """A table module in a temporary folder, on the package's path for the time being: CRATE and UNICODE as given, its
    lines "a" and "b" """
    with tempfile.TemporaryDirectory() as folder:
        with open(os.path.join(folder, name + ".py"), "w", encoding="utf-8") as f:
            f.write("".join(f"{key} = {value!r}\n" for key, value in {"CRATE": "pycompat", **says}.items()))
            f.write("def lines():\n    return ['a', 'b']\n")
        pycompat_tables.__path__.append(folder)
        try:
            yield name
        finally:
            pycompat_tables.__path__.remove(folder)
            sys.modules.pop("pycompat_tables." + name, None)
            if hasattr(pycompat_tables, name):
                delattr(pycompat_tables, name)


@contextlib.contextmanager
def in_ci(value):
    """SANGUITY_TABLES set to value, or unset for None, then put back"""
    before = os.environ.pop("SANGUITY_TABLES", None)
    try:
        if value is not None:
            os.environ["SANGUITY_TABLES"] = value
        yield
    finally:
        os.environ.pop("SANGUITY_TABLES", None)
        if before is not None:
            os.environ["SANGUITY_TABLES"] = before


def unread_tables(root=ROOT):
    """Every table in root's crates/*/tests/data that no Rust test of its crate reads, as crate/name: a test reads
    one by naming its file in a string, include_str!'s or another, on a line that is no comment"""
    unread = []
    data = os.path.join(root, "crates", "*", "tests", "data")
    for table in glob.glob(os.path.join(data, "*.tsv")) + glob.glob(os.path.join(data, "*.tsv.gz")):
        tests = os.path.dirname(os.path.dirname(table))
        code = []
        for path in glob.glob(os.path.join(tests, "**", "*.rs"), recursive=True):
            with open(path, encoding="utf-8") as f:
                code += [line for line in f if not line.lstrip().startswith("//")]
        named = re.compile(r'"(?:[^"]*/)?' + re.escape(os.path.basename(table)) + '"')
        if not named.search("".join(code)):
            unread.append(f"{os.path.basename(os.path.dirname(tests))}/{os.path.basename(table).split('.')[0]}")
    return sorted(unread)


class Tables(unittest.TestCase):
    def test_a_table_module_is_found_by_its_name(self):
        self.assertIn("float_repr", pycompat_data.names())
        with made_up_table() as name:
            self.assertIn(name, pycompat_data.names())
        self.assertNotIn("made_up", pycompat_data.names())
        with made_up_table("_shared") as name:   # what tables share is no table
            self.assertNotIn(name, pycompat_data.names())

    def test_a_table_goes_to_its_crate(self):
        with made_up_table(CRATE="vault") as name, tempfile.TemporaryDirectory() as root:
            self.assertEqual(pycompat_data.main([name], root=root), 0)
            with open(os.path.join(root, "crates", "vault", "tests", "data", name + ".tsv"), "rb") as f:
                self.assertEqual(f.read(), b"a\nb\n")

    def test_a_gzip_table_is_written_packed_and_the_same_each_time(self):
        with made_up_table(GZIP=True) as name, tempfile.TemporaryDirectory() as root:
            written = os.path.join(root, "crates", "pycompat", "tests", "data", name + ".tsv.gz")
            self.assertEqual(pycompat_data.main([name], root=root), 0)
            with open(written, "rb") as f:
                once = f.read()
            self.assertEqual(gzip.decompress(once), b"a\nb\n")
            self.assertEqual(pycompat_data.main([name], root=root), 0)
            with open(written, "rb") as f:
                self.assertEqual(f.read(), once)

    def test_wrong_unicode_is_refused_and_writes_nothing(self):
        with made_up_table(UNICODE="1.0.0") as name, tempfile.TemporaryDirectory() as root:
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertEqual(pycompat_data.main([name], root=root), 2)
            self.assertIn("1.0.0", said.getvalue())
            self.assertIn(unicodedata.unidata_version, said.getvalue())
            self.assertEqual(os.listdir(root), [])
        with made_up_table(UNICODE=unicodedata.unidata_version) as name, tempfile.TemporaryDirectory() as root:
            self.assertEqual(pycompat_data.main([name], root=root), 0)

    def test_a_skip_is_a_failure_in_ci(self):
        with made_up_table(UNICODE="1.0.0") as name:
            for value in (None, "", "0"):
                with self.subTest(value=value), in_ci(value):
                    self.assertRaises(unittest.SkipTest, pycompat_data.require, name)   # weakened: the skip under test
            with in_ci("1"):
                self.assertRaisesRegex(AssertionError, "1.0.0", pycompat_data.require, name)
        with made_up_table(UNICODE=unicodedata.unidata_version) as name, in_ci("1"):
            pycompat_data.require(name)

    def test_every_table_has_its_test_and_its_file(self):
        names = pycompat_data.names()
        self.assertIn("float_repr", names)
        for name in names:
            with self.subTest(name):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, "tests", f"test_table_{name}.py")))
                self.assertTrue(os.path.isfile(pycompat_data.path(name)))
        crates = os.path.join(ROOT, "crates")
        written = []
        for crate in os.listdir(crates):
            folder = os.path.join(crates, crate, "tests", "data")
            if os.path.isdir(folder):
                written += [f.split(".")[0] for f in os.listdir(folder) if f.endswith((".tsv", ".tsv.gz"))]
        self.assertEqual(sorted(written), names, "a table's file with no maker, or two of one name")


class Read(unittest.TestCase):
    def test_every_table_is_read_by_a_rust_test(self):
        self.assertEqual(unread_tables(), [])

    def test_a_table_no_rust_test_reads_is_found(self):
        with tempfile.TemporaryDirectory() as root:
            def put(path, text):
                path = os.path.join(root, "crates", *path.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            for name in ("held", "named", "unread", "comment", "longer_unread", "elsewhere"):
                put(f"a/tests/data/{name}.tsv", "x\n")
            put("a/tests/one.rs", 'const T: &str = include_str!("data/held.tsv");\n// "data/comment.tsv"\n'
                                  'const U: &str = include_str!("data/a_longer_unread.tsv");\n')
            put("a/tests/two/mod.rs", 'fn t() { read("named.tsv") }\n')
            put("b/tests/one.rs", 'const T: &str = include_str!("data/elsewhere.tsv");\n')
            self.assertEqual(unread_tables(root),
                             ["a/comment", "a/elsewhere", "a/longer_unread", "a/unread"])


class Tool(unittest.TestCase):
    def test_writes_the_named_table_where_the_crate_reads_it(self):
        with tempfile.TemporaryDirectory() as root:
            self.assertEqual(pycompat_data.main(["float_repr"], root=root), 0)
            with open(os.path.join(root, os.path.relpath(FLOATS, ROOT)), "rb") as f:
                self.assertTrue(f.read() == pycompat_data.data("float_repr"))

    def test_refuses_anything_but_one_table_it_has(self):
        for args in ([], ["float"], ["../float_repr"], ["float_repr", "float_repr"]):
            with self.subTest(args=args), tempfile.TemporaryDirectory() as root:
                with contextlib.redirect_stderr(io.StringIO()) as said:
                    self.assertEqual(pycompat_data.main(args, root=root), 2)
                self.assertIn("float_repr", said.getvalue())
                self.assertEqual(os.listdir(root), [])


def ignored(path):
    """Whether .gitignore keeps path out of a commit (--no-index: a committed file is judged by the rules too)"""
    r = subprocess.run(["git", "check-ignore", "--quiet", "--no-index", path], cwd=ROOT)
    assert r.returncode in (0, 1), f"git check-ignore failed: {r.returncode}"
    return r.returncode == 0


class Ignored(unittest.TestCase):
    """.gitignore hides every folder named data, which holds real records: only a crate's tests/data/ is let through"""

    def test_a_crates_test_tables_are_committed(self):
        for path in ("crates/pycompat/tests/data/float_repr.tsv", "crates/other/tests/data/table.tsv",
                     "crates/pycompat/tests/data/table.tsv.gz"):
            self.assertFalse(ignored(path), path)

    def test_folders_of_records_and_what_is_built_stay_ignored(self):
        for path in ("data/x.csv", "dev-data/x.csv", "watch-data/x.json", "records/x.csv", "server/data/x.csv",
                     "tests/data/x.csv", "crates/data/x.csv", "crates/pycompat/data/x.csv",
                     "crates/pycompat/src/data/x.csv", "crates/pycompat/tests/x/data/x.csv",
                     "crates/a/b/tests/data/x.csv", "crates/pycompat/tests/data/data/x.csv",
                     "crates/pycompat/tests/data/dev-data/x.csv", "crates/pycompat/tests/data/records/x.csv",
                     "crates/pycompat/tests/data/x.pdf", "crates/pycompat/tests/data/x.zip",
                     "crates/pycompat/tests/data/x.db", "crates/pycompat/tests/data/settings.json",
                     "crates/pycompat/tests/data/x.gz", "crates/pycompat/tests/data/data/x.tsv.gz",
                     "data/x.tsv.gz", "crates/data/x.tsv.gz",
                     "crates/target/debug/x"):
            self.assertTrue(ignored(path), path)

    def test_the_records_crate_is_committed(self):
        for path in ("crates/records/Cargo.toml", "crates/records/src/lib.rs", "crates/records/tests/x.rs",
                     "crates/vault/tests/data/x.tsv"):
            self.assertFalse(ignored(path), path)
        for path in ("server/records/x.py", "crates/records/data/x.csv", "crates/records/tests/data/x.csv"):
            self.assertTrue(ignored(path), path)

    def test_only_rust_is_let_through_in_a_crates_source_folders_named_like_records(self):
        for name in ("auth", "backups", "raw", "public", "records", "data"):
            for top in ("crates/pycompat/src", "crates/pycompat/tests", "crates/records/src"):
                for folder in (f"{top}/{name}", f"{top}/a/{name}", f"{top}/{name}/b"):
                    self.assertFalse(ignored(folder + "/x.rs"), folder)
                    for file in ("x.csv", "x.json", "x.txt", "x.rs.bak", "x.db"):
                        self.assertTrue(ignored(f"{folder}/{file}"), f"{folder}/{file}")
            for path in (f"server/{name}/x.rs", f"crates/pycompat/{name}/x.rs", f"{name}/x.rs"):
                self.assertTrue(ignored(path), path)
        for path in ("crates/pycompat/src/data/x.tsv", "crates/pycompat/tests/records/x.tsv"):
            self.assertTrue(ignored(path), path)

    def test_recordings_are_committed_as_tables_and_json_alone(self):
        for folder in ("recorded", "recorded/a", "recorded/a/b", "recorded/records", "recorded/data", "recorded/auth"):
            path = "crates/pycompat/tests/data/" + folder
            for file in ("x.tsv", "x.json"):
                self.assertFalse(ignored(f"{path}/{file}"), f"{path}/{file}")
            for file in ("x.csv", "x.txt", "x.rs", "x.db", "x.zip", "x.pdf", "x.json.gz", "x.tsv.bak", ".env"):
                self.assertTrue(ignored(f"{path}/{file}"), f"{path}/{file}")
        for path in ("crates/pycompat/tests/data/other/x.json",
                     "crates/pycompat/data/recorded/x.json", "recorded/data/x.json"):
            self.assertTrue(ignored(path), path)

    def test_only_tables_directly_in_a_crates_test_data_are_let_through(self):
        for name in ("x.csv", "x.json", "x.txt", "sub/x.tsv", "x.tsv/x.csv"):
            path = "crates/pycompat/tests/data/" + name
            self.assertTrue(ignored(path), path)


if __name__ == "__main__":
    unittest.main()
