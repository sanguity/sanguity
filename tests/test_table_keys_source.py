"""The table keys_source (tools/pycompat_tables/keys_source.py), which holds the source keys of crates/records to the
server's. It is checked on its own, against values written down here, so a short or wrong file fails even if its maker
is wrong the same way; and it must be byte for byte what the tool writes.

  python3 tests/test_table_keys_source.py
"""
import hashlib, hmac, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "records", "tests", "data", "keys_source.tsv")
LINES = 2431
ROW = '["a", null, 0, 0.0, 5.0, true, ["x", "it\'s"], {"a": 1.5}]'
PAYMENT = '{"d": "2026-01-02", "payee": "Made  Up Pharmacy", "account": "Checking", "memo": "copay\\u001f1", "amount": '


def paid(amount):
    said = "\x1f".join(("2026-01-02", "made up pharmacy", amount, "checking", "copay 1"))
    return "pay:h:" + hashlib.sha256(said.encode()).hexdigest()[:16]


SPECIAL = {   # (function, arguments): what the server gives
    ("hash_a", f'["fhir", {ROW}]'): "fhir:h:ae7d4353332c71ea",
    ("hash_b", f'["carespace", {ROW}]'): "carespace:h:0d33fa3e2aa0b323",
    ("hash_c", f'["ccda", {ROW}]'): "ccda:h:d515ec4f716d8332",
    ("payment_key", f"[{PAYMENT}1.005}}]"): paid("1.00"),
    ("payment_key", f"[{PAYMENT}-0.0}}]"): paid("-0.00"),
    ("payment_key", f"[{PAYMENT}true}}]"): paid("1.00"),
    ("payment_key", f'[{PAYMENT}{"9" * 400}}}]'): paid("too large"),
    ("ccda_id", '["1.2.3", "e1", ""]'): "ccda:1.2.3^e1",
    ("ccda_id", '["1.2.3", "e", "UNK"]'): None,
    ("fhir_id", '["", "Observation", 5]'): "fhir:Observation/5",
    ("fhir_id", '["", "Observation", 5.0]'): "fhir:Observation/5.0",
    ("fhir_number_text", '[2.50]'): "2.50",
    ("fhir_number_text", '[1E2]'): "100",
    ("fhir_number_text", '[-0]'): "0",
    ("fhir_content_id", '["fhir:DocumentReference/a", 1]'): "fhir:DocumentReference/a",
    ("fhir_content_id", '["fhir:DocumentReference/a", 2]'): "fhir:DocumentReference/a#content/2",
    ("claim_keys", '["uhc", [[["x"], "2026-01-01"]], []]'): "!",
    ("claim_key_id", '["uhc", []]'): "!",
    ("document_key", '["6d616465207570"]'):
        "documents:" + hmac.new(hashlib.sha256(b"sanguity document bytes\x00" + bytes(range(32))).digest(), b"made up",
                                hashlib.sha256).hexdigest()[:32],
    ("unique_shared", '[[]]'): [],
    ("is_day_key", '["csv:labday:2026-01-02\\n"]'): True,
    ("named_key", '["ccda:1.2^3", "Made Up Hospital"]'): "ccda:Made Up Hospital|1.2^3",
    ("is_plain_key", '["ccda:1.2^3"]'): True,
    ("fhir_id", '["", "Observation", 0]'): None,
    ("ofx_account", f'["{"z" * 64}", "1", "2"]'): None,
    ("said_source", '[{"ver": {"server": "https://ehr.invalid/fhir#req-1"}}]'): "https://ehr.invalid/fhir",
}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class KeysSource(unittest.TestCase):
    def test_the_committed_table(self):
        rows = [line.split("\t") for line in committed().decode("ascii").splitlines()]
        self.assertEqual(len(rows), LINES)
        found = {(name, args): said if said == "!" else json.loads(said) for name, args, said in rows}
        self.assertEqual(len(found), LINES, "a row twice")
        for row, said in SPECIAL.items():
            with self.subTest(row):
                self.assertIn(row, found)
                self.assertEqual(found[row], said)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("keys_source")
        self.assertTrue(committed() == pycompat_data.data("keys_source"),
                        "keys_source.tsv isn't what `python3 tools/pycompat_data.py keys_source` writes")

    def test_an_expression_that_is_gone_stops_the_table(self):
        pycompat_data.require("keys_source")
        source = pycompat_data.table("keys_source").Source()
        self.assertRaisesRegex(RuntimeError, "no longer has", source, "importers/fhir.py", 'f"fhir:gone:{day}"', day="")


if __name__ == "__main__":
    unittest.main()
