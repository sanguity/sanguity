"""The table lab_names (tools/pycompat_tables/lab_names.py), which holds the lab names of
crates/records to the server's. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_lab_names.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "lab_names.tsv")
LINES = 3661

SPECIAL = [   # (function, arguments, what the server gives)
    ('canonical', ['SGPT', '', []], 'ALT'),
    ('canonical', ['ALBUMIN', '', []], 'Albumin'),
    ('canonical', ['Zorb', '99999-9', []], None),
    ('loinc_of', ['ALT', []], '1742-6'),
    ('series', ['Albumin', '', ['Urinalysis'], None, []], 'Albumin (urine)'),
    ('series', ['ALBUMIN', '', [], None, []], 'Albumin'),
    ('specimen_said', ['Glucose', ['Urinalysis', ''], None], 'urine'),
    ('specimen_said', ['Glucose', ['blood gas', 'Urinalysis'], None], ''),
    ('specimen_said', ['Glucose', [], ' ' * 500 + 'urine'], ''),
    ('specimen_said', ['Glucose', [('urine ' + 'a ' * 300)[:501]], None], ''),
    ('panel_words', ['saliva ', ['cortisol']], ['saliva']),
    ('own', ['{"labs": {"Zorb": {"loinc": 0, "aliases": ["ZB"]}}}', 'zb', '0'], ['Zorb', None, 'Zorb']),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class LabNamesTable(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("lab_names")
        self.assertTrue(committed() == pycompat_data.data("lab_names"),
                        "lab_names.tsv isn't what `python3 tools/pycompat_data.py lab_names` writes")


if __name__ == "__main__":
    unittest.main()
