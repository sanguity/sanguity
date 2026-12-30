#!/usr/bin/env python3
"""A server, where phone mode is off: what the engine shares with the phone app answers, stores and logs as it did before
there was one. SANGUITY_PHONE isn't set here, as on every install.

Made-up data only; no app is started and nothing is contacted.

  python3 tests/test_phone_off.py
"""
import atexit, base64, contextlib, gc, json, os, pickle, select, shutil, sqlite3, subprocess, sys, tempfile, time, traceback, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-off-")
atexit.register(shutil.rmtree, TMP, True)
for name in ("SANGUITY_PHONE", "UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES"):
    os.environ.pop(name, None)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
sys.path.insert(0, ROOT)

from server import atrest, config, crypto, db as dbm, net, phone, sandbox, settings, settings_import, steady, summary, tracebacks   # noqa: E402
from server.importers import common   # noqa: E402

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


def install(folder):
    """An install in folder as a server leaves it, its key file beside its data: a database with an account, its pepper and a
    profile, and the profile's file of watch data, sealed."""
    env = {**os.environ, "SANGUITY_DATA": os.path.join(folder, "data"), "SANGUITY_KEY_FILE": os.path.join(folder, "keys", "data_key")}
    make = ("import os\nfrom server import accounts, atrest, config, crypto, db as dbm, profiles\ndbm.init(); db = dbm.connect()\n"
            "atrest.check_key(db); atrest.load_pepper(db); uid, _ = accounts.create(db, 'made-up-ada', password='copper lantern harbor quietly')\n"
            "d = os.path.join(profiles.profile_dir(profiles.create_profile(db, 'Made up', owner_id=uid)), 'watch', 'imports'); os.makedirs(d)\n"
            "crypto.write_file(os.path.join(d, '1.json'), b'{}'); db.close()")
    subprocess.run([sys.executable, "-c", make], cwd=ROOT, env=env, check=True, capture_output=True, timeout=60)
    return env


def files(folder):
    """{path: (kind and rights, when it was last written, what's in it)} of everything in folder, and folder itself."""
    out = {}
    for root, dirs, names in os.walk(folder):
        for path in [root] + [os.path.join(root, n) for n in names]:
            st = os.stat(path)
            with contextlib.nullcontext() if os.path.isdir(path) else open(path, "rb") as f:
                out[os.path.relpath(path, folder)] = (st.st_mode, st.st_mtime_ns, f and f.read())
    return out


class NeverAServer(unittest.TestCase):
    """python -m server, and server.manage, with SANGUITY_PHONE=1: refused in clear words before anything is read or made."""

    WAYS = (["server"], ["server.manage", "backup"], ["server.manage", "list"], ["server.manage", "create-user", "made-up-bo"])

    def refused(self, folder, env):
        for way in self.WAYS:
            with self.subTest(way):
                self.refuses(folder, env, way)

    def refuses(self, folder, env, way):
        was = files(folder)
        r = subprocess.run([sys.executable, "-m", *way], cwd=ROOT, capture_output=True, text=True, timeout=60,
                           env={**env, "SANGUITY_PHONE": "1", "HOST": "127.0.0.1", "PORT": "0"})
        self.assertEqual((r.returncode, r.stdout, r.stderr),
                         (1, "", "Phone mode runs only inside the phone app, never as a server. Take SANGUITY_PHONE out of the environment.\n"))
        self.assertEqual(files(folder), was)

    def test_an_install_with_records(self):
        folder = tempfile.mkdtemp(dir=TMP)
        env = install(folder)
        self.assertTrue({"data/sanguity.db", "keys/data_key", "data/profiles/1/watch/imports/1.json"} <= set(files(folder)))
        self.refused(folder, env)
        with contextlib.closing(sqlite3.connect(os.path.join(folder, "data", "sanguity.db"))) as db:
            db.execute("PRAGMA user_version = 99999")   # a newer version's: these words come first, before the database is opened
        self.refused(folder, env)

    def test_an_empty_folder(self):
        folder = tempfile.mkdtemp(dir=TMP)
        self.refused(folder, {**os.environ, "SANGUITY_DATA": os.path.join(folder, "data"), "SANGUITY_KEY_FILE": os.path.join(folder, "keys", "data_key")})
        self.assertEqual(os.listdir(folder), [])


class Started(unittest.TestCase):
    """What a server's start does with an install of its own (atrest.py, settings_import.py), and the settings file it exports."""

    def setUp(self):
        folder = tempfile.mkdtemp(dir=TMP)
        install(folder)
        data = os.path.join(folder, "data")
        self.watch = os.path.join(data, "profiles", "1", "watch", "imports", "1.json")
        p = mock.patch.multiple(config, DATA_DIR=data, DB_PATH=os.path.join(data, "sanguity.db"),   # weakened: only an install of this test's own
                                BUILD_DIR=os.path.join(data, "build"), KEY_FILE=os.path.join(folder, "keys", "data_key"))
        k = mock.patch.object(crypto, "keyring", crypto.Keyring(os.path.join(folder, "keys", "data_key")))   # weakened: its own key file
        for x in (p, k):
            x.start()
            self.addCleanup(x.stop)
        self.db = dbm.connect()
        self.addCleanup(self.db.close)

    def test_watch_data_that_cant_be_opened(self):
        """A start goes on, says so and counts it; server.manage reencrypt, after which an older key may go, stops at it."""
        os.chmod(self.watch, 0)
        self.addCleanup(os.chmod, self.watch, 0o600)
        with self.assertRaises(PermissionError):
            atrest.seal_everything(self.db)
        with self.assertLogs("sanguity", "ERROR") as said:
            self.assertEqual(atrest.seal_everything(self.db, True), {"files": 0, "fields": 0})
        self.assertEqual([r.getMessage() for r in said.records], ["a file of watch data couldn't be looked at: PermissionError: an older key can't go yet"])
        self.assertEqual(atrest.repair_state(self.db)["left"], 1)
        os.chmod(self.watch, 0o600)
        atrest.seal_everything(self.db, True)
        self.assertEqual(atrest.repair_state(self.db)["left"], 0)

    def test_watch_data_that_cant_be_opened_after_a_new_key(self):
        """A second, newer key, and the file still on the first, which the log says must stay: without it, it could never be read."""
        crypto.add_key(config.KEY_FILE)
        crypto.keyring.reset()
        os.chmod(self.watch, 0)
        self.addCleanup(os.chmod, self.watch, 0o600)
        with self.assertLogs("sanguity", "ERROR") as said:
            atrest.seal_everything(self.db, True)
        self.assertEqual([r.getMessage() for r in said.records], ["a file of watch data couldn't be looked at: PermissionError: an older key can't go yet"])
        self.assertEqual(atrest.repair_state(self.db)["left"], 1)
        os.chmod(self.watch, 0o600)
        with open(self.watch, "rb") as f:
            head = f.read(8)
        self.assertTrue(crypto.file_is_encrypted(self.watch))
        self.assertFalse(crypto.file_is_current(head), "still on the older key")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root enters any folder")   # weakened: root passes every folder mode, so the case cannot be made as root; CI does not run as root
    def test_a_folder_of_watch_data_that_cant_be_entered_stops_it(self):
        """Listed, but none of its files can be looked at: the folder's fault, not one file's."""
        imports = os.path.dirname(self.watch)
        crypto.write_file(os.path.join(os.path.dirname(imports), "daily.json"), b"{}")
        self.assertEqual(atrest.seal_everything(self.db, True), {"files": 0, "fields": 0})
        was = files(config.DATA_DIR)
        for folder in (os.path.dirname(imports), imports):
            with self.subTest(os.path.basename(folder)):
                mode = os.stat(folder).st_mode & 0o777
                os.chmod(folder, 0o400)
                try:
                    with self.assertRaises(PermissionError), self.assertNoLogs("sanguity", "ERROR"):
                        atrest.seal_everything(self.db, True)
                finally:
                    os.chmod(folder, mode)
                self.assertEqual(files(config.DATA_DIR), was)

    def test_any_other_file_that_cant_be_opened_stops_it(self):
        path = os.path.join(config.DATA_DIR, "profiles", "1", "data.json")
        crypto.write_file(path, b"{}")
        os.chmod(path, 0)
        with self.assertRaises(PermissionError):
            atrest.seal_everything(self.db, True)

    def test_watch_data_that_cant_be_written_stops_it(self):
        """Readable, so a start never leaves it in plain or on an older key: from before encryption, and as a stream on another key."""
        with open(config.KEY_FILE, "a", encoding="ascii") as f:
            f.write(line(A))
        crypto.keyring.reset()
        full = OSError(28, "full")
        for how in ("plain", "on an older key"):
            with self.subTest(how):
                if how == "plain":
                    with open(self.watch, "wb") as f:
                        f.write(b"{}")
                else:
                    with crypto.StreamWriter(self.watch, key=A) as w:
                        w.write(b"{}")
                with open(self.watch, "rb") as f:
                    whole = f.read()
                with (mock.patch.object(crypto, "write_file", side_effect=full), mock.patch.object(crypto.StreamWriter, "write", side_effect=full),   # weakened: a full disk's own error
                      self.assertRaises(OSError) as raised):
                    atrest.seal_everything(self.db, True)
                self.assertIs(raised.exception, full)
                with open(self.watch, "rb") as f:
                    self.assertEqual(f.read(), whole)
                atrest.seal_everything(self.db, True)
                self.assertEqual(crypto.read_file(self.watch), b"{}")
                with open(self.watch, "rb") as f:
                    self.assertTrue(crypto.file_is_current(f.read(8)))

    def test_a_note_of_the_environment_that_is_no_object(self):
        dbm.meta_set(self.db, settings_import.MARK, "5")
        with self.assertRaises(AttributeError):
            settings_import.take(self.db, say=lambda _: None)

    def test_an_install_setting_nested_too_deep_is_at_its_default(self):
        self.assertEqual(settings._read_rows([("instance.name", "[" * 100_000)]), ({}, {"instance.name": "its default is in force meanwhile"}))

    def test_the_units_beside_an_exports_settings(self):
        """Only where the account making it chose any; reading the file passes over them, whatever they are."""
        uid = self.db.execute("SELECT id FROM users").fetchone()[0]
        plain = settings.to_file(self.db, 1)
        self.assertEqual((plain, settings.to_file(self.db, 1, uid)), ({"_format": settings.FORMAT},) * 2)
        settings.put(self.db, "units", settings.SETTINGS["units"].default, uid=uid)
        self.assertEqual(settings.to_file(self.db, 1, uid), plain, "as reported is no choice")
        chosen = settings.put(self.db, "units", {**settings.SETTINGS["units"].default, "weight": "kg"}, uid=uid)
        self.assertEqual(settings.to_file(self.db, 1), plain)
        self.assertEqual(settings.to_file(self.db, 1, uid), {**plain, "_display": {"units": chosen}})
        for seen in ({"units": chosen}, {"units": "no units"}, 5, None):
            self.assertEqual(settings.from_file({**plain, "theme": "x", "_display": seen}), settings.from_file({**plain, "theme": "x"}), seen)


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


# what the child process is asked to do here: a module of made-up jobs, which it imports as it does the app's own
JOBS = """
import os, signal, sys, time

def says(send, *args):
    send("one")
    send({"n": 2})
    return [args, sys.flags.isolated, sys.flags.dont_write_bytecode]

def refuses(send):
    raise ValueError("The file has no Quince column.")

def crashes(send):
    raise KeyError("Qu" + "ince")

def killed(send):
    os.kill(os.getpid(), signal.SIGKILL)

def sleeps(send):
    time.sleep(60)

def grows(send):
    return len(bytearray(2 * 1024 ** 3))

def long(send, n):
    return "x" * n

def odd(send):
    import datetime
    return datetime.date(2026, 1, 2)

def lies(send, n):   # as one that a file has taken over could: on the pipe itself, past the child's own check
    import struct
    os.write(sys.modules["__main__"].out, struct.pack("<Q", n) + b"x" * 100)

def holds(send, path):
    f = open(path, "w")
    send("up")
    time.sleep(60)

def starts(send, path):   # one that holds it in its place, and would go on long after this
    import subprocess
    p = subprocess.Popen([sys.executable, "-c", "import sys, time; f = open(sys.argv[1], 'w'); print('up', flush=True); time.sleep(120)", path],
                         stdout=subprocess.PIPE, text=True)
    send(p.stdout.readline().strip())
    time.sleep(20)

def around(send):
    import resource
    return {"env": dict(os.environ), "memory": resource.getrlimit(resource.RLIMIT_AS), "leads": os.getsid(0) == os.getpid(),
            "open": sorted(int(n) for n in os.listdir("/proc/self/fd") if os.path.exists("/proc/self/fd/" + n))}
"""


@unittest.skipIf(os.name == "nt", "no child process there")   # weakened: Windows has no such child process; CI and every server run Linux, where it runs
class Child(unittest.TestCase):
    """The process a person's file is read in (server/sandbox.py)."""
    REFUSED = "This file needs more time or memory to read than this server allows."

    @classmethod
    def setUpClass(cls):
        folder = tempfile.mkdtemp(dir=TMP)
        with open(os.path.join(folder, "made_up_jobs.py"), "w", encoding="utf-8") as f:
            f.write(JOBS)
        p = mock.patch.object(sandbox, "PRELOAD", [(folder, "made_up_jobs")])   # weakened: only adds the jobs above; the child is the real one
        p.start()
        cls.addClassCleanup(p.stop)

    def refused(self, job, *args, **how):
        with self.assertRaises(sandbox.Refused) as e:
            sandbox.run("made_up_jobs:" + job, *args, **how)
        self.assertEqual((type(e.exception), str(e.exception)), (sandbox.Refused, self.REFUSED))

    def test_what_it_returns_and_says_on_the_way(self):
        heard = []
        self.assertEqual(sandbox.run("made_up_jobs:says", 1, "a", on_message=heard.append), [(1, "a"), 1, 1])
        self.assertEqual(heard, ["one", {"n": 2}])
        self.assertEqual(sandbox.run("made_up_jobs:says"), [(), 1, 1])   # nobody listens

    def test_a_refused_file(self):
        with self.assertRaises(ValueError) as e:
            sandbox.run("made_up_jobs:refuses")
        self.assertEqual((type(e.exception), str(e.exception)), (ValueError, "The file has no Quince column."))
        self.refused("grows")                       # past its memory
        self.refused("long", 64 * 1024 ** 2)        # ... and past what it may send back
        self.assertEqual((str(sandbox.Refused()), str(sandbox.Refused("Another reason."))), (self.REFUSED, "Another reason."))

    def test_one_that_ran_out_of_time(self):
        before = time.monotonic()
        self.refused("sleeps", seconds=1)
        self.assertLess(time.monotonic() - before, 30)

    def test_one_that_crashed(self):
        self.refused("killed")
        with self.assertRaises(sandbox.Crashed) as e:
            sandbox.run("made_up_jobs:crashes")
        self.assertEqual(str(e.exception), "the function raised an exception in the child process")
        self.assertIn("builtins.KeyError (its message isn't logged: it may quote records)", e.exception.child_traceback)
        logged = tracebacks.quiet_traceback(e.exception)
        self.assertIn("\n\nIn the child process it was read in:\n\n" + e.exception.child_traceback, logged)
        self.assertIn('made_up_jobs.py", line', logged)   # where in the importer
        self.assertNotIn("Quince", logged)

    def test_only_plain_values_come_back(self):
        with self.assertRaises(pickle.UnpicklingError) as e:
            sandbox.run("made_up_jobs:odd")
        self.assertEqual(str(e.exception), "datetime.date isn't a plain value")

    def test_the_same_child(self):
        given = {"PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "TZ": "UTC", "TMPDIR": TMP, "CONNECT_ALLOW_HTTP": "1",
                 "SANGUITY_DATA": "/made-up/data", "SANGUITY_KEY_FILE": "/made-up/key"}
        never = {"SMTP_PASSWORD": "p", "HTTPS_PROXY": "http://proxy.invalid:3128", "SANGUITY_TEST_TOKEN": "t", "PYTHONPATH": "/made-up"}
        with (mock.patch.dict(os.environ, given | never, clear=True),
              mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as started):   # weakened: only notes how the real one is started
            got = sandbox.run("made_up_jobs:around", on_message=lambda message: None)
        got["env"].pop("LC_CTYPE", None)   # (Python's own, in the C locale)
        self.assertEqual(got["env"], given)
        self.assertEqual(got["memory"], (1536 * 1024 ** 2,) * 2)
        self.assertIs(got["leads"], True, "a group of its own, to be stopped with whatever it started")
        self.assertEqual(got["open"][:3], [0, 1, 2])
        self.assertLessEqual(len(got["open"]), 4, "its three, and the pipe it answers on")
        started.assert_called_once()
        (command,), how = started.call_args
        self.assertEqual(command, [sys.executable, "-I", "-B", "-c", sandbox._CHILD, ROOT, str(1536 * 1024 ** 2), str(64 * 1024 ** 2)])
        self.assertEqual(how, {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "close_fds": True, "start_new_session": True, "env": given})
        self.assertEqual(sandbox.SECONDS, 600)

    def test_a_length_past_the_most_is_never_read(self):
        for n in (64 * 1024 ** 2 + 1, 1 << 40, (1 << 64) - 1):
            with self.subTest(n=n), mock.patch.object(sandbox, "_read", wraps=sandbox._read) as read:   # weakened: only notes what's asked of the pipe
                self.refused("lies", n)
                self.assertEqual([c.args[1] for c in read.call_args_list], [8], "only the length itself is read")

    def held(self):
        """(a named pipe's path, a function that waits until whoever opened it to write is gone: whether that came in time)."""
        path = os.path.join(tempfile.mkdtemp(dir=TMP), "held")
        os.mkfifo(path)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, fd)
        waiting = select.poll()
        waiting.register(fd, select.POLLIN)
        return path, lambda seconds: bool(waiting.poll(seconds * 1000))   # nothing is written to it: only its end wakes this

    def test_what_it_started_is_stopped_with_it(self):
        for seconds in (2, 10):   # longer where a busy machine hadn't started it yet
            (path, gone), heard = self.held(), []
            self.refused("starts", path, seconds=seconds, on_message=heard.append)
            if heard:
                break
        self.assertEqual(heard, ["up"])
        self.assertTrue(gone(20), "the process it started goes on")

    @unittest.skipUnless(sys.platform == "linux", "a parent-death signal is Linux's")   # weakened: the signal under test is Linux's alone; CI runs it
    def test_it_ends_with_the_server(self):
        path, gone = self.held()
        server = subprocess.Popen([sys.executable, "-c", "import sys; from server import sandbox; sandbox.PRELOAD = [(sys.argv[1], 'made_up_jobs')]; "
                                   "sandbox.run('made_up_jobs:holds', sys.argv[2], on_message=lambda m: print(m, flush=True))", sandbox.PRELOAD[0][0], path],
                                  cwd=ROOT, stdout=subprocess.PIPE, text=True)
        with server:
            try:
                self.assertEqual(server.stdout.readline(), "up\n")
                self.assertFalse(gone(0))
            finally:
                server.kill()   # no word to its child, as when the system stops it for its memory
        self.assertTrue(gone(20), "the child goes on without its server")

    def test_the_phones_reader_is_never_asked(self):
        with mock.patch.object(sandbox, "reader", side_effect=AssertionError("the phone's reader was asked")) as asked:   # weakened: only makes sure it isn't
            self.assertEqual(sandbox.run("made_up_jobs:says", seconds=30)[0], ())
            self.refused("killed", wait=5, gives_way=lambda: False, most=1)   # not even asked as the phone asks
        asked.assert_not_called()


class Read(unittest.TestCase):
    """What the importers share (server/importers/common.py)."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=TMP)
        self.path = os.path.join(self.folder, "made up.csv")
        with open(self.path, "wb") as f:
            f.write(b"\xef\xbb\xbfTest,Result\r\nZo\xc3\xab,5\n")

    def test_a_path_is_opened_as_open_does(self):
        for how in ((), ("rb",), ("r", "utf-8"), ("r", "utf-8-sig"), ("r", "latin-1"), ("r",)):
            with common.opened(self.path, *how) as ours, open(self.path, how[0] if how else "rb", encoding=how[1] if how[1:] else None) as its:
                self.assertEqual([getattr(ours, k, None) for k in ("name", "mode", "encoding", "errors", "newlines")],
                                 [getattr(its, k, None) for k in ("name", "mode", "encoding", "errors", "newlines")])
                self.assertIs(type(ours), type(its))
                self.assertEqual(ours.read(), its.read())
        for bad in (os.path.join(self.folder, "none.csv"), self.folder):
            for how in ("rb", "r"):
                with self.assertRaises(OSError) as its:
                    open(bad, how)
                with self.assertRaises(OSError) as ours:
                    common.opened(bad, how)
                self.assertEqual((type(ours.exception), str(ours.exception)), (type(its.exception), str(its.exception)))

    def test_a_paths_size_and_name(self):
        self.assertEqual((common.file_size(self.path), common.file_name(self.path)), (os.path.getsize(self.path), "made up.csv"))
        self.assertEqual([common.is_file(p) for p in (self.path, self.folder, self.path + "x")], [True, False, False])
        with self.assertRaises(FileNotFoundError):
            common.file_size(self.path + "x")

    def test_the_servers_names_for_them(self):
        from server import handed
        self.assertEqual((handed.opened, handed.size, handed.Handed, handed.Unreadable),
                         (common.opened, common.file_size, common.Handed, common.Unreadable))

    def test_a_span_is_read_to_its_end_and_never_past_it(self):
        with open(self.path, "rb") as f:
            with common.opened(common.Handed(f.fileno(), 3, 4, "a/b.csv")) as span:
                self.assertEqual((span.read(), span.read()), (b"Test", b""))
            with self.assertRaises(common.Unreadable), common.opened(common.Handed(f.fileno(), 3, 4000, "b.csv")) as span:
                span.read()

    def json(self, raw):
        path = os.path.join(self.folder, "made-up.json")
        with open(path, "wb") as f:
            f.write(raw)
        return path

    def test_json_is_read_and_refused_in_the_same_words(self):
        spent = [7]
        path = self.json(b'\xef\xbb\xbf{"a": [1.5, "Zo\xc3\xab"]}')
        self.assertEqual(common.load_json(path, "a.json", spent), {"a": [1.5, "Zoë"]})
        self.assertEqual(spent, [7 + common.json_cost(path)])
        for do in (lambda: common.load_json(path, "a/b.json", [512 * 1024 ** 2]), lambda: common.load_json(self.json(b"[" + b"[]," * 9_000_000 + b"[]]"), "a/b.json")):
            with self.assertRaises(common.TooLarge) as e:
                do()
            self.assertEqual(str(e.exception), "a/b.json would take more of the server's memory to read than a health record does (with the JSON "
                                               "before it, over 512 MB), so the upload was not read.")
        with self.assertRaises(json.JSONDecodeError) as e:
            common.load_json(self.json(b"{"), "a.json")
        self.assertEqual(str(e.exception), "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)")
        self.assertRaises(FileNotFoundError, common.load_json, self.path + "x", "x")

    def test_what_is_left_out_is_said_where_it_is_met(self):
        warnings, kinds = ["before"], {}
        left = common.LeftOut(warnings, kinds)
        left.add("Line 3: no date, left out.", 1, "result has no date", "results have no date", names=["a/labs.csv"])
        self.assertEqual(warnings, ["before", "Line 3: no date, left out."])
        left.add(None, 2, "letter has no date", "letters have no date", each=["One", "Two"])
        left.add("Line 9: no date, left out.", None, "Said by a phone alone.")
        left.say()
        self.assertEqual((warnings, kinds), (["before", "Line 3: no date, left out.", "Line 9: no date, left out."], {}))

    def test_an_importers_notes_change_nothing(self):   # nobody listens, as on a server
        self.assertEqual((common.took("a"), common.passed_over("b"), common.unsure("c")), (None, None, None))
        self.assertEqual((common.told("a.csv", "Not read: made up."), common.told("a.csv")), ("Not read: made up.", None))
        self.assertEqual(common.column("Date\u202e"), "Date\u202e")   # as the file has it, without quotes

    def test_a_date_without_a_day_adds_no_key(self):
        want = {"name": "Allergy: Penicillin (Hives)", "type": "Allergy"}
        for more in ({}, {"written": "2010"}, {"written": "2010-03"}, {"written": "20100304"}):
            got = common.allergy("Penicillin", ["Hives"], date="2010-01-01", **more)
            self.assertNotIn("dated", got)
            self.assertEqual({k: got[k] for k in want}, want)
            self.assertEqual(got, common.allergy("Penicillin", ["Hives"], date="2010-01-01"))
        self.assertEqual(common.dated("2010-01-01", "2010"), {})

    def test_a_bound_is_read_and_converted_as_before(self):
        self.assertEqual([(common.comparator(t), common.value_number(t)) for t in ("<0.5", "=<5", "≥ 60", "> OR = 60", "7", "")],
                         [("<", 0.5), ("<=", 5), (">=", 60), (">=", 60), ("", 7), ("", None)])
        point = {"v": 5.0, "text": "<5.0", "lo": None, "hi": None}   # a result in another unit, on the summary's page
        self.assertEqual(summary.convert(point, "mg/dL", "mg/L", 10, 0)["text"], "<50.0")

    def test_the_lab_names_file(self):
        self.addCleanup(common._aliases_file.cache_clear)
        for text, error in ((None, FileNotFoundError), ("{", json.JSONDecodeError)):
            path = os.path.join(self.folder, "names.json")
            if text is not None:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
            common._aliases_file.cache_clear()
            with mock.patch.object(common, "LAB_ALIASES_FILE", path), self.assertRaises(error) as e:   # weakened: only another file's place
                common._aliases_file()
            if text is None:
                self.assertEqual(str(e.exception), f"[Errno 2] No such file or directory: {path!r}")
        common._aliases_file.cache_clear()
        with open(os.path.join(ROOT, "lab-aliases.json"), encoding="utf-8") as f:
            self.assertEqual(common._aliases_file(), json.load(f))


if __name__ == "__main__":
    unittest.main()
