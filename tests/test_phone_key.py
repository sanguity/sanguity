#!/usr/bin/env python3
"""Phone mode's key and what its start says of the data (server/crypto.py Keyring.hand_over, server/atrest.py NoKey,
server/phone.py): the phone app keeps the key in the phone's secure storage and hands it over at each start.

- Key: the first handed over encrypts and every one opens; no key file is read or made. With none, or another one, the
  start stops (NoKey) with every file as it was, on an empty folder too. A key refused is never quoted. A server still
  reads its file.
- Records: whether the folder holds any is told without the key, and data that can't be read counts as some. So does
  what lies beside an empty or missing database, which no start replaces, but not what a first start cut short leaves. A database from a newer version stops the
  start (Newer), unchanged.
- Update: an older database is copied before it's brought up to date, the copy whole or not there, gone after 30 days.
- Start: a clean-up that fails doesn't stop it, an index that doesn't match its table is made again and only then, and
  nothing it changes counts as newer than the last backup. On a database that isn't sound nothing is deleted.

Fictional data only.

  python3 tests/test_phone_key.py
"""
import base64, contextlib, errno, json, os, shutil, signal, sqlite3, stat, subprocess, sys, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

from server import atrest, config, crypto, db as dbm, phone   # noqa: E402

A, B, C = b"a" * 32, b"b" * 32, b"c" * 32   # made-up keys
SCRIPT = """import asyncio, json, sys
sys.path.insert(0, {root!r})
from server import config, crypto, db as dbm, main, phone
if {keys!r} is not None:
    crypto.keyring.hand_over({keys!r})
{first}
async def go():
    async with main.lifespan(main.app):
        db = dbm.connect()
{then}
        db.close()
try:
    asyncio.run(go())
    said = dict(stopped=None)
except BaseException as e:
    said = dict(stopped=type(e).__name__, why=getattr(e, "why", None), words=str(e), errno=getattr(e, "errno", None))
print("SAID " + json.dumps(said))
"""
PROFILE = "db.execute(\"INSERT INTO profiles(name, created) VALUES('Olive', 0)\")"   # fictional


def start(tmp, keys=(A,), env=None, first="", then="pass"):
    """The app's start-up on data folder tmp in a process of its own, keys handed over (None: nothing is): how it
    stopped, or stopped None once it was up. first runs before it, then while it's up (with db)."""
    script = SCRIPT.format(root=mode.ROOT, keys=keys and list(keys), first=first, then="        " + then)
    r = subprocess.run([sys.executable, "-c", script], env={**os.environ, **mode.data_env(tmp), **(env or {})},
                       capture_output=True, text=True, timeout=120)
    said = [l for l in r.stdout.splitlines() if l.startswith("SAID ")]
    if not said:
        raise AssertionError(r.stderr[-2000:])
    return json.loads(said[0][5:])


def folder(prefix):
    """A data folder as the phone app has it: no folder for a key file."""
    tmp = mode.in_folder("sanguity-phone-" + prefix)
    os.rmdir(os.path.join(tmp, "keys"))
    return tmp


def path(tmp, name="sanguity.db"):
    return os.path.join(tmp, name)


@contextlib.contextmanager
def opened(p):
    with contextlib.closing(sqlite3.connect(p, isolation_level=None)) as db:
        yield db


def version(p):
    with opened(p) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def names(p):
    with opened(p) as db:
        return [r[0] for r in db.execute("SELECT name FROM profiles")]


def older(tmp):
    """tmp's database as the version before last left it: one profile, its last schema steps not run yet."""
    with opened(path(tmp)) as db:
        db.row_factory = sqlite3.Row
        with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:OLD]):   # weakened: the older version's steps, to make its database
            dbm.upgrade(db)
        db.execute("INSERT INTO users(username, pw_hash, created) VALUES('phone', 'x', 0)")
        db.execute("INSERT INTO meta(k, v) SELECT 'phone_person', id FROM users")
        db.execute("INSERT INTO profiles(name, created) VALUES('Olive', 0)")   # fictional


def unmatched(db, name="documents_profile"):
    """An index made to hold none of its table's rows, which SQLite then finds fault with."""
    (sql,), = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchall()
    for where in (" WHERE 0", ""):
        db.execute("PRAGMA writable_schema=ON")
        db.execute("UPDATE sqlite_master SET sql=? WHERE name=?", (sql + where, name))
        db.execute("PRAGMA writable_schema=RESET")
        if where:
            db.execute(f"REINDEX {name}")


def faulty(db, table="profiles", column="name TEXT NOT NULL", rule="name<>'Olive'"):
    """A fault that's no index's: a rule the table's own rows break."""
    db.execute("PRAGMA writable_schema=ON")
    db.execute("UPDATE sqlite_master SET sql=replace(sql, ?, ?) WHERE name=?", (column, f"{column} CHECK({rule})", table))
    db.execute("PRAGMA writable_schema=RESET")


def damaged(sealed):
    """A sealed field with its last bit turned."""
    raw = bytearray(base64.b64decode(sealed[len(crypto.FIELD):]))
    raw[-1] ^= 1
    return crypto.FIELD + base64.b64encode(raw).decode()


OLD = len(dbm.SCHEMA) - 2


class HandedOver(unittest.TestCase):
    def setUp(self):
        self.addCleanup(crypto.keyring.hand_over, None)

    def test_the_first_encrypts_and_every_one_opens(self):
        old = crypto.seal(b"x", key=A)
        crypto.keyring.hand_over([B, A])
        self.assertEqual(crypto.keyring.load()[0], B)
        self.assertEqual(crypto.unseal(old), b"x")
        self.assertEqual(crypto.unseal(crypto.seal(b"y"), keys={crypto.key_id(B): B}), b"y")

    def test_a_reset_keeps_them_and_none_takes_them_back(self):
        crypto.keyring.hand_over([A])
        crypto.keyring.reset()
        self.assertEqual(crypto.keyring.load()[0], A)
        crypto.keyring.hand_over([B])   # in place of the last ones, not beside them
        self.assertEqual(crypto.keyring.load(), (B, {crypto.key_id(B): B}))
        crypto.keyring.hand_over(None)
        with self.assertRaises(crypto.KeyError_) as e:
            crypto.keyring.load()
        self.assertEqual(str(e.exception), crypto.NOT_HANDED_SAID)

    def test_uploads_are_cleared_though_one_cant_be_asked_about(self):   # which are nobody's; the rest needs no answer to that
        tmp = folder("orphans-")
        self.assertEqual(start(tmp, then=PROFILE), {"stopped": None})
        left = os.path.join(tmp, "profiles", "1", "uploads", "70")
        os.makedirs(left)
        broken = "from server import uploads\ndef broken(*a):\n    raise ValueError('made up')\nuploads.orphaned = broken"
        self.assertEqual(start(tmp, first=broken), {"stopped": None})
        self.assertFalse(os.path.exists(left))

    def test_an_index_that_doesnt_match_its_table_is_put_right(self):   # by the next start
        tmp = folder("index-")
        self.assertEqual(start(tmp, then=PROFILE), {"stopped": None})

        def said(what="integrity_check"):
            with opened(path(tmp)) as db:
                return [r[0] for r in db.execute(f"PRAGMA {what}")]
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO documents(id, profile_id, path, ext) SELECT 'made-up', id, 'x', 'txt' FROM profiles")
            unmatched(db)
        self.assertIn("index documents_profile", " ".join(said()))
        self.assertEqual(start(tmp), {"stopped": None})
        self.assertEqual(said(), ["ok"])

        def ran():   # what's done to the database at path, by mend_indexes alone
            heard, real = [], phone._opened
            crypto.keyring.hand_over([A])

            @contextlib.contextmanager
            def listening(mode):
                with real(mode) as db:
                    db.set_trace_callback(heard.append)
                    yield db
            with mock.patch.object(config, "DB_PATH", path(tmp)), mock.patch.object(phone, "_opened", listening):   # weakened: listened to only
                phone.mend_indexes()
            return [x for x in heard if not x.startswith(("PRAGMA", "SELECT"))]   # (who the person is, it only reads)
        self.assertEqual(ran(), [])   # nothing's made again that needn't be, nor written
        with opened(path(tmp)) as db:
            unmatched(db)
        self.assertEqual([x for x in ran() if x.startswith("REINDEX")], ['REINDEX "documents_profile"'])
        with opened(path(tmp)) as db:   # nor is anything written to a database that's damaged in another way
            unmatched(db)
            db.executemany("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, 1, 'x', 'txt')", [(f"more {n}",) for n in range(150)])
            unmatched(db)
            faulty(db, "documents", "id TEXT PRIMARY KEY", "id<>'more 149'")   # its last row: which table comes first is SQLite's to say
        self.assertNotIn("CHECK constraint failed in documents", said())   # it's past the hundred SQLite says unasked
        self.assertIn("CHECK constraint failed in documents", said("integrity_check(1000)"))
        self.assertEqual(ran(), [])

    def cleared(self, *wrong, more=None, first="", keys=(A,)):
        """What's left of a live profile's file and of one nobody's in each place a start clears, after a start on a phone whose
        named indexes are wrong; and what SQLite says of its database then."""
        tmp = folder("cleared-")
        self.assertEqual(start(tmp, then=PROFILE), {"stopped": None})
        kept, places = os.path.join("1", "letter.txt"), [os.path.join("1", *p.split("/")) for p in (
            "imported/9/x", "uploads/9/x", "journal/x.img", "insurance/x.img", "previews/9.json")] + [os.path.join(".deleting-1", "x")]
        for p in (kept, *places[:-1]):
            os.makedirs(os.path.dirname(os.path.join(tmp, "profiles", p)), exist_ok=True)
            with open(os.path.join(tmp, "profiles", p), "wb") as f:
                f.write(b"made up")
        with opened(path(tmp)) as db:
            db.executemany("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, 1, 'x', 'txt')", [(f"made-up {n}",) for n in range(1500)])
            db.executemany("INSERT INTO journal(profile_id, body, created_name, created) VALUES(1, 'x', '', ?)", [(n,) for n in range(500)])
            for name in wrong:
                unmatched(db, name)
            if more:
                more(db)
        said = start(tmp, keys, first=first)
        self.assertEqual(said["stopped"], None, said)
        with opened(path(tmp)) as db:
            faults = [r[0] for r in db.execute("PRAGMA integrity_check(9999)")]
        return os.path.exists(os.path.join(tmp, "profiles", kept)), [p for p in places if os.path.exists(os.path.join(tmp, "profiles", p))], faults

    def test_a_wrong_index_never_costs_a_file(self):   # a profile it lacks would be taken for a deleted one, and its files deleted
        rest = [os.path.join("1", *p.split("/")) for p in ("imported/9/x", "uploads/9/x", "journal/x.img", "insurance/x.img", "previews/9.json")]
        self.assertEqual(self.cleared(), (True, [], ["ok"]))   # what's nobody's is cleared on a phone with nothing wrong
        self.assertEqual(self.cleared("profiles_uid"), (True, [], ["ok"]))   # and once what's wrong is put right
        with self.subTest("more faults than SQLite says unasked"):
            self.assertEqual(self.cleared("documents_profile", "journal_profile", "profiles_uid"), (True, [], ["ok"]))

        def packed(db):   # no page to spare in its file, as one the phone can't make larger has
            while db.execute("PRAGMA freelist_count").fetchone()[0]:
                db.execute("INSERT INTO journal(profile_id, body, created_name, created) VALUES(1, ?, '', 0)", ("x" * 3000,))
        full = """
real = phone._opened
@contextlib.contextmanager
def small(mode, path=None):   # a phone with no room: SQLite's own error, a real one
    with real(mode, path) as db:
        db.execute("PRAGMA max_page_count=1")
        yield db
phone._opened = small"""
        with self.subTest("no room to make one again"):
            alive, left, faults = self.cleared("documents_profile", "profiles_uid", more=packed, first="import contextlib" + full)
            self.assertEqual((alive, left), (True, rest))
            self.assertIn("wrong # of entries in index documents_profile", faults)
        with self.subTest("another fault too"):
            alive, left, faults = self.cleared("profiles_uid", more=faulty)
            self.assertEqual((alive, left), (True, rest))
            self.assertIn("wrong # of entries in index profiles_uid", faults)   # nothing was written to it
        with self.subTest("the check itself fails"):
            broken = "def broken(*a, **k):\n    raise OSError(5, 'made up')\nphone._opened = broken"
            self.assertEqual(self.cleared(first="import contextlib\nfrom server import phone_backup\n"
                                          "phone.copy_before_update = phone.check_install = lambda: None\n" + broken)[:2], (True, rest))

    def test_a_wrong_index_never_costs_a_marker_or_an_imports_watch_data(self):   # which go with the access, or the import, it lacks
        for sound in (True, False):   # put right first, and with another fault, so that nothing is
            tmp = folder("lost-")
            self.assertEqual(start(tmp, then=PROFILE), {"stopped": None})
            watch = os.path.join(tmp, "profiles", "1", "watch", "imports", "5.json")
            os.makedirs(os.path.dirname(watch))
            with open(watch, "w") as f:
                f.write('{"metrics": []}')
            with opened(path(tmp)) as db:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) SELECT id, 1, 'owner' FROM users")
                db.execute("INSERT INTO news_seen(user_id, profile_id, import_id, at) SELECT id, 1, 5, 0 FROM users")
                db.execute("INSERT INTO imports(id, profile_id, at, origin, format) VALUES(5, 1, 0, 'upload', 'x')")
                unmatched(db, "imports_profile")
                key, other = "sqlite_autoindex_memberships_1", "sqlite_autoindex_latest_seen_1"   # empty, and of the same columns
                roots = dict(db.execute("SELECT name, rootpage FROM sqlite_master WHERE name IN (?, ?)", (key, other)))
                db.execute("PRAGMA writable_schema=ON")
                db.executemany("UPDATE sqlite_master SET rootpage=? WHERE name=?", [(roots[other], key), (roots[key], other)])
                db.execute("PRAGMA writable_schema=RESET")
                if not sound:
                    faulty(db)
            with opened(path(tmp)) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM memberships WHERE user_id=1 AND profile_id=1").fetchone())
            self.assertEqual(start(tmp), {"stopped": None})
            with self.subTest(sound=sound), opened(path(tmp)) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], sound)
                self.assertEqual((db.execute("SELECT COUNT(*) FROM news_seen").fetchone()[0], os.path.exists(watch)), (1, True))

    def test_an_index_that_cant_be_made_again_stops_no_other(self):
        def alike(db):   # two profiles of one uid, which only a wrong index lets in
            db.execute("INSERT INTO profiles(name, created) VALUES('Ben', 0)")
            db.execute("DROP INDEX profiles_uid")
            db.execute("UPDATE profiles SET uid='made up'")
            db.execute("CREATE UNIQUE INDEX profiles_uid ON profiles(uid) WHERE 0")
            db.execute("PRAGMA writable_schema=ON")
            db.execute("UPDATE sqlite_master SET sql='CREATE UNIQUE INDEX profiles_uid ON profiles(uid)' WHERE name='profiles_uid'")
            db.execute("PRAGMA writable_schema=RESET")
            unmatched(db, "uploads_profile")
            db.execute("INSERT INTO uploads(profile_id, created, state) VALUES(1, 0, 'discarded')")
        alive, left, faults = self.cleared("documents_profile", "series_profile", more=alike)
        self.assertEqual((alive, len(left)), (True, 5))
        self.assertTrue(faults)
        self.assertEqual({f.split()[-1] for f in faults}, {"profiles_uid"})

    def test_another_key_mends_nothing(self):   # it stops the start with every file as it was
        tmp = folder("other-index-")
        self.assertEqual(start(tmp, then=PROFILE), {"stopped": None})
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', 1, 'x', 'txt')")
            unmatched(db)
        before = mode.files(tmp)
        self.assertEqual(start(tmp, [B])["stopped"], "NoKey")
        self.assertEqual(mode.files(tmp), before)

    def test_a_start_is_nothing_newer_than_the_last_backup(self):   # not even one that brings the records up to date
        note = """
from server import phone_backup as pb
with phone._opened("rw") as db:
    db.execute("INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
               (pb.SAVED_META, json.dumps(dict(at=0, revs=pb._revs(db), held=pb._held(db)))))
    db.commit()
"""
        ask = "from server import phone_backup as pb; assert pb.status(db)['ask'] is {}, pb.status(db)"
        add = "with phone._opened('rw') as db:\n    db.execute(\"UPDATE profiles SET name='Robin'\")\n    db.commit()\n"
        tmp = folder("newer-")
        older(tmp)
        with opened(path(tmp)) as db:
            db.execute("INSERT INTO documents(id, profile_id, path, ext) SELECT 'made-up', id, ?, 'txt' FROM profiles", (os.path.join(tmp, "x"),))
        named = "db.execute(\"DELETE FROM meta WHERE k='phone.saved'\"); "
        with opened(path(tmp)) as db:
            document = db.execute("SELECT * FROM documents").fetchall()
            db.execute("DELETE FROM documents")
        for _ in range(2):   # nor does a start write anything that makes a profile with a name alone one with records
            self.assertEqual(start(tmp, then=named + ask.format(False)), {"stopped": None})
        with opened(path(tmp)) as db:
            db.executemany(f"INSERT INTO documents VALUES({', '.join('?' * len(document[0]))})", document)
        for first, asks in ((note, False), ("", False), (add, True), ("", True), (note, False)):
            self.assertEqual(start(tmp, first=first, then=ask.format(asks)), {"stopped": None}, (first, asks))
        shutil.copytree(tmp, tmp + "-moved")   # an iPhone's app update: the paths kept in the database change
        self.assertEqual(start(tmp + "-moved", then=ask.format(False)), {"stopped": None})
        with opened(path(tmp + "-moved")) as db, opened(path(tmp)) as was:
            self.assertNotEqual(*(x.execute("SELECT path FROM documents").fetchone() for x in (db, was)))

    def test_a_key_file_is_not_read_in_phone_mode(self):
        tmp = mode.in_folder("sanguity-phone-keyfile-")
        crypto.make_key_file(os.path.join(tmp, "keys", "data_key"))
        before = mode.files(tmp)
        self.assertEqual(start(tmp, None)["stopped"], "NoKey")
        self.assertEqual(start(tmp)["stopped"], None)
        self.assertEqual(mode.files(tmp)[os.path.join("keys", "data_key")], before[os.path.join("keys", "data_key")])
        with opened(path(tmp)) as db:
            (pepper,), = db.execute("SELECT v FROM meta WHERE k='pepper'")
        crypto.keyring.hand_over([A])
        self.assertTrue(crypto.dec(pepper))

    def test_no_file_is_read_or_made(self):   # SANGUITY_KEY_FILE names a folder that isn't there
        tmp = folder("nofile-")
        for _ in range(2):
            self.assertIsNone(start(tmp)["stopped"])
            self.assertFalse(os.path.exists(os.path.join(tmp, "keys")))

    def test_nothing_handed_over_stops_the_start(self):   # on an empty folder too: no key is made up
        tmp = folder("nokey-")
        said = start(tmp, None)
        self.assertEqual((said["stopped"], said["why"]), ("NoKey", "key"))
        self.assertIn(crypto.NOT_HANDED_SAID, said["words"])
        self.assertFalse(os.path.exists(os.path.join(tmp, "keys")))
        self.assertFalse(phone_holds(tmp))
        self.assertIsNone(start(tmp, then=PROFILE)["stopped"])
        before = mode.files(tmp)
        said = start(tmp, None)
        self.assertEqual((said["stopped"], said["why"]), ("NoKey", "key"))
        self.assertIn("can't be read without the key", said["words"])
        self.assertNotIn(tmp, said["words"])
        self.assertEqual(mode.files(tmp), before)

    def test_another_key_stops_the_start_and_changes_nothing(self):
        tmp = folder("other-")
        self.assertIsNone(start(tmp, then=PROFILE)["stopped"])
        before = mode.files(tmp)
        said = start(tmp, [B, C])
        self.assertEqual((said["stopped"], said["why"]), ("NoKey", "key"))
        self.assertNotIn(tmp, said["words"])
        self.assertEqual(mode.files(tmp), before)
        self.assertIsNone(start(tmp, [B, A])["stopped"])   # with the right one beside it, it opens
        self.assertIsNone(start(tmp, [B])["stopped"])   # and everything is the first one's from then on

    def test_a_damaged_value_is_not_another_key(self):
        """Any one thing that opens proves the key: a damaged document's path stops nothing, a damaged pepper stops the start as
        no key would. Another key is told as one whatever is damaged, and so is any key where nothing opens."""
        tmp = folder("damaged-")   # one folder for all: at a new place a start reads every path (phone.follow_folder)
        docs = "; ".join(f"db.execute(\"INSERT INTO documents(id, profile_id, path, ext) VALUES('{n}', 1, ?, 'txt')\", "
                         f"(crypto.enc('/elsewhere/{n}.txt'),))" for n in "ab")   # fictional
        self.assertIsNone(start(tmp, then=f"{PROFILE}; {docs}")["stopped"])
        whole = mode.files(tmp)["sanguity.db"]
        first, every, pepper = ("UPDATE documents SET path=bad(path) WHERE path=(SELECT path FROM documents WHERE path LIKE 'enc:%' LIMIT 1)",
                                "UPDATE documents SET path=bad(path)", "UPDATE meta SET v=bad(v) WHERE k='pepper'")
        right = {(): None, (first,): None, (every,): None, (pepper,): "SystemExit", (first, pepper): "SystemExit", (every, pepper): "NoKey"}
        for sql, stopped in right.items():
            with open(path(tmp), "wb") as f:
                f.write(whole)
            with opened(path(tmp)) as db:
                db.create_function("bad", 1, damaged)
                for q in sql:
                    db.execute(q)
            before = mode.files(tmp)
            said = start(tmp, [B])
            self.assertEqual((said["stopped"], said["why"]), ("NoKey", "key"), sql)
            said = start(tmp)
            self.assertEqual((said["stopped"], said.get("why")), (stopped, "key" if stopped == "NoKey" else None), (sql, said))
            if stopped:
                self.assertNotIn(tmp, said["words"])
                self.assertEqual(mode.files(tmp)["sanguity.db"], before["sanguity.db"])
            self.assertEqual(names(path(tmp)), ["Olive"])

    def test_the_pepper_alone_tells_another_key(self):
        with contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            dbm.upgrade(db)
            crypto.keyring.hand_over([A])
            atrest.load_pepper(db)
            crypto.keyring.hand_over([B])
            with self.assertRaises(atrest.NoKey) as e:
                atrest.load_pepper(db)
            self.assertEqual(e.exception.why, "key")

    def test_bad_keys_are_refused_without_being_quoted(self):
        crypto.keyring.hand_over([A])
        secret = b"SECRETSECRETSECRETSECRETSECRET!"   # 31 bytes, made up
        for bad in ([], [secret], [secret + b"xx"], [secret + b"x"] * 2, [A, secret], [i.to_bytes(32) for i in range(65)],
                    secret + b"x", "SECRET", ["SECRETSECRETSECRETSECRETSECRETSE"], [None], 7):
            with self.assertRaises(ValueError) as e:
                crypto.keyring.hand_over(bad)
            self.assertNotIn("SECRET", str(e.exception))
            self.assertIsNone(e.exception.__context__)
            self.assertEqual(crypto.keyring.load()[0], A)   # those there stay
        crypto.keyring.hand_over([i.to_bytes(32) for i in range(64)])
        self.assertEqual(len(crypto.keyring.load()[1]), 64)

    def test_a_server_still_reads_its_file(self):   # and makes it on its first start
        tmp = mode.in_folder("sanguity-server-key-")
        for _ in range(2):
            self.assertIsNone(start(tmp, None, {"SANGUITY_PHONE": ""})["stopped"])
        key = os.path.join(tmp, "keys", "data_key")
        self.assertEqual(len(crypto.Keyring(key)._read()), 1)
        os.remove(key)
        r = mode.start_app(tmp, {"SANGUITY_PHONE": ""})
        self.assertEqual((r.returncode, r.stderr.strip()), (1, (
            f"No encryption key at {key}. This install's records are encrypted, and can't be read without the key they were "
            f"written with. Put that key file back at {key} (or set SANGUITY_KEY_FILE).")))
        self.assertFalse(os.path.exists(key))


def phone_holds(tmp):
    with (mock.patch.object(config, "DATA_DIR", tmp),   # weakened: only points the check at this test's folder
          mock.patch.object(config, "DB_PATH", path(tmp))):   # weakened: as above
        return phone.holds_records()


class Records(unittest.TestCase):
    def test_holds_what_lies_beside_a_database_with_no_profile(self):   # else a new key is made, and no start opens with it
        for name in ("before-update.db", "profiles/1/uploads/x"):
            tmp = folder("beside-")
            self.assertIsNone(start(tmp)["stopped"])
            self.assertFalse(phone_holds(tmp))
            other = folder("other-")
            older(other)
            os.makedirs(os.path.dirname(path(tmp, name)), exist_ok=True)
            os.rename(path(other), path(tmp, name))
            before = mode.files(tmp)
            self.assertTrue(phone_holds(tmp), name)
            self.assertEqual(mode.files(tmp), before)
        copy = path(tmp, "before-update.db")
        shutil.rmtree(path(tmp, "profiles"))
        with open(copy, "wb") as f:
            f.write(b"not a database" * 100)
        self.assertTrue(phone_holds(tmp))   # one that can't be read may have one

    def test_a_new_phone_stopped_part_way_holds_none(self):   # nor once the next start has copied what it left
        tmp = folder("part-way-")
        self.assertEqual(start(tmp, first="dbm.SCHEMA = dbm.SCHEMA[:40] + ['CREATE broken;']")["stopped"], "OperationalError")
        self.assertFalse(phone_holds(tmp))
        self.assertIsNone(start(tmp)["stopped"])
        self.assertEqual(names(path(tmp, "before-update.db")), [])
        self.assertFalse(phone_holds(tmp))

    def cut_short(self, many):
        """The data folder as a first start leaves it, killed after each of its first many changes to the files there: it stops
        itself at each (Linux's directory notes), and is copied."""
        tmp, first = folder("cut-short-"), """import fcntl, os, signal
at = os.open({!r}, os.O_RDONLY)
fcntl.fcntl(at, fcntl.F_SETSIG, signal.SIGSTOP)
fcntl.fcntl(at, fcntl.F_NOTIFY, fcntl.DN_CREATE | fcntl.DN_MODIFY | fcntl.DN_DELETE | fcntl.DN_MULTISHOT)"""
        script = SCRIPT.format(root=mode.ROOT, keys=[A], first=first.format(tmp), then="        pass")
        p = subprocess.Popen([sys.executable, "-c", script], env={**os.environ, **mode.data_env(tmp)},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        copies = []
        try:
            for n in range(many):
                _, status = os.waitpid(p.pid, os.WUNTRACED)
                self.assertTrue(os.WIFSTOPPED(status), (n, status))
                copies.append(shutil.copytree(tmp, path(folder("cut-short-"), "data")))
                os.kill(p.pid, signal.SIGCONT)
        finally:
            p.kill()
            p.wait()
        return copies

    def test_a_first_start_killed_at_any_of_its_first_writes_holds_none(self):   # else a new person may be asked for a key
        seen = set()
        for n, tmp in enumerate(self.cut_short(12)):
            sizes = tuple(os.path.getsize(path(tmp, name)) if os.path.exists(path(tmp, name)) else None
                          for name in ("sanguity.db", "sanguity.db-journal"))
            before = mode.files(tmp)
            self.assertFalse(phone_holds(tmp), (n, sizes))
            self.assertEqual(mode.files(tmp), before)
            if sizes not in seen:   # and the next start opens, with the new key it's then given
                said = start(tmp, (B,), {"TMPDIR": tmp}, f"from server import phone_backup; phone_backup.before_start([{B!r}])")
                self.assertIsNone(said["stopped"], (n, sizes, said))
                self.assertEqual(names(path(tmp)), [])
            seen.add(sizes)
        self.assertLessEqual({(0, 512), (4096, 512), (4096, None)}, seen)   # within that first write, and past it

    def test_only_the_journal_of_a_first_write_holds_none(self):
        ready = bytes.fromhex("d9d505f920a163d7 00000000 12345678 00000000 00000200 00001000") + bytes(484)   # SQLite's own
        tmp, other = folder("first-write-"), folder("pages-")
        for name, sql in (("empty", "PRAGMA journal_mode=WAL"), ("view", "CREATE VIEW a_view AS SELECT 1")):
            with opened(path(other, name)) as db:
                db.execute(sql)
        page, view = mode.files(other)["empty"], mode.files(other)["view"]   # one page each, with nothing in it and with something

        def holds(database, journal):
            for name, body in (("sanguity.db", database), ("sanguity.db-journal", journal)):
                with open(path(tmp, name), "wb") as f:
                    f.write(body)
            before = mode.files(tmp)
            held = phone_holds(tmp)
            self.assertEqual(mode.files(tmp), before)
            return held
        firsts = ((b"", bytes(8) + ready[8:]), (b"", ready), (page, ready))   # its mark is written once the rest is on disk
        for n, files in enumerate(firsts):
            self.assertFalse(holds(*files), n)
        for what, database, journal in (
                ("more than the header", b"", ready + bytes(4)), ("pages kept", b"", ready[:11] + b"\1" + ready[12:]),
                ("pages before", b"", ready[:19] + b"\1" + ready[20:]), ("pages before, one there", page, ready[:19] + b"\1" + ready[20:]),
                ("half a header", b"", ready[:100]), ("something after it", page, ready[:-1] + b"\1"), ("another mark", b"", b"x" + ready[1:]),
                ("zeros", b"", bytes(512)), ("two pages", page * 2, ready), ("something in the page", view, ready)):
            self.assertTrue(holds(database, journal), what)
        for name in ("sanguity.db-wal", "before-update.db", "profiles/1"):
            os.makedirs(os.path.dirname(path(tmp, name)), exist_ok=True)
            with open(path(tmp, name), "w") as f:
                f.write("not empty")
            for n, files in enumerate(firsts):
                self.assertTrue(holds(*files), (name, n))
            os.remove(path(tmp, name))

    def test_holds_records(self):
        self.assertFalse(phone_holds(os.path.join(mode.TMP, "none")))   # no folder
        tmp = folder("holds-")
        self.assertFalse(phone_holds(tmp))   # no database
        self.assertEqual(os.listdir(tmp).count("sanguity.db"), 0)
        open(path(tmp), "w").close()   # a first start stopped before its first step
        self.assertFalse(phone_holds(tmp))
        self.assertIsNone(start(tmp)["stopped"])
        self.assertFalse(phone_holds(tmp))
        self.assertIsNone(start(tmp, then=PROFILE)["stopped"])
        before = mode.files(tmp)
        self.assertTrue(phone_holds(tmp))
        self.assertEqual(mode.files(tmp), before)
        os.truncate(path(tmp), 100)
        self.assertTrue(phone_holds(tmp))
        self.assertEqual(os.path.getsize(path(tmp)), 100)

    def test_one_that_cant_be_read_holds_some(self):   # never "none", which would let a new key be made
        tmp = folder("unread-")
        with open(path(tmp), "wb") as f:
            f.write(b"not a database" * 100)
        self.assertTrue(phone_holds(tmp))
        with mock.patch.object(phone.os, "stat", side_effect=PermissionError(errno.EACCES, "no")):   # weakened: root reads any folder
            self.assertTrue(phone_holds(tmp))
        tmp = folder("unfinished-")
        mode.leave_journal(tmp)   # a write to undo first, which reading alone can't
        before = mode.files(tmp)
        self.assertTrue(phone_holds(tmp))
        self.assertEqual(mode.files(tmp), before)

    def test_one_only_in_the_log_is_found(self):   # stopped before its writes reached the database file
        tmp = folder("log-")
        with contextlib.suppress(AssertionError):   # (killed: it says nothing)
            start(tmp, then=PROFILE + "; import os; os._exit(9)")
        self.assertTrue(os.path.getsize(path(tmp, "sanguity.db-wal")))
        self.assertTrue(phone_holds(tmp))

    def lost(self, *kept):
        """A folder that held a profile, its database now empty, with only the files kept beside it."""
        tmp = folder("lost-")
        with contextlib.suppress(AssertionError):   # (killed: it says nothing)
            start(tmp, then=PROFILE + "; import os; os._exit(9)")
        shutil.copy(path(tmp), path(tmp, "before-update.db"))
        os.makedirs(path(tmp, "profiles/1"))
        shutil.copy(path(tmp, "sanguity.db-wal"), path(tmp, "sanguity.db-journal"))
        for name in ("sanguity.db-shm", "sanguity.db-wal", "sanguity.db-journal", "before-update.db"):
            if name not in kept and os.path.exists(path(tmp, name)):
                os.remove(path(tmp, name))
        if "profiles" not in kept:
            shutil.rmtree(path(tmp, "profiles/1"))
        os.truncate(path(tmp), 0)
        return tmp

    def test_records_beside_an_empty_or_missing_database_are_held(self):   # and opening it would delete the log
        for kept in ("sanguity.db-wal", "sanguity.db-journal", "before-update.db", "profiles"):
            tmp = self.lost(kept)
            for gone in (False, True):
                if gone:
                    os.remove(path(tmp))
                before = mode.files(tmp)
                self.assertTrue(phone_holds(tmp), (kept, gone))
                self.assertEqual(mode.files(tmp), before, (kept, gone))
        self.assertFalse(phone_holds(self.lost()))   # the empty file alone

    def test_a_start_makes_no_new_database_over_them(self):
        for kept in ("sanguity.db-wal", "before-update.db", "profiles"):
            tmp = self.lost(kept)
            for gone in (False, True):
                if gone:
                    os.remove(path(tmp))
                before = mode.files(tmp)
                said = start(tmp)
                self.assertEqual((said["stopped"], said.get("words")), ("DatabaseError", phone.LOST_SAID), (kept, gone))
                self.assertEqual(mode.files(tmp), before, (kept, gone))

    def test_a_first_start_stopped_as_it_made_the_file_starts_again(self):   # phone mode's database has a journal only then
        tmp = self.lost("sanguity.db-journal")
        self.assertIsNone(start(tmp)["stopped"])

    def test_a_newer_database_is_refused_unchanged(self):
        tmp = folder("newer-")
        self.assertIsNone(start(tmp, then=PROFILE)["stopped"])
        with opened(path(tmp)) as db:
            db.execute(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")
        before = mode.files(tmp)
        for keys in ((A,), None):   # which key doesn't matter to it
            said = start(tmp, keys)
            self.assertEqual((said["stopped"], said["why"]), ("Newer", "newer"))
            self.assertIn("newer Sanguity", said["words"])
        self.assertEqual(mode.files(tmp), before)


class BeforeUpdate(unittest.TestCase):
    def test_an_older_database_is_copied_before_it_changes(self):
        tmp = folder("update-")
        older(tmp)
        for end in ("", ".part", ".part-journal", ".part-wal"):   # the last update's, and a copy stopped part-way
            with open(path(tmp, "before-update.db" + end), "wb") as f:
                f.write(b"left")
        self.assertIsNone(start(tmp)["stopped"])
        copy = path(tmp, "before-update.db")
        self.assertEqual((version(copy), names(copy)), (OLD, ["Olive"]))
        self.assertEqual((version(path(tmp)), names(path(tmp))), (len(dbm.SCHEMA), ["Olive"]))
        self.assertEqual(stat.S_IMODE(os.stat(copy).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(tmp) if n.startswith("before-update")], ["before-update.db"])

    def test_what_is_only_in_the_log_is_copied_too(self):
        work, tmp = folder("logwork-"), folder("log-update-")
        older(work)
        with opened(path(work)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO profiles(name, created) VALUES('Ben', 0)")
            for name in ("sanguity.db", "sanguity.db-wal"):
                shutil.copy(path(work, name), path(tmp, name))
        self.assertIsNone(start(tmp)["stopped"])
        self.assertEqual(names(path(tmp, "before-update.db")), ["Olive", "Ben"])

    def test_the_copy_survives_its_update_cut_short(self):   # by a newer version of the app too, at every start, however old
        tmp, real = folder("short-"), len(dbm.SCHEMA)
        older(tmp)
        copy = path(tmp, "before-update.db")
        stops = "dbm.SCHEMA = dbm.SCHEMA[:{}] + ['SELECT 1;'] * {} + ['CREATE broken;']"
        for steps, more in ((OLD + 1, 0), (OLD + 1, 0), (real, 3), (real, 3)):   # the last two: a version with more steps
            said = start(tmp, first=stops.format(steps, more))
            self.assertEqual(said["stopped"], "OperationalError")
            self.assertEqual(version(path(tmp)), steps + more)
            self.assertEqual((version(copy), names(copy)), (OLD, ["Olive"]))
            os.utime(copy, (time.time() - 31 * 86400,) * 2)
        self.assertIsNone(start(tmp, first=stops.format(real, 3).replace("CREATE broken;", "SELECT 1;"))["stopped"])
        self.assertEqual((version(path(tmp)), version(copy)), (real + 4, OLD))   # finished: the copy is still that update's

    def test_the_copy_of_an_update_that_finished_is_replaced_by_the_next(self):
        tmp = folder("next-")
        older(tmp)
        copy = path(tmp, "before-update.db")
        self.assertIsNone(start(tmp, then=PROFILE)["stopped"])
        self.assertEqual((version(copy), names(copy)), (OLD, ["Olive"]))
        self.assertIsNone(start(tmp, first="dbm.SCHEMA = dbm.SCHEMA + ['SELECT 1;']")["stopped"])
        self.assertEqual((version(copy), names(copy)), (len(dbm.SCHEMA), ["Olive", "Olive"]))

    def test_no_copy_when_nothing_changes_and_the_last_one_goes_after_30_days(self):
        tmp = folder("nocopy-")
        copy = path(tmp, "before-update.db")
        for _ in range(2):   # the first makes the database, the second finds it up to date
            self.assertIsNone(start(tmp)["stopped"])
            self.assertFalse(os.path.exists(copy))
        for days, stays in ((29, True), (31, False)):
            with open(copy, "wb") as f:
                f.write(b"the last update's")
            os.utime(copy, (time.time() - days * 86400,) * 2)
            self.assertIsNone(start(tmp)["stopped"])
            self.assertEqual(os.path.exists(copy), stays, days)

    def test_no_room_for_the_copy_stops_the_start_with_the_database_as_it_was(self):
        tmp = folder("full-")
        older(tmp)
        with open(path(tmp, "before-update.db"), "wb") as f:
            f.write(b"the last update's")
        before = mode.files(tmp)
        # SQLite's own "full", from a limit on the copy's pages; then the file that can't even be made
        full = ("real = phone.sqlite3.connect\n"
                "def small(p, *a, **k):\n    db = real(p, *a, **k)\n"
                "    if 'before-update' in str(p):\n        db.execute('PRAGMA max_page_count=3')\n    return db\n"
                "phone.sqlite3.connect = small")
        unmade = ("import errno, os\nreal = os.open\n"
                  "def no_room(p, *a, **k):\n    if 'before-update' in str(p):\n"
                  "        raise OSError(errno.ENOSPC, 'No space left on device', p)\n    return real(p, *a, **k)\nos.open = no_room")
        for first in (full, unmade):
            said = start(tmp, first=first)
            self.assertEqual((said["stopped"], said["errno"]), ("OSError", errno.ENOSPC))
            self.assertNotIn(tmp, said["words"])
            self.assertEqual(mode.files(tmp), before)


    def test_the_copy_stays_however_old_with_no_database(self):
        tmp = folder("aged-")
        copy = path(tmp, "before-update.db")
        older(tmp)
        os.rename(path(tmp), copy)
        os.utime(copy, (time.time() - 31 * 86400,) * 2)
        for empty in (False, True):
            if empty:
                open(path(tmp), "w").close()
            with (mock.patch.object(config, "DATA_DIR", tmp),   # weakened: only points the copy at this test's folder
                  mock.patch.object(config, "DB_PATH", path(tmp))):   # weakened: as above
                phone.copy_before_update()
            self.assertEqual(names(copy), ["Olive"])

    def test_a_copy_that_cant_be_read_just_now_stops_the_start(self):   # it's still the good one: never replaced for a lock
        tmp = folder("locked-")
        older(tmp)
        copy = path(tmp, "before-update.db")
        self.assertEqual(start(tmp, first=f"dbm.SCHEMA = dbm.SCHEMA[:{OLD + 1}] + ['CREATE broken;']")["stopped"], "OperationalError")
        before = mode.files(tmp)
        with opened(copy) as db:
            db.execute("BEGIN EXCLUSIVE")
            said = start(tmp, first="real = phone.sqlite3.connect\n"
                                    "phone.sqlite3.connect = lambda *a, **k: real(*a, **{**k, 'timeout': 0})")
            db.execute("ROLLBACK")
        self.assertEqual((said["stopped"], said["words"]), ("OperationalError", "database is locked"))
        self.assertEqual(mode.files(tmp), before)
        self.assertEqual((version(copy), names(copy)), (OLD, ["Olive"]))

    def test_one_that_cant_be_read_stops_no_start_with_nothing_to_update(self):   # it's left alone, however old
        tmp = folder("unreadable-")
        older(tmp)
        copy = path(tmp, "before-update.db")
        self.assertIsNone(start(tmp)["stopped"])
        os.utime(copy, (time.time() - 31 * 86400,) * 2)
        with open(copy, "rb") as f:
            before = f.read()
        said = start(tmp, first="import sqlite3\nreal = phone.sqlite3.connect\n"
                                "def broken(p, *a, **k):\n    if 'before-update' in str(p):\n"
                                "        e = sqlite3.OperationalError('disk I/O error')\n"
                                "        e.sqlite_errorcode = sqlite3.SQLITE_IOERR_READ\n        raise e\n"
                                "    return real(p, *a, **k)\nphone.sqlite3.connect = broken")
        self.assertIsNone(said["stopped"])
        with open(copy, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_any_other_failure_of_the_copy_names_no_path(self):
        tmp = folder("denied-")
        older(tmp)
        before = mode.files(tmp)
        for call in ("open", "stat", "replace"):
            said = start(tmp, first=f"import errno, os\nreal = os.{call}\n"
                                    "def denied(p, *a, **k):\n    if 'before-update' in str(p):\n"
                                    "        raise OSError(errno.EACCES, 'Permission denied', p)\n    return real(p, *a, **k)\n"
                                    f"os.{call} = denied")
            self.assertEqual((said["stopped"], said["errno"], said["words"]),
                             ("PermissionError", errno.EACCES, f"[Errno {errno.EACCES}] Permission denied"), call)
            self.assertEqual(mode.files(tmp), before, call)


class Stop(unittest.TestCase):
    def test_a_stop_keeps_its_kind_and_names_no_path(self):
        for kind, why in ((atrest.NoKey, "key"), (phone.Newer, "newer"), (SystemExit, None)):
            with self.assertRaises(SystemExit) as stop, phone._quiet():
                raise kind(f"See {config.KEY_FILE} and {config.DATA_DIR}.")
            e = stop.exception
            self.assertEqual((type(e), getattr(e, "why", None)), (kind, why))
            self.assertEqual((str(e), e.code), ("See the key file and the data folder.",) * 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
