#!/usr/bin/env python3
"""Activity data on a phone is optional to everything else (server/watch_store.py): whatever file of it is damaged, cut short, empty, gone
or can't be read, the app opens, and reminders, Medications, the Overview, exports, backups and what's brought back of them work.

- Each kind of file under watch/, damaged in each way, through a start, an add, an undo, an add that fails, and the app ended in an add or
  an undo: every day that was there is shown, as each is in two files, and nothing an undo took or a save never saved.
- With both files of a day damaged the others are shown, and that something is missing is said, in the export and on Medications.
- On a phone whose database once lost something, no import's days go, or come back once undone, without a word.
- One person's damaged file changes nothing for the others.
- What can't be put right at one start is at the next one that can; no file is deleted as it can't be read.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_activity.py
"""
import collections, contextlib, errno, json, os, shutil, sqlite3, tempfile, unittest, zipfile
from unittest import mock

import test_phone_move as move   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_move import WATCH, add, added, brought, files_of, inside, made, mode, new_profile, undone, visit

from server import (backup, config, crypto, cycle_tracking, db as dbm, ecg, med_reminders, medications, phone, phone_backup, phone_damage, phone_meds, phone_reminders, phone_undo,   # noqa: E402
                    profiles as prof, records, watch_store)

KEY_A, KEY_B, KEY_C = (f"ecg:{c * 16}" for c in "abc")
DAYS = {"a": "2026-03-01", "b": "2026-03-02", "c": "2026-03-03"}
DUE = 7   # doses, from this evening on
LACKS = "watch and phone data"
Robin = collections.namedtuple("Robin", "pid a b")


def setUpModule():
    move.setUpModule()
    tempfile.tempdir = os.path.join(made.TMP, "temporary")   # the phone app's own TMPDIR
    os.makedirs(tempfile.tempdir)


def tearDownModule():
    tempfile.tempdir = None
    move.tearDownModule()


def watch_of(which, key):
    """A day of steps, a workout, a recording and a blood pressure: that import's own."""
    day = DAYS[which]
    return {**WATCH, "bp_readings": [[f"{day}T13:30:00+00:00", 118, 76, 64, "Cuff", "Apple Health"]], "temp_readings": [], "metrics": [{**WATCH["metrics"][0], "pts": [[day, 1000 + ord(which)]]}],
            "exercise": [{**WATCH["exercise"][0], "start": f"{day}T12:00:00+00:00", "end": f"{day}T12:30:00+00:00"}],
            "med_doses": [],
            "ecg": [{"key": key, "type": "ecg", "start": f"{day}T14:00:00+00:00", "wave": True}]}


def wave_of(key):
    return {"key": key, "rate": 512, "unit": "µV", "samples": [1, 2, 3]}


def robin(days="ab"):
    """Someone with a medication to be reminded of, and two imports with activity data and cycle records."""
    pid, who, ids = new_profile(), dict(phone.person(made.DB)), []
    with dbm.transaction(made.DB):
        cycle_tracking.turn(made.DB, pid, True, made.UID)
        medications.add_own(made.DB, pid, who, {"name": "Fictinol 5 mg", "start": "2026-01-05"})
        (key,) = [m["key"] for m in medications.whole(made.DB, pid)[0]]
        med_reminders.add(made.DB, pid, who, med_reminders.check(made.DB, pid, key, ["08:00", "20:00"], list(med_reminders.DAYS), "2026-12-01", None, "America/Chicago"))
    for n, which in enumerate(days):
        k = {"a": KEY_A, "b": KEY_B, "c": KEY_C}[which]
        with dbm.transaction(made.DB):   # (as jobs._save does)
            iid = records.store(made.DB, pid, {"events": [visit(n + 1, f"Exam {which}")], "details": {}, "labs": [], "costs": []}, "upload", fmt="sanguity")
            watch_store.save_import(made.DB, pid, {**watch_of(which, k), "ecg_waves": {k: wave_of(k)},
                                                   "cycle": [{"kind": "flow", "day": f"2026-02-0{n + 1}", "value": "medium", "app": "Apple Health", "source": "Test"}]}, import_id=iid)
        ids.append(iid)
    return Robin(pid, ids[0], ids[-1])


# ---------------------------------------------------------------- the files, and what can become of one
def top(pid):
    return os.path.join(prof.profile_dir(pid), "watch")


def stale(r):
    path = os.path.join(watch_store.imports_dir(r.pid), watch_store.STALE + "0a1b2c3d")
    crypto.write_file(path, b"")
    return path


FILES = {"merged": lambda r: watch_store.own_path(r.pid), "one import's": lambda r: watch_store.layer_path(r.pid, r.a),
         "a mark": stale, "cycle records": lambda r: cycle_tracking.imported_path(r.pid, r.a),
         "a recording": lambda r: os.path.join(watch_store.waves_dir(r.pid), ecg.file_name(KEY_A)),
         "all of one kind": lambda r: watch_store.imports_dir(r.pid)}


def bit(path):
    with open(path, "r+b") as f:
        f.seek(-3, 2)
        x = f.read(1)
        f.seek(-3, 2)
        f.write(bytes([x[0] ^ 4]))


def cut(path):
    os.truncate(path, os.path.getsize(path) // 2)


def empty(path):
    os.truncate(path, 0)


def shut(path):
    """One the phone can't read: for the test, one that this user may not."""
    os.chmod(path, 0)


def gone(path):
    shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)


WAYS = (bit, cut, empty, shut, gone)
CASES = [(what, how) for what in FILES for how in WAYS if what != "all of one kind" or how in (shut, gone)]


# ---------------------------------------------------------------- what's shown
def shown(pid):
    """The days with steps, workouts, recordings and readings, one letter for each import: "ab" where all of both are there."""
    w = watch_store.load(made.DB, pid) or {}
    of = {d: c for c, d in DAYS.items()}
    parts = ([d for m in w.get("metrics") or [] for d, _ in m["pts"]], [x["start"][:10] for x in w.get("exercise") or []],
             [x["start"][:10] for x in w.get("ecg") or []], [x[0][:10] for x in w.get("bp_readings") or []])
    assert watch_store.MADE_OF not in w
    return {"".join(sorted(of[d] for d in p)) for p in parts}


def ok(method, path, status=200):
    r = inside(method, path)
    assert r.status_code == status, (method, path, r.status_code, r.body[:300])
    return r.json()


def reminders(pid):
    """How many of its doses the phone is told to remind of, in the next days: all of them, however many people there are."""
    with mock.patch.multiple(phone_reminders, MOST=9999, DAYS_MOST=3):   # weakened: its limits alone, so that every dose is counted
        got = ok("GET", "/api/phone/reminders")
    assert (got["notices"], got["unsure"]) == ([], []), got
    return sum(x.get("profile") == pid for x in got["reminders"])


def exported(pid):
    """(the days of steps in its export, what's said of what isn't in it)."""
    r = ok("POST", f"/api/profiles/{pid}/phone/export")
    with zipfile.ZipFile(os.path.join(tempfile.gettempdir(), r["path"])) as z:
        w = json.loads(z.read("watch/daily.json")) if "watch/daily.json" in z.namelist() else {}
    assert watch_store.MADE_OF not in w
    ok("DELETE", f"/api/profiles/{pid}/phone/export")
    return "".join(sorted(c for m in w.get("metrics") or [] for d, _ in m["pts"] for c, day in DAYS.items() if d == day)), r["said"]


def backed_up():
    """The path of a backup made now, and what's said of what it lacks."""
    r = ok("POST", "/api/phone/backup")
    path = os.path.join(made.TMP, "a.sanguity")
    shutil.copy(os.path.join(tempfile.gettempdir(), "backup", r["name"]), path)
    return path, r.get("said")


def opened_again(before=lambda: None):
    """The app closed and opened again, by its own start."""
    mode.client.__exit__(None, None, None)
    before()
    mode.client.__enter__()


def brought_back(path):
    """The backup in place of what's on the phone, and the app opened."""
    made.DB.close()

    def restore():
        incoming = os.path.join(tempfile.gettempdir(), phone_backup.INCOMING)
        shutil.copy(path, incoming)
        keys, kept, _ = phone_backup.restore(incoming, None, replace=True)
        assert not kept
        phone_backup.before_start(keys)
    try:
        opened_again(restore)
    finally:
        made.DB = dbm.connect()


class Walk(unittest.TestCase):
    maxDiff = 3000

    def setUp(self):
        pids = [pid for pid, in made.DB.execute("SELECT id FROM profiles")]
        for d in (*map(top, pids), phone_backup.DISCARDED):   # (what a test shut)
            for at, folders, names in os.walk(d):
                for n in folders + names:
                    os.chmod(os.path.join(at, n), 0o700)
        for pid in pids:
            prof.delete_profile(made.DB, pid)

    def checked(self, r, want, lacks=False, most=True):
        """All of the app works for r, and shows the imports in want. most: the rest of its pages and its export too."""
        pid = r.pid
        self.assertEqual(shown(pid), {want})
        self.assertEqual(watch_store.lacks(pid), lacks)
        self.assertTrue(watch_store.has(made.DB, pid))
        self.assertEqual(reminders(pid), DUE)
        meds = ok("GET", f"/api/profiles/{pid}/phone/medications")
        self.assertEqual(phone_meds.SENT_LACKS in meds["unsure_said"], lacks)
        said = ok("GET", f"/api/profiles/{pid}/phone/medications/{meds['now'][0]['key']}")
        self.assertEqual(phone_meds.SENT_LACKS in (said["unsure_said"] or ""), lacks)
        over = ok("GET", f"/api/profiles/{pid}/phone/overview")
        if lacks:   # (the notice is of the whole phone, and stays while something is damaged)
            self.assertIn("damaged", [n["id"] for n in over["notices"]])
        if not most:
            return
        for path in ("also", "changes", "profile"):
            ok("GET", f"/api/profiles/{pid}/phone/{path}")
        ok("GET", f"/api/profiles/{pid}/imports")
        got, out = exported(pid)
        self.assertEqual(got, want)
        if lacks:
            self.assertIn(LACKS, out)

    def everyone(self, people, want, lacks=False):
        """Each of people ({name: Robin}) checked, now, after another start, and in a backup of it all brought back."""
        for when, do in (("at once", lambda: None), ("opened again", opened_again), ("brought back", lambda: brought_back(backed_up()[0]))):
            do()
            self.assertIsNone(ok("GET", "/api/me")["damaged"])
            self.assertTrue(phone.may_clear())
            for name, r in people.items():
                with self.subTest(name, when=when):
                    self.checked(r, want(name) if callable(want) else want, lacks, when != "brought back")

    def people(self):
        """Someone for each kind of file and each way it's damaged, before it is, and one more."""
        got = {f"{what}, {how.__name__}": robin() for what, how in CASES}
        got["whole"] = robin()
        return got

    def damage(self, people):
        for what, how in CASES:
            how(FILES[what](people[f"{what}, {how.__name__}"]))

    tearDownClass = classmethod(lambda cls: cls().setUp())

    def test_a_start(self):
        people = self.people()
        self.damage(people)
        self.everyone(people, "ab")
        for name, r in people.items():   # the merged file is whole again, unless nothing it's made of is there
            if name.startswith("merged"):
                self.assertEqual(json.loads(crypto.read_file(watch_store.own_path(r.pid)))[watch_store.MADE_OF], [r.a, r.b], name)

    def test_an_add(self):
        people = self.people()
        self.damage(people)
        for name, r in people.items():
            jid = added(r.pid, files_of(events=[visit(9, "Another exam")], watch=watch_of("c", KEY_C), files={f"watch/ecg/{'c' * 16}.json": json.dumps(wave_of(KEY_C))}))
            with self.subTest(name):
                out = add(r.pid, jid)
                self.assertEqual(out["state"] == "saved", name != "all of one kind, shut", out)   # (a folder that can't be written to)
        self.everyone(people, lambda name: "ab" + "c" * (name != "all of one kind, shut"))

    def test_an_undo(self):
        """Of the other import, and of the damaged one itself. The other one's waits where something of the first would be lost by it."""
        for which, left in (("b", "a"), ("a", "b")):
            with self.subTest(which):
                self.setUp()
                people, no = self.people(), []
                self.damage(people)
                for name, r in people.items():
                    got = inside("POST", f"/api/profiles/{r.pid}/imports/{getattr(r, which)}/undo")
                    if got.status_code != 200:
                        no.append(name)
                        self.assertIn(got.status_code, (409,), got.body)
                        self.assertEqual(got.json()["detail"], phone_damage.NOT_UNDONE_SAID.format("Rosalind Fictional"))
                kept = {"all of one kind, shut", "all of one kind, gone", *(f"one import's, {how.__name__}" for how in WAYS if which == "b")}
                self.assertEqual(set(no), kept)
                self.everyone(people, lambda name: "ab" if name in kept else left)

    def test_an_add_that_fails(self):
        people = self.people()
        self.damage(people)
        for name, r in people.items():
            jid = added(r.pid, files_of(watch=watch_of("c", KEY_C)))
            with mock.patch.object(phone_undo, "keep", side_effect=KeyError("no")):   # weakened: an error once everything else is written
                self.assertIn("Nothing was saved.", add(r.pid, jid)["said"], name)
        self.everyone(people, "ab")

    @contextlib.contextmanager
    def ended(self, r):
        """The app ended where the block's function was called: r's files are as they were then, once the app is opened again."""
        at, kept = top(r.pid), top(r.pid) + ".as-it-ended"

        def now():
            shutil.rmtree(kept, True)
            os.makedirs(kept)
            for folder, _, names in os.walk(at):
                here = os.path.join(kept, os.path.relpath(folder, at))
                os.makedirs(here, exist_ok=True)
                for n in names:
                    os.link(os.path.join(folder, n), os.path.join(here, n))   # (files are replaced whole, never written in place)
        yield now
        shutil.rmtree(at)
        os.rename(kept, at)

    def test_the_app_ends(self):
        """In an add, in an undo before it's saved, and in one just after."""
        real = watch_store.forget_import
        for what in ("add", "undo", "undone"):
            with self.subTest(what):
                self.setUp()
                never = ("all of",) if what == "add" else ("all of", "one import's")   # (that undo is refused: test_an_undo)
                people = {k: r for k, r in self.people().items() if not k.startswith(never)}
                for w, how in CASES:
                    if (r := people.get(f"{w}, {how.__name__}")):
                        how(FILES[w](r))
                for name, r in people.items():
                    jid = added(r.pid, files_of(watch=watch_of("c", KEY_C))) if what == "add" else None
                    with self.ended(r) as now:
                        def stops(*a, **k):
                            now()
                            raise KeyError("no")

                        def forgets(*a):
                            finish = real(*a)

                            def ends(committed):
                                now()
                                return finish(committed)
                            if what == "undo":
                                now()
                                finish(False)
                                raise KeyError("no")
                            return ends
                        if what == "add":
                            with mock.patch.object(phone_undo, "keep", stops):   # weakened: the app's end once everything else is written
                                add(r.pid, jid)
                        else:
                            with mock.patch.object(watch_store, "forget_import", forgets):   # weakened: the real one, and the app's end right after it
                                inside("POST", f"/api/profiles/{r.pid}/imports/{r.b}/undo")
                opened_again()
                self.everyone(people, "a" if what == "undone" else "ab")


class Lost(Walk):
    """What only a damaged file had, and what else could go wrong beside one."""
    test_a_start = test_an_add = test_an_undo = test_an_add_that_fails = test_the_app_ends = None

    def test_the_rest_is_shown_and_its_said(self):
        """Both files of a day damaged: the other's days are there, the reminders come, and what's missing is said. None of it is deleted."""
        people = {}
        for how in WAYS:
            for first in WAYS:
                if (how, first) != (gone, gone):   # (then nothing says that there was more; but an import's job does, below)
                    r = people[f"{first.__name__}, {how.__name__}"] = robin()
                    first(watch_store.layer_path(r.pid, r.a))
                    how(watch_store.own_path(r.pid))
        olive = robin()
        for do, left_out in ((lambda: None, ("gone",)), (opened_again, ("gone",)),
                             (lambda: brought_back(backed_up()[0]), ("gone", "shut"))):   # (a backup hasn't what can't be read)
            do()
            for name, r in people.items():
                with self.subTest(name):
                    # (a file that isn't there is told of by the merged one alone, or by the import's job)
                    self.checked(r, "b", True) if not name.startswith(left_out) else self.assertEqual(shown(r.pid), {"b"})
                    self.assertEqual(os.path.lexists(watch_store.layer_path(r.pid, r.a)), not name.startswith(left_out))
            self.checked(olive, "ab")

    def test_both_gone(self):
        """No file says that there was more: the import does."""
        pid = new_profile()
        iid = brought(pid, files_of(watch=watch_of("a", KEY_A)))[1]["import"]
        self.assertEqual((shown(pid), watch_store.lacks(pid)), ({"a"}, False))
        gone(watch_store.layer_path(pid, iid))
        gone(watch_store.own_path(pid))
        for do in (lambda: None, opened_again):
            do()
            self.assertEqual((shown(pid), watch_store.lacks(pid)), ({""}, True))
            self.assertIn(LACKS, exported(pid)[1])
        undone(pid, iid)
        self.assertEqual((shown(pid), watch_store.lacks(pid)), ({""}, False))

    def test_put_right_once_it_can_be(self):
        """A mark beside files that can't be read stays, and goes at the first start at which all can be."""
        r = robin()
        path, mark = watch_store.layer_path(r.pid, r.a), stale(r)
        shut(path)
        bit(watch_store.own_path(r.pid))
        for _ in range(2):
            opened_again()
            self.assertTrue(os.path.exists(mark))
            self.assertEqual((shown(r.pid), watch_store.lacks(r.pid)), ({"b"}, True))
        os.chmod(path, 0o600)
        opened_again()
        self.assertFalse(os.path.exists(mark))
        self.assertEqual((shown(r.pid), watch_store.lacks(r.pid)), ({"ab"}, False))

    def test_a_full_phone(self):
        """Nothing can be merged again, but it opens, with all there is; and once there's room it's as it was."""
        r = robin()
        stale(r)
        gone(watch_store.own_path(r.pid))
        with mock.patch.object(watch_store, "_write", side_effect=OSError(errno.ENOSPC, "full")):   # weakened: a full phone's own error
            opened_again()
            self.assertEqual(shown(r.pid), {"ab"})
            self.assertEqual(reminders(r.pid), DUE)
        self.assertFalse(os.path.exists(watch_store.own_path(r.pid)))
        opened_again()
        self.assertTrue(os.path.exists(watch_store.own_path(r.pid)))
        self.assertEqual(watch_store._marks(r.pid), [])

    def test_a_mark_theres_no_room_for(self):
        """No empty one stays: a backup would say that a file is damaged."""
        r = robin()
        with mock.patch.object(crypto, "seal", side_effect=OSError(errno.ENOSPC, "full")):   # weakened: the room gone once the file is made
            self.assertRaises(OSError, watch_store._mark, r.pid, watch_store.STALE + "0a1b2c3d")
        self.assertEqual(watch_store._marks(r.pid), [])
        self.assertIsNone(backed_up()[1])

    def test_another_persons_file(self):
        """Whatever a file says, the days of another person's imports aren't shown."""
        r, olive = robin(), robin("c")
        self.assertEqual(shown(olive.pid), {"c"})
        shutil.copy(watch_store.own_path(olive.pid), watch_store.own_path(r.pid))
        for do in (lambda: None, opened_again):
            do()
            self.assertEqual(shown(r.pid), {"ab"})

    def test_a_backup_says_what_it_lacks(self):
        """A file the phone can't read stops no backup: it's made without it, and that's said."""
        r, olive = robin(), robin()
        shut(watch_store.layer_path(r.pid, r.a))
        path, said = backed_up()
        self.assertIn("1 file of watch and phone data", said)
        self.assertIn("not in this backup", said)
        brought_back(path)
        self.assertEqual(shown(r.pid), {"ab"})
        self.assertEqual(shown(olive.pid), {"ab"})

    def test_a_folder_that_cant_be_deleted(self):
        """What a restore replaced and the phone can't delete keeps neither the next restore nor a start from going on."""
        r = robin()
        shut(watch_store.imports_dir(r.pid))
        path = backed_up()[0]
        for _ in range(3):
            brought_back(path)
            shut(watch_store.imports_dir(r.pid)) if os.path.isdir(watch_store.imports_dir(r.pid)) else None
            self.assertEqual(shown(r.pid), {"ab"})


class OnceDamaged(Walk):
    """On a phone whose database once lost something, and beside a folder that can't be read: no import's days go or come back unsaid."""
    test_a_start = test_an_add = test_an_undo = test_an_add_that_fails = test_the_app_ends = None

    def lost(self, *sql):
        """The phone noted as one that lost something, sql done as storage damage does it."""
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db, db:   # (its foreign keys off)
            for q in sql:
                db.execute(q)
        self.assertTrue(phone_damage.note(made.DB, phone_damage.Left({}, False, False, {"imports"})))
        self.assertFalse(phone.may_clear())

        def sound():
            phone_damage.begins()
            dbm.meta_set(made.DB, phone_damage.LOST_META, None)
        self.addCleanup(sound)

    @contextlib.contextmanager
    def unlisted(self, folder, when=lambda: True):
        """The phone can't list the folder, once, when that's asked."""
        real, failed = os.listdir, []

        def listdir(path="."):
            if path == folder and not failed and when():
                failed.append(path)
                raise OSError(errno.EIO, "made up")
            return real(path)
        with mock.patch.object(os, "listdir", listdir):   # weakened: a disk error at one folder, once
            yield
        self.assertTrue(failed)

    def test_a_folder_that_cant_be_listed_as_a_save_begins(self):
        """And the save fails: what it wrote goes, and not the file of an import whose row was lost."""
        r = robin()
        self.lost(f"DELETE FROM imports WHERE id={r.a}")
        jid, real, begun = added(r.pid, files_of(watch=watch_of("c", KEY_C))), watch_store.drop_unsaved, []

        def drops(*a):
            real(*a)
            begun.append(a)
        with mock.patch.object(watch_store, "drop_unsaved", drops), self.unlisted(watch_store.imports_dir(r.pid), lambda: begun):   # weakened: the real one, noted
            with mock.patch.object(phone_undo, "keep", side_effect=KeyError("no")):   # weakened: an error once everything else is written
                self.assertIn("Nothing was saved.", add(r.pid, jid)["said"])
        for do in (lambda: None, opened_again):
            do()
            self.assertEqual(shown(r.pid), {"ab"})
            self.assertEqual({n for n in os.listdir(watch_store.imports_dir(r.pid)) if n[0] != "."}, {f"{r.a}.json", f"{r.b}.json"})

    def test_a_folder_that_cant_be_listed_at_a_start(self):
        """What an undo that never went through set aside stays for the next one."""
        r = robin()
        at = watch_store.layer_path(r.pid, r.b)
        os.rename(at, os.path.join(watch_store.imports_dir(r.pid), f"{watch_store.UNDOING}{r.b}-0a1b2c3d"))
        with self.unlisted(watch_store.imports_dir(r.pid)):
            opened_again()
        self.assertEqual(shown(r.pid), {"ab"})
        opened_again()
        self.assertEqual((shown(r.pid), os.path.isfile(at)), ({"ab"}, True))

    def test_what_only_the_merged_file_has(self):
        """An import's row and its own file are lost: its days are shown, the next import doesn't get its number, and an add keeps them."""
        r = robin()
        self.lost(f"DELETE FROM imports WHERE id={r.b}", "DELETE FROM sqlite_sequence WHERE name='imports'")
        gone(watch_store.layer_path(r.pid, r.b))
        self.assertEqual(shown(r.pid), {"ab"})
        iid = brought(r.pid, files_of(watch=watch_of("c", KEY_C)))[1]["import"]
        self.assertNotEqual(iid, r.b)
        for do in (lambda: None, opened_again):
            do()
            self.assertEqual((shown(r.pid), watch_store.lacks(r.pid)), ({"abc"}, False))
        self.assertEqual(inside("POST", f"/api/profiles/{r.pid}/imports/{iid}/undo").status_code, 409)   # (they'd be lost by it)
        self.assertEqual(shown(r.pid), {"abc"})

    def twice(self, r):
        """What Robin adds next, undone and added again: its numbers."""
        got = []
        for _ in range(2):
            got.append(brought(r.pid, files_of(events=[visit(7, "Another exam")], watch=watch_of("c", KEY_C)))[1]["import"])
            self.assertEqual(shown(r.pid), {"abc"})
            undone(r.pid, got[-1])
        self.assertEqual(shown(r.pid), {"ab"})
        return got

    def test_another_persons_activity_whose_rows_were_lost(self):
        """The rows of Olive's imports and the count of them are lost: what Robin adds and undoes hides none of her days, from her files or her merged one."""
        for left in ("files", "merged"):
            with self.subTest(left):
                self.setUp()
                r, olive = robin(), robin()
                self.lost(f"DELETE FROM imports WHERE id IN ({olive.a}, {olive.b})", "DELETE FROM sqlite_sequence WHERE name='imports'")
                if left == "merged":
                    gone(watch_store.imports_dir(olive.pid))
                self.assertFalse({olive.a, olive.b} & set(self.twice(r)))
                self.assertEqual((shown(olive.pid), exported(olive.pid)[0]), ({"ab"}, "ab"))
                brought(olive.pid, files_of(watch=watch_of("c", KEY_C)))
                self.assertEqual(shown(olive.pid), {"abc"})

    def test_another_persons_records_whose_import_was_lost(self):
        """Her export still has them, and what Robin adds and undoes takes none of them."""
        r, olive = robin(), new_profile()
        iid = brought(olive, files_of(events=[visit(1, "Her exam"), visit(2, "Her other exam")]))[1]["import"]
        self.lost(f"DELETE FROM imports WHERE id={iid}", "DELETE FROM sqlite_sequence WHERE name='imports'", f"UPDATE jobs SET import_id=NULL WHERE import_id={iid}")
        hers = lambda: made.DB.execute("SELECT id, body FROM events WHERE profile_id=? AND import_id=?", (olive, iid)).fetchall()   # noqa: E731
        was = [tuple(x) for x in hers()]
        self.assertEqual(len(was), 2)
        self.assertNotIn(iid, self.twice(r))
        self.assertEqual([tuple(x) for x in hers()], was)

    def test_a_number_no_phone_could_have_reached(self):
        """One that a damaged row names, or the count, stops no later import, nor makes numbers that a backup can't be brought back with."""
        most = 2**63 - 1
        self.addCleanup(made.DB.execute, "UPDATE sqlite_sequence SET seq=1000 WHERE name='imports'")   # (what the tests after count from)
        for sql in ("UPDATE jobs SET import_id={}", "UPDATE sqlite_sequence SET seq={} WHERE name='imports'",
                    "INSERT INTO import_undos(profile_id, import_id, at, by_name, entry) VALUES((SELECT MAX(id) FROM profiles), {}, 0, 'x', 'x')",
                    "INSERT INTO imports(id, profile_id, at, origin, format) VALUES({}, (SELECT MAX(id) FROM profiles), 0, 'upload', 'sanguity')"):
            for number in (most, 2**53):
                with self.subTest(sql, number=number):
                    self.setUp()
                    made.DB.execute("UPDATE sqlite_sequence SET seq=1000 WHERE name='imports'")
                    r = robin()
                    brought(r.pid, files_of(events=[visit(1, "Exam")]))
                    self.lost(sql.format(number))
                    got = []
                    for _ in range(2):
                        with dbm.transaction(made.DB):
                            got.append(records.store(made.DB, r.pid, {"events": [], "details": {}, "labs": [], "costs": []}, "upload", fmt="sanguity"))
                    self.assertEqual(got, [r.b + 2, r.b + 3])

    def test_a_number_that_cant_be_asked_for_now(self):
        """A table that's busy, or memory that's short, ends the save, to be tried again; one that's damaged doesn't."""
        r = robin()
        self.lost()

        class Db:
            def __init__(self, code):
                self.code = code

            def execute(self, sql, *a):
                if "import_undos" in sql and "MAX" in sql:
                    e = sqlite3.OperationalError("made up")
                    e.sqlite_errorcode = self.code
                    raise e
                return made.DB.execute(sql, *a)
        for code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_NOMEM):
            self.assertRaises(sqlite3.OperationalError, watch_store.new_number, Db(code), r.pid)
        self.assertEqual(watch_store.new_number(Db(sqlite3.SQLITE_CORRUPT), r.pid), r.b + 1)

    def test_an_undone_import_stays_undone(self):
        """Its file couldn't be looked at as it was undone, and can be again."""
        r = robin()
        self.lost()
        at, real = watch_store.layer_path(r.pid, r.a), os.path.isfile
        with mock.patch.object(os.path, "isfile", lambda p: p != at and real(p)):   # weakened: one file that can't be looked at
            undone(r.pid, r.a)
        self.assertTrue(os.path.isfile(at))
        for do in (lambda: None, opened_again):
            do()
            self.assertEqual((shown(r.pid), exported(r.pid)[0]), ({"b"}, "b"))

    def test_also_saved_lists_what_can_be_read(self):
        r = robin()
        bit(watch_store.layer_path(r.pid, r.a))
        gone(watch_store.own_path(r.pid))
        got = ok("GET", f"/api/profiles/{r.pid}/phone/also")
        self.assertEqual({k["kind"]: k["n"] for k in got["kinds"] if k["kind"] in ("activity", "workouts", "ecgs")}, {"activity": 1, "workouts": 1, "ecgs": 1})
        self.assertTrue(got["unread"])

    def test_a_backup_says_which_folder_it_lacks(self):
        """One that can't be listed. A server's backup is as it was."""
        for folder in (top, watch_store.waves_dir):
            with self.subTest(folder.__name__):
                self.setUp()
                r = robin()
                self.assertIsNone(backed_up()[1])
                os.chmod(folder(r.pid), 0o300)
                self.assertIn("not in this backup: 1 file of watch and phone data", backed_up()[1])
                self.assertEqual(shown(r.pid), {"ab"})
                lacks = {}
                backup.create(dest=os.path.join(made.TMP, "server"), lacks=lacks)
                self.assertEqual(lacks, {})


if __name__ == "__main__":
    unittest.main()
