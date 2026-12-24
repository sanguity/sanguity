#!/usr/bin/env python3
"""The phone app's backup (server/phone_backup.py, server/routes_phone.py): everything on the phone in one encrypted file
that opens on its own, or with a password if the person set one.

- Password: kept sealed in one form however it's typed; short, long and well-known ones refused; nowhere in plain in the
  database, nor in the log or a refusal. One that can't be read stops a backup, never the app's start.
- File: opened here by hand, following the layout written down: the archive is whole and sealed, and holds every profile and
  file but not the copy made before an update. With a password it says nothing without it, whatever older file is at hand.
- Making: one at a time; too little room is said first; a full phone, a failure or a stop at any step leaves no file and
  says nothing of paths; the finished file is read back before it's offered.
- Asking: with records and none saved, or 30 days after the last one if there are new ones. Not saved is never "saved".
- Routes: in phone mode only.

Fictional data only.

  python3 tests/test_phone_backup.py
"""
import base64, contextlib, datetime, errno, io, json, logging, os, re, shutil, sqlite3, stat, struct, subprocess, sys, tarfile, tempfile, threading, unicodedata, unittest, zlib
from unittest import mock

import argon2

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

from server import atrest, backup, clock, config, crypto, db as dbm, doc_add, offsite, phone, phone_backup, profiles as prof, records, uploads   # noqa: E402
from server import route_policy as rp   # noqa: E402

inside, database = mode.inside, mode.database
FIXTURE = os.path.join(mode.ROOT, "tests", "fixtures", "importers", "sanguity", "export")
NAME, NOTE = "Robin Fairweather", b"A fictional visit note. "
WAS = "/api/phone/backup"
PASSWORD, OTHER = "Quartzheron éclair 47", "Marshlantern violin 93"   # made up
SPACE = shutil.disk_usage("/")


def setUpModule():
    tempfile.tempdir = os.path.join(mode.TMP, "tmp")   # the phone app's own TMPDIR
    os.makedirs(tempfile.tempdir)
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    tempfile.tempdir = None
    shutil.rmtree(mode.TMP, ignore_errors=True)


def set_password(text):
    return inside("POST", f"{WAS}/password", {"password": text})


def left():
    """What's in the backup's folder, [] with none."""
    folder = os.path.join(tempfile.gettempdir(), "backup")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def path(name):
    return os.path.join(tempfile.gettempdir(), "backup", name)


def read(p):
    with open(p, "rb") as f:
        return f.read()


def picture():
    """A small grey PNG: a scan, made here."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 40, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + b"\x80" * 40) * 40)) + chunk(b"IEND", b""))


class Case(unittest.TestCase):
    def setUp(self):   # as a phone just started, with no password, backup or profile
        phone_backup._offered = None
        phone_backup._clear()
        with database() as db:
            db.execute("DELETE FROM meta WHERE k IN (?, ?)", (phone_backup.PASSWORD_META, phone_backup.SAVED_META))
            for (pid,) in db.execute("SELECT id FROM profiles").fetchall():
                prof.delete_profile(db, pid)

    def keep_password(self, text=PASSWORD):
        r = set_password(text)
        self.assertEqual((r.status_code, r.json()["password"]), (200, True))

    def fill(self, name=NAME):
        """A profile with records, a document and an upload; its id."""
        pid = inside("POST", "/api/profiles", {"name": name}).json()["id"]
        with database() as db:
            prof.import_dataset(db, pid, FIXTURE)
            for file, body in (("notes/visit.txt", NOTE * 4000), ("scan.png", picture())):
                up = uploads.create(db, pid, mode.person_id())
                uploads.add_file(db, pid, up, file, io.BytesIO(body))
                uploads.finish(db, pid, up)
            doc_add.add(db, pid, phone.session(db), up, ["scan.png"], title="Referral letter")
        return pid

    def bump(self, pid):
        with database() as db:
            records._bump(db, pid)

    def make(self):
        r = inside("POST", WAS)
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()["name"]

    def refused(self, status, said):
        """A backup is refused so, in exactly those words, and leaves nothing."""
        r = inside("POST", WAS)
        self.assertEqual((r.status_code, r.json()), (status, {"detail": said}))
        self.assertEqual(left(), [])


@contextlib.contextmanager
def listening():
    """All that's logged and printed meanwhile, down to the least."""
    heard = io.StringIO()
    handler = logging.StreamHandler(heard)
    loggers = [logging.getLogger(n) for n in (None, "sanguity.security")]   # that one doesn't pass its lines up
    level = loggers[0].level
    for x in loggers:
        x.addHandler(handler)
    loggers[0].setLevel(logging.DEBUG)
    try:
        with contextlib.redirect_stdout(heard), contextlib.redirect_stderr(heard):
            yield heard
    finally:
        loggers[0].setLevel(level)
        for x in loggers:
            x.removeHandler(handler)


class Password(Case):
    def shown(self):
        r = inside("GET", f"{WAS}/password")
        return r.status_code, r.json()

    def test_off_until_its_set_then_seen_changed_and_turned_off(self):
        none = {"password": False, "saved": None, "ask": False}
        self.assertEqual(inside("GET", WAS).json(), none)
        self.assertEqual(self.shown(), (404, {"detail": rp.NOT_FOUND_SAID}))
        for text in (PASSWORD, OTHER):
            r = set_password(text)
            self.assertEqual((r.status_code, r.json()), (200, {**none, "password": True}))
            self.assertEqual(self.shown(), (200, {"password": text}))
        for _ in range(2):   # off already: nothing to say
            r = inside("DELETE", f"{WAS}/password")
            self.assertEqual((r.status_code, r.json()), (200, none))
        self.assertEqual(self.shown()[0], 404)

    def test_which_ones_are_refused(self):
        self.keep_password()
        most = config.PASSWORD_MAX
        for text, said in (("eleven char", phone_backup.SHORT_SAID), ("", phone_backup.SHORT_SAID), (None, phone_backup.SHORT_SAID),
                           (123456789012, phone_backup.SHORT_SAID), ([PASSWORD], phone_backup.SHORT_SAID),
                           (f"  {'eleven char':<40}", phone_backup.SHORT_SAID),   # the spaces don't count
                           ("e\u0301" * 11, phone_backup.SHORT_SAID),   # 22 characters as one kind of phone types them, 11 letters
                           ("Quartzheron \ud800 47", phone_backup.SHORT_SAID),   # half a character: nobody can type it
                           ("xq7 " * (most // 4) + "z", phone_backup.LONG_SAID),
                           ("password1234", phone_backup.COMMON_SAID), ("Correct Horse Battery Staple 1!", phone_backup.COMMON_SAID)):
            r = set_password(text)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": said}), text)
        for body in ({}, None, OTHER, [OTHER], {OTHER: OTHER}, 7):   # never said back, whatever it came in
            r = inside("POST", f"{WAS}/password", body)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": phone_backup.SHORT_SAID}), body)
        self.assertEqual(self.shown(), (200, {"password": PASSWORD}))   # as it was
        for text in ("xq7 heron 12", ("xq7 " * (most // 4))[:-1] + "z", " " + "e\u0301Q" * (most // 2)):   # the least, the most, the most once in form
            self.assertEqual(set_password(text).status_code, 200, len(text))

    def test_its_kept_in_one_form(self):   # as either kind of phone types it, or a password manager's paste
        for typed in (PASSWORD, unicodedata.normalize("NFD", PASSWORD), f" {PASSWORD}  ", unicodedata.normalize("NFD", PASSWORD) + "\n"):
            self.keep_password(typed)
            self.assertEqual(self.shown(), (200, {"password": PASSWORD}))
        self.keep_password(PASSWORD.replace(" ", "  ").upper())
        self.assertEqual(self.shown()[1], {"password": PASSWORD.replace(" ", "  ").upper()})   # capitals, and spaces within, are its own

    def unreadable(self):
        """Values PASSWORD_META can hold that can't be read: another key's, damaged, never sealed."""
        crypto.keyring.hand_over([b"g" * 32])   # made up, and gone after this
        try:
            gone = crypto.enc(PASSWORD)
        finally:
            crypto.keyring.hand_over([mode.KEY])
        good = crypto.enc(PASSWORD)
        return gone, good[:-6] + ("AAAA==" if good[-6:] != "AAAA==" else "BBBB=="), good[:20], crypto.FIELD, PASSWORD, ""

    def test_one_that_cant_be_read_stops_a_backup_and_nothing_else(self):
        self.fill()
        for n, value in enumerate(self.unreadable()):
            with self.subTest(n):
                with database() as db:
                    dbm.meta_set(db, phone_backup.PASSWORD_META, value)
                self.assertIs(inside("GET", WAS).json()["password"], True)   # there's one: it isn't said to be off
                self.assertEqual(self.shown(), (409, {"detail": phone_backup.UNREADABLE_SAID}))
                self.refused(409, phone_backup.UNREADABLE_SAID)
                if n % 2:
                    self.keep_password()
                    self.assertEqual(self.shown()[0], 200)
                else:
                    self.assertIs(inside("DELETE", f"{WAS}/password").json()["password"], False)
                inside("POST", f"{WAS}/done", {"name": self.make(), "saved": False})

    def test_a_start_seals_it_with_the_others_and_leaves_one_it_cant_read(self):   # which would stop every start
        self.keep_password()
        newer = b"n" * 32   # made up
        self.addCleanup(crypto.keyring.hand_over, [mode.KEY])
        with database() as db:
            crypto.keyring.hand_over([newer, mode.KEY])
            self.assertGreaterEqual(atrest.seal_everything(db)["fields"], 1)
            crypto.keyring.hand_over([newer])
            self.assertEqual(phone_backup.password(db), {"password": PASSWORD})
            crypto.keyring.hand_over([mode.KEY, newer])
            atrest.seal_everything(db)
            crypto.keyring.hand_over([mode.KEY])
            for value in self.unreadable():   # one never sealed too: sealing it would make it one that's read
                dbm.meta_set(db, phone_backup.PASSWORD_META, value)
                self.assertEqual(atrest.seal_everything(db)["fields"], 0)
                self.assertEqual(dbm.meta_get(db, phone_backup.PASSWORD_META), value)

    def test_its_in_no_log_no_refusal_and_not_in_plain_in_the_database(self):
        self.fill()
        behind = []

        def refusal(do, *a):
            with self.assertRaises((phone_backup.Refused, phone_backup.CannotRestore)) as caught:
                do(*a)
            e, seen = caught.exception, []
            while e is not None and e not in seen:   # and every error behind it
                seen.append(e)
                e = e.__cause__ or e.__context__
            behind.extend(f"{type(e).__name__} {e!r} {vars(e)}" for e in seen)
        with listening() as heard:
            self.keep_password()
            name = self.make()
            with open(path(name), "rb") as f:
                refusal(phone_backup._open_file, f, OTHER)
                refusal(phone_backup._open_file, f, PASSWORD + "\ud800")
            inside("POST", f"{WAS}/done", {"name": name, "saved": True})
            for bad in (PASSWORD[:11], PASSWORD * 20, PASSWORD + "\ud800"):
                said = set_password(bad).body.decode()
                self.assertNotIn("Quartz", said)
                with database() as db:
                    refusal(phone_backup.set_password, db, bad)
            with mock.patch.object(backup, "create", side_effect=OSError(errno.EIO, "failed", config.DB_PATH)):
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
            with mock.patch.object(phone_backup.low_level, "hash_secret_raw", side_effect=argon2.exceptions.HashingError(PASSWORD)):
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
        said = heard.getvalue()
        self.assertIn("the phone's backup failed: OSError", said)
        self.assertIn("the phone's backup failed: MemoryError", said)
        for secret in (mode.TMP, NAME, mode.KEY.decode(), "Quartz", "Marshlantern"):
            self.assertNotIn(secret, said + "".join(behind))
        with database() as db:
            sealed = dbm.meta_get(db, phone_backup.PASSWORD_META)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        raw = read(config.DB_PATH)
        self.assertIn(sealed.encode(), raw)
        for text in (PASSWORD.encode(), b"Quartz", base64.b64encode(PASSWORD.encode())):
            self.assertNotIn(text, raw)


class Making(Case):
    def parts(self, name):
        """The file's parts, by the layout phone_backup.py writes down: (the sealed archive's path, the keys' part)."""
        whole = read(path(name))
        self.assertEqual(whole[-8:], b"SGPHONE2")
        n = int.from_bytes(whole[-12:-8], "big")
        sealed = os.path.join(tempfile.mkdtemp(prefix="opened-"), "sealed")
        with open(sealed, "wb") as f:
            f.write(whole[:-12 - n])
        return sealed, whole[-12 - n:-12]

    def take_apart(self, name, password=None):
        """The file opened with nothing else, or with the password alone, every number written out here: (what its keys' part
        holds, the archive's path, its manifest)."""
        sealed, part = self.parts(name)
        if password is None:
            self.assertEqual(part[:1], b"\0")
            body = part[1:]
        else:
            self.assertEqual(part[:1], b"\1")
            key = argon2.low_level.hash_secret_raw(password.encode(), part[1:17], 3, 65536, 4, 32, argon2.low_level.Type.ID, 19)
            body = crypto.unseal(part[17:], {crypto.key_id(key): key})
        held = json.loads(body)
        self.assertEqual(set(held), {"format", "file", "keys", "updated"})
        self.assertEqual(held["format"], 1)
        held.update(file=base64.b64decode(held["file"]), keys=[base64.b64decode(k) for k in held["keys"]])
        archive = os.path.join(os.path.dirname(sealed), "archive.tar.gz")
        offsite.unseal_file(sealed, archive, [held["file"]])
        return held, archive, backup.verify(archive)

    def test_the_file_opens_on_its_own_and_holds_everything(self):
        self.holds_everything(None)

    def test_with_a_password_it_opens_with_that_alone(self):
        self.keep_password()
        self.holds_everything(PASSWORD)

    def holds_everything(self, password):
        pids = [self.fill(), self.fill("Olive Marsh")]
        for end in ("", ".part"):   # the copy made before an update stays out
            p = os.path.join(config.DATA_DIR, "before-update.db" + end)
            with open(p, "wb") as f:
                f.write(b"an older database")
            self.addCleanup(os.remove, p)
        before = int(clock.now().timestamp())
        name = self.make()
        self.assertEqual(name, f"Sanguity-backup-{datetime.date.today()}.sanguity")
        self.assertEqual(left(), [name])
        self.assertEqual([stat.S_IMODE(os.stat(p).st_mode) for p in (path(name), path(""))], [0o600, 0o700])
        held, archive, manifest = self.take_apart(name, password)
        self.assertEqual(held["keys"], [mode.KEY])
        self.assertNotEqual(held["file"], mode.KEY)
        self.assertLessEqual(before, held["updated"])
        self.assertIs(backup.seal_state(manifest), True)
        here = {rel: read(p) for rel, p in backup._data_files().items()}
        for pid in pids:
            self.assertEqual(len([r for r in here if r.startswith(f"profiles/{pid}/uploads/")]), 2, "the note and the document")
        self.assertEqual(set(manifest["files"]) - set(here) - {"server/server-settings.json"}, {"sanguity.db"})
        with tarfile.open(archive) as tar:
            self.assertEqual({r: tar.extractfile(r).read() for r in here}, here)
            copy = os.path.join(os.path.dirname(archive), "sanguity.db")
            with open(copy, "wb") as f:
                f.write(tar.extractfile("sanguity.db").read())
        with contextlib.closing(sqlite3.connect(copy)) as was, database() as db:
            named = backup.named_files(was)
            self.assertEqual((len(named), set(named) - set(manifest["files"])), (4, set()))
            for sql in ("SELECT id, name FROM profiles ORDER BY id", "SELECT COUNT(*) FROM events", "SELECT id, path FROM documents ORDER BY id"):
                rows = was.execute(sql).fetchall()
                self.assertTrue(rows)
                self.assertEqual(rows, [tuple(r) for r in db.execute(sql)])

    def test_every_key_handed_over_is_in_it_the_current_one_first(self):
        older = b"o" * 32   # made up
        crypto.keyring.hand_over([mode.KEY, older])
        self.addCleanup(crypto.keyring.hand_over, [mode.KEY])
        self.assertEqual(self.take_apart(self.make())[0]["keys"], [mode.KEY, older])

    def test_nothing_readable_is_in_the_file(self):
        pid = self.fill()
        for password in (None, PASSWORD):
            if password:
                self.keep_password(password)
            whole = read(path(self.make()))
            for text in (NAME, "Hemoglobin", "Lakeside Family Medicine", "Okafor", "visit.txt", "scan.png", "Referral letter", "sanguity.db",
                         "manifest.json", f"profiles/{pid}", NOTE.decode(), PASSWORD, "Quartz", mode.KEY.decode(), mode.TMP):
                self.assertNotIn(text.encode(), whole, text)
            self.assertNotIn(b"\x1f\x8b\x08", whole[:64])   # no gzip where the archive starts
            key = base64.b64encode(mode.KEY)   # what makes the first open on its own, and only the first
            self.assertEqual((key in whole, b'"keys"' in whole), (password is None,) * 2)

    def test_an_older_files_keys_open_nothing_of_one_with_a_password(self):
        self.fill()
        olds = [self.take_apart(self.make())[0]]
        self.keep_password(OTHER)
        olds.append(self.take_apart(self.make(), OTHER)[0])
        self.keep_password()
        sealed, part = self.parts(self.make())
        known = [k for old in olds for k in (*old["keys"], old["file"])]
        self.assertIn(mode.KEY, known)
        with self.assertRaises(offsite.Refused) as e:
            offsite.unseal_file(sealed, sealed + ".open", known)
        self.assertEqual(str(e.exception), offsite.Refused.NO_KEY)
        every = [*known, *map(offsite.outer_key, known)]
        self.assertNotIn(read(sealed)[4:8], [crypto.key_id(k) for k in every])
        for k in every:   # nor said to be sealed with another key than it is
            with self.assertRaises(crypto.KeyError_):
                list(crypto._stream_chunks(io.BytesIO(read(sealed)), {read(sealed)[4:8]: k}))
            with self.assertRaises(crypto.KeyError_):
                crypto.unseal(part[17:], {part[21:25]: k})

    def test_a_salt_of_its_own_and_no_costs_in_each_file(self):
        self.keep_password()
        held, parts = [], []
        for _ in range(2):
            name = self.make()
            parts.append(self.parts(name)[1])
            held.append(self.take_apart(name, PASSWORD)[0])
        self.assertNotEqual(parts[0][1:17], parts[1][1:17])
        self.assertNotEqual(held[0]["file"], held[1]["file"])
        body = len(json.dumps({**held[0], "file": "x" * 44, "keys": ["x" * 44]}, separators=(",", ":")))
        self.assertEqual(len(parts[0]), 1 + 16 + 4 + 4 + 12 + body + 16)   # all of it: its kind, salt, and what crypto.seal adds

    def test_a_password_turned_off_isnt_in_the_next_file(self):   # whose keys would open it
        self.fill()
        self.keep_password()
        with database() as db:
            sealed = dbm.meta_get(db, phone_backup.PASSWORD_META)
        inside("DELETE", f"{WAS}/password")
        _, archive, _ = self.take_apart(self.make())
        with tarfile.open(archive) as tar:
            copy = tar.extractfile("sanguity.db").read()
        self.assertNotIn(sealed[len(crypto.FIELD):].encode(), copy)
        self.assertNotIn(phone_backup.PASSWORD_META.encode(), copy)

    def test_a_password_set_while_one_is_made_isnt_in_it(self):   # its file, with no password, would give it away
        started, go, real, answers = threading.Event(), threading.Event(), backup.create, {}

        def create(**kw):
            started.set()
            self.assertTrue(go.wait(20))
            return real(**kw)
        with mock.patch.object(backup, "create", create):
            making = threading.Thread(target=lambda: answers.update(made=inside("POST", WAS)))
            making.start()
            self.assertTrue(started.wait(20))
            setting = threading.Thread(target=lambda: answers.update(set=set_password(PASSWORD)))
            setting.start()
            setting.join(1)
            self.assertNotIn("set", answers)
            go.set()
            making.join(60)
            setting.join(60)
        self.assertEqual([answers[k].status_code for k in ("made", "set")], [200, 200])
        with tarfile.open(self.take_apart(answers["made"].json()["name"])[1]) as tar:
            self.assertNotIn(phone_backup.PASSWORD_META.encode(), tar.extractfile("sanguity.db").read())
        self.assertIs(inside("GET", WAS).json()["password"], True)
        self.take_apart(self.make(), PASSWORD)

    def test_too_little_memory_for_the_password_is_a_backup_that_failed(self):
        self.fill()
        self.keep_password()
        none = argon2.exceptions.HashingError("Memory allocation error")
        with mock.patch.object(phone_backup.low_level, "hash_secret_raw", side_effect=none):
            with self.assertRaises(MemoryError) as e:
                phone_backup._password_key(PASSWORD, bytes(16))
            self.assertEqual((e.exception.__cause__, e.exception.__context__), (None, None))
            with self.assertLogs("sanguity", "ERROR") as heard:
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
        self.assertEqual([x.getMessage() for x in heard.records], ["the phone's backup failed: MemoryError"])
        self.make()

    def test_two_at_once_make_one(self):
        self.fill()
        earlier = self.make()
        started, go, real, answers = threading.Event(), threading.Event(), backup.create, []

        def create(**kw):
            started.set()
            self.assertTrue(go.wait(20))
            return real(**kw)
        with mock.patch.object(backup, "create", create):
            first = threading.Thread(target=lambda: answers.append(inside("POST", WAS)))
            first.start()
            try:
                self.assertTrue(started.wait(20))
                r = inside("POST", WAS)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_backup.BUSY_SAID}))
                # the one offered before is gone, and an answer about it, late, isn't taken for the one being made
                self.assertIsNone(inside("POST", f"{WAS}/done", {"name": earlier, "saved": True}).json()["saved"])
            finally:
                go.set()
                first.join(60)
        self.assertEqual(answers[0].status_code, 200)
        self.assertEqual(left(), [answers[0].json()["name"]])
        self.make()   # and another can be made after

    def test_too_little_room_is_said_first(self):
        pid = self.fill()
        with open(os.path.join(config.DATA_DIR, "profiles", str(pid), "big"), "wb") as f:   # sparse: takes no room
            f.truncate(450 * 2**20 - phone_backup._needed() // 2)
        with mock.patch.object(shutil, "disk_usage", lambda p: SPACE._replace(free=300 * 2**20)), \
                mock.patch.object(backup, "create", side_effect=AssertionError("begun")):   # weakened: proves nothing is begun
            self.refused(507, "There isn't enough space on this phone. This needs about 900 MB free, and there's 300 MB.")

    def test_a_full_phone_at_any_step_leaves_nothing_behind(self):
        self.fill()
        # told: whether anything made is still there as it's told. If not, there's room again, and no figures are given
        for obj, name, nth, told in ((os, "makedirs", 1, False), (tarfile.TarFile, "addfile", 3, False),
                                     (crypto, "replace_synced", 1, False), (crypto.StreamWriter, "_emit", 1, True),
                                     (crypto, "replace_synced", 2, True), (crypto, "replace_synced", 3, True)):
            real, calls = getattr(obj, name), []

            def full(*a, **kw):
                calls.append(1)
                if len(calls) == nth:
                    raise OSError(errno.ENOSPC, "No space left on device", config.DB_PATH)
                return real(*a, **kw)

            def usage(p):   # full once it has failed, for as long as what was made is there
                return SPACE._replace(free=100 * 2**10 if len(calls) >= nth and left() else 2**40)
            with self.subTest(step=(name, nth)), mock.patch.object(obj, name, full), mock.patch.object(shutil, "disk_usage", usage):
                r = inside("POST", WAS)
                self.assertEqual(r.status_code, 507)
                if not told:
                    self.assertEqual(r.json()["detail"], phone_backup.FULL_SAID)
                else:
                    need, free = self.figures(r.json()["detail"])
                    self.assertLess(free, need)
                    self.assertEqual(free, 100 * 2**10)
                self.assertEqual(left(), [])
        self.make()

    def figures(self, said):
        """The two sizes, in bytes, of NO_ROOM_SAID's words."""
        m = re.fullmatch(r"There isn't enough space on this phone\. This needs about (\S+) (\w+) free, and there's (\S+) (\w+)\.", said)
        self.assertIsNotNone(m, said)
        unit = {"bytes": 1, "KB": 2**10, "MB": 2**20, "GB": 2**30}
        return float(m[1]) * unit[m[2]], float(m[3]) * unit[m[4]]

    def test_the_words_never_say_there_is_as_much_as_it_needs(self):
        mb = 2**20
        self.assertEqual(self.figures(phone_backup.NoRoom(900 * mb, 300 * mb).said), (900 * mb, 300 * mb))
        for need, free in ((mb, 2 * mb), (mb, mb), (900 * mb, 900 * mb - 1), (None, mb), (mb, None)):   # the third reads the same
            self.assertEqual(phone_backup.NoRoom(need, free).said, phone_backup.FULL_SAID, (need, free))

    def test_with_no_temporary_folder_to_write_to(self):   # as on a full phone, where Python finds none it can use
        self.fill()
        none = FileNotFoundError(errno.ENOENT, f"No usable temporary directory found in ['{mode.TMP}']")
        for free, status in ((0, 507), (2**40, 500)):
            with mock.patch.object(tempfile, "gettempdir", side_effect=none), \
                    mock.patch.object(shutil, "disk_usage", lambda p: SPACE._replace(free=free)):
                r = inside("POST", WAS)
            self.assertEqual(r.status_code, status)
            if status == 507:
                self.assertEqual(self.figures(r.json()["detail"])[1], 0)
            else:
                self.assertEqual(r.json(), {"detail": phone_backup.NOT_WHOLE_SAID})
        self.make()   # not still "being made"

    def test_a_database_copy_that_fills_the_phone_is_told_as_that(self):   # SQLite's own error, a real one

        def full(copy):
            with contextlib.closing(sqlite3.connect(copy)) as db:
                db.execute("PRAGMA max_page_count=1")
                db.execute("CREATE TABLE t(x)")
        with mock.patch.object(backup, "_snapshot", full):
            self.refused(507, phone_backup.FULL_SAID)   # this computer has room

    def test_the_finished_file_is_read_back_before_its_offered(self):
        self.fill()
        older = b"o" * 32   # made up
        crypto.keyring.hand_over([mode.KEY, older])
        self.addCleanup(crypto.keyring.hand_over, [mode.KEY])
        seal_file, keys_part = offsite.seal_file, phone_backup._keys_part

        def changed(src, dest, key):
            out = seal_file(src, dest, key)
            with open(dest, "r+b") as f:
                f.seek(200)
                was = f.read(1)
                f.seek(200)
                f.write(bytes([was[0] ^ 1]))
            return out

        def another(src, dest, key):   # sealed well, but not what was archived
            with open(src, "ab") as f:
                f.write(b"more")
            return seal_file(src, dest, key)

        def part(change):   # the keys' part written with something else in it: change(file key, keys, time, password)
            return phone_backup, "_keys_part", lambda *a: keys_part(*change(*a))
        fakes = {"archive changed": (offsite, "seal_file", changed), "another archive": (offsite, "seal_file", another),
                 "part changed": (phone_backup, "_keys_part", lambda *a: (lambda b: b[:-1] + bytes([b[-1] ^ 1]))(keys_part(*a))),
                 "another password": part(lambda f, k, at, t: (f, k, at, OTHER)),
                 "a wrong key": part(lambda f, k, at, t: (f, [b"w" * 32, *k[1:]], at, t)),
                 "a wrong older key": part(lambda f, k, at, t: (f, [k[0], b"w" * 32], at, t)),
                 "no older key": part(lambda f, k, at, t: (f, k[:1], at, t)),
                 "the older key first": part(lambda f, k, at, t: (f, k[::-1], at, t)),
                 "a wrong time": part(lambda f, k, at, t: (f, k, at + 1, t)),
                 "open": part(lambda f, k, at, t: (f, k, at, None))}   # with a password kept
        for password in (None, PASSWORD):
            if password:
                self.keep_password(password)
            for what, fake in fakes.items():
                if what == "open" and not password:
                    continue
                with self.subTest(what, password=password), mock.patch.object(*fake), self.assertLogs("sanguity", "ERROR"):
                    self.refused(500, phone_backup.NOT_WHOLE_SAID)
                phone_backup._clear()   # one offered all the same isn't the next one's
        self.assertIsNone(inside("GET", WAS).json()["saved"])

    def test_a_refusal_keeps_no_error_behind_it(self):   # its words can hold a path
        for code, status in ((errno.EIO, 500), (errno.ENOSPC, 507)):
            with database() as db, mock.patch.object(backup, "create", side_effect=OSError(code, "failed", config.DB_PATH)):
                with self.assertRaises(phone_backup.Refused) as e:
                    phone_backup.make(db)
            self.assertEqual((e.exception.status, e.exception.__cause__, e.exception.__context__), (status, None, None))
            self.assertEqual(left(), [])

    def test_a_stop_at_any_moment_leaves_the_next_one_free(self):   # the phone ends the app: each in a process of its own
        tmp = mode.in_folder("sanguity-phone-backup-stop-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "tmp"))

        def run(body):
            script = (f"import asyncio, json, os, sys; sys.path.insert(0, {mode.ROOT!r})\n"
                      "from server import backup, crypto, db as dbm, main, offsite, phone_backup as pb, profiles as prof, records\n"
                      f"crypto.keyring.hand_over([{mode.KEY!r}])\n"
                      "async def go():\n    async with main.lifespan(main.app):\n        db = dbm.connect()\n"
                      + "".join(f"        {line}\n" for line in body) + "asyncio.run(go())\n")
            r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                               env={**os.environ, **mode.data_env(tmp), "TMPDIR": os.path.join(tmp, "tmp")})
            self.assertEqual(r.returncode, 9, r.stderr[-2000:])
            return json.loads(r.stdout.splitlines()[-1])
        say = "print(json.dumps([pb.status(db), sorted(os.listdir(pb._folder())) if os.path.isdir(pb._folder()) else []]), flush=True)"
        end = "os._exit(9)"
        shown = run(["pid = prof.create_profile(db, 'Olive')", "records._bump(db, pid)", say, end])
        self.assertEqual(shown, [{"password": False, "saved": None, "ask": True}, []])
        half = run([f"pb.set_password(db, {PASSWORD!r})", "def stop(*a):", f"    {say}", f"    {end}", "pb._keys_part = stop", "pb.make(db)"])
        self.assertEqual(half, [{"password": True, "saved": None, "ask": True}, ["sealed"]])
        name = run(["n = pb.make(db)['name']", say, end])   # what was left is out of the way; stopped with the save sheet up
        self.assertEqual(name[0], {"password": True, "saved": None, "ask": True})
        self.assertEqual(len(name[1]), 1)
        late = run([f"pb.done(db, {name[1][0]!r}, True)", say, end])   # which nobody can say was saved now
        self.assertIsNone(late[0]["saved"])


class Asking(Case):
    START = datetime.datetime(2026, 12, 23, 23, 30)

    def on_day(self, n):
        day = self.START + datetime.timedelta(days=n)
        return mock.patch.object(clock, "now", lambda tz=None: day)   # weakened: the day is the test's

    def ask(self, n):
        with self.on_day(n):
            return inside("GET", WAS).json()["ask"]

    def test_when_it_asks(self):
        self.assertFalse(self.ask(0))   # no profile
        pid = inside("POST", "/api/profiles", {"name": NAME}).json()["id"]
        self.assertFalse(self.ask(0))   # one with no records yet
        self.bump(pid)
        self.assertTrue(self.ask(0))
        with self.on_day(0):
            r = inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertEqual(r.json(), {"password": False, "saved": "2026-12-23", "ask": False})
        self.assertEqual(left(), [])
        self.assertFalse(self.ask(31))   # nothing new
        self.bump(pid)
        self.assertEqual([self.ask(n) for n in (0, 29, 30, 31)], [False, False, True, True])
        self.assertTrue(self.ask(-400))   # saved while the phone's clock was far ahead

    def test_a_test_versions_note_counts_as_none(self):   # its file can't be opened any more
        self.fill()
        with database() as db:
            dbm.meta_set(db, "phone.backup", json.dumps({"at": dbm.now(), "revs": phone_backup._revs(db)}))
        self.addCleanup(self.forget, "phone.backup")
        self.assertEqual(inside("GET", WAS).json(), {"password": False, "saved": None, "ask": True})

    def forget(self, k):
        with database() as db:
            dbm.meta_set(db, k, None)

    def test_a_new_profile_with_records_is_new_and_a_deleted_one_isnt(self):
        pids = [inside("POST", "/api/profiles", {"name": n}).json()["id"] for n in (NAME, "Olive")]
        for pid in pids:
            self.bump(pid)
        with self.on_day(0):
            inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        with database() as db:
            prof.delete_profile(db, pids[1])
        self.assertFalse(self.ask(31))
        pid = inside("POST", "/api/profiles", {"name": "Ben"}).json()["id"]
        self.assertFalse(self.ask(31))
        self.bump(pid)
        self.assertTrue(self.ask(31))

    def test_what_changes_while_its_made_is_new(self):
        pid, real = inside("POST", "/api/profiles", {"name": NAME}).json()["id"], backup.create
        self.bump(pid)

        def create(**kw):
            out = real(**kw)
            self.bump(pid)
            return out
        with self.on_day(0), mock.patch.object(backup, "create", create):
            inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertTrue(self.ask(31))

    def test_not_saved_means_not_saved(self):
        self.fill()
        for said in (False, None, "yes", 1):
            name = self.make()
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": said})
            self.assertEqual((r.status_code, r.json()), (200, {"password": False, "saved": None, "ask": True}))
            self.assertEqual(left(), [])
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": True})   # already gone
            self.assertIsNone(r.json()["saved"])
        self.make()   # and no word at all
        self.assertIsNone(inside("GET", WAS).json()["saved"])

    def test_another_files_name_changes_nothing(self):
        name = self.make()
        for other in ("../backup/" + name, "", None, 7, [name], "Sanguity-backup-2020-01-01.sanguity"):
            r = inside("POST", f"{WAS}/done", {"name": other, "saved": True})
            self.assertEqual((r.status_code, r.json()["saved"]), (200, None), other)
            self.assertEqual(left(), [name])

    def test_a_note_that_fails_can_be_made_again(self):
        name = self.make()
        with mock.patch.object(dbm, "meta_set", side_effect=sqlite3.OperationalError("database or disk is full")):
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": True})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn(b"disk", r.body)
        self.assertEqual(left(), [])
        self.assertIsNone(inside("GET", WAS).json()["saved"])
        self.assertIsNotNone(inside("POST", f"{WAS}/done", {"name": name, "saved": True}).json()["saved"])


class Routes(unittest.TestCase):
    def test_a_server_has_none_of_these(self):
        tmp = mode.in_folder("sanguity-phone-backup-server-")
        self.addCleanup(shutil.rmtree, tmp, True)
        script = (f"import sys; sys.path.insert(0, {mode.ROOT!r})\nfrom server import main, route_policy as rp\n"
                  "print([p for p in rp.api_pairs(main.app) if '/phone/' in p[1]], len(rp.api_pairs(main.app)) > 100, "
                  "'server.routes_phone' in sys.modules)")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120,
                           env={**os.environ, **mode.data_env(tmp), "SANGUITY_PHONE": ""})
        self.assertEqual(r.stdout, "[] True False\n", r.stderr[-2000:])

    def test_only_the_app_itself_is_answered(self):
        routes = [p for p in rp.PHONE if p[1].startswith("/api/phone/")]
        self.assertEqual(len(routes), 7)   # the backup's six, and the end of a reading
        for method, route in routes:
            self.assertEqual(mode.client.request(method, route, headers=mode.H).status_code, 404, route)
            if method != "GET":
                self.assertEqual(inside(method, route, {}, {"x-sanguity": ""}).status_code, 403, route)


if __name__ == "__main__":
    unittest.main(verbosity=2)
