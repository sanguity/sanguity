"""The table pictures (tools/pycompat_tables/pictures.py), which holds the Rust's walkers of picture files to what 0.4.2
says of each: its kind, its size, which way up it is and what is left without its metadata. It is checked on its own,
against values written down here, and it must be byte for byte what the tool writes.

  python3 tests/test_table_pictures.py
"""
import json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "pictures.tsv")


def rows():
    with open(TABLE, "rb") as f:
        return [(name.decode(), json.loads(given), json.loads(said))
                for name, given, said in (line.split(b"\t") for line in f.read().splitlines())]


class Pictures(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("pictures")
        with open(TABLE, "rb") as f:
            self.assertTrue(f.read() == pycompat_data.data("pictures"),
                            "run python3 tools/pycompat_data.py pictures and commit what it writes")

    def test_every_format_is_measured_and_every_photo_cleared(self):
        said = [(given, said) for name, given, said in rows() if name == "picture"]
        measured = {bytes.fromhex(given["hex"])[:2] for given, s in said if "hex" in given and s["dimensions"]}
        self.assertTrue({b"\xff\xd8", b"\x89P", b"GI", b"BM", b"RI", b"P5", b"II", b"MM"} <= measured)
        self.assertEqual({s["photo_kind"] for _, s in said if isinstance(s["photo_kind"], str)}, {"jpeg", "png", "webp"})
        cleared = [s["strip"] for _, s in said if isinstance(s["strip"], list)]
        self.assertTrue({"location", "camera", "time", "other"} <= {k for _, _, removed in cleared for k in removed})
        for clean, _, _ in cleared:
            if isinstance(clean, str):
                self.assertNotIn(b"made up".hex(), clean)
        self.assertEqual({s["orientation"] for _, s in said}, {1, 2, 3, 4, 5, 6, 7, 8})
        self.assertEqual({name for name, _, _ in rows()}, {"picture", "png", "shown"})
        self.assertLess(os.path.getsize(TABLE), 1024 ** 2)


if __name__ == "__main__":
    unittest.main()
