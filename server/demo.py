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

Demo mode (#1176, SANGUITY_DEMO=1) is an install that holds nothing but the demo. It starts only on such an install
(check_install, the lifespan's first step); on its first start it makes two built-in accounts, the visitor "demo" (a
viewer of the demo profile) and the owner "demo-owner" (disabled, the demo profile's owner), named by the meta rows
"demo_visitor" and "demo_owner" (their ids), so a person's own account named the same is never taken for one. They are
made in idempotent steps, not one transaction, as add can't run inside one: the accounts and their meta, then the demo
profile (add), then the visitor's membership; each start makes only what's missing, and a start cut short leaves only
the fictional built-ins, which the check accepts. It also starts only where the app serves its own pages
(check_serving), and only where FORWARDED_ALLOW_IPS names the proxy's addresses, never every address (check_proxies):
with *, any client could claim any address in X-Forwarded-For and the per-address limits (demo_limits) would count
nothing.

Demo mode's demo is made again each day with its records ending today (reset, #1176): the demo profile emptied of
its own (profiles.clear_profile: every table its deletion would empty, but its memberships, its imports and what an
import owns, which the import replaces itself, so document ids and the visitor's access stay) and loaded again, all
in one transaction, so a reader sees yesterday's demo or today's, never a mix, and a reset that fails leaves
yesterday's whole. Meta demo_built holds the day it ends on. It runs from a thread at 00:05, and at the first check
after a start on a later day (server/demo_reset.py), and by hand with python -m server.manage demo reset; only in
demo mode, where the demo profile is nobody's own.
"""
import ipaddress, logging, os, re, secrets, shutil, subprocess, sys, threading

from . import accounts, clock, config, crypto, db as dbm, doccat, export, profiles as prof, records, settings, watch_store, whats_new

NAME = "Demo (fictional)"
META = "demo_profile"
GENERATOR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "demo", "generate.py")
DEMO_BY = "demo"   # who the demo's doses and schedule lines say logged them (demo/generate.py's DOSE_BY)
PROFILE_FILE = "demo-profile.json"   # the demo profile's own settings, beside data.json (settings.json is the setup build's)
PHOTO_NAME = re.compile(r"(?:journal/photos/\d+|insurance/\d+-(?:front|back))\.png")   # the photos the generator writes
_lock = threading.Lock()   # one Add at a time, so two clicks make one demo
log = logging.getLogger("sanguity")

VISITOR, OWNER = "demo", "demo-owner"   # the built-ins' usernames (#1176)
VISITOR_META, OWNER_META = "demo_visitor", "demo_owner"   # the meta rows naming them, by account id
NOT_DEMO_ONLY_SAID = "Demo mode runs only on an install with no records of its own. Start it on an empty data folder."
PAGES_SAID = ("Demo mode needs the app to serve its own pages: set SANGUITY_SERVE_STATIC=1 or turn on built-in HTTPS, "
              "and publish the app's port, not nginx's.")
PROXIES_SAID = ("Demo mode needs FORWARDED_ALLOW_IPS to name your proxy's own address, never * or a network of every "
                "client: with those, anyone can claim any address in X-Forwarded-For, and the per-address limits would "
                "count nothing. Set FORWARDED_ALLOW_IPS to the proxy's address in the environment (SANGUITY_DEPLOYMENT, as "
                "compose.release.yaml sets it, makes * the default); where this install took a value in before, also run "
                "python -m server.manage config set FORWARDED_ALLOW_IPS ADDRESS.")
SHARING_SAID = ("Demo mode doesn't run with a sharing port: the demo is a site of its own. Take SHARING_PORT out of "
                "the environment; where this install took one in before, also run python -m server.manage config "
                "reset SHARING_PORT.")
STARTED_SAID = "Demo mode: read-only, fictional records only."
VISITOR_SECONDS = 7200   # the visitor's session: two hours from each request, never idle-ended
RESET_ONLY_SAID = ("demo reset runs only in demo mode (SANGUITY_DEMO=1): on any other install the demo profile is a "
                   "profile like any other.")
RESET_NOT_DEMO_SAID = "demo.reset runs only in demo mode"
NOT_DEMO_INSTALL_SAID = ("There's more on this install than the demo, or its demo profile isn't demo mode's own, so "
                         "the demo isn't reset. Demo mode resets only an install that holds nothing but the demo.")
NO_DEMO_SAID = "There's no demo profile to reset."
RESET_DONE_SAID = "The demo's records now end on {end}."
BUILT_META = "demo_built"   # (#1176) the day demo mode's demo records end on (the generator's --end): YYYY-MM-DD


class DemoBroken(RuntimeError):
    """The demo install isn't as start made it: the request answers 500 (fail closed), never another account."""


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


def _generate(out, end=None):
    """The demo, written by its generator into out (data.json, settings.json, files/), its watch summary into
    out/watch/daily.json; each file sealed with the app's key, as the profile's folder keeps them. end (a date): its
    records' last day (the generator's --end); without, the generator's own today. With the result Waiting for you asks
    about the unit of (--unit-question, #1671), which the setup build's demo hasn't."""
    r = subprocess.run([sys.executable, "-I", GENERATOR, out, "--unit-question", "--watch", os.path.join(out, "watch")]
                       + (["--end", end.isoformat()] if end is not None else []),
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


def _watch_summary(new):
    """The watch summary the generator wrote into new (watch/daily.json), or None; new/watch removed after."""
    watch_file = os.path.join(new, "watch", "daily.json")
    summary = prof.read_json(watch_file) if os.path.isfile(watch_file) else None
    shutil.rmtree(os.path.join(new, "watch"), ignore_errors=True)
    return summary


def own_parts(db, pid, data, renew=False, folder=None, written=None):
    """What the demo has of the profile's own (its data.json's parts besides the records, and its demo-profile.json)
    put back into profile pid as an export's are (export.restore): the profile's own, so undoing the import leaves
    them. Call inside the transaction that loads the records.

    Without renew (a new demo profile, or demo mode's reset after clearing it): every part data.json brings, the whole
    of it passed on, so a part export.PARTS gains later needs nothing here (visit prep's preps, shared, visit-prep 8);
    the photos it names read from folder (the generator's output, sealed), any written removed again if the transaction fails (export.photo_files; given written,
    the caller's export.photo_files list, which removes them if anything up to its end fails); then each
    setting of folder's demo-profile.json stored as the profile's own. Only into a profile with no dose or schedule
    line yet: a demo added once.

    renew (#1286): the setup build that is the demo, which the Docker setup regenerates on each start with its last day
    today (docker/setup.py), so its records' dates move forward. It keeps only the schedule lines and the logged doses
    ("reminders" and "doses"; its visit prep is left, as its journal is): those the demo wrote before (by DEMO_BY, put back here, so no account made them, and
    changed by nobody since) are taken out first and this build's put in, so the four weeks of doses keep ending
    yesterday. Whatever a person logged or changed stays; a medication with a schedule line of theirs left gets no demo
    line beside it."""
    if not renew:
        if db.execute("""SELECT 1 FROM med_doses WHERE profile_id=? UNION ALL SELECT 1 FROM med_reminders WHERE
                         profile_id=? LIMIT 1""", (pid, pid)).fetchone():
            return
        if written is not None:
            _own_parts(db, pid, data, folder, written)
        else:
            with export.photo_files(pid) as written:
                _own_parts(db, pid, data, folder, written)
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


def _own_parts(db, pid, data, folder, written):
    export.restore(db, pid, data, _photo_reader(folder), written)
    path = os.path.join(folder, PROFILE_FILE) if folder else None
    if path and os.path.isfile(path):
        for key, value in settings.from_file(settings.read_file(path), where=PROFILE_FILE).items():
            settings.put(db, key, value, "profile", pid)
    doccat.move_profile(db, pid)   # (#1401) its keyDocs mark a catalogue row: the PET/CT report, which has none of its own


def add(db, owner_id, end=None):
    """Add the demo profile, owned by owner_id; returns its id (the one there already, if there is one). end (demo
    mode's start only, #1176): its records' last day, kept in meta demo_built; without, the generator's own today and
    no demo_built, as before."""
    if not available():
        raise DemoError("This install has no demo generator (demo/generate.py).")
    with _lock:
        if (pid := profile_id(db)) is not None:
            return pid
        with dbm.transaction(db):   # the admin's access asked again under the lock, before anything is made
            pid = prof.create_profile(db, NAME, owner_id=owner_id)
        base = prof.imported_dir(pid)
        os.makedirs(base, mode=0o700, exist_ok=True)
        new = os.path.join(base, prof.UNPACKING + secrets.token_hex(4))
        try:
            _generate(new, end)
            summary = _watch_summary(new)

            def then(db, data, folder):   # the watch summary, as the import's own (undoing the import takes it too); the profile's own parts
                if summary:
                    watch_store.save_import(db, pid, summary, import_id=records.imports(db, pid)[-1])
                own_parts(db, pid, data, folder=folder)
                if end is not None:
                    dbm.meta_set(db, BUILT_META, end.isoformat())
            prof.import_dataset(db, pid, new, then=then, unpacked=True)
            dbm.meta_set(db, META, str(pid))
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            prof.delete_profile(db, pid)   # nothing half-made is left: it's this new profile's, and only its
            raise
        # (whats-new 2, #1670) its own import isn't news to who added it: their marker at it (its own transaction, so
        # after the import's); anyone given access later starts at it too (whats_new.start)
        whats_new.mark(db, owner_id, pid, records.imports(db, pid)[-1])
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


# ---------------------------------------------------------------- demo mode's install (#1176)

def _meta_id(db, key):
    v = dbm.meta_get(db, key)
    return int(v) if v and v.isdigit() else None


def builtin_ids(db):
    """The ids the meta rows demo_visitor and demo_owner name (empty if none)."""
    return {i for i in (_meta_id(db, VISITOR_META), _meta_id(db, OWNER_META)) if i is not None}


def builtin(db, uid):
    """Whether account uid is one of demo mode's built-ins, which never sign in, in any mode."""
    return uid in builtin_ids(db)


def forget_builtin_sessions(db):
    """End every session the built-ins have (none should exist); returns how many."""
    ids = sorted(builtin_ids(db))
    if not ids:
        return 0
    return db.execute(f"DELETE FROM sessions WHERE user_id IN ({','.join('?' * len(ids))})", ids).rowcount


def found(db):
    """What the install holds besides the demo, in words: "an account", "a profile", "a setup build", "an upload",
    "a job", in that order. Empty: nothing but the demo (its built-ins and its profile)."""
    ids, pid, out = builtin_ids(db), profile_id(db), []
    if any(r[0] not in ids for r in db.execute("SELECT id FROM users")):
        out.append("an account")
    if any(r[0] != pid for r in db.execute("SELECT id FROM profiles")):
        out.append("a profile")
    if prof.build_version() is not None or db.execute("SELECT 1 FROM profiles WHERE linked_build=1 LIMIT 1").fetchone():
        out.append("a setup build")   # a build on disk too: the first start's bootstrap would load it
    if db.execute("SELECT 1 FROM uploads LIMIT 1").fetchone():
        out.append("an upload")
    if db.execute("SELECT 1 FROM jobs LIMIT 1").fetchone():
        out.append("a job")
    return out


def check_install(db):
    """Stop the start (exit code 1) unless the install holds nothing but the demo."""
    if found(db):
        raise SystemExit(NOT_DEMO_ONLY_SAID)


def check_serving(serves: bool) -> None:
    """Stop the start (exit code 1) unless the app serves www/ itself: behind nginx's page serving, setup.html and
    admin.html would answer around the route policy."""
    if not serves:
        raise SystemExit(PAGES_SAID)


MAPPED = ipaddress.ip_network("::ffff:0:0/96")   # every IPv4 client, as a server bound to :: sees it
WIDEST = 3   # a network this short or shorter (2000::/3 is all of global IPv6) trusts real clients at large


def trusts_everyone(text) -> bool:
    """Whether trusted-proxies text (FORWARDED_ALLOW_IPS, as uvicorn reads it) trusts every client, or a share of the
    internet no proxy needs: *, a network of WIDEST bits or fewer (IPv4 or IPv6, also as networks that together make
    one), or one holding every IPv4-mapped address (::ffff:0:0/96). An IPv4-mapped network counts as its IPv4 one.
    Entries that aren't addresses are left aside."""
    nets = []
    for item in (str(text or "")).split(","):
        item = item.strip()
        if item == "*":
            return True
        try:
            n = ipaddress.ip_network(item, strict=False)
        except ValueError:
            continue
        if n.version == 6 and n.supernet_of(MAPPED):
            return True
        if n.version == 6 and n.subnet_of(MAPPED):   # ::ffff:a.b.c.d/N is a.b.c.d/(N-96)
            n = ipaddress.ip_network((int(n.network_address) & 0xFFFFFFFF, n.prefixlen - 96))
        nets.append(n)
    return any(n.prefixlen <= WIDEST for version in (4, 6)
               for n in ipaddress.collapse_addresses(n for n in nets if n.version == version))


def check_proxies(*texts) -> None:
    """Stop the start (exit code 1) if any of texts (the setting in force; the environment's FORWARDED_ALLOW_IPS, which
    plain uvicorn reads) trusts every address."""
    if any(trusts_everyone(t) for t in texts):
        raise SystemExit(PROXIES_SAID)


def check_sharing(*values) -> None:
    """(#1339) Stop the start (exit code 1) if any of values (the setting in force; the environment's SHARING_PORT,
    which a start takes in once) sets a sharing port: the sharing listener's mark wins over demo mode (route_policy.
    mode_of), so the two never run together."""
    if any(str(v).strip() for v in values):
        raise SystemExit(SHARING_SAID)


def start(db):
    """In demo mode only: make what's missing of the built-ins, the demo profile and the visitor's membership; return
    the visitor's id. Each step redoes only what isn't there. The built-ins' passwords are random, never kept or shown."""
    if not config.DEMO:
        raise RuntimeError("demo.start runs only in demo mode")
    ids = {key: _meta_id(db, key) for key in (VISITOR_META, OWNER_META)}
    exists = lambda uid: uid is not None and db.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone()
    if not all(exists(i) for i in ids.values()):
        with dbm.transaction(db):
            for key, name in ((VISITOR_META, VISITOR), (OWNER_META, OWNER)):
                if not exists(ids[key]):
                    ids[key] = accounts.create(db, name, password=secrets.token_urlsafe(32))[0]
                    dbm.meta_set(db, key, str(ids[key]))
            db.execute("UPDATE users SET disabled=1 WHERE id=?", (ids[OWNER_META],))
    pid = profile_id(db)
    if pid is None:
        pid = add(db, ids[OWNER_META], end=clock.today())
    with dbm.transaction(db):
        db.execute("INSERT OR IGNORE INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')",
                   (ids[VISITOR_META], pid))
    return ids[VISITOR_META]


def _only_the_demo(db, pid):
    """Refuse (DemoError) unless this install holds only the demo and meta demo_owner owns the demo profile."""
    owner = _meta_id(db, OWNER_META)
    if found(db) or owner is None or not db.execute(
            "SELECT 1 FROM memberships WHERE profile_id=? AND user_id=? AND role='owner'", (pid, owner)).fetchone():
        raise DemoError(NOT_DEMO_INSTALL_SAID)


def reset(db, end=None):
    """In demo mode only (#1176): make the demo profile again with its records ending on end (a date; default the
    app's today), in one transaction (profiles.import_dataset): the profile's own emptied first (clear_profile, its
    memberships, imports and the tables an import owns kept, which the import itself replaces, so document ids stay),
    then the new day's records, its watch summary, its own parts and settings, and meta demo_built. Photos written are
    removed again if anything up to the commit fails (export.photo_files), so a failed reset leaves the previous demo
    whole. The summaries of imports gone are dropped after, whether it worked or not (_tidy_watch). Returns
    {"id", "end"}.

    Not on any other install, even with SANGUITY_DEMO=1 set on it: the install must hold nothing but the demo (found,
    as the app's start checks) and meta demo_owner must own the demo profile, else DemoError(NOT_DEMO_INSTALL_SAID)
    and nothing changes. On a person's install the demo profile is theirs, with whatever they wrote in it."""
    if not config.DEMO:
        raise RuntimeError(RESET_NOT_DEMO_SAID)
    end = end or clock.today()
    with _lock:
        pid = profile_id(db)
        if pid is None:
            raise DemoError(NO_DEMO_SAID)
        _only_the_demo(db, pid)
        base = prof.imported_dir(pid)
        os.makedirs(base, mode=0o700, exist_ok=True)
        new = os.path.join(base, prof.UNPACKING + secrets.token_hex(4))
        try:
            _generate(new, end)
            summary = _watch_summary(new)
            with export.photo_files(pid) as written:
                def clear(db):
                    _only_the_demo(db, pid)   # again, in the transaction: generation took minutes
                    prof.clear_profile(db, pid, keep={"memberships", "imports"} | prof.import_tables(db))

                def load(db, data, folder):   # as add's then, its photos in this call's list; then the day it's for
                    if summary:
                        watch_store.save_import(db, pid, summary, import_id=records.imports(db, pid)[-1])
                    own_parts(db, pid, data, folder=folder, written=written)
                    dbm.meta_set(db, BUILT_META, end.isoformat())
                prof.import_dataset(db, pid, new, unpacked=True, before=clear, then=load)
        except BaseException:
            shutil.rmtree(new, ignore_errors=True)
            try:
                _tidy_watch(db, pid)   # a failed import's summary, written before its rollback
            except Exception:   # weakened: the reset's own error is the one raised; this one is logged
                log.exception("demo: tidying the watch summaries after a failed reset")
            raise
        try:   # the reset has committed: a failure here leaves a stale summary file, not a failed reset
            _tidy_watch(db, pid)
        except Exception:   # weakened: the reset worked; what tidying it hit is logged, without its words (#1065)
            log.exception("demo: tidying the watch summaries after a reset")
    log.info("demo: reset, its records now end on %s", end.isoformat())
    return {"id": pid, "end": end.isoformat()}


def _tidy_watch(db, pid):
    """The summaries of the demo profile's imports that are gone (yesterday's, or a failed reset's) dropped, and the
    merged file written again without them (watch_store.drop_gone)."""
    with dbm.transaction(db):
        if watch_store.drop_gone(db, pid):
            watch_store.rebuild(db, pid)


def visitor_session(db):
    """Demo mode's session for every request: the built-in viewer, made up on each request, read only (no cookie, no
    session row). Raises DemoBroken, logged, unless demo mode is on, meta demo_visitor names an enabled account that
    isn't an admin, meta demo_profile names a profile, and the visitor's memberships are exactly that profile's, as
    viewer."""
    def broken(why):
        log.error("demo: the visitor isn't as demo mode made it: %s", why)
        raise DemoBroken(why)
    if not config.DEMO:
        broken("demo mode is off")
    uid = _meta_id(db, VISITOR_META)
    u = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() if uid is not None else None
    if u is None:
        broken("no visitor account")
    if u["disabled"] or u["is_admin"]:
        broken("the visitor account is disabled or an admin")
    pid = profile_id(db)
    if pid is None:
        broken("no demo profile")
    if [tuple(r) for r in db.execute("SELECT profile_id, role FROM memberships WHERE user_id=?", (uid,))] != [(pid, "viewer")]:
        broken("the visitor isn't only the demo profile's viewer")
    now = dbm.now()
    return {**dict(u), "sid": 0, "s_created": now, "last_seen": now, "expires": now + VISITOR_SECONDS, "verified_at": None,
            "idp_mfa": 0, "stepped_at": None, "device_hash": None}


def on_start(db):
    """The lifespan's call. In every mode, any session of a built-in ends; in demo mode, the demo made (start), and one
    that can't be made stops the start."""
    forget_builtin_sessions(db)
    if not config.DEMO:
        return
    try:
        start(db)
    except DemoError as e:
        raise SystemExit(str(e))
    print(STARTED_SAID, flush=True)
