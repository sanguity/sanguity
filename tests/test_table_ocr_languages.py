"""The table ocr_languages (tools/pycompat_tables/ocr_languages.py), which holds the Rust server's check of a language
file to 0.4.2's. It is checked on its own, against values written down here, and it must be byte for byte what the tool
writes.

  python3 tests/test_table_ocr_languages.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "ocr_languages.tsv")


def rows(kind):
    with open(TABLE, encoding="ascii") as f:
        cells = [line.rstrip("\n").split("\t") for line in f]
    return [(json.loads(given), json.loads(said)) for name, given, said in cells if name == kind]


class OcrLanguages(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("ocr_languages")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("ocr_languages"),
                            "run python3 tools/pycompat_data.py ocr_languages and commit what it writes")

    def test_names(self):
        found = dict(rows("name"))
        self.assertEqual(found["chi_sim.traineddata"], ["chi_sim", None])
        self.assertEqual([code for name, (code, _) in found.items() if name.startswith("aa") and code], ["aaa", "a" * 16])
        self.assertEqual(found["eng.traineddata"], [None, "English is built in already."])
        self.assertIsNone(found["deu.traineddata\n"][0])
        self.assertEqual(len(rows("names")[0][1]), 81)

    def test_files_of_each_kind(self):
        found = rows("file")
        self.assertEqual({(s["shape"], s["kept"]) for _, s in found}, {(True, True), (True, False), (False, False)})
        cut = [(given, s["clean"]) for given, s in found if s["shape"] and s["clean"] != given]
        self.assertGreater(len(cut), 40)
        for given, clean in cut:
            self.assertNotIn(b"debug_file", bytes.fromhex(clean))
            self.assertNotIn(b"/", bytes.fromhex(clean).split(b"made up")[0][196:])
        self.assertTrue(any(b"debug_file" in bytes.fromhex(given) for given, _ in cut))

    def test_refusals(self):
        self.assertEqual([given for given, _ in rows("refused")], ["too big", "not one", "no tesseract", "unusable"])


if __name__ == "__main__":
    unittest.main()
