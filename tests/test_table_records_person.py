"""The table records_person (tools/pycompat_tables/records_person.py), which holds the what follows from About this person of
crates/records to server/person.py's. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_person.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_person.tsv")
LINES = 3035

SPECIAL = [   # (function, arguments, what the server gives)
    ('age_on', ['1980-04-30', '2026-04-29'], 45),
    ('age_on', ['1980-04-30', '2026-04-30'], 46),
    ('months', ['2024-01-31', '2024-02-29'], 1),
    ('months', ['2024-01-31', '2024-02-28'], 0),
    ('text', [170.18, 'ftin'], '5 ft 7 in'),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsPerson(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_person")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_person")
        self.assertTrue(committed() == pycompat_data.data("records_person"),
                        "run python3 tools/pycompat_data.py records_person and commit what it writes")


if __name__ == "__main__":
    unittest.main()
