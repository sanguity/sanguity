#!/usr/bin/env python3
"""Off-site backups (#156), slice 1: the sealing core. So far: crypto's existing formats (SGE1, SGS1) with a key of
the caller's own, as off-site copies and the key envelope use, pinned by vectors computed apart from this code; such
keys are never cached, need no key file, and refuse plaintext. Fictional data and fictional keys only.

  python3 tests/test_offsite.py
"""
import os, stat, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-test-")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"))
for d in ("data", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import config, crypto   # noqa: E402
from tests import netguard   # noqa: E402

K = bytes(range(32))   # a fictional data key
KO = bytes.fromhex("0a17288bac00058e83250b6b5e73a66b777470def39a9e1aa1a979c9888871db")   # V2: K's outer key

V7_27 = ("53475331ac8a5c850000000000000000000010e380c0dfb7876bcb0578bc9e5c7c9d1a4fbb61ba451815a1a71fdaffb2b8427b234f23"
         "1838bcb12c3b0767861a50d8ea0c70e8b4c182f6ed0df454")
V7_0 = "53475331ac8a5c85000000000000000000001081f3fc6d6561837b4fd7e8aabc45f13f"
V7_32 = ("53475331ac8a5c850000000000000000000010f8b0b6be90af49fe2d5693be711dbe3a1e1d2e857ec17c97f7740e40ae8e7e440165"
         "1729599f89191f3507c4e09912a69ac522f093bfd3a9f3df9f162d63249f")
V9 = "53474531630dcd2900000000000000000000000054cd82fed345e0c961c7c754740cf7f0b72f3291ea1ceb1ccfd8111b3ac02960a9bc8e"


def zeros(n):
    return bytes(n)


def setUpModule():
    crypto.make_key_file(config.KEY_FILE)
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


class ExplicitKeys(unittest.TestCase):
    """crypto.seal/unseal, StreamWriter and iter_file with key=/keys= of the caller's own."""

    def test_key_ids(self):
        self.assertEqual(crypto.key_id(K).hex(), "630dcd29")
        self.assertEqual(crypto.key_id(KO).hex(), "ac8a5c85")
        self.assertEqual(crypto.key_id(K), crypto._key_id(K))

    def test_sge1_vector(self):
        with mock.patch.object(crypto.secrets, "token_bytes", zeros):
            self.assertEqual(crypto.seal(b"Zq7 fictional field", key=K).hex(), V9)
        self.assertEqual(crypto.unseal(bytes.fromhex(V9), keys={crypto.key_id(K): K}), b"Zq7 fictional field")

    def test_sgs1_vectors(self):
        for pt, want in ((b"Zq7 fictional backup bytes!", V7_27), (b"", V7_0), (b"A" * 32, V7_32)):
            p = os.path.join(TMP, "v7")
            with mock.patch.object(crypto.secrets, "token_bytes", zeros), crypto.StreamWriter(p, chunk=16, key=KO) as w:
                w.write(pt)
            with open(p, "rb") as f:
                self.assertEqual(f.read().hex(), want)
            self.assertEqual(b"".join(crypto.iter_file(p, keys={crypto.key_id(KO): KO})), pt)
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)

    def test_explicit_keys_need_no_key_file(self):
        with mock.patch.object(crypto.keyring, "load", side_effect=AssertionError("keyring read")):
            blob = crypto.seal(b"x", key=K)
            self.assertEqual(crypto.unseal(blob, keys={crypto.key_id(K): K}), b"x")
            p = os.path.join(TMP, "nokeyfile")
            with crypto.StreamWriter(p, chunk=16, key=K) as w:
                w.write(b"y" * 40)
            self.assertEqual(b"".join(crypto.iter_file(p, keys={crypto.key_id(K): K})), b"y" * 40)

    def test_explicit_keys_are_not_cached(self):
        crypto.seal(b"x", key=KO)
        crypto.unseal(crypto.seal(b"x", key=KO), keys={crypto.key_id(KO): KO})
        p = os.path.join(TMP, "nocache")
        with crypto.StreamWriter(p, key=KO) as w:
            w.write(b"x")
        list(crypto.iter_file(p, keys={crypto.key_id(KO): KO}))
        self.assertNotIn(KO, crypto._ciphers)

    def test_keyring_cannot_open_explicit_and_vice_versa(self):
        blob = crypto.seal(b"x", key=KO)
        with self.assertRaises(crypto.KeyError_):
            crypto.unseal(blob)
        with self.assertRaises(crypto.KeyError_):
            crypto.unseal(crypto.seal(b"x"), keys={crypto.key_id(KO): KO})

    def test_plaintext_refused_with_explicit_keys(self):
        p = os.path.join(TMP, "plain")
        with open(p, "wb") as f:
            f.write(b"not sealed")
        with self.assertRaises(crypto.KeyError_):
            list(crypto.iter_file(p, keys={crypto.key_id(K): K}))
        with self.assertRaises(crypto.KeyError_):
            crypto.unseal(b"not sealed", keys={crypto.key_id(K): K})

    def test_key_length(self):
        for bad in (b"", bytes(16), bytes(33)):
            with self.assertRaises(ValueError) as e:
                crypto.seal(b"x", key=bad)
            self.assertNotIn(bad.hex() or "00", str(e.exception))
            with self.assertRaises(ValueError):
                crypto.StreamWriter(os.path.join(TMP, "badkey"), key=bad)
            self.assertFalse(os.path.exists(os.path.join(TMP, "badkey.tmp")))
            with self.assertRaises(ValueError):
                crypto.unseal(crypto.seal(b"x", key=K), keys={crypto.key_id(K): bad})

    def test_default_callers_unchanged(self):
        blob = crypto.seal(b"x")
        self.assertEqual(blob[4:8], crypto.current_key_id())
        self.assertEqual(crypto.unseal(blob), b"x")
        self.assertEqual(crypto.unseal(b"plain before encryption"), b"plain before encryption")
        p = os.path.join(TMP, "default-plain")
        with open(p, "wb") as f:
            f.write(b"plain")
        self.assertEqual(b"".join(crypto.iter_file(p)), b"plain")


if __name__ == "__main__":
    unittest.main(verbosity=2)
