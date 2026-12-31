"""The table keys_marks (tools/pycompat_tables/keys_marks.py), which holds the marks of crates/records to the
server's. It is checked on its own, against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_keys_marks.py
"""
import hashlib, hmac, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_marks.tsv")
LINES = 969



def mac(label, text):
    said = b"sanguity " + label + b"\0" + text.encode()
    return hmac.new(bytes(range(32)), said, hashlib.sha256).hexdigest()[:32]


POINT = {"name": "Made Up", "unit": "mg/dL"}
SPECIAL = [   # (function, arguments, what the server gives)
    ("edit_target", ["fhir:Observation/1"], mac(b"edit target", "fhir:Observation/1")),
    ("cost_mark", ["a\x1fb"], mac(b"cost mark", "a\x1fb")),
    ("point_key", [POINT, ["2026-01-02", 5]], "pt\x1fn:made up\x1fmg/dl\x1f2026-01-02\x1f5"),
    ("point_key", [POINT, ["2026-01-02", 5.0]], "pt\x1fn:made up\x1fmg/dl\x1f2026-01-02\x1f5.0"),
    ("point_key", [{}, []], "!"),
    ("shown", [["t", 5.0, 0, 9, "", ""]], "5.0"),
    ("rows_held", [{"rows": [["Stra\xdfe"]]}], ["test:strasse"]),
    ("csv_map", [["Date", "Result %", "Result #"]], mac(b"csv map", "date\x1fresult\x1fresult")),
    ("look", ["date", ["fhir:Condition/1"]], mac(b"look", "date\x1efhir:Condition/1")),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeysMarks(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): said if said == "!" else json.loads(said) for name, args, said in rows}
        self.assertEqual(len(found), LINES, "a row twice")
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_marks")
        self.assertTrue(committed() == pycompat_data.data("keys_marks"),
                        "keys_marks.tsv isn't what `python3 tools/pycompat_data.py keys_marks` writes")


if __name__ == "__main__":
    unittest.main()
