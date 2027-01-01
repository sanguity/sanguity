"""The table records_edits (tools/pycompat_tables/records_edits.py), which holds the Rust's applying of corrections to
server/edits.py. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_records_edits.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_edits.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def scenes():
    return [(json.loads(args)[0], json.loads(said)) for _, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines())]


class RecordsEdits(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 2_600_000)
        listed = [e for _, said in scenes() for e in said["data"].get("edits", [])]
        for action in ("hide", "rename", "date", "not_stay", "kind", "merge", "kind_rule"):
            self.assertGreater(sum(e["action"] == action and e["found"] for e in listed), 20, action)
        self.assertGreater(sum(bool(said["unlisted"]) for _, said in scenes()), 40)
        self.assertGreater(sum(bool(said["files"]) for _, said in scenes()), 20)
        self.assertGreater(sum(scene["phone"] for scene, _ in scenes()), 20)

    def test_a_few_written_by_hand(self):
        scene, said = scenes()[0]
        # two lab events of one key: the correction that holds the ALT hides that one alone
        self.assertEqual([e["ids"] for e in said["data"]["edits"]], [[1], [2]])
        self.assertEqual([e["id"] for e in said["data"]["events"]], [2])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_edits")
        self.assertTrue(committed() == pycompat_data.data("records_edits"),
                        "run python3 tools/pycompat_data.py records_edits and commit what it writes")


if __name__ == "__main__":
    unittest.main()
