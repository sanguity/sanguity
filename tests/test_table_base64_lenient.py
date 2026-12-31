"""The table base64_lenient (tools/pycompat_tables/base64_lenient.py), which holds crates/vault's base64 and base32 to
Python's. It is checked against values written down here, so a short or wrong file fails even if its maker is wrong the
same way, and it must be byte for byte what the tool writes.

  python3 tests/test_table_base64_lenient.py
"""
import collections, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "base64_lenient.tsv")
LINES = {"b64": 2815, "b32": 620, "enc": 122}   # a change to what the tool writes changes them
BY_HAND = [   # lines every such table has
    'b64\t""\t\t',
    'b64\t"ABCD"\t001083\t001083',
    'b64\t"QQ==QUJD"\t41\t!',        # stops at complete padding
    'b64\t"QUJD=QUJD"\t414243414243\t!',   # padding where none can be is passed over
    'b64\t"QU= ="\t41\t!',
    'b64\t"QU="\t!\t!',
    'b64\t"===="\t\t!',
    'b32\t"MZXW6==="\t666f6f',
    'b32\t"mzxw6ytb"\t!',
    'enc\tfbefbefbefbe\t++++++++\t--------\t7PX3567PXY======',
]


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Base64Lenient(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(collections.Counter(line.split("\t")[0] for line in lines), LINES)
        self.assertEqual(len(set(lines)), len(lines))
        self.assertEqual([line for line in BY_HAND if line not in lines], [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("base64_lenient")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("base64_lenient"),
                        "run python3 tools/pycompat_data.py base64_lenient and commit what it writes")


if __name__ == "__main__":
    unittest.main()
