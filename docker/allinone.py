#!/usr/bin/env python3
"""Sanguity in one container: the released image's default command, for installs that run a single container
(the Unraid template in deploy/unraid/; also `docker run ghcr.io/sanguity/sanguity`).

It does what compose.release.yaml's four services do: setup (secrets, folders and the built data, as root so it
can hand every file to PUID:PGID), then the app, nginx and the watch receiver as PUID:PGID. One that stops by itself
with no error (the receiver given new settings, the app's Restart now) is started again; if one fails, the others
are stopped too and the container exits, so Docker's restart policy starts it all again.

  Port 8080   the web app (nginx, under the URL base the settings file gives: docker/web.py; /api/ goes to the app on
              127.0.0.1:8000, which is not published)
  Port 8081   the watch receiver the phone app uploads to
  Port 8443   built-in HTTPS (#1159), served by the app itself once a certificate is set (Settings → Install →
              General → Host): publish it to use it; nothing listens there until then
  Port 8444   the sharing port (#1339), served by the app itself once set (Settings → Install → General → Sharing
              port): only share links and calendar feeds marked for the internet answer there; publish it to use it;
              nothing listens there until then

Folders (mount each one; see deploy/unraid/README.md):
  /data                    the database and each profile's files
  /run/secrets/sanguity    the encryption key and the receiver's secret: keep it apart from /data and its backups
  /backups                 backups go here (Settings → Install → Backups, or python -m server.manage backup)
  /watch                   watch and scale data from the receiver
  /srv/records             record exports for sources.json (read-only; optional)
  /config                  sources.json, settings.json, corrections.json (read-only; optional)

Environment: PUID, PGID (default 1000) and TZ (the containers' clock), the container's own (server/config.py's
CONTAINER). The server's settings are the page's, kept in /data (#1158): one given here (PUBLIC_ORIGINS, SESSION_DAYS...)
is taken in once, on the first start of a version that keeps them there, and ignored after, with a warning. The app
listens on 127.0.0.1 only, so its trusted proxies default to * (only nginx, beside it, can reach it).
"""
import os, re, signal, subprocess, sys, time

sys.stdout.reconfigure(line_buffering=True)
UID, GID = int(os.environ.get("PUID") or 1000), int(os.environ.get("PGID") or 1000)
DATA = os.environ.get("SANGUITY_DATA", "/data")
AUTH = os.environ.get("SANGUITY_AUTH", "/run/secrets/sanguity")
BACKUPS = os.environ.get("SANGUITY_BACKUPS", "/backups")
WATCH = os.environ.get("SANGUITY_WATCH", "/watch")
NGINX_TMP = "/tmp/nginx"
MOUNTINFO = "/proc/self/mountinfo"


def log(msg):
    print(f"[all-in-one] {msg}")


def check_mounts():
    """(#1539) A folder that isn't mounted (a folder of the host, or a named volume) is the container's own, and goes
    when it's replaced at the next update: stop for the records' and the key's, before setup writes anything there;
    only warn for the backups' and the phone data's, which aren't the records. The container's mount table decides:
    os.path.ismount misses a bind mount on its parent's device (the parent mounted too, or Docker's vfs driver), and
    is only the fallback where the table can't be read."""
    try:
        with open(MOUNTINFO, encoding="utf-8") as f:   # each line's fifth field: a mount point, octal-escaped
            points = {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), line.split()[4])
                      for line in f if len(line.split()) > 4}
    except OSError:
        points = None

    def mounted(p):
        return os.path.normpath(p) in points if points is not None else os.path.ismount(p)
    missing = [p for p in (DATA, AUTH) if not mounted(p)]
    if missing:
        what = {DATA: "the records", AUTH: "the encryption key"}
        sys.exit(f"Mount a folder of this machine at {' and another at '.join(missing)} "
                 f"({' '.join('-v <folder>:' + p for p in missing)}; on Unraid, the template's paths): without "
                 f"{'it' if len(missing) == 1 else 'them'}, {' and '.join(what[p] for p in missing)} would be kept inside "
                 "the container and lost when it's replaced at the next update. Nothing was written.")
    for p, what in ((BACKUPS, "the backups written there"), (WATCH, "the phone and watch data")):
        if not mounted(p):
            log(f"warning: {p} isn't mounted, so {what} would be lost when the container is replaced: mount a folder "
                f"there (-v <folder>:{p})")


def nginx_folder():
    """nginx's folder in /tmp, for PUID:PGID: docker/web.py writes its configuration there. It is made again at start
    when what is there isn't a folder."""
    try:
        os.mkdir(NGINX_TMP)
    except FileExistsError:
        pass
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        top = os.open(NGINX_TMP, flags)
    except OSError:   # a link or a file where the folder belongs
        os.unlink(NGINX_TMP)
        os.mkdir(NGINX_TMP)
        top = os.open(NGINX_TMP, flags)
    try:
        os.fchown(top, UID, GID)
        for _root, dirs, files, fd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
            for n in dirs + files:
                os.chown(n, UID, GID, dir_fd=fd, follow_symlinks=False)
    finally:
        os.close(top)


def main():
    if os.getuid() != 0:
        sys.exit("The all-in-one container starts as root (it hands its files to PUID:PGID, then runs everything "
                 "as that user). Don't set --user; set PUID and PGID instead.")
    if UID == 0:   # (PGID 0 with another user is an install's own choice, as setup allows: #1548)
        sys.exit("Set PUID to a user other than root (on Unraid: 99).")
    check_mounts()

    log("setup: secrets, folders and the built data")
    r = subprocess.run([sys.executable, "-I", "/app/docker/setup.py"], env={**os.environ, "PUID": str(UID), "PGID": str(GID)})
    if r.returncode:
        sys.exit(r.returncode)
    nginx_folder()

    base = {k: v for k, v in os.environ.items() if k not in ("HOST", "PORT")}
    services = {
        # SANGUITY_DEPLOYMENT: how it's deployed, for Settings → Install → About (#1004); Unraid's template sets its own.
        # the receiver's time zone is the app's to give it (receiver-settings.json, #1158), never its own environment's
        "app": (["python3", "-m", "server"], {"SANGUITY_DEPLOYMENT": "allinone", **base, "HOST": "127.0.0.1", "PORT": "8000"}),
        # nginx under the URL base (#1159), with the backend on this container's loopback instead of the app service
        "web": (["python3", "-I", "/app/docker/web.py", "--backend", "http://127.0.0.1:8000"], base),
        "receiver": (["python3", "-I", "/app/receiver.py"], {**base, "DATA": WATCH, "PORT": "8081",
                                                          "SECRET_FILE": os.path.join(AUTH, "watch_secret")}),
    }
    procs, began = {}, {name: [] for name in services}   # (when each was started)

    def start(name):
        cmd, env = services[name]
        procs[name] = subprocess.Popen(cmd, env=env, cwd="/app", user=UID, group=GID, extra_groups=[])
        began[name].append(time.monotonic())
        log(f"started {name} as {UID}:{GID}")
    for name in services:
        start(name)

    stopping = []

    def stop(signum, frame):
        stopping.append(signum)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    code = 0
    while not stopping:
        ended = [(n, p.returncode) for n, p in procs.items() if p.poll() is not None]
        # one that ended by itself with no error is started again on its own, as compose's
        # restart policy does (#1158): the receiver once the app has given it new settings (#1121; the app's first start
        # takes TZ in, so every first start), the app after Restart now or a fall back to its last settings
        # (not one that keeps ending: a fifth time in a minute, it's a failure)
        now = time.monotonic()
        again = [n for n, c in ended if c == 0 and len([t for t in began[n] if now - t < 60]) < 5]
        if ended and len(again) == len(ended):
            for name in again:
                log(f"{name} stopped by itself (exit code 0); starting it again")
                start(name)
            continue
        if ended:
            name, code = next((n, c) for n, c in ended if n not in again)
            log(f"{name} stopped (exit code {code}); stopping the rest")
            code = code or 1
            break
        time.sleep(1)
    for p in procs.values():
        if p.poll() is None:
            p.terminate()
    deadline = time.time() + 20
    for p in procs.values():
        try:
            p.wait(max(0.1, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
    sys.exit(code)


if __name__ == "__main__":
    main()
