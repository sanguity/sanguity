"""The table decimals (tools/pycompat_tables/decimals.py), which the Rust's pycompat is held to. It is checked against values
written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_decimals.py
"""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "pycompat", "tests", "data", "decimals.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class Decimals(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertNotIn(b"\r", data)
        self.assertTrue(data.endswith(b"\n"))

    def test_a_few_written_by_hand(self):
        written = rows()
        self.assertEqual(len(written), 5000)
        self.assertEqual({r[0] for r in written},
                         {"add", "sub", "mul", "div", "cmp", "plus", "plain", "even", "up", "float", "repr", "exact",
                          "pow10"})
        tens = {r[1]: r[2] for r in written if r[0] == "pow10"}
        self.assertTrue(all(result == ("1" + "0" * int(n) if int(n) >= 0 else "0." + "0" * (-int(n) - 1) + "1")
                            for n, result in tens.items()))

    def test_the_committed_table_is_what_the_tool_writes(self):
        self.assertTrue(committed() == pycompat_data.data("decimals"),
                        "run python3 tools/pycompat_data.py decimals and commit what it writes")


if __name__ == "__main__":
    unittest.main()
