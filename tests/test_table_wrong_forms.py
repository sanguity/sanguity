"""The table wrong_forms (tools/pycompat_tables/wrong_forms.py): the requests behind the recorder's wrong forms, for the
Rust server's answers to be held to the recorded ones. Each has its answer in tests/fixtures/recorded/http/scenes/ground,
and its lines must be what the tool writes.

  python3 tests/test_table_wrong_forms.py
"""
import gzip, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "wrong_forms.tsv.gz")
RECORDED = os.path.join(ROOT, "tests", "fixtures", "recorded", "http", "scenes", "ground", "table.json")
BY_HAND = [   # lines every such table has
    ["POST /api/login [password missing]", "POST", "/api/login", '"{\\"username\\": \\"a\\"}"'],
    ["GET /api/diagnostic [?errors too-big]", "GET", "/api/diagnostic?errors=2", "-"],
    ["PATCH /api/me/passkeys/{pk} [{pk} text]", "PATCH", "/api/me/passkeys/abc", '"{\\"name\\": \\"a\\"}"'],
]


def committed():
    with gzip.open(TABLE, "rt", encoding="ascii", newline="\n") as f:
        return f.read().splitlines()


class WrongForms(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed()]
        self.assertEqual(len(rows), 3548)
        self.assertEqual([row for row in BY_HAND if row not in rows], [])

    def test_each_has_its_recorded_answer(self):
        with open(RECORDED, encoding="utf-8") as f:
            recorded = [label for label, *_ in json.load(f) if label.endswith("]")]
        self.assertEqual([line.split("\t")[0] for line in committed()], recorded)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("wrong_forms")
        self.assertTrue(committed() == pycompat_data.table("wrong_forms").lines(),
                        "run python3 tools/pycompat_data.py wrong_forms and commit what it writes")


if __name__ == "__main__":
    unittest.main()
