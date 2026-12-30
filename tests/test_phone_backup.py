#!/usr/bin/env python3
"""The phone app's backup (server/phone_backup.py, server/routes_phone.py): everything on the phone in one encrypted file
that opens on its own, or with a password if the person set one.

- Password: kept sealed in one form however it's typed; short, long and well-known ones refused; nowhere in plain in the
  database, nor in the log or a refusal. One that can't be read stops a backup, never the app's start.
- File: opened here by hand, following the layout written down: the archive is whole and sealed, and holds every profile and
  file but not the copy made before an update. With a password it says nothing without it, whatever older file is at hand.
- Making: one at a time; too little room is said first; a full phone, a failure or a stop at any step leaves no file and
  says nothing of paths; the finished file is read back before it's offered. None is made of records that are damaged, or that
  a restore would refuse, and it says so.
- Asking: with records and none saved, or 30 days after the last one if there are new ones. Not saved is never "saved".
  New is a row written in any table a person's records, settings or files are in, never opening the app or reading.
- Routes: in phone mode only.

Fictional data only.

  python3 tests/test_phone_backup.py
"""
import base64, contextlib, contextvars, datetime, errno, io, json, logging, os, re, shutil, sqlite3, stat, struct, subprocess, sys, tarfile, tempfile, threading, unicodedata, unittest, zlib
from unittest import mock

import argon2

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
from test_phone_key import faulty, unmatched

from server import atrest, backup, clock, config, crypto, db as dbm, doc_add, offsite, phone, phone_backup, profiles as prof, records, sandbox, uploads   # noqa: E402
from server import (appeals, calendar, costplan, crossmatch, csvmap, doccat, docrules, edits, family, followups, history, insurance,   # noqa: E402
                    journal, journal_photos, labmap, lookmarks, med_log, med_reminders, med_supply, medications, oop, rec_requests,
                    settings, share_links, unitchoices, visitprep, watch_store)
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


def picture(shade=0x80):
    """A small grey PNG: a scan, made here."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 40, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress((b"\0" + bytes([shade]) * 40) * 40)) + chunk(b"IEND", b""))


LABS = {"events": [], "labs": [{"name": "Sodium", "unit": "mmol/L", "pts": [["2026-12-01", 140]]}]}   # made up
# the tables a write to by its own function leaves records_rev as it was (some of an import's are moved with the rest of it)
STILL = {"calendar_feeds", "csv_maps", "insurance_plans", "journal_photos", "journal_spots", "labmaps", "look_marks", "profiles",
         "settings", "settings, the person's", "share_links", "unit_choices", "visit_prep_items"}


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
            unpacked = os.path.join(prof.imported_dir(pid), prof.UNPACKING + "1")   # as the app does, so its files are the profile's
            shutil.copytree(FIXTURE, unpacked, copy_function=lambda a, b: crypto.write_file(b, read(a)))
            prof.import_dataset(db, pid, unpacked, unpacked=True)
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
        none = {"password": False, "saved": None, "ask": False, "lacks_said": None}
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
            with mock.patch.object(backup, "create", side_effect=OSError(errno.EIO, "failed", config.DB_PATH)):   # weakened: a disk error no test can cause
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
            with mock.patch.object(phone_backup.low_level, "hash_secret_raw", side_effect=argon2.exceptions.HashingError(PASSWORD)):   # weakened: too little memory, made up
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
            # each profile's upload and document, and its export's two, one of which that export itself has no file for
            lacking = {f"profiles/{pid}/imported/{i}/documents/4/scan.png" for pid, i in was.execute(
                "SELECT profile_id, id FROM imports WHERE origin='dataset'")}
            self.assertEqual((len(named), len(lacking), set(named) - set(manifest["files"])), (8, 2, lacking))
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
        with mock.patch.object(backup, "create", create):   # weakened: the real one, held till the test goes on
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
        with mock.patch.object(phone_backup.low_level, "hash_secret_raw", side_effect=none):   # weakened: too little memory, made up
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
        with mock.patch.object(backup, "create", create):   # weakened: the real one, held till the test goes on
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
        with (mock.patch.object(shutil, "disk_usage", lambda p: SPACE._replace(free=300 * 2**20)),   # weakened: the room there is, made up
              mock.patch.object(backup, "create", side_effect=AssertionError("begun"))):   # weakened: proves nothing is begun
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
            with self.subTest(step=(name, nth)), mock.patch.object(obj, name, full), mock.patch.object(shutil, "disk_usage", usage):   # weakened: a full phone, made up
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
            with (mock.patch.object(tempfile, "gettempdir", side_effect=none),   # weakened: no folder it can use, made up
                  mock.patch.object(shutil, "disk_usage", lambda p: SPACE._replace(free=free))):   # weakened: the room there is, made up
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
        with mock.patch.object(backup, "_snapshot", full):   # weakened: SQLite's own error, on a copy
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
                with self.subTest(what, password=password), mock.patch.object(*fake), self.assertLogs("sanguity", "ERROR"):   # weakened: the real part, with one thing wrong
                    self.refused(500, phone_backup.NOT_WHOLE_SAID)
                phone_backup._clear()   # one offered all the same isn't the next one's
        self.assertIsNone(inside("GET", WAS).json()["saved"])

    def test_damaged_records_are_never_saved(self):
        said, pid = "Some of the records on this phone are damaged, so a backup wasn't made.", self.fill()
        with database() as db:   # a page of the events' overwritten, as failing memory does; kept to put back
            root, size = db.execute("SELECT rootpage FROM sqlite_master WHERE name='events'").fetchone()[0], db.execute("PRAGMA page_size").fetchone()[0]
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with open(config.DB_PATH, "r+b") as f:
            f.seek((root - 1) * size)
            page = f.read(size)
            f.seek((root - 1) * size)
            f.write(b"\xff" * size)
        try:
            self.refused(409, said)
            self.assertIs(inside("GET", WAS).json()["ask"], True)   # it can't be told, and that isn't an error
        finally:
            with open(config.DB_PATH, "r+b") as f:
                f.seek((root - 1) * size)
                f.write(page)
        # what SQLite's own check passes, but a restore of it wouldn't
        with database() as db:
            (event, body), pepper = db.execute("SELECT id, body FROM events").fetchone(), dbm.meta_get(db, "pepper")
        write, keep = "UPDATE events SET body=? WHERE id=?", "UPDATE meta SET v=? WHERE k='pepper'"
        for do, undo in (((write, (b"\xff\0", event)), (write, (body, event))),
                         (("UPDATE events SET body=CAST(x'ff00ff' AS TEXT) WHERE id=?", (event,)), (write, (body, event))),
                         (("UPDATE profiles SET created='yesterday'",), ("UPDATE profiles SET created=0",)),
                         (("CREATE TABLE someone_elses(x)",), ("DROP TABLE someone_elses",)),
                         (("INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(?, '../x', 'png', 1, 0)", (pid,)),
                          ("DELETE FROM journal_photos",)),
                         ((keep, ("",)), (keep, (pepper,)))):
            with self.subTest(do[0]):
                with database() as db:
                    db.execute(*do)
                try:
                    self.refused(409, said)
                finally:
                    with database() as db:
                        db.execute(*undo)
        self.make()

    def test_a_check_that_fails_for_another_reason_isnt_called_damage(self):
        self.fill()
        full = sqlite3.OperationalError("database or disk is full")
        full.sqlite_errorcode = sqlite3.SQLITE_FULL
        with mock.patch.object(phone_backup, "_rows_fit", side_effect=full):   # weakened: SQLite's own error, with no phone to fill
            self.refused(507, phone_backup.FULL_SAID)
        for error in (MemoryError(), OSError(errno.EIO, "failed", config.DB_PATH)):
            fails = mock.patch.object(phone_backup, "_rows_fit", side_effect=error)   # weakened: a phone's own faults, made up
            with fails, self.assertLogs("sanguity", "ERROR") as heard:
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
            self.assertNotIn(config.DATA_DIR, str(heard.output))
        create = backup.create   # and a profile made meanwhile, whose files are in the archive but not its row

        def meanwhile(**kw):
            out = create(**kw)
            contextvars.Context().run(self.fill, "Olive")   # by another request: nothing this one saved (db.saved)
            return out
        with mock.patch.object(backup, "create", meanwhile), self.assertLogs("sanguity", "ERROR"):   # weakened: the real one, with a profile made after it
            self.refused(500, phone_backup.NOT_WHOLE_SAID)
        self.make()

    def test_an_index_that_doesnt_match_stops_no_backup(self):   # a restore makes it again, as it holds nothing of its own
        def put_right(sql):   # whatever fails here, or every test after it would meet the damage
            with database() as db:
                db.execute("PRAGMA writable_schema=ON")
                db.execute("UPDATE sqlite_master SET sql=? WHERE name='profiles'", (sql,))
                db.execute("PRAGMA writable_schema=RESET")
                db.execute("REINDEX")
        self.fill("Olive")
        with database() as db:
            self.addCleanup(put_right, db.execute("SELECT sql FROM sqlite_master WHERE name='profiles'").fetchone()[0])
            unmatched(db)
            unmatched(db, "events_profile")
        self.make()
        with database() as db:   # another fault does, though a newer SQLite names the indexes before it
            faulty(db)
        self.refused(409, "Some of the records on this phone are damaged, so a backup wasn't made.")

    def test_a_refusal_keeps_no_error_behind_it(self):   # its words can hold a path
        for code, status in ((errno.EIO, 500), (errno.ENOSPC, 507)):
            with database() as db, mock.patch.object(backup, "create", side_effect=OSError(code, "failed", config.DB_PATH)):   # weakened: the disk's error is made: what the refusal keeps of it is asked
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
        self.assertEqual(shown, [{"password": False, "saved": None, "ask": True, "lacks_said": None}, []])
        half = run([f"pb.set_password(db, {PASSWORD!r})", "def stop(*a):", f"    {say}", f"    {end}", "pb._keys_part = stop", "pb.make(db)"])
        self.assertEqual(half, [{"password": True, "saved": None, "ask": True, "lacks_said": None}, ["sealed"]])
        name = run(["n = pb.make(db)['name']", say, end])   # what was left is out of the way; stopped with the save sheet up
        self.assertEqual(name[0], {"password": True, "saved": None, "ask": True, "lacks_said": None})
        self.assertEqual(len(name[1]), 1)
        late = run([f"pb.done(db, {name[1][0]!r}, True)", say, end])   # which nobody can say was saved now
        self.assertIsNone(late[0]["saved"])


class Added(Case):
    """A backup picked or shared as a file of records is told to be one, with nothing of it opened, kept or left."""

    def added(self, pid, *files):
        folder = os.path.join(tempfile.gettempdir(), "adding")
        os.makedirs(folder)
        for n, (_, raw) in enumerate(files):
            with open(os.path.join(folder, str(n)), "wb") as f:
                f.write(raw)
        no = AssertionError("it was opened")
        with mock.patch.object(phone_backup, "_open_file", side_effect=no), mock.patch.object(sandbox, "run", side_effect=no):   # weakened: nothing may open it, nor any reader read it
            r = inside("POST", f"/api/profiles/{pid}/phone/add", {"names": [name for name, _ in files]})
        self.assertFalse(os.path.exists(folder))
        return r

    def test_a_backup(self):
        pid = self.fill()
        plain = read(path(self.make()))
        self.keep_password()
        locked = read(path(self.make()))
        with database() as db:
            before = db.execute("SELECT COUNT(*) FROM uploads").fetchone()[0], db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        csv = ("labs.csv", b"Date,Test,Result,Unit\n2025-04-01,Ferritin,41,ng/mL\n")
        for files in ([("rosa.sanguity", plain)], [("rosa.sanguity", locked)], [("rosa.zip", plain)], [csv, ("rosa.sanguity", locked)],
                      [("older.sanguity", plain[:-1] + b"1")], [("newer.sanguity", plain[:-1] + b"3")], [("cut short.sanguity", plain[:len(plain) // 2])]):
            with self.subTest([n for n, _ in files]):
                r = self.added(pid, *files)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": "This is a Sanguity backup. Bringing it back replaces everything on this phone.", "backup": True}))
        with database() as db:
            self.assertEqual((db.execute("SELECT COUNT(*) FROM uploads").fetchone()[0], db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]), before)

    def test_what_isnt_one(self):
        for raw in (b"", b"S", b"SGPHONE", b"SGPHONE2 is how it ends", b"x" * 40 + b"SGPHONEx", b"PK\x03\x04"):
            self.assertFalse(phone_backup.is_one(io.BytesIO(raw)), raw)


class Lacking(Case):
    """A file the records name that's gone from the phone, or damaged there: the backup is made, and says so."""
    def fill(self):
        """A profile whose files are all there (one of the fixture's documents isn't)."""
        pid = super().fill()
        (gone,) = backup._missing(config.DB_PATH, backup._data_files())
        os.makedirs(os.path.dirname(os.path.join(config.DATA_DIR, gone)))
        crypto.write_file(os.path.join(config.DATA_DIR, gone), picture())
        return pid

    def files(self, pid):
        """{kind: the paths of the profile's files}."""
        with database() as db:
            kinds = backup.named_files(db)
        return {k: [os.path.join(config.DATA_DIR, n) for n in sorted(kinds) if kinds[n] == k and n.startswith(f"profiles/{pid}/")] for k in set(kinds.values())}

    def done(self, name, saved=True):
        return inside("POST", f"{WAS}/done", {"name": name, "saved": saved}).json()["lacks_said"]

    def made(self):
        r = inside("POST", WAS)
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()

    def test_a_whole_one_says_nothing(self):
        self.fill()
        self.assertEqual(set(self.made()), {"name"})

    def test_what_is_gone_is_said_until_a_whole_one_is_saved(self):
        pid, said = self.fill(), "Missing on this phone, so not in this backup: 1 uploaded file."
        gone = self.files(pid)["upload"][0]
        kept = read(gone)
        os.remove(gone)
        got = self.made()
        self.assertEqual(got, {"name": got["name"], "said": said})
        self.assertIsNone(inside("GET", WAS).json()["lacks_said"])   # (none is saved yet)
        self.assertEqual(self.done(got["name"]), said)
        self.assertEqual((inside("GET", WAS).json()["lacks_said"], inside("GET", WAS).json()["saved"] is not None), (said, True))
        with open(gone, "wb") as f:
            f.write(kept)
        again = self.made()
        self.assertEqual((set(again), self.done(again["name"], False)), ({"name"}, said))   # (a whole one that wasn't saved)
        self.assertIsNone(self.done(self.made()["name"]))

    def test_what_is_there_but_damaged_is_said(self):
        """Wherever the damage is, the file goes into the backup as it is, and the backup can be read."""
        pid = self.fill()
        one = max((p for p in self.files(pid)["upload"]), key=os.path.getsize)
        kept = read(one)
        with database() as db, dbm.transaction(db):
            watch_store.save_import(db, pid, {"metrics": [{"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity", "pts": [["2026-03-01", 4000]]}], "exercise": []})
        self.assertEqual(set(self.made()), {"name"})
        for what, body in (("its end", kept[:-1] + bytes([kept[-1] ^ 1])), ("cut short", kept[:-40]), ("its first bytes", b"\0" * 4 + kept[4:]), ("nothing in it", b""), ("not sealed", b"Fictional"),
                           ("the length of its pieces", kept[:15] + b"\xff" * 4 + kept[19:]), ("its key's name", kept[:4] + b"\0" * 4 + kept[8:])):
            with self.subTest(what):
                with open(one, "wb") as f:
                    f.write(body)
                got = self.made()
                self.assertEqual(got["said"], "Damaged on this phone, and as damaged in this backup: 1 uploaded file.")
        os.remove(self.files(pid)["upload"][0] if self.files(pid)["upload"][0] != one else self.files(pid)["upload"][1])
        with open(os.path.join(prof.profile_dir(pid), "watch", "daily.json"), "wb") as f:
            f.write(b"\0")
        said = self.made()["said"]
        self.assertEqual(said, "Missing on this phone, so not in this backup: 1 uploaded file. Damaged on this phone, and as damaged in this backup: 1 uploaded file, 1 file of watch and phone data.")

    def test_each_file_is_read_as_often_as_before(self):
        """Once for its hash, which finds the damage too, and once into the archive."""
        pid = self.fill()
        one = self.files(pid)["upload"][0]
        real, read_ = open, []

        class Counted(io.FileIO):
            def read(self, n=-1):
                read_.append(got := super().read(n))
                return got

        def opened(path, *a, **k):
            return Counted(path) if path == one and a == ("rb",) else real(path, *a, **k)
        with mock.patch.object(backup, "open", opened, create=True):   # weakened: a stand-in that opens the same file and counts what's read of it
            self.made()
        self.assertLessEqual(sum(map(len, read_)), 2 * os.path.getsize(one) + 19)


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
        self.assertEqual(r.json(), {"password": False, "saved": "2026-12-23", "ask": False, "lacks_said": None})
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
        self.assertEqual(inside("GET", WAS).json(), {"password": False, "saved": None, "ask": True, "lacks_said": None})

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
        with self.on_day(0), mock.patch.object(backup, "create", create):   # weakened: the real one, with a change after it
            inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertTrue(self.ask(31))

    def saved(self):
        """A backup saved on the first day, with nothing new a month on."""
        with self.on_day(0):
            inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertFalse(self.ask(31))

    def test_whatever_a_person_writes_is_new(self):
        pid = self.fill()
        with database() as db:
            who, uid = phone.session(db), mode.person_id()
            loaded = db.execute("SELECT id FROM imports WHERE origin='dataset'").fetchone()[0]
        shades = iter(range(8))
        bill = costplan.check_bill({"service": "2026-03-01", "provider": "A made-up clinic", "amount": 85})
        plan = costplan.check_plan({"start": "2026-01-01", "deductible": 500, "oop": 2000})
        listed = {"listed": [{"ref": "s:0", "name": "Glukose"}], "targets": []}

        def undone(db):
            history.undo(db, pid, loaded, who)

        def added(db):
            up = uploads.create(db, pid, uid)
            uploads.add_file(db, pid, up, "letter.png", io.BytesIO(picture(next(shades))))
            uploads.finish(db, pid, up)
            doc_add.add(db, pid, who, up, ["letter.png"], title="A made-up letter")
        body = {"text": "made up", "med": "made-up"}

        def hidden(db):
            edits.add(db, pid, uid, "hide", db.execute("SELECT MIN(id) FROM events WHERE profile_id=?", (pid,)).fetchone()[0])
        # a write to each table by the app's own function
        writes = {
            "import_undos": undone,   # first, as it reads the rest
            "documents": added, "events": added, "imports": added,
            "insurance_plans": lambda db: insurance.add(db, pid, who, insurance.check({"name": "A made-up plan"})),
            "claim_appeals": lambda db: appeals.add(db, pid, who, body),
            "cost_bills": lambda db: costplan.save_bill(db, pid, who, bill),
            "cost_plans": lambda db: costplan.save_plan(db, pid, who, plan),
            "cost_marks": lambda db: oop.set_mark(db, pid, uid, "made-up", paid="yes"),
            "csv_maps": lambda db: csvmap.remember(db, pid, who, ["Test", "Result", "Date"], {0: "test", 1: "value", 2: "date"}, None),
            "doc_catalog": lambda db: doccat.put(db, pid, "made-up", {"title": "Made up"}, uid),
            "doc_links": lambda db: doccat.link(db, pid, "made-up", {"type": "event", "key": "made-up"}, uid, False),
            "doc_rules": lambda db: docrules.make(db, pid, {"words": "referral", "kind": "letter"}, uid),
            "doc_tags": lambda db: doccat.make_tag(db, pid, "Made up", 1),
            "edits": hidden,
            "family_entries": lambda db: family._save(db, pid, who, body),
            "followups": lambda db: followups.add(db, pid, who, body),
            "journal": lambda db: journal.add(db, pid, who, {"kind": "note", "t": "2026-12-01", "note": "made up"}),
            "journal_photos": lambda db: journal_photos.add(db, pid, uid, picture()),
            "journal_spots": lambda db: journal_photos.spot_named(db, pid, "Left arm", uid),
            "labmap_changes": lambda db: labmap._record(db, pid, who, [], {}),
            "labmaps": lambda db: labmap.remember(db, pid, "made-up", listed, {"s:0": None}, {"labs": [{"name": "Glukose"}]}, who),
            "look_marks": lambda db: lookmarks.write(db, pid, who, "date_ok", [("event", "made-up", None)], {"title": "made up"}),
            "med_doses": lambda db: med_log.add(db, pid, who, body),
            "med_entries": lambda db: medications._save(db, pid, who, body),
            "med_reminders": lambda db: med_reminders.add(db, pid, who, body),
            "med_supply": lambda db: med_supply.put(db, pid, who, body),
            "records_requests": lambda db: rec_requests.add(db, pid, who, body),
            "same_results": lambda db: crossmatch.decide(db, pid, uid, "made-up a", "made-up b", True, []),
            "unit_choices": lambda db: unitchoices.write(db, pid, who, "Glucose", None, "mg/dl", "apart", "mmol/L"),
            "visit_prep_items": lambda db: visitprep.add_item(db, pid, who, None, body, False),
            "calendar_feeds": lambda db: calendar.create(db, pid, uid),
            "share_links": lambda db: share_links.create(db, pid, who, "Made up", {"sections": []}, 24),
            "settings": lambda db: settings.put(db, "trends.defaultLabs", ["Sodium"], pid=pid, by=uid),
            "settings, the person's": lambda db: settings.put(db, "theme", "dark", uid=uid, by=uid),
            "profiles": lambda db: db.execute("UPDATE profiles SET name='Olive' WHERE id=?", (pid,)),   # main.rename_profile's
            "series": lambda db: records.store(db, pid, LABS, "upload"), "results": lambda db: records.store(db, pid, LABS, "upload"),
        }
        alone, moved = {"documents", "events", "imports", "journal_photos", "import_undos"}, set()

        def state(db, table):
            return (db.execute("SELECT records_rev FROM profiles WHERE id=?", (pid,)).fetchone()[0],
                    [tuple(r) for r in db.execute(f"SELECT * FROM {table.split(',')[0]}")])
        for table, write in writes.items():
            with self.subTest(table), database() as db:
                self.saved()
                was = state(db, table)
                with contextlib.nullcontext() if table in alone else dbm.transaction(db):
                    write(db)
                now = state(db, table)
                self.assertNotEqual(was[1], now[1])   # it's this table that was written
                if was[0] != now[0]:
                    moved.add(table)
                self.assertTrue(self.ask(31))
        self.saved()   # with a row in every one of them, a backup is still made, by a restore's own checks
        with database() as db:
            tables = {t for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            counted = set(phone_backup._counted(db))
        # those that records_rev, which the pages go by, says nothing of
        self.assertEqual(set(writes) - moved, STILL)
        # and the tables not written here, most of them for what a phone hasn't got: they count all the same
        self.assertEqual(counted - {t.split(",")[0] for t in writes}, {
            "connections", "memberships", "notify_optins", "notify_topics", "oidc_identities", "passkeys",
            "recovery_codes", "smart_clients", "sync_changes", "sync_removed", "sync_skipped", "users", "visit_preps"})
        self.assertEqual(tables - counted, phone_backup.NOT_COUNTED & tables)

    def test_a_table_added_later_counts(self):
        pid = self.fill()
        self.saved()
        with database() as db:
            self.addCleanup(self.forget_table)
            db.execute("CREATE TABLE added_later(id INTEGER PRIMARY KEY, profile_id INTEGER, body TEXT)")
            self.assertFalse(self.ask(31))   # empty, it's nothing new
            db.execute("INSERT INTO added_later(profile_id, body) VALUES(?, 'made up')", (pid,))
        self.assertTrue(self.ask(31))

    def forget_table(self):
        with database() as db:
            db.execute("DROP TABLE added_later")

    def test_records_that_records_rev_misses_are_asked_for(self):   # with none saved, and in a profile made since
        for saved in (False, True):
            if saved:
                self.saved()
            pid = inside("POST", "/api/profiles", {"name": NAME}).json()["id"]
            self.assertFalse(self.ask(31))
            with database() as db:
                insurance.add(db, pid, phone.session(db), insurance.check({"name": "A made-up plan"}))
            self.assertTrue(self.ask(31))

    def test_a_new_profile_with_only_settings_is_new(self):
        self.fill()
        self.saved()
        pid = inside("POST", "/api/profiles", {"name": "Olive"}).json()["id"]
        self.assertFalse(self.ask(31))
        with database() as db:
            settings.put(db, "trends.defaultLabs", ["Sodium"], pid=pid, by=mode.person_id())
        self.assertTrue(self.ask(31))

    def test_reading_is_nothing_new(self):   # by every page's own route, of which a phone has few yet
        pid = self.fill()
        self.saved()
        reads = [r for r in rp.api_pairs(mode.main.app) if r[0] == "GET" and set(re.findall(r"{(.*?)}", r[1])) <= {"pid"}]
        with mock.patch.dict(rp.PHONE, {r: rp.ALLOW for r in reads}):   # weakened: a server's reads, opened for this one question
            answers = [inside("GET", route.replace("{pid}", str(pid))).status_code for _, route in reads]
        self.assertGreater(answers.count(200), 40)
        self.assertFalse(self.ask(31))

    def test_a_note_without_a_digest_asks_once_more(self):
        self.fill()
        self.saved()
        with database() as db:
            saved = json.loads(dbm.meta_get(db, phone_backup.SAVED_META))
            del saved["held"]
            dbm.meta_set(db, phone_backup.SAVED_META, json.dumps(saved))
        self.assertEqual([self.ask(n) for n in (29, 31)], [False, True])

    def test_not_saved_means_not_saved(self):
        self.fill()
        for said in (False, None, "yes", 1):
            name = self.make()
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": said})
            self.assertEqual((r.status_code, r.json()), (200, {"password": False, "saved": None, "ask": True, "lacks_said": None}))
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
        with mock.patch.object(dbm, "meta_set", side_effect=sqlite3.OperationalError("database or disk is full")):   # weakened: a full phone, made up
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
        routes = [p for p in rp.PHONE if p[1].startswith("/api/phone/backup")]
        self.assertEqual(len(routes), 6)
        for method, route in routes:
            self.assertEqual(mode.client.request(method, route, headers=mode.H).status_code, 404, route)
            if method != "GET":
                self.assertEqual(inside(method, route, {}, {"x-sanguity": ""}).status_code, 403, route)


if __name__ == "__main__":
    unittest.main(verbosity=2)
