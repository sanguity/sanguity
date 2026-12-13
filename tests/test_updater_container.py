"""(#1598) The updater's image and the release files it reads: the app image's own compose file (its version written in,
as the release's asset has it) and docker/update.json, the release's one-click policy. Stdlib only. Slice 3 adds the
fake-docker tests."""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
