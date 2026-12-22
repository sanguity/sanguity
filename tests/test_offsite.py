#!/usr/bin/env python3
"""Off-site backups (#156), slices 1 and 2: the sealing core. So far: crypto's existing formats (SGE1, SGS1) with a
key of the caller's own, as off-site copies and the key envelope use, pinned by vectors computed apart from this code;
such keys are never cached, need no key file, and refuse plaintext; and offsite's outer key, seal_file and unseal_file
(any change, cut, hostile header or wrong key refused, nothing left behind), object names and check_name; and the
recovery phrase, 128 random bits as 10 words of EFF's large wordlist, whose errors never echo a word; and the key
envelope under the phrase's scrypt key (wrong phrase known before decrypting, any change or odd shape refused), its
numbered names and the writer lease; which data keys are kept, and which copies retention keeps; and that no key,
phrase entropy or word reaches a log line or an error, and the module has no way out; and step OFF's tables, the
off-site meta keys resealed and kept through a restore, and the off-site settings' checks. Fictional data and
fictional keys only.

  python3 tests/test_offsite.py
"""
import ast, base64, contextlib, datetime, hashlib, json, os, re, shutil, sqlite3, stat, sys, tempfile, time, unittest
from unittest import mock

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-offsite-test-")
FOLDER = os.path.join(TMP, "backups")
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_BACKUPS=FOLDER)
for d in ("data", "keys", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from server import atrest, backup, config, crypto, db as dbm, offsite, settings   # noqa: E402
from tests import netguard   # noqa: E402

K = bytes(range(32))   # a fictional data key
KO = bytes.fromhex("0a17288bac00058e83250b6b5e73a66b777470def39a9e1aa1a979c9888871db")   # V2: K's outer key

V7_27 = ("53475331ac8a5c850000000000000000000010e380c0dfb7876bcb0578bc9e5c7c9d1a4fbb61ba451815a1a71fdaffb2b8427b234f23"
         "1838bcb12c3b0767861a50d8ea0c70e8b4c182f6ed0df454")
V7_0 = "53475331ac8a5c85000000000000000000001081f3fc6d6561837b4fd7e8aabc45f13f"
V7_32 = ("53475331ac8a5c850000000000000000000010f8b0b6be90af49fe2d5693be711dbe3a1e1d2e857ec17c97f7740e40ae8e7e440165"
         "1729599f89191f3507c4e09912a69ac522f093bfd3a9f3df9f162d63249f")
V1 = "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
V2 = KO.hex()
V3 = "05840faadac20725a4ef8fad845ca46ac3be54db124351100c8cc58a21e13697"
V4 = "dc4bd6f2f092212ef5ce83705d85d93ff172cd7e49e05993010e8634a260229e"
V8 = ("53475331ac8a5c8500000000000000001000001b9e15f8efb78052b6aeaafd2f9541b3fb8da9d1512283ae9707be3790e5dd12fcfbfa9998"
      "1a7769bcec78")
V8_SHA = "ac2f73dfc8a56ce9013c47fa3c5f658d4f575985df48065bda76452c3cf9f55d"
V9 = "53474531630dcd2900000000000000000000000054cd82fed345e0c961c7c754740cf7f0b72f3291ea1ceb1ccfd8111b3ac02960a9bc8e"

V5 = ("7023bdcb3afd7348461c06cd81fd38ebfda8fbba904f8e3ea9b543f6545da1f2d5432955613f0fcf62d49705242a9af9e61e85dc0d651e40"
      "dfcf017b45575887")
V6 = "499ee1637dd8aff7affea14bacb5d57f75f0e616f737dcac6ea4a32f4e49272b"
V10 = ("53474531a09f2727000000000000000000000000eda35135ad9fcab4d746ba42016654d0b48f01fe818fc19890fc50bdc2abfc8f"
       "4e99089ce9d0ef41f060738c6da1edc34dd17517dbb6937a2f6dda511400c3e56f49984c6d37c1658b940b049466c39a4b80d277"
       "7e372cbf4a52df2e7ef7c7190b512f0d2c337dfadc2c177593cfccfe16846a11794675871b3e2ba1786f447400")
V10_SHA = "bd657773ccb05fa07eb2610ea2d3b192f3d768776107659547e078c3e7632332"


STEP = next((i for i, s in enumerate(dbm.SCHEMA) if "CREATE TABLE offsite_copies" in s), None)   # step OFF, by its SQL


def built(upto, path=":memory:"):
    """A database built step by step through SCHEMA[:upto], as tests/test_visitprep.py does."""
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA foreign_keys=ON")
    for v, sql in enumerate(dbm.SCHEMA[:upto], start=1):
        db.executescript("BEGIN;" + sql + f"PRAGMA user_version={v};COMMIT;")
    return db


def zeros(n):
    return bytes(n)


def flip(b, i):
    return b[:i] + bytes([b[i] ^ 0x01]) + b[i + 1:]


def read(p):
    with open(p, "rb") as f:
        return f.read()


def write(p, data):
    with open(p, "wb") as f:
        f.write(data)


def write_to(p, data):
    write(p, data)
    return p


def sha256_of(p):
    return hashlib.sha256(read(p)).hexdigest()


def setUpModule():
    crypto.make_key_file(config.KEY_FILE)
    netguard.install()


def tearDownModule():
    netguard.uninstall()
    netguard.check()


class Schema(unittest.TestCase):
    """Step OFF (#156, slice 2): offsite_copies and offsite_runs, as the design's SQL has them (found by their SQL,
    never by the step's number)."""

    def setUp(self):
        self.db = built(len(dbm.SCHEMA))
        self.addCleanup(self.db.close)

    def columns(self, table):
        return [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]

    def keys(self, table):
        return [(r[3], r[2], r[6]) for r in self.db.execute(f"PRAGMA foreign_key_list({table})")]

    def copy(self, name="sanguity-backup-20261201-030000.tar.gz", target="a" * 64, state="present"):
        self.db.execute("INSERT INTO offsite_copies(target, name, size, sha256, key_id, uploaded, state) "
                        "VALUES(?, ?, 9, ?, '0a0b0c0d', 1, ?)", (target, name, "b" * 64, state))

    def a_run(self, kind="upload", origin="schedule", state="done", created_name="scheduled backup", created_by=None):
        self.db.execute("INSERT INTO offsite_runs(kind, origin, state, created_by, created_name, created) "
                        "VALUES(?, ?, ?, ?, ?, 1)", (kind, origin, state, created_by, created_name))

    def test_the_tables(self):
        self.assertEqual(self.columns("offsite_copies"), ["id", "target", "name", "size", "sha256", "key_id", "uploaded",
                                                          "checked", "check_ok", "state", "gone"])
        self.assertEqual(self.columns("offsite_runs"), ["id", "kind", "origin", "state", "file", "stage", "done", "total",
                                                        "ok", "message", "result", "created_by", "created_name",
                                                        "created", "started", "finished"])
        self.assertEqual(self.keys("offsite_runs"), [("created_by", "users", "SET NULL")])
        self.assertEqual(self.keys("offsite_copies"), [])

    def test_what_each_column_takes(self):
        self.copy()
        self.copy(target="c" * 64)                                     # the same backup at another target
        with self.assertRaises(sqlite3.IntegrityError):
            self.copy()                                                # twice at one target
        with self.assertRaises(sqlite3.IntegrityError):
            self.copy("sanguity-backup-20261202-030000.tar.gz", state="lost")
        for i, state in enumerate(("deleted", "missing", "expired"), start=3):
            self.copy(f"sanguity-backup-2026120{i}-030000.tar.gz", state=state)
        for kind in ("upload", "check", "fetch", "prune", "rekey", "list"):
            self.a_run(kind=kind)
        for origin in ("manual", "schedule"):
            self.a_run(origin=origin)
        for state in ("queued", "running", "done", "failed"):
            self.a_run(state=state)
        for bad in ({"kind": "restore"}, {"origin": "cron"}, {"state": "paused"}, {"created_name": None}):
            with self.subTest(bad=bad), self.assertRaises(sqlite3.IntegrityError):
                self.a_run(**bad)

    def test_a_run_outlives_its_account(self):
        self.db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        self.a_run(origin="manual", created_by=3, created_name="ines")
        self.db.execute("DELETE FROM users WHERE id=3")
        self.assertEqual(self.db.execute("SELECT created_by, created_name FROM offsite_runs").fetchall(), [(None, "ines")])

    def test_an_older_database_gains_them(self):
        self.assertIsNotNone(STEP)
        db = built(STEP)
        self.addCleanup(db.close)
        db.execute("INSERT INTO users(id, username, pw_hash, created) VALUES(3, 'ines', 'h', 1)")
        db.execute("INSERT INTO backup_runs(kind, origin, state, file, created_by, created_name, created) "
                   "VALUES('backup', 'manual', 'done', 'sanguity-backup-20261201-030000.tar.gz', 3, 'ines', 1)")
        before = db.execute("SELECT * FROM backup_runs").fetchall()
        dbm.upgrade(db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
        self.assertEqual(db.execute("SELECT * FROM backup_runs").fetchall(), before)
        for t in ("offsite_copies", "offsite_runs"):
            self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], 0, t)
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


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


class Sealing(unittest.TestCase):
    """offsite: the outer key, seal_file and unseal_file (fail-closed), object names and check_name."""

    @classmethod
    def setUpClass(cls):
        cls.backup = os.path.join(FOLDER, "sanguity-backup-20261211-030000.tar.gz")
        fd = os.open(cls.backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(2 * crypto.CHUNK + 12345))

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)

    def out(self, name):
        return os.path.join(self.dir, name)

    def named(self, name, data):
        d = tempfile.mkdtemp(dir=TMP)
        write(os.path.join(d, name), data)
        return os.path.join(d, name)

    def sealed_bytes(self):
        p = self.out(f"s{len(os.listdir(self.dir))}.sge")
        offsite.seal_file(self.backup, p)
        return read(p)

    def assertNothingLeft(self, dest):
        self.assertFalse(os.path.exists(dest))
        self.assertFalse(os.path.exists(dest + ".part"))

    def test_hkdf_primitive_and_outer_key_vectors(self):          # V1-V4
        self.assertEqual(HKDF(hashes.SHA256(), 42, bytes.fromhex("000102030405060708090a0b0c"),
                              bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")).derive(b"\x0b" * 22).hex(), V1)
        for dk, ko, kid in ((bytes(range(32)), V2, "ac8a5c85"), (bytes(range(32, 64)), V3, "5b635197"),
                            (b"\xff" * 32, V4, "70507ba1")):
            self.assertEqual((offsite.outer_key(dk).hex(), offsite.outer_key_id(dk)), (ko, kid))
        self.assertNotEqual(offsite.outer_key_id(bytes(range(32))), crypto.key_id(bytes(range(32))).hex())
        self.assertEqual(offsite.INFO, b"sanguity offsite v1")
        for bad in (b"", bytes(16), bytes(33), "x" * 32):
            with self.assertRaises(ValueError):
                offsite.outer_key(bad)

    def test_seal_vector(self):                                    # V8
        src = self.named("sanguity-backup-20261211-030000.tar.gz", b"Zq7 fictional backup bytes!")
        with mock.patch.object(crypto.secrets, "token_bytes", zeros):
            got = offsite.seal_file(src, os.path.join(TMP, "v8.sge"), bytes(range(32)))
        self.assertEqual(got, offsite.Sealed(62, V8_SHA, "ac8a5c85"))
        self.assertEqual(read(os.path.join(TMP, "v8.sge")).hex(), V8)
        self.assertEqual(offsite.unseal_file(os.path.join(TMP, "v8.sge"), self.out("v8.tar.gz"), [bytes(range(32))]),
                         "ac8a5c85")
        self.assertEqual(read(self.out("v8.tar.gz")), b"Zq7 fictional backup bytes!")

    def test_round_trip_and_modes(self):
        s = offsite.seal_file(self.backup, self.out("a.sge"))
        self.assertEqual(s.sha256, sha256_of(self.out("a.sge")))
        self.assertEqual(s.size, os.path.getsize(self.out("a.sge")))
        self.assertEqual(s.key_id, offsite.outer_key_id(crypto.keyring.load()[0]))
        kid = offsite.unseal_file(self.out("a.sge"), self.out("a.tar.gz"))
        self.assertEqual((kid, read(self.out("a.tar.gz"))), (s.key_id, read(self.backup)))
        for p in ("a.sge", "a.tar.gz"):
            self.assertEqual(stat.S_IMODE(os.stat(self.out(p)).st_mode), 0o600)
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.sge", "a.tar.gz"])
        self.assertNotIn(offsite.outer_key(crypto.keyring.load()[0]), crypto._ciphers)

    def test_the_data_key_alone_cannot_open_a_copy(self):
        offsite.seal_file(self.backup, self.out("a.sge"))
        with self.assertRaises(crypto.KeyError_):
            list(crypto.iter_file(self.out("a.sge")))

    def test_every_tamper_fails_closed(self):
        good = self.sealed_bytes()            # 3 chunks; L = len(good); C = crypto.CHUNK + 16
        other = self.sealed_bytes()           # same key, other prefix
        L, C, H = len(good), crypto.CHUNK + 16, 19
        cases = {"magic": flip(good, 0), "key id": flip(good, 5), "prefix": flip(good, 9), "chunk size": flip(good, 18),
                 "chunk 0 body": flip(good, H + 100), "chunk 1 tag": flip(good, H + 2 * C - 1), "last tag": flip(good, L - 1),
                 "swap 0 and 1": good[:H] + good[H + C:H + 2 * C] + good[H:H + C] + good[H + 2 * C:],
                 "splice from other": good[:H] + other[H:H + C] + good[H + C:],
                 "head of other": other[:H] + good[H:],
                 "append a byte": good + b"\x00", "append a chunk": good + good[H:H + C]}
        for cut in (0, 3, 4, 18, H, H + 1, H + C, H + 2 * C, L - 16, L - 1):
            cases[f"cut at {cut}"] = good[:cut]
        for what, data in cases.items():
            with self.subTest(what):
                src = self.out("t.sge")
                write(src, data)
                dest = self.out("t.tar.gz")
                with self.assertRaises(offsite.Refused):
                    offsite.unseal_file(src, dest)
                self.assertNothingLeft(dest)

    def test_hostile_chunk_size(self):
        good = self.sealed_bytes()
        for size in (0xFFFFFFFF, 0, 16, crypto.CHUNK - 1, crypto.CHUNK + 1):
            with self.subTest(size=size):
                data = bytearray(good)
                data[15:19] = size.to_bytes(4, "big")
                src = self.out("h.sge")
                write(src, bytes(data))
                with (
                    mock.patch.object(crypto, "_stream_chunks", side_effect=AssertionError("read past the header")),  # weakened: proves the header is refused before the body is read
                    mock.patch.object(crypto, "iter_file", side_effect=AssertionError("read past the header")),  # weakened: proves the header is refused before the body is read
                ):
                    with self.assertRaises(offsite.Refused) as e:
                        offsite.unseal_file(src, self.out("h.tar.gz"))
                self.assertEqual(str(e.exception), offsite.Refused.DAMAGED)
                self.assertNothingLeft(self.out("h.tar.gz"))

    def test_not_sealed(self):
        for data in (b"", b"SGS", b"SGS1" + bytes(14), b"SGE1" + bytes(40), b"plain backup bytes, never sealed"):
            with self.subTest(data=data):
                write(self.out("p.sge"), data)
                with self.assertRaises(offsite.Refused) as e:
                    offsite.unseal_file(self.out("p.sge"), self.out("p.tar.gz"))
                self.assertEqual(str(e.exception), offsite.Refused.NOT_SEALED)
                self.assertNothingLeft(self.out("p.tar.gz"))

    def test_wrong_key(self):
        offsite.seal_file(self.backup, self.out("w.sge"), bytes(range(32, 64)))
        with self.assertRaises(offsite.Refused) as e:
            offsite.unseal_file(self.out("w.sge"), self.out("w.tar.gz"))
        self.assertEqual(str(e.exception), offsite.Refused.NO_KEY)
        self.assertNothingLeft(self.out("w.tar.gz"))
        # a forged id that matches this install's key: GCM decides
        data = bytearray(read(self.out("w.sge")))
        data[4:8] = bytes.fromhex(offsite.outer_key_id(crypto.keyring.load()[0]))
        write(self.out("w2.sge"), bytes(data))
        with self.assertRaises(offsite.Refused) as e:
            offsite.unseal_file(self.out("w2.sge"), self.out("w2.tar.gz"))
        self.assertEqual(str(e.exception), offsite.Refused.DAMAGED)
        self.assertNothingLeft(self.out("w2.tar.gz"))
        # the data key that sealed it, given explicitly, opens it
        self.assertEqual(offsite.unseal_file(self.out("w.sge"), self.out("w.tar.gz"), [bytes(range(32, 64))]), "5b635197")
        self.assertEqual(read(self.out("w.tar.gz")), read(self.backup))

    def test_no_key_file_is_no_key(self):
        offsite.seal_file(self.backup, self.out("k.sge"))
        with mock.patch.object(crypto.keyring, "load", side_effect=crypto.KeyError_("No encryption key at /x.")):
            with self.assertRaises(offsite.Refused) as e:
                offsite.unseal_file(self.out("k.sge"), self.out("k.tar.gz"))
        self.assertEqual(str(e.exception), offsite.Refused.NO_KEY)
        self.assertNothingLeft(self.out("k.tar.gz"))

    def test_shared_outer_key_id_tries_each_candidate(self):
        # Two data keys whose outer keys share an id (a 2^-32 chance, forced here): each is tried in its own call,
        # with a keys dict of one key, and GCM decides; the failed try leaves no .part behind.
        a, b = bytes(range(32)), bytes(range(32, 64))
        offsite.seal_file(self.backup, self.out("c.sge"), b)
        real, shared = crypto.key_id, crypto.key_id(offsite.outer_key(b))
        forced = {offsite.outer_key(a), offsite.outer_key(b)}
        stream, tried = crypto._stream_chunks, []

        def chunks(f, keys=None):
            tried.append(dict(keys))
            return stream(f, keys)

        for order, n in (([a, b], 2), ([b, a], 1), ([a, a, b, b], 2)):
            with self.subTest(n=n, first=order[0][0]):
                tried.clear()
                dest = self.out(f"c{len(order)}{order[0][0]}.tar.gz")
                with (
                    mock.patch.object(crypto, "key_id", lambda k: shared if bytes(k) in forced else real(k)),  # weakened: forces a key-id collision real keys can't make
                    mock.patch.object(crypto, "_stream_chunks", chunks),  # weakened: forces a key-id collision real keys can't make
                ):
                    self.assertEqual(offsite.unseal_file(self.out("c.sge"), dest, order), shared.hex())
                self.assertEqual(read(dest), read(self.backup))
                self.assertFalse(os.path.exists(dest + ".part"))
                self.assertEqual(tried[-1], {shared: offsite.outer_key(b)})
                self.assertEqual(len(tried), n)
                self.assertTrue(all(len(k) == 1 for k in tried))
        # weakened: forces a key-id collision real keys can't make
        with mock.patch.object(crypto, "key_id", lambda k: shared if bytes(k) in forced else real(k)):
            with self.assertRaises(offsite.Refused) as e:   # only the wrong one of the pair: GCM refuses it
                offsite.unseal_file(self.out("c.sge"), self.out("c-a.tar.gz"), [a])
        self.assertEqual(str(e.exception), offsite.Refused.DAMAGED)
        self.assertNothingLeft(self.out("c-a.tar.gz"))

    def test_any_error_from_the_stream_is_refused(self):
        # A wrong-length key raises ValueError from crypto._cipher, a bad tag InvalidTag, a failed chunk KeyError_:
        # each becomes Refused, and nothing is left behind.
        offsite.seal_file(self.backup, self.out("x.sge"))
        for exc in (ValueError("an AES-256 key is 32 bytes"), InvalidTag(), crypto.KeyError_("integrity")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(crypto, "_cipher", side_effect=exc):  # weakened: injects each cipher failure the real cipher can raise
                    with self.assertRaises(offsite.Refused) as e:
                        offsite.unseal_file(self.out("x.sge"), self.out("x.tar.gz"))
                self.assertEqual(str(e.exception), offsite.Refused.DAMAGED)
                self.assertIsNone(e.exception.__cause__)
                self.assertTrue(e.exception.__suppress_context__)
                self.assertNothingLeft(self.out("x.tar.gz"))

        def late(path, size=crypto.CHUNK, keys=None):   # fails after a first chunk was written to .part
            yield b"first chunk"
            raise InvalidTag()
        with mock.patch.object(crypto, "_stream_chunks", lambda f, keys=None: late(f)):  # weakened: a tag failure on the last chunk, which a real file can't be made to give on demand
            with self.assertRaises(offsite.Refused):
                offsite.unseal_file(self.out("x.sge"), self.out("x.tar.gz"))
        self.assertNothingLeft(self.out("x.tar.gz"))

    def test_bad_data_keys_given_are_no_key(self):
        offsite.seal_file(self.backup, self.out("b.sge"))
        for keys in ([], [b""], [bytes(16)], [bytes(33)], ["x" * 32], [None]):
            with self.subTest(keys=repr(keys)[:20]):
                with self.assertRaises(offsite.Refused) as e:
                    offsite.unseal_file(self.out("b.sge"), self.out("b.tar.gz"), keys)
                self.assertEqual(str(e.exception), offsite.Refused.NO_KEY)
                self.assertNothingLeft(self.out("b.tar.gz"))

    def test_a_failed_unseal_keeps_nothing_on_a_write_error(self):
        offsite.seal_file(self.backup, self.out("d.sge"))
        with mock.patch.object(crypto, "replace_synced", side_effect=OSError(28, "No space left on device")):  # weakened: simulates a full disk at the final rename
            with self.assertRaises(OSError):
                offsite.unseal_file(self.out("d.sge"), self.out("d.tar.gz"))
        self.assertNothingLeft(self.out("d.tar.gz"))

    def test_existing_dest_untouched(self):
        offsite.seal_file(self.backup, self.out("e.sge"))
        write(self.out("e.tar.gz"), b"keep me")
        with self.assertRaises(FileExistsError):
            offsite.unseal_file(self.out("e.sge"), self.out("e.tar.gz"))
        self.assertEqual(read(self.out("e.tar.gz")), b"keep me")
        # a .part that isn't this call's (another unseal, or one cut short) is neither used nor removed
        write(self.out("f.tar.gz.part"), b"not mine")
        with self.assertRaises(FileExistsError):
            offsite.unseal_file(self.out("e.sge"), self.out("f.tar.gz"))
        self.assertEqual(read(self.out("f.tar.gz.part")), b"not mine")
        self.assertFalse(os.path.exists(self.out("f.tar.gz")))
        # a dangling symlink counts as there
        os.symlink(self.out("nowhere"), self.out("g.tar.gz"))
        with self.assertRaises(FileExistsError):
            offsite.unseal_file(self.out("e.sge"), self.out("g.tar.gz"))
        self.assertFalse(os.path.exists(self.out("nowhere")))

    def test_seal_leaves_nothing_on_failure(self):
        with mock.patch.object(crypto, "replace_synced", side_effect=OSError(28, "No space left on device")):  # weakened: simulates a full disk at the final rename
            with self.assertRaises(OSError):
                offsite.seal_file(self.backup, self.out("z.sge"))
        self.assertEqual(os.listdir(self.dir), [])
        before = read(self.backup)
        with self.assertRaises(ValueError):   # never over the backup it seals
            offsite.seal_file(self.backup, self.backup)
        self.assertEqual(read(self.backup), before)
        self.assertFalse(os.path.exists(self.backup + ".tmp"))

    def test_names(self):
        self.assertEqual(offsite.object_name("sanguity-backup-20261211-030000.tar.gz"),
                         "sanguity-backup-20261211-030000.tar.gz.sge")
        self.assertEqual(offsite.backup_name("sanguity-backup-20261211-030000.tar.gz.sge"),
                         "sanguity-backup-20261211-030000.tar.gz")
        for bad in ("../sanguity-backup-20261211-030000.tar.gz", "sanguity-backup-2026121-030000.tar.gz", "x.sge", "",
                    "sanguity-backup-20261211-030000.tar.gz\n", "sanguity-backup-20261211-030000.tar.gz.sge", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                offsite.object_name(bad)
        for bad in ("../sanguity-backup-20261211-030000.tar.gz.sge", "sanguity-backup-20261211-030000.tar.gz",
                    "sanguity-backup-20261211-030000.tar.gz.sge\n", "x.sge", "", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                offsite.backup_name(bad)
        with self.assertRaises(ValueError):
            offsite.seal_file(self.named("notes.txt", b"x"), self.out("n.sge"))
        self.assertFalse(os.path.exists(self.out("n.sge")))
        self.assertEqual(offsite.NAME.pattern, backup.NAME.pattern[:-1] + r"\.sge$")
        self.assertEqual(offsite.SUFFIX, ".sge")

    def test_check_name(self):
        offsite.check_name("sanguity-backup-20261211-030000.tar.gz.sge", {"created": "2026-12-11T03:00:00"})
        for m in ({"created": "2026-12-10T03:00:00"}, {"created": "2026-12-11T03:00:01"}, {}, {"created": "Zq7"},
                  {"created": 5}, {"created": None}, [], None, "2026-12-11T03:00:00"):
            with self.subTest(m=m), self.assertRaises(offsite.Refused) as e:
                offsite.check_name("sanguity-backup-20261211-030000.tar.gz", m)
            self.assertEqual(str(e.exception), offsite.Refused.OTHER_BACKUP)
        for bad in ("x.sge", "sanguity-backup-20261211-030000.tar.gz\n", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                offsite.check_name(bad, {"created": "2026-12-11T03:00:00"})
        with mock.patch.dict(os.environ, TZ="Pacific/Kiritimati"):
            time.tzset()
            offsite.check_name("sanguity-backup-20261211-030000.tar.gz", {"created": "2026-12-11T03:00:00"})
        time.tzset()

    def test_part_removed_even_if_close_raises(self):
        src = self.out("c.sge")
        offsite.seal_file(self.backup, src)
        real = os.fdopen

        class Breaks:                                # a file whose close fails, as on a full disk
            def __init__(self, f):
                self.f = f

            def write(self, b):
                return self.f.write(b)

            def close(self):
                self.f.close()
                raise OSError(28, "No space left on device")

        for fault, want in ((ValueError("Zq7"), offsite.Refused), (KeyboardInterrupt(), KeyboardInterrupt)):
            dest = self.out(f"c-{type(fault).__name__}.tar.gz")

            def chunks(f, keys=None, fault=fault):
                yield b"x"
                raise fault
            with self.subTest(fault=fault), \
                    mock.patch.object(offsite.os, "fdopen", lambda fd, mode: Breaks(real(fd, mode))), \
                    mock.patch.object(offsite.crypto, "_stream_chunks", chunks), \
                    self.assertRaises(want):           # the original, never close()'s OSError
                offsite.unseal_file(src, dest)
            self.assertNothingLeft(dest)

    def test_a_refused_candidate_lets_the_next_be_tried(self):
        # A real copy, and two candidates under its id: the wrong one first. GCM refuses it, the right one opens the
        # copy, and no .part is left. Then again with the first candidate's close() failing, as on a full disk.
        right = crypto.keyring.load()[0]
        src = self.out("n.sge")
        s = offsite.seal_file(self.backup, src)
        kid = bytes.fromhex(s.key_id)

        def cands(data_keys):
            return {kid: [offsite.outer_key(bytes(range(32, 64))), offsite.outer_key(right)]}

        with mock.patch.object(offsite, "_candidates", cands):  # weakened: a wrong outer key first, then the right one
            self.assertEqual(offsite.unseal_file(src, self.out("n1.tar.gz")), s.key_id)
        self.assertEqual(read(self.out("n1.tar.gz")), read(self.backup))
        self.assertFalse(os.path.exists(self.out("n1.tar.gz.part")))

        real, opened = os.fdopen, []

        class Breaks:                                # the first candidate's file: its close fails
            def __init__(self, f):
                self.f = f

            def write(self, b):
                return self.f.write(b)

            def close(self):
                self.f.close()
                raise OSError(28, "No space left on device")

        def fdopen(fd, mode):
            opened.append(fd)
            return Breaks(real(fd, mode)) if len(opened) == 1 else real(fd, mode)

        with (
            mock.patch.object(offsite, "_candidates", cands),  # weakened: a wrong outer key first, then the right one
            mock.patch.object(offsite.os, "fdopen", fdopen),  # weakened: breaks the first output file mid-write
        ):
            self.assertEqual(offsite.unseal_file(src, self.out("n2.tar.gz")), s.key_id)
        self.assertEqual(len(opened), 2)
        self.assertEqual(read(self.out("n2.tar.gz")), read(self.backup))
        self.assertFalse(os.path.exists(self.out("n2.tar.gz.part")))

    def test_a_real_backup_round_trips_and_verifies(self):
        dbm.init()                                  # a tiny fictional install
        path = backup.create(dest=FOLDER)
        offsite.seal_file(path, self.out("r.sge"))
        offsite.unseal_file(self.out("r.sge"), self.out(os.path.basename(path)))
        m = backup.verify(self.out(os.path.basename(path)))
        offsite.check_name(os.path.basename(path), m)
        offsite.check_name(offsite.object_name(os.path.basename(path)), m)


class Phrase(unittest.TestCase):
    """offsite: the wordlist (as EFF published it, its SHA-256 in its README) and the 10-word recovery phrase."""

    # Every fixed message entropy_of can raise. Some list words ("word", "that", "cover", ...) are inside them, so a
    # phrase drawn for the never-echo test leaves those words out; otherwise it would fail about 1 run in 130.
    MESSAGES = ("A recovery phrase is 10 words; that was 9.", "A recovery phrase is 10 words; that was 11.",
                "Word 4 isn't one of the recovery words.",
                "Those words aren't a recovery phrase: check them against the sheet.")

    def test_wordlist(self):
        w = offsite.words()
        self.assertEqual((len(w), len(set(w)), w[0], w[7775]), (7776, 7776, "abacus", "zoom"))
        readme = open(os.path.join(ROOT, "server", "wordlist", "README.md"), encoding="utf-8").read()
        want = re.search(r"\| SHA-256 \| `([0-9a-f]{64})`", readme).group(1)
        self.assertEqual(sha256_of(os.path.join(ROOT, "server", "wordlist", "eff-large.txt")), want)
        self.assertEqual((offsite.PHRASE_BYTES, offsite.PHRASE_WORDS, offsite.BASE), (16, 10, 7776))

    def test_vectors(self):                                         # V11
        w = offsite.words()
        self.assertEqual(offsite.words_of(bytes(16)), ["abacus"] * 10)
        self.assertEqual(offsite.words_of(bytes(range(16))),
                         [w[i] for i in (0, 391, 3728, 6991, 3013, 2922, 4753, 3601, 1910, 2511)])
        self.assertEqual(offsite.words_of(b"\xff" * 16),
                         [w[i] for i in (3273, 5109, 431, 6685, 5116, 5135, 5715, 4535, 4924, 1407)])
        with self.assertRaises(offsite.PhraseError):
            offsite.entropy_of(["zoom"] * 10)
        self.assertEqual(offsite.entropy_of(offsite.words_of(b"\xff" * 16)), b"\xff" * 16)
        self.assertEqual(offsite.entropy_of(["abacus"] * 10), bytes(16))
        for bad in (bytes(15), bytes(17), b"", "x" * 16, None):
            with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                offsite.words_of(bad)

    def test_round_trip_and_forgiving_input(self):
        for _ in range(500):
            e, ws = offsite.new_phrase()
            self.assertEqual(offsite.entropy_of(ws), e)
        e, ws = offsite.new_phrase()
        sheet = "  ".join(f"{i}. {x.upper()}" for i, x in enumerate(ws, 1))
        self.assertEqual(offsite.entropy_of(sheet), e)
        self.assertEqual(offsite.entropy_of(",".join(ws) + "\n"), e)
        self.assertEqual(offsite.entropy_of("\n".join(f"{i} {x.title()}," for i, x in enumerate(ws, 1))), e)
        self.assertEqual(offsite.entropy_of(" ".join(offsite.words_of(bytes(range(16)))).replace(
            offsite.words()[391], offsite.words()[391].upper())), bytes(range(16)))

    def test_errors_never_echo_a_word(self):
        while True:
            e, ws = offsite.new_phrase()
            if not any(x in m.lower() for x in ws for m in self.MESSAGES):
                break
        for bad in (ws[:9], ws + ws[:1], ws[:3] + ["zq7canary"] + ws[4:]):
            with self.assertRaises(offsite.PhraseError) as c:
                offsite.entropy_of(bad)
            for x in ws + ["zq7canary"]:
                self.assertNotIn(x, str(c.exception))
        self.assertEqual(str(c.exception), "Word 4 isn't one of the recovery words.")
        for bad, msg in ((ws[:9], self.MESSAGES[0]), (ws + ws[:1], self.MESSAGES[1]), (["zoom"] * 10, self.MESSAGES[3]),
                         ("", "A recovery phrase is 10 words; that was 0."), (" ".join(ws[:9]) + " 10.", self.MESSAGES[0])):
            with self.subTest(n=len(bad)), self.assertRaises(offsite.PhraseError) as c:
                offsite.entropy_of(bad)
            self.assertEqual(str(c.exception), msg)
            self.assertIsNone(c.exception.__context__)
        self.assertTrue(issubclass(offsite.PhraseError, ValueError))

    def test_positions(self):
        seen = {offsite.positions() for _ in range(300)}
        self.assertTrue(all(1 <= a < b <= 10 for a, b in seen))
        self.assertGreater(len(seen), 20)

    def test_a_damaged_list_is_refused(self):
        good = read(offsite._WORDLIST).decode("ascii").split("\n")[:-1]
        swapped = good[:]
        swapped[0], swapped[1] = swapped[1], swapped[0]
        duplicated = good[:]
        duplicated[1] = good[1].split("\t")[0] + "\t" + good[0].split("\t")[1]
        for name, lines in (("short", good[:-1]), ("swapped", swapped), ("duplicated", duplicated),
                            ("upper", [good[0].upper()] + good[1:]), ("blank", good[:1] + [""] + good[2:]),
                            ("spaced", [good[0] + " "] + good[1:]), ("extra", good + ["66667\tzq7"])):
            p = os.path.join(tempfile.mkdtemp(dir=TMP), "eff-large.txt")
            write(p, ("\n".join(lines) + "\n").encode())
            with self.subTest(name=name), mock.patch.object(offsite, "_WORDLIST", p):  # weakened: points at a damaged wordlist written by the test
                offsite.words.cache_clear()
                try:
                    with self.assertRaises(RuntimeError) as c:
                        offsite.words()
                    self.assertEqual(str(c.exception), "the recovery wordlist is damaged")
                finally:
                    offsite.words.cache_clear()
        self.assertEqual(len(offsite.words()), 7776)


class Envelope(unittest.TestCase):
    """offsite: the phrase's scrypt key, the key envelope (the data keys sealed under it), its names, the lease."""
    E = bytes(range(16))
    DK = bytes(range(32))

    def test_scrypt_primitive_and_phrase_key(self):                       # V5, V6
        rfc = Scrypt(salt=b"SodiumChloride", length=64, n=16384, r=8, p=1)
        self.assertEqual(rfc.derive(b"pleaseletmein").hex(), V5)
        k = offsite.phrase_key(self.E)
        self.assertEqual((k.hex(), crypto.key_id(k).hex()), (V6, "a09f2727"))
        self.assertEqual((offsite.PHRASE_SALT, offsite.SCRYPT), (b"sanguity recovery v1", {"n": 2**15, "r": 8, "p": 1}))

    def test_phrase_key_takes_16_bytes_only(self):
        for bad in (bytes(15), bytes(17), b"", "x" * 16, None, list(range(16))):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as c:
                offsite.phrase_key(bad)
            self.assertEqual(str(c.exception), "A recovery phrase is made from 16 bytes.")
        self.assertEqual(offsite.phrase_key(bytearray(self.E)).hex(), V6)

    def test_envelope_vector_and_round_trip(self):                         # V10
        with mock.patch.object(crypto.secrets, "token_bytes", zeros):
            blob = offsite.seal_envelope(self.E, [self.DK], "zq7-test-uid", 1765497600)
        self.assertEqual((blob.hex(), hashlib.sha256(blob).hexdigest()), (V10, V10_SHA))
        self.assertEqual(offsite.open_envelope(blob, self.E),
                         {"format": 1, "keys": [self.DK], "writer": "zq7-test-uid", "updated": 1765497600})

    def test_order_kept_and_limits_reached(self):
        keys = [bytes([i]) * 32 for i in range(offsite.MOST_KEYS)]
        env = offsite.open_envelope(offsite.seal_envelope(self.E, keys, "x" * 64, 0), self.E)
        self.assertEqual((env["keys"], env["writer"], env["updated"]), (keys, "x" * 64, 0))
        self.assertTrue(all(type(k) is bytes for k in env["keys"]))

    def test_wrong_phrase_refused_before_decrypting(self):
        blob = offsite.seal_envelope(self.E, [self.DK], "u", 1)
        with (
            mock.patch.object(crypto, "_open", side_effect=AssertionError("decrypted")),  # weakened: proves refusal comes before decryption
            mock.patch.object(crypto, "_cipher", side_effect=AssertionError("decrypted")),  # weakened: proves refusal comes before decryption
            self.assertRaises(offsite.WrongPhrase) as c,
        ):
            offsite.open_envelope(blob, bytes(16))
        self.assertEqual(str(c.exception), "Those words don't open the key envelope at this target.")
        self.assertIsInstance(c.exception, offsite.Refused)

    def test_tampered_or_cut_envelope(self):
        blob = offsite.seal_envelope(self.E, [self.DK, bytes(range(32, 64))], "u", 1)
        for bad in [flip(blob, i) for i in (0, 9, 20, len(blob) - 1)] \
                + [blob[:n] for n in (0, 7, 8, 20, len(blob) - 1)] + [blob + b"\x00"]:
            with self.subTest(n=len(bad)), self.assertRaises(offsite.Refused) as c:
                offsite.open_envelope(bad, self.E)
            self.assertEqual(str(c.exception), offsite.Refused.ENVELOPE_DAMAGED)

    def test_not_bytes_or_too_big_is_damaged(self):
        k = offsite.phrase_key(self.E)
        big = crypto.MAGIC + crypto.key_id(k) + bytes(offsite._ENVELOPE_MOST)   # the right id, but far past 64 keys
        for bad in (None, "SGE1", 5, big):
            with (
                self.subTest(bad=type(bad)),
                mock.patch.object(crypto, "_open", side_effect=AssertionError("decrypted")),  # weakened: proves refusal comes before decryption
                self.assertRaises(offsite.Refused) as c,
            ):
                offsite.open_envelope(bad, self.E)
            self.assertEqual(str(c.exception), offsite.Refused.ENVELOPE_DAMAGED)
        with self.assertRaises(ValueError):
            offsite.open_envelope(offsite.seal_envelope(self.E, [self.DK], "u", 1), bytes(15))

    def test_shape_checked_both_ways(self):
        DK = self.DK
        for keys, writer, updated in (([], "u", 1), ([bytes(31)], "u", 1), ([DK, DK], "u", 1), ([DK] * 65, "u", 1),
                                      ([DK], "", 1), ([DK], "x" * 65, 1), ([DK], "u", -1), ([DK], "u", True)):
            with self.subTest(writer=writer, updated=updated), self.assertRaises(ValueError):
                offsite.seal_envelope(self.E, keys, writer, updated)
        k = offsite.phrase_key(self.E)
        for body in (b"{}", b"[]", b'{"format":2,"keys":["AA=="],"updated":1,"writer":"u"}', b"not json",
                     json.dumps({"format": 1, "keys": [base64.b64encode(DK).decode()], "updated": 1, "writer": "u",
                                 "extra": 1}).encode()):
            with self.subTest(body=body), self.assertRaises(offsite.Refused):
                offsite.open_envelope(crypto.seal(body, key=k), self.E)

    def test_more_shapes_refused_on_seal(self):
        DK = self.DK
        for keys, writer, updated in ((DK, "u", 1), ("k", "u", 1), (None, "u", 1), ([DK.hex()], "u", 1),
                                      ([None], "u", 1), ([DK], None, 1), ([DK], b"u", 1), ([DK], "u", 1.0),
                                      ([DK], "u", "1"), ([DK], "u", None), ([DK], "u", False)):
            with self.subTest(keys=type(keys), writer=writer, updated=updated), self.assertRaises(ValueError) as c:
                offsite.seal_envelope(self.E, keys, writer, updated)
            self.assertNotIn(DK.hex(), str(c.exception))
            self.assertNotIn(base64.b64encode(DK).decode(), str(c.exception))
        with self.assertRaises(ValueError):
            offsite.seal_envelope(bytes(15), [DK], "u", 1)

    def test_more_shapes_refused_on_open(self):
        k = offsite.phrase_key(self.E)
        b64 = base64.b64encode(self.DK).decode()

        def body(**over):
            d = {"format": 1, "keys": [b64], "updated": 1, "writer": "u", **over}
            return json.dumps(d, separators=(",", ":"), sort_keys=True).encode()
        bad = [body(format=True), body(format=1.0), body(format="1"), body(keys=[]), body(keys=b64),
               body(keys=[b64, b64]), body(keys=[b64] * 65), body(keys=[None]), body(keys=[b64.rstrip("=")]),
               body(keys=[b64[:-2] + "\n="]), body(keys=[b64[:-2] + "9="]),   # "9": the same bytes, not as written
               body(keys=[base64.urlsafe_b64encode(b"\xff" * 32).decode()]),
               body(keys=[base64.b64encode(bytes(31)).decode()]), body(writer=""), body(writer="x" * 65),
               body(writer=5), body(updated=-1), body(updated=True), body(updated=1.5), body(updated="1"),
               body(updated=None),
               b'{"format":1,"keys":["' + b64.encode() + b'"],"updated":1,"writer":"u","writer":"v"}',
               b'{"format":1,"keys":["' + b64.encode() + b'"],"updated":NaN,"writer":"u"}',
               b'{"format":1,"keys":["' + b64.encode() + b'"],"updated":' + b"9" * 5000 + b',"writer":"u"}',
               b"\xff\xfe", b"null", b'"x"']
        for blob in bad:
            with self.subTest(body=blob[:80]), self.assertRaises(offsite.Refused) as c:
                offsite.open_envelope(crypto.seal(blob, key=k), self.E)
            self.assertEqual(str(c.exception), offsite.Refused.ENVELOPE_DAMAGED)
        self.assertEqual(offsite.open_envelope(crypto.seal(body(), key=k), self.E)["keys"], [self.DK])

    def test_phrase_key_and_keys_not_cached(self):
        crypto.keyring.reset()
        before = dict(crypto._ciphers)
        blob = offsite.seal_envelope(self.E, [self.DK], "u", 1)
        offsite.open_envelope(blob, self.E)
        with self.assertRaises(offsite.WrongPhrase):
            offsite.open_envelope(blob, bytes(16))
        self.assertEqual(crypto._ciphers, before)

    def test_a_new_phrase_retires_the_old(self):
        e2, _ = offsite.new_phrase()
        with self.assertRaises(offsite.WrongPhrase):
            offsite.open_envelope(offsite.seal_envelope(e2, [self.DK], "u", 1), self.E)

    def test_numbered_names(self):
        names = ["sanguity-keys.sge", "sanguity-keys-2.sge", "sanguity-keys-10.sge", "sanguity-keys-0.sge",
                 "x/sanguity-keys-3.sge", "sanguity-backup-20261211-030000.tar.gz.sge"]
        self.assertEqual(offsite.envelope_names(names),
                         ["sanguity-keys-10.sge", "sanguity-keys-2.sge", "sanguity-keys.sge"])
        self.assertEqual(offsite.next_envelope_name(names), "sanguity-keys-11.sge")
        self.assertEqual(offsite.next_envelope_name([]), "sanguity-keys-1.sge")

    def test_more_names(self):
        odd = ["sanguity-keys-02.sge", "sanguity-keys-1.sge\n", "Sanguity-keys-4.sge", "sanguity-keys-1234567890.sge",
               "sanguity-keys-.sge", "sanguity-keys-5.sge.part", None, 7, b"sanguity-keys-6.sge"]
        self.assertEqual(offsite.envelope_names(odd), [])
        self.assertEqual(offsite.next_envelope_name(odd), "sanguity-keys-1.sge")
        self.assertEqual(offsite.next_envelope_name(["sanguity-keys.sge"]), "sanguity-keys-1.sge")
        self.assertEqual(offsite.envelope_names(iter(["sanguity-keys-3.sge", "sanguity-keys-3.sge"])),
                         ["sanguity-keys-3.sge"])
        self.assertEqual(offsite.next_envelope_name(["sanguity-keys-999999998.sge"]), "sanguity-keys-999999999.sge")
        with self.assertRaises(ValueError):           # a 10-digit name wouldn't be found again
            offsite.next_envelope_name(["sanguity-keys-999999999.sge"])
        for name in ("sanguity-keys.sge", "sanguity-keys-1.sge", "sanguity-keys-999999999.sge"):
            self.assertTrue(offsite.ENVELOPE.fullmatch(name))
        self.assertIsNone(offsite.ENVELOPE.fullmatch("sanguity-backup-20261211-030000.tar.gz.sge"))

    def test_lease(self):
        env = {"writer": "other", "updated": 1_000_000}
        self.assertEqual(offsite.LEASE, 7 * 86400)
        self.assertTrue(offsite.other_writer(env, "me", 1_000_000 + offsite.LEASE - 1))
        self.assertFalse(offsite.other_writer(env, "me", 1_000_000 + offsite.LEASE))
        self.assertFalse(offsite.other_writer({**env, "writer": "me"}, "me", 1_000_001))
        self.assertTrue(offsite.other_writer(env, "me", 999_000))             # written "in the future": no deletes

    def test_constants(self):
        self.assertEqual((offsite.ENVELOPE_FORMAT, offsite.MOST_KEYS), (1, 64))
        self.assertEqual(offsite.ENVELOPE.pattern, r"^sanguity-keys(?:-([1-9]\d{0,8}))?\.sge$")
        self.assertEqual(offsite.Refused.ENVELOPE_DAMAGED,
                         "The key envelope at this target failed its integrity check.")


KEY_FILE = config.KEY_FILE


def drop_line(path, key):
    """The key file without key's base64 line, as an admin deleting an old key would leave it."""
    line = base64.b64encode(key).decode()
    with open(path, encoding="ascii") as f:
        lines = f.read().splitlines()
    assert line in lines
    with open(path, "w", encoding="ascii") as f:
        f.write("\n".join(l for l in lines if l != line) + "\n")


class Keys(unittest.TestCase):
    """Which data keys are kept: envelope_keys (for the key envelope) and remember_keys (meta offsite.keys, sealed)."""

    @classmethod
    def setUpClass(cls):
        cls.backup = os.path.join(FOLDER, "sanguity-backup-20261211-040000.tar.gz")
        fd = os.open(cls.backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(crypto.CHUNK + 777))

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)
        self.key_file = read(KEY_FILE)
        crypto.keyring.reset()
        dbm.init()
        self.db = dbm.connect()
        dbm.meta_set(self.db, offsite.KEYS_META, None)

    def tearDown(self):
        self.db.close()
        write(KEY_FILE, self.key_file)
        os.chmod(KEY_FILE, 0o600)
        crypto.keyring.reset()

    def out(self, name):
        return os.path.join(self.dir, name)

    def test_envelope_keys(self):
        a, b, c = bytes(range(32)), bytes(range(32, 64)), b"\xff" * 32
        keys, missing = offsite.envelope_keys([b], [a, c], {offsite.outer_key_id(a), offsite.outer_key_id(b), "deadbeef"})
        self.assertEqual((keys, missing), ([b, a], {"deadbeef"}))           # c: no copy needs it, dropped

    def test_rotation_then_old_line_deleted(self):
        old = crypto.keyring.load()[0]
        s = offsite.seal_file(self.backup, self.out("old.sge"))
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        self.assertEqual(offsite.remember_keys(self.db, {s.key_id}), [old])
        drop_line(KEY_FILE, old); crypto.keyring.reset()                    # the admin deletes the old line
        with self.assertRaises(offsite.Refused): offsite.unseal_file(self.out("old.sge"), self.out("x.tar.gz"))
        kept = offsite.remember_keys(self.db, {s.key_id})
        self.assertEqual(kept, [old])
        offsite.unseal_file(self.out("old.sge"), self.out("old.tar.gz"), list(crypto.keyring.load()[1].values()) + kept)
        keys, _ = offsite.envelope_keys([crypto.keyring.load()[0]], kept, {s.key_id})
        E = bytes(range(16)); env = offsite.open_envelope(offsite.seal_envelope(E, keys, "u", 1), E)
        offsite.unseal_file(self.out("old.sge"), self.out("env.tar.gz"), env["keys"])  # phrase alone suffices

    def test_meta_is_sealed_and_dropped_when_unneeded(self):
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        old = list(crypto.keyring.load()[1].values())[1]
        offsite.remember_keys(self.db, {offsite.outer_key_id(old)})
        v = dbm.meta_get(self.db, "offsite.keys")
        self.assertTrue(v.startswith(crypto.FIELD)); self.assertNotIn(base64.b64encode(old).decode(), v)
        offsite.remember_keys(self.db, set())
        self.assertIsNone(dbm.meta_get(self.db, "offsite.keys"))

    def test_unreadable_meta_is_never_overwritten(self):
        dbm.meta_set(self.db, "offsite.keys", crypto.enc("[]")[:-8] + "AAAAAAA=")   # damaged
        before = dbm.meta_get(self.db, "offsite.keys")
        with self.assertRaises(crypto.KeyError_): offsite.remember_keys(self.db, set())
        self.assertEqual(dbm.meta_get(self.db, "offsite.keys"), before)

    # ---- beyond the plan's four

    def test_envelope_keys_order_and_no_repeats(self):
        a, b, c = bytes(range(32)), bytes(range(32, 64)), b"\xff" * 32
        ids = {offsite.outer_key_id(k) for k in (a, b, c)}
        # current keys all kept, in keyring order, even when no copy needs them; a remembered key already listed or
        # repeated is listed once, so seal_envelope never sees a repeat
        keys, missing = offsite.envelope_keys([c, b], [b, a, a, c], ids)
        self.assertEqual((keys, missing), ([c, b, a], set()))
        keys, missing = offsite.envelope_keys([c], [b, a], set())
        self.assertEqual((keys, missing), ([c], set()))
        offsite.open_envelope(offsite.seal_envelope(bytes(16), offsite.envelope_keys([c, b], [b, a, a], ids)[0],
                                                    "u", 1), bytes(16))
        for needed in ("ac8a5c85", ["ac8a5c85"], None):             # a str would match by substring
            with self.subTest(needed=needed), self.assertRaises(TypeError):
                offsite.envelope_keys([a], [], needed)
        with self.assertRaises(ValueError) as e:                     # never a key's bytes in the message
            offsite.envelope_keys([a], [b"Zq7 not a key"], ids)
        self.assertNotIn("Zq7", str(e.exception))

    def test_remember_keys_order_newest_first_and_current_left_out(self):
        crypto.add_key(KEY_FILE); crypto.add_key(KEY_FILE); crypto.keyring.reset()
        cur, mid, old = crypto.keyring.load()[1].values()
        ids = {offsite.outer_key_id(k) for k in (cur, mid, old)}
        self.assertEqual(offsite.remember_keys(self.db, ids), [mid, old])
        drop_line(KEY_FILE, mid); crypto.keyring.reset()
        self.assertEqual(offsite.remember_keys(self.db, ids), [old, mid])   # keyring first, then remembered
        drop_line(KEY_FILE, old); crypto.keyring.reset()
        self.assertEqual(offsite.remember_keys(self.db, ids), [old, mid])   # unchanged: remembered order kept
        self.assertEqual(offsite.remember_keys(self.db, {offsite.outer_key_id(mid)}), [mid])
        self.assertEqual(offsite.remember_keys(self.db, ids), [mid])        # a key dropped is gone for good

    def test_written_only_when_changed(self):
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        old = list(crypto.keyring.load()[1].values())[1]
        offsite.remember_keys(self.db, {offsite.outer_key_id(old)})
        v = dbm.meta_get(self.db, offsite.KEYS_META)
        with mock.patch.object(dbm, "meta_set", side_effect=AssertionError("written")):
            self.assertEqual(offsite.remember_keys(self.db, {offsite.outer_key_id(old)}), [old])
            self.assertEqual(offsite.remember_keys(self.db, {offsite.outer_key_id(old), "deadbeef"}), [old])
        self.assertEqual(dbm.meta_get(self.db, offsite.KEYS_META), v)    # (enc's nonce is random: same text, no write)
        self.assertEqual(offsite.remember_keys(self.db, set()), [])        # emptied: deleted
        self.assertIsNone(dbm.meta_get(self.db, offsite.KEYS_META))
        with mock.patch.object(dbm, "meta_set", side_effect=AssertionError("written")):
            self.assertEqual(offsite.remember_keys(self.db, set()), [])    # nothing there: nothing to delete
        self.assertEqual(json.loads(crypto.dec(v)), [base64.b64encode(old).decode()])
        self.assertEqual(offsite.KEYS_META, "offsite.keys")

    def test_resealed_under_the_current_key_after_a_rotation(self):
        # The list is unchanged by a second rotation, but it was sealed under the key just rotated out: it is
        # resealed under the new current key, so deleting that key's line never makes the kept keys unreadable.
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        k0 = list(crypto.keyring.load()[1].values())[1]
        need = {offsite.outer_key_id(k0)}
        self.assertEqual(offsite.remember_keys(self.db, need), [k0])
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        k2, k1, _ = crypto.keyring.load()[1].values()
        self.assertEqual(offsite.remember_keys(self.db, need), [k0])
        v = dbm.meta_get(self.db, offsite.KEYS_META)
        self.assertEqual(base64.b64decode(v[len(crypto.FIELD):])[:4], crypto.key_id(k2))
        drop_line(KEY_FILE, k1); drop_line(KEY_FILE, k0); crypto.keyring.reset()
        self.assertEqual(offsite.remember_keys(self.db, need), [k0])

    def test_odd_meta_is_unreadable_and_kept(self):
        # Anything but a sealed JSON list of 32-byte keys in standard base64 is unreadable: never taken as keys
        # (crypto.dec would pass plain text through), never overwritten, and its text is never in the message.
        b = base64.b64encode(bytes(range(32))).decode()
        odd = ['["%s"]' % b, crypto.enc("Zq7 not json"), crypto.enc('{"k": 1}'), crypto.enc('["Zq7"]'),
               crypto.enc(json.dumps([b[:-1]])), crypto.enc(json.dumps([b + "\n"])), crypto.enc("[1]"),
               crypto.enc(json.dumps([base64.b64encode(bytes(16)).decode()])), crypto.FIELD + "Zq7!!!",
               crypto.enc("[NaN]")]
        for v in odd:
            with self.subTest(v=v[:20]):
                dbm.meta_set(self.db, offsite.KEYS_META, v)
                with self.assertRaises(crypto.KeyError_) as e:
                    offsite.remember_keys(self.db, set())
                self.assertEqual(str(e.exception), offsite.KEYS_UNREADABLE)
                self.assertNotIn("Zq7", str(e.exception))
                self.assertIsNone(e.exception.__cause__)
                self.assertEqual(dbm.meta_get(self.db, offsite.KEYS_META), v)

    def test_no_key_file_propagates_and_meta_is_kept(self):
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        old = list(crypto.keyring.load()[1].values())[1]
        offsite.remember_keys(self.db, {offsite.outer_key_id(old)})
        v = dbm.meta_get(self.db, offsite.KEYS_META)
        os.remove(KEY_FILE); crypto.keyring.reset()
        with self.assertRaises(crypto.KeyError_):
            offsite.remember_keys(self.db, set())
        self.assertEqual(dbm.meta_get(self.db, offsite.KEYS_META), v)

    def test_a_restore_of_an_older_backup_keeps_today_s_older_keys(self):   # (#156, slice 2: carried item 1)
        # rotated and remembered today; an older backup restored (today's offsite.keys kept, backup.INSTALL_META); then
        # the old key's line deleted: the restored install still has it, so the copies sealed under it still open
        then, today = self.out("then.db"), self.out("today.db")
        for p in (then, today):
            built(len(dbm.SCHEMA), p).close()
        k1 = crypto.keyring.load()[0]
        crypto.add_key(KEY_FILE); crypto.keyring.reset()

        def remembered(path):   # (by id, so a failure never prints a key)
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
                kept = offsite.remember_keys(db, {offsite.outer_key_id(k1)})
            self.assertTrue(kept == [k1], [offsite.outer_key_id(k) for k in kept])
        remembered(today)                                                    # the start-up hook
        self.assertTrue(backup._ready(then, today)["kept"])
        drop_line(KEY_FILE, k1); crypto.keyring.reset()
        remembered(then)

    def test_logs_nothing(self):
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        old = list(crypto.keyring.load()[1].values())[1]
        with self.assertNoLogs(level="DEBUG"):
            offsite.remember_keys(self.db, {offsite.outer_key_id(old)})
            offsite.envelope_keys([crypto.keyring.load()[0]], [old], {offsite.outer_key_id(old)})
            offsite.remember_keys(self.db, set())


class Meta(unittest.TestCase):
    """(#156, slice 2) The off-site meta keys: four sealed with the data key, and resealed by a key rotation as every
    sealed field is (atrest.seal_everything), so the older key's line can go; the install's id, plain, left as it is."""

    def setUp(self):
        self.key_file = read(KEY_FILE)
        crypto.keyring.reset()

    def tearDown(self):
        write(KEY_FILE, self.key_file)
        os.chmod(KEY_FILE, 0o600)
        crypto.keyring.reset()

    def test_the_names(self):
        self.assertEqual(offsite.SEALED_META, ("offsite.secret", "offsite.recovery", "offsite.keys", "offsite.hostkey"))
        self.assertEqual(offsite.UID_META, "offsite.uid")
        self.assertEqual(offsite.KEYS_META, "offsite.keys")

    def test_a_rotation_reseals_the_four_and_leaves_the_id(self):
        db = built(len(dbm.SCHEMA))
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        sealed = ("offsite.secret", "offsite.recovery", "offsite.keys", "offsite.hostkey")
        uid = "0123456789abcdef0123456789abcdef"
        for k in sealed:
            dbm.meta_set(db, k, crypto.enc(f"fictional {k}"))
        dbm.meta_set(db, "offsite.uid", uid)
        old = crypto.keyring.load()[0]
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        self.assertEqual(atrest.seal_everything(db)["fields"], 4)
        drop_line(KEY_FILE, old); crypto.keyring.reset()                    # the admin deletes the old line
        for k in sealed:
            v = dbm.meta_get(db, k)
            self.assertFalse(crypto.field_needs_resealing(v), k)
            self.assertEqual(crypto.dec(v), f"fictional {k}")
        self.assertEqual(dbm.meta_get(db, "offsite.uid"), uid)
        self.assertEqual(atrest.seal_everything(db)["fields"], 0, "safe to repeat")

    def test_the_names_are_taken_from_one_place(self):   # (offsite 2 review M2)
        # a sealed key a later slice adds to SEALED_META (an SFTP client key, say) is resealed after a rotation and kept
        # through a restore with the four, not left readable only under a key line that may be deleted
        self.assertEqual(backup.INSTALL_META[-5:], offsite.SEALED_META + (offsite.UID_META,))
        db = built(len(dbm.SCHEMA))
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        more = offsite.SEALED_META + ("offsite.fictional",)
        for k in more:
            dbm.meta_set(db, k, crypto.enc(f"fictional {k}"))
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        with mock.patch.object(offsite, "SEALED_META", more):   # weakened: adds a made-up sealed key to show every one is resealed
            self.assertEqual(atrest.seal_everything(db)["fields"], 5)
        self.assertFalse(crypto.field_needs_resealing(dbm.meta_get(db, "offsite.fictional")))


class Helpers(unittest.TestCase):
    """(#156, slice 3) The meta helpers the off-site thread reads: the storage's sign-in and the recovery phrase's 16
    bytes, sealed with crypto.enc; this install's id, plain. A value that doesn't read back is refused with a fixed
    sentence, with nothing behind it (no __context__), and a value refused is never echoed."""
    KEY_ID, SECRET = "ZQ7FICTIONALKEYID000", "zq7FictionalSecretKey/ForTestsOnly000000"
    BAD_SIGN_IN = "An access key id and a secret key are each 1 to 256 letters, digits and signs, without spaces."

    def setUp(self):
        self.key_file = read(KEY_FILE)
        crypto.keyring.reset()
        dbm.init()
        self.db = dbm.connect()
        for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.UID_META):
            dbm.meta_set(self.db, k, None)

    def tearDown(self):
        for k in (offsite.SECRET_META, offsite.RECOVERY_META, offsite.UID_META):
            dbm.meta_set(self.db, k, None)
        self.db.close()
        write(KEY_FILE, self.key_file)
        os.chmod(KEY_FILE, 0o600)
        crypto.keyring.reset()

    def test_the_storage_s_sign_in_round_trip(self):
        self.assertIsNone(offsite.storage_secret(self.db))
        offsite.set_storage_secret(self.db, {"access_key_id": self.KEY_ID, "secret": self.SECRET})
        self.assertEqual(offsite.storage_secret(self.db), {"access_key_id": self.KEY_ID, "secret": self.SECRET})
        v = dbm.meta_get(self.db, "offsite.secret")
        self.assertTrue(v.startswith(crypto.FIELD))
        for text in (self.KEY_ID, self.SECRET, base64.b64encode(self.SECRET.encode()).decode()):
            self.assertNotIn(text, v)
        self.assertEqual(json.loads(crypto.dec(v)), {"access_key_id": self.KEY_ID, "secret": self.SECRET})
        offsite.set_storage_secret(self.db, None)
        self.assertIsNone(dbm.meta_get(self.db, "offsite.secret"))
        self.assertIsNone(offsite.storage_secret(self.db))
        for bad in ({"access_key_id": "has space", "secret": self.SECRET}, {"access_key_id": "", "secret": self.SECRET},
                    {"access_key_id": self.KEY_ID, "secret": "s" * 257}, {"access_key_id": self.KEY_ID, "secret": "zq7\n"},
                    {"access_key_id": self.KEY_ID, "secret": "zq7ünicode"}, {"access_key_id": self.KEY_ID, "secret": 7},
                    {"access_key_id": self.KEY_ID}, {"access_key_id": self.KEY_ID, "secret": self.SECRET, "more": "x"},
                    "zq7-a-string", [self.KEY_ID, self.SECRET]):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as cm:
                offsite.set_storage_secret(self.db, bad)
            self.assertEqual(str(cm.exception), self.BAD_SIGN_IN)
            self.assertIsNone(cm.exception.__context__)
        offsite.set_storage_secret(self.db, {"access_key_id": "k", "secret": "!" * 256})   # the bounds themselves
        self.assertIsNone(dbm.meta_get(self.db, "offsite.recovery"), "nothing else written")

    def test_an_unreadable_sign_in_or_phrase_is_refused(self):
        old = crypto.keyring.load()[0]
        sealed_old = {offsite.SECRET_META: crypto.enc(json.dumps({"access_key_id": self.KEY_ID, "secret": self.SECRET})),
                      offsite.RECOVERY_META: crypto.enc(base64.b64encode(bytes(range(16))).decode())}
        crypto.add_key(KEY_FILE); crypto.keyring.reset()
        drop_line(KEY_FILE, old); crypto.keyring.reset()                    # sealed under a key no longer in the file
        for meta, call, said in ((offsite.SECRET_META, offsite.storage_secret, offsite.Refused.SECRET_UNREADABLE),
                                 (offsite.RECOVERY_META, offsite.recovery_entropy, offsite.Refused.PHRASE_UNREADABLE)):
            for value in ("zq7 plain, never sealed", crypto.enc("not json {"), crypto.enc('{"access_key_id": "a"}'),
                          crypto.enc(base64.b64encode(bytes(15)).decode()), crypto.enc("[]"), crypto.FIELD + "AAAA",
                          sealed_old[meta]):
                with self.subTest(meta=meta, value=value[:24]):
                    dbm.meta_set(self.db, meta, value)
                    with self.assertRaises(offsite.Refused) as cm:
                        call(self.db)
                    self.assertEqual(str(cm.exception), said)
                    self.assertIsNone(cm.exception.__context__)
                    self.assertEqual(dbm.meta_get(self.db, meta), value, "left as it was")
        self.assertEqual(offsite.Refused.SECRET_UNREADABLE, "The off-site storage's sign-in can't be read: enter it again.")
        self.assertEqual(offsite.Refused.PHRASE_UNREADABLE,
                         "The recovery phrase kept for off-site copies can't be read: make a new one.")

    def test_the_phrase_s_bytes_round_trip(self):
        self.assertIsNone(offsite.recovery_entropy(self.db))
        e = bytes(range(16))
        offsite.set_recovery_entropy(self.db, e)
        self.assertEqual(offsite.recovery_entropy(self.db), e)
        v = dbm.meta_get(self.db, "offsite.recovery")
        self.assertTrue(v.startswith(crypto.FIELD))
        self.assertNotIn(base64.b64encode(e).decode(), v)
        self.assertNotIn(e.hex(), v)
        for bad in (bytes(15), bytes(17), bytearray(15), "0123456789abcdef", 16):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                offsite.set_recovery_entropy(self.db, bad)
        offsite.set_recovery_entropy(self.db, None)
        self.assertIsNone(dbm.meta_get(self.db, "offsite.recovery"))

    def test_install_uid_is_made_once(self):
        uid = offsite.install_uid(self.db)
        self.assertRegex(uid, r"^[0-9a-f]{32}$")
        self.assertEqual(offsite.install_uid(self.db), uid)
        self.assertEqual(dbm.meta_get(self.db, "offsite.uid"), uid, "plain")
        for bad in ("zq7", "0123456789ABCDEF0123456789ABCDEF", "0123456789abcdef0123456789abcdef\n", "0" * 33):
            dbm.meta_set(self.db, "offsite.uid", bad)
            made = offsite.install_uid(self.db)
            self.assertRegex(made, r"^[0-9a-f]{32}$")
            self.assertNotEqual(made, uid)
            self.assertEqual(dbm.meta_get(self.db, "offsite.uid"), made)


class Settings(unittest.TestCase):
    """(#156, slice 2) The off-site install settings (section "offsite"): their defaults, choices, bounds and checks,
    each check's message a fixed sentence that never repeats what was typed (a secret in the wrong box)."""
    KEYS = ("offsite.kind", "offsite.endpoint", "offsite.region", "offsite.bucket", "offsite.prefix", "offsite.addressing",
            "offsite.user", "offsite.send", "offsite.keepDaily", "offsite.keepWeekly", "offsite.keepMonthly",
            "offsite.deletes", "offsite.lockDays", "offsite.check", "offsite.limitKbps", "offsite.escrow")

    def clean(self, key, v):
        return settings.SETTINGS[key].clean(v)

    def refused(self, key, v):
        with self.assertRaises(settings.SettingError) as e:
            self.clean(key, v)
        return e.exception

    def test_defaults(self):
        got = {k: d.default for k, d in settings.SETTINGS.items() if d.section == "offsite"}
        self.assertEqual(got, {
            "offsite.kind": "off", "offsite.endpoint": "", "offsite.region": "", "offsite.bucket": "", "offsite.prefix": "sanguity",
            "offsite.addressing": "path", "offsite.user": "", "offsite.send": "every", "offsite.keepDaily": 7, "offsite.keepWeekly": 4,
            "offsite.keepMonthly": 12, "offsite.deletes": "sanguity", "offsite.lockDays": 0, "offsite.check": "monthly",
            "offsite.limitKbps": 0, "offsite.escrow": True})
        self.assertEqual(tuple(got), self.KEYS, "in this order")
        for k in self.KEYS:
            d = settings.SETTINGS[k]
            self.assertEqual((d.scope, d.private, d.screen, d.env, d.help), ("install", False, False, None, ""), k)
        self.assertEqual(settings.OWN_PAGES["offsite"], "Settings → Install → Backups → Off-site copies")
        self.assertIn(("offsite", "Off-site copies",
                       "Each backup sealed again and sent to storage you choose, away from this server."), settings.SECTIONS)
        self.assertEqual({k: settings.SETTINGS[k].label for k in self.KEYS}, {
            "offsite.kind": "Off-site copies", "offsite.endpoint": "Off-site address", "offsite.region": "Off-site region",
            "offsite.bucket": "Off-site bucket or folder", "offsite.prefix": "Off-site folder within it",
            "offsite.addressing": "Off-site bucket addressing", "offsite.user": "Off-site user name",
            "offsite.send": "Off-site copies sent", "offsite.keepDaily": "Off-site daily copies kept",
            "offsite.keepWeekly": "Off-site weekly copies kept", "offsite.keepMonthly": "Off-site monthly copies kept",
            "offsite.deletes": "Who deletes old off-site copies", "offsite.lockDays": "Days each off-site copy is locked",
            "offsite.check": "Off-site copies checked", "offsite.limitKbps": "Off-site upload speed limit (KB/s)",
            "offsite.escrow": "Off-site key kept under a recovery phrase"})
        self.assertEqual({k: settings.SETTINGS[k].kind for k in self.KEYS}, {
            "offsite.kind": "choice", "offsite.endpoint": "url", "offsite.region": "text", "offsite.bucket": "text",
            "offsite.prefix": "text", "offsite.addressing": "choice", "offsite.user": "text", "offsite.send": "choice",
            "offsite.keepDaily": "number", "offsite.keepWeekly": "number", "offsite.keepMonthly": "number",
            "offsite.deletes": "choice", "offsite.lockDays": "number", "offsite.check": "choice",
            "offsite.limitKbps": "number", "offsite.escrow": "toggle"})

    def test_choices(self):
        want = {"offsite.kind": {"off": "Off", "s3": "S3-compatible storage", "sftp": "SFTP", "webdav": "WebDAV"},
                "offsite.addressing": {"path": "Path (address/bucket)", "virtual": "Virtual host (bucket.address)"},
                "offsite.send": {"every": "Every backup", "daily": "The newest, once a day", "weekly": "The newest, once a week"},
                "offsite.deletes": {"sanguity": "Sanguity", "storage": "My storage does"},
                "offsite.check": {"monthly": "Monthly", "weekly": "Weekly", "off": "Never"}}
        order = {"offsite.kind": ("off", "s3", "sftp", "webdav"), "offsite.addressing": ("path", "virtual"),
                 "offsite.send": ("every", "daily", "weekly"), "offsite.deletes": ("sanguity", "storage"),
                 "offsite.check": ("monthly", "weekly", "off")}
        for k, choices in want.items():
            self.assertEqual(settings.CHOICES[k], choices, k)
            self.assertEqual(tuple(settings.CHOICES[k]), order[k], k)
            for c in choices:
                self.assertEqual(self.clean(k, c), c)
        self.assertEqual(str(self.refused("offsite.kind", "ftp")),
                         "Off-site copies must be one of: Off, S3-compatible storage, SFTP, WebDAV.")
        self.assertEqual(str(self.refused("offsite.check", "Never")), "Off-site copies checked must be one of: Monthly, Weekly, Never.")
        self.assertEqual(str(self.refused("offsite.escrow", "on")), "Off-site key kept under a recovery phrase must be on or off.")
        self.assertIs(self.clean("offsite.escrow", False), False)

    def test_numbers(self):
        bounds = {"offsite.keepDaily": (0, 90), "offsite.keepWeekly": (0, 104), "offsite.keepMonthly": (0, 120),
                  "offsite.lockDays": (0, 365), "offsite.limitKbps": (0, 1000000)}
        for k, (lo, hi) in bounds.items():
            check = settings.SETTINGS[k].check
            self.assertEqual((check.lo, check.hi), (lo, hi), k)
            self.assertEqual((self.clean(k, lo), self.clean(k, hi), self.clean(k, 3.0)), (lo, hi, 3), k)
            self.assertEqual(str(self.refused(k, hi + 1)),
                             f"{settings.SETTINGS[k].label} must be a whole number from {lo} to {hi}.")
        for bad in (91, -1, True, 1.5, "7", None):
            with self.subTest(bad=bad):
                self.assertEqual(str(self.refused("offsite.keepDaily", bad)),
                                 "Off-site daily copies kept must be a whole number from 0 to 90.")

    def test_the_address(self):
        k = "offsite.endpoint"
        for v, want in (("https://s3.us-west-004.backblazeb2.com/", "https://s3.us-west-004.backblazeb2.com"),
                        ("http://192.168.1.20:9000", "http://192.168.1.20:9000"),
                        ("http://nas.lan/dav/sanguity/", "http://nas.lan/dav/sanguity"),
                        ("sftp://backup.example.com:2222", "sftp://backup.example.com:2222"),
                        ("sftp://backup.example.com/", "sftp://backup.example.com"),
                        ("https://[2001:db8::1]:9000", "https://[2001:db8::1]:9000"),
                        ("  https://s3.example.com  ", "https://s3.example.com"),
                        (" ", ""), ("", ""), (None, "")):
            with self.subTest(v=v):
                self.assertEqual(self.clean(k, v), want)
        address = settings.OFFSITE_ADDRESS
        self.assertEqual(address, "The off-site address must be like https://s3.example.com.")   # (was "..., or sftp://... for an SFTP server.", which can't be chosen: owner OK 2026-12-22)
        for v, why in (("http://s3.example.com", settings.OFFSITE_HTTP), ("ftp://x.example.com", address),
                       ("https://s3.example.com/?a=1", address), ("https://s3.example.com/#a", address),
                       ("https://s3.example.com/?", address), ("sftp://nas.lan/srv", settings.OFFSITE_SFTP),
                       ("https://exa mple.com", address), ("https://x.example.com:99999", address),
                       ("https://x.example.com:port", address), ("https://[::1", address), ("https://" + "a" * 300, address),
                       ("https://exa_mple.com", address), ("https://", address), ("s3.example.com", address),
                       ("https://s3.exa\nmple.com", address), ("https://s3.exa\tmple.com", address), ("https://AKIA:x@s3.example.com", settings.OFFSITE_SIGN_IN),
                       ("https://user@s3.example.com", settings.OFFSITE_SIGN_IN), (5, address), (["https://a.example"], address)):
            with self.subTest(v=v):
                self.assertEqual(str(self.refused(k, v)), why)
        self.assertEqual(settings.OFFSITE_SIGN_IN, "The off-site address can't hold a user name or password: they're asked "
                                                   "for on their own, and kept sealed.")
        self.assertEqual(settings.OFFSITE_HTTP, "The off-site address must start with https://. http:// is only for a server "
                                                "on your local network (like 192.168.1.20, or a name like nas.lan).")
        self.assertEqual(settings.OFFSITE_SFTP, "An SFTP address is sftp:// and the server's name (and :port): put the folder "
                                                "under the bucket or folder.")

    def test_the_other_text(self):
        region = "The off-site region is a name like us-west-004 or auto: small letters, digits and hyphens."
        bucket = ("The off-site bucket or folder must be a name like my-backups or a folder like /srv/backups: one line, at "
                  "most 255 characters, with no .. in it.")
        prefix = ("The off-site folder within it is letters, digits, dots, hyphens and underscores, in parts split by /, "
                  "like sanguity or home/sanguity.")
        user = "The off-site user name must be one line of at most 200 characters, without a colon."
        for k, ok, bad, why in (
                ("offsite.region", {"auto": "auto", "us-west-004": "us-west-004", " eu-central-1 ": "eu-central-1", "": "",
                                    None: ""},
                 ("US-West", "a b", "-x", "a" * 64, 5), region),
                ("offsite.bucket", {"my-backups": "my-backups", "/srv/backups/": "/srv/backups", "/": "/", "": "", None: "",
                                    "a" * 255: "a" * 255},
                 ("a/../b", "..", "a\\b", "a\nb", "a" * 256, 5), bucket),
                ("offsite.prefix", {"/home/sanguity/": "home/sanguity", "": "", None: "", "sanguity": "sanguity",
                                    "a.b_c-d/E9": "a.b_c-d/E9"},
                 ("a/./b", "a/../b", "a b", "ä", "a//b", "a" * 201, 5), prefix),
                ("offsite.user", {"backup": "backup", " backup ": "backup", "": "", None: "", "a" * 200: "a" * 200},
                 ("a:b", "a\tb", "a\x7fb", "a" * 201, 5), user)):
            for v, want in ok.items():
                with self.subTest(k=k, v=v):
                    self.assertEqual(self.clean(k, v), want)
            for v in bad:
                with self.subTest(k=k, v=v):
                    self.assertEqual(str(self.refused(k, v)), why)

    def test_an_imported_settings_file_never_sets_them(self):
        # a settings.json in an upload, an export loaded back or the demo's (settings.from_file) holds a profile's own
        # settings only: an off-site key in one is left out, so an imported file can never point copies elsewhere
        obj = {"offsite": {"kind": "s3", "endpoint": "https://s3.example.com", "escrow": False}}
        self.assertEqual(settings.from_file(obj), {})
        self.assertEqual(settings.from_file(obj, scope="install"),   # (what the scope check leaves out)
                         {"offsite.kind": "s3", "offsite.endpoint": "https://s3.example.com", "offsite.escrow": False})

    def test_no_message_repeats_the_value(self):
        for k, v in (("offsite.endpoint", "https://AKIA:SECRETVALUE@s3.example.com"),
                     ("offsite.endpoint", "https://s3.example.com:SECRETVALUE"),
                     ("offsite.endpoint", "https://[SECRETVALUE"), ("offsite.endpoint", "SECRETVALUE x"),
                     ("offsite.endpoint", "http://SECRETVALUE.example.com"), ("offsite.region", "SECRETVALUE x"),
                     ("offsite.bucket", "SECRETVALUE/../x"), ("offsite.prefix", "SECRETVALUE x"),
                     ("offsite.user", "SECRETVALUE:x"), ("offsite.kind", "SECRETVALUE"), ("offsite.keepDaily", "SECRETVALUE")):
            with self.subTest(k=k, v=v):
                e = self.refused(k, v)
                self.assertNotIn("SECRETVALUE", str(e))
                self.assertNotIn("SECRETVALUE", str(e.__context__))
                self.assertNotIn("SECRETVALUE", str(e.__cause__))


class Retention(unittest.TestCase):
    TODAY = datetime.date(2026, 12, 12)
    WANT = {f"sanguity-backup-{s}.tar.gz" for s in (
        "20251115-030000", "20260131-030000", "20260228-030000", "20260331-030000", "20260430-030000",
        "20260531-030000", "20260630-030000", "20260731-030000", "20260831-030000", "20260930-030000",
        "20261031-030000", "20261122-030000", "20261129-030000", "20261130-030000", "20261206-030000",
        "20261207-030000", "20261208-030000", "20261209-030000", "20261210-030000", "20261211-235959",
        "20261212-150000", "20261213-010000")}
    PROTECT = {"sanguity-backup-20251115-030000.tar.gz"}

    def setUp(self):
        day, end = datetime.date(2025, 11, 1), datetime.date(2026, 12, 12)
        self.names = []
        while day <= end:
            self.names.append(f"sanguity-backup-{day:%Y%m%d}-030000.tar.gz")
            day += datetime.timedelta(days=1)
        self.names += [f"sanguity-backup-{s}.tar.gz" for s in ("20261212-150000", "20261211-235959", "20261213-010000")]

    def test_gfs(self):
        got = offsite.keep(self.names, self.TODAY, protect=self.PROTECT)
        self.assertEqual((len(self.names), got), (410, self.WANT))

    def test_today_from_clock(self):
        with mock.patch.object(offsite.clock, "today", return_value=self.TODAY):
            self.assertEqual(offsite.keep(self.names, protect=self.PROTECT), self.WANT)

    def test_never_empty_and_never_unknown(self):
        one = "sanguity-backup-20200101-000000.tar.gz"
        self.assertEqual(offsite.keep([one], self.TODAY, 0, 0, 0), {one})
        for bad in ("sanguity-keys.sge", "sanguity-backup-20261211-030000.tar.gz.sge",
                    "../sanguity-backup-20261211-030000.tar.gz",
                    "sanguity-backup-20261211-030000.tar.gz\n"):
            with self.assertRaises(ValueError):
                offsite.keep(self.names + [bad], self.TODAY)

    def test_protect_must_not_be_one_string(self):
        with self.assertRaises(ValueError):
            offsite.keep(self.names, self.TODAY, protect="sanguity-backup-20251115-030000.tar.gz")
        self.assertEqual(offsite.keep([], self.TODAY), set())


class NoLeaks(unittest.TestCase):
    """No key, phrase entropy or phrase word reaches a log line or an exception's text; offsite.py has no logger, no
    print, no clock of its own and no way out (no network module, not server/net.py)."""

    @classmethod
    def setUpClass(cls):
        cls.backup = os.path.join(FOLDER, "sanguity-backup-20261211-050000.tar.gz")
        fd = os.open(cls.backup, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(crypto.CHUNK + 4321))

    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=TMP)

    def out(self, name):
        return os.path.join(self.dir, name)

    def test_no_secret_in_logs_or_errors(self):
        dk = crypto.keyring.load()[0]; e, ws = offsite.new_phrase(); kp = offsite.phrase_key(e); ko = offsite.outer_key(dk)
        secrets_ = [x for k in (dk, ko, kp, e) for x in (k.hex(), base64.b64encode(k).decode(), repr(k))]
        texts = []
        with self.assertNoLogs(level="DEBUG"):
            s = offsite.seal_file(self.backup, self.out("n.sge")); texts.append(repr(s))
            blob = offsite.seal_envelope(e, [dk], "u", 1); offsite.open_envelope(blob, e)
            for call in (lambda: offsite.unseal_file(self.out("n.sge"), self.out("n.tar.gz"), [b"\x01" * 32]),
                         lambda: offsite.unseal_file(write_to(self.out("c.sge"), read(self.out("n.sge"))[:-1]), self.out("c.tar.gz")),
                         lambda: offsite.open_envelope(blob, bytes(16)), lambda: offsite.open_envelope(flip(blob, 30), e),
                         lambda: offsite.entropy_of(ws[:9]), lambda: offsite.entropy_of(ws[:2] + ["zq7canary"] + ws[3:]),
                         lambda: offsite.seal_envelope(e, [bytes(31)], "u", 1), lambda: crypto.seal(b"x", key=dk[:31])):
                try: call()
                except Exception as x: texts += [str(x), repr(x), repr(x.__cause__), repr(x.__context__) if x.__suppress_context__ is False else ""]
        blob_text = "\n".join(texts)
        for sec in secrets_:
            self.assertNotIn(sec, blob_text)
        # weakened: a phrase word is a common English word ("cover" is inside "recovery", "open" in a fixed message), so
        # a single word is a leak only as a whole word outside the module's own messages and repr names; the joined
        # phrase and every pair of adjacent words are still looked for anywhere in the raw text.
        for run in [" ".join(ws)] + [" ".join(ws[i:i + 2]) for i in range(len(ws) - 1)]:
            self.assertNotIn(run, blob_text)
        own = self.own_text(blob_text)
        for w in ws:
            self.assertIsNone(re.search(r"(?<![\w-])" + re.escape(w) + r"(?![\w-])", own, re.I), f"phrase word {w!r} in {own!r}")
        self.assertNotIn(ko, crypto._ciphers); self.assertNotIn(kp, crypto._ciphers)

    @staticmethod
    def own_text(text):
        """text without offsite's and crypto's own fixed messages (their string literals with a space in them, f-string
        pieces too) and without the names in a repr (Sealed(, size=), so what is left is only what a call put in it."""
        fixed = set()
        for mod in (offsite, crypto):
            with open(mod.__file__, encoding="utf-8") as f:
                fixed |= {n.value for n in ast.walk(ast.parse(f.read()))
                          if isinstance(n, ast.Constant) and isinstance(n.value, str) and " " in n.value and n.value.strip()}
        for s in sorted(fixed, key=len, reverse=True):
            text = text.replace(s, "\n")
        return re.sub(r"\b[A-Za-z_]\w*(?=[=(])", " ", text)

    def test_a_wrong_length_secret_is_not_echoed(self):
        """A key or entropy of the wrong length, cut from a real one, is refused without its bytes in the error."""
        dk = crypto.keyring.load()[0]; e, _ = offsite.new_phrase(); ko = offsite.outer_key(dk)
        bad_keys = [dk[:31], dk + b"\x00", ko[:31], bytearray(dk[:31])]
        bad_entropy = [e[:15], e + b"\x00"]
        secrets_ = [x for k in bad_keys + bad_entropy for x in (bytes(k).hex(), base64.b64encode(k).decode(), repr(k),
                                                                repr(bytes(k)))]
        calls = []
        for k in bad_keys:
            calls += [lambda k=k: offsite.outer_key(k), lambda k=k: offsite.outer_key_id(k),
                      lambda k=k: offsite.seal_file(self.backup, self.out("w.sge"), k),
                      lambda k=k: offsite.seal_envelope(e, [dk, k], "u", 1),
                      lambda k=k: offsite.envelope_keys([k], [], set()), lambda k=k: offsite.envelope_keys([dk], [k], set()),
                      lambda k=k: crypto.seal(b"x", key=k)]
        for b in bad_entropy:
            calls += [lambda b=b: offsite.phrase_key(b), lambda b=b: offsite.words_of(b),
                      lambda b=b: offsite.seal_envelope(b, [dk], "u", 1),
                      lambda b=b: offsite.open_envelope(offsite.seal_envelope(e, [dk], "u", 1), b)]
        texts = []
        with self.assertNoLogs(level="DEBUG"):
            for call in calls:
                with self.assertRaises(Exception) as cm:
                    call()
                x = cm.exception
                texts += [str(x), repr(x), repr(x.__cause__), "" if x.__suppress_context__ else repr(x.__context__)]
        joined = "\n".join(texts)
        for sec in secrets_:
            self.assertNotIn(sec, joined)
        self.assertFalse(os.path.exists(self.out("w.sge")))

    def chain(self, x):
        """x and every exception behind it (__context__ and __cause__, recursively)."""
        out, todo = [], [x]
        while todo:
            e = todo.pop()
            if e is not None and all(e is not o for o in out):
                out.append(e)
                todo += [e.__context__, e.__cause__]
        return out

    def assertBare(self, x, secrets_):
        """x has nothing behind it, and nothing in its chain holds a secret in its args, doc, msg or object."""
        self.assertIsNone(x.__context__, repr(x))
        self.assertIsNone(x.__cause__, repr(x))
        for e in self.chain(x):
            for v in list(e.args) + [getattr(e, a, None) for a in ("doc", "msg", "object")]:
                text = v.hex() if isinstance(v, (bytes, bytearray)) else str(v)
                raw = bytes(v) if isinstance(v, (bytes, bytearray)) else b""
                for sec in secrets_:
                    self.assertNotIn(sec.hex(), text)
                    self.assertNotIn(base64.b64encode(sec).decode(), text)
                    self.assertNotIn(sec, raw)

    def test_refusals_carry_nothing_behind_them(self):
        """A refusal raised for a decrypted body that isn't the right shape is raised after its except block, so no
        exception holding that body (a JSONDecodeError's doc, a UnicodeDecodeError's object) rides along."""
        dk = crypto.keyring.load()[0]; e, _ = offsite.new_phrase(); kp = offsite.phrase_key(e)
        k1, k2 = os.urandom(32), os.urandom(32)
        b1, b2 = base64.b64encode(k1).decode(), base64.b64encode(k2).decode()
        secrets_ = [dk, kp, e, k1, k2]

        def sealed_field(raw):   # what crypto.enc would make of raw bytes, utf-8 or not
            return crypto.FIELD + base64.b64encode(crypto._seal(raw)).decode()

        metas = [sealed_field(f'["{b1}","{b2}"'.encode()),           # JSON cut short: its doc is the whole body
                 sealed_field(b"\xff" + k1 + k2),                    # not utf-8: its object is the whole body
                 crypto.enc(json.dumps({"keys": [b1, b2]})),         # not a list
                 crypto.enc(json.dumps([b1, b2[:-2] + "!="])),       # bad base64 in the list
                 crypto.enc(json.dumps([b1, base64.b64encode(k2[:31]).decode()])),   # not 32 bytes
                 crypto.enc(f'[{b1!r}]'),                            # quoted wrongly
                 crypto.enc(f'["{b1}",NaN]'),                        # a constant JSON doesn't allow
                 crypto.FIELD + "%%%not base64%%%"]
        for v in metas:
            with self.assertRaises(crypto.KeyError_) as cm:
                offsite._remembered(v)
            self.assertBare(cm.exception, secrets_)
        with self.assertRaises(crypto.KeyError_) as cm:   # damaged: crypto's own refusal, passed on as itself
            offsite._remembered(crypto.enc(f'["{b1}"]')[:-8] + "AAAAAAA=")
        for x in self.chain(cm.exception):
            self.assertIsInstance(x, (crypto.KeyError_, InvalidTag))   # nothing holding a body behind it
        dbm.init(); db = dbm.connect()
        try:
            dbm.meta_set(db, offsite.KEYS_META, metas[0])
            with self.assertRaises(crypto.KeyError_) as cm:
                offsite.remember_keys(db, set())
            self.assertBare(cm.exception, secrets_)
        finally:
            dbm.meta_set(db, offsite.KEYS_META, None); db.close()

        def env(body):
            return crypto.seal(body if isinstance(body, bytes) else json.dumps(body).encode(), key=kp)
        good = {"format": 1, "keys": [b1, b2], "updated": 1, "writer": "u"}
        bodies = [f'{{"format":1,"keys":["{b1}","{b2}"]'.encode(),           # cut short
                  b"\xff" + k1 + k2,                                         # not utf-8
                  {**good, "extra": b1},                                     # a field more
                  {**good, "format": "1"}, {**good, "format": True},         # wrong types
                  {**good, "keys": b1}, {**good, "updated": True}, {**good, "updated": -1}, {**good, "writer": ""},
                  {**good, "keys": [b1, b2[:-2] + "!="]},                    # bad base64
                  {**good, "keys": [b1, base64.b64encode(k2[:31]).decode()]},   # not 32 bytes
                  {**good, "keys": [b1, b1]},                                # a key twice
                  f'{{"format":1,"format":1,"keys":["{b1}"],"updated":1,"writer":"u"}}'.encode(),   # a field twice
                  f'{{"format":1,"keys":["{b1}"],"updated":NaN,"writer":"u"}}'.encode(),
                  ("[" * 50000).encode()]                                    # too deep
        blobs = [env(b) for b in bodies] + [flip(env(good), 30), env(good)[:-1]]
        for blob in blobs:
            with self.assertRaises(offsite.Refused) as cm:
                offsite.open_envelope(blob, e)
            self.assertBare(cm.exception, secrets_)
        for manifest in ({}, {"created": "not a time"}, {"created": 5}, None):
            with self.assertRaises(offsite.Refused) as cm:
                offsite.check_name("sanguity-backup-20261211-050000.tar.gz", manifest)
            self.assertBare(cm.exception, secrets_)
        with self.assertRaises(ValueError) as cm:
            offsite.keep(["sanguity-backup-20261399-000000.tar.gz"], datetime.date(2026, 12, 12))
        self.assertBare(cm.exception, secrets_)

    def test_no_refusal_raised_inside_an_except_block(self):
        """In offsite.py an except block only ever re-raises what it caught (a bare raise): any new exception raised
        there would carry the one being handled, and whatever it holds, in its __context__."""
        with open(os.path.join(ROOT, "server", "offsite.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        found = [f"line {n.lineno}: {ast.unparse(n)}" for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler)
                 for n in ast.walk(h) if isinstance(n, ast.Raise) and n.exc is not None]
        self.assertEqual(found, [])

    def test_no_logger_and_no_way_out(self):
        with open(os.path.join(ROOT, "server", "offsite.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertNotRegex(src, r"\blogging\b|\bprint\(")
        tree = ast.parse(src)
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
                   {f"{n.module or ''}.{a.name}".lstrip(".") for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
        self.assertFalse({"net", "socket", "http.client", "urllib.request", "ssl"} & {i.split(".")[-1] if i.startswith("net") else i for i in imported})
        # also "from .net import x", "from server import net" and any module that reaches out, by any part of its name
        out = {"net", "socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "aiohttp", "ftplib", "smtplib",
               "imaplib", "poplib", "telnetlib", "xmlrpc", "asyncio", "subprocess"}
        self.assertEqual([i for i in imported if out & set(i.split("."))], [])
        self.assertNotRegex(src, r"__import__|importlib")
        self.assertNotRegex(src, r"date\.today\(|datetime\.now\(|time\.time\(")
        self.assertEqual(netguard.violations, [])


class Place(unittest.TestCase):
    """offsite.place and offsite.sha256_of (moved from offsite_jobs for recovery too): never over a file there."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sanguity-place-", dir=TMP)
        self.src = os.path.join(self.dir, "src")
        self.dest = os.path.join(self.dir, "dest")
        with open(self.src, "wb") as f:
            f.write(b"zq7 fictional backup bytes")

    def test_placed_never_over_a_file(self):
        self.assertEqual(offsite.place(self.src, self.dest), "placed")
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o600)
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"zq7 fictional backup bytes")
        self.assertEqual(offsite.sha256_of(self.dest), hashlib.sha256(b"zq7 fictional backup bytes").hexdigest())
        self.assertEqual(offsite.place(self.src, self.dest), "same")
        other = os.path.join(self.dir, "other")
        with open(other, "wb") as f:
            f.write(b"zq7 different bytes")
        self.assertEqual(offsite.place(other, self.dest), "different")
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"zq7 fictional backup bytes")

    def test_a_link_at_dest_is_different(self):
        target = os.path.join(self.dir, "target")
        with open(target, "wb") as f:
            f.write(b"zq7 fictional backup bytes")
        os.symlink(target, self.dest)
        self.assertEqual(offsite.place(self.src, self.dest), "different")
        self.assertTrue(os.path.islink(self.dest))

    def test_copied_where_links_fail(self):
        import errno
        real_link = os.link
        calls = []

        def link_once(a, b):
            calls.append((a, b))
            if len(calls) == 1:
                raise OSError(errno.EXDEV, "cross-device link")
            return real_link(a, b)

        with mock.patch("os.link", side_effect=link_once):   # weakened: only the link fails, as across file systems
            self.assertEqual(offsite.place(self.src, self.dest), "placed")
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o600)
        with open(self.dest, "rb") as f:
            self.assertEqual(f.read(), b"zq7 fictional backup bytes")
        self.assertFalse(os.path.exists(self.dest + ".part"))

    def _no_links(self):
        import errno
        return mock.patch("os.link", side_effect=OSError(errno.EPERM, "Operation not permitted"))   # weakened: a folder without hard links (exFAT, some shares)

    def _bytes(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_placed_where_no_link_can_be_made(self):   # review 1221, I1
        with self._no_links():
            self.assertEqual(offsite.place(self.src, self.dest), "placed")
            self.assertEqual(self._bytes(self.dest), b"zq7 fictional backup bytes")
            self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o600)
            self.assertEqual(sorted(os.listdir(self.dir)), ["dest", "src"], "nothing else is left in the folder")
            self.assertEqual(offsite.place(self.src, self.dest), "same")
            other = os.path.join(self.dir, "other")
            with open(other, "wb") as f:
                f.write(b"zq7 different bytes")
            self.assertEqual(offsite.place(other, self.dest), "different")
        self.assertEqual(self._bytes(self.dest), b"zq7 fictional backup bytes")

    def test_never_over_a_file_that_came_meanwhile_without_links(self):
        real = shutil.copyfileobj

        def copied(src, out, n):
            real(src, out, n)
            with open(self.dest, "wb") as f:
                f.write(b"zq7 a backup made meanwhile")
        with self._no_links(), mock.patch("shutil.copyfileobj", copied):   # weakened: only adds a file there during the copy
            self.assertEqual(offsite.place(self.src, self.dest), "different")
        self.assertEqual(self._bytes(self.dest), b"zq7 a backup made meanwhile")
        self.assertEqual(sorted(os.listdir(self.dir)), ["dest", "src"])

    def test_a_failed_rename_leaves_nothing(self):
        import errno
        with self._no_links(), mock.patch("os.replace", side_effect=OSError(errno.EIO, "io")):   # weakened: the rename fails, as a share gone away gives
            with self.assertRaises(OSError):
                offsite.place(self.src, self.dest)
        self.assertEqual(os.listdir(self.dir), ["src"])

    def _killed_at_the_rename(self):
        """place() in a process of its own, ended at the rename with nothing tidied."""
        pid = os.fork()
        if pid == 0:
            try:
                with self._no_links(), mock.patch("os.replace", side_effect=lambda *a: os._exit(9)):   # weakened: the kill itself
                    offsite.place(self.src, self.dest)
            finally:
                os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 9)
        self.assertEqual(os.path.getsize(self.dest), 0)
        left = [n for n in os.listdir(self.dir) if n.startswith(".")]
        self.assertEqual([n.startswith(backup.OFFSITE_WORK) for n in left], [True])

    def test_what_a_kill_leaves_never_blocks_the_next_try(self):
        """Killed at the rename, it leaves the name taken by an empty file, and its copy in a folder of its own: the
        next one is placed all the same, with links or without. backup.clean_leftovers clears both, the empty file
        once it's an hour old, and nothing else."""
        self.dest = os.path.join(self.dir, "sanguity-backup-20261211-030000.tar.gz")
        for links in (False, True):
            with self.subTest(links=links):
                self._killed_at_the_rename()
                with contextlib.ExitStack() as after:
                    if not links:
                        after.enter_context(self._no_links())
                    self.assertEqual(offsite.place(self.src, self.dest), "placed")
                self.assertEqual(self._bytes(self.dest), b"zq7 fictional backup bytes")
                self.assertEqual(backup.clean_leftovers(self.dir), 1)
                self.assertEqual(sorted(os.listdir(self.dir)), sorted([os.path.basename(self.dest), "src"]))
                os.remove(self.dest)
        real, link, other = (os.path.join(self.dir, n) for n in (
            "sanguity-backup-20261210-030000.tar.gz", "sanguity-backup-20261209-030000.tar.gz", "zq7-notes.tar.gz"))
        shutil.copyfile(self.src, real)
        open(other, "wb").close()
        os.symlink(other, link)
        old = time.time() - 2 * 3600
        for p in (real, other):
            os.utime(p, (old, old))
        self._killed_at_the_rename()
        self.assertEqual(backup.clean_leftovers(self.dir), 1, "a new empty file may be one being put in place just now")
        self.assertEqual(os.path.getsize(self.dest), 0)
        os.remove(self.dest)
        self._killed_at_the_rename()
        os.utime(self.dest, (old, old))
        self.assertEqual(backup.clean_leftovers(self.dir), 2)
        self.assertEqual(sorted(os.listdir(self.dir)), sorted(["src", *(os.path.basename(p) for p in (real, link, other))]))
        self.assertEqual(self._bytes(real), b"zq7 fictional backup bytes")
        self.assertTrue(os.path.islink(link))
        self.assertEqual(offsite.place(self.src, self.dest), "placed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
