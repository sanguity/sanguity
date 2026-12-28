#!/usr/bin/env python3
"""Check the install templates in deploy/ against compose.release.yaml (run in CI by check.yml).

  python3 deploy/check.py [--truenas-lib DIR]

Every template must parse, use the released image, and run the same services with the same mounts and ports as
compose.release.yaml: TrueNAS and CasaOS as the same four services (compose.release.yaml's, but its optional updater),
Unraid as the all-in-one container (docker/allinone.py), which has every folder those services mount and both published
ports.

(#1158) The settings file is the source of truth for every server setting, as Sonarr's and Radarr's: the templates
pass only the container's own variables (server/config.py's CONTAINER, each with why, plus TZ, the containers' clock),
never a setting the page owns nor one an install may opt to manage in its environment (MANAGED: the sign-in provider,
the notification token). The compose files hand .env to the app as it is (env_file, not required), so a setting still
there is taken in once on the first start of a version that keeps them in the settings file, and a later change to it
is warned about; no variable they ask .env for is one of those names but TZ (#1222). .env.example sets none of them and
shows the opt-in ones only commented out; the all-in-one container and the released image set none.

(#1548) The web container (nginx, facing the network) mounts nothing but the data folder's web/, where the app writes
the URL base for it, never the rest of the data folder; every service drops every capability and can't gain one, and
only setup, as root, adds back what it needs. (#1643) So does the Unraid template's container, adding back only what
its root supervisor needs.

--version VERSION       the version being released, which the TrueNAS and CasaOS templates must name as their image
                        tag and app version (release.yml passes the tag's; by default CHANGELOG.md's newest release);
                        a prerelease's (X.Y.Z-rc.N) templates name the release it previews, X.Y.Z
--truenas-lib DIR       also render the TrueNAS app with TrueNAS's app library: DIR is library/ of a
                        github.com/truenas/apps checkout (deploy/catalogs.env gives the commit), whose newest library app.yaml's
                        lib_version must be, with its hash; as their CI does, compare the rendered compose file

The CasaOS AppStore's own validator (.github/actions/validate-compose in github.com/IceWhaleTech/CasaOS-AppStore)
checks the top-level name, x-casaos.id and `docker compose config -q`; the first two are checked here too, and
check.yml runs the third. (#1757) Each CasaOS service's own x-casaos describes every variable, port and folder it has,
in en_US, and no command has a $ (ZimaOS reads the file twice, so it would arrive empty); the Unraid template's
Overview and Requires are plain text, no < or > (CA's policy). deploy/stores.py writes those words from
deploy/store.yaml.

(#1598) docker/update.json, the release's one-click policy, is checked too: exactly {release, one_click_from,
manual_steps}, and `release` is the version being released (the release part of --version, or CHANGELOG.md's newest),
as the templates' tags are; with --version, one_click_from is not after release. compose.release.yaml's optional updater
is checked whole (UPDATER): the only service given the Docker socket, with no network; DATA_DIR/updater, its folder
and the app's, out of web's and receiver's reach; compose.yaml and CasaOS's have none.

(#1758) The TrueNAS app follows its catalog's conventions (CONTRIBUTIONS.md and .github/scripts/ in
github.com/truenas/apps, at the commit deploy/catalogs.env gives): one category, health; default ports in 30000-40000, each its
own, which no test values file uses; setup as the library's one-shot helper (setup_as_helper), on no network, and app,
web and receiver on an internal network of the app's and no other; the labels' container list naming exactly app,
web and receiver; no legacy question; the first steps in the app's notes; item.yaml a copy of app.yaml's fields; the
icon and screenshots on TrueNAS's media host or this repository's. With --truenas-lib, lib_version is the newest
library there, with its hash. check.yml's templates job then runs TrueNAS's own check_metadata.py (nothing to change)
and port_validation.py (no default taken) on a copy of the app at that commit.

Needs PyYAML (and Jinja2 for --truenas-lib). Exits non-zero, listing what failed, if anything did.
"""
import argparse, importlib.util, json, os, re, shlex, sys, types
import xml.etree.ElementTree as ET

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IMAGE = "ghcr.io/sanguity/sanguity"
POLICY = os.path.join(ROOT, "docker", "update.json")
SERVICES = {"setup", "app", "web", "receiver"}
OPTIONAL = {"updater"}   # (#1598) compose.release.yaml's alone, off unless .env sets COMPOSE_PROFILES=updater: TrueNAS, Unraid and CasaOS update by their own buttons
# (#1598, design §5.1) the updater, whole: root with CHOWN and DAC_OVERRIDE only (the socket is root's), no network, no
# ports, read-only; the Docker socket and its folder in the data folder (the mailbox), nothing else
UPDATER = {
    "image": "${SANGUITY_IMAGE:-" + IMAGE + "}-updater:${SANGUITY_VERSION:-latest}",
    "profiles": ["updater"],
    "restart": "unless-stopped",
    "user": "0:0",
    "command": ["python3", "-I", "/app/updater.py", "watch"],
    "depends_on": {"setup": {"condition": "service_completed_successfully"}},
    "network_mode": "none",
    "read_only": True,
    "cap_drop": ["ALL"],
    "cap_add": ["CHOWN", "DAC_OVERRIDE"],
    "security_opt": ["no-new-privileges:true"],
    "tmpfs": ["/tmp"],
    "environment": {"PUID": "${PUID:-1000}", "PGID": "${PGID:-1000}", "SANGUITY_IMAGE": "${SANGUITY_IMAGE:-" + IMAGE + "}"},
    "volumes": ["${DOCKER_SOCKET:-/var/run/docker.sock}:/var/run/docker.sock", "${DATA_DIR:-./data}/updater:/mailbox"],
    "healthcheck": {"test": ["CMD", "python3", "-I", "/app/updater.py", "alive"], "interval": "60s", "timeout": "5s",
                    "retries": 3},
}
# Where the TrueNAS app can't match compose.release.yaml exactly: its library mounts a whole dataset, so the app's one
# writable /watch stands for both of compose's mounts, the whole folder (read-only there: its summaries, and its data
# for backups, #227) and keys/ (#46, written by the app)
TRUENAS_SAME = {("app", "/watch"): ("/watch", "/watch/keys")}
# (#1548) nor mount a dataset's subfolder: the web container's folder is a volume of its own there, which the app has
# over its data folder's web/ (one with /data, as compose's has it)
TRUENAS_SAME[("app", "/data/web")] = ("/data",)
# (#1548) the web container's one folder: the URL base the app writes for nginx (server_settings.write_web), never the
# rest of the data folder (the database, the profiles' files)
WEB_DIR = "/data/web"
# (#1548, #1223) every service drops every capability and can't gain one; setup, as root, keeps what it needs to hand
# what it writes to PUID:PGID (CHOWN) in folders PUID:PGID owns (DAC_OVERRIDE, and FOWNER for a file of theirs it
# writes again, such as a .tmp left by a stop), as TrueNAS's own permissions container does
ROOT_CAPS = {"CHOWN", "DAC_OVERRIDE", "FOWNER"}
# (#1643) the Unraid template's all-in-one container, whose root supervisor (docker/allinone.py) does setup's work, so
# ROOT_CAPS, then starts the rest as PUID:PGID (SETUID, SETGID) and stops them: a root sender with no CAP_KILL can't
# signal another user's process, so without KILL a stop ends in a PermissionError and an exit code of 1
ALLINONE_CAPS = ROOT_CAPS | {"SETUID", "SETGID", "KILL"}
# (#1758) the TrueNAS Apps catalog's conventions (github.com/truenas/apps at the commit deploy/catalogs.env gives: CONTRIBUTIONS.md,
# .github/scripts/generate_metadata.py and port_validation.py)
TRUENAS_CATEGORY = "health"
# where port_validation.py hands out default ports, each one app's. questions.yaml's are 38730, 38731, 38443 and 38732
# (sharing, #1339): this app's own numbers, well past the ones it hands out next, which go within days (owner OK
# 2026-12-22, #1757 slices 5-8 Q1: were 30681-30684, free on 2026-12-18 and all taken by 2026-12-21)
TRUENAS_PORTS = range(30000, 40001)
TRUENAS_SERVICES = {"app", "web", "receiver"}   # the long-running ones: setup and permissions restart on failure only
TRUENAS_PICTURES = ("https://media.sys.truenas.net/apps/sanguity/", "https://raw.githubusercontent.com/sanguity/sanguity/")
TRUENAS_LEGACY = ("public_origins", "cookie_secure")   # (#1158) the questions the TrueNAS app no longer has (#1758)
failed, passed = [], []


def _config():
    """server/config.py (it needs nothing but the standard library)."""
    spec = importlib.util.spec_from_file_location("sanguity_config", os.path.join(ROOT, "server", "config.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONFIG = _config()
SETTINGS = set(CONFIG.VARS)
with open(os.path.join(ROOT, "server", "server_settings.py"), encoding="utf-8") as _f:   # (#1121: read as text, as below)
    RESTART = set(re.findall(r'^define\("(\w+)"', _f.read(), re.M))
# (#1158) what a template may pass: the container's own, and TZ (each container's clock; the receiver's time zone is
# the page's, taken in from it once), and what Python itself reads
TEMPLATE_ENV = set(CONFIG.CONTAINER) | {"TZ", "PYTHONDONTWRITEBYTECODE"}
MANAGED = set(CONFIG.MANAGED) | {n + "_FILE" for n in CONFIG.MANAGED}
NOT_PASSED = ((SETTINGS - set(CONFIG.CONTAINER)) | RESTART | MANAGED) - {"TZ"}
# (#1158) for this release, Unraid's old fields stay, as legacy, passed only when filled in: an upgraded app carries
# them into the one-time import (copied into Settings on first start; cleared afterwards). (#1758) The TrueNAS app has
# none: no install of it has them to carry
LEGACY = {"PUBLIC_ORIGINS", "COOKIE_SECURE"}


def _page_owned():
    """(#1120) The settings the page owns: each install setting server/settings.py defines with env="NAME" (read as text:
    the registry imports the server's encryption, which this check doesn't need)."""
    with open(os.path.join(ROOT, "server", "settings.py"), encoding="utf-8") as f:
        return set(re.findall(r'(?:^\s*|,\s*)env="(\w+)"', f.read(), re.M))   # a define()'s argument, not its docs


PAGE_OWNED = _page_owned()


def env_of(svc):
    env = svc.get("environment") or {}
    return dict(e.split("=", 1) if "=" in e else (e, "") for e in env) if isinstance(env, list) else env


def check(name, ok, detail=""):
    (passed if ok else failed).append(f"{name}{': ' + str(detail) if detail != '' and not ok else ''}")
    return ok


def load_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def split_volume(volume):
    """(source, target, read-only) of a compose volume, short or long syntax; the source may be ${VAR:-default}."""
    if isinstance(volume, dict):
        return volume.get("source", ""), volume["target"], bool(volume.get("read_only"))
    m = re.fullmatch(r"((?:\$\{[^}]*\}|\$\w+|[^:$])+):([^:]+)(?::(ro|rw))?", volume)
    if not m:
        raise ValueError(f"can't read the volume {volume!r}")
    return m.group(1), m.group(2), m.group(3) == "ro"


def target(volume):
    return split_volume(volume)[1]


def read_only(volume):
    return split_volume(volume)[2]


def source(volume):
    return split_volume(volume)[0]


def container_ports(svc):
    out = set()
    for p in svc.get("ports", []):
        out.add(int(p["target"]) if isinstance(p, dict) else int(str(p).split(":")[-1].split("/")[0]))
    return out


def shape(compose):
    """{service: {"mounts": {target: read_only}, "ports": {container ports}, "command": [...]}}"""
    out = {}
    for name, svc in compose["services"].items():
        mounts = {target(v): read_only(v) for v in svc.get("volumes", [])}
        mounts.update({t.split(":")[0]: False for t in (svc.get("tmpfs") or {})})
        cmd = svc.get("command")
        out[name] = {"mounts": mounts, "ports": container_ports(svc), "command": cmd, "user": svc.get("user"),
                     "read_only": svc.get("read_only", False)}
    return out


OPTIONAL_PORTS = {"app": {8443, 8444}}   # (#1159, #1339) compose files have these commented out; a template's field may publish either


def compare(label, want, got, same=None):
    same = same or {}
    check(f"{label}: the same services as compose.release.yaml", set(got) == set(want), sorted(got))
    for name in sorted(set(want) & set(got)):
        w, g = want[name], got[name]
        gm = {}
        for t, ro in g["mounts"].items():
            stands_for = same.get((name, t), t)
            if isinstance(stands_for, tuple):   # one mount for several of compose's: each as compose has it
                gm.update({s: w["mounts"].get(s, ro) for s in stands_for})
            else:
                gm[stands_for] = ro
        check(f"{label}: {name} mounts the same folders", set(gm) == set(w["mounts"]),
              f"missing {sorted(set(w['mounts']) - set(gm))}, extra {sorted(set(gm) - set(w['mounts']))}")
        wrong = sorted(t for t in set(gm) & set(w["mounts"]) if gm[t] != w["mounts"][t])
        check(f"{label}: {name}'s read-only mounts are read-only (and the rest writable)", not wrong, wrong)
        extra = set(g["ports"]) - set(w["ports"])   # (#1159) built-in HTTPS's 8443, published from its own field where it's on
        check(f"{label}: {name} publishes the same container ports", set(g["ports"]) - extra == set(w["ports"])
              and extra <= OPTIONAL_PORTS.get(name, set()), sorted(g["ports"]))
        check(f"{label}: {name} runs the same command", g["command"] == w["command"], g["command"])
        check(f"{label}: {name} has a read-only root filesystem", bool(g["read_only"]) == bool(w["read_only"]))


def changelog_version():
    """(#1195) CHANGELOG.md's newest release: the first "## [X.Y.Z]" section after [Unreleased] (.github/scripts/changelog.py
    reads the same headings)."""
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        for m in re.finditer(r"^## \[([^\]]+)\]", f.read(), re.M):
            if m.group(1) != "Unreleased":
                return m.group(1)
    return None


def versions_ok(version):
    """(#1195) Every tag a template pins is the version being released: a template naming another one (0.1.0, never
    published) stops a catalog install at the image pull, and the tag's tree keeps it for good. Unraid's runs :latest.
    A prerelease (0.2.0-rc.2, a vX.Y.Z-PRERELEASE tag) previews its release, so the templates name that release, 0.2.0:
    the same tree then passes both this check and the templates job's, which has no --version (CHANGELOG's newest)."""
    release = version.split("+")[0].split("-")[0]
    previews = f" (the release {version} previews)" if release != version else ""
    app = load_yaml(os.path.join(HERE, "truenas", "sanguity", "app.yaml"))
    ixv = load_yaml(os.path.join(HERE, "truenas", "sanguity", "ix_values.yaml"))
    casa = load_yaml(os.path.join(HERE, "casaos", "Sanguity", "docker-compose.yml"))
    named = {"truenas: app.yaml's app_version": app.get("app_version"),
             "truenas: ix_values.yaml's image tag": ixv["images"]["image"]["tag"],
             "casaos: x-casaos's version": casa.get("x-casaos", {}).get("version")}
    for name, svc in casa["services"].items():
        named[f"casaos: {name}'s image tag"] = str(svc.get("image")).split("@")[0].rsplit(":", 1)[-1]
    for label, got in named.items():
        check(f"{label} is the version being released, {release}{previews}", str(got).split("@")[0] == release, got)


def update_policy(version, explicit):
    """(#1598) docker/update.json has its three keys in the right types, and its `release` is the version being
    released (the author's mark that the Upgrade notes were read when manual_steps was set). one_click_from may not
    be after release, but only with an explicit --version (between releases `release` names the last one) and from
    0.4.0 on (0.3.x ships the file for 0.4.0, which starts one-click)."""
    try:
        with open(POLICY, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        check("docker/update.json reads as JSON", False, str(e))
        return
    check("docker/update.json is an object with exactly release, one_click_from and manual_steps",
          isinstance(doc, dict) and set(doc) == {"release", "one_click_from", "manual_steps"}, doc)
    if not isinstance(doc, dict):
        return
    ver = r"\d+\.\d+\.\d+"
    for key in ("release", "one_click_from"):
        check(f"docker/update.json's {key} is a version, X.Y.Z",
              isinstance(doc.get(key), str) and re.fullmatch(ver, doc[key]) is not None, doc.get(key))
    check("docker/update.json's manual_steps is true or false", isinstance(doc.get("manual_steps"), bool), doc.get("manual_steps"))
    release = version.split("+")[0].split("-")[0]
    previews = f" (the release {version} previews)" if release != version else ""
    check(f"docker/update.json's release is the version being released, {release}{previews}", doc.get("release") == release, doc.get("release"))
    # Releases before 0.4.0 (0.3.x, whose policy file only says what 0.4.0 will do) can't be "after" their own start.
    if explicit and tuple(int(x) for x in release.split(".")) >= (0, 4, 0) and doc.get("release") == release and all(isinstance(doc.get(k), str) and re.fullmatch(ver, doc[k]) for k in ("release", "one_click_from")):
        def tup(v):
            return tuple(int(x) for x in v.split("."))
        check("docker/update.json's one_click_from is not after its release", tup(doc["one_click_from"]) <= tup(doc["release"]),
              doc["one_click_from"])


def image_ok(label, image):
    check(f"{label}: uses the released image {IMAGE}", str(image).split("@")[0].rsplit(":", 1)[0] == IMAGE, image)


def container_only(label, services, extra=()):
    """(#1158) Every service gets only the container's own variables (and extra: what an admin added), and the app and
    the receiver the same clock (TZ)."""
    for name, svc in services.items():
        env = env_of(svc)
        if extra is None:   # (TrueNAS rendered: its library adds variables of its own) none of the server's settings
            # owner OK 2026-12-18 (#1758 Q4): was "... but the legacy fields", LEGACY allowed; the TrueNAS app has none now
            check(f"{label}: {name} gets none of the server's settings (#1158)", not set(env) & NOT_PASSED,
                  sorted(set(env) & NOT_PASSED))
            continue
        check(f"{label}: {name} gets only the container's own variables (#1158)", set(env) <= TEMPLATE_ENV | set(extra),
              sorted(set(env) - TEMPLATE_ENV - set(extra)))
    app, rx = env_of(services["app"]), env_of(services["receiver"])
    check(f"{label}: the app and the receiver keep the same clock (TZ)", app.get("TZ") == rx.get("TZ"), (app.get("TZ"), rx.get("TZ")))


# ---------------------------------------------------------------- compose.release.yaml

def compose_settings(name):
    """compose.yaml or compose.release.yaml (#1158): the container's own variables only; the app is handed .env as it is
    (env_file, not required), so a setting still in .env is taken in once and a later change to it warned about; the
    receiver's published port and the way back in only as .env sets them."""
    compose = load_yaml(os.path.join(ROOT, name))
    app = compose["services"]["app"]
    container_only(name, compose["services"])
    files = app.get("env_file")
    check(f"{name}: the app is handed .env as it is, not required (#1158)",
          files == [{"path": ".env", "required": False}], files)
    env = env_of(app)
    for k in ("RECEIVER_PORT", "SANGUITY_SAVED_SETTINGS"):
        check(f"{name}: the app gets {k} only as .env sets it", env.get(k) == "${" + k + ":-}", env.get(k))


# (#1222) a variable a compose file interpolates that is also a name the server reads as one of its settings, allowed
# only here, each with why
COMPOSE_VAR = re.compile(r"(?<!\$)\$\{?([A-Za-z_][A-Za-z0-9_]*)")   # ${NAME}, ${NAME:-x} or $NAME; $$ is a literal $
INTERPOLATED_SETTINGS = {
    "TZ": "the containers' clock, which the app takes in once as the phone receiver's time zone, on purpose (#1158)",
}


def compose_variables():
    """(#1222) No variable a compose file interpolates where its value reaches the app is a name the server reads as a
    setting (one the page owns, a restart setting, or one an install may manage), but INTERPOLATED_SETTINGS. compose.yaml
    and compose.release.yaml hand .env to the app as it is (env_file), so each name either asks .env for (commented-out
    lines too: they're there to use) is in the app's environment as well; CasaOS's has no .env, so there only what
    the app's own environment takes counts. compose.release.yaml published built-in HTTPS as "${HTTPS_PORT:-8443}:8443",
    so HTTPS_PORT=9443 in .env, meant for this machine's port, was taken in as the app's own: it listened on 9443 inside
    its container while compose forwarded to 8443."""
    reads = (SETTINGS - set(CONFIG.CONTAINER)) | RESTART | MANAGED
    check("the allowed interpolated settings are settings (#1222)", set(INTERPOLATED_SETTINGS) <= reads,
          sorted(set(INTERPOLATED_SETTINGS) - reads))
    for label, path in (("compose.yaml", os.path.join(ROOT, "compose.yaml")),
                        ("compose.release.yaml", os.path.join(ROOT, "compose.release.yaml")),
                        ("casaos", os.path.join(HERE, "casaos", "Sanguity", "docker-compose.yml"))):
        app = load_yaml(path)["services"]["app"]
        if app.get("env_file"):
            names = set(COMPOSE_VAR.findall(open(path, encoding="utf-8").read()))
        else:
            names = {n for v in env_of(app).values() for n in COMPOSE_VAR.findall(str(v))}
        bad = sorted(names & reads - set(INTERPOLATED_SETTINGS))
        check(f"{label}: no variable it interpolates for the app is a name the server reads as a setting (#1222)",
              bool(names) and not bad, bad or "none found")


def checkout_app_files():
    """(#1195) What the server reads from beside server/ is in a checkout install's app too: each file the released
    image copies into /app (docker/app.Dockerfile's stage "release") whose name the server's code gives, compose.yaml's
    app service mounts at the same place. lab-test-pages.json wasn't, so /api/lab-test-pages answered 500 there."""
    docker = open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8").read()
    release = docker.split("AS release", 1)[1].split("\nFROM ", 1)[0]
    copied = {}   # source in the checkout -> its place in the image
    for line in re.findall(r"^COPY\s+(?!--)(.+)$", release, re.M):
        *srcs, dest = line.split()
        if not dest.startswith("/app/"):
            continue
        for src in srcs:
            copied[src] = dest + os.path.basename(src) if dest.endswith("/") else dest
    code = ""
    for root, _, names in os.walk(os.path.join(ROOT, "server")):
        code += "".join(open(os.path.join(root, n), encoding="utf-8").read() for n in names if n.endswith(".py"))
    read = {src: at for src, at in copied.items() if not src.endswith("/") and f'"{os.path.basename(src)}"' in code}
    check("compose.yaml: the server's own files the image copies are found (#1195)", len(read) >= 4, sorted(read))
    app = load_yaml(os.path.join(ROOT, "compose.yaml"))["services"]["app"]
    mounted = {target(v): (os.path.normpath(source(v)), read_only(v)) for v in app.get("volumes", [])}
    for src, at in sorted(read.items()):
        check(f"compose.yaml: the app has {src} at {at}, read-only, as the released image does (#1195)",
              mounted.get(at) == (os.path.normpath(src), True), mounted.get(at))


RUN_CMD = re.compile(r"docker compose(?: -f \S+)? run ([^`|#;\"')]*?)(?: {2,}|$|[`|#;\"')])")
RUN_VALUE_FLAGS = {"-v", "--volume", "-e", "--env", "-w", "--workdir", "-u", "--user", "--name", "--entrypoint", "-p", "--publish"}
PROGRAMS = {"python", "python3", "sh"}   # what the image runs; a word after the service's name replaces its command


def compose_run_commands():
    """(#1195) Every `docker compose run SERVICE ...` the docs and messages give runs: what follows the service's name
    replaces its whole command (no service has an entrypoint), so it is a program the image has, or nothing (setup's
    own command, which rebuilds). `docker compose run --rm setup rebuild` asked Docker for a program named rebuild."""
    known = set()
    for name in ("compose.yaml", "compose.release.yaml"):
        services = load_yaml(os.path.join(ROOT, name))["services"]
        known |= set(services)
        check(f"{name}: no service has an entrypoint (what follows `run SERVICE` is its command)",
              not any("entrypoint" in svc for svc in services.values()))
    places = [os.path.join(ROOT, n) for n in ("README.md", "CONTRIBUTING.md", "SECURITY.md")]
    for sub, ext in (("docs", ".md"), ("deploy", ".md"), ("docker", ".py"), ("server", ".py")):
        for root, _, names in os.walk(os.path.join(ROOT, sub)):
            places += [os.path.join(root, n) for n in names if n.endswith(ext)]
    found = []
    for path in places:
        if not os.path.isfile(path):
            continue
        for n, line in enumerate(open(path, encoding="utf-8"), 1):
            for m in RUN_CMD.finditer(line.rstrip("\n").rstrip("\\")):
                words, args = m.group(1).split(), []
                while words and words[0].startswith("-"):   # run's own options, and the values some take
                    words = words[2:] if words[0] in RUN_VALUE_FLAGS else words[1:]
                service, args = (words[0], words[1:]) if words else ("", [])
                found.append(f"{os.path.relpath(path, ROOT)}:{n}")
                check(f"{os.path.relpath(path, ROOT)}:{n}: `docker compose run {service}` runs a program or its own command",
                      service in known and (not args or args[0] in PROGRAMS), " ".join(words))
    check("the docs' `docker compose run` commands are found", len(found) >= 3, found)


def env_example():
    """(#1158) .env.example sets none of the server's settings nor of the ones an install may manage, and shows the latter
    only commented out ("# NAME=..."); it names no page setting at all (they're changed on the page)."""
    with open(os.path.join(ROOT, ".env.example"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    set_ = {m.group(1) for m in (re.match(r"\s*(\w+)\s*=", l) for l in lines) if m}
    examples = {m.group(1) for m in (re.match(r"#\s?(\w+)=", l) for l in lines) if m}
    check(".env.example: sets only the container's own (#1158)", set_ <= TEMPLATE_ENV | {"WEB_PORT", "RECORDS_DIR", "DATA_DIR",
          "BACKUP_DIR", "WATCH_DIR", "AUTH_DIR", "CONFIG_DIR", "COMPOSE_PROJECT_NAME", "SANGUITY_VERSION"}, sorted(set_ - TEMPLATE_ENV))
    page = (SETTINGS - set(CONFIG.CONTAINER)) | RESTART
    check(".env.example: no page setting, not even commented out (#1158)", not (page - {"TZ"}) & (set_ | examples),
          sorted((page - {"TZ"}) & (set_ | examples)))
    check(".env.example: each setting an install may manage, commented out (#1158)",
          set(CONFIG.MANAGED) <= examples and not MANAGED & set_, sorted(set(CONFIG.MANAGED) - examples))


def image_and_allinone():
    """Neither the all-in-one container (docker/allinone.py, beyond its docstring) nor the released image (an ENV of
    docker/app.Dockerfile) sets a server setting, or one an install may manage (#1120, #1158)."""
    import ast
    tree = ast.parse(open(os.path.join(ROOT, "docker", "allinone.py"), encoding="utf-8").read())
    doc = ast.get_docstring(tree, clean=False)
    named = sorted({n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    and n.value != doc and n.value in NOT_PASSED})
    check("the all-in-one container sets no server setting (#1120, #1158)", not named, named)
    docker = open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8").read()
    env = " ".join(re.findall(r"^ENV\s+((?:.*\\\n)*.*)$", docker, re.M))
    named = sorted(k for k in NOT_PASSED if re.search(r"\b" + k + r"\s*=", env))
    check("the released image sets no server setting (#1120, #1158)", not named, named)


WEB = ["python3", "-I", "/app/docker/web.py"]


def web_and_https():
    """(#1159) nginx is written under the URL base from the settings file (docker/web.py), in every template; built-in
    HTTPS is the app's port 8443, which compose.release.yaml documents as commented-out lines to put in compose.override.yaml."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("sanguity_web", os.path.join(ROOT, "docker", "web.py"))
    web = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(web)
    conf = open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8").read()
    check("docker/web.py: no URL base leaves nginx.conf as it is", web.site(conf, "") == conf)
    got = web.site(conf, "/health.lab", "http://127.0.0.1:8000")
    check("docker/web.py: under a URL base, <base>/… is served as /…, the base alone and / (unless a proxy in front took "
          "the base off) redirect to <base>/, the backend replaced",
          "rewrite ^/health\\.lab(/.*)$ $1 break;" in got and "rewrite ^/health\\.lab$ /health.lab/ redirect;" in got
          and "map $request_uri $sg_based { ~^/health\\.lab(/|\\?|$) 1; default 0; }" in got
          and "if ($sg_to_base) { return 302 /health.lab/; }" in got and "http://app:8000" not in got
          and got.index("map $request_uri") < got.index("\nserver {") < got.index("rewrite ^/health"), got[:400])
    check("docker/web.py: balanced braces in what it writes", got.count("{") == got.count("}"))
    quiet = {loc: re.search(re.escape(loc) + r" \{[^}]*?error_log /dev/null crit;", got) is not None
             for loc in ("location = /connect/return", r"location ~ ^/api/profiles/\d+/calendar\.ics$",
                         "location = /api/share/view", r"location ~ ^/api/profiles/\d+/uploads/\d+/files$")}
    check("nginx.conf, as docker/web.py writes it: the locations whose address carries a token, a sign-in code or a "
          "file's name write no error log, whose lines hold the request's (#1188)", all(quiet.values()), quiet)
    main_conf = open(os.path.join(ROOT, "docker", "nginx-main.conf"), encoding="utf-8").read()
    check("docker/nginx-main.conf: no access log, and the error log only on the inherited stderr (#203, #1188)",
          "access_log off;" in main_conf and re.findall(r"^\s*error_log\s+([^;]+);", main_conf, re.M) == ["stderr warn"])
    bad = [b for b in ("/a b", "/x;}", "/../etc", "api") if web.url_base({"URL_BASE": b})]
    check("docker/web.py: a base that isn't one is never written into nginx's config", not bad, bad)
    check("docker/web.py: the base the app runs with, from the app's file in the web container's folder (#1548)",
          getattr(web, "FILE", None) == os.path.join(web.DATA, "web", "web-settings.json")
          and os.path.dirname(web.FILE) == WEB_DIR and web.url_base({"URL_BASE": "/a/"}) == "/a"
          and web.url_base({}) == "" and web.url_base({"URL_BASE": 5}) == "", getattr(web, "FILE", None))
    for label, path in (("compose.release.yaml", os.path.join(ROOT, "compose.release.yaml")),
                        ("casaos", os.path.join(HERE, "casaos", "Sanguity", "docker-compose.yml"))):
        services = load_yaml(path)["services"]
        svc = services["web"]
        check(f"{label}: web runs docker/web.py (#1159)", svc.get("command") == WEB, svc.get("command"))
        mounts = {target(v): (source(v), read_only(v)) for v in svc.get("volumes", [])}
        data = next((source(v) for v in services["app"].get("volumes", []) if target(v) == "/data"), None)
        check(f"{label}: web mounts nothing but the data folder's web/, read-only (#1548)",
              mounts == {WEB_DIR: (f"{data}/web", True)} and set(svc.get("tmpfs") or []) <= {"/tmp"}, mounts)
        text = open(path, encoding="utf-8").read()
        check(f"{label}: built-in HTTPS's mapping documented, commented out (#1159)", re.search(r"#\s*-\s*\"[^\"]*:8443\"", text) is not None)
    allinone = open(os.path.join(ROOT, "docker", "allinone.py"), encoding="utf-8").read()
    check("the all-in-one container runs nginx through docker/web.py, and says 8443 is HTTPS's",
          '"/app/docker/web.py", "--backend", "http://127.0.0.1:8000"' in allinone and "Port 8443" in allinone)
    docker = open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8").read()
    check("the image has docker/web.py and exposes 8443", "docker/web.py" in docker and re.search(r"EXPOSE [^\n]*\b8443\b", docker) is not None)
    setup = open(os.path.join(ROOT, "docker", "setup.py"), encoding="utf-8").read()
    check("docker/setup.py makes the web container's folder before the app and web start (#1548)",
          re.search(r'os\.path\.join\(DATA, "web"\)', setup) is not None)


def sharing_port():
    """(#1339) The sharing port is the app's port 8444, documented as commented-out lines in compose.yaml,
    compose.release.yaml and CasaOS (and never actively published by default), listed in docker/allinone.py's docstring,
    and exposed by docker/app.Dockerfile."""
    import ast
    for label, path, var in (("compose.yaml", os.path.join(ROOT, "compose.yaml"), "SHARING_PUBLISHED_PORT"),
                             ("compose.release.yaml", os.path.join(ROOT, "compose.release.yaml"), "SHARING_PUBLISHED_PORT"),
                             ("casaos", os.path.join(HERE, "casaos", "Sanguity", "docker-compose.yml"), None)):
        text = open(path, encoding="utf-8").read()
        doc = yaml.safe_load(text) or {}
        active = sorted(n for n, svc in (doc.get("services") or {}).items() if 8444 in container_ports(svc))
        check(f"{label}: no service publishes 8444 by default (#1339)", not active, active)
        app_block = re.search(r"^  app:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)
        app_text = app_block.group(1) if app_block else ""
        if var:
            pat = r"#\s*-\s*\"[^\"]*" + re.escape(var) + r"[^\"]*:8444\""
            msg = f"{label}: the sharing port's mapping under app uses {var}, commented out (#1339)"
        else:
            pat = r"#\s*-\s*\"[^\"]*:8444\""
            msg = f"{label}: the sharing port's mapping under app documented, commented out (#1339)"
        check(msg, re.search(pat, app_text) is not None)
    allinone_doc = ast.get_docstring(ast.parse(open(os.path.join(ROOT, "docker", "allinone.py"), encoding="utf-8").read())) or ""
    check("the all-in-one container docstring says 8444 is the sharing port (#1339)", "Port 8444" in allinone_doc)
    docker = open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8").read()
    check("the image exposes 8444 (#1339)", re.search(r"^\s*EXPOSE [^\n]*\b8444\b", docker, re.M) is not None)


def no_new_privileges(svc):
    return any(re.fullmatch(r"no-new-privileges(?:[:=]true)?", str(o)) for o in svc.get("security_opt") or [])


def hardened(label, services):
    """(#1548, #1223) Every service drops every capability (cap_drop: [ALL]) and can't gain one (no-new-privileges); only
    a service that runs as root (setup, which hands what it writes to PUID:PGID) adds any back, and only ROOT_CAPS."""
    for name, svc in services.items():
        root = str(svc.get("user", "")).split(":")[0] in ("0", "root")
        add = set(svc.get("cap_add") or [])
        check(f"{label}: {name} drops every capability and can't gain one (#1548)",
              list(svc.get("cap_drop") or []) == ["ALL"] and no_new_privileges(svc), (svc.get("cap_drop"), svc.get("security_opt")))
        check(f"{label}: {name} adds back {'only ' + ', '.join(sorted(ROOT_CAPS)) + ', as root' if root else 'none'} (#1548)",
              add <= ROOT_CAPS if root else not add, sorted(add))


def run_flags(params):
    """docker run's flags in an Unraid template's ExtraParams, each with its values in order (--flag value, --flag=value,
    or "" for one that takes none), as Docker reads them: one value per flag, never split at commas."""
    words, flags = shlex.split(params or ""), {}
    i = 0
    while i < len(words):
        name, eq, value = words[i].partition("=")
        if not eq and i + 1 < len(words) and not words[i + 1].startswith("-"):
            value = words[i + 1]
            i += 1
        flags.setdefault(name, []).append(value)
        i += 1
    return flags


def unraid_hardened(root):
    """(#1643) The Unraid template's container, as compose's services (#1548): every capability dropped, back only the
    all-in-one supervisor's (ALLINONE_CAPS), each with a --cap-add of its own, no-new-privileges and no other security
    option, and not privileged (which would give every capability back)."""
    flags = run_flags(root.findtext("ExtraParams"))
    check("unraid: the container drops every capability (--cap-drop ALL) (#1643)", flags.get("--cap-drop") == ["ALL"],
          flags.get("--cap-drop"))
    check(f"unraid: the container adds back only {', '.join(sorted(ALLINONE_CAPS))}, each its own --cap-add (#1643)",
          sorted(flags.get("--cap-add", [])) == sorted(ALLINONE_CAPS), flags.get("--cap-add"))
    opts = flags.get("--security-opt", [])
    check("unraid: the container can't gain a capability (--security-opt no-new-privileges, and no other) (#1643)",
          len(opts) == 1 and no_new_privileges({"security_opt": opts}), opts)
    check("unraid: the container isn't privileged (#1643)",
          (root.findtext("Privileged") or "").strip() == "false" and "--privileged" not in flags, root.findtext("Privileged"))


def hardening():
    for name in ("compose.yaml", "compose.release.yaml", os.path.join("deploy", "casaos", "Sanguity", "docker-compose.yml")):
        hardened(name, load_yaml(os.path.join(ROOT, name))["services"])
    try:
        unraid_hardened(ET.parse(os.path.join(HERE, "unraid", "sanguity.xml")).getroot())
    except ET.ParseError:
        pass   # unraid() says so
    template = open(os.path.join(HERE, "truenas", "sanguity", "templates", "docker-compose.yaml"), encoding="utf-8").read()
    # (the app library drops every capability and sets no-new-privileges itself: rendered, truenas() checks it)
    check("truenas: the template gives no capability back nor takes no-new-privileges away (#1548)",
          not re.search(r"\.(add_caps|clear_caps|remove_security_opt)\(", template))


def release_shape():
    compose = load_yaml(os.path.join(ROOT, "compose.release.yaml"))
    # owner OK 2026-12-18 (updater 3): four services, and the optional updater (was: four services, == SERVICES)
    check("compose.release.yaml: four services, and the optional updater (#1598)", set(compose["services"]) == SERVICES | OPTIONAL,
          sorted(compose["services"]))
    for name, svc in compose["services"].items():
        # owner OK 2026-12-18 (updater 3): the updater's is its own image, exactly (was: every service's the app's)
        check(f"compose.release.yaml: {name} uses the released image",
              svc.get("image") == UPDATER["image"] if name == "updater"
              else svc.get("image", "").startswith("${SANGUITY_IMAGE:-" + IMAGE + "}:"), svc.get("image"))
        check(f"compose.release.yaml: {name} isn't built from the checkout", "build" not in svc)
        for v in svc.get("volumes", []):
            src = source(v)
            check(f"compose.release.yaml: {name} mounts nothing from a checkout ({src})",
                  src.startswith("${") and src.endswith(("}", "}/public", "}/keys", "}/web", "}/updater")), src)
    s = shape({"services": {n: v for n, v in compose["services"].items() if n not in OPTIONAL}})
    key = "/run/secrets/sanguity"
    sources = {target(v): source(v) for svc in compose["services"].values() for v in svc.get("volumes", [])}
    check("compose.release.yaml: the key folder is a folder of its own (AUTH_DIR), not inside DATA_DIR",
          sources.get(key, "").startswith("${AUTH_DIR"), sources.get(key))
    # (compose only: in the all-in-one container, Unraid's and CasaOS's, the app can write the key folder too, so setup reaches
    # it by its handle and never follows a link below it)
    check("compose.release.yaml: only setup can write the key folder",
          all(m["mounts"].get(key, True) is (n != "setup") or key not in m["mounts"] for n, m in s.items()))
    return compose, s


def updater_service(compose=None, checkout=None, casaos_compose=None):
    """(#1598) compose.release.yaml's updater, as designed (UPDATER, key for key); the Docker socket mounted by it alone;
    its folder, DATA_DIR/updater, reached only by setup, the app and it (never by web or receiver, which face the
    network); setup makes that folder; compose.yaml and CasaOS's have no updater and no socket."""
    compose = compose or load_yaml(os.path.join(ROOT, "compose.release.yaml"))
    services = compose["services"]
    u = services.get("updater") or {}
    check("compose.release.yaml: the updater is as designed (#1598)", u == UPDATER,
          sorted(k for k in set(u) | set(UPDATER) if u.get(k) != UPDATER.get(k)))
    data = "${DATA_DIR:-./data}"
    reach = lambda src: src == data or src.startswith(data + "/updater")
    sockets = lambda svc: [v for v in svc.get("volumes", []) if "docker.sock" in json.dumps(v)]
    for name, svc in services.items():
        if name == "updater":
            check("compose.release.yaml: updater mounts the Docker socket, alone (#1598)",
                  sockets(svc) == ["${DOCKER_SOCKET:-/var/run/docker.sock}:/var/run/docker.sock"], sockets(svc))
        else:
            check(f"compose.release.yaml: {name} mounts no Docker socket (#1598)", not sockets(svc), sockets(svc))
    for name in ("web", "receiver"):
        srcs = [source(v) for v in services.get(name, {}).get("volumes", [])]
        check(f"compose.release.yaml: {name} can't reach the updater's folder (#1598)", not any(map(reach, srcs)), srcs)
    reaching = {n for n, svc in services.items() if any(reach(source(v)) for v in svc.get("volumes", []))}
    check("compose.release.yaml: only setup, app and updater reach DATA_DIR/updater (#1598)",
          reaching == {"setup", "app", "updater"}, sorted(reaching))
    with open(os.path.join(ROOT, "docker", "setup.py"), encoding="utf-8") as f:
        check("docker/setup.py makes the updater's folder before the app and the updater start (#1598)",
              re.search(r'os\.path\.join\(DATA, "updater"\)', f.read()) is not None)
    for label, doc in (("compose.yaml", checkout or load_yaml(os.path.join(ROOT, "compose.yaml"))),
                       ("casaos", casaos_compose or load_yaml(os.path.join(HERE, "casaos", "Sanguity", "docker-compose.yml")))):
        found = sorted(n for n, svc in doc["services"].items() if n == "updater" or sockets(svc))
        check(f"{label} has no updater and no Docker socket (#1598)", not found, found)


# ---------------------------------------------------------------- TrueNAS

def render_truenas(app_dir, lib_dir, values_file):
    """Render templates/docker-compose.yaml the way TrueNAS's renderer does: Jinja2 with the "do" extension and
    the app library as ix_lib.base, on ix_values.yaml merged with a test values file."""
    import jinja2
    for stub in ("bcrypt", "docker"):   # used only by helpers this app doesn't call
        sys.modules.setdefault(stub, types.ModuleType(stub))
    os.environ.setdefault("FAKE_ENV", "1")
    spec = importlib.util.spec_from_file_location("base", os.path.join(lib_dir, "__init__.py"),
                                                  submodule_search_locations=[lib_dir])
    base = importlib.util.module_from_spec(spec)
    sys.modules["base"] = base
    spec.loader.exec_module(base)
    for f in sorted(os.listdir(lib_dir)):
        if f.endswith(".py") and f != "__init__.py":
            setattr(base, f[:-3], importlib.import_module("base." + f[:-3]))
    values = load_yaml(os.path.join(app_dir, "ix_values.yaml"))
    values.update(load_yaml(values_file))
    values.setdefault("ix_certificates", {})
    values.setdefault("ix_context", {"app_name": "sanguity", "is_upgrade": False, "is_install": True})
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(os.path.join(app_dir, "templates")),
                             extensions=["jinja2.ext.do"])
    out = env.get_template("docker-compose.yaml").render(values=values, ix_lib=types.SimpleNamespace(base=base))
    return json.loads(out)


def truenas_library(app, lib_dir):
    """(#1758) app.yaml's lib_version is the newest library at the catalog commit deploy/catalogs.env gives (lib_dir/hashes.yaml),
    and lib_version_hash its hash, as TrueNAS's generate_metadata.py fills it in. The library's folder, or None."""
    path = os.path.join(lib_dir, "hashes.yaml")
    hashes = (load_yaml(path) or {}) if os.path.isfile(path) else {}
    def number(v):   # a dotted number; any other name (#1758 review M4) never the newest
        parts = str(v).split(".")
        return tuple(int(x) for x in parts) if all(x.isdigit() for x in parts) else ()
    newest = max(hashes, key=number, default=None)
    version = str(app.get("lib_version"))
    check(f"truenas: lib_version {version} is the newest library at the pinned catalog commit (#1758)",
          version == str(newest), newest)
    check("truenas: lib_version_hash is that library's (library/hashes.yaml) (#1758)",
          bool(hashes.get(version)) and app.get("lib_version_hash") == hashes.get(version), app.get("lib_version_hash"))
    lib = os.path.join(lib_dir, version)
    check(f"truenas: library {version} is there", os.path.isdir(lib), lib)
    return lib if os.path.isdir(lib) else None


def _attrs(question):
    """A dict question's attrs ([] for anything else)."""
    schema = (question or {}).get("schema") if isinstance(question, dict) else None
    return [a for a in (schema or {}).get("attrs") or [] if isinstance(a, dict)]


def _enum(question, *names):
    """The values of the enum at names under question (each a dict's attr or a list's item, by variable), or None."""
    node = question
    for name in names:
        schema = (node or {}).get("schema") or {}
        node = next((c for c in schema.get("attrs") or schema.get("items") or [] if c.get("variable") == name), None)
    return {e.get("value") for e in (node.get("schema") or {}).get("enum") or []} if node else None


def truenas_conventions(app, item, questions, template, test_values):
    """(#1758) What TrueNAS's catalog asks of an app (CONTRIBUTIONS.md, generate_metadata.py, port_validation.py), as far
    as its files show it; check.yml's templates job runs their scripts on it too."""
    check("truenas: one category, health (#1758)", app.get("categories") == [TRUENAS_CATEGORY], app.get("categories"))
    mirror = {"categories": app.get("categories"), "icon_url": app.get("icon"), "screenshots": app.get("screenshots"),
              "tags": app.get("keywords")}
    check("truenas: item.yaml mirrors app.yaml, as generate_metadata.py writes it (#1758)", item == mirror,
          sorted(k for k in {*mirror, *(item or {})} if (item or {}).get(k) != mirror.get(k)))
    pictures = [app.get("icon"), *(app.get("screenshots") or [])]
    off = [p for p in pictures if not str(p).startswith(TRUENAS_PICTURES)]
    check("truenas: the icon and screenshots are on TrueNAS's media host or this repository's (#1758)",
          len(pictures) > 1 and not off, off)
    check("truenas: the app's notes give the first steps (one tpl.notes.add_info) (#1758)",
          len(re.findall(r"\btpl\.notes\.add_info\(", template)) == 1)
    qs = {q.get("variable"): q for q in questions.get("questions") or []}
    groups = [g.get("name") for g in questions.get("groups") or []]
    check("truenas: a Labels Configuration group, holding the labels question (#1758)",
          "Labels Configuration" in groups and (qs.get("labels") or {}).get("group") == "Labels Configuration", groups)
    labels = _enum(qs.get("labels"), "label", "containers", "container")
    check("truenas: the labels' container list is app, web and receiver (#1758)", labels == TRUENAS_SERVICES, labels)
    asked = {a.get("variable") for a in _attrs(qs.get("sanguity"))} & set(TRUENAS_LEGACY)
    check("truenas: no legacy question (Public Origins, Secure Cookie) (#1758)", not asked, sorted(asked))
    ports = {a.get("variable"): next((b["schema"].get("default") for b in _attrs(a) if b.get("variable") == "port_number"), None)
             for a in _attrs(qs.get("network")) if str(a.get("variable")).endswith("_port")}
    check("truenas: each default port is in 30000-40000, and its own (port_validation.py; #1758)",
          {"web_port", "receiver_port", "https_port", "sharing_port"} <= set(ports)
          and all(p in TRUENAS_PORTS for p in ports.values())
          and len(set(ports.values())) == len(ports), ports)
    for t, tv in sorted(test_values.items()):
        used = {((tv.get("network") or {}).get(k) or {}).get("port_number") for k in ports} & set(ports.values())
        check(f"truenas: {t} uses ports other than the defaults (CONTRIBUTIONS.md; #1758)", not used, sorted(used))
    check("truenas: setup is the library's one-shot helper (setup_as_helper), with no restart policy or health check set by "
          "hand (#1758)", "setup.setup_as_helper(" in template
          and not re.search(r"\bsetup\.(?:restart\.set_policy|healthcheck\.disable)\(", template))
    net = re.search(r'{%\s*set\s+(\w+)\s*=\s*tpl\.networks\.create_internal\("[\w-]+"\)\s*%}', template)
    joined = {c for c in TRUENAS_SERVICES
              if net and re.search(r"{%\s*do\s+" + c + r"\.add_network\(" + net.group(1) + r"\)\s*%}", template)}
    check("truenas: app, web and receiver join the app's internal network (create_internal) (#1758)",
          joined == TRUENAS_SERVICES, sorted(joined))
    # (#1758) and no other: no Networks question (the library joins each container to the networks it names), none in
    # the test values, and no other add_network or registered network in the template (without the internal one, the
    # check above fails)
    asks = [a.get("variable") for a in _attrs(qs.get("network")) if a.get("variable") == "networks"]
    given = sorted(t for t, tv in test_values.items() if (tv.get("network") or {}).get("networks"))
    other = [m.group(1) for m in re.finditer(r"\.add_network\(([^)]*)\)", template) if net and m.group(1) != net.group(1)]
    other += re.findall(r"\bnetworks\.register\(", template)
    check("truenas: no network but the app's internal one: no Networks question, none in the test values, no other in "
          "the template (#1758)", not asks and not given and not other, (asks, given, other))


def truenas_rendered(label, rendered):
    """(#1758) As TrueNAS's library renders the app: setup runs once on no network, app, web and receiver share one
    internal network of the app's, and its notes say where the setup code is."""
    services = rendered.get("services") or {}
    setup = services.get("setup") or {}
    check(f"{label}: setup runs once, on no network, with the image's health check off (setup_as_helper) (#1758)",
          setup.get("restart") == "on-failure:1" and setup.get("network_mode") == "none"
          and setup.get("healthcheck") == {"disable": True},
          (setup.get("restart"), setup.get("network_mode"), setup.get("healthcheck")))
    nets = {n: sorted((services.get(n) or {}).get("networks") or []) for n in sorted(TRUENAS_SERVICES)}
    shared = {tuple(v) for v in nets.values()}
    name = next(iter(shared))[0] if len(shared) == 1 and len(next(iter(shared))) == 1 else ""
    check(f"{label}: app, web and receiver share one internal network of the app's, and no other (#1758)",
          name.startswith("ix-internal-") and name in (rendered.get("networks") or {}), nets)
    check(f"{label}: the notes say where the setup code is (#1758)", "setup-code.txt" in str(rendered.get("x-notes", "")))


def truenas(want, lib_dir):
    app_dir = os.path.join(HERE, "truenas", "sanguity")
    files = {}
    for root, _, names in os.walk(app_dir):
        for n in names:
            p = os.path.join(root, n)
            if n.endswith(".yaml") and "templates" + os.sep + "docker-compose.yaml" not in p:
                try:
                    files[os.path.relpath(p, app_dir)] = load_yaml(p)
                    check(f"truenas: {os.path.relpath(p, app_dir)} parses", True)
                except yaml.YAMLError as e:
                    check(f"truenas: {os.path.relpath(p, app_dir)} parses", False, e)
    app, ixv = files.get("app.yaml", {}), files.get("ix_values.yaml", {})
    for k in ("name", "title", "train", "version", "app_version", "lib_version", "description", "home", "icon",
              "categories", "maintainers", "run_as_context", "sources", "annotations"):
        check(f"truenas: app.yaml has {k}", k in app)
    check("truenas: app.yaml's name is sanguity", app.get("name") == "sanguity")
    image_ok("truenas", f"{ixv['images']['image']['repository']}:{ixv['images']['image']['tag']}")
    check("truenas: the image tag is app_version", str(ixv["images"]["image"]["tag"]).split("@")[0] == str(app.get("app_version")))
    qvars = {q["variable"] for q in files["questions.yaml"]["questions"]}
    for t in os.listdir(os.path.join(app_dir, "templates", "test_values")):
        tv = files[os.path.join("templates", "test_values", t)]
        extra = set(tv) - qvars - {"ix_volumes"}
        check(f"truenas: {t} sets only what questions.yaml asks", not extra, sorted(extra))
    storage = next(q for q in files["questions.yaml"]["questions"] if q["variable"] == "storage")
    have = {a["variable"] for a in storage["schema"]["attrs"]}
    template = open(os.path.join(app_dir, "templates", "docker-compose.yaml"), encoding="utf-8").read()
    tvs = {t: files[os.path.join("templates", "test_values", t)]
           for t in sorted(os.listdir(os.path.join(app_dir, "templates", "test_values")))}
    truenas_conventions(app, files.get("item.yaml", {}), files["questions.yaml"], template, tvs)
    need = set(re.findall(r"values\.storage\.(\w+)", template))
    check("truenas: questions.yaml asks for every storage the template mounts", need <= have, sorted(need - have))
    # owner OK 2026-12-18 (#1758 Q4): the legacy fields' allowance and its two checks (passed only when filled in; say
    # so, empty by default) went with the questions: truenas_conventions checks there's no legacy question
    given = sorted(set(re.findall(r'add_env\("(\w+)"', template)) - TEMPLATE_ENV)   # (#1158) the container's own only
    check("truenas: the template passes only the container's own variables (#1158)", not given, given)
    sanguity = next(q for q in files["questions.yaml"]["questions"] if q["variable"] == "sanguity")
    defaults = {a["variable"]: a["schema"].get("default") for a in sanguity["schema"]["attrs"]}
    net = next(q for q in files["questions.yaml"]["questions"] if q["variable"] == "network")
    https = next((a for a in net["schema"]["attrs"] if a["variable"] == "https_port"), None)
    hd = {a["variable"]: a["schema"].get("default") for a in https["schema"]["attrs"]} if https else {}
    # owner OK 2026-12-18 (#1758 Q4): was also port_number 8443; the default is the catalog's now (truenas_conventions)
    check("truenas: a built-in HTTPS port field, not published by default (#1159)", hd.get("bind_mode") == "", hd)
    tpl = open(os.path.join(app_dir, "templates", "docker-compose.yaml"), encoding="utf-8").read()
    check("truenas: the app publishes 8443 from that field", 'app.add_port(values.network.https_port, {"container_port": 8443})' in tpl)
    sharing = next((a for a in net["schema"]["attrs"] if a["variable"] == "sharing_port"), None)
    sd = {a["variable"]: a["schema"].get("default") for a in sharing["schema"]["attrs"]} if sharing else {}
    check("truenas: a sharing port field, not published by default (#1339)", sd.get("bind_mode") == "", sd)
    check("truenas: the app publishes 8444 from that field (#1339)", 'app.add_port(values.network.sharing_port, {"container_port": 8444})' in tpl)
    check("truenas: Additional Environment Variables is empty by default", defaults.get("additional_envs") == [],
          defaults.get("additional_envs"))
    if not lib_dir:
        return
    # owner OK 2026-12-18 (#1758 Q4): no fallback to rendering with lib_dir itself; it is library/, with lib_version in it
    lib = truenas_library(app, lib_dir)
    if not lib:
        return
    for t in sorted(os.listdir(os.path.join(app_dir, "templates", "test_values"))):
        try:
            rendered = render_truenas(app_dir, lib, os.path.join(app_dir, "templates", "test_values", t))
        except Exception as e:   # report it with the rest instead of a traceback
            check(f"truenas: renders with {t} (library {app['lib_version']})", False, f"{type(e).__name__}: {e}")
            continue
        check(f"truenas: renders with {t} (library {app['lib_version']})", True)
        perms = rendered["services"].pop("permissions", None)
        check("truenas: a permissions container hands the folders to the run-as user first", perms is not None)
        for name, svc in rendered["services"].items():
            image_ok(f"truenas: {name}", svc["image"])
            check(f"truenas: {name} runs as the run-as user", svc.get("user") == "568:568", svc.get("user"))
            if name != "setup":   # (ix_values.yaml's setup_container_name; it runs once)
                check(f"truenas ({t}): {name} restarts unless stopped (#1121)", svc.get("restart") == "unless-stopped", svc.get("restart"))
        compare(f"truenas ({t})", want, shape(rendered), TRUENAS_SAME)
        hardened(f"truenas ({t})", rendered["services"])
        given = {n: {v["target"]: v.get("source") for v in rendered["services"][n].get("volumes", [])} for n in ("app", "web")}
        check(f"truenas ({t}): web mounts nothing but the folder the app writes for it (#1548)",
              set(given["web"]) == {WEB_DIR} and given["web"][WEB_DIR] == given["app"].get(WEB_DIR), given["web"])
        tv = load_yaml(os.path.join(app_dir, "templates", "test_values", t))
        app_env = env_of(rendered["services"]["app"])
        container_only(f"truenas ({t})", rendered["services"], None)
        truenas_rendered(f"truenas ({t})", rendered)
        ports = {p["published"] for s in rendered["services"].values() for p in s.get("ports", [])}
        want_ports = {tv["network"][k]["port_number"] for k in ("web_port", "receiver_port", "https_port", "sharing_port")
                      if tv["network"].get(k, {}).get("bind_mode", "published") == "published"}
        check(f"truenas ({t}): published on its web, receiver, HTTPS and sharing ports as configured", ports == want_ports, (ports, want_ports))
        rx = {p["published"] for p in rendered["services"]["receiver"].get("ports", [])}
        check(f"truenas ({t}): the app gets the receiver's published port, for the phone upload address (#1007)",
              {int(app_env.get("RECEIVER_PORT", 0))} == rx, (app_env.get("RECEIVER_PORT"), rx))


# ---------------------------------------------------------------- Unraid

# (#1759) the template's own address in the repository Community Applications reads, which release.yml fills
UNRAID_TEMPLATE = "https://raw.githubusercontent.com/sanguity/unraid-templates/main/templates/sanguity.xml"


def unraid_plain(root):
    """(#1757) Overview and Requires are plain text: in CA's policy anything like an HTML tag breaks them (deploy/
    stores.py writes both from deploy/store.yaml, which refuses < and > too)."""
    for k in ("Overview", "Requires"):
        text = root.findtext(k) or ""
        check(f"unraid: {k} is plain text, no < or > (CA's policy; #1757)", not re.search(r"[<>]", text), text[:80])


def unraid_ports(configs):
    """(#2019) The template's Port fields: the web app's and the receiver's only. Unraid passes Docker every Port field, and
    one left empty is published on a port Docker picks, so built-in HTTPS and the sharing port have none."""
    ports = {c.get("Target"): c.get("Default") for c in configs if c.get("Type") == "Port"}
    check("unraid: publishes the web app on 8730 and the receiver on 8731, and no other port, not even an empty field (#2019)",
          ports == {"8080": "8730", "8081": "8731"}, ports)
    return ports


def unraid(want):
    path = os.path.join(HERE, "unraid", "sanguity.xml")
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        check("unraid: sanguity.xml parses", False, e)
        return
    check("unraid: sanguity.xml parses", True)
    check("unraid: a version 2 Container template", root.tag == "Container" and root.get("version") == "2")
    for k in ("Name", "Repository", "Registry", "Network", "Support", "Project", "Overview", "Category", "WebUI",
              "TemplateURL", "Icon"):
        check(f"unraid: has {k}", (root.findtext(k) or "").strip() != "")
    check("unraid: TemplateURL is the file in sanguity/unraid-templates (#1759)", root.findtext("TemplateURL") == UNRAID_TEMPLATE, root.findtext("TemplateURL"))
    image_ok("unraid", root.findtext("Repository"))
    unraid_plain(root)
    check("unraid: runs the image's default command (the all-in-one container)", not (root.findtext("PostArgs") or "").strip())
    configs = root.findall("Config")
    for c in configs:
        check(f"unraid: Config {c.get('Name')} has a Type, Target and Default",
              c.get("Type") in ("Port", "Path", "Variable", "Label", "Device") and c.get("Target") is not None and c.get("Default") is not None)
        check(f"unraid: Config {c.get('Name')}'s value is its default", (c.text or "") == c.get("Default"), c.text)
    paths = {c.get("Target"): c.get("Mode") for c in configs if c.get("Type") == "Path"}
    # every folder the services mount; a folder inside another (the app's /watch/keys) is covered by it
    mounts = {}
    for s in want.values():
        for t, ro in s["mounts"].items():
            if t != "/tmp":
                mounts[t] = mounts.get(t, True) and ro
    needed = {t: ro for t, ro in mounts.items() if not any(t.startswith(o + "/") for o in mounts)}
    check("unraid: mounts every folder the services do", set(paths) == set(needed),
          f"missing {sorted(set(needed) - set(paths))}, extra {sorted(set(paths) - set(needed))}")
    for t, ro in needed.items():
        if t in paths:
            check(f"unraid: {t} is {'read-only' if ro else 'writable'}", (paths[t] == "ro") == ro, paths[t])
    ports = unraid_ports(configs)
    requires = root.findtext("Requires") or ""
    check("unraid: Requires says how to publish built-in HTTPS (8443) and the sharing port (8444) (#2019)", "8443" in requires and "8444" in requires)
    rp = next((c for c in configs if c.get("Type") == "Variable" and c.get("Target") == "RECEIVER_PORT"), None)
    check("unraid: the app gets the receiver's published port, the same default, for the phone upload address (#1007)",
          rp is not None and rp.get("Default") == ports.get("8081") and rp.get("Required") == "true", rp is not None and rp.attrib)
    variables = {c.get("Target") for c in configs if c.get("Type") == "Variable"}
    check("unraid: sets PUID, PGID and TZ", {"PUID", "PGID", "TZ"} <= variables, sorted(variables))
    check("unraid: sets only the container's own variables, and the legacy fields (#1158)", variables <= TEMPLATE_ENV | LEGACY,
          sorted(variables - TEMPLATE_ENV - LEGACY))
    filled = sorted(c.get("Target") for c in configs if c.get("Type") == "Variable" and c.get("Target") in LEGACY
                    and (c.get("Default") or (c.text or "") or "Legacy:" not in (c.get("Description") or "")))
    check("unraid: the legacy fields are empty and say they're legacy (#1158)", not filled, filled)
    key = next((c for c in configs if c.get("Target") == "/run/secrets/sanguity"), None)
    data = next((c for c in configs if c.get("Target") == "/data"), None)
    if key is not None and data is not None:
        k, d = key.get("Default").rstrip("/"), data.get("Default").rstrip("/")
        check("unraid: the key folder isn't inside the data folder (or the reverse)",
              not (k + "/").startswith(d + "/") and not (d + "/").startswith(k + "/"), (k, d))
    check("unraid: WebUI opens the web port", "[PORT:8080]" in (root.findtext("WebUI") or ""))


# ---------------------------------------------------------------- CasaOS

CASAOS_CATEGORIES = {"Media", "Productivity", "Home", "Networking", "AI", "Finance", "Social", "Developer", "Others"}


def casaos_described(name, svc):
    """(#1757) A service's own x-casaos describes every variable, port and folder it has, once each, in en_US
    (deploy/stores.py writes them from deploy/store.yaml): the AppStore's docs call these legacy and its v2 build
    drops them, but most of its apps carry them and its v1 zip still shows them (app stores design §2)."""
    x = svc.get("x-casaos")
    has = {"envs": sorted(env_of(svc)), "ports": sorted(str(p) for p in container_ports(svc)),
           "volumes": sorted(target(v) for v in svc.get("volumes", []))}
    ok = isinstance(x, dict) and set(x) <= set(has) and all(isinstance(x.get(k) or [], list) for k in has)
    said = {k: sorted(str(e.get("container")) if isinstance(e, dict) else "" for e in (x.get(k) or [])) for k in has} if ok else x
    check(f"casaos: {name}'s x-casaos describes each variable, port and folder it has, once (#1757)", ok and said == has, said)
    check(f"casaos: {name}'s x-casaos has en_US words for each (#1757)",
          ok and all(isinstance(e, dict) and isinstance(e.get("description"), dict) and str(e["description"].get("en_US") or "").strip()
                     for k in has for e in (x.get(k) or [])))


def casaos_service(name, svc):
    image_ok(f"casaos: {name}", svc.get("image"))
    casaos_described(name, svc)
    check(f"casaos: {name}'s command has no $ (ZimaOS reads the file twice, so it would arrive empty; #1757)",
          "$" not in json.dumps(svc.get("command")), svc.get("command"))
    check(f"casaos: {name} runs as PUID:PGID", svc.get("user") in ("$PUID:$PGID", "0:0"), svc.get("user"))
    check(f"casaos: {name} has a fixed container name", bool(svc.get("container_name")))


def casaos(want):
    app_dir = os.path.join(HERE, "casaos", "Sanguity")
    path = os.path.join(app_dir, "docker-compose.yml")
    try:
        compose = load_yaml(path)
    except yaml.YAMLError as e:
        check("casaos: docker-compose.yml parses", False, e)
        return
    check("casaos: docker-compose.yml parses", True)
    x = compose.get("x-casaos", {})
    check("casaos: the top-level name is lowercase letters, digits, _ or -",
          re.fullmatch(r"[a-z0-9_-]+", str(compose.get("name", ""))) is not None, compose.get("name"))
    for k in ("id", "main", "index", "port_map", "icon", "title", "tagline", "description", "author", "developer",
              "category", "architectures", "version"):
        check(f"casaos: x-casaos has {k}", k in x)
    check("casaos: id is reverse-domain", re.fullmatch(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)+", str(x.get("id", ""))) is not None)
    check("casaos: main is the web service", x.get("main") == "web")
    check("casaos: port_map is a string, the web port", x.get("port_map") == "8730", repr(x.get("port_map")))
    check("casaos: title, tagline and description have en_US",
          all(isinstance(x.get(k), dict) and x[k].get("en_US") for k in ("title", "tagline", "description")))
    check("casaos: a store category", x.get("category") in CASAOS_CATEGORIES, x.get("category"))
    check("casaos: the image's architectures", set(x.get("architectures", [])) == {"amd64", "arm64", "arm"})
    for name, svc in compose["services"].items():
        casaos_service(name, svc)
    compare("casaos", want, shape(compose))
    ports = {str(p["published"]) if isinstance(p, dict) else str(p).split(":")[0]
             for s in compose["services"].values() for p in s.get("ports", [])}
    check("casaos: published on 8730 and 8731", ports == {"8730", "8731"}, ports)
    rx = {str(p["published"]) if isinstance(p, dict) else str(p).split(":")[0] for p in compose["services"]["receiver"].get("ports", [])}
    got = str(env_of(compose["services"]["app"]).get("RECEIVER_PORT"))
    check("casaos: the app gets the receiver's published port, for the phone upload address (#1007)", {got} == rx, (got, rx))
    check("casaos: the receiver keeps the containers' clock", env_of(compose["services"]["receiver"]).get("TZ") == "$TZ")
    container_only("casaos", compose["services"])
    vols = {target(v): source(v) for s in compose["services"].values() for v in s.get("volumes", [])}
    key, data = vols.get("/run/secrets/sanguity", ""), vols.get("/data", "")
    check("casaos: the key folder isn't inside the data folder", key and data and not key.startswith(data + "/"), (key, data))


# ---------------------------------------------------------------- the deployment's kind (#1004)

def _kinds():
    """The kinds Settings → Install → About names: the keys of server/general.py's KINDS (read as text: it imports the
    server's encryption, which this check doesn't need)."""
    with open(os.path.join(ROOT, "server", "general.py"), encoding="utf-8") as f:
        text = f.read()
    return set(re.findall(r'^    "(\w+)": \{"name"', text, re.M))


def deployments():
    """Each way to deploy sets SANGUITY_DEPLOYMENT for the app, a kind Install → About names (#1004); the released
    image also sets SANGUITY_IMAGE_VERSION, its version (#1158: never SANGUITY_VERSION, which .env sets to pick the tag)."""
    kinds = _kinds()
    for name, kind in (("compose.yaml", "compose"), ("compose.release.yaml", "release"),
                       (os.path.join("deploy", "casaos", "Sanguity", "docker-compose.yml"), "casaos")):
        got = env_of(load_yaml(os.path.join(ROOT, name))["services"]["app"]).get("SANGUITY_DEPLOYMENT")
        check(f"{name}: the app is told it's deployed as {kind}, a kind About names", got == kind and kind in kinds, got)
    template = open(os.path.join(HERE, "truenas", "sanguity", "templates", "docker-compose.yaml"), encoding="utf-8").read()
    check("truenas: the app is told it's deployed as truenas, a kind About names",
          'app.environment.add_env("SANGUITY_DEPLOYMENT", "truenas")' in template and "truenas" in kinds)
    root = ET.parse(os.path.join(HERE, "unraid", "sanguity.xml")).getroot()
    c = next((c for c in root.findall("Config") if c.get("Target") == "SANGUITY_DEPLOYMENT"), None)
    check("unraid: the app is told it's deployed as unraid, a kind About names",
          c is not None and c.get("Type") == "Variable" and c.get("Default") == (c.text or "") == "unraid" and "unraid" in kinds,
          c is not None and c.attrib)
    aio = open(os.path.join(ROOT, "docker", "allinone.py"), encoding="utf-8").read()
    check("the all-in-one container tells the app it's deployed as allinone, unless its template says (Unraid), a kind About names",
          '{"SANGUITY_DEPLOYMENT": "allinone", **base' in aio and "allinone" in kinds)
    docker = open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8").read()
    check("the released image sets SANGUITY_IMAGE_VERSION, the version About shows (#1158)", "SANGUITY_IMAGE_VERSION=${VERSION}" in docker)


# ---------------------------------------------------------------- restart policies (#1121)

def restart_policies():
    """Restart now (Settings → Install, #1173) stops the app, and the receiver stops itself when its settings
    change: Docker's restart policy, unless-stopped, starts each again, in every template. setup runs once ("no", or
    TrueNAS's on-failure)."""
    for name in ("compose.yaml", "compose.release.yaml", os.path.join("deploy", "casaos", "Sanguity", "docker-compose.yml")):
        services = load_yaml(os.path.join(ROOT, name))["services"]
        for svc in ("app", "web", "receiver"):
            check(f"{name}: {svc} restarts unless stopped (#1121)", services[svc].get("restart") == "unless-stopped",
                  services[svc].get("restart"))
    template = open(os.path.join(HERE, "truenas", "sanguity", "templates", "docker-compose.yaml"), encoding="utf-8").read()
    policies = re.findall(r"{%\s*do\s+(\w+)\.restart\.set_policy\(\"([\w-]+)\"", template)
    # (the app library's containers restart unless stopped unless set otherwise; setup's on-failure is setup_as_helper's, #1758)
    check("truenas: only setup has a restart policy of its own; the rest restart unless stopped (#1121)",
          all(c == "setup" or p == "unless-stopped" for c, p in policies), policies)
    root = ET.parse(os.path.join(HERE, "unraid", "sanguity.xml")).getroot()
    check("unraid: the container restarts unless stopped (ExtraParams --restart unless-stopped, #1121)",
          re.search(r"--restart[ =]unless-stopped\b", root.findtext("ExtraParams") or "") is not None, root.findtext("ExtraParams"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--truenas-lib")
    ap.add_argument("--version")
    a = ap.parse_args()
    try:
        version = a.version or changelog_version()
        check("the version being released is known (--version, or a release in CHANGELOG.md)", bool(version))
        versions_ok(version)
        update_policy(version, bool(a.version))
        check("every setting the page owns is one of the server's settings (server/config.py's VARS)",
              bool(PAGE_OWNED) and PAGE_OWNED <= SETTINGS, sorted(PAGE_OWNED - SETTINGS))
        check("no container's own variable is a page setting or a managed one (#1158)",
              not set(CONFIG.CONTAINER) & (RESTART | MANAGED | PAGE_OWNED), sorted(set(CONFIG.CONTAINER) & (RESTART | MANAGED | PAGE_OWNED)))
        for name in ("compose.yaml", "compose.release.yaml"):
            compose_settings(name)
        compose_variables()
        checkout_app_files()
        compose_run_commands()
        env_example()
        image_and_allinone()
        web_and_https()
        sharing_port()
        hardening()
        _, want = release_shape()
        updater_service()
        truenas(want, a.truenas_lib)
        unraid(want)
        casaos(want)
        deployments()
        restart_policies()
    except Exception as e:   # report what was caught so far instead of a bare traceback
        failed.append(f"stopped: {type(e).__name__}: {e}")
    for x in passed:
        print("ok    ", x)
    for x in failed:
        print("FAIL  ", x)
    print(f"\n{len(passed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
