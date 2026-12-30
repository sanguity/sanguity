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

    def unreadable(self):
        """Values PASSWORD_META can hold that can't be read: another key's, damaged, never sealed."""
        crypto.keyring.hand_over([b"g" * 32])   # made up, and gone after this
        try:
            gone = crypto.enc(PASSWORD)
        finally:
            crypto.keyring.hand_over([mode.KEY])
        good = crypto.enc(PASSWORD)
        return gone, good[:-6] + ("AAAA==" if good[-6:] != "AAAA==" else "BBBB=="), good[:20], crypto.FIELD, PASSWORD, ""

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

class Asking(Case):
    START = datetime.datetime(2026, 12, 23, 23, 30)

    def on_day(self, n):
        day = self.START + datetime.timedelta(days=n)
        return mock.patch.object(clock, "now", lambda tz=None: day)   # weakened: the day is the test's

    def ask(self, n):
        with self.on_day(n):
            return inside("GET", WAS).json()["ask"]

    def forget(self, k):
        with database() as db:
            dbm.meta_set(db, k, None)

    def saved(self):
        """A backup saved on the first day, with nothing new a month on."""
        with self.on_day(0):
            inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertFalse(self.ask(31))

    def forget_table(self):
        with database() as db:
            db.execute("DROP TABLE added_later")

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

if __name__ == "__main__":
    unittest.main(verbosity=2)
