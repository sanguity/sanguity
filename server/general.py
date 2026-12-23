"""Settings → Install's read-only parts (#998): what Backups' Folder and key, Logging (#1002) and About (#1004) show of
this server, said in the terms of the way it's deployed. Nothing here is a secret (the key file's path and how many
keys it holds, never a key), nothing holds health data, and nothing is contacted.

The way it's deployed: SANGUITY_DEPLOYMENT, which each of deploy/'s templates and both compose files set
(deploy/check.py checks), and the all-in-one container sets for itself (docker/allinone.py). Unset (the server started
some other way, or from an install from before #1004): "other", which names each place."""
import functools, os, re

from . import config, crypto, server_settings, settings

# per way: its name, where the server's settings (the environment's) are set, where the app's output is read, and what
# mounts each folder (the field, path or variable), by the folder's key in FOLDERS
KINDS = {
    "compose": {"name": "Docker Compose, built from a checkout of the source",
                "settings": ".env, beside compose.yaml, then docker compose up -d",
                "deployed": "Ports, folders and the user it runs as are set in .env beside compose.yaml, then docker compose up -d. The sign-in provider's secret and the notification token are set in Settings, or kept there too.",
                "logs": ("docker compose logs app", "in the checkout's folder"),
                "mounts": {"data": ".env's DATA_DIR (./data by default)", "backups": ".env's BACKUP_DIR (./backups by default)",
                           "key": "auth/ in the checkout", "records": ".env's RECORDS_DIR (./records by default)",
                           "watch": ".env's WATCH_DIR (./watch-data by default)", "config": "the checkout's own folder",
                           "user": ".env's PUID and PGID (1000 by default)"}},
    "release": {"name": "Docker Compose, the released image (compose.release.yaml)",
                "settings": ".env, beside compose.yaml (the release's compose.release.yaml), then docker compose up -d",
                "deployed": "Ports, folders and the user it runs as are set in .env beside compose.yaml (the release's compose.release.yaml), then docker compose up -d. The sign-in provider's secret and the notification token are set in Settings, or kept there too.",
                "logs": ("docker compose logs app", "in the folder compose.yaml is in"),
                "mounts": {"data": ".env's DATA_DIR (./data by default)", "backups": ".env's BACKUP_DIR (./backups by default)",
                           "key": ".env's AUTH_DIR (./auth by default)", "records": ".env's RECORDS_DIR (./records by default)",
                           "watch": ".env's WATCH_DIR (./watch-data by default)", "config": ".env's CONFIG_DIR (./config by default)",
                           "user": ".env's PUID and PGID (1000 by default)"}},
    "truenas": {"name": "TrueNAS app",
                "settings": "the app's Edit page in TrueNAS: Additional Environment Variables",
                "deployed": "On the app's Edit page in TrueNAS, ports under Network, folders under Storage, and the user under User ID and Group ID. The sign-in provider's secret and the notification token are set in Settings, or kept there under Additional Environment Variables.",
                "logs": (None, "TrueNAS: Apps, Sanguity, then the Logs of its app container"),
                "mounts": {"data": "Sanguity Data Storage, on the app's Edit page",
                           "backups": "Sanguity Backups Storage, on the app's Edit page",
                           "key": "Sanguity Encryption Key Storage, on the app's Edit page",
                           "records": "Sanguity Record Exports Storage, on the app's Edit page",
                           "watch": "Sanguity Watch Data Storage, on the app's Edit page",
                           "config": "Sanguity Config Storage, on the app's Edit page",
                           "user": "User ID and Group ID, on the app's Edit page (568 by default)"}},
    "unraid": {"name": "Unraid (the all-in-one container)",
               "settings": "the container's Edit page in Unraid: Add another Path, Port, Variable, Label or Device",
               "deployed": "On the container's Edit page in Unraid, ports, folders (Paths) and the user it runs as (PUID and PGID). The sign-in provider's secret and the notification token are set in Settings, or kept there as Variables.",
               "logs": (None, "Unraid: Docker, Sanguity's icon, then Logs"),
               "mounts": {"data": "Data, on the container's Edit page", "backups": "Backups, on the container's Edit page",
                          "key": "Encryption key, on the container's Edit page",
                          "records": "Record exports, on the container's Edit page",
                          "watch": "Watch data, on the container's Edit page",
                          "config": "Config files, on the container's Edit page",
                          "user": "PUID and PGID, on the container's Edit page (99 and 100 by default)"}},
    "casaos": {"name": "CasaOS app",
               "settings": "the app's Settings in CasaOS: Environment variables",
               "deployed": "In the app's Settings in CasaOS, ports, folders under Volumes, and the user it runs as (CasaOS's own PUID and PGID). The sign-in provider's secret and the notification token are set in Settings, or kept there under Environment variables.",
               "logs": ("docker logs sanguity-app", "on the CasaOS machine"),
               "mounts": {k: f"/DATA/AppData/sanguity/{d}, in the app's Settings (Volumes)" for k, d in
                          (("data", "data"), ("backups", "backups"), ("key", "key"), ("records", "records"),
                           ("watch", "watch"), ("config", "config"))} | {"user": "CasaOS itself (its PUID and PGID)"}},
    "allinone": {"name": "The all-in-one container, run by itself",
                 "settings": "-e NAME=value on docker run (or the environment of whatever starts it)",
                 "deployed": "On docker run, ports (-p), folders (-v) and the user it runs as (-e PUID and PGID). The sign-in provider's secret and the notification token are set in Settings, or kept there (-e NAME=value).",
                 "logs": ("docker logs", "with the container's name"),
                 "mounts": {"data": "-v …:/data", "backups": "-v …:/backups", "key": "-v …:/run/secrets/sanguity",
                            "records": "-v …:/srv/records", "watch": "-v …:/watch", "config": "-v …:/config",
                            "user": "-e PUID=… -e PGID=… (1000 by default)"}},
    "other": {"name": "Not named (started some other way)",
              "settings": "the server's environment (.env with Docker Compose, the app's environment variables elsewhere)",
              "deployed": "Ports, folders and the user it runs as are set in the server's environment, wherever it is started from. The sign-in provider's secret and the notification token are set in Settings, or kept there too.",
              "logs": (None, "the server's own output (with Docker: docker compose logs app, or docker logs)"),
              "mounts": {}},
}


# (#1597) how to update, for each way it's deployed but "other": (README.md#updating's name for it, what to do, the
# commands), README's words and commands as they are there (tests/test_outside.py compares them), shown by the
# update notice (Install → General → This server); an install that isn't named gets every one
UPDATE = {
    "release": ("A release install", "back up, then pick the new version and start it (if .env sets SANGUITY_VERSION, "
                "change it to the new version, or the old one is pulled again). The new compose.yaml replaces yours: first "
                "move any change you made in it, such as uncommented ports, to compose.override.yaml "
                "(for a port you changed rather than added, with ports: !override):",
                ["curl -fsSL -o compose.yaml https://github.com/sanguity/sanguity/releases/latest/download/compose.release.yaml",
                 "docker compose pull && docker compose up -d"]),
    "compose": ("A checkout install", "back up, then run the update command in the checkout's folder:",
                ["git pull && docker compose pull --ignore-buildable && docker compose build --pull && docker compose up -d"]),
    "truenas": ("The TrueNAS app", "back up, then in TrueNAS: Apps, Sanguity, then Update."
                " Installed as a custom app, it stays on the version its YAML names: in its Application Info, press Edit instead, and put the new"
                " version in place of the old in every image line.", []),
    "unraid": ("Unraid", "back up, then on Unraid's Docker tab: Check for Updates, then apply update beside Sanguity.", []),
    "casaos": ("CasaOS", "back up, then in CasaOS: Sanguity's menu on the dashboard, then Check then update."
                " Installed by importing its file, it stays on the version the file names: in the app's settings, "
                "change the image's tag to the new version on each of its four services instead.", []),
    "allinone": ("The all-in-one container, run by itself", "back up, then pull the new image, and remove the container "
                 "and run it again with the same docker run options:", ["docker pull ghcr.io/sanguity/sanguity:latest"]),
}


def update_ways():
    """(#1597) [{"kind", "title", "say", "commands"}]: how to update this server, for the way it's deployed; every
    way where it isn't named."""
    kind = deployment()
    return [{"kind": k, "title": t, "say": say, "commands": c} for k, (t, say, c) in UPDATE.items() if kind in (k, "other")]


# (#1367) About's "Settings" row: where the install settings are changed; the container's own are KINDS' "settings"
SETTINGS_WHERE = ("Changed here, on Settings → Install, in the section each belongs to (General, Accounts and sign-in, Backups, "
                  "Logs and activity, Outside connections), and kept with the data. Any the environment set were "
                  "taken in once, on this server's first start on 0.2.0 or newer; a later change there is ignored, with a warning in the log.")


def deployment():
    kind = os.environ.get("SANGUITY_DEPLOYMENT", "").strip().lower()
    return kind if kind in KINDS else "other"


def where_code():
    """(#1428) Where first-run setup's code is, in the words of the way this server is deployed: its log (the command,
    or where it's read) and the file in the data folder. Nothing secret: the code itself is never here."""
    cmd, where = KINDS[deployment()]["logs"]
    return f"It's in setup-code.txt in the data folder, and in the app's log: {f'{cmd}, {where}' if cmd else where}."


def _folder(key, path, what):
    return {"key": key, "path": path, "what": what, "set_by": KINDS[deployment()]["mounts"].get(key)}


def key_count():
    """How many keys the key file holds (the first encrypts; more while one is being rotated), or None if it can't be
    read."""
    try:
        return len(crypto.keyring.load()[1])
    except crypto.KeyError_:
        return None


def backups_logging():
    """Backups → Folder and key and Logs and activity → Logging (#1002; General's Backups and logging before #1153): the backups folder and the key (where each is mounted), and where the
    app's output and its security log are read. The schedule and how many are kept are GET /api/backups' (Install →
    Backups); the days of activity kept is the install setting activity.days."""
    kind = KINDS[deployment()]
    return {"deployment": deployment(), "settings_at": kind["settings"],
            "folder": _folder("backups", config.BACKUP_DIR, "Backups"),
            "key": {**_folder("key", os.path.dirname(config.KEY_FILE), "Encryption key"), "file": config.KEY_FILE,
                    "keys": key_count()},
            "logs": {"command": kind["logs"][0], "where": kind["logs"][1]}}


# ---------------------------------------------------------------- About (#1004)
RELEASES = "https://github.com/sanguity/sanguity/releases"   # a link only: nothing here contacts it (#998, decision 5)
# the limits, read-only here for now (#998's default), each with its variable: [(group, [(variable, what, unit)])]
LIMITS = [
    ("Uploads", [("UPLOAD_MAX_FILE_MB", "One file", "MB"), ("UPLOAD_MAX_TOTAL_MB", "One upload, unpacked", "MB"),
                 ("UPLOAD_MAX_FILES", "Files in one upload", "files"),
                 ("UPLOAD_MAX_ZIP_RATIO", "A file unpacked from a zip, at most", "times its packed size"),
                 ("JOURNAL_PHOTO_MAX_MB", "A journal photo", "MB")]),
    ("Connected sources", [("SYNC_HOURS", "Time between a connection's pulls", "hours"),
                           ("SYNC_MAX_RESOURCES", "Records one pull fetches", "records"),
                           ("SYNC_MAX_ATTACHMENT_MB", "One attachment", "MB"),
                           ("CONNECT_TIMEOUT", "Wait for a vendor's answer", "seconds")]),
    ("Health Links", [("SHL_MAX_MB", "What one link brings", "MB"), ("SHL_MAX_FILES", "Files in one link", "files"),
                      ("SHL_TIMEOUT", "Wait for each request", "seconds")]),
]
CONFIG_FILES = ("sources.json", "settings.json", "corrections.json")   # read by setup (docker/setup.py) as it starts


STAGE = "beta"   # (#1196) the release's stage, in words beside the version (footer, About, release title, notes, README); "" for none


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # a checkout's top: its CHANGELOG.md and .git


def _release(root):
    """(#1405) The last released version a checkout's CHANGELOG.md names (its last `## [X.Y.Z]` heading), or None."""
    try:
        with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
            found = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", f.read(), re.M)
    except OSError:
        return None
    return found[0] if found else None   # (the newest is first)


def _commit(root):
    """(#1405) The checked-out commit's first 7 characters, read from .git/HEAD (and its ref, or packed-refs) without
    running git; None where it can't be read."""
    git = os.path.join(root, ".git")
    try:
        with open(os.path.join(git, "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
        if head.startswith("ref:"):
            ref = head[4:].strip()
            try:
                with open(os.path.join(git, *ref.split("/")), encoding="utf-8") as f:
                    head = f.read().strip()
            except OSError:
                with open(os.path.join(git, "packed-refs"), encoding="utf-8") as f:
                    head = next((ln.split()[0] for ln in f if ln.strip().endswith(" " + ref)), "")
    except OSError:
        return None
    return head[:7] if re.fullmatch(r"[0-9a-f]{40,64}", head) else None


@functools.lru_cache(maxsize=8)
def _checkout_label(root):
    """(#1405) "<last release>-dev (<commit>)" for the checkout at root, read once: every /api/me says it, and a
    checkout's CHANGELOG.md is half a megabyte (a pull takes a restart to run anyway)."""
    rel, commit = _release(root), _commit(root)
    return (f"{rel}-dev" if rel else "a checkout") + (f" ({commit})" if commit else "")


def version():
    """{"version": SANGUITY_IMAGE_VERSION or None, "checkout": True for a checkout of the source (no release number),
    "stage": STAGE or None, "label": how it's named to a person}: the released image sets the version as it's built
    (docker/app.Dockerfile); "dev" is an image built without one. (#1158) Never SANGUITY_VERSION: a release's .env sets
    that to pick the image's tag, and the compose files hand .env to the app. The label is the version, or for a
    checkout "<last release>-dev (<commit>)", what can't be read left out ("0.3.0-dev", "a checkout") (#1405)."""
    v = os.environ.get("SANGUITY_IMAGE_VERSION", "").strip()
    v = v if v and v != "dev" else None
    checkout = deployment() == "compose" or not v
    if v and not checkout:
        label = v
    else:
        label = _checkout_label(ROOT)
    return {"version": v, "checkout": checkout, "stage": STAGE or None, "label": label}


def about():
    """Install → About (#1004; General's before #1153): the version, the database's schema version, how it's deployed, the folders (where
    they are in the container, and what mounts each), who it runs as, the configuration files, the releases page (a
    link: nothing is contacted), the limits with their variables, read-only, and the server's own setup (server())."""
    from . import db as dbm
    kind = deployment()
    mounts = KINDS[kind]["mounts"]
    watch = config.WATCH_STORE or os.path.dirname(config.WATCH_FILE)   # (the receiver's whole folder, else its summaries')
    limits = []
    for group, rows in LIMITS:
        if group == "Connected sources" and not settings.connected_sources():   # (#1096) none of theirs while they're off
            continue
        items = []
        for name, what, unit in rows:
            src, value = config.lookup(name)
            items.append({"name": name, "what": what, "unit": unit, "value": value, "from": src, "default": config.VARS[name].default,
                          "restart": name in server_settings.DEFS,   # (#1121) changed on the page, (#1173) in its section:
                          **({"at": server_settings.SECTIONS[server_settings.DEFS[name].section]} if name in server_settings.DEFS else {})})
        limits.append({"group": group, "limits": items})
    return {**version(), "schema": len(dbm.SCHEMA), "deployment": kind, "deployment_name": KINDS[kind]["name"],
            "settings_at": KINDS[kind]["settings"], "settings_where": SETTINGS_WHERE,
            "settings_deployed": KINDS[kind]["deployed"], "releases": RELEASES,
            "folders": [_folder("data", config.DATA_DIR, "Data"), _folder("backups", config.BACKUP_DIR, "Backups"),
                        _folder("key", os.path.dirname(config.KEY_FILE), "Encryption key"),
                        _folder("records", config.RECORDS_DIR, "Record exports"), _folder("watch", watch, "Phone and watch data")],
            "runs_as": {"uid": os.getuid(), "gid": os.getgid(), "set_by": mounts.get("user")},
            "config": {"folder": os.environ.get("SANGUITY_CONFIG", "").strip() or None, "files": list(CONFIG_FILES),
                       "set_by": mounts.get("config")},
            "limits": limits, "server": server()}


def server():
    """(#1119) What only the server's own setup sets, read-only (About's; Host's and Security's before): where it listens
    inside its container (the process's own environment, python -m server, server/__main__.py) and the session cookie's
    Secure flag, with where it comes from. The trusted proxies and the password checks at once are changed on the page
    (server_settings.py, #1121: Host's and Sign-in rules', #1173)."""
    src, value = config.lookup("COOKIE_SECURE")
    return {"port": os.environ.get("PORT", "8000"), "bind": os.environ.get("HOST", "0.0.0.0"),
            "cookie_secure": {"from": src, "value": value}}
