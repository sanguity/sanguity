#!/usr/bin/env python3
"""Setup for the Docker install. Runs as the one-shot "setup" service before the app starts.

  docker compose up -d --build                   every start: secrets and folders, then the built data
  docker compose run --rm setup                  rebuild the data after adding new exports (what follows `setup`
                                                 replaces its command: the whole of it, as for new-key, or nothing)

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


def secrets_and_dirs():
    # keys: per-profile secrets (#46); the data folder's web/, the one folder of it nginx's container mounts, where the
    # app writes the URL base (#1548): made here, before the app and web start, so Docker doesn't make it as root
    for d in (AUTH, DATA, BUILD, BACKUPS, WATCH, os.path.join(WATCH, "public"), os.path.join(WATCH, "keys"), os.path.join(DATA, "web")):
        os.makedirs(d, exist_ok=True)
        own(d)
    ws = os.path.join(AUTH, "watch_secret")
    if not os.path.isfile(ws):
        write(ws, secrets.token_hex(32) + "\n")
        print("Created the watch receiver secret (auth/watch_secret); the phone app signs its uploads with it.")
    if crypto.make_key_file(os.environ["SANGUITY_KEY_FILE"]):
        own(os.environ["SANGUITY_KEY_FILE"])
        print("Created the encryption key (auth/data_key). Back it up somewhere other than the data folder and its "
              "backups: without it, the records can't be read.")
    old = [n for n in ("htpasswd", "token.conf") if os.path.isfile(os.path.join(AUTH, n))]
    if old:   # the single shared login is gone; accounts are in the app's database now
        print(f"Note: auth/{' and auth/'.join(old)} from the old single login are no longer used and can be deleted.")
    mailbox()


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
    elif cmd == "rebuild":
        secrets_and_dirs()
        build_data()
    elif cmd == "start":
        secrets_and_dirs()
        build_data()
    else:
        sys.exit(__doc__)
