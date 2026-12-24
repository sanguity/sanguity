#!/usr/bin/env python3
"""The phone app's Add (server/phone_add.py): files it leaves in its temporary folder become one import, read, saved and
undone through the engine's own routes, by a caller in its own process.

- Whatever ends it (a refusal, a full phone, a stop at any step, seen from the next start), no plain copy, upload or half an
  import is left, and an import that was being read says what it was.
- The files are the only thing taken from disk: no link, no folder, none but those named; a name is only shown.
- One file is read at a time, and a reading can be stopped.
- Undo puts the profile back as it was, with the corrections, same-result decisions and marks as they were, on records
  that were there before too (server/phone_undo.py).

Fictional data only.

  python3 tests/test_phone_add.py
"""
import atexit, contextlib, errno, inspect, io, json, logging, os, shutil, sqlite3, subprocess, sys, tempfile, threading, time, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_mode as mode   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)

from server import atrest, config, crypto, crossmatch, csvmap, db as dbm, edits, history, jobs, main, med_reminders, phone_add, phone_undo   # noqa: E402
from server import reader, records, sandbox, unitchoices, uploads   # noqa: E402
import given   # noqa: E402

TMP = mode.TMP
atexit.register(shutil.rmtree, TMP, True)
PLAIN = os.path.join(TMP, "temporary")   # the app's temporary folder
os.makedirs(PLAIN)
ADDING = os.path.join(PLAIN, "adding")
IMPORTERS = os.path.join(ROOT, "tests", "fixtures", "importers")
CSV = b"Date,Test,Result,Unit,Range\n2025-04-01,Ferritin,41,ng/mL,20-200\n2025-05-01,Ferritin,44,ng/mL,20-200\n"
CSV_B = b"Date,Test,Result,Unit,Range\n2025-06-01,Glucose,91,mg/dL,70-99\n"
inside = mode.inside
FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def setUpModule():
    tempfile.tempdir = PLAIN
    logging.getLogger("sanguity").setLevel(logging.CRITICAL)   # failures are expected here
    sandbox.reader = reader.in_thread   # as the phone app sets it
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    sandbox.reader, tempfile.tempdir = None, None


def folder_files(folder):
    out = {}
    for top, _, names in os.walk(folder):
        for n in names:
            with open(os.path.join(top, n), "rb") as f:
                out[os.path.relpath(os.path.join(top, n), folder)] = f.read()
    return out


def zipped(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            z.writestr(name, raw)
    return out.getvalue()


MYCHART = zipped(folder_files(os.path.join(IMPORTERS, "epic-mychart", "willowbrook-export")))
PDF = next(raw for name, raw in sorted(folder_files(os.path.join(IMPORTERS, "pdf-labs", "quest")).items()) if name.endswith(".pdf"))


def leave(files):
    """Plain copies as the app leaves them."""
    os.makedirs(ADDING, exist_ok=True)
    for n, raw in enumerate(files):
        with open(os.path.join(ADDING, str(n)), "wb") as f:
            f.write(raw)


def new_profile():
    return inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]


def sent(pid, files):
    """files ({name: bytes}, or pairs) left and added: the answer."""
    pairs = list(files.items() if isinstance(files, dict) else files)
    leave([raw for _, raw in pairs])
    return inside("POST", f"/api/profiles/{pid}/phone/add", {"names": [name for name, _ in pairs]})


def job(pid, jid):
    return inside("GET", f"/api/profiles/{pid}/jobs/{jid}").json()


def ended(pid, jid, *states):
    """The job once it's in one of states (or over)."""
    end = time.monotonic() + 60
    while (j := job(pid, jid))["state"] not in (*states, "done", "failed", "discarded"):
        if time.monotonic() > end:
            raise AssertionError(j)
        time.sleep(0.02)
    return j


def saved(pid, jid, **body):
    r = inside("POST", f"/api/profiles/{pid}/jobs/{jid}/confirm", body)
    assert r.status_code == 202, r.body
    return ended(pid, jid)


def undone(pid, iid):
    return inside("POST", f"/api/profiles/{pid}/imports/{iid}/undo")


def sealed_files(pid):
    base = os.path.join(TMP, "profiles", str(pid), "uploads")
    return [os.path.join(top, n) for top, _, names in os.walk(base) for n in names]


def held(pid):
    """The uploads the profile has."""
    with mode.database() as db:
        return [tuple(r) for r in db.execute("SELECT id, state FROM uploads WHERE profile_id=? AND state != 'discarded'", (pid,))]


class Adding(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: self.assertEqual(os.listdir(PLAIN), [], "a plain file was left"))
        self.addCleanup(lambda: self.assertEqual(sandbox._answers, set()))

    def reviewed(self, pid, files):
        r = sent(pid, files)
        self.assertEqual(r.status_code, 202, r.body)
        self.assertEqual(os.listdir(PLAIN), [], "gone once it's sealed")
        j = ended(pid, r.json()["id"], "preview")
        self.assertEqual(j["state"], "preview", j)
        return j

    def added(self, pid, files, **body):
        j = saved(pid, self.reviewed(pid, files)["id"], **body)
        self.assertEqual(j["state"], "done", j)
        return j

    def nothing_left(self, pid):
        self.assertEqual((os.listdir(PLAIN), held(pid), sealed_files(pid)), ([], [], []))
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/jobs").json(), [])
        with mode.database() as db:
            self.assertEqual(notes(db), [])

    def refused(self, pid, files, status, *words):
        r = sent(pid, files)
        self.assertEqual(r.status_code, status, r.body)
        for w in words:
            self.assertIn(w, r.json()["detail"])
        self.assertNotIn(TMP, r.json()["detail"])
        self.assertNotIn("server", r.json()["detail"])
        self.nothing_left(pid)


class Add(Adding):
    def test_added(self):
        for files, importer, title in (({"MyChart.zip": MYCHART}, "epic-mychart", "MyChart.zip"),
                                       ({"results.pdf": PDF}, "pdf-labs", "results.pdf"),
                                       ([("a.csv", CSV), ("b.csv", CSV_B), ("a.csv", CSV.replace(b"Ferritin", b"Zinc"))], "csv", "a.csv and 2 more")):
            with self.subTest(title):
                pid = new_profile()
                j = self.reviewed(pid, files)
                self.assertEqual((j["importer"], j["title"]), (importer, title), j)
                j = saved(pid, j["id"])
                self.assertEqual((j["state"], j["title"]), ("done", title), j)
                self.assertGreater(sum(j["counts"]["kinds"].values()) if j["counts"].get("kinds") else j["counts"]["results"], 0)
                (entry,) = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
                self.assertEqual(entry["id"], j["import_id"])
        self.assertEqual(entry["files"], ["a (2).csv", "a.csv", "b.csv"])

    def test_nothing_left_after_a_refusal(self):
        pid = new_profile()
        for files, status, words in (
                ({"empty.csv": b""}, 400, "is empty"),
                ({"notes.zip": b"this is no zip"}, 400, "isn't a zip file"),
                ({"broken.zip": MYCHART[:4000]}, 400, "can't be unpacked"),
                ({}, 400, phone_add.NONE_SAID)):
            with self.subTest(list(files)):
                self.refused(pid, files, status, words)
        with given.settings(UPLOAD_MAX_FILE_MB=1, UPLOAD_MAX_TOTAL_MB=2, UPLOAD_MAX_FILES=3):
            big = b"x" * (config.MB + 1)
            self.refused(pid, {"big.csv": big}, 413, "at most 1 MB")
            self.refused(pid, {f"{n}.csv": big[:-1] for n in "abc"}, 413, "at most 2 MB")
            self.refused(pid, {f"{n}.csv": CSV for n in "abcd"}, 413, "at most 3 files")
            self.refused(pid, {"many.zip": zipped({f"{n}.csv": CSV for n in "abcd"})}, 413, "4 files")
            self.refused(pid, {"wide.zip": zipped({"a.csv": big})}, 413, "at most 1 MB")

    def test_a_full_phone(self):
        """No room at each write, one after another: sealing the copies, then what's unpacked."""
        pid, files, n = new_profile(), {"MyChart.zip": MYCHART, "b.csv": CSV}, 0
        write = crypto.StreamWriter.write
        while True:
            n, left = n + 1, [n + 1]

            def full(w, piece):
                left[0] -= 1
                if not left[0]:
                    raise FULL
                return write(w, piece)
            with mock.patch.object(crypto.StreamWriter, "write", full):   # weakened: the real write, but for the one with no room
                r = sent(pid, files)
            if r.status_code == 202:
                break
            self.assertEqual((r.status_code, "enough room on this phone" in r.json()["detail"]), (507, True), r.body)
            self.assertNotIn(TMP, r.json()["detail"])
            self.nothing_left(pid)
        self.assertGreater(n, 5, "both files' copies, and what the zip held")
        self.assertEqual(ended(pid, r.json()["id"], "preview")["state"], "preview")

    def test_no_room_said_before_it_starts(self):
        pid = new_profile()
        with mock.patch.object(phone_add, "_free", lambda: 10):   # weakened: a phone with 10 bytes left
            self.refused(pid, {"a.csv": CSV * 100}, 507, f"needs about {uploads._size(len(CSV) * 100)} free, and there's 10 bytes")

    def test_no_room_in_the_database(self):
        """As the upload is made, as it's finished and as its import is queued; even its end can't be written at first."""
        pid, small = new_profile(), sqlite3.connect(":memory:", check_same_thread=False)
        self.addCleanup(small.close)
        small.execute("PRAGMA max_page_count=1")

        def full(*_, **__):
            small.execute("CREATE TABLE t(a)")   # SQLite's own "database or disk is full"
        discard, tries = uploads.discard, []

        def first_full(*a):
            tries.append(1)
            return full() if len(tries) == 1 else discard(*a)
        for module, name in ((uploads, "create"), (dbm, "meta_set"), (uploads, "finish"), (jobs, "submit")):
            tries.clear()
            with (self.subTest(name), mock.patch.object(module, name, full),   # weakened: SQLite's own error, raised where it would be
                  mock.patch.object(uploads, "discard", first_full)):   # weakened: the real one from its second call on
                self.refused(pid, {"a.csv": CSV}, 507, "enough room on this phone")

    def test_no_room_as_its_read(self):
        """The copy the reader is given doesn't fit: the import ends in words, its upload gone."""
        pid, real = new_profile(), sandbox.nameless

        @contextlib.contextmanager
        def full():
            with real() as (f, fd):
                yield mock.Mock(wraps=f, write=mock.Mock(side_effect=FULL)), fd
        with mock.patch.object(sandbox, "nameless", full):   # weakened: the real file, with no room in it
            r = sent(pid, {"a.csv": CSV})
            j = ended(pid, r.json()["id"], "preview")
        self.assertEqual((j["state"], j["title"]), ("failed", "a.csv"), j)
        self.assertIn("enough room on this phone", j["message"])
        self.assertIn("Nothing was saved", j["message"])
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))

    def test_the_same_file_twice(self):
        pid = new_profile()
        self.added(pid, {"labs.csv": CSV})
        with mode.database() as db:
            before = records.served(db, pid)
        j = self.reviewed(pid, {"labs again.csv": CSV})
        self.assertEqual((j["new"], j["duplicates"]["results"]), (False, 2), j)
        j = saved(pid, j["id"])
        self.assertEqual((j["state"], j["import_id"], j["title"]), ("discarded", None, "labs again.csv"), j)
        with mode.database() as db:
            self.assertEqual(records.served(db, pid), before)
        self.assertEqual(len(inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]), 1)
        self.assertEqual(len(held(pid)), 1)

    def test_again_after_a_failure(self):
        pid = new_profile()
        self.refused(pid, {"MyChart.zip": MYCHART[:4000]}, 400)
        self.added(pid, {"MyChart.zip": MYCHART})

    def test_a_review_discarded(self):
        pid = new_profile()
        j = self.reviewed(pid, {"labs.csv": CSV})
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard").status_code, 200)
        self.assertEqual((held(pid), sealed_files(pid), job(pid, j["id"])["title"]), ([], [], "labs.csv"))

    def test_columns_matched_keep_the_title(self):
        pid = new_profile()
        j = self.reviewed(pid, {"odd.csv": b"When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n"})
        self.assertEqual((list(j["columns"]), j["title"]), (["odd.csv"], "odd.csv"), j)
        r = inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/reread",
                   {"columns": {"odd.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}})
        self.assertEqual(r.status_code, 202, r.body)
        j = ended(pid, j["id"], "preview")
        self.assertEqual((j["state"], j["title"], j["counts"]["results"]), ("preview", "odd.csv", 1), j)

    def test_nobody_elses_profile(self):
        self.assertEqual(sent(999999, {"a.csv": CSV}).status_code, 404)
        self.assertEqual(os.listdir(PLAIN), [])

    def test_limits(self):
        self.assertEqual(inside("GET", "/api/uploads/limits").json(), {"file_bytes": 500 * config.MB, "total_bytes": 2000 * config.MB, "files": 5000})


class Taken(Adding):
    """What's taken from disk, and what a name can do."""

    def asked(self, pid, body):
        return inside("POST", f"/api/profiles/{pid}/phone/add", body)

    def test_only_plain_files_left_for_it(self):
        pid, secret = new_profile(), os.path.join(TMP, "secret.csv")
        with open(secret, "wb") as f:
            f.write(CSV)
        for name, make in (("a link", lambda p: os.symlink(secret, p)), ("a folder", os.mkdir), ("a pipe", os.mkfifo)):
            with self.subTest(name):
                os.makedirs(ADDING)
                make(os.path.join(ADDING, "0"))
                r = self.asked(pid, {"names": ["a.csv"]})
                self.assertEqual((r.status_code, r.json()["detail"]), (400, phone_add.UNREAD_SAID))
                self.nothing_left(pid)
        elsewhere = os.path.join(TMP, "elsewhere")
        os.mkdir(elsewhere)
        shutil.copy(secret, os.path.join(elsewhere, "0"))
        os.symlink(elsewhere, ADDING)
        self.assertEqual(self.asked(pid, {"names": ["a.csv"]}).status_code, 400)
        self.nothing_left(pid)
        self.assertEqual((os.listdir(elsewhere), os.path.getsize(secret)), (["0"], len(CSV)), "what a link names is left alone")

    def test_a_link_put_in_its_place_meanwhile(self):
        pid, secret, real = new_profile(), os.path.join(TMP, "secret-2.csv"), phone_add._open
        with open(secret, "wb") as f:
            f.write(CSV)

        def swapped(at, n):
            os.unlink(str(n), dir_fd=at)
            os.symlink(secret, str(n), dir_fd=at)
            return real(at, n)
        with mock.patch.object(phone_add, "_open", swapped):   # weakened: the real one, the file changed just before
            self.refused(pid, {"a.csv": CSV}, 400, phone_add.UNREAD_SAID)

    def test_never_more_than_named_nor_fewer(self):
        pid = new_profile()
        leave([CSV, CSV_B])
        r = self.asked(pid, {"names": ["a.csv"]})
        j = ended(pid, r.json()["id"], "preview")
        self.assertEqual((j["counts"]["results"], uploads_of(pid, j)), (2, ["a.csv"]))
        other = new_profile()
        leave([CSV])
        self.assertEqual(self.asked(other, {"names": ["a.csv", "b.csv"]}).status_code, 400)
        self.nothing_left(other)

    def test_a_body_that_isnt_one(self):
        pid = new_profile()
        for body in (None, [], "a.csv", {}, {"names": "a.csv"}, {"names": [1]}, {"names": [["a.csv"]]}, {"names": []}, {"names": {"0": "a"}}):
            with self.subTest(body=body):
                leave([CSV])
                r = self.asked(pid, body)
                self.assertEqual((r.status_code, r.json()["detail"]), (400, phone_add.NONE_SAID))
                self.nothing_left(pid)
        with self.subTest("nothing left there"):
            self.assertEqual(self.asked(pid, {"names": ["a.csv"]}).json()["detail"], phone_add.UNREAD_SAID)

    def test_names(self):
        pid = new_profile()
        for name, kept in (("../../etc/labs.csv", "_.._etc_labs.csv"), ("a\\b/labs.csv", "a_b_labs.csv"), ("la\x00bs\n\u202e.csv", "la bs.csv"),
                           ("C:labs.csv", "C_labs.csv"), ("x" * 300 + ".csv", "x" * 196 + ".csv"), (" .csv", "File.csv"),
                           ("\u00e9" * 300 + ".csv", "\u00e9" * 98 + ".csv"), ("bad\ud800.csv", "bad\ufffd.csv")):
            with self.subTest(name=name[:20]):
                j = self.reviewed(pid, {name: CSV})
                self.assertEqual((j["title"], uploads_of(pid, j)), (kept, [kept]))
                inside("POST", f"/api/profiles/{pid}/jobs/{j['id']}/discard")

    def test_clean_and_apart(self):
        for name in ("", " ", ".", "..", "...", "/", "\n", "\u202e"):
            self.assertRegex(phone_add.clean(name), r"^(File|_)$")
        for name in (".zip", "...zip", "a" + "." * 300, "a." + "b" * 300, "\U0001f600" * 200, "a..zip", "~", "CON"):
            self.assertEqual(uploads.clean_path(phone_add.clean(name)), phone_add.clean(name))
            self.assertLessEqual(len(phone_add.clean(name).encode()), phone_add.NAME_BYTES)
        self.assertEqual(phone_add.apart(["a.pdf", "A.pdf", "a.pdf", "a (2).pdf", "b.zip", "b", "b.zip"]),
                         ["a.pdf", "A (2).pdf", "a (3).pdf", "a (2) (2).pdf", "b.zip", "b (2)", "b (3).zip"])
        many = phone_add.apart(["a.zip"] * 5000)
        self.assertIsNone(uploads._conflict(many))

    def test_two_zips_of_one_name(self):
        pid = new_profile()
        j = self.reviewed(pid, [("labs.zip", zipped({"a.csv": CSV})), ("labs.zip", zipped({"a.csv": CSV_B}))])
        self.assertEqual((j["counts"]["results"], uploads_of(pid, j)), (3, ["labs (2)/a.csv", "labs/a.csv"]))


def uploads_of(pid, j):
    with mode.database() as db:
        return sorted(uploads.manifest(db, pid, j["upload_id"]))


class Gate:
    """The thread reader, each job held until it's let go; most: how many were ever read at once."""
    def __init__(self):
        self.started, self.go, self.now, self.most = threading.Semaphore(0), threading.Event(), 0, 0

    def __call__(self, job_fd, files_fd):
        jobs_fd, person_fd = os.dup(job_fd), os.dup(files_fd)
        r, w = os.pipe()
        over = threading.Event()
        self.now += 1
        self.most = max(self.most, self.now)

        def talk():
            os.write(w, reader.HEAD.pack(1, reader.UP))
            while not (self.go.wait(0.01) or over.is_set()):
                pass
            if over.is_set():
                os.close(w)
            else:
                pipe, _ = reader.in_thread(jobs_fd, person_fd)
                os.read(pipe, reader.HEAD.size)   # its own "up"
                with contextlib.suppress(BrokenPipeError):
                    while piece := os.read(pipe, 1 << 16):
                        os.write(w, piece)
                os.close(pipe)
                os.close(w)
            os.close(jobs_fd)
            os.close(person_fd)
        t = threading.Thread(target=talk, daemon=True)
        t.start()
        self.started.release()

        def stop():
            over.set()
            t.join(10)
            self.now -= 1
        return r, stop


class Reading(Adding):
    def stop(self):
        return inside("POST", "/api/phone/reading/stop").json()

    def gate(self):
        g = Gate()
        p = mock.patch.object(sandbox, "reader", g)   # weakened: the phone app's to set; the thread reader, held
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(g.go.set)
        return g

    def test_stopped(self):
        self.assertEqual(self.stop(), {"stopped": False})
        pid, g = new_profile(), self.gate()
        jid = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        self.assertEqual(self.stop(), {"stopped": True})
        j = ended(pid, jid)
        self.assertEqual((j["state"], j["message"], j["title"]), ("failed", "You stopped it. Nothing was saved.", "labs.csv"))
        self.assertEqual((held(pid), sealed_files(pid)), ([], []))
        g.go.set()
        self.added(pid, {"labs.csv": CSV})

    def test_stopped_while_unpacking(self):
        pid, g, out = new_profile(), self.gate(), []
        t = threading.Thread(target=lambda: out.append(sent(pid, {"MyChart.zip": MYCHART})))
        t.start()
        self.assertTrue(g.started.acquire(timeout=20))
        self.assertEqual(self.stop(), {"stopped": True})
        t.join(20)
        self.assertEqual((out[0].status_code, out[0].json()["detail"]), (409, "You stopped it."))
        self.nothing_left(pid)

    def test_one_at_a_time(self):
        """A second file waits its turn, in the queue or to be unpacked, and both are read."""
        pid, g, out = new_profile(), self.gate(), []
        first = sent(pid, {"labs.csv": CSV}).json()["id"]
        self.assertTrue(g.started.acquire(timeout=20))
        second = sent(pid, {"more.csv": CSV_B}).json()["id"]
        t = threading.Thread(target=lambda: out.append(sent(pid, {"MyChart.zip": MYCHART})))
        t.start()
        self.assertFalse(g.started.acquire(timeout=0.5))
        self.assertEqual((job(pid, first)["state"], job(pid, second)["state"]), ("running", "queued"))
        g.go.set()
        t.join(60)
        for jid in (first, second, out[0].json()["id"]):
            self.assertEqual(ended(pid, jid, "preview")["state"], "preview")
        self.assertEqual(g.most, 1)


# ------------------------------------------------------------------ stopped at any moment

def app(tmp, body):
    """body run inside the app's own start and end, in a process of its own on data folder tmp: what it prints as JSON last,
    or None if it was ended."""
    script = f"""
import asyncio, json, os, sys, time
sys.path.insert(0, {ROOT!r})
from server import config, crypto, jobs, main, phone_add, reader, records, route_policy as rp, sandbox, uploads
crypto.keyring.hand_over([{mode.KEY!r}])
sandbox.reader = reader.in_thread
{inspect.getsource(mode.Answer)}
{inspect.getsource(mode.Inside)}
inside = Inside(main.app)
def ended(*_, **__):
    os._exit(9)
async def go():
    async with main.lifespan(main.app):
        print(json.dumps(await asyncio.to_thread(body)))
def add(pid, name):
    os.makedirs({os.path.join(tmp, "temporary", "adding")!r})
    with open({os.path.join(tmp, "temporary", "adding", "0")!r}, "wb") as f:
        f.write(open({os.path.join(tmp, "picked")!r}, "rb").read())
    return inside("POST", f"/api/profiles/{{pid}}/phone/add", {{"names": [name]}}).json()["id"]
def until(pid, jid, *states):
    while (j := inside("GET", f"/api/profiles/{{pid}}/jobs/{{jid}}").json())["state"] not in (*states, "done", "failed", "discarded"):
        time.sleep(0.02)
    return j
def body():
{body}
asyncio.run(go())
"""
    env = {**os.environ, **mode.data_env(tmp), "TMPDIR": os.path.join(tmp, "temporary")}
    r = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    if r.returncode == 9:
        return None
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout.strip().splitlines()[-1])


NEXT = """    return {"jobs": inside("GET", "/api/profiles/1/jobs").json(), "records": len(inside("GET", "/api/profiles/1/imports").json()["imports"])}"""


class Stopped(unittest.TestCase):
    def ended_at(self, point):
        """A profile made, MyChart.zip added and the process ended at point; then what's on disk."""
        tmp = mode.in_folder("sanguity-phone-add-stop-")
        self.addCleanup(shutil.rmtree, tmp, True)
        plain = os.path.join(tmp, "temporary")
        os.makedirs(plain)
        with open(os.path.join(tmp, "picked"), "wb") as f:
            f.write(MYCHART)
        got = app(tmp, f"""    pid = inside("POST", "/api/profiles", {{"name": "Rosalind Fictional"}}).json()["id"]
{point}
    jid = add(pid, "MyChart.zip")
    until(pid, jid, "preview")
    inside("POST", f"/api/profiles/{{pid}}/jobs/{{jid}}/confirm")
    return until(pid, jid)""")
        self.assertIsNone(got, "the process wasn't ended where it was meant to be")
        return tmp, plain

    def on_disk(self, tmp):
        up = os.path.join(tmp, "profiles", "1", "uploads")
        return ([r[0] for r in mode.rows(tmp, "SELECT state FROM uploads WHERE state != 'discarded'")],
                [n for _, _, names in os.walk(up) for n in names])

    def test_a_stop_while_reading(self):
        for name, point, plain_left, job_left in (
                ("taken", "    phone_add.add = ended", True, False),
                ("the copy", "    crypto.StreamWriter.write = ended", True, False),
                ("before it's unpacked", "    uploads.finish = ended", False, False),
                ("unpacking", "    whole = uploads._Arriving.whole\n    uploads._Arriving.whole = lambda a: ended() if a.n == 2 else whole(a)", False, False),
                ("before it's queued", "    jobs.submit = ended", False, False),
                ("reading", "    real = reader.in_thread\n    n = []\n    def second(*a):\n        n.append(1)\n"
                            "        return real(*a) if len(n) == 1 else ended()\n    sandbox.reader = second", False, True)):
            with self.subTest(name):
                tmp, plain = self.ended_at(point)
                self.assertEqual(bool(os.listdir(plain)), plain_left)
                if name != "taken":
                    self.assertNotEqual(self.on_disk(tmp), ([], []), "something was left to clear")
                now = app(tmp, NEXT)
                self.assertEqual((os.listdir(plain), self.on_disk(tmp), now["records"]), ([], ([], []), 0))
                self.assertEqual([(j["state"], j["title"], j["message"]) for j in now["jobs"]],
                                 [("failed", "MyChart.zip", jobs.INTERRUPTED)] if job_left else [])

    def test_a_stop_while_saving(self):
        tmp, plain = self.ended_at("    records.store = ended")
        now = app(tmp, NEXT)
        self.assertEqual([(j["state"], j["title"]) for j in now["jobs"]], [("preview", "MyChart.zip")])
        self.assertEqual((os.listdir(plain), now["records"], self.on_disk(tmp)[0]), ([], 0, ["ready"]))

    def test_plain_copies_go_though_the_start_stops(self):
        tmp, plain = self.ended_at("    crypto.StreamWriter.write = ended")
        self.assertNotEqual(os.listdir(plain), [])
        r = mode.start_app(tmp, {"TMPDIR": plain}, key=b"z" * 32)   # another key than the records'
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(plain), [])


class Sweep(Adding):
    def test_only_what_an_adding_left(self):
        """What a start clears is that upload alone, and never one in use, whatever its note says."""
        pid = new_profile()
        kept, waiting = self.added(pid, {"MyChart.zip": MYCHART})["upload_id"], self.reviewed(pid, {"labs.csv": CSV_B})["upload_id"]
        with mode.database() as db:
            self.assertEqual(notes(db), [], "none once the import is queued")
            left, other = [uploads.create(db, pid, mode.person_id()) for _ in range(2)]
            for up in (left, other):
                uploads.add_file(db, pid, up, "a.txt", io.BytesIO(b"fictional"))
            for k, v in ((left, pid), (kept, pid), (waiting, pid), (10**15, pid), ("x", pid), (other, "x")):
                dbm.meta_set(db, f"{phone_add.ADDING}{k}", str(v))
            uploads.cleanup(db)
            self.assertEqual((sorted(u for u, _ in held(pid)), notes(db)), (sorted([kept, waiting, other]), []))


def notes(db):
    return [r[0] for r in db.execute("SELECT k FROM meta WHERE k LIKE 'phone_adding:%'")]


# ------------------------------------------------------------------ undo

T = "2025-04-01T09:00:00"
FILE = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional file",
        "events": [{"id": 1, "t": T, "k": "visit", "title": "Annual physical (fictional)", "sub": "", "key": "f:v1"},
                   {"id": 2, "t": "2025-04-11T09:00:00", "k": "visit", "title": "Follow-up (fictional)", "sub": "", "key": "f:v2"},
                   {"id": 3, "t": "2025-04-11T09:05:00", "k": "visit", "title": "Clinic visit (fictional)", "sub": "", "key": "f:v3"},
                   {"id": 4, "t": "2025-04-20", "k": "med", "title": "Fictionamide 10 mg tablet", "sub": "", "key": "f:m1"}],
        "details": {}, "costs": [],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "loinc": "718-7", "key": "f:hgb", "panel": "CBC", "pts": [[T, 13.5, 12, 16, "", "13.5"]]},
                 {"name": "HGB-X", "unit": "g/dL", "key": "f:hgbx", "panel": "CBC", "pts": [["2025-05-01T09:00:00", 13.1, 12, 16, "", "13.1"]]}]}


def was(n):
    e = FILE["events"][n]
    return {"t": e["t"], "k": e["k"], "title": e["title"]}


EXTRA = {"id": 9, "t": "2025-07-01T09:00:00", "k": "visit", "title": "New visit (fictional)", "sub": "", "key": "f:v9"}
CORRECTIONS = {
    "edits": [{"action": "hide", "key": "f:v1", "value": {"was": was(0)}, "at": 1700000000, "by": "robin"},
              {"action": "rename", "key": "f:v2", "value": {"was": was(1), "title": "Not a follow-up"}},
              {"action": "date", "key": "f:v3", "value": {"was": was(2), "t": "2020-01-01T09:00:00"}},
              {"action": "rename", "key": "f:m1", "value": {"was": was(3), "title": "Otheramide 5 mg tablet"}}],
    "same": [{"a": "f:one", "b": "f:two", "same": False, "value": {}}],
    "marks": [{"key": "pay:h:fictional", "value": {"hsa": "HSA"}}],
    "look": [{"kind": "date_ok", "of": "event", "key": "f:v2", "value": {"batch": "ab12", "title": "Follow-up", "t": "2025-04-11", "why": None,
                                                                       "label": None, "n": 1}}],
    "labmaps": [{"importer": "csv", "name": "HGB-Y", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True}],
    "refiled": [{"key": "f:hgbx", "name": "HGB-X", "unit": "g/dL", "as": "Hemoglobin"}],
    "columns": [{"headers": ["Day", "Name", "Number"], "columns": {"0": "date", "1": "test", "2": "value"}}],
    "units": [{"test": "HGB-X", "unit": "g/dL", "loinc": None, "choice": "apart", "to_unit": "g/L"}]}


def state(pid):
    """Everything an undo is to put back: the records as served, the marks' rows as they open, the documents, the files."""
    with mode.database() as db:
        marks = {t: {i: {k: v for k, v in phone_undo._opened(t, r).items() if k != "used"} for i, r in rows.items()}
                 for t, rows in phone_undo.before(db, pid).items()}
        docs = [phone_undo._opened("documents", dict(r)) for r in db.execute("SELECT * FROM documents WHERE profile_id=? ORDER BY id", (pid,))]
        return {"records": json.loads(records.served(db, pid)), "marks": marks, "documents": docs, "files": sorted(sealed_files(pid))}


class Undo(Adding):
    maxDiff = 4000

    def there_before(self):
        """A profile with FILE's records, and a correction, a decision and a mark of the person's own."""
        pid = new_profile()
        self.added(pid, {"data.json": json.dumps(FILE).encode()})
        with mode.database() as db, dbm.transaction(db):
            ids = {phone_undo.records._dec(r["body"])["key"]: r["id"] for r in db.execute("SELECT id, body FROM events WHERE profile_id=?", (pid,))}
            edits.add(db, pid, mode.person_id(), "rename", ids["f:v2"], title="My own title")
            crossmatch.decide(db, pid, mode.person_id(), "f:three", "f:four", True, [])
        return pid, ids

    def undo(self, pid, j):
        r = undone(pid, j["import_id"])
        self.assertEqual(r.status_code, 200, r.body)

    def test_undo_takes_it_all_back(self):
        pid, _ = self.there_before()
        before = state(pid)
        for name, more in (("with a new record", [EXTRA]), ("with corrections alone", [])):
            with self.subTest(name):
                data = {**FILE, "events": FILE["events"] + more, "corrections": CORRECTIONS}
                j = self.added(pid, {"export.zip": zipped({"data.json": json.dumps(data)})})
                self.assertIsNotNone(j["import_id"], "something to undo")
                self.assertGreaterEqual(j["restored"]["corrections"], 9)
                now = state(pid)
                titles = {e["title"] for e in now["records"]["events"]}
                self.assertNotIn("Annual physical (fictional)", titles)
                self.assertTrue({"My own title", "Otheramide 5 mg tablet"} <= titles, "the person's own title was left")
                for t in phone_undo.TABLES:
                    self.assertGreater(len(now["marks"][t]), len(before["marks"][t]), t)
                self.undo(pid, j)
                self.assertEqual(state(pid), before)

    def test_records_documents_and_files(self):
        pid, _ = self.there_before()
        before = state(pid)
        j = self.added(pid, {"MyChart.zip": MYCHART})
        self.assertGreater(len(state(pid)["files"]), len(before["files"]))
        self.undo(pid, j)
        self.assertEqual(state(pid), before)

    def test_what_the_person_did_since_stays(self):
        pid, ids = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        with mode.database() as db, dbm.transaction(db):
            edits.add(db, pid, mode.person_id(), "date", ids["f:v3"], t="2021-02-03")
            crossmatch.decide(db, pid, mode.person_id(), "f:one", "f:two", True, [])
            unitchoices.write(db, pid, None, "HGB-X", None, "g/dL", "alias", "g/L")   # changed in place
        self.undo(pid, j)
        now = state(pid)["marks"]
        self.assertEqual(sorted((x["action"], x["target_key"]) for x in now["edits"].values()), [("date", "f:v3"), ("rename", "f:v2")])
        self.assertEqual(sorted((x["a_key"], x["same"]) for x in now["same_results"].values()), [("f:one", 1), ("f:three", 1)])
        self.assertEqual([json.loads(x["value"])["choice"] for x in now["unit_choices"].values()], ["alias"])
        self.assertEqual([now[t] for t in ("cost_marks", "look_marks", "labmaps", "csv_maps", "labmap_changes")], [{}] * 5)

    def test_what_hangs_on_a_renamed_medication_follows_it_back(self):
        pid, _ = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()
            with dbm.transaction(db):   # one of the name it brought
                rid = med_reminders.add(db, pid, me, {"med": "otheramide", "name": "Otheramide", "times": ["08:00"], "days": [], "tz": "UTC"})
            self.undo(pid, j)
            self.assertEqual(med_reminders.get(db, pid, rid)["med"], "fictionamide")

    def test_a_decision_changed_at_the_review_is_put_back(self):
        """Not the same, said once; the import undone and added again, where the same two are said to be the same; undone."""
        pid, _ = self.there_before()
        file = {"events": [], "details": {}, "costs": [], "labs": [{"name": "Hemoglobin", "unit": "g/L", "loinc": "718-7", "key": "p:hgb",
                                                                   "panel": "CBC", "pts": [[T, 135, 120, 160, "", "135"]]}]}
        raw = {"data.json": json.dumps(file).encode()}
        j = self.reviewed(pid, raw)
        (match,) = j["possible"]
        with mode.database() as db, dbm.transaction(db):
            held = json.loads(crypto.read_file(jobs.preview_path(pid, j["id"])))["data"]["labs"][0]
            ka = crossmatch.point_key(FILE["labs"][0], FILE["labs"][0]["pts"][0])
            kb = crossmatch.point_key(held, held["pts"][0])
            crossmatch.decide(db, pid, mode.person_id(), ka, kb, False, [])
        before = state(pid)["marks"]["same_results"]
        j = saved(pid, j["id"], same=[match["ref"]])
        self.assertEqual((j["state"], j["linked"]), ("done", 1), j)
        now = state(pid)["marks"]["same_results"]
        self.assertEqual(sorted(x["same"] for x in now.values()), [1, 1], "the decision was changed")
        self.undo(pid, j)
        self.assertEqual(state(pid)["marks"]["same_results"], before)

    def test_choices_made_at_the_review_before(self):
        """A unit choice, columns and a lab name match of the person's, each changed by an import's review and put back."""
        pid, _ = self.there_before()
        headers, one, two = ["Day", "Name", "Number"], {0: "date", 1: "test", 2: "value"}, {0: "date", 2: "test", 1: "value"}
        with mode.database() as db:
            me = db.execute("SELECT * FROM users").fetchone()

            def review(choice, columns, target, iid):
                unitchoices.write(db, pid, me, "HGB-X", None, "g/dL", choice, "g/L", import_id=iid)
                csvmap.remember(db, pid, me, headers, columns, iid)
                phone_undo.labmap.keep_review(db, pid, "csv", {"labs": [{"name": "HGB-Z", "unit": "g/dL"}]}, {"s:0": target}, me, import_id=iid)
            with dbm.transaction(db):
                review("apart", one, "Hemoglobin", None)
                db.execute("UPDATE labmaps SET checked=NULL WHERE profile_id=?", (pid,))   # one still to check, which a review replaces
            before = state(pid)
            with dbm.transaction(db):
                rows = phone_undo.before(db, pid)
                iid = records.store(db, pid, {"events": [EXTRA], "details": {}, "labs": [], "costs": []}, "upload", fmt="csv")
                review("alias", two, "HGB-X", iid)
                phone_undo.keep(db, pid, iid, rows)
            self.assertNotEqual(state(pid)["marks"], before["marks"])
            note = db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone()[0]
            self.assertTrue(note.startswith(crypto.FIELD), "sealed")
            self.assertIn(("imports", "id", "note"), atrest.FIELDS)
            history.undo(db, pid, iid, me)
            self.assertIsNone(db.execute("SELECT note FROM imports WHERE id=?", (iid,)).fetchone(), "gone with the import")
        self.assertEqual(state(pid), before)

    def test_an_undo_that_fails_changes_nothing(self):
        pid, _ = self.there_before()
        j = self.added(pid, {"data.json": json.dumps({**FILE, "corrections": CORRECTIONS}).encode()})
        before = state(pid)
        with mock.patch.object(records, "drop", side_effect=FULL):   # weakened: no room, half-way through the undo
            self.assertGreaterEqual(undone(pid, j["import_id"]).status_code, 500)
        self.assertEqual(state(pid), before)
        self.undo(pid, j)


if __name__ == "__main__":
    unittest.main()
