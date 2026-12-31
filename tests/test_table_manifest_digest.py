"""The table manifest_digest (tools/pycompat_tables/manifest_digest.py), which holds crates/store to the digest the server
seals a backup's manifest under: what it writes, every line worked out again here, and that the committed file is byte
for byte what it writes.

  python3 tests/test_table_manifest_digest.py
"""
import hashlib, json, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data


def committed():
    with open(pycompat_data.path("manifest_digest"), "rb") as f:
        return f.read()


def rows():
    return [line.split("\t") for line in committed().decode("ascii").splitlines()]


class ManifestDigest(unittest.TestCase):
    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("manifest_digest")
        self.assertTrue(committed() == pycompat_data.data("manifest_digest"),
                        "run python3 tools/pycompat_data.py manifest_digest and commit what it writes")

    def test_every_line_worked_out_again(self):
        self.assertEqual(len(rows()), 8)
        for number, (manifest, digest) in enumerate(rows(), 1):
            plain = json.loads(manifest)
            plain.pop("seal", None)
            text = json.dumps(plain, sort_keys=True, separators=(",", ":"))
            self.assertEqual(digest, hashlib.sha256(text.encode("ascii")).hexdigest(), number)

    def test_values_written_down(self):
        said = dict(rows())
        # nothing but a seal is nothing
        self.assertEqual(said["{}"], hashlib.sha256(b"{}").hexdigest())
        self.assertEqual(said["{}"], said['{"seal": "x"}'])
        self.assertEqual(len(set(said.values())), 7)


if __name__ == "__main__":
    unittest.main()
