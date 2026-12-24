"""The updater (#1598), for a release install's optional one-click updates: the side that reads the app's mailbox and
runs the update (docs/superpowers/specs/2026-12-11-updater-design.md §5). The app (server/updater.py) decides who may
ask and makes the backup; this decides what runs, and checks what it acts on itself.

One image (ghcr.io/sanguity/sanguity-updater), three kinds of container:

  updater   compose's service (profile "updater"): `watch`. The Docker socket and DATA_DIR/updater at /mailbox, no
            network, root with CHOWN and DAC_OVERRIDE only. A heartbeat every minute, request.json read every 2 seconds;
            a good request claimed and handed to a runner. It never mounts the install's folder: it reads the install's
            compose labels over the socket, and a check container looks at the files.
  runner    one per run, started by the updater (`docker run -d --rm` from its own image ID): `run ID --updater C`. The
            socket, the mailbox and the install's folder D at D (writable: it edits D); no network; a read-only root
            filesystem; root with CHOWN and DAC_OVERRIDE. It
            prepares (both images pulled by digest and checked, the new image's files read without running it), waits
            for the app's backup and takes it (the commit point), stops Sanguity, keeps copies of .env and the compose
            file, writes the new version in, starts it, checks it, writes done, and updates the updater last. A
            container of its own, so the updater's recreation doesn't stop it.
  check     the file side of the ready check: `check --dir D --env E --file F...`, with only D mounted (writable, so
            it can tell whether D is; no socket, no mailbox), no network, a read-only root filesystem, DAC_OVERRIDE
            only. It prints one line of JSON and writes nothing.

The mailbox, protocol 1 (server/updater.py's, by value: a test compares the two). Each file a JSON object with exactly
its keys: heartbeat.json and status.json written here; request.json, backup.json, started.json and cancel.json by the
app; taken.json is backup.json renamed by the runner (the commit point), withdrawn.json renamed by the app.

The rules, the app's with PUID for the app's own uid:
  - the folder: a real folder (never a link), PUID's, nobody else able to write in it; otherwise nothing is read from
    it or written to it, and the log says what's wrong;
  - a file read: opened O_NOFOLLOW | O_NONBLOCK; a regular file, PUID's or root's, at most MOST bytes; a JSON object
    with exactly its keys, each of its kind (a bool is never an int), protocol 1. What a file holds is never logged;
  - a file written: a temp file of its own (O_EXCL | O_NOFOLLOW, mode 0600), fsynced, handed to PUID:PGID, then
    os.replace'd (a link planted at the name is replaced, never followed), then the folder fsynced.

Every Docker call is a fixed list of arguments (no shell) run with a minimal environment and a time limit; its output is
read only for what was asked (JSON from a narrow --format, an ID, a tar) and never printed, logged, relayed or stored.
The log says fixed words with versions, run ids, basenames, state names and exit codes only.

The standard library only, and no network module: its containers have no network.
"""
import contextlib, errno, io, json, os, re, secrets, shutil, signal, stat, subprocess, sys, tarfile, threading, time

threading.stack_size(4 * 1024 ** 2)   # every thread's, as the app's (server/__init__.py)

USAGE = ("usage: updater.py version | tools | alive | watch | check --dir D --env E --file F... | "
         "run ID --updater CONTAINER [--recover]")

PROTOCOL = 1
MOST = 16 * 1024
MAILBOX = "/mailbox"
HEARTBEAT, STATUS, REQUEST, BACKUP, TAKEN, WITHDRAWN, STARTED, CANCEL = (
    "heartbeat.json", "status.json", "request.json", "backup.json", "taken.json", "withdrawn.json", "started.json",
    "cancel.json")
# protocol 1, by value: the image has no server/ (a test compares them with server/updater.py's)
RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
LABEL = re.compile(r"[0-9A-Za-z][0-9A-Za-z.+-]{0,39}")
BACKUP_NAME = re.compile(r"sanguity-backup-\d{8}-\d{6}\.tar\.gz")
ENV_LINE = re.compile(r"^\s*(?:export\s+)?[A-Za-z_][A-Za-z0-9_]*\s*=")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
UPDATER_STATES = ("preparing", "ready_for_backup", "applying", "rolling_back", "done", "rolled_back", "failed",
                  "cancelled", "stuck")
ENDINGS = ("done", "rolled_back", "failed", "cancelled", "stuck")
IMAGE_NAME = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)+")
CONTAINER_ID = re.compile(r"[0-9a-f]{12}|[0-9a-f]{64}")
X_IMAGE = re.compile(r"^x-image: &image \$\{SANGUITY_IMAGE:-[^}\s]+\}:\$\{SANGUITY_VERSION:-[^}\s]*\}[ \t]*\r?$", re.M)
BUILD = re.compile(r"^[ \t]+build:", re.M)
RELAY = re.compile(r"updater run [0-9a-f]{8}: [^\x00-\x1f\x7f]{1,4000}")
APP_LINE = re.compile(r"[^\x00-\x1f\x7f=@]{1,500}")   # (owner question 4) a line of the app's log printed again
TICK, POLL, FRESH, AHEAD = 60, 2, 180, 60
CHECK_EVERY = 600
STATUS_EVERY = 60          # (carry-over) at most 300: status.json at least every 5 minutes, through applying
RELAY_MOST = 8 * 3600      # a runner's log followed at most this long at a time (longer than a whole run's limits)
RELAY_LINE = 8192          # bytes read of a relayed line at most (the runner's own are short)
OLDEST, COOL = 600, 600    # (design §5.2, §6)
BACKUP_WAIT_MOST = 4 * 3600
STARTED_WAIT = 120
RECOVERIES_MOST = 3   # (R10) recovery runners for one run at most; then stuck (it never retries in a loop)
HEALTH_WAIT, HEALTH_EVERY = 300, 10   # (R11) recovery mode's wait for app, web and receiver to say they're healthy
UP_WAIT = 1200             # up's --wait-timeout (design §5.3 step 4); server/updater.py's QUIET_APPLYING is 1800
TIMEOUT = {"inspect": 60, "config": 120, "pull": 3600, "stop": 300, "up": UP_WAIT + 300, "exec": 60, "self": 300,
           "start": 120, "check": 120, "restore": 4 * 3600, "logs": 60}
RUN_LABEL, CHECK_LABEL = "org.sanguity.updater.run", "org.sanguity.updater.check"
COMPOSE = "com.docker.compose."
SOCKET = "/var/run/docker.sock"

# ---------------------------------------------------------------- the words (each one line; the app cleans them again)

# the heartbeat's why_not (at most 500 characters: the app shows "One-click update isn't available: <why_not>")
W_SELF = "The updater can't find its own container (HOSTNAME): don't give it a hostname in the compose file."
W_LABELS = "The updater wasn't started by docker compose (its container has no compose labels)."
W_PATHS = ("The compose files and .env must be in the install's folder, with names of at most 60 characters and no : or "
           ", in their paths, and that folder outside the system's own (such as /usr, /etc and /tmp), for the updater to "
           "edit them.")
W_MOUNTS = ("The updater's container doesn't mount the Docker socket and DATA_DIR/updater as compose.release.yaml has "
            "them.")
W_WRITABLE = ("The install's folder (the compose file and .env) is in a folder Sanguity itself can write (DATA_DIR, "
              "BACKUP_DIR or the watch folder, or one that holds them). Move the install's folder out of it, so the updater "
              "only runs files Sanguity can't change.")
W_IMAGE = "SANGUITY_IMAGE isn't an image name like ghcr.io/sanguity/sanguity."
W_NO_APP = "Sanguity's app isn't running."
W_OTHER_IMAGE = "The app doesn't run an image of SANGUITY_IMAGE, so the updater won't change it."
W_NO_VERSION = "The app's image doesn't say which release it is (a number like 1.2.3)."
W_CHECKOUT = "This install was built from a checkout."
W_NOT_RELEASE = ("The compose file isn't the release's (compose.release.yaml), so updates are made by the release's "
                 "steps.")
W_NO_ENV = "There's no {name} in the install's folder."
W_NOT_PLAIN = "{name} is a link or not a file, so the updater doesn't edit it."
W_CANT_READ = "Can't read {name}: check its owner."
W_CANT_WRITE = "Can't write {name}: check its owner."
W_FOLDER = "Can't write in the install's folder: check its owner."
W_CHECK = "The updater couldn't check the install's files (exit {code})."
W_UNDER_WAY = "An update is under way."

# status.json's stage (at most 200 characters)
S_START = "Starting the update"
S_DOWNLOAD = "Downloading Sanguity {to}"
S_CHECK = "Checking Sanguity {to}'s images"
S_BACKUP = "Waiting for the backup"
S_STOP = "Stopping Sanguity {from}"
S_COPY = "Keeping copies of {env} and {compose}"
S_WRITE = "Writing Sanguity {to} into {files}"
S_UP = "Starting Sanguity {to}"
S_VERIFY = "Checking that Sanguity {to} started"
S_RB_STOP = "Stopping Sanguity to go back to {from}"
S_RB_FILES = "Putting back {files} as they were"
S_RB_RESTORE = "Putting back the data as it was just before the update ({backup})"
S_RB_UP = "Starting Sanguity {from} again"
S_RB_VERIFY = "Checking that Sanguity {from} started"
S_RECOVER = "Finding out how far the interrupted update got"

# refused or failed before the stop (failed; the app shows "couldn't update Sanguity from {from} to {to}: {why}")
F_NOT_NEWER = "Sanguity {to} isn't newer than the version running ({from}), so it wasn't installed. Nothing was changed."
F_COOLING = ("The last update ended less than 10 minutes ago without updating, so the updater waits before trying "
             "again. Nothing was changed.")
F_NOT_READY = "The updater isn't ready: {why} Nothing was changed."
F_RUNNER = "Couldn't start the update's runner (exit {code}). Nothing was changed."
F_PULL = "Couldn't download Sanguity {to}'s {which} image (exit {code}). Nothing was changed."
F_DIGEST = ("Sanguity {to}'s {which} image doesn't match the digest its release lists, so it wasn't installed. Nothing "
            "was changed.")
F_LABEL = "Sanguity {to}'s {which} image says it is another version, so it wasn't installed. Nothing was changed."
F_READ = "Couldn't read {what} from Sanguity {to}'s image (exit {code}). Nothing was changed."
F_POLICY_ODD = ("Sanguity {to}'s image doesn't say how it may be installed (docker/update.json), so it wasn't installed. "
                "Nothing was changed.")
F_RELEASE = ("Sanguity {to}'s image holds the update rules of release {release}, so it wasn't installed. Nothing was "
             "changed.")
F_FROM = ("Sanguity {to} can be installed with one click only from {one_click_from} on, and this server runs {from}: "
          "update by the release's steps. Nothing was changed.")
F_MANUAL = ("Sanguity {to} asks for steps by hand (its release's upgrade notes), so it isn't installed with one click: "
            "update by the release's steps. Nothing was changed.")
F_EDITED = ("The compose file was changed by hand, and Sanguity {to} changes it too, so this update is made by the "
            "release's steps (a merge could undo your changes). Nothing was changed.")
F_OLD_UNREADABLE = ("The compose file of the version running ({from}) can't be read from its image, so the updater can't "
                    "tell whether yours was changed by hand: update by the release's steps. Nothing was changed.")
F_OTHER_IMAGES = ("With Sanguity {to} written in, the compose files would still run another version of Sanguity's images "
                  "(a compose override may name one), so it wasn't installed. Nothing was changed.")
F_NOT_LOCAL = ("The compose files name an image this machine doesn't have, and the update downloads only Sanguity's: run "
               "docker compose up -d once, then try again. Nothing was changed.")
F_SERVICES = ("With Sanguity {to}'s compose file, the install wouldn't have setup, app, web and receiver, so it wasn't "
              "installed. Nothing was changed.")
F_COMPOSE = ("Couldn't read the install's compose files with Sanguity {to} written in (exit {code}). Nothing was "
             "changed.")
F_FILES = "{why} Nothing was changed."
F_BACKUP_WAIT = "The backup before updating didn't come within 4 hours, so the update stopped. Nothing was changed."
F_TAKEN_ODD = ("The backup handed over for the update wasn't one the updater reads, so the update stopped. Nothing was "
               "changed.")
F_RENAME = ("Couldn't take the backup handed over for the update (its folder, DATA_DIR/updater, can't be changed), so "
            "the update stopped. Nothing was changed.")
F_INTERRUPTED = ("The update stopped before it was applied (the updater or its runner was stopped). Nothing was "
                 "changed.")
F_ERROR = "The update stopped on an error of the updater's own ({kind}). Nothing was changed."
F_RECORD = ("The updater couldn't write its record of the update (DATA_DIR/updater/runner.json), so the update stopped. "
            "Nothing was changed.")
POLICY_WHAT, COMPOSE_WHAT = "its update rules (docker/update.json)", "its compose file"

# after the stop: why it went back (each one line; with the rest of a rolled_back or stuck message, at most 2000)
A_STOP = "Sanguity {from} couldn't be stopped (exit {code})."
A_COPY = "Couldn't keep a copy of {name} ({error})."
A_WRITE = "Couldn't write {name} ({error})."
A_UP = "Sanguity {to} didn't start and answer its health checks within 20 minutes (exit {code})."
A_VERSION = "The app runs {version}, not {to}."
A_IMAGE = "The app doesn't run the image just checked."
A_STARTED = "Sanguity {to} didn't say it started within 2 minutes (started.json)."
A_ERROR = "An error of the updater's own ({kind})."
A_RECORD = "The updater couldn't write its record of how far the update got (DATA_DIR/updater/runner.json)."
R_INTERRUPTED = ("The update was interrupted (the updater or its runner was stopped, as by a restart of the machine or of "
                 "Docker).")
# rolled_back (the app keeps the message as the run's why)
ROLLED_BACK_RESTORED = ("{why} So Sanguity went back to {from}, with the data as it was just before the update (the "
                        "backup {backup}). Everyone was signed out. What the phone and watch receiver took in since that "
                        "backup is kept in a before-restore folder in its data folder.")
ROLLED_BACK_FILES = ("{why} So Sanguity went back to {from}. Sanguity {to} never started, so the data wasn't touched and "
                     "nobody was signed out.")
# why going back stopped (stuck)
B_STOP = "Sanguity couldn't be stopped (exit {code})."
B_COPY_GONE = "The copy {name}.before-update-{from} isn't there."
B_PUT = "Couldn't put back {name} ({error})."
B_RESTORE = "Putting back the data didn't finish (exit {code})."
B_COMPOSE = "Couldn't read the install's compose files as they were (exit {code})."
B_UP = "Sanguity {from} didn't start and answer its health checks within 20 minutes (exit {code})."
B_VERSION = "The app runs {version}, not {from}."
B_IMAGE = "The app doesn't run the image it ran before the update."
B_STARTED = "Sanguity {from} didn't say it started within 2 minutes (started.json)."
B_ERROR = "An error of the updater's own ({kind})."
RESTORE_CMD = "docker compose run --rm --no-deps app python -m server.manage restore --rollback /backups/{backup} --yes"
RESTORE_STEP = "then run " + RESTORE_CMD + ", "
# (each true as the run went: stopped or not, the put back only when this run may have edited the files, the compose
# file only when it replaced it, the restore only once the new version may have started)
STUCK_BACK = ("The update to {to} didn't work: {first} Going back to {from} stopped at \"{stage}\": {why} {stopped} To go "
              "back by hand, in the install's folder: run docker compose stop, {put_back}{restore}then run docker compose "
              "up -d.")
STUCK_STOPPED, STUCK_MAY_RUN = "Sanguity was stopped.", "Sanguity may still be running."
WHAT_SAYS = " DATA_DIR/updater/WHAT-HAPPENED.txt says the same."   # (in the status, once the file is written)
PUT_BACK_BOTH = "put back {env} and {compose} from their copies ending .before-update-{from}, "
PUT_BACK_ENV = "put back {env} from its copy ending .before-update-{from}, "
RESTORE_SAID = ("The restore puts the data back as it was just before the update; anything entered since is moved to a "
                "before-restore folder in the data folder (kept 30 days).")
# DATA_DIR/updater/WHAT-HAPPENED.txt, at stuck (handed to PUID, so the admin reads it on the host)
WHAT_HAPPENED = """Sanguity's one-click update from {from} to {to} (run {run}) is stuck: {when} UTC.

{words}

The way back by hand, in the install's folder (where the compose file and .env are):
  docker compose stop
{cp_lines}{restore_line}  docker compose up -d
{restore_said}
Then sign in: Settings, Install, General says how the update ended. This file can be deleted after.
"""
CP_LINE = "  cp -p {name}.before-update-{from} {name}\n"
STUCK_INTERRUPTED = ("The update to {to} stopped while it was being applied (the updater or its runner was stopped), so "
                     "the updater can't tell how far it got. To go back: in the install's folder, run docker compose "
                     "stop, put back .env and the compose file from their copies ending .before-update- and the version "
                     "you had, if they're there, then run "
                     "docker compose run --rm --no-deps app python -m server.manage restore --rollback /backups/{backup} --yes, "
                     "then docker compose up -d.")
STUCK_LOOP = ("The update to {to} was interrupted {n} times while it was being applied or gone back from, so the updater "
              "stopped trying. Sanguity may not be running as it should. To go back by hand, in the install's folder: run "
              "docker compose stop, {put_back}{restore}then run docker compose up -d.{restore_said}")
NEW_VERSION, SOME_BACKUP = "the new version", "NAME"
SOME_BACKUP_SAID = " (NAME: the backup made just before the update, the newest in the backups folder)"
ANOTHER_VERSION = "another version"

# the log: "updater: ..." (the updater) or "updater run <id[:8]>: ..." (a runner)
L_STARTED = "{version}: watching for requests"
L_STOPPING = "stopping"
L_READY = "ready"
L_NOT_READY = "not ready: {why}"
L_FOLDER = "its folder (DATA_DIR/updater) {what}: run docker compose up -d, so setup makes it again (PUID's, chmod 700)"
L_ENV = ("PUID and PGID must be numbers, and PUID not 0 (in .env, as for the other services): nothing is read or "
         "written until they are")
L_NO_VERSION = "its image doesn't say its version (SANGUITY_IMAGE_VERSION): nothing is written"
L_UNREAD = "{name} left unread ({reason})"
L_OLD = "update {run} left: asked over 10 minutes ago"
L_AHEAD = "update {run} left: asked at a time ahead of this machine's clock"
L_ASKED = "update {run} asked: {from} to {to}"
L_REFUSED = "update {run} refused: {why}"
L_RUNNER = "update {run}: the runner started"
L_GONE = "update {run}: its runner stopped before it said how the update ended"
L_RECOVER = "update {run}: interrupted while {state}; a runner finds out how far it got"
L_LOOP = "update {run}: interrupted {n} times; left stuck"
L_ENDED = "{state}"
L_ENDED_WHY = "{state}: {message}"
L_SELF = ("the updater itself couldn't be updated to {to} (exit {code}): Sanguity is updated; run docker compose up -d "
          "updater in the install's folder")
L_ERROR = "stopped by an error of its own ({kind})"
L_STATUS = "status.json couldn't be written"
L_RECORD = "runner.json couldn't be written"
L_APP_SAID = "Sanguity {to}'s app said: {line}"
L_WHAT = "what happened, and the way back by hand, is in DATA_DIR/updater/WHAT-HAPPENED.txt"
L_ODD = "stopped a round on an error of its own ({kind})"
L_ODD_RELAY = "stopped relaying a runner's log, or looking at its run after it, on an error of its own ({kind})"

PREFIX = "updater: "   # (run_main: "updater run <id[:8]>: ")
_said = set()          # what was logged once (once()), each key until what it's about is right again
_said_lock = threading.Lock()


def say(text):
    """A line of the log: fixed words, with versions, run ids, basenames, state names and exit codes filled in."""
    print(PREFIX + text, flush=True)


def once(key, words):
    """words logged the first time for key (until forget()), then not again. Returns None."""
    with _said_lock:
        if key in _said:
            return None
        _said.add(key)
    say(words)
    return None


def forget(kind, name=None):
    """The keys of once() of this kind (and name) logged again from now: what they were about is right again."""
    with _said_lock:
        _said.difference_update({k for k in _said if k[0] == kind and (name is None or k[1] == name)})


# ---------------------------------------------------------------- the mailbox (R1)

def puid():
    """(uid, gid) the mailbox's files are handed to, from PUID and PGID, or None: not numbers, or PUID 0."""
    uid, gid = os.environ.get("PUID", ""), os.environ.get("PGID", "")
    if not (re.fullmatch(r"\d{1,10}", uid) and re.fullmatch(r"\d{1,10}", gid)) or int(uid) == 0:
        return once(("env",), L_ENV)
    return int(uid), int(gid)


def folder_ok():
    """The mailbox's path when it's as setup makes it, else None (logged once for each thing wrong): a folder of its
    own (never a link), PUID's, nobody else able to write in it. As the app's _folder_ok, with PUID for its uid."""
    ids = puid()
    if ids is None:
        return None
    try:
        st = os.lstat(MAILBOX)
    except FileNotFoundError:
        what = "isn't there"
    except OSError as e:
        what = f"can't be looked at ({e.strerror or 'refused'})"
    else:
        if stat.S_ISLNK(st.st_mode):
            what = "is a link, not a folder"
        elif not stat.S_ISDIR(st.st_mode):
            what = "isn't a folder"
        elif st.st_uid != ids[0]:
            what = f"belongs to uid {st.st_uid}, not PUID ({ids[0]})"
        elif st.st_mode & 0o022:
            what = f"can be written by others than its owner (mode {stat.S_IMODE(st.st_mode):o})"
        else:
            forget("folder")
            return MAILBOX
    return once(("folder", what), L_FOLDER.format(what=what))


def _int(v):
    return type(v) is int and v >= 0


def _bool(v):
    return type(v) is bool


def _str(n):
    return lambda v: type(v) is str and len(v) <= n


def _opt(t):
    return lambda v: v is None or t(v)


def _id(v):
    return type(v) is str and RUN_ID.fullmatch(v) is not None


def _ver(v):
    return type(v) is str and len(v) <= 40 and VERSION.fullmatch(v) is not None


def _label(v):
    return type(v) is str and LABEL.fullmatch(v) is not None


def _digest(v):
    return type(v) is str and DIGEST.fullmatch(v) is not None


def _state(v):
    return type(v) is str and v in UPDATER_STATES


def _proto(v):
    return type(v) is int and v == PROTOCOL


def _name(v):
    return type(v) is str and BACKUP_NAME.fullmatch(v) is not None


_HANDED = {"protocol": (True, _proto), "id": (True, _id), "name": (True, _name), "schema": (True, _int),
           "ok": (True, lambda v: v is True), "at": (True, _int)}
SHAPES = {   # file -> {key: (required, its test)}
    HEARTBEAT: {"protocol": (True, _proto), "updater": (True, _label), "at": (True, _int), "project": (True, _str(300)),
                "ready": (True, _bool), "why_not": (True, _opt(_str(500)))},
    REQUEST: {"protocol": (True, _proto), "id": (True, _id), "to": (True, _ver), "digest": (True, _digest),
              "updater_digest": (True, _digest), "at": (True, _int)},
    STATUS: {"protocol": (True, _proto), "id": (True, _id), "state": (True, _state), "at": (True, _int),
             "stage": (False, _opt(_str(200))), "message": (False, _opt(_str(4000)))},
    BACKUP: _HANDED, TAKEN: _HANDED, WITHDRAWN: _HANDED,
    STARTED: {"protocol": (True, _proto), "id": (True, _id), "version": (True, _ver), "schema": (True, _int),
              "at": (True, _int)},
    CANCEL: {"protocol": (True, _proto), "id": (True, _id), "at": (True, _int)},
}


def _refuse(name, reason):
    return once(("unread", name, reason), L_UNREAD.format(name=name, reason=reason))


def read(name):
    """A mailbox file as a dict, or None: not there, or refused (the rules above; logged once for each file and reason,
    until a good read). What it holds is never logged."""
    p = folder_ok()
    if p is None:
        return None
    uid = puid()[0]
    try:
        fd = os.open(os.path.join(p, name), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as e:
        return _refuse(name, "a link" if e.errno == errno.ELOOP else "can't be opened")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return _refuse(name, "not a file")
        if st.st_uid not in ((RECORD_OWNER,) if name in OWN else (uid, 0)):   # (the updater's own: root's only)
            return _refuse(name, "another owner")
        if st.st_size > MOST:
            return _refuse(name, "too big")
        data = b""
        while len(data) <= MOST and (chunk := os.read(fd, MOST + 1 - len(data))):
            data += chunk
    except OSError:
        return _refuse(name, "can't be read")
    finally:
        os.close(fd)
    if len(data) > MOST:
        return _refuse(name, "too big")
    try:
        doc = json.loads(data)
    except (ValueError, RecursionError):
        return _refuse(name, "not JSON")
    if not isinstance(doc, dict):
        return _refuse(name, "not an object")
    shape = SHAPES.get(name) or OWN[name]
    if set(doc) - set(shape):
        return _refuse(name, "unknown keys")
    if any(need and k not in doc for k, (need, _) in shape.items()):
        return _refuse(name, "missing keys")
    if not all(test(doc[k]) for k, (_, test) in shape.items() if k in doc):
        return _refuse(name, "a value of the wrong kind")
    forget("unread", name)
    return doc


def write(name, doc):
    """A mailbox file written whole: a temp file of its own, fsynced, handed to PUID:PGID (the updater's own, OWN,
    stay root's), then put in place (a link planted at the name is replaced, never followed), then the folder fsynced.
    Raises OSError, leaving nothing of it, when the folder isn't as setup makes it or the write fails."""
    _put_file(name, json.dumps(doc, separators=(",", ":")).encode(), name not in OWN)


def write_text(name, text):
    """A text file of the mailbox's (WHAT-HAPPENED.txt) written by write()'s rules, handed to PUID:PGID."""
    _put_file(name, text.encode("utf-8"), True)


def _put_file(name, data, hand):
    p = folder_ok()
    if p is None:
        raise OSError(errno.EACCES, "the mailbox isn't as setup makes it")
    uid, gid = puid()
    tmp = os.path.join(p, f".{name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fsync(fd)
            if hand:
                os.fchown(fd, uid, gid)
        finally:
            os.close(fd)
        os.replace(tmp, os.path.join(p, name))
    except BaseException:   # weakened: never kept: the temp file removed, then the error raised again
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _fsync_folder(p)


def _fsync_folder(p):
    try:   # (a filesystem that can't fsync a folder: the file is in place all the same)
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


# ---------------------------------------------------------------- docker (R7, R8, R9)

# (R9) every inspect asks for only these, so no container's environment is ever read
SELF_FORMAT = '{"id":{{json .Id}},"image":{{json .Image}},"labels":{{json .Config.Labels}},"mounts":{{json .Mounts}}}'
APP_FORMAT = '{"image":{{json .Image}},"name":{{json .Config.Image}},"mounts":{{json .Mounts}}}'
IMAGE_FORMAT = '{"id":{{json .Id}},"digests":{{json .RepoDigests}},"labels":{{json .Config.Labels}}}'
ID_FORMAT = "{{.Id}}"


def env(extra=None):
    """The commands' environment (R8): nothing of the updater's own, so compose interpolates from --env-file alone."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp",
            "DOCKER_CONFIG": "/tmp/.docker", **(extra or {})}


def docker(args, timeout, extra=None, err=False):
    """docker with args (a list, no shell) in env(extra), within timeout seconds: (exit code, stdout bytes, and with
    err its stderr merged in); -1 when it couldn't start or ran past its time (killed). Its output is never printed,
    logged, relayed or stored: callers read what they asked for (JSON from a narrow --format, an ID, a tar) and say only
    fixed words (the one exception, the new app's last log lines, filtered: Runner.app_tail)."""
    try:
        p = subprocess.run(["docker", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT if err else subprocess.DEVNULL, env=env(extra), timeout=timeout,
                           check=False)
    except (OSError, subprocess.TimeoutExpired):
        return -1, b""
    return p.returncode, p.stdout


def lines(out):
    """A command's output as its lines, stripped, without the empty ones."""
    return [l.strip() for l in out.decode("utf-8", "replace").splitlines() if l.strip()]


class Install:
    """The install, as the updater's own container's compose labels and mounts say (R10): its project, its folder D, its
    compose files (the first the one the runner may replace), its env file, and the sources of the socket and the
    mailbox; the updater's own container and image IDs; and the app's (version, container, image) once read."""

    def __init__(self, cid, image, project, dir, files, env, socket, mailbox):
        self.cid, self.image, self.project, self.dir, self.files, self.env = cid, image, project, dir, files, env
        self.socket, self.mailbox, self.app = socket, mailbox, None


def compose_args(inst, files=None):
    """docker compose for the install's project, folder, compose files (or files) and env file."""
    return ["compose", "-p", inst.project, "--project-directory", inst.dir,
            *[x for f in (files or inst.files) for x in ("-f", f)], "--env-file", inst.env]


# ---------------------------------------------------------------- the install (R10, R11)

MAILBOX_MOUNT = "/mailbox"   # where compose.release.yaml mounts DATA_DIR/updater in the updater (and the runner)
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,299}")   # (compose's project names; the heartbeat holds at most 300)
# a path's characters that never reach -v SRC:DST, compose's labels (comma-separated) or a status's one line
PATH_ODD = re.compile("[:,\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
NAME_MOST = 60   # a compose file's or the env file's name: two of them, said in a stage, within its 200 characters
# the paths the runner's and the check container's image and Docker use: the install's folder, mounted at its own path
# in them, is never one of these or in one
RESERVED = ("/app", "/tmp", "/mailbox", "/usr", "/etc", "/run", "/var/run", "/bin", "/sbin", "/lib", "/proc", "/sys", "/dev")


class NotReady(Exception):
    """Why the updater can't update this install: words from W_* (a heartbeat's why_not)."""
    def __init__(self, words):
        super().__init__(words)
        self.words = words


def path_ok(p, folder=None):
    """(R10) An absolute path, normalized (no .., no //, no trailing /), at most 4096 characters, with no : or , or
    control character; with folder, a file directly in it whose name says in a stage (NAME_MOST)."""
    return (type(p) is str and 0 < len(p) <= 4096 and p.startswith("/") and not p.startswith("//")
            and os.path.normpath(p) == p and PATH_ODD.search(p) is None
            and (folder is None or os.path.dirname(p) == folder and 0 < len(os.path.basename(p)) <= NAME_MOST))


def _json(out):
    try:
        return json.loads(out)
    except (ValueError, RecursionError):
        return None


def holds(mounts, paths, parent=False):
    """Whether any of paths is one of the folders or files in mounts (host paths), or inside one. parent: mounts are
    the mailbox's, DATA_DIR/updater, so it is the folder above each that counts."""
    for m in mounts:
        top = os.path.dirname(m) if parent else m
        if type(top) is not str or not top.startswith("/"):
            continue
        top = os.path.normpath(top)
        if any(os.path.normpath(p) == top or top == "/" or os.path.normpath(p).startswith(top + "/") for p in paths):
            return True
    return False


def writable_sources(mounts):
    """The host paths the app's container can write: the sources of its mounts that aren't read-only. None when the
    mounts aren't a list of mounts Docker described (then nothing is known: not ready)."""
    if not isinstance(mounts, list):
        return None
    out = []
    for m in mounts:
        if not isinstance(m, dict) or type(m.get("RW")) is not bool or type(m.get("Source")) is not str:
            return None
        if m["RW"]:
            out.append(m["Source"])
            if m.get("Destination") == "/watch/keys":   # the app's one writable part of the watch folder: the folder itself
                out.append(os.path.dirname(m["Source"]))   # is the receiver's, which writes all of it
    return out


def labels(cid):
    """(R10) The install, from the updater's own container (cid): its compose labels name the project P, its folder D,
    its compose files F (F[0] the one the runner may replace) and its env file E (D/.env when they name none); its
    mounts, the sources of the socket and the mailbox. D is never / nor in RESERVED. Raises NotReady."""
    code, out = docker(["inspect", "--type", "container", "--format", SELF_FORMAT, cid], TIMEOUT["inspect"])
    doc = _json(out) if code == 0 else None
    if not (isinstance(doc, dict) and type(doc.get("id")) is str and re.fullmatch(r"[0-9a-f]{64}", doc["id"])
            and _digest(doc.get("image"))):
        raise NotReady(W_SELF)
    lab = doc.get("labels")
    lab = lab if isinstance(lab, dict) else {}
    project, folder, files, env_file = (lab.get(COMPOSE + k) for k in ("project", "project.working_dir",
                                                                        "project.config_files", "project.environment_file"))
    if (lab.get(COMPOSE + "service") != "updater" or not (type(project) is str and PROJECT.fullmatch(project))
            or type(folder) is not str or type(files) is not str or env_file is not None and type(env_file) is not str):
        raise NotReady(W_LABELS)
    files = files.split(",")
    env_file = env_file or os.path.join(folder, ".env")
    if (not path_ok(folder) or folder == "/" or any(folder == r or folder.startswith(r + "/") for r in RESERVED)
            or not all(path_ok(f, folder) for f in [*files, env_file])):
        raise NotReady(W_PATHS)
    mounts = doc.get("mounts")
    src = {m.get("Destination"): m.get("Source") for m in mounts if isinstance(m, dict)} if isinstance(mounts, list) else {}
    if not (path_ok(src.get(SOCKET)) and path_ok(src.get(MAILBOX_MOUNT))):
        raise NotReady(W_MOUNTS)
    if holds([src[MAILBOX_MOUNT]], [folder, *files, env_file], parent=True):   # DATA_DIR, the app's user's to write
        raise NotReady(W_WRITABLE)
    return Install(doc["id"], doc["image"], project, folder, files, env_file, src[SOCKET], src[MAILBOX_MOUNT])


def repository():
    """(R11) SANGUITY_IMAGE, the only repository the updater updates to (from .env, through compose), or None when it
    isn't an image name without a tag or digest (IMAGE_NAME, at most 200 characters)."""
    image = os.environ.get("SANGUITY_IMAGE", "")
    return image if len(image) <= 200 and IMAGE_NAME.fullmatch(image) else None


def image_of(ref):
    """(R9) An image's {"id", "digests", "labels"} (IMAGE_FORMAT, each of its kind), or None."""
    code, out = docker(["image", "inspect", "--format", IMAGE_FORMAT, ref], TIMEOUT["inspect"])
    doc = _json(out) if code == 0 else None
    if not (isinstance(doc, dict) and _digest(doc.get("id"))):
        return None
    digests, lab = doc.get("digests"), doc.get("labels")
    return {"id": doc["id"], "digests": [d for d in digests if type(d) is str] if isinstance(digests, list) else [],
            "labels": lab if isinstance(lab, dict) else {}}


class App(tuple):
    """(the app's container ID, its image's ID, the image it was asked for); .writable: the host paths it can write."""
    writable = None


def app_container(inst):
    """The project's one running app container: (its ID, its image's ID, the image it was asked for), or None."""
    code, out = docker(["ps", "--no-trunc", "--filter", f"label={COMPOSE}project={inst.project}", "--filter",
                        f"label={COMPOSE}service=app", "--filter", "status=running", "--format", "{{.ID}}"],
                       TIMEOUT["inspect"])
    found = lines(out) if code == 0 else []
    if len(found) != 1 or not re.fullmatch(r"[0-9a-f]{64}", found[0]):
        return None
    code, out = docker(["inspect", "--type", "container", "--format", APP_FORMAT, found[0]], TIMEOUT["inspect"])
    doc = _json(out) if code == 0 else None
    if not (isinstance(doc, dict) and _digest(doc.get("image")) and type(doc.get("name")) is str):
        return None
    app = App((found[0], doc["image"], doc["name"]))
    app.writable = writable_sources(doc.get("mounts"))
    return app


def app_version(inst):
    """(R11) (the version the app runs, its container, its image): the running app runs an image of SANGUITY_IMAGE,
    whose label org.opencontainers.image.version is X.Y.Z. Raises NotReady."""
    app = app_container(inst)
    if app is None:
        raise NotReady(W_NO_APP)
    cid, image, name = app
    if app.writable is None or holds(app.writable, [inst.dir, *inst.files, inst.env]):
        raise NotReady(W_WRITABLE)
    repo = repository()
    if repo is None or not name.startswith((repo + ":", repo + "@")):
        raise NotReady(W_OTHER_IMAGE)
    doc = image_of(image)
    v = (doc or {}).get("labels", {}).get("org.opencontainers.image.version")
    if not _ver(v):
        raise NotReady(W_NO_VERSION)
    return v, cid, image


def ready_socket():
    """The ready check's side the socket can see: (the install or None, None when ready or W_* words). In order: the
    updater's own container (HOSTNAME), its labels, SANGUITY_IMAGE, Docker's tools, then the app and its version."""
    host = os.environ.get("HOSTNAME", "")
    if not CONTAINER_ID.fullmatch(host):
        return None, W_SELF
    try:
        inst = labels(host)
    except NotReady as e:
        return None, e.words
    if repository() is None:
        return inst, W_IMAGE
    problems = tools()
    if problems:
        return inst, problems[0]
    try:
        inst.app = app_version(inst)
    except NotReady as e:
        return inst, e.words
    return inst, None


# ---------------------------------------------------------------- the install's files (design §5.4, owner question 6)

TEXT_MOST = 1 << 20   # bytes of a compose file read
ONE_LINE = re.compile(r"[^\x00-\x1f\x7f]{1,500}")


def _plain(path):
    """Why the updater can't edit path (W_* words), or None: there, a regular file (a link is refused, never
    followed), readable and writable."""
    name = os.path.basename(path)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return W_NO_ENV.format(name=name)
    except OSError:
        return W_CANT_READ.format(name=name)
    if not stat.S_ISREG(st.st_mode):
        return W_NOT_PLAIN.format(name=name)
    if not os.access(path, os.R_OK):
        return W_CANT_READ.format(name=name)
    if not os.access(path, os.W_OK):
        return W_CANT_WRITE.format(name=name)
    return None


def _text(path):
    """A file's text (O_NOFOLLOW, a regular file, at most TEXT_MOST bytes, UTF-8), or None. Raises OSError."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = b""
        while len(data) <= TEXT_MOST and (chunk := os.read(fd, TEXT_MOST + 1 - len(data))):
            data += chunk
    finally:
        os.close(fd)
    try:
        return data.decode("utf-8") if len(data) <= TEXT_MOST else None
    except UnicodeDecodeError:
        return None


def check_files(folder, files, env_file):
    """(The ready check's file side, design §5.3 step 0) (True, None), or (False, W_* words): the folder writable; .env
    and the first compose file there, plain files, readable and writable; the compose file the release's (its x-image
    line, no build:); the other compose files (overrides, never edited) readable. Reads; never writes."""
    try:
        is_dir = stat.S_ISDIR(os.lstat(folder).st_mode)
    except OSError:
        is_dir = False
    if not is_dir or not os.access(folder, os.W_OK | os.X_OK):
        return False, W_FOLDER
    for path in (env_file, files[0]):
        if (why := _plain(path)):
            return False, why
    try:
        text = _text(files[0])
    except OSError:
        return False, W_CANT_READ.format(name=os.path.basename(files[0]))
    if text is None:
        return False, W_NOT_RELEASE
    if BUILD.search(text):
        return False, W_CHECKOUT
    if not X_IMAGE.search(text):
        return False, W_NOT_RELEASE
    for path in files[1:]:
        if not os.path.lexists(path):
            return False, W_NO_ENV.format(name=os.path.basename(path))
        if not os.access(path, os.R_OK):
            return False, W_CANT_READ.format(name=os.path.basename(path))
    return True, None


def check_main(argv):
    """`check --dir D --env E --file F...` (the check container): one line of JSON, {"ready", "why_not"}. 2 for
    arguments that aren't R10's paths."""
    if len(argv) < 6 or argv[0] != "--dir" or argv[2] != "--env" or argv[4] != "--file":
        return _usage()
    folder, env_file, files = argv[1], argv[3], argv[5:]
    if not path_ok(folder) or folder == "/" or not all(path_ok(p, folder) for p in [env_file, *files]):
        return _usage()
    ok, why = check_files(folder, files, env_file)
    print(json.dumps({"ready": ok, "why_not": why}), flush=True)
    return 0


def ready_files(inst):
    """The file side of the ready check, run in a short container of the updater's own image with only the install's
    folder mounted (writable, as the runner's; no socket, no mailbox, no network, a read-only root filesystem,
    DAC_OVERRIDE only): (ok, None or words)."""
    code, out = docker(["run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0",
                        "--cap-drop", "ALL", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true",
                        "--label", f"{CHECK_LABEL}=1", "-v", f"{inst.dir}:{inst.dir}", inst.image,
                        "python3", "-I", "/app/updater.py", "check", "--dir", inst.dir, "--env", inst.env,
                        "--file", *inst.files], TIMEOUT["check"])
    got = lines(out) if code == 0 else []
    doc = _json(got[0]) if len(got) == 1 else None
    if (isinstance(doc, dict) and set(doc) == {"ready", "why_not"}
            and (doc["ready"] is True and doc["why_not"] is None
                 or doc["ready"] is False and type(doc["why_not"]) is str and ONE_LINE.fullmatch(doc["why_not"]))):
        return doc["ready"], doc["why_not"]
    return False, W_CHECK.format(code=code)


# ---------------------------------------------------------------- the updater: watch

def parts(v):
    return tuple(int(x) for x in v.split("."))


def start_runner(run, inst, recover=0):
    """(R4) The runner for run, exactly: from the updater's own image ID, the socket and the mailbox from the updater's
    own mounts, the install's folder at its own path (writable), no network, a read-only root filesystem, root with
    CHOWN and DAC_OVERRIDE only, its environment given value by value. recover (R12): the run's recover-th runner in
    recovery mode, a name of its own (never a leftover's) and --recover. Returns docker's exit code (its output, the
    container's ID, isn't kept)."""
    uid, gid = puid()
    name = f"sanguity-updater-recover-{run[:8]}-{recover}" if recover else f"sanguity-updater-run-{run[:8]}"
    code, _ = docker(["run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0",
                      "--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE",
                      "--security-opt", "no-new-privileges:true", "--label", f"{RUN_LABEL}={run}",
                      "--name", name, "-e", f"PUID={uid}", "-e", f"PGID={gid}",
                      "-e", f"SANGUITY_IMAGE={repository()}", "-v", f"{inst.socket}:{SOCKET}",
                      "-v", f"{inst.mailbox}:{MAILBOX_MOUNT}", "-v", f"{inst.dir}:{inst.dir}", inst.image,
                      "python3", "-I", "/app/updater.py", "run", run, "--updater", inst.cid,
                      *(["--recover"] if recover else [])], TIMEOUT["start"])
    return code


def interrupted_words(run):
    """STUCK_INTERRUPTED for run, from request.json and taken.json as they are (each only when it names the run)."""
    req, taken = read(REQUEST), read(TAKEN)
    to = req["to"] if req is not None and req["id"] == run else NEW_VERSION
    mine = taken is not None and taken["id"] == run
    return STUCK_INTERRUPTED.format(to=to, backup=taken["name"] if mine else SOME_BACKUP) + ("" if mine else SOME_BACKUP_SAID)


def way_back(env, compose, old, edited, replaced, backup, started):
    """(R7, owner OK 2026-12-18) The steps by hand after docker compose stop, as the run went: the files put back only
    when it may have edited them (its copies made first), the compose file only when it replaced it; the restore only
    once the new version may have started. Returns the fill for STUCK_BACK, STUCK_LOOP and WHAT_HAPPENED."""
    names = [env, *([compose] if replaced else [])] if edited else []
    put_back = (PUT_BACK_BOTH if replaced else PUT_BACK_ENV).format(env=env, compose=compose, **{"from": old}) if edited else ""
    return {"put_back": put_back, "restore": RESTORE_STEP.format(backup=backup) if started else "",
            "restore_said": " " + RESTORE_SAID if started else "",
            "cp_lines": "".join(CP_LINE.format(name=n, **{"from": old}) for n in names),
            "restore_line": "  " + RESTORE_CMD.format(backup=backup) + "\n" if started else "",
            "restore_para": "\n" + RESTORE_SAID + "\n" if started else ""}


def runner_of(run):
    """(R18) The runner of run: (True, its ID) when one runs, (True, None) when none does, (False, None) when docker
    can't say."""
    code, out = docker(["ps", "-q", "--no-trunc", "--filter", f"label={RUN_LABEL}={run}", "--filter", "status=running"],
                       TIMEOUT["inspect"])
    if code != 0:
        return False, None
    found = [c for c in lines(out) if re.fullmatch(r"[0-9a-f]{64}", c)]
    return True, (found[0] if found else None)


def relayed(line):
    """(R19) A line of a runner's log as the updater prints it, or None: only the runner's own kind of line (its prefix,
    one line of printable characters), and never one that looks like an environment setting."""
    return line if RELAY.fullmatch(line) and not ENV_LINE.search(line.split(": ", 1)[1]) else None


def runners():
    """The IDs of the runners running (a container labelled RUN_LABEL), [] when none, or None when docker can't say."""
    code, out = docker(["ps", "-q", "--no-trunc", "--filter", f"label={RUN_LABEL}", "--filter", "status=running"],
                       TIMEOUT["inspect"])
    return [c for c in lines(out) if re.fullmatch(r"[0-9a-f]{64}", c)] if code == 0 else None


class Watcher:
    """The updater's state between rounds: the ids it has taken (seen), the two sides of the ready check as last run
    (socket: (inst, why, at); files: (ok, why, at)), the readiness last logged, the last ending of a run that had a
    runner (ran: (state, at), for the cool-down) and the runners whose log is relayed."""

    def __init__(self, now=None):
        self.seen, self.socket, self.files, self.ran, self.relaying = set(), None, None, None, set()
        self.recovered = {}   # run -> recovery runners this process started (a runner gone before it counted counts)
        self.said, self.beat_at, self.relayed_at, self.threads = (), None, {}, []
        self.lock = threading.RLock()
        st = read(STATUS)
        if st is not None and st["state"] in ENDINGS:   # (R3) at start, the last ending counts for the cool-down
            self.ran = (st["state"], st["at"])
        elif st is not None:   # (R18) at start, the run status.json names: its runner relayed, or the run settled
            self.settle(st["id"], time.time() if now is None else now)

    def settle(self, run, now):
        """(R18) The run status.json names, when its runner may be gone (at the start, when its log ends, each TICK
        while it's open): an ending is left (and counts for the cool-down); a runner alive is left alone and its log
        relayed (again); with none, preparing or ready_for_backup is failed (nothing was changed), applying or
        rolling_back gets a runner in recovery mode (recover; at most RECOVERIES_MOST), or, when it can't, stuck with
        the way back by hand. When docker can't say, it's asked again next TICK."""
        st = read(STATUS)
        if st is None or st["id"] != run:
            return
        if st["state"] in ENDINGS:
            self.ran = (st["state"], st["at"])
            return
        ok, cid = runner_of(run)
        if not ok:
            return
        if cid is not None:
            if run not in self.relaying and now - self.relayed_at.get(run, -TICK) >= TICK:
                self.relay(run, cid)
            return
        say(L_GONE.format(run=run))
        if st["state"] in ("preparing", "ready_for_backup"):
            state, words = "failed", F_INTERRUPTED
        else:
            rec = read(RECORD)
            words = self.recover(run, st, rec)
            if words is None:   # (a runner in recovery mode: its run, relayed)
                return
            state = "stuck"
            if rec is not None and rec["id"] == run and not rec["ended"]:   # (never recovered from after)
                with contextlib.suppress(OSError):
                    write(RECORD, {**rec, "ended": True, "at": int(time.time())})
        with contextlib.suppress(OSError):   # (folder_ok says why, once)
            write(STATUS, {"protocol": PROTOCOL, "id": run, "state": state, "at": int(now), "stage": st.get("stage"),
                           "message": words})
        self.ran = (state, now)

    def recover(self, run, st, rec):
        """(R10) A run found applying or rolling_back (st) with no runner alive: a runner in recovery mode started for
        it, and relayed (None); or the words it ends stuck with: STUCK_LOOP after RECOVERIES_MOST (counted in its
        record, rec, before each runner starts, and by this process), else STUCK_INTERRUPTED when there's no usable
        record (missing, another run's, ended), the install's labels can't be read, the count can't be written or the
        runner can't be started."""
        if rec is None or rec["id"] != run or rec["ended"]:
            return interrupted_words(run)
        if _ver(version()) and _ver(rec["to"]) and parts(version()) >= parts(rec["to"]):
            return interrupted_words(run)   # (the updater is updated last, after done: this run ended, whatever a record put back says)
        n = max(rec["recoveries"], self.recovered.get(run, 0))
        host = os.environ.get("HOSTNAME", "")
        try:
            inst = labels(host) if CONTAINER_ID.fullmatch(host) else None
        except NotReady:
            inst = None
        if n >= RECOVERIES_MOST:
            say(L_LOOP.format(run=run, n=n))
            fill = way_back(os.path.basename(inst.env) if inst else ".env",
                            os.path.basename(inst.files[0]) if inst else "the compose file", rec["from"], rec["edited"],
                            rec["replaced"], rec["backup"], rec["up_started"])
            return STUCK_LOOP.format(to=rec["to"], n=n, put_back=fill["put_back"], restore=fill["restore"],
                                     restore_said=fill["restore_said"], **{"from": rec["from"]})
        if inst is None:
            return interrupted_words(run)
        try:   # (counted before the runner starts, so one that never gets far counts too: none it can't count)
            write(RECORD, {**rec, "recoveries": n + 1, "at": int(time.time())})
        except OSError:
            once(("record",), L_RECORD)
            return interrupted_words(run)
        self.recovered[run] = n + 1
        if start_runner(run, inst, recover=n + 1) != 0:
            return interrupted_words(run)
        say(L_RECOVER.format(run=run, state=st["state"]))
        ok, cid = runner_of(run)
        if ok and cid is not None:
            self.relay(run, cid)
        return None

    def relay(self, run, cid):
        """(R19) The runner's log followed in a thread of its own (at most RELAY_MOST), each line printed only as
        relayed() lets it; when it ends, the run settled and the ready check run again. Returns the thread."""
        self.relaying.add(run)
        self.relayed_at[run] = time.time()
        t = threading.Thread(target=self._relay, args=(run, cid), name="relay", daemon=True)
        self.threads = [x for x in self.threads if x.is_alive()] + [t]
        t.start()
        return t

    def _relay(self, run, cid):
        """The relay's thread: the log followed, then the run settled; each outlives an error of its own (R21), only
        its kind logged."""
        for step in (lambda: self._follow(cid), lambda: self._ended(run)):
            try:
                step()
            except Exception as e:   # weakened: (R21) the relay's thread outlives an error of its own; only its kind is logged
                once(("odd", "relay", type(e).__name__), L_ODD_RELAY.format(kind=type(e).__name__))

    def _follow(self, cid):
        try:
            p = subprocess.Popen(["docker", "logs", "--follow", cid], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, env=env())
        except OSError:
            p = None
        if p is not None:
            limit = threading.Timer(RELAY_MOST, p.kill)
            limit.daemon = True
            limit.start()
            try:
                while (raw := p.stdout.readline(RELAY_LINE)):
                    line = relayed(raw.decode("utf-8", "replace").rstrip("\r\n"))
                    if line is not None:
                        print(line, flush=True)
            finally:
                limit.cancel()
                p.kill()
                p.wait()
                p.stdout.close()

    def _ended(self, run):
        with self.lock:
            self.relaying.discard(run)
            now = time.time()
            self.settle(run, now)
            self.beat(now, force=True)

    def round(self, now):
        """One round of the loop (every POLL): the heartbeat when due (each TICK), with the open run's runner looked
        for; then request.json; a runner just started has its log relayed."""
        with self.lock:
            if self.beat_at is None or now - self.beat_at >= TICK:
                self.beat(now)
                st = read(STATUS)
                if st is not None and st["state"] not in ENDINGS and st["id"] not in self.relaying:
                    self.settle(st["id"], now)
            run = self.take(now)
            if run is not None:
                self.settle(run, now)

    def take(self, now):
        """(R3) request.json, checked in this order: an id seen, or the one status.json names, or one asked over OLDEST
        ago or AHEAD ahead, is left without an answer (and when docker can't say whether a runner is at work, left for
        the next round); a runner at work, the cool-down, not ready (checked again now) and a version not newer than the
        app's are refused, failed with words (owner question 9). Else claimed (R2): status.json preparing, a heartbeat
        that isn't ready, then its runner started."""
        if not LABEL.fullmatch(version()):
            return
        req = read(REQUEST)
        if req is None or req["id"] in self.seen:
            return
        run, to = req["id"], req["to"]
        self.seen.add(run)
        st = read(STATUS)
        if st is not None and st["id"] == run:
            return
        if now - req["at"] > OLDEST:
            return say(L_OLD.format(run=run))
        if req["at"] - now > AHEAD:
            return say(L_AHEAD.format(run=run))
        busy = runners()
        if busy is None:   # docker can't say: asked again next round (never two runners at once)
            self.seen.discard(run)
            return None
        if busy:   # (its status is its own: nothing written)
            return say(L_REFUSED.format(run=run, why=W_UNDER_WAY))
        if self.ran is not None and self.ran[0] != "done" and now - self.ran[1] < COOL:
            return self.refuse(run, F_COOLING, now)
        ready, why = self.beat(now, force=True)
        if not ready:
            return self.refuse(run, F_NOT_READY.format(why=why), now)
        inst = self.socket[0]
        old = inst.app[0]
        say(L_ASKED.format(run=run, to=to, **{"from": old}))
        if parts(to) <= parts(old):
            return self.refuse(run, F_NOT_NEWER.format(to=to, **{"from": old}), now)
        try:
            write(STATUS, {"protocol": PROTOCOL, "id": run, "state": "preparing", "at": int(now), "stage": S_START,
                           "message": None})
        except OSError:   # (folder_ok says why, once): unclaimed, so no runner
            return None
        self.beat(now, busy=True)   # (claimed: not ready, as its runner starts)
        code = start_runner(run, inst)
        if code != 0:
            return self.refuse(run, F_RUNNER.format(code=code), now)
        say(L_RUNNER.format(run=run))
        return run

    def refuse(self, run, words, now):
        """A request refused: failed with words, so the page says why within seconds. Not a run with a runner, so the
        cool-down doesn't count it."""
        say(L_REFUSED.format(run=run, why=words))
        with contextlib.suppress(OSError):   # (folder_ok says why, once)
            write(STATUS, {"protocol": PROTOCOL, "id": run, "state": "failed", "at": int(now), "stage": None,
                           "message": words})

    def beat(self, now, force=False, busy=False):
        """(Design §5.3 step 0) heartbeat.json: ready only when the socket's side (every TICK) and the files' side
        (every CHECK_EVERY) both say so and no runner is at work (nor docker unable to say). force: both run again now
        (a request, a run's end). busy: a run just claimed. Returns (ready, None or why)."""
        if not LABEL.fullmatch(version()):
            return False, once(("version",), L_NO_VERSION)
        if force or self.socket is None or now - self.socket[2] >= TICK:
            self.socket = (*ready_socket(), now)
        inst, why = self.socket[0], self.socket[1]
        if why is None:
            if force or self.files is None or now - self.files[2] >= CHECK_EVERY:
                self.files = (*ready_files(inst), now)
            why = None if self.files[0] else self.files[1]
        if why is None and (busy or runners() != []):
            why = W_UNDER_WAY
        if why != self.said:
            self.said = why
            say(L_READY if why is None else L_NOT_READY.format(why=why))
        with contextlib.suppress(OSError):   # (folder_ok says why, once)
            write(HEARTBEAT, {"protocol": PROTOCOL, "updater": version(), "at": int(now),
                              "project": inst.project if inst else "", "ready": why is None, "why_not": why})
        self.beat_at = now
        return why is None, why


# ---------------------------------------------------------------- the runner (design §5.3 steps 1-6)

POLICY_PATH, RELEASE_PATH = "/app/docker/update.json", "/app/compose.release.yaml"   # in the app image
FILE_MOST = {POLICY_PATH: MOST, RELEASE_PATH: 256 * 1024}   # bytes read of each (a tar of one regular file)
FILE_WHAT = {POLICY_PATH: POLICY_WHAT, RELEASE_PATH: COMPOSE_WHAT}
POLICY_KEYS = {"release", "one_click_from", "manual_steps"}
SCRATCH = "/tmp"   # the runner's own (a tmpfs of its container): the candidate compose file
NEEDED = ("setup", "app", "web", "receiver")   # the services an install must have (the up list: all but the updater)
SERVICE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,199}")
# (R1) the runner's record of how far a run got: the updater's own (not protocol 1: the app never reads it), written by
# the runner as root and never handed to PUID, read only while root's (the app's user can delete it, never forge it)
RECORD, WHAT_HAPPENED_FILE = "runner.json", "WHAT-HAPPENED.txt"
RECORD_OWNER = 0
SERVICES_MOST = 50


def _services(v):
    """The up list: 4 to SERVICES_MOST distinct service names, NEEDED among them, the updater not."""
    return (type(v) is list and 4 <= len(v) <= SERVICES_MOST and all(type(n) is str and SERVICE.fullmatch(n) for n in v)
            and len(set(v)) == len(v) and set(NEEDED) <= set(v) and "updater" not in v)


OWN = {RECORD: {"protocol": (True, _proto), "id": (True, _id), "from": (True, _ver), "to": (True, _ver),
                "backup": (True, _name), "schema": (True, _int), "replaced": (True, _bool), "old_app": (True, _digest),
                "new_app": (True, _digest), "services": (True, _services), "copied": (True, _bool),
                "edited": (True, _bool), "up_started": (True, _bool), "rolling_back": (True, _bool),
                "ended": (True, _bool), "recoveries": (True, _int), "at": (True, _int)}}
IMAGE_REF = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/:@-]{0,999}")   # an image line of config --images (never an option)
DEFAULT_VERSION = re.compile(r"\$\{SANGUITY_VERSION:-[^}\n]*\}")


def normalize(text):
    """(R13) A compose file's text as the decision compares it: LF line endings, and every ${SANGUITY_VERSION:-X} the
    same (the version the release's sed writes in is the one difference expected)."""
    return DEFAULT_VERSION.sub("${SANGUITY_VERSION:-}", text.replace("\r\n", "\n"))


def decide(host, old, new):
    """(R13, design §5.4) The install's compose file (host) against the running release's (old: None when its image
    has none) and the new release's (new): "leave" (the release doesn't change it, or it already is the new one),
    "replace" (it is the running release's own, so the new one replaces it), or None (edited by hand and changed by the
    release, or no telling): refused."""
    h, n = normalize(host), normalize(new)
    if old is None:
        return "leave" if h == n else None
    o = normalize(old)
    if o == n:
        return "leave"
    return "replace" if h == o else None


VERSION_SETTING = re.compile(rb"^([ \t]*(?:export[ \t]+)?)SANGUITY_VERSION[ \t]*=")
VERSION_NOTE = b"# the version this install runs, written by the one-click update (#1598)"


def env_edit(data, to):
    """(R14) .env's bytes with to written in: each SANGUITY_VERSION line replaced (what precedes the name, and its line
    ending, kept); with none, one added at the end, after a note (a line ending first when the file has none at its
    end; CRLF when the file has any). Every other byte as it was."""
    rows, found = data.split(b"\n"), False
    for i, row in enumerate(rows):
        body, cr = (row[:-1], b"\r") if row.endswith(b"\r") else (row, b"")
        m = VERSION_SETTING.match(body)
        if m:
            rows[i], found = m.group(1) + b"SANGUITY_VERSION=" + to.encode() + cr, True
    out = b"\n".join(rows)
    if not found:
        eol = b"\r\n" if b"\r\n" in data else b"\n"
        if out and not out.endswith(b"\n"):
            out += eol
        out += VERSION_NOTE + eol + b"SANGUITY_VERSION=" + to.encode() + eol
    return out


def read_plain(path):
    """(R15) A project file's bytes and its stat: opened without following a link, a regular file, at most TEXT_MOST
    bytes. Raises Stop with the words why not (W_*)."""
    name = os.path.basename(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise Stop(W_NO_ENV.format(name=name)) from None
    except OSError as e:
        raise Stop(W_NOT_PLAIN.format(name=name) if e.errno == errno.ELOOP else W_CANT_READ.format(name=name)) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Stop(W_NOT_PLAIN.format(name=name))
        data = b""
        while len(data) <= TEXT_MOST and (chunk := os.read(fd, TEXT_MOST + 1 - len(data))):
            data += chunk
    except OSError:
        raise Stop(W_CANT_READ.format(name=name)) from None
    finally:
        os.close(fd)
    if len(data) > TEXT_MOST:
        raise Stop(W_CANT_READ.format(name=name))
    return data, st


def write_like(path, data, st):
    """(R15) A project file written in place as the one it replaces (st): a temp file of its own beside it, written,
    given its mode and then its owner, fsynced, put in place (a link at the name is replaced, never followed), then the
    folder fsynced. Raises OSError, leaving nothing of it."""
    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f".{name}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            os.fchmod(fd, stat.S_IMODE(st.st_mode))   # (while it's the runner's own: root without FOWNER)
            os.fchown(fd, st.st_uid, st.st_gid)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    except BaseException:   # weakened: never kept: the temp file removed, then the error raised again
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    _fsync_folder(folder)


def copy_before(path, old):
    """The copy kept before the update: <name>.before-update-<old>, the same bytes, mode and owner (an older copy, or a
    link, at that name replaced). Returns the file's (bytes, stat), as read for it."""
    data, st = read_plain(path)
    write_like(f"{path}.before-update-{old}", data, st)
    return data, st


def repo_of(ref):
    """An image reference's repository: without its @digest, and without its :tag (a : after the last /)."""
    name = ref.split("@", 1)[0]
    colon = name.rfind(":")
    return name[:colon] if colon > name.rfind("/") else name


class Stop(Exception):
    """The run ends here, with words: F_* before the stop, A_* after it. None: the run isn't this runner's (no claim),
    so nothing is written."""
    def __init__(self, words=None):
        super().__init__(words)
        self.words = words


class Status:
    """status.json for one run (R6): written whole at each change, and again every STATUS_EVERY with a fresh at while
    the runner works (from its first write), so the app's silences (15 minutes; 30 for update --end once applying) only
    ever mean a runner that's gone. An ending stops the ticker. One lock: a tick never interleaves with a change. A
    write that fails raises until the stop (the run stops on it); after it (after_stop), it's logged once and the
    update goes on."""

    def __init__(self, run):
        self.run, self.doc, self.writes, self.lock = run, None, 0, threading.Lock()
        self.done, self.after_stop, self.ticker = threading.Event(), False, None

    def set(self, state, stage=None, message=None):
        self._put(state, stage, message, False)

    def end(self, state, stage=None, message=None):
        self._put(state, stage, message, True)

    def _put(self, state, stage, message, ending):
        with self.lock:
            if ending:
                self.done.set()
            self.doc = {"protocol": PROTOCOL, "id": self.run, "state": state, "stage": stage, "message": message}
            try:
                self._write()
            except OSError:
                once(("status",), L_STATUS)
                if not self.after_stop:
                    raise
            if self.ticker is None and not self.done.is_set():
                self.ticker = threading.Thread(target=self._tick, name="status-ticker", daemon=True)
                self.ticker.start()

    def _write(self):
        write(STATUS, {**self.doc, "at": int(time.time())})
        self.writes += 1

    def _tick(self):
        while not self.done.wait(STATUS_EVERY):
            with self.lock:
                if not self.done.is_set():
                    try:
                        self._write()
                    except OSError:
                        once(("status",), L_STATUS)


def _member(data, name, most):
    """The text of a tar (`docker cp SRC -`) holding exactly one regular file, named name, at most most bytes of UTF-8;
    else None."""
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as t:
            found = t.getmembers()
            if len(found) != 1 or not found[0].isreg() or found[0].name != name or found[0].size > most:
                return None
            body = t.extractfile(found[0]).read(most + 1)
    except (tarfile.TarError, EOFError, OSError, ValueError):
        return None
    try:
        return body.decode("utf-8") if len(body) <= most else None
    except UnicodeDecodeError:
        return None


class Runner:
    """One run (design §5.3), in a container of its own (R4): the claim, the images and files checked, the commit
    point, then the stop, the copies, the edit, the start and the checks, and the updater updated last."""

    def __init__(self, run, updater_cid, recover=False):
        self.run, self.updater_cid, self.status, self.recovering = run, updater_cid, Status(run), recover
        self.inst = self.old = self.to = self.digest = self.updater_digest = None
        self.new_app = self.new_updater = self.new_compose = self.old_compose = self.decision = self.services = None
        self.backup = self.schema = self.old_app = None
        self.stopped = self.old_unread = False
        self.rec = {}   # (R1) the record, as last written: its flags say how far the run got
        self.ending = self.first = self.old_services = self.found = None

    def flag(self, name):
        return bool(self.rec.get(name))

    def note(self, **flags):
        """(R1) The record written whole with flags set and a fresh at, before the step each records (so it never
        understates); kept here only once written. Raises OSError."""
        rec = {**self.rec, **flags}
        write(RECORD, {**rec, "at": int(time.time())})
        self.rec = rec

    def noted(self, **flags):
        """note(), going on when it can't be written (in the rollback and at an ending): logged once."""
        try:
            self.note(**flags)
        except OSError:
            self.rec.update(flags)
            once(("record",), L_RECORD)

    def stage(self, state, words):
        self.status.set(state, words)
        say(words)

    def claim(self):
        """(R2) status.json names this run in preparing (the updater's claim), and request.json names it: else Stop(None),
        nothing written."""
        st, req = read(STATUS), read(REQUEST)
        if not (st and st["id"] == self.run and st["state"] == "preparing" and req and req["id"] == self.run):
            raise Stop(None)
        self.to, self.digest, self.updater_digest = req["to"], req["digest"], req["updater_digest"]
        p = folder_ok()
        if p is not None:   # (R7) the last stuck run's account goes with a new run
            with contextlib.suppress(OSError):
                os.remove(os.path.join(p, WHAT_HAPPENED_FILE))
        self.status.set("preparing", S_START)

    def prepare(self):
        """(Design §5.3 steps 1-2) The claim; the install and the app's version, as the updater read them; to newer; the
        files; both images pulled by digest and checked; the new image's update.json and compose file, and the running
        one's compose file, read without running them; update.json's rules. Raises Stop before anything changes."""
        self.claim()
        try:
            self.inst = labels(self.updater_cid)
            if repository() is None:
                raise NotReady(W_IMAGE)
            self.old, app_cid, app_image = self.inst.app = app_version(self.inst)
            self.old_app = app_image
        except NotReady as e:
            raise Stop(F_NOT_READY.format(why=e.words)) from None
        if parts(self.to) <= parts(self.old):
            raise Stop(F_NOT_NEWER.format(to=self.to, **{"from": self.old}))
        ok, why = check_files(self.inst.dir, self.inst.files, self.inst.env)
        if not ok:
            raise Stop(F_FILES.format(why=why))
        self.stage("preparing", S_DOWNLOAD.format(to=self.to))
        repo = repository()
        self.new_app = self.pull("app", repo, self.digest)
        self.new_updater = self.pull("updater", repo + "-updater", self.updater_digest)
        self.stage("preparing", S_CHECK.format(to=self.to))
        new = self.files_of(self.new_app, (POLICY_PATH, RELEASE_PATH), new=True)
        self.new_compose = new[RELEASE_PATH]
        if not X_IMAGE.search(self.new_compose) or BUILD.search(self.new_compose):
            raise Stop(F_READ.format(what=COMPOSE_WHAT, to=self.to, code=0))
        self.old_compose = self.files_of(app_image, (RELEASE_PATH,), new=False)[RELEASE_PATH]
        try:
            doc = json.loads(new[POLICY_PATH])
        except (ValueError, RecursionError):
            doc = None
        self.policy(doc)
        try:
            host = _text(self.inst.files[0])
        except OSError:
            raise Stop(F_FILES.format(why=W_CANT_READ.format(name=os.path.basename(self.inst.files[0])))) from None
        if host is None:
            raise Stop(F_FILES.format(why=W_NOT_RELEASE))
        self.decision = decide(host, self.old_compose, self.new_compose)
        if self.decision is None:
            raise Stop(F_EDITED.format(to=self.to) if self.old_compose is not None
                       else F_OLD_UNREADABLE.format(**{"from": self.old}))
        self.candidate()
        self.stage("ready_for_backup", S_BACKUP)

    def candidate(self):
        """(R12) The install's compose files as they will be, read by compose with the new version written in
        (SANGUITY_VERSION in its environment wins over .env's; the new compose file in place of the first, when it is
        replaced): Sanguity's images only the two just checked, and on this machine every image they name (up never
        pulls); setup, app, web and receiver among the services. The up list: the services but the updater."""
        files = self.inst.files
        path = None
        if self.decision == "replace":
            path = os.path.join(SCRATCH, f"candidate-{self.run[:8]}.yaml")
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(self.new_compose.encode("utf-8"))
            files = [path, *files[1:]]
        try:
            base, extra = compose_args(self.inst, files), {"SANGUITY_VERSION": self.to}
            code, out = docker([*base, "config", "--images"], TIMEOUT["config"], extra)
            images = list(dict.fromkeys(lines(out)))
            if code != 0 or not images or not all(IMAGE_REF.fullmatch(i) for i in images):
                raise Stop(F_COMPOSE.format(to=self.to, code=code))
            repo = repository()
            mine = {repo: f"{repo}:{self.to}", repo + "-updater": f"{repo}-updater:{self.to}"}
            if f"{repo}:{self.to}" not in images or any(mine.get(repo_of(i).lower(), i) != i for i in images):
                raise Stop(F_OTHER_IMAGES.format(to=self.to))
            if any(docker(["image", "inspect", "--format", ID_FORMAT, i], TIMEOUT["inspect"])[0] != 0 for i in images):
                raise Stop(F_NOT_LOCAL)
            code, out = docker([*base, "config", "--services"], TIMEOUT["config"], extra)
            services = list(dict.fromkeys(lines(out)))
            if code != 0 or not all(SERVICE.fullmatch(n) for n in services):
                raise Stop(F_COMPOSE.format(to=self.to, code=code))
            if not set(NEEDED) <= set(services):
                raise Stop(F_SERVICES.format(to=self.to))
            self.services = [n for n in services if n != "updater"]
        finally:
            if path is not None:
                with contextlib.suppress(OSError):
                    os.remove(path)

    def cancelled(self):
        c = read(CANCEL)
        return c is not None and c["id"] == self.run

    def wait_for_backup(self):
        """(R5, the commit point) Polls every POLL, for at most BACKUP_WAIT_MOST: a cancel.json naming the run stands it
        down (cancelled, False); a backup.json naming it is taken by renaming it to taken.json (gone first: the app
        withdrew it, so polling goes on), then taken.json is read back and only it is used (its name and schema). True:
        the backup is taken and no cancel names the run, so it applies."""
        end = time.monotonic() + BACKUP_WAIT_MOST
        while True:
            if self.cancelled():
                self.status.end("cancelled", S_BACKUP)
                return False
            doc = read(BACKUP)
            if doc is not None and doc["id"] == self.run:
                try:
                    os.rename(os.path.join(MAILBOX, BACKUP), os.path.join(MAILBOX, TAKEN))
                except FileNotFoundError:   # the app's rename won: withdrawn
                    pass
                except OSError:
                    raise Stop(F_RENAME) from None
                else:
                    taken = read(TAKEN)
                    if taken is None or taken["id"] != self.run:
                        raise Stop(F_TAKEN_ODD)
                    self.backup, self.schema = taken["name"], taken["schema"]
                    if self.cancelled():
                        self.status.end("cancelled", S_BACKUP)
                        return False
                    return True
            if time.monotonic() >= end:
                raise Stop(F_BACKUP_WAIT)
            time.sleep(POLL)

    def apply(self):
        """(Design §5.3 step 4) The files checked, the decision made and the candidate read again, as they are after the
        wait (a compose file edited during it never overwritten, an override or .env edited during it read by compose);
        then Sanguity stopped, the copies kept, and the version written in: .env, and the compose file when it is
        replaced. True when applied; False when it went back (go_back). Raises Stop before the stop."""
        inst, old, to = self.inst, self.old, self.to
        env_name, compose_name = os.path.basename(inst.env), os.path.basename(inst.files[0])
        try:
            read_plain(inst.env)
            host, _ = read_plain(inst.files[0])
        except Stop as e:
            raise Stop(F_FILES.format(why=e.words)) from None
        ok, why = check_files(inst.dir, inst.files, inst.env)
        if not ok:
            raise Stop(F_FILES.format(why=why))
        try:
            text = host.decode("utf-8")
        except UnicodeDecodeError:
            raise Stop(F_FILES.format(why=W_NOT_RELEASE)) from None
        self.decision = decide(text, self.old_compose, self.new_compose)
        if self.decision is None:
            raise Stop(F_EDITED.format(to=to) if self.old_compose is not None
                       else F_OLD_UNREADABLE.format(**{"from": old}))
        self.candidate()   # the compose files and .env as they are now (Stop: nothing changed)
        replace = self.decision == "replace"
        self.rec = {"protocol": PROTOCOL, "id": self.run, "from": old, "to": to, "backup": self.backup,
                    "schema": self.schema, "replaced": replace, "old_app": self.old_app, "new_app": self.new_app,
                    "services": self.services, "copied": False, "edited": False, "up_started": False,
                    "rolling_back": False, "ended": False, "recoveries": 0}
        try:
            self.note()
        except OSError:
            raise Stop(F_RECORD) from None
        self.stage("applying", S_STOP.format(**{"from": old}))   # (a write that fails here stops it: nothing changed)
        self.status.after_stop = self.stopped = True
        try:
            code, _ = docker([*compose_args(inst), "stop", "app", "web", "receiver"], TIMEOUT["stop"])
            if code != 0:
                raise Stop(A_STOP.format(code=code, **{"from": old}))
            self.stage("applying", S_COPY.format(env=env_name, compose=compose_name))
            env_data, env_st = self.keep(inst.env)
            _, compose_st = self.keep(inst.files[0])
            self.record(copied=True)
            self.stage("applying", S_WRITE.format(to=to, files=f"{env_name} and {compose_name}" if replace else env_name))
            self.record(edited=True)
            self.put(inst.env, env_edit(env_data, to), env_st)
            if replace:
                self.put(inst.files[0], self.new_compose.encode("utf-8"), compose_st)
        except Stop as e:
            return self.after_stop_failed(e.words)
        return True

    def start(self):
        """(Design §5.3 step 5) The new version started: up, waiting for its health checks, never pulling nor building
        (both images are here, checked), the services but the updater. True, or False when it went back."""
        self.stage("applying", S_UP.format(to=self.to))
        try:
            self.record(up_started=True)
        except Stop as e:
            return self.after_stop_failed(e.words)
        code, _ = docker([*compose_args(self.inst), "up", "-d", "--wait", "--wait-timeout", str(UP_WAIT), "--pull", "never",
                          "--no-build", *self.services], TIMEOUT["up"])
        return True if code == 0 else self.after_stop_failed(A_UP.format(to=self.to, code=code))

    def verify(self):
        """(R16) After up's exit 0, the checks (R5) for to and the new image just checked. True, or False when it went
        back (go_back)."""
        self.stage("applying", S_VERIFY.format(to=self.to))
        why = self.checks(self.to, self.new_app)
        return True if why is None else self.go_back(why)

    def checks(self, version, image, back=False):
        """(R5) None, or the words why not (A_*; back: B_*): the app says it runs version; the running app container
        runs image; started.json names the run and version within STARTED_WAIT (the app writes it for to while the
        status is applying, for from while it is rolling_back)."""
        fill = {"to": version, "from": version}
        code, out = docker([*compose_args(self.inst), "exec", "-T", "app", "printenv", "SANGUITY_IMAGE_VERSION"],
                           TIMEOUT["exec"])
        said = lines(out) if code == 0 else []
        running = said[0] if len(said) == 1 else ""
        if running != version:
            return (B_VERSION if back else A_VERSION).format(
                version=running if LABEL.fullmatch(running) else ANOTHER_VERSION, **fill)
        app = app_container(self.inst)
        if app is None or app[1] != image:
            return B_IMAGE if back else A_IMAGE
        end = time.monotonic() + STARTED_WAIT
        while True:
            st = read(STARTED)
            if st is not None and st["id"] == self.run and st["version"] == version:
                return None
            if time.monotonic() >= end:
                return (B_STARTED if back else A_STARTED).format(**fill)
            time.sleep(POLL)

    def finish(self):
        """(R17) done, written first; then the updater itself updated, last (it is recreated on the new image). A failure
        there is logged; the run stays done."""
        self.noted(ended=True)   # (just before done: done stays the last write before the updater's own update)
        self.status.end("done")
        self.ending = "done"
        say(L_ENDED.format(state="done"))
        code, _ = docker([*compose_args(self.inst), "up", "-d", "--no-deps", "--pull", "never", "--no-build", "updater"],
                         TIMEOUT["self"])
        if code != 0:
            say(L_SELF.format(to=self.to, code=code))

    def failed(self, words):
        """Ended before the stop: failed, with the stage it stopped at. Nothing was changed."""
        with contextlib.suppress(OSError):   # (a status that can't be written: logged once by Status)
            self.status.end("failed", (self.status.doc or {}).get("stage"), words)
        say(L_ENDED_WHY.format(state="failed", message=words))
        self.ending = "failed"
        return "failed"

    def go(self):
        """The run (design §5.3): prepare, the commit point, apply, start, verify, done; once Sanguity was stopped, any
        failure goes back (go_back). Returns how it ended (R6: done, rolled_back, stuck, failed, cancelled; None: the
        run isn't this runner's, nothing written). (R21) Every error ends it with words: before the stop failed, after
        it going back; only the error's kind is said, never a traceback."""
        try:
            if self.recovering:
                self.recover()
                return self.ending
            self.prepare()
            if not self.wait_for_backup():
                say(L_ENDED.format(state="cancelled"))
                self.ending = "cancelled"
            elif self.apply() and self.start() and self.verify():
                self.finish()
            return self.ending
        except Stop as e:
            if e.words is None:
                return None
            if self.stopped and self.ending is None:
                self.go_back(e.words)
                return self.ending
            return self.ending or self.failed(e.words)
        except Exception as e:   # weakened: (R21) any error of its own ends the run with words; its kind only, no traceback
            kind = type(e).__name__
            say(L_ERROR.format(kind=kind))
            if self.ending is not None:   # (after its ending: as it ended)
                return self.ending
            if self.recovering and self.found is None:   # (recovery mode, before the status was read: maybe not its run)
                return None
            if self.recovering and not self.stopped:   # (recovery mode, before the record is loaded)
                return self.interrupted(self.found, None)
            if not self.stopped:
                return self.failed(F_ERROR.format(kind=kind))
            self.go_back(A_ERROR.format(kind=kind))
            return self.ending
        finally:
            self.status.done.set()

    def record(self, **flags):
        """note() after the stop, before a step: Stop(A_RECORD) when it can't be written (the step isn't taken)."""
        try:
            self.note(**flags)
        except OSError:
            raise Stop(A_RECORD) from None

    def keep(self, path):
        try:
            return copy_before(path, self.old)
        except OSError as e:
            raise Stop(A_COPY.format(name=os.path.basename(path), error=e.strerror or type(e).__name__)) from None

    def put(self, path, data, st):
        try:
            write_like(path, data, st)
        except OSError as e:
            raise Stop(A_WRITE.format(name=os.path.basename(path), error=e.strerror or type(e).__name__)) from None

    def after_stop_failed(self, why):
        """Once Sanguity was stopped, a failure goes back (go_back). Returns False."""
        return self.go_back(why)

    def recover(self):
        """(R9) Recovery mode: a run found applying or rolling_back with no runner alive (a restart of the machine or
        of Docker). Without a record of it (runner.json: root's, naming the run, not ended) or the install's labels, or
        with an app running an image neither the record's old_app nor its new_app, Sanguity stopped and stuck with the
        interrupted words. Else, from the record: going back again when it was
        going back; done when the new version may have started and is healthy and checks out (R5), else going back
        (with the restore); before up, rolled_back alone when the version before is healthy and checks out and the
        files are as before, else going back. Stop(None): the status doesn't name the run applying or rolling_back."""
        st = read(STATUS)
        if not (st is not None and st["id"] == self.run and st["state"] in ("applying", "rolling_back")):
            raise Stop(None)
        self.found = st
        rec = read(RECORD)
        try:
            inst = labels(self.updater_cid)
        except NotReady:
            inst = None
        if rec is None or rec["id"] != self.run or rec["ended"] or inst is None:
            return self.interrupted(st, inst, rec)
        app = app_container(inst)   # (an app on neither image: Sanguity changed by hand since, the record no guide)
        if app is not None and app[1] not in (rec["old_app"], rec["new_app"]):
            return self.interrupted(st, inst, rec)
        self.inst, self.rec = inst, {k: v for k, v in rec.items() if k != "at"}
        self.old, self.to, self.backup, self.schema = rec["from"], rec["to"], rec["backup"], rec["schema"]
        self.old_app, self.new_app, self.services = rec["old_app"], rec["new_app"], rec["services"]
        self.decision = "replace" if rec["replaced"] else "leave"
        self.stopped = self.status.after_stop = True
        self.stage(st["state"], S_RECOVER)   # (the updater counted this recovery in the record before starting it)
        if st["state"] == "rolling_back" or self.flag("rolling_back"):
            return self.go_back(R_INTERRUPTED)
        if self.flag("up_started"):
            if self.healthy() and self.checks(self.to, self.new_app) is None:
                return self.finish()
            return self.go_back(R_INTERRUPTED)
        if self.as_before() and self.healthy():   # (the files first: no wait for health when they aren't)
            # (rolling_back: the app writes started.json for from only then)
            self.stage("rolling_back", S_RB_VERIFY.format(**{"from": self.old}))
            if self.checks(self.old, self.old_app, back=True) is None:
                self.first = R_INTERRUPTED
                return self.ended("rolled_back", ROLLED_BACK_FILES.format(why=R_INTERRUPTED, to=self.to,
                                                                          **{"from": self.old}))
        return self.go_back(R_INTERRUPTED)

    def interrupted(self, st, inst, rec=None):
        """(R9 step 2) Recovery can't tell how far the run got: Sanguity stopped (when the install is known), then
        stuck with the interrupted words; a record naming the run marked ended, so it's never recovered from."""
        if inst is not None:
            docker([*compose_args(inst), "stop", "app", "web", "receiver"], TIMEOUT["stop"])
        words = interrupted_words(self.run)
        self.ending, self.status.after_stop = "stuck", True
        self.status.end("stuck", st.get("stage"), words)
        if rec is not None and rec["id"] == self.run and not rec["ended"]:
            self.rec = {k: v for k, v in rec.items() if k != "at"}
            self.noted(ended=True)
        say(L_ENDED_WHY.format(state="stuck", message=words))
        return False

    def healthy(self):
        """(R11) True once app, web and receiver each have one container running and healthy (their health checks
        run every minute: after a restart they say starting first), asked every HEALTH_EVERY for at most HEALTH_WAIT."""
        end = time.monotonic() + HEALTH_WAIT
        while True:
            if all(self.one_healthy(n) for n in ("app", "web", "receiver")):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(HEALTH_EVERY)

    def one_healthy(self, service):
        code, out = docker(["ps", "-q", "--no-trunc", "--filter", f"label={COMPOSE}project={self.inst.project}",
                            "--filter", f"label={COMPOSE}service={service}", "--filter", "status=running",
                            "--filter", "health=healthy"], TIMEOUT["inspect"])
        found = lines(out) if code == 0 else []
        return len(found) == 1 and re.fullmatch(r"[0-9a-f]{64}", found[0]) is not None

    def as_before(self):
        """(R9 step 6) .env and (when replaced) the compose file as they were before the update: not edited, or each
        byte-equal to its copy."""
        if not self.flag("edited"):
            return True
        for path in [self.inst.env, *([self.inst.files[0]] if self.rec["replaced"] else [])]:
            try:
                if read_plain(path)[0] != read_plain(f"{path}.before-update-{self.old}")[0]:
                    return False
            except Stop:
                return False
        return True

    def stop_list(self):
        """(Owner question 7) Fallback service list for stop_services(): the up list (and the old one, once read) but setup."""
        return [n for n in dict.fromkeys([*(self.services or []), *(self.old_services or [])]) if n != "setup"]

    def stop_services(self):
        """Stop the project's running services (except updater and setup) using the active compose file's services,
        and stop any running non-updater/non-setup project containers absent from it whose service belongs to the old
        or new compose file (since `docker compose stop` fails on service names not in the active file, and unrelated
        containers sharing the project label must never be stopped). Returns 0 when listing containers, stopping
        orphans and `docker compose stop` all succeeded, else the first non-zero exit code. The old copy unread
        isn't a failure: old_unread is set, and stuck() then says Sanguity may still be running."""
        base = compose_args(self.inst)
        code, out = docker([*base, "config", "--services"], TIMEOUT["config"])
        present = ([n for n in dict.fromkeys(lines(out)) if SERVICE.fullmatch(n) and n not in ("updater", "setup")]
                   if code == 0 else [])
        if not present:
            present = self.stop_list() or ["app", "web", "receiver"]
        known, kcode = set(self.stop_list()), 0
        if self.flag("copied") and self.flag("replaced"):   # the old file's services, from the copy this run made
            copy = f"{self.inst.files[0]}.before-update-{self.old}"
            kcode, kout = docker([*compose_args(self.inst, [copy, *self.inst.files[1:]]), "config", "--services"],
                                 TIMEOUT["config"])
            known |= {n for n in lines(kout) if SERVICE.fullmatch(n)} if kcode == 0 else set()
        pcode, pout = docker(["ps", "--no-trunc",
                              "--filter", f"label={COMPOSE}project={self.inst.project}",
                              "--filter", f"label={COMPOSE}oneoff=False",
                              "--filter", "status=running",
                              "--filter", "status=restarting",
                              "--format", '{{.ID}} {{.Label "com.docker.compose.service"}}'],
                             TIMEOUT["inspect"])
        orphans = []
        if pcode == 0:
            for line in lines(pout):
                cols = line.split(None, 1)
                if len(cols) != 2:
                    continue
                cid, svc = cols
                if not re.fullmatch(r"[0-9a-f]{64}", cid) or cid == self.updater_cid:
                    continue
                if svc in ("updater", "setup") or svc in present or svc not in known:
                    continue
                orphans.append(cid)
        ecode = docker(["stop", *orphans], TIMEOUT["stop"])[0] if orphans else 0
        scode, _ = docker([*base, "stop", *present], TIMEOUT["stop"])
        self.old_unread = kcode != 0   # an old-only service may still run: stuck() says so, the rollback goes on
        return pcode or ecode or scode

    def go_back(self, why):
        """(R2, design §5.5) Back to the version before, why (A_* or R_INTERRUPTED) the reason: Sanguity stopped; .env
        and the compose file put back from their copies when they may have been edited; the backup made just before
        restored with the old image once the new version may have started (restore --rollback, the app's own guard);
        then the old compose files read, the version before started and checked (R5). rolled_back, saying why; or
        stuck (R7) when a step fails, nothing run after it (never up over a restore that didn't finish). The status
        ticker writes through every step, the restore and up too (R2-2). Returns False."""
        self.first = why
        restored = False
        try:
            # (R3) before the stop: the rollback's up removes its container, and its log; not when going back again
            # (the first time read it, and the app container may be the old one's by now)
            if self.flag("up_started") and not self.flag("rolling_back"):
                self.app_tail()
            base, old = compose_args(self.inst), {"from": self.old}
            self.stage("rolling_back", S_RB_STOP.format(**old))
            self.noted(rolling_back=True)
            code = self.stop_services()
            if code != 0:
                return self.stuck(B_STOP.format(code=code), stop=False)
            if self.flag("edited"):
                paths = [self.inst.env, *([self.inst.files[0]] if self.rec["replaced"] else [])]
                self.stage("rolling_back", S_RB_FILES.format(files=" and ".join(os.path.basename(p) for p in paths)))
                for path in paths:
                    failed = self.put_back(path)
                    if failed:
                        return self.stuck(failed)
            if self.flag("up_started"):
                self.stage("rolling_back", S_RB_RESTORE.format(backup=self.backup))
                code, _ = docker([*base, "run", "--rm", "--no-deps", "-T", "app", "python", "-m", "server.manage",
                                  "restore", "--rollback", "/backups/" + self.backup, "--yes"], TIMEOUT["restore"])
                if code != 0:
                    return self.stuck(B_RESTORE.format(code=code))
                restored = True
            self.stage("rolling_back", S_RB_UP.format(**old))
            code, out = docker([*base, "config", "--services"], TIMEOUT["config"])
            services = list(dict.fromkeys(lines(out)))
            if code != 0 or not all(SERVICE.fullmatch(n) for n in services) or not set(NEEDED) <= set(services):
                return self.stuck(B_COMPOSE.format(code=code))
            self.old_services = [n for n in services if n != "updater"]
            code, _ = docker([*base, "up", "-d", "--wait", "--wait-timeout", str(UP_WAIT), "--pull", "never",
                              "--no-build", *self.old_services], TIMEOUT["up"])
            if code != 0:
                return self.stuck(B_UP.format(code=code, **old))
            self.stage("rolling_back", S_RB_VERIFY.format(**old))
            failed = self.checks(self.old, self.old_app, back=True)
            if failed:
                return self.stuck(failed)
            words = (ROLLED_BACK_RESTORED if restored else ROLLED_BACK_FILES).format(
                why=why, to=self.to, backup=self.backup, **old)
            return self.ended("rolled_back", words)
        except Exception as e:   # weakened: (R21) an error of its own while going back is stuck; its kind only
            kind = type(e).__name__
            say(L_ERROR.format(kind=kind))
            if self.ending is None:
                words = B_ERROR.format(kind=kind)
                try:
                    self.stuck(words)
                except Exception:   # weakened: (R21) the way back's own words failing too: stuck, with why alone
                    self.ending = "stuck"
                    self.status.end("stuck", (self.status.doc or {}).get("stage"), words)
            return False

    def app_tail(self):
        """(R8, owner question 4) The new app's last 20 log lines, in the runner's log only (relayed by the updater,
        never stored nor shown): the project's one app container (a service's, not a one-off), each line printed only
        when it is one line of printable characters, at most 500, with no = and no @, and not like a setting."""
        code, out = docker(["ps", "-a", "-q", "--no-trunc", "--filter", f"label={COMPOSE}project={self.inst.project}",
                            "--filter", f"label={COMPOSE}service=app", "--filter", f"label={COMPOSE}oneoff=False"],
                           TIMEOUT["inspect"])
        found = lines(out) if code == 0 else []
        if len(found) != 1 or not re.fullmatch(r"[0-9a-f]{64}", found[0]):
            return
        code, out = docker(["logs", "--tail", "20", found[0]], TIMEOUT["logs"], err=True)
        if code != 0:
            return
        for line in out.decode("utf-8", "replace").splitlines():
            if APP_LINE.fullmatch(line) and not ENV_LINE.search(line):
                say(L_APP_SAID.format(to=self.to, line=line))

    def put_back(self, path):
        """(R2 step 4) path put back from its copy, the same bytes, mode and owner. None, or the words why not."""
        name = os.path.basename(path)
        copy = f"{path}.before-update-{self.old}"
        if not os.path.lexists(copy):
            return B_COPY_GONE.format(name=name, **{"from": self.old})
        try:
            data, st = read_plain(copy)
            write_like(path, data, st)
        except Stop as e:   # (its copy a link, not a file, or unreadable: W_* words)
            return B_PUT.format(name=name, error=e.words.rstrip("."))
        except OSError as e:
            return B_PUT.format(name=name, error=e.strerror or type(e).__name__)
        return None

    def ended(self, state, words):
        """An ending after the stop (rolled_back, stuck): the status, then the record (ended), then the log."""
        self.ending = state
        self.status.end(state, (self.status.doc or {}).get("stage"), words)
        self.noted(ended=True)
        say(L_ENDED_WHY.format(state=state, message=words))
        return False

    def stuck(self, why, stop=True):
        """(R7) Going back failed too (why, B_*): Sanguity stopped (best effort; not again when that stop was what
        failed: never retried), then stuck with the way back by hand as the run went (way_back), in WHAT-HAPPENED.txt
        as well (written first, so the status names it only once it's there), and in the log. Returns False."""
        stopped = False
        if stop:
            stopped = self.stop_services() == 0 and not self.old_unread
        stage = (self.status.doc or {}).get("stage") or ""
        fill = way_back(os.path.basename(self.inst.env), os.path.basename(self.inst.files[0]), self.old,
                        self.flag("edited"), self.flag("replaced"), self.backup, self.flag("up_started"))
        words = STUCK_BACK.format(to=self.to, first=self.first, stage=stage, why=why,
                                  stopped=STUCK_STOPPED if stopped else STUCK_MAY_RUN, put_back=fill["put_back"],
                                  restore=fill["restore"], **{"from": self.old})
        try:
            write_text(WHAT_HAPPENED_FILE, WHAT_HAPPENED.format(
                run=self.run, when=time.strftime("%Y-%m-%d %H:%M", time.gmtime()), words=words, to=self.to,
                cp_lines=fill["cp_lines"], restore_line=fill["restore_line"], restore_said=fill["restore_para"],
                **{"from": self.old}))
            written = True
        except OSError:   # (folder_ok says why, once; the status and the log still say the way back)
            written = False
        words += WHAT_SAYS if written else ""
        self.ending = "stuck"
        self.status.end("stuck", stage, words)
        self.noted(ended=True)
        if written:
            say(L_WHAT)
        say(L_ENDED_WHY.format(state="stuck", message=words))
        return False

    def pull(self, which, repo, digest):
        """One image pulled by the digest the request names, tagged :to, then checked: its RepoDigests hold repo@digest
        and its version label is to. Returns its ID."""
        ref, tag = f"{repo}@{digest}", f"{repo}:{self.to}"
        code, _ = docker(["pull", ref], TIMEOUT["pull"])
        if code == 0:
            code, _ = docker(["tag", ref, tag], TIMEOUT["inspect"])
        if code != 0:
            raise Stop(F_PULL.format(to=self.to, which=which, code=code))
        doc = image_of(tag)
        if doc is None or ref not in doc["digests"]:
            raise Stop(F_DIGEST.format(to=self.to, which=which))
        if doc["labels"].get("org.opencontainers.image.version") != self.to:
            raise Stop(F_LABEL.format(to=self.to, which=which))
        return doc["id"]

    def files_of(self, image, paths, new):
        """{path: its text} from an image, never run: a container created (no network, labelled with the run), each
        path copied out as a tar, the container removed. new: a file that can't be read is Stop F_READ; else None."""
        code, out = docker(["create", "--network", "none", "--label", f"{RUN_LABEL}={self.run}", image], TIMEOUT["inspect"])
        made = lines(out) if code == 0 else []
        if len(made) != 1 or not re.fullmatch(r"[0-9a-f]{64}", made[0]):
            if new:
                raise Stop(F_READ.format(what=FILE_WHAT[paths[0]], to=self.to, code=code))
            return dict.fromkeys(paths)
        got = {}
        try:
            for path in paths:
                code, data = docker(["cp", f"{made[0]}:{path}", "-"], TIMEOUT["inspect"])
                got[path] = _member(data, os.path.basename(path), FILE_MOST[path]) if code == 0 else None
                if got[path] is None and new:
                    raise Stop(F_READ.format(what=FILE_WHAT[path], to=self.to, code=code))
        finally:
            docker(["rm", "-f", "-v", made[0]], TIMEOUT["inspect"])
        return got

    def policy(self, doc):
        """The new image's update.json (design §5.2): exactly its three keys; release is to; one_click_from not above the
        version running; no steps by hand."""
        if not (isinstance(doc, dict) and set(doc) == POLICY_KEYS and _ver(doc["release"])
                and _ver(doc["one_click_from"]) and _bool(doc["manual_steps"])):
            raise Stop(F_POLICY_ODD.format(to=self.to))
        if doc["release"] != self.to:
            raise Stop(F_RELEASE.format(to=self.to, release=doc["release"]))
        if parts(doc["one_click_from"]) > parts(self.old):
            raise Stop(F_FROM.format(to=self.to, one_click_from=doc["one_click_from"], **{"from": self.old}))
        if doc["manual_steps"]:
            raise Stop(F_MANUAL.format(to=self.to))


def watch(stop=None):
    """`watch` (the updater service): a heartbeat each TICK, request.json every POLL, until SIGTERM (R20: as PID 1,
    Python would otherwise ignore it, and docker stop would wait 10 s and kill it). A round's own error is logged by
    its kind only, and the loop goes on."""
    stop = stop or threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    say(L_STARTED.format(version=version() or "?"))
    w = None
    while not stop.is_set():
        try:
            if w is None:
                w = Watcher()   # (the run status.json names, settled)
            w.round(time.time())
        except Exception as e:   # weakened: (R21) the loop outlives an error of its own; only its kind is logged
            once(("odd", type(e).__name__), L_ODD.format(kind=type(e).__name__))
        stop.wait(POLL)
    say(L_STOPPING)
    return 0


def run_main(argv):
    """`run ID --updater CONTAINER [--recover]` (the runner, as the updater starts it, R4; --recover: recovery mode,
    R9): 0 unless the run ended failed, rolled_back or stuck (1); 2 for arguments that aren't a run id and a container
    ID (and --recover)."""
    global PREFIX
    if (len(argv) not in (3, 4) or not RUN_ID.fullmatch(argv[0]) or argv[1] != "--updater"
            or not CONTAINER_ID.fullmatch(argv[2]) or argv[3:] not in ([], ["--recover"])):
        return _usage()
    PREFIX = f"updater run {argv[0][:8]}: "
    return 1 if Runner(argv[0], argv[2], recover=len(argv) == 4).go() in ("failed", "rolled_back", "stuck") else 0


def alive():
    """The compose healthcheck: 0 while the heartbeat is this version's and under FRESH old, else 1."""
    hb = read(HEARTBEAT)
    return 0 if hb is not None and -AHEAD <= int(time.time()) - hb["at"] < FRESH and hb["updater"] == version() else 1


# ---------------------------------------------------------------- the stub's: version and tools

def version() -> str:
    return os.environ.get("SANGUITY_IMAGE_VERSION", "")


def tools(run=subprocess.run) -> list[str]:
    """What is missing or broken among Docker's command line and Compose (client only, no daemon); [] when fine. Run as
    every docker command is (R8): a minimal environment, nothing read back."""
    if shutil.which("docker", path=env()["PATH"]) is None:
        return ["Docker's command line isn't installed (docker-cli)."]
    problems = []
    for argv in (["docker", "--version"], ["docker", "compose", "version"]):
        try:
            done = run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env(),
                       timeout=30, check=False)
            ok = done.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if not ok:
            problems.append(f"{' '.join(argv)} failed.")
    return problems


def _usage():
    print(USAGE, file=sys.stderr)
    return 2


def main(argv: list[str]) -> int:
    if argv == ["version"]:
        v = version()
        if not v:
            return 1
        print(v)
        return 0
    if argv == ["tools"]:
        problems = tools()
        for p in problems:
            print(p, file=sys.stderr)
        return 1 if problems else 0
    if argv == ["alive"]:
        return alive()
    if argv[:1] == ["check"]:
        return check_main(argv[1:])
    if argv == ["watch"]:
        return watch()
    if argv[:1] == ["run"]:
        return run_main(argv[1:])
    return _usage()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
