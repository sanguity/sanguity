"""The table keys_names (tools/pycompat_tables/keys_names.py), which holds crates/records' names and units to Python's.
It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_keys_names.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_names.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [[json.loads(part) for part in line.split("\t")] for line in committed().decode("ascii").splitlines()]


class KeysNames(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))
        kinds = {}
        for row in rows():
            kinds.setdefault(row[0], []).append(row[1:])
        self.assertEqual(sorted(kinds), ["f", "s", "t"])
        self.assertEqual({len(row) for row in kinds["s"]}, {8})
        texts = {row[0] for row in kinds["s"]}
        self.assertEqual(len(texts), len(kinds["s"]))
        self.assertGreater(len(texts), 8000)
        # a name of the server's, a unit of a fixture's, and each written another way
        for text in ("Platelet Count", "PLATELET COUNT", "PlateletCount", "10*3/uL", "10*3/\xb5L", "10*3/\u03bcL",
                     "10\xb3/uL", "mg/dL", "Platelet Count\u0301", "Analyte"):
            self.assertIn(text, texts)

    def test_a_few_values_written_by_hand(self):
        pycompat_data.require("keys_names")
        import pycompat_tables.keys_names as table
        self.assertEqual(table.results("\u03b2\u2082-Micro")[1:],
                         ("\u03b2\u2082 micro", "\u03b2\u2082-micro", "\u03b2\u2082-micro", "\u03b2\u2082-micro",
                          "\u03b2\u2082-micro", "\u03b22 micro", "\u03b2\u2082-micro"))
        self.assertEqual(table.results(" 10^3 / \xb5L ")[2:6], ("10^3/ul", "k/ul", "k/ul", "k/ul"))
        self.assertEqual(table.results("Tho/cmm")[2:6], ("tho/cmm", "k/ul", "k/ul", "tho/cmm"))
        self.assertEqual(table.results(" 10*3 / \u03bcL ")[7], "10*3/ul")

    def test_the_pdf_importers_copy_gives_the_same(self):
        """csv_labs' _unit_key writes the table's last column; pdf_labs has its own, and records::keys has one"""
        pycompat_data.require("keys_names")
        from server.importers import pdf_labs
        differ = [row[1] for row in rows() if row[0] == "s" and pdf_labs._unit_key(row[1]) != row[8]]
        self.assertEqual(differ[:5], [])

    def test_the_fixtures_are_read(self):
        pycompat_data.require("keys_names")
        import pycompat_tables.keys_names as table
        found = set(table.from_fixtures())
        for text in ("g/dL", "10*3/uL", "Hemoglobin", "Measured in", "How much"):
            self.assertIn(text, found)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_names")
        self.assertTrue(committed() == pycompat_data.data("keys_names"),
                        "run python3 tools/pycompat_data.py keys_names and commit what it writes")


if __name__ == "__main__":
    unittest.main()
