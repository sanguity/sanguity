"""Keeping everything at rest encrypted with the current key: the start-up check and migration, and
server.manage reencrypt after a key rotation (see crypto.py). Also the pepper for password and recovery-code
hashes (load_pepper), and the files kept readable only by the app's own user (keep_private, #935)."""
import base64, contextlib, glob, logging, os, re, secrets, stat

from . import config, crypto, db as dbm, offsite, security as sec

log = logging.getLogger("sanguity")


def keep_private(walk=True):
    """Everything the app keeps readable only by its own user (#935): what it makes from now on (umask 077: files
    0600, folders 0700, the database and its -wal and -shm among them, which SQLite makes as umask allows), and with
    walk what DATA_DIR holds already, as an older version left it (0644 and 0755), DATA_DIR itself included. Links are
    passed over, never followed. Returns how many it changed."""
    os.umask(0o077)
    n = 0
    for root, dirs, files in os.walk(config.DATA_DIR) if walk else ():
        for p in [root] + [os.path.join(root, f) for f in files]:
            try:
                st = os.lstat(p)
                if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o077:
                    os.chmod(p, stat.S_IMODE(st.st_mode) & 0o700)
                    n += 1
            except OSError:   # gone meanwhile, or not the app's to change (a mount point's owner): left as it is
                pass
    return n


_WATCH = re.compile(r"profiles[/\\][0-9]+[/\\]watch[/\\]")   # a profile's own watch data (watch_store.py), from DATA_DIR


def _is_watch(path):
    return _WATCH.match(os.path.relpath(path, config.DATA_DIR)) is not None


def _in_reach(path):
    """Whether a file that can't be opened can be looked at, or is gone: else it's its folder that can't be entered."""
    try:
        os.stat(path)
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True


def _reseal(path, stream):
    """path sealed again with the current key; stream: it's an upload's kind of file, possibly large, done a chunk at a
    time. An OSError raised by reading it has .reading, to be told from one of writing it."""
    def read(pieces):
        try:
            yield from pieces()
        except OSError as e:
            e.reading = True
            raise
    if stream:
        with crypto.StreamWriter(path) as w:
            for piece in read(lambda: crypto.iter_file(path)):
                w.write(piece)
    else:
        for data in read(lambda: (crypto.read_file(path) for _ in (0,))):
            crypto.write_file(path, data)


def _files():
    """Every file Sanguity wrote that holds records: each profile's folder (with its uploads) and the setup build."""
    for top in (os.path.join(config.DATA_DIR, "profiles"), config.BUILD_DIR):
        for root, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if not d.startswith(".deleting-")]
            for n in files:
                if not n.endswith(".tmp"):
                    yield os.path.join(root, n)


FIELDS = (("documents", "id", "path"), ("activity", "id", "detail"), ("users", "id", "totp_secret"), ("users", "id", "totp_pending"),
          ("imports", "id", "meta"), ("events", "id", "body"), ("events", "id", "detail"), ("events", "id", "cost"),
          ("series", "id", "body"), ("results", "id", "body"), ("uploads", "id", "manifest"), ("upload_files", "rowid", "path"),
          ("jobs", "id", "message"), ("jobs", "id", "warnings"), ("jobs", "id", "summary"),
          ("import_undos", "id", "entry"),
          ("edits", "id", "target_key"), ("edits", "id", "other_key"), ("edits", "id", "value"),
          ("labmaps", "id", "source"), ("labmaps", "id", "target"), ("jobs", "id", "labs"),
          ("smart_clients", "id", "secret"), ("connections", "id", "patient"), ("connections", "id", "secret"),
          ("connections", "id", "last_error"), ("connections", "id", "report"), ("connect_pending", "state_hash", "verifier"),
          ("sync_changes", "id", "previous"),
          ("same_results", "id", "a_key"), ("same_results", "id", "b_key"), ("same_results", "id", "value"),
          ("settings", "id", "sealed"), ("outside_contacts", "id", "host"),
          ("sync_skipped", "id", "detail"), ("sync_removed", "id", "row"), ("imports", "id", "note"),
          ("journal", "id", "body"), ("imports", "id", "name"),
          ("share_links", "id", "label"), ("share_links", "id", "scope"),
          ("cost_marks", "id", "target_key"), ("cost_marks", "id", "value"),
          ("med_reminders", "id", "body"), ("med_doses", "id", "body"),   # (#162, #235)
          ("med_entries", "id", "body"),   # (#1091)
          ("family_entries", "id", "body"),   # (#1134)
          ("labmap_changes", "id", "value"),   # (#1097)
          ("oidc_identities", "id", "name"),   # (#1109)
          ("journal_spots", "id", "name"),   # (#1139)
          ("cost_plans", "id", "body"), ("cost_bills", "id", "body"),   # (#1127, #1128)
          ("notify_topics", "user_id", "topic"),   # (#1130) each person's own notification topic
          ("insurance_plans", "id", "body"),   # (#1137)
          ("followups", "id", "body"),   # (#1138)
          ("records_requests", "id", "body"),   # (#1133)
          ("document_text", "doc_id", "body"),   # (#1129)
          ("doc_catalog", "id", "key"), ("doc_catalog", "id", "body"), ("doc_tags", "id", "name"),
          ("doc_links", "id", "body"),   # (#1401, DOC-2)
          ("doc_rules", "id", "body"),   # (#1402, DOC-3)
          ("visit_preps", "id", "body"), ("visit_prep_items", "id", "body"),   # (#1668, PREP-1)
          ("med_supply", "id", "body"),   # (#1667, SUP)
          ("look_marks", "id", "value"), ("csv_maps", "id", "mapping"),   # (#1671, LOOK-1)
          ("unit_choices", "id", "value"),   # (#1648, LOOK-2)
          ("jobs", "id", "units"),   # (#1648, LOOK-3) the unit picks a review's confirm sent
          ("claim_appeals", "id", "body"))   # (#1673)


def anything_encrypted(db):
    """Whether this install already holds encrypted data (so a missing key must not be replaced by a new one)."""
    if _first_sealed(db, FIELDS):
        return True
    if (dbm.meta_get(db, "pepper") or "").startswith(crypto.FIELD):
        return True
    return any(crypto.file_is_encrypted(p) for p in glob.glob(os.path.join(config.DATA_DIR, "profiles", "*", "data.json")))


def key_opens(db):
    """Whether the keys in use are the records', by whatever tells: True once the pepper or any document's path opens, which
    proves the key whatever else is damaged; False if none of them does; None with nothing sealed to ask. Reads only. Phone
    mode's question, at a start (check_key) and before a restore replaces records (phone_backup), so the two can't disagree."""
    def sealed():
        yield dbm.meta_get(db, "pepper")
        for r in db.execute("SELECT path FROM documents WHERE path LIKE ?", (crypto.FIELD + "%",)):
            yield r["path"]
    known = None
    for value in sealed():
        if isinstance(value, str) and value.startswith(crypto.FIELD):
            try:
                crypto.dec(value)
                return True
            except (crypto.KeyError_, ValueError):
                known = False
    return known


class NoKey(SystemExit):
    """The start stops because the key is missing or isn't the one the records were written with. The phone app tells it
    from other stops by why."""
    why = "key"


def check_key(db):
    """Load the key, making one on a first start where that's possible (never in phone mode, where only the app has it).
    Raises NoKey with what to do when the key is missing or doesn't open what's there: for a server, the first document's
    path; in phone mode, where the app takes it for a lost key, only when nothing opens (key_opens)."""
    try:
        crypto.keyring.load()
    except crypto.KeyError_ as e:
        if anything_encrypted(db):
            raise NoKey(f"{e} This install's records are encrypted, and can't be read without the key they were "
                        f"written with. Put that key file back at {config.KEY_FILE} (or set SANGUITY_KEY_FILE).")
        if config.PHONE:
            raise NoKey(str(e)) from None
        try:
            made = crypto.make_key_file(config.KEY_FILE)
        except OSError:
            raise NoKey(f"{e} In Docker the setup service makes it (docker compose up); otherwise set "
                        "SANGUITY_KEY_FILE to a file outside the data folder and start again.") from None
        crypto.keyring.reset()
        crypto.keyring.load()
        if made:
            print(f"Made a new encryption key at {config.KEY_FILE}. Back it up somewhere other than the data: "
                  "without it, the records and backups can't be read.", flush=True)
    if config.PHONE:
        if key_opens(db) is False:
            raise NoKey("The key isn't the one these records were encrypted with.")
        return
    _key_matches(db)


def _key_matches(db, fields=None):
    """check_key's rule for a server, with a key file loaded: NoKey where it isn't the one the records were written with."""
    fields = FIELDS if fields is None else fields
    # a document's path that doesn't open is a damaged one (seal_everything's to leave) only where the key opens the
    # pepper; before there was a pepper, the first value there is says whether the key is this install's
    pepper = dbm.meta_get(db, "pepper")
    try:
        crypto.dec(_first_sealed(db, [f for f in fields if f == FIELDS[0]]) or pepper or _first_sealed(db, fields))
    except (crypto.KeyError_, ValueError) as e:
        try:
            if pepper is None:
                raise e
            crypto.dec(pepper)
        except (crypto.KeyError_, ValueError) as e:
            raise NoKey(f"{e} The key file at {config.KEY_FILE} isn't the one this install's records were encrypted "
                        "with.") from None


def _first_sealed(db, fields):
    for table, _, col in fields:
        r = db.execute(f"SELECT {col} FROM {table} WHERE {col} LIKE ? LIMIT 1", (crypto.FIELD + "%",)).fetchone()
        if r:
            return r[0]
    return None


class Lacking:
    """The start's rule for values under a key the key file lacks: one thing so sealed is damaged and left; the same key
    on a second is a key file that isn't whole, and stops the start."""

    def __init__(self):
        self.seen = {}

    def __call__(self, name, kid):
        """name: the row, file or secret a value that can't be opened is in; kid: the id it says its key has."""
        if len(kid) == 4 and not crypto.has_key(kid) and self.seen.setdefault(kid, name) != name:
            raise SystemExit("Some of this install's records were encrypted with a key that isn't in the key file at "
                             f"{config.KEY_FILE}. Put that key's line back in it, after the first, and start again.")


def start_would_stop(db, heads):
    """What a server's start would stop for over db (rows by name) and the sealed files, heads [(name, first 8 bytes)],
    because of a key the key file lacks: SystemExit as the start's, changing nothing. The rules are check_key's and
    seal_everything's own."""
    from . import cycle_tracking, records
    columns = lambda t: {r[1] for r in db.execute(f'PRAGMA table_info("{t}")')}   # (an older backup lacks some)
    fields = [(t, k, c) for t, k, c in FIELDS if c in columns(t)]
    _key_matches(db, fields)
    if (pepper := dbm.meta_get(db, "pepper")) is not None:   # load_pepper's: the start reads it next
        try:
            read_pepper(pepper)
        except (crypto.KeyError_, ValueError) as e:
            raise NoKey(f"{e} The password pepper can't be opened.") from None
    lacks = Lacking()
    for name, head in heads:
        if head[:4] in (crypto.MAGIC, crypto.STREAM):
            lacks(f"file {name}", head[4:8])

    def field(v, name):
        if isinstance(v, str) and v.startswith(crypto.FIELD):
            lacks(name, crypto.field_key_id(v))
    for table, key, col in fields:
        for r in db.execute(f"SELECT {key} AS k, {col} AS v FROM {table} WHERE {col} IS NOT NULL"):
            field(r["v"], f"{table} {r['k']}")
    for k in _sealed_meta():
        field(dbm.meta_get(db, k), f"meta {k}")
    for k in (records.MOVES, cycle_tracking.REFUSALS, cycle_tracking.OWED, cycle_tracking.RESTORED):
        field(dbm.meta_get(db, k), "the repairs' notes")


def _sealed_meta():
    """The meta rows seal_everything reseals as fields: the sign-in provider's client secret (#1109, oidc.SECRET_META);
    the notification server's access token, and where the environment's was first sent (#1130, notify.TOKEN_META,
    notify.ENV_META); the outbound proxy's password (#1177, outside.PROXY_PASSWORD_META); where the environment's client
    secret and proxy password were first sent (#1553); off-site copies' sign-in, recovery phrase, older keys and SFTP
    host key, and whatever sealed key that list gets later (#156, offsite.SEALED_META, read here at each call)."""
    return ("oidc.secret", "notify.token", "notify.token_env", "outside.proxy_password", "oidc.secret_env",
            "outside.proxy_password_env", "documents.outside") + offsite.SEALED_META


def read_pepper(stored):
    """The pepper, of what the meta table has of it. Raises crypto.KeyError_ or ValueError where it can't be read."""
    return base64.b64decode(crypto.dec(stored))


def load_pepper(db):
    """Load the pepper (security.py), making it on the first start: 32 random bytes kept in the meta table,
    encrypted with the data key like any secret field. It never changes, so password hashes don't either; a key
    rotation only re-encrypts it (seal_everything). Call after check_key. (#1598, R2-3) Keep its sealing readable by
    the release before: a one-click rollback runs that release's code on this database (backup._judge_today). In phone mode
    a damaged one, which the key would open, stops the start as damage, not as another key (NoKey)."""
    stored = dbm.meta_get(db, "pepper")
    if stored is None:
        peppered = db.execute("""SELECT 1 FROM users WHERE pw_hash LIKE ? UNION ALL
                                 SELECT 1 FROM recovery_codes WHERE code_hash LIKE 'h1:%' LIMIT 1""", (sec.PEPPERED + "%",)).fetchone()
        if peppered:   # a new pepper would quietly lock everyone out
            raise SystemExit("The database's pepper (meta table, key 'pepper') is missing, but passwords were hashed with "
                             "it. Restore the database from a backup.")
        db.execute("INSERT OR IGNORE INTO meta(k, v) VALUES('pepper', ?)",   # another process may have just made one
                   (crypto.enc(base64.b64encode(secrets.token_bytes(32)).decode()),))
        stored = dbm.meta_get(db, "pepper")
    try:
        pepper = read_pepper(stored)
    except crypto.KeyError_ as e:
        if config.PHONE and key_opens(db):
            raise SystemExit("The password pepper is damaged and can't be opened.") from None
        raise NoKey(f"{e} The password pepper can't be opened: the key file at {config.KEY_FILE} isn't the one "
                    "this database was written with.") from None
    sec.set_pepper(pepper)
    return pepper


SEALED_META = "phone.sealed"   # meta, plain: the schema version whose steps' plain fields a phone has sealed


def seal_everything(db, starting=False):
    """Encrypt whatever is still plaintext, or encrypted with an older key, with the current key. Safe to repeat.
    Returns {"files": n, "fields": n} changed.

    One that can't be opened (damaged, or its key gone) is left as it is and counted (repair_state), and every start
    tries it again. But where one key the key file lacks sealed more than one of them, it's the key file that isn't
    whole, not a value that is damaged: SystemExit, as check_key's.

    A phone's records were never in plain, so there a file or a field that isn't sealed is damaged, and stays as it is:
    sealed, it would open, and nothing could say again that it's no record. So does one that doesn't open, which would
    stop every start and close the way to all the others; none of a phone's files or records is counted. But a schema step
    may leave a new column in plain: until the first time this has gone through after one (SEALED_META), plain fields are
    sealed there too.
    starting: as the app starts, a file of a profile's activity data stays as it is, for the next start, and stops
    nothing: on a server one that can't be opened or read, which is logged and counted (a key that isn't whole still stops
    it, and so does a file that can't be written, as for any other, or one in a folder that can't be entered); on a phone one that can't be written too.
    server.manage reencrypt, after which an older key may go, stops at such a file. Neither hears of a folder that can't be
    listed (_files passes over it)."""
    from . import cycle_tracking, records, repairs
    stepped = config.PHONE and dbm.meta_get(db, SEALED_META) != str(len(dbm.SCHEMA))
    left, lacks = set(), Lacking()

    def leave(name, kid):
        """name: the row, file or secret a value that can't be opened is in; kid: the id it says its key has."""
        lacks(name, kid)
        left.add(name)

    def resealed(v, name):
        """A field sealed with the current key, or None: it is already, or it's left."""
        try:
            return crypto.enc(crypto.dec(v)) if crypto.field_needs_resealing(v) else None
        except (crypto.KeyError_, ValueError):
            leave(name, crypto.field_key_id(v))
            return None
    cycle_tracking.reread_notes(db)
    if not config.PHONE:   # the documents an older version loaded from folders of their own (a phone loads none)
        from . import profiles
        profiles.note_outside_documents(db)
    files, build = 0, os.path.join(config.BUILD_DIR, "")
    for path in _files():
        optional = starting and _is_watch(path)
        try:
            with open(path, "rb") as f:
                head = f.read(8)
                st = os.fstat(f.fileno())
        except OSError as e:
            if not optional or not config.PHONE and not _in_reach(path):
                raise
            log.error("a file of watch data couldn't be looked at: %s%s", type(e).__name__, "" if config.PHONE else ": an older key can't go yet")
            if not config.PHONE:
                left.add(f"file {path}")
            continue
        if crypto.file_is_current(head) or config.PHONE and head[:4] not in (crypto.MAGIC, crypto.STREAM):
            continue
        try:
            _reseal(path, head[:4] == crypto.STREAM)
        except (crypto.KeyError_, ValueError, OSError) as e:
            if config.PHONE:
                if not optional and isinstance(e, OSError):
                    raise
                continue
            if isinstance(e, crypto.KeyError_):
                leave(f"file {path}", head[4:8])
            elif optional and (isinstance(e, ValueError) or getattr(e, "reading", False)):
                left.add(f"file {path}")
            else:
                raise
            if optional:
                log.error("a file of watch data couldn't be read to encrypt it with the current key: an older key can't go yet")
            continue
        if path.startswith(build):
            # (#1544) a setup build file keeps its times, as a restore puts them back (#1104): they are the build's
            # version (profiles.build_version), which a key rotation doesn't change. Every other file gets a new time,
            # so a backup mirror that skips files by size and time copies it again
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        files += 1
    fields = 0
    for table, key, col in FIELDS:
        for r in db.execute(f"SELECT {key}, {col} FROM {table} WHERE {col} IS NOT NULL").fetchall():
            if config.PHONE:
                if not stepped and not str(r[col]).startswith(crypto.FIELD):
                    continue
                with contextlib.suppress(crypto.KeyError_, ValueError):   # (damaged: it stays as it is)
                    if crypto.field_needs_resealing(r[col]):
                        db.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (crypto.enc(crypto.dec(r[col])), r[key]))
                        fields += 1
            elif (v := resealed(r[col], f"{table} {r[key]}")) is not None:
                db.execute(f"UPDATE {table} SET {col}=? WHERE {key}=?", (v, r[key]))
                fields += 1
    if stepped:
        dbm.meta_set(db, SEALED_META, str(len(dbm.SCHEMA)))
    pepper = dbm.meta_get(db, "pepper")
    if pepper is not None and crypto.field_needs_resealing(pepper):
        dbm.meta_set(db, "pepper", crypto.enc(crypto.dec(pepper)))
        fields += 1
    for k in _sealed_meta():
        if (v := resealed(dbm.meta_get(db, k), f"meta {k}")) is not None:
            dbm.meta_set(db, k, v)
            fields += 1
    # the phone app's backup password (phone_backup.PASSWORD_META). One that can't be read stays as it is, also one that
    # was never sealed: a backup says so, and the person can turn it off, which a stopped start would keep them from
    v = dbm.meta_get(db, "phone.password")
    with contextlib.suppress(crypto.KeyError_, ValueError):
        if isinstance(v, str) and v.startswith(crypto.FIELD) and crypto.field_needs_resealing(v):
            dbm.meta_set(db, "phone.password", crypto.enc(crypto.dec(v)))
            fields += 1
    # the start-up repairs' own notes: records.rekey_stamped's old keys and new while a row is still to move; what
    # cycle_tracking was refused or couldn't read, what a deletion still owes and what a restore brought back. One that
    # can't be opened (its key gone) stays as it is, for its repair to leave, and stops no start
    for k in (records.MOVES, cycle_tracking.REFUSALS, cycle_tracking.OWED, cycle_tracking.RESTORED):
        v = dbm.meta_get(db, k)
        try:
            if v is None or not crypto.field_needs_resealing(v):
                continue
            v = crypto.enc(crypto.dec(v))
        except (crypto.KeyError_, ValueError):
            lacks("the repairs' notes", crypto.field_key_id(v))   # (counted by their own repairs, and together one thing here)
            continue
        dbm.meta_set(db, k, v)
        fields += 1
    repairs.tried(db, "atrest.seal", left)
    return {"files": files, "fields": fields}


def repair_state(db):
    """seal_everything's (repairs.py): it has no mark, every start does it."""
    from . import repairs
    return repairs.state(db, {"atrest.seal": lambda: True})


def receiver_on_older_keys():
    """(#1189) How many files the watch receiver keeps (config.WATCH_STORE: its database, archive of uploads, daily.json
    and the rest, seen read-only by the app) are sealed with a key that isn't the current one: those only the receiver
    re-encrypts, as it starts (watch/receiver.py migrate), so an older key can't go until it has. None when the app
    can't see the receiver's folder (no SANGUITY_WATCH_STORE): it can't tell. What a restore set aside there is left
    out: like a backup, it stays as it was (reencrypt says those need the older keys); so is a database the receiver
    set aside as unreadable (#596)."""
    top = config.WATCH_STORE
    if not top or not os.path.isdir(top):
        return None
    n = 0
    for root, dirs, files in os.walk(top):
        if root == top:   # what a restore set aside there (before-restore-<time>/, kept 30 days): as old as a backup
            dirs[:] = [d for d in dirs if not d.startswith("before-restore-")]
        for name in files:
            if name.startswith("watch.db.unreadable-"):   # (#596) a database the receiver set aside as unreadable:
                continue   # never read again, so it keeps no key from going
            try:
                with open(os.path.join(root, name), "rb") as f:
                    head = f.read(8)
            except OSError:
                continue
            if head[:4] in (crypto.MAGIC, crypto.STREAM) and not crypto.file_is_current(head):
                n += 1
    return n
