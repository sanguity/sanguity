"""The table number_text (tools/pycompat_tables/number_text.py), which holds crates/pycompat's number functions to
Python's format() and round(). It is checked on its own, against this Python and against values written down here, and
it must be byte for byte what the tool writes.

  python3 tests/test_table_number_text.py
"""
import json, os, re, struct, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

NUMBERS = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "number_text.tsv")
LINES = 5000
SPECIAL = {   # bits: {column: what is written there}
    "8000000000000000": {"g": '"-0"', ".2f": '"-0.00"', 0: "8000000000000000"},
    "3fc0000000000000": {".2f": '"0.12"', 2: "3fbeb851eb851eb8"},   # 0.125: the even one
    "4004000000000000": {".0f": '"2"', ".1g": '"2"', 0: "4000000000000000"},   # 2.5
    "412e847f00000000": {"g": '"1e+06"', ".2f": '"999999.50"'},   # 999999.5
    "3ee4f8b588e368f1": {"g": '"1e-05"', ".2f": '"0.00"'},
    "4049000000000000": {-2: "0000000000000000"},   # round(50.0, -2)
    "7ff0000000000000": {"g": '"inf"', -308: "7ff0000000000000"},
    "7ff8000000000000": {".2f": '"nan"'},
    "7fefffffffffffff": {".6g": '"1.79769e+308"', -308: "!"},
}
CELL = re.compile(r'"[-+0-9.einfa]+"|[0-9a-f]{16}|!')


def problems(data):
    """What is wrong with number_text.tsv's bytes, without asking the tool"""
    import pycompat_tables.number_text as table
    found = []
    if b"\r" in data or not data.endswith(b"\n"):
        found.append("its lines don't each end in a line feed alone")
    lines = data.decode("ascii").splitlines()
    if len(lines) != LINES:
        found.append(f"{len(lines)} lines, not {LINES}")
    rows = {}
    previous = ""
    for number, line in enumerate(lines, 1):
        bits, *cells = line.split("\t")
        if not re.fullmatch("[0-9a-f]{16}", bits) or len(cells) != len(table.COLUMNS) \
                or not all(CELL.fullmatch(cell) for cell in cells):
            found.append(f"line {number} isn't 16 hex digits and {len(table.COLUMNS)} cells")
            continue
        if bits <= previous:
            found.append(f"line {number} is out of order")
        previous = bits
        row = rows[bits] = dict(zip(table.COLUMNS, cells))
        value = struct.unpack(">d", bytes.fromhex(bits))[0]
        if json.loads(row[".2f"]) != "%.2f" % value or json.loads(row["g"]) != "%g" % value:
            found.append(f"line {number}: not what this Python makes of {bits}")
    for bits, cells in SPECIAL.items():
        found += [f"line {bits}, column {column}, isn't {text}" for column, text in cells.items()
                  if rows.get(bits, {}).get(column) != text]
    return found


def committed():
    with open(NUMBERS, "rb") as f:
        return f.read()


class NumberText(unittest.TestCase):
    def test_the_committed_table(self):
        self.assertEqual(problems(committed())[:5], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("number_text")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("number_text"),
                        "run python3 tools/pycompat_data.py number_text and commit what it writes")

    def test_a_damaged_table_fails(self):
        good = committed()
        lines = good.splitlines(keepends=True)
        damaged = {
            "no last line feed": good[:-1],
            "a line short": b"".join(lines[1:]),
            "two lines swapped": b"".join([lines[1], lines[0]] + lines[2:]),
            "a wrong value": good.replace(b'"-0.00"', b'"0.00"'),
        }
        for what, data in damaged.items():
            with self.subTest(what):
                self.assertNotEqual(problems(data), [])


if __name__ == "__main__":
    unittest.main()
