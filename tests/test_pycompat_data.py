"""tools/pycompat_data.py and the tables it writes, which hold the Rust in crates/pycompat to what Python does. A table
is checked on its own, against this Python and against values written down here, so a short, shuffled or wrong file
fails even if the tool is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_pycompat_data.py
"""
import contextlib, io, os, re, struct, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

FLOATS = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "float_repr.tsv")
LINES = 6042   # of float_repr.tsv: a change to what the tool writes changes it
SPECIAL = {   # bits: repr
    "0000000000000000": "0.0",
    "8000000000000000": "-0.0",
    "0000000000000001": "5e-324",
    "3ee4f8b588e368f1": "1e-05",
    "3f1a36e2eb1c432d": "0.0001",
    "3fb999999999999a": "0.1",
    "4341c37937e07fff": "9999999999999998.0",
    "4341c37937e08000": "1e+16",
    "4480f0cf064dd592": "1e+22",
    "54b249ad2594c37d": "1e+100",
    "7fefffffffffffff": "1.7976931348623157e+308",
    "7ff0000000000000": "inf",
    "7ff8000000000000": "nan",
    "fff0000000000000": "-inf",
    # halfway between two shortest decimals: Python takes the even last digit
    "3e60000000000000": "2.9802322387695312e-08",   # 2**-25
    "4310000000000001": "1125899906842624.2",
    "431f55835aeb96a5": "2204936733124009.2",
    "42d4591a948975a8": "89491722347990.62",
    "0060000000000000": "7.120236347223045e-307",   # 2**-1017
    "000fffffffffffff": "2.225073858507201e-308",   # the largest subnormal
    "0010000000000000": "2.2250738585072014e-308",   # the smallest normal
    "fff8000000000000": "nan",
    "7ff80000deadbeef": "nan",   # with a payload
}


def problems(data):
    """What is wrong with float_repr.tsv's bytes, without asking the tool"""
    found = []
    if b"\r" in data or not data.endswith(b"\n"):
        found.append("its lines don't each end in a line feed alone")
    lines = data.decode("ascii").splitlines()
    if len(lines) != LINES:
        found.append(f"{len(lines)} lines, not {LINES}")
    rows = {}
    previous = ""
    for number, line in enumerate(lines, 1):
        row = re.fullmatch(r"([0-9a-f]{16})\t([^\t]+)", line)
        if not row:
            found.append(f"line {number} isn't 16 hex digits, a tab and a repr")
            continue
        bits, text = row.groups()
        if bits <= previous:
            found.append(f"line {number} is out of order")
        previous = bits
        rows[bits] = text
        right = repr(struct.unpack(">d", bytes.fromhex(bits))[0])
        if text != right:
            found.append(f"line {number}: {text} is written for {bits}, whose repr is {right}")
    found += [f"no line {bits} {text}" for bits, text in SPECIAL.items() if rows.get(bits) != text]
    return found


def committed():
    with open(FLOATS, "rb") as f:
        return f.read()


class FloatRepr(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertGreater(LINES, 2000)
        self.assertEqual(problems(committed())[:5], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("float_repr"),
                        "run python3 tools/pycompat_data.py float_repr and commit what it writes")

    def test_a_damaged_table_fails(self):
        """Each damage is one that a single check of problems() sees, so none of the checks can go unnoticed"""
        good = committed()
        lines = good.splitlines(keepends=True)

        def with_lines(at, *new, drop=1):
            return b"".join(lines[:at] + list(new) + lines[at + drop:])

        at = 1000   # an ordinary line: neither it nor its neighbours are special
        for line in lines[at - 1:at + 2]:
            self.assertNotIn(line[:16].decode(), SPECIAL)
        bits, text = lines[at].split(b"\t")
        special = lines.index(b"431f55835aeb96a5\t2204936733124009.2\n")
        damaged = {   # what: (the file, what each thing problems() says of it has in it)
            "no last line feed": (good[:-1], "line feed"),
            "Windows line ends": (good.replace(b"\n", b"\r\n"), "line feed"),
            "a line short": (with_lines(at), "lines, not"),
            "a space for the tab": (with_lines(at, bits + b" " + text), "isn't 16 hex digits"),
            "two lines swapped": (with_lines(at, lines[at + 1], lines[at], drop=2), "out of order"),
            "a line twice for another": (with_lines(at + 1, lines[at]), "out of order"),
            "a wrong value": (with_lines(at, bits + b"\t1" + text), "whose repr is"),
            # the next float up in its place: as many lines, in order, each right
            "a special value gone": (with_lines(special, b"431f55835aeb96a6\t2204936733124009.5\n"), "no line "),
        }
        for what, (data, said) in damaged.items():
            with self.subTest(what):
                found = problems(data)
                self.assertNotEqual(found, [])
                self.assertEqual([p for p in found if said not in p], [])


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
        for path in ("crates/pycompat/tests/data/float_repr.tsv", "crates/other/tests/data/table.tsv"):
            self.assertFalse(ignored(path), path)

    def test_folders_of_records_and_what_is_built_stay_ignored(self):
        for path in ("data/x.csv", "dev-data/x.csv", "watch-data/x.json", "records/x.csv", "server/data/x.csv",
                     "tests/data/x.csv", "crates/data/x.csv", "crates/pycompat/data/x.csv",
                     "crates/pycompat/src/data/x.csv", "crates/pycompat/tests/x/data/x.csv",
                     "crates/a/b/tests/data/x.csv", "crates/pycompat/tests/data/data/x.csv",
                     "crates/pycompat/tests/data/dev-data/x.csv", "crates/pycompat/tests/data/records/x.csv",
                     "crates/pycompat/tests/data/x.pdf", "crates/pycompat/tests/data/x.zip",
                     "crates/pycompat/tests/data/x.db", "crates/pycompat/tests/data/settings.json",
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

    def test_only_tables_directly_in_a_crates_test_data_are_let_through(self):
        for name in ("x.csv", "x.json", "x.txt", "sub/x.tsv", "x.tsv/x.csv"):
            path = "crates/pycompat/tests/data/" + name
            self.assertTrue(ignored(path), path)


if __name__ == "__main__":
    unittest.main()
