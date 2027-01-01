"""The watch receiver's secrets, one per profile (#46), so each person's phone uploads to their own profile.

The phone app signs every upload with a secret (HMAC-SHA256 of the body, watch/receiver.py); the receiver finds the
profile whose secret made the signature and folds the upload into that profile's own summary. A profile's owners and
editors make its secret on the Sources page (Phone and watch), and make a new one ("rotate") when a phone is lost or
replaced; the secret is shown once, when it's made. A secret goes, for good, when the person who made it can no longer
change the profile (end_lost, #929, as their share links and calendar feeds do, #590): their phone stops uploading.

Where things are kept:
  the settings table, key "_watch.receiver" (profile scope, sealed with crypto.enc like any private setting, so it
      goes with the profile when it's deleted and is re-encrypted with a new key; not in the settings registry, so
      it's never in the merged settings, an export, or a reset): {"secret", "slot", "created", "by"}
  config.WATCH_KEYS (compose: WATCH_DIR/keys/receiver-secrets.json), sealed with crypto.write_file: every profile's
      secret and slot, and its row's "changed" (_carried's), rewritten by publish() at start-up and after each change;
      the receiver reads it (and notices when it changes)
  the summaries: the receiver writes slot "" to its own top folder, as before (public/daily.json, which
      config.WATCH_FILE names), and any other slot to profiles/<slot>/ (public/profiles/<slot>/daily.json)
  the meta row "watch_deleted": the slots of deleted profiles ({slot: token}), in the file as "deleted", so the
      receiver deletes what each kept (forget, #588); a profile's id, and so its slot, never comes again
  in the file as "slots": every slot a profile reads (read_slots, #593); the receiver deletes, after a grace period,
      a slot it keeps that none names and no secret uploads to (one a profile deleted before #588 left behind)
  receiver-status.json, beside the secrets file, written by the receiver (#1619): when it last wrote each slot's
      summary ({"version": 1, "slots": {slot: unix time}}); the keys folder is the one the app and the receiver
      necessarily share, so it tells when the summary the app reads isn't the one the receiver wrote (mismatch)
  received.json, beside each summary, written by the receiver (#1914): when the last upload that changed anything came
      ({"version": 1, "received": unix time}), for "Received" and "synced"; a summary written again without an upload
      leaves it, where the summary's own time would move

Installs from before #46 had one secret (auth/watch_secret) and one summary, read by the first profile (the one whose
watch_file is config.WATCH_FILE). That keeps working: the receiver accepts the old secret for slot "" until the first
profile makes a secret of its own here ("legacy": false in the file), and that profile keeps slot "", so its watch
history carries on. Every other profile gets a slot of its own, its id.

A row that can't be read (#1068) is left as it is, said in the log and counted (repair_state). The receiver's file has
the only other copy of its secret, so publish() carries that over (_carried) until the row can be read, a new secret
replaces it, or its maker's access ends. On a phone, which has no receiver, none of this is done.
"""
import json, math, os, re, secrets, stat, time
from urllib.parse import urlsplit

from . import config, crypto, db as dbm, repairs, watch_store

KEY = "_watch.receiver"   # a settings-table row, not a registry setting (settings.py skips keys it doesn't define)


REPAIR = "watch_keys.publish"   # in repairs.py: the profiles whose row the last publish() couldn't read


def _whole(slot, secret):
    """Whether they are a slot and a secret as the receiver takes them."""
    return isinstance(slot, str) and re.fullmatch("[0-9]{0,19}", slot) and isinstance(secret, str) and secret and secret.isascii()


def _row(db, pid):
    r = db.execute("SELECT sealed FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone()
    if r is None or r["sealed"] is None:
        return None
    try:
        v = json.loads(crypto.dec(r["sealed"]))
    except (ValueError, TypeError, crypto.KeyError_) + (() if config.PHONE else (RecursionError,)):
        return None
    if not isinstance(v, dict) or not v.get("secret"):
        return None
    return v if config.PHONE or _whole(v.get("slot"), v["secret"]) and isinstance(v.get("by"), (int, type(None))) else None


def _regular(path, most):
    """The bytes of a file in a folder the app shares, b"" for more than most: a regular file only, so no link is followed,
    and a FIFO there doesn't hold up the caller (opened without waiting). Raises OSError."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as f:
        raw = f.read(most + 1) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else b""
    return raw if len(raw) <= most else b""


KEYS_MAX = 16 * 1024 * 1024   # bytes of the receiver's file _carried reads: under 300 a profile, there or deleted, so 50,000 fit


def _damaged(db, pid):
    """Whether the profile has a row, and it can't be read."""
    return not config.PHONE and _row(db, pid) is None and bool(db.execute(
        "SELECT 1 FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone())


def _carried(db, pid):
    """The {"slot", "secret"} the receiver's file has for a profile whose row can't be read; None where that file can't
    be read or doesn't plainly have one of its own, and always for a profile without a row: its secret ended. Nor one
    from another "changed" than the row's: a secret replaced since, whose maker isn't the row's (the file couldn't be
    written then, or the row came with a backup). An older version's entry doesn't say, and is taken."""
    if not _damaged(db, pid):
        return None
    try:
        raw = _regular(config.WATCH_KEYS, KEYS_MAX)
        doc = json.loads(crypto.unseal(raw)) if crypto.encrypted(raw) else None   # (one in plain isn't publish()'s)
    except (OSError, ValueError, RecursionError, crypto.KeyError_):
        return None
    entries = doc.get("profiles") if isinstance(doc, dict) else None
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    mine = [e for e in entries if e.get("profile") == pid]
    if len(mine) != 1 or not _whole(mine[0].get("slot"), mine[0].get("secret")) or mine[0]["slot"] not in ("", str(int(pid))):
        return None
    if "changed" in mine[0] and mine[0]["changed"] != db.execute(
            "SELECT changed FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone()[0]:
        return None
    if sum(e.get("secret") == mine[0]["secret"] for e in entries) != 1:   # another profile's too: whose, nobody can say
        return None
    return {"slot": mine[0]["slot"], "secret": mine[0]["secret"]}


def _held(db, pid):
    """The profile's secret and slot as the receiver is told them: its row's, else what is carried over; or None."""
    return _row(db, pid) or _carried(db, pid)


def _same(a, b):
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def first_profile(db):
    """The profile that reads the receiver's own summary (config.WATCH_FILE), lowest id first; None if none does."""
    for r in db.execute("SELECT id, watch_file FROM profiles ORDER BY id"):
        if _same(r["watch_file"], config.WATCH_FILE):
            return r["id"]
    return None


def summary_path(slot):
    """Where the app reads a slot's summary (the receiver writes it under its public/ folder)."""
    if slot == "":
        return config.WATCH_FILE
    return os.path.join(os.path.dirname(config.WATCH_FILE), "profiles", slot, "daily.json")


def _slot_for(db, pid):
    held = _held(db, pid)
    if held is not None:
        return held["slot"]
    return "" if first_profile(db) == pid else str(int(pid))


RETIRED = "watch_legacy_retired"   # meta: the install's single secret was replaced, for good


def legacy_in_use(db):
    """Whether the receiver still takes the install's single secret (auth/watch_secret), for slot "": until the
    profile in that slot (the first) makes a secret of its own. Then never again, even if that profile is deleted."""
    return not dbm.meta_get(db, RETIRED)


def retire_unused(db):
    """(#1103) A fresh install's first profile doesn't read the receiver's own summary (slot "", #1101), so no profile
    does and the install's single secret would send a phone's uploads where nothing reads them: it's retired, and the
    profile has a phone once it makes a secret of its own (it was "set up, waiting for its first upload", and Sources
    spoke of the server's original secret). While a profile reads that summary, it's kept."""
    if legacy_in_use(db) and first_profile(db) is None:
        dbm.meta_set(db, RETIRED, str(dbm.now()))


def publish(db):
    """Write the receiver's secrets file from the database. Returns True, or False when its folder isn't there
    (an install whose compose file doesn't mount WATCH_DIR/keys yet), saying so in the log."""
    profiles, damaged = [], {}
    for r in db.execute("SELECT s.profile_id AS pid, s.changed FROM settings s JOIN profiles p ON p.id=s.profile_id "
                        "WHERE s.key=? AND s.user_id IS NULL ORDER BY s.profile_id", (KEY,)).fetchall():
        held = _held(db, r["pid"])
        if held:
            profiles.append({"profile": r["pid"], "slot": held["slot"], "secret": held["secret"],
                             **({} if config.PHONE else {"changed": r["changed"]})})   # (for _carried; the receiver passes over it)
        if _damaged(db, r["pid"]):
            damaged[r["pid"]] = held is not None
    if not config.PHONE:
        _say(db, damaged)
    from . import cycle_tracking   # which profiles turned cycle tracking on, and deletions asked for (#183)
    doc = {"version": 1, "legacy": legacy_in_use(db), "profiles": profiles, **cycle_tracking.keys_doc(db),
           "deleted": deleted(db), "slots": read_slots(db)}
    folder = os.path.dirname(config.WATCH_KEYS)
    if not os.path.isdir(folder):
        if profiles:
            print(f"The watch receiver's secrets can't be written: there's no folder {folder} (in compose, WATCH_DIR/keys "
                  "mounted at /srv/watch-keys). Phones set up on the Sources page won't be able to upload until it is.",
                  flush=True)
        return False
    crypto.write_file(config.WATCH_KEYS, json.dumps(doc, separators=(",", ":")).encode())
    return True


def _say(db, damaged):
    """Note the profiles whose row can't be read ({profile: whether its secret is carried over}), each said in the log
    once a start."""
    said = repairs.left(db, REPAIR)
    for pid, carried in damaged.items():
        if pid not in said:
            cant = f"The phone upload secret of profile {pid} can't be read, damaged or without the key it was written with"
            if maker(db, pid) is None:   # end_lost takes it, later in this start
                print(f"{cant}, and nobody is known to have made it, so it ends: its phone can't upload until a new secret "
                      "is made on its Sources page (Phone and watch).", flush=True)
                continue
            print(f"{cant}: it is left as it is, and tried again at the next start. "
                  + ("Its phone can go on uploading with the copy the watch receiver has. " if carried else
                     "The watch receiver has no copy of it either, so its phone can't upload. ")
                  + "Making a new secret on its Sources page (Phone and watch) mends it.", flush=True)
    repairs.tried(db, REPAIR, damaged)


def repair_state(db):
    """How many rows the last publish() couldn't read (repairs.py). Never owed: every start tries them again."""
    return repairs.state(db, {REPAIR: lambda: False})


def read_slots(db):
    """Every receiver slot a profile reads, or would with a phone set up (its own, or slot "" for the first), sorted:
    in the file as "slots", so the receiver deletes, after a grace period, a slot none names (#593)."""
    pub = os.path.abspath(os.path.dirname(config.WATCH_FILE))
    out = set()
    for r in db.execute("SELECT id, watch_file FROM profiles").fetchall():
        out.add(_slot_for(db, r["id"]))
        wf, named = r["watch_file"], False
        if _same(wf, config.WATCH_FILE):
            out.add("")
            named = True
        elif wf:
            parts = os.path.relpath(os.path.abspath(wf), pub).split(os.sep)
            named = len(parts) == 3 and parts[0] == "profiles" and parts[1].isdigit() and parts[2] == "daily.json"
            if named:
                out.add(parts[1])
        # nothing says which slot a damaged row's is: "" is kept too, unless a profile deleted from it asked for it to go
        if not named and _damaged(db, r["id"]) and _held(db, r["id"]) is None and "" not in deleted(db):
            out.add("")
    return sorted(out, key=lambda s: (s != "", int(s) if s else 0))


DELETED = "watch_deleted"   # meta: {slot: token}, the slots of deleted profiles, for the receiver to delete (#588)


def deleted(db):
    try:
        v = json.loads(dbm.meta_get(db, DELETED) or "{}")
    except (ValueError,) + ((RecursionError,) if config.PHONE else ()):
        v = {}
    return v if isinstance(v, dict) else {}


def forget(db, pid):
    """A profile is being deleted (call inside its transaction, publish() after): ask the receiver to delete what it
    keeps for the profile's slot (watch/receiver.py slot_sweep), so no profile made later reads it. Not while another
    profile reads the same slot (the receiver's own summary, slot "", can be several profiles' watch file): what's
    kept stays theirs. For slot "", the install's single secret stops working too. Returns the slot, or None."""
    slot = _slot_for(db, pid)
    path = summary_path(slot)
    for r in db.execute("SELECT id, watch_file FROM profiles WHERE id != ?", (pid,)).fetchall():
        if _same(r["watch_file"], path) or (_held(db, r["id"]) or {}).get("slot") == slot:
            return None
    v, read = dbm.meta_get(db, DELETED), True
    if v:
        try:
            read = isinstance(json.loads(v), dict)
        except (ValueError, RecursionError):
            read = False
        if not read:   # set aside, never written over
            kept = dbm.meta_get(db, DELETED + "_unread")
            try:
                kept = json.loads(kept) if kept else []
            except (ValueError, RecursionError):
                kept = [kept]
            dbm.meta_set(db, DELETED + "_unread", json.dumps((kept if isinstance(kept, list) else [kept]) + [v]))
    asked = deleted(db) if read else {}
    asked[slot] = f"{dbm.now()}-{secrets.token_hex(4)}"   # a new token: slot "" is deleted again
    dbm.meta_set(db, DELETED, json.dumps(asked, separators=(",", ":")))
    if slot == "":
        dbm.meta_set(db, RETIRED, str(dbm.now()))
    return slot


def leftover_ids(db):
    """The highest profile id a folder on disk or a receiver slot is named by (0: none). A profile deleted before
    schema version 39 (#588) may have left its receiver slot, which the next profile given its id would read."""
    top = max((int(s) for s in deleted(db) if s.isdigit() and s.isascii()), default=0)
    dirs = [os.path.join(config.DATA_DIR, "profiles"), os.path.join(os.path.dirname(config.WATCH_FILE), "profiles")]
    if config.WATCH_STORE:
        dirs.append(os.path.join(config.WATCH_STORE, "profiles"))
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            n = n[len(".deleting-"):] if n.startswith(".deleting-") else n
            if n.isdigit() and n.isascii():   # (as profiles._numbered: "²" is a digit int() refuses)
                top = max(top, int(n))
    return top


def ready():
    return os.path.isdir(os.path.dirname(config.WATCH_KEYS))


def addresses(request_host="", origins=None, url=None):
    """The upload addresses to give the phone app. origins, url: other values than PUBLIC_ORIGINS' and
    WATCH_UPLOAD_URL's in force, for what a change to one would give (General, #1000, #1003)."""
    if (url := config.setting("WATCH_UPLOAD_URL") if url is None else url):
        return [url]
    hosts = []
    for o in sorted(config.setting("PUBLIC_ORIGINS") if origins is None else origins):
        h = urlsplit(o).hostname
        if h and h not in hosts:
            hosts.append(h)
    if not hosts and request_host:
        h = urlsplit("//" + request_host).hostname
        if h:
            hosts.append(h)
    return [f"http://{'[' + h + ']' if ':' in h else h}:{config.setting('RECEIVER_PORT')}/ingest" for h in hosts]


def with_secret(db):
    """How many profiles' phones upload with a secret: their own (also one carried over, its row damaged), or
    the install's single one from before #46 (the first profile's, once a phone has sent it something). Each needs the new address when the upload address changes
    (General, #1000, #1003)."""
    n = sum(1 for r in db.execute("SELECT profile_id FROM settings WHERE key=? AND profile_id IS NOT NULL AND user_id IS NULL",
                                  (KEY,)) if _held(db, r["profile_id"]) is not None)
    first = first_profile(db)
    legacy = first is not None and _held(db, first) is None and legacy_in_use(db) and last_upload(None, True) is not None
    return n + legacy


def mask(secret):
    return "•" * 12 + secret[-4:]


def status(db, pid, request_host=""):
    """What the Sources page's Phone and watch shows: whether this profile has a secret (and its last characters), whether it's the
    install's old single secret, the upload addresses, and whether the receiver can be told about secrets."""
    row = _row(db, pid)
    legacy = row is None and first_profile(db) == pid and legacy_in_use(db)
    wrote = receiver_wrote(row, legacy)
    path = _upload_path(row, legacy)
    seen = _seen(path)
    got = _received(path, seen)
    return {"has_secret": row is not None, "masked": mask(row["secret"]) if row else None,
            "created": row.get("created") if row else None, "legacy": legacy, "addresses": addresses(request_host),
            "ready": ready(), "last": got,
            "receiver_wrote": wrote, "mismatch": wrote is not None and (seen is None or wrote > seen + MISMATCH_GRACE)}


def _seen(path):
    try:
        return os.path.getmtime(path) if path else None
    except OSError:
        return None


def received(db, pid):
    """(#1686) When the phone last sent this profile readings, as Sources → Phone and watch says it (status's "last"),
    for the records page's sidebar too, so the two say one time; None before its first upload or without a phone."""
    row = _row(db, pid)
    path = _upload_path(row, row is None and first_profile(db) == pid and legacy_in_use(db))
    return _received(path, _seen(path))


RECEIVED_NAME = "received.json"   # beside each summary, written by the receiver (watch/receiver.py said_received)
RECEIVED_MAX = 1024               # bytes, sealed: a version and a time; anything bigger isn't the receiver's


def _received(path, seen):
    """(#1914) When the phone's last upload came, by the receiver's note beside the summary at path (seen: the
    summary's own time, None when it isn't there): a summary written again without an upload leaves the note. With
    no note (a receiver from before), or one that isn't its shape, the summary's own time, as before."""
    if seen is None:
        return None
    try:
        raw = _regular(os.path.join(os.path.dirname(path), RECEIVED_NAME), RECEIVED_MAX)
        doc = json.loads(crypto.unseal(raw)) if raw else None
    except (OSError, ValueError, RecursionError, crypto.KeyError_):
        doc = None
    t = doc.get("received") if isinstance(doc, dict) else None
    if isinstance(t, bool) or not isinstance(t, int) or t <= 0 or t > time.time() + 86400:
        return int(seen)
    return t


def _upload_path(row, legacy):
    return summary_path(row.get("slot", "")) if row else config.WATCH_FILE if legacy else None


def last_upload(row, legacy):
    """When the phone last sent this profile something, for the Sources page's overview (#166), as status's "last"
    (#1914); None before its first upload."""
    path = _upload_path(row, legacy)
    return _received(path, _seen(path))


STATUS_NAME = "receiver-status.json"   # beside config.WATCH_KEYS, written by the receiver (watch/receiver.py said_written)
STATUS_MAX = 64 * 1024   # bytes: a slot and a time each, for every profile; anything bigger isn't the receiver's
STATUS_SEAL = 64         # bytes the seal adds
MISMATCH_GRACE = 120     # seconds the receiver's time may run past the summary's (the write itself, clocks a little apart)


def receiver_wrote(row, legacy):
    """(#1619) When the receiver last wrote the summary of this profile's slot, by its own word (receiver-status.json
    in the keys folder); None when it hasn't said, the profile has no phone set up, or the file isn't the receiver's
    shape (too big, not JSON, a time that isn't a positive finite number, or one more than a day ahead). Later than
    the summary the app reads, or with none there, means the two use different watch folders (status's mismatch)."""
    if not row and not legacy:
        return None
    slot = row.get("slot", "") if row else ""
    try:
        with open(os.path.join(os.path.dirname(config.WATCH_KEYS), STATUS_NAME), "rb") as f:
            raw = f.read(STATUS_MAX + STATUS_SEAL + 1)
        # sealed, as the receiver writes it; one from the version before, plain, passes through unseal
        doc = json.loads(crypto.unseal(raw)) if len(raw) <= STATUS_MAX + STATUS_SEAL else None
    except (OSError, ValueError, RecursionError, crypto.KeyError_):   # (nested past the parser's depth: not the receiver's either)
        return None
    slots = doc.get("slots") if isinstance(doc, dict) else None
    t = slots.get(slot) if isinstance(slots, dict) else None
    if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or t <= 0 or t > time.time() + 86400:
        return None   # (past tomorrow: no time the receiver wrote, and a page can't show it)
    return int(t)


def maker(db, pid):
    """The account that made the profile's secret (its id), or None. Where the row can't be read, its changed_by: only
    rotate() writes it, with the same account, and sealing the row again leaves it."""
    if (row := _row(db, pid)) or not _damaged(db, pid):
        return row.get("by") if row else None
    return db.execute("SELECT changed_by FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid)).fetchone()[0]


def end_lost(db):
    """Take away every profile's secret whose maker is no longer an active owner or editor of it (#929: removed, made
    a viewer, their account disabled or removed), so the phone they set up with it can't upload: given access again,
    they'd find it working, as a share link would (accounts.end_lost_access). Inside the caller's transaction; the
    receiver is told once it commits. Each is in the profile's activity log. Returns the profiles whose secret went."""
    from . import activity
    gone = []
    for r in db.execute("SELECT profile_id FROM settings WHERE key=? AND user_id IS NULL AND profile_id IS NOT NULL",
                        (KEY,)).fetchall():
        pid, by = r["profile_id"], maker(db, r["profile_id"])
        # nobody named: a row that can be read is from before #929, and stays. One that can't be read ends: its maker's
        # account may be gone (which empties changed_by), and carried over, the secret would outlive their access for
        # good, where ending it costs a new secret
        if by is None and not _damaged(db, pid) or by is not None and db.execute("""SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.user_id=?
                                       AND m.profile_id=? AND m.role IN ('owner', 'editor') AND u.disabled=0""", (by, pid)).fetchone():
            continue
        name = db.execute("SELECT username FROM users WHERE id=?", (by,)).fetchone()
        db.execute("DELETE FROM settings WHERE key=? AND profile_id=? AND user_id IS NULL", (KEY, pid))
        activity.log(db, "watch.secret", None, pid, {"ended": True, "maker": name["username"] if name else None},
                     actor=activity.ACCESS_ENDED)
        gone.append(pid)
    if gone:
        dbm.after_commit(db, lambda: publish(db))
    return gone


def rotate(db, pid, by):
    """Make a new secret for the profile (its first, or in place of the one it had). Inside the caller's
    transaction; call publish() after it commits. Returns the secret, the only time it's given out."""
    slot = _slot_for(db, pid)
    secret = secrets.token_urlsafe(32)
    # (changed: never the one before's, also in the same second or with the clock set back, as _carried goes by it)
    v = json.dumps({"secret": secret, "slot": slot, "created": dbm.now(), "by": by}, separators=(",", ":"))
    db.execute("""INSERT INTO settings(key, profile_id, user_id, value, sealed, changed, changed_by) VALUES(?, ?, NULL, NULL, ?, ?, ?)
                  ON CONFLICT(key, IFNULL(profile_id, 0), IFNULL(user_id, 0))
                  DO UPDATE SET sealed=excluded.sealed, changed=MAX(excluded.changed, changed + 1), changed_by=excluded.changed_by""",
               (KEY, pid, crypto.enc(v), dbm.now(), by))
    if slot == "":
        dbm.meta_set(db, RETIRED, str(dbm.now()))
    target = summary_path(slot)
    current = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()["watch_file"]
    if not _same(current, target):
        # the receiver's summary becomes the profile's watch file; Apple Health imports move beside it (watch_store)
        was_own = _same(current, watch_store.own_path(pid))
        watch_store._migrate_profile(db, pid)   # imports from before #24 kept as a layer first, so nothing is lost
        db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (target, pid))
        watch_store.rebuild(db, pid)
        if was_own:
            try:
                os.remove(watch_store.own_path(pid))
            except FileNotFoundError:
                pass
    return secret
