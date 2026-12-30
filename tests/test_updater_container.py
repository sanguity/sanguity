"""(#1598) The updater's image and the release files it reads: the app image's own compose file (its version written in,
as the release's asset has it) and docker/update.json, the release's one-click policy. Stdlib only. The updater itself
(slice 3), against a fake docker on PATH (design §7)."""
import ast, contextlib, importlib.util, io, json, os, re, shutil, signal, stat, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def load():
    spec = importlib.util.spec_from_file_location("sanguity_updater", os.path.join(ROOT, "docker", "updater.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


class AppImage(unittest.TestCase):
    def release_stage(self):
        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            return f.read().split("AS release", 1)[1].split("\nFROM ", 1)[0]

    def test_the_release_stage_copies_both(self):
        s = self.release_stage()
        self.assertRegex(s, r"(?m)^COPY .*\bdocker/update\.json\b.* /app/docker/$")
        self.assertRegex(s, r"(?m)^COPY compose\.release\.yaml /app/compose\.release\.yaml$")
        self.assertIn('sed -i "s/\\${SANGUITY_VERSION:-latest}/\\${SANGUITY_VERSION:-${VERSION}}/" /app/compose.release.yaml', s)
        self.assertIn('grep -qF "\\${SANGUITY_VERSION:-${VERSION}}" /app/compose.release.yaml', s)

    def test_the_image_carries_the_licences(self):
        s = self.release_stage()
        self.assertRegex(s, r"(?m)^COPY LICENSE LICENSE-EXCEPTION\.md docker/licenses/ /app/licenses/$")
        with open(os.path.join(ROOT, "docker", "licenses", "tesseract-LICENSE.txt"), encoding="utf-8") as f:
            self.assertIn("Apache License", f.read())
        with open(os.path.join(ROOT, "docker", "licenses", "leptonica-LICENSE.txt"), encoding="utf-8") as f:
            text = f.read()
        for words in ("Leptonica.  All rights reserved.", "Redistributions in binary form must reproduce the above", 'PROVIDED BY THE COPYRIGHT HOLDERS'):
            self.assertIn(words, text)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            part = f.read().split("\n## License\n", 1)[1]
        for name in ("Tesseract", "Leptonica", "tessdata_fast", "SecLists"):
            self.assertIn(name, part)

    def test_the_asset_sed_is_the_same(self):
        with open(os.path.join(ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
            self.assertIn('sed "s/\\${SANGUITY_VERSION:-latest}/\\${SANGUITY_VERSION:-$VERSION}/" compose.release.yaml', f.read())

    def test_no_server_code_names_them(self):   # deploy/check.py checkout_app_files would then need compose.yaml mounts
        for folder, _, names in os.walk(os.path.join(ROOT, "server")):
            for n in names:
                if n.endswith(".py"):
                    with open(os.path.join(folder, n), encoding="utf-8") as f:
                        text = f.read()
                    self.assertNotIn('"update.json"', text, n)
                    self.assertNotIn('"compose.release.yaml"', text, n)


class Stub(unittest.TestCase):
    def test_version(self):
        u = load()
        # weakened: the image's version, set as its ENV would
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": "9.9.1"}), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(u.main(["version"]), 0)
        self.assertEqual(out.getvalue(), "9.9.1\n")
        # weakened: an image built without one
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": ""}):
            self.assertEqual(u.main(["version"]), 1)

    def test_tools_with_a_fake_docker(self):
        u, d = load(), tempfile.mkdtemp(prefix="sanguity-fake-docker-")
        self.addCleanup(shutil.rmtree, d, True)
        log, fail = os.path.join(d, "argv"), os.path.join(d, "fail")
        # (updater 3) the command it fails is in a file of its own: docker's commands get none of the updater's environment
        with open(os.path.join(d, "docker"), "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\n[ "$(cat {fail})" != "$1" ]\n')
        os.chmod(os.path.join(d, "docker"), 0o755)
        put(fail, "")
        # weakened: a fake docker first on PATH
        with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + os.environ["PATH"]}):
            self.assertEqual(u.tools(), [])
        with open(log) as f:
            self.assertEqual(f.read().splitlines(), ["--version", "compose version"])
        put(fail, "compose")
        # weakened: the same fake, failing its compose
        with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + "/bin:/usr/bin"}):
            self.assertEqual(u.tools(), ["docker compose version failed."])
        # weakened: no docker installed
        with mock.patch.object(u.shutil, "which", return_value=None):
            self.assertIn("isn't installed", u.tools()[0])

    def test_anything_else_is_usage(self):
        u = load()
        for argv in ([], ["update"], ["version", "x"], ["run", "x"], ["run", RUN], ["run", RUN, "--updater", "x"], ["check"],
                     ["watch", "x"], ["run", RUN, "--updater", CID, "--again"], ["run", RUN, "--updater", CID, "--recover", "x"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(u.main(argv), 2, argv)

    def test_stdlib_only_and_no_network(self):
        with open(os.path.join(ROOT, "docker", "updater.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | \
                {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        # owner OK 2026-12-18 (updater 3): the stub became the updater (JSON files, stat checks, a tar from docker cp,
        # the ticker thread, SIGTERM); the forbidden set below is unchanged
        self.assertLessEqual(names, {"contextlib", "errno", "io", "json", "os", "re", "secrets", "shutil", "signal", "stat",
                                     "subprocess", "sys", "tarfile", "threading", "time"})
        self.assertFalse(names & {"socket", "http", "urllib", "asyncio", "ssl"})


class UpdaterImage(unittest.TestCase):
    def text(self):
        with open(os.path.join(ROOT, "docker", "updater.Dockerfile"), encoding="utf-8") as f:
            return f.read()

    def test_the_image(self):
        t = self.text()
        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            app_base = re.search(r"(?m)^FROM (python:\S+) AS app$", f.read()).group(1)
        self.assertEqual(re.findall(r"(?m)^FROM (\S+)", t), [app_base], "the app's Python base, one stage")
        self.assertEqual(re.findall(r"(?m)^RUN (.+)$", t), ["apk add --no-cache docker-cli docker-cli-compose"])
        self.assertEqual(re.findall(r"(?m)^COPY (.+)$", t), ["--chmod=0644 docker/updater.py /app/updater.py"])
        self.assertRegex(t, r"(?m)^USER 65534:65534$")
        self.assertRegex(t, r"(?m)^WORKDIR /app\n(?:#.*\n)*COPY ", "/app made before COPY --chmod, or it is 0644 and unreadable")
        self.assertIn('org.opencontainers.image.version="${VERSION}"', t)
        self.assertIn("SANGUITY_IMAGE_VERSION=${VERSION}", t)
        self.assertRegex(t, r'(?m)^CMD \["python3", "-I", "/app/updater.py"\]$')
        self.assertNotRegex(t, r"(?m)^(EXPOSE|HEALTHCHECK|VOLUME)\b")


# ---------------------------------------------------------------- the updater itself (slice 3), against a fake docker

RUN = "0f0e0d0c-0b0a-4908-8706-050403020100"
SECRET = "NOTIFY_TOKEN=fictional-secret-1598"
A, U = "sha256:" + "a" * 64, "sha256:" + "b" * 64


def put(path, text, mode=0o600):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, mode)


INSTALLS = "/var/tmp"   # where a Site's folder is made: outside the paths the runner's image uses (RESERVED, /tmp among them)


def temp(test, mode=0o700, base=None):
    d = tempfile.mkdtemp(prefix="sanguity-updater-", dir=base)
    test.addCleanup(shutil.rmtree, d, True)
    os.chmod(d, mode)
    return d


def ids():
    return {"PUID": str(os.getuid()), "PGID": str(os.getgid())}


def box(test, u, env=None):
    """A mailbox folder as setup makes it (this user's, chmod 700), the module pointed at it, PUID and PGID this
    process's (or env's). Returns its path."""
    d = temp(test)
    for patch in (mock.patch.object(u, "MAILBOX", d),   # weakened: the mailbox at a temp folder, not /mailbox
                  mock.patch.dict(os.environ, {**ids(), **(env or {})})):   # weakened: PUID and PGID as compose sets them
        patch.start()
        test.addCleanup(patch.stop)
    return d


def request(**over):
    return {"protocol": 1, "id": RUN, "to": "9.0.1", "digest": A, "updater_digest": U, "at": 1_800_000_000, **over}


def said(fn, *a, **kw):
    """(what fn returned or raised, what it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            got = fn(*a, **kw)
        except Exception as e:   # weakened: returned for the test to assert on
            got = e
    return got, out.getvalue()


def protocol_of(path):
    """A module's top-level names (its assignments, a tuple of names to a tuple of values too), as ast nodes."""
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    out = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = node.value
                elif isinstance(t, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    out.update({a.id: b for a, b in zip(t.elts, node.value.elts)})
    return out


def number(node):
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        return number(node.left) * number(node.right)
    return ast.literal_eval(node)


def shapes(names):
    """SHAPES as {file: {key: (required, its test's source)}}, following a name (_HANDED) to its dict."""
    out = {}
    for k, v in zip(names["SHAPES"].keys, names["SHAPES"].values):
        v = names[v.id] if isinstance(v, ast.Name) else v
        out[names[k.id].value] = {kk.value: (vv.elts[0].value, ast.unparse(vv.elts[1])) for kk, vv in zip(v.keys, v.values)}
    return out


FAKE = """#!{python} -I
import fnmatch, io, json, os, sys, tarfile, time
HERE = {here!r}
argv = sys.argv[1:]
with open(os.path.join(HERE, "argv.jsonl"), "a", encoding="utf-8") as f:
    f.write(json.dumps(argv) + "\\n")
try:
    with open(os.path.join(HERE, "rules.json"), encoding="utf-8") as f:
        rules = json.load(f)
except FileNotFoundError:
    rules = []
rule = next((r for r in rules if fnmatch.fnmatchcase(" ".join(argv), r["pattern"])), None)
if rule is None:
    sys.exit(0)
if rule["after"]:
    with open(os.path.join(HERE, "rules.json.tmp"), "w", encoding="utf-8") as f:
        json.dump(rule["after"] + rules, f)
    os.replace(os.path.join(HERE, "rules.json.tmp"), os.path.join(HERE, "rules.json"))
for path, text in (rule["side"] or {{}}).items():
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)
if rule["envfile"]:
    with open("/proc/self/environ", "rb") as f:   # (as exec gave it: Python may add its own LC_CTYPE to os.environ)
        env = dict(x.split("=", 1) for x in f.read().decode().split("\\0") if x)
    with open(rule["envfile"], "w", encoding="utf-8") as f:
        json.dump(env, f)
time.sleep(rule["sleep"])
if rule["tar"] is not None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        for name, body in rule["tar"].items():
            info = tarfile.TarInfo(name)
            if isinstance(body, dict):
                info.type, info.linkname = tarfile.SYMTYPE, body["link"]
                t.addfile(info)
            else:
                data = body.encode()
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
    sys.stdout.buffer.write(buf.getvalue())
else:
    sys.stdout.write(rule["out"])
    sys.stderr.write(rule["out"])
sys.stdout.flush()
sys.exit(rule["code"])
"""
CALLS = []   # every argv a strict Fake saw, in every scenario of this file (Commands.test_every_command_is_on_the_list)
WRITTEN = []   # every status.json a run test wrote (Logs.test_every_status_message_is_clean)


class Fake:
    """(Design §7) A fake docker first on PATH: each call's argv appended as a JSON line to argv.jsonl; answered by the
    first rule (the latest added) whose pattern matches " ".join(argv) (fnmatch): it writes its side files and, with
    envfile, the environment it was given; sleeps; then writes out (text, on stdout and stderr) or tar ({member: text},
    or {member: {"link": target}}, as `docker cp SRC -` writes a tar) and exits code. With no rule: exit 0, no output.
    after: rules added (first) once this one has answered. Its rules and log are files beside it, never its
    environment: docker's commands get only a minimal one (R8). strict: every argv it saw is one ALLOWED (checked at
    the test's end)."""

    def __init__(self, test, strict=True):
        self.dir = temp(test, 0o755)
        path = os.path.join(self.dir, "docker")
        with open(path, "w", encoding="utf-8") as f:
            f.write(FAKE.format(python=sys.executable, here=self.dir))
        os.chmod(path, 0o755)
        patch = mock.patch.dict(os.environ, {"PATH": self.dir + os.pathsep + os.environ.get("PATH", "")})   # weakened: a fake docker first on PATH
        patch.start()
        test.addCleanup(patch.stop)
        if strict:
            test.addCleanup(self.only_allowed, test)

    def rules(self):
        try:
            with open(os.path.join(self.dir, "rules.json"), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return []

    def on(self, pattern, out="", code=0, tar=None, sleep=0, side=None, envfile=None, after=None):
        rule = {"pattern": pattern, "out": out, "code": code, "tar": tar, "sleep": sleep, "side": side,
                "envfile": envfile, "after": after or []}
        rules = [rule, *self.rules()]
        with open(os.path.join(self.dir, "rules.json.new"), "w", encoding="utf-8") as f:
            json.dump(rules, f)
        os.replace(os.path.join(self.dir, "rules.json.new"), os.path.join(self.dir, "rules.json"))
        return self

    def calls(self):
        try:
            with open(os.path.join(self.dir, "argv.jsonl"), encoding="utf-8") as f:
                return [json.loads(l) for l in f]
        except FileNotFoundError:
            return []

    def only_allowed(self, test):
        got = self.calls()
        CALLS.extend(got)
        test.assertEqual([a for a in got if not allowed(a)], [], "a docker command not on the list")


def allowed(argv):
    return any(r.fullmatch("\x1f".join(argv)) for r in ALLOWED)


def seq(*parts):
    """A regex for an argv, each part a regex for one of its words (or for several, joined by seq itself)."""
    return "\x1f".join(parts)


def w(*words):
    return seq(*map(re.escape, words))


_u = load()   # (its formats, for the list)
HEX, CIDX, SHA = "[0-9a-f]{64}", "(?:[0-9a-f]{12}|[0-9a-f]{64})", "sha256:[0-9a-f]{64}"
REPO, VER = "[a-z0-9][a-z0-9./:_-]*", "[0-9]+\\.[0-9]+\\.[0-9]+"
ABS = "/[^\x1f:,]*"
ALLOWED = [re.compile(r) for r in (
    w("--version"), w("compose", "version"),
    seq(w("inspect", "--type", "container", "--format", _u.SELF_FORMAT), CIDX),
    seq(w("ps", "--no-trunc", "--filter"), "label=com\\.docker\\.compose\\.project=[a-z0-9][a-z0-9_-]*",
        w("--filter", "label=com.docker.compose.service=app", "--filter", "status=running", "--format", "{{.ID}}")),
    seq(w("inspect", "--type", "container", "--format", _u.APP_FORMAT), HEX),
    seq(w("image", "inspect", "--format", _u.IMAGE_FORMAT), SHA),
    seq(w("run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
          "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true", "--label",
          "org.sanguity.updater.check=1", "-v"), ABS + ":" + ABS, SHA,
        w("python3", "-I", "/app/updater.py", "check", "--dir"), ABS, w("--env"), ABS, w("--file"), ABS + "(?:\x1f" + ABS + ")*"),
    seq(w("ps", "-q", "--no-trunc", "--filter"), "label=org\\.sanguity\\.updater\\.run(?:=[0-9a-f-]{36})?",
        w("--filter", "status=running")),
    seq(w("run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
          "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true", "--label"),
        "org\\.sanguity\\.updater\\.run=(?P<run>[0-9a-f-]{36})", w("--name"), "sanguity-updater-run-[0-9a-f]{8}",
        w("-e"), "PUID=[0-9]+", w("-e"), "PGID=[0-9]+", w("-e"), "SANGUITY_IMAGE=[a-z0-9][a-z0-9./:_-]*",
        w("-v"), ABS + re.escape(":/var/run/docker.sock"), w("-v"), ABS + re.escape(":/mailbox"), w("-v"), ABS + ":" + ABS,
        SHA, w("python3", "-I", "/app/updater.py", "run"), "(?P=run)", w("--updater"), HEX),
    seq(w("run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
          "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true", "--label"),
        "org\\.sanguity\\.updater\\.run=(?P<run>[0-9a-f-]{36})", w("--name"), "sanguity-updater-recover-[0-9a-f]{8}-[0-9]+",
        w("-e"), "PUID=[0-9]+", w("-e"), "PGID=[0-9]+", w("-e"), "SANGUITY_IMAGE=[a-z0-9][a-z0-9./:_-]*",
        w("-v"), ABS + re.escape(":/var/run/docker.sock"), w("-v"), ABS + re.escape(":/mailbox"), w("-v"), ABS + ":" + ABS,
        SHA, w("python3", "-I", "/app/updater.py", "run"), "(?P=run)", w("--updater"), HEX, w("--recover")),
    seq(w("pull"), REPO + "@" + SHA),
    seq(w("tag"), REPO + "@" + SHA, REPO + ":" + VER),
    seq(w("image", "inspect", "--format", _u.IMAGE_FORMAT), REPO + ":" + VER),
    seq(w("create", "--network", "none", "--label"), "org\\.sanguity\\.updater\\.run=[0-9a-f-]{36}", SHA),
    seq(w("cp"), HEX + ":/app/(?:docker/update\\.json|compose\\.release\\.yaml)", w("-")),
    seq(w("rm", "-f", "-v"), HEX),
    seq(w("compose", "-p"), "[a-z0-9][a-z0-9_-]*", w("--project-directory"), ABS, "-f\x1f" + ABS + "(?:\x1f-f\x1f" + ABS + ")*",
        w("--env-file"), ABS, "(?:config\x1f--(?:images|services)|stop(?:\x1f[a-zA-Z0-9][a-zA-Z0-9._-]*)+"
                              "|run\x1f--rm\x1f--no-deps\x1f-T\x1fapp\x1fpython\x1f-m\x1fserver\\.manage\x1frestore"
                              "\x1f--rollback\x1f/backups/sanguity-backup-[0-9]{8}-[0-9]{6}\\.tar\\.gz\x1f--yes"
                              "|up\x1f-d\x1f--wait\x1f--wait-timeout\x1f1200\x1f--pull\x1fnever\x1f--no-build(?:\x1f[a-zA-Z0-9][a-zA-Z0-9._-]*)+"
                              "|exec\x1f-T\x1fapp\x1fprintenv\x1fSANGUITY_IMAGE_VERSION"
                              "|up\x1f-d\x1f--no-deps\x1f--pull\x1fnever\x1f--no-build\x1fupdater)"),
    seq(w("image", "inspect", "--format", "{{.Id}}"), "[a-zA-Z0-9][a-zA-Z0-9._/:@-]*"),
    seq(w("logs", "--follow"), HEX),
    seq(w("ps", "-a", "-q", "--no-trunc", "--filter"), "label=com\\.docker\\.compose\\.project=[a-z0-9][a-z0-9_-]*",
        w("--filter", "label=com.docker.compose.service=app", "--filter", "label=com.docker.compose.oneoff=False")),
    seq(w("logs", "--tail", "20"), HEX),
    seq(w("ps", "-q", "--no-trunc", "--filter"), "label=com\\.docker\\.compose\\.project=[a-z0-9][a-z0-9_-]*", w("--filter"),
        "label=com\\.docker\\.compose\\.service=(?:app|web|receiver)", w("--filter", "status=running", "--filter", "health=healthy")),
    seq(w("ps", "--no-trunc", "--filter"), "label=com\\.docker\\.compose\\.project=[a-z0-9][a-z0-9_-]*",
        w("--filter", "label=com.docker.compose.oneoff=False", "--filter", "status=running",
          "--filter", "status=restarting", "--format",
          '{{.ID}} {{.Label "com.docker.compose.service"}}')),
    seq(w("stop"), HEX + "(?:\x1f" + HEX + ")*"),
)]


class Commands(unittest.TestCase):
    """(R7, R8) Every docker command: a list (no shell), a minimal environment, a time limit, its output never shown."""

    def setUp(self):
        self.u = load()

    def test_docker_runs_without_a_shell_in_a_minimal_env(self):
        u, f = self.u, Fake(self, strict=False)
        got = os.path.join(f.dir, "env.json")
        f.on("info", envfile=got)
        # weakened: the updater's own environment as compose gives it, to show none of it reaches docker
        with mock.patch.dict(os.environ, {"PUID": "1000", "PGID": "1000", "SANGUITY_IMAGE": "ghcr.io/x/y", "HOSTNAME": "c" * 12}):
            self.assertEqual(u.docker(["info"], 5), (0, b""))
            with open(got) as fh:
                env = json.load(fh)
            self.assertEqual(set(env), {"PATH", "HOME", "DOCKER_CONFIG"})
            self.assertEqual((env["HOME"], env["DOCKER_CONFIG"]), ("/tmp", "/tmp/.docker"))
            self.assertEqual(env["PATH"], os.environ["PATH"])
            u.docker(["info"], 5, extra={"SANGUITY_VERSION": "9.0.1"})
            with open(got) as fh:
                self.assertEqual(json.load(fh)["SANGUITY_VERSION"], "9.0.1")
            f.on("--version", envfile=got)
            self.assertEqual(u.tools(), [], "tools() too")
            with open(got) as fh:
                self.assertEqual(set(json.load(fh)), {"PATH", "HOME", "DOCKER_CONFIG"})
        self.assertEqual(f.calls(), [["info"], ["info"], ["--version"], ["compose", "version"]], "a list, as given")
        f.on("logs x", out="a line\n")   # (the fake writes it on stdout and on stderr)
        self.assertEqual(u.docker(["logs", "x"], 5), (0, b"a line\n"), "stderr dropped")
        self.assertEqual(u.docker(["logs", "x"], 5, err=True), (0, b"a line\na line\n"), "err: stderr merged")

    def test_a_command_past_its_time_is_stopped(self):
        u, f = self.u, Fake(self, strict=False)
        f.on("pull x", out="late", sleep=5)
        t = time.monotonic()
        self.assertEqual(u.docker(["pull", "x"], 0.5), (-1, b""))
        self.assertLess(time.monotonic() - t, 3)

    def test_output_is_never_printed(self):
        """What docker says, on stdout or stderr, is returned (stdout) or dropped (stderr): this process's own output,
        at the file level, never holds it."""
        f = Fake(self, strict=False)
        f.on("compose *", out=SECRET + "\n")
        code = ("import importlib.util, sys; s = importlib.util.spec_from_file_location('u', sys.argv[1]); "
                "u = importlib.util.module_from_spec(s); s.loader.exec_module(u); "
                "got = u.docker(['compose', 'config', '--images'], 10); "
                "sys.exit(0 if got == (0, sys.argv[2].encode() + b'\\n') else 3)")
        p = subprocess.run([sys.executable, "-I", "-c", code, os.path.join(ROOT, "docker", "updater.py"), SECRET],
                           capture_output=True, timeout=60, env={"PATH": os.environ["PATH"]})
        self.assertEqual(p.returncode, 0, "the output was returned")
        self.assertNotIn(b"fictional-secret-1598", p.stdout + p.stderr)

    def test_lines_and_compose_args(self):
        u = self.u
        self.assertEqual(u.lines(b" a \n\n b\r\n"), ["a", "b"])
        inst = u.Install(cid="c" * 64, image="sha256:" + "1" * 64, project="sanguity", dir="/srv/s",
                         files=["/srv/s/compose.yaml", "/srv/s/compose.override.yaml"], env="/srv/s/.env",
                         socket="/var/run/docker.sock", mailbox="/srv/s/data/updater")
        self.assertEqual(u.compose_args(inst), ["compose", "-p", "sanguity", "--project-directory", "/srv/s", "-f",
                                                "/srv/s/compose.yaml", "-f", "/srv/s/compose.override.yaml", "--env-file",
                                                "/srv/s/.env"])
        self.assertEqual(u.compose_args(inst, ["/tmp/c.yaml"])[5:8], ["-f", "/tmp/c.yaml", "--env-file"])

    def whole_run(self, change=None, argv=None):
        """A whole run to 9.0.1 (u.main run), the app answering as it does (backup.json, started.json), change(site)
        made first: (site, the argv it ran, what it printed, its exit code)."""
        u = self.u
        site = Site(self, u)
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        if change:
            change(site)
        scratch = temp(self)
        # weakened: the runner's /tmp at a temp folder, the 2-second poll and the 2-minute wait made short, and the
        # record's owner this process's (the tests don't run as root)
        for patch in (mock.patch.object(u, "SCRATCH", scratch), mock.patch.object(u, "POLL", 0.01),
                      mock.patch.object(u, "STARTED_WAIT", 0.3), mock.patch.object(u, "RECORD_OWNER", os.getuid())):
            patch.start()
            self.addCleanup(patch.stop)
        code, out = said(u.main, list(argv or ("run", RUN, "--updater", CID)))
        return site, site.fake.calls(), out, code

    def argvs(self, site):
        """(base, the app's ps and inspect, the forward run's argv through up)."""
        u, d = self.u, site.d
        base = ["compose", "-p", "sanguity", "--project-directory", d, "-f", d + "/compose.yaml", "--env-file", d + "/.env"]
        cand = [*base[:5], "-f", os.path.join(u.SCRATCH, f"candidate-{RUN[:8]}.yaml"), *base[7:]]
        app = [["ps", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity", "--filter",
                "label=com.docker.compose.service=app", "--filter", "status=running", "--format", "{{.ID}}"],
               ["inspect", "--type", "container", "--format", u.APP_FORMAT, APP_CID]]
        new = ["create", "--network", "none", "--label", "org.sanguity.updater.run=" + RUN]
        return base, app, [
            ["inspect", "--type", "container", "--format", u.SELF_FORMAT, CID], *app,
            ["image", "inspect", "--format", u.IMAGE_FORMAT, IMG_APP],
            ["pull", IMAGE + "@" + A], ["tag", IMAGE + "@" + A, IMAGE + ":9.0.1"],
            ["image", "inspect", "--format", u.IMAGE_FORMAT, IMAGE + ":9.0.1"],
            ["pull", IMAGE + "-updater@" + U], ["tag", IMAGE + "-updater@" + U, IMAGE + "-updater:9.0.1"],
            ["image", "inspect", "--format", u.IMAGE_FORMAT, IMAGE + "-updater:9.0.1"],
            [*new, IMG_APP_NEW], ["cp", NEW_CID + ":/app/docker/update.json", "-"],
            ["cp", NEW_CID + ":/app/compose.release.yaml", "-"], ["rm", "-f", "-v", NEW_CID],
            [*new, IMG_APP], ["cp", OLD_CID + ":/app/compose.release.yaml", "-"], ["rm", "-f", "-v", OLD_CID],
            [*cand, "config", "--images"],
            ["image", "inspect", "--format", "{{.Id}}", IMAGE + ":9.0.1"],
            ["image", "inspect", "--format", "{{.Id}}", IMAGE + "-updater:9.0.1"],
            [*cand, "config", "--services"],
            [*cand, "config", "--images"],   # (read again after the wait, just before the stop)
            ["image", "inspect", "--format", "{{.Id}}", IMAGE + ":9.0.1"],
            ["image", "inspect", "--format", "{{.Id}}", IMAGE + "-updater:9.0.1"],
            [*cand, "config", "--services"],
            [*base, "stop", "app", "web", "receiver"],
            [*base, "up", "-d", "--wait", "--wait-timeout", "1200", "--pull", "never", "--no-build", "setup", "app", "web", "receiver"]]

    def test_the_success_path_runs_exactly(self):
        site, calls, out, code = self.whole_run()
        base, app, forward = self.argvs(site)
        self.assertEqual(calls, [
            *forward,
            [*base, "exec", "-T", "app", "printenv", "SANGUITY_IMAGE_VERSION"], *app,
            [*base, "up", "-d", "--no-deps", "--pull", "never", "--no-build", "updater"]])
        self.assertEqual((code, site.read("status.json")["state"]), (0, "done"))
        self.assertIn("updater run 0f0e0d0c: done\n", out)
        self.assertNotIn("Traceback", out)

    def back_argvs(self, base, app):
        """(R2, R8) The rollback after up, exactly: the new app's tail, stop_services() (the active file's services,
        the old copy's services, project orphans listed, compose stop), the restore, the old files, up, the checks."""
        i = base.index("-f") + 1
        copy_base = [*base[:i], base[i] + ".before-update-9.0.0", *base[i + 1:]]
        return [
            ["ps", "-a", "-q", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity", "--filter",
             "label=com.docker.compose.service=app", "--filter", "label=com.docker.compose.oneoff=False"],
            ["logs", "--tail", "20", NEW_APP_CID],
            [*base, "config", "--services"],
            [*copy_base, "config", "--services"],
            ["ps", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity",
             "--filter", "label=com.docker.compose.oneoff=False", "--filter", "status=running",
             "--filter", "status=restarting",
             "--format", '{{.ID}} {{.Label "com.docker.compose.service"}}'],
            [*base, "stop", "app", "web", "receiver"],
            [*base, "run", "--rm", "--no-deps", "-T", "app", "python", "-m", "server.manage", "restore", "--rollback",
             "/backups/sanguity-backup-20261218-120000.tar.gz", "--yes"],
            [*base, "config", "--services"],
            [*base, "up", "-d", "--wait", "--wait-timeout", "1200", "--pull", "never", "--no-build", "setup", "app", "web", "receiver"],
            [*base, "exec", "-T", "app", "printenv", "SANGUITY_IMAGE_VERSION"], *app]

    def test_the_rollback_runs_exactly(self):
        def change(site):
            site.back()
            site.up_fails()
            site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")
        site, calls, out, code = self.whole_run(change)
        base, app, forward = self.argvs(site)
        self.assertEqual(calls, [*forward, *self.back_argvs(base, app)])
        self.assertEqual((code, site.read("status.json")["state"]), (1, "rolled_back"))

    def test_recovery_runs_exactly(self):
        u = self.u
        health = [["ps", "-q", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity", "--filter",
                   f"label=com.docker.compose.service={n}", "--filter", "status=running", "--filter", "health=healthy"]
                  for n in ("app", "web", "receiver")]
        me = ["inspect", "--type", "container", "--format", u.SELF_FORMAT, CID]

        def interrupted(site, healthy):
            for n in site.files():
                shutil.copy2(os.path.join(site.d, n), os.path.join(site.d, n + ".before-update-9.0.0"))
            site.status("applying", stage="Starting Sanguity 9.0.1")
            put(os.path.join(site.mbox, "runner.json"), json.dumps(
                {"protocol": 1, "id": RUN, "from": "9.0.0", "to": "9.0.1", "backup": BACKUP_FILE, "schema": 74,
                 "replaced": True, "old_app": IMG_APP, "new_app": IMG_APP_NEW, "services": ["setup", "app", "web", "receiver"],
                 "copied": True, "edited": True, "up_started": True, "rolling_back": False, "ended": False,
                 "recoveries": 0, "at": int(time.time())}))
            for argv, c in zip(health, "abc"):
                if healthy or c != "a":
                    site.fake.on(" ".join(argv), out=c * 64 + "\n")
            site.fake.on(f"inspect --type container --format {u.APP_FORMAT} {APP_CID}",
                         out=json.dumps({"image": IMG_APP_NEW, "name": IMAGE + ":9.0.1", "mounts": APP_MOUNTS}))
            put(os.path.join(site.mbox, "started.json"), json.dumps(
                {"protocol": 1, "id": RUN, "version": "9.0.1", "schema": 74, "at": int(time.time())}))

        recover = ("run", RUN, "--updater", CID, "--recover")
        site, calls, out, code = self.whole_run(lambda site: interrupted(site, True), recover)
        base, app, _ = self.argvs(site)
        # (the app's image asked first: neither the record's old nor its new one, no recovery; review M4)
        self.assertEqual(calls, [me, *app, *health, [*base, "exec", "-T", "app", "printenv", "SANGUITY_IMAGE_VERSION"], *app,
                                 [*base, "up", "-d", "--no-deps", "--pull", "never", "--no-build", "updater"]])
        self.assertEqual((code, site.read("status.json")["state"]), (0, "done"))

        def unhealthy(site):
            interrupted(site, False)
            site.back(recovery=True)
            site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")

        # weakened: the 5-minute health wait and its 10-second step made short
        with mock.patch.object(u, "HEALTH_WAIT", 1), mock.patch.object(u, "HEALTH_EVERY", 0.05):
            site, calls, out, code = self.whole_run(unhealthy, recover)
        base, app, _ = self.argvs(site)
        asked = [a for a in calls[1 + len(app):] if a == health[0]]
        self.assertGreaterEqual(len(asked), 3, "asked again until HEALTH_WAIT")
        self.assertEqual(calls, [me, *app, *asked, *self.back_argvs(base, app)])
        self.assertEqual((code, site.read("status.json")["state"]), (1, "rolled_back"))

    def test_every_command_is_on_the_list(self):
        """Each strict Fake checks its own calls at its test's end; this one checks a whole run's calls plus every
        call seen so far in this file, and that the check catches a command not on the list."""
        _, calls, _, _ = self.whole_run()
        seen = [*CALLS, *calls]
        self.assertGreaterEqual(len(seen), 30)
        self.assertEqual([a for a in seen if not allowed(a)], [])
        self.assertFalse(allowed(["exec", "x", "sh"]))
        self.assertFalse(allowed(["compose", "-p", "sanguity", "--project-directory", "/s", "-f", "/s/c.yaml", "--env-file",
                                  "/s/.env", "config"]), "config without --images or --services")

    def test_inspect_reads_only_what_it_needs(self):
        u = self.u
        _, calls, _, _ = self.whole_run()
        seen = [*CALLS, *calls]
        self.assertTrue(seen)
        formats = {u.SELF_FORMAT, u.APP_FORMAT, u.IMAGE_FORMAT, u.ID_FORMAT}
        for a in seen:
            if "inspect" in a:
                self.assertIn(a[a.index("--format") + 1], formats, a)
            for bad in (".Config.Env", "{{json .}}", ".HostConfig"):
                self.assertFalse([x for x in a if bad in x], a)
            if "config" in a:
                self.assertIn(a[a.index("config") + 1:], (["--images"], ["--services"]), a)

    def test_the_runner_is_started_exactly(self):
        u = self.u
        site = Site(self, u)
        site.request(at=int(time.time()))
        said(u.Watcher().take, time.time())
        d = site.d
        self.assertEqual(site.runner_started(), [
            ["run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
             "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true",
             "--label", "org.sanguity.updater.run=" + RUN, "--name", "sanguity-updater-run-0f0e0d0c",
             "-e", f"PUID={os.getuid()}", "-e", f"PGID={os.getgid()}", "-e", "SANGUITY_IMAGE=" + IMAGE,
             "-v", "/var/run/docker.sock:/var/run/docker.sock", "-v", "/srv/data/updater:/mailbox", "-v", f"{d}:{d}",
             IMG_UPD, "python3", "-I", "/app/updater.py", "run", RUN, "--updater", CID]])


CID, HOST = "c" * 64, "c" * 12   # the updater's container
APP_CID, RUNNER_CID, NEW_CID, OLD_CID = "a" * 64, "e" * 64, "f" * 64, "d" * 64
# the app container's mounts as compose.release.yaml gives them (Docker's .Mounts), none of them holding an install's folder
APP_MOUNTS = [{"Type": "bind", "Source": "/srv/data", "Destination": "/data", "RW": True},
              {"Type": "bind", "Source": "/srv/backups", "Destination": "/backups", "RW": True},
              {"Type": "bind", "Source": "/srv/watch", "Destination": "/watch", "RW": False},
              {"Type": "bind", "Source": "/srv/watch/keys", "Destination": "/watch/keys", "RW": True},
              {"Type": "bind", "Source": "/srv/auth", "Destination": "/run/secrets/sanguity", "RW": True},
              {"Type": "bind", "Source": "/srv/config", "Destination": "/config", "RW": False}]
NEW_APP_CID = "9" * 64   # the new version's app container, stopped or not (ps -a)
IMG_UPD, IMG_APP, IMG_APP_NEW, IMG_UPD_NEW = ("sha256:" + c * 64 for c in "1234")
IMAGE = "ghcr.io/sanguity/sanguity"
COMPOSE_LABEL = "com.docker.compose."
BACKUP_FILE = "sanguity-backup-20261218-120000.tar.gz"


def release(v):
    """compose.release.yaml as the image holds it: its version written in by the release's sed."""
    with open(os.path.join(ROOT, "compose.release.yaml"), encoding="utf-8") as f:
        return f.read().replace("${SANGUITY_VERSION:-latest}", "${SANGUITY_VERSION:-" + v + "}")


def rule(pattern, out="", code=0, tar=None, sleep=0, side=None, envfile=None, after=None):
    """A Fake's rule, as an after of another's."""
    return {"pattern": pattern, "out": out, "code": code, "tar": tar, "sleep": sleep, "side": side, "envfile": envfile,
            "after": after or []}


def image_doc(image_id, digests, version):
    labels = {"org.opencontainers.image.version": version} if version is not None else None
    return json.dumps({"id": image_id, "digests": digests, "labels": labels})


class Site:
    """A healthy install of 9.0.0 with the updater: its folder D (compose.yaml, the release's; .env, with a fictional
    secret, 0640), the mailbox, the updater's environment as compose gives it, and a fake docker answering as Docker
    would for it. Its rules are added first, so a test's own win."""

    def __init__(self, test, u):
        self.u, self.test = u, test
        self.d = temp(test, 0o755, INSTALLS)
        self.compose, self.env = os.path.join(self.d, "compose.yaml"), os.path.join(self.d, ".env")
        put(self.compose, release("9.0.0"), 0o644)
        put(self.env, f"PUID={os.getuid()}\nPGID={os.getgid()}\nSANGUITY_VERSION=9.0.0\nCOMPOSE_PROFILES=updater\n{SECRET}\n", 0o640)
        self.mbox = box(test, u, {"SANGUITY_IMAGE": IMAGE, "HOSTNAME": HOST, "SANGUITY_IMAGE_VERSION": "9.0.0"})
        self.fake = Fake(test)
        self.labels = {COMPOSE_LABEL + "project": "sanguity", COMPOSE_LABEL + "project.working_dir": self.d,
                       COMPOSE_LABEL + "project.config_files": self.compose,
                       COMPOSE_LABEL + "project.environment_file": self.env, COMPOSE_LABEL + "service": "updater"}
        self.mounts = [{"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/var/run/docker.sock"},
                       {"Type": "bind", "Source": "/srv/data/updater", "Destination": "/mailbox"}]
        self.rules()

    def me(self):
        """(Re)answers the updater's own inspect with self.labels and self.mounts."""
        for who in (HOST, CID):
            self.fake.on(f"inspect --type container --format {self.u.SELF_FORMAT} {who}",
                         out=json.dumps({"id": CID, "image": IMG_UPD, "labels": self.labels, "mounts": self.mounts}))

    def rules(self):
        f, u = self.fake, self.u
        self.me()
        f.on("ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.service=app "
             "--filter status=running --format {{.ID}}", out=APP_CID + "\n")
        f.on(f"inspect --type container --format {u.APP_FORMAT} {APP_CID}", out=json.dumps({"image": IMG_APP, "name": IMAGE + ":9.0.0", "mounts": APP_MOUNTS}))
        f.on(f"image inspect --format {u.IMAGE_FORMAT} {IMG_APP}", out=image_doc(IMG_APP, [IMAGE + "@sha256:" + "9" * 64], "9.0.0"))
        f.on("run --rm * check *", out='{"ready": true, "why_not": null}\n')
        f.on("ps -q --no-trunc --filter label=org.sanguity.updater.run* --filter status=running", out="")
        f.on("run -d --rm *", out=RUNNER_CID + "\n")
        # a run to 9.0.1: both images pulled by digest, the new image's files and the old one's compose file
        f.on(f"image inspect --format {u.IMAGE_FORMAT} {IMAGE}:9.0.1", out=image_doc(IMG_APP_NEW, [IMAGE + "@" + A], "9.0.1"))
        f.on(f"image inspect --format {u.IMAGE_FORMAT} {IMAGE}-updater:9.0.1",
             out=image_doc(IMG_UPD_NEW, [IMAGE + "-updater@" + U], "9.0.1"))
        f.on(f"create --network none --label org.sanguity.updater.run={RUN} {IMG_APP_NEW}", out=NEW_CID + "\n")
        f.on(f"create --network none --label org.sanguity.updater.run={RUN} {IMG_APP}", out=OLD_CID + "\n")
        self.policy({"release": "9.0.1", "one_click_from": "0.4.0", "manual_steps": False})
        f.on(f"cp {NEW_CID}:/app/compose.release.yaml -", tar={"compose.release.yaml": release("9.0.1") + "# 9.0.1\n"})
        f.on(f"cp {OLD_CID}:/app/compose.release.yaml -", tar={"compose.release.yaml": release("9.0.0")})
        self.images([f"{IMAGE}:9.0.1"] * 4 + [f"{IMAGE}-updater:9.0.1"])
        f.on("image inspect --format {{.Id}} *", out=IMG_APP_NEW + "\n")
        f.on("compose * config --services", out="setup\napp\nweb\nreceiver\nupdater\n")

    def whole(self):
        """The rest of a run, answered as Docker and the app would: the backup handed over once the candidate is read,
        and the new version running, saying so, once up has run."""
        f, u = self.fake, self.u
        f.on("compose * config --services", out="setup\napp\nweb\nreceiver\nupdater\n",
             side={os.path.join(self.mbox, "backup.json"): json.dumps(handed())})
        f.on("compose * up -d --wait *", side={os.path.join(self.mbox, "started.json"): json.dumps(
            {"protocol": 1, "id": RUN, "version": "9.0.1", "schema": 74, "at": int(time.time())})},
             after=[{"pattern": f"inspect --type container --format {u.APP_FORMAT} {APP_CID}", "code": 0, "tar": None,
                     "out": json.dumps({"image": IMG_APP_NEW, "name": IMAGE + ":9.0.1", "mounts": APP_MOUNTS}), "sleep": 0, "side": None,
                     "envfile": None, "after": []}])
        f.on("compose * exec -T app printenv SANGUITY_IMAGE_VERSION", out="9.0.1\n")

    def up_fails(self, code=1, sleep=0):
        """The new version's up fails (the rollback's own up is answered by back())."""
        self.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver", code=code,
                     sleep=sleep)

    def back(self, first_stop=0, second_stop=0, version="9.0.0", image=IMG_APP, started=True, old_up=0, recovery=False):
        """The rollback answered as Docker and the app would: the run's second stop (the rollback's) makes the next up
        start the old version, which then says version, runs image and writes started.json naming the run and version
        (each left out with None or False). first_stop, second_stop, old_up: the two stops' and that up's exit codes.
        recovery: the rollback's stop is the first (a recovery runner's)."""
        old = [rule(f"compose * exec -T app printenv SANGUITY_IMAGE_VERSION", out=version + "\n")] if version else []
        if image:
            old.append(rule(f"inspect --type container --format {self.u.APP_FORMAT} {APP_CID}",
                            out=json.dumps({"image": image, "name": IMAGE + ":9.0.0", "mounts": APP_MOUNTS})))
        side = {os.path.join(self.mbox, "started.json"): json.dumps(
            {"protocol": 1, "id": RUN, "version": "9.0.0", "schema": 74, "at": int(time.time())})} if started else None
        up = rule("compose * up -d --wait *", code=old_up, side=side, after=old)
        if recovery:
            self.fake.on("compose * stop *", code=second_stop, after=[up])
        else:
            self.fake.on("compose * stop *", code=first_stop, after=[rule("compose * stop *", code=second_stop, after=[up])])

    def images(self, names, envfile=None):
        """What compose's config --images prints for the candidate (each service's image, one a line)."""
        self.fake.on("compose * config --images", out="".join(n + "\n" for n in names), envfile=envfile)

    def policy(self, doc):
        self.fake.on(f"cp {NEW_CID}:/app/docker/update.json -", tar={"update.json": json.dumps(doc)})

    def request(self, **over):
        put(os.path.join(self.mbox, "request.json"), json.dumps(request(**over)))

    def status(self, state, **over):
        put(os.path.join(self.mbox, "status.json"), json.dumps({"protocol": 1, "id": RUN, "state": state, "at": int(time.time()),
                                                                  "stage": None, "message": None, **over}))

    def read(self, name):
        try:
            with open(os.path.join(self.mbox, name)) as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def runner_started(self):
        return [a for a in self.fake.calls() if a[:2] == ["run", "-d"]]

    def files(self):
        """.env's and compose.yaml's bytes."""
        out = {}
        for n in (".env", "compose.yaml"):
            with open(os.path.join(self.d, n), "rb") as f:
                out[n] = f.read()
        return out

    def tree(self):
        """D as it is: each name's size, mtime_ns and mode."""
        return {n: (st.st_size, st.st_mtime_ns, st.st_mode) for n in sorted(os.listdir(self.d))
                for st in [os.lstat(os.path.join(self.d, n))]}

    def heartbeat(self, **over):
        put(os.path.join(self.mbox, "heartbeat.json"), json.dumps({"protocol": 1, "updater": "9.0.0", "at": int(time.time()),
                                                                     "project": "sanguity", "ready": True, "why_not": None, **over}))


class Labels(unittest.TestCase):
    """(R10, R11) The install, from the compose labels on the updater's own container; the app's version from its
    image's label."""

    def site(self):
        self.u = load()
        return Site(self, self.u)

    def test_a_healthy_install(self):
        site = self.site()
        u, d = self.u, site.d
        inst = u.labels(HOST)
        self.assertEqual((inst.project, inst.dir, inst.files, inst.env), ("sanguity", d, [d + "/compose.yaml"], d + "/.env"))
        self.assertEqual((inst.socket, inst.mailbox, inst.image, inst.cid), ("/var/run/docker.sock", "/srv/data/updater", IMG_UPD, CID))
        self.assertEqual(u.app_version(inst), ("9.0.0", APP_CID, IMG_APP))
        inst, why = u.ready_socket()
        self.assertIsNone(why)
        self.assertEqual((inst.cid, inst.app), (CID, ("9.0.0", APP_CID, IMG_APP)))

    def test_each_label_problem_says_why(self):
        def env(**kw):
            # weakened: the updater's environment as a mistaken .env or compose file would give it
            return lambda site: site.test.enterContext(mock.patch.dict(os.environ, kw))

        def drop(key):
            return lambda site: (site.labels.pop(COMPOSE_LABEL + key), site.me())

        def label(key, v):
            return lambda site: (site.labels.update({COMPOSE_LABEL + key: v}), site.me())

        def no_mailbox(site):
            site.mounts.pop(1)
            site.me()

        def app_inspect(**kw):
            return lambda site: site.fake.on(f"inspect --type container --format {site.u.APP_FORMAT} {APP_CID}",
                                             out=json.dumps({"image": IMG_APP, "name": IMAGE + ":9.0.0", "mounts": APP_MOUNTS, **kw}))

        def version_label(v):
            return lambda site: site.fake.on(f"image inspect --format {site.u.IMAGE_FORMAT} {IMG_APP}", out=image_doc(IMG_APP, [], v))

        u0 = load()
        cases = [(env(HOSTNAME="web-1"), u0.W_SELF, False),
                 (lambda site: site.fake.on(f"inspect --type container --format * {HOST}", code=1), u0.W_SELF, False),
                 (drop("project"), u0.W_LABELS, False), (label("service", "app"), u0.W_LABELS, False),
                 (no_mailbox, u0.W_MOUNTS, False),
                 (env(SANGUITY_IMAGE="ghcr.io/sanguity/sanguity:1.0"), u0.W_IMAGE, True),
                 (env(SANGUITY_IMAGE="Ghcr.io/x"), u0.W_IMAGE, True), (env(SANGUITY_IMAGE="sanguity"), u0.W_IMAGE, True),
                 (lambda site: site.fake.on("ps --no-trunc *", out=""), u0.W_NO_APP, True),
                 (lambda site: site.fake.on("ps --no-trunc *", out=APP_CID + "\n" + "b" * 64 + "\n"), u0.W_NO_APP, True),
                 (app_inspect(name="other/repo:9.0.0"), u0.W_OTHER_IMAGE, True),
                 (version_label("latest"), u0.W_NO_VERSION, True), (version_label(None), u0.W_NO_VERSION, True),
                 (lambda site: site.fake.on("compose version", code=1), "docker compose version failed.", True)]
        for change, words, found in cases:
            with self.subTest(words):
                site = self.site()
                change(site)
                inst, why = self.u.ready_socket()
                self.assertEqual(why, words)
                self.assertEqual(inst is not None, found)

    def test_paths_outside_the_folder_are_refused(self):
        def label(key, v):
            return lambda site: (site.labels.update({COMPOSE_LABEL + key: v(site.d)}), site.me())

        for what, change in (("/ as the folder", label("project.working_dir", lambda d: "/")),
                             ("a relative folder", label("project.working_dir", lambda d: "rel/dir")),
                             ("a folder with ..", label("project.working_dir", lambda d: d + "/../x")),
                             ("a folder with //", label("project.working_dir", lambda d: "/" + d)),
                             ("a compose file elsewhere", label("project.config_files", lambda d: "/srv/other/compose.yaml")),
                             ("a folder with :", label("project.working_dir", lambda d: d + ":x")),
                             ("a folder with ,", label("project.working_dir", lambda d: d + ",x")),
                             ("a compose file with a line break", label("project.config_files", lambda d: d + "/a\nb.yaml")),
                             ("two environment files", label("project.environment_file", lambda d: f"{d}/.env,{d}/.env.more")),
                             ("an environment file elsewhere", label("project.environment_file", lambda d: "/srv/other/.env")),
                             ("a name too long to say", label("project.config_files", lambda d: d + "/" + "c" * 61))):
            with self.subTest(what):
                site = self.site()
                change(site)
                self.assertEqual(self.u.ready_socket(), (None, self.u.W_PATHS))
        # a folder in the paths the runner's and the check container's image use (mounted there, it would hide them)
        for folder, ok in (("/app", False), ("/app/sanguity", False), ("/tmp/sanguity", False), ("/mailbox", False),
                           ("/usr/local/sanguity", False), ("/etc/sanguity", False), ("/run/sanguity", False),
                           ("/srv/sanguity", True), ("/apps/sanguity", True), ("/tmpdata/sanguity", True)):
            with self.subTest(folder=folder):
                site = self.site()
                site.labels.update({COMPOSE_LABEL + "project.working_dir": folder,
                                    COMPOSE_LABEL + "project.config_files": folder + "/compose.yaml",
                                    COMPOSE_LABEL + "project.environment_file": folder + "/.env"})
                site.me()
                if ok:
                    self.assertEqual(self.u.labels(HOST).dir, folder)
                else:
                    with self.assertRaises(self.u.NotReady) as e:
                        self.u.labels(HOST)
                    self.assertEqual(e.exception.words, self.u.W_PATHS)
        self.assertIn(f"at most {self.u.NAME_MOST} characters", self.u.W_PATHS)
        site = self.site()
        site.labels.pop(COMPOSE_LABEL + "project.environment_file")
        site.labels[COMPOSE_LABEL + "project.config_files"] = f"{site.d}/compose.yaml,{site.d}/compose.override.yaml"
        site.me()
        inst = self.u.labels(HOST)
        self.assertEqual((inst.env, inst.files), (site.d + "/.env", [site.d + "/compose.yaml", site.d + "/compose.override.yaml"]))

    def test_an_install_folder_the_app_can_write_is_not_ready(self):
        """The compose file and .env are run as the updater's own, so the folder they're in must be one Sanguity can't
        write: not the data, backup or watch folder, nor one that holds them, nor one inside them."""
        u0 = load()
        for what, folder, mounts in (
                ("the data folder itself", "/srv/data", None), ("inside the data folder", "/srv/data/install", None),
                ("the backup folder", "/srv/backups", None),
                ("the watch folder, whose keys folder the app writes", "/srv/watch", None),
                ("inside the key folder", "/srv/auth/x", None),
                ("a mount that isn't read-only is all that counts", "/srv/config", "rw")):
            with self.subTest(what):
                site = self.site()
                site.labels.update({COMPOSE_LABEL + "project.working_dir": folder,
                                    COMPOSE_LABEL + "project.config_files": folder.rstrip("/") + "/compose.yaml",
                                    COMPOSE_LABEL + "project.environment_file": folder.rstrip("/") + "/.env"})
                site.me()
                if mounts == "rw":
                    site.fake.on(f"inspect --type container --format {site.u.APP_FORMAT} {APP_CID}", out=json.dumps(
                        {"image": IMG_APP, "name": IMAGE + ":9.0.0", "mounts": [{**m, "RW": True} for m in APP_MOUNTS]}))
                inst, why = self.u.ready_socket()
                self.assertEqual(why, u0.W_WRITABLE, what)
        # a folder that holds the data folders (the default layout, ./data in it) is ready: the app can't write the folder
        site = self.site()
        site.labels.update({COMPOSE_LABEL + "project.working_dir": "/srv", COMPOSE_LABEL + "project.config_files": "/srv/compose.yaml",
                            COMPOSE_LABEL + "project.environment_file": "/srv/.env"})
        site.me()
        self.assertIsNone(self.u.ready_socket()[1])
        site = self.site()
        site.fake.on(f"inspect --type container --format {site.u.APP_FORMAT} {APP_CID}",
                     out=json.dumps({"image": IMG_APP, "name": IMAGE + ":9.0.0"}))
        self.assertEqual(self.u.ready_socket()[1], u0.W_WRITABLE, "mounts not given: not ready")

    def test_odd_characters_as_the_app_has_them(self):
        """PATH_ODD holds the app's ODD (server/updates.py), line and paragraph separators, : and ,; the source writes
        every such character as an escape."""
        u = load()
        odd = re.compile(ast.literal_eval(protocol_of(os.path.join(ROOT, "server", "updates.py"))["ODD"].args[0]))
        for c in [chr(i) for i in range(0x2100)]:
            if odd.match(c) or c in ":,\u2028\u2029":
                self.assertTrue(u.PATH_ODD.match(c), hex(ord(c)))
        with open(os.path.join(ROOT, "docker", "updater.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertEqual([hex(ord(c)) for c in source if c != "\n" and (odd.match(c) or c in "\u2028\u2029")], [])

    def test_the_repository_rules(self):
        u = load()
        for good in ("ghcr.io/sanguity/sanguity", "localhost:5000/sanguity", "registry.example.org/team/sanguity"):
            self.assertTrue(u.IMAGE_NAME.fullmatch(good), good)
        for bad in ("ghcr.io/sanguity/sanguity:latest", "ghcr.io/sanguity/sanguity@" + A, "GHCR.io/x/y", "/x", "x//y", "sanguity"):
            self.assertFalse(u.IMAGE_NAME.fullmatch(bad), bad)
        long = "ghcr.io/" + "s" * 193
        self.assertEqual((len(long), bool(u.IMAGE_NAME.fullmatch(long))), (201, True))
        for name, ok in ((long, False), (long[:-1], True), (IMAGE, True)):
            # weakened: SANGUITY_IMAGE as .env would set it
            with mock.patch.dict(os.environ, {"SANGUITY_IMAGE": name}):
                self.assertEqual(u.repository(), name if ok else None, len(name))


class Files(unittest.TestCase):
    """(Owner question 6) The ready check's file side: what the check container says of the install's folder."""

    def setUp(self):
        self.u = load()
        self.site = Site(self, self.u)

    def check(self):
        d = self.site.d
        return self.u.check_files(d, [d + "/compose.yaml"], d + "/.env")

    def test_a_release_install_is_ready(self):
        self.assertEqual(self.check(), (True, None))

    def test_each_file_problem_says_why(self):
        u, real = self.u, os.access

        def without(which, mode):
            def change(site, stack):
                path = which(site)
                # weakened: access() for root with DAC_OVERRIDE, as this user
                stack.enter_context(mock.patch.object(u.os, "access", side_effect=lambda p, m, **kw: not (p == path and m & mode) and real(p, m, **kw)))
            return change

        def env_link(site, stack):
            os.rename(site.env, site.d + "/env.real")
            os.symlink(site.d + "/env.real", site.env)

        def compose_folder(site, stack):
            os.remove(site.compose)
            os.mkdir(site.compose)

        cases = [(lambda site, stack: os.remove(site.env), u.W_NO_ENV.format(name=".env")),
                 (env_link, u.W_NOT_PLAIN.format(name=".env")),
                 (compose_folder, u.W_NOT_PLAIN.format(name="compose.yaml")),
                 (lambda site, stack: put(site.compose, release("9.0.0").replace("  setup:\n", "  setup:\n    build: .\n"), 0o644),
                  u.W_CHECKOUT),
                 (lambda site, stack: put(site.compose, re.sub(r"(?m)^x-image:.*\n", "", release("9.0.0")), 0o644), u.W_NOT_RELEASE),
                 (without(lambda site: site.d, os.W_OK), u.W_FOLDER),
                 (without(lambda site: site.env, os.W_OK), u.W_CANT_WRITE.format(name=".env")),
                 (without(lambda site: site.compose, os.R_OK), u.W_CANT_READ.format(name="compose.yaml"))]
        for change, words in cases:
            with self.subTest(words), contextlib.ExitStack() as stack:
                self.setUp()
                change(self.site, stack)
                self.assertEqual(self.check(), (False, words))

    def test_a_file_that_isnt_text_isnt_the_releases(self):
        with open(self.site.compose, "wb") as f:
            f.write(release("9.0.0").encode() + b"\xff\n")
        self.assertEqual(self.check(), (False, self.u.W_NOT_RELEASE), "not UTF-8")
        with open(self.site.compose, "wb") as f:
            f.write(release("9.0.0").encode() + b"#" * (1 << 20))
        self.assertEqual(self.check(), (False, self.u.W_NOT_RELEASE), "over 1 MB")

    def test_check_reads_and_never_writes(self):
        u, site = self.u, self.site
        d, before = site.d, site.tree()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = u.main(["check", "--dir", d, "--env", d + "/.env", "--file", d + "/compose.yaml"])
        self.assertEqual((code, out.getvalue()), (0, '{"ready": true, "why_not": null}\n'))
        self.assertEqual(site.tree(), before, "nothing written in D")
        for argv in (["check", "--dir", "rel", "--env", "rel/.env", "--file", "rel/compose.yaml"],
                     ["check", "--dir", d, "--env", "/srv/other/.env", "--file", d + "/compose.yaml"],
                     ["check", "--dir", d, "--env", d + "/.env"], ["check"]):
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(u.main(argv), 2, argv)
            self.assertEqual(out.getvalue(), "")

    def test_the_check_container_is_started_exactly(self):
        u, site = self.u, self.site
        d = site.d
        inst = u.labels(HOST)
        self.assertEqual(u.ready_files(inst), (True, None))
        self.assertEqual(site.fake.calls()[-1],
                         ["run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop",
                          "ALL", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true", "--label",
                          "org.sanguity.updater.check=1", "-v", f"{d}:{d}", IMG_UPD, "python3", "-I", "/app/updater.py",
                          "check", "--dir", d, "--env", d + "/.env", "--file", d + "/compose.yaml"])
        self.assertFalse(any("docker.sock" in a or "/mailbox" in a for a in site.fake.calls()[-1]), "no socket, no mailbox")
        for out, code in (('{"ready": true}\n', 0), ('{"ready": true, "why_not": null}\n', 1),
                          ('{"ready": false, "why_not": "a\\nb"}\n', 0), ('{"ready": true, "why_not": null}\nmore\n', 0)):
            with self.subTest(out=out, code=code):
                site.fake.on("run --rm * check *", out=out, code=code)
                self.assertEqual(u.ready_files(inst), (False, u.W_CHECK.format(code=code)))
        site.fake.on("run --rm * check *", out=json.dumps({"ready": False, "why_not": u.W_NOT_RELEASE}))
        self.assertEqual(u.ready_files(inst), (False, u.W_NOT_RELEASE))


class Heartbeat(unittest.TestCase):
    """(Design §5.3 step 0) A heartbeat every minute: ready only when both sides of the check say so."""

    def setUp(self):
        self.u = load()
        self.site = Site(self, self.u)

    def hb(self):
        with open(os.path.join(self.site.mbox, "heartbeat.json")) as f:
            return json.load(f)

    def count(self, pattern):
        return sum(1 for a in self.site.fake.calls() if re.fullmatch(pattern, " ".join(a)))

    def test_heartbeat_every_tick(self):
        u, now = self.u, 1_800_000_000
        w, out = said(u.Watcher)
        got, out = said(w.beat, now)
        self.assertEqual(got, (True, None))
        self.assertEqual(out, "updater: ready\n")
        self.assertEqual(self.hb(), {"protocol": 1, "updater": "9.0.0", "at": now, "project": "sanguity", "ready": True,
                                     "why_not": None})
        me = f"inspect --type container --format .* {HOST}"
        self.assertEqual(self.count(me), 1)
        said(w.beat, now + u.TICK - 1)
        self.assertEqual((self.count(me), self.hb()["at"]), (1, now + u.TICK - 1), "written, the socket's checks not run again")
        self.assertEqual(said(w.beat, now + u.TICK), ((True, None), ""), "said once")
        self.assertEqual(self.count(me), 2)

    def test_ready_needs_both_checks(self):
        u, site, now = self.u, self.site, 1_800_000_000
        w = said(u.Watcher)[0]
        check = "run --rm .* check .*"
        site.fake.on("run --rm * check *", out=json.dumps({"ready": False, "why_not": u.W_NOT_RELEASE}))
        got, out = said(w.beat, now)
        self.assertEqual((got, self.hb()["ready"], self.hb()["why_not"]), ((False, u.W_NOT_RELEASE), False, u.W_NOT_RELEASE))
        self.assertEqual(out, f"updater: not ready: {u.W_NOT_RELEASE}\n")
        site.fake.on("run --rm * check *", out='{"ready": true, "why_not": null}')
        self.assertEqual(said(w.beat, now + u.TICK)[0], (False, u.W_NOT_RELEASE), "the files' check kept for CHECK_EVERY")
        self.assertEqual(self.count(check), 1)
        self.assertEqual(said(w.beat, now + u.CHECK_EVERY)[0], (True, None))
        self.assertEqual(self.count(check), 2)
        said(w.beat, now + u.CHECK_EVERY + 1, force=True)
        self.assertEqual(self.count(check), 3, "at once on a request (force)")
        site.fake.on("ps -q --no-trunc --filter label=org.sanguity.updater.run --filter status=running", out=RUNNER_CID + "\n")
        self.assertEqual(said(w.beat, now + u.CHECK_EVERY + 2)[0], (False, u.W_UNDER_WAY))
        # weakened: HOSTNAME as compose sets it when the file gives a hostname
        with mock.patch.dict(os.environ, {"HOSTNAME": "web-1"}):
            self.assertEqual(said(w.beat, now, force=True)[0], (False, u.W_SELF))
        self.assertEqual(self.hb()["project"], "")

    def test_docker_that_cant_say_isnt_ready(self):
        """Whether a runner is at work unknown (docker ps failed): not ready, as if one were."""
        u, site, now = self.u, self.site, 1_800_000_000
        w = said(u.Watcher)[0]
        site.fake.on("ps -q --no-trunc --filter label=org.sanguity.updater.run --filter status=running", code=1)
        self.assertEqual(said(w.beat, now)[0], (False, u.W_UNDER_WAY))
        self.assertEqual((self.hb()["ready"], self.hb()["why_not"]), (False, u.W_UNDER_WAY))

    def test_no_version_writes_nothing(self):
        u = self.u
        # weakened: an image built without its version
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": ""}):
            w = said(u.Watcher)[0]
            got, out = said(w.beat, 1_800_000_000)
        self.assertEqual(out, "updater: its image doesn't say its version (SANGUITY_IMAGE_VERSION): nothing is written\n")
        self.assertFalse(os.path.exists(os.path.join(self.site.mbox, "heartbeat.json")))

    def test_alive(self):
        u, site = self.u, self.site
        self.assertEqual(said(u.main, ["alive"])[0], 1, "no heartbeat")
        site.heartbeat()
        self.assertEqual(said(u.main, ["alive"])[0], 0)
        site.heartbeat(at=int(time.time()) - u.FRESH)
        self.assertEqual(said(u.main, ["alive"])[0], 1, "older than FRESH")
        site.heartbeat(updater="9.0.1")
        self.assertEqual(said(u.main, ["alive"])[0], 1, "another version's")
        site.heartbeat()
        os.chmod(site.mbox, 0o770)
        self.assertEqual(said(u.main, ["alive"])[0], 1, "a folder not as setup makes it")


class Runs(unittest.TestCase):
    """A runner for RUN, claimed (status.json preparing, request.json naming it), on a healthy install; each status it
    writes recorded."""

    def setUp(self):
        self.u = u = load()
        self.site = Site(self, u)
        self.site.status("preparing", stage="Starting the update")
        self.site.request()
        self.statuses = []
        real = u.write
        # weakened: each status.json written, recorded as it goes (the file holds only the last)
        patch = mock.patch.object(u, "write", side_effect=lambda n, d: (self.statuses.append(d) or WRITTEN.append(d) if n == "status.json" else None) or real(n, d))
        patch.start()
        self.addCleanup(patch.stop)
        self.scratch = temp(self)
        for patch in (mock.patch.object(u, "SCRATCH", self.scratch),   # weakened: the runner's /tmp at a temp folder
                      mock.patch.object(u, "RECORD_OWNER", os.getuid())):   # weakened: the tests don't run as root
            patch.start()
            self.addCleanup(patch.stop)
        self.r = u.Runner(RUN, CID)
        self.addCleanup(self.r.status.done.set)   # (its ticker stopped)

    def stages(self):
        return [(d["state"], d["stage"]) for d in self.statuses]

    def stops(self, fn, words):
        got, out = said(fn)
        self.assertIsInstance(got, self.u.Stop)
        self.assertEqual(got.words, words)
        return got

    def calls(self, *firsts):
        return [a for a in self.site.fake.calls() if not firsts or a[0] in firsts]


class Prepare(Runs):
    """(Design §5.3 step 2) Both images by digest and their labels, update.json (release must be to), the new image's
    files read without running it; any refusal before anything changes."""

    def test_the_runner_requires_its_claim(self):
        other = "1f0e0d0c-0b0a-4908-8706-050403020100"
        for what, change in (("another run's status", lambda site: site.status("preparing", id=other)),
                             ("not preparing", lambda site: site.status("ready_for_backup")),
                             ("no status", lambda site: os.remove(os.path.join(site.mbox, "status.json"))),
                             ("a request it can't read", lambda site: put(os.path.join(site.mbox, "request.json"), "{")),
                             ("another run's request", lambda site: site.request(id=other))):
            with self.subTest(what):
                self.setUp()
                change(self.site)
                before = self.site.read("status.json")
                self.stops(self.r.prepare, None)
                self.assertEqual(self.site.read("status.json"), before, "nothing written")
                self.assertEqual((self.statuses, self.calls()), ([], []))

    def test_pulls_by_digest_and_checks_each_image(self):
        self.assertIsNone(said(self.r.prepare)[0])
        fmt = self.u.IMAGE_FORMAT
        got = [a for a in self.calls("pull", "tag", "image") if a[0] != "image" or a[3] == fmt and a[-1] != IMG_APP]
        self.assertEqual(got, [
            ["pull", IMAGE + "@" + A], ["tag", IMAGE + "@" + A, IMAGE + ":9.0.1"], ["image", "inspect", "--format", fmt, IMAGE + ":9.0.1"],
            ["pull", IMAGE + "-updater@" + U], ["tag", IMAGE + "-updater@" + U, IMAGE + "-updater:9.0.1"],
            ["image", "inspect", "--format", fmt, IMAGE + "-updater:9.0.1"]])
        self.assertEqual((self.r.new_app, self.r.new_updater, self.r.old), (IMG_APP_NEW, IMG_UPD_NEW, "9.0.0"))
        stages = self.stages()
        self.assertLess(stages.index(("preparing", "Downloading Sanguity 9.0.1")), stages.index(("preparing", "Checking Sanguity 9.0.1's images")))

    def test_a_digest_mismatch_stops_before_anything_changes(self):
        u = self.u
        other = "sha256:" + "5" * 64
        for which, repo, own, digest in (("app", IMAGE, IMG_APP_NEW, A), ("updater", IMAGE + "-updater", IMG_UPD_NEW, U)):
            with self.subTest(which):
                self.setUp()
                before = self.site.tree()
                self.site.fake.on(f"image inspect --format {u.IMAGE_FORMAT} {repo}:9.0.1", out=image_doc(own, [repo + "@" + other], "9.0.1"))
                self.stops(self.r.prepare, u.F_DIGEST.format(to="9.0.1", which=which))
                self.assertFalse([a for a in self.calls() if a[0] in ("stop", "create", "compose", "rm", "up")])
                self.assertEqual(self.site.tree(), before)
        self.setUp()
        self.site.fake.on(f"pull {IMAGE}@{A}", code=1)
        self.stops(self.r.prepare, u.F_PULL.format(to="9.0.1", which="app", code=1))
        self.assertEqual(self.calls("tag"), [], "nothing tagged")

    def test_label_mismatch(self):
        u = self.u
        self.site.fake.on(f"image inspect --format {u.IMAGE_FORMAT} {IMAGE}:9.0.1", out=image_doc(IMG_APP_NEW, [IMAGE + "@" + A], "9.0.0"))
        self.stops(self.r.prepare, u.F_LABEL.format(to="9.0.1", which="app"))

    def test_update_json_release_must_be_to(self):
        u = self.u
        self.site.policy({"release": "9.0.0", "one_click_from": "0.4.0", "manual_steps": False})
        self.stops(self.r.prepare, u.F_RELEASE.format(to="9.0.1", release="9.0.0"))
        self.assertEqual(self.calls("compose"), [], "before any compose call")
        self.setUp()
        self.site.policy({"release": "latest", "one_click_from": "0.4.0", "manual_steps": False})
        self.stops(self.r.prepare, u.F_POLICY_ODD.format(to="9.0.1"))

    def test_update_json_refusals(self):
        u = self.u
        good = {"release": "9.0.1", "one_click_from": "0.4.0", "manual_steps": False}
        for doc, words in (({**good, "one_click_from": "9.0.1"}, u.F_FROM.format(to="9.0.1", one_click_from="9.0.1", **{"from": "9.0.0"})),
                           ({**good, "manual_steps": True}, u.F_MANUAL.format(to="9.0.1")),
                           ({**good, "extra": 1}, u.F_POLICY_ODD.format(to="9.0.1")),
                           ({**good, "manual_steps": "no"}, u.F_POLICY_ODD.format(to="9.0.1")),
                           ({"release": "9.0.1", "one_click_from": "0.4.0"}, u.F_POLICY_ODD.format(to="9.0.1")),
                           ([], u.F_POLICY_ODD.format(to="9.0.1"))):
            with self.subTest(doc=doc):
                self.setUp()
                self.site.policy(doc)
                self.stops(self.r.prepare, words)
                self.assertEqual(self.calls("compose"), [])
        self.setUp()
        self.site.fake.on(f"cp {NEW_CID}:/app/docker/update.json -", code=1)
        self.stops(self.r.prepare, u.F_READ.format(what="its update rules (docker/update.json)", to="9.0.1", code=1))

    def test_the_new_image_never_runs_before_up(self):
        said(self.r.prepare)
        new = [a for a in self.calls() if IMG_APP_NEW in a or IMAGE + ":9.0.1" in a]
        self.assertTrue(new)
        for a in new:
            self.assertIn(a[0] if a[0] != "image" else "image inspect",
                          ("pull", "tag", "image inspect", "create"), a)
        self.assertIn(["create", "--network", "none", "--label", "org.sanguity.updater.run=" + RUN, IMG_APP_NEW], new)
        calls = self.calls()
        made = calls.index(["create", "--network", "none", "--label", "org.sanguity.updater.run=" + RUN, IMG_APP_NEW])
        self.assertEqual(calls[made + 1:made + 4], [["cp", NEW_CID + ":/app/docker/update.json", "-"],
                                                    ["cp", NEW_CID + ":/app/compose.release.yaml", "-"], ["rm", "-f", "-v", NEW_CID]])
        self.assertFalse([a for a in calls if a[0] in ("run", "start")])
        self.setUp()
        self.site.fake.on(f"cp {NEW_CID}:/app/compose.release.yaml -", code=1)
        self.stops(self.r.prepare, self.u.F_READ.format(what="its compose file", to="9.0.1", code=1))
        self.assertIn(["rm", "-f", "-v", NEW_CID], self.calls(), "removed, the cp failing")

    def test_odd_files_from_the_image_are_refused(self):
        u = self.u
        words = u.F_READ.format(what="its compose file", to="9.0.1", code=0)
        for what, tar in (("two members", {"compose.release.yaml": release("9.0.1"), "more": "x"}),
                          ("a link", {"compose.release.yaml": {"link": "/etc/passwd"}}),
                          ("another name", {"other.yaml": release("9.0.1")}),
                          ("300 KB", {"compose.release.yaml": release("9.0.1") + "#" * 300_000}),
                          ("no x-image", {"compose.release.yaml": re.sub(r"(?m)^x-image:.*\n", "", release("9.0.1"))}),
                          ("built", {"compose.release.yaml": release("9.0.1").replace("  setup:\n", "  setup:\n    build: .\n")})):
            with self.subTest(what):
                self.setUp()
                self.site.fake.on(f"cp {NEW_CID}:/app/compose.release.yaml -", tar=tar)
                self.stops(self.r.prepare, words)
        self.setUp()
        self.site.fake.on(f"cp {NEW_CID}:/app/docker/update.json -", tar={"update.json": "{}" + " " * 17000})
        self.stops(self.r.prepare, u.F_READ.format(what="its update rules (docker/update.json)", to="9.0.1", code=0))


R0, R1 = release("9.0.0"), release("9.0.1")
R1X, EDITED = R1 + "# 9.0.1\n", R0 + "# mine\n"


class Compose(Runs):
    """(R12, R13; design §5.4, owner questions 4 and 8) The compose file: left, replaced by the new image's own, or
    refused; then the candidate, read by compose with the new version written in, must bring Sanguity's two checked
    images and nothing it doesn't have."""

    def test_normalize(self):
        n = self.u.normalize
        self.assertEqual(n("a\r\nimage: x:${SANGUITY_VERSION:-9.0.0}\r\n"), "a\nimage: x:${SANGUITY_VERSION:-}\n")
        self.assertEqual(n("x:${SANGUITY_VERSION:-latest}"), n("x:${SANGUITY_VERSION:-}"))
        self.assertEqual(n("x:${OTHER:-9.0.0}"), "x:${OTHER:-9.0.0}")

    def test_the_four_cases(self):
        decide = self.u.decide
        for (host, old, new), want in (((R0, R0, R1X), "replace"), ((R0, R0, R1), "leave"), ((EDITED, R0, R1), "leave"),
                                       ((EDITED, R0, R1X), None), ((R0.replace("\n", "\r\n"), R0, R1X), "replace"),
                                       ((R1X, None, R1X), "leave"), ((R0, None, R1X), None)):
            with self.subTest(host=host[-12:], old=old and old[-12:], new=new[-12:]):
                self.assertEqual(decide(host, old, new), want)
        # in the runner: refused before any candidate is read, nothing written
        u = self.u
        for what, change, words in (("edited", lambda site: put(site.compose, EDITED, 0o644), u.F_EDITED.format(to="9.0.1")),
                                    ("the old one unreadable", lambda site: site.fake.on(f"cp {OLD_CID}:/app/compose.release.yaml -", code=1),
                                     u.F_OLD_UNREADABLE.format(**{"from": "9.0.0"}))):
            with self.subTest(what):
                self.setUp()
                change(self.site)
                before = self.site.tree()
                self.stops(self.r.prepare, words)
                self.assertEqual(self.calls("compose"), [])
                self.assertEqual(self.site.tree(), before)
                self.assertEqual(os.listdir(self.scratch), [])
        self.setUp()
        self.assertIsNone(said(self.r.prepare)[0])
        self.assertEqual((self.r.decision, self.stages()[-1]), ("replace", ("ready_for_backup", "Waiting for the backup")))

    def test_candidate_images(self):
        u = self.u
        seen = os.path.join(temp(self), "env.json")
        self.site.images([f"{IMAGE}:9.0.1", f"{IMAGE}-updater:9.0.1", "caddy:2"], envfile=seen)
        self.assertIsNone(said(self.r.prepare)[0])
        with open(seen, encoding="utf-8") as f:
            self.assertEqual(json.load(f).get("SANGUITY_VERSION"), "9.0.1")
        candidate = os.path.join(self.scratch, f"candidate-{RUN[:8]}.yaml")
        for a in self.calls("compose"):
            self.assertEqual(a[a.index("-f") + 1], candidate)
        self.assertEqual(os.listdir(self.scratch), [], "the candidate removed")
        self.assertEqual([a[-1] for a in self.calls("image") if a[3] == "{{.Id}}"], [IMAGE + ":9.0.1", IMAGE + "-updater:9.0.1", "caddy:2"])
        other = u.F_OTHER_IMAGES.format(to="9.0.1")
        for names, words in (([f"{IMAGE}:9.0.1", f"{IMAGE}:9.0.0"], other),
                             ([f"{IMAGE}:9.0.1", f"{IMAGE}-updater:9.0.0"], other),
                             ([f"{IMAGE}:9.0.1", f"{IMAGE}@sha256:" + "9" * 64], other),
                             ([f"{IMAGE}-updater:9.0.1"], other),
                             ([f"{IMAGE}:9.0.1", "-x"], u.F_COMPOSE.format(to="9.0.1", code=0))):
            with self.subTest(names=names):
                self.setUp()
                self.site.images(names)
                self.stops(self.r.prepare, words)
                self.assertEqual(os.listdir(self.scratch), [], "the candidate removed")
        self.setUp()
        self.site.images([f"{IMAGE}:9.0.1", "caddy:2"])
        self.site.fake.on("image inspect --format {{.Id}} caddy:2", code=1)
        self.stops(self.r.prepare, u.F_NOT_LOCAL)
        self.setUp()
        self.site.fake.on("compose * config --images", code=14)
        self.stops(self.r.prepare, u.F_COMPOSE.format(to="9.0.1", code=14))

    def test_candidate_services_without_the_updater(self):
        u = self.u
        self.site.fake.on("compose * config --services", out="setup\napp\nweb\nreceiver\nupdater\nproxy\n")
        self.assertIsNone(said(self.r.prepare)[0])
        self.assertEqual(self.r.services, ["setup", "app", "web", "receiver", "proxy"])
        for out, words in (("setup\napp\nreceiver\nupdater\n", u.F_SERVICES.format(to="9.0.1")),
                           ("setup\napp\nweb\nreceiver\n--x\n", u.F_COMPOSE.format(to="9.0.1", code=0))):
            with self.subTest(out=out):
                self.setUp()
                self.site.fake.on("compose * config --services", out=out)
                self.stops(self.r.prepare, words)

    def test_the_compose_file_left_is_read_as_it_is(self):
        self.site.fake.on(f"cp {NEW_CID}:/app/compose.release.yaml -", tar={"compose.release.yaml": R1})
        self.assertIsNone(said(self.r.prepare)[0])
        self.assertEqual(self.r.decision, "leave")
        for a in self.calls("compose"):
            self.assertEqual(a[a.index("-f") + 1], self.site.compose)
        self.assertEqual(os.listdir(self.scratch), [])

    def test_an_override_pinning_a_version_is_refused(self):
        override = os.path.join(self.site.d, "compose.override.yaml")
        put(override, f"services:\n  app:\n    image: {IMAGE}:9.0.0\n", 0o644)
        self.site.labels[COMPOSE_LABEL + "project.config_files"] = self.site.compose + "," + override
        self.site.me()
        self.site.images([f"{IMAGE}:9.0.1", f"{IMAGE}:9.0.0", f"{IMAGE}-updater:9.0.1"])
        self.stops(self.r.prepare, self.u.F_OTHER_IMAGES.format(to="9.0.1"))
        (a,) = self.calls("compose")
        self.assertEqual([a[i + 1] for i, x in enumerate(a) if x == "-f"],
                         [os.path.join(self.scratch, f"candidate-{RUN[:8]}.yaml"), override])



class Stack(unittest.TestCase):
    def test_a_file_nested_too_deeply_is_left_unread_on_a_thread(self):
        """Its threads have a stack of its own choosing (as the app's, server/__init__.py), whatever the system gives."""
        d = tempfile.mkdtemp(prefix="sanguity-mailbox-")
        self.addCleanup(shutil.rmtree, d, True)
        code = ("import importlib.util, sys, threading\n"
                "threading.stack_size(1 << 20)\n"
                "spec = importlib.util.spec_from_file_location('u', sys.argv[1])\n"
                "u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)\n"
                "u.MAILBOX = sys.argv[2]\n"
                "open(sys.argv[2] + '/' + u.STATUS, 'w').write('[' * u.MOST)\n"
                "t = threading.Thread(target=lambda: print(u.read(u.STATUS), threading.stack_size() >> 20, flush=True))\n"
                "t.start(); t.join()")
        r = subprocess.run([sys.executable, "-c", code, os.path.join(ROOT, "docker", "updater.py"), d], capture_output=True, text=True,
                           timeout=60, env={**os.environ, "PUID": str(os.getuid()), "PGID": str(os.getgid())})
        self.assertEqual((r.returncode, r.stdout.splitlines()[-1:]), (0, ["None 4"]), r.stdout + r.stderr[-800:])
        self.assertIn("not JSON", r.stdout + r.stderr)


class Ticker(unittest.TestCase):
    """(R6, the carry-over) status.json written every STATUS_EVERY while the runner works, through any command, until
    an ending; the app's silences outlast every wait of the runner's."""

    def setUp(self):
        self.u = u = load()
        self.mbox = box(self, u)
        self.fake = Fake(self)
        self.docs = []
        real = u.write
        # weakened: each status.json written, recorded as it goes (the file holds only the last)
        patch = mock.patch.object(u, "write", side_effect=lambda n, d: self.docs.append(d) or real(n, d))
        patch.start()
        self.addCleanup(patch.stop)

    def test_status_is_written_while_a_command_runs(self):
        u = self.u
        # weakened: a 60-second tick made 0.05
        with mock.patch.object(u, "STATUS_EVERY", 0.05):
            s = u.Status(RUN)
            self.addCleanup(s.done.set)
            s.set("applying", "Starting Sanguity 9.0.1")
            self.fake.on("--version", sleep=3)   # 60 ticks' time: a busy machine gives the ticking thread its turn late
            self.assertEqual(u.docker(["--version"], 20)[0], 0)
        self.assertGreaterEqual(s.writes, 5)
        self.assertEqual({(d["state"], d["stage"], d["id"]) for d in self.docs}, {("applying", "Starting Sanguity 9.0.1", RUN)})

    def test_an_ending_stops_it(self):
        u = self.u
        # weakened: a 60-second tick made 0.02
        with mock.patch.object(u, "STATUS_EVERY", 0.02):
            s = u.Status(RUN)
            self.addCleanup(s.done.set)
            s.set("applying", "Starting Sanguity 9.0.1")
            until = time.monotonic() + 20   # a busy machine gives the ticking thread its turn late: waited for, not timed
            while s.writes <= 2 and time.monotonic() < until:
                time.sleep(0.02)
            self.assertGreater(s.writes, 2, "ticking")
            s.end("done")
            writes = s.writes
            time.sleep(0.3)
        self.assertEqual(s.writes, writes)
        with open(os.path.join(self.mbox, "status.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["state"], "done")

    def test_a_failed_write_stops_the_run_until_the_stop_then_is_logged(self):
        u = self.u
        s = u.Status(RUN)
        self.addCleanup(s.done.set)
        os.chmod(self.mbox, 0o770)   # (not as setup makes it: nothing is written)
        got, out = said(s.set, "preparing", "Starting the update")
        self.assertIsInstance(got, OSError)
        self.assertIn("updater: status.json couldn't be written\n", out)
        s.after_stop = True
        self.assertEqual(said(s.set, "applying", "Starting Sanguity 9.0.1"), (None, ""), "goes on; logged once")

    def test_through_the_rollback(self):
        """(R2-2) The ticker writes through the rollback's restore, then S_RB_UP before the old files are read and up
        runs, so update --end's 30 minutes never end a rollback that's alive; nothing after rolled_back."""
        u = self.u
        site = Site(self, u)
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        site.back()
        site.up_fails()
        site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", sleep=0.5)
        calls, writes = [], []
        real_docker, real_write = u.docker, u.write

        def docker(a, t, e=None, **k):
            at = time.monotonic()
            try:
                return real_docker(a, t, e, **k)
            finally:
                calls.append((a, at, time.monotonic(), site.read("status.json") if "config" in a else None))

        # weakened: spies (every call still runs), a 60-second tick made 0.05, the runner's /tmp at a temp folder, the
        # 2-second poll and the 2-minute wait made short, the record's owner this process's (the tests don't run as root)
        for patch in (mock.patch.object(u, "docker", side_effect=docker),
                      mock.patch.object(u, "write", side_effect=lambda n, d: (writes.append((time.monotonic(), d)) if n == "status.json" else None) or real_write(n, d)),
                      mock.patch.object(u, "STATUS_EVERY", 0.05), mock.patch.object(u, "SCRATCH", temp(self)),
                      mock.patch.object(u, "POLL", 0.01), mock.patch.object(u, "STARTED_WAIT", 0.3),
                      mock.patch.object(u, "RECORD_OWNER", os.getuid())):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(said(u.main, ["run", RUN, "--updater", CID])[0], 1)
        restore = next((s, e) for a, s, e, _ in calls if "restore" in a)
        during = [d for t, d in writes if restore[0] <= t <= restore[1]]
        self.assertGreaterEqual(len(during), 4)
        self.assertEqual({(d["state"], d["stage"]) for d in during},
                         {("rolling_back", u.S_RB_RESTORE.format(backup=BACKUP_FILE))})
        config = next(st for a, s, e, st in calls if "config" in a and s > restore[1])
        self.assertEqual((config["state"], config["stage"]), ("rolling_back", "Starting Sanguity 9.0.0 again"))
        ended = len(writes)
        self.assertEqual(writes[-1][1]["state"], "rolled_back")
        time.sleep(0.3)
        self.assertEqual(len(writes), ended, "no write after rolled_back")

    def test_the_apps_waits_outlast_the_runners(self):
        u = self.u
        names = protocol_of(os.path.join(ROOT, "server", "updater.py"))
        value = lambda n: value(names[n].id) if isinstance(names[n], ast.Name) else number(names[n])
        silent, quiet, applying = value("SILENT"), value("QUIET"), value("QUIET_APPLYING")
        self.assertEqual((silent, quiet, applying), (900, 900, 1800))
        self.assertLessEqual(u.STATUS_EVERY, 300)
        self.assertLess(u.STATUS_EVERY * 3, silent)
        self.assertEqual(u.TIMEOUT["up"], u.UP_WAIT + 300)
        self.assertLess(u.TIMEOUT["up"], applying)
        self.assertEqual(u.UP_WAIT, 1200)


def handed(**over):
    return {"protocol": 1, "id": RUN, "name": BACKUP_FILE, "schema": 74, "ok": True, "at": int(time.time()), **over}


class Commit(Runs):
    """(R5) The commit point: the backup taken only by the rename of backup.json to taken.json, read back; a cancel
    honoured before it and found after it."""

    def setUp(self):
        super().setUp()
        self.site.status("ready_for_backup", stage="Waiting for the backup")
        self.r.status.doc = None
        # weakened: the 2-second poll and the 4-hour wait made short
        for patch in (mock.patch.object(self.u, "POLL", 0.01), mock.patch.object(self.u, "BACKUP_WAIT_MOST", 5)):
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, name, **over):
        put(os.path.join(self.site.mbox, name), json.dumps(handed(**over) if name in ("backup.json", "withdrawn.json")
                                                           else {"protocol": 1, "id": RUN, "at": int(time.time()), **over}))

    def there(self, name):
        return os.path.lexists(os.path.join(self.site.mbox, name))

    def test_takes_the_backup_and_applies(self):
        self.put("backup.json")
        inode = os.stat(os.path.join(self.site.mbox, "backup.json")).st_ino
        self.assertIs(said(self.r.wait_for_backup)[0], True)
        self.assertFalse(self.there("backup.json"))
        self.assertEqual(os.stat(os.path.join(self.site.mbox, "taken.json")).st_ino, inode, "renamed, not copied")
        self.assertEqual((self.r.backup, self.r.schema), (BACKUP_FILE, 74))

    def test_cancel_before_the_backup_stands_down(self):
        before = self.site.tree()
        self.put("cancel.json")
        self.put("backup.json")
        self.assertIs(said(self.r.wait_for_backup)[0], False)
        self.assertEqual(self.site.read("status.json")["state"], "cancelled")
        self.assertTrue(self.there("backup.json"), "not taken")
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.site.tree(), before)

    def test_cancel_found_after_the_rename_stands_down(self):
        self.put("backup.json")
        real = os.rename

        def rename(a, b):
            real(a, b)
            self.put("cancel.json")

        # weakened: the app's cancel landing between the rename and the check
        with mock.patch.object(self.u.os, "rename", side_effect=rename):
            self.assertIs(said(self.r.wait_for_backup)[0], False)
        self.assertEqual(self.site.read("status.json")["state"], "cancelled")

    def test_withdrawn_is_never_applied(self):
        self.put("withdrawn.json")
        later = threading.Timer(0.2, self.put, ("cancel.json",))
        later.start()
        self.addCleanup(later.cancel)
        self.assertIs(said(self.r.wait_for_backup)[0], False)
        self.assertEqual(self.site.read("status.json")["state"], "cancelled")
        self.setUp()
        self.put("withdrawn.json")
        with mock.patch.object(self.u, "BACKUP_WAIT_MOST", 0.2):   # weakened: the 4-hour wait made short
            self.stops(self.r.wait_for_backup, self.u.F_BACKUP_WAIT)
        self.assertFalse(self.there("taken.json"))

    def test_backup_for_another_run_is_left(self):
        self.put("backup.json", id="1f0e0d0c-0b0a-4908-8706-050403020100")
        with mock.patch.object(self.u, "BACKUP_WAIT_MOST", 0.2):   # weakened: the 4-hour wait made short
            self.stops(self.r.wait_for_backup, self.u.F_BACKUP_WAIT)
        self.assertTrue(self.there("backup.json"))
        self.assertFalse(self.there("taken.json"))

    def test_taken_read_back(self):
        self.put("backup.json")
        elsewhere = os.path.join(temp(self), "taken.json")
        put(elsewhere, json.dumps(handed()))

        def rename(a, b):
            os.remove(a)
            os.symlink(elsewhere, b)

        # weakened: a link where taken.json should be, as if put there between the rename and the read
        with mock.patch.object(self.u.os, "rename", side_effect=rename):
            self.stops(self.r.wait_for_backup, self.u.F_TAKEN_ODD)
        self.assertIsNone(self.r.backup)

    def test_a_rename_refused(self):
        self.put("backup.json")
        # weakened: the folder refusing the rename
        with mock.patch.object(self.u.os, "rename", side_effect=PermissionError(13, "Permission denied")):
            self.stops(self.r.wait_for_backup, self.u.F_RENAME)
        self.assertTrue(self.there("backup.json"))



NOTE = b"# the version this install runs, written by the one-click update (#1598)"


class Env(unittest.TestCase):
    """(R14, R15) .env's SANGUITY_VERSION lines, every other byte kept; a project file written in place with its mode
    and owner, fsynced; the copies before; a link never followed."""

    def setUp(self):
        self.u = load()
        self.d = temp(self, 0o755)
        self.env = os.path.join(self.d, ".env")

    def test_the_version_lines(self):
        edit = self.u.env_edit
        for data, want in ((b"PUID=1\nSANGUITY_VERSION=9.0.0\nX=1\n", b"PUID=1\nSANGUITY_VERSION=9.0.1\nX=1\n"),
                           (b"  export SANGUITY_VERSION = 9.0.0\r\n", b"  export SANGUITY_VERSION=9.0.1\r\n"),
                           (b"SANGUITY_VERSION=1\nA=2\n\tSANGUITY_VERSION=2", b"SANGUITY_VERSION=9.0.1\nA=2\n\tSANGUITY_VERSION=9.0.1"),
                           (b"# SANGUITY_VERSION=1.0.0\nSANGUITY_VERSION_X=1\nSANGUITY_VERSION=9.0.0\n",
                            b"# SANGUITY_VERSION=1.0.0\nSANGUITY_VERSION_X=1\nSANGUITY_VERSION=9.0.1\n"),
                           (b"PUID=1\n", b"PUID=1\n" + NOTE + b"\nSANGUITY_VERSION=9.0.1\n"),
                           (b"A=1\r\nB=2", b"A=1\r\nB=2\r\n" + NOTE + b"\r\nSANGUITY_VERSION=9.0.1\r\n"),
                           (b"", NOTE + b"\nSANGUITY_VERSION=9.0.1\n"),
                           (b"A=1\rSANGUITY_VERSION=9.0.0\n", b"A=1\rSANGUITY_VERSION=9.0.0\n" + NOTE + b"\nSANGUITY_VERSION=9.0.1\n")):
            with self.subTest(data=data):
                self.assertEqual(edit(data, "9.0.1"), want)
        mine = f"{SECRET}\n# café\n\n\tTAB=1 \nSANGUITY_VERSION=9.0.0\nLAST=x".encode()
        self.assertEqual(edit(mine, "9.0.1"), mine.replace(b"SANGUITY_VERSION=9.0.0", b"SANGUITY_VERSION=9.0.1"))

    def test_write_like_keeps_mode_and_owner_and_fsyncs(self):
        u = self.u
        put(self.env, "A=1\n", 0o640)
        data, st = u.read_plain(self.env)
        order, synced = [], []
        real_fsync, real_fchmod, real_fchown = os.fsync, os.fchmod, os.fchown

        def fsync(fd):
            synced.append(os.fstat(fd).st_ino)
            return real_fsync(fd)

        # weakened: spies, each calling the real one: what is fsynced, and fchmod before fchown
        with mock.patch.object(u.os, "fsync", side_effect=fsync), \
                mock.patch.object(u.os, "fchmod", side_effect=lambda fd, m: order.append("fchmod") or real_fchmod(fd, m)), \
                mock.patch.object(u.os, "fchown", side_effect=lambda fd, a, b: order.append("fchown") or real_fchown(fd, a, b)):
            u.write_like(self.env, b"A=2\n", st)
        after = os.stat(self.env)
        self.assertEqual((stat.S_IMODE(after.st_mode), after.st_uid, after.st_gid), (0o640, st.st_uid, st.st_gid))
        with open(self.env, "rb") as f:
            self.assertEqual(f.read(), b"A=2\n")
        self.assertEqual(order, ["fchmod", "fchown"])
        self.assertEqual(synced, [after.st_ino, os.stat(self.d).st_ino], "the file (its temp, renamed), then the folder")
        self.assertEqual(sorted(os.listdir(self.d)), [".env"])
        # weakened: the rename failing
        with mock.patch.object(u.os, "replace", side_effect=OSError(28, "No space left on device")):
            self.assertIsInstance(said(u.write_like, self.env, b"A=3\n", st)[0], OSError)
        with open(self.env, "rb") as f:
            self.assertEqual(f.read(), b"A=2\n")
        self.assertEqual(sorted(os.listdir(self.d)), [".env"])

    def test_copies(self):
        u = self.u
        put(self.env, f"A=1\n{SECRET}\n", 0o640)
        copy = self.env + ".before-update-9.0.0"
        put(copy, "an older copy\n", 0o600)
        u.copy_before(self.env, "9.0.0")
        with open(copy, "rb") as f, open(self.env, "rb") as g:
            self.assertEqual(f.read(), g.read())
        a, b = os.stat(copy), os.stat(self.env)
        self.assertEqual((stat.S_IMODE(a.st_mode), a.st_uid, a.st_gid), (stat.S_IMODE(b.st_mode), b.st_uid, b.st_gid))
        os.remove(copy)
        target = os.path.join(temp(self), "elsewhere")
        put(target, "not this\n")
        os.symlink(target, copy)
        data, st = u.copy_before(self.env, "9.0.0")
        self.assertFalse(os.path.islink(copy))
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "not this\n")
        with open(self.env, "rb") as f:
            self.assertEqual(data, f.read())

    def test_links_are_refused(self):
        u = self.u
        target = os.path.join(temp(self), "elsewhere")
        put(target, "A=1\n")
        os.symlink(target, self.env)
        got, _ = said(u.read_plain, self.env)
        self.assertIsInstance(got, u.Stop)
        self.assertEqual(got.words, u.W_NOT_PLAIN.format(name=".env"))
        os.remove(self.env)
        os.mkfifo(self.env)
        self.assertEqual(said(u.read_plain, self.env)[0].words, u.W_NOT_PLAIN.format(name=".env"))


class Applies(Runs):
    """A run past the commit point: prepared, the backup taken."""

    def setUp(self):
        super().setUp()
        self.marker = os.path.join(temp(self), "stopped")
        self.site.fake.on("compose * stop app web receiver", side={self.marker: "stopped"})

    def committed(self):
        self.assertIsNone(said(self.r.prepare)[0])
        put(os.path.join(self.site.mbox, "backup.json"), json.dumps(handed()))
        self.assertIs(said(self.r.wait_for_backup)[0], True)
        self.before = len(self.site.fake.calls())
        self.files = {n: self.text(n) for n in (".env", "compose.yaml")}

    def after(self):
        return self.site.fake.calls()[self.before:]

    def text(self, name):
        with open(os.path.join(self.site.d, name), "rb") as f:
            return f.read()


class Apply(Applies):
    """(Design §5.3 step 4) Sanguity stopped; copies of .env and the compose file; then the version written in."""

    def test_stop_then_copies_then_edits(self):
        self.committed()
        self.assertIs(said(self.r.apply)[0], True)
        d = self.site.d
        base = ["compose", "-p", "sanguity", "--project-directory", d, "-f", d + "/compose.yaml", "--env-file", d + "/.env"]
        cand = [*base[:5], "-f", os.path.join(self.scratch, f"candidate-{RUN[:8]}.yaml"), *base[7:]]
        self.assertEqual(self.after()[:5], [   # the candidate read again, then the stop
            [*cand, "config", "--images"], ["image", "inspect", "--format", "{{.Id}}", IMAGE + ":9.0.1"],
            ["image", "inspect", "--format", "{{.Id}}", IMAGE + "-updater:9.0.1"], [*cand, "config", "--services"],
            [*base, "stop", "app", "web", "receiver"]])
        self.assertEqual([x for x in self.stages() if x[0] == "applying"],
                         [("applying", "Stopping Sanguity 9.0.0"), ("applying", "Keeping copies of .env and compose.yaml"),
                          ("applying", "Writing Sanguity 9.0.1 into .env and compose.yaml")])
        for n in (".env", "compose.yaml"):
            self.assertEqual(self.text(n + ".before-update-9.0.0"), self.files[n])
        self.assertEqual(self.text(".env"), self.files[".env"].replace(b"SANGUITY_VERSION=9.0.0", b"SANGUITY_VERSION=9.0.1"))
        self.assertEqual(self.text("compose.yaml"), R1X.encode())
        stopped = os.stat(self.marker).st_mtime_ns
        for n in (".env", "compose.yaml", ".env.before-update-9.0.0", "compose.yaml.before-update-9.0.0"):
            self.assertGreaterEqual(os.stat(os.path.join(d, n)).st_mtime_ns, stopped, n)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, ".env")).st_mode), 0o640)

    def test_left_compose_is_untouched(self):
        self.site.fake.on(f"cp {NEW_CID}:/app/compose.release.yaml -", tar={"compose.release.yaml": R1})
        self.committed()
        before = os.stat(self.site.compose).st_mtime_ns
        self.assertIs(said(self.r.apply)[0], True)
        self.assertEqual(self.r.decision, "leave")
        self.assertEqual((self.text("compose.yaml"), os.stat(self.site.compose).st_mtime_ns), (self.files["compose.yaml"], before))
        self.assertEqual(self.text("compose.yaml.before-update-9.0.0"), self.files["compose.yaml"])
        self.assertEqual(self.stages()[-1], ("applying", "Writing Sanguity 9.0.1 into .env"))

    def test_files_that_changed_kind_are_refused_before_the_stop(self):
        u = self.u
        self.committed()
        os.remove(self.site.env)
        os.symlink(os.path.join(temp(self), "elsewhere"), self.site.env)
        got = said(self.r.apply)[0]
        self.assertIsInstance(got, u.Stop)
        self.assertEqual(got.words, u.F_FILES.format(why=u.W_NOT_PLAIN.format(name=".env")))
        self.assertEqual(self.after(), [], "not stopped")

    def test_a_compose_file_edited_while_waiting_is_never_overwritten(self):
        u = self.u
        self.committed()
        put(self.site.compose, EDITED, 0o644)
        got = said(self.r.apply)[0]
        self.assertIsInstance(got, u.Stop)
        self.assertEqual(got.words, u.F_EDITED.format(to="9.0.1"))
        self.assertEqual(self.after(), [], "not stopped")
        self.assertEqual(self.text("compose.yaml"), EDITED.encode())

    def test_an_override_edited_while_waiting_is_checked_again(self):
        """The compose files read by compose again just before the stop: an override that now pins web to a version of
        its own is refused, and nothing is stopped."""
        u = self.u
        override = os.path.join(self.site.d, "compose.override.yaml")
        put(override, "services:\n  web:\n    environment:\n      TZ: UTC\n", 0o644)
        self.site.labels[COMPOSE_LABEL + "project.config_files"] = self.site.compose + "," + override
        self.site.me()
        self.committed()
        put(override, f"services:\n  web:\n    image: {IMAGE}:8.9.0\n", 0o644)
        self.site.images([f"{IMAGE}:9.0.1"] * 3 + [f"{IMAGE}:8.9.0", f"{IMAGE}-updater:9.0.1"])
        got = said(self.r.apply)[0]
        self.assertIsInstance(got, u.Stop)
        self.assertEqual(got.words, u.F_OTHER_IMAGES.format(to="9.0.1"))
        compose = [a[a.index("--env-file") + 2:] for a in self.after() if a[0] == "compose"]
        self.assertEqual(compose, [["config", "--images"]], "the candidate read again, and nothing stopped")
        self.assertEqual({n: self.text(n) for n in (".env", "compose.yaml")}, self.files)

    def test_an_edit_while_waiting_is_kept_when_the_release_leaves_the_compose_file(self):
        """Decided again just before the stop: a compose file edited during the wait, which this release doesn't change
        (\"leave\"), is applied: only .env written, the edit kept."""
        self.site.fake.on(f"cp {NEW_CID}:/app/compose.release.yaml -", tar={"compose.release.yaml": R1})
        self.committed()
        put(self.site.compose, EDITED, 0o644)
        self.assertIs(said(self.r.apply)[0], True)
        self.assertEqual(self.r.decision, "leave")
        self.assertEqual(self.text("compose.yaml"), EDITED.encode())
        self.assertEqual(self.text(".env"), self.files[".env"].replace(b"SANGUITY_VERSION=9.0.0", b"SANGUITY_VERSION=9.0.1"))

class Record(Applies):
    """(R1) runner.json, the runner's record of how far the run got: written before each step it records (so it never
    understates), root's, never handed to PUID, read only while root's."""

    def record(self):
        try:
            with open(os.path.join(self.site.mbox, "runner.json"), encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None

    def test_written_before_each_step(self):
        u = self.u
        self.site.whole()
        seen, edits = [], []
        real_docker, real_write_like = u.docker, u.write_like
        # weakened: spies; every call still runs: the record as it is at each docker call and at each write of a file of D
        for patch in (mock.patch.object(u, "docker", side_effect=lambda a, t, e=None, **k: seen.append((a, self.record())) or real_docker(a, t, e, **k)),
                      mock.patch.object(u, "write_like", side_effect=lambda p, d, st: edits.append((p, self.record())) or real_write_like(p, d, st)),
                      mock.patch.object(u, "POLL", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(said(self.r.go)[0], "done")
        at_stop = next(rec for a, rec in seen if a[-4:] == ["stop", "app", "web", "receiver"])
        self.assertEqual({k: at_stop[k] for k in ("copied", "edited", "up_started", "rolling_back", "ended")},
                         dict.fromkeys(("copied", "edited", "up_started", "rolling_back", "ended"), False))
        self.assertEqual({k: v for k, v in at_stop.items() if k not in ("copied", "edited", "up_started", "rolling_back", "ended", "at")},
                         {"protocol": 1, "id": RUN, "from": "9.0.0", "to": "9.0.1", "backup": BACKUP_FILE, "schema": 74,
                          "replaced": True, "old_app": IMG_APP, "new_app": IMG_APP_NEW,
                          "services": ["setup", "app", "web", "receiver"], "recoveries": 0})
        at_up = next(rec for a, rec in seen if "--wait" in a)
        self.assertEqual((at_up["copied"], at_up["edited"], at_up["up_started"], at_up["ended"]), (True, True, True, False))
        self.assertIs(self.record()["ended"], True)
        first_edit = next(rec for p, rec in edits if ".before-update-" not in p)   # (the copies are written first)
        self.assertEqual((first_edit["copied"], first_edit["edited"], first_edit["up_started"]), (True, True, False))
        self.assertTrue(all(rec is None or not rec["edited"] for p, rec in edits if ".before-update-" in p))

    def test_root_only(self):
        u = self.u
        self.site.whole()
        chowned = []
        real_fchown = os.fchown
        # weakened: a spy on fchown, and the 2-second poll made short; every call still runs
        for patch in (mock.patch.object(u.os, "fchown", side_effect=lambda fd, a, b: chowned.append(os.readlink(f"/proc/self/fd/{fd}")) or real_fchown(fd, a, b)),
                      mock.patch.object(u, "POLL", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(said(self.r.go)[0], "done")
        path = os.path.join(self.site.mbox, "runner.json")
        st = os.stat(path)
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_uid), (0o600, u.RECORD_OWNER))
        self.assertEqual([c for c in chowned if ".runner.json." in c], [], "never handed to PUID")
        self.assertTrue([c for c in chowned if ".status.json." in c], "(the spy sees the others)")
        self.assertEqual(u.read("runner.json")["id"], RUN)
        # weakened: the record's owner made another uid than this process's
        with mock.patch.object(u, "RECORD_OWNER", os.getuid() + 1):
            got, out = said(u.read, "runner.json")
        self.assertIsNone(got)
        self.assertEqual(out, "updater: runner.json left unread (another owner)\n")
        good = self.record()
        for reason, doc in (("unknown keys", {**good, "extra": 1}),
                            ("a value of the wrong kind", {**good, "services": ["setup", "app", "receiver", "x"]}),
                            ("a value of the wrong kind", {**good, "services": ["setup", "app", "web", "receiver", "updater"]}),
                            ("a value of the wrong kind", {**good, "services": ["setup", "app", "web", "receiver", "app"]}),
                            ("a value of the wrong kind", {**good, "old_app": "sha256:x"}),
                            ("a value of the wrong kind", {**good, "ended": 0}),
                            ("missing keys", {k: v for k, v in good.items() if k != "recoveries"})):
            with self.subTest(reason=reason, doc=doc):
                put(path, json.dumps(doc))
                got, out = said(u.read, "runner.json")
                self.assertIsNone(got)
                self.assertEqual(out, f"updater: runner.json left unread ({reason})\n")
                u.forget("unread")

    def test_a_record_that_cant_be_written_before_the_stop_changes_nothing(self):
        u = self.u
        self.committed()
        before = self.site.tree()
        real = u.write

        def write(name, doc):
            if name == "runner.json":
                raise OSError(28, "No space left on device")
            return real(name, doc)

        # weakened: the record's write failing (a full disk); the others as they are
        with mock.patch.object(u, "write", side_effect=write):
            got = said(self.r.apply)[0]
        self.assertIsInstance(got, u.Stop)
        self.assertEqual(got.words, u.F_RECORD)
        self.assertEqual([a for a in self.after() if "stop" in a], [], "not stopped")
        self.assertEqual(self.site.tree(), before)
        self.assertEqual(said(self.r.failed, got.words)[0], "failed")
        st = self.site.read("status.json")
        self.assertEqual((st["state"], st["message"]), ("failed", u.F_RECORD))

    def test_a_record_that_cant_be_written_later_goes_back(self):
        u = self.u
        self.site.whole()
        self.site.back()
        self.committed()
        env_at = os.stat(self.site.env).st_mtime_ns
        real = u.write

        def write(name, doc):
            if name == "runner.json" and doc["edited"] and not doc["rolling_back"]:
                raise OSError(28, "No space left on device")
            return real(name, doc)

        # weakened: the record's write before the edit failing (a full disk); the others as they are
        with mock.patch.object(u, "write", side_effect=write), mock.patch.object(u, "POLL", 0.01):
            self.assertIs(said(self.r.apply)[0], False)
        st = self.site.read("status.json")
        self.assertEqual(st["state"], "rolled_back")
        self.assertEqual(st["message"], u.ROLLED_BACK_FILES.format(why=u.A_RECORD, to="9.0.1", **{"from": "9.0.0"}))
        self.assertEqual((self.text(".env"), os.stat(self.site.env).st_mtime_ns), (self.files[".env"], env_at), ".env untouched")


class GoBack(Applies):
    """(R2-R6, design §5.5) Once Sanguity was stopped, a failure goes back: stopped, the files put back, the backup
    restored once the new version may have started, the version before started and checked; rolled_back, saying why."""

    def setUp(self):
        super().setUp()
        self.site.whole()
        self.site.back()
        # weakened: the 2-second poll and the 2-minute wait for started.json made short
        for patch in (mock.patch.object(self.u, "POLL", 0.01), mock.patch.object(self.u, "STARTED_WAIT", 0.3)):
            patch.start()
            self.addCleanup(patch.stop)
        self.before_files = {n: self.text(n) for n in (".env", "compose.yaml")}

    def base(self):
        d = self.site.d
        return ["compose", "-p", "sanguity", "--project-directory", d, "-f", d + "/compose.yaml", "--env-file", d + "/.env"]

    def run_main(self):
        return said(self.u.main, ["run", RUN, "--updater", CID])

    def back_stages(self):
        out = []
        for x in self.stages():
            if x[0] in ("rolling_back", "rolled_back", "stuck") and (not out or out[-1] != x):
                out.append(x)
        return out

    def restores(self):
        return [a for a in self.calls("compose") if "restore" in a]

    def test_after_up_restores(self):
        u = self.u
        self.site.up_fails()
        code, out = self.run_main()
        self.assertEqual(code, 1)
        st = self.site.read("status.json")
        self.assertEqual(self.back_stages(), [
            ("rolling_back", "Stopping Sanguity to go back to 9.0.0"),
            ("rolling_back", "Putting back .env and compose.yaml as they were"),
            ("rolling_back", "Putting back the data as it was just before the update (" + BACKUP_FILE + ")"),
            ("rolling_back", "Starting Sanguity 9.0.0 again"), ("rolling_back", "Checking that Sanguity 9.0.0 started"),
            ("rolled_back", "Checking that Sanguity 9.0.0 started")])
        self.assertEqual(st["state"], "rolled_back")
        self.assertEqual(st["message"], u.ROLLED_BACK_RESTORED.format(why=u.A_UP.format(to="9.0.1", code=1),
                                                                      backup=BACKUP_FILE, **{"from": "9.0.0"}))
        self.assertEqual({n: self.text(n) for n in (".env", "compose.yaml")}, self.before_files)
        self.assertEqual(stat.S_IMODE(os.stat(self.site.env).st_mode), 0o640)
        self.assertEqual(self.restores(), [[*self.base(), "run", "--rm", "--no-deps", "-T", "app", "python", "-m",
                                            "server.manage", "restore", "--rollback", "/backups/" + BACKUP_FILE, "--yes"]])
        self.assertEqual([a for a in self.calls() if a[-1] == "updater"], [], "the updater never updated on a rollback")
        self.assertIn("updater run 0f0e0d0c: rolled_back: " + st["message"] + "\n", out)
        self.assertNotIn("Traceback", out)

    def test_the_files_put_back_keep_mode_and_owner(self):
        os.chmod(self.site.compose, 0o640)
        self.before_files = {n: self.text(n) for n in (".env", "compose.yaml")}
        before = {n: os.stat(os.path.join(self.site.d, n)) for n in (".env", "compose.yaml")}
        self.site.up_fails()
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual({n: self.text(n) for n in (".env", "compose.yaml")}, self.before_files)
        for n, st in before.items():
            now = os.stat(os.path.join(self.site.d, n))
            self.assertEqual((stat.S_IMODE(now.st_mode), now.st_uid, now.st_gid),
                             (stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid), n)
        self.assertEqual(self.text(".env.before-update-9.0.0"), self.before_files[".env"], "the copy kept")

    def test_before_up_no_restore(self):
        u = self.u
        real, failed = u.write_like, []

        def write_like(path, data, st):
            if path == self.site.compose and not failed:
                failed.append(path)
                raise OSError(28, "No space left on device")
            return real(path, data, st)

        # weakened: the compose file's first write failing (a full disk)
        with mock.patch.object(u, "write_like", side_effect=write_like):
            code, out = self.run_main()
        st = self.site.read("status.json")
        why = u.A_WRITE.format(name="compose.yaml", error="No space left on device")
        self.assertEqual((code, st["state"]), (1, "rolled_back"))
        self.assertEqual(st["message"], u.ROLLED_BACK_FILES.format(why=why, to="9.0.1", **{"from": "9.0.0"}))
        self.assertTrue(st["message"].startswith(why))
        self.assertEqual(self.restores(), [])
        self.assertEqual([a for a in self.calls() if a[:2] == ["ps", "-a"] or a[0] == "logs"], [], "no tail")
        self.assertEqual({n: self.text(n) for n in (".env", "compose.yaml")}, self.before_files)

    def test_each_failure_goes_back(self):
        u = self.u
        up = "compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver"
        printenv = "compose * exec -T app printenv SANGUITY_IMAGE_VERSION"

        def timed_out(site):
            site.fake.on(up, sleep=5)
            # weakened: up's 25 minutes made 2 s (the old version's up, answered at once, within it)
            patch = mock.patch.dict(self.u.TIMEOUT, {"up": 2})
            patch.start()
            self.addCleanup(patch.stop)

        for what, change, why in (
                ("up failed", lambda site: site.fake.on(up, code=1), u.A_UP.format(to="9.0.1", code=1)),
                ("up past its time", timed_out, u.A_UP.format(to="9.0.1", code=-1)),
                ("the old version", lambda site: site.fake.on(printenv, out="9.0.0\n"), u.A_VERSION.format(version="9.0.0", to="9.0.1")),
                ("words, not a version", lambda site: site.fake.on(printenv, out="x;rm\n"),
                 u.A_VERSION.format(version="another version", to="9.0.1")),
                ("the old image", lambda site: site.fake.on(up, after=[]), u.A_IMAGE),
                ("no started.json", lambda site: site.fake.on(up, after=[rule(
                    f"inspect --type container --format {u.APP_FORMAT} {APP_CID}",
                    out=json.dumps({"image": IMG_APP_NEW, "name": IMAGE + ":9.0.1", "mounts": APP_MOUNTS}))]), u.A_STARTED.format(to="9.0.1"))):
            with self.subTest(what):
                self.setUp()
                change(self.site)
                code, out = self.run_main()
                st = self.site.read("status.json")
                self.assertEqual((code, st["state"]), (1, "rolled_back"), st["message"])
                self.assertEqual(st["message"], self.u.ROLLED_BACK_RESTORED.format(why=why, backup=BACKUP_FILE, **{"from": "9.0.0"}))
                self.assertEqual(len(self.restores()), 1)
                self.assertEqual({n: self.text(n) for n in (".env", "compose.yaml")}, self.before_files)

    def test_a_failed_stop_goes_back(self):
        u = self.u
        self.site.back(first_stop=1)
        self.committed()
        before = self.site.tree()
        self.assertIs(said(self.r.apply)[0], False)
        st = self.site.read("status.json")
        why = u.A_STOP.format(code=1, **{"from": "9.0.0"})
        self.assertEqual(st["state"], "rolled_back")
        self.assertEqual(st["message"], u.ROLLED_BACK_FILES.format(why=why, to="9.0.1", **{"from": "9.0.0"}))
        self.assertEqual(self.site.tree(), before, "no file in D written")
        self.assertEqual(self.r.ending, "rolled_back")
        self.assertEqual(self.restores(), [])
        self.setUp()
        u = self.u
        self.site.back(first_stop=1, second_stop=1)   # its own stop failing too: stuck (R7)
        self.committed()
        self.assertIs(said(self.r.apply)[0], False)
        st = self.site.read("status.json")
        self.assertEqual(st["state"], "stuck")
        self.assertIn(u.B_STOP.format(code=1), st["message"])
        self.assertEqual(len([a for a in self.after() if "stop" in a]), 2, "the rollback's stop never retried")
        # (owner OK 2026-12-18) no copies were made, and Sanguity may not have stopped: the words say only what's true
        self.assertNotIn("put back", st["message"])
        self.assertIn(" Sanguity couldn't be stopped (exit 1). Sanguity may still be running. To go back by hand, in the "
                      "install's folder: run docker compose stop, then run docker compose up -d. "
                      "DATA_DIR/updater/WHAT-HAPPENED.txt says the same.", st["message"])
        self.assertNotIn("Sanguity was stopped", st["message"])
        with open(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual([x for x in text.splitlines() if x.lstrip().startswith("cp ")], [], "no cp line")
        self.assertIn("\n  docker compose stop\n  docker compose up -d\n\nThen sign in", text)

    def test_the_old_version_is_checked(self):
        for what, kw, why in (("9.0.1 still", {"version": None}, lambda u: u.B_VERSION.format(version="9.0.1", **{"from": "9.0.0"})),
                              ("the new image", {"image": IMG_APP_NEW}, lambda u: u.B_IMAGE),
                              ("no started.json", {"started": False}, lambda u: u.B_STARTED.format(**{"from": "9.0.0"}))):
            with self.subTest(what):
                self.setUp()
                self.site.back(**kw)
                self.site.up_fails()
                code, out = self.run_main()
                st = self.site.read("status.json")
                self.assertEqual((code, st["state"], st["stage"]), (1, "stuck", "Checking that Sanguity 9.0.0 started"))
                self.assertIn(why(self.u), st["message"])

    def test_the_up_list_is_the_old_files(self):
        d, scratch = self.site.d, self.scratch
        self.site.fake.on(f"compose * -f {scratch}/* config --services", out="setup\napp\nweb\nreceiver\nextra\nupdater\n",
                          side={os.path.join(self.site.mbox, "backup.json"): json.dumps(handed())})
        # active compose file is the new one (with extra) during go_back's stop, then the old one (without extra) for up
        self.site.fake.on(f"compose * -f {d}/compose.yaml * config --services",
                          out="setup\napp\nweb\nreceiver\nextra\nupdater\n",
                          after=[rule(f"compose * -f {d}/compose.yaml * config --services",
                                      out="setup\napp\nweb\nreceiver\nupdater\n")])
        self.site.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver extra", code=1)
        code, out = self.run_main()
        self.assertEqual((code, self.site.read("status.json")["state"]), (1, "rolled_back"))
        stops = [a[a.index("stop"):] for a in self.calls("compose") if "stop" in a]
        self.assertEqual(stops, [["stop", "app", "web", "receiver"], ["stop", "app", "web", "receiver", "extra"]])
        ups = [a[a.index("--no-build") + 1:] for a in self.calls("compose") if "--wait" in a]
        self.assertEqual(ups, [["setup", "app", "web", "receiver", "extra"], ["setup", "app", "web", "receiver"]])

    def test_stop_services_handles_single_file_services_and_orphans(self):
        d, scratch = self.site.d, self.scratch
        old_orphan = "d" * 64
        new_orphan = "e" * 64
        setup_cid = "f" * 64
        ps_pat = 'ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.oneoff=False *'
        self.site.fake.on(f"compose * -f {scratch}/* config --services",
                          out="setup\napp\nweb\nreceiver\nci-new-only\nupdater\n",
                          side={os.path.join(self.site.mbox, "backup.json"): json.dumps(handed())})
        # go_back sees new compose (ci-new-only, no ci-old-only); stuck sees old compose (ci-old-only, no ci-new-only)
        self.site.fake.on(f"compose * -f {d}/compose.yaml * config --services",
                          out="setup\napp\nweb\nreceiver\nci-new-only\nupdater\n",
                          after=[rule(f"compose * -f {d}/compose.yaml * config --services",
                                      out="setup\napp\nweb\nreceiver\nci-old-only\nupdater\n")])
        self.site.fake.on(f"compose * -f {d}/compose.yaml.before-update-9.0.0 * config --services",
                          out="setup\napp\nweb\nreceiver\nci-old-only\nupdater\n")
        # real Compose v2 fails if stop names a service absent from the active compose file
        self.site.fake.on("compose * stop *ci-old-only*", code=1,
                          after=[rule("compose * stop *ci-new-only*", code=1)])
        self.site.fake.on(ps_pat,
                          out=f"{APP_CID} app\n{CID} updater\n{setup_cid} setup\n{old_orphan} ci-old-only\n",
                          after=[rule(ps_pat, out=f"{APP_CID} app\n{CID} updater\n{setup_cid} setup\n{new_orphan} ci-new-only\n")])
        self.site.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver ci-new-only", code=1)
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        code, out = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("Sanguity was stopped.", st["message"])
        self.assertNotIn("Sanguity may still be running.", st["message"])
        stops = [a[a.index("stop"):] for a in self.calls("compose") if "stop" in a]
        self.assertEqual(stops, [
            ["stop", "app", "web", "receiver"],
            ["stop", "app", "web", "receiver", "ci-new-only"],
            ["stop", "app", "web", "receiver", "ci-old-only"],
        ])
        orphan_stops = [a for a in self.calls() if a[0] == "stop"]
        self.assertEqual(orphan_stops, [["stop", old_orphan], ["stop", new_orphan]])

    def test_stop_services_ps_failure_reports_may_still_be_running(self):
        ps_pat = 'ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.oneoff=False *'
        self.site.up_fails()
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        self.site.fake.on(ps_pat, code=0, after=[rule(ps_pat, code=1)])
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("Sanguity may still be running.", st["message"])
        self.assertNotIn("Sanguity was stopped.", st["message"])

    def test_stop_services_orphan_stop_failure_reports_may_still_be_running(self):
        new_orphan = "e" * 64
        scratch = self.scratch
        ps_pat = 'ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.oneoff=False *'
        self.site.fake.on(f"compose * -f {scratch}/* config --services",
                          out="setup\napp\nweb\nreceiver\nci-new-only\nupdater\n",
                          side={os.path.join(self.site.mbox, "backup.json"): json.dumps(handed())})
        self.site.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver ci-new-only", code=1)
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        self.site.fake.on(ps_pat, out="", after=[rule(ps_pat, out=f"{new_orphan} ci-new-only\n")])
        self.site.fake.on(f"stop {new_orphan}", code=1)
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("Sanguity may still be running.", st["message"])
        self.assertNotIn("Sanguity was stopped.", st["message"])

    def test_stop_services_never_stops_updater_or_setup(self):
        setup_cid = "f" * 64
        other_upd = "9" * 64
        ps_pat = 'ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.oneoff=False *'
        self.site.fake.on(ps_pat, out=f"{CID} ci-renamed\n{other_upd} updater\n{setup_cid} setup\n{APP_CID} app\n")
        self.site.inst = self.u.labels(CID)
        self.r.inst = self.site.inst
        self.r.services = ["setup", "app", "web", "receiver"]
        self.assertEqual(self.r.stop_services(), 0)
        self.assertEqual([a for a in self.calls() if a[0] == "stop"], [])

    def test_stop_services_falls_back_when_config_fails(self):
        self.site.inst = self.u.labels(CID)
        self.r.inst = self.site.inst
        self.r.services = ["setup", "app", "web", "receiver", "extra"]
        self.site.fake.on("compose * config --services", code=1)
        self.assertEqual(self.r.stop_services(), 0)
        stops = [a[a.index("stop"):] for a in self.calls("compose") if "stop" in a]
        self.assertEqual(stops, [["stop", "app", "web", "receiver", "extra"]])

    def test_stop_services_never_stops_foreign_project_container(self):
        d, scratch = self.site.d, self.scratch
        old_orphan = "d" * 64
        new_orphan = "e" * 64
        foreign = "8" * 64
        ps_pat = 'ps --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.oneoff=False *'
        self.site.fake.on(f"compose * -f {scratch}/* config --services",
                          out="setup\napp\nweb\nreceiver\nci-new-only\nupdater\n",
                          side={os.path.join(self.site.mbox, "backup.json"): json.dumps(handed())})
        self.site.fake.on(f"compose * -f {d}/compose.yaml * config --services",
                          out="setup\napp\nweb\nreceiver\nci-new-only\nupdater\n",
                          after=[rule(f"compose * -f {d}/compose.yaml * config --services",
                                      out="setup\napp\nweb\nreceiver\nci-old-only\nupdater\n")])
        self.site.fake.on(f"compose * -f {d}/compose.yaml.before-update-9.0.0 * config --services",
                          out="setup\napp\nweb\nreceiver\nci-old-only\nupdater\n")
        self.site.fake.on(ps_pat,
                          out=f"{APP_CID} app\n{old_orphan} ci-old-only\n{foreign} tunnel\n",
                          after=[rule(ps_pat, out=f"{APP_CID} app\n{new_orphan} ci-new-only\n{foreign} tunnel\n")])
        self.site.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver ci-new-only", code=1)
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("Sanguity was stopped.", st["message"])
        orphan_stops = [a for a in self.calls() if a[0] == "stop"]
        self.assertEqual(orphan_stops, [["stop", old_orphan], ["stop", new_orphan]])
        self.assertFalse(any(foreign in a for a in orphan_stops), orphan_stops)

    def test_stop_services_old_copy_config_failure_reports_may_still_be_running(self):
        d = self.site.d
        self.site.up_fails()
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        self.site.fake.on(f"compose * -f {d}/compose.yaml.before-update-9.0.0 * config --services", code=0,
                          after=[rule(f"compose * -f {d}/compose.yaml.before-update-9.0.0 * config --services", code=1)])
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("Sanguity may still be running.", st["message"])
        self.assertNotIn("Sanguity was stopped.", st["message"])

    def test_an_unreadable_old_copy_doesnt_stop_the_rollback(self):
        self.site.up_fails()
        self.site.fake.on(f"compose * -f {self.site.d}/compose.yaml.before-update-9.0.0 * config --services", code=1)
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "rolled_back"), st["message"])
        self.assertEqual(self.text("compose.yaml"), self.before_files["compose.yaml"], "put back all the same")
        self.assertEqual(len(self.restores()), 1)

    def test_a_missing_old_copy_is_named(self):
        copy = f"{self.site.d}/compose.yaml.before-update-9.0.0"
        real = self.u.docker
        # weakened: a spy, calling the real one; the compose file's copy removed once the new version's up has run
        patch = mock.patch.object(self.u, "docker", side_effect=lambda a, t, e=None, **k: (
            os.remove(copy) if "--wait" in a else None, real(a, t, e, **k))[1])
        patch.start()
        self.addCleanup(patch.stop)
        self.site.up_fails()
        self.site.fake.on(f"compose * -f {copy} * config --services", code=1)   # (as Compose does for a file that isn't there)
        code, _ = self.run_main()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertIn("The copy compose.yaml.before-update-9.0.0 isn't there. Sanguity may still be running.", st["message"])
        self.assertNotIn("Sanguity was stopped.", st["message"])
        self.assertEqual(self.restores(), [], "nothing after the file that couldn't be put back")

    def test_stop_services_lists_restarting_containers(self):
        restarting = "7" * 64
        self.site.inst = self.u.labels(CID)
        self.r.inst = self.site.inst
        self.r.services = ["setup", "app", "web", "receiver", "ci-new-only"]
        ps_argv = ["ps", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity",
                   "--filter", "label=com.docker.compose.oneoff=False", "--filter", "status=running",
                   "--filter", "status=restarting", "--format", '{{.ID}} {{.Label "com.docker.compose.service"}}']
        self.assertTrue(allowed(ps_argv))
        self.site.fake.on(" ".join(ps_argv), out=f"{restarting} ci-new-only\n")
        self.assertEqual(self.r.stop_services(), 0)
        self.assertIn(ps_argv, self.calls())
        self.assertEqual([a for a in self.calls() if a[0] == "stop"], [["stop", restarting]])


class Verify(Applies):
    """(R16) Started, then checked four ways: up's exit, the version the app says, the image it runs, started.json."""

    def setUp(self):
        super().setUp()
        self.site.whole()
        # weakened: the 2-second poll and the 2-minute wait for started.json made short
        for patch in (mock.patch.object(self.u, "POLL", 0.01), mock.patch.object(self.u, "STARTED_WAIT", 0.3)):
            patch.start()
            self.addCleanup(patch.stop)

    def through(self):
        self.committed()
        self.assertIs(said(self.r.apply)[0], True)
        return said(self.r.start)[0] and said(self.r.verify)[0]

    def test_done_after_all_four(self):
        self.assertIs(self.through(), True)
        d = self.site.d
        base = ["compose", "-p", "sanguity", "--project-directory", d, "-f", d + "/compose.yaml", "--env-file", d + "/.env"]
        after = self.after()
        up = after.index([*base, "up", "-d", "--wait", "--wait-timeout", "1200", "--pull", "never", "--no-build", "setup", "app", "web", "receiver"])
        self.assertEqual(after[up + 1], [*base, "exec", "-T", "app", "printenv", "SANGUITY_IMAGE_VERSION"])
        self.assertEqual(after[up + 3], ["inspect", "--type", "container", "--format", self.u.APP_FORMAT, APP_CID])
        self.assertEqual(self.stages()[-2:], [("applying", "Starting Sanguity 9.0.1"), ("applying", "Checking that Sanguity 9.0.1 started")])
        said(self.r.finish)
        self.assertEqual(self.site.read("status.json")["state"], "done")

class Recovery(Applies):
    """(R9, R11) Recovery mode: a run found applying or rolling_back with no runner alive, finished when the new
    version is healthy and checks out, gone back from otherwise; from the record only, never one that ended."""

    def setUp(self):
        super().setUp()
        self.site.whole()
        # weakened: the 5-minute health wait, its 10-second step, the 2-second poll and the 2-minute wait made short
        for patch in (mock.patch.object(self.u, "HEALTH_WAIT", 0.3), mock.patch.object(self.u, "HEALTH_EVERY", 0.05),
                      mock.patch.object(self.u, "POLL", 0.01), mock.patch.object(self.u, "STARTED_WAIT", 0.3)):
            patch.start()
            self.addCleanup(patch.stop)
        self.r = self.u.Runner(RUN, CID, recover=True)
        self.addCleanup(self.r.status.done.set)

    def interrupted(self, state="applying", record=True, **flags):
        """As a run interrupted after its stop: status.json state (stage S_UP), the record with flags (copied and
        edited by default), the copies in D, the new version written into .env and the compose file."""
        site = self.site
        self.before_files = site.files()
        for n, data in self.before_files.items():
            with open(os.path.join(site.d, n + ".before-update-9.0.0"), "wb") as f:
                f.write(data)
        put(site.env, self.before_files[".env"].decode().replace("SANGUITY_VERSION=9.0.0", "SANGUITY_VERSION=9.0.1"), 0o640)
        put(site.compose, R1X, 0o644)
        site.status(state, stage="Starting Sanguity 9.0.1")
        if record:
            rec = {"protocol": 1, "id": RUN, "from": "9.0.0", "to": "9.0.1", "backup": BACKUP_FILE, "schema": 74,
                   "replaced": True, "old_app": IMG_APP, "new_app": IMG_APP_NEW,
                   "services": ["setup", "app", "web", "receiver"], "copied": True, "edited": True, "up_started": False,
                   "rolling_back": False, "ended": False, "recoveries": 0, "at": int(time.time()), **flags}
            put(os.path.join(site.mbox, "runner.json"), json.dumps(rec))
        put(os.path.join(site.mbox, "taken.json"), json.dumps(handed()))

    def healthy(self, *services, out=None):
        for n in services or ("app", "web", "receiver"):
            self.site.fake.on(f"ps -q --no-trunc --filter label=com.docker.compose.project=sanguity --filter "
                              f"label=com.docker.compose.service={n} --filter status=running --filter health=healthy",
                              out=({"app": "a", "web": "b", "receiver": "c"}[n] * 64 + "\n") if out is None else out)

    def started(self, version):
        put(os.path.join(self.site.mbox, "started.json"),
            json.dumps({"protocol": 1, "id": RUN, "version": version, "schema": 74, "at": int(time.time())}))

    def new_running(self):
        self.healthy()
        self.site.fake.on(f"inspect --type container --format {self.u.APP_FORMAT} {APP_CID}",
                          out=json.dumps({"image": IMG_APP_NEW, "name": IMAGE + ":9.0.1", "mounts": APP_MOUNTS}))
        self.started("9.0.1")

    def old_running(self):
        self.healthy()
        self.site.fake.on("compose * exec -T app printenv SANGUITY_IMAGE_VERSION", out="9.0.0\n")
        self.started("9.0.0")

    def record(self):
        with open(os.path.join(self.site.mbox, "runner.json"), encoding="utf-8") as f:
            return json.load(f)

    def go(self):
        return said(self.r.go)

    def ran(self, *firsts):
        return [a for a in self.site.fake.calls() if a[0] in firsts or a[0] == "compose" and any(f in a for f in firsts)]

    def test_needs_its_status_and_record(self):
        for state in ("preparing", "ready_for_backup", "done", "stuck"):
            with self.subTest(state):
                self.setUp()
                self.interrupted(state=state)
                before = self.site.read("status.json")
                self.assertEqual(self.go(), (None, ""))
                self.assertEqual((self.site.read("status.json"), self.statuses, self.site.fake.calls()), (before, [], []))
        self.setUp()
        self.interrupted()
        self.site.status("applying", id="1f0e0d0c-0b0a-4908-8706-050403020100")
        self.assertEqual(self.go(), (None, ""), "another run's status")

    def test_no_record_is_the_interrupted_words(self):
        def another_owner():
            patch = mock.patch.object(self.u, "RECORD_OWNER", os.getuid() + 1)   # weakened: the record not root's
            patch.start()
            self.addCleanup(patch.stop)

        for what, change in (("no record", lambda: os.remove(os.path.join(self.site.mbox, "runner.json"))),
                             ("another run's", lambda: put(os.path.join(self.site.mbox, "runner.json"), json.dumps(
                                 {**self.record(), "id": "1f0e0d0c-0b0a-4908-8706-050403020100"}))),
                             ("another owner's", another_owner)):
            with self.subTest(what):
                self.setUp()
                u = self.u
                self.interrupted()
                change()
                got, out = self.go()
                st = self.site.read("status.json")
                self.assertEqual(got, "stuck")
                self.assertEqual((st["state"], st["stage"], st["message"]),
                                 ("stuck", "Starting Sanguity 9.0.1", u.STUCK_INTERRUPTED.format(to="9.0.1", backup=BACKUP_FILE)))
                calls = self.site.fake.calls()
                self.assertEqual([a[a.index("--env-file") + 2:] for a in calls if a[0] == "compose"], [["stop", "app", "web", "receiver"]])
                self.assertEqual(self.site.files(), {".env": self.before_files[".env"].replace(b"=9.0.0", b"=9.0.1"), "compose.yaml": R1X.encode()})

    def test_an_ended_record_is_never_recovered(self):
        u = self.u
        self.interrupted(up_started=True, ended=True)
        self.new_running()
        got, out = self.go()
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"], st["message"]), ("stuck", "stuck", u.STUCK_INTERRUPTED.format(to="9.0.1", backup=BACKUP_FILE)))
        self.assertEqual([a for a in self.site.fake.calls() if "health=healthy" in a or "restore" in a], [])
        self.setUp()
        self.interrupted()
        self.site.fake.on(f"inspect --type container --format {self.u.SELF_FORMAT} {CID}", code=1)   # the labels unreadable
        got, out = self.go()
        self.assertEqual((got, self.site.read("status.json")["state"]), ("stuck", "stuck"))
        self.assertEqual([a for a in self.site.fake.calls() if a[0] == "compose"], [], "nothing to stop it with")
        self.assertIs(self.record()["ended"], True, "a record naming the run: never recovered from after")

    def test_an_error_before_the_status_is_read_writes_nothing(self):
        """(R21) An error of its own before recovery has read the status: it can't know the run is its, so nothing
        written (no stuck over another run's status), its kind logged."""
        u = self.u
        self.interrupted(up_started=True)
        before = self.site.read("status.json")
        real = u.read
        # weakened: an error of the updater's own, reading status.json
        with mock.patch.object(u, "read", side_effect=lambda n: (_ for _ in ()).throw(ValueError("x" + SECRET)) if n == u.STATUS else real(n)):
            got, out = self.go()
        self.assertIsNone(got)
        self.assertEqual((self.site.read("status.json"), self.statuses, self.site.fake.calls()), (before, [], []))
        self.assertIs(self.record()["ended"], False)
        self.assertEqual(out, "updater: stopped by an error of its own (ValueError)\n")   # (go called here, not in a runner)

    def test_going_back_again_reads_no_tail(self):
        """A run already going back (the record says so) is gone back from again without reading the app's log:
        that rollback's own start already read the new app's tail, and the app container now may be the old one's."""
        self.interrupted(up_started=True, rolling_back=True)
        self.new_running()
        self.site.back(recovery=True)
        self.site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")
        got, out = self.go()
        self.assertEqual(got, "rolled_back")
        self.assertEqual([a for a in self.site.fake.calls() if a[:2] == ["ps", "-a"] or a[0] == "logs"], [])
        self.setUp()
        self.interrupted(up_started=True)
        self.new_running()
        self.healthy("app", out="")
        self.site.back(recovery=True)
        self.site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")
        self.assertEqual(self.go()[0], "rolled_back")
        self.assertEqual(len([a for a in self.site.fake.calls() if a[0] == "logs"]), 1, "going back the first time: read")

    def test_an_app_on_another_image_is_never_recovered(self):
        """The app running an image that is neither the version before's nor the new one's (Sanguity changed by hand
        since): recovery can't tell how far the run got from the record, so stuck with the interrupted words."""
        u = self.u
        for flags in ({"up_started": True}, {}):
            with self.subTest(**flags):
                self.setUp()
                u = self.u
                self.interrupted(**flags)
                self.new_running()
                self.site.fake.on(f"inspect --type container --format {u.APP_FORMAT} {APP_CID}",
                                  out=json.dumps({"image": "sha256:" + "7" * 64, "name": IMAGE + ":9.0.3", "mounts": APP_MOUNTS}))
                got, out = self.go()
                st = self.site.read("status.json")
                self.assertEqual((got, st["state"], st["message"]),
                                 ("stuck", "stuck", u.STUCK_INTERRUPTED.format(to="9.0.1", backup=BACKUP_FILE)))
                self.assertEqual([a for a in self.site.fake.calls() if "health=healthy" in a or "restore" in a or "--wait" in a], [])
                self.assertIs(self.record()["ended"], True)
                self.assertEqual(self.site.files()[".env"], self.before_files[".env"].replace(b"=9.0.0", b"=9.0.1"), "left as found")

    def test_new_version_healthy_is_done(self):
        self.interrupted(up_started=True, recoveries=1)   # (counted by the updater before it started this runner)
        self.new_running()
        got, out = self.go()
        self.assertEqual(got, "done")
        self.assertEqual([x for x in self.stages() if x[0] != "applying" or x[1] != "Finding out how far the interrupted update got"][-1:],
                         [("done", None)])
        self.assertEqual(self.stages()[0], ("applying", "Finding out how far the interrupted update got"))
        self.assertEqual(self.site.fake.calls()[-1][-7:], ["up", "-d", "--no-deps", "--pull", "never", "--no-build", "updater"])
        rec = self.record()
        self.assertEqual((rec["recoveries"], rec["ended"]), (1, True), "the runner never counts itself (the updater did)")
        self.assertEqual(self.ran("stop", "restore"), [])
        self.assertIn("updater: done\n", out)

    def test_new_version_starting_is_waited_for(self):
        self.interrupted(up_started=True)
        self.new_running()
        web = ("ps -q --no-trunc --filter label=com.docker.compose.project=sanguity --filter label=com.docker.compose.service=web "
               "--filter status=running --filter health=healthy")
        self.site.fake.on(web, after=[rule(web, after=[rule(web, out="b" * 64 + "\n")])])
        # weakened: the 5-minute health wait made 10 s (ample for three rounds, on a busy machine too)
        with mock.patch.object(self.u, "HEALTH_WAIT", 10):
            self.assertEqual(self.go()[0], "done")
        self.assertEqual(len([a for a in self.site.fake.calls() if "label=com.docker.compose.service=web" in a]), 3)

    def test_new_version_unhealthy_goes_back_with_restore(self):
        u = self.u
        self.interrupted(up_started=True)
        self.new_running()
        self.healthy("app", out="")
        self.site.back(recovery=True)
        got, out = self.go()
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"]), ("rolled_back", "rolled_back"))
        self.assertEqual(st["message"], u.ROLLED_BACK_RESTORED.format(why=u.R_INTERRUPTED, backup=BACKUP_FILE, **{"from": "9.0.0"}))
        self.assertEqual(len(self.ran("restore")), 1)
        self.assertEqual(self.site.files(), self.before_files)

    def test_before_up_old_healthy_files_as_before_is_rolled_back_alone(self):
        u = self.u
        self.interrupted(edited=False)
        put(self.site.env, self.before_files[".env"].decode(), 0o640)   # (not edited: as it was)
        put(self.site.compose, self.before_files["compose.yaml"].decode(), 0o644)
        self.old_running()
        got, out = self.go()
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"]), ("rolled_back", "rolled_back"))
        self.assertEqual(st["message"], u.ROLLED_BACK_FILES.format(why=u.R_INTERRUPTED, to="9.0.1", **{"from": "9.0.0"}))
        self.assertEqual(self.ran("stop", "run", "up", "restore"), [])
        self.assertIn(("rolling_back", "Checking that Sanguity 9.0.0 started"), self.stages(),
                      "rolling_back: the app writes started.json for 9.0.0 only then")
        self.assertIs(self.record()["ended"], True)

    def test_before_up_files_edited_goes_back(self):
        u = self.u
        self.interrupted()
        self.old_running()
        self.site.back(recovery=True)
        got, out = self.go()
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"]), ("rolled_back", "rolled_back"))
        self.assertEqual(st["message"], u.ROLLED_BACK_FILES.format(why=u.R_INTERRUPTED, to="9.0.1", **{"from": "9.0.0"}))
        self.assertEqual(self.ran("restore"), [])
        self.assertEqual(len([a for a in self.ran("up") if "--wait" in a]), 1)
        self.assertEqual(self.site.files(), self.before_files)
        self.assertEqual([a for a in self.site.fake.calls() if "health=healthy" in a], [], "the files differ: no wait for health")

    def test_up_started_old_healthy_still_restores(self):   # (owner question 3)
        u = self.u
        self.interrupted(up_started=True)
        self.old_running()
        self.site.back(recovery=True)
        got, out = self.go()
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"]), ("rolled_back", "rolled_back"))
        self.assertEqual(st["message"], u.ROLLED_BACK_RESTORED.format(why=u.R_INTERRUPTED, backup=BACKUP_FILE, **{"from": "9.0.0"}))
        self.assertEqual(len(self.ran("restore")), 1)

    def test_rolling_back_is_gone_back_again(self):
        u = self.u
        for what, state, flags, restores in (("status rolling_back", "rolling_back", {"up_started": True}, 1),
                                             ("the record's rolling_back", "applying", {"up_started": True, "rolling_back": True}, 1),
                                             ("before up", "rolling_back", {}, 0)):
            with self.subTest(what):
                self.setUp()
                u = self.u
                self.interrupted(state=state, **flags)
                self.new_running()   # (even with the new version healthy)
                self.site.back(recovery=True)
                got, out = self.go()
                self.assertEqual(got, "rolled_back")
                self.assertEqual(len(self.ran("restore")), restores)
                self.assertEqual([a for a in self.site.fake.calls() if "health=healthy" in a], [], "not asked")
                self.assertEqual(self.site.files(), self.before_files)


class SelfUpdate(Runs):
    """(R17) done written first, then the updater updated last; a failure there is logged, and the run stays done."""

    def run_whole(self):
        u = self.u
        self.site.whole()
        events = []
        real_docker, real_write = u.docker, u.write
        # weakened: spies, each calling the real one: the commands and the status writes in one order; the 2-second poll made short
        for patch in (mock.patch.object(u, "docker", side_effect=lambda a, t, e=None: events.append(("docker", a[-1])) or real_docker(a, t, e)),
                      mock.patch.object(u, "write", side_effect=lambda n, d: events.append(("write", d.get("state"))) or real_write(n, d)),
                      mock.patch.object(u, "POLL", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)
        got, out = said(self.r.go)
        return got, out, events

    def test_last_and_a_failure_is_still_done(self):
        got, out, events = self.run_whole()
        self.assertEqual(got, "done")
        self.assertEqual(events[-1], ("docker", "updater"))
        self.assertEqual(events[-2], ("write", "done"))
        self.assertEqual(self.calls()[-1][-7:], ["up", "-d", "--no-deps", "--pull", "never", "--no-build", "updater"])
        self.setUp()
        self.site.fake.on("compose * up -d --no-deps --pull never --no-build updater", code=1)
        got, out, events = self.run_whole()
        self.assertEqual((got, self.site.read("status.json")["state"]), ("done", "done"))
        self.assertIn("updater: " + self.u.L_SELF.format(to="9.0.1", code=1) + "\n", out)


class Stuck(Runs):
    """(R7) Going back failing too: Sanguity left stopped, stuck with the way back by hand (in the message, in
    WHAT-HAPPENED.txt and in the log), never retried; each message one line the app keeps as it is."""

    def test_words_fit(self):
        u = self.u
        names = protocol_of(os.path.join(ROOT, "server", "updater.py"))
        env_line = re.compile(ast.literal_eval(names["ENV_LINE"].args[0]), re.M)
        odd = re.compile(ast.literal_eval(protocol_of(os.path.join(ROOT, "server", "updates.py"))["ODD"].args[0]))
        # the longest each can be: names at their most, the longest stage, versions of 40 characters, the longest whys
        v, name = "1" * 36 + ".0.0", "n" * u.NAME_MOST
        stages = [u.S_RB_STOP.format(**{"from": v}), u.S_RB_FILES.format(files=f"{name} and {name}"),
                  u.S_RB_RESTORE.format(backup=BACKUP_FILE), u.S_RB_UP.format(**{"from": v}),
                  u.S_RB_VERIFY.format(**{"from": v})]
        self.assertLessEqual(max(map(len, stages)), 200)
        firsts = [u.A_COPY.format(name=name, error="x" * 60), u.A_WRITE.format(name=name, error="x" * 60),
                  u.A_UP.format(to=v, code=-1), u.A_VERSION.format(version="v" * 40, to=v), u.A_STARTED.format(to=v),
                  u.A_STOP.format(code=-1, **{"from": v}), u.A_ERROR.format(kind="k" * 60), u.A_RECORD, u.A_IMAGE,
                  u.R_INTERRUPTED]
        whys = [u.B_STOP.format(code=-1), u.B_COPY_GONE.format(name=name, **{"from": v}),
                u.B_PUT.format(name=name, error=u.W_NOT_PLAIN.format(name=name + ".before-update-" + v)),
                u.B_RESTORE.format(code=-1), u.B_COMPOSE.format(code=-1), u.B_UP.format(code=-1, **{"from": v}),
                u.B_VERSION.format(version="v" * 40, **{"from": v}), u.B_IMAGE, u.B_STARTED.format(**{"from": v}),
                u.B_ERROR.format(kind="k" * 60)]
        # (owner OK 2026-12-18: the stuck words true in every case, each way back starting with docker compose stop)
        put_back = u.PUT_BACK_BOTH.format(env=name, compose=name, **{"from": v})
        texts = [u.STUCK_BACK.format(to=v, first=max(firsts, key=len), stage=max(stages, key=len), why=max(whys, key=len),
                                     stopped=max(u.STUCK_STOPPED, u.STUCK_MAY_RUN, key=len), put_back=put_back,
                                     restore=u.RESTORE_STEP.format(backup=BACKUP_FILE), **{"from": v}) + u.WHAT_SAYS]
        texts += [w.format(why=max(firsts, key=len), to=v, backup=BACKUP_FILE, **{"from": v})
                  for w in (u.ROLLED_BACK_RESTORED, u.ROLLED_BACK_FILES)]
        texts.append(u.STUCK_LOOP.format(to=v, n=u.RECOVERIES_MOST, put_back=put_back,
                                         restore=u.RESTORE_STEP.format(backup=BACKUP_FILE), restore_said=" " + u.RESTORE_SAID,
                                         **{"from": v}))
        for words in (u.STUCK_BACK, u.STUCK_LOOP):
            self.assertIn("To go back by hand, in the install's folder: run docker compose stop, {put_back}{restore}then run "
                          "docker compose up -d.", words)
        self.assertEqual(u.RESTORE_SAID, "The restore puts the data back as it was just before the update; anything "
                         "entered since is moved to a before-restore folder in the data folder (kept 30 days).")
        for text in texts:
            self.assertLessEqual(len(text), 2000)
            self.assertEqual(text.splitlines(), [text])
            self.assertIsNone(env_line.search(text))
            self.assertIsNone(odd.search(text))
        self.assertIn("To go back: in the install's folder, run docker compose stop, put back ", u.STUCK_INTERRUPTED)
        # deploy/check.py reads the way back as a command of service app, program python
        spec = importlib.util.spec_from_file_location("deploy_check", os.path.join(ROOT, "deploy", "check.py"))
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with open(os.path.join(ROOT, "docker", "updater.py"), encoding="utf-8") as f:
            found = [m for line in f for m in check.RUN_CMD.finditer(line)]
        self.assertEqual(len(found), 2, "RESTORE_CMD's and STUCK_INTERRUPTED's")
        for m in found:
            words = m.group(1).split()
            while words and words[0].startswith("-"):
                words = words[2:] if words[0] in check.RUN_VALUE_FLAGS else words[1:]
            self.assertEqual(words[:2], ["app", "python"])

    def test_each_rollback_failure_is_stuck(self):
        u = self.u
        d = self.site.d
        S = {"stop": "Stopping Sanguity to go back to 9.0.0", "files": "Putting back .env and compose.yaml as they were",
             "restore": "Putting back the data as it was just before the update (" + BACKUP_FILE + ")",
             "up": "Starting Sanguity 9.0.0 again"}

        def copy_gone(test):
            real = test.u.docker
            # weakened: a spy, calling the real one; the copy of .env removed once the new version's up has run
            patch = mock.patch.object(test.u, "docker", side_effect=lambda a, t, e=None, **k: (
                os.remove(test.site.env + ".before-update-9.0.0") if "--wait" in a else None, real(a, t, e, **k))[1])
            patch.start()
            test.addCleanup(patch.stop)

        def put_fails(test):
            real, seen = test.u.write_like, []

            def write_like(path, data, st):
                if path == test.site.env:
                    seen.append(path)
                    if len(seen) == 2:   # (the first, the edit; the second, the put back)
                        raise OSError(13, "Permission denied")
                return real(path, data, st)
            # weakened: .env's put back refused
            patch = mock.patch.object(test.u, "write_like", side_effect=write_like)
            patch.start()
            test.addCleanup(patch.stop)

        def restore_late(test):
            test.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", sleep=1)
            # weakened: the restore's 4 hours made 0.2 s
            patch = mock.patch.dict(test.u.TIMEOUT, {"restore": 0.2})
            patch.start()
            test.addCleanup(patch.stop)

        def own_error(test):
            # weakened: an error of the updater's own while going back
            patch = mock.patch.object(test.u.Runner, "put_back", side_effect=ValueError("x" + SECRET))
            patch.start()
            test.addCleanup(patch.stop)

        restore_rule = "compose * run --rm --no-deps -T app python -m server.manage restore *"
        for what, change, stage, why in (
                ("its stop", lambda t: t.site.back(second_stop=1), S["stop"], lambda u: u.B_STOP.format(code=1)),
                ("a copy gone", copy_gone, S["files"], lambda u: u.B_COPY_GONE.format(name=".env", **{"from": "9.0.0"})),
                ("a put back refused", put_fails, S["files"], lambda u: u.B_PUT.format(name=".env", error="Permission denied")),
                ("the restore", lambda t: t.site.fake.on(restore_rule, code=1), S["restore"], lambda u: u.B_RESTORE.format(code=1)),
                ("the restore past its time", restore_late, S["restore"], lambda u: u.B_RESTORE.format(code=-1)),
                ("the old files", lambda t: t.site.fake.on(f"compose * -f {t.site.d}/compose.yaml * config --services", code=1),
                 S["up"], lambda u: u.B_COMPOSE.format(code=1)),
                ("the old up", lambda t: t.site.back(old_up=1), S["up"], lambda u: u.B_UP.format(code=1, **{"from": "9.0.0"})),
                ("an error of its own", own_error, S["files"], lambda u: u.B_ERROR.format(kind="ValueError"))):
            with self.subTest(what):
                self.setUp()
                u = self.u
                self.site.whole()
                self.site.back()
                self.site.up_fails()
                change(self)
                events = []
                real_docker, real_write = u.docker, u.write
                # weakened: spies, each calling the real one: the commands and the status writes in one order
                for patch in (mock.patch.object(u, "docker", side_effect=lambda a, t, e=None, **k: events.append(a) or real_docker(a, t, e, **k)),
                              mock.patch.object(u, "write", side_effect=lambda n, doc: events.append(doc.get("state")) or real_write(n, doc)),
                              mock.patch.object(u, "POLL", 0.01), mock.patch.object(u, "STARTED_WAIT", 0.3)):
                    patch.start()
                    self.addCleanup(patch.stop)
                code, out = said(u.main, ["run", RUN, "--updater", CID])
                st = self.site.read("status.json")
                self.assertEqual((code, st["state"], st["stage"]), (1, "stuck", stage))
                self.assertEqual(st["message"], u.STUCK_BACK.format(   # (owner OK 2026-12-18: the words true in every case)
                    to="9.0.1", first=u.A_UP.format(to="9.0.1", code=1), stage=stage, why=why(u),
                    stopped=u.STUCK_MAY_RUN if what == "its stop" else u.STUCK_STOPPED,
                    put_back="put back .env and compose.yaml from their copies ending .before-update-9.0.0, ",
                    restore=u.RESTORE_STEP.format(backup=BACKUP_FILE), **{"from": "9.0.0"}) + u.WHAT_SAYS)
                calls = [e for e in events if isinstance(e, list)]
                before_stuck = [e for e in events[:events.index("stuck")] if isinstance(e, list)]
                stops = [a for a in calls if "stop" in a]
                if what == "its stop":
                    self.assertEqual(len(stops), 2, "the forward stop, and the rollback's: never retried")
                    self.assertEqual(before_stuck[-1], stops[-1])
                else:
                    self.assertEqual(before_stuck[-1][-4:], ["stop", "app", "web", "receiver"], "stopped before stuck")
                    self.assertEqual(len(stops), 3)
                self.assertLessEqual(len([a for a in calls if "restore" in a]), 1)
                self.assertLessEqual(len([a for a in calls if "--wait" in a]), 2)
                self.assertEqual(calls[-1], before_stuck[-1], "nothing after")
                wh = os.stat(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"))
                self.assertEqual((stat.S_IMODE(wh.st_mode), wh.st_uid, wh.st_gid), (0o600, os.getuid(), os.getgid()))
                self.assertIn("updater run 0f0e0d0c: stuck: " + st["message"] + "\n", out)
                self.assertNotIn("Traceback", out)
                self.assertNotIn("fictional-secret", out + json.dumps(st))
                with open(os.path.join(self.site.mbox, "runner.json"), encoding="utf-8") as f:
                    self.assertIs(json.load(f)["ended"], True)

    def stuck_before_up(self):
        u = self.u
        self.site.whole()
        self.site.back(old_up=1)
        real, failed = u.write_like, []

        def write_like(path, data, st):
            if path == self.site.compose and not failed:
                failed.append(path)
                raise OSError(28, "No space left on device")
            return real(path, data, st)

        # weakened: the compose file's first write failing (a full disk), the 2-second poll made short
        with mock.patch.object(u, "write_like", side_effect=write_like), mock.patch.object(u, "POLL", 0.01):
            return said(u.main, ["run", RUN, "--updater", CID])

    def what_happened(self):
        with open(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"), encoding="utf-8") as f:
            return f.read()

    def test_without_up_no_restore_step(self):
        u = self.u
        code, out = self.stuck_before_up()
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertEqual(st["message"], u.STUCK_BACK.format(   # (owner OK 2026-12-18: the words true in every case)
            to="9.0.1", first=u.A_WRITE.format(name="compose.yaml", error="No space left on device"),
            stage="Starting Sanguity 9.0.0 again", why=u.B_UP.format(code=1, **{"from": "9.0.0"}), stopped=u.STUCK_STOPPED,
            put_back=u.PUT_BACK_BOTH.format(env=".env", compose="compose.yaml", **{"from": "9.0.0"}), restore="",
            **{"from": "9.0.0"}) + u.WHAT_SAYS)
        self.assertNotIn("docker compose run", self.what_happened())
        self.assertNotIn("The restore", self.what_happened() + st["message"])
        self.assertEqual([a for a in self.calls() if "restore" in a], [])

    def test_what_happened(self):
        u = self.u
        self.site.whole()
        self.site.back(old_up=1)
        self.site.up_fails()
        # weakened: the 2-second poll made short
        with mock.patch.object(u, "POLL", 0.01):
            code, out = said(u.main, ["run", RUN, "--updater", CID])
        st = self.site.read("status.json")
        text = self.what_happened()
        when = re.match(r"Sanguity's one-click update from 9\.0\.0 to 9\.0\.1 \(run [0-9a-f-]{36}\) is stuck: "
                        r"(\d{4}-\d\d-\d\d \d\d:\d\d) UTC\.\n", text).group(1)
        self.assertTrue(st["message"].endswith(" DATA_DIR/updater/WHAT-HAPPENED.txt says the same."))
        self.assertEqual(text, u.WHAT_HAPPENED.format(   # (owner OK 2026-12-18: the words, less the file's own sentence)
            run=RUN, when=when, words=st["message"][:-len(u.WHAT_SAYS)], to="9.0.1",
            cp_lines="  cp -p .env.before-update-9.0.0 .env\n  cp -p compose.yaml.before-update-9.0.0 compose.yaml\n",
            restore_line="  docker compose run --rm --no-deps app python -m server.manage restore --rollback /backups/"
                         + BACKUP_FILE + " --yes\n", restore_said="\n" + u.RESTORE_SAID + "\n", **{"from": "9.0.0"}))
        self.assertNotIn("WHAT-HAPPENED.txt", text, "no sentence pointing at itself")
        self.assertIn("\n  docker compose up -d\n\nThe restore puts the data back as it was just before the update; anything "
                      "entered since is moved to a before-restore folder in the data folder (kept 30 days).\n\nThen sign in", text)
        self.assertEqual(text.splitlines()[4:10], [
            "The way back by hand, in the install's folder (where the compose file and .env are):",
            "  docker compose stop", "  cp -p .env.before-update-9.0.0 .env",
            "  cp -p compose.yaml.before-update-9.0.0 compose.yaml",
            "  docker compose run --rm --no-deps app python -m server.manage restore --rollback /backups/" + BACKUP_FILE + " --yes",
            "  docker compose up -d"])
        self.assertNotIn("fictional-secret", text)
        for path in (self.site.d, self.site.mbox, "/var/", "/srv/"):
            self.assertNotIn(path, text)
        self.assertIn("updater run 0f0e0d0c: " + u.L_WHAT + "\n", out)
        self.assertLess(out.index(u.L_WHAT), out.index("stuck: "), "the file's word, then the way back")

    def test_a_stop_that_fails_before_stuck_may_still_be_running(self):
        u = self.u
        self.site.whole()
        self.site.up_fails()
        self.site.fake.on("compose * stop *", after=[rule("compose * stop *", after=[rule("compose * stop *", code=1)])])
        self.site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", code=1)
        # weakened: the 2-second poll made short
        with mock.patch.object(u, "POLL", 0.01):
            code, out = said(u.main, ["run", RUN, "--updater", CID])
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"))
        self.assertEqual(len([a for a in self.calls() if "stop" in a]), 3, "stopped before stuck: that stop failed")
        self.assertIn(u.B_RESTORE.format(code=1) + " Sanguity may still be running. To go back by hand", st["message"])
        self.assertNotIn("Sanguity was stopped", st["message"])

    def test_what_happened_when_the_compose_file_was_kept(self):
        u = self.u
        self.site.whole()
        self.site.up_fails()
        self.site.back(old_up=1)
        real = u.decide
        # weakened: the compose file kept (an install's own, edited), as decide says for one
        with mock.patch.object(u, "decide", side_effect=lambda *a: real(*a) and "leave"), mock.patch.object(u, "POLL", 0.01):
            code, out = said(u.main, ["run", RUN, "--updater", CID])
        st = self.site.read("status.json")
        self.assertEqual((code, st["state"]), (1, "stuck"), st["message"])
        self.assertIn(" To go back by hand, in the install's folder: run docker compose stop, put back .env from its copy "
                      "ending .before-update-9.0.0, then run docker compose run ", st["message"])
        self.assertNotIn("compose.yaml", st["message"])
        text = self.what_happened()
        self.assertEqual([x for x in text.splitlines() if x.lstrip().startswith("cp ")], ["  cp -p .env.before-update-9.0.0 .env"])

    def test_a_new_claim_removes_the_last_what_happened(self):
        u = self.u
        put(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"), "the last run's (fictional)\n")
        seen = []
        real = u.write
        # weakened: a spy on the mailbox's writes, calling the real one
        with mock.patch.object(u, "write", side_effect=lambda n, d: seen.append(os.path.exists(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"))) or real(n, d)):
            self.assertIsNone(said(self.r.claim)[0])
        self.assertFalse(os.path.exists(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt")))
        self.assertEqual(seen[:1], [False], "gone before the new run's first status")
        self.setUp()
        put(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt"), "the last run's (fictional)\n")
        self.site.status("ready_for_backup")
        self.assertIsInstance(said(self.r.claim)[0], self.u.Stop)
        self.assertTrue(os.path.exists(os.path.join(self.site.mbox, "WHAT-HAPPENED.txt")), "not a claim: left")

    def test_an_error_of_its_own(self):
        """(R21) Before the stop, failed; after it, going back: only the error's kind said, never a traceback."""
        u = self.u
        self.site.whole()
        # weakened: an error of the updater's own, in the files' check
        with mock.patch.object(u, "check_files", side_effect=ValueError("x" + SECRET)):
            got, out = said(u.main, ["run", RUN, "--updater", CID])
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"], st["message"]), (1, "failed", u.F_ERROR.format(kind="ValueError")))
        self.assertIn("updater run 0f0e0d0c: stopped by an error of its own (ValueError)\n", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("fictional-secret", out + json.dumps(st))
        self.setUp()
        self.site.whole()
        self.site.back()
        files = self.site.files()
        # weakened: an error of the updater's own, once the files are being written
        with mock.patch.object(self.u, "env_edit", side_effect=KeyError(SECRET)), mock.patch.object(self.u, "POLL", 0.01), \
                mock.patch.object(self.u, "STARTED_WAIT", 0.3):
            got, out = said(self.u.main, ["run", RUN, "--updater", CID])
        st = self.site.read("status.json")
        self.assertEqual((got, st["state"]), (1, "rolled_back"))
        self.assertTrue(st["message"].startswith(self.u.A_ERROR.format(kind="KeyError")), st["message"])
        self.assertEqual(self.site.files(), files)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("fictional-secret", out + json.dumps(st))



class Watch(unittest.TestCase):
    """(R18, R20) The loop: a heartbeat each TICK, requests every POLL; a run whose runner is gone settled; SIGTERM
    stops it."""

    def setUp(self):
        self.u = u = load()
        self.site = Site(self, u)
        patch = mock.patch.object(u, "RECORD_OWNER", os.getuid())   # weakened: the tests don't run as root
        patch.start()
        self.addCleanup(patch.stop)

    def test_one_round(self):
        u, site = self.u, self.site
        site.request(at=int(time.time()))
        w = u.Watcher()
        now = time.time()
        got, out = said(w.round, now)
        self.assertEqual(site.read("heartbeat.json")["at"], int(now))
        self.assertEqual(len(site.runner_started()), 1, "the request taken")
        self.assertIn(f"updater: update {RUN}: the runner started\n", out)
        os.remove(os.path.join(site.mbox, "heartbeat.json"))
        names = []
        real = u.read
        # weakened: a spy on the mailbox's reads, calling the real one
        with mock.patch.object(u, "read", side_effect=lambda n: names.append(n) or real(n)):
            said(w.round, now + 2)
        self.assertIsNone(site.read("heartbeat.json"), "no heartbeat within TICK")
        self.assertIn("request.json", names)

    def test_sigterm_stops_it(self):
        u = self.u
        original = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, original)
        stop = threading.Event()
        sent = []

        def send():
            t = time.monotonic()
            while signal.getsignal(signal.SIGTERM) is original and time.monotonic() - t < 10:
                time.sleep(0.01)
            sent.append(time.monotonic())
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)

        helper = threading.Thread(target=send, daemon=True)
        helper.start()
        # weakened: the 2-second poll made short
        with mock.patch.object(u, "POLL", 0.05):
            got, out = said(u.watch, stop)
        ended = time.monotonic()
        self.assertEqual(got, 0)
        self.assertTrue(stop.is_set())
        self.assertLess(ended - sent[0], 2 * 0.05 + 1)
        self.assertIn("updater: 9.0.0: watching for requests\n", out)
        self.assertTrue(out.endswith("updater: stopping\n"), out[-200:])
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        with contextlib.redirect_stderr(io.StringIO()):
            u.main(["run", RUN, "--updater", "x"])
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL, "the runner keeps SIGTERM's default")
        with open(os.path.join(ROOT, "docker", "updater.py"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("signal.signal("), 1, "only watch installs a handler")

    def test_no_runner_before_apply_fails(self):
        u, site = self.u, self.site
        for state in ("preparing", "ready_for_backup"):
            with self.subTest(state):
                site.status(state, stage="Waiting for the backup")
                w, out = said(u.Watcher)
                st = site.read("status.json")
                self.assertEqual((st["state"], st["stage"], st["message"]), ("failed", "Waiting for the backup", u.F_INTERRUPTED))
                self.assertIn(f"updater: update {RUN}: its runner stopped before it said how the update ended\n", out)
                self.assertEqual(w.ran[0], "failed", "counts for the cool-down")

    def record(self, **over):
        rec = {"protocol": 1, "id": RUN, "from": "9.0.0", "to": "9.0.1", "backup": BACKUP_FILE, "schema": 74,
               "replaced": True, "old_app": IMG_APP, "new_app": IMG_APP_NEW, "services": ["setup", "app", "web", "receiver"],
               "copied": True, "edited": True, "up_started": True, "rolling_back": False, "ended": False, "recoveries": 0,
               "at": int(time.time()), **over}
        put(os.path.join(self.site.mbox, "runner.json"), json.dumps(rec))

    def read_record(self):
        with open(os.path.join(self.site.mbox, "runner.json"), encoding="utf-8") as f:
            return json.load(f)

    def recovery_argv(self, n):
        d = self.site.d
        return ["run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
                "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true",
                "--label", "org.sanguity.updater.run=" + RUN, "--name", f"sanguity-updater-recover-0f0e0d0c-{n}",
                "-e", f"PUID={os.getuid()}", "-e", f"PGID={os.getgid()}", "-e", "SANGUITY_IMAGE=" + IMAGE,
                "-v", "/var/run/docker.sock:/var/run/docker.sock", "-v", "/srv/data/updater:/mailbox", "-v", f"{d}:{d}",
                IMG_UPD, "python3", "-I", "/app/updater.py", "run", RUN, "--updater", CID, "--recover"]

    def test_no_runner_while_applying_starts_recovery(self):
        u, site = self.u, self.site
        for state in ("applying", "rolling_back"):
            with self.subTest(state):
                self.setUp()
                u, site = self.u, self.site
                self.record()
                site.request()
                site.status(state, stage="Starting Sanguity 9.0.1")
                before = site.read("status.json")
                w, out = said(u.Watcher)
                self.assertEqual(site.runner_started(), [self.recovery_argv(1)])
                self.assertIn(f"updater: update {RUN}: interrupted while {state}; a runner finds out how far it got\n", out)
                self.assertEqual(site.read("status.json"), before, "the run is the runner's")
                self.assertIsNone(w.ran, "not an ending")
                self.assertIs(self.read_record()["ended"], False)

    def test_a_run_whose_target_the_updater_already_is_ended_and_is_not_recovered(self):
        """The updater is updated last, after done: running the run's own target version, the run is over, whatever
        record is put back for it, so no runner starts for it."""
        u, site = self.u, self.site
        self.record()
        site.request()
        site.status("applying", stage="Starting Sanguity 9.0.1")
        with mock.patch.dict(os.environ, {"SANGUITY_IMAGE_VERSION": "9.0.1"}):   # weakened: the updater's own image is the new one
            w, out = said(u.Watcher)
        self.assertEqual(site.runner_started(), [], "no recovery for a run that ended")
        self.assertNotIn("a runner finds out how far it got", out)

    def test_rolling_back_too(self):
        u, site = self.u, self.site
        self.record(rolling_back=True, recoveries=1)
        site.status("rolling_back", stage="Stopping Sanguity to go back to 9.0.0")
        site.fake.on(f"ps -q --no-trunc --filter label=org.sanguity.updater.run={RUN} --filter status=running", out="",
                     after=[rule(f"ps -q --no-trunc --filter label=org.sanguity.updater.run={RUN} --filter status=running",
                                 out=RUNNER_CID + "\n")])
        site.fake.on(f"logs --follow {RUNNER_CID}", out="updater run 0f0e0d0c: Finding out how far the interrupted update got\n")
        w, out = said(u.Watcher)
        for t in list(w.threads):
            t.join(10)
        self.assertEqual(site.runner_started(), [self.recovery_argv(2)])
        self.assertIn(["logs", "--follow", RUNNER_CID], site.fake.calls(), "its log relayed")

    def test_without_a_record_it_is_the_interrupted_words(self):
        u, site = self.u, self.site
        taken = os.path.join(site.mbox, "taken.json")
        for what, files, to, backup, added in (
                ("both", ("request", "taken"), "9.0.1", BACKUP_FILE, ""),
                ("no taken.json", ("request",), "9.0.1", "NAME", u.SOME_BACKUP_SAID),
                ("no request.json", ("taken",), "the new version", BACKUP_FILE, "")):
            for state in ("applying", "rolling_back"):
                with self.subTest(what, state=state):
                    for p in (taken, os.path.join(site.mbox, "request.json")):
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(p)
                    if "request" in files:
                        site.request()
                    if "taken" in files:
                        put(taken, json.dumps(handed()))
                    site.status(state, stage="Starting Sanguity 9.0.1")
                    said(u.Watcher)
                    st = site.read("status.json")
                    self.assertEqual(st["state"], "stuck")
                    self.assertEqual(st["message"], u.STUCK_INTERRUPTED.format(to=to, backup=backup) + added)
        self.assertEqual(site.runner_started(), [])
        for what, over in (("another run's", {"id": "1f0e0d0c-0b0a-4908-8706-050403020100"}), ("ended", {"ended": True})):
            with self.subTest(what):
                self.record(**over)
                site.status("applying", stage="Starting Sanguity 9.0.1")
                said(u.Watcher)
                self.assertEqual(site.read("status.json")["state"], "stuck")
                self.assertEqual(site.runner_started(), [])

    def test_after_three_recoveries_stuck(self):
        u, site = self.u, self.site
        self.record(recoveries=3)
        site.status("applying", stage="Finding out how far the interrupted update got")
        w, out = said(u.Watcher)
        st = site.read("status.json")
        self.assertEqual(st["state"], "stuck")
        self.assertEqual(st["message"], u.STUCK_LOOP.format(   # (owner OK 2026-12-18)
            to="9.0.1", n=3, put_back="put back .env and compose.yaml from their copies ending .before-update-9.0.0, ",
            restore=u.RESTORE_STEP.format(backup=BACKUP_FILE), restore_said=" " + u.RESTORE_SAID, **{"from": "9.0.0"}))
        self.assertIn(f"updater: update {RUN}: interrupted 3 times; left stuck\n", out)
        self.assertEqual(site.runner_started(), [])
        self.assertEqual(w.ran[0], "stuck")
        self.assertIs(self.read_record()["ended"], True, "never recovered from after")

    def test_the_updater_counts_too(self):
        """Each recovery counted in the record before its runner starts (and by this process): at most three."""
        u, site = self.u, self.site
        self.record()
        site.status("applying", stage="Starting Sanguity 9.0.1")
        w = said(u.Watcher)[0]
        for n in (2, 3):
            said(w.settle, RUN, time.time())
        self.assertEqual(site.runner_started(), [self.recovery_argv(1), self.recovery_argv(2), self.recovery_argv(3)])
        said(w.settle, RUN, time.time())
        self.assertEqual(len(site.runner_started()), 3)
        self.assertEqual(site.read("status.json")["message"], u.STUCK_LOOP.format(   # (owner OK 2026-12-18)
            to="9.0.1", n=3, put_back="put back .env and compose.yaml from their copies ending .before-update-9.0.0, ",
            restore=u.RESTORE_STEP.format(backup=BACKUP_FILE), restore_said=" " + u.RESTORE_SAID, **{"from": "9.0.0"}))

    def test_each_recovery_is_counted_before_its_runner(self):
        """(R10) The updater (root) writes the count in the record before it starts the runner, so a runner that never
        gets as far as anything still counts; nothing counts twice."""
        u, site = self.u, self.site
        self.record(recoveries=2)
        site.status("applying", stage="Starting Sanguity 9.0.1")
        seen = []
        real = u.docker
        # weakened: a spy, calling the real one: the record's count as it is when the runner is started
        with mock.patch.object(u, "docker", side_effect=lambda a, t, e=None, **k: (
                seen.append(self.read_record()["recoveries"]) if a[:2] == ["run", "-d"] else None, real(a, t, e, **k))[1]):
            said(u.Watcher)
        self.assertEqual(seen, [3])
        self.assertEqual(site.runner_started(), [self.recovery_argv(3)])
        self.assertEqual(self.read_record()["recoveries"], 3)

    def test_a_count_that_cant_be_written_starts_no_runner(self):
        u, site = self.u, self.site
        self.record()
        site.request()
        put(os.path.join(site.mbox, "taken.json"), json.dumps(handed()))
        site.status("applying", stage="Starting Sanguity 9.0.1")
        real = u.write

        def write(name, doc):
            if name == u.RECORD:
                raise OSError(28, "No space left on device")
            return real(name, doc)

        # weakened: the record's writes refused (a full disk)
        with mock.patch.object(u, "write", side_effect=write):
            w, out = said(u.Watcher)
        st = site.read("status.json")
        self.assertEqual((st["state"], st["message"]), ("stuck", u.STUCK_INTERRUPTED.format(to="9.0.1", backup=BACKUP_FILE)))
        self.assertEqual(site.runner_started(), [], "no runner it couldn't count")
        self.assertEqual(self.read_record()["recoveries"], 0)
        self.assertEqual(w.ran[0], "stuck")

    def test_a_recovery_runner_that_cant_start_is_stuck(self):
        u, site = self.u, self.site
        self.record()
        site.request()
        put(os.path.join(site.mbox, "taken.json"), json.dumps(handed()))
        site.status("applying", stage="Starting Sanguity 9.0.1")
        site.fake.on("run -d --rm *", code=125)
        w, out = said(u.Watcher)
        st = site.read("status.json")
        self.assertEqual((st["state"], st["message"]), ("stuck", u.STUCK_INTERRUPTED.format(to="9.0.1", backup=BACKUP_FILE)))
        self.assertEqual(len(site.runner_started()), 1)
        self.assertIs(self.read_record()["ended"], True)

    def test_labels_unreadable_is_stuck(self):
        u, site = self.u, self.site
        self.record()
        site.request()
        site.status("applying", stage="Starting Sanguity 9.0.1")
        site.fake.on(f"inspect --type container --format {u.SELF_FORMAT} {HOST}", code=1)
        said(u.Watcher)
        st = site.read("status.json")
        self.assertEqual((st["state"], st["message"]),
                         ("stuck", u.STUCK_INTERRUPTED.format(to="9.0.1", backup="NAME") + u.SOME_BACKUP_SAID))
        self.assertEqual(site.runner_started(), [])

    def test_a_runner_alive_is_left_and_relayed(self):
        u, site = self.u, self.site
        site.fake.on(f"ps -q --no-trunc --filter label=org.sanguity.updater.run={RUN} --filter status=running", out=RUNNER_CID + "\n")
        site.fake.on(f"logs --follow {RUNNER_CID}", out="updater run 0f0e0d0c: Waiting for the backup\n")
        site.status("ready_for_backup", stage="Waiting for the backup")
        before = site.read("status.json")
        w, out = said(u.Watcher)
        for t in list(w.threads):
            t.join(10)
        self.assertEqual(site.read("status.json"), before, "nothing written")
        self.assertIn(["logs", "--follow", RUNNER_CID], site.fake.calls())

    def test_an_error_in_a_relay_is_said_by_its_kind(self):
        """(R21) The relay's thread outlives an error of its own, following the log or at its end: only the error's
        kind logged, never a traceback; the run no longer relayed, so it's looked at again."""
        u, site = self.u, self.site
        site.fake.on(f"logs --follow {RUNNER_CID}", out="updater run 0f0e0d0c: Waiting for the backup\n")
        w = said(u.Watcher)[0]
        settled = []
        for what, target, kind in (("following", "relayed", "OSError"), ("at its end", "settle", "ValueError")):
            with self.subTest(what):
                u.forget(("odd", "relay", kind))
                w.relaying.add(RUN)
                error = (OSError if kind == "OSError" else ValueError)("x" + SECRET)
                # weakened: an error of the updater's own, in the relay or in the run's settling after it
                with mock.patch.object(u if target == "relayed" else w, target, side_effect=error), \
                        mock.patch.object(w, "beat", side_effect=lambda *a, **k: settled.append(what)):
                    got, out = said(w._relay, RUN, RUNNER_CID)
                self.assertIsNone(got)
                self.assertTrue(out.endswith("\nupdater: " + u.L_ODD_RELAY.format(kind=kind) + "\n") or
                                out == "updater: " + u.L_ODD_RELAY.format(kind=kind) + "\n", out)
                self.assertNotIn(SECRET, out)
                self.assertNotIn(RUN, w.relaying)
        self.assertEqual(settled, ["following"], "after an error in the relay, the run still settled")

    def test_an_ending_is_left(self):
        u, site = self.u, self.site
        site.status("done", at=1_800_000_000)
        before = site.read("status.json")
        w, out = said(u.Watcher)
        self.assertEqual((site.read("status.json"), w.ran), (before, ("done", 1_800_000_000)))
        self.assertEqual([a for a in site.fake.calls() if a[0] == "ps"], [], "an ending: its runner isn't looked for")


class Logs(unittest.TestCase):
    """(R19) The log: fixed words; the runner's lines relayed only when they are its own kind of line; no secret in the
    log or the mailbox."""

    def setUp(self):
        self.u = load()
        self.site = Site(self, self.u)

    def test_relay_filters(self):
        u, site = self.u, self.site
        site.fake.on(f"logs --follow {RUNNER_CID}", out="".join(l + "\n" for l in (
            "updater run 0f0e0d0c: Downloading Sanguity 9.0.1", SECRET, "updater run 0f0e0d0c: " + SECRET,
            "Traceback (most recent call last):", "updater run 0f0e0d0c: done")))
        site.status("preparing", stage="Downloading Sanguity 9.0.1")
        w = said(u.Watcher)[0]   # (no runner yet: settled at once)
        site.status("preparing", stage="Downloading Sanguity 9.0.1")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            w.relay(RUN, RUNNER_CID).join(10)
        self.assertEqual(out.getvalue().splitlines()[:2], ["updater run 0f0e0d0c: Downloading Sanguity 9.0.1", "updater run 0f0e0d0c: done"])
        self.assertNotIn("fictional-secret", out.getvalue())
        self.assertNotIn("Traceback", out.getvalue())
        self.assertEqual(site.read("status.json")["state"], "failed", "settled once the log ended")

    def test_a_relay_is_bounded(self):
        u, site = self.u, self.site
        site.fake.on(f"logs --follow {RUNNER_CID}", out="updater run 0f0e0d0c: done\n", sleep=30)
        site.status("done")
        w = said(u.Watcher)[0]
        t = time.monotonic()
        # weakened: the relay's 8 hours made 0.3 s
        with mock.patch.object(u, "RELAY_MOST", 0.3):
            said(lambda: w.relay(RUN, RUNNER_CID).join(10))
        self.assertLess(time.monotonic() - t, 5)

    TAIL = ["INFO:     Started server process [7]", SECRET, "export X=1", "see http://u:p@h/", "\x1b[31mred", "a" * 600,
            "This database was written by a newer Sanguity: update, or restore the backup made before updating."]

    def failed_run(self, site, tail=None, ps=NEW_APP_CID + "\n", old_up=0, first_stop=0):
        """A run on site whose up fails, the new app's container (ps -a) answering ps and its log tail; then going
        back, the old up exiting old_up. (exit code, what it printed)."""
        u = self.u
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        site.back(old_up=old_up, first_stop=first_stop)
        site.up_fails()
        site.fake.on("ps -a -q --no-trunc --filter label=com.docker.compose.project=sanguity --filter "
                     "label=com.docker.compose.service=app --filter label=com.docker.compose.oneoff=False", out=ps)
        site.fake.on(f"logs --tail 20 {NEW_APP_CID}", out="".join(l + "\n" for l in (tail or self.TAIL)))
        # weakened: the runner's /tmp at a temp folder, the 2-second poll and the 2-minute wait made short, the record's
        # owner this process's (the tests don't run as root)
        for patch in (mock.patch.object(u, "SCRATCH", temp(self)), mock.patch.object(u, "POLL", 0.01),
                      mock.patch.object(u, "STARTED_WAIT", 0.3), mock.patch.object(u, "RECORD_OWNER", os.getuid())):
            patch.start()
            self.addCleanup(patch.stop)
        return said(u.main, ["run", RUN, "--updater", CID])

    def test_the_app_tail_filter(self):
        u, site = self.u, self.site
        code, out = self.failed_run(site, old_up=1)
        self.assertEqual((code, site.read("status.json")["state"]), (1, "stuck"))
        printed = [l for l in out.splitlines() if "app said" in l]
        self.assertEqual(list(dict.fromkeys(printed)), [
            "updater run 0f0e0d0c: Sanguity 9.0.1's app said: INFO:     Started server process [7]",
            "updater run 0f0e0d0c: Sanguity 9.0.1's app said: This database was written by a newer Sanguity: update, or "
            "restore the backup made before updating."])
        for line in printed:
            self.assertEqual(u.relayed(line), line)
        self.assertNotIn("fictional-secret", out)
        calls = site.fake.calls()
        tail_at = calls.index(["logs", "--tail", "20", NEW_APP_CID])
        stop_at = next(i for i, a in enumerate(calls) if i > tail_at and "stop" in a)
        self.assertEqual(calls[tail_at - 1][:2], ["ps", "-a"])
        self.assertLess(tail_at, stop_at, "read before the rollback's stop")
        for n in ("status.json", "runner.json", "WHAT-HAPPENED.txt"):
            with open(os.path.join(site.mbox, n), encoding="utf-8") as f:
                text = f.read()
            for line in self.TAIL:
                self.assertNotIn(line[:40], text, n)

    def test_no_tail_before_up(self):
        u, site = self.u, self.site
        code, out = self.failed_run(site, first_stop=1)   # (the stop fails: the run goes back before up)
        self.assertEqual((code, site.read("status.json")["state"]), (1, "rolled_back"))
        self.assertEqual([a for a in site.fake.calls() if a[:2] == ["ps", "-a"] or a[0] == "logs"], [])
        self.assertNotIn("app said", out)

    def test_two_app_containers_no_tail(self):
        site = self.site
        code, out = self.failed_run(site, ps=NEW_APP_CID + "\n" + "8" * 64 + "\n")
        self.assertEqual((code, site.read("status.json")["state"]), (1, "rolled_back"))
        self.assertEqual([a for a in site.fake.calls() if a[0] == "logs"], [])
        self.assertIn(["ps", "-a", "-q", "--no-trunc", "--filter", "label=com.docker.compose.project=sanguity", "--filter",
                       "label=com.docker.compose.service=app", "--filter", "label=com.docker.compose.oneoff=False"],
                      site.fake.calls())
        self.assertNotIn("app said", out)

    def test_no_secret_reaches_the_log_or_the_mailbox(self):
        u, site = self.u, self.site
        noisy = SECRET + "\n" + "export " + SECRET + "\n"
        for pattern in ("compose * stop app web receiver", "compose * up -d --no-deps --pull never --no-build updater"):
            site.fake.on(pattern, out=noisy)
        site.request(at=int(time.time()))
        site.fake.on(f"ps -q --no-trunc --filter label=org.sanguity.updater.run={RUN} --filter status=running", out=RUNNER_CID + "\n")
        printed = []
        w, out = said(u.Watcher)
        printed.append(out)
        printed.append(said(w.round, time.time())[1])
        self.assertEqual(len(site.runner_started()), 1)
        for t in w.threads:   # (the relay of the runner's log, ended: its own output caught too)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                t.join(10)
            printed.append(out.getvalue())
        site.whole()
        site.fake.on("compose * up -d --wait *", out=noisy, side={os.path.join(site.mbox, "started.json"): json.dumps(
            {"protocol": 1, "id": RUN, "version": "9.0.1", "schema": 74, "at": int(time.time())})},
            after=[{"pattern": f"inspect --type container --format {u.APP_FORMAT} {APP_CID}", "code": 0, "tar": None,
                    "out": json.dumps({"image": IMG_APP_NEW, "name": IMAGE + ":9.0.1", "mounts": APP_MOUNTS}), "sleep": 0, "side": None,
                    "envfile": None, "after": []}])
        scratch = temp(self)
        # weakened: the runner's /tmp at a temp folder, and the 2-second poll made short
        for patch in (mock.patch.object(u, "SCRATCH", scratch), mock.patch.object(u, "POLL", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)
        code, run_out = said(u.run_main, [RUN, "--updater", CID])
        self.assertEqual((code, site.read("status.json")["state"]), (0, "done"))
        boxes = [site.mbox]
        # and a failure after the stop, on another install, up printing the secret and failing
        site = Site(self, u)
        boxes.append(site.mbox)
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        site.fake.on("compose * stop app web receiver", out=noisy)
        site.fake.on("compose * up -d --wait *", out=noisy, code=1)
        site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", out=noisy)
        site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")
        site.fake.on(f"logs --tail 20 {NEW_APP_CID}", out=noisy + "INFO: a line of its own\n")
        # weakened: the record's owner this process's (the tests don't run as root), the 2-minute wait made short
        for patch in (mock.patch.object(u, "RECORD_OWNER", os.getuid()), mock.patch.object(u, "STARTED_WAIT", 0.3)):
            patch.start()
            self.addCleanup(patch.stop)
        code, failed_out = said(u.run_main, [RUN, "--updater", CID])
        self.assertEqual((code, site.read("status.json")["state"]), (1, "stuck"))
        self.assertIn("app said: INFO: a line of its own", failed_out)
        # and one that goes back, on a third
        site = Site(self, u)
        boxes.append(site.mbox)
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        site.back()
        site.fake.on("compose * up -d --wait --wait-timeout 1200 --pull never --no-build setup app web receiver", out=noisy, code=1)
        site.fake.on("compose * run --rm --no-deps -T app python -m server.manage restore *", out=noisy)
        site.fake.on("ps -a -q *", out=NEW_APP_CID + "\n")
        site.fake.on(f"logs --tail 20 {NEW_APP_CID}", out=noisy)
        code, back_out = said(u.run_main, [RUN, "--updater", CID])
        self.assertEqual((code, site.read("status.json")["state"]), (1, "rolled_back"))
        failed_out += back_out
        for text in (*printed, run_out, failed_out):
            self.assertNotIn("fictional-secret-1598", text)
        for line in "".join(printed).splitlines():
            self.assertTrue(line.startswith("updater: "), line)
        for line in (run_out + failed_out).splitlines():
            self.assertTrue(u.RELAY.fullmatch(line) and not u.ENV_LINE.search(line.split(": ", 1)[1]), line)
        for mbox in boxes:
            for n in os.listdir(mbox):
                with open(os.path.join(mbox, n), "rb") as f:
                    self.assertNotIn(b"fictional-secret", f.read(), n)

    def test_every_status_message_is_clean(self):
        u = self.u
        names = protocol_of(os.path.join(ROOT, "server", "updater.py"))
        env_line = re.compile(ast.literal_eval(names["ENV_LINE"].args[0]), re.M)
        v, name = "1" * 36 + ".0.0", "n" * u.NAME_MOST
        fill = {"to": v, "from": v, "which": "updater", "code": -1, "what": u.POLICY_WHAT, "release": v,
                "one_click_from": v, "why": u.W_PATHS, "name": name, "error": "e" * 60, "version": "v" * 40, "kind": "k" * 60,
                "env": name, "compose": name, "files": f"{name} and {name}", "backup": BACKUP_FILE,
                "first": u.A_UP.format(to=v, code=-1), "restore": u.RESTORE_STEP.format(backup=BACKUP_FILE), "n": 3,
                "stopped": u.STUCK_MAY_RUN, "put_back": u.PUT_BACK_BOTH.format(env=name, compose=name, **{"from": v}),
                "restore_said": " " + u.RESTORE_SAID}
        made = []
        for k in dir(u):
            if re.fullmatch(r"(?:S|F|A|STUCK|W)_[A-Z_]+", k) and isinstance(getattr(u, k), str):
                made.append((k, getattr(u, k).format(**{**fill, "stage": "s" * 200})))
        self.assertGreater(len(made), 50)
        for k, text in made:
            with self.subTest(k):
                self.assertEqual(text.splitlines(), [text])
                self.assertLessEqual(len(text), 200 if k.startswith("S_") else 500 if k.startswith("W_") else 2000)
                self.assertIsNone(env_line.search(text))
        # a whole run's statuses too, and every one a run test of this file wrote before
        site = self.site
        site.status("preparing", stage="Starting the update")
        site.request()
        site.whole()
        real = u.write
        # weakened: the runner's /tmp at a temp folder, the 2-second poll made short, and a spy on the mailbox's writes
        for patch in (mock.patch.object(u, "SCRATCH", temp(self)), mock.patch.object(u, "POLL", 0.01),
                      mock.patch.object(u, "write", side_effect=lambda n, d: (WRITTEN.append(d) if n == "status.json" else None) or real(n, d))):
            patch.start()
            self.addCleanup(patch.stop)
        self.assertEqual(said(u.run_main, [RUN, "--updater", CID])[0], 0)
        self.assertGreater(len(WRITTEN), 5)
        for d in WRITTEN:
            self.assertLessEqual(len(d.get("stage") or ""), 200)
            m = d.get("message") or ""
            self.assertLessEqual(len(m), 2000)
            self.assertEqual(m.splitlines(), [m] if m else [])
            self.assertIsNone(env_line.search(m), m)



DATA = "${DATA_DIR:-./data}"
SOCKET_MOUNT = "${DOCKER_SOCKET:-/var/run/docker.sock}:/var/run/docker.sock"
UPDATER_SERVICE = {   # (design §5.1, owner questions 2 and 7) the whole service, as compose.release.yaml loads
    "image": "${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}-updater:${SANGUITY_VERSION:-latest}",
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
    "environment": {"PUID": "${PUID:-1000}", "PGID": "${PGID:-1000}", "SANGUITY_IMAGE": "${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}"},
    "volumes": [SOCKET_MOUNT, DATA + "/updater:/mailbox"],
    "healthcheck": {"test": ["CMD", "python3", "-I", "/app/updater.py", "alive"], "interval": "60s", "timeout": "5s", "retries": 3},
}


class ComposeService(unittest.TestCase):
    """(Design §5.1) compose.release.yaml's updater: the only service with the Docker socket, no network, the mailbox
    out of web's and receiver's reach."""

    def setUp(self):
        try:
            import yaml
        except ImportError:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        self.yaml = yaml

    def services(self, *path):
        with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
            return self.yaml.safe_load(f)["services"]

    @staticmethod
    def sources(svc):
        return [(v.get("source", "") if isinstance(v, dict) else v.split(":")[0] if not v.startswith("${") else
                 v[:v.index("}") + 1] + v[v.index("}") + 1:].split(":")[0]) for v in svc.get("volumes", [])]

    def test_as_designed(self):
        got = self.services("compose.release.yaml")["updater"]
        self.assertEqual(sorted(got), sorted(UPDATER_SERVICE))
        for k, v in UPDATER_SERVICE.items():
            self.assertEqual(got[k], v, k)

    def test_only_the_updater_mounts_the_socket(self):
        for path, want in ((("compose.release.yaml",), {"updater"}), (("compose.yaml",), set()),
                           (("deploy", "casaos", "Sanguity", "docker-compose.yml"), set())):
            with self.subTest(path[-1]):
                services = self.services(*path)
                self.assertEqual({n for n, svc in services.items() if "docker.sock" in json.dumps(svc.get("volumes", []))}, want)
        self.assertEqual([v for v in self.services("compose.release.yaml")["updater"]["volumes"] if "docker.sock" in v], [SOCKET_MOUNT])

    def test_no_network(self):
        svc = self.services("compose.release.yaml")["updater"]
        self.assertEqual(svc["network_mode"], "none")
        for k in ("ports", "networks", "expose", "privileged", "pid", "ipc", "devices", "env_file"):
            self.assertNotIn(k, svc)

    def test_web_and_receiver_cant_reach_the_mailbox(self):
        services = self.services("compose.release.yaml")
        reach = lambda src: src == DATA or src.startswith(DATA + "/updater")
        for name in ("web", "receiver"):
            self.assertFalse([src for src in self.sources(services[name]) if reach(src)], name)
        self.assertEqual({n for n, svc in services.items() if any(reach(src) for src in self.sources(svc))}, {"setup", "app", "updater"})

    def test_the_image_line_takes_the_version(self):
        # (the release's sed: the first on each line, as sed's s/// without g)
        with open(os.path.join(ROOT, "compose.release.yaml"), encoding="utf-8") as f:
            text = "".join(l.replace("${SANGUITY_VERSION:-latest}", "${SANGUITY_VERSION:-9.9.9}", 1) for l in f)
        self.assertEqual(text, release("9.9.9"))
        self.assertIn("\n    image: ${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}-updater:${SANGUITY_VERSION:-9.9.9}\n", text)
        self.assertIn("\nx-image: &image ${SANGUITY_IMAGE:-ghcr.io/sanguity/sanguity}:${SANGUITY_VERSION:-9.9.9}\n", text)
        self.assertNotIn("${SANGUITY_VERSION:-latest}", text)


class Request(unittest.TestCase):
    """(R2, R3) A request: never twice, never stale, never a downgrade, a cool-down, then claimed and a runner started."""
    NOW = 1_800_000_000

    def setUp(self):
        self.u = load()
        self.site = Site(self, self.u)
        self.w = said(self.u.Watcher)[0]

    def take(self, now=None):
        return said(self.w.take, now or self.NOW)

    def test_a_good_request_starts_a_runner(self):
        u, site, d = self.u, self.site, self.site.d
        site.request(at=self.NOW - 5)
        got, out = self.take()
        st = site.read("status.json")
        self.assertEqual((st["id"], st["state"], st["stage"], st["message"]), (RUN, "preparing", "Starting the update", None))
        hb = site.read("heartbeat.json")
        self.assertEqual(hb["at"], self.NOW, "a heartbeat in the same take")
        self.assertEqual((hb["ready"], hb["why_not"]), (False, u.W_UNDER_WAY), "claimed: no longer ready")
        self.assertEqual(site.runner_started(), [
            ["run", "-d", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp", "--user", "0:0", "--cap-drop", "ALL",
             "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--security-opt", "no-new-privileges:true",
             "--label", "org.sanguity.updater.run=" + RUN, "--name", "sanguity-updater-run-0f0e0d0c",
             "-e", f"PUID={os.getuid()}", "-e", f"PGID={os.getgid()}", "-e", "SANGUITY_IMAGE=" + IMAGE,
             "-v", "/var/run/docker.sock:/var/run/docker.sock", "-v", "/srv/data/updater:/mailbox", "-v", f"{d}:{d}",
             IMG_UPD, "python3", "-I", "/app/updater.py", "run", RUN, "--updater", CID]])
        self.assertIn(f"updater: update {RUN} asked: 9.0.0 to 9.0.1\n", out)
        self.assertIn(f"updater: update {RUN}: the runner started\n", out)
        self.assertEqual(RUN in self.w.seen, True)
        self.assertEqual(self.take(), (None, ""), "taken once")
        self.assertEqual(len(site.runner_started()), 1)

    def test_left_without_an_answer(self):
        u = self.u
        good = os.path.join(temp(self), "good.json")
        put(good, json.dumps(request(at=self.NOW)))

        def text(**over):
            return lambda site: site.request(**{"at": self.NOW, **over})

        def link(site):
            os.symlink(good, os.path.join(site.mbox, "request.json"))

        def fifo(site):
            os.mkfifo(os.path.join(site.mbox, "request.json"), 0o600)

        def big(site):
            t = json.dumps(request(at=self.NOW))
            put(os.path.join(site.mbox, "request.json"), t + " " * (16385 - len(t)))

        def named(site):
            site.status("failed", at=self.NOW - 3000)
            text()(site)

        def taken_before(site):
            text()(site)
            self.w.seen.add(RUN)

        cases = [("a pre-release", text(to="9.0.1-rc.1"), ""), ("a bad digest", text(digest="sha256:XYZ"), ""),
                 ("an unknown key", text(extra=1), ""), ("16385 bytes", big, ""), ("a link", link, ""), ("a FIFO", fifo, ""),
                 ("asked over 10 minutes ago", text(at=self.NOW - 601), f"updater: update {RUN} left: asked over 10 minutes ago\n"),
                 ("ahead", text(at=self.NOW + 61), f"updater: update {RUN} left: asked at a time ahead of this machine's clock\n"),
                 ("the id status.json names", named, ""), ("an id taken before", taken_before, "")]
        for what, make, words in cases:
            with self.subTest(what):
                self.setUp()
                make(self.site)
                before = self.site.read("status.json")
                got, out = self.take()
                if words:
                    self.assertEqual(out, words)
                else:
                    self.assertNotIn("asked", out)
                self.assertEqual(self.site.read("status.json"), before, "no answer")
                self.assertEqual(self.site.runner_started(), [])
                self.assertEqual(self.take(), (None, ""), "and nothing more said")

    def refused(self, words):
        st = self.site.read("status.json")
        self.assertEqual((st["id"], st["state"], st["message"]), (RUN, "failed", words))
        self.assertEqual(self.site.runner_started(), [])

    def test_refused_with_words(self):
        u = self.u
        for to in ("9.0.0", "8.9.9"):
            with self.subTest(to=to):
                self.setUp()
                self.site.request(to=to, at=self.NOW)
                got, out = self.take()
                words = u.F_NOT_NEWER.format(**{"to": to, "from": "9.0.0"})
                self.refused(words)
                self.assertIn(f"updater: update {RUN} refused: {words}\n", out)
        self.setUp()
        self.site.request(at=self.NOW)
        self.site.fake.on("ps -q --no-trunc --filter label=org.sanguity.updater.run --filter status=running", out=RUNNER_CID + "\n")
        got, out = self.take()
        self.assertIsNone(self.site.read("status.json"), "a runner's status is its own")
        self.assertEqual(out, f"updater: update {RUN} refused: {u.W_UNDER_WAY}\n")
        for ran, ok in ((("failed", self.NOW - 599), False), (("failed", self.NOW - 601), True), (("done", self.NOW - 1), True)):
            with self.subTest(ran=ran):
                self.setUp()
                self.site.request(at=self.NOW)
                self.w.ran = ran
                self.take()
                if ok:
                    self.assertEqual(self.site.read("status.json")["state"], "preparing")
                    self.assertEqual(len(self.site.runner_started()), 1)
                else:
                    self.refused(u.F_COOLING)
        self.setUp()
        said(self.w.beat, self.NOW - 10)   # (ready, a moment ago)
        self.site.fake.on("run --rm * check *", out=json.dumps({"ready": False, "why_not": u.W_NOT_RELEASE}))
        self.site.request(at=self.NOW)
        self.take()
        self.refused(u.F_NOT_READY.format(why=u.W_NOT_RELEASE))

    def test_docker_that_cant_say_leaves_it_for_the_next_round(self):
        """Whether a runner is at work unknown (docker ps failed): neither taken nor answered, so asked again next round."""
        site = self.site
        ps = "ps -q --no-trunc --filter label=org.sanguity.updater.run --filter status=running"
        site.request(at=self.NOW)
        site.fake.on(ps, code=1)
        before = site.read("status.json")
        self.assertEqual(self.take(), (None, ""))
        self.assertEqual((site.read("status.json"), site.runner_started()), (before, []))
        self.assertNotIn(RUN, self.w.seen)
        site.fake.on(ps)
        self.take(self.NOW + 2)
        self.assertEqual(site.read("status.json")["state"], "preparing")
        self.assertEqual(len(site.runner_started()), 1)

    def test_a_runner_that_wont_start(self):
        site = self.site
        site.fake.on("run -d --rm *", code=125)
        site.request(at=self.NOW)
        got, out = self.take()
        st = site.read("status.json")
        self.assertEqual((st["state"], st["message"]), ("failed", self.u.F_RUNNER.format(code=125)))
        self.assertIn(RUN, self.w.seen)
        self.assertIsNone(self.w.ran, "a refusal doesn't start the cool-down")

    def test_at_start_the_last_ending_counts(self):
        site = self.site
        site.status("failed", at=self.NOW - 100)
        self.w = said(self.u.Watcher, self.NOW)[0]
        site.request(id="1f0e0d0c-0b0a-4908-8706-050403020100", at=self.NOW)
        self.take()
        st = site.read("status.json")
        self.assertEqual((st["id"], st["state"], st["message"]), ("1f0e0d0c-0b0a-4908-8706-050403020100", "failed", self.u.F_COOLING))


class Mailbox(unittest.TestCase):
    """(R1) The mailbox read and written by the app's rules (server/updater.py), with PUID for the app's own uid."""

    def setUp(self):
        self.u = load()
        self.d = box(self, self.u)

    def test_the_same_protocol_as_the_app(self):
        app = protocol_of(os.path.join(ROOT, "server", "updater.py"))
        mine = protocol_of(os.path.join(ROOT, "docker", "updater.py"))
        self.assertEqual(shapes(mine), shapes(app))
        self.assertEqual(len(shapes(app)), 8)
        for name in ("RUN_ID", "VERSION", "LABEL", "BACKUP_NAME", "ENV_LINE"):
            self.assertEqual(getattr(self.u, name).pattern, app[name].args[0].value, name)
        self.assertEqual(self.u.DIGEST.pattern, protocol_of(os.path.join(ROOT, "server", "updates.py"))["DIGEST"].args[0].value)
        self.assertEqual(self.u.UPDATER_STATES, ast.literal_eval(app["UPDATER_STATES"]))
        self.assertEqual((self.u.PROTOCOL, self.u.MOST), (number(app["PROTOCOL"]), number(app["MOST"])))
        self.assertEqual(self.u.ENDINGS, ast.literal_eval(app["ENDINGS"]))

    def test_reads_and_writes_as_the_app_does(self):
        u, d = self.u, self.d
        hb = {"protocol": 1, "updater": "9.0.0", "at": 1_800_000_000, "project": "sanguity", "ready": True, "why_not": None}
        u.write(u.HEARTBEAT, hb)
        self.assertEqual(u.read(u.HEARTBEAT), hb)
        st = os.stat(os.path.join(d, u.HEARTBEAT))
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid), (0o600, os.getuid(), os.getgid()))
        self.assertEqual([n for n in os.listdir(d) if n.endswith(".tmp")], [])
        text = json.dumps(request())
        put(os.path.join(d, u.REQUEST), text + " " * (16384 - len(text)))
        self.assertEqual(u.read(u.REQUEST), request())
        put(os.path.join(d, u.REQUEST), text + " " * (16385 - len(text)))
        got, out = said(u.read, u.REQUEST)
        self.assertIsNone(got)
        self.assertEqual(out, "updater: request.json left unread (too big)\n")

    def test_refuses_odd_files(self):
        u, d = self.u, self.d
        p = os.path.join(d, u.REQUEST)
        good = os.path.join(temp(self), "good.json")
        put(good, json.dumps(request()))

        def link():
            os.symlink(good, p)

        def fifo():
            os.mkfifo(p, 0o600)

        def text(t):
            return lambda: put(p, t)

        cases = [("a link", link), ("not a file", lambda: os.mkdir(p)), ("not a file", fifo), ("not JSON", text("{")),
                 ("not an object", text("[]")), ("unknown keys", text(json.dumps(request(extra=1)))),
                 ("missing keys", text(json.dumps({k: v for k, v in request().items() if k != "to"}))),
                 ("a value of the wrong kind", text(json.dumps(request(at=True)))),
                 ("a value of the wrong kind", text(json.dumps(request(to="9.0.1-rc.1")))),
                 ("a value of the wrong kind", text(json.dumps(request(digest="sha256:XYZ")))),
                 ("a value of the wrong kind", text(json.dumps(request(protocol=2))))]
        for reason, make in cases:
            with self.subTest(reason):
                make()
                got, out = said(u.read, u.REQUEST)
                self.assertIsNone(got)
                self.assertEqual(out, f"updater: request.json left unread ({reason})\n")
                self.assertEqual(said(u.read, u.REQUEST), (None, ""), "once, until a good read")
                (os.rmdir if os.path.isdir(p) and not os.path.islink(p) else os.remove)(p)
                put(p, json.dumps(request()))
                self.assertEqual(u.read(u.REQUEST), request(), "a good read")
                os.remove(p)

    def test_refuses_an_unsafe_folder(self):
        u, d = self.u, self.d
        elsewhere = temp(self)

        def gone():
            os.rmdir(d)

        def link():
            os.rmdir(d)
            os.symlink(elsewhere, d)

        for what, make in (("isn't there", gone), ("is a link, not a folder", link),
                           ("can be written by others than its owner (mode 770)", lambda: os.chmod(d, 0o770)),
                           ("can be written by others than its owner (mode 702)", lambda: os.chmod(d, 0o702))):
            with self.subTest(what):
                make()
                got, out = said(u.read, u.STATUS)
                self.assertIsNone(got)
                self.assertIn(f"updater: its folder (DATA_DIR/updater) {what}: run docker compose up -d, so setup makes it "
                              "again (PUID's, chmod 700)\n", out)
                got, _ = said(u.write, u.STATUS, {"protocol": 1})
                self.assertIsInstance(got, OSError)
                self.assertEqual(os.listdir(elsewhere), [], "nothing written through a link")
                if os.path.islink(d):
                    os.remove(d)
                if not os.path.isdir(d):
                    os.mkdir(d)
                os.chmod(d, 0o700)
                self.assertEqual(os.listdir(d), [], "nothing left")

    def test_refuses_a_folder_or_file_of_another_owner(self):
        u = self.u
        # weakened: a folder can't be given away without root; PUID made another
        with mock.patch.dict(os.environ, {"PUID": str(os.getuid() + 1)}):
            got, out = said(u.read, u.STATUS)
            self.assertIsNone(got)
            self.assertIn(f"belongs to uid {os.getuid()}, not PUID ({os.getuid() + 1})", out)
            self.assertIsInstance(said(u.write, u.STATUS, {"protocol": 1})[0], OSError)

    def test_writes_are_handed_to_puid(self):
        u, calls = self.u, []
        real_chown, real_replace = os.fchown, os.replace
        # weakened: chown is root's; the call recorded
        with mock.patch.object(u.os, "fchown", side_effect=lambda fd, a, b: calls.append(("fchown", a, b)) or real_chown(fd, a, b)), \
                mock.patch.object(u.os, "replace", side_effect=lambda a, b: calls.append(("replace",)) or real_replace(a, b)):   # weakened: the order recorded
            u.write(u.STATUS, {"protocol": 1})
        self.assertEqual(calls, [("fchown", os.getuid(), os.getgid()), ("replace",)])

    def test_a_planted_link_is_replaced_never_followed(self):
        u, d = self.u, self.d
        target = os.path.join(temp(self), "target")
        put(target, "keep")
        os.symlink(target, os.path.join(d, u.STATUS))
        doc = {"protocol": 1, "id": RUN, "state": "failed", "at": 1}
        u.write(u.STATUS, doc)
        self.assertFalse(os.path.islink(os.path.join(d, u.STATUS)))
        self.assertEqual(u.read(u.STATUS), doc)
        with open(target) as f:
            self.assertEqual(f.read(), "keep")

    def test_bad_puid_reads_and_writes_nothing(self):
        for env in ({"PUID": "0"}, {"PUID": "x"}, {"PUID": ""}, {"PGID": "y"}):
            with self.subTest(env):
                u = load()
                d = box(self, u, env)
                put(os.path.join(d, u.REQUEST), json.dumps(request()))
                got, out = said(u.read, u.REQUEST)
                self.assertIsNone(got)
                self.assertIsInstance(said(u.write, u.STATUS, {"protocol": 1})[0], OSError)
                self.assertEqual(out, "updater: PUID and PGID must be numbers, and PUID not 0 (in .env, as for the other "
                                      "services): nothing is read or written until they are\n")
                self.assertEqual(said(u.read, u.REQUEST), (None, ""), "once")
                self.assertEqual(os.listdir(d), [u.REQUEST])


if __name__ == "__main__":
    unittest.main(verbosity=2)
