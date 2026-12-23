#!/usr/bin/env python3
"""The phone app's backup (server/phone_backup.py, server/routes_phone.py): everything on the phone in one encrypted file
that ten recovery words open again.

- Phrase: kept once two of its words are typed back, then never replaced; nowhere in plain in the database or the log.
- File: opened here by hand, with the words alone: the archive is whole and sealed, and holds every profile and file but
  not the copy made before an update. Nothing in it can be read without the words.
- Making: one at a time; too little room is said first; a full phone, a failure or a stop at any step leaves no file and
  says nothing of paths; the finished file is read back before it's offered.
- Asking: with records and none saved, or 30 days after the last one if there are new ones. Not saved is never "saved".
- Routes: in phone mode only.

Fictional data only.

  python3 tests/test_phone_backup.py
"""
import contextlib, datetime, errno, io, json, logging, os, re, shutil, sqlite3, stat, struct, subprocess, sys, tarfile, tempfile, threading, unittest, zlib
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

from server import backup, clock, config, crypto, db as dbm, doc_add, offsite, phone, phone_backup, profiles as prof, records, uploads   # noqa: E402
from server import route_policy as rp   # noqa: E402

inside, database = mode.inside, mode.database
FIXTURE = os.path.join(mode.ROOT, "tests", "fixtures", "importers", "sanguity", "export")
NAME, NOTE = "Robin Fairweather", b"A fictional visit note. "
WAS = "/api/phone/backup"
SPACE = shutil.disk_usage("/")


def setUpModule():
    tempfile.tempdir = os.path.join(mode.TMP, "tmp")   # the phone app's own TMPDIR
    os.makedirs(tempfile.tempdir)
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    tempfile.tempdir = None
    shutil.rmtree(mode.TMP, ignore_errors=True)


def confirm(w1, w2):
    return inside("POST", f"{WAS}/phrase/confirm", {"w1": w1, "w2": w2})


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
    def setUp(self):   # as a phone just started, with no phrase, backup or profile
        phone_backup._waiting = phone_backup._offered = None
        phone_backup._clear()
        with database() as db:
            db.execute("DELETE FROM meta WHERE k IN (?, ?)", (offsite.RECOVERY_META, phone_backup.SAVED_META))
            for (pid,) in db.execute("SELECT id FROM profiles").fetchall():
                prof.delete_profile(db, pid)

    def keep_phrase(self):
        made = inside("POST", f"{WAS}/phrase").json()
        a, b = made["positions"]
        self.assertEqual(confirm(made["words"][a - 1], made["words"][b - 1]).json(), {"ok": True})
        return made["words"]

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


class Phrase(Case):
    def test_kept_only_once_the_two_words_are_typed_back(self):
        made = inside("POST", f"{WAS}/phrase").json()
        self.assertEqual(len(made["words"]), 10)
        r = inside("GET", f"{WAS}/phrase")
        self.assertEqual((r.status_code, r.json()), (404, {"detail": phone_backup.NEED_PHRASE_SAID}))
        r = confirm("wrong", "words")
        self.assertEqual((r.status_code, r.json()), (400, {"detail": phone_backup.WRONG_WORDS_SAID}))
        a, b = (made["words"][n - 1] for n in made["positions"])
        self.assertFalse(inside("GET", WAS).json()["phrase"])
        self.assertEqual(confirm(a.upper(), f" {b} ").status_code, 200)
        self.assertEqual(inside("GET", f"{WAS}/phrase").json(), {"words": made["words"]})
        self.assertTrue(inside("GET", WAS).json()["phrase"])
        for r in (inside("POST", f"{WAS}/phrase"), confirm(a, b)):
            self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_backup.KEPT_SAID}))
        self.assertEqual(inside("GET", f"{WAS}/phrase").json()["words"], made["words"])

    def test_what_is_typed_must_be_both_words_in_order(self):
        made = inside("POST", f"{WAS}/phrase").json()
        a, b = (made["words"][n - 1] for n in made["positions"])
        for w1, w2 in ((a, "x"), ("x", b), (b, a), (a, None), (7, [b]), ({"a": a}, b), (a + "\ud800", b)):
            r = confirm(w1, w2)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": phone_backup.WRONG_WORDS_SAID}), (w1, w2))
        r = inside("POST", f"{WAS}/phrase/confirm", {})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(confirm(a, b).status_code, 200)   # the same words still wait after a wrong try

    def test_a_second_one_shown_replaces_the_first_until_one_is_kept(self):
        first, second = (inside("POST", f"{WAS}/phrase").json() for _ in range(2))
        self.assertNotEqual(first["words"], second["words"])
        self.assertEqual(confirm(*(first["words"][n - 1] for n in first["positions"])).status_code, 400)
        self.assertEqual(confirm(*(second["words"][n - 1] for n in second["positions"])).status_code, 200)

    def test_with_none_waiting_it_says_to_make_one(self):   # the app was ended while the words were on the screen
        r = confirm("some", "words")
        self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_backup.NEED_PHRASE_SAID}))

    def test_one_that_cant_be_read_counts_as_none(self):
        with database() as db:
            dbm.meta_set(db, offsite.RECOVERY_META, "damaged")
        self.assertFalse(inside("GET", WAS).json()["phrase"])
        self.assertEqual(inside("GET", f"{WAS}/phrase").status_code, 404)
        self.refused(409, phone_backup.NEED_PHRASE_SAID)
        self.keep_phrase()

    def test_the_words_are_nowhere_in_the_database_or_the_log(self):
        self.fill()
        heard = io.StringIO()
        handler = logging.StreamHandler(heard)
        loggers = [logging.getLogger(n) for n in (None, "sanguity.security")]   # that one doesn't pass its lines up
        level = loggers[0].level
        for x in loggers:
            x.addHandler(handler)
        loggers[0].setLevel(logging.DEBUG)
        try:
            with contextlib.redirect_stdout(heard), contextlib.redirect_stderr(heard):
                words = self.keep_phrase()
                confirm(words[0], words[1])
                name = self.make()
                inside("POST", f"{WAS}/done", {"name": name, "saved": True})
                with mock.patch.object(backup, "create", side_effect=OSError(errno.EIO, "failed", config.DB_PATH)):
                    self.refused(500, phone_backup.NOT_WHOLE_SAID)
        finally:
            loggers[0].setLevel(level)
            for x in loggers:
                x.removeHandler(handler)
        said = heard.getvalue()
        self.assertIn("the phone's backup failed: OSError", said)
        for secret in (mode.TMP, NAME, mode.KEY.decode()):
            self.assertNotIn(secret, said)
        # the lines it's meant to say, whole, are left out: "backup" and "selector" are in the list the words are drawn from.
        # Of the rest none of that list may be said, so a new line that has one fails each time, not only by chance
        rest = re.sub(r"(?m)^(the phone's backup failed: OSError|Using selector: \w+Selector)$", "", said).casefold()
        self.assertEqual([w for w in {*words, *re.findall(r"[a-z]+", rest)} & {*offsite.words()} if re.search(rf"\b{w}\b", rest)], [])
        with database() as db:   # whole and part, as text and as what's kept
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            meta = "\n".join(r["v"] for r in db.execute("SELECT v FROM meta"))
        self.assertNotIn(" ".join(words), meta)
        raw = read(config.DB_PATH)
        for text in (" ".join(words), ",".join(words), json.dumps(words), "".join(words)):
            self.assertNotIn(text.encode(), raw)
        self.assertNotIn(offsite.entropy_of(words), raw)


class Making(Case):
    def take_apart(self, name, words):
        """The file opened with the words alone, following the layout phone_backup.py writes down: (the envelope's keys,
        the archive's path, its manifest)."""
        whole = read(path(name))
        self.assertEqual(whole[-8:], b"SGPHONE1")
        n = int.from_bytes(whole[-12:-8], "big")
        envelope = offsite.open_envelope(whole[-12 - n:-12], offsite.entropy_of(" ".join(words)))
        work = tempfile.mkdtemp(prefix="opened-")
        sealed, archive = os.path.join(work, "sealed"), os.path.join(work, "archive.tar.gz")
        with open(sealed, "wb") as f:
            f.write(whole[:-12 - n])
        offsite.unseal_file(sealed, archive, envelope["keys"])
        return envelope, archive, backup.verify(archive)

    def test_the_file_opens_with_the_words_and_holds_everything(self):
        pids, words = [self.fill(), self.fill("Olive Marsh")], self.keep_phrase()
        for end in ("", ".part"):   # the copy made before an update stays out
            p = os.path.join(config.DATA_DIR, "before-update.db" + end)
            with open(p, "wb") as f:
                f.write(b"an older database")
            self.addCleanup(os.remove, p)
        name = self.make()
        self.assertEqual(name, f"Sanguity-backup-{datetime.date.today()}.sanguity")
        self.assertEqual(left(), [name])
        self.assertEqual([stat.S_IMODE(os.stat(p).st_mode) for p in (path(name), path(""))], [0o600, 0o700])
        envelope, archive, manifest = self.take_apart(name, words)
        self.assertEqual(envelope["keys"], [mode.KEY])
        with database() as db:
            self.assertEqual(envelope["writer"], offsite.install_uid(db))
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
        words = self.keep_phrase()
        self.assertEqual(self.take_apart(self.make(), words)[0]["keys"], [mode.KEY, older])

    def test_nothing_readable_is_in_the_file(self):
        pid, words = self.fill(), self.keep_phrase()
        whole = read(path(self.make()))
        for text in (NAME, "Hemoglobin", "Lakeside Family Medicine", "Okafor", "visit.txt", "scan.png", "Referral letter", "sanguity.db",
                     "manifest.json", f"profiles/{pid}", NOTE.decode(), " ".join(words), mode.KEY.decode(), mode.TMP):
            self.assertNotIn(text.encode(), whole, text)
        self.assertNotIn(b"\x1f\x8b\x08", whole[:64])   # no gzip where the archive starts

    def test_no_phrase_no_backup(self):
        self.fill()
        self.refused(409, phone_backup.NEED_PHRASE_SAID)
        self.assertFalse(os.path.exists(path("")))

    def test_two_at_once_make_one(self):
        self.fill()
        self.keep_phrase()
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
        self.keep_phrase()
        with open(os.path.join(config.DATA_DIR, "profiles", str(pid), "big"), "wb") as f:   # sparse: takes no room
            f.truncate(450 * 2**20 - phone_backup._needed() // 2)
        with mock.patch.object(shutil, "disk_usage", lambda p: SPACE._replace(free=300 * 2**20)), \
                mock.patch.object(backup, "create", side_effect=AssertionError("begun")):   # weakened: proves nothing is begun
            self.refused(507, "There isn't enough space on this phone. This needs about 900 MB free, and there's 300 MB.")

    def test_a_full_phone_at_any_step_leaves_nothing_behind(self):
        self.fill()
        self.keep_phrase()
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
        self.keep_phrase()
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
        self.keep_phrase()

        def full(copy):
            with contextlib.closing(sqlite3.connect(copy)) as db:
                db.execute("PRAGMA max_page_count=1")
                db.execute("CREATE TABLE t(x)")
        with mock.patch.object(backup, "_snapshot", full):
            self.refused(507, phone_backup.FULL_SAID)   # this computer has room

    def test_the_finished_file_is_read_back_before_its_offered(self):
        self.fill()
        self.keep_phrase()
        seal_file, seal_envelope = offsite.seal_file, offsite.seal_envelope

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
        for name, fake in (("seal_file", changed), ("seal_file", another),
                           ("seal_envelope", lambda *a: seal_envelope(*a)[:-1] + b"\0"),
                           ("seal_envelope", lambda e, *a: seal_envelope(b"another phrase..", *a))):
            with mock.patch.object(offsite, name, fake), self.assertLogs("sanguity", "ERROR"):
                self.refused(500, phone_backup.NOT_WHOLE_SAID)
        self.assertIsNone(inside("GET", WAS).json()["saved"])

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
        shown = run(["pid = prof.create_profile(db, 'Olive')", "records._bump(db, pid)", "pb.make_phrase(db)", say, end])   # words on the screen
        self.assertEqual(shown, [{"phrase": False, "saved": None, "ask": True}, []])
        keep = ["m = pb.make_phrase(db)", "a, b = m['positions']", "pb.confirm_phrase(db, m['words'][a - 1], m['words'][b - 1])"]
        half = run([*keep, "def stop(*a):", f"    {say}", f"    {end}", "offsite.seal_envelope = stop", "pb.make(db)"])
        self.assertEqual(half, [{"phrase": True, "saved": None, "ask": True}, ["sealed"]])
        name = run(["n = pb.make(db)['name']", say, end])   # what was left is out of the way; stopped with the save sheet up
        self.assertEqual(name[0], {"phrase": True, "saved": None, "ask": True})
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
        self.keep_phrase()
        self.assertFalse(self.ask(0))   # no profile
        pid = inside("POST", "/api/profiles", {"name": NAME}).json()["id"]
        self.assertFalse(self.ask(0))   # one with no records yet
        self.bump(pid)
        self.assertTrue(self.ask(0))
        with self.on_day(0):
            r = inside("POST", f"{WAS}/done", {"name": self.make(), "saved": True})
        self.assertEqual(r.json(), {"phrase": True, "saved": "2026-12-23", "ask": False})
        self.assertEqual(left(), [])
        self.assertFalse(self.ask(31))   # nothing new
        self.bump(pid)
        self.assertEqual([self.ask(n) for n in (0, 29, 30, 31)], [False, False, True, True])
        self.assertTrue(self.ask(-400))   # saved while the phone's clock was far ahead

    def test_a_new_profile_with_records_is_new_and_a_deleted_one_isnt(self):
        self.keep_phrase()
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
        self.keep_phrase()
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
        self.keep_phrase()
        self.fill()
        for said in (False, None, "yes", 1):
            name = self.make()
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": said})
            self.assertEqual((r.status_code, r.json()), (200, {"phrase": True, "saved": None, "ask": True}))
            self.assertEqual(left(), [])
            r = inside("POST", f"{WAS}/done", {"name": name, "saved": True})   # already gone
            self.assertIsNone(r.json()["saved"])
        self.make()   # and no word at all
        self.assertIsNone(inside("GET", WAS).json()["saved"])

    def test_another_files_name_changes_nothing(self):
        self.keep_phrase()
        name = self.make()
        for other in ("../backup/" + name, "", None, 7, [name], "Sanguity-backup-2020-01-01.sanguity"):
            r = inside("POST", f"{WAS}/done", {"name": other, "saved": True})
            self.assertEqual((r.status_code, r.json()["saved"]), (200, None), other)
            self.assertEqual(left(), [name])

    def test_a_note_that_fails_can_be_made_again(self):
        self.keep_phrase()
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
        self.assertEqual(len(routes), 6)
        for method, route in routes:
            self.assertEqual(mode.client.request(method, route, headers=mode.H).status_code, 404, route)
            if method == "POST":
                self.assertEqual(inside(method, route, {}, {"x-sanguity": ""}).status_code, 403, route)


if __name__ == "__main__":
    unittest.main(verbosity=2)
