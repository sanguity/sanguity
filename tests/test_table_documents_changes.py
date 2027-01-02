"""The table documents_changes (tools/pycompat_tables/documents_changes.py), which holds what the Rust makes of a
document's catalogue entry, its undo, a zip's names and an export's documents loaded back to server/doccat.py. It is
checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_documents_changes.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "actions", "tests", "data", "documents_changes.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(name):
    return [(json.loads(args), json.loads(said)) for first, args, said in
            (line.split("\t") for line in committed().decode("ascii").splitlines()) if first == name]


class DocumentsChanges(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        self.assertLess(len(data), 700_000)
        for name in ("change", "bulk", "undone", "names", "parts", "back"):
            self.assertGreater(len(rows(name)), 75, name)

    def test_what_a_few_of_its_lines_say(self):
        refused = {said[1] for _, said in rows("change") if isinstance(said, list)}
        self.assertIn("A note is at most 2,000 characters.", refused)
        self.assertIn("That tag isn't one of this profile's.", refused)
        for (was, _, _), (now, _) in rows("bulk"):
            self.assertTrue(now["filed"])
            if was.get("kind") == "key":   # a key document keeps its Kind
                self.assertEqual((now["kind"], now["keyKind"]), ("key", was["keyKind"]))
        self.assertTrue(any(said is None for _, said in rows("undone")))
        self.assertTrue(any(said is not None for _, said in rows("undone")))
        for _, said in rows("names"):
            self.assertEqual(len({name.casefold() for name in said}), len(said))
        for _, said in rows("parts"):
            self.assertFalse([part for part in said if ".." in part.split("/") or part.startswith("/")])

    def test_what_a_load_counts_and_refuses(self):
        loaded = [said for _, said in rows("back") if said[0] != "no"]
        words = {said[1] for _, said in rows("back") if said[0] == "no"}
        self.assertTrue(any(said[0]["docLinks_dropped"] for said in loaded))
        self.assertTrue(any(said[0]["here"] for said in loaded))
        self.assertIn("A profile has at most 200 tags.", words)
        self.assertIn("A document links to at most 200 records.", words)
        self.assertIn("At most 100 key documents.", words)
        self.assertIn("The export has 201 document tags, and a profile keeps at most 200 document tags. "
                      "Remove some in the profile it came from, then export it again.", words)

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("documents_changes"),
                        "run python3 tools/pycompat_data.py documents_changes and commit what it writes")


if __name__ == "__main__":
    unittest.main()
