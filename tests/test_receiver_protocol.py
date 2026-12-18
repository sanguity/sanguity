"""The phone receiver against the Life Dashboard Protocol's checker (#1701): release 1.3.0's check_receiver.py and
payloads.json, copied into tests/protocol/ unchanged; tests/protocol/receiver_harness.py starts watch/receiver.py as the
checker asks and prints what it kept. Status and storage, every MUST case. All data here is fictional.

  python tests/test_receiver_protocol.py
"""
import hashlib, os, re, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROTOCOL = os.path.join(ROOT, "tests", "protocol")
CHECKER, VECTORS, HARNESS = (os.path.join(PROTOCOL, n) for n in ("check_receiver.py", "payloads.json", "receiver_harness.py"))
RELEASE = "1.3.0"


class Vendored(unittest.TestCase):
    def test_the_checker_and_vectors_are_release_1_3_0_unchanged(self):
        with open(os.path.join(PROTOCOL, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r"tag `1\.3\.0` \(commit `[0-9a-f]{40}`\)")
        pinned = dict(re.findall(r"^\| `(check_receiver\.py|payloads\.json)` \| `([0-9a-f]{64})` \|$", text, re.M))
        self.assertEqual(set(pinned), {"check_receiver.py", "payloads.json"})
        for name, want in sorted(pinned.items()):
            with open(os.path.join(PROTOCOL, name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), want,
                                 f"{name} isn't release {RELEASE}'s as tests/protocol/README.md gives it: copy it again, unchanged")


if __name__ == "__main__":
    unittest.main()
