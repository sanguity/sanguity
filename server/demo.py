"""The fictional demo as a profile of its own, added on request (#1101).

A fresh install starts empty: the first account's own profile has no records, so the getting-started guide opens.
To look around first, setup (its "Add a demo profile" box) or Settings → Install → General → Demo profile adds one:
a separate profile named "Demo (fictional)", owned by whoever asked, its records the demo generator's
(demo/generate.py: a made-up person, providers, values and documents) loaded as one import, with the demo's watch
and scale summary kept as that import's own (watch_store.save_import). Everything it writes is in the profile's own
folder, sealed like the rest; the meta row "demo_profile" names it. Remove demo deletes that profile, and only it,
as Delete profile does (profiles.delete_profile): its records, documents, settings and folder. There is one at a time.

The demo fills every page (#1176): besides its records, its data.json holds every part an export brings of the
profile's own, in an export's shapes: a schedule and four weeks of logged doses for its current medications (#1286),
a journal with two photos (journal/photos/), an own medication, plan years and bills, a family entry, an insurance
plan with its card photos (insurance/), follow-ups and records requests. own_parts() puts them all back as the
profile's own, as loading an export does (export.restore), and stores the profile's own settings the generator
writes in demo-profile.json (About this person, the emergency card, a key document mark, a symptom group). The setup
build that is the demo (profiles.sync_build, docker/setup.py) keeps only the schedule and the doses, renewed on each
start, and none of those settings.

Before #1101 the Docker setup loaded the demo as the setup build when there was no sources.json, so the first
account's profile was the demo; an install whose build is still the demo keeps it (docker/setup.py).
"""
import os, re, secrets, shutil, subprocess, sys, threading

from . import crypto, db as dbm, export, profiles as prof, records, settings, watch_store

NAME = "Demo (fictional)"
META = "demo_profile"
GENERATOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo", "generate.py")
DEMO_BY = "demo"   # who the demo's doses and schedule lines say logged them (demo/generate.py's DOSE_BY)
PROFILE_FILE = "demo-profile.json"   # the demo profile's own settings, beside data.json (settings.json is the setup build's)
PHOTO_NAME = re.compile(r"(?:journal/photos/\d+|insurance/\d+-(?:front|back))\.png")   # the photos the generator writes
_lock = threading.Lock()   # one Add at a time, so two clicks make one demo


class DemoError(Exception):
    pass


def available():
    """Whether this install has the demo generator (every image and checkout does)."""
    return os.path.isfile(GENERATOR)


def profile_id(db):
    """The demo profile's id, or None (none added, or deleted since as any profile can be)."""
    v = dbm.meta_get(db, META)
    if v and v.isdigit() and db.execute("SELECT 1 FROM profiles WHERE id=?", (int(v),)).fetchone():
        return int(v)
    return None


def _generate(out):
    """The demo, written by its generator into out (data.json, settings.json, files/), its watch summary into
    out/watch/daily.json; each file sealed with the app's key, as the profile's folder keeps them."""
    r = subprocess.run([sys.executable, "-I", GENERATOR, out, "--watch", os.path.join(out, "watch")],
                       capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise DemoError("The demo couldn't be made: " + (r.stderr.strip().splitlines() or ["its generator failed"])[-1])
    for root, dirs, files in os.walk(out):
        for n in files:
            p = os.path.join(root, n)
            with open(p, "rb") as f:
                body = f.read()
            if crypto.needs_resealing(body[:8]):
                crypto.write_file(p, body)


def _photo_reader(folder):
    """export.restore's photo(file) for a demo folder: the bytes of a photo data.json names, unsealed, or None. Only
    a name the generator writes (PHOTO_NAME), and only a file whose real path is in folder: no absolute path, no
    "..", no symlink out of it."""
    root = os.path.realpath(folder) if folder else None

    def read(name):
        if root is None or not isinstance(name, str) or not PHOTO_NAME.fullmatch(name):
            return None
        path = os.path.realpath(os.path.join(root, name))
        if os.path.commonpath([root, path]) != root or path == root or not os.path.isfile(path):
            return None
        return crypto.read_file(path)
    return read


def own_parts(db, pid, data, renew=False, folder=None):
    """What the demo has of the profile's own (its data.json's parts besides the records, and its demo-profile.json)
    put back into profile pid as an export's are (export.restore): the profile's own, so undoing the import leaves
    them. Call inside the transaction that loads the records.

    Without renew (a new demo profile, or demo mode's reset after clearing it): every part data.json brings, the whole
    of it passed on, so a part export.PARTS gains later needs nothing here; the photos it names read from folder (the
    generator's output, sealed), any written removed again if the transaction fails (export.photo_files); then each
    setting of folder's demo-profile.json stored as the profile's own. Only into a profile with no dose or schedule
    line yet: a demo added once.

    renew (#1286): the setup build that is the demo, which the Docker setup regenerates on each start with its last day
    today (docker/setup.py), so its records' dates move forward. It keeps only the schedule lines and the logged doses
    ("reminders" and "doses"): those the demo wrote before (by DEMO_BY, put back here, so no account made them, and
    changed by nobody since) are taken out first and this build's put in, so the four weeks of doses keep ending
    yesterday. Whatever a person logged or changed stays; a medication with a schedule line of theirs left gets no demo
    line beside it."""
    if not renew:
        if db.execute("""SELECT 1 FROM med_doses WHERE profile_id=? UNION ALL SELECT 1 FROM med_reminders WHERE
                         profile_id=? LIMIT 1""", (pid, pid)).fetchone():
            return
        with export.photo_files(pid) as written:
            export.restore(db, pid, data, _photo_reader(folder), written)
            path = os.path.join(folder, PROFILE_FILE) if folder else None
            if path and os.path.isfile(path):
                for key, value in settings.from_file(settings.read_file(path), where=PROFILE_FILE).items():
                    settings.put(db, key, value, "profile", pid)
        return
    if not (data.get("reminders") or data.get("doses")):
        return
    part = {k: data.get(k) or [] for k in ("events", "reminders", "doses")}
    for table in ("med_doses", "med_reminders"):
        db.execute(f"""DELETE FROM {table} WHERE profile_id=? AND created_by IS NULL AND created_name=? AND
                       changed IS NULL""", (pid, DEMO_BY))
    kept = {(export._dec(r[0]) or {}).get("med") for r in
            db.execute("SELECT body FROM med_reminders WHERE profile_id=?", (pid,))}
    part["reminders"] = [x for x in part["reminders"] if not (isinstance(x, dict) and x.get("med") in kept)]
    export.restore(db, pid, part, lambda name: None, [])


def add(db, owner_id):
    """Add the demo profile, owned by owner_id; returns its id (the one there already, if there is one)."""
    if not available():
        raise DemoError("This install has no demo generator (demo/generate.py).")
    with _lock:
        if (pid := profile_id(db)) is not None:
            return pid
        pid = prof.create_profile(db, NAME, owner_id=owner_id)
        base = prof.imported_dir(pid)
        os.makedirs(base, mode=0o700, exist_ok=True)
        new = os.path.join(base, prof.UNPACKING + secrets.token_hex(4))
        try:
            _generate(new)
            watch_file = os.path.join(new, "watch", "daily.json")
            summary = prof.read_json(watch_file) if os.path.isfile(watch_file) else None
            shutil.rmtree(os.path.join(new, "watch"), ignore_errors=True)

            def then(db, data, folder):   # the watch summary, as the import's own (undoing the import takes it too); the profile's own parts
                if summary:
                    watch_store.save_import(db, pid, summary, import_id=records.imports(db, pid)[-1])
                own_parts(db, pid, data, folder=folder)
            prof.import_dataset(db, pid, new, then=then, unpacked=True)
            dbm.meta_set(db, META, str(pid))
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            prof.delete_profile(db, pid)   # nothing half-made is left: it's this new profile's, and only its
            raise
        return pid


def remove(db, expected=None):
    """Remove the demo profile whole (profiles.delete_profile), never any other. Returns what delete_profile
    returns, or None when there's no demo profile (or, given expected, the one its caller checked isn't it any more)."""
    with _lock:
        pid = profile_id(db)
        if pid is None:
            dbm.meta_set(db, META, None)
            return None
        if expected is not None and pid != expected:
            return None
        gone = prof.delete_profile(db, pid)
        dbm.meta_set(db, META, None)
        return {**gone, "id": pid}
