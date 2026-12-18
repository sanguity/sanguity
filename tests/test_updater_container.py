"""(#1598) The updater's image and the release files it reads: the app image's own compose file (its version written in,
as the release's asset has it) and docker/update.json, the release's one-click policy. Stdlib only. The updater itself
(slice 3), against a fake docker on PATH (design §7)."""
import ast, contextlib, importlib.util, io, json, os, re, shutil, stat, sys, tempfile, unittest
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
        log = os.path.join(d, "argv")
        with open(os.path.join(d, "docker"), "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {log}\n[ "$FAIL" != "$1" ]\n')
        os.chmod(os.path.join(d, "docker"), 0o755)
        # weakened: a fake docker first on PATH
        with mock.patch.dict(os.environ, {"PATH": d + os.pathsep + os.environ["PATH"], "FAIL": ""}):
            self.assertEqual(u.tools(), [])
        with open(log) as f:
            self.assertEqual(f.read().splitlines(), ["--version", "compose version"])
        # weakened: the same fake, failing its compose
        with mock.patch.dict(os.environ, {"PATH": d, "FAIL": "compose"}):
            self.assertEqual(u.tools(), ["docker compose version failed."])
        # weakened: no docker installed
        with mock.patch.object(u.shutil, "which", return_value=None):
            self.assertIn("isn't installed", u.tools()[0])

    def test_anything_else_is_usage(self):
        u = load()
        for argv in ([], ["update"], ["version", "x"]):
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


def temp(test, mode=0o700):
    d = tempfile.mkdtemp(prefix="sanguity-updater-")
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
