"""The table keys_prints (tools/pycompat_tables/keys_prints.py), which holds the prints and export ids of crates/records to the
server's. It is checked on its own, against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_keys_prints.py
"""
import hashlib, json, os, sys, unittest, uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_prints.tsv")
LINES = 1034



def sha(text, digits=64):
    return hashlib.sha256(text.encode()).hexdigest()[:digits]


NS = uuid.UUID("6d1c3f2e-2a5b-5c1f-9a0e-205f4e1b0c3d")
CREATED, WHEN = "2026-01-02T09:30:00+00:00", "2026-01-02T09:30:00-05:00"
SPECIAL = [   # (function, arguments, what the server gives)
    ("family_entry", [{}], "c:" + sha("{}", 16)),
    ("family_entry", [{"key": "a\ud800", "relation": "Mother"}], "a\ufffd"),
    ("export_named", ["appointment", {"t": "2026-01-02", "title": "Made Up"}], "2026-01-02|Made Up"),
    ("export_named", ["record", {}], "None|None|None|None"),
    ("export_named", ["series", {"name": " "}], "Result"),
    ("export_named", ["ecg", {}], "!"),
    ("export_named", ["problem", "x"], "!"),
    ("rules_print", [[]], sha("[]")),
    ("rules_print", [[{"match": "physical therapy", "regex": False, "name": "PT", "minutes": 45}]],
     sha('[["physical therapy",false,"PT",45]]')),
    ("rules_print", [["a"]], "!"),
    ("config_print", [" a "], sha("a", 24)),
    ("cookie_suffix", ["/sanguity"], "-" + sha("/sanguity", 6)),
    ("cookie_suffix", [""], ""),
    ("offsite_target", ["webdav", "https://storage.invalid", "made-up", ""], sha("webdav|https://storage.invalid||")),
    ("export_bundle", [1, CREATED, WHEN], str(uuid.uuid5(NS, f"1|{CREATED}|bundle|{WHEN}"))),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeysPrints(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): said if said == "!" else json.loads(said) for name, args, said in rows}
        self.assertEqual(len(found), LINES, "a row twice")
        for name, args, said in SPECIAL:
            row = (name, json.dumps(args))
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_prints")
        self.assertTrue(committed() == pycompat_data.data("keys_prints"),
                        "keys_prints.tsv isn't what `python3 tools/pycompat_data.py keys_prints` writes")


if __name__ == "__main__":
    unittest.main()
