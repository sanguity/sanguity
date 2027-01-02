"""The table server_settings (tools/pycompat_tables/server_settings.py), which holds the Rust server's settings to the
Python server's. It is checked against values written down here, and must be byte for byte what the tool writes.

  python3 tests/test_table_server_settings.py
"""
import itertools, json, os, ssl, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "server", "tests", "data", "server_settings.tsv")


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.startswith(kind + "\t")]


class ServerSettings(unittest.TestCase):
    def test_every_setting_and_enough_values(self):
        names = [r[0] for r in rows("d")]
        self.assertEqual((len(names), names[0], names[-1]), (35, "UPLOAD_MAX_FILE_MB", "SHARING_TRUSTED_PROXIES"))
        self.assertEqual([r[0] for r in rows("d") if r[2] == "1"],
                         ["TZ", "SLOT_GRACE_DAYS", "RECEIVER_TRUSTED_PROXIES", "RESTORE_KEEP_DAYS"])
        for kind in ("c", "e"):
            self.assertEqual({r[0] for r in rows(kind)}, set(names), kind)
        refused = [r for r in rows("c") if r[2] == "-"]
        self.assertGreaterEqual(len(refused), 400)
        self.assertTrue(all((r[2] == "-") != (r[3] == "-") for r in rows("c")))

    def test_the_python_takes_every_pair_the_rust_takes(self):
        keys = {r[0]: json.loads(r[1]) for r in rows("k")}
        pairs = rows("p")
        self.assertGreaterEqual(len(pairs), 120)
        with tempfile.TemporaryDirectory() as folder:
            cert, key = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
            for shape, name, cert_text, key_text, outcome in pairs:
                if outcome != "taken":
                    continue
                for path, text in ((cert, json.loads(cert_text)), (key, json.loads(key_text) or keys[name])):
                    with open(path, "w", encoding="utf-8", newline="") as f:
                        f.write(text)
                with self.subTest(shape=shape, key=name):
                    ssl.create_default_context(ssl.Purpose.CLIENT_AUTH).load_cert_chain(cert, key)

    def test_a_few_written_by_hand(self):
        checked = {(r[0], r[1]): r[2:] for r in rows("c")}
        self.assertEqual(checked[("HASH_PARALLEL", "8")], ["8", "-"])
        self.assertEqual(checked[("HASH_PARALLEL", "9")],
                         ["-", '"Password checks at once must be a whole number from 1 to 8."'])
        self.assertEqual(checked[("FORWARDED_ALLOW_IPS", '"0.0.0.0/0"')], ['"*"', "-"])
        self.assertEqual(checked[("SHARING_ADDRESS", '" HTTPS://Share.Example.Test/ "')], ['"https://share.example.test"', "-"])
        taken = {(r[0], r[1]): r[2:] for r in rows("e")}
        self.assertEqual(taken[("SHARING_PORT", '"80"')],
                         ["null", "\"not taken: '80' isn't a value it takes, so it's empty (its default)\""])
        self.assertIn(['{"URL_BASE":"/sanguity","HASH_PARALLEL":4}', "null", r'"{\n \"URL_BASE\": \"/sanguity\"\n}\n"'], rows("f"))
        # New York's clocks by its rule, 2026-11-01 06:00 UTC: back from -4 to -5 hours
        rule = '"EST5EDT,M3.2.0,M11.1.0"'
        self.assertIn([rule, "1793512799", "-14400", "EDT"], rows("z"))
        self.assertIn([rule, "1793512800", "-18000", "EST"], rows("z"))

    def test_the_page_isnt_told_of_connected_sources(self):
        for doc, told in rows("s"):
            sections = {r["section"] for r in json.loads(told)["settings"]}
            self.assertFalse(sections & {"sec-sync", "directory"}, doc)

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("server_settings")
        was, now = committed(), pycompat_data.data("server_settings")
        other = [(a[:300], b[:300]) for a, b in itertools.zip_longest(was.splitlines(), now.splitlines(), fillvalue=b"") if a != b]
        self.assertTrue(was == now, f"run python3 tools/pycompat_data.py server_settings and commit what it writes: {other[:3]}")


if __name__ == "__main__":
    unittest.main()
