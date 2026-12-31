"""The table second_step (tools/pycompat_tables/second_step.py), which holds crates/vault's second sign-in step to
server/twofactor.py: what it writes, the codes of RFC 6238 written down here, and that the committed file is byte for
byte what it writes.

  python3 tests/test_table_second_step.py
"""
import collections, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

ROWS = {"code": 63, "verify": 238, "digit": 680, "space": 29}
RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
RFC_CODES = {59: "287082", 1111111109: "081804", 1234567890: "005924", 2000000000: "279037"}   # RFC 6238, 6 digits


def committed():
    with open(pycompat_data.path("second_step"), "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.split("\t")[0] == kind]


class SecondStep(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("second_step")
        self.assertTrue(committed() == pycompat_data.data("second_step"),
                        "run python3 tools/pycompat_data.py second_step and commit what it writes")

    def test_each_kind_of_line(self):
        found = collections.Counter(line.split("\t")[0] for line in committed().decode("ascii").splitlines())
        self.assertEqual(dict(found), ROWS)

    def test_values_written_down(self):
        codes = {(json.loads(secret), int(step)): code for secret, step, code in rows("code")}
        for when, code in RFC_CODES.items():
            self.assertEqual(codes[RFC, when // 30], code)
        digits = {int(point, 16): int(value) for point, value in rows("digit")}
        self.assertEqual((digits[0x30], digits[0x0669], digits[0xff15]), (0, 9, 5))
        self.assertNotIn(0x00b2, digits)
        self.assertIn(["3000"], rows("space"))
        self.assertNotIn(["200b"], rows("space"))


if __name__ == "__main__":
    unittest.main()
