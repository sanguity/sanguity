#!/usr/bin/env python3
"""Setup for the Docker install. Runs as the one-shot "setup" service before the app starts.

  docker compose up -d --build                   every start: secrets and folders, then the built data
  docker compose run --rm setup                  rebuild the data after adding new exports (what follows `setup`
                                                 replaces its command: the whole of it, as for new-key, or nothing)
  docker compose run --rm setup python3 -I /app/docker/setup.py recover-offsite [--proxy URL]
                                                 a new machine from off-site copies (#156): the key back from the
                                                 recovery phrase (or the key file), then one copy brought back to
                                                 /backups to restore. Asks its questions one at a time.

Data: with a sources.json next to compose.yaml, the records are built from your exports (RECORDS_DIR) into
DATA_DIR/build; the app loads that build into the first profile (and again after each rebuild). Without one, the
install starts empty: the first account's profile has no records, and the getting-started guide opens (#1101). The
fictional demo is a profile of its own, added on request (setup's "Add a demo profile", or Settings → Install →
General → Demo profile; server/demo.py). An install whose build is the demo from before #1101 keeps it, regenerated on
each start so its dates stay current. A settings.json next to compose.yaml (see settings.example.json) gives the
build's profile its first settings, once; after that they're changed in the app.

Accounts live in the app's database. The first one is created in the browser with the setup code the app prints
(docker compose logs app); after that, admins add accounts under Settings → Install → Accounts. To recover a lost password:
  docker compose exec app python -m server.manage reset-password USERNAME
"""
import errno, json, os, secrets, stat, subprocess, sys, tempfile

sys.stdout.reconfigure(line_buffering=True)   # keep our messages in order with the build/demo scripts' output

APP = os.environ.get("SANGUITY_APP", "/app")   # container paths; overridable for running outside Docker
WWW = os.path.join(APP, "www")
# The released image (compose.release.yaml, deploy/) has no checkout: secrets and your sources.json,
# settings.json and corrections.json live in folders of their own
AUTH = os.environ.get("SANGUITY_AUTH") or os.path.join(APP, "auth")
CONFIG = os.environ.get("SANGUITY_CONFIG") or APP
DATA = os.environ.get("SANGUITY_DATA", "/data")
os.environ.setdefault("SANGUITY_KEY_FILE", os.path.join(AUTH, "data_key"))
os.environ.setdefault("SANGUITY_DATA", DATA)
sys.path.insert(0, APP)
from server import crypto   # noqa: E402  (the app's own encryption, so the build is stored like the app stores it)
BUILD = os.path.join(DATA, "build")
BACKUPS = os.environ.get("SANGUITY_BACKUPS", "/backups")
WATCH = os.environ.get("SANGUITY_WATCH", "/watch")
RECORDS = os.environ.get("SANGUITY_RECORDS", "/srv/records")
UID, GID = int(os.environ.get("PUID", "1000")), int(os.environ.get("PGID", "1000"))


def own(path):
    """Files written here run as root inside the container; hand them to PUID:PGID on the host. A link is never
    followed: it is handed over itself, whatever it points at stays as it is."""
    try:
        os.chown(path, UID, GID, follow_symlinks=False)
    except (OSError, AttributeError):   # AttributeError: no chown when run outside Docker on Windows
        pass


def own_top(path):
    """A folder that is a mount of the container (DATA, BACKUPS...): it may be a link on the host, which is outside."""
    try:
        os.chown(path, UID, GID)
    except (OSError, AttributeError):
        pass


# Setup opens the install's folders by their own names only, and says so when one is a link. Inside DATA, WATCH,
# BACKUPS (and the key folder on Unraid) each folder is opened from the one above it. The mounts themselves (the top
# of each) may be links on the host.
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

ODD = ("{path} is a link or a file where a folder belongs, so setup stopped before it changed anything there. If you "
       "linked it on purpose (to a disk of its own, say), mount that disk's folder at {mount} in the compose file "
       "instead of linking; otherwise remove {path}. Then start again.")


def open_root(path):
    os.makedirs(path, exist_ok=True)
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY)


def open_sub(parent, name, shown, make=True):
    """The folder `name` inside the open folder `parent`, made when it isn't there, handed to PUID:PGID. Stops, in
    words, when a link or a file is there instead."""
    if make:
        try:
            os.mkdir(name, dir_fd=parent)
        except FileExistsError:
            pass
    try:
        fd = os.open(name, DIR, dir_fd=parent)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):   # a link, or a file
            sys.exit(ODD.format(path=shown, mount=shown))
        sys.exit(f"{shown} couldn't be opened ({e.strerror}), so setup stopped before it changed anything there. Check "
                 "that the folder can be reached and that PUID and PGID may use it. Then start again.")
    try:
        os.fchown(fd, UID, GID)
    except (OSError, AttributeError):
        pass
    return fd


def regular(parent, name):
    """(an open handle, its stat) for the plain file `name` in the open folder `parent`, or None: a link, a pipe, a
    device, a folder or nothing is never opened for reading (a pipe would hold setup up for good)."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except OSError:
        return None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None
    return fd, st


def put_at(parent, name, data, mode=0o600, times=None):
    """data written as a file of its own, then renamed over `name` in the open folder `parent`: the new file is made
    under a fresh name (never opened if it is there already, never through a link), on disk before it takes the place,
    and a link or file that was at `name` is replaced, not written through."""
    tmp = f"{name}.{secrets.token_hex(6)}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            try:
                os.fchown(f.fileno(), UID, GID)
            except OSError:
                pass
            if times:
                os.utime(f.fileno(), ns=times)
            os.fsync(f.fileno())
        os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=parent)
        except OSError:
            pass
        raise
    try:
        os.fsync(parent)
    except OSError:
        pass


def plain_at(parent, name):
    """What a build file holds, in plaintext (sealed or not), or None when there is none or it can't be read."""
    got = regular(parent, name)
    if got is None:
        return None
    try:
        return crypto.read_file(f"/proc/self/fd/{got[0]}")   # (the file already opened, not the name again)
    except (OSError, ValueError, crypto.KeyError_):
        return None
    finally:
        os.close(got[0])


def remove_at(parent, name):
    try:
        os.unlink(name, dir_fd=parent)
    except (FileNotFoundError, IsADirectoryError):
        pass


def walk_at(top):
    """(folder handle, name) of every file below the open folder `top`; folders are entered by handle, links are
    never entered (a file is listed only when it is a plain one). Handles opened here are closed as it goes on."""
    for e in list(os.scandir(top)):
        try:
            if e.is_dir(follow_symlinks=False):
                try:
                    sub = os.open(e.name, DIR, dir_fd=top)
                except OSError:   # (swapped for a link meanwhile)
                    continue
                try:
                    yield from walk_at(sub)
                finally:
                    os.close(sub)
            elif e.is_file(follow_symlinks=False):
                yield top, e.name
        except OSError:
            continue


def own_tree(top):
    """top's contents handed to PUID:PGID, links themselves and not what they point at, each file by its handle's name."""
    def each(fd):
        for e in list(os.scandir(fd)):
            try:
                if e.is_file(follow_symlinks=False) and os.lstat(e.name, dir_fd=fd).st_nlink > 1:
                    continue   # (a file with another name elsewhere is left as it is)
                os.chown(e.name, UID, GID, dir_fd=fd, follow_symlinks=False)
                if e.is_dir(follow_symlinks=False):
                    sub = os.open(e.name, DIR, dir_fd=fd)
                    try:
                        each(sub)
                    finally:
                        os.close(sub)
            except (OSError, AttributeError):
                continue
    each(top)


def write(path, text, mode=0o600):
    """A small file of the folder it is in (the key folder's), made under a fresh name and renamed over path."""
    folder = os.open(os.path.dirname(path) or ".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        put_at(folder, os.path.basename(path), text.encode("utf-8"), mode)
    finally:
        os.close(folder)


def folders():
    """The folders of an install, made when they're not there, and handed to PUID:PGID. keys: per-profile secrets (#46);
    the data folder's web/, the one folder of it nginx's container mounts, where the app writes the URL base (#1548):
    made here, before the app and web start, so Docker doesn't make it as root."""
    for d in (AUTH, DATA, BACKUPS, WATCH):
        os.makedirs(d, exist_ok=True)
        own_top(d)
    data, watch = os.open(DATA, os.O_RDONLY | os.O_DIRECTORY), os.open(WATCH, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.close(open_sub(data, "build", BUILD))
        os.close(open_sub(data, "web", os.path.join(DATA, "web")))
        os.close(open_sub(watch, "public", os.path.join(WATCH, "public")))
        os.close(open_sub(watch, "keys", os.path.join(WATCH, "keys")))
    finally:
        os.close(data)
        os.close(watch)
    mailbox()


def secrets_and_dirs():
    folders()
    ws = os.path.join(AUTH, "watch_secret")
    if not os.path.isfile(ws):
        write(ws, secrets.token_hex(32) + "\n")
        print("Created the watch receiver secret (auth/watch_secret); the phone app signs its uploads with it.")
    key = os.environ["SANGUITY_KEY_FILE"]
    # empty beside a database, it lost the key the records were written with: the app asks for that one back
    # (server/atrest.py check_key), and a new one here would be backed up in its place
    lost = os.path.isfile(key) and not os.path.getsize(key) and os.path.exists(os.path.join(DATA, "sanguity.db"))
    if not lost and crypto.make_key_file(key, own):
        print("Created the encryption key (auth/data_key). Back it up somewhere other than the data folder and its "
              "backups: without it, the records can't be read.")
    old = [n for n in ("htpasswd", "token.conf") if os.path.isfile(os.path.join(AUTH, n))]
    if old:   # the single shared login is gone; accounts are in the app's database now
        print(f"Note: auth/{' and auth/'.join(old)} from the old single login are no longer used and can be deleted.")


MAILBOX_ODD = ("DATA_DIR/updater isn't a folder (a link or a file is there), so it was left as it is. One-click updates "
               "need it to be a folder: remove it, and setup makes it again.")


def mailbox():
    """(#1598) DATA_DIR/updater, the folder the app and the optional updater share (protocol 1: server/updater.py,
    docker/updater.py): PUID's, chmod 700, so only the app's user and root reach it. Made here, before the app and the
    updater start, so Docker doesn't make it as root; put right again at each start. A link or a file at that name is
    left as it is, never followed."""
    p = os.path.join(DATA, "updater")
    try:
        os.mkdir(p, 0o700)
    except FileExistsError:
        pass
    try:
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:   # ELOOP: a link; ENOTDIR: a file
        print(MAILBOX_ODD)
        return
    try:
        os.fchmod(fd, 0o700)   # (while it may still be root's: then FOWNER isn't needed)
        try:
            os.fchown(fd, UID, GID)
        except OSError:   # (run outside Docker as another user: it stays that user's own, as own() leaves a file)
            pass
    finally:
        os.close(fd)


def is_demo(text):
    """Whether data.json's plaintext (None: there is none) is the fictional demo's."""
    try:
        return json.loads(text).get("source", "").startswith("Sanguity demo")
    except (TypeError, ValueError, AttributeError, RecursionError):
        return False


def put_sealed(parent, name, plain, times=None):
    put_at(parent, name, crypto.seal(plain), times=times)


def there(parent, name):
    """Whether anything, a link included, has this name in the open folder."""
    try:
        os.lstat(name, dir_fd=parent)
        return True
    except OSError:
        return False


def seal_build(build):
    """Encrypt what the build scripts wrote in plaintext (the app reads either, but stores only sealed files). Each file
    keeps its times (#1544): they are the build's version (server/profiles.py build_version), which sealing doesn't change.
    Links are left alone, and a file is read and replaced through its folder's handle, so it is never another file."""
    for folder, n in walk_at(build):
        if n.endswith(".tmp"):
            continue
        got = regular(folder, n)
        if got is None:
            continue
        fd, st = got
        try:
            if crypto.needs_resealing(os.read(fd, 8)):
                plain = crypto.read_file(f"/proc/self/fd/{fd}")
            else:
                continue
        finally:
            os.close(fd)
        put_sealed(folder, n, plain, times=(st.st_atime_ns, st.st_mtime_ns))


def records_form(text):
    """data.json's plaintext without the time it was built, as JSON in one form; None when there's none or it can't be read."""
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            data.pop("built", None)
        return json.dumps(data, sort_keys=True)   # (1 and 1.0, or 1 and true, are equal in Python but not here)
    except (TypeError, ValueError, RecursionError):   # (then written again, as before)
        return None


def put(parent, name, text):
    """(#1544) A build file written again only when what it holds changes, so its times, the build's version, stay."""
    if plain_at(parent, name) != text:
        put_sealed(parent, name, text)


def run(cmd, env=None):
    r = subprocess.run(cmd, env={**os.environ, **(env or {})})
    if r.returncode:
        sys.exit(r.returncode)


def install_tree(src, dst, shown, seal=lambda name: True):
    """What the build scripts wrote under src (a folder of this container's own, where nobody else can write) put into
    the open folder dst one file at a time: each under a fresh name and renamed into place, each folder by its handle,
    a link or file where a folder belongs refused in words. data.json goes last: the app loads the build when it changes."""
    for n in sorted(os.listdir(src), key=lambda n: (n == "data.json", n)):
        p = os.path.join(src, n)
        if os.path.isdir(p) and not os.path.islink(p):
            sub = open_sub(dst, n, os.path.join(shown, n))
            try:
                install_tree(p, sub, os.path.join(shown, n), seal)
            finally:
                os.close(sub)
        elif os.path.isfile(p) and not os.path.islink(p):
            with open(p, "rb") as f:
                body = f.read()
            put_at(dst, n, crypto.seal(body) if seal(n) else body)


def build_data():
    data_root, watch_root = os.open(DATA, os.O_RDONLY | os.O_DIRECTORY), os.open(WATCH, os.O_RDONLY | os.O_DIRECTORY)
    try:
        build = open_sub(data_root, "build", BUILD)
        try:
            public = open_sub(watch_root, "public", os.path.join(WATCH, "public"))
            try:
                build_in(build, public)
            finally:
                os.close(public)
        finally:
            os.close(build)
    finally:
        os.close(data_root)
        os.close(watch_root)


def build_in(build, public):
    """The build into the open folder `build`. The scripts write into a folder of this container's own, never into one
    the app's user can write: it's put into the build from there."""
    sources = os.path.join(CONFIG, "sources.json")
    legacy = os.path.join(WWW, "data.json")   # where data lived before accounts; nginx no longer serves it
    remove_at(build, "data.json.tmp")   # (what an earlier version left)
    current = plain_at(build, "data.json")
    if os.path.isfile(sources):
        with tempfile.TemporaryDirectory(prefix="sanguity-build-") as stage:
            out = os.path.join(stage, "data.json")
            run([sys.executable, "-I", os.path.join(APP, "build.py"), "--config", sources, "--out", out],
                {"RECORDS_ROOT": RECORDS})
            with open(out, "rb") as f:
                new = f.read()
        form = records_form(new)
        if form is None or form != records_form(current):   # the same records (#1544): the build keeps its file, so the app doesn't load it again
            put_sealed(build, "data.json", new)
    elif not there(build, "data.json") and os.path.isfile(legacy) and not is_demo(crypto.read_file(legacy)):
        put_sealed(build, "data.json", crypto.read_file(legacy))
        print("Moved your existing www/data.json into the app's data folder. You can delete www/data.json.")
    elif is_demo(current):
        # the demo as the build, from before #1101: regenerated on each start so its dates stay current; real watch
        # data is never overwritten. A fresh install never gets it (the demo is a profile of its own, on request)
        real_watch = any(os.path.exists(os.path.join(WATCH, n)) for n in ("watch.db", "raw"))
        with tempfile.TemporaryDirectory(prefix="sanguity-demo-") as stage:
            made, watch = os.path.join(stage, "build"), os.path.join(stage, "watch")
            run([sys.executable, "-I", os.path.join(APP, "demo", "generate.py"), made, *([] if real_watch else ["--watch", watch])])
            install_tree(made, build, BUILD)
            if not real_watch and os.path.isdir(watch):
                install_tree(watch, public, os.path.join(WATCH, "public"), seal=lambda n: n == "daily.json")
        print("No sources.json found: showing the fictional demo data this install started with. See sources.example.json "
              "to use your own records.")
    elif not there(build, "data.json"):
        print("No sources.json found: starting empty. Records are added in the app (the getting-started guide opens "
              "first), or from your exports with a sources.json (see sources.example.json). To look around first, add "
              "a demo profile: it's offered as you create the first account, and under Settings → Install → General.")
    else:
        print("Built data exists and there is no sources.json; leaving it as it is.")
    # first settings for a profile newly linked to this build (settings.json next to compose.yaml, or the old www/ one);
    # the app never applies it over settings changed on its Settings page (server/settings.py)
    if not is_demo(plain_at(build, "data.json")):   # the demo writes its own
        src = next((p for p in (os.path.join(CONFIG, "settings.json"), os.path.join(WWW, "settings.json")) if os.path.isfile(p)), None)
        if src:
            put(build, "settings.json", crypto.read_file(src))
        else:
            remove_at(build, "settings.json")   # settings.json was removed (settings made in the app stay)
    # corrections.json next to compose.yaml, from before #33 and #39: the app moves its event corrections into edits
    # and its milestones into settings once, at start-up (server/edits.py, server/milestones.py)
    if os.path.isfile(os.path.join(CONFIG, "corrections.json")):
        put(build, "corrections.json", crypto.read_file(os.path.join(CONFIG, "corrections.json")))
    else:
        remove_at(build, "corrections.json")
    seal_build(build)
    own_tree(build)
    for n in os.listdir(public):
        got = regular(public, n)
        if n == "daily.json" and got is not None:   # the demo's, written in plaintext
            try:
                if not crypto.file_is_encrypted(f"/proc/self/fd/{got[0]}"):
                    put_sealed(public, n, crypto.read_file(f"/proc/self/fd/{got[0]}"))
            finally:
                os.close(got[0])
        elif got is not None:
            os.close(got[0])
        try:
            os.chown(n, UID, GID, dir_fd=public, follow_symlinks=False)
        except (OSError, AttributeError):
            pass


def _ask(prompt, secret=False):
    if secret and sys.stdin.isatty():
        import getpass
        return getpass.getpass(prompt)
    if secret:
        print(prompt, end="", flush=True)
    line = sys.stdin.readline()
    if line == "":
        raise EOFError()
    return line.rstrip("\r\n")


def _ask_place(kind="s3"):
    if kind == "webdav":
        endpoint = _ask("Folder URL (like https://cloud.example.com/remote.php/dav/files/alice): ").strip()
        prefix = _ask("Folder within it (Enter for sanguity): ").strip() or "sanguity"
        user = _ask("User name: ").strip()
        return {"kind": "webdav", "endpoint": endpoint, "prefix": prefix, "user": user}
    endpoint = _ask("Address (like https://s3.us-west-004.backblazeb2.com): ").strip()
    region = _ask("Region (Enter for us-east-1; auto for Cloudflare R2): ").strip()
    bucket = _ask("Bucket: ").strip()
    prefix = _ask("Folder within it (Enter for sanguity): ").strip() or "sanguity"
    addressing = (_ask("Addressing, path or virtual (Enter for path): ").strip().lower() or "path")
    return {"kind": "s3", "endpoint": endpoint, "region": region, "bucket": bucket, "prefix": prefix, "addressing": addressing}


def recover_offsite(argv):
    """Interactive disaster recovery from off-site copies (#156). Never imports outside, settings or offsite_jobs."""
    import argparse
    ap = argparse.ArgumentParser(prog="setup.py recover-offsite", add_help=True)
    ap.add_argument("--proxy", default=None, help="Outbound proxy URL (http:// or socks5://)")
    args = ap.parse_args(argv)
    # Test hook (read only when set): writes sorted(sys.modules) at exit so tests verify no DB/outside imports (R2).
    report_path = os.environ.get("SANGUITY_TEST_REPORT")
    from server import backup, config as appconfig, net, offsite, offsite_recover, offsite_s3, offsite_webdav
    appconfig.DATA_DIR = DATA
    exit_code = 1
    try:
        try:
            try:
                proxy = offsite_recover.proxy_from_env(args.proxy)
            except offsite_recover.Refused as e:
                print(str(e))
                exit_code = 2
                return 2
            offsite_recover.gateway(proxy)
            if backup._app_is_running():
                print(offsite_recover.Refused.RUNNING)
                return 1
            folders()
            print("Recovering Sanguity from off-site copies. You need the storage's sign-in, and the recovery phrase "
                  "or the key file. The recovery sheet says where the copies are. Nothing is changed until the key is "
                  "found; Ctrl-C stops at any question.")
            kind = None
            for attempt in range(3):
                ans = _ask("Storage kind, s3 or webdav (Enter for s3): ").strip().lower() or "s3"
                if ans in offsite_recover.KINDS:
                    kind = ans
                    break
                print("Type s3 or webdav.")
            if kind is None:
                return 1
            tgt = None
            values = None
            for attempt in range(3):
                values = _ask_place(kind)
                if kind == "webdav":
                    secret = _ask("Password or app password (not shown as you type): ", secret=True)
                    key_id = ""
                else:
                    key_id = _ask("Access key ID: ").strip()
                    secret = _ask("Secret key (not shown as you type): ", secret=True)
                try:
                    tgt = offsite_recover.target(values, key_id, secret)
                    break
                except (*offsite_recover.TARGET_ERRORS, ValueError) as e:
                    print(str(e))
                    if attempt == 2:
                        return 1
            if tgt is None:
                return 1
            print(f"Contacting {tgt.host} ({offsite_recover.PURPOSE})…")
            listing = tgt.list()
            found = offsite_recover.copies(listing)
            print(f"Reached it: {len(found)} {'copy' if len(found) == 1 else 'copies'} there.")
            key_file = os.environ["SANGUITY_KEY_FILE"]
            keys = None
            used_phrase = False
            for attempt in range(3):
                phrase = _ask(f"Recovery phrase: its 10 words (not shown as you type), or just Enter to use the key file "
                              f"at {key_file}: ", secret=True)
                if not phrase.strip():
                    print(f"Using the key file at {key_file}.")
                    if not os.path.isfile(key_file):
                        print(offsite_recover.Refused.NO_KEY_FILE.format(path=key_file))
                        return 1
                    try:
                        _, ring = crypto.Keyring(key_file).load()
                        keys = list(ring.values())
                    except crypto.KeyError_:
                        print(offsite_recover.Refused.KEY_FILE_BAD.format(path=key_file))
                        return 1
                    break
                try:
                    entropy = offsite.entropy_of(phrase)
                except offsite.PhraseError as e:
                    print(str(e) + (" Try again." if attempt < 2 else ""))
                    if attempt == 2:
                        return 1
                    continue
                try:
                    keys, envelope_at = offsite_recover.newest_keys(tgt, listing, entropy)
                    used_phrase = True
                    break
                except offsite_recover.Refused as e:
                    if str(e) == offsite_recover.Refused.WRONG_WORDS and attempt < 2:
                        print(str(e) + " Try again.")
                        continue
                    print(str(e))
                    return 1
            if used_phrase:
                print(f"The newest key envelope at the storage was written {offsite_recover.said_when(envelope_at)}.")
                records = offsite_recover.holds_records(DATA)
                if backup._app_is_running():   # (started while the questions were answered)
                    print(offsite_recover.Refused.RUNNING)
                    return 1
                action, count, aside = offsite_recover.write_keys(key_file, keys, records)
                own(key_file)
                if aside:
                    own(aside)
                s = "" if count == 1 else "s"
                if action == "written":
                    print(f"Wrote the recovered key file to {key_file}: {count} key{s}, the newest first.")
                elif action == "replaced":
                    print(f"Wrote the recovered key file to {key_file}: {count} key{s}, the newest first. "
                          f"The key file that was there is kept as {aside}.")
                elif action == "appended":
                    print(f"This data folder holds records, so its own key stays first: added {count} recovered key{s} "
                          f"after it in {key_file}. The app encrypts again with its own key when it starts after the restore.")
                else:
                    print(f"The key file at {key_file} already holds every key the envelope has.")
                if os.path.isfile(key_file):
                    try:
                        _, ring = crypto.Keyring(key_file).load()
                        keys = list(keys) + [k for k in ring.values() if k not in keys]
                    except crypto.KeyError_:
                        pass   # (already wrote recovered keys above; keep them)
            if not found:
                print(offsite_recover.Refused.NO_COPIES_WEBDAV if kind == "webdav" else offsite_recover.Refused.NO_COPIES)
                return 1
            print("Copies at the storage, newest first:")
            for i, c in enumerate(found, 1):
                when = offsite_recover.copy_when(c["name"])
                print(f"{i:>3}  {when}  {offsite_recover.size_said(c['size'])}")
            choice = None
            for attempt in range(3):
                ans = _ask("Which copy? (Enter for 1, the newest): ").strip()
                if ans == "":
                    choice = found[0]
                    break
                if ans.isascii() and ans.isdigit() and 1 <= int(ans) <= len(found):
                    choice = found[int(ans) - 1]
                    break
                print(f"Type a number from 1 to {len(found)}.")
            if choice is None:
                return 1
            if backup._app_is_running():
                print(offsite_recover.Refused.RUNNING)
                return 1
            when = offsite_recover.copy_when(choice["name"])
            last_pct = [-10]

            def progress(done, total):
                if not total:
                    return
                pct = min(100, int(100 * done / total) // 10 * 10)
                if pct >= last_pct[0] + 10 or (pct == 100 and last_pct[0] < 100):
                    last_pct[0] = pct
                    if sys.stdin.isatty():
                        print(f"\rDownloading {when}: {pct}%", end="" if pct < 100 else "\n", flush=True)
                    else:
                        print(f"Downloading {when}: {pct}%", flush=True)

            placed = offsite_recover.bring(tgt, choice, BACKUPS, keys, progress=progress,
                                           on_open=lambda: print("Opening it and checking every part…"))
            name = choice["name"]
            if placed == "placed":
                own(os.path.join(BACKUPS, name))
                print(f"Brought back {name} to {BACKUPS}: it's a backup on this machine now.")
            else:
                print(f"{name} is already in {BACKUPS}, unchanged.")
            print("Next, restore it with the app stopped, then start Sanguity:\n"
                  "  docker compose stop app web receiver\n"
                  f"  docker compose run --rm --no-deps app python -m server.manage restore /backups/{name}\n"
                  "  docker compose up -d\n"
                  "On TrueNAS, Unraid and CasaOS: README → Off-site copies → Recovering on a new machine.")
            exit_code = 0
            return 0
        except EOFError:
            print(offsite_recover.Refused.STOPPED)
            return 1
        except KeyboardInterrupt:
            print("\n" + offsite_recover.Refused.STOPPED)
            exit_code = 130
            return 130
        except (offsite_recover.Refused, *offsite_recover.TARGET_ERRORS, offsite.Refused, net.Refused, backup.BackupError) as e:
            print(str(e))
            return 1
        except Exception:   # weakened: never a traceback or its words on the operator's screen
            print(offsite_recover.Refused.WENT_WRONG)
            return 1
    finally:
        if report_path:
            with open(report_path, "w", encoding="utf-8") as rf:
                json.dump(sorted(sys.modules), rf)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"
    if UID == 0:   # (#1548) the services run without capabilities: as root they couldn't hand work on (nginx)
        sys.exit("Set PUID to a user other than root (in .env, for example 1000).")
    if cmd == "password":
        sys.exit("Logins are accounts in the app now. To reset one:\n"
                 "  docker compose exec app python -m server.manage reset-password USERNAME")
    elif cmd == "new-key":   # rotation: a new first key; the app re-encrypts with it when it next starts
        crypto.add_key(os.environ["SANGUITY_KEY_FILE"])
        own(os.environ["SANGUITY_KEY_FILE"])
        print("Added a new encryption key to auth/data_key (the first line). Restart the app and the watch receiver\n"
              "(docker compose restart app receiver): each re-encrypts its files with the new key as it starts. Once\n"
              "docker compose logs app receiver shows both have started, the old key's line can go (backups made\n"
              "before still need it).")
    elif cmd == "recover-offsite":
        sys.exit(recover_offsite(sys.argv[2:]))
    elif cmd == "rebuild":
        secrets_and_dirs()
        build_data()
    elif cmd == "start":
        secrets_and_dirs()
        build_data()
    else:
        sys.exit(__doc__)
