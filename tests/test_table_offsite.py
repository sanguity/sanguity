"""The table offsite (tools/pycompat_tables/offsite.py), which holds crates/vault's off-site copies, recovery phrase and
key envelope to server/offsite.py. It is checked against values written down here, so a short or wrong file fails even if
its maker is wrong the same way; it holds no recovery word; and it must be byte for byte what the tool writes.

  python3 tests/test_table_offsite.py
"""
import collections, os, re, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "offsite.tsv")
ROWS = {"vector": 17, "outer": 24, "words": 205, "parse": 118, "list": 24, "envelope": 143, "seal": 4, "padded": 3,
        "copy": 38}
# V1 to V11, computed apart from the code (tests/test_offsite.py), V7 by the length of what it seals
VECTORS = {
    "V1": "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865",
    "V2": "0a17288bac00058e83250b6b5e73a66b777470def39a9e1aa1a979c9888871db",
    "V3": "05840faadac20725a4ef8fad845ca46ac3be54db124351100c8cc58a21e13697",
    "V4": "dc4bd6f2f092212ef5ce83705d85d93ff172cd7e49e05993010e8634a260229e",
    "V5": "7023bdcb3afd7348461c06cd81fd38ebfda8fbba904f8e3ea9b543f6545da1f2d5432955613f0fcf62d49705242a9af9e61e85dc0d65"
          "1e40dfcf017b45575887",
    "V6": "499ee1637dd8aff7affea14bacb5d57f75f0e616f737dcac6ea4a32f4e49272b",
    "V7.27": "53475331ac8a5c850000000000000000000010e380c0dfb7876bcb0578bc9e5c7c9d1a4fbb61ba451815a1a71fdaffb2b8427b234f"
             "231838bcb12c3b0767861a50d8ea0c70e8b4c182f6ed0df454",
    "V7.0": "53475331ac8a5c85000000000000000000001081f3fc6d6561837b4fd7e8aabc45f13f",
    "V7.32": "53475331ac8a5c850000000000000000000010f8b0b6be90af49fe2d5693be711dbe3a1e1d2e857ec17c97f7740e40ae8e7e440165"
             "1729599f89191f3507c4e09912a69ac522f093bfd3a9f3df9f162d63249f",
    "V8": "53475331ac8a5c8500000000000000001000001b9e15f8efb78052b6aeaafd2f9541b3fb8da9d1512283ae9707be3790e5dd12fcfbfa"
          "99981a7769bcec78",
    "V8.sha": "ac2f73dfc8a56ce9013c47fa3c5f658d4f575985df48065bda76452c3cf9f55d",
    "V9": "53474531630dcd2900000000000000000000000054cd82fed345e0c961c7c754740cf7f0b72f3291ea1ceb1ccfd8111b3ac02960a9bc"
          "8e",
    "V10": "53474531a09f2727000000000000000000000000eda35135ad9fcab4d746ba42016654d0b48f01fe818fc19890fc50bdc2abfc8f4e99"
           "089ce9d0ef41f060738c6da1edc34dd17517dbb6937a2f6dda511400c3e56f49984c6d37c1658b940b049466c39a4b80d2777e372cbf"
           "4a52df2e7ef7c7190b512f0d2c337dfadc2c177593cfccfe16846a11794675871b3e2ba1786f447400",
    "V10.sha": "bd657773ccb05fa07eb2610ea2d3b192f3d768776107659547e078c3e7632332",
    "V11.1": "0,0,0,0,0,0,0,0,0,0",
    "V11.2": "0,391,3728,6991,3013,2922,4753,3601,1910,2511",
    "V11.3": "3273,5109,431,6685,5116,5135,5715,4535,4924,1407",
}


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


class Offsite(unittest.TestCase):
    def rows(self):
        return [line.split("\t") for line in committed().decode("ascii").splitlines()]

    def test_the_committed_table(self):
        rows = self.rows()
        self.assertEqual(dict(collections.Counter(r[0] for r in rows)), ROWS)
        self.assertEqual({r[1]: r[2] for r in rows if r[0] == "vector"}, VECTORS)
        parse = {r[2].split(" ")[0] for r in rows if r[0] == "parse"}
        self.assertEqual(parse, {"ok", "!count", "!word", "!range"})
        self.assertEqual({r[-1].split(" ")[0] for r in rows if r[0] == "envelope"}, {"ok", "!damaged", "!wrong"})
        self.assertEqual({r[3].split(" ")[0] for r in rows if r[0] == "copy"}, {"ok", "!notsealed", "!nokey", "!damaged"})
        self.assertEqual([r[1:] for r in rows if r[0] == "padded"], [["65535", "ok"], ["65536", "ok"], ["65537", "!damaged"]])

    def test_no_recovery_word_is_in_it(self):
        with open(os.path.join(ROOT, "server", "wordlist", "eff-large.txt"), encoding="ascii") as f:
            words = [line.split("\t")[1] for line in f.read().splitlines()]
        place = {w: i for i, w in enumerate(words)}
        tokens = re.findall(r"[a-z]+(?:-[a-z]+)*", committed().decode("ascii"))
        runs = [t for t in zip(tokens, tokens[1:], tokens[2:])
                if t[0] in place and place.get(t[1]) == place[t[0]] + 1 and place.get(t[2]) == place[t[0]] + 2]
        self.assertEqual(runs, [])

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("offsite")
        self.assertTrue(committed() == pycompat_data.data("offsite"),
                        "run python3 tools/pycompat_data.py offsite and commit what it writes")


if __name__ == "__main__":
    unittest.main()
