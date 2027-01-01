"""The table json_files (tools/pycompat_tables/json_files.py), which holds how crates/records reads an upload's JSON to
what the server does. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_json_files.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "json_files.tsv")

SPECIAL = [   # (what, arguments, what the server gives)
    ("words", ["[1, 2, 3 4]"], "Expecting ',' delimiter: line 1 column 10 (char 9)"),
    ("words", ["[" * 101 + "]" * 101], "This is nested more than 100 levels deep, so it wasn't read."),
    ("words", ["[" * 100 + "]" * 100], None),
    ("finite", ['{"a":NaN,"a":1}', "float"], ['{"a": 1}', 1]),
    ("finite", ["1" * 310, "float"], ["null", 1]),
    ("finite", ["1" * 5000, "decimal"], ["null", 1]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class JsonFiles(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        found = {(name, args): json.loads(said) for name, args, said in rows}
        kinds = [name for name, _, _ in rows]
        self.assertEqual({k: kinds.count(k) for k in ("cost", "words", "finite")},
                         {"cost": 200, "words": 479, "finite": 252})
        self.assertGreaterEqual(kinds.count("cost_file"), 92)
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row[0], args=row[1][:40]):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("json_files")
        self.assertTrue(committed() == pycompat_data.data("json_files"),
                        "json_files.tsv isn't what `python3 tools/pycompat_data.py json_files` writes")


if __name__ == "__main__":
    unittest.main()
