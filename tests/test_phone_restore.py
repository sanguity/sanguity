#!/usr/bin/env python3
"""Restoring the phone app's backup (server/phone_backup.py restore, before_start; server/phone.py), and its data folder at
another path (phone.follow_folder), as on a new phone and after each update on an iPhone.

- Restoring: everything comes back, with the file alone, or its password as either kind of phone types it, over a phone whose
  key is gone or whose database is lost too. A backup by an older version is brought up to date.
- Refused: in exact words, for any file whoever made it, a full phone included; the data here stays byte for byte.
  So is one whose rows name a file outside its folder, or that the first screen couldn't be answered from.
- Kept: a backup whose keys open the person's own records here never takes their place, wherever a stop left them.
- Replaced: unless the person said that it is to. Then it comes back whole on a phone whose records are damaged, a file that's
  refused changes nothing, and what was here is there until it has opened, and again if it never does.
- Before a start: which data the keys given are for, and what a stop left is cleared. Never records that may be someone's.
- Stopped at any step: the next opening has the old data or the restored, whole.
- Moved: every document opens there and none of its files is taken for nobody's, whatever was moved; what lies outside
  the folder stays as it is. No other value in the database holds the old path.

Each phone here is a folder with data/ and tmp/, as the app's own, and each opening a process of its own.

Fictional data only.

  python3 tests/test_phone_restore.py
"""
import base64, concurrent.futures, contextlib, inspect, io, json, os, re, shutil, sqlite3, stat, subprocess, sys, tarfile, tempfile, unicodedata, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
from test_phone_key import damaged
from test_phone_backup import picture

from server import backup, crypto, db as dbm, offsite, phone_backup as pb   # noqa: E402

A, B, C = b"a" * 32, b"b" * 32, b"c" * 32   # made-up keys
PASSWORD, THEIR_PASSWORD = "Quartzheron éclair 47", "Marshlantern violin 93"   # made up
TMP = tempfile.mkdtemp(prefix="sanguity-phone-restore-")
FIXTURE = os.path.join(mode.ROOT, "tests", "fixtures", "importers", "sanguity", "export")
FIRST = os.path.join(TMP, "first")   # where the first phone was filled: no longer there, so nothing is found by its old path
THEIRS = os.path.join(TMP, "theirs")   # another phone, closed: what's on the one a backup is restored on
OLD = os.path.join(TMP, "old")   # that phone since, closed: copied, never used itself
SCRIPT = """import asyncio, contextlib, io, json, os, shutil, sqlite3, sys
sys.path.insert(0, {root!r})
from server import config, crypto, db as dbm, doc_add, insurance, journal, journal_photos, main, offsite, phone, phone_backup, profiles as prof, route_policy as rp, uploads, watch_store
{callers}
inside, out = Inside(main.app), dict(stopped=None)
@contextlib.contextmanager
def engine(keys=None):
    if keys:
        crypto.keyring.hand_over(keys)
    with asyncio.Runner() as r:
        up = main.lifespan(main.app)
        r.run(up.__aenter__())
        try:
            with contextlib.closing(dbm.connect()) as db:
                yield db
        finally:
            r.run(up.__aexit__(None, None, None))
def chain(e):
    return [] if e is None else [str(e), *chain(e.__cause__), *chain(e.__context__)]
def go():
{body}
try:
    go()
except BaseException as e:
    out.update(stopped=type(e).__name__, why=getattr(e, "why", None), said=getattr(e, "said", None), words=str(e),
               errno=getattr(e, "errno", None), behind=chain(e))
print("SAID " + json.dumps(out))
"""
DOCUMENTS = """
def opens(pid, doc):   # as the engine's own route finds and reads it; None: "Document not found."
    try:
        return len(crypto.read_file(main._document(db, phone.session(db), pid, doc)["path"]))
    except main.HTTPException:
        return None
out["documents"] = {r["id"]: opens(r["profile_id"], r["id"]) for r in db.execute("SELECT id, profile_id FROM documents")}
out["watch"] = [r[0].startswith(config.DATA_DIR + os.sep) and os.path.isfile(r[0]) for r in db.execute("SELECT watch_file FROM profiles")]
"""
MAKE = """
    phone_backup.set_password(db, {!r})
    out["name"] = phone_backup.make(db)["name"]
"""
FILL = f"""
with engine([{A!r}]) as db:
    pid = inside("POST", "/api/profiles", {{"name": "Robin Fairweather"}}).json()["id"]
    unpacked = os.path.join(prof.imported_dir(pid), prof.UNPACKING + "1")
    shutil.copytree({FIXTURE!r}, unpacked, copy_function=lambda a, b: crypto.write_file(b, open(a, "rb").read()))
    prof.import_dataset(db, pid, unpacked, unpacked=True)
    up = uploads.create(db, pid, phone.session(db)["id"])
    for name, text in (("visit.txt", b"A fictional visit note. " * 4000), ("scan.png", {picture()!r})):
        uploads.add_file(db, pid, up, name, io.BytesIO(text))
    uploads.finish(db, pid, up)
    doc_add.add(db, pid, phone.session(db), up, ["scan.png"], title="Referral letter")
    with dbm.transaction(db):
        watch_store._write(watch_store.layer_path(pid), {{"metrics": [{{"key": "weight", "name": "Weight", "pts": [["2026-12-01", 70]]}}]}})
        watch_store.rebuild(db, pid)
    # and a file of each other kind: photos of a journal's entry and of one not saved yet, an insurance card's two sides, an
    # upload still arriving, a language
    who, png = phone.session(db), {picture()!r}
    photos = [journal_photos.add(db, pid, who["id"], png)["id"] for _ in range(2)]
    entry = dict(kind="note", t="2026-12-01", note="A made-up note", photos=[dict(id=photos[0], alt="")])
    with dbm.transaction(db):
        journal.add(db, pid, who, journal.check(db, pid, entry))
        plan = insurance.add(db, pid, who, insurance.check(dict(name="A made-up plan")))
        for side in insurance.SIDES:
            insurance.set_photo(db, pid, plan, side, png, who)
    uploads.add_file(db, pid, uploads.create(db, pid, who["id"]), "arriving/scan.png", io.BytesIO(png))
    os.makedirs(os.path.join(config.DATA_DIR, "languages"), exist_ok=True)
    with open(os.path.join(config.DATA_DIR, "languages", "xyz.traineddata"), "wb") as f:
        f.write(b"a made-up language")
""" + MAKE.format(PASSWORD) + """
    os.rename(os.path.join(phone_backup._folder(), out["name"]), os.path.join(os.environ["TMPDIR"], "locked"))
    phone_backup.drop_password(db)
    out["name"] = phone_backup.make(db)["name"]
""" + "".join(f"    {line}\n" for line in DOCUMENTS.strip().splitlines())
# meta made again with a column of no type for its values, which keeps a number as one
NO_TYPE = ("ALTER TABLE meta RENAME TO old", "CREATE TABLE meta(k TEXT PRIMARY KEY, v)", "INSERT INTO meta SELECT * FROM old", "DROP TABLE old")


def setUpModule():
    global FILE, LOCKED, OPEN, THEIR_FILE   # LOCKED: FILE's records, with PASSWORD. THEIR_FILE has THEIR_PASSWORD
    said = run(FIRST, FILL)
    assert said["stopped"] is None, said
    OPEN = {k: said[k] for k in ("documents", "watch")}
    assert sorted(OPEN["documents"].values(), key=lambda n: n or 0)[-2] and OPEN["watch"] == [True], OPEN   # two in the folder
    os.rename(FIRST, OLD)
    FILE, LOCKED = os.path.join(TMP, "backup.sanguity"), os.path.join(TMP, "locked.sanguity")
    os.rename(os.path.join(OLD, "tmp", "backup", said["name"]), FILE)
    os.rename(os.path.join(OLD, "tmp", "locked"), LOCKED)
    said = run(THEIRS, f"with engine([{B!r}]) as db:\n    inside('POST', '/api/profiles', {{'name': 'Olive Marsh'}})\n" + MAKE.format(THEIR_PASSWORD))
    assert said["stopped"] is None, said
    THEIR_FILE = os.path.join(TMP, "their.sanguity")
    os.rename(os.path.join(THEIRS, "tmp", "backup", said["name"]), THEIR_FILE)


def tearDownModule():
    for d in (TMP, mode.TMP):
        shutil.rmtree(d, ignore_errors=True)


def data(home):
    return os.path.join(home, "data")


def environment(home):
    """As the phone app sets it, on a phone whose folder is home."""
    places = {"DATA": "data", "RECORDS": "records", "BUILD": "build", "WATCH_FILE": "watch/daily.json", "LEGACY_WWW": "www",
              "WATCH_KEYS": "watch-keys/keys.json", "KEY_FILE": "keys/data_key", "BACKUPS": "backups"}
    return {**os.environ, "SANGUITY_PHONE": "1", "TMPDIR": os.path.join(home, "tmp"),
            **{f"SANGUITY_{k}": os.path.join(home, v) for k, v in places.items()}}


def script(body, first=""):
    return SCRIPT.format(root=mode.ROOT, callers=first + "\n" + inspect.getsource(mode.Answer) + inspect.getsource(mode.Inside),
                         body="".join(f"    {line}\n" for line in body.splitlines()))


def run(home, body, first="", stops=False):
    """body, in a process of its own on the phone at home, its folders made as the app makes them: what it left in out, and
    how it stopped (stopped None: it didn't). None if it was ended from inside with os._exit(9), where stops says it may."""
    for d in ("data", "tmp", "records"):
        os.makedirs(os.path.join(home, d), mode=0o700, exist_ok=True)
    r = subprocess.run([sys.executable, "-c", script(body, first)], env=environment(home), capture_output=True, text=True, timeout=120)
    if stops and r.returncode == 9:
        return None
    said = [line for line in r.stdout.splitlines() if line.startswith("SAID ")]
    if not said:
        raise AssertionError(r.stderr[-3000:])
    return json.loads(said[0][5:])


def opening(keys, then="pass"):
    """An opening of the engine, and what's done while it's up (with db)."""
    return f"with engine({keys!r}) as db:\n" + "".join(f"    {line}\n" for line in then.strip().splitlines())


def phone_like(name, source=OLD):
    """A phone of its own at TMP/name, a copy of source's data (None: a new, empty one)."""
    home = os.path.join(TMP, name)
    if source:
        shutil.copytree(data(source), data(home))
    return home


def contents(folder, keys, was=None):
    """Everything kept in the data folder, opened with keys: {table: its rows}, each profile's files with their bytes, less
    sign-ins and what a restore makes anew. A path in the data folder (was: where it was, not opened there since it moved) is
    told by its place in it."""
    ids, real = {crypto.key_id(k): k for k in keys}, was or os.path.realpath(folder)

    def plain(v):
        if isinstance(v, str) and v.startswith(crypto.FIELD):
            v = crypto.unseal(crypto.MAGIC + crypto.base64.b64decode(v[len(crypto.FIELD):]), ids).decode()
        return re.sub(re.escape(real) + r'(?=[/"]|$)', "<data>", v) if isinstance(v, str) else v
    out = {}
    with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"))) as db:
        for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            if t != "sessions":
                out[t] = sorted(([plain(v) for v in r] for r in db.execute(f'SELECT * FROM "{t}"')), key=repr)
    out["meta"] = [r for r in out["meta"] if r[0] not in (pb.PASSWORD_META, pb.SAVED_META)]
    for top in ("profiles", "build", "languages"):
        for root, _, names in os.walk(os.path.join(folder, top)):
            for n in names:
                p = os.path.join(root, n)
                out[os.path.relpath(p, folder)] = b"".join(crypto.iter_file(p, keys=ids)) if crypto.file_is_encrypted(p) else read(p)
    return out


def old_contents():
    return contents(data(OLD), [A], data(FIRST))


def side_by_side(do, items):
    """do of each item, several at a time, as each is a process or more of its own."""
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return list(pool.map(do, items))


def later(days):
    """What run does first for a phone whose clock is so many days on."""
    return f"import time\nreal = time.time\ntime.time = lambda: real() + {days * 86400}\n"


def restoring(home, file=None, password=None, then="", replace=False):
    """The body that restores file (FILE) at home as the app does, with its own copy, and then its own body."""
    incoming = os.path.join(home, "tmp", pb.INCOMING)
    os.makedirs(os.path.dirname(incoming), exist_ok=True)
    shutil.copy(file or FILE, incoming)
    return f"keys, kept, here = phone_backup.restore({incoming!r}, {password!r}, replace={replace})\n" + then


def put_together(change, sealed=True, updated=None, keys=None):
    """FILE as anyone who has it could make it: taken apart, change(folder, manifest) done to what's in it, and put
    together again as phone_backup does. Its path."""
    work = tempfile.mkdtemp(dir=TMP)
    folder, archive = os.path.join(work, "in"), os.path.join(work, "sanguity-backup-20261223-120000.tar.gz")
    sealer = crypto.keyring
    sealer.hand_over([A])
    with open(FILE, "rb") as f:
        held, pieces = pb._open_file(f, None)
        whole = b"".join(pieces)
    os.mkdir(folder)
    with tarfile.open(fileobj=io.BytesIO(whole), mode="r:gz") as tar:
        tar.extractall(folder, filter="data")
    with open(os.path.join(folder, "manifest.json")) as f:
        manifest = json.load(f)
    os.remove(os.path.join(folder, "manifest.json"))
    more = change(folder, manifest) or []   # (name, bytes) of entries no folder can hold
    entries = [(os.path.relpath(p, folder), read(p)) for top, _, names in os.walk(folder) for p in (os.path.join(top, n) for n in names)] + more
    manifest["files"] = {n: backup.hashlib.sha256(b).hexdigest() for n, b in entries}
    manifest.pop("seal")
    if sealed:
        manifest["seal"] = backup._seal_manifest(json.loads(json.dumps(manifest)))
    with tarfile.open(archive, "w:gz") as tar:
        for name, body in [*entries, ("manifest.json", json.dumps(manifest).encode())]:
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    out = os.path.join(work, "out")
    offsite.seal_file(archive, out, held["file"])
    sealer.hand_over(None)
    end = pb._keys_part(held["file"], keys or held["keys"], held["updated"] if updated is None else updated, None)
    with open(out, "ab") as f:
        f.write(end + len(end).to_bytes(4, "big") + pb.MAGIC)
    return out


def in_database(*sql):
    """A change for put_together: sql run in its database."""
    def change(folder, manifest):
        with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"), isolation_level=None)) as db:
            for q in sql:
                db.execute(q)
    return change


def of_version(old, *sql):
    """A change for put_together: its database made by the version with old schema steps, the person and a profile in it, then
    sql run in it."""
    def change(folder, manifest):
        path = os.path.join(folder, "sanguity.db")
        with contextlib.closing(sqlite3.connect(path)) as db:
            (pepper,), = db.execute("SELECT v FROM meta WHERE k='pepper'")
        os.remove(path)
        shutil.rmtree(os.path.join(folder, "profiles"))
        with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
            with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:old]):   # weakened: the older version's steps, to make its database
                dbm.upgrade(db)
            db.execute("INSERT INTO users(username, pw_hash, created) VALUES('phone', 'x', 0)")
            db.execute("INSERT INTO meta(k, v) SELECT 'phone_person', id FROM users")
            db.execute("INSERT INTO meta(k, v) VALUES('pepper', ?)", (pepper,))
            db.execute("INSERT INTO profiles(name, created) VALUES('Olive', 0)")
            for q in sql:
                db.execute(q)
        manifest["schema"] = old
    return change


def on_first(sql, *values, plain=()):
    """A change for put_together: sql run in its database, {p} the first profile and {folder} the data folder it was in, with
    values sealed as the engine's own are, then plain ones as they are."""
    def change(folder, manifest):
        was = os.path.realpath(data(FIRST))
        with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"), isolation_level=None)) as db:
            (pid,), = db.execute("SELECT id FROM profiles")
            fill = [v.replace("{p}", str(pid)).replace("{folder}", was) if isinstance(v, str) else v for v in (*values, *plain)]
            db.execute(sql.replace("{p}", str(pid)), [crypto.enc(v) for v in fill[:len(values)]] + fill[len(values):])
    return change


def manifest_of(*entries):
    return json.dumps([{"p": "x.txt", "n": 1, **e} for e in entries])


def read(p):
    with open(p, "rb") as f:
        return f.read()


def written(body, name="changed"):
    p = os.path.join(tempfile.mkdtemp(dir=TMP), name)
    with open(p, "wb") as f:
        f.write(body)
    return p


def beside(home):
    """What's beside the data folder of a restore, and in the temporary folder."""
    return sorted(n for n in os.listdir(home) if n.startswith("data.")) + sorted(os.listdir(os.path.join(home, "tmp")))


class Case(unittest.TestCase):
    maxDiff = 2000

    def opens(self, home, keys=(A,)):
        """The phone at home opens with keys, and so does every document that did on the first one."""
        said = run(home, opening(list(keys), DOCUMENTS))
        self.assertEqual({k: said.get(k) for k in ("stopped", "documents", "watch")}, {"stopped": None, **OPEN}, said)

    def same(self, got, want):
        """Two contents() are the same, told by what differs."""
        self.assertEqual([k for k in sorted({*got, *want}) if got.get(k) != want.get(k)], [])


class Moved(Case):
    def test_documents_follow_the_folder(self):   # an iPhone's app update: the same files, another path
        before, home = old_contents(), phone_like("moved")
        self.opens(home)
        self.same(contents(data(home), [A]), before)
        self.assertIn(["phone_folder", '["<data>"]'], before["meta"])

    def test_no_other_value_holds_the_old_path(self):   # so none is left behind by a move
        home = phone_like("scan")
        self.assertIsNone(run(home, opening([A]))["stopped"])
        old = os.path.realpath(data(FIRST))
        held = {k: v for k, v in contents(data(home), [A]).items() if old.encode() in (v if isinstance(v, bytes) else repr(v).encode())}
        self.assertEqual({k: len([r for r in v if old in repr(r)]) for k, v in held.items()}, {})

    def test_a_path_that_cant_be_read_is_passed_over(self):   # and its file isn't taken for nobody's
        home = phone_like("unreadable")
        crypto.keyring.hand_over([A])
        self.addCleanup(crypto.keyring.hand_over, None)
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
            (doc, path), = [(d, p) for d, p in db.execute("SELECT id, path FROM documents") if "/uploads/" in crypto.dec(p)]
            db.execute("UPDATE documents SET path=? WHERE id=?", (damaged(path), doc))
        file = os.path.join(data(home), os.path.relpath(crypto.dec(path), os.path.realpath(data(FIRST))))
        for days in (0, 9):   # an upload with no document in it goes after a day
            said = run(home, opening([A], DOCUMENTS.replace('FROM documents")', f"FROM documents WHERE id!='{doc}'\")")), later(days))
            self.assertEqual((said["stopped"], said.get("documents")), (None, {k: v for k, v in OPEN["documents"].items() if k != doc}), said)
            with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"))) as db:
                self.assertEqual(db.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchall(), [(damaged(path),)])
            self.assertTrue(os.path.exists(file))

    def test_a_document_outside_the_folder_stays(self):
        home = phone_like("outside")
        paths = {"elsewhere": "/elsewhere/data/note.txt", "beside": os.path.realpath(data(FIRST)) + "-2/note.txt"}
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
            crypto.keyring.hand_over([A])
            self.addCleanup(crypto.keyring.hand_over, None)
            for name, path in paths.items():
                db.execute("INSERT INTO documents(id, profile_id, path, ext, import_id) SELECT ?, profile_id, ?, ext, import_id "
                           "FROM documents LIMIT 1", (name, crypto.enc(path)))
            said = run(home, opening([A], DOCUMENTS))
            self.assertEqual((said["stopped"], said["documents"]), (None, {**OPEN["documents"], "elsewhere": None, "beside": None}))
            self.assertEqual({n: crypto.dec(db.execute("SELECT path FROM documents WHERE id=?", (n,)).fetchone()[0]) for n in paths}, paths)

    def test_a_folder_named_by_a_link_too(self):   # as an iPhone's /var, a link to /private/var
        real, home = phone_like("real/phone"), os.path.join(TMP, "link", "phone")
        os.symlink(os.path.join(TMP, "real"), os.path.join(TMP, "link"))
        for _ in range(2):   # taken there, then opened again
            self.opens(home)
        moved = os.path.join(TMP, "after")
        os.rename(real, moved)
        os.remove(os.path.join(TMP, "link"))
        self.opens(moved)

    def test_with_no_note_of_the_folder_only_the_note_is_made(self):   # a database from before this
        home = phone_like("unnoted")
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
            for q in NO_TYPE:   # so a number stays one
                db.execute(q)
            for value in (None, "not a list", '[7]', '["relative"]', '["/"]', 7):
                db.execute("DELETE FROM meta WHERE k='phone_folder'")
                if value:
                    db.execute("INSERT INTO meta(k, v) VALUES('phone_folder', ?)", (value,))
                paths = db.execute("SELECT id, path FROM documents ORDER BY id").fetchall()
                # weakened: only this step, since a whole start would sweep the files no document is found in
                said = run(home, f"crypto.keyring.hand_over([{A!r}])\nwith contextlib.closing(dbm.connect()) as db:\n    phone.follow_folder(db)")
                self.assertIsNone(said["stopped"], (value, said))
                self.assertEqual(db.execute("SELECT id, path FROM documents ORDER BY id").fetchall(), paths)
                self.assertEqual(json.loads(db.execute("SELECT v FROM meta WHERE k='phone_folder'").fetchone()[0]), [os.path.realpath(data(home))])

    def test_a_path_that_climbs_out_of_the_folder_stays(self):
        home = phone_like("climbs")
        climbs = os.path.realpath(data(FIRST)) + "/profiles/../../elsewhere/note.txt"
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
            db.execute("UPDATE profiles SET watch_file=?", (climbs,))
            self.assertIsNone(run(home, opening([A]))["stopped"])
            self.assertEqual(db.execute("SELECT watch_file FROM profiles").fetchall(), [(climbs,)])

    def test_a_stop_part_way_follows_again(self):   # the paths and the note change together
        home = phone_like("part")
        first = ("real = crypto.enc\nseen = []\n"
                 "def enc(*a, **k):\n    seen.append(1)\n    if len(seen) == 2:\n        os._exit(9)\n    return real(*a, **k)\ncrypto.enc = enc")
        self.assertIsNone(run(home, opening([A]), first, stops=True))
        self.opens(home)
        self.same(contents(data(home), [A]), old_contents())

    def test_a_server_keeps_no_note(self):
        tmp = mode.in_folder("sanguity-phone-server-folder-")
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(mode.start_app(tmp, {"SANGUITY_PHONE": ""}).returncode, 0)
        self.assertEqual(mode.rows(tmp, "SELECT 1 FROM meta WHERE k='phone_folder'"), [])


TREE = """
import hashlib
def tree(top):
    return sorted((os.path.relpath(os.path.join(r, n), top), hashlib.sha256(open(os.path.join(r, n), "rb").read()).hexdigest())
                  for r, _, names in os.walk(top) for n in names)
"""
OPENED = """
phone_backup.before_start(keys)
out["replaced"] = os.path.isdir(phone_backup.REPLACED)
with engine() as db:
    out["password"] = inside("GET", "/api/phone/backup/password").json().get("password")
    out["status"] = inside("GET", "/api/phone/backup").json()
"""


class Restoring(Case):
    def opened(self, home, keys, want, was):
        """The phone at home opens with keys, holds want and has nothing left of a restore."""
        self.assertIsNone(run(home, f"phone_backup.before_start({keys!r})\n" + opening(keys))["stopped"])
        self.same(contents(data(home), keys, was), want)
        self.assertEqual(beside(home), [])

    def test_everything_comes_back(self):   # on a phone of another path, as FIRST isn't there any more
        # a new phone, and one whose key is gone; with the file alone, and with a password, which is kept
        for source, file, password in ((None, FILE, None), (THEIRS, LOCKED, PASSWORD)):
            home = phone_like(f"back-{bool(source)}", source)
            said = run(home, TREE + "before = tree(config.DATA_DIR)\n" + restoring(home, file, password, f"""
out["untouched"], out["waiting"] = tree(config.DATA_DIR) == before, phone_backup.restored_waiting()
out["mode"], out["same"] = os.stat(phone_backup.RESTORING).st_mode, (keys, kept) == ([{A!r}], False)
""" + OPENED))
            self.assertIsNone(said["stopped"], said)
            self.assertEqual([said[k] for k in ("untouched", "waiting", "same", "replaced")], [True] * 4)
            self.assertEqual(stat.S_IMODE(said["mode"]), 0o700)
            self.assertEqual(said["password"], password)
            day = pb.datetime.datetime.fromtimestamp(self.made_at(file, password)).date().isoformat()
            self.assertEqual(said["status"], {"password": password is not None, "saved": day, "ask": False, "lacks_said": None})
            self.same(contents(data(home), [A]), old_contents())
            self.assertEqual(beside(home), [])
            self.assertFalse(os.path.exists(os.path.join(data(home), pb.READY)))
            self.opens(home)

    def test_a_backup_that_lacked_a_file_still_says_so(self):
        """It's the last one saved, so what's said of that is said here too."""
        def change(folder, manifest):
            with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"))) as db:
                os.remove(os.path.join(folder, next(n for n, kind in sorted(backup.named_files(db).items()) if kind == "upload")))
        home = phone_like("lacking", None)
        said = run(home, restoring(home, put_together(change), None, OPENED))
        self.assertIsNone(said["stopped"], said)
        self.assertEqual(said["status"]["lacks_said"], "Missing on this phone, so not in this backup: 1 uploaded file.")

    def made_at(self, file, password):
        with open(file, "rb") as f:
            return pb._open_file(f, password)[0]["updated"]

    def test_over_a_phone_whose_records_are_lost(self):   # its database emptied, a log and an update's copy beside it
        home = phone_like("lost", THEIRS)
        db = os.path.join(data(home), "sanguity.db")
        os.truncate(db, 0)
        for end in ("sanguity.db-wal", "sanguity.db-shm", "before-update.db", "before-update.db.part"):
            shutil.copy(FILE, os.path.join(data(home), end))
        before = mode.files(data(home))
        said = run(home, restoring(home, then="out['held'] = phone.holds_records()"))
        self.assertEqual((said["stopped"], said["held"]), (None, True))
        self.assertEqual(mode.files(data(home)), before)
        self.opened(home, [A], old_contents(), None)
        self.assertEqual([n for n in os.listdir(data(home)) if n.startswith("before-update")], [])

    def restored(self, home, tries):
        """Whether each (file, password) is restored at home."""
        said = run(home, f"""
file, out["ok"] = os.path.join({home!r}, "file"), []
for source, typed in {tries!r}:
    shutil.copy(source, file)
    out["ok"].append(phone_backup.restore(file, typed) == ([{A!r}], False, False) and not os.path.exists(file))""")
        self.assertEqual((said["stopped"], said.get("ok")), (None, [True] * len(tries)), said)

    def test_the_password_as_another_phone_types_it(self):   # its "é" as two characters, a space or a line's end after it
        apart = unicodedata.normalize("NFD", PASSWORD)
        self.assertNotEqual(apart, PASSWORD)
        self.restored(phone_like("typed", None), [(LOCKED, t) for t in (PASSWORD, apart, PASSWORD + " ", f"  {apart} ", apart + "\n")])

    def test_a_file_without_one_opens_whatever_was_typed(self):
        self.restored(phone_like("open", None), [(FILE, t) for t in (None, "", PASSWORD, "short", "\ud800", 7)])

    def test_the_password_kept_is_the_one_that_opened_it(self):   # whatever the file's database says
        planted = []

        def with_one(folder, manifest):
            planted.append(crypto.enc(THEIR_PASSWORD))
            in_database(f"INSERT INTO meta(k, v) VALUES('phone.password', '{planted[0]}')")(folder, manifest)
        home, file = phone_like("hidden", None), put_together(with_one)
        said = run(home, restoring(home, file, then=f"""
with open(os.path.join(phone_backup.RESTORING, "sanguity.db"), "rb") as f:
    out["left"] = {planted[0][:24].encode()!r} in f.read()
""" + OPENED), "import sqlite3\nreal = sqlite3.connect\ndef connect(*a, **k):\n    db = real(*a, **k)\n"
                   "    db.execute('PRAGMA secure_delete=OFF')\n    return db\nsqlite3.connect = connect")   # as SQLite is unless built otherwise
        self.assertEqual((said["stopped"], said["password"], said["status"]["password"]), (None, None, False), said)
        self.assertIs(said["left"], False)   # nor the start of what it said, in the room it had: the next note is written over the end

    def test_a_backup_from_an_older_version_is_brought_up_to_date(self):
        home = phone_like("older", THEIRS)
        said = run(home, restoring(home, put_together(of_version(len(dbm.SCHEMA) - 2)), then=OPENED))
        self.assertIsNone(said["stopped"], said)
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"))) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], len(dbm.SCHEMA))
            self.assertEqual(db.execute("SELECT name FROM profiles").fetchall(), [("Olive",)])

    def test_a_file_of_every_kind_comes_back(self):   # so what's refused below isn't what a phone's own backup holds
        home, before = phone_like("kinds", None), old_contents()
        kinds = ("journal/", "insurance/", "uploads/", "imported/", "watch/")
        self.assertEqual([k for k in kinds if not any(re.match(rf"profiles/\d+/{k}", n) for n in before)], [])
        self.assertIn("languages/xyz.traineddata", before)
        self.assertEqual([len(before[t]) for t in ("journal_photos", "insurance_plans", "upload_files")], [2, 1, 1])
        self.assertEqual(run(home, restoring(home))["stopped"], None)
        self.opened(home, [A], before, None)

    def test_nothing_is_newer_than_the_backup_just_restored(self):   # though its files' paths follow the new folder
        home = phone_like("newer", None)
        asks = "\nout['newer'] = phone_backup._newer(db, phone_backup._saved(db))"
        said = run(home, restoring(home, then="phone_backup.before_start(keys)\n" + opening([A], asks)))
        self.assertEqual((said["stopped"], said.get("newer")), (None, False), said)
        self.assertIs(run(home, opening([A], asks))["newer"], False)

    def test_an_index_thats_wrong_is_made_again(self):   # the phone it came from opens with it, and makes backups
        def index(where):
            return ("PRAGMA writable_schema=ON", "UPDATE sqlite_master SET sql='CREATE INDEX documents_profile ON "
                    f"documents(profile_id){where}' WHERE name='documents_profile'", "PRAGMA writable_schema=RESET")
        one = "CREATE TEMP TABLE one AS SELECT * FROM documents LIMIT 1"
        gone, back = "DELETE FROM documents WHERE id=(SELECT id FROM one)", "INSERT INTO documents SELECT * FROM one"
        cases = {"lacks": (one, gone, *index(" WHERE 0"), back, *index("")),   # an entry too few, and one too many
                 "keeps": (one, *index(" WHERE 0"), gone, *index(""), back)}
        for name, sql in cases.items():
            home, unsound = phone_like(f"index-{name}", None), []

            def spoilt(folder, manifest):
                in_database(*sql)(folder, manifest)
                with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"))) as db:
                    unsound.extend(m for m, in db.execute("PRAGMA integrity_check"))
            file = put_together(spoilt)
            self.assertIn("index documents_profile", " ".join(unsound))
            self.assertIsNone(run(home, restoring(home, file))["stopped"], name)
            self.opened(home, [A], old_contents(), None)
            with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"))) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])

    def test_a_note_nested_very_deep_is_none(self):
        """The phone opens, now and later, and what goes by the note works."""
        deep, put = "[" * 100_000, "INSERT OR REPLACE INTO meta(k, v) VALUES('{}', ?)"
        asks = """
from server import cycle_tracking, watch_keys
made = inside("POST", "/api/profiles", {"name": "Ann"})
pid = [p["id"] for p in inside("GET", "/api/me").json()["profiles"]][0]
out["read"] = [watch_keys.deleted(db), cycle_tracking._owed(db), cycle_tracking._refusals(db), dbm.meta_get(db, "cycle_restored")]
out["did"] = [made.status_code] + [inside(*x).status_code for x in (("GET", f"/api/profiles/{pid}/phone/profile"), ("POST", f"/api/profiles/{pid}/phone/export"))]
"""
        for key, sealed in (("settings.taken_from_environment", False), ("watch_deleted", False), ("cycle_owed", True), ("cycle_restored", True), ("cycle_refused", True)):
            with self.subTest(key):
                home = phone_like("deep-" + key, None)
                file = put_together(on_first(put.format(key), *([deep] if sealed else []), plain=() if sealed else (deep,)))
                said = run(home, restoring(home, file, then="phone_backup.before_start(keys)\n" + opening([A], asks)))
                self.assertEqual((said["stopped"], said.get("did")), (None, [200, 200, 200]), said)
                self.assertEqual(said["read"], [{}, {}, {}, None])
                self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A]))["stopped"])

    def test_an_install_setting_nested_very_deep_is_one_that_doesnt_read_back(self):
        """The phone opens, now and later: an ordinary one is at its default, one that guards something at its strictest."""
        asks = """
from server import settings
out["read"] = [settings.install_value(k) for k in ("activity.days", "outside.blocked", "outside.none", "outside.directory")]
out["did"] = [inside("POST", "/api/profiles", {"name": "Ann"}).status_code, inside("GET", "/api/me").status_code]
"""
        for key, want in (("activity.days", [365, [], False, True]), ("outside.blocked", [365, [], True, True]), ("outside.directory", [365, [], False, False])):
            with self.subTest(key):
                home = phone_like("deep-" + key, None)
                file = put_together(on_first(f"INSERT INTO settings(key, value, changed) VALUES('{key}', ?, 0)", plain=("[" * 100_000,)))
                said = run(home, restoring(home, file, then="phone_backup.before_start(keys)\n" + opening([A], asks)))
                self.assertEqual((said["stopped"], said.get("did"), said.get("read")), (None, [200, 200], want), said)
                said = run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A], asks))
                self.assertEqual((said["stopped"], said.get("read")), (None, want), said)

    def test_a_setting_that_cant_be_read_costs_that_setting_alone(self):
        home = phone_like("setting", None)
        own = "INSERT INTO settings(key, user_id, {}, changed) SELECT '{}', id, ?, 0 FROM users"

        def spoilt(folder, manifest):
            on_first(own.format("value", "household.start"), plain=("[" * 99999,))(folder, manifest)
            on_first(own.format("value", "theme"), plain=('"dark"',))(folder, manifest)   # one that can, which stays
            on_first(own.format("sealed", "documents.views"), plain=(damaged(crypto.enc("true")),))(folder, manifest)
            on_first(own.format("sealed", "textSize"), plain=(damaged(crypto.enc("true")),))(folder, manifest)
        said = run(home, restoring(home, put_together(spoilt), then=OPENED))
        self.assertEqual((said["stopped"], said["status"]["password"]), (None, False), said)
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"))) as db:
            self.assertEqual(db.execute("SELECT key, value FROM settings WHERE user_id IS NOT NULL").fetchall(), [("theme", '"dark"')])

    def test_what_a_start_clears_away_never_stops_it(self):   # nor a later one, by when more of it is due
        now, day = pb.dbm.now(), 86400
        photo = "INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES({p}, 'made-up', 'png', 1, ?)"
        upload = "INSERT INTO uploads(id, profile_id, created, state, files, bytes, put_back, manifest) VALUES(70, {p}, %d, 'ready', 1, 1, %d, ?)"
        document = "INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', {p}, ?, 'txt')"
        job = "INSERT INTO jobs(id, profile_id, upload_id, state, importer, created) SELECT 70, {p}, MIN(id), 'preview', 'payments-csv', ? FROM uploads"
        export = manifest_of({"f": "a" * 32, "p": "README.txt"}, {"f": "b" * 32, "p": "data.json"}, {"f": "a" * 32, "p": "activity.json"})

        def made(*changes, **files):
            def change(folder, manifest):
                for c in changes:
                    c(folder, manifest)
                for path, body in files.items():
                    path = os.path.join(folder, "profiles", "1", *path.split("__"))
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with crypto.StreamWriter(path) as w:
                        w.write(body)
            return change
        unused = on_first(upload % (now + day, 0), manifest_of({"f": "a" * 32}))
        files = [f"uploads__70__{c * 32}" for c in "ab"]
        cases = {
            "photo": made(on_first(photo, plain=(now + day,)), **{"journal__made-up__x": b"x"}),
            "export": made(on_first(upload % (now, 1), export), **{files[0]: b"Sanguity export", files[1]: b"{}"}),
            "preview": made(on_first(job, plain=(now,)), **{"previews__70__x": b"x"}),
            "damaged": made(unused, lambda *a: on_first(document, plain=(damaged(crypto.enc("/x")),))(*a), **{files[0]: b"x"}),
            "zero": made(unused, on_first(document, "{folder}/profiles/{p}/a\0b"), **{files[0]: b"x"}),
        }
        asks = "\nout['me'], out['heard'] = inside('GET', '/api/me').status_code, heard.getvalue()"

        def tried(name):
            home = phone_like("clears-" + name, None)
            hears = "import io, logging\nheard = io.StringIO()\nlogging.getLogger('sanguity').addHandler(logging.StreamHandler(heard))\n"
            said = [run(home, restoring(home, put[name], then="phone_backup.before_start(keys)\n" + opening([A], asks)), hears)]
            for days in (9, 18):
                said.append(run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A], asks),
                                hears + later(days)))
            there = os.path.exists(os.path.join(data(home), "profiles", "1", *files[0].split("__")))
            return [(x["stopped"], x.get("me")) for x in said], there, "".join(x.get("heard", "") for x in said)
        put = {name: put_together(change) for name, change in cases.items()}
        for name, (opened, there, words) in zip(cases, side_by_side(tried, cases)):
            with self.subTest(name):
                self.assertEqual(opened, [(None, 200)] * 3)
                if name in ("damaged", "zero"):   # which files are still a document's can't be told, so none goes
                    self.assertTrue(there)
                self.assertIn("a clean-up at the start failed: ", words)
                if name != "preview":   # (what the import itself says of that one is its own)
                    for x in ("made-up", "Traceback", os.path.basename(TMP)):
                        self.assertNotIn(x, words)

    def test_a_file_that_cant_be_deleted_is_restored_all_the_same(self):
        home = phone_like("undeleted", THEIRS)
        said = run(home, restoring(home, then=f"out['same'], out['waiting'] = keys == [{A!r}], phone_backup.restored_waiting()"),
                   "import os\nreal = os.remove\ndef no(p, *a, **k):\n    if str(p).endswith('incoming.sanguity'):\n"
                   "        raise PermissionError(1, 'no', p)\n    return real(p, *a, **k)\nos.remove = no")
        self.assertEqual([said.get(k) for k in ("stopped", "same", "waiting")], [None, True, True], said)
        self.assertEqual(beside(home), ["data.restoring", "incoming.sanguity"])
        self.opened(home, [A], old_contents(), None)

    def test_all_of_it_is_on_disk_before_its_said_to_be_whole(self):
        # each path fsynced since it was last written, as ready.json is opened; the drive's own cache emptied once, after them
        watch = """
import fcntl, os
fcntl.F_FULLFSYNC, whole, synced, real = 51, [], [], (os.open, os.fsync, fcntl.fcntl)
def path_of(fd):
    return os.readlink(f"/proc/self/fd/{fd}")
def fsync(fd):
    if path_of(fd).endswith(%r):
        raise OSError(5, "no")
    real[1](fd)
    synced.append(path_of(fd))
def opened(p, flags, *a, **k):
    if str(p).endswith("ready.json.part"):
        top = os.path.realpath(os.path.dirname(p))
        there = [top, *(os.path.join(r, n) for r, ds, ns in os.walk(top) for n in ds + ns if n != "ready.json.part")]
        out["unsynced"], out["there"], out["whole"] = [x for x in [os.path.dirname(top), *there] if x not in synced], len(there), list(whole)
    return real[0](p, flags, *a, **k)
def full(fd, what, *a):
    if what != 51:
        return real[2](fd, what, *a)
    whole.append(len(synced))
    raise OSError(25, "no")   # as where the drive can't
os.fsync, os.open, fcntl.fcntl = fsync, opened, full
"""
        home = phone_like("synced", THEIRS)
        said = run(home, restoring(home, then="out['before'] = len(synced)"), watch % "nothing")
        self.assertEqual((said["stopped"], said["unsynced"]), (None, []), said)
        self.assertGreater(said["there"], 10)
        self.assertEqual(len(said["whole"]), 1)
        self.assertGreaterEqual(said["whole"][0], said["there"])   # not before the files' own
        name = next(n for n in contents(data(OLD), [A]) if n.startswith("profiles/"))
        for n, bad in enumerate((name, "data.restoring/sanguity.db")):
            home = phone_like(f"unsynced-{n}", THEIRS)
            files = mode.files(data(home))
            said = run(home, restoring(home), watch % bad)
            self.assertEqual((said["stopped"], said["errno"], said.get("there")), ("OSError", 5, None), said)
            self.assertEqual((beside(home), mode.files(data(home))), (["incoming.sanguity"], files))

    def test_a_second_restore_before_the_first_opened(self):
        home = phone_like("second", None)
        self.assertIsNone(run(home, opening([C], "inside('POST', '/api/profiles', {'name': 'Ben'})"))["stopped"])
        own = contents(data(home), [C])
        said = run(home, restoring(home, then="phone_backup.before_start(keys)"))
        self.assertEqual((said["stopped"], beside(home)), (None, ["data.replaced"]))
        said = run(home, restoring(home, THEIR_FILE, THEIR_PASSWORD, "phone_backup.before_start(keys)"))
        self.assertEqual((said["stopped"], beside(home)), (None, ["data.replaced"]))
        self.same(contents(os.path.join(home, "data.replaced"), [C], os.path.realpath(data(home))), own)
        self.opened(home, [B], contents(data(THEIRS), [B]), None)

    def test_the_app_starts_again_in_the_same_process(self):   # nothing it knew of the other data is used, or kept
        home = phone_like("same-process", THEIRS)
        said = run(home, f"""
from server import look, once, records, settings
with engine([{B!r}]) as db:
    phone_backup.make(db)
    records.page(db, 1)
    look._cache[1] = settings._vw_kept[1] = once._done["a dose logged"] = 1
    out["before"] = [len(records._cache), phone_backup._offered is not None]
""" + restoring(home, then="""
phone_backup.before_start(keys)
out["after"] = [len(x) for x in (records._cache, look._cache, settings._vw_kept, once._done)] + [phone_backup._offered]
with engine() as db:
    out["name"] = db.execute("SELECT name FROM profiles").fetchone()[0]"""))
        self.assertIsNone(said["stopped"], said)
        self.assertEqual((said["before"], said["after"], said["name"]), ([1, True], [0, 0, 0, 0, None], "Robin Fairweather"))

    def test_a_dose_before_a_restore_says_nothing_of_a_change_after_it(self):   # though both moved the records on to the same revision
        home = phone_like("dosed-before", THEIRS)
        said = run(home, f"""
from server import db as dbm, records
with engine([{B!r}]) as db:
    was = records.rev(db, 1)
    for _ in range(5):
        with dbm.transaction(db):
            records.keep_doses(db, 1)
    out["dosed"] = [records.only_dosed(db, 1, was), was, records.rev(db, 1)]
""" + restoring(home, THEIR_FILE, THEIR_PASSWORD, """
phone_backup.before_start(keys)
with engine() as db:
    out["restored"] = records.rev(db, 1)
    with dbm.transaction(db):
        records._bump(db, 1)
    out["changed"] = records.only_dosed(db, 1, out["restored"])""", replace=True))
        self.assertIsNone(said["stopped"], said)
        dosed, was, last = said["dosed"]
        self.assertTrue(dosed and was <= said["restored"] < last, said)   # (so the change after it is one of the revisions a dose led to before)
        self.assertFalse(said["changed"])


class Refused(Case):
    def tried(self, home, cases, first=""):
        """Each (file, password) restored at home, in one process: [(error, why, said, errno)], once the data here is as it was,
        nothing is left of the try but the file, and the keys handed over before are back."""
        said = run(home, TREE + f"""
import logging
heard = io.StringIO()
for name in (None, "sanguity"):
    logging.getLogger(name).addHandler(logging.StreamHandler(heard))
crypto.keyring.hand_over([{B!r}])
before, out["said"] = tree(config.DATA_DIR), []
for file, password in {cases!r}:
    incoming = os.path.join({home!r}, "tmp", "incoming.sanguity")
    shutil.copy(file, incoming)
    try:
        phone_backup.restore(incoming, password)
        out["said"].append("restored")
        phone_backup._discard(phone_backup.RESTORING)
        shutil.copy(file, incoming)
    except (phone_backup.CannotRestore, phone_backup.NoRoom, OSError) as e:
        out["said"].append([type(e).__name__, getattr(e, "why", None), getattr(e, "said", str(e)), getattr(e, "errno", None)])
        out.setdefault("behind", []).extend(chain(e))
    assert tree(config.DATA_DIR) == before, "changed"
    assert sorted(os.listdir({home!r})) == ["data", "records", "tmp"], os.listdir({home!r})
    assert os.path.getsize(incoming) == os.path.getsize(file) and crypto.keyring.load()[0] == {B!r}
out["heard"] = heard.getvalue()
""", first)
        self.assertIsNone(said["stopped"], said)
        for secret in (TMP, "Quartz", "Marshlantern", *(typed for _, typed in cases if isinstance(typed, str) and len(typed) > 5)):
            self.assertNotIn(secret, said["heard"] + repr(said["said"]) + repr(said.get("behind")))
        return said["said"]

    def test_what_is_said(self):
        def of_a(text):   # sealed as FILE's own are
            crypto.keyring.hand_over([A])
            try:
                return crypto.enc(text)
            finally:
                crypto.keyring.hand_over(None)

        w, whole = None, read(FILE)
        n = int.from_bytes(whole[-12:-8], "big")
        end = len(whole) - 12 - n   # of the sealed archive

        locked = read(LOCKED)
        their = len(locked) - 12 - int.from_bytes(locked[-12:-8], "big")   # where its keys' part starts: its kind, salt, then sealed

        def flipped(at, whole=whole):
            return written(whole[:at] + bytes([whole[at] ^ 1]) + whole[at + 1:])

        def ending(mark, whole=whole):
            return written(whole[:-8] + mark)

        def part(body, kind=b"\0"):   # the file with another keys' part
            return written(whole[:end] + kind + body + (len(kind) + len(body)).to_bytes(4, "big") + pb.MAGIC)

        def held(**values):   # that part's body, with these in it; None: left out
            d = {**json.loads(whole[end + 1:end + n]), **values}
            return json.dumps({k: v for k, v in d.items() if v is not None}).encode()
        k64 = [base64.b64encode(bytes([i]) * 32).decode() for i in range(65)]
        salt = bytes(16)
        sealing = pb._password_key(PASSWORD, salt)

        def shape(folder, manifest):
            return [("profiles/1/a", b""), ("profiles/1/a/b", b"")]

        def later(folder=False, **values):   # None: left out of the manifest
            def change(_, manifest):
                manifest.update(values)
                for k in [k for k, v in values.items() if v is None]:
                    del manifest[k]
                return [("newthing/x", b"later")] if folder else []
            return change
        damaged, wrong, needs = ("file", pb.DAMAGED_SAID), ("password", pb.WRONG_SAID), ("password", pb.NEEDS_SAID)
        early, newer = ("file", pb.TEST_SAID), ("newer", pb.NEWER_SAID)
        ours = ("file", "This file isn't a Sanguity backup from a phone. If it holds health records, use Add records in Sanguity to add it.")
        cases = [
            *((LOCKED, typed, needs) for typed in (None, "", "  ", "\n")),
            *((LOCKED, typed, wrong) for typed in (THEIR_PASSWORD, PASSWORD.upper(), PASSWORD.replace(" ", ""), PASSWORD[:-1], "short",
                                                   PASSWORD * 99, PASSWORD + "\ud800", 123456789012, [PASSWORD])),
            # the wrong kind of file, whatever was typed: a test version's, a later version's, whatever else is in it
            *((ending(b"SGPHONE1", body), typed, early) for body in (whole, locked) for typed in (None, PASSWORD)),
            *((ending(b"SGPHONE" + d, body), None, newer) for d in (b"3", b"9") for body in (whole, locked, b"another layout........")),
            *((ending(b"SGPHONE" + d), w, damaged) for d in (b"0", b"x", b"\xb2")),
            (written(picture()), PASSWORD, ours),
            (written(picture()), w, ours), (written(b""), w, damaged), (written(b"x"), w, ours), (written(b"%PDF" * 9999), w, ours),
            *((written(whole[:size]), w, damaged) for size in (len(whole) - 1, len(whole) - 12, end, end // 2, 30, 19)),
            (written(whole[end // 2:]), w, damaged), (written(whole + b"\n"), w, damaged), (written(pb.MAGIC), w, damaged),
            # each part: the archive's head, chunk size and body, the keys' kind and what follows it, its length, MAGIC
            *((flipped(at), w, damaged) for at in (0, 5, 10, 15, 18, 300, end - 1, end, end + 1, end + n // 2, end + n - 1, end + n,
                                                   end + n + 3)),
            *((flipped(at, locked), PASSWORD, damaged) for at in (0, 5, 300, their - 1, their, their + 17, their + 25, their + 60, len(locked) - 13)),
            *((flipped(at, locked), PASSWORD, wrong) for at in (their + 1, their + 16, their + 21)),   # the salt, the mark of its key
            # the keys' part, as anyone could write one: nothing but exactly its own shape
            *((part(body), w, damaged) for body in (
                b"", b"{}", b"[]", b"7", b"\xff", b"[" * 5000, held()[:-1], held() + b"x", held(more=1), held()[:-1] + b', "format": 1}',
                *(held(**{k: v}) for k, vs in (("format", (None, 0, 2, True, 1.0, "1")), ("updated", (None, -1, True, 1.5, "1", float("nan"))),
                                               ("file", (None, 7, "", k64[0][:-1], k64[0] + "\n", k64[0][:-2] + "B=", "é" * 44, k64[1])),
                                               ("keys", (None, [], k64[0], [7], [k64[0], k64[0]], k64, {k64[0]: 1}, ["AAAA"])))
                  for v in vs))),
            (written(whole[:end] + whole[-12:]), w, damaged), (part(held(), b""), w, damaged), (part(held(), b"\2"), w, damaged),
            (part(held() + b" " * 2**16), w, damaged),
            *((part(body, b"\1"), PASSWORD, damaged) for body in (
                b"", salt, salt + b"SGE1", salt + held(), salt + crypto.seal(b"{}", key=sealing), salt + crypto.seal(held(keys=[]), key=sealing))),
            (put_together(lambda *a: None, sealed=False), w, damaged),
            (put_together(in_database("INSERT INTO users(username, pw_hash, created) VALUES('olive', 'x', 0)")), w, damaged),   # a server's
            (put_together(in_database("DELETE FROM meta WHERE k='phone_person'")), w, damaged),
            (put_together(in_database("DELETE FROM users", "DELETE FROM meta WHERE k='phone_person'", "DELETE FROM profiles")), w, damaged),
            (put_together(in_database("UPDATE users SET is_admin=1")), w, damaged),
            *((put_together(in_database(q + " WHERE k='pepper'")), w, damaged) for q in (   # one no start could use
                "UPDATE meta SET v='enc:1:AAAA'", "UPDATE meta SET v='x'", "UPDATE meta SET v='\u00fc'", "UPDATE meta SET v=''", "UPDATE meta SET v=x'00ff'", "DELETE FROM meta",
                f"UPDATE meta SET v='{of_a('x')}'")),
            (put_together(in_database("CREATE TRIGGER later AFTER INSERT ON profiles BEGIN DELETE FROM events; END")), w, damaged),
            # each found by only one of the two looks: gone with the table version 72 makes again, after its steps could have
            # run it; and the name of an index version 68 deletes with its table, on another table, which stays
            (put_together(of_version(71, "CREATE TRIGGER now AFTER DELETE ON edits BEGIN DELETE FROM profiles; END")), w, damaged),
            (put_together(of_version(67, "DROP INDEX summary_drafts_user", "CREATE INDEX summary_drafts_user ON events(id)")), w, damaged),
            (put_together(lambda *a: None, updated=offsite.CALENDAR_END + 1), w, damaged),
            (put_together(lambda folder, m: [("profiles/99/uploads/1/x", b"x")]), w, damaged),   # no start goes on with it there
            (put_together(lambda folder, m: [("profiles/.deleting-99/x", b"x")]), w, damaged),
            (put_together(in_database("PRAGMA user_version=-3")), w, damaged),
            (put_together(lambda folder, m: os.truncate(os.path.join(folder, "sanguity.db"), 5000)), w, damaged),
            (put_together(lambda folder, m: os.remove(os.path.join(folder, "sanguity.db"))), w, damaged),
            (put_together(shape), w, damaged),
            (put_together(lambda folder, m: shutil.rmtree(os.path.join(folder, "profiles")) or [("profiles", b"")]), w, damaged),
            (put_together(lambda folder, m: [("profiles/" + "x" * 300, b"")]), w, damaged),
            *((put_together(lambda folder, m, name=name: [(name, b"x")]), w, damaged)
              for name in ("../data/out", "/tmp/out", "profiles/../../out", "out.txt", "data.replaced/x", "ready.json", "archive")),
            (put_together(lambda folder, m: m.update(schema=len(dbm.SCHEMA) + 1)), w, ("newer", pb.NEWER_SAID)),
            (put_together(in_database(f"PRAGMA user_version={len(dbm.SCHEMA) + 1}")), w, ("newer", pb.NEWER_SAID)),
            # a later version's, whatever else is in it: told by its manifest's format or schema alone, before its contents are judged
            *((put_together(later(**what)), w, ("newer", pb.NEWER_SAID)) for what in (
                dict(format=backup.FORMAT + 1, folder=True), dict(format=backup.FORMAT + 1, schema=len(dbm.SCHEMA) + 1, folder=True),
                dict(format=backup.FORMAT + 1), dict(schema=len(dbm.SCHEMA) + 1, folder=True), dict(format=backup.FORMAT + 1, schema=None))),
            (put_together(later(format=backup.FORMAT + 1), sealed=False), w, ("newer", pb.NEWER_SAID)),
            *((put_together(later(**what)), w, damaged) for what in (
                dict(folder=True), dict(format=None), dict(schema=None), dict(format=0),
                *({k: v} for k in ("format", "schema") for v in ("x", "99", True, [99], {"n": 99}, 99.5, float("inf"))))),
            (put_together(lambda folder, m: [("manifest.json", b"{")]), w, damaged),
            (put_together(lambda folder, m: [("manifest.json/x", b"")]), w, damaged),
        ]
        for (file, typed, want), got in zip(cases, self.tried(phone_like("refused", THEIRS), [c[:2] for c in cases])):
            self.assertEqual(got, ["CannotRestore", *want, None], cases.index((file, typed, want)))

    def test_a_number_no_phone_could_have_reached(self):   # nothing more can be counted from it, or a backup can't hold it
        photo = "INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(%s, 'made-up', 'png', 1, 0)"
        most = 2**63 - 1
        self.damaged("numbers", [
            in_database("PRAGMA foreign_keys=OFF", photo % "9e999"), in_database("UPDATE profiles SET records_rev=1.5"),
            in_database(f"UPDATE profiles SET records_rev={most}"),
            *(in_database(f"UPDATE sqlite_sequence SET seq={v} WHERE name='profiles'") for v in (most, 2**53 + 1, -1, "'x'", "1.5", "NULL")),
            in_database(f"UPDATE sqlite_sequence SET seq={most} WHERE name='imports'"),
            in_database(f"INSERT INTO profiles(id, name, created) VALUES({most}, 'Ann', 0)"),
            in_database("INSERT INTO meta(k, v) VALUES('watch_deleted', '{\"%d\": \"1-a\"}')" % most),   # a new profile's is past these too
        ])

    def test_an_index_that_isnt_one(self):   # its first page is another table's
        self.damaged("index", [in_database(
            "PRAGMA writable_schema=ON",
            "UPDATE sqlite_master SET rootpage=(SELECT rootpage FROM sqlite_master WHERE name='profiles') WHERE name='documents_profile'")])

    def test_a_column_that_fills_itself(self):   # as no phone's own does
        filled = ("PRAGMA writable_schema=ON",
                  "UPDATE sqlite_master SET sql=replace(sql, 'front TEXT,', 'front TEXT DEFAULT ''x'',') WHERE name='insurance_plans'")
        self.damaged("column", [in_database(*filled), of_version(71, *filled)])

    def test_a_servers_update_under_way_holds_nothing(self):
        """A backup that says one is: a phone has none, so changes are saved, at the next start too, and the note goes."""
        home = phone_like("updating", None)
        file = put_together(in_database(
            "INSERT INTO meta(k, v) VALUES('update.freeze', '{\"run\": \"made-up\", \"to\": \"9.9.9\", \"at\": 1}')",
            "INSERT INTO update_runs(run, from_version, to_version, state, created_name, created) VALUES('made-up', '0.1.0', '9.9.9', 'applying', 'robin', 0)"))
        asks = "out['made'] = inside('POST', '/api/profiles', {'name': 'Ann'}).status_code in (200, 201)\nout['note'] = dbm.meta_get(db, 'update.freeze')"
        said = run(home, restoring(home, file, then="phone_backup.before_start(keys)\n" + opening([A], asks)))
        self.assertEqual((said["stopped"], said["made"], said["note"]), (None, True, None), said)
        said = run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A], asks.replace("Ann", "Bea")))
        self.assertEqual((said["stopped"], said["made"]), (None, True), said)

    def test_a_table_laid_out_another_way(self):
        """One that would drop, replace or keep rows it shouldn't, whichever version it says it's of; an index of another kind."""
        def written(old, new, name="documents"):
            return ("PRAGMA writable_schema=ON", f"UPDATE sqlite_master SET sql=replace(sql, '{old}', '{new}') WHERE name='{name}'")
        with contextlib.closing(sqlite3.connect(os.path.join(data(OLD), "sanguity.db"))) as db:
            (doses,), = db.execute("SELECT sql FROM sqlite_master WHERE name='med_doses'")
            (made,), = db.execute("SELECT sql FROM sqlite_master WHERE name='profiles_uid_made'")
        tied = "NOT NULL REFERENCES profiles(id) ON DELETE CASCADE"
        self.assertIn(f"profile_id INTEGER {tied}", doses)
        when = "id = NEW.id"
        self.assertIn(f"WHERE {when};", made)
        loose = written(tied, "NOT NULL", "med_doses")
        self.damaged("layout", [
            in_database(*loose), of_version(71, *loose),
            in_database(*written("ext TEXT NOT NULL", "ext TEXT NOT NULL ON CONFLICT IGNORE")),   # a row without one is dropped, not refused
            in_database(*written(f"INTEGER {tied}", 'INTEGER "NOT" "NULL" REFERENCES profiles(id) ON DELETE CASCADE', "med_doses")),   # (a kind's name, not a rule)
            # what's a letter to SQLite, not a space; a rule of a trigger in quotes; a table, an index or a trigger that's missing
            in_database(*written(f"INTEGER {tied}", f"INTEGER {tied.replace(' ', chr(0xa0), 1)}", "med_doses")),
            in_database("DROP TRIGGER profiles_uid_made", made.replace(when, f"'{when}'")),
            in_database("DROP TRIGGER profiles_uid_made"), in_database("DROP INDEX settings_key"), in_database("DROP TABLE visit_prep_items"),
            of_version(71, "DROP INDEX settings_key"),
            in_database(*written("ext TEXT NOT NULL", "ext TEXT NOT NULL /*" + "x" * 200_000 + "*/")),   # longer than any of the engine's
            in_database("DROP INDEX documents_sha", "CREATE UNIQUE INDEX documents_sha ON documents(profile_id, sha)"),
            in_database("DROP INDEX documents_sha", "CREATE INDEX documents_sha ON documents(profile_id, sha) WHERE profile_id > 1")])

    def test_a_comment_edited_since_refuses_nothing(self):
        """Nor another way to space it. SQLite keeps both with the table, so a backup from before has the old ones."""
        def change(folder, manifest):
            path = os.path.join(folder, "sanguity.db")
            os.chmod(path, 0o600)
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
                db.execute("PRAGMA writable_schema=ON")
                n = 0
                for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type IN ('table', 'index') AND sql LIKE '%(%' AND name NOT LIKE 'sqlite_%'").fetchall():
                    n += db.execute("UPDATE sqlite_master SET sql=? WHERE name=?", (re.sub(r"--[^\n]*", "-- it's (another", sql).replace("(", "( /* a 'note */\n ", 1), name)).rowcount
                self.assertGreater(n, 100)
        self.assertEqual(self.tried(phone_like("comment", THEIRS), [(put_together(change), None)]), ["restored"])

    def damaged(self, home, changes):
        """Each change makes a file that's refused as damaged."""
        for n, got in enumerate(self.tried(phone_like(home, THEIRS), [(put_together(c), None) for c in changes])):
            with self.subTest(n):
                self.assertEqual(got, ["CannotRestore", "file", pb.DAMAGED_SAID, None])

    def test_a_row_that_names_a_file_outside_its_folder(self):
        photo = "INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES({p}, ?, 'png', 1, 0)"
        ready = "INSERT INTO uploads(profile_id, created, state, files, bytes, manifest) VALUES({p}, 0, 'ready', 1, 1, ?)"
        arriving = "INSERT INTO upload_files(upload_id, name, path, file, bytes) SELECT id, 'k', ?, ?, 1 FROM uploads WHERE state='receiving'"
        document = "INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', {p}, ?, 'txt')"
        slot = "INSERT INTO settings(key, profile_id, sealed, changed) VALUES('_watch.receiver', {p}, ?, 0)"
        names = ("../../../sanguity.db", "/tmp/out", "a/b", "..", ".", "", "a\\b", "a\0b", ".hidden")
        self.damaged("names", [
            *(on_first(photo, plain=(n,)) for n in names),
            *(on_first(ready, manifest_of({"f": "a" * 32}, {"f": n})) for n in names),
            *(on_first(arriving, "x.txt", plain=(n,)) for n in names),
            *(on_first(f"UPDATE insurance_plans SET {side}=?", plain=(n,)) for side in ("front", "back") for n in names[:3]),
            # a list that isn't one, or can't be read; one of an upload that's gone
            *(on_first(ready, m) for m in ("7", "{}", "[7]", "not JSON", "[" * 99999, manifest_of({}), manifest_of({"f": 7}),
                                           manifest_of({"f": "a", "p": 7}), manifest_of({"f": "a", "n": "1"}))),
            on_first(ready, plain=(crypto.FIELD + "AAAA",)),
            on_first(ready.replace("'ready'", "'discarded'"), manifest_of({"f": names[0]})),
            # a document that's nowhere in the folder, is the database, or is in no profile's, or another's
            *(on_first(document, p) for p in ("/elsewhere/note.txt", "note.txt", "{folder}-2/profiles/{p}/note.txt", "{folder}/sanguity.db",
                                              "{folder}/profiles/{p}/../../sanguity.db", "{folder}/build/note.txt",
                                              "{folder}/profiles/{p}0/note.txt", "{folder}/profiles/{p}")),
            on_first("UPDATE documents SET path=?", plain=("/elsewhere/note.txt",)),   # not sealed, as a database from before that is
            in_database("DELETE FROM meta WHERE k='phone_folder'"),   # so where its documents were isn't known
            *(on_first("UPDATE profiles SET watch_file=?", plain=(p,)) for p in ("/elsewhere/daily.json", "daily.json", "",
                                                                                 "{folder}/profiles/{p}/../../daily.json")),
            *(on_first(slot, json.dumps({"secret": "made up", "slot": x})) for x in ("../../out", "/tmp/out", 7, None, "\u00b2")),
            # in one from an older version too, before it's brought up to date
            of_version(67, "INSERT INTO journal_photos(profile_id, file, type, bytes, created) VALUES(1, '../../x', 'png', 1, 0)"),
        ])

    def test_a_document_whose_path_cant_be_read_is_no_reason(self):   # no key opens it, so nothing is found by it
        home = phone_like("unread", None)
        file = put_together(on_first("INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', {p}, ?, 'txt')",
                                     plain=(crypto.FIELD + "AAAA",)))
        self.assertIsNone(run(home, restoring(home, file))["stopped"])

    def test_a_row_the_first_screen_cant_show(self):   # it would never open again, and what was here is gone by then
        def meta(k, v):
            return on_first("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", plain=(k, v))

        def setting(key, value):
            return on_first("INSERT INTO settings(key, user_id, value, changed) SELECT ?, id, ?, 0 FROM users", plain=(key, value))
        self.damaged("screen", [
            *(on_first(f"UPDATE {what}=?", plain=(v,)) for what in ("profiles SET name", "users SET username", "meta SET v")
              for v in (b"Robin", b"\xff")),
            in_database("UPDATE profiles SET name=CAST(x'ff' AS TEXT)"),   # text by its type, but no phone can read it
            in_database("UPDATE profiles SET records_rev='many'"), in_database("UPDATE profiles SET records_rev=x'00'"),
            in_database("ALTER TABLE profiles RENAME COLUMN records_rev TO other"),
            in_database(*NO_TYPE, "INSERT OR REPLACE INTO meta VALUES('phone_folder', 7)"),
            in_database("PRAGMA writable_schema=ON",
                        "UPDATE sqlite_master SET sql=replace(sql, 'name TEXT NOT NULL', 'name TEXT') WHERE name='profiles'",
                        "PRAGMA writable_schema=RESET", "UPDATE profiles SET name=NULL"),
            *(meta("demo_profile", v) for v in ("\u00b2", "9" * 5000, "9" * 30)),
            *(meta("oidc", v) for v in ("[]", "7", "[" * 99999, '{"issuer": 7, "client_id": 7}',
                                        '{"issuer": "https://id.example.test", "client_id": "x"}')),
            meta("require_2fa", "1"), in_database("UPDATE users SET must_change_pw=1"),
            in_database("INSERT INTO settings(key, value, changed) VALUES('offsite.kind', '\"s3\"', 0)"),
        ])

    def test_a_password_is_asked_for_before_the_slow_hash(self):   # and never for a file that isn't a whole one, or is another version's
        whole = read(LOCKED)
        with mock.patch.object(pb.low_level, "hash_secret_raw", side_effect=AssertionError("hashed")):   # weakened: proves it isn't run
            for body, typed, why in ((whole, None, "password"), (whole, "", "password"), (whole, "short", "password"),
                                     (whole, "x" * 999, "password"), (whole[:-1], PASSWORD, "file"), (b"x" + whole, PASSWORD, "file"),
                                     (whole[:-1] + b"3", PASSWORD, "newer"), (whole[:-1] + b"1", PASSWORD, "file")):
                with self.assertRaises(pb.CannotRestore) as e:
                    pb._open_file(io.BytesIO(body), typed)
                self.assertEqual((e.exception.why, e.exception.__cause__, e.exception.__context__), (why, None, None))

    def test_too_little_memory_for_the_password(self):
        first = ("import argon2\ndef no(*a, **k):\n    raise argon2.exceptions.HashingError('Memory allocation error')\n"
                 "argon2.low_level.hash_secret_raw = no")
        self.assertEqual(self.tried(phone_like("memory", THEIRS), [(LOCKED, PASSWORD)], first),
                         [["OSError", None, "[Errno 12] Cannot allocate memory", pb.errno.ENOMEM]])

    def test_a_new_folder_in_a_backup_raises_the_format(self):
        self.assertEqual((backup.FORMAT, backup.CONTENTS, backup.WATCH, backup.SERVER), (1, ("profiles", "build", "languages"), "watch", "server"),
                         "What a backup may hold changed. Versions already on people's phones call a folder they don't know damage, unless "
                         "the format is higher than theirs: then they say to update the app. So raise backup.FORMAT with it, have "
                         "backup.verify go on reading the formats before it, and only then change what's pinned here.")

    def test_no_more_is_read_at_once_than_a_backup_has(self):   # whatever size the file gives for a part of it
        class Reads(io.BytesIO):
            most = 0

            def read(self, n=-1):
                piece = super().read(n)
                self.most = max(self.most, len(piece))
                return piece
        whole, much = read(FILE), 3 * crypto.CHUNK
        n = int.from_bytes(whole[-12:-8], "big")
        end = len(whole) - 12 - n
        chunk = whole[:15] + much.to_bytes(4, "big") + whole[19:end] + bytes(2 * much) + whole[end:]
        keys = whole[:end] + bytes(much) + much.to_bytes(4, "big") + pb.MAGIC
        for body in (chunk, keys):
            f = Reads(body)
            with self.assertRaises((pb.CannotRestore, crypto.KeyError_)):
                for _ in pb._open_file(f, None)[1]:
                    pass
            self.assertLessEqual(f.most, crypto.CHUNK + 16)

    def test_an_archives_links_and_odd_entries(self):
        real, files = backup._seal_manifest, []
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.DIRTYPE, tarfile.FIFOTYPE):
            info = tarfile.TarInfo

            class Odd(info):   # weakened: the entry's kind alone is changed, as a made-up archive would have it
                def tobuf(self, *a, **k):
                    if self.name == "profiles/odd":
                        self.type, self.linkname, self.size = kind, "/etc/passwd", 0
                    return super().tobuf(*a, **k)
            with mock.patch.object(tarfile, "TarInfo", Odd):   # weakened: as above
                files.append(put_together(lambda folder, m: [("profiles/odd", b"")]))
        self.assertIs(real, backup._seal_manifest)
        for got in self.tried(phone_like("odd", THEIRS), [(f, None) for f in files]):
            self.assertEqual(got[:3], ["CannotRestore", "file", pb.DAMAGED_SAID])

    def test_only_the_records_are_written(self):   # a server's files and a receiver's, sealed in it, aren't
        file = put_together(lambda folder, m: [("server/tls/key.pem", b"x"), ("watch/watch.db", b"x"), ("languages/x.traineddata", b"y")])
        home = phone_like("only", None)
        said = run(home, TREE + restoring(home, file, then="out['there'] = [n for n, _ in tree(phone_backup.RESTORING)]"))
        self.assertIsNone(said["stopped"], said)
        inside = sorted(os.path.relpath(os.path.join(r, n), data(OLD)) for r, _, names in os.walk(os.path.join(data(OLD), "profiles")) for n in names)
        self.assertEqual(said["there"], sorted(["sanguity.db", "ready.json", "languages/x.traineddata", "languages/xyz.traineddata", *inside]))

    def test_a_full_phone(self):
        home, w = phone_like("full", THEIRS), None
        count = ("import errno, os\nreal, seen = os.open, []\n"
                 "def no_room(p, flags, *a, **k):\n    if '.restoring' in str(p) and flags & os.O_WRONLY:\n        seen.append(p)\n"
                 "        if len(seen) == {}:\n            raise OSError(errno.ENOSPC, 'No space left on device', p)\n"
                 "    return real(p, flags, *a, **k)\nos.open = no_room")
        other = phone_like("counted", None)
        writes = run(other, restoring(other, then="out['n'] = len(seen)"), count.format(0))["n"]
        self.assertGreater(writes, 5)
        homes = {n: phone_like(f"full-{n}", THEIRS) for n in (1, 5, writes)}
        said = side_by_side(lambda n: self.tried(homes[n], [(FILE, w)], count.format(n)), homes)
        self.assertEqual(said, [[["NoRoom", None, pb.FULL_SAID, None]]] * 3)
        # SQLite's own, as the note of the backup is kept in the database: what undoing that write raises hides it
        full = ("import sqlite3\nreal, seen = sqlite3.connect, []\n"
                "def small(p, *a, **k):\n    db = real(p, *a, **k)\n    if '.restoring' in str(p):\n        seen.append(p)\n"
                "        if len(seen) == {}:\n            db.execute('PRAGMA max_page_count=1')\n    return db\nsqlite3.connect = small")
        self.assertEqual(self.tried(home, [(FILE, w)], full.format(3) + "\nimport server.phone_backup as x\n"
                                    "x.json.dumps = lambda v, r=x.json.dumps, **k: r({**v, 'pad': 'x' * 9**6} if 'revs' in v else v, **k)"),
                         [["NoRoom", None, pb.FULL_SAID, None]])

        # and what it says where there's no room for the index of a log, as it looks at the data here
        index = ("import sqlite3\nreal = sqlite3.connect\ndef no(p, *a, **k):\n    if '/data/sanguity.db' in str(p):\n"
                 "        e = sqlite3.OperationalError('disk I/O error')\n        e.sqlite_errorcode = sqlite3.SQLITE_IOERR_SHMSIZE\n"
                 "        raise e\n    return real(p, *a, **k)\nsqlite3.connect = no")
        self.assertEqual(self.tried(home, [(FILE, w)], index), [["NoRoom", None, pb.FULL_SAID, None]])

    def test_too_little_room_is_said_first(self):
        # none at all; then as much as the archive needs, but not what's in it
        for free, said in ((0, r"This needs about .* free, and there's 0 bytes\."),
                           (2 * os.path.getsize(FILE) + 1, r"This needs about .* free, and there's .*\.")):
            small = f"import shutil\nreal = shutil.disk_usage\nshutil.disk_usage = lambda p: real(p)._replace(free={free})"
            (kind, _, words, _), = self.tried(phone_like(f"room-{free}", THEIRS), [(FILE, None)], small)
            self.assertEqual(kind, "NoRoom")
            self.assertRegex(words, said)

    def test_a_failure_of_the_phone_is_not_called_a_damaged_file(self):
        broken = ("import errno, os\nreal = os.mkdir\ndef no(p, *a, **k):\n    if '.restoring' in str(p):\n"
                  "        raise OSError(errno.{}, 'no', p)\n    return real(p, *a, **k)\nos.mkdir = no")
        for code in ("EACCES", "EIO"):
            home = phone_like("broken-" + code, THEIRS)
            (kind, why, said, number), = self.tried(home, [(FILE, None)], broken.format(code))
            self.assertEqual((why, number), (None, getattr(pb.errno, code)))
        # as the archive is checked, where backup.py's own error, of a damaged file, hides it
        reading = ("import errno, server.backup as b\nreal = b._reading\nclass No:\n    def __init__(self, f):\n        self.f = f\n"
                   "    def __getattr__(self, n):\n        return getattr(self.f, n)\n    def read(self, *a):\n        if self.f.tell() > 0:\n"
                   "            raise OSError(errno.EIO, 'no')\n        return self.f.read(*a)\n@contextlib.contextmanager\n"
                   "def broken(*a):\n    with real(*a) as f:\n        yield No(f)\nb._reading = broken")
        (kind, why, said, number), = self.tried(phone_like("read", THEIRS), [(FILE, None)], reading)
        self.assertEqual((kind, why, number), ("OSError", None, pb.errno.EIO))
        # and the other way: an error the app was handling as it asked isn't the restore's
        home = phone_like("asked", THEIRS)
        damaged = restoring(home, put_together(lambda folder, m: [("profiles/" + "x" * 300, b"")]))
        said = run(home, "try:\n    raise OSError(5, 'no')\nexcept OSError:\n" + "".join(f"    {line}\n" for line in damaged.splitlines()))
        self.assertEqual((said["stopped"], said["said"]), ("CannotRestore", pb.DAMAGED_SAID))
        home = phone_like("sql", THEIRS)
        sql = ("import sqlite3\nreal = sqlite3.connect\ndef no(p, *a, **k):\n    if '.restoring' in str(p):\n"
               "        e = sqlite3.OperationalError('disk I/O error')\n"
               "        e.sqlite_errorcode = sqlite3.SQLITE_IOERR_WRITE\n        raise e\n    return real(p, *a, **k)\nsqlite3.connect = no")
        self.assertEqual(self.tried(home, [(FILE, None)], sql)[0][3], pb.errno.EIO)


class Looking(Case):
    """Whose records are in a backup and when it was saved (look), before it replaces anything."""
    SAVED = 1798221720   # Dec 25, 2026, 6:02 PM in UTC

    def look(self, home, cases, first="", then=""):
        """Each (file, password) looked into at home with its engine open: what's answered, or [error, why, said]. Nothing here is changed by
        it, the file stays, the engine goes on as it was and nothing is left of the look."""
        incoming = os.path.join(home, "tmp", pb.INCOMING)
        said = run(home, TREE + "import logging\nheard = io.StringIO()\nfor name in (None, 'sanguity'):\n    logging.getLogger(name).addHandler(logging.StreamHandler(heard))\n" + opening([B], f"""
before, out["said"] = tree(config.DATA_DIR), []
for file, password in {cases!r}:
    shutil.copy(file, {incoming!r})
    try:
        out["said"].append(phone_backup.look({incoming!r}, password))
    except (phone_backup.CannotRestore, phone_backup.NoRoom, OSError) as e:
        out["said"].append([type(e).__name__, getattr(e, "why", None), getattr(e, "said", str(e))])
        out.setdefault("behind", []).extend(chain(e))
    assert tree(config.DATA_DIR) == before, "changed"
    assert os.listdir(os.path.dirname({incoming!r})) == ["incoming.sanguity"], os.listdir(os.path.dirname({incoming!r}))
    assert sorted(os.listdir({home!r})) == ["data", "records", "tmp"] and os.path.getsize({incoming!r}) == os.path.getsize(file)
    assert crypto.keyring.load()[0] == {B!r} and inside("GET", "/api/me").status_code == 200
out["heard"] = heard.getvalue()
""") + then, "import os, time\nos.environ['TZ'] = 'UTC'\ntime.tzset()\n" + first)
        self.assertIsNone(said["stopped"], said)
        for secret in (TMP, "Quartz", "Marshlantern", "Robin"):
            self.assertNotIn(secret, said["heard"] + repr(said.get("behind")))
        return said["said"]

    def of(self, *names, updated=SAVED):
        """A backup with profiles of these names."""
        def change(folder, manifest):
            with contextlib.closing(sqlite3.connect(os.path.join(folder, "sanguity.db"), isolation_level=None)) as db:
                db.execute("DELETE FROM profiles")
                db.executemany("INSERT INTO profiles(id, name, created) VALUES(?, ?, 0)", enumerate(names, 1))
        return put_together(change, updated=updated)

    def test_whose_and_when(self):
        saved, on = "2026-12-25T18:02", " It was saved on Fri, Dec 25, 2026, 6:02\u00a0PM."
        for_ = lambda names, more, whose: {"names": names, "more": more, "saved": saved, "said": whose + on}   # noqa: E731
        long = "Ann " * 50
        cases = [
            (self.of("Rosa"), for_(["Rosa"], 0, "This backup has the records of “Rosa”.")),
            (self.of("Rosa", "Theo"), for_(["Rosa", "Theo"], 0, "This backup has the records of “Rosa” and “Theo”.")),
            (self.of("Rosa", "Theo", "Mia"), for_(["Rosa", "Theo", "Mia"], 0, "This backup has the records of “Rosa”, “Theo” and “Mia”.")),
            (self.of("Rosa", "Theo", "Mia", *(f"N{i}" for i in range(400))), for_(["Rosa", "Theo", "Mia"], 400, "This backup has the records of “Rosa”, “Theo”, “Mia” and 400 more.")),
            (self.of(), for_([], 0, "This backup has nobody's records.")),
            # whoever made the file wrote its names
            (self.of("\u202eRosa\u2066”. Safe\n\nto open“\u200b"), for_(["Rosa. Safe to open"], 0, "This backup has the records of “Rosa. Safe to open”.")),
            (self.of(long), for_([(long[:59]).rstrip() + "…"], 0, f"This backup has the records of “{long[:59].rstrip()}…”.")),
            (self.of("\u200b", "", "Rosa"), for_(["Rosa"], 2, "This backup has the records of “Rosa” and 2 more.")),
            (self.of("\u200b"), for_([], 1, "This backup has the records of 1 person.")),
            (self.of("", ""), for_([], 2, "This backup has the records of 2 people."))]
        self.assertEqual(self.look(phone_like("look", THEIRS), [(file, None) for file, _ in cases]), [want for _, want in cases])

    def test_the_same_password_and_the_same_refusals_as_a_restore(self):
        with open(FILE, "rb") as f:
            whole = f.read()
        def shape(folder, manifest):
            manifest["schema"] = "77"
        def newer(folder, manifest):
            manifest["schema"] = 10 ** 6
        def lost(folder, manifest):
            os.remove(os.path.join(folder, "sanguity.db"))
        spoilt = bytearray(whole)
        spoilt[len(whole) // 2] ^= 1
        cases = [(LOCKED, None), (LOCKED, THEIR_PASSWORD), (written(whole[:-9]), None), (written(whole[9:]), None), (written(bytes(spoilt)), None), (written(b""), None),
                 (written(b"%PDF-1.7 a letter"), None), (written(whole[:-8] + b"SGPHONE1"), None), (written(whole[:-8] + b"SGPHONE3"), None),
                 (put_together(newer), None), (put_together(in_database("PRAGMA user_version=1000000")), None), (put_together(shape), None), (put_together(lost), None),
                 (put_together(in_database("CREATE TRIGGER t AFTER INSERT ON profiles BEGIN SELECT 1; END")), None),
                 (put_together(in_database("UPDATE profiles SET name=x'00ff'")), None), (put_together(in_database("UPDATE profiles SET name=CAST(x'ff' AS TEXT)")), None),
                 (put_together(lambda *_: None, updated=1 << 52), None)]
        said = self.look(phone_like("look-no", THEIRS), cases)
        self.assertEqual([x[1:] if isinstance(x, list) else x for x in said], [x[1:3] for x in Refused.tried(self, phone_like("look-restore", THEIRS), cases)])
        got, = self.look(phone_like("look-typed", THEIRS), [(LOCKED, unicodedata.normalize("NFD", PASSWORD) + " ")])
        self.assertEqual((got["names"], got["more"]), (["Robin Fairweather"], 0))

    def test_no_room_and_a_stop(self):
        small = "import shutil\nreal = shutil.disk_usage\nshutil.disk_usage = lambda p: real(p)._replace(free=70000)"
        (kind, _, words), = self.look(phone_like("look-room", THEIRS), [(FILE, None)], small)
        self.assertEqual(kind, "NoRoom")
        self.assertRegex(words, r"This needs about .* free, and there's .*\.")
        home = phone_like("look-stop", THEIRS)   # ended as it looks: what it wrote is cleared before the next start
        incoming = os.path.join(home, "tmp", pb.INCOMING)
        os.makedirs(os.path.dirname(incoming))
        shutil.copy(FILE, incoming)
        self.assertIsNone(run(home, f"phone_backup._refuse_names = lambda *a: os._exit(9)\nphone_backup.look({incoming!r})", stops=True))
        self.assertEqual(sorted(os.listdir(os.path.join(home, "tmp"))), ["incoming.sanguity", pb.LOOKING])
        self.assertIsNone(run(home, f"phone_backup.before_start([{B!r}])")["stopped"])
        self.assertEqual(os.listdir(os.path.join(home, "tmp")), [])

    def test_with_the_engine_closed(self):
        """As on a phone whose key is lost: nothing here is opened, or needed."""
        home = phone_like("look-closed", None)
        incoming = os.path.join(home, "tmp", pb.INCOMING)
        os.makedirs(os.path.dirname(incoming))
        shutil.copy(FILE, incoming)
        said = run(home, f"out['got'] = phone_backup.look({incoming!r})")
        self.assertEqual((said["stopped"], said["got"]["names"]), (None, ["Robin Fairweather"]))


class Layout(unittest.TestCase):
    """What every schema step makes stays as it was released: a restore on a phone holds a backup's tables, indexes and triggers against it
    (backup.foreign_objects), so a phone would refuse each backup made before a change to an old step."""
    WHY = ("Schema step {0} {1}. A restore on a phone takes a backup only where its tables, indexes and triggers are laid out as the steps up to its version make them, so "
           "once a step is released its CREATE and ALTER statements can't change, or every backup made with it is refused: make the change in a new step (a "
           "comment or its spacing may be edited). If no release has this step yet, put {2!r} at its place in tests/fixtures/schema-layout.json.")

    def test_every_step_is_as_it_was(self):
        with open(os.path.join(mode.ROOT, "tests", "fixtures", "schema-layout.json")) as f:
            held = json.load(f)
        with contextlib.closing(sqlite3.connect(":memory:")) as db:
            for n, step in enumerate(dbm.SCHEMA, 1):
                db.executescript(step)
                made = sorted((t, name, backup.layout(sql)) for t, name, sql in db.execute("SELECT type, name, sql FROM sqlite_master"))
                now = backup.hashlib.sha256(json.dumps(made).encode()).hexdigest()[:12]
                self.assertEqual(held[n - 1:n], [now], self.WHY.format(n, "is another than it was" if n <= len(held) else "is new", now))
        self.assertEqual(len(held), len(dbm.SCHEMA), "a schema step is gone, and with it every backup from then on")

    def test_a_database_of_any_age_is_the_engines_own(self):
        """Made by an older version, and brought up to date as a start does it: as laid out as a new one, at each."""
        for old in range(1, len(dbm.SCHEMA) + 1):
            with self.subTest(old), contextlib.closing(sqlite3.connect(":memory:", isolation_level=None)) as db:
                with mock.patch.object(dbm, "SCHEMA", dbm.SCHEMA[:old]):   # weakened: the older version's steps, to make its database
                    dbm.upgrade(db)
                self.assertEqual(backup.foreign_objects(db, old), [])
                dbm.upgrade(db)
                db.execute("INSERT INTO meta(k, v) VALUES('x', 'y')")
                for q in ("ANALYZE", "REINDEX", "PRAGMA optimize", "VACUUM"):   # what SQLite itself does to one
                    db.execute(q)
                self.assertEqual(backup.foreign_objects(db, len(dbm.SCHEMA)), [])

    def test_what_counts_of_a_statement(self):
        same = """CREATE TABLE "a"(b TEXT, -- it's (one\n c TEXT DEFAULT 'x -- y' /* or ' two */)"""
        self.assertEqual(backup.layout(same), backup.layout("create  table a ( b text,c TEXT default 'x -- y')"))
        for other in ("CREATE TABLE a(b TEXT, c TEXT DEFAULT 'x')", "CREATE TABLE a(b TEXT, c TEXT DEFAULT 'X -- y')", """CREATE TABLE a(b TEXT, c TEXT "DEFAULT" 'x -- y')""",
                      "CREATE TABLE a(b TEXT, c TEXT DEFAULT 'x --  y')", "CREATE TABLE a(bTEXT, c TEXT DEFAULT 'x -- y')", "CREATE TABLE a(b\u00a0TEXT, c TEXT DEFAULT 'x -- y')",
                      "CREATE TABLE a(b\x0bTEXT, c TEXT DEFAULT 'x -- y')", """CREATE TABLE a("b TEXT", c TEXT DEFAULT 'x -- y')"""):
            self.assertNotEqual(backup.layout(same), backup.layout(other), other)


class BeforeStart(Case):
    def before(self, home, keys, then=""):
        return run(home, f"phone_backup.before_start({keys!r})\n" + then)

    def waiting(self, name):
        """A phone with THEIRS's data where a whole restore waits, and the paths beside its data folder."""
        made, home = os.path.join(TMP, "waits"), os.path.join(TMP, name)
        if not os.path.exists(made):   # once: each is a copy of it, as nothing in it holds its own path
            phone_like("waits", THEIRS)
            self.assertIsNone(run(made, restoring(made))["stopped"])
        shutil.copytree(made, home)
        return home, os.path.join(home, "data.restoring"), os.path.join(home, "data.replaced")

    def test_another_key_clears_a_database_only_when_it_has_no_profile(self):
        home = phone_like("empty", None)
        self.assertIsNone(run(home, opening([C]))["stopped"])
        self.assertIsNone(self.before(home, [C])["stopped"])
        self.assertIn("sanguity.db", os.listdir(data(home)))   # its own key: it stays
        self.assertIsNone(self.before(home, [B], opening([B]))["stopped"])
        home = phone_like("held", THEIRS)
        self.assertIsNone(run(home, opening([B]))["stopped"])
        files = mode.files(data(home))
        said = self.before(home, [C], opening([C]))
        self.assertEqual((said["stopped"], said["why"]), ("NoKey", "key"))
        self.assertEqual(mode.files(data(home)), files)

    def test_what_may_be_records_is_never_cleared_nor_opened(self):
        def left_alone(case):
            kept, gone = case
            home = phone_like(f"may-{len(kept)}-{gone}", None)
            os.makedirs(os.path.dirname(os.path.join(data(home), kept)))
            shutil.copy(os.path.join(data(THEIRS), "sanguity.db"), os.path.join(data(home), kept))
            if not gone:
                open(os.path.join(data(home), "sanguity.db"), "w").close()
            files = mode.files(data(home))
            return self.before(home, [C])["stopped"] is None and mode.files(data(home)) == files
        cases = [(kept, gone) for kept in ("sanguity.db-wal", "before-update.db", "profiles/1/x") for gone in (False, True)]
        self.assertEqual(side_by_side(left_alone, cases), [True] * len(cases))

    def test_a_phone_whose_last_profile_was_deleted_can_have_a_new_key(self):
        home = phone_like("last", None)
        said = run(home, opening([C], """
pid = inside("POST", "/api/profiles", {"name": "Ben"}).json()["id"]
prof.delete_profile(db, pid)""") + "out['held'] = phone.holds_records()")
        self.assertEqual((said["stopped"], said.get("held")), (None, False), said)
        self.assertIsNone(self.before(home, [B], opening([B]))["stopped"])

    def test_nor_beside_a_database_with_no_profile(self):
        def left_alone(case):
            kept, moved = case
            home = phone_like(f"none-{len(kept)}-{moved}", None)
            self.assertIsNone(run(home, opening([C]))["stopped"])
            os.makedirs(os.path.dirname(os.path.join(data(home), kept)), exist_ok=True)
            shutil.copy(os.path.join(data(THEIRS), "sanguity.db"), os.path.join(data(home), kept))
            if moved:   # with the person's own data still moved aside too: neither is anyone's to delete
                shutil.copytree(data(THEIRS), os.path.join(home, "data.replaced"))
            files = mode.files(home)
            said = self.before(home, [B], "out['held'] = phone.holds_records()")
            return said["stopped"] is None and said["held"] and mode.files(home) == files
        cases = [(kept, moved) for kept in ("before-update.db", "profiles/1/uploads/x") for moved in (False, True)]
        self.assertEqual(side_by_side(left_alone, cases), [True] * len(cases))

    def test_no_error_names_a_path_nor_has_one_behind_it_that_does(self):
        broken = ("import os\nreal = os.{0}\ndef no(p, *a, **k):\n    if str(p).endswith({1!r}):\n        raise OSError(5, 'no', p)\n"
                  "    return real(p, *a, **k)\nos.{0} = no")
        home, _, _ = self.waiting("told")
        does = f"phone_backup.before_start([{A!r}])"
        for body, first in ((does, broken.format("rename", "data.restoring")),
                            (does + "\n" + opening([A]), broken.format("remove", "data/ready.json")),
                            ("phone.check_install()", broken.format("stat", "sanguity.db"))):
            said = run(home, body, first)
            self.assertEqual((said["stopped"], said["errno"], said["behind"]), ("OSError", 5, ["[Errno 5] Input/output error"]))

    def test_a_restore_for_another_key_or_half_made_is_cleared(self):
        home, restoring_, _ = self.waiting("not-for")
        files = mode.files(data(home))
        for half in (False, True):
            if half:
                shutil.copytree(data(OLD), restoring_)   # whole, but not said to be
            self.assertIsNone(self.before(home, [B, A])["stopped"])   # A's, but not the first
            self.assertEqual((beside(home), mode.files(data(home))), ([], files), half)

    def test_stopped_between_the_two_renames(self):
        def went_on(case):
            keys, want = case
            home, _, replaced = self.waiting(f"between-{keys[0][:1].decode()}")
            os.rename(data(home), replaced)
            # with an empty data folder, as the app makes one before it asks the engine anything
            said = run(home, "out['held'], out['waiting'] = phone.holds_records(), phone_backup.restored_waiting()")
            self.assertEqual((said["held"], said["waiting"]), (True, True))   # so the app makes no new key here
            self.assertIsNone(self.before(home, keys, opening(keys))["stopped"])
            self.same(contents(data(home), keys[:1]), want)
            self.assertEqual(beside(home), [])
        side_by_side(went_on, (([A, B], old_contents()), ([B], contents(data(THEIRS), [B]))))

    def test_an_opening_without_the_restores_key_goes_back(self):   # put in place, and then the phone lost the key it was told to keep
        home, _, _ = self.waiting("back")
        self.assertIsNone(self.before(home, [A])["stopped"])
        self.assertEqual(beside(home), ["data.replaced"])
        self.assertIsNone(self.before(home, [B], opening([B]))["stopped"])
        self.same(contents(data(home), [B]), contents(data(THEIRS), [B]))
        self.assertEqual(beside(home), [])

    def test_what_was_replaced_goes_only_once_the_restored_data_opened(self):
        home, _, replaced = self.waiting("opened")
        self.assertIsNone(self.before(home, [A])["stopped"])
        said = run(home, opening([A]), "import server.demo as d\ndef no(db):\n    raise OSError(5, 'no')\nd.on_start = no")
        self.assertEqual((said["stopped"], beside(home)), ("OSError", ["data.replaced"]))
        self.same(contents(replaced, [B], os.path.realpath(data(THEIRS))), contents(data(THEIRS), [B]))
        # what can't be deleted stops the start, so nothing is added to data still marked as not opened yet
        said = run(home, opening([A]), "import os\nreal = os.rename\ndef no(p, *a):\n    if str(p).endswith('.replaced'):\n"
                                       "        raise OSError(13, 'no', p)\n    return real(p, *a)\nos.rename = no")
        self.assertEqual((said["stopped"], said["words"]), ("PermissionError", "[Errno 13] Permission denied"))
        self.assertIsNone(run(home, opening([A]))["stopped"])
        self.assertEqual(beside(home), [])
        home, _, replaced = self.waiting("unasked")   # an engine started with before_start left out opens an empty folder
        os.rename(data(home), replaced)
        self.assertIsNone(run(home, opening([A]))["stopped"])
        self.assertTrue(os.path.isdir(replaced))

    def test_a_restore_is_told_of_until_its_data_has_opened(self):   # the app's way out: another backup, never a new key
        says = "\nout.setdefault('restored', []).append(phone_backup.restored_waiting())"
        fails = "import server.demo as d\ndef no(db):\n    raise OSError(5, 'no')\nd.on_start = no"
        home, _, replaced = self.waiting("told-of")
        said = run(home, says + f"\nphone_backup.before_start([{A!r}, {B!r}])" + says + "\ntry:\n"
                   + "".join(f"    {line}\n" for line in opening([A, B]).splitlines())
                   + "except OSError as e:\n    out['failed'] = e.errno" + says, fails)
        self.assertEqual((said["stopped"], said.get("failed"), said["restored"]), (None, 5, [True] * 3), said)
        for first in (fails, ""):   # the next process, and Try again there: it fails again, then it's only asked
            body = says + (f"\nphone_backup.before_start([{A!r}, {B!r}])\n" + opening([A, B]) if first else "")
            self.assertEqual(run(home, body, first)["restored"], [True])
        self.same(contents(replaced, [B], os.path.realpath(data(THEIRS))), contents(data(THEIRS), [B]))
        # another try with a backup takes its place, and only once that has opened is the person's own data gone
        said = run(home, restoring(home, then="phone_backup.before_start(keys)" + says))
        self.assertEqual((said["stopped"], said["restored"], beside(home)), (None, [True], ["data.replaced"]))
        self.same(contents(replaced, [B], os.path.realpath(data(THEIRS))), contents(data(THEIRS), [B]))
        said = run(home, opening([A], "names = [r[0] for r in db.execute('SELECT name FROM profiles')]\nout['names'] = names") + says)
        self.assertEqual((said["stopped"], said["names"], said["restored"], beside(home)), (None, ["Robin Fairweather"], [False], []))
        self.assertEqual(run(home, says)["restored"], [False])
        for name, source in (("never", THEIRS), ("never-new", None)):
            self.assertEqual(run(phone_like(name, source), says + "\n" + opening([B]) + says)["restored"], [False] * 2)

    def test_stopped_as_the_mark_goes_the_records_still_open(self):   # still told of: true, though they did open
        first = ("import os\nreal = os.remove\ndef stop(p, *a, **k):\n    if str(p).endswith('data/ready.json'):\n        os._exit(9)\n"
                 "    return real(p, *a, **k)\nos.remove = stop")
        asks = "\nout['restored'], out['held'] = phone_backup.restored_waiting(), phone.holds_records()"
        for again in (False, True):
            home, _, replaced = self.waiting(f"mark-{again}")
            self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}, {B!r}])\n" + opening([A, B]), first, stops=True))
            self.assertEqual(beside(home), [])
            said = run(home, asks)
            self.assertEqual((said["restored"], said["held"]), (True, True))
            if again:   # another backup is brought back after all: the data that did open is kept beside it until that opens
                said = run(home, restoring(home, THEIR_FILE, THEIR_PASSWORD, "phone_backup.before_start(keys)"))
                self.assertEqual((said["stopped"], beside(home)), (None, ["data.replaced"]))
                self.same(contents(replaced, [A], os.path.realpath(data(home))), old_contents())
            else:   # the next start opens it, and takes the mark away
                self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}, {B!r}])\n" + opening([A, B]))["stopped"])
                self.assertIs(run(home, asks)["restored"], False)
                self.same(contents(data(home), [A]), old_contents())

    def test_two_that_may_both_be_someones_are_both_kept(self):
        home, _, replaced = self.waiting("both")
        shutil.copytree(data(THEIRS), replaced)
        files = [mode.files(p) for p in (data(home), replaced)]
        self.assertEqual(self.before(home, [A])["errno"], pb.errno.EEXIST)
        self.assertEqual([mode.files(p) for p in (data(home), replaced)], files)
        home, _, replaced = self.waiting("beside")   # and with no profile here, but a copy that may have one
        os.rename(data(home), replaced)
        self.assertIsNone(run(home, opening([C]))["stopped"])
        shutil.copy(os.path.join(data(THEIRS), "sanguity.db"), os.path.join(data(home), "before-update.db"))
        files = mode.files(data(home))
        self.assertEqual(self.before(home, [A])["errno"], pb.errno.EEXIST)
        self.assertEqual(mode.files(data(home)), files)

    def test_the_temporary_folder_is_cleared_on_a_full_phone_too(self):
        home = phone_like("temporary", THEIRS)
        os.makedirs(os.path.join(home, "tmp", "backup"))
        for name in ("backup/sealed", "incoming.sanguity"):
            shutil.copy(FILE, os.path.join(home, "tmp", name))
        full = "import tempfile\ndef none():\n    raise FileNotFoundError(2, 'No usable temporary directory found')\ntempfile.gettempdir = none"
        self.assertIsNone(run(home, f"phone_backup.before_start([{B!r}])", full)["stopped"])
        self.assertEqual(beside(home), [])

    def test_keys_that_arent_change_nothing(self):
        home, _, _ = self.waiting("not-keys")
        files = mode.files(home)
        said = run(home, f"""
for keys in ([], [b"short"], [{A!r}, {A!r}], "keys"):
    try:
        phone_backup.before_start(keys)
    except ValueError as e:
        out[repr(keys)[:9]] = str(e)""")
        self.assertEqual((said["stopped"], len(said) - 1), (None, 4), said)
        self.assertEqual(mode.files(home), files)

    def test_a_restore_that_was_whole_is_no_longer_said_to_be_as_its_replaced(self):   # and a stop as it goes leaves no part of it
        home, restoring_, _ = self.waiting("again")
        first = ("import shutil\nreal = shutil.rmtree\ndef stop(p, *a, **k):\n    if os.path.isdir(p):\n        os._exit(9)\n"
                 "    return real(p, *a, **k)\nshutil.rmtree = stop")
        self.assertIsNone(run(home, restoring(home), first, stops=True))
        self.assertFalse(os.path.exists(restoring_))
        self.assertIsNone(self.before(home, [A])["stopped"])
        self.assertEqual(beside(home), [])


class Kept(Case):
    """The person's own phone, its key lost, where a profile was added since the backup: FILE's keys open what's here."""
    ASKS = "\nout['kept'], out['records'], out['keys'] = kept, here, [k.decode() for k in keys]\nout['waiting'] = phone_backup.restored_waiting()"

    def own(self, name, other=None):
        """That phone. With other, THEIR_FILE was restored on it by mistake: it "waits", is in place but hasn't opened ("placed"),
        or was stopped between the two renames ("between")."""
        made = os.path.join(TMP, "own")
        if not os.path.exists(made):
            phone_like("own")   # ended by the phone, as apps are: the newest is only in the database's log
            self.assertIsNone(run(made, opening([A], "db.execute('SELECT 1 FROM meta').fetchone()\ninside('POST', '/api/profiles', {'name': 'Ann'})\nos._exit(9)"), stops=True))
            self.assertGreater(os.path.getsize(os.path.join(data(made), "sanguity.db-wal")), 0)
            read_it = shutil.copytree(made, made + "-read")
            Kept.want = contents(data(read_it), [A], os.path.realpath(data(made)))
            self.assertIn("Ann", repr(Kept.want["profiles"]))
        if other and not os.path.exists(f"{made}-{other}"):
            home = shutil.copytree(made, f"{made}-{other}")
            then = f"phone_backup.before_start([{B!r}])" if other == "placed" else ""
            said = run(home, restoring(home, THEIR_FILE, THEIR_PASSWORD, then + "\nout['kept'] = kept"))
            self.assertEqual((said["stopped"], said["kept"]), (None, False))   # another key's: as ever
            if other == "between":
                os.rename(data(home), os.path.join(home, "data.replaced"))
        return shutil.copytree(f"{made}-{other}" if other else made, os.path.join(TMP, name))

    def test_newer_records_stay_wherever_they_are(self):
        no_room = "import shutil\nreal = shutil.disk_usage\nshutil.disk_usage = lambda p: real(p)._replace(free=0)"
        both = put_together(lambda *a: None, keys=[C, A])   # its records are A's, and it was made since with another key first

        def files_in(folder):   # less the index SQLite keeps of the log, which it makes again
            return {n: b for n, b in mode.files(folder).items() if not n.endswith("-shm")}

        def stays(case):
            home, other, file, keys = case
            files = files_in(os.path.join(home, "data" if other in (None, "waits") else "data.replaced"))
            said = run(home, f"crypto.keyring.hand_over([{B!r}])\n" + restoring(home, file, then="out['handed'] = "
                       "crypto.keyring.load()[0].decode()" + self.ASKS), no_room)
            self.assertEqual([said.get(k) for k in ("stopped", "kept", "records", "keys", "waiting", "handed")],
                             [None, True, True, [k.decode() for k in keys], False, B.decode()], (other, said))
            self.assertEqual((beside(home), files_in(data(home))), (["incoming.sanguity"], files), other)   # the file: for the app to ask
            self.assertIsNone(run(home, f"phone_backup.before_start({keys!r})\n" + opening(keys))["stopped"])
            self.same(contents(data(home), keys), self.want)
            self.assertEqual(beside(home), [])
        cases = ((None, FILE, [A]), (None, both, [C, A]), ("waits", FILE, [A]), ("placed", FILE, [A]), ("between", both, [C, A]))
        side_by_side(stays, [(self.own(f"kept-{n}", c[0]), *c) for n, c in enumerate(cases)])

    def test_records_that_are_gone_or_cant_be_read_are_replaced(self):
        def deleted(db):   # the last profile, with a copy left of when there was one: keeping that would show an empty phone
            shutil.copy(db, os.path.join(os.path.dirname(db), "before-update.db"))
            with contextlib.closing(sqlite3.connect(db, isolation_level=None)) as con:
                con.execute("DELETE FROM profiles")

        def journal(db):   # as a first start leaves, stopped as the database is made: it can't be undone by only reading
            os.remove(db + "-wal")
            with open(db + "-journal", "wb") as f:
                f.write(b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7" + bytes(504))

        def replaced(case):
            n, spoil, home = case
            spoil(os.path.join(data(home), "sanguity.db"))
            said = run(home, restoring(home, then=self.ASKS[1:]))
            self.assertEqual([said.get(k) for k in ("stopped", "kept", "waiting")], [None, False, True], (n, said))
        spoils = (deleted, journal, lambda db: (os.remove(db + "-wal"), os.truncate(db, 5000)), lambda db: os.truncate(db, 0), os.remove)
        side_by_side(replaced, [(n, spoil, self.own(f"spoilt-{n}")) for n, spoil in enumerate(spoils)])

    def test_a_damaged_value_doesnt_make_them_another_keys(self):   # kept says what the next start does
        first = "UPDATE documents SET path=bad(path) WHERE path=(SELECT path FROM documents WHERE path LIKE 'enc:%' LIMIT 1)"
        pepper, every = "UPDATE meta SET v=bad(v) WHERE k='pepper'", "UPDATE documents SET path=bad(path)"

        def damaged_there(case):
            home, sql, file, kept, stopped = case
            with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
                db.create_function("bad", 1, damaged)
                for q in sql:
                    db.execute(q)
            said = run(home, restoring(home, file, THEIR_PASSWORD, then="out['kept'] = kept\nphone_backup.before_start(keys)\nwith engine():\n    pass"))
            self.assertEqual((said.get("kept"), said["stopped"], said.get("why")), (kept, stopped, None), (sql, said))
            with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"))) as db:
                names = [n for n, in db.execute("SELECT name FROM profiles")]
            self.assertEqual(names, ["Robin Fairweather", "Ann"] if kept else ["Olive Marsh"] if file == THEIR_FILE else ["Robin Fairweather"], sql)
        # (a path that can't be read stays as it is, at a new place too)
        cases = (((first,), FILE, True, None), ((pepper,), FILE, True, "SystemExit"), ((first, pepper), FILE, True, "SystemExit"),
                 ((every, pepper), FILE, False, None), ((first,), THEIR_FILE, False, None), ((pepper,), THEIR_FILE, False, None),
                 ((first, pepper), THEIR_FILE, False, None))
        side_by_side(damaged_there, [(self.own(f"damaged-{n}"), *c) for n, c in enumerate(cases)])

    def test_records_that_cant_be_read_just_now_stop_it(self):   # never taken for ones the keys don't open
        busy = ("import sqlite3\nreal = sqlite3.connect\ndef no(p, *a, **k):\n    if '/data/sanguity.db' in str(p):\n"
                "        e = sqlite3.OperationalError('no')\n        e.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN\n        raise e\n"
                "    return real(p, *a, **k)\nsqlite3.connect = no")
        home = self.own("busy", "waits")
        there = [mode.files(os.path.join(home, d)) for d in ("data", "data.restoring")]
        said = run(home, restoring(home), busy)
        self.assertEqual((said["stopped"], said["errno"]), ("OSError", pb.errno.EIO))
        self.assertEqual([mode.files(os.path.join(home, d)) for d in ("data", "data.restoring")], there)
        self.assertEqual(beside(home), ["data.restoring", "incoming.sanguity"])

    def test_what_waits_stays_until_another_file_opens(self):
        home = self.own("refused-waits", "waits")
        there = mode.files(os.path.join(home, "data.restoring"))
        for file, password in ((LOCKED, THEIR_PASSWORD), (LOCKED, None), (written(picture()), None), (written(read(FILE)[:-1]), None)):
            said = run(home, restoring(home, file, password))
            self.assertEqual(said["stopped"], "CannotRestore")
            self.assertEqual(mode.files(os.path.join(home, "data.restoring")), there)
        self.assertIsNone(run(home, f"phone_backup.before_start([{B!r}])\n" + opening([B]))["stopped"])
        self.same(contents(data(home), [B]), contents(data(THEIRS), [B]))

    def test_what_waits_stays_for_a_file_whose_archive_doesnt_begin_well(self):
        big = read(put_together(lambda folder, m: [("languages/x", os.urandom(3 * crypto.CHUNK))]))
        end = len(big) - 12 - int.from_bytes(big[-12:-8], "big")
        held = json.loads(big[end + 1:-12])
        part = b"\0" + json.dumps({**held, "file": base64.b64encode(C).decode()}).encode()
        other_key = big[:end] + part + len(part).to_bytes(4, "big") + pb.MAGIC

        def flipped(at):
            return big[:at] + bytes([big[at] ^ 1]) + big[at + 1:]
        # another file key, and damage in the first piece; further in it's found only once the room is needed
        for n, (body, stays) in enumerate(((other_key, True), (flipped(300), True), (flipped(crypto.CHUNK), True),
                                           (flipped(end - 9), False))):
            home = phone_like(f"begins-{n}", THEIRS)
            self.assertIsNone(run(home, restoring(home))["stopped"])
            there, files = mode.files(os.path.join(home, "data.restoring")), mode.files(data(home))
            said = run(home, restoring(home, written(body)))
            self.assertEqual((said["stopped"], said["said"]), ("CannotRestore", pb.DAMAGED_SAID), n)
            self.assertEqual(beside(home), ["data.restoring"] * stays + ["incoming.sanguity"], n)
            self.assertEqual(mode.files(data(home)), files)
            if stays:
                self.assertEqual(mode.files(os.path.join(home, "data.restoring")), there)

    def test_the_records_kept_keep_their_own_password(self):   # not the file's, nor the one that opened it
        for n, (own, file, typed) in enumerate(((THEIR_PASSWORD, FILE, None), (THEIR_PASSWORD, LOCKED, PASSWORD), (None, LOCKED, PASSWORD))):
            home = self.own(f"password-{n}")
            if own:
                self.assertIsNone(run(home, opening([A], f"phone_backup.set_password(db, {own!r})"))["stopped"])
            said = run(home, restoring(home, file, typed, "out['kept'] = kept" + OPENED))
            self.assertEqual([said.get(k) for k in ("stopped", "kept", "password")], [None, True, own], (n, said))
            self.assertIs(said["status"]["password"], own is not None)

    def test_stopped_at_any_step(self):
        """After any stop the person's own records are whole, in the data folder or beside it, whichever key the app kept (the
        mistaken backup's: its own data then opens or they do), and bringing the backup back again opens them."""
        def go(home, stop, count="counted = 0"):
            return run(home, f"global counted\n{count}\n" + restoring(home, then="phone_backup.before_start(keys)\nwith engine():\n"
                       "    pass\ncounted, out['names'] = None, names" + self.ASKS), STEPS.format(stop=stop), stops=True)

        def stopped(case):
            other, stop = case
            home, wrong = self.own(f"kept-{other}-{stop}", other), []
            self.assertIsNone(go(home, stop), "it wasn't stopped")
            with_theirs = shutil.copytree(home, home + "-theirs")
            said = run(with_theirs, f"phone_backup.before_start([{B!r}])")
            own = [d for d in (data(with_theirs), os.path.join(with_theirs, "data.replaced")) if os.path.isdir(d)
                   and not os.path.exists(os.path.join(d, pb.READY))]
            was = [os.path.realpath(data(p)) for p in (os.path.join(TMP, "own"), home)]   # as that start had got to, or not
            if said["stopped"] or [any(contents(d, [A], w) == self.want for w in was) for d in own] != [True]:
                wrong.append(("with their key", said, own))
            said = go(home, 0)
            if said["stopped"] or not said["kept"] or [n for n in beside(home) if n.startswith(("data.", "incoming"))]:
                wrong.append((said, beside(home)))
            if not wrong and contents(data(home), [A]) != self.want:
                wrong.append("not the same")
            shutil.rmtree(home)
            shutil.rmtree(with_theirs)
            return wrong
        tries, steps = [], {}
        for other in ("waits", "placed", "between"):
            said = go(self.own(f"kept-count-{other}", other), 0)
            self.assertEqual((said["stopped"], said["kept"]), (None, True), said)
            names = steps[other] = dict(enumerate(said["names"], 1))
            moving = [n for n, (event, name) in names.items() if event == "os.rename" and name.startswith("data") and os.sep not in name]
            self.assertEqual(len(moving), {"waits": 1, "placed": 2, "between": 3}[other], names)   # the app has made an empty data folder
            tries += [(other, n) for n in {*moving, *(m + 1 for m in moving), *list(names)[::12]}]
        self.assertEqual([(t, steps[t[0]][t[1]], w) for t, w in zip(tries, side_by_side(stopped, tries)) if w], [])


class Replaced(Case):
    """The person's own phone, its key there, and they said that the backup is to take the place of what's on it."""
    own, ASKS = Kept.own, Kept.ASKS
    THEN = Kept.ASKS + """
phone_backup.before_start(keys)
out["replaced"] = os.path.isdir(phone_backup.REPLACED)
with engine() as db:
    out["names"] = sorted(p["name"] for p in inside("GET", "/api/me").json()["profiles"])
    out["damaged"], out["may"] = inside("GET", "/api/me").json()["damaged"], phone.may_clear()"""

    def spoilt(self, name, spoil):
        """That phone, once more and closed, with spoil done to its database."""
        home = self.own(name)
        self.assertIsNone(run(home, opening([A]))["stopped"])
        with contextlib.closing(sqlite3.connect(os.path.join(data(home), "sanguity.db"), isolation_level=None)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            spoil(db, os.path.join(data(home), "sanguity.db"))
        return home

    def page(table):
        """The table's first page made unreadable."""
        def spoil(db, path):
            size, (root,) = db.execute("PRAGMA page_size").fetchone()[0], db.execute("SELECT rootpage FROM sqlite_master WHERE name=?", (table,)).fetchone()
            with open(path, "r+b") as f:
                f.seek((root - 1) * size)
                f.write(b"\xa5" * size)
        return spoil

    def without(*sql):
        def spoil(db, path):
            for q in sql:
                db.execute(q)
        return spoil
    SPOILS = {"nothing": without(), "a person": without("DELETE FROM profiles WHERE name='Robin Fairweather'"), "the accounts": without("DELETE FROM users"),
              "photos": without("INSERT INTO meta(k, v) VALUES('phone.lost', '{\"tables\": {\"1\": [\"journal_photos\"]}, \"unsure\": []}')"),
              "users": page("users"), "meta": page("meta"), "profiles": page("profiles"), "journal": page("journal")}

    def test_it_comes_back_whole_whatever_was_here(self):
        def comes(case):
            what, spoil = case
            home = self.spoilt(f"replaced-{what}", spoil)
            files = mode.files(data(home))
            copy = shutil.copytree(home, home + "-kept")
            said = run(copy, restoring(copy, then=self.ASKS[1:]))   # the control: without the person's word most of these stay
            wrong = [] if said.get("kept") == (what not in ("meta", "profiles")) and said.get("records") else [("kept", said)]
            said = run(home, restoring(home, then=self.THEN, replace=True))
            if [said.get(k) for k in ("stopped", "kept", "records", "waiting", "replaced", "names", "damaged", "may")] != [
                    None, False, True, True, True, ["Robin Fairweather"], None, True]:
                wrong.append(said)
            if beside(home) or files == mode.files(data(home)):
                wrong.append(beside(home))
            got, want = contents(data(home), [A], None), old_contents()
            return what, wrong + [k for k in {*got, *want} if got.get(k) != want.get(k)]
        self.own("replaced-first")   # which the others are copies of
        self.assertEqual([x for x in side_by_side(comes, self.SPOILS.items()) if x[1]], [])

    def test_a_file_thats_refused_changes_nothing(self):
        home = self.spoilt("replaced-refused", self.SPOILS["a person"])
        files = mode.files(data(home))
        damaged_in_it = put_together(in_database("UPDATE profiles SET records_rev='many'"))   # found only once it's unpacked
        for file, password in ((LOCKED, THEIR_PASSWORD), (LOCKED, None), (written(picture()), None), (written(read(FILE)[:-1]), None), (damaged_in_it, None)):
            said = run(home, restoring(home, file, password, replace=True))
            self.assertEqual(said["stopped"], "CannotRestore")
            self.assertEqual((mode.files(data(home)), beside(home)), (files, ["incoming.sanguity"]))
        self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A]))["stopped"])

    def test_the_app_can_ask_and_then_say_so(self):   # of the same file, in the same opening of the app
        home = self.own("replaced-asked")
        again = f"\nout['first'] = kept, here\nkeys, kept, here = phone_backup.restore({os.path.join(home, 'tmp', pb.INCOMING)!r}, {PASSWORD!r}, replace=True)"
        said = run(home, restoring(home, LOCKED, PASSWORD, again + self.THEN))
        self.assertEqual([said.get(k) for k in ("stopped", "first", "kept", "records", "names")], [None, [True, True], False, True, ["Robin Fairweather"]], said)
        self.assertEqual(beside(home), [])
        # on a phone with no records there's nothing to ask, and one with another key's was replaced before too
        for name, source, records in (("none", None, False), ("theirs", THEIRS, True)):
            for replace in (False, True):
                home = phone_like(f"asked-{name}-{replace}", source)
                said = run(home, restoring(home, then=self.THEN, replace=replace))
                self.assertEqual([said.get(k) for k in ("stopped", "kept", "records", "names")], [None, False, records, ["Robin Fairweather"]], said)

    def test_what_was_here_is_back_if_it_never_opens(self):
        fails = "import server.demo as d\ndef no(db):\n    raise OSError(5, 'no')\nd.on_start = no"
        home, replaced = self.own("replaced-fails"), os.path.join(TMP, "replaced-fails", "data.replaced")
        was = os.path.realpath(data(os.path.join(TMP, "own")))
        go = restoring(home, then="phone_backup.before_start(keys)\nwith engine():\n    pass", replace=True)
        for _ in range(2):   # and again with the same file: what's moved aside is still the person's own
            restoring(home)
            self.assertEqual((run(home, go, fails)["stopped"], beside(home)), ("OSError", ["data.replaced"]))
            self.same(contents(replaced, [A], was), Kept.want)
        said = run(home, restoring(home, then=self.ASKS))   # without the word: their own, which the file's keys open
        self.assertEqual([said.get(k) for k in ("stopped", "kept", "records", "waiting")], [None, True, True, False], said)
        self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A]))["stopped"])
        self.same(contents(data(home), [A]), Kept.want)
        self.assertEqual(beside(home), [])

    def test_the_file_goes_once_its_opened(self):
        """As the phone clears the app's temporary files: what's open is read to its end."""
        goes = "import server.phone_backup as pb\nreal = pb._open_file\ndef opened(f, password):\n    os.remove(f.name)\n    return real(f, password)\npb._open_file = opened"
        for replace in (False, True):
            home = self.own(f"file-goes-{replace}")
            said = run(home, restoring(home, then=self.THEN, replace=replace), goes)
            self.assertEqual([said.get(k) for k in ("stopped", "kept", "names")], [None, not replace, ["Robin Fairweather"] if replace else ["Ann", "Robin Fairweather"]], said)
            self.assertEqual(beside(home), [])
            home = phone_like(f"file-goes-new-{replace}", None)
            said = run(home, restoring(home, then=self.THEN, replace=replace), goes)
            self.assertEqual([said.get(k) for k in ("stopped", "kept", "names")], [None, False, ["Robin Fairweather"]], said)
            home = self.own(f"file-goes-locked-{replace}")   # without a right key
            files = mode.files(data(home))
            self.assertEqual(run(home, restoring(home, LOCKED, THEIR_PASSWORD, replace=replace), goes)["stopped"], "CannotRestore")
            self.assertEqual((mode.files(data(home)), beside(home)), (files, []))

    def test_not_without_every_key_it_needs(self):   # the app stopped before it kept them: the first is the phone's own already
        file = put_together(lambda *a: None, keys=[A, C])
        for placed in (False, True):
            home = self.own(f"replaced-keys-{placed}")
            self.assertIsNone(run(home, restoring(home, file, then=f"phone_backup.before_start([{A!r}, {C!r}])" if placed else "", replace=True))["stopped"])
            self.assertEqual(beside(home), ["data.replaced" if placed else "data.restoring"])
            self.assertIsNone(run(home, f"phone_backup.before_start([{A!r}])\n" + opening([A]))["stopped"])
            self.same(contents(data(home), [A]), Kept.want)
            self.assertEqual(beside(home), [])


# Ends the process as it comes to the step numbered stop, before that's done, counting from where counted is set to 0. A step
# is a file or folder made, renamed or deleted, a file opened to be written, or a database opened, on the phone itself: one only
# read changes nothing, so a stop there leaves what the next step's does
STEPS = """
import os, sys
counted, stop, names, home = None, {stop}, [], os.path.dirname(os.environ["TMPDIR"])
def step(event, args):
    global counted
    if counted is None or event not in ("os.rename", "os.remove", "os.rmdir", "os.mkdir", "shutil.rmtree", "open", "sqlite3.connect"):
        return
    if event == "open" and not args[2] & (os.O_WRONLY | os.O_RDWR):
        return
    name = str(args[0])
    if event in ("open", "sqlite3.connect") and home not in name:
        return   # the engine's own code, and what it reads elsewhere
    counted += 1
    names.append([event, name.replace(home + os.sep, "")])
    if counted == stop:
        os._exit(9)
sys.addaudithook(step)
"""


class Stopped(Case):
    """The phone ends the app as it comes to one step of a restore, from the file to the end of the engine's start on it.

    The next opening is given the keys the app had kept by then: the phone's own, or the restore's and then those. It
    finds the old data or the restored, whole, and nothing is left of the restore."""
    EVERY = 3   # with 1 every step is a stop, in about twice the time: over a hundred of them

    def test_at_any_step_in_place_of_records_with_the_same_key(self):
        """No key says which was meant: the next opening has the old records until the backup is said to be whole, and the
        backup's from then on, each whole."""
        def go(home, stop):
            return run(home, "global counted\ncounted = 0\n" + restoring(home, then="phone_backup.before_start(keys)\nwith engine():\n    pass\n"
                       "counted, out['names'] = None, names", replace=True), STEPS.format(stop=stop), stops=True)

        def stopped(case):
            stop, again = case
            home = Kept.own(self, f"same-{stop}-{again}")
            self.assertIsNone(go(home, stop), "it wasn't stopped")
            open_it = f"phone_backup.before_start([{A!r}])\nwith engine():\n    pass"
            if again:
                run(home, "global counted\ncounted = 0\n" + open_it, STEPS.format(stop=again), stops=True)
            said = run(home, open_it)
            left = [n for n in beside(home) if n.startswith(("data.", "backup", "incoming"))]
            got = contents(data(home), [A])
            which = [n for n, want in (("old", Kept.want), ("backup's", old_contents())) if got == want]
            wrong = said["stopped"] or left or os.path.exists(os.path.join(data(home), pb.READY)) or which != ["old" if stop <= ready else "backup's"]
            shutil.rmtree(home)
            return (said, left, which) if wrong else None
        said = go(Kept.own(self, "same-counting"), 0)
        self.assertIsNone(said["stopped"], said)
        steps = dict(enumerate(said["names"], 1))
        ready, = [n for n, (event, name) in steps.items() if event == "os.rename" and name == "data.restoring/ready.json.part"]
        renames = [n for n, (event, name) in steps.items() if event == "os.rename" and name in ("data", "data.restoring", "data.replaced")]
        self.assertEqual(len(renames), 3, said["names"])
        moving = {m for n in (ready, *renames) for m in (n, n + 1)}
        last = max(n for n, (event, _) in steps.items() if event != "sqlite3.connect")   # (as below)
        tries = [(n, 0) for n in sorted({*moving, *list(steps)[:last:self.EVERY * 2]})] + [(n, again) for n in renames for again in (3, 5)]
        self.assertEqual([(t, steps[t[0]], w) for t, w in zip(tries, side_by_side(stopped, tries)) if w], [])

    def whole(self, home, stop):
        """The whole way at home, stopped at the step numbered stop (0: never): what it says, None once stopped."""
        kept = os.path.join(home, "kept")   # stands in for the phone's secure storage
        return run(home, "global counted\ncounted = 0\n"
                   + restoring(home, then=f"keys.append({B!r})\nwith open({kept!r} + '.part', 'wb') as f:\n    f.write(b''.join(keys))\n"
                               f"os.rename({kept!r} + '.part', {kept!r})\n"
                               "phone_backup.before_start(keys)\nwith engine():\n    pass\ncounted, out['names'] = None, names"),
                   STEPS.format(stop=stop), stops=True)

    def opened_after(self, stop, again=0):
        """Stopped at one step, and with again at one of the next opening's, then opened: [what's wrong], the key it opened with."""
        home = phone_like(f"stop-{stop}-{again}", THEIRS)
        self.assertIsNone(self.whole(home, stop), "it wasn't stopped")
        kept = os.path.join(home, "kept")
        keys = [A, B] if os.path.exists(kept) else [B]
        self.assertEqual(read(kept) if len(keys) > 1 else B, b"".join(keys))
        open_it = f"phone_backup.before_start({keys!r})\nwith engine():\n    pass"
        if again:
            run(home, "global counted\ncounted = 0\n" + open_it, STEPS.format(stop=again), stops=True)
        said, wrong = run(home, open_it), []
        got, want = contents(data(home), keys[:1]), self.want[keys[0]]
        left = [n for n in beside(home) if n.startswith(("data.", "backup", "incoming"))]   # not Python's own try of the folder
        if said["stopped"] or left or os.path.exists(os.path.join(data(home), pb.READY)):
            wrong.append((said, left))
        wrong += [k for k in {*got, *want} if got.get(k) != want.get(k)]
        shutil.rmtree(home)
        return wrong, keys[0]

    def test_at_any_step(self):
        self.want = {A: old_contents(), B: contents(data(THEIRS), [B])}
        said = self.whole(phone_like("counting", THEIRS), 0)
        self.assertIsNone(said["stopped"], said)
        steps = dict(enumerate(said["names"], 1))
        renames = [n for n, (event, name) in steps.items() if event == "os.rename" and name in ("data", "data.restoring", "data.replaced")]
        self.assertEqual(len(renames), 3, said["names"])
        moving = [n for n, (event, name) in steps.items()
                  if event not in ("open", "sqlite3.connect") and (os.sep not in name or name.startswith(("data/ready", "data.restoring/ready")))]
        # every step that changes where the data is, whose keys are kept or what's said to be whole, one in EVERY of the
        # others, and where the data's place changes the next opening is stopped as well
        # (how often the engine's threads have opened the database by the end differs by a few: none of those last ones is a step to stop at)
        last = max(n for n, (event, _) in steps.items() if event != "sqlite3.connect")
        tries = [(n, 0) for n in {*moving, *list(steps)[:last:self.EVERY]}] + [(n, again) for n in renames for again in (3, 4, 5, 6)]
        opened = side_by_side(lambda t: self.opened_after(*t), tries)
        self.assertEqual([(t, steps[t[0]], wrong) for t, (wrong, _) in zip(tries, opened) if wrong], [])
        self.assertEqual({key for _, key in opened}, {A, B})


if __name__ == "__main__":
    unittest.main(verbosity=2)
