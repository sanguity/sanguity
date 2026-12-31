"""The table sealed_stream (tools/pycompat_tables/sealed_stream.py), which holds crates/vault's sealed streams and files
to server/crypto.py's. It is checked against values written down here and streams put together here, apart from
crypto.py, so a short or wrong file fails even if its maker is wrong the same way, and it must be byte for byte what the
tool writes.

  python3 tests/test_table_sealed_stream.py
"""
import collections, hashlib, os, sys, unittest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import pycompat_data

TABLE = os.path.join(ROOT, "crates", "vault", "tests", "data", "sealed_stream.tsv")
LINES = {"key": 2, "stream": 10, "large": 3, "open": 362, "file": 18, "size": 261, "reseal": 21}   # a change to the tool changes them
CURRENT = bytes(range(32))
MIB = 1 << 20


def committed():
    with open(TABLE, "rb") as f:
        return f.read()


def rows(kind):
    return [line.split("\t")[1:] for line in committed().decode("ascii").splitlines() if line.split("\t")[0] == kind]


def by_hand(prefix, plain, chunk):
    """A stream of plain under CURRENT, as the format says it"""
    head = b"SGS1" + hashlib.sha256(CURRENT).digest()[:4] + prefix + chunk.to_bytes(4, "big")
    pieces = [plain[at:at + chunk] for at in range(0, len(plain), chunk)] or [b""]
    return head + b"".join(
        AESGCM(CURRENT).encrypt(prefix + n.to_bytes(4, "big") + bytes([n == len(pieces) - 1]), piece, head)
        for n, piece in enumerate(pieces))


class SealedStream(unittest.TestCase):
    def test_the_committed_table(self):
        data = committed()
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\r", data)
        lines = data.decode("ascii").splitlines()
        self.assertEqual(collections.Counter(line.split("\t")[0] for line in lines), LINES)
        self.assertEqual(rows("key")[0], ["current", CURRENT.hex()])
        streams = [r for r in rows("stream") if r[0] == "current"]
        # 19 of head, the plaintext, and a tag a chunk
        self.assertEqual([(len(r[2]) // 2, len(r[3]) // 2) for r in streams],
                         [(0, 35), (1, 36), (16, 51), (17, 68), (32, 83)])
        for _, chunk, plain, sealed in streams:
            sealed = bytes.fromhex(sealed)
            self.assertEqual(sealed, by_hand(sealed[8:15], bytes.fromhex(plain), int(chunk)))

    def test_the_large_streams(self):
        self.assertEqual([int(r[2]) for r in rows("large")], [MIB - 1, MIB, 2 * MIB + 1])
        for name, chunk, size, prefix, sha in rows("large"):
            self.assertEqual((name, int(chunk)), ("current", MIB))
            sealed = by_hand(bytes.fromhex(prefix), b"\x01" * int(size), MIB)
            self.assertEqual(hashlib.sha256(sealed).hexdigest(), sha)

    def test_how_streams_open(self):
        said = {bytes.fromhex(sealed): (bytes.fromhex(got), how) for sealed, got, how in rows("open")}
        forty = bytes(range(40))
        whole = next(s for s, answer in said.items() if answer == (forty, "ok") and len(s) == 19 + 40 + 48)
        for cut in range(len(whole)):
            self.assertNotEqual(said[whole[:cut]][1], "ok", cut)
        self.assertEqual(said[whole[:-1]], (forty[:32], "!damaged"))
        self.assertEqual(said[whole[:51]], (b"", "!damaged"))        # one chunk left, which doesn't say it is the last
        self.assertEqual(said[b"SGS"], (b"", "!notstream"))
        # no writer makes these, and the app opens them: a chunk size of 0, and above 1 MiB
        sizes = {int.from_bytes(s[15:19], "big") for s, (_, how) in said.items() if how == "ok"}
        self.assertEqual(sizes, {0, 1, 16, 17, MIB, MIB + 1, 0xFFFFFFFF})

    def test_the_sizes(self):
        said = {(int(length), bytes.fromhex(head)[:4], bytes.fromhex(head)[15:19]): int(size)
                for length, head, size in rows("size")}
        sixteen = (16).to_bytes(4, "big")
        self.assertEqual(said[35, b"SGS1", sixteen], 0)
        self.assertEqual(said[107, b"SGS1", sixteen], 40)
        self.assertEqual(said[18, b"SGS1", sixteen[:3]], 18)     # too short a head: its own size
        self.assertEqual(said[1000, b"SGE1", bytes(4)], 964)
        self.assertEqual(said[35, b"SGE1", bytes(4)], 0)
        self.assertEqual(said[1000, b"%PDF", bytes(4)], 1000)

    def test_what_key_rotation_leaves(self):
        current = hashlib.sha256(CURRENT).digest()[:4]
        forms = collections.Counter()
        for before, after, how in rows("reseal"):
            before, after = bytes.fromhex(before), bytes.fromhex(after)
            if how != "ok":
                self.assertEqual(after, before)
                continue
            # a stream stays a stream, everything else is sealed whole
            self.assertEqual(after[:4], b"SGS1" if before[:4] == b"SGS1" else b"SGE1")
            self.assertEqual(after[4:8], current)
            forms[before[:4] if before[:4] in (b"SGS1", b"SGE1") else b"plain"] += 1
        self.assertEqual(forms, {b"SGS1": 3, b"SGE1": 3, b"plain": 7})

    def test_the_committed_table_is_what_the_tool_writes(self):
        pycompat_data.require("sealed_stream")
        # assertTrue: a diff of two files this size says nothing a reader can use
        self.assertTrue(committed() == pycompat_data.data("sealed_stream"),
                        "run python3 tools/pycompat_data.py sealed_stream and commit what it writes")


if __name__ == "__main__":
    unittest.main()
