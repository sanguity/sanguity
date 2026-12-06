"""(#1195) deploy/check.py's version check, as release.yml's version job runs it: the templates name the version being
released, and a prerelease tag (v0.2.0-rc.2) previews its release, so the same tree passes with --version 0.2.0-rc.2
and with no --version (CHANGELOG.md's newest), as the templates job runs it. Another version still fails.

Needs PyYAML, as deploy/check.py does: check.yml's templates job runs this on the system Python with Ubuntu's."""
import os, re, subprocess, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(ROOT, "deploy", "check.py")

try:
    import yaml  # noqa: F401
    HAVE_YAML = True
except ImportError:
    HAVE_YAML = False


def newest():
    with open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8") as f:
        return next(v for v in re.findall(r"^## \[([^\]]+)\]", f.read(), re.M) if v != "Unreleased")


def run(*args):
    p = subprocess.run([sys.executable, CHECK, *args], capture_output=True, text=True, timeout=120)
    return p.returncode, [l for l in p.stdout.splitlines() if l.startswith("FAIL")]


class Versions(unittest.TestCase):
    def setUp(self):   # not a skip: a missing PyYAML fails, saying how to fix it
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")

    def test_the_release(self):
        self.assertEqual(run(), (0, []), "no --version: CHANGELOG.md's newest, as the templates job runs it")
        self.assertEqual(run("--version", newest()), (0, []))

    def test_a_prerelease_previews_its_release(self):
        v = newest()
        for pre in (f"{v}-rc.2", f"{v}-beta.1", f"{v}-rc.1+build.5"):
            self.assertEqual(run("--version", pre), (0, []), pre)

    def test_another_version_fails(self):
        major, minor, patch = (int(x) for x in newest().split("."))
        for other in (f"{major}.{minor}.{patch + 1}", f"{major}.{minor + 1}.0-rc.1", f"{major + 1}.0.0"):
            code, fails = run("--version", other)
            self.assertEqual(code, 1, other)
            self.assertTrue(fails and all("is the version being released" in f for f in fails), (other, fails))


if __name__ == "__main__":
    unittest.main()
