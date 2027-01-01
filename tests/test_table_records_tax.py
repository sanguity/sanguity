"""The table records_tax (tools/pycompat_tables/records_tax.py), which holds appeals, insurance cards and the tax-year report of
crates/records to server/appeals.py, server/insurance.py and server/taxreport.py. It is checked against values written down here, so a short or wrong file fails even
if its maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_records_tax.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_tax.tsv")
LINES = 716

SPECIAL = [   # (function, arguments, what the server gives)
    ('due', [{'rule': 'other', 'level': 'external', 'status': 'sent', 'denied': 'soon', 'filed': '2026-03-02', 'decided': '2026-01-31', 'outcome': '', 'care': '', 'days': {'file': 1, 'decide': 30}, 'claim': 'gone', 'prev': 2}], [{'what': 'decide', 'day': '2026-04-01', 'lead': 'Decision due by', 'why': '30 days from when you sent it: your own days'}, None]),
    ('due', [{'rule': 'other', 'level': 'provider', 'status': 'decided', 'denied': '2028-02-29', 'filed': '2026-08-31', 'decided': '2027-12-31', 'outcome': 'upheld', 'care': 'urgent', 'days': {'file': 1, 'decide': 4000000}, 'of': 'bill', 'bill': 1}], [{'what': 'next', 'day': '2028-01-01', 'lead': 'Ask for an independent dispute review by', 'why': '1 days from the decision: your own days'}, 'independent']),
    ('due', [{'rule': 'partd', 'level': 'court', 'status': 'drafting', 'denied': '2026-10-31', 'filed': '2026-08-31', 'decided': '2026-01-31', 'outcome': 'partly', 'care': '', 'claim': None}], [{'what': 'file', 'day': '2027-01-04', 'lead': 'File by', 'why': '60 days after you got the decision, taken as 5 days after its date: the Medicare drug plan rule you picked'}, None]),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class RecordsTax(unittest.TestCase):
    def test_the_committed_table(self):
        pycompat_data.require("records_tax")
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): json.loads(said) for name, args, said in rows}
        for name, args, said in SPECIAL:
            self.assertEqual(found[name, json.dumps(args)], said, (name, args))

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_tax")
        self.assertTrue(committed() == pycompat_data.data("records_tax"),
                        "run python3 tools/pycompat_data.py records_tax and commit what it writes")


if __name__ == "__main__":
    unittest.main()
