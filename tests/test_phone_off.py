#!/usr/bin/env python3
"""A server, where phone mode is off: what the engine shares with the phone app answers, stores and logs as it did before
there was one. SANGUITY_PHONE isn't set here, as on every install.

Made-up data only; the app is started without its workers, so nothing is contacted.

  python3 tests/test_phone_off.py
"""
import asyncio, atexit, base64, contextlib, gc, io, json, logging, os, pickle, select, shutil, sqlite3, subprocess, sys, tempfile, time, traceback, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-phone-off-")
atexit.register(shutil.rmtree, TMP, True)
for name in ("SANGUITY_PHONE", "UPLOAD_MAX_FILE_MB", "UPLOAD_MAX_TOTAL_MB", "UPLOAD_MAX_FILES"):
    os.environ.pop(name, None)
os.environ.update(SANGUITY_DATA=os.path.join(TMP, "data"), SANGUITY_RECORDS=os.path.join(TMP, "records"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402
from starlette.requests import Request   # noqa: E402
from starlette.responses import StreamingResponse   # noqa: E402
from starlette.websockets import WebSocketDisconnect   # noqa: E402

from server import accounts, atrest, config, crypto, db as dbm, doc_add, history, jobs, main, net, once, phone, phone_add, phone_export, phone_more, phone_overview, phone_timeline, phone_words, profiles, ready, records, route_policy, sandbox, settings, settings_import, steady, summary, tracebacks, uploads   # noqa: E402
from server.importers import common   # noqa: E402
import given   # noqa: E402  (a setting as the app holds it)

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


PASSWORD = "copper lantern harbor quietly"   # made up
WRITE = {"X-Sanguity": "1"}
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
    PNG = f.read()
# the phone app's own addresses (server/routes_phone*.py): no server has one of them
PHONES = [*("/api/phone/" + x for x in ("backup", "backup/password", "backup/done", "reminders", "reading/stop", "scan/done")),
          *("/api/profiles/{pid}/phone/" + x for x in (
              "add", "scan", "words", "timeline", "records/e1", "records/1", "documents", "documents/1", "documents/1/pages", "documents/1/pages/1", "documents/1/copy",
              "documents/1/copy/done", "labs", "labs/sodium", "medications", "medications/m1", "medications/m1/taking", "medications/taking/1",
              "medications/m1/schedule", "medications/m1/schedule/1", "doses", "doses/1", "changes", "also", "profile", "export", "overview", "type")),
          *("/api/profiles/{pid}/jobs/1/" + x for x in ("review", "add", "keep"))]


@contextlib.contextmanager
def started():
    """The app as a server has it, started on this file's own folder, without its workers."""
    with mock.patch.object(main, "background_workers", lambda: []), TestClient(main.app, raise_server_exceptions=False) as client:   # weakened: nothing contacts anyone
        yield client


@contextlib.contextmanager
def said_in(name):
    """What the logger says meanwhile, each line as it's written."""
    out, handler = [], logging.StreamHandler(heard := io.StringIO())
    logger = logging.getLogger(name)
    logger.addHandler(handler)
    try:
        yield out
    finally:
        logger.removeHandler(handler)
        out += heard.getvalue().splitlines()


class Doors(unittest.TestCase):
    """What answers on a server, and what each other mode lets through (main.py, route_policy.py), is what's listed in fixtures/server-routes.txt."""

    FILE = os.path.join(ROOT, "tests", "fixtures", "server-routes.txt")
    MODES = ("demo", "sharing", "updating")
    ASK = """if True:
        import sys
        from server import config, main, route_policy as rp
        def every(routes):
            for r in routes:
                yield from every(r.original_router.routes) if hasattr(r, "original_router") else [r]
        for r in every(main.app.routes):
            for m in sorted(getattr(r, "methods", None) or ["*"]):
                said = [f"{mode} {rp.verdict(mode, m, r.path).name}" for mode in sys.argv[1:]] if r.path.startswith("/api/") else ["a page"]
                print(m, r.path, r.name, "|", ", ".join(said))
        for mode in sys.argv[1:]:
            print(mode, "serves", *sorted(rp.MODES[mode].pages), *(f"{d}*" for d in rp.MODES[mode].dirs))
        assert config.PHONE is False and not [n for n in sys.modules if n.startswith("server.routes_phone")]
        """

    def test_the_routes_and_who_is_let_through(self):
        with open(self.FILE, encoding="utf-8") as f:
            want = f.read().splitlines()
        for value in (None, "", "0"):
            env = {k: v for k, v in os.environ.items() if k != "SANGUITY_PHONE"} | {"SANGUITY_SERVE_STATIC": "1"} | ({} if value is None else {"SANGUITY_PHONE": value})
            r = subprocess.run([sys.executable, "-c", self.ASK, *self.MODES], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            got = r.stdout.splitlines()
            with self.subTest(SANGUITY_PHONE=value):
                self.assertEqual([x for x in got if x not in want], [], "new on a server, or changed (if meant: tests/fixtures/server-routes.txt)")
                self.assertEqual([x for x in want if x not in got], [], "gone from a server, or changed")
                self.assertEqual(got, want, "asked in another order")

    def test_a_server_doesnt_load_the_phones_review_of_an_import(self):
        env = {k: v for k, v in os.environ.items() if k != "SANGUITY_PHONE"}
        ask = ("import sys; from server import main; print(*sorted(n for n in sys.modules if n in "
               "('server.phone_keep', 'server.phone_try', 'server.phone_move', 'server.phone_review', 'server.routes_phone_review')))")
        r = subprocess.run([sys.executable, "-c", ask], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stderr[-2000:])

    def test_a_server_doesnt_load_what_the_phone_types_in(self):
        """The addresses of a person's own medication are a server's too: each is routes_meds' alone there. In phone mode the phone's comes first."""
        ask = """if True:
            import sys
            from server import main
            def every(routes):
                for r in routes:
                    yield from every(r.original_router.routes) if hasattr(r, "original_router") else [r]
            print(*sorted(n for n in sys.modules if n in ("server.phone_type", "server.phone_own", "server.phone_schedule", "server.phone_taking",
                                                          "server.routes_phone_type", "server.routes_phone_own")))
            for r in every(main.app.routes):
                if "/medications/own" in r.path:
                    print(*sorted(r.methods), r.path, r.endpoint.__module__)
            """
        at = "/api/profiles/{pid}/medications/own"
        its = lambda module: [f"POST {at} {module}", f"PUT {at}/{{eid}} {module}", f"DELETE {at}/{{eid}} {module}"]   # noqa: E731
        env = {k: v for k, v in os.environ.items() if k != "SANGUITY_PHONE"}
        for more, first, want in (({}, "", its("server.routes_meds")), ({"SANGUITY_PHONE": "1"}, "server.phone_own", its("server.routes_phone_own") + its("server.routes_meds"))):
            with self.subTest(**more):
                r = subprocess.run([sys.executable, "-c", ask], cwd=ROOT, env=env | more, capture_output=True, text=True, timeout=120)
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                loaded, *said = r.stdout.splitlines()
                self.assertEqual(loaded, "") if not first else self.assertIn(first, loaded.split())
                self.assertEqual(said, want)

    def test_a_server_doesnt_load_the_phones_more_export_or_overview(self):
        env = {k: v for k, v in os.environ.items() if k != "SANGUITY_PHONE"}
        ask = "import sys; from server import main; print(*sorted(n for n in sys.modules if n in ('server.phone_more', 'server.phone_export', 'server.phone_overview')))"
        r = subprocess.run([sys.executable, "-c", ask], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""), r.stderr[-2000:])

    def test_no_other_mode_on_a_server(self):
        """Its own listeners' marks are as ever; the phone's is in no table, and nothing a request says is a mark."""
        self.assertIsNone(route_policy.mode_of({}))
        self.assertIsNone(route_policy.mode_of({"headers": [(b"sanguity.listener", b"phone")]}))
        self.assertEqual(route_policy.mode_of({route_policy.LISTENER: "sharing"}), "sharing")
        self.assertNotIn(route_policy.mode_of({route_policy.LISTENER: "phone"}), route_policy.MODES)
        self.assertEqual(route_policy.unclassified("demo", main.app), (set(), set()))

    def test_the_workers(self):
        from server import backup_jobs, jobs, notify, ocr, offsite_jobs, sync, updater
        from server.directory import update
        self.assertEqual(main.background_workers(), [jobs, sync, backup_jobs, updater, offsite_jobs, notify, update, ocr])


class Asked(unittest.TestCase):
    """A server's answers, to everyone who can ask: nobody, someone else's account, a viewer, an owner and an admin."""

    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(started())
        cls.db = dbm.connect()
        cls.addClassCleanup(cls.db.close)
        uids = {who: accounts.create(cls.db, f"made-up-{who}", password=PASSWORD, is_admin=who == "admin")[0] for who in ("stranger", "viewer", "owner", "admin")}
        cls.uids, cls.pid = uids, profiles.create_profile(cls.db, "Made up", owner_id=uids["owner"])
        cls.db.execute("INSERT INTO memberships(profile_id, user_id, role) VALUES(?, ?, 'viewer')", (cls.pid, uids["viewer"]))
        cls.who = {"nobody": TestClient(main.app, raise_server_exceptions=False)}
        for name in uids:
            cls.who[name] = c = TestClient(main.app, raise_server_exceptions=False)
            assert c.post("/api/login", json={"username": f"made-up-{name}", "password": PASSWORD}, headers=WRITE).status_code == 200
        cls.owner = cls.who["owner"]

    def test_a_phones_address_is_no_address(self):
        """Each answers what one that never was does, to the byte, whoever asks and however."""
        for path in PHONES:
            known = path.format(pid=self.pid)
            never = known.replace("/phone/", "/never/") if "/phone/" in known else known.rsplit("/", 1)[0] + "/never"
            for who, c in self.who.items():
                for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
                    for heads in (WRITE, {}, {**WRITE, "sanguity.listener": "phone", "X-Sanguity-Once": "a-made-up-key"}):
                        got, want = (c.request(method, p, headers=heads, json={}) for p in (known, never))
                        said = [(r.status_code, r.content, sorted((k, v) for k, v in r.headers.items() if k != "date")) for r in (got, want)]
                        self.assertEqual(*said, (who, method, path))
                        self.assertIn(got.status_code, (404, 403 if heads == {} else 404), (who, method, path))

    def marked(self, c):
        async def app(scope, receive, send):
            await main.app({**scope, route_policy.LISTENER: "phone"}, receive, send)
        got = TestClient(app, raise_server_exceptions=False)
        got.cookies = c.cookies
        return got

    def test_the_phones_mark_opens_nothing(self):
        before = self.db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        for who, c in self.who.items():
            its = self.marked(c)
            for method, path in (("GET", "/api/me"), ("POST", "/api/profiles"), ("GET", f"/api/profiles/{self.pid}/imports"), ("DELETE", f"/api/profiles/{self.pid}")):
                self.assertEqual(its.request(method, path, headers=WRITE, json={"name": "Ben", "confirm_name": "Made up"}).status_code, 404, (who, method, path))
            with self.assertRaises(WebSocketDisconnect) as closed, its.websocket_connect("/api/me"):
                pass
            self.assertEqual(closed.exception.code, 1008)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], before)
        with self.assertRaises(WebSocketDisconnect) as closed, self.owner.websocket_connect("/api/me"):   # unmarked: as ever, there's none
            pass
        self.assertEqual(closed.exception.code, 1000)

    def test_no_session_by_a_mark(self):
        cookie = [(b"cookie", "; ".join(f"{k}={v}" for k, v in self.owner.cookies.items()).encode())]
        scope = {"type": "http", "method": "GET", "path": "/api/me", "scheme": "http", "query_string": b"", "headers": cookie, "client": ("127.0.0.1", 1)}
        self.assertEqual(main._session(Request(scope), self.db)["id"], self.uids["owner"])
        self.assertIsNone(main._session(Request({**scope, route_policy.LISTENER: "phone"}), self.db))

    def test_me(self):
        self.assertEqual(self.who["nobody"].get("/api/me").status_code, 401)
        for who, uid in self.uids.items():
            r = self.who[who].get("/api/me")
            me = r.json()
            self.assertEqual((r.status_code, list(me)), (200, [
                "user", "two_factor_required", "reauth_minutes", "session", "may_create_profiles", "profiles", "household_start", "password_min", "session_ends",
                "session_left", "session_idle_end", "connected_sources", "sign_in_provider", "version", "label", "stage", "instance_name", "update", "updated",
                "updating", "update_ended", "calendar_feeds", "https_address", "backups_late", "offsite_kept"]))
            self.assertEqual((me["user"]["id"], me["user"]["is_admin"]), (uid, who == "admin"))
            self.assertEqual([(list(p), p["id"], p["role"], p["members"]) for p in me["profiles"]],
                             [(["id", "name", "role", "members", "demo", "empty"], self.pid, who, 2)] if who in ("viewer", "owner") else [])

    def test_something_damaged_is_an_error(self):   # as ever: a phone's answer would go on without it
        with mock.patch.object(accounts, "has_second_factor", side_effect=ValueError("made up")):   # weakened: a value that can't be read
            self.assertEqual(self.owner.get("/api/me").status_code, 500)

    def test_whose_a_profile_is(self):
        want = {"nobody": 401, "stranger": 404, "viewer": 200, "owner": 200, "admin": 404}
        self.assertEqual({who: c.get(f"/api/profiles/{self.pid}/imports").status_code for who, c in self.who.items()}, want)
        self.assertEqual({who: main.role_of(self.db, uid, self.pid) for who, uid in self.uids.items()}, {"stranger": None, "viewer": "viewer", "owner": "owner", "admin": None})
        # one that's gone and still has someone's access: no such profile
        try:
            with contextlib.closing(sqlite3.connect(config.DB_PATH, isolation_level=None)) as db:
                db.execute("INSERT INTO memberships(profile_id, user_id, role) VALUES(9999, ?, 'viewer')", (self.uids["stranger"],))
            self.assertEqual(self.owner.get("/api/profiles/9999/imports").status_code, 404)
        finally:
            self.db.execute("DELETE FROM memberships WHERE profile_id=9999")

    def test_a_session_that_ended(self):
        s = self.db.execute("SELECT id, user_id FROM sessions WHERE user_id=?", (self.uids["owner"],)).fetchone()
        self.assertIsNone(main._session_still(self.db, s["user_id"], s["id"]))
        for uid, sid in ((self.uids["viewer"], s["id"]), (s["user_id"], 0), (s["user_id"], 10 ** 6)):
            with self.assertRaises(main.HTTPException) as e:
                main._session_still(self.db, uid, sid)
            self.assertEqual((e.exception.status_code, e.exception.detail), (401, "Not signed in."))

    def test_a_profile_made_named_and_removed(self):
        c = self.owner
        for name in ("", "x" * 81):
            r = c.post("/api/profiles", json={"name": name}, headers=WRITE)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": "Profile names are 1 to 80 characters."}))
        pids = [c.post("/api/profiles", content=body, headers={**WRITE, "Content-Type": "application/json"}).json()["id"]
                for body in ('{"name": "Bo"}', '{"name": "Bo", "x": NaN}')]   # (two of one name, and what a phone couldn't keep passed over)
        self.assertEqual(c.patch(f"/api/profiles/{pids[0]}", json={"name": "Made up"}, headers=WRITE).status_code, 200)
        self.assertEqual(self.who["admin"].request("DELETE", f"/api/profiles/{pids[1]}", json={"confirm_name": "Bo"}, headers=WRITE).status_code, 404)
        for pid, name in zip(pids, ("Made up", "Bo")):
            r = c.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": name}, headers=WRITE)
            self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "unlinked_build": False, "lab_matches": 0}))
        kept = self.db.execute("SELECT detail FROM activity WHERE action='profile.delete' ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertEqual(json.loads(crypto.dec(kept))["name"], "Bo")   # (on a phone the name goes with it)

    def test_who_may_make_one(self):
        with mock.patch.object(settings, "install_value", lambda key: {"security.profiles": "admins"}.get(key)):   # weakened: only that rule set
            self.assertEqual([self.who[w].post("/api/profiles", json={"name": "Bo"}, headers=WRITE).status_code for w in ("nobody", "viewer")], [401, 403])
            self.assertIs(self.who["viewer"].get("/api/me").json()["may_create_profiles"], False)

    def test_a_fresh_sign_in_is_asked_for(self):
        old = {"verified_at": 0, "username": "made-up-owner", "id": self.uids["owner"]}
        for mark in ({}, {route_policy.LISTENER: "phone"}):
            with self.assertRaises(main.HTTPException) as e:
                main.fresh(Request({"type": "http", "method": "DELETE", "path": "/", "headers": [], "client": None, "sanguity.verdict": route_policy.ALLOW, **mark}), old, "x")
            self.assertEqual((e.exception.status_code, e.exception.detail), (403, "reauth_required"))

    def test_cookies_the_page_header_and_the_host(self):
        c = TestClient(main.app, raise_server_exceptions=False)
        r = c.post("/api/login", json={"username": "made-up-viewer", "password": PASSWORD}, headers=WRITE)
        self.assertRegex(r.headers["set-cookie"], r"(^|, )sg_session=[^;]+; HttpOnly; Max-Age=\d+; Path=/; SameSite=strict$")
        self.assertEqual(c.get("/api/me").json()["user"]["username"], "made-up-viewer")
        with said_in("sanguity.security") as lines:
            for heads in ({}, {**WRITE, "Origin": "https://made-up.example"}):
                r = c.post("/api/profiles", json={"name": "Bo"}, headers=heads)
                self.assertEqual((r.status_code, r.json()), (403, {"detail": "Request refused (cross-site check)."}))
            with given.settings(PUBLIC_ORIGINS="https://health.example.org"):
                self.assertEqual(c.get("/api/profiles/7/imports", headers={"Host": "bo.example.org"}).status_code, 400)
        kept = [json.loads(x.split(" ", 1)[1]) for x in lines]
        self.assertEqual([x["event"] for x in kept], ["csrf.refused", "csrf.refused", "host.refused"])
        self.assertEqual([(x["ip"], x["path"]) for x in kept], [("testclient", "/api/profiles")] * 2 + [("testclient", "/api/profiles/7/imports")])
        self.assertEqual((kept[1]["origin"], kept[2]["host"]), ("https://made-up.example", "bo.example.org"))
        self.assertEqual(c.post("/api/logout", headers=WRITE).status_code, 200)
        self.assertEqual(c.get("/api/me").status_code, 401)

    def test_a_create_sent_twice_is_its_sessions_own(self):
        """Two sign-ins with one key are answered apart; nothing is remembered under a phone's name."""
        once.forget()
        heads = {**WRITE, "X-Sanguity-Once": "one-made-up-key"}
        tokens = []

        async def handled(request, call_next, token, access, still):
            tokens.append(token)
            return await call_next(request)
        with mock.patch.object(once, "handle", handled):   # weakened: only what it's given is looked at
            for who in ("nobody", "viewer", "owner"):
                self.who[who].post("/api/logout-never", headers=heads)
        self.assertEqual(tokens, [None] + [self.who[w].cookies[config.session_cookie(False)[0]] for w in ("viewer", "owner")])

    def test_a_repeat_whose_sign_in_cant_be_asked_for_is_an_error(self):
        """As ever: the error itself, never a phone's answer in its place."""
        once.forget()
        self.addCleanup(once.forget)
        request, asked, e = Request({"type": "http", "method": "POST", "path": "/", "headers": [(b"x-sanguity-once", b"one-made-up-key")]}), [], ValueError("made up")

        async def route(_):
            asked.append(1)
            return StreamingResponse(iter([b"made"]), status_code=201)

        def send():
            return asyncio.run(once.handle(request, route, "a-made-up-session", lambda r: None, mock.Mock(side_effect=e)))   # weakened: the database fails
        self.assertEqual(send().status_code, 201)
        with self.assertRaises(ValueError) as got:
            send()
        self.assertIs(got.exception, e)
        self.assertEqual(len(asked), 1)

    def test_what_a_server_says_of_an_error(self):
        """Its own words, and a 500 for a full disk or damage outside SQLite's: none of a phone's."""
        def sqlite(kind, code, name):
            e = kind("made up")
            e.sqlite_errorcode, e.sqlite_errorname = code, name
            return e
        full, busy, bad = (sqlite(sqlite3.OperationalError, sqlite3.SQLITE_FULL, "SQLITE_FULL"), sqlite(sqlite3.OperationalError, sqlite3.SQLITE_BUSY, "SQLITE_BUSY"),
                           sqlite(sqlite3.DatabaseError, sqlite3.SQLITE_CORRUPT, "SQLITE_CORRUPT"))
        want = ((507, None, '{"detail":"The server\'s disk is full, so nothing can be saved. Free some space on it, then try again."}'),
                (503, "5", '{"detail":"Something else is being saved. Try again in a moment."}'), None, None, None)
        for e, words in zip((full, busy, bad, OSError(28, "full"), ValueError("made up")), want):
            for ask in (lambda: self.owner.get("/api/me"), lambda: self.owner.post("/api/profiles", json={"name": "Bo"}, headers=WRITE)):
                with self.subTest(type(e).__name__), mock.patch.object(accounts, "two_factor_required", side_effect=e), said_in("sanguity"):   # weakened: where the error comes from
                    r = ask()
                self.assertEqual((r.status_code, r.headers.get("retry-after"), r.text), words or (500, None, "Internal Server Error"))
        self.assertEqual({k.__name__ for k in main.app.exception_handlers if isinstance(k, type)} & {"OSError", "DatabaseError"}, set())

    def test_nothing_is_noted_as_saved(self):
        """An error after something was saved is that error's: no answer of a phone's in its place."""
        real = profiles.create_profile

        def made(db, *args, **kwargs):
            real(db, *args, **kwargs)
            dbm.after_commit(db, fails)

        def fails():
            raise ValueError("made up")
        seen = []
        with mock.patch.object(profiles, "create_profile", made), mock.patch.object(main.activity, "log", lambda *a, **k: seen.append(dbm.saved.get())), said_in("sanguity"):   # weakened: a bug once it's saved
            r = self.owner.post("/api/profiles", json={"name": "Made up too"}, headers=WRITE)
        self.assertEqual((r.status_code, r.text, seen), (500, "Internal Server Error", [None]))

    def test_an_errors_place_is_logged(self):
        """In the form a server's log has: each file and line, and what was called."""
        def fails():
            raise ValueError("made up")
        try:
            fails()
        except ValueError as e:
            record = logging.LogRecord("sanguity", logging.ERROR, __file__, 1, "x", (), (type(e), e, e.__traceback__))
            want, never = tracebacks.quiet_traceback(e), tracebacks.places(e)
        self.assertTrue(main.QuietTracebacks().filter(record))
        self.assertEqual(record.exc_text, want)
        self.assertNotEqual(want, never)

    def test_a_document_added_and_undone_is_as_ever(self):
        """With no note of its upload, whether it's added or stops half-way, and nothing asked of the phone's modules."""
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        who = self.db.execute("SELECT * FROM users WHERE id=?", (self.uids["owner"],)).fetchone()

        def upload():
            up = uploads.create(self.db, self.pid, who["id"])
            uploads.add_file(self.db, self.pid, up, "page.png", io.BytesIO(PNG))
            uploads.finish(self.db, self.pid, up)
            return up

        def there():
            return ([tuple(r) for r in self.db.execute("SELECT id, state FROM uploads WHERE state != 'discarded'")],
                    self.db.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'phone%'").fetchone()[0])
        with mock.patch.multiple(phone_add, new_upload=never, unnoted=never, sweep=never), mock.patch.object(phone_words, "forget", never):   # weakened: only made to fail if a server gets there
            up = upload()
            before = there()
            with mock.patch.object(doc_add, "_store", side_effect=ValueError("made up")), self.assertRaisesRegex(ValueError, "made up"):   # weakened: a stop half-way
                doc_add.add(self.db, self.pid, who, up, ["page.png"])
            self.assertEqual(there(), before)
            got = doc_add.add(self.db, self.pid, who, up, ["page.png"])["added"][0]
            self.assertEqual(there()[1], 0)
            history.undo(self.db, self.pid, got["import"], who)
        self.assertIsNone(self.db.execute("SELECT 1 FROM documents WHERE id=?", (got["doc"],)).fetchone())

    def test_a_date_corrected_is_as_ever(self):
        """A day alone is kept as it was given, whatever time the record had, and nothing is asked of the phone's Timeline, whose module a server loads."""
        with dbm.transaction(self.db):
            records.store(self.db, self.pid, {"events": [{"id": 1, "k": "visit", "t": "2026-03-02T08:30:00", "title": "A made-up visit", "sub": ""}], "details": {}, "labs": []}, "upload", "fhir")

        def there():
            return next(e for e in json.loads(records.page(self.db, self.pid)[0])["events"] if e["title"] == "A made-up visit")
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        its = {name: never for name, x in vars(phone_timeline).items() if getattr(x, "__module__", None) == phone_timeline.__name__ and not name.startswith("__")}
        self.assertLessEqual({"day_moved", "timeline", "record", "sound", "_ready", "_Ready"}, set(its))
        with mock.patch.multiple(phone_timeline, **its):   # weakened: only made to fail if a server gets there
            for given_day, kept in (("2026-03-05", "2026-03-05T00:00:00"), (" 2026-03-05T10:15 ", "2026-03-05T10:15:00")):
                r = self.owner.post(f"/api/profiles/{self.pid}/edits", json={"event": there()["id"], "action": "date", "t": given_day}, headers=WRITE)
                self.assertEqual((r.status_code, list(r.json())), (201, ["id", "records"]))
                self.assertEqual(there()["t"], kept)
                self.assertEqual(self.owner.delete(f"/api/profiles/{self.pid}/edits/{r.json()['id']}", headers=WRITE).status_code, 200)
                self.assertEqual(there()["t"], "2026-03-02T08:30:00")
        never.assert_not_called()

    def test_a_name_a_profile_and_a_start_ask_nothing_of_the_phones_more(self):
        """Two of one name are made, one is named as the other is, each is removed, and the server starts again."""
        never, c = mock.Mock(side_effect=AssertionError("a phone's")), self.owner
        with contextlib.ExitStack() as patched:
            for module, some in ((phone_more, {"own_name", "begins", "notices"}), (phone_export, {"clear", "done", "make"}), (phone_overview, {"overview"})):
                its = {name: never for name, x in vars(module).items() if getattr(x, "__module__", None) == module.__name__ and not name.startswith("__")}
                self.assertLessEqual(some, set(its))
                patched.enter_context(mock.patch.multiple(module, **its))   # weakened: only made to fail if a server gets there
            pids = [c.post("/api/profiles", json={"name": name}, headers=WRITE).json()["id"] for name in ("Bo", "Bo", "Ann")]
            self.assertEqual(c.patch(f"/api/profiles/{pids[2]}", json={"name": "Bo"}, headers=WRITE).status_code, 200)
            for pid in pids:
                r = c.request("DELETE", f"/api/profiles/{pid}", json={"confirm_name": "Bo"}, headers=WRITE)
                self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "unlinked_build": False, "lab_matches": 0}))
            with started():
                pass
        never.assert_not_called()

    def test_an_import_corrections_and_an_undo_ask_nothing_of_the_phones(self):
        """An export saved, a medication renamed and that taken back, the history and the undo: by a server's own way (brought.py), with none of what a
        phone's answers have besides. The phone's modules for it are loaded by a server's, and nothing in them is run."""
        from server import export, med_reminders, medications, phone_lines, phone_review, phone_undo
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        pid, day = profiles.create_profile(self.db, "Made up too", owner_id=self.uids["owner"]), "2026-02-14"
        self.addCleanup(profiles.delete_profile, self.db, pid)
        meds = [{"id": i, "t": f"2026-02-{i:02}T10:00:00", "k": "med", "title": "Fictionamide 5 mg", "sub": "", "key": f"f:{i}"} for i in (1, 2)]

        def saved(events, corrections=None, **more):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("README.txt", "Sanguity export: a fictional one\n")
                z.writestr("data.json", json.dumps({"events": events, "details": {}, "labs": [], "costs": [], "corrections": corrections or {}, **more}))
            up = uploads.create(self.db, pid, self.uids["owner"])
            uploads.add_file(self.db, pid, up, "export.zip", io.BytesIO(out.getvalue()))
            uploads.finish(self.db, pid, up)
            jid = jobs.submit(self.db, pid, up, self.uids["owner"])
            jobs.run(jid)
            jobs.confirm(self.db, pid, jid, self.uids["owner"])
            jobs.run(jid)
            state, iid = self.db.execute("SELECT state, import_id FROM jobs WHERE id=?", (jid,)).fetchone()
            self.assertEqual(state, "done")
            return iid

        def set_on():
            return [json.loads(crypto.dec(r[0]))["med"] for r in self.db.execute("SELECT body FROM med_reminders WHERE profile_id=? ORDER BY id", (pid,))]
        with contextlib.ExitStack() as stack:
            for module in (phone_undo, phone_lines, phone_review):
                its = {name: never for name, x in vars(module).items() if getattr(x, "__module__", None) == module.__name__ and callable(x) and not isinstance(x, type)}
                self.assertGreater(len(its), 5)
                stack.enter_context(mock.patch.multiple(module, **its))   # weakened: only made to fail if a server gets there
            stack.enter_context(mock.patch.object(export, "_follow", never))   # weakened: the same
            stack.enter_context(mock.patch.multiple(history, _left=never, _document=never, _called=never, _file=never))   # weakened: the same
            saved(meds[:1])
            with dbm.transaction(self.db):
                self.db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, crypto.enc(json.dumps(
                    {"med": "fictionamide", "name": "Fictionamide", "times": ["08:00"], "days": list(med_reminders.DAYS), "from": day, "tz": "UTC"}))))
            event = medications._newest(medications.of_records(self.db, pid)[0])
            for body in ({"action": "rename", "title": "Otheramide 5 mg"}, {"action": "date", "t": "2026-03-05"}, {"action": "hide"}):
                r = self.owner.post(f"/api/profiles/{pid}/edits", json={"event": event, **body}, headers=WRITE)
                self.assertEqual((r.status_code, list(r.json())), (201, ["id", "records"]), body)
                self.assertEqual(set_on(), ["otheramide" if "title" in body else "fictionamide"])
                r = self.owner.delete(f"/api/profiles/{pid}/edits/{r.json()['id']}", headers=WRITE)
                self.assertEqual((r.status_code, list(r.json())), (200, ["ok", "n", "records"]), body)
                self.assertEqual(set_on(), ["fictionamide"])
            fix = [{"action": "rename", "key": x["key"], "value": {"was": {k: x[k] for k in ("k", "t", "title")}, "title": "Otheramide 5 mg"}} for x in meds]
            iid = saved(meds[1:], {"edits": fix})
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM meta WHERE k LIKE 'phone%'").fetchone()[0], 0)
            entry = next(x for x in self.owner.get(f"/api/profiles/{pid}/imports").json()["imports"] if x["id"] == iid)
            self.assertEqual(list(entry), ["id", "name", "at", "origin", "format", "label", "removal", "by", "job", "upload", "files", "file_count", "counts", "range",
                                           "watch", "lab_matches", "connection", "connection_id", "changed", "takes_back", "state", "can_undo", "note"])
            self.assertEqual((entry["label"], entry["takes_back"], entry["note"]), (history.label("sanguity", "upload"), 2, None))
            r = self.owner.post(f"/api/profiles/{pid}/imports/{iid}/undo", headers=WRITE)
            self.assertEqual((r.status_code, r.json()["state"], "file" in r.json()), (200, "undone", False))
            self.assertEqual((len(medications.of_records(self.db, pid)), set_on()), (1, ["fictionamide"]))
        never.assert_not_called()

    def test_an_upload_read_and_saved_asks_nothing_of_the_phones_review(self):
        """Files with records, with none, and an export with more than records: read, told of and saved in a server's words, no time given for its
        doses, and none kept as documents."""
        from server import cycle_tracking, export, phone_keep, phone_move, phone_review, phone_try
        from server.importers import sanguity
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        pid = profiles.create_profile(self.db, "Made up too", owner_id=self.uids["owner"])
        self.addCleanup(profiles.delete_profile, self.db, pid)
        csv, later = b"Date,Test,Result,Units\n2026-01-02,Ferritin,41,ng/mL\n", f"{time.gmtime().tm_year + 1}-02-14T08:08"
        med = {"id": 1, "t": "2026-02-01T10:00:00", "k": "med", "title": "Fictionamide 5 mg", "sub": "", "key": "f:1"}
        dose = {"med": "fictionamide", "name": "Fictionamide 5 mg", "t": later, "status": "taken", "slot": "08:00", "by": "me", "at": "2026-02-01T10:00:00"}
        beside = {"settings.json": {"person.sex": "female"}, "watch/daily.json": {"days": []}}

        def an_export(events, files=(), **more):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("README.txt", "Sanguity export: a fictional one\n")
                for name, x in {"data.json": {"events": events, "details": {}, "labs": [], "costs": [], **more}, **dict(files)}.items():
                    z.writestr(name, json.dumps(x))
            return out.getvalue()

        def tracking(on):
            with dbm.transaction(self.db):
                cycle_tracking.turn(self.db, pid, on, self.uids["owner"])

        def ended(files, waiting=lambda: None):
            """The job as it was read, and as it ended, saved if it could be; waiting: called while it waits in its review."""
            up = uploads.create(self.db, pid, self.uids["owner"])
            for name, data in files.items():
                uploads.add_file(self.db, pid, up, name, io.BytesIO(data))
            uploads.finish(self.db, pid, up)
            jid = jobs.submit(self.db, pid, up, self.uids["owner"])
            jobs.run(jid)
            read = jobs.get(self.db, pid, jid)
            self.assertFalse({"phone", "keep", "keepable", "unread_notes", "unread_files", "left_out"} & set(read), read)
            if read["state"] == "preview":
                waiting()
                jobs.confirm(self.db, pid, jid, self.uids["owner"])
                jobs.run(jid)
            return read, jobs.get(self.db, pid, jid)
        with contextlib.ExitStack() as stack:
            for module, some in ((phone_keep, {"offer", "beside", "refused"}), (phone_try, {"aside", "saved", "tidy", "last_event"}),
                                 (phone_move, {"read", "cleaned", "holds", "stamp", "told"}), (phone_review, {"prepared", "beyond", "waiting", "lost"})):
                its = {name: never for name, x in vars(module).items() if getattr(x, "__module__", None) == module.__name__ and callable(x) and not name.startswith("__")}
                self.assertLessEqual(some, set(its))
                stack.enter_context(mock.patch.multiple(module, **its))   # weakened: only made to fail if a server gets there
            stack.enter_context(mock.patch.multiple(jobs, _save_agreed=never, _tried=never, _left_of=never, _keepable=never, _offer_keep=never, _keep_lost=never))   # weakened: the same
            restored = stack.enter_context(mock.patch.object(export, "restore", wraps=export.restore))   # weakened: only looked on
            for files in ({"scan.png": PNG}, {"a.png": PNG, "b.png": PNG}):   # (on a phone they could be kept)
                with self.assertLogs("sanguity.jobs", "ERROR") as heard:
                    _, job = ended(files)
                self.assertEqual((job["state"], job["message"]), ("failed", jobs.no_match_message() + " Nothing was saved."))
                self.assertIn("server.jobs.Failed: ", "\n".join(heard.output))
            read, job = ended({"labs.csv": csv, "scan.png": PNG})
            self.assertEqual((read["warnings"], job["state"]), ([], "done"))
            _, job = ended({"e.zip": an_export([], beside)})   # nothing but settings: a server adds none of them
            self.assertEqual((job["state"], job["message"]), ("discarded", jobs.NOTHING))
            self.assertEqual(job["label"], sanguity.LABEL)
            restored.assert_not_called()
            dose.update(amount=1.23456789, unit="tablet")   # (more decimals than a phone keeps)
            read, job = ended({"e.zip": an_export([med], beside, doses=[dose])})
            self.assertEqual(job["state"], "done", job)
            self.assertEqual([w.partition(" aren't added by an upload. The command in the export's README.txt ")[1] != "" for w in read["warnings"]], [True], read["warnings"])
            self.assertEqual([c.kwargs["until"] for c in restored.call_args_list], [None])
            kept = [json.loads(crypto.dec(r[0])) for r in self.db.execute("SELECT body FROM med_doses WHERE profile_id=?", (pid,))]
            self.assertEqual([(d["t"], d["amount"]) for d in kept], [(later, 1.23456789)], "a dose ahead is kept, and its amount as it was")
            # nothing but cycle records, and tracking turned off while they wait: cancelled as it's saved, with what its importer said of the file still there
            day = '<Record type="HKCategoryTypeIdentifierMenstrualFlow" sourceName="Made up" startDate="{0} 00:00:00 -0500" endDate="{0} 00:00:00 -0500" value="HKCategoryValueMenstrualFlowMedium"/>'
            steps = '<Record type="HKQuantityTypeIdentifierStepCount" sourceName="Made up" unit="count" startDate="2026-02-01 08:00:00 -0500" endDate="2026-02-01 08:10:00 -0500" value="inf"/>'
            tracking(True)
            read, job = ended({"export.xml": ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n<ExportDate value="2026-02-13 09:00:00 -0500"/>\n'
                                              + day.format("2026-02-01") + day.format("2026-02-02") + steps + "</HealthData>\n").encode()}, lambda: tracking(False))
            self.assertEqual((read["state"], len(read["warnings"])), ("preview", 1), read)
            self.assertEqual((job["state"], job["message"], job["warnings"]), ("discarded", jobs.NOTHING, read["warnings"]))
        never.assert_not_called()

    def test_the_phones_documents_are_never_loaded(self):
        """A server's start, a profile removed and its end, in a process of its own: a folder of its copy's name is somebody else's."""
        script = ("import asyncio, contextlib, io, os, sys\nfrom unittest import mock\nfrom server import accounts, config, db as dbm, main, profiles\n"
                  "main.background_workers = lambda: []\n"
                  "async def go():\n    async with main.lifespan(main.app):\n        db = dbm.connect()\n"
                  "        uid, _ = accounts.create(db, 'made-up-ada', password='copper lantern harbor quietly')\n"
                  "        profiles.delete_profile(db, profiles.create_profile(db, 'Made up', owner_id=uid))\n        db.close()\n"
                  "with contextlib.redirect_stdout(io.StringIO()):\n    asyncio.run(go())\n"
                  "print(sorted(n for n in sys.modules if n.endswith('phone_documents')))")
        folder = tempfile.mkdtemp(dir=TMP)
        os.makedirs(theirs := os.path.join(folder, "tmp", "document"))   # (somebody else's, of the name the phone's copy has)
        with open(os.path.join(theirs, "a.pdf"), "wb") as f:
            f.write(b"made up")
        env = {**os.environ, "SANGUITY_DATA": os.path.join(folder, "data"), "SANGUITY_RECORDS": os.path.join(folder, "records"), "TMPDIR": os.path.join(folder, "tmp"),
               "SANGUITY_WATCH_FILE": os.path.join(folder, "watch", "daily.json"), "SANGUITY_KEY_FILE": os.path.join(folder, "keys", "data_key")}
        r = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout), (0, "[]\n"), r.stderr[-2000:])
        self.assertEqual(os.listdir(theirs), ["a.pdf"])

    def test_an_import_that_met_a_full_disk(self):   # in no word about a phone
        for e, stage, said in ((OSError(28, "made up"), "reading", "The importer stopped with an error while reading these files."),
                               (OSError(28, "made up"), "saving", "The records were read but couldn't be saved.")):
            self.assertEqual(jobs._explain(e, stage), f"{said} Nothing was saved. The details are in the app's log.")



class StartOrder(unittest.TestCase):
    """A server's start: each repair once, in this order, and one that raises stops it."""

    ORDER = """atrest.keep_private main.say_settings backup.refuse_unfinished db.init ready.begin profiles.check_folders atrest.check_key atrest.load_pepper
        server_settings.take_late settings_import.take profiles.sweep atrest.seal_everything atrest.repair_state records.backfill_key_hashes records.rekey_stamped
        records.merge_copies medications.rekey_old labmap.scope_old sync.backfill_keys profiles.migrate_files profiles.sweep_imported records.backfill_edges
        settings.migrate_files watch_store.migrate settings.keep_sources_on settings.keep_record_names doccat.move_keydocs profiles.bootstrap
        cycle_tracking.restored cycle_tracking.forget_done watch_keys.publish edits.migrate_corrections milestones.migrate profiles.sync_build uploads.cleanup
        uploads.sweep_plain export.strip_all cycle_tracking.strip_old jobs.recover jobs.sweep_waiting journal_photos.sweep_all insurance.sweep_all
        backup_jobs.recover updater.at_start offsite_jobs.recover ocr.recover accounts.end_lost_access demo.on_start main._setup_code updates.seen
        server_settings.log_start ready.note main.background_workers""".split()
    PASSED = {"jobs.sweep_waiting"}   # logged, and tried again at the next start, as ever

    def start(self, fails=None, error=None):
        """(what the start called, the error that stopped it) with every step looked on, and the one named fails raising error."""
        import importlib
        called, depth, own = [], [0], []

        def look_on(name):
            module, does = name.split(".")
            module = importlib.import_module(f"server.{module}")
            real = getattr(module, does)

            def step(*args, **kwargs):
                if not depth[0]:   # (what one step calls of another's isn't the start's)
                    called.append(name)
                    own.append((name, args[1:], kwargs))
                depth[0] += 1
                try:
                    if name == fails:
                        raise error
                    return [] if name == "main.background_workers" else real(*args, **kwargs)
                finally:
                    depth[0] -= 1
            return mock.patch.object(module, does, step)   # weakened: each only looked on, or made to fail

        async def go():
            async with main.lifespan(main.app):
                pass
        stopped = None
        with contextlib.ExitStack() as patched, contextlib.redirect_stdout(io.StringIO()):
            for name in self.ORDER:
                patched.enter_context(look_on(name))
            try:
                asyncio.run(go())
            except (Exception, SystemExit) as e:   # weakened: which error stopped it is what's asked
                stopped = e
        self.given = own
        return called, stopped

    @classmethod
    def setUpClass(cls):
        """An empty folder of its own: a start on it is a new install's, up to its setup code."""
        folder = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(TMP, "data"), exist_ok=True)   # (where the settings file is)
        cls.enterClassContext(mock.patch.multiple(config, DATA_DIR=folder, DB_PATH=os.path.join(folder, "sanguity.db"), BUILD_DIR=os.path.join(folder, "build"),   # weakened: its own folder
                                                  SETUP_CODE_FILE=os.path.join(folder, "setup-code")))
        cls.enterClassContext(mock.patch.object(main.backup, "LOCK_FILE", os.path.join(folder, "app.lock")))   # weakened: the same

    def test_every_step_once_and_in_order(self):
        for again in (False, True):
            called, stopped = self.start()
            self.assertIsNone(stopped)
            self.assertEqual(called, self.ORDER, again)
        first = called.index("ready.begin")
        self.assertEqual((called[first - 1], called[-2]), ("db.init", "ready.note"))
        given = {name: (args, kwargs) for name, args, kwargs in self.given if args or kwargs}
        self.assertEqual(given.pop("atrest.seal_everything"), ((True,), {}))
        self.assertEqual(given.pop("settings.migrate_files"), ((profiles.profile_dir,), {}))
        self.assertLessEqual(set(given), {"jobs.recover"})   # (whether it may clear: always on a server)
        self.assertEqual(given.get("jobs.recover", ((True,), {})), ((True,), {}))

    def test_one_that_fails_stops_it(self):
        """Damage, a file's error and a full disk alike: nothing is passed over, and the install isn't said to be ready."""
        bad = sqlite3.DatabaseError("made up")
        bad.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
        for name in self.ORDER:
            for error in (ValueError("made up"), bad, OSError(28, "made up")):
                with self.subTest(name, error=type(error).__name__), said_in("sanguity") as lines:
                    called, stopped = self.start(name, error)
                    if name in self.PASSED:
                        self.assertEqual((called, stopped), (self.ORDER, None))
                    else:
                        self.assertIs(stopped, error)
                        self.assertEqual(called, self.ORDER[:self.ORDER.index(name) + 1])
                if name not in self.PASSED:
                    self.assertEqual(lines, [])
        self.assertEqual(self.start()[1], None)

    def test_nothing_of_a_phones_is_done(self):
        """Whatever a phone does at its start before the first step, between them and after the last."""
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        with mock.patch.multiple(phone, check_install=never, mend_indexes=never, copy_before_update=never, passed_over=never, _opened=never, _own_or_stop=never,   # weakened: only made to fail if a server gets there
                                 _quiet=never), mock.patch.object(phone.accounts, "create", never):   # weakened: the same
            self.assertIsNone(self.start()[1])
            with mock.patch.object(main.watch_store, "cut_short", never), mock.patch.object(phone, "may_clear", lambda: False):   # weakened: an answer no server gets
                self.assertIsNone(self.start()[1])
        with contextlib.closing(dbm.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM users").fetchone()[0], 0)
            self.assertIsNotNone(dbm.meta_get(db, "setup_code"))
            self.assertIsNotNone(ready.read(db))

    def test_what_is_in_the_temporary_folder_stays(self):
        """Files there of a phone's names are somebody else's on a server; and no document's words are read by a phone's thread."""
        never = mock.Mock(side_effect=AssertionError("a phone's"))
        with mock.patch.multiple(phone_add, clear=never, sweep=never), mock.patch.object(phone_words, "start", never):   # weakened: only made to fail if a server gets there
            self.assertIsNone(self.start()[1])
        never.assert_not_called()


if __name__ == "__main__":
    unittest.main()
