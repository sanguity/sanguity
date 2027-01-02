"""Which of check.yml's jobs a pull request runs (.github/scripts/changes.py): documentation alone runs none but the
changelog check (and the templates job for the docs deploy/check.py reads, #1195), the install templates alone only
the templates job, tests alone only the tests, and anything else, or any change to CI itself, everything that can be
affected. And a release's notes (.github/scripts/changelog.py, #1179): the overview and Upgrade notes, within GitHub's
125,000 characters, ready before the version's heading is cut."""
import contextlib, datetime, fnmatch, hashlib, io, json, os, re, subprocess, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".github", "scripts"))
import changes
import changelog
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # updater_path.py

try:
    import yaml
except ImportError:   # not a skip: without it the workflow's tests would check nothing; workflow() fails, saying how to fix it
    yaml = None

ALL = {"app": True, "image": True, "templates": True}


def run(*paths, **kw):
    return changes.classify(list(paths), **kw)


class Changes(unittest.TestCase):
    def test_documentation_alone_runs_nothing(self):
        self.assertEqual(run("CODE_OF_CONDUCT.md", "LICENSE", ".github/ISSUE_TEMPLATE/bug.yml", ".github/pull_request_template.md"),
                         {"app": False, "image": False, "templates": False})

    def test_documentation_deploy_check_reads_runs_the_templates_job(self):
        """(#1195) deploy/check.py checks the docs' `docker compose run` commands and the version CHANGELOG.md
        releases: a pull request that brings back `setup rebuild` in the README, or cuts a release without bumping the
        templates, fails before it merges. Still neither the tests nor the image."""
        for p in ("README.md", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "docs/database.md", "docs/screenshots/overview.png"):
            self.assertEqual(run(p), {"app": False, "image": False, "templates": True}, p)

    def test_templates_alone(self):
        self.assertEqual(run("deploy/truenas/sanguity/templates/docker-compose.yaml", "deploy/check.py"),
                         {"app": False, "image": False, "templates": True})

    def test_tests_and_tools_skip_the_image(self):
        self.assertEqual(run("tests/test_api.py", "tools/screenshots.py"), {"app": True, "image": False, "templates": False})
        for p in ("tests/docker_smoke.py", "tests/url_base_smoke.py", "tests/offsite_recover_smoke.py", "tests/test_ocr.py", "tests/test_scan_labs.py", "tests/fixtures/ocr/scan.png",   # (#1178)
                  "tests/updater_path.py"):   # (#1598)
            self.assertTrue(run(p)["image"], (p, "the image jobs run it"))

    def test_the_slim_tool_runs_the_image_jobs(self):
        """(#1321, cold-load 3a) tools/slim.py runs in the image's build, so changing it runs the image jobs."""
        self.assertTrue(run("tools/slim.py")["image"])
        self.assertTrue(run("tools/join.py")["image"], "and joins the pages' scripts")
        self.assertFalse(run("tools/make_icons.py")["image"])

    def test_app_code_runs_tests_and_image(self):
        for p in ("www/js/app.js", "www/css/tokens.css", "www/login.html",   # styles and pages: test_css_tokens.py (#252)
                  "watch/receiver.py", "requirements.txt", "build.py", "server/importers/pdf_layouts/x.json"):
            self.assertEqual(run(p, "CODE_OF_CONDUCT.md"), {"app": True, "image": True, "templates": False}, p)

    def test_what_deploy_check_reads_runs_the_templates_job_too(self):
        """(#1195) The settings and files the server opens (server/*.py), the web container's nginx.conf and
        .env.example: deploy/check.py checks the templates against each."""
        for p in ("server/db.py", "server/config.py", "server/importers/fhir.py", "nginx.conf", ".env.example"):
            self.assertEqual(run(p), ALL, p)

    def test_compose_and_docker_run_everything(self):
        for p in ("compose.release.yaml", "docker/app.Dockerfile"):
            self.assertEqual(run(p), ALL, p)

    def test_ci_itself_and_pushes_run_everything(self):
        self.assertEqual(run(".github/workflows/check.yml"), ALL)
        self.assertEqual(run(".github/scripts/changes.py", "README.md"), ALL)
        self.assertEqual(run(".github/codeql/codeql-config.yml"), ALL, "code scanning's settings are CI too")
        self.assertEqual(run("README.md", everything=True), ALL)
        self.assertEqual(run(), ALL, "no list of changes: run everything")

    def test_a_changelog_fragment_is_documentation(self):
        """(suggestion box #77) A pull request whose only documentation is its changelog fragment runs just the changelog
        check: deploy/check.py doesn't read the fragments, so not the templates job either."""
        self.assertEqual(run("changelog.d/1234.fixed.md"), {"app": False, "image": False, "templates": False})
        self.assertEqual(run("changelog.d/1234.fixed.md", "README.md")["templates"], True, "the README still runs it")

    def test_something_new_counts_as_code(self):
        self.assertEqual(run("brand-new-folder/thing.py"), {"app": True, "image": True, "templates": False})

    def test_the_templates_jobs_own_tests_run_it(self):
        """(#1757) tests/test_deploy_check.py and tests/test_deploy_stores.py run only in the templates job: a pull
        request that changes only one of them runs that job (and the tests job, as any test does)."""
        for p in ("tests/test_deploy_check.py", "tests/test_deploy_stores.py"):
            self.assertEqual(run(p), {"app": True, "image": False, "templates": True}, p)


class ReleaseNotes(unittest.TestCase):
    """(#1179) The GitHub release's notes: the overview, the Upgrade notes and a link to every change, at most 125,000
    characters; the repo's own changelog and overview pass as they are."""

    def write(self, changelog_text, overviews=None, fragments=None, policy=None):
        """CHANGELOG.md, docs/release-notes/ and changelog.d/ (fragments: {name: text}) in a folder of their own."""
        d = tempfile.mkdtemp(prefix="sanguity-notes-")
        self.dir = d
        os.makedirs(os.path.join(d, "changelog.d"))
        for name, text in (fragments or {}).items():
            with open(os.path.join(d, "changelog.d", name), "w", encoding="utf-8") as f:
                f.write(text)
        with open(os.path.join(d, "CHANGELOG.md"), "w", encoding="utf-8") as f:
            f.write(changelog_text)
        os.makedirs(os.path.join(d, "notes"))
        for v, text in (overviews or {}).items():
            with open(os.path.join(d, "notes", v + ".md"), "w", encoding="utf-8") as f:
                f.write(text)
        with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as f:
            json.dump(policy or {"release": "1.3.0", "one_click_from": "0.4.0", "manual_steps": False}, f)
        for name, value in (("PATH", os.path.join(d, "CHANGELOG.md")), ("OVERVIEWS", os.path.join(d, "notes")),
                            ("FRAGMENTS", os.path.join(d, "changelog.d")), ("POLICY", os.path.join(d, "update.json"))):
            # weakened: the policy file is the scratch folder's like CHANGELOG.md, so fold is tested without the repo's update.json
            p = mock.patch.object(changelog, name, value)
            p.start()
            self.addCleanup(p.stop)

    def check(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            return changelog.check(*args), err.getvalue()

    def test_the_repos_own(self):
        self.assertEqual(self.check(), (0, ""), "CHANGELOG.md and docs/release-notes/ as they are")

    def test_the_overview_and_upgrade_notes_and_a_link(self):
        big = "- a change\n" * 20000   # about 240,000 characters: more than a release takes
        self.write("# Changelog\n\n## [Unreleased]\n\n"
                   "## [1.2.0] - 2026-01-02\n\n### Added\n- a thing\n\n### Upgrade notes\n\nNothing to do.\n\n"
                   "[Unreleased]: https://example.invalid\n",
                   {"1.3.0": "# Sanguity 1.3.0\n\nWhat it is. The [templates](/deploy/), [here](#install), [out](https://example.org/x).\n"},
                   {"1.added.md": big, "2.upgrade.md": "See [it](README.md#up).\n"})
        self.assertEqual(self.check(), (0, ""), "1.3.0's overview checked with the fragments' section as its section")
        text, errors = changelog.release_notes("1.3.0", tag="v1.3.0", unreleased=True)
        self.assertEqual(errors, [])
        self.assertLess(len(text), 125_000)
        self.assertTrue(text.startswith("# Sanguity 1.3.0"))
        self.assertIn("## Upgrade notes\n\nSee [it](https://github.com/sanguity/sanguity/blob/v1.3.0/README.md#up).", text)
        self.assertIn("[templates](https://github.com/sanguity/sanguity/blob/v1.3.0/deploy/)", text, "the repo's links are the tag's")
        self.assertIn("[here](#install)", text)
        self.assertIn("[out](https://example.org/x)", text)
        self.assertIn("[CHANGELOG.md](https://github.com/sanguity/sanguity/blob/v1.3.0/CHANGELOG.md)", text)
        self.assertNotIn("a change", text, "the changes themselves are in CHANGELOG.md")
        self.assertIsNone(changelog.release_notes("1.3.0")[0], "not before its heading is cut, for the release itself")
        # 1.2.0 has no overview: its section as it is
        text, errors = changelog.release_notes("1.2.0")
        self.assertEqual(errors, [])
        self.assertTrue(text.startswith("### Added\n- a thing"))

    def test_a_prerelease_uses_its_releases(self):
        self.write("## [Unreleased]\n\n## [1.3.0] - 2026-02-01\n\n- x\n\n### Upgrade notes\n\nNothing to do.\n",
                   {"1.3.0": "# Sanguity 1.3.0\n"})
        text, errors = changelog.release_notes("1.3.0-rc.1", tag="v1.3.0-rc.1")
        self.assertEqual(errors, [])
        self.assertTrue(text.startswith("# Sanguity 1.3.0\n\n## Upgrade notes\n\nNothing to do."), text[:80])
        self.assertIn("ghcr.io/sanguity/sanguity:1.3.0-rc.1", text)

    def test_too_long_or_no_upgrade_notes_fails(self):
        self.write("## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n" + "- a change\n" * 12000 + "\n### Upgrade notes\n\nNothing.\n")
        status, err = self.check()
        self.assertEqual(status, 1)
        self.assertIn("more than a GitHub release takes", err)
        self.write("## [Unreleased]\n", {"1.3.0": "# x\n" * 70000}, {"1.fixed.md": "- y\n"})
        self.assertIn("shorten docs/release-notes/1.3.0.md", self.check()[1])
        self.write("## [Unreleased]\n\n## [1.3.0] - 2026-02-01\n\n- y\n", {"1.3.0": "# x\n"})
        self.assertIn("has no ### Upgrade notes", self.check()[1])
        self.write("## [Unreleased]\n", {"next": "# x\n"}, {"1.fixed.md": "- y\n"})
        self.assertIn("isn't named for a version", self.check()[1])

    def test_a_blank_line_inside_a_list_fails(self):
        """(#1204) A blank line between two items makes the whole list loose, every item spaced out when rendered."""
        tail = "\n### Upgrade notes\n\nNothing to do.\n"
        self.write("## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n### Fixed\n- one\n  more of one\n\n- two\n" + tail)
        status, err = self.check()
        self.assertEqual(status, 1)
        self.assertIn("line 8: a blank line between two items of a list", err)
        self.write("## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n### Added\n- one\n\n### Fixed\n- two\n- three\n" + tail)
        self.assertEqual(self.check(), (0, ""), "a blank line before a heading is not inside a list")


class Fragments(unittest.TestCase):
    """(suggestion box #77) Each pull request adds its changelog entry as a file of its own, changelog.d/<n>.<section>.md,
    so no two pull requests edit the same lines of CHANGELOG.md; the release folds them in (changelog.py fold)."""
    write, check = ReleaseNotes.write, ReleaseNotes.check
    RELEASED = ("## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n### Added\n- a thing\n\n### Upgrade notes\nNothing to do.\n\n"
                "[Unreleased]: https://github.com/sanguity/sanguity/compare/v1.2.0...dev\n"
                "[1.2.0]: https://github.com/sanguity/sanguity/compare/v1.1.0...v1.2.0\n")

    def changelog_text(self):
        with open(changelog.PATH, encoding="utf-8") as f:
            return f.read()

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = changelog.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_fold_waits_for_the_policy(self):
        self.write(self.RELEASED, fragments={"5.fixed.md": "- five\n", "9.upgrade.md": "- **Back up** first (#9).\n"},
                   policy={"release": "1.2.0", "one_click_from": "0.4.0", "manual_steps": False})
        status, out, err = self.main("fold", "1.3.0")
        self.assertEqual(status, 1)
        self.assertIn("docker/update.json says release 1.2.0", err)
        self.assertIn("- **Back up** first (#9).", err, "the Upgrade notes to read")
        self.assertEqual(self.changelog_text(), self.RELEASED, "nothing changed")
        self.assertEqual(sorted(os.listdir(os.path.join(self.dir, "changelog.d"))), ["5.fixed.md", "9.upgrade.md"])

    def test_a_good_set_passes(self):
        self.write(self.RELEASED, fragments={
            "12.fixed.md": "- Sources → Phone and watch: a fix wrapped\n  onto a second line (#12).\n",
            "12-2.fixed.md": "- Another fix of the same issue (#12).\n",
            "3.added.md": "- Something new (#3).\n",
            "5.upgrade.md": "Take a backup first.\n\n- one step\n- another\n",
            "README.md": "# How to add one\n\nNot a fragment.\n"})
        self.assertEqual(self.check(), (0, ""))

    def test_each_mistake_fails_with_its_message(self):
        for name, text, said in (
                ("1234.md", "- x\n", "changelog.d/1234.md isn't named <number>.<section>.md"),
                ("fix-the-thing.fixed.md", "- x\n", "changelog.d/fix-the-thing.fixed.md isn't named <number>.<section>.md"),
                ("12.typo.md", "- x\n", "changelog.d/12.typo.md: \"typo\" isn't a section"),
                ("12.fixed.md", " \n\n", "changelog.d/12.fixed.md is empty"),
                ("12.fixed.md", "### Fixed\n- x\n", "changelog.d/12.fixed.md: line 1 is a heading"),
                ("12.fixed.md", "- one\n\n- two\n", "changelog.d/12.fixed.md: line 2: a blank line between two items of a list")):
            self.write(self.RELEASED, fragments={name: text})
            status, err = self.check()
            self.assertEqual(status, 1, name)
            self.assertIn(said, err, name)
        self.write(self.RELEASED.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n- a line of the old way\n"))
        status, err = self.check()
        self.assertEqual(status, 1)
        self.assertIn("lines under ## [Unreleased]: add a fragment in changelog.d/ instead", err)

    def test_unreleased_orders_by_section_then_number(self):
        self.write(self.RELEASED, fragments={
            "20.fixed.md": "- twenty\n", "3-2.fixed.md": "- three again\n", "3-10.fixed.md": "- three, tenth\n",
            "3.fixed.md": "- three\n", "10.added.md": "- ten\n", "7.upgrade.md": "Do seven.\n", "1.security.md": "- one\n",
            "2.changed.md": "- two\n", "4.removed.md": "- four\n"})
        want = ("### Added\n- ten\n\n### Changed\n- two\n\n### Removed\n- four\n\n"
                "### Fixed\n- three\n- three again\n- three, tenth\n- twenty\n\n### Security\n- one\n\n### Upgrade notes\nDo seven.")
        self.assertEqual(changelog.unreleased(), want)
        self.assertEqual(self.main("unreleased"), (0, want + "\n", ""))

    def test_fold_cuts_the_release(self):
        self.write(self.RELEASED, fragments={"5.fixed.md": "- five (#5).\n", "2.added.md": "- two (#2).\n",
                                             "README.md": "# How to add one\n"})
        self.assertEqual(self.main("fold", "1.3.0", "--date", "2026-03-04"), (0, "", ""))
        text = self.changelog_text()
        self.assertTrue(text.startswith("## [Unreleased]\n\n## [1.3.0] - 2026-03-04\n\n### Added\n- two (#2).\n\n"
                                        "### Fixed\n- five (#5).\n\n### Upgrade notes\nNothing to do.\n\n## [1.2.0] - 2026-01-02\n"), text)
        self.assertTrue(text.endswith("\n\n[Unreleased]: https://github.com/sanguity/sanguity/compare/v1.3.0...dev\n"
                                      "[1.3.0]: https://github.com/sanguity/sanguity/compare/v1.2.0...v1.3.0\n"
                                      "[1.2.0]: https://github.com/sanguity/sanguity/compare/v1.1.0...v1.2.0\n"), text)
        self.assertEqual(os.listdir(os.path.join(self.dir, "changelog.d")), ["README.md"], "the fragments are gone")
        self.assertEqual(self.check("--release"), (0, ""))
        notes, errors = changelog.release_notes("1.3.0")
        self.assertEqual(errors, [])
        self.assertTrue(notes.startswith("### Added\n- two (#2).\n\n### Fixed\n- five (#5).\n\n### Upgrade notes\nNothing to do.\n"))
        # a version already there is refused, and nothing changes
        with open(os.path.join(self.dir, "changelog.d", "6.fixed.md"), "w", encoding="utf-8") as f:
            f.write("- six\n")
        status, out, err = self.main("fold", "1.3.0")
        self.assertEqual(status, 1)
        self.assertIn("1.3.0 is already in CHANGELOG.md", err)
        self.assertEqual(self.changelog_text(), text)
        self.assertIn("6.fixed.md", os.listdir(os.path.join(self.dir, "changelog.d")))

    def test_fold_takes_the_upgrade_fragment_and_todays_date(self):
        self.write(self.RELEASED, fragments={"5.fixed.md": "- five\n", "9.upgrade.md": "- **Back up** first (#9).\n"})
        self.assertEqual(self.main("fold", "1.3.0")[0], 0)
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        self.assertIn(f"## [1.3.0] - {today}\n\n### Fixed\n- five\n\n### Upgrade notes\n- **Back up** first (#9).\n\n## [1.2.0]",
                      self.changelog_text())

    def test_fold_refuses_without_fragments_or_with_bad_ones(self):
        self.write(self.RELEASED)
        status, _, err = self.main("fold", "1.3.0")
        self.assertEqual(status, 1)
        self.assertIn("no fragments in changelog.d/", err)
        self.write(self.RELEASED, fragments={"5.typo.md": "- five\n"})
        self.assertEqual(self.main("fold", "1.3.0")[0], 1)
        self.assertEqual(self.changelog_text(), self.RELEASED)

    def test_the_release_check_fails_while_a_fragment_is_left(self):
        self.write(self.RELEASED, fragments={"5.fixed.md": "- five\n"})
        self.assertEqual(self.check(), (0, ""), "between releases, fragments are how it should be")
        status, err = self.check("--release")
        self.assertEqual(status, 1)
        self.assertIn("changelog.d/ still has 1 fragment", err)
        with open(os.path.join(changelog.ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
            self.assertIn("python3 -I .github/scripts/changelog.py check --release", f.read(), "the tag's check")
        job = workflow()["jobs"]["changelog"]
        self.assertIn("changelog.py check", " ".join(s.get("run", "") for s in job["steps"]))


class Digests(unittest.TestCase):
    """(#1598) The release's notes end with both images' digests, once, and the notes leave room for that line."""
    write = ReleaseNotes.write
    A, U = "sha256:" + "a" * 64, "sha256:" + "b" * 64

    def main(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        # weakened: the command reads the notes from stdin
        with mock.patch.object(sys, "stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = changelog.main(list(args))
        return status, out.getvalue(), err.getvalue()

    def test_the_line_ends_the_notes(self):
        body = "### Fixed\n- x\n\n---\nEvery change: [CHANGELOG.md](u).\n"
        text, errors = changelog.with_digests(body, self.A, self.U)
        self.assertEqual(errors, [])
        self.assertEqual(text, body.rstrip() + f"\n\nImage digests (one-click update): app {self.A}  updater {self.U}\n")

    def test_digests_idempotent_and_replaces(self):
        once = changelog.with_digests("notes\n", self.A, self.U)[0]
        self.assertEqual(changelog.with_digests(once, self.A, self.U)[0], once)
        new = changelog.with_digests(once, self.U, self.A)[0]
        self.assertEqual(new.count("Image digests (one-click update):"), 1)
        self.assertTrue(new.endswith(f"app {self.U}  updater {self.A}\n"))

    def test_bad_digests_or_too_long_refused(self):
        for app in ("sha256:" + "A" * 64, "sha256:" + "a" * 63, "sha512:" + "a" * 64, "a" * 64, ""):
            with self.subTest(app=app):
                self.assertEqual(self.main("digests", "--app", app, "--updater", self.U, stdin="n\n")[:2], (1, ""))
        self.assertIsNone(changelog.with_digests("x" * changelog.LIMIT, self.A, self.U)[0])

    def test_the_notes_are_kept_byte_for_byte_but_the_old_line(self):
        for ch in ("\x85", "\u2028", "\x0b", "\x0c", "\x1c"):
            with self.subTest(ch=repr(ch)):
                text = changelog.with_digests(f"a{ch}b\nc\r\nd\n", self.A, self.U)[0]
                self.assertTrue(text.startswith(f"a{ch}b\nc\r\nd\n\n"), repr(text))
        old = "Image digests (one-click update): app x  updater y"
        text = changelog.with_digests(f"notes\n{old}\r\nmore\n", self.A, self.U)[0]
        self.assertEqual(text, f"notes\nmore\n\nImage digests (one-click update): app {self.A}  updater {self.U}\n")

    def test_the_command(self):
        status, out, err = self.main("digests", "--updater", self.U, "--app", self.A, stdin="n\n")
        self.assertEqual((status, err), (0, ""))
        self.assertTrue(out.endswith(f"updater {self.U}\n"))

    def test_notes_leave_room_for_the_line(self):
        head = "## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n### Fixed\n" + "- y\n" * 100
        tail = "\n\n### Upgrade notes\nNothing to do.\n"
        self.write(head + "- z" + tail)
        text = changelog.release_notes("1.2.0")[0]
        pad = changelog.LIMIT - changelog.DIGESTS_ROOM - len(text) + 1   # one over the room
        self.write(head + "- z" + "z" * pad + tail)
        self.assertIn("more than a GitHub release takes", changelog.release_notes("1.2.0")[1][0])
        self.write(head + "- z" + "z" * (pad - 1) + tail)
        self.assertEqual(changelog.release_notes("1.2.0")[1], [], "exactly the room left is still fine")

    def test_the_footer_names_the_updater(self):
        self.write("## [Unreleased]\n\n## [9.9.9] - 2026-12-19\n\n### Fixed\n- x\n\n### Upgrade notes\nNothing to do.\n")
        text, errors = changelog.release_notes("9.9.9", tag="v9.9.9")
        self.assertEqual(errors, [])
        self.assertIn("One-click updates: the optional `ghcr.io/sanguity/sanguity-updater:9.9.9` "
                      "([README](https://github.com/sanguity/sanguity/blob/v9.9.9/README.md#one-click-updates-optional)).", text)
        self.assertIn("Upgrading: [README](", text)


class Stage(unittest.TestCase):
    """(#1196) The release's stage in words, from one place (STAGE, server/general.py): the GitHub release's title,
    the release notes' and the README's "What beta means", and the page's (its footer and About read /api/me's)."""
    def test_the_title(self):
        with mock.patch.object(changelog, "stage", lambda: "beta"):
            self.assertEqual(changelog.title("0.2.0"), "Sanguity 0.2.0 (beta)")
            self.assertEqual(changelog.title("0.2.0-rc.1"), "Sanguity 0.2.0-rc.1", "a prerelease keeps its own")
        with mock.patch.object(changelog, "stage", lambda: ""):
            self.assertEqual(changelog.title("1.0.0"), "Sanguity 1.0.0", "no stage, no label")
        with open(os.path.join(changelog.ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
            wf = f.read()
        self.assertIn("changelog.py title", wf)
        self.assertNotIn('--title "Sanguity', wf, "the title is the tooling's, with the stage")

    def test_every_place_agrees(self):
        s = changelog.stage()   # (test_settings: the server's, in /api/me and About)
        newest = sorted((n[:-3] for n in os.listdir(changelog.OVERVIEWS) if changelog.VERSION.match(n[:-3])), key=changelog.key)[-1]
        for path in ("README.md", os.path.join("docs", "release-notes", newest + ".md")):
            with open(os.path.join(changelog.ROOT, path), encoding="utf-8") as f:
                text = f.read()
            if s:
                self.assertIn(f"## What {s} means\n", text, path)
            else:
                self.assertNotRegex(text, r"(?m)^## What \w+ means$", f"{path}: no stage, no block")
        for js in ("nav.js", "gen-about.js"):   # the page's tag is /api/me's, not its own words
            with open(os.path.join(changelog.ROOT, "www", "js", js), encoding="utf-8") as f:
                self.assertNotIn('"beta"', f.read(), js)


def workflow():
    """.github/workflows/check.yml as YAML (PyYAML, as tests/test_deploy_check.py reads the templates): the jobs and
    their steps, not its text, so an edit that keeps the words and changes the structure doesn't pass. (YAML 1.1 reads a
    bare `on` as True.)"""
    if yaml is None:
        raise AssertionError("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
    with open(os.path.join(changelog.ROOT, ".github", "workflows", "check.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    wf["on"] = wf.pop(True, wf.get("on"))
    return wf


class TestShards(unittest.TestCase):
    """The tests job in shards run at once (check.yml's matrix.shard): every shard a step names is in the matrix and runs
    at least one test file, and every test step names one, so a step can't be left in a shard that never runs."""

    # a shard, or a shard on a full run only (the performance budgets), and nothing else
    SHARD_IF = re.compile(r"matrix\.shard == (\d+)(?: && needs\.changes\.outputs\.full == 'true')?")

    def test_every_step_in_a_shard_that_runs(self):
        job = workflow()["jobs"]["tests"]
        shards = set(job["strategy"]["matrix"]["shard"])
        self.assertTrue(shards and all(isinstance(n, int) for n in shards), "the tests job has a shard matrix")
        steps = job["steps"]
        marks = [(st, self.SHARD_IF.fullmatch(str(st["if"]))) if "if" in st else (st, None) for st in steps]
        named = [int(m.group(1)) for st, m in marks if m]
        self.assertGreater(len(named), 60, "the steps were read")
        self.assertLessEqual(set(named), shards, "a step names a shard the matrix hasn't: it would never run")
        odd = [str(st["if"]) for st, m in marks if "matrix.shard" in str(st.get("if", "")) and not m]
        self.assertEqual(odd, [], "a shard written any other way than `if: matrix.shard == N` (&& a full run) isn't read here")
        elsewhere = [st.get("name", st.get("run", ""))[:60] for st in steps
                     if any("matrix.shard" in str(v) for k, v in st.items() if k != "if")]
        self.assertEqual(elsewhere, [], "matrix.shard read in a step other than its `if:` isn't read here")
        outside = [k for k, v in job.items() if k != "steps" and "matrix.shard" in yaml.safe_dump(v)]   # (the job's name, if, env...)
        self.assertEqual(outside, [], "matrix.shard read in the job outside its steps isn't read here")
        tests_in = {n: 0 for n in shards}
        for st, m in marks:
            if re.search(r"\bpython3?\b[^\n]*(tests/\w+\.py|-m unittest)", str(st.get("run", ""))):   # any way of running a test file
                self.assertTrue(m, "a test step marked with its shard (else it runs in every one): " + str(st.get("name", st["run"]))[:80])
                tests_in[int(m.group(1))] += 1
        self.assertTrue(all(tests_in.values()), tests_in)

    def test_no_test_waits_for_its_file(self):
        """A step whose file is gone fails: it isn't skipped."""
        self.assertTrue(self.SHARD_IF.fullmatch("matrix.shard == 5"))
        for path in ("tests/test_phone_meds.py", "tests/test_phone*.py", "tests/test_series.py", "tests/test_handed.py", "tests/test_api.py", "tests/test_*.py", "tests/test_importer*.py", "tests/test_series_more.py"):
            self.assertIsNone(self.SHARD_IF.fullmatch(f"matrix.shard == 3 && hashFiles('{path}') != ''"), path)


class ScanLabsRealTesseract(unittest.TestCase):
    """The scanned lab reports step (#1672) passes only on RealTesseract's two tests with the goal of 15 an expected
    failure, and its failure message says the step also fails when the goal is met, so the expected failure can go."""

    def test_the_step_and_its_message(self):
        steps = [st for job in workflow()["jobs"].values() for st in job.get("steps", [])
                 if 'tests/test_scan_labs.py -v RealTesseract > "$out"' in str(st.get("run", ""))]
        self.assertEqual(len(steps), 1)
        run = steps[0]["run"]
        self.assertIn('grep -q "^Ran 2 tests in" "$out" && grep -q "^OK (expected failures=1)$" "$out"', run)
        echo = re.search(r'\|\| \{ echo "([^"]*)"; exit 1; \}\s*$', run)
        self.assertTrue(echo, run)
        self.assertIn("didn't run", echo.group(1))
        self.assertIn("unexpected success", echo.group(1))
        self.assertIn("expected-failure mark", echo.group(1))


class ScanLabsRealTesseractJob(unittest.TestCase):
    """The scanned lab reports job step (#1672) passes only when RealTesseractJob's one test ran and passed: "Ran 1 test"
    and a plain OK (a skipped run prints "OK (skipped=1)", which fails ^OK$)."""

    def test_the_step_needs_the_one_test_to_run_and_pass(self):
        steps = [st for job in workflow()["jobs"].values() for st in job.get("steps", [])
                 if 'tests/test_scan_labs.py -v RealTesseractJob > "$out"' in str(st.get("run", ""))]
        self.assertEqual(len(steps), 1)
        run = steps[0]["run"]
        self.assertIn('grep -q "^Ran 1 test in" "$out" && grep -q "^OK$" "$out"', run)
        self.assertRegex(run, r'\|\| \{ echo "RealTesseractJob didn\'t run or didn\'t pass"; exit 1; \}\s*$')


class BrowserParts(unittest.TestCase):
    """The browser job's matrix (changes.py's parts): the quick smoke part on a pull request or a push to main; every
    part of tests/browser_check.py, smoke too, on a full run (the nightly, on demand, a release, the full-ci label) or
    when the browser check or CI itself changes. The performance budgets run only on a full run too (check.yml)."""

    def test_the_parts_are_browser_checks(self):
        every, quick = changes.browser_parts()
        self.assertEqual(quick, ("smoke",))
        self.assertIn("smoke", every)
        self.assertGreaterEqual(len(every), 12)
        self.assertEqual(changes.plan(["www/js/app.js"], full=True)["parts"], list(every))

    def test_a_pull_request_runs_smoke(self):
        for paths in (["www/js/app.js"], ["server/db.py", "tests/test_api.py"]):
            out = changes.plan(paths)
            self.assertEqual((out["full"], out["parts"]), (False, ["smoke"]), paths)
        out = changes.plan([], everything=True)   # a push to main: every job, the browser check's smoke part
        self.assertEqual((out["app"], out["full"], out["parts"]), (True, False, ["smoke"]))

    def test_a_full_run_runs_every_other_part(self):
        for out in (changes.plan(["www/js/app.js"], full=True),   # the nightly, on demand, a release, full-ci
                    changes.plan(["tests/browser_check.py"]),   # the browser check itself
                    changes.plan([".github/workflows/check.yml"])):   # CI itself
            self.assertTrue(out["full"])
            self.assertIn("pages-6", out["parts"])
            self.assertIn("smoke", out["parts"], "a change that breaks smoke shows on its own pull request")

    def test_check_yml_reads_the_parts_and_marks_full_runs(self):
        wf = workflow()
        jobs = wf["jobs"]
        self.assertEqual(jobs["browser"]["strategy"]["matrix"]["part"], "${{ fromJSON(needs.changes.outputs.parts) }}")
        self.assertEqual(wf["on"]["pull_request"]["types"], ["opened", "synchronize", "reopened", "labeled"])
        # the changes step makes a run full on each of these, and passes --full to changes.py
        step = next(st for st in jobs["changes"]["steps"] if st.get("id") == "c")["run"]
        flat = re.sub(r"\s*\\\n\s*", " ", step)   # (the shell's line continuations joined)
        when = flat[flat.index("if [ "):flat.index("; then")].strip()
        tests = sorted(t.strip() for t in when[len("if "):].split("||"))   # any one of them: joined by || alone
        self.assertEqual(tests, sorted([
            '[ "${{ github.event_name }}" = "schedule" ]', '[ "${{ github.event_name }}" = "workflow_dispatch" ]',
            "[ \"${{ startsWith(github.ref, 'refs/tags/') }}\" = \"true\" ]",
            "[ \"${{ contains(github.event.pull_request.labels.*.name, 'full-ci') }}\" = \"true\" ]"]), when)
        self.assertEqual(step.count("changes.py $full"), 1)
        self.assertEqual(step.count("changes.py --all $full"), 1)
        # ...and those four, nothing else, make it full; the job passes it on; only the performance budgets read it, on
        # exactly this line (one reader by design: a second one is a change to look at, so it fails here)
        self.assertEqual(step[step.index("; then") + len("; then"):step.index("\nfi")].strip(), "full=--full")
        self.assertEqual(step.count("full="), 2, "full is set empty, then to --full on a full run, nowhere else")
        self.assertIn('\nfull=""\n', "\n" + step, "a run is the usual one unless a trigger makes it full")
        for trigger in ("schedule", "workflow_dispatch", "workflow_call"):   # (the nightly, on demand, a release)
            self.assertIn(trigger, wf["on"])
        for job in ("tests", "browser"):   # (they read what changes says)
            self.assertEqual(jobs[job]["needs"], "changes", job)
        self.assertEqual(jobs["changes"]["outputs"]["full"], "${{ steps.c.outputs.full }}")
        readers = []   # every `outputs.full` / `outputs['full']` in the workflow, wherever it's read
        def walk(x, where):
            if isinstance(x, dict):
                for k, v in x.items():
                    walk(v, where + [str(k)])
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, where + [str(i)])
            elif isinstance(x, str) and ("outputs.full" in x or "outputs['full']" in x):
                readers.append((where[:2] + where[-1:], x))
        walk(jobs, [])
        self.assertEqual(sorted(readers), sorted([
            (["changes", "outputs", "full"], "${{ steps.c.outputs.full }}"),
            (["tests", "steps", "if"], "matrix.shard == 4 && needs.changes.outputs.full == 'true'")]), readers)
        perf = next(st for st in jobs["tests"]["steps"] if "Performance budgets" in st.get("name", ""))
        self.assertEqual(perf["if"], "matrix.shard == 4 && needs.changes.outputs.full == 'true'")
        self.assertEqual(jobs["browser"]["if"], "needs.changes.outputs.app == 'true'")


class TestActionsPinned(unittest.TestCase):
    """Every action a workflow uses is pinned by its full commit SHA, with the version it is in a comment (#1589), so a
    moved or hijacked tag can't change what CI runs."""

    def test_every_uses_is_a_sha_with_a_version_comment(self):
        wdir = os.path.join(changelog.ROOT, ".github", "workflows")
        pinned = re.compile(r"uses:\s+[\w.-]+/[\w./-]+@[0-9a-f]{40}\s+# v\d")
        bad = []
        for name in sorted(os.listdir(wdir)):
            if not name.endswith((".yml", ".yaml")):
                continue
            with open(os.path.join(wdir, name), encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    if re.search(r"\buses:\s", line) and not re.search(r"uses:\s+\./", line) and not pinned.search(line):
                        bad.append(f"{name}:{n}: {line.strip()}")
        self.assertEqual(bad, [])


class TestInstallStepRetries(unittest.TestCase):
    """The step that installs Playwright and Chromium (apt and a browser download) retries each network call with a
    timeout, in every job that has it, so one failed or hung mirror isn't a failed run (#1645)."""

    def test_install_step_retries(self):
        found = 0
        for jname, job in workflow()["jobs"].items():
            for st in job.get("steps", []):
                if "playwright install" not in st.get("run", ""):
                    continue
                found += 1
                run, where = st["run"], f"{jname}: {st.get('name')}"
                self.assertIn("Acquire::Retries", run, where)
                self.assertRegex(run, r"for \w+ in 1 2 3", where)
                self.assertIn("timeout ", run, where)
                self.assertIn("sleep ", run, where)
                self.assertNotIn("--with-deps", run, where)   # one retried call for apt, one for the download
                self.assertNotIn("apt-get update", run, where)   # install-deps runs its own
                self.assertRegex(run, r"sudo timeout -k 10 120 .*-m playwright install-deps chromium", where)   # the timeout inside sudo: it can't kill a root process from outside
                self.assertIn("DPkg::Lock::Timeout", run, where)   # in apt's config: playwright runs apt-get itself
                self.assertNotRegex(run, r"timeout \d+ sudo", where)
                self.assertRegex(run, r"retry .*playwright install-deps", where)
                self.assertRegex(run, r"retry .*playwright install chromium", where)
                self.assertNotIn("sudo -E", run, where)   # the python path is absolute: no environment needed
                self.assertIn("sudo dpkg --configure -a || true", run, where)   # a timeout mid-unpack leaves dpkg interrupted
                self.assertIn("120", run, where)
                self.assertRegex(run, r"\$\?|\$rc", where)   # the echo names the try's exit code
                self.assertRegex(run, r'\[ "\$try" -lt 3 \] && \{.*sleep 15', where)   # no sleep after the last try
        self.assertGreaterEqual(found, 2)


class TestSmokeRetry(unittest.TestCase):
    """docker_smoke's retry after a restart (#1645): a reset is retried for a read only, a refusal for any call, the
    watch receiver's /healthz goes through the same retry, and the workflow waits for it after a restart."""

    def smoke(self):
        sys.path.insert(0, os.path.join(changelog.ROOT, "tests"))
        import docker_smoke
        return docker_smoke

    def test_may_retry(self):
        import urllib.error
        may_retry = self.smoke().may_retry
        reset, refused = ConnectionResetError(104, "reset"), ConnectionRefusedError(111, "refused")
        self.assertTrue(may_retry(reset, True))
        self.assertFalse(may_retry(reset, False))
        self.assertTrue(may_retry(urllib.error.URLError(refused), False))
        self.assertTrue(may_retry(urllib.error.URLError(reset), True))
        self.assertFalse(may_retry(urllib.error.URLError(reset), False))
        self.assertFalse(may_retry(TimeoutError(), True))

    def test_fetch_retries_a_read_after_a_reset_once(self):
        smoke = self.smoke()
        calls, waited = [], []

        def opener(r, timeout):
            calls.append(r)
            if len(calls) == 1:
                raise ConnectionResetError(104, "reset")
            return mock.MagicMock(status=200, headers={}, read=lambda: b"ok",
                                  __enter__=lambda s: s, __exit__=lambda *a: False)
        st, _, body = smoke.fetch(opener, "http://x:8731/healthz", True, "http://x:8731", wait=waited.append)
        self.assertEqual((st, body, len(calls), waited), (200, b"ok", 2, ["http://x:8731"]))
        calls.clear()

        def always(r, timeout):
            calls.append(r)
            raise ConnectionResetError(104, "reset")
        with self.assertRaises(ConnectionResetError):
            smoke.fetch(always, "u", True, "b", wait=lambda b: None)
        self.assertEqual(len(calls), 2)
        calls.clear()
        with self.assertRaises(ConnectionResetError):   # a change isn't sent again after a reset
            smoke.fetch(always, "u", False, "b", wait=lambda b: None)
        self.assertEqual(len(calls), 1)

    def test_receiver_check_goes_through_the_retry(self):
        import inspect
        src = inspect.getsource(self.smoke().main)
        self.assertNotIn("urllib.request.urlopen(a.receiver", src)
        self.assertIn("a.receiver", src)

    def test_wait_polls_the_apps_health_path(self):
        import inspect
        self.assertIn('"/api/healthz"', inspect.getsource(self.smoke()._wait_for))

    def test_wait_keeps_polling_through_a_5xx(self):
        import urllib.error
        smoke = self.smoke()
        answers = [urllib.error.HTTPError("u", 502, "bad gateway", {}, None), urllib.error.HTTPError("u", 503, "x", {}, None),
                   urllib.error.URLError(ConnectionRefusedError()), mock.MagicMock()]

        def urlopen(url, timeout):
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a
        with mock.patch.object(smoke.urllib.request, "urlopen", urlopen), mock.patch.object(smoke.time, "sleep"):
            smoke._wait_for("http://x")
        self.assertEqual(answers, [], "polled until the app answered, not at nginx's 502")
        with mock.patch.object(smoke.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("u", 404, "n", {}, None)):
            smoke._wait_for("http://x")   # a 404 is an answer (the receiver has no /api/healthz)

    def test_workflow_waits_for_the_receiver_too(self):
        with open(os.path.join(changelog.ROOT, ".github", "workflows", "check.yml"), encoding="utf-8") as f:
            lines = [l for l in f if "8730/api/healthz" in l and "seq 1" in l]
        self.assertGreaterEqual(len(lines), 4)
        for l in lines:
            self.assertIn("8731/healthz", l, l)

def unlisted(test_files, wf):
    """The test files (tests/test_*.py names) check.yml doesn't both compile (its "Python files compile" step, a glob
    there too) and run in a step of their own (python tests/test_x.py, or unittest discover's pattern), each with what
    it lacks. Importer tests (test_importer_*.py) are found by the discover step, as CONTRIBUTING says."""
    import fnmatch, shlex
    compiled, ran = [], []
    for job in wf["jobs"].values():
        for st in job.get("steps", []):
            run = str(st.get("run", ""))
            if run.startswith("python -m py_compile "):
                compiled += [a.removeprefix("tests/") for a in shlex.split(run)[3:] if a.startswith("tests/")]
                continue
            ran += re.findall(r"\bpython3?\b(?: -I)? tests/(test_\w+\.py)\b", run)
            ran += re.findall(r"-m unittest discover -s tests -p \"([^\"]+)\"", run)
    return sorted(f"{name}: " + " and ".join(what for what, places in (("not compiled", compiled), ("not run", ran))
                                             if not any(fnmatch.fnmatchcase(name, p) for p in places))
                  for name in test_files
                  if not name.startswith("test_importer_") and not all(any(fnmatch.fnmatchcase(name, p) for p in places)
                                                                     for places in (compiled, ran)))


# the test files of the phone app's engine
PHONE_TESTS = ["test_series.py", "test_handed.py"] + [f"test_phone_{n}.py" for n in """mode key backup restore meds reminders zones zones_walk schedule taking timeline reader review type file labs
documents overview add undo undo_walk words keep left activity move more steady big losses full""".split()]


def wrongly_conditioned(wf):
    """The tests job's steps conditioned on a file (hashFiles): each would be skipped, not fail, once its file is gone or renamed."""
    return [f"{st['if']}: {st.get('run')}" for st in wf["jobs"]["tests"]["steps"] if "hashFiles" in str(st.get("if", ""))]


class ReferenceBranch(unittest.TestCase):
    """The branch `reference` (the last Python release) is checked as dev is, and check.yml has the phone app's
    tests."""

    def test_a_push_runs_the_checks(self):
        self.assertEqual(workflow()["on"]["push"]["branches"], ["main", "dev", "reference", "rust"])   # rust added: owner OK 2026-12-31

    def test_the_tests_run_in_seven_shards(self):
        job = workflow()["jobs"]["tests"]
        self.assertEqual(job["strategy"]["matrix"]["shard"], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(job["timeout-minutes"], 35)

    def test_the_phone_tests_are_compiled_and_run(self):
        self.assertEqual(len(PHONE_TESTS), 33)
        self.assertEqual(unlisted(PHONE_TESTS, workflow()), [])

    def test_each_is_in_shard_5_to_7_and_runs_when_its_file_is_there(self):
        steps = workflow()["jobs"]["tests"]["steps"]
        ran, compiled = [], []
        for st in steps:
            run = str(st.get("run", ""))
            found = re.findall(r"tests/(test_(?:phone[\w*]*|series|handed)\.py)", run)
            if not found or run.startswith("python -m py_compile build.py"):
                continue
            self.assertEqual(len(found), 1, run)
            self.assertRegex(str(st.get("if", "")), r"^matrix\.shard == [567]$", run)
            (compiled if run.startswith("python -m py_compile ") else ran).append(found[0])
        self.assertEqual(sorted(ran), sorted(set(ran)), "a file run twice")
        self.assertLessEqual(set(PHONE_TESTS), set(ran))   # a later part may add its own
        self.assertLessEqual({"test_phone*.py", "test_series.py", "test_handed.py"}, set(compiled))
        self.assertEqual(wrongly_conditioned(workflow()), [])

    def test_the_checkout_comes_first(self):
        """The tests are in it."""
        first = workflow()["jobs"]["tests"]["steps"][0]
        self.assertTrue(first.get("uses", "").startswith("actions/checkout@"), first)
        self.assertNotIn("if", first)
        self.assertNotIn("path", first.get("with", {}))

    def test_code_scanning_runs_on_it(self):
        with open(os.path.join(changelog.ROOT, ".github", "workflows", "codeql.yml"), encoding="utf-8") as f:
            wf = yaml.safe_load(f)
        on = wf.get("on", wf.get(True))   # (YAML 1.1 reads a bare `on` as True)
        for event in ("push", "pull_request"):
            self.assertEqual(on[event]["branches"], ["main", "dev", "reference", "rust"], event)   # rust added: owner OK 2026-12-31

    def test_a_condition_on_a_file_fails_it(self):
        for bad in ("matrix.shard == 5 && hashFiles('tests/test_phone_meds.py') != ''",
                    "matrix.shard == 5 && hashFiles('tests/test_phone_med.py') != ''",   # mistyped: it would never run
                    "matrix.shard == 5 && hashFiles('test_phone_meds.py') != ''",
                    "matrix.shard == 5 && hashFiles('tests/test_phone_meds.py') == ''"):
            wf = workflow()
            next(st for st in wf["jobs"]["tests"]["steps"] if st.get("run") == "python tests/test_phone_meds.py")["if"] = bad
            self.assertEqual(wrongly_conditioned(wf), [f"{bad}: python tests/test_phone_meds.py"])


class TestFilesInCI(unittest.TestCase):
    """Every test file is compiled and run by check.yml (a step of its own), but the importers' own, which its discover
    step finds (#1341's review: tests/test_taxreport.py ran nowhere)."""

    def test_every_test_file_is_in_check_yml(self):
        names = sorted(os.path.basename(p) for p in os.listdir(os.path.join(changelog.ROOT, "tests"))
                       if p.startswith("test_") and p.endswith(".py"))
        self.assertGreater(len(names), 80)
        self.assertEqual(unlisted(names, workflow()), [], "add each to check.yml's compile step and as a step of its own")

    def test_a_planted_test_file_fails_it(self):
        wf = workflow()
        self.assertEqual(unlisted(["test_api.py", "test_importers.py", "test_importer_planted.py"], wf), [])
        self.assertEqual(unlisted(["test_planted.py"], wf), ["test_planted.py: not compiled and not run"])
        compile_step = next(st for st in wf["jobs"]["tests"]["steps"] if str(st.get("run", "")).startswith("python -m py_compile "))
        compile_step["run"] += " tests/test_planted.py"
        self.assertEqual(unlisted(["test_planted.py"], wf), ["test_planted.py: not run"])
        wf["jobs"]["tests"]["steps"].append({"run": "python tests/test_planted.py"})
        self.assertEqual(unlisted(["test_planted.py"], wf), [])


class TemplatesJob(unittest.TestCase):
    """(#1757) The templates job checks the stores' words against deploy/store.yaml and runs stores.py's tests."""
    def test_it_runs_the_stores_check(self):
        runs = [str(st.get("run", "")) for st in workflow()["jobs"]["templates"]["steps"]]
        self.assertIn("/usr/bin/python3 -I deploy/stores.py --check", runs)
        self.assertIn("/usr/bin/python3 -I tests/test_deploy_stores.py", runs)

    def test_the_catalogs_are_pinned_in_the_tree(self):
        """(#1758, #1757) The stores' repositories at commits deploy/catalogs.env gives, none written in a workflow: the
        nightly runs main's check.yml on dev's tree, so a commit in it was the last release's (2026-12-21: library 2.3.19
        there, 2.3.23 in dev's app)."""
        pins = dict(re.findall(r"^([A-Z_]+)=(\S+)$", self.read("deploy", "catalogs.env"), re.M))
        self.assertEqual(sorted(pins), ["CASAOS_APPSTORE", "CASAOS_BUILD", "TRUENAS_APPS", "TRUENAS_VALIDATION"])
        for name, pin in pins.items():
            self.assertRegex(pin, r"^ghcr\.io/truenas/apps_validation:slim@sha256:[0-9a-f]{64}$" if name == "TRUENAS_VALIDATION" else r"^[0-9a-f]{40}$", name)
        # owner OK 2026-12-22 (#1757 slices 5-8 Q2): was ef9dc240 in check.yml, library 2.3.23's; 2.3.24 is the newest there
        self.assertEqual(pins["TRUENAS_APPS"], "2a91d653479b62e196fe6c9eab50fbac9750ff62")
        run = next(str(st["run"]) for st in workflow()["jobs"]["templates"]["steps"] if "truenas/apps.git" in str(st.get("run", "")))
        self.assertLess(run.index(". deploy/catalogs.env"), run.index("cd /tmp/truenas-apps"))
        self.assertIn('git fetch -q --depth 1 --filter=blob:none origin "$TRUENAS_APPS"', run)
        for f in ("check.yml", "deploy-test.yml", "release.yml"):
            self.assertEqual(re.findall(r"origin [0-9a-f]{40}", self.read(".github", "workflows", f)), [], f)

    def read(self, *path):
        with open(os.path.join(changelog.ROOT, *path), encoding="utf-8") as f:
            return f.read()

    def test_it_runs_truenas_own_checks(self):
        """(#1758) TrueNAS's own metadata check finds nothing to change in a copy of the app at the pinned commit, and its
        port check no default taken; the job has time for their renders."""
        job = workflow()["jobs"]["templates"]
        runs = "\n".join(str(st.get("run", "")) for st in job["steps"])
        self.assertIn("'/ix-dev/*/*/questions.yaml' '/ix-dev/community/sanguity/'", runs)
        self.assertIn("/usr/bin/python3 .github/scripts/check_metadata.py --train community --app sanguity", runs)
        self.assertIn("/usr/bin/python3 .github/scripts/port_validation.py", runs)
        step = next(st for st in job["steps"] if "check_metadata.py" in str(st.get("run", "")))
        self.assertEqual(step.get("working-directory"), "/tmp/truenas-apps")
        self.assertNotIn("push", step["run"])
        lines = step["run"].splitlines()   # a copy of its own each run, never cp -r into what's there (#1758 review M1)
        self.assertLess(lines.index("rm -rf ix-dev/community/sanguity"),
                        lines.index('cp -r "$GITHUB_WORKSPACE/deploy/truenas/sanguity" ix-dev/community/sanguity'))
        self.assertEqual(job.get("permissions", workflow().get("permissions")), {"contents": "read"})
        self.assertEqual(job["timeout-minutes"], 15)


class UpdaterJob(unittest.TestCase):
    """(#1598, design §7 paths 1 and 2) The updater job: an install of 9.0.0 with the updater, updated by Update now to
    9.0.1, then to a 9.0.2 that stops after migrating, which goes back; its images from a local registry pinned by
    digest; the logs when it fails; everything removed after."""

    def test_path_1(self):
        job = workflow()["jobs"]["updater"]
        self.assertEqual(job["needs"], "changes")
        self.assertEqual(job["if"], "needs.changes.outputs.image == 'true'")
        self.assertLessEqual(job["timeout-minutes"], 75)   # owner OK 2026-12-18 (updater 4): was 40; path 2 may wait out up's 20 minutes
        runs = [str(st.get("run", "")) for st in job["steps"]]
        self.assertTrue([r for r in runs if re.search(r"docker run -d --name registry .*registry:2@sha256:[0-9a-f]{64}", r)])
        self.assertTrue([r for r in runs if 'python3 "$GITHUB_WORKSPACE/tests/updater_path.py" --to 9.0.1' in r])
        # bash -e lets a command inverted with ! fail without ending the step: each such check ends it itself
        inverted = [line.strip() for r in runs for line in r.splitlines() if line.strip().startswith("! ")]
        self.assertTrue(inverted)
        for line in inverted:
            self.assertRegex(line, r"\|\| \{ echo .+; exit 1; \}$")
        dump = [st for st in job["steps"] if st.get("if") == "failure()"]
        self.assertTrue(dump and "docker compose logs" in dump[0]["run"])
        # the dump goes on past a line that fails, so each shows what it can
        self.assertRegex(dump[0]["run"], r"^set \+e +# weakened: ")
        self.assertNotIn("|| true", dump[0]["run"])
        # the wait for the updater on 9.0.1 asks again after an exec that fails
        waits = [line.strip() for r in runs for line in r.splitlines() if line.strip().startswith("v=$(")]
        self.assertTrue(waits)
        for line in waits:
            self.assertTrue(line.endswith(' || v=""'), line)
        last = job["steps"][-1]
        self.assertEqual(last.get("if"), "always()")
        self.assertIn("docker compose down -v", last["run"])
        self.assertIn("docker rm -f registry", last["run"])
        self.assertNotIn("updater", workflow()["jobs"]["check"].get("needs", []), "an image job, as docker and upgrade")

    def test_path_2(self):
        """(Updater 4) A 9.0.2 whose app stops after its schema step, built in CI only (server/db.py put back after),
        is gone back from: rolled_back, its table gone, the newest run saying so; each inverted check ends its step."""
        job = workflow()["jobs"]["updater"]
        self.assertLessEqual(job["timeout-minutes"], 75)
        runs = [str(st.get("run", "")) for st in job["steps"]]
        build = [r for r in runs if 'SCHEMA.append("CREATE TABLE made_by_9_0_2(x INTEGER);")' in r]
        self.assertEqual(len(build), 1)
        self.assertIn("git checkout -- docker/update.json compose.release.yaml server/db.py", build[0])
        self.assertLess(build[0].index("made_by_9_0_2"), build[0].index("build 9.0.2"))
        self.assertLess(build[0].index("build 9.0.2"), build[0].index("git checkout -- "))
        self.assertTrue([r for r in runs if 'python3 "$GITHUB_WORKSPACE/tests/updater_path.py" --to 9.0.2 --expect rolled_back' in r])
        checks = [r for r in runs if "made_by_9_0_2'" in r and "rolled_back" in r]
        self.assertTrue(checks)
        self.assertIn("is None", checks[0].split("made_by_9_0_2'", 1)[1].splitlines()[0], "absent")
        self.assertIn("r['state'] == 'rolled_back'", checks[0])
        inverted = [line.strip() for r in runs for line in r.splitlines() if line.strip().startswith("! ")]
        self.assertGreaterEqual(len(inverted), 4)
        for line in inverted:
            self.assertRegex(line, r"\|\| \{ echo .+; exit 1; \}$")
        dump = [st for st in job["steps"] if st.get("if") == "failure()"]
        self.assertIn("updater-path2.log", dump[0]["run"])

    def test_the_upgrade_is_from_the_last_release_people_have(self):
        """The upgrade job's "previous" is the release before this commit, never a prerelease of the one being made: at
        v0.4.0, after v0.4.0-rc.1, it's v0.3.7, which is what people upgrade from."""
        run = next(st["run"] for st in workflow()["jobs"]["upgrade"]["steps"] if "git describe" in str(st.get("run")))
        line = next(l.strip() for l in run.splitlines() if "git describe" in l)
        with tempfile.TemporaryDirectory() as d:
            def git(*a):
                subprocess.run(["git", "-c", "user.name=ci", "-c", "user.email=ci@example.org", *a], cwd=d, check=True, capture_output=True)
            git("init", "-q")
            for tag in ("v0.3.6", "v0.3.7", "v0.4.0-rc.1", "v0.4.0"):
                git("commit", "-q", "--allow-empty", "-m", tag)
                git("tag", tag)
            got = {}
            for at in ("v0.3.7", "v0.4.0-rc.1", "v0.4.0"):
                git("checkout", "-q", at)
                got[at] = subprocess.run(["bash", "-c", line + '; echo "$prev"'], cwd=d, capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(got, {"v0.3.7": "v0.3.6", "v0.4.0-rc.1": "v0.3.7", "v0.4.0": "v0.3.7"})

    def test_path_3(self):
        """(#1971) Path 3a restarts Docker mid-update and checks recovery mode finishes it; path 3b makes a run stuck
        between compose files with different services, checks WHAT-HAPPENED.txt (PUID, 0600), the stuck words on
        Settings > Install, and that the hand commands (including restore --rollback) restore the database."""
        job = workflow()["jobs"]["updater"]
        runs = [str(st.get("run", "")) for st in job["steps"]]
        reg = [r for r in runs if "docker run -d --name registry " in r]
        self.assertEqual(len(reg), 1)
        p3a = [str(st["run"]) for st in job["steps"] if st.get("name", "").startswith("Path 3a (#1971): restart Docker")]
        self.assertEqual(len(p3a), 1)
        for need in ("docker update --restart unless-stopped registry", "sudo systemctl restart docker", "sanguity-updater-recover-", '"--recover"',
                     "health=healthy", "recoveries", "interrupted while applying; a runner finds out how far it got",
                     "Finding out how far the interrupted update got", 'test "$(sudo stat -c \'%u %a\' data/updater/runner.json)" = "0 600"',
                     "sudo test ! -e data/updater/WHAT-HAPPENED.txt",
                     '! sudo grep -rq fictional-1598 data/updater "$RUNNER_TEMP/updater-path3a.log"'):
            self.assertIn(need, p3a[0], need)
        build3 = [r for r in runs if "made_by_9_0_4" in r and "build 9.0.4" in r]
        self.assertEqual(len(build3), 1)
        self.assertIn("ci-old-only", build3[0])
        self.assertIn("ci-new-only", build3[0])
        self.assertIn("start_period: 15s", build3[0])
        self.assertIn("git checkout -- docker/update.json compose.release.yaml server/db.py", build3[0])
        self.assertLess(build3[0].index("build 9.0.4"), build3[0].index("git checkout -- docker/update.json compose.release.yaml server/db.py"))
        p3b = [str(st["run"]) for st in job["steps"] if st.get("name", "").startswith("Path 3b (#1971): stuck run")]
        self.assertEqual(len(p3b), 1)
        for need in ("--to 9.0.4 --start", 'test "$(stat -c \'%u %g %a\' data/updater/WHAT-HAPPENED.txt)" = "$(id -u) $(id -g) 600"',
                     "test -r data/updater/WHAT-HAPPENED.txt", "restore --rollback /backups/",
                     "for svc in app web receiver ci-new-only ci-old-only",
                     'python3 "$GITHUB_WORKSPACE/tests/updater_path.py" --stuck-words --to 9.0.4 --backup "$backup"',
                     'test "$(sudo stat -c \'%u %a\' data/updater/runner.json)" = "0 600"',
                     '! sudo grep -rq fictional-1598 data/updater "$RUNNER_TEMP/updater-path3b.log"'):
            self.assertIn(need, p3b[0], need)
        self.assertLess(p3b[0].index("docker compose stop ci-new-only"), p3b[0].index("Sanguity was stopped."))
        dump = [st for st in job["steps"] if st.get("if") == "failure()"]
        for need in ("updater-path3a-cli.log", "updater-path3a.log", "updater-path3b.log", "install-p3", "install-p3b",
                     "WHAT-HAPPENED.txt", "runner.json"):
            self.assertIn(need, dump[0]["run"], need)
        last = job["steps"][-1]
        for need in ("install-p3", "install-p3b", "--remove-orphans"):
            self.assertIn(need, last["run"], need)

    def test_the_mailbox_after_each_path(self):
        """(Updater 4, review M1) After each path: the secret looked for as root (runner.json is root's, 0600: a grep
        that can't read it would pass), runner.json root's and 0600, and no WHAT-HAPPENED.txt (neither run was stuck)."""
        job = workflow()["jobs"]["updater"]
        for name in ("Updated (design §7, path 1)", "Rolled back (design §7, path 2)"):
            with self.subTest(name):
                (run,) = [str(st["run"]) for st in job["steps"] if st.get("name", "").startswith(name)]
                lines = [line.strip() for line in run.splitlines()]
                (secret,) = [line for line in lines if "fictional-1598 data/updater" in line]
                self.assertTrue(secret.startswith("! sudo grep -rq fictional-1598 data/updater "), secret)
                self.assertIn('test "$(sudo stat -c \'%u %a\' data/updater/runner.json)" = "0 600"', lines)
                self.assertIn("sudo test ! -e data/updater/WHAT-HAPPENED.txt", lines)

    def test_the_readme_takes_it_out(self):
        steps = workflow()["jobs"]["updater"]["steps"]
        names = [st.get("name", "") for st in steps]
        rb = next(i for i, n in enumerate(names) if n.startswith("Rolled back (design §7, path 2)"))
        rm_i = next(i for i, n in enumerate(names) if n == "README's way to take the updater out (One-click updates)")
        self.assertGreater(rm_i, rb)
        run = str(steps[rm_i]["run"])
        self.assertIn("sed -i '/^COMPOSE_PROFILES=updater$/d' .env", run)
        self.assertIn("docker compose --profile updater rm -sf updater", run)
        self.assertIn('test -z "$(docker compose --profile updater ps -a -q updater)"', run)
        self.assertIn("docker compose ps --status running --services | grep -qx app", run)
        self.assertFalse([line for line in run.splitlines() if line.strip().startswith("! ")])


def release_workflow():
    """.github/workflows/release.yml as YAML, read as workflow() reads check.yml."""
    if yaml is None:
        raise AssertionError("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
    with open(os.path.join(changelog.ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    wf["on"] = wf.pop(True, wf.get("on"))
    return wf


class ReleaseWorkflow(unittest.TestCase):
    """(#1598) release.yml builds both images, attests them, and writes their digests into the notes before publishing;
    a tag (the owner's) still starts it, and nothing else. check.yml's release-image job is its dry run."""

    def test_only_a_tag_starts_it(self):
        self.assertEqual(release_workflow()["on"], {"push": {"tags": ["v*"]}})

    def test_both_images_built_and_attested(self):
        job = release_workflow()["jobs"]["image"]
        steps = {s.get("id"): s for s in job["steps"] if s.get("id")}
        self.assertEqual((steps["app"]["with"]["file"], steps["updater"]["with"]["file"]), ("docker/app.Dockerfile", "docker/updater.Dockerfile"))
        self.assertEqual(steps["app"]["with"]["platforms"], steps["updater"]["with"]["platforms"])
        self.assertEqual(job["outputs"], {"app_digest": "${{ steps.app.outputs.digest }}", "updater_digest": "${{ steps.updater.outputs.digest }}"})
        attests = [s["with"]["subject-digest"] for s in job["steps"] if "attest-build-provenance" in s.get("uses", "")]
        self.assertEqual(sorted(attests), ["${{ steps.app.outputs.digest }}", "${{ steps.updater.outputs.digest }}"])
        self.assertEqual({job["permissions"].get(k) for k in ("id-token", "attestations")}, {"write"})
        self.assertNotIn("artifact-metadata", job["permissions"])
        for s in job["steps"]:
            if "attest-build-provenance" in s.get("uses", ""):
                self.assertIs(s["with"]["create-storage-record"], False)
        self.assertEqual(release_workflow()["env"]["UPDATER_IMAGE"], "ghcr.io/sanguity/sanguity-updater")

    def test_the_released_images_use_no_cache_shared_with_other_jobs(self):
        """The cache of one job is readable and writable by every other job of the run, so a released image is built from
        what its own steps fetch only; the images the build's set-up actions pull are pinned by digest."""
        job = release_workflow()["jobs"]["image"]
        for s in job["steps"]:
            if "build-push-action" in s.get("uses", ""):
                self.assertNotIn("cache-from", s["with"])
                self.assertNotIn("cache-to", s["with"])
        with open(os.path.join(changelog.ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
            self.assertNotIn("type=gha", f.read())
        by = {s["uses"].split("@")[0]: s["with"] for s in job["steps"] if s.get("uses", "").startswith("docker/setup-")}
        self.assertRegex(by["docker/setup-qemu-action"]["image"], r"^tonistiigi/binfmt@sha256:[0-9a-f]{64}$")
        self.assertIs(by["docker/setup-qemu-action"]["cache-image"], False)
        self.assertRegex(by["docker/setup-buildx-action"]["driver-opts"], r"^image=moby/buildkit@sha256:[0-9a-f]{64}$")
        self.assertIs(by["docker/setup-buildx-action"]["cache-binary"], False)

    def test_the_line_is_written_before_publishing(self):
        steps = release_workflow()["jobs"]["release"]["steps"]
        runs = [str(s.get("run", "")) for s in steps]
        line = next(i for i, r in enumerate(runs) if "changelog.py digests" in r)
        publish = next(i for i, r in enumerate(runs) if "--draft=false" in r)
        self.assertLess(line, publish)
        self.assertIn('"$IMAGE" "$UPDATER_IMAGE"', runs[next(i for i, r in enumerate(runs) if "ghcr.io/token" in r)])
        self.assertTrue(any("actions/checkout" in s.get("uses", "") for s in steps[:line]))

    def test_an_empty_draft_body_is_refused_before_the_digests(self):
        run = next(str(s["run"]) for s in release_workflow()["jobs"]["release"]["steps"] if "changelog.py digests" in str(s.get("run", "")))
        guard = "grep -q '^Every change: ' body.md || {"
        self.assertIn(guard, run)
        self.assertLess(run.index(guard), run.index("changelog.py digests"))
        self.assertLess(run.index("--json body"), run.index(guard))

    def test_other_jobs_hold_no_new_permission(self):
        for name, job in release_workflow()["jobs"].items():
            if name != "image":
                self.assertNotIn("id-token", job.get("permissions", {}), name)

    def test_check_yml_dry_runs_the_release_plumbing(self):
        steps = workflow()["jobs"]["release-image"]["steps"]
        run = "\n".join(str(s.get("run", "")) for s in steps)
        self.assertIn("--platform linux/amd64,linux/arm64,linux/arm/v7", run)
        self.assertIn("-f docker/updater.Dockerfile", run)
        self.assertIn("changelog.py digests", run)
        self.assertIn("updates.release_digests", run)
        lines = [l.strip() for l in run.splitlines()]
        multi = [l for l in lines if "--platform linux/amd64,linux/arm64,linux/arm/v7" in l]
        self.assertEqual(len(multi), 1)
        self.assertNotIn("--load", multi[0], "a multi-platform build can't be loaded")
        single = [l for l in lines if "-t sanguity-release-updater:ci" in l]
        self.assertEqual(len(single), 1)
        self.assertIn("docker buildx build --load", single[0], "the buildx builder keeps an unloaded image in its cache only")
        app = [l for l in lines if "-t sanguity-release:ci" in l]
        self.assertEqual(len(app), 1)
        self.assertIn("docker buildx build --load", app[0])
        self.assertIn("set -o pipefail", run)
        self.assertFalse(re.search(r"\b(push|--push|gh release|docker login)\b", run.replace("docker compose", "")), "a dry run: nothing pushed or published")


class StoresJob(unittest.TestCase):
    """(#1757) release.yml's stores job attaches the stores' files to the published release, not a prerelease's: made by
    deploy/stores.py bundle with the digest the image job pushed, uploaded to the tag's own release and nowhere else.
    check.yml's templates job is its dry run: the same command with a made-up digest, nothing attached."""
    BUNDLE = 'deploy/stores.py bundle --version "$VERSION" --digest "$DIGEST" --out dist'

    def test_the_job(self):
        jobs = release_workflow()["jobs"]
        job = jobs["stores"]
        self.assertEqual(job["needs"], ["version", "image", "release"])
        self.assertEqual(job["if"], "${{ !contains(needs.version.outputs.version, '-') }}")
        # was the deploy test's whole condition too, which now also runs when this job failed (its compose test needs no store files)
        self.assertIn("!contains(needs.version.outputs.version, '-')", jobs["deploy-test"]["if"], "releases only, as here")
        self.assertEqual(job["permissions"], {"contents": "write"})
        steps = job["steps"]
        self.assertIs(steps[0]["with"]["persist-credentials"], False)
        build = next(s for s in steps if self.BUNDLE in str(s.get("run", "")))
        self.assertEqual(build["run"], "/usr/bin/python3 -I " + self.BUNDLE)
        self.assertEqual(build["env"], {"VERSION": "${{ needs.version.outputs.version }}", "DIGEST": "${{ needs.image.outputs.app_digest }}"})
        upload = next(s for s in steps if "gh release upload" in str(s.get("run", "")))
        self.assertIn('gh release upload "$TAG" "dist/store-files-$VERSION.tar.gz" dist/image-digest.txt --clobber', upload["run"])
        self.assertEqual(upload["env"]["TAG"], "${{ github.ref_name }}")
        self.assertLess(steps.index(build), steps.index(upload))

    def test_it_sends_nothing_anywhere_else(self):
        job = release_workflow()["jobs"]["stores"]
        runs = "\n".join(str(s.get("run", "")) for s in job["steps"])
        self.assertFalse(re.search(r"\b(git push|docker push|docker login|curl|wget)\b", runs), runs)
        self.assertEqual(set(re.findall(r"\bgh (release \w+)", runs)), {"release upload", "release view"})
        self.assertEqual(len(re.findall(r"\bgh ", runs)), 2)
        self.assertEqual(set(re.findall(r"secrets\.(\w+)", yaml.safe_dump(job))), {"GITHUB_TOKEN"})
        steps = job["steps"]
        self.assertEqual([s["uses"].split("@")[0] for s in steps if "uses" in s], ["actions/checkout"])
        upload = next(s for s in steps if "gh release upload" in str(s.get("run", "")))
        self.assertEqual(upload["env"]["GH_REPO"], "${{ github.repository }}", "its own repository's release only")
        self.assertFalse(re.search(r"(--repo|\s-R)\b", runs), runs)
        self.assertNotIn("env", job)
        self.assertEqual([s for s in steps if "GH_TOKEN" in s.get("env", {})], [upload], "only the upload holds the token")

    def test_check_yml_dry_runs_it(self):
        release = next(s["run"] for s in release_workflow()["jobs"]["stores"]["steps"] if self.BUNDLE in str(s.get("run", "")))
        dry = (release.replace('"$VERSION"', '"$v"')
                      .replace('"$DIGEST"', '"sha256:$(printf \'%064d\' 0)"')
                      .replace("--out dist", '--out "$RUNNER_TEMP/store-files"'))
        steps = workflow()["jobs"]["templates"]["steps"]
        run = next(str(s["run"]) for s in steps if "deploy/stores.py bundle" in str(s.get("run", "")))
        self.assertIn(dry, run.splitlines(), "the dry run is release.yml's stores command, only its inputs made up")
        self.assertFalse(re.search(r"\b(push|gh release|docker login)\b", run), "a dry run: nothing pushed or attached")


def deploy_test_workflow():
    """.github/workflows/deploy-test.yml as YAML, read as workflow() reads check.yml."""
    if yaml is None:
        raise AssertionError("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
    with open(os.path.join(changelog.ROOT, ".github", "workflows", "deploy-test.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    wf["on"] = wf.pop(True, wf.get("on"))
    return wf


class StoreDeployTests(unittest.TestCase):
    """(#1757, #1758, #1759) deploy-test.yml runs each store's files from the release as that store would, then a first run
    on each; release.yml waits for the files to be attached."""

    def setUp(self):
        self.wf = deploy_test_workflow()
        self.job = self.wf["jobs"]["stores"]
        self.runs = {st["name"]: str(st["run"]) for st in self.job["steps"] if "run" in st}

    def one(self, words):
        got = [r for r in self.runs.values() if words in r]
        self.assertEqual(len(got), 1, words)
        return got[0]

    def test_each_store_has_its_step(self):
        self.assertEqual(self.job["strategy"], {"fail-fast": False, "matrix": {"store": ["truenas", "unraid", "casaos"]}})
        self.assertEqual(sorted(st["if"] for st in self.job["steps"] if "matrix.store" in str(st.get("if"))),
                         ["matrix.store == 'casaos'", "matrix.store == 'truenas'", "matrix.store == 'unraid'"])
        self.assertEqual(self.wf["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.job)
        self.assertNotIn("secrets.", yaml.safe_dump(self.job))
        self.assertNotIn("GH_TOKEN", self.job["env"])
        self.assertEqual([st["name"][:17] for st in self.job["steps"] if "github.token" in yaml.safe_dump(st)], ["The stores' files"],
                         "the stores' own scripts never see the token")
        self.assertFalse([r for r in self.runs.values() if "${{" in r], "outside text reaches a script as a variable only")
        self.assertFalse(re.search(r"\b(git push|docker push|docker login|gh release upload)\b", "\n".join(self.runs.values())), "nothing is sent")

    def test_the_releases_own_files(self):
        """A release's run takes what the stores job attached, never a copy built in its place."""
        run = self.one("gh release download")
        self.assertIn('if [ "$GITHUB_EVENT_NAME" != workflow_dispatch ] || {', run)
        self.assertLess(run.index("gh release download"), run.index("deploy/stores.py bundle"))
        release = release_workflow()["jobs"]["deploy-test"]
        self.assertEqual(release["needs"], ["version", "release", "stores"])
        self.assertEqual(release["if"], "${{ !cancelled() && needs.release.result == 'success' && !contains(needs.version.outputs.version, '-') }}",
                         "without the stores' files, the compose install and upgrade are still tested")
        self.assertEqual(self.wf["jobs"]["deploy"]["if"], "${{ !inputs.image }}")

    def test_truenas(self):
        run = self.one(".github/scripts/ci.py")
        self.assertIn('--train community --app sanguity --test-file "$values" --skip-metadata', run)
        self.assertLess(run.index('CONTAINER_IMAGE = \\"$TRUENAS_VALIDATION\\"'), run.index("ci.py"), "the image it renders with, by digest")
        values = re.search(r"for values in (.+); do", run).group(1).split()
        self.assertEqual(sorted(values), sorted(os.listdir(os.path.join(changelog.ROOT, "deploy", "truenas", "sanguity", "templates", "test_values"))),
                         "their CI runs every test values file, so does this")
        self.assertEqual(values[-1], "basic-values.yaml", "the render the first run starts: ports 8730 and 8731")

    def test_unraid(self):
        self.assertIn('deploy/stores.py unraid-run --template "$FILES/unraid/templates/sanguity.xml" --image "$IMAGE:$TAG")', self.one("unraid-run"))
        lines = self.one("unraid-run").splitlines()
        at = next(i for i, l in enumerate(lines) if "docker port Sanguity" in l)
        check = "\n".join(lines[at:lines.index('echo "APP=Sanguity" >> "$GITHUB_ENV"')])
        both = "8080/tcp -> 0.0.0.0:8730\n8081/tcp -> 0.0.0.0:8731\n"
        for said, ok in ((both, True), (both + "8443/tcp -> 0.0.0.0:32768\n", False), (both + "8444/tcp -> [::]:32769\n", False),
                         ("", False)):   # (#2019)
            with self.subTest(said):
                got = subprocess.run(["bash", "-e", "-c", 'docker() { printf %s "$SAID"; }\n' + check], capture_output=True, text=True,
                                     env={"PATH": os.environ["PATH"], "SAID": said})
                self.assertEqual(got.returncode == 0, ok, got.stdout + got.stderr)
        steps = workflow()["jobs"]["release-image"]["steps"]
        aio = next(str(s["run"]) for s in steps if "--name sanguity-aio" in str(s.get("run", "")))
        self.assertIn("deploy/stores.py unraid-run --image sanguity-release:ci --name sanguity-aio", aio)
        self.assertNotIn("docker run -d", aio, "the template's command, not one written by hand")

    def test_casaos(self):
        run = self.one("build_dist.sh")
        for said in ("validate_compose.py --app-path Sanguity", 'ACTION_REF="$CASAOS_BUILD" ./scripts/build_dist.sh',
                     "for arch in amd64 arm64 arm; do", '"$built/docker-compose.amd64.yml" up -d'):
            self.assertIn(said, run)

    def test_a_first_run_on_each(self):
        run = self.one("smoke.py --code")
        self.assertIn('"https://raw.githubusercontent.com/$GITHUB_REPOSITORY/v$TAG/tests/docker_smoke.py"', run)
        self.assertIn('[ "$v" = "$TAG" ]', run)
        step = next(st for st in self.job["steps"] if st.get("run") == run)
        self.assertNotIn("if", step)


class UpdateNowDeployTests(unittest.TestCase):
    """(#2023) deploy-test.yml's third step: the release before, with the updater, updated by its own Update now to this
    release, with the published images."""

    def setUp(self):
        self.wf = deploy_test_workflow()
        self.job = self.wf["jobs"]["deploy"]
        self.steps = self.job["steps"]
        self.at = next(i for i, st in enumerate(self.steps) if st.get("name", "").startswith("3. "))
        self.run_ = self.steps[self.at]["run"]

    def test_the_step(self):
        self.assertTrue(self.steps[self.at - 1]["name"].startswith("2. "))
        for said in ('releases/download/v$PREVIOUS/compose.release.yaml', "COMPOSE_PROFILES=updater",
                     '"https://raw.githubusercontent.com/$REPO/v$PREVIOUS/tests/docker_smoke.py"',
                     'python3 "$GITHUB_WORKSPACE/src/tests/updater_path.py" --to "$VERSION" --check',
                     'python3 "$GITHUB_WORKSPACE/src/tests/updater_path.py" --signed-in',
                     'printenv SANGUITY_IMAGE_VERSION', "diff ../before.txt ../after.txt", '[ "$new" -ge "$old" ]',
                     "h and h['updater']", '"ghcr.io/sanguity/sanguity-updater:$VERSION"', "Traceback"):
            self.assertIn(said, self.run_)
        self.assertNotIn("manage create-user", self.run_)
        self.assertNotIn("meta_set", self.run_, "nothing faked: the app asks GitHub itself")
        self.assertLess(self.steps[self.at]["timeout-minutes"], self.job["timeout-minutes"], "its own, so the logs still show")

    def test_the_workflow_stays_safe(self):
        self.assertEqual(self.wf["permissions"], {"contents": "read"})
        self.assertNotIn("permissions", self.job)
        self.assertFalse([st for st in self.steps if "${{" in str(st.get("run"))], "outside text reaches a script as a variable only")
        out = self.steps[0]
        self.assertEqual(out["uses"], "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1")
        self.assertEqual(out["with"], {"persist-credentials": False, "path": "src"})

    def test_a_failure_shows_the_containers_logs(self):
        last = self.steps[-1]
        self.assertEqual(last.get("if"), "failure()")
        for said in ("docker ps -a", "docker logs", "updater-before.log"):
            self.assertIn(said, last["run"])

    def test_when_it_is_skipped(self):
        """Versions compared as versions; skipped, saying why, only when Update now can't do it."""
        stubs = 'gh() { echo "$LATEST"; }\ndocker() { echo REACHED >&2; exit 7; }\n'
        for previous, version, latest, said in (
                ("0.3.7", "0.4.0", "0.4.0", "0.3.7 is older than 0.4.0"),
                ("0.3.10", "0.4.0", "0.4.0", "0.3.10 is older than 0.4.0"),
                ("0.4.0-rc.1", "0.4.0", "0.4.0", "0.4.0-rc.1 is a prerelease"),
                ("0.4.0", "0.4.1-rc.1", "0.4.0", "0.4.1-rc.1 is a prerelease"),
                ("0.4.0", "0.4.1", "0.4.2", "the latest release is 0.4.2"),
                ("0.9.0", "0.9.1", "0.10.0", "the latest release is 0.10.0"),
                ("0.4.0", "0.4.1", "0.4.1", None),
                ("0.4.0", "0.4.1", "0.4.0", None),   # GitHub not answering with the new one yet: the step waits, not skips
                ("0.10.0", "0.10.1", "0.10.1", None),
                ("1.0.0", "1.1.0", "1.1.0", None)):
            with self.subTest(previous=previous, version=version, latest=latest), tempfile.TemporaryDirectory() as d:
                got = subprocess.run(["bash", "-e", "-c", stubs + self.run_], cwd=d, capture_output=True, text=True, timeout=60,
                                     env={"PATH": os.environ["PATH"], "PREVIOUS": previous, "VERSION": version, "LATEST": latest,
                                          "REPO": "x/y", "RUNNER_TEMP": d})
                if said:
                    self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
                    self.assertIn("Update now isn't tested: " + said, got.stdout)
                    self.assertNotIn("REACHED", got.stderr)
                else:
                    self.assertEqual((got.returncode, "REACHED" in got.stderr), (7, True), got.stdout + got.stderr)


class UpdaterPathCheckTests(unittest.TestCase):
    """(#2023) tests/updater_path.py --check: Check now until the running app has found the release."""

    def check(self, *answers):
        import updater_path
        sent = []

        class Site:
            def req(_, path, body=None, method=None):
                sent.append((method, path))
                latest, problem = answers[min(len(sent), len(answers)) - 1]
                return 200, {"updates": {"latest": latest, "problem": problem}}
        with mock.patch.object(updater_path.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            ok = updater_path.check_now(Site(), "0.4.1")
        self.assertEqual(set(sent), {("POST", "/api/settings/install/updates/check")})
        return ok, len(sent), updater_path.CHECK_TRIES

    def test_found_after_a_wait(self):
        ok, n, _ = self.check((None, "GitHub answered 403"), ("0.4.0", None), ("0.4.1", None))
        self.assertEqual((ok, n), (True, 3))

    def test_it_gives_up(self):
        ok, n, tries = self.check(("0.4.0", None))
        self.assertEqual((ok, n), (False, tries))

    def test_a_kept_answer_with_a_problem_is_not_a_find(self):
        ok, n, _ = self.check(("0.4.1", "GitHub answered 403"), ("0.4.1", None))
        self.assertEqual((ok, n), (True, 2))

    def test_it_signs_in_again_before_update_now(self):
        """The check may take longer than the few minutes a sign-in counts as recent for Update now."""
        import updater_path
        did = []

        class Site:
            def sign_in(_, again=False):
                did.append("sign in")
                return True

            def req(_, path, body=None, method=None):
                did.append(path.rsplit("/", 1)[1])
                return {"check": (200, {"updates": {"latest": "0.4.1", "problem": None}}), "oneclick": (200, {"available": True}),
                        "apply": (202, {"run": "r1"})}.get(did[-1], (200, {}))
        for check, between in ((True, ["check", "sign in"]), (False, [])):
            did.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(updater_path.start_update(Site(), "0.4.1", check=check), "r1")
            self.assertEqual(did, ["updates.check", *between, "oneclick", "apply"])


class UnraidTemplatesJob(unittest.TestCase):
    """(#1759) release.yml pushes the release's unraid/ folder to sanguity/unraid-templates, after the deploy test ran it,
    with a token that only this job reads; without the token it says so and the release goes on."""

    def test_the_job(self):
        jobs = release_workflow()["jobs"]
        job = jobs["unraid-templates"]
        self.assertEqual(job["needs"], ["version", "stores", "deploy-test"], "with no cancelled() or always() in its if, each must have succeeded")
        self.assertEqual(job["if"], "${{ github.repository == 'sanguity/sanguity' && !contains(needs.version.outputs.version, '-') }}",
                         "never for a prerelease or in a fork")
        self.assertEqual(job["permissions"], {"contents": "read"})
        self.assertEqual(job["environment"], "unraid-templates", "which holds the token, for v* tags only")
        self.assertEqual([n for n, j in jobs.items() if "environment" in j], ["unraid-templates"])
        ask, out, push = job["steps"]
        self.assertIn("::warning::", ask["run"])
        self.assertEqual(ask["env"], {"THERE": "${{ secrets.UNRAID_TEMPLATES_TOKEN != '' }}"}, "whether it's set, not the token")
        self.assertIn("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", out["uses"])
        self.assertEqual(out["with"]["token"], "${{ secrets.UNRAID_TEMPLATES_TOKEN }}")
        self.assertEqual(sorted(push["env"]), ["FILES_SHA256", "GH_REPO", "GH_TOKEN", "VERSION"])
        self.assertEqual(push["env"]["FILES_SHA256"], "${{ needs.stores.outputs.files_sha256 }}")
        self.assertEqual(push["env"]["GH_TOKEN"], "${{ github.token }}")
        self.assertNotIn("if", ask)
        for there, wrote, said in (("false", "", "::warning::"), ("true", "there=true\n", "")):   # no environment or no secret in it: green
            with self.subTest(there), tempfile.TemporaryDirectory() as d:
                got = subprocess.run(["bash", "-e", "-c", ask["run"]], capture_output=True, text=True,
                                     env={"PATH": os.environ["PATH"], "THERE": there, "GITHUB_OUTPUT": os.path.join(d, "out")})
                self.assertEqual((got.returncode, got.stdout[:11]), (0, said))
                out_file = os.path.join(d, "out")
                self.assertEqual(open(out_file, encoding="utf-8").read() if os.path.exists(out_file) else "", wrote)
        self.assertEqual((out["if"], push["if"]), ("steps.token.outputs.there == 'true'",) * 2)
        self.assertEqual(out["with"]["repository"], "sanguity/unraid-templates")
        self.assertEqual(re.findall(r"git push.*", push["run"]), ["git push -q origin HEAD"])
        self.assertFalse([st for st in job["steps"] if "${{" in str(st.get("run"))], "outside text reaches a script as a variable only")

    def test_the_archives_hash_is_the_stores_jobs(self):
        """Taken where the archive is built, before it's attached to the release."""
        job = release_workflow()["jobs"]["stores"]
        self.assertEqual(job["outputs"], {"files_sha256": "${{ steps.files.outputs.sha256 }}"})
        runs = [str(s.get("run", "")) for s in job["steps"]]
        at = next(i for i, s in enumerate(job["steps"]) if s.get("id") == "files")
        self.assertLess(next(i for i, r in enumerate(runs) if "stores.py bundle" in r), at)
        self.assertLess(at, next(i for i, r in enumerate(runs) if "gh release upload" in r))
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(os.path.join(d, "dist"))
            with open(os.path.join(d, "dist", "store-files-1.2.0.tar.gz"), "wb") as f:
                f.write(b"x")
            subprocess.run(["bash", "-e", "-c", runs[at]], cwd=d, check=True,
                           env={"PATH": os.environ["PATH"], "VERSION": "1.2.0", "GITHUB_OUTPUT": os.path.join(d, "out")})
            with open(os.path.join(d, "out"), encoding="utf-8") as f:
                self.assertEqual(f.read(), f"sha256={hashlib.sha256(b'x').hexdigest()}\n")

    def test_only_the_files_the_stores_job_built_are_pushed(self):
        """The step itself, on a real bundle and a local repository: the archive with the stores job's hash gives the three
        files; one changed since, or no hash, stops it with nothing pushed."""
        push = release_workflow()["jobs"]["unraid-templates"]["steps"][-1]["run"]
        with open(os.path.join(changelog.ROOT, "deploy", "truenas", "sanguity", "app.yaml"), encoding="utf-8") as f:
            v = str(yaml.safe_load(f)["app_version"])
        name = f"store-files-{v}"
        who = ["-c", "user.name=t", "-c", "user.email=t@example.org"]
        with tempfile.TemporaryDirectory() as top:
            def git(*a, cwd=top):
                return subprocess.run(["git", *who, *a], cwd=cwd, check=True, capture_output=True, text=True).stdout
            subprocess.run([sys.executable, "-I", os.path.join(changelog.ROOT, "deploy", "stores.py"), "bundle", "--version", v,
                            "--digest", "sha256:" + "0" * 64, "--out", os.path.join(top, "dist")], check=True, capture_output=True)
            built = os.path.join(top, "dist", name + ".tar.gz")
            with open(built, "rb") as f:
                built_hash = hashlib.sha256(f.read()).hexdigest()
            unraid = os.path.join(top, "dist", name, "unraid")
            held = sorted(os.path.relpath(os.path.join(p, x), unraid) for p, _, fs in os.walk(unraid) for x in fs)
            with open(os.path.join(unraid, "another.txt"), "w", encoding="utf-8") as f:
                f.write("another\n")
            changed = os.path.join(top, "changed.tar.gz")
            subprocess.run(["tar", "-czf", changed, "-C", os.path.join(top, "dist"), name], check=True)
            with open(changed, "rb") as f:
                changed_hash = hashlib.sha256(f.read()).hexdigest()
            for case, archive, sha, ok in (("as built", built, built_hash, True), ("changed since", changed, built_hash, False),
                                           ("no hash", built, "", False), ("a file more", changed, changed_hash, True)):
                with self.subTest(case):
                    d = os.path.join(top, case)
                    os.makedirs(os.path.join(d, "bin"))
                    git("init", "-q", "--bare", "-b", "main", "remote.git", cwd=d)
                    git("clone", "-q", "remote.git", "templates", cwd=d)
                    git("commit", "-q", "--allow-empty", "-m", "first", cwd=os.path.join(d, "templates"))
                    git("push", "-q", "origin", "HEAD:main", cwd=os.path.join(d, "templates"))
                    with open(os.path.join(d, "bin", "gh"), "w", encoding="utf-8") as f:
                        f.write(f'#!/bin/sh\n[ "$1" = api ] && echo v{v} && exit 0\ncp "{archive}" "{name}.tar.gz"\n')
                    os.chmod(os.path.join(d, "bin", "gh"), 0o755)
                    got = subprocess.run(["bash", "-e", "-c", push], cwd=d, capture_output=True, text=True,
                                         env={"PATH": os.path.join(d, "bin") + ":" + os.environ["PATH"], "HOME": d, "VERSION": v,
                                              "GH_REPO": "x/y", "FILES_SHA256": sha})
                    files = git("ls-tree", "-r", "--name-only", "main", cwd=os.path.join(d, "remote.git")).split()
                    self.assertEqual((got.returncode == 0, files), (ok, held if ok else []), got.stdout + got.stderr)
                    self.assertEqual(git("rev-list", "--count", "main", cwd=os.path.join(d, "remote.git")).strip(), "2" if ok else "1")

    def test_a_failed_push_leaves_the_release_as_it_is(self):
        """The release is published jobs before, and no job waits for this one."""
        jobs = release_workflow()["jobs"]
        self.assertIn("release", jobs["deploy-test"]["needs"])
        self.assertEqual([n for n, j in jobs.items() if "unraid-templates" in j.get("needs", [])], [])

    def test_an_older_releases_re_run_changes_nothing(self):
        """Re-running an old release's job (once the token is there, say) never puts its older template back."""
        push = release_workflow()["jobs"]["unraid-templates"]["steps"][-1]["run"]
        for latest, said in (("v1.2.0", ""), ("v1.3.0", "::warning::v1.2.0 isn't the latest release (v1.3.0)")):
            with self.subTest(latest), tempfile.TemporaryDirectory() as d:
                with open(os.path.join(d, "gh"), "w", encoding="utf-8") as f:   # answers for the latest release, then fails the download
                    f.write(f'#!/bin/sh\n[ "$1" = api ] && echo {latest} && exit 0\necho downloading; exit 3\n')
                os.chmod(os.path.join(d, "gh"), 0o755)
                got = subprocess.run(["bash", "-e", "-c", push], cwd=d, capture_output=True, text=True,
                                     env={"PATH": d + ":" + os.environ["PATH"], "VERSION": "1.2.0", "GH_REPO": "x/y"})
                self.assertEqual((got.returncode, "downloading" in got.stdout), (0, False) if said else (3, True), got.stderr)
                self.assertIn(said, got.stdout)

    def test_no_other_job_reads_the_token(self):
        named = [n for n, j in release_workflow()["jobs"].items() if "UNRAID_TEMPLATES_TOKEN" in yaml.safe_dump(j)]
        self.assertEqual(named, ["unraid-templates"])
        folder = os.path.join(changelog.ROOT, ".github", "workflows")
        for f in sorted(os.listdir(folder)):
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotRegex(text, r"secrets:\s*inherit", f)
            if f != "release.yml":   # which only a version tag starts (test_only_a_tag_starts_it)
                self.assertNotIn("UNRAID_TEMPLATES_TOKEN", text, f)


def workflow_file(*path):
    """A YAML file under .github/, `on:` read as workflow() reads it"""
    with open(os.path.join(changelog.ROOT, ".github", *path), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    if True in wf:
        wf["on"] = wf.pop(True)
    return wf


class RustJobs(unittest.TestCase):
    """The Rust in crates/ has jobs of its own, run when it, its Python tools, the server code they import and compare
    it with, or CI itself changes; a pull request without any of those runs what it ran before."""

    def runs(self, *paths, **kw):
        out = changes.plan(list(paths), **kw)
        return tuple(out[k] for k in ("rust", "app", "image", "templates"))

    def test_crates_alone_run_only_the_rust_jobs(self):
        for p in ("crates/pycompat/src/lib.rs", "crates/Cargo.lock", "crates/deny.toml", "crates/README.md",
                  "crates/pycompat/tests/data/float_repr.tsv"):
            self.assertEqual(self.runs(p), (True, False, False, False), p)
        out = changes.plan(["crates/Cargo.toml"])
        self.assertEqual((out["full"], out["parts"]), (False, ["smoke"]))

    def test_crates_with_the_app_run_both(self):
        self.assertEqual(self.runs("crates/Cargo.toml", "server/db.py"), (True, True, True, True))
        self.assertEqual(self.runs("crates/Cargo.toml", "www/js/app.js"), (True, True, True, False))
        self.assertEqual(self.runs("crates/Cargo.toml", "CHANGELOG.md"), (True, False, False, True))

    def test_settings_at_the_root_that_the_rust_tools_read(self):
        """cargo, rustfmt and clippy also read settings in the folders above crates/, the repository's root among them."""
        for p in (".cargo/config.toml", "rustfmt.toml", ".rustfmt.toml", "clippy.toml", ".clippy.toml"):
            self.assertTrue(self.runs(p)[0], p)

    def test_the_browser_checks_parts_are_read_once(self):
        """Reading them parses all of tests/browser_check.py, a few seconds each time."""
        self.assertIs(changes.browser_parts(), changes.browser_parts())

    def test_the_app_alone_runs_no_rust_job(self):
        for p in ("www/js/app.js", "tests/test_api.py", "README.md", "deploy/store.yaml",
                  "compose.yaml", "tools/screenshots.py", "brand-new-folder/thing.py"):
            out = changes.plan([p])
            self.assertFalse(out.pop("rust"), p)
            self.assertEqual({k: out[k] for k in ALL}, run(p), p)

    def test_what_the_tables_and_the_comparison_import(self):
        """The server's code, the watch receiver's and what they need installed: the Rust is compared with them."""
        for p in ("server/db.py", "server/importers/common.py", "watch/receiver.py", "requirements.txt",
                  "requirements-dev.txt"):
            self.assertTrue(self.runs(p)[0], p)

    def test_the_records_a_table_is_made_of(self):
        """tests/odd_records.py: the app's tests use it, and one of the tables is written from it."""
        self.assertEqual(self.runs("tests/odd_records.py"), (True, True, False, False))

    def test_the_python_tools_of_the_crates(self):
        """The runner runs the app's tests too; the tables' tool, its makers and their tests are the Rust jobs' own."""
        self.assertEqual(self.runs("tools/run_tests.py"), (True, True, False, False))
        for p in ("tools/pycompat_data.py", "tools/pycompat_tables/x.py", "tests/test_pycompat_data.py",
                  "tests/test_table_float_repr.py"):
            self.assertEqual(self.runs(p), (True, False, False, False), p)
            self.assertEqual(self.runs(p, "server/db.py"), (True, True, True, True), p)
            self.assertEqual(self.runs(p, "tests/test_api.py"), (True, True, False, False), p)

    def test_the_rust_job_runs_every_test_only_it_is_left_with(self):
        runs = [st.get("run") for st in self.jobs()["rust"]["steps"]]
        for command in ("python3 tests/test_pycompat_data.py", self.TABLES, "python3 tests/test_rust_parity.py",
                        "python3 tests/test_rust_import.py", "python3 tests/test_store_schema.py",
                        "python3 tests/test_rust_store.py"):
            self.assertIn(command, runs)
        folder = os.path.join(changelog.ROOT, "tests")
        only = [f for f in os.listdir(folder)
                if any(fnmatch.fnmatch("tests/" + f, p) for p in changes.RUST_ONLY)]
        self.assertGreater(len(only), 20)
        for f in only:
            self.assertTrue(f.startswith("test_table_")
                            or f in ("test_pycompat_data.py", "test_rust_parity.py", "test_rust_import.py",
                                     "test_store_schema.py", "test_rust_store.py"), f)

    def test_the_comparison_of_python_and_rust(self):
        for p in ("tools/parity.py", "tests/test_rust_parity.py"):
            self.assertEqual(self.runs(p), (True, False, False, False), p)
        step = next(st for st in self.jobs()["rust"]["steps"] if st.get("run") == "python3 tests/test_rust_parity.py")
        self.assertEqual(step["env"], {
            "SANGUITY_PARITY": "1",   # without it a missing cargo would skip the module
            # a pull request has the same input every time it runs, a push the day's
            "SANGUITY_PARITY_SEED": "${{ github.event_name == 'pull_request' && '17' || '' }}"})
        self.assertNotIn("if", step)

    def test_the_data_folder_there_and_back(self):
        for p in ("demo/generate.py", "tests/fixtures/old-installs/0.4.0.tar.gz"):   # what it starts from
            self.assertTrue(self.runs(p)[0], p)
        self.assertEqual(self.runs("tests/test_rust_store.py"), (True, False, False, False))
        step = next(st for st in self.jobs()["rust"]["steps"] if st.get("run") == "python3 tests/test_rust_store.py")
        self.assertEqual(step["env"], {"SANGUITY_PARITY": "1"})   # without it a missing cargo would skip the module

    def test_the_comparison_of_an_importer(self):
        self.assertEqual(self.runs("tests/test_rust_import.py"), (True, False, False, False))
        self.assertTrue(self.runs("tools/recorder/compare.py")[0], "it reads the two recordings")
        step = next(st for st in self.jobs()["rust"]["steps"] if st.get("run") == "python3 tests/test_rust_import.py")
        self.assertEqual(step["env"], {"SANGUITY_PARITY": "1"})   # without it a missing cargo would skip the module
        self.assertNotIn("if", step)

    def test_ci_itself_pushes_and_no_list(self):
        for paths, kw in (([".github/workflows/check.yml"], {}), ([".github/scripts/changes.py"], {}),
                          (["server/db.py"], {"everything": True}), ([], {"everything": True}), ([], {})):
            self.assertTrue(changes.plan(paths, **kw)["rust"], (paths, kw))

    def test_a_name_git_writes_in_quotes(self):
        """git puts a name with an accent or a quote in it between quotes: still a crate's file."""
        for p in ('"crates/pycompat/tests/caf\\303\\251.rs"', '"crates/a\\tb"'):
            self.assertTrue(changes.plan([p])["rust"], p)

    def tree(self, d):
        """changes.py in a repository of its own, with a browser check that is only its two lists, so it reads fast"""
        os.makedirs(os.path.join(d, ".github", "scripts"))
        os.makedirs(os.path.join(d, "tests"))
        script = os.path.join(d, ".github", "scripts", "changes.py")
        with open(os.path.join(changelog.ROOT, ".github", "scripts", "changes.py"), "rb") as src, open(script, "wb") as dst:
            dst.write(src.read())
        with open(os.path.join(d, "tests", "browser_check.py"), "w", encoding="utf-8") as f:
            f.write('PARTS = ("smoke", "pages")\nQUICK = ("smoke",)\n')
        return script

    def test_the_line_it_prints(self):
        with tempfile.TemporaryDirectory() as d:
            script = self.tree(d)
            for path, said in (("crates/Cargo.toml\n", "rust=true"), ("www/js/app.js\n", "rust=false")):
                got = subprocess.run([sys.executable, "-I", script], input=path, capture_output=True, text=True,
                                     check=True)
                self.assertIn(said, got.stdout.splitlines(), path)

    def step_after(self, old, new):
        """What the changes step prints for a pull request whose one commit moves the file old to new: the step's own
        shell, on a repository made for it."""
        step = next(st for st in workflow()["jobs"]["changes"]["steps"] if st.get("id") == "c")["run"]
        step = step.replace("${{ github.event_name }}", "pull_request")
        step = re.sub(r"\$\{\{[^}]*\}\}", "false", step)
        with tempfile.TemporaryDirectory() as d:
            self.tree(d)
            os.makedirs(os.path.join(d, os.path.dirname(old)), exist_ok=True)
            with open(os.path.join(d, old), "w", encoding="utf-8") as f:
                f.write("x = 1\n" * 20)
            env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}

            def sh(*args, **kw):
                return subprocess.run(args, cwd=d, env={**env, **kw}, capture_output=True, text=True, check=True)
            sh("git", "init", "-q")
            sh("git", "add", "-A")
            sh("git", "commit", "-q", "-m", "base")
            os.makedirs(os.path.join(d, os.path.dirname(new)), exist_ok=True)
            sh("git", "mv", old, new)
            sh("git", "commit", "-q", "-m", "moved")
            out = os.path.join(d, ".git", "output")
            sh("bash", "-e", "-c", step, GITHUB_OUTPUT=out)
            with open(out, encoding="utf-8") as f:
                return f.read().splitlines()

    def test_a_file_moved_into_or_out_of_crates(self):
        """git names a moved file by its new place alone, which would leave the old place unchecked: server/ moved into
        crates/ read as Rust only, a crate's file moved into docs/ as documentation only."""
        said = self.step_after("server/moved.py", "crates/moved.py")
        self.assertIn("rust=true", said)
        self.assertIn("app=true", said, "server/moved.py is gone: the tests run")
        said = self.step_after("crates/pycompat/moved.rs", "docs/moved.rs")
        self.assertIn("rust=true", said, "the crate lost a file")

    def test_a_file_moved_out_of_any_path_the_rust_jobs_watch(self):
        moved = ("crates/x.rs", "tools/run_tests.py", "tools/pycompat_data.py", ".cargo/config.toml", "rustfmt.toml",
                 ".rustfmt.toml", "clippy.toml", ".clippy.toml", ".github/workflows/x.yml", ".github/scripts/x.py",
                 ".github/codeql/x.yml", "tools/pycompat_tables/x.py", "tools/parity.py", "tests/test_rust_parity.py",
                 "server/x.py", "watch/receiver.py", "requirements.txt", "tests/test_pycompat_data.py",
                 "tests/test_table_x.py", "tests/test_rust_import.py", "tools/recorder/x.py", "tools/store_schema.py",
                 "tests/test_store_schema.py", "tests/test_rust_store.py", "demo/generate.py",
                 "tests/fixtures/old-installs/x.tar.gz", "tests/odd_records.py",
                 "tests/fixtures/recorded/server/x/rows.json")
        for pattern in changes.RUST + changes.CI:
            self.assertTrue(any(fnmatch.fnmatch(p, pattern) for p in moved), "no move tried out of " + pattern)
        for old in moved:
            with self.subTest(old):
                self.assertIn("rust=true", self.step_after(old, "docs/" + os.path.basename(old)))

    def test_a_file_with_an_accent_moved_out_of_crates(self):
        """git writes such a name in quotes."""
        self.assertIn("rust=true", self.step_after("crates/pycompat/caf\u00e9.rs", "docs/caf\u00e9.rs"))

    def test_a_move_elsewhere_is_listed_as_before(self):
        self.assertIn("app=false", self.step_after("www/moved.py", "docs/moved.py"))

    def jobs(self):
        return workflow()["jobs"]

    def script(self, job):
        return "\n".join(str(st.get("run", "")) for st in self.jobs()[job]["steps"])

    def test_the_jobs_run_on_rust_changes_alone_and_check_needs_them(self):
        jobs = self.jobs()
        self.assertEqual(jobs["changes"]["outputs"]["rust"], "${{ steps.c.outputs.rust }}")
        self.assertEqual(jobs["check"]["needs"], ["changes", "tests", "recorder", "browser", "rust", "rust-targets"])
        for name in ("rust", "rust-targets"):
            job = jobs[name]
            self.assertEqual(job["needs"], "changes", name)
            self.assertEqual(job["if"], "needs.changes.outputs.rust == 'true'", name)
            self.assertEqual(job["timeout-minutes"], 45, name)   # 25 until the importers and the store were all in: 25 and 20 with every test passing
            self.assertNotIn("continue-on-error", str(job), name)   # weakened: nothing is; it says no job may carry on past a failure
            self.assertNotIn("permissions", job, name + ": the workflow's read-only one")
            checkout = job["steps"][0]
            self.assertEqual(checkout["with"]["ref"], "${{ github.event_name == 'schedule' && 'dev' || '' }}", name)
            self.assertIs(checkout["with"]["persist-credentials"], False, name + ": build scripts run after this")
            self.assertIn("rustup toolchain install", self.script(name), "crates/rust-toolchain.toml's")

    def test_each_half_of_the_recorders_tests_runs(self):
        job = self.jobs()["recorder"]
        self.assertEqual((job["needs"], job["if"]), ("changes", "needs.changes.outputs.app == 'true'"))
        halves = [st["if"] for st in job["steps"] if "test_recorder_" in str(st.get("run", ""))]
        self.assertEqual(halves, [f"matrix.part == '{part}'" for part in job["strategy"]["matrix"]["part"]])
        self.assertNotIn("test_recorder_", self.script("tests").replace("tests/test_recorder*.py", ""), "in no shard too")

    TOOLCHAIN = "rustup toolchain install --profile minimal --no-self-update"
    REQUIREMENTS = "python3 -m pip install --require-hashes -r requirements.txt"   # what the tables' makers import
    TABLES = 'python3 -m unittest discover -s tests -p "test_table_*.py"'
    ARMV7 = "matrix.target == 'armv7-unknown-linux-musleabihf'"
    QEMU = "QEMU, to run the 32-bit ARM tests"

    # started with its first three files open and no other
    CARGO_TEST = ("python3 -c 'import subprocess, sys; sys.exit(subprocess.run(sys.argv[1:]).returncode)' "
                  "cargo test --locked --workspace")

    def test_the_rust_job(self):
        steps = self.jobs()["rust"]["steps"]
        # each command is its step's whole script, so nothing added to it can pass a failure
        for command in ("python3 tests/test_pycompat_data.py", self.REQUIREMENTS, self.TABLES, self.TOOLCHAIN,
                        "cargo fmt --check",
                        "cargo clippy --locked --workspace --all-targets --all-features -- -D warnings",
                        "cargo clippy --locked -p records --lib -- -D warnings",
                        self.CARGO_TEST, "cargo deny --locked check"):
            found = [st for st in steps if st.get("run") == command]
            self.assertEqual(len(found), 1, command)
            if command == self.CARGO_TEST or not command.startswith("python3 "):
                self.assertEqual(found[0].get("working-directory"), "crates", command)
            else:
                self.assertNotIn("working-directory", found[0], command)
        runs = [st.get("run") for st in steps]
        self.assertLess(runs.index(self.REQUIREMENTS), runs.index(self.TABLES))
        # no step is skipped, but the saving of the cache
        self.assertEqual([str(st.get("uses", st.get("name"))).split("@")[0] for st in steps if "if" in st],
                         ["actions/cache/save"])
        # the cache: any run restores it, only a push to the rust branch writes it
        cache = [st for st in steps if str(st.get("uses", "")).startswith("actions/cache")]
        self.assertEqual([st["uses"].split("@")[0] for st in cache], ["actions/cache/restore", "actions/cache/save"])
        self.assertEqual(cache[1]["if"], "github.event_name == 'push' && github.ref == 'refs/heads/rust' "
                                         "&& steps.cache.outputs.cache-hit != 'true'")
        self.assertIs(steps[-1], cache[1], "saved after everything passed")
        self.assertEqual(cache[0]["with"]["path"], cache[1]["with"]["path"])
        self.assertNotIn(".cargo/bin", cache[0]["with"]["path"])

    def test_the_tables_are_checked_where_a_skip_fails(self):
        """Each table's test, by pattern, in both jobs: in the rust job for a change to crates/ alone, in the tests job
        for a change to the server code a table is made from."""
        for job, python in (("rust", "python3"), ("tests", "python")):
            command = self.TABLES.replace("python3", python)
            found = [st for st in self.jobs()[job]["steps"] if st.get("run") == command]
            self.assertEqual(len(found), 1, job)
            self.assertEqual(found[0].get("env"), {"SANGUITY_TABLES": "1"}, job)

    def test_every_platform(self):
        job = self.jobs()["rust-targets"]
        self.assertIs(job["strategy"]["fail-fast"], False)
        rows = {r["target"]: (r["os"], r["build"]) for r in job["strategy"]["matrix"]["include"]}
        self.assertEqual(rows, {
            "x86_64-unknown-linux-musl": ("ubuntu-latest", "zig"),
            "aarch64-unknown-linux-musl": ("ubuntu-latest", "zig"),
            "armv7-unknown-linux-musleabihf": ("ubuntu-latest", "zig"),
            "aarch64-linux-android": ("ubuntu-latest", "ndk"),
            "aarch64-apple-ios": ("macos-latest", "cargo")})
        self.assertEqual(job["runs-on"], "${{ matrix.os }}")
        steps = job["steps"]
        # every condition there is, each with its step: one more, or one changed, skips something
        self.assertEqual([(st.get("name"), st["if"]) for st in steps if "if" in st], [
            (None, "matrix.build == 'zig'"),   # setup-python
            ("cargo-zigbuild 0.25.1 and Zig 0.17.1, checked against their SHA-256", "matrix.build == 'zig'"),
            ("cargo-ndk 4.1.2, checked against its SHA-256", "matrix.build == 'ndk'"),
            ("Build for Linux", "matrix.build == 'zig'"),
            ("Build for Android", "matrix.build == 'ndk'"),
            ("Link SQLite on Android", "matrix.build == 'ndk'"),
            ("Build for iOS", "matrix.build == 'cargo'"),
            ("Link SQLite on iOS", "matrix.build == 'cargo'"),
            (self.QEMU, self.ARMV7),
            ("Tests on 32-bit ARM", self.ARMV7)])
        runs = {st.get("name"): st.get("run") for st in steps}
        self.assertEqual(runs["The toolchain crates/rust-toolchain.toml names, and this platform's standard library"],
                         self.TOOLCHAIN + '\nrustup target add "$TARGET"\n')
        self.assertEqual(runs["Build for Linux"], 'cargo zigbuild --locked --workspace --target "$TARGET"')
        self.assertEqual(runs["Build for Android"], 'cargo ndk -t "$TARGET" build --locked --workspace')
        self.assertEqual(runs["Build for iOS"], 'cargo build --locked --workspace --target "$TARGET"')
        self.assertEqual(runs["Link SQLite on Android"], 'cargo ndk -t "$TARGET" build --locked -p store --tests')
        self.assertEqual(runs["Link SQLite on iOS"], 'cargo build --locked -p store --tests --target "$TARGET"')
        self.assertEqual(runs["Tests on 32-bit ARM"], 'cargo-zigbuild test --locked ${{ matrix.tests }} --target "$TARGET"')
        # five parts at once, and together every crate and every kind of test: what one runs is what the others leave out
        arm = [(r["part"], r["tests"]) for r in job["strategy"]["matrix"]["include"] if r["target"].startswith("armv7")]
        self.assertEqual(arm, [("store", "-p store"), ("importers a-c", '--workspace --exclude store --test "import_[a-c]*"'),
                               ("importers d-z", '--workspace --exclude store --test "import_[!a-c]*"'),
                               ("others a-q", '--workspace --exclude store --lib --bins --examples --test "[!ir-z]*"'),
                               ("others r-z", '--workspace --exclude store --test "[r-z]*"')])
        named = [re.findall(r'--test "([^"]+)"', tests) for _, tests in arm]
        crates = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "crates")
        files = [f[:-3] for c in sorted(os.listdir(crates)) if c != "store" and os.path.isdir(os.path.join(crates, c, "tests"))
                 for f in os.listdir(os.path.join(crates, c, "tests")) if f.endswith(".rs")]
        self.assertGreater(len(files), 90)
        self.assertEqual([f for f in files if sum(fnmatch.fnmatchcase(f, g) for one in named for g in one) != 1], [])
        envs = {st.get("name"): st.get("env") for st in steps}
        for name in ("Build for iOS", "Link SQLite on iOS"):
            self.assertEqual(envs[name], {"IPHONEOS_DEPLOYMENT_TARGET": "15.0"}, name)
        test = next(st for st in steps if st.get("name") == "Tests on 32-bit ARM")
        self.assertEqual(test["env"], {"CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_RUNNER": "qemu-arm",
                                       "CARGO_PROFILE_DEV_OPT_LEVEL": "2"})

    def test_no_script_of_the_rust_jobs_lets_a_failure_through(self):
        for name in ("rust", "rust-targets"):
            job = self.jobs()[name]
            self.assertNotIn("defaults", job, name + ": another shell may not stop at a failure")
            for st in job["steps"]:
                self.assertNotIn("shell", st, name)
                text = str(st.get("run", ""))
                self.assertNotIn("set +e", text, st.get("name"))
                if st.get("name") == self.QEMU:   # its retry, as the Playwright install's: dpkg's repair between tries
                    self.assertEqual(re.findall(r"\|\|[^;\n]*", text), ["|| true"], text)
                    self.assertIn("sudo dpkg --configure -a || true;", text)
                else:
                    self.assertNotIn("||", text, st.get("name"))

    def test_qemus_install_is_retried_with_a_time_limit(self):
        """As the Playwright install is (#1645): the same retry function and apt settings, each call cut off."""
        def lines(job, step):
            run = next(st["run"] for st in self.jobs()[job]["steps"] if st.get("name") == step)
            return [line.split("   # ")[0] for line in run.splitlines() if not line.startswith("#")]
        theirs = lines("browser", "Install dependencies, Playwright and Chromium")
        ours = lines("rust-targets", self.QEMU)
        for start in ("retry() {", "printf 'Acquire::Retries"):
            line = next(x for x in theirs if x.startswith(start))
            self.assertIn(line, ours, start)
        self.assertEqual([x for x in ours if "apt-get" in x and not x.startswith("printf")],
                         ["retry sudo timeout -k 10 120 apt-get update -qq",
                          "retry sudo timeout -k 10 120 apt-get install -y -qq qemu-user"])

    def test_check_fails_when_a_job_failed_or_was_cancelled(self):
        job = self.jobs()["check"]
        self.assertEqual(job["if"], "always()", "a failed job would otherwise skip it, which branch protection passes")
        self.assertNotIn("continue-on-error", str(job))   # weakened: nothing is; it says the check may not carry on past a failure
        step = job["steps"][-1]
        self.assertNotIn("if", step)
        self.assertEqual(step["run"], "echo '${{ toJSON(needs) }}'\n"
                         "test \"${{ contains(needs.*.result, 'failure') || contains(needs.*.result, 'cancelled') }}\" "
                         "= false\n")

    def test_the_tools_are_pinned_by_version_and_checksum(self):
        for job in ("rust", "rust-targets"):
            for st in self.jobs()[job]["steps"]:
                text = str(st.get("run", ""))
                if "curl " in text:
                    self.assertRegex(text, r"\b[0-9a-f]{64}\b", st["name"])
                    self.assertIn("sha256sum -c", text, st["name"])
                    self.assertLess(text.index("sha256sum -c"), text.index("tar -x"), st["name"])
                for line in text.splitlines():
                    if "pip install" in line:
                        self.assertIn("--require-hashes", line, st["name"])
                if "--require-hashes" in text and text != self.REQUIREMENTS:   # (that file pins its own hashes)
                    pins = re.findall(r"(?m)^\s*([\w-]+)==[\d.]+ --hash=sha256:[0-9a-f]{64}$", text)
                    self.assertEqual(sorted(pins), ["cargo-zigbuild", "ziglang"], st["name"])

    def test_the_rust_branch_is_checked_as_dev_is(self):
        self.assertEqual(workflow()["on"]["push"]["branches"], ["main", "dev", "reference", "rust"])
        codeql = workflow_file("workflows", "codeql.yml")
        for event in ("push", "pull_request"):
            self.assertEqual(codeql["on"][event]["branches"], ["main", "dev", "reference", "rust"], event)
        self.assertEqual(workflow_file("workflows", "arm.yml")["on"]["push"]["branches"],
                         ["main", "dev", "rust", "arm-check"])

    def test_codeql_scans_rust_weekly_on_demand_and_on_a_push_to_rust(self):
        """A schedule runs only from the default branch, so the branch's own pushes scan it."""
        job = workflow_file("workflows", "codeql.yml")["jobs"]["analyze"]
        said = job["strategy"]["matrix"]["language"]
        weekly, pushed, usual = [json.loads(x) for x in re.findall(r"'(\[[^']*\])'", said)]
        self.assertEqual(weekly, ["actions", "javascript-typescript", "python", "rust"])
        self.assertEqual(pushed, ["actions", "javascript-typescript", "rust"])
        self.assertEqual(usual, ["actions", "javascript-typescript"])
        self.assertEqual(
            " ".join(said.split()),
            "${{ fromJSON((github.event_name == 'schedule' || github.event_name == 'workflow_dispatch') "
            "&& '[\"actions\", \"javascript-typescript\", \"python\", \"rust\"]' "
            "|| (github.event_name == 'push' && github.ref == 'refs/heads/rust') "
            "&& '[\"actions\", \"javascript-typescript\", \"rust\"]' "
            "|| '[\"actions\", \"javascript-typescript\"]') }}")

    def test_dependabot_updates_the_crates_on_the_rust_branch(self):
        cargo = [u for u in workflow_file("dependabot.yml")["updates"] if u["package-ecosystem"] == "cargo"]
        self.assertEqual(len(cargo), 1)
        self.assertEqual((cargo[0]["directory"], cargo[0]["target-branch"], cargo[0]["schedule"]["interval"]),
                         ("/crates", "rust", "weekly"))
        self.assertEqual([g["patterns"] for g in cargo[0]["groups"].values()], [["*"]])


class FuzzWorkflow(unittest.TestCase):
    """fuzz.yml: each of the crates' fuzz targets (crates/fuzz), weekly and by hand, on a nightly compiler named there
    alone, within a time and a memory limit, and a failure printing the target's name and the seed and nothing else."""

    def wf(self):
        return workflow_file("workflows", "fuzz.yml")

    def job(self):
        self.assertEqual(list(self.wf()["jobs"]), ["fuzz"])
        return self.wf()["jobs"]["fuzz"]

    def step(self, name):
        return next(st for st in self.job()["steps"] if st.get("name") == name)

    def test_weekly_and_by_hand_alone(self):
        on = self.wf()["on"]
        self.assertEqual(sorted(on), ["schedule", "workflow_dispatch"])
        minute, hour, day, month, weekday = on["schedule"][0]["cron"].split()
        self.assertEqual((len(on["schedule"]), day, month), (1, "*", "*"))
        self.assertTrue(minute.isdigit() and hour.isdigit() and weekday.isdigit(), "one time, one day of the week")

    def test_read_only_and_limited(self):
        self.assertEqual(self.wf()["permissions"], {"contents": "read"})
        job = self.job()
        self.assertNotIn("permissions", job)
        self.assertNotIn("continue-on-error", str(job))   # weakened: nothing is; it says the job may not carry on past a failure
        self.assertEqual(job["timeout-minutes"], 30)
        self.assertIs(job["strategy"]["fail-fast"], False)
        checkout = job["steps"][0]
        self.assertEqual(checkout["with"], {"ref": "${{ github.event_name == 'schedule' && 'rust' || '' }}",
                                            "persist-credentials": False})
        # nothing of a run is kept: no artifact, and no cache a corpus could be in
        self.assertEqual([st["uses"].split("@")[0] for st in job["steps"] if "uses" in st], ["actions/checkout"])

    def test_every_target_is_listed(self):
        folder = os.path.join(changelog.ROOT, "crates", "fuzz", "fuzz_targets")
        self.assertEqual(self.job()["strategy"]["matrix"], {"target": sorted(f[:-3] for f in os.listdir(folder))})
        self.assertEqual(self.job()["env"]["TARGET"], "${{ matrix.target }}")

    def test_the_nightly_compiler_is_pinned_by_date_and_named_here_alone(self):
        self.assertRegex(self.job()["env"]["RUSTUP_TOOLCHAIN"], r"^nightly-20\d\d-\d\d-\d\d$")
        workflows = os.path.join(changelog.ROOT, ".github", "workflows")
        others = [os.path.join(workflows, f) for f in os.listdir(workflows) if f != "fuzz.yml"]
        for path in others + [os.path.join(changelog.ROOT, "crates", "rust-toolchain.toml")]:
            with open(path, encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"nightly-\d|RUSTUP_TOOLCHAIN|RUSTC_BOOTSTRAP|cargo \+nightly", path)

    def test_cargo_fuzz_is_pinned_and_the_lock_file_held(self):
        runs = [st.get("run", "") for st in self.job()["steps"]]
        self.assertIn('rustup toolchain install "$RUSTUP_TOOLCHAIN" --profile minimal --no-self-update', runs)
        self.assertIn("cargo install cargo-fuzz --version 0.13.2 --locked", runs)
        build = self.step("Build the target")
        self.assertEqual(build["working-directory"], "crates")
        self.assertEqual(build["run"], 'cargo fetch --locked --manifest-path fuzz/Cargo.toml\n'
                                       'cargo fuzz build "$TARGET"\n')

    def test_ten_minutes_with_a_memory_limit(self):
        run = self.step("Fuzz for 10 minutes")["run"]
        for said in ("-max_total_time=600", "-rss_limit_mb=2048", "-malloc_limit_mb=65", '-seed="$seed"'):
            self.assertIn(said, run)

    def fuzz(self, code, finds=(), said="Done 12345 runs in 601 second(s)"):
        """The fuzzing step's own script with a cargo that prints what a fuzzer would, `said` last, leaves the files
        `finds` where the finds go and exits `code`"""
        step = self.step("Fuzz for 10 minutes")
        with tempfile.TemporaryDirectory() as d:
            cargo = os.path.join(d, "cargo")
            with open(cargo, "w", encoding="utf-8") as f:
                f.write('#!/bin/sh\necho "made-up input"\necho "made-up input" >&2\necho "$@" > "$0.args"\n'
                        + "".join(f': > "$RUNNER_TEMP/finds/{name}"\n' for name in finds)
                        + f"echo '{said}' >&2\nexit {code}\n")
            os.chmod(cargo, 0o755)
            env = {**os.environ, "PATH": d + os.pathsep + os.environ["PATH"], "TARGET": "json_read",
                   "RUNNER_TEMP": d}
            got = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=d, env=env, capture_output=True, text=True)
            with open(cargo + ".args", encoding="utf-8") as f:
                seed = re.search(r"-seed=(\d+) ", f.read())[1]
        return got, seed

    def test_a_failure_prints_the_targets_name_the_kind_and_the_seed_alone(self):
        for kind in ("crash", "oom", "timeout", "leak"):
            got, seed = self.fuzz(77, [f"{kind}-0123abcd"])
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (1, f"fuzz target json_read failed ({kind}), seed {seed}\n", ""), kind)

    def test_a_find_is_named_before_a_slow_input(self):
        got, seed = self.fuzz(77, ["slow-unit-0123", "timeout-4567"])
        self.assertEqual(got.stdout, f"fuzz target json_read failed (timeout), seed {seed}\n")

    def test_a_slow_input_alone_is_no_find(self):
        got, seed = self.fuzz(1, ["slow-unit-0123abcd"])
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (1, f"fuzz target json_read failed (no find written, slow input seen), seed {seed}\n", ""))

    def test_a_failure_without_a_find_of_a_known_kind_says_so(self):
        for finds in ((), ("made-up-input",), ("crash",)):
            got, seed = self.fuzz(1, finds)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (1, f"fuzz target json_read failed (no find written), seed {seed}\n", ""), finds)

    def test_a_run_that_finds_nothing_passes_and_says_how_many_runs(self):
        got, seed = self.fuzz(0, ["slow-unit-0123"])
        self.assertEqual((got.returncode, got.stdout, got.stderr),
                         (0, f"json_read: nothing found in 12345 runs, seed {seed}\n", ""))

    def test_a_run_without_its_count_of_runs_fails(self):
        for said in ("made-up input", "Done made-up runs in 1 second(s)", "Done 5 runs in 1 second(s) made-up",
                     "made-up Done 5 runs in 1 second(s)"):
            got, seed = self.fuzz(0, said=said)
            self.assertEqual((got.returncode, got.stdout, got.stderr),
                             (1, f"fuzz target json_read failed (no count of runs), seed {seed}\n", ""), said)


if __name__ == "__main__":
    unittest.main(verbosity=2)
