"""The table registry (tools/pycompat_tables/registry.py), which holds what crates/records answers for a whole upload
to what the server answers. It is checked against answers written down here, so a short or wrong file fails even if its
maker is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_registry.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "registry.tsv")
LINES = 119


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Registry(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        said = {args: json.loads(said) for name, args, said in rows if name == "read"}
        nothing = json.dumps([{"files": [["a.bin", "x"]]}])
        self.assertEqual(said[nothing], {"said": None, "found": []})
        unknown = json.dumps([{"files": [["a.bin", "x"]], "name": "nothing'such"}])
        self.assertEqual(said[unknown]["refused"], 'There\'s no importer called "nothing\'such".')

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("registry")
        self.assertTrue(committed() == pycompat_data.data("registry"),
                        "registry.tsv isn't what `python3 tools/pycompat_data.py registry` writes")


if __name__ == "__main__":
    unittest.main()
