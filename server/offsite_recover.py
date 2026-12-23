"""Off-site backups (#156), slice 5: disaster recovery on a new machine, used by docker/setup.py recover-offsite.

This module has no database and never imports outside, settings, offsite_jobs, activity, accounts or main:
  - outside sets net.POLICY and net.PROXY at import time and its policy reads the database, which doesn't exist yet on
    a new machine;
  - opening a database in /data as root would make a file the app can't use.
Every request still goes through server/net.py (offsite_s3.Target under a net.Permit for the typed host alone), with
TLS checked and http:// only to a local address (offsite_s3's own rule). gateway() sets net's hooks for this one
process only, after every import; setup.py calls it once.

Order:
  1. refuse if the app is running (backup._app_is_running); asked again just before 4 and 5, as it may start meanwhile;
  2. contact the storage and list the folder (checks the sign-in before the phrase is asked);
  3. recover the data keys from the newest key envelope the phrase opens (or load the key file);
  4. write or append the key file atomically, mode 600, never dropping a line it had;
  5. download the chosen copy into a working folder, check its size, unseal it (every chunk authenticated), verify()
     it, bind its name to its manifest (offsite.check_name), and place it in the backups folder (never over a file).
"""
import base64, contextlib, datetime, math, os, shutil, sqlite3, tempfile, urllib.parse

from . import backup, crypto, net, offsite, offsite_s3, offsite_webdav

PURPOSE = "Off-site backups"   # matches outside.OFFSITE (pinned in tests/test_offsite_recover.py)
KINDS = ("s3", "webdav")       # slice 6 adds sftp
TARGET_ERRORS = (offsite_s3.S3Error, offsite_webdav.WebDAVError)
_WRONG_SIZE_SAID = {offsite_s3.S3Error.WRONG_SIZE, offsite_webdav.WebDAVError.WRONG_SIZE}
_GONE_SAID = {offsite_s3.S3Error.GONE, offsite_webdav.WebDAVError.GONE}
ENVELOPES_TRIED = 256          # at most this many key envelopes read when looking for one the phrase opens
ROOM = 2.2                     # free space needed, as a share of the copy's size (matches offsite_jobs.ROOM_GET)
RECORDS = ("events", "documents", "journal", "med_doses", "med_entries")   # tables whose rows are someone's records
KEY_HEADER = ("# Sanguity's encryption key. Back this file up somewhere other than the data: without it, the\n"
              "# records, documents and backups can't be read. One key per line; the first one encrypts.\n")


class Refused(Exception):
    """A recovery refusal, each the whole message."""
    RUNNING = "The app is running. Stop it first (docker compose stop app web receiver), then run this again."
    PROXY = "--proxy is a proxy's address, like http://proxy.lan:3128 or socks5://proxy.lan:1080."
    PROXY_ENV = ("{name} is set here, but it isn't a proxy's address, like http://proxy.lan:3128 or "
                 "socks5://proxy.lan:1080. Correct it or unset it, then run this again.")
    NO_ENVELOPE = ("There's no key envelope in that folder. Its copies were sent with the key file kept by hand, or "
                   "this isn't the folder on the recovery sheet: use the key file, or check the folder.")
    WRONG_WORDS = offsite.WrongPhrase.MESSAGE
    ENVELOPE_DAMAGED = ("Those words open no key envelope at this target, but one there is damaged or cut short, so the words may "
                        "still be right. Check them against the recovery sheet. If they are, use the key file from before, or bring "
                        "back the storage's own earlier copy of the envelope if it keeps one.")
    NO_KEY_FILE = "There's no key file at {path}. Put the key file there first, or use the recovery phrase."
    KEY_FILE_UNREADABLE = ("The key file at {path} can't be read, and this data folder holds records, so it was left "
                           "as it is. Mend it or move it aside, then run this again.")
    KEY_FILE_BAD = ("The key file at {path} can't be read, so it was left as it is. Mend it or put the right one there, "
                    "or use the recovery phrase, then run this again.")
    NO_COPIES = "There's no copy of a backup in that folder. Check the bucket and the folder against the recovery sheet."
    NO_COPIES_WEBDAV = ("There's no copy of a backup in that folder. Check the folder URL and the folder within it against "
                        "the recovery sheet.")
    NO_ROOM = "There isn't room in {folder} to bring that copy back: about {size} more is needed."
    DIFFERENT_HERE = "A different backup of that name is already here. ({folder})"   # matches offsite_jobs.Refused.DIFFERENT_HERE
    NO_KEY_HINT = " Use the recovery phrase, or the key file from before."
    STOPPED = "Stopped. Nothing more was written."
    WENT_WRONG = ("Something went wrong, so nothing more was written. Run it again; if it happens again, report it "
                  "with what you typed (never the secret key or the phrase).")


def size_said(n):
    """A byte count in plain words: MB (at least 1 MB), or GB past 1024 MB."""
    mb = n / (1 << 20)
    if mb > 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{max(1, math.ceil(mb))} MB"


def gateway(proxy=None):
    """Install net.py's hooks for this recovery process only. There is no database yet, so no switch or block exists,
    and the outbound proxy comes from --proxy or HTTPS_PROXY."""
    net.POLICY = lambda purpose, host: None       # no database here: no switch or block exists yet
    net.ADDRESS_POLICY = lambda ip: None          # no database here: no switch or block exists yet
    net.PROXY = lambda: proxy                     # no database here: proxy comes from --proxy or HTTPS_PROXY


def proxy_from(url, no_proxy="", refusal=Refused.PROXY):
    """A net.Proxy from url (http:// or socks5://, optional user:password@, host:port) and comma-separated no_proxy;
    None when url is empty. Raises Refused(refusal), never repeating url, for anything else."""
    if not url:
        return None
    u = None
    try:
        u = urllib.parse.urlsplit(url.strip())
        port = u.port
    except ValueError:
        port = None
    if (u is None or u.scheme not in ("http", "socks5") or not u.hostname or not port
            or not 1 <= port <= 65535 or u.path not in ("", "/") or u.query or u.fragment):
        raise Refused(refusal) from None
    user = urllib.parse.unquote(u.username) if u.username else ""
    password = urllib.parse.unquote(u.password) if u.password else ""
    bypass = tuple(b.strip().lower() for b in (no_proxy or "").split(",") if b.strip())
    return net.Proxy(u.scheme, u.hostname.lower(), port, user, password, bypass)


def proxy_from_env(proxy_arg=None):
    """The proxy from --proxy, else HTTPS_PROXY, else https_proxy, with bypass from NO_PROXY / no_proxy. One that isn't
    a proxy's address is refused by where it came from (PROXY, PROXY_ENV)."""
    no_proxy = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    if proxy_arg:
        return proxy_from(proxy_arg, no_proxy)
    upper = os.environ.get("HTTPS_PROXY")
    return proxy_from(upper or os.environ.get("https_proxy"), no_proxy,
                      Refused.PROXY_ENV.format(name="HTTPS_PROXY" if upper else "https_proxy"))


def target(values, access_key_id="", secret="", user=None):
    """An offsite_s3.Target or offsite_webdav.Target for values under a permit for the typed host alone."""
    kind = values.get("kind") or "s3"
    endpoint = values.get("endpoint") or ""
    prefix = values.get("prefix") or ""
    if kind == "webdav":
        _, host, _ = offsite_webdav._endpoint(endpoint)
        permit = net.Permit(PURPOSE, {host})
        return offsite_webdav.Target(permit, endpoint, prefix, user if user is not None else (values.get("user") or ""), secret,
                                     dated=False)   # (a copy is found by its name: a date isn't needed to bring it back)
    bucket = values.get("bucket") or ""
    region = values.get("region") or ""
    addressing = values.get("addressing") or "path"
    _, endpoint_host = offsite_s3._endpoint(endpoint)
    host = f"{bucket}.{endpoint_host}" if addressing == "virtual" else endpoint_host
    permit = net.Permit(PURPOSE, {host})
    return offsite_s3.Target(permit, endpoint, bucket, prefix, region, addressing, access_key_id, secret)


def keys_from(tgt, listing, entropy):
    """The data keys (newest first) from the key envelope in listing that entropy opens and was written last (its
    "updated"; of equal ones, the higher number). See newest_keys."""
    return newest_keys(tgt, listing, entropy)[0]


def newest_keys(tgt, listing, entropy):
    """(the data keys, when that envelope was written in epoch seconds): reads at most ENVELOPES_TRIED envelopes, highest
    number first, and takes the one that entropy opens and that was written last, not the highest-numbered. NO_ENVELOPE
    if there are none; if none opens, WRONG_WORDS, or ENVELOPE_DAMAGED when one was damaged or isn't an envelope's size."""
    names = offsite.envelope_names([i["name"] for i in listing])
    if not names:
        raise Refused(Refused.NO_ENVELOPE)
    best, damaged = None, False
    for name in names[:ENVELOPES_TRIED]:
        blob = None
        try:
            blob = tgt.read(name, most=offsite._ENVELOPE_MOST)
        except TARGET_ERRORS as e:
            if e.said in _WRONG_SIZE_SAID or e.said in _GONE_SAID:
                damaged = damaged or e.said in _WRONG_SIZE_SAID
                continue
            raise
        env = None
        try:
            env = offsite.open_envelope(blob, entropy)
        except offsite.WrongPhrase:
            pass
        except offsite.Refused:
            damaged = True
        if env is not None and (best is None or env["updated"] > best["updated"]):
            best = env
    if best is None:
        raise Refused(Refused.ENVELOPE_DAMAGED if damaged else Refused.WRONG_WORDS)
    return list(best["keys"]), best["updated"]


def holds_records(data_dir):
    """True when data_dir/sanguity.db exists and has a row in any of RECORDS (or can't be read, or has no events table,
    so we append instead of replacing). Opened read-only via URI so no file, -wal or -shm is ever created or changed."""
    if os.path.exists(os.path.join(data_dir, backup.UNDER_WAY)):   # a restore stopped part-way: they're in its folder aside
        return True
    db_path = os.path.join(data_dir, "sanguity.db")
    if not os.path.exists(db_path):
        return False
    wal_path = db_path + "-wal"
    try:
        if os.stat(wal_path).st_size > 0:
            return True
    except FileNotFoundError:
        pass
    except OSError:
        return True
    conn = None
    try:
        uri = "file:" + urllib.parse.quote(os.path.abspath(db_path)) + "?mode=ro&immutable=1"
        conn = sqlite3.connect(uri, uri=True)
        have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "events" not in have:   # not a database this knows how to look in
            return True
        return any(conn.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone() is not None for t in RECORDS if t in have)
    except sqlite3.Error:   # unreadable DB counts as holding records: appending never strands anything
        return True
    finally:
        if conn is not None:
            with contextlib.suppress(sqlite3.Error):
                conn.close()


def _aside_name(path):
    """data_key.before-recover, or -2, -3... when that name is already taken."""
    cand = path + ".before-recover"
    if not os.path.lexists(cand):
        return cand
    n = 2
    while os.path.lexists(f"{cand}-{n}"):
        n += 1
    return f"{cand}-{n}"


def _copy_aside(path, aside):
    """path's bytes in aside, a new file (O_EXCL, mode 600), on disk before path is replaced. Copied, not linked: some
    folders hold no hard links. Nothing is left of one that fails; a kill leaves path as it was, and the next aside
    takes the next name."""
    with open(path, "rb") as f:
        data = f.read()
    fd = os.open(aside, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.remove(aside)
        raise
    crypto._sync_folder(aside)


def _write_atomic(path, text):
    """Write text to path + .tmp (O_EXCL, mode 600) and replace path atomically with crypto.replace_synced. One a kill
    left there first (here, or in crypto.add_key) is removed: it never became the key file, so nothing is sealed with
    a key only it has."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with contextlib.suppress(FileNotFoundError):
        os.remove(tmp)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    f = os.fdopen(fd, "w", encoding="ascii")
    try:
        f.write(text)
        crypto.replace_synced(f, tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            f.close()
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)
        raise


def _read_lines(path):
    """(raw lines without trailing newline, decoded 32-byte keys in order) from an existing key file;
    raises ValueError if unreadable or malformed."""
    with open(path, "r", encoding="ascii") as f:
        text = f.read()
    lines = text.splitlines()
    keys = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k = base64.b64decode(s.encode("ascii"), validate=True)
        if len(k) != 32:
            raise ValueError("not a 32-byte key")
        keys.append(k)
    return lines, keys


def write_keys(path, keys, records):
    """Write or append the recovered data keys (newest first) to path, atomically, mode 600, never dropping a line.
    Returns (action, count, aside):
      - ("written", n, None): no key file existed;
      - ("replaced", n, aside): existed and no records; old file copied to aside first;
      - ("appended", n, None): existed and holds records; new keys added after the current lines;
      - ("unchanged", 0, None): existed and holds records, and already contains every recovered key."""
    key_lines = [base64.b64encode(bytes(k)).decode("ascii") for k in keys]
    if not os.path.exists(path):
        _write_atomic(path, KEY_HEADER + "\n".join(key_lines) + "\n")
        return "written", len(keys), None
    if not records:
        aside = _aside_name(path)
        _copy_aside(path, aside)
        _write_atomic(path, KEY_HEADER + "\n".join(key_lines) + "\n")
        return "replaced", len(keys), aside
    try:
        lines, existing = _read_lines(path)
    except (OSError, ValueError):
        lines, existing = None, None
    if lines is None:
        raise Refused(Refused.KEY_FILE_UNREADABLE.format(path=path)) from None
    have = set(existing)
    add = [base64.b64encode(bytes(k)).decode("ascii") for k in keys if bytes(k) not in have]
    if not add:
        return "unchanged", 0, None
    _write_atomic(path, "\n".join(lines + add) + "\n")
    return "appended", len(add), None


def copies(listing):
    """The backup copies in listing (names matching offsite.NAME), newest first by backup name,
    each {"name": backup_name, "size": size, "at": at}."""
    out = []
    for item in listing:
        name = item.get("name")
        if offsite.NAME.fullmatch(name or "") and copy_when(offsite.backup_name(name)) != offsite.backup_name(name):   # (one whose name is no real time isn't a copy)
            out.append({"name": offsite.backup_name(name), "size": item["size"], "at": item["at"]})
    out.sort(key=lambda c: c["name"], reverse=True)
    return out


def copy_when(name):
    """YYYY-MM-DD HH:MM:SS from a backup name's timestamp."""
    m = offsite._STAMP.fullmatch(name)
    if not m:
        return name
    try:
        return datetime.datetime.strptime(m.group(1), "%Y%m%d-%H%M%S").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:   # (a name of a backup's shape with no such time)
        return name


def said_when(at):
    """A key envelope's time (epoch seconds, UTC) as "on YYYY-MM-DD at HH:MM UTC"."""
    try:
        return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).strftime("on %Y-%m-%d at %H:%M UTC")
    except (ValueError, OverflowError, OSError):
        return "at a time that can't be shown"


def bring(tgt, copy, folder, keys, progress=None, on_open=None):
    """Download copy into a temp folder in folder, check room (ROOM * size), check size equals listing's, unseal with
    keys (every chunk authenticated), verify(), check_name(), and place at folder/name (never over a file).
    Returns "placed" or "same"; raises Refused(NO_ROOM / DIFFERENT_HERE / NO_KEY+hint), offsite_s3.S3Error,
    offsite.Refused, net.Refused or backup.BackupError. Always cleans up the temp folder."""
    name, size = copy["name"], copy["size"]
    need = ROOM * size
    free = shutil.disk_usage(folder).free
    if free < need:
        raise Refused(Refused.NO_ROOM.format(folder=folder, size=size_said(need - free)))
    obj = offsite.object_name(name)
    work = tempfile.mkdtemp(prefix=backup.OFFSITE_WORK, dir=folder)
    try:
        got = os.path.join(work, obj)
        tgt.get(obj, got, progress, most=size)
        if os.path.getsize(got) != size:
            err_cls = offsite_webdav.WebDAVError if isinstance(tgt, offsite_webdav.Target) else offsite_s3.S3Error
            raise err_cls(err_cls.WRONG_SIZE)
        if on_open is not None:
            on_open()
        local = os.path.join(work, name)
        no_key = False
        try:
            offsite.unseal_file(got, local, data_keys=keys)
        except offsite.Refused as e:
            if str(e) == offsite.Refused.NO_KEY:
                no_key = True
            else:
                raise
        if no_key:
            raise offsite.Refused(offsite.Refused.NO_KEY + Refused.NO_KEY_HINT) from None
        os.remove(got)
        manifest = backup.verify(local)
        offsite.check_name(name, manifest)
        placed = offsite.place(local, os.path.join(folder, name))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if placed == "different":
        raise Refused(Refused.DIFFERENT_HERE.format(folder=folder))
    return placed
