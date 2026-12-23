#!/usr/bin/env python3
"""Another folder under the same records (server/phone.py follow_folder): the phone app's data folder has another path on
a new phone, and after each update on an iPhone.

- Moved: every document opens there and none of its files is taken for nobody's, whatever was moved; what lies outside
  the folder stays as it is. No other value in the database holds the old path.

Each phone here is a folder with data/ and tmp/, as the app's own, and each opening a process of its own.

Fictional data only.

  python3 tests/test_phone_restore.py
"""
import contextlib, inspect, json, os, re, shutil, sqlite3, subprocess, sys, tempfile, unittest

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
from test_phone_backup import picture

from server import crypto   # noqa: E402

A, B = b"a" * 32, b"b" * 32   # made-up keys
TMP = tempfile.mkdtemp(prefix="sanguity-phone-restore-")
FIXTURE = os.path.join(mode.ROOT, "tests", "fixtures", "importers", "sanguity", "export")
FIRST = os.path.join(TMP, "first")   # where the first phone was filled: no longer there, so nothing is found by its old path
OLD = os.path.join(TMP, "old")   # that phone since, closed: copied, never used itself
SCRIPT = """import asyncio, contextlib, io, json, os, shutil, sqlite3, sys
sys.path.insert(0, {root!r})
from server import config, crypto, db as dbm, doc_add, main, offsite, phone, phone_backup, profiles as prof, route_policy as rp, uploads, watch_store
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
def go():
{body}
try:
    go()
except BaseException as e:
    out.update(stopped=type(e).__name__, why=getattr(e, "why", None), said=getattr(e, "said", None), words=str(e),
               errno=getattr(e, "errno", None))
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
    doc = db.execute("SELECT profile_id, ext, import_id FROM documents LIMIT 1").fetchone()
    db.execute("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES('elsewhere', ?, ?, ?, ?)",
               (doc[0], crypto.enc("/elsewhere/data/note.txt"), doc[1], doc[2]))
    db.execute("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES('beside', ?, ?, ?, ?)",
               (doc[0], crypto.enc(os.path.realpath(config.DATA_DIR) + "-2/note.txt"), doc[1], doc[2]))
    made = phone_backup.make_phrase(db)
    phone_backup.confirm_phrase(db, *(made["words"][n - 1] for n in made["positions"]))
    out["words"] = made["words"]
    out["name"] = phone_backup.make(db)["name"]
""" + "".join(f"    {line}\n" for line in DOCUMENTS.strip().splitlines())
def setUpModule():
    global WORDS, FILE, OPEN
    said = run(FIRST, FILL)
    assert said["stopped"] is None, said
    os.rename(FIRST, OLD)
    WORDS, OPEN, FILE = said["words"], {k: said[k] for k in ("documents", "watch")}, os.path.join(TMP, "backup.sanguity")
    assert sorted(OPEN["documents"].values(), key=lambda n: n or 0)[-2] and OPEN["watch"] == [True], OPEN   # two in the folder
    os.rename(os.path.join(OLD, "tmp", "backup", said["name"]), FILE)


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
    out["meta"] = [r for r in out["meta"] if r[0] not in ("offsite.uid", "offsite.recovery", "phone.backup")]
    for top in ("profiles", "build", "languages"):
        for root, _, names in os.walk(os.path.join(folder, top)):
            for n in names:
                p = os.path.join(root, n)
                out[os.path.relpath(p, folder)] = b"".join(crypto.iter_file(p, keys=ids))
    return out


def old_contents():
    return contents(data(OLD), [A], data(FIRST))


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
        self.assertEqual({k: len([r for r in v if old in repr(r)]) for k, v in held.items()}, {"documents": 1})   # "beside", outside it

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
            for value in (None, "not a list", '[7]', '["relative"]', '["/"]'):
                db.execute("DELETE FROM meta WHERE k='phone_folder'")
                if value:
                    db.execute("INSERT INTO meta(k, v) VALUES('phone_folder', ?)", (value,))
                paths = db.execute("SELECT id, path FROM documents ORDER BY id").fetchall()
                # weakened: only this step, since a whole start would sweep the files no document is found in
                said = run(home, f"crypto.keyring.hand_over([{A!r}])\nwith contextlib.closing(dbm.connect()) as db:\n    phone.follow_folder(db)")
                self.assertIsNone(said["stopped"], (value, said))
                self.assertEqual(db.execute("SELECT id, path FROM documents ORDER BY id").fetchall(), paths)
                self.assertEqual(json.loads(db.execute("SELECT v FROM meta WHERE k='phone_folder'").fetchone()[0]), [os.path.realpath(data(home))])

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
