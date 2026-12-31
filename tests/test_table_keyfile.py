"""The table keyfile (tools/pycompat_tables/keyfile.py), which holds crates/vault's key file on disk to
server/crypto.py's. It is checked against values written down here, so a short or wrong file fails even if its maker is
wrong the same way, and it must be byte for byte what the tool writes.

  python3 tests/test_table_keyfile.py
"""
import base64, collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "keyfile.tsv")
LINES = {"load": 1171, "add": 1171, "make": 1}   # a change to what the tool writes changes them

KEY = base64.b64encode(bytes(range(32))).decode()       # made-up keys
NEW = base64.b64encode(bytes(range(64, 96))).decode()
ONE = bytes(range(32)).hex()
HEAD = ("# Sanguity's encryption key. Back this file up somewhere other than the data: without it, the\n"
        "# records, documents and backups can't be read. One key per line; the first one encrypts.\n")


def row(*columns):
    return "\t".join(columns)


BY_HAND = [   # lines every such table has
    row("load", json.dumps(KEY + "\r\n"), ONE),
    row("load", json.dumps(KEY + "=\n"), ONE),               # a "=" too many
    row("load", json.dumps(KEY + " text\n"), ONE),           # text after the key
    row("load", json.dumps(KEY[:10] + " " + KEY[10:] + "\n"), ONE),
    row("load", json.dumps(""), "!"),
    row("load", json.dumps("\xef\xbb\xbf" + KEY + "\n"), "!"),
    row("add", json.dumps("# x\n" + KEY + "\n"), json.dumps("# x\n" + NEW + "\n" + KEY + "\n"),
        bytes(range(64, 96)).hex() + "," + ONE),
    row("make", json.dumps(HEAD + NEW + "\n")),
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeyFile(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(collections.Counter(line.split("\t")[0] for line in lines), LINES)
        self.assertEqual(len(set(lines)), len(lines))
        self.assertEqual([line for line in BY_HAND if line not in lines], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keyfile")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("keyfile"),
                        "run python3 tools/pycompat_data.py keyfile and commit what it writes")


if __name__ == "__main__":
    unittest.main()
