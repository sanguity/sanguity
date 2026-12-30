#!/usr/bin/env python3
"""A server, where phone mode is off: what the engine shares with the phone app answers, stores and logs as it did before
there was one. SANGUITY_PHONE isn't set here, as on every install.

Made-up data only; no app is started and nothing is contacted.

  python3 tests/test_phone_off.py
"""
import atexit, base64, gc, json, os, shutil, subprocess, sys, tempfile, traceback, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-off-")
atexit.register(shutil.rmtree, TMP, True)
for name in ("SANGUITY_PHONE", "UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES"):
    os.environ.pop(name, None)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
sys.path.insert(0, ROOT)

from server import config, crypto, db as dbm, net, phone, steady, tracebacks   # noqa: E402

A, B = bytes(range(32)), bytes(range(32, 64))


def line(key):
    return base64.b64encode(key).decode() + "\n"


class Switch(unittest.TestCase):
    def test_only_1_turns_it_on(self):
        for value, on in ((None, False), ("", False), ("0", False), ("true", False), ("1", True)):
            env = {k: v for k, v in os.environ.items() if k != "SANGUITY_PHONE"} | ({} if value is None else {"SANGUITY_PHONE": value})
            r = subprocess.run([sys.executable, "-c", "from server import config; print(config.PHONE)"], cwd=ROOT, env=env, capture_output=True, text=True)
            self.assertEqual((r.stdout.strip(), r.stderr), (str(on), ""), value)

    def test_a_servers_upload_limits(self):
        self.assertIs(config.PHONE, False)
        self.assertEqual([config.setting(n) for n in ("UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES")], [4096, 16384, 20000])


class Phone(unittest.TestCase):
    """What server/phone.py answers a server that asks it."""

    def test_no_zone_and_nothing_held_back(self):   # without a look at the database: there's none here
        self.assertIsNone(phone.zone(None))
        self.assertIsNone(phone.zone(None, 5))
        self.assertIs(phone.may_clear(), True)
        self.assertIs(phone.sound(), True)
        self.assertIs(phone.faulty(), False)

    def test_a_fault_a_phone_would_have_found_holds_nothing_back(self):
        """Whatever a check would have said, with a database there: a server makes none, and doesn't open it to ask."""
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "made-up.db")
        with open(path, "wb") as f:
            f.write(b"not a database")
        never = AssertionError("the database was checked")
        for found in (False, None):
            with (self.subTest(found=found), mock.patch.object(config, "DB_PATH", path),   # weakened: only a file of this test's own
                  mock.patch.object(phone, "_sound", found),   # weakened: what a phone's check would have left there
                  # weakened: the check, and what asks whether one is due (before its thread), only made to fail if a server gets there
                  mock.patch.multiple(phone, _mended=mock.Mock(side_effect=never), _opened=mock.Mock(side_effect=never),
                                      _due=mock.Mock(side_effect=never))):
                self.assertIs(phone.may_clear(), True)
                self.assertIs(phone.sound(), True)
                self.assertIs(phone.sound(mend=True), True)
                self.assertIs(phone.faulty(), False)

    def test_an_error_goes_on_up(self):
        def fails(*_):
            raise ValueError("made up")
        for do in (lambda: phone.past(fails, 1, default="passed"), lambda: phone.step(fails, 1), lambda: phone.clean_up(fails),
                   lambda: phone.clean_up(fails, may=False)):
            with self.assertRaisesRegex(ValueError, "^made up$"):
                do()
        self.assertEqual((phone.past(max, 1, 2), phone.step(max, 1, 2), phone.clean_up(lambda: 3)), (2, 2, 3))
        with self.assertNoLogs("sanguity"):
            phone.passed_over("ValueError")
        self.assertIs(phone.sound(), True)

    def test_no_person_folder_or_session(self):
        with mock.patch.object(dbm, "meta_get", side_effect=AssertionError("the database was asked")):   # weakened: only makes sure it isn't
            self.assertIsNone(phone.on_start(None))
            self.assertIsNone(phone.follow_folder(None))
            with self.assertLogs("sanguity", "ERROR"), self.assertRaises(phone.PhoneBroken):
                phone.session(None)


class Steady(unittest.TestCase):
    ODD = [None, True, 0, -1, 1.0, 0.1, 1e-7, 1e22, 10**30, float("inf"), "", "Zoë “ß” 日本 🩸 \u2028 \x00 \" \\ </script>", [], {}, [[]], {"": {}},
           {"b": 1, "a": [1.5, {"ö": None, "d": [{}, [], ""]}]}, {1: "one", None: 2, True: 3, 2.5: 4}, (1, (2, 3)),
           {"labs": [{"name": f"Test {n}", "pts": [[n, n / 7]] * 3} for n in range(2500)]}, list(range(5000)), {str(n): n for n in range(5000)}]
    HOW = [{}, {"separators": (",", ":"), "ensure_ascii": False}, {"separators": (",", ":")}, {"ensure_ascii": False}, {"indent": 1}]

    def test_dumps_is_json_dumps(self):
        for obj in self.ODD:
            for how in self.HOW:
                self.assertEqual(steady.dumps(obj, **how), json.dumps(obj, **how))
        for obj in self.ODD[-4:] + [{"b": 1, "a": {"d": 1, "c": 2}}]:
            how = {"separators": (",", ":"), "sort_keys": True}
            self.assertEqual(steady.dumps(obj, **how), json.dumps(obj, **how))
        round_and_round = []
        round_and_round.append(round_and_round)
        for bad in ({1, 2}, {(1, 2): 3}, b"x", round_and_round):
            for do in (steady.dumps, json.dumps):
                self.assertRaises((TypeError, ValueError), do, bad)
        self.assertRaises(ValueError, steady.dumps, float("nan"), allow_nan=False)

    def test_loads_is_json_loads(self):
        for text in ('{"b": 1, "a": [1.5, {"b": null}], "b": 2}', b'{"a": "Zo\xc3\xab"}', "[]", "1e400", '"\\ud800"'):
            self.assertEqual(steady.loads(text), json.loads(text))
        for bad in ("", "{", '{"a": 1,}'):
            with self.subTest(bad), self.assertRaises(json.JSONDecodeError) as its:
                steady.loads(bad)
            with self.assertRaises(json.JSONDecodeError) as jsons:
                json.loads(bad)
            self.assertEqual(str(its.exception), str(jsons.exception))

    def test_garbage_is_looked_for_as_ever(self):
        before, frozen = list(gc.callbacks), gc.get_freeze_count()
        steady.start()
        steady.all()
        gc.collect()
        self.assertEqual((gc.callbacks, gc.get_freeze_count()), (before, frozen))
        steady.stop()
        self.assertEqual((gc.callbacks, gc.get_freeze_count()), (before, frozen))


class KeyFile(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(dir=TMP), "data_key")

    def read(self, text):
        with open(self.path, "wb") as f:
            f.write(text.encode() if isinstance(text, str) else text)
        return crypto.Keyring(self.path).load()

    def test_its_keys(self):
        self.assertEqual(self.read(line(A)), (A, {crypto.key_id(A): A}))
        current, keys = self.read("# the new one first\n" + line(B) + "\n  " + line(A))
        self.assertEqual((current, keys), (B, {crypto.key_id(B): B, crypto.key_id(A): A}))
        self.assertEqual(self.read(line(A) * 2), (A, {crypto.key_id(A): A}))   # a line there twice was never an error

    def test_read_once_until_a_reset(self):
        self.read(line(A))
        ring = crypto.Keyring(self.path)
        ring.load()
        self.read(line(B))
        self.assertEqual(ring.load()[0], A)
        ring.reset()
        self.assertEqual(ring.load()[0], B)

    def test_a_missing_short_or_damaged_one(self):
        with self.assertRaises(crypto.KeyError_) as e:
            crypto.Keyring(self.path).load()
        self.assertEqual(str(e.exception), f"No encryption key at {self.path}.")
        for text in ("", "# only a comment\n", line(A[:31]), line(A) + line(B[:16]), line(A + b"x")):
            with self.subTest(text), self.assertRaises(crypto.KeyError_) as e:
                self.read(text)
            self.assertEqual(str(e.exception), f"{self.path} must hold one or more 256-bit keys, base64, one per line.")
        for text in (line(A)[:-3], b"\xff\xfe" + line(A).encode()):
            with self.subTest(text), self.assertRaises(crypto.KeyError_) as e:
                self.read(text)
            self.assertTrue(str(e.exception).startswith(f"Can't read the encryption key at {self.path}: "), e.exception)
        os.remove(self.path)
        os.mkdir(self.path)
        with self.assertRaises(crypto.KeyError_) as e:
            crypto.Keyring(self.path).load()
        self.assertTrue(str(e.exception).startswith(f"Can't read the encryption key at {self.path}: "), e.exception)


class HandedOver(unittest.TestCase):
    """The key list the phone app gives in place of a file (Keyring.hand_over)."""

    def test_an_empty_too_long_or_repeated_list_is_refused(self):   # never quoted, and those there stay
        ring = crypto.Keyring(os.path.join(TMP, "no-such-key"))
        ring.hand_over([A])
        secret = b"SECRETSECRETSECRETSECRETSECRET!"   # 31 bytes, made up
        for bad in ([], [i.to_bytes(32) for i in range(65)], [secret + b"x"] * 2, [secret + b"x", A, secret + b"x"], [secret], [A, secret],
                    [None], ["SECRET"], secret + b"x", "SECRET", 7):
            with self.assertRaises(ValueError) as e:
                ring.hand_over(bad)
            self.assertNotIn("SECRET", str(e.exception))
            self.assertEqual(ring.load(), (A, {crypto.key_id(A): A}))
        most = [i.to_bytes(32) for i in range(64)]
        ring.hand_over(most)
        self.assertEqual((ring.load()[0], len(ring.load()[1])), (most[0], 64))

    def test_taken_back_the_file_is_read_again(self):
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "data_key")
        with open(path, "w", encoding="ascii") as f:
            f.write(line(A))
        ring = crypto.Keyring(path)
        ring.hand_over([B])
        ring.reset()
        self.assertEqual(ring.load()[0], B)
        ring.hand_over(None)
        self.assertEqual(ring.load()[0], A)


class Database(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(dir=TMP)
        p = mock.patch.object(config, "DB_PATH", os.path.join(folder, "made-up.db"))   # weakened: only a database of this test's own
        p.start()
        self.addCleanup(p.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT)")

    def test_a_connection_waits_and_saves_as_before(self):
        asked = {p: self.db.execute(f"PRAGMA {p}").fetchone()[0]
                 for p in ("busy_timeout", "foreign_keys", "secure_delete", "fullfsync", "checkpoint_fullfsync")}
        self.assertEqual(asked, {"busy_timeout": 10000, "foreign_keys": 1, "secure_delete": 1, "fullfsync": 0, "checkpoint_fullfsync": 0})

    def test_metas_statements_are_the_same(self):
        said = []
        self.db.set_trace_callback(said.append)
        dbm.meta_set(self.db, "k", "1")
        dbm.meta_set(self.db, "k", "2")
        self.assertEqual(dbm.meta_get(self.db, "k"), "2")
        dbm.meta_set(self.db, "k", None)
        self.assertIsNone(dbm.meta_get(self.db, "k"))
        put = "INSERT INTO meta(k, v) VALUES('k', '{}') ON CONFLICT(k) DO UPDATE SET v=excluded.v"
        get = "SELECT v FROM meta WHERE k='k'"
        self.assertEqual(said, [put.format(1), put.format(2), get, "DELETE FROM meta WHERE k='k'", get])

    def test_a_transaction_saves_undoes_and_notes_nothing(self):
        after = []
        for around in (dbm.transaction, dbm.step):
            with around(self.db):
                dbm.meta_set(self.db, around.__name__, "kept")
                dbm.after_commit(self.db, lambda: after.append(self.db.in_transaction))
            with self.assertRaises(KeyError), around(self.db):
                dbm.meta_set(self.db, around.__name__, "lost")
                raise KeyError("made up")
            self.assertEqual(dbm.meta_get(self.db, around.__name__), "kept")
            self.assertIsNone(dbm.saved.get())
        self.assertEqual(after, [False, False])


class Outside(unittest.TestCase):
    """The permits and the proxy are asked, as ever: nothing is refused for being a phone's."""

    def test_the_rules_decide(self):
        permit, asked = mock.Mock(purpose="made-up"), []
        with mock.patch.object(net, "POLICY", lambda *a: asked.append(a)):   # weakened: only listens to what's asked of outside.py's
            net.policy(permit, "lab.example.org")
        self.assertEqual(asked, [("made-up", "lab.example.org")])
        with mock.patch.object(net, "POLICY", lambda *a: "Switched off."):   # weakened: a refusal of its own, to see it reach the caller
            with self.assertRaisesRegex(net.Refused, "^Switched off.$"):
                net.policy(permit, "lab.example.org")

    def test_the_proxy_is_asked_for(self):
        with mock.patch.object(net, "PROXY", mock.Mock(return_value=None)) as proxy:   # weakened: stands for no proxy set
            self.assertIs(net.proxy_answers(), True)
        proxy.assert_called_once_with()


class Logged(unittest.TestCase):
    def test_a_traceback_says_where_and_never_what(self):
        def first():
            raise KeyError("Quince")
        try:
            try:
                first()
            except KeyError as e:
                raise ValueError("Quince again") from e
        except ValueError as e:
            err = e

        def one(e, name):
            frames = "".join(traceback.format_list(traceback.extract_tb(e.__traceback__)))
            return f"Traceback (most recent call last):\n{frames}builtins.{name} (its message isn't logged: it may quote records)"
        said = tracebacks.quiet_traceback(err)
        at = said.index(one(err.__cause__, "KeyError")), said.index(one(err, "ValueError"))   # the first one raised first
        self.assertLess(*at)
        self.assertEqual(said.count("Traceback (most recent call last)"), 2)
        err.__cause__, err.__suppress_context__ = None, True
        self.assertNotIn("KeyError (its", tracebacks.quiet_traceback(err))


if __name__ == "__main__":
    unittest.main()
