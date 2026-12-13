"""(#1598) The updater's image and the release files it reads: the app image's own compose file (its version written in,
as the release's asset has it) and docker/update.json, the release's one-click policy. Stdlib only. Slice 3 adds the
fake-docker tests."""
import ast, contextlib, importlib.util, io, os, re, sys, tempfile, unittest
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
        self.assertLessEqual(names, {"os", "sys", "shutil", "subprocess"})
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
