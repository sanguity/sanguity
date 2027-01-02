"""The table passkeys (tools/pycompat_tables/passkeys.py), which holds the Rust server's passkey checks to what the
Python server makes of the same ceremonies. It is checked against values written down here, and must be byte for byte
what the tool writes.

  python3 tests/test_table_passkeys.py
"""
import gzip, json, os, sys, unittest
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "passkeys.tsv.gz")


def committed():
    with gzip.open(TABLE, "rb") as f:
        return f.read()


def rows():
    return {line.split("\t")[0]: line.split("\t")[1:] for line in committed().decode("ascii").splitlines()}


class Passkeys(unittest.TestCase):
    def test_what_is_in_it(self):
        kinds = Counter(r[0] for r in rows().values())
        self.assertEqual(set(kinds), {"site", "none", "options", "make", "alone", "second", "second other", "fresh",
                                      "fresh other"})
        self.assertGreater(kinds["make"], 250)
        self.assertGreater(kinds["second"], 200)

    def test_a_few_written_by_hand(self):
        said = {name: json.loads(r[8]) for name, r in rows().items() if name.endswith(("-make-ok", "-second-ok",
                                                                                      "-alone-unverified",
                                                                                      "-second-count-equal"))}
        for alg in ("es256", "eddsa", "rs256"):
            self.assertEqual(said[f"{alg}-make-ok"]["ok"][2:], [0, ["internal", "hybrid", "internal"]])
            self.assertEqual(said[f"{alg}-second-ok"], {"ok": [6, True]})
            self.assertTrue(said[f"{alg}-alone-unverified"]["no"][1].startswith("Your passkey didn't check"))
        self.assertEqual(said["es256-second-count-equal"]["no"],
                         [401, "The passkey didn't check out (Response sign count of 5 was not greater than current "
                               "count of 5).", None])

    def test_a_refused_statement_has_the_answer_without_it(self):
        row = rows()["es256-make-format-tpm"]
        self.assertIn("no", json.loads(row[8]))
        self.assertEqual(json.loads(row[9])["ok"][1], json.loads(rows()["es256-make-ok"][8])["ok"][1])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("passkeys")
        self.assertTrue(committed() == pycompat_data.data("passkeys"),
                        "run python3 tools/pycompat_data.py passkeys and commit what it writes")


if __name__ == "__main__":
    unittest.main()
