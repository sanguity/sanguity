"""The table lookups (tools/pycompat_tables/lookups.py), which holds crates/vault's lookups to the hashes the server
stores: what it writes, every row worked out again here from the labels, and that the committed file is byte for byte
what it writes.

  python3 tests/test_table_lookups.py
"""
import collections, hashlib, hmac, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

ROWS = {"pepper": 2, "key": 2, "EditTarget": 56, "CostMark": 56, "SameResult": 16, "LabMap": 60, "UnitChoice": 58,
        "CsvMap": 60, "Look": 60, "source": 56, "document": 18, "uid": 64, "tag": 56, "account": 12, "name": 62}
LABELS = {"EditTarget": b"edit target", "CostMark": b"cost mark", "SameResult": b"same result", "LabMap": b"lab map",
          "UnitChoice": b"unit choice", "CsvMap": b"csv map", "Look": b"look"}


def committed():
    with open(pycompat_data.path("lookups"), "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


def mac(key, data):
    return hmac.new(key, data, hashlib.sha256).hexdigest()


def derived(label, *parts):
    return hashlib.sha256(b"sanguity " + label + b"\x00" + b"".join(parts)).digest()


class Lookups(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("lookups")
        self.assertTrue(committed() == pycompat_data.data("lookups"),
                        "run python3 tools/pycompat_data.py lookups and commit what it writes")

    def test_each_kind_of_line(self):
        found = collections.Counter(row[2] if row[0] == "label" else row[0] for row in rows())
        self.assertEqual(dict(found), ROWS)

    def test_every_line_worked_out_again(self):
        peppers, keys = {}, {}
        for number, (kind, n, *rest) in enumerate(rows(), 1):
            if kind in ("pepper", "key"):
                (peppers if kind == "pepper" else keys)[n] = bytes.fromhex(rest[0])
                continue
            if kind == "name":
                right = mac(derived(b"file names", keys[n]), json.loads(rest[0]).encode())[:32]
                self.assertEqual(rest[1], right, number)
                continue
            pepper = peppers[n]
            source = derived(b"source keys", pepper)
            uids = derived(b"calendar uids", source)
            if kind == "label":
                name, text, said = rest
                right = mac(pepper, b"sanguity " + LABELS[name] + b"\x00" + json.loads(text).encode())[:32]
            elif kind == "source":
                key, said = json.loads(rest[0]), json.loads(rest[1])
                right = mac(source, key.encode())[:32] if key.strip() else ""
            elif kind == "document":
                data = bytes((31 * i + 7) % 251 for i in range(int(rest[0])))
                right, said = mac(derived(b"document bytes", pepper), data)[:32], rest[1]
            elif kind == "uid":
                right, said = mac(uids, json.loads(rest[0]).encode())[:32] + "@sanguity", json.loads(rest[1])
            elif kind == "tag":
                right, said = mac(uids, json.loads(rest[0]).encode())[:16], rest[1]
            else:
                self.assertEqual(kind, "account", number)
                right, said = derived(b"payment accounts", pepper, b"\x00", rest[0].encode()).hex(), rest[1]
            self.assertEqual(said, right, number)

    def test_values_written_down(self):
        table = rows()
        self.assertEqual(table[0], ["pepper", "0", bytes(range(32)).hex()])
        said = {(row[0], row[1], row[2]): row[3:] for row in table if len(row) > 3}
        self.assertEqual(said["source", "0", json.dumps(" ")], [json.dumps("")])
        self.assertEqual(said["source", "0", json.dumps("\x1c\x1d\x1e\x1f")], [json.dumps("")])
        self.assertNotEqual(said["source", "0", json.dumps("\u200b")], [json.dumps("")])
        # two results give one lookup whichever comes first
        same = [row[4] for row in table if row[:3] == ["label", "0", "SameResult"]]
        self.assertEqual(same[0], same[1])
        # an upload's path is casefolded before it names a file
        self.assertIn(json.dumps("7/strasse/i\u0307.csv"), {row[2] for row in table if row[0] == "name"})


if __name__ == "__main__":
    unittest.main()
