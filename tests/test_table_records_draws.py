"""The table records_draws (tools/pycompat_tables/records_draws.py), which holds how the Rust moves results and lab
days to another day to server/edits.py and server/drawdates.py. It is checked against values written down here, and
must be byte for byte what the tool writes.

  python3 tests/test_table_records_draws.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "records_draws.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def scenes():
    return [(json.loads(args)[0], json.loads(said)) for _, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines())]


class RecordsDraws(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 3_000_000)
        listed = [e for _, said in scenes() for e in said["data"].get("edits", [])]
        for action in ("date", "result_day"):
            self.assertGreater(sum(e["action"] == action and e["found"] for e in listed), 150, action)
        records = [said["data"] for _, said in scenes()]
        self.assertGreater(sum(any("onDraw" in s for s in d["labs"]) for d in records), 20)
        self.assertGreater(sum(any("rowsFrom" in v for v in d["details"].values()) for d in records), 30)
        # a hidden report's copy goes along with the one dated
        self.assertGreater(sum(sum(len(s.get("pts", [])) for s in said["data"]["labs"]) <
                               sum(len(s.get("pts", [])) for s in scene["data"]["labs"]) for scene, said in scenes()), 5)

    def test_a_few_written_by_hand(self):
        for scene, said in scenes()[:1]:
            dated = [e for e in said["data"]["edits"] if e["action"] == "date"]
            self.assertTrue(dated and dated[0]["found"])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("records_draws")
        self.assertTrue(committed() == pycompat_data.data("records_draws"),
                        "run python3 tools/pycompat_data.py records_draws and commit what it writes")


if __name__ == "__main__":
    unittest.main()
