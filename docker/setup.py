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
import json, os, secrets, shutil, subprocess, sys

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
    """Files written here run as root inside the container; hand them to PUID:PGID on the host."""
    try:
        os.chown(path, UID, GID)
    except (OSError, AttributeError):   # AttributeError: no chown when run outside Docker on Windows
        pass


def own_tree(top):
    own(top)
    for root, dirs, files in os.walk(top):
        for n in dirs + files:
            own(os.path.join(root, n))


def write(path, text, mode=0o600):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        os.chmod(tmp, mode)
        own(tmp)
        crypto.replace_synced(f, tmp, path)   # (on disk before it's renamed, #1523)


def folders():
    # keys: per-profile secrets (#46); the data folder's web/, the one folder of it nginx's container mounts, where the
    # app writes the URL base (#1548): made here, before the app and web start, so Docker doesn't make it as root
    for d in (AUTH, DATA, BUILD, BACKUPS, WATCH, os.path.join(WATCH, "public"), os.path.join(WATCH, "keys"), os.path.join(DATA, "web")):
        os.makedirs(d, exist_ok=True)
        own(d)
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


def is_demo(path):
    try:
        return json.loads(crypto.read_file(path)).get("source", "").startswith("Sanguity demo")
    except (OSError, ValueError, crypto.KeyError_):
        return False


def seal_build():
    """Encrypt what the build scripts wrote in plaintext (the app reads either, but stores only sealed files). Each file
    keeps its times (#1544): they are the build's version (server/profiles.py build_version), which sealing doesn't change."""
    for root, dirs, files in os.walk(BUILD):
        for n in files:
            p = os.path.join(root, n)
            if n.endswith(".tmp"):
                continue
            with open(p, "rb") as f:
                head, st = f.read(8), os.fstat(f.fileno())
            if crypto.needs_resealing(head):
                crypto.write_file(p, crypto.read_file(p))
                os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))


def holds(path, records=False):
    """What a build file holds, in plaintext, or None when there's none or it can't be read. records: data.json's,
    without the time it was built, as JSON in one form."""
    try:
        text = crypto.read_file(path)
        if not records:
            return text
        data = json.loads(text)
        if isinstance(data, dict):
            data.pop("built", None)
        return json.dumps(data, sort_keys=True)   # (1 and 1.0, or 1 and true, are equal in Python but not here)
    except (OSError, ValueError, RecursionError, crypto.KeyError_):   # (then written again, as before)
        return None


def put(path, text):
    """(#1544) A build file written again only when what it holds changes, so its times, the build's version, stay."""
    if holds(path) != text:
        crypto.write_file(path, text)


def run(cmd, env=None):
    r = subprocess.run(cmd, env={**os.environ, **(env or {})})
    if r.returncode:
        sys.exit(r.returncode)


def build_data():
    data, sources = os.path.join(BUILD, "data.json"), os.path.join(CONFIG, "sources.json")
    legacy = os.path.join(WWW, "data.json")   # where data lived before accounts; nginx no longer serves it
    if os.path.isfile(sources):
        run([sys.executable, "-I", os.path.join(APP, "build.py"), "--config", sources, "--out", data + ".tmp"],
            {"RECORDS_ROOT": RECORDS})
        new = holds(data + ".tmp", records=True)
        if new is not None and new == holds(data, records=True):
            os.remove(data + ".tmp")   # the same records (#1544): the build keeps its file, so the app doesn't load it again
        else:
            own(data + ".tmp")
            os.replace(data + ".tmp", data)
    elif not os.path.exists(data) and os.path.isfile(legacy) and not is_demo(legacy):
        shutil.copyfile(legacy, data)
        print("Moved your existing www/data.json into the app's data folder. You can delete www/data.json.")
    elif is_demo(data):
        # the demo as the build, from before #1101: regenerated on each start so its dates stay current; real watch
        # data is never overwritten. A fresh install never gets it (the demo is a profile of its own, on request)
        real_watch = any(os.path.exists(os.path.join(WATCH, n)) for n in ("watch.db", "raw"))
        watch_args = [] if real_watch else ["--watch", os.path.join(WATCH, "public")]
        run([sys.executable, "-I", os.path.join(APP, "demo", "generate.py"), BUILD, *watch_args])
        print("No sources.json found: showing the fictional demo data this install started with. See sources.example.json "
              "to use your own records.")
    elif not os.path.exists(data):
        print("No sources.json found: starting empty. Records are added in the app (the getting-started guide opens "
              "first), or from your exports with a sources.json (see sources.example.json). To look around first, add "
              "a demo profile: it's offered as you create the first account, and under Settings → Install → General.")
    else:
        print("Built data exists and there is no sources.json; leaving it as it is.")
    # first settings for a profile newly linked to this build (settings.json next to compose.yaml, or the old www/ one);
    # the app never applies it over settings changed on its Settings page (server/settings.py)
    built = os.path.join(BUILD, "settings.json")
    if not is_demo(data):   # the demo writes its own
        src = next((p for p in (os.path.join(CONFIG, "settings.json"), os.path.join(WWW, "settings.json")) if os.path.isfile(p)), None)
        if src:
            put(built, crypto.read_file(src))
        elif os.path.isfile(built):
            os.remove(built)   # settings.json was removed (settings made in the app stay)
    # corrections.json next to compose.yaml, from before #33 and #39: the app moves its event corrections into edits
    # and its milestones into settings once, at start-up (server/edits.py, server/milestones.py)
    built = os.path.join(BUILD, "corrections.json")
    if os.path.isfile(os.path.join(CONFIG, "corrections.json")):
        put(built, crypto.read_file(os.path.join(CONFIG, "corrections.json")))
    elif os.path.isfile(built):
        os.remove(built)
    seal_build()
    own_tree(BUILD)
    for n in os.listdir(os.path.join(WATCH, "public")):
        p = os.path.join(WATCH, "public", n)
        if n == "daily.json" and not crypto.file_is_encrypted(p):   # the demo's, written in plaintext
            crypto.write_file(p, crypto.read_file(p))
        own(p)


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
                    keys = offsite_recover.keys_from(tgt, listing, entropy)
                    used_phrase = True
                    break
                except offsite_recover.Refused as e:
                    if str(e) == offsite_recover.Refused.WRONG_WORDS and attempt < 2:
                        print(str(e) + " Try again.")
                        continue
                    print(str(e))
                    return 1
            if used_phrase:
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
