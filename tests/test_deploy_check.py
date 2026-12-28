"""(#1195) deploy/check.py's version check, as release.yml's version job runs it: the templates name the version being
released, and a prerelease tag (v0.2.0-rc.2) previews its release, so the same tree passes with --version 0.2.0-rc.2
and with no --version (CHANGELOG.md's newest), as the templates job runs it. Another version still fails. (#1643) The
Unraid template's ExtraParams drop every capability, add back exactly the all-in-one supervisor's, each with a flag of
its own, and take no-new-privileges; one without --cap-drop fails. (#1757) The Unraid template's Overview and Requires
are plain text; each CasaOS service's own x-casaos describes every variable, port and folder it has, and no command
has a $. (#1758) The TrueNAS app's library is the newest at the pinned catalog commit, with its hash; its files follow
the catalog's conventions, and its render runs setup once on no network and the rest on an internal network of its own,
and no other.

Needs PyYAML, as deploy/check.py does: check.yml's templates job runs this on the system Python with Ubuntu's."""
import copy, importlib.util, json, os, re, shutil, subprocess, sys, tempfile, unittest
from unittest import mock
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK = os.path.join(ROOT, "deploy", "check.py")

try:
    import yaml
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


class OwnPorts(unittest.TestCase):
    """The ports a person publishes (built-in HTTPS, the sharing port) go in compose.override.yaml, which an upgrade leaves
    alone: compose.yaml is replaced by it, so a line uncommented there was lost."""

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")

    def read(self, name):
        with open(os.path.join(ROOT, name), encoding="utf-8") as f:
            return f.read()

    def test_the_commented_lines_are_an_override_as_they_stand(self):
        HTTPS, SHARING = "${HTTPS_PUBLISHED_PORT:-8443}:8443", "${SHARING_PUBLISHED_PORT:-8732}:8444"
        for name, want in (("compose.release.yaml", [HTTPS, SHARING]), ("compose.yaml", [SHARING])):
            text = self.read(name)
            block = re.search(r"^    # services:\n(?:    #.*\n)+", text, re.M)
            self.assertIsNotNone(block, name)
            self.assertEqual(yaml.safe_load(re.sub(r"(?m)^    # ", "", block.group(0))), {"services": {"app": {"ports": want}}}, name)
            self.assertIn("compose.override.yaml", text[:block.start()].rsplit("read_only:", 1)[-1], name)
            self.assertNotIn("uncomment", text, name)
            if "updater:" in text:   # (its container names the compose files it was started with)
                self.assertIn("--force-recreate", text[:block.start()].rsplit("read_only:", 1)[-1], name)

    def test_the_readme_and_env_example_send_nobody_to_edit_the_compose_file(self):
        readme = self.read("README.md")
        part = re.search(r"^### Ports and other changes of your own\n(.*?)^### ", readme, re.M | re.S).group(1)
        ports = yaml.safe_load(re.search(r"```yaml\n(.*?)```", part, re.S).group(1))["services"]["app"]["ports"]
        self.assertEqual([p.rsplit(":", 1)[1] for p in ports], ["8443", "8444"])
        self.assertIn("docker compose up -d --force-recreate", part)   # (the updater's container names the files it was started with)
        nginx = re.search(r"^### Changing nginx's settings.*?```yaml\n(.*?)```", readme, re.M | re.S).group(1)
        self.assertEqual(yaml.safe_load(nginx), {"services": {"web": {"volumes": ["./nginx.conf:/etc/sanguity/nginx.d/default.conf:ro"]}}})
        self.assertNotIn("uncommented", self.read(".env.example"))


class ChangedPort(unittest.TestCase):
    def test_the_readme_says_how_a_port_is_replaced(self):
        """Compose adds an override's ports to compose.yaml's: a changed one needs `ports: !override`, or both are published."""
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        part = re.search(r"^### Ports and other changes of your own\n(.*?)^### ", readme, re.M | re.S).group(1)
        self.assertIn("2.24.4", part)

        class Loader(yaml.SafeLoader):
            pass
        Loader.add_constructor("!override", lambda loader, node: ("override", loader.construct_sequence(node)))
        blocks = [yaml.load(b, Loader) for b in re.findall(r"```yaml\n(.*?)```", part, re.S)]
        self.assertIn({"services": {"web": {"ports": ("override", ["127.0.0.1:${WEB_PORT:-8730}:8080"])}}}, blocks)
        updating = re.search(r"^### Updating\n(.*?)^### ", readme, re.M | re.S).group(1)
        self.assertIn("ports: !override", updating)
        with open(os.path.join(ROOT, "server", "general.py"), encoding="utf-8") as f:
            self.assertIn("ports: !override", f.read())


class SlowStart(unittest.TestCase):
    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")

    def test_a_slow_first_start_isnt_called_unhealthy_before_the_updater_gives_up(self):
        """The app answers its health check only once its database is upgraded. `up --wait` fails at the first unhealthy, so
        the app's start_period is as long as the updater waits (and says it waits)."""
        with open(os.path.join(ROOT, "docker", "updater.py"), encoding="utf-8") as f:
            wait = int(re.search(r"^UP_WAIT = (\d+)", f.read(), re.M).group(1))
        with open(os.path.join(ROOT, "compose.release.yaml"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(yaml.safe_load(text)["services"]["app"]["healthcheck"].get("start_period"), f"{wait // 60}m")
        with open(os.path.join(ROOT, ".github", "workflows", "check.yml"), encoding="utf-8") as f:
            old = re.search(r"old_hc = \(\n(.*?)\n +\)", f.read(), re.S).group(1)
        self.assertEqual(text.count("".join(json.loads(line.strip()) for line in old.splitlines())), 1,
                         "the updater job's path 3b swaps this block, whole, for one that fails fast")


class CommandsPerInstall(unittest.TestCase):
    """README's commands and restore steps for the installs that aren't run with docker compose by hand."""

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.readme = f.read()

    def test_a_command_for_each_kind(self):
        part = re.search(r"^### Running a command on each kind of install\n(.*?)^### ", self.readme, re.M | re.S).group(1)
        with open(os.path.join(ROOT, "deploy", "casaos", "Sanguity", "docker-compose.yml"), encoding="utf-8") as f:
            app = yaml.safe_load(f)["services"]["app"]
        for kind, need in (("Docker Compose", "docker compose exec app"), ("CasaOS", f"docker exec -it {app['container_name']} "),
                           ("TrueNAS", "docker exec -it"), ("Unraid", "docker exec -it -u 99:100 Sanguity "), ("all-in-one", "docker exec -it")):
            row = next((l for l in part.splitlines() if l.startswith("|") and kind in l.split("|")[1]), "")
            self.assertIn(need, row, kind)
            self.assertIn("-m server.manage", row, kind)

    def test_the_casaos_restore_uses_the_apps_own_folders(self):
        block = re.search(r"\*\*Restoring on CasaOS:\*\*.*?```sh\n(.*?)```", self.readme, re.S).group(1)
        self.assertIn("server.manage restore /backups/", block)
        given = dict(reversed(v.split(":")) for v in re.findall(r"-v (\S+)", block))
        with open(os.path.join(ROOT, "deploy", "casaos", "Sanguity", "docker-compose.yml"), encoding="utf-8") as f:
            setup = yaml.safe_load(f)["services"]["setup"]
        own = {v.split(":")[1]: v.split(":")[0].replace("$AppID", "sanguity") for v in setup["volumes"]}
        self.assertEqual(given, {k: own[k] for k in ("/data", "/run/secrets/sanguity", "/backups", "/watch")})
        self.assertIn("**Restoring on TrueNAS:**", self.readme)


class UnraidHardening(unittest.TestCase):
    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        self.root = ET.parse(os.path.join(ROOT, "deploy", "unraid", "sanguity.xml")).getroot()

    def fails(self, params):
        root = copy.deepcopy(self.root)
        root.find("ExtraParams").text = params
        del self.check.failed[:], self.check.passed[:]
        self.check.unraid_hardened(root)
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_the_template_drops_every_capability_and_adds_back_only_the_supervisors(self):
        """(#1643) As compose's services (#1548): every capability dropped, no-new-privileges, and back only what the
        root supervisor needs to hand setup's files to PUID:PGID, start the rest as them and stop them."""
        given = self.root.findtext("ExtraParams")
        self.assertEqual(self.fails(given), [], given)
        self.assertIn("--cap-drop ALL", given)
        self.assertIn("--security-opt no-new-privileges", given)
        for cap in ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL"):
            self.assertIn(f"--cap-add {cap}", given)
        for bad in (given.replace("--cap-drop ALL", ""),   # Docker's default capabilities kept
                    given.replace("--cap-drop ALL", "--cap-drop NET_RAW"),
                    given.replace("--security-opt no-new-privileges", ""),
                    given.replace("--security-opt no-new-privileges", "--security-opt no-new-privileges=false"),
                    given + " --security-opt seccomp=unconfined",
                    given.replace("--cap-add KILL", ""),   # one short: the supervisor can't stop its children
                    given + " --cap-add NET_RAW",   # one more
                    given + " --cap-add ALL",
                    given + " --privileged",   # every capability, whatever was dropped
                    re.sub(r"(?: --cap-add \w+)+", " --cap-add CHOWN,DAC_OVERRIDE,FOWNER,SETUID,SETGID,KILL", given)):
            self.assertNotEqual(bad, given)
            self.assertTrue(self.fails(bad), f"passed: {bad}")


class UnraidPlainText(unittest.TestCase):
    """(#1757) The Unraid template's Overview and Requires are plain text: in CA's policy anything like an HTML tag
    breaks them."""
    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        self.root = ET.parse(os.path.join(ROOT, "deploy", "unraid", "sanguity.xml")).getroot()

    def fails(self, **texts):
        root = copy.deepcopy(self.root)
        for k, v in texts.items():
            root.find(k).text = v
        del self.check.failed[:], self.check.passed[:]
        self.check.unraid_plain(root)
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_overview_and_requires_are_plain(self):
        self.assertEqual(self.fails(), [])
        self.assertTrue(self.fails(Overview="a <b>"))
        self.assertTrue(self.fails(Requires="x > y"))
        self.assertEqual(len(self.fails(Overview="a <b>", Requires="x > y")), 2)

    def test_only_the_two_ports_with_a_number(self):
        """(#2019) Unraid publishes every Port field, one left empty on a port Docker picks."""
        def ports(*more):
            root = copy.deepcopy(self.root)
            for target, value in more:
                ET.SubElement(root, "Config", Type="Port", Target=target, Default=value).text = value
            del self.check.failed[:], self.check.passed[:]
            self.check.unraid_ports(root.findall("Config"))
            self.assertTrue(self.check.passed or self.check.failed, "it checked something")
            return len(self.check.failed)
        self.assertEqual([ports(), ports(("8443", "")), ports(("8444", "")), ports(("8444", "8732"))], [0, 1, 1, 1])


class CasaOSServices(unittest.TestCase):
    """(#1757) Each CasaOS service's own x-casaos describes every variable, port and folder it has, once each, with
    en_US words; and no command has a $, which ZimaOS, reading the file twice, would empty."""
    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        with open(os.path.join(ROOT, "deploy", "casaos", "Sanguity", "docker-compose.yml"), encoding="utf-8") as f:
            self.services = yaml.safe_load(f)["services"]

    def fails(self, name, svc):
        del self.check.failed[:], self.check.passed[:]
        self.check.casaos_service(name, svc)
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_the_repos_own(self):
        self.assertEqual(set(self.services), {"setup", "app", "web", "receiver"})
        for name, svc in self.services.items():
            self.assertEqual(self.fails(name, svc), [], name)

    def test_each_gap_fails(self):
        def drop(x):
            del x["envs"][0]

        def twice(x):
            x["envs"].append(copy.deepcopy(x["envs"][0]))

        for what, change in (("no x-casaos", None),
                             ("an env entry dropped", drop),
                             ("an entry for NOPE", lambda x: x["envs"].append({"container": "NOPE", "description": {"en_US": "x"}})),
                             ("an entry twice", twice),
                             ("empty words", lambda x: x["envs"][0]["description"].update(en_US="")),
                             ("words not by language", lambda x: x["envs"][0].update(description="x")),
                             ("envs not a list", lambda x: x.update(envs="TZ")),
                             ("an unknown key", lambda x: x.update(labels=[]))):
            with self.subTest(what):
                svc = copy.deepcopy(self.services["app"])
                if change is None:
                    del svc["x-casaos"]
                else:
                    change(svc["x-casaos"])
                self.assertTrue(self.fails("app", svc), what)

    def test_a_dollar_in_a_command_fails(self):
        svc = copy.deepcopy(self.services["app"])
        svc["command"] = ["sh", "-c", "echo $HOME"]
        got = self.fails("app", svc)
        self.assertEqual(len(got), 1, got)
        self.assertIn("has no $", got[0])


class UpdatePolicy(unittest.TestCase):
    """(#1598) docker/update.json: its shape, and that it names the release being released."""
    GOOD = {"release": "0.4.0", "one_click_from": "0.4.0", "manual_steps": False}

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)

    def run_policy(self, doc, version="0.4.0", explicit=True, raw=None):
        path = os.path.join(tempfile.mkdtemp(prefix="sanguity-policy-"), "update.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(doc))
        with mock.patch.object(self.check, "POLICY", path):   # weakened: the policy file under test, written to a temp folder
            del self.check.failed[:], self.check.passed[:]
            self.check.update_policy(version, explicit)
        return list(self.check.failed)

    def test_the_repos_own(self):
        del self.check.failed[:], self.check.passed[:]
        self.check.update_policy(newest(), False)
        self.assertEqual(self.check.failed, [])

    def test_good_and_a_prerelease(self):
        self.assertEqual(self.run_policy(self.GOOD), [])
        self.assertEqual(self.run_policy(self.GOOD, "0.4.0-rc.1"), [])

    def test_each_mistake_fails(self):
        for doc, raw in ((None, "not json"), (None, "[]"), ({**self.GOOD, "extra": 1}, None),
                         ({k: v for k, v in self.GOOD.items() if k != "manual_steps"}, None),
                         ({**self.GOOD, "manual_steps": "no"}, None), ({**self.GOOD, "release": "0.4"}, None),
                         ({**self.GOOD, "one_click_from": "0.4.0-rc.1"}, None), ({**self.GOOD, "release": "0.3.9"}, None),
                         ({**self.GOOD, "one_click_from": "0.5.0"}, None)):
            with self.subTest(doc=doc, raw=raw):
                self.assertTrue(self.run_policy(doc, raw=raw))

    def test_between_releases_from_may_be_ahead(self):
        self.assertEqual(self.run_policy({**self.GOOD, "release": "0.3.7"}, "0.3.7", explicit=False), [])

    def test_another_version_says_so(self):
        fails = self.run_policy(self.GOOD, "0.4.1")
        self.assertTrue(fails and all("is the version being released" in f for f in fails), fails)


class UpdaterService(unittest.TestCase):
    """(#1598) compose.release.yaml's optional updater, checked whole: the Docker socket its alone, no network, the
    mailbox (DATA_DIR/updater) out of web's and receiver's reach; none in compose.yaml or CasaOS's."""
    DATA = "${DATA_DIR:-./data}"

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        self.compose = self.check.load_yaml(os.path.join(ROOT, "compose.release.yaml"))
        self.checkout = self.check.load_yaml(os.path.join(ROOT, "compose.yaml"))

    def fails(self, compose, checkout=None):
        del self.check.failed[:], self.check.passed[:]
        self.check.updater_service(compose, checkout)
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_the_repos_own(self):
        self.assertEqual(self.fails(self.compose), [])
        self.assertGreaterEqual(len(self.check.passed), 10)

    def test_each_gap_fails(self):
        u = lambda c: c["services"]["updater"]
        for what, change in (("a port", lambda c: u(c).update(ports=["8740:8080"])),
                             ("network_mode bridge", lambda c: u(c).update(network_mode="bridge")),
                             ("no profiles", lambda c: u(c).pop("profiles")),
                             ("SYS_ADMIN", lambda c: u(c)["cap_add"].append("SYS_ADMIN")),
                             ("privileged", lambda c: u(c).update(privileged=True)),
                             ("not read-only", lambda c: u(c).update(read_only=False)),
                             ("another user", lambda c: u(c).update(user="1000:1000")),
                             ("a third volume", lambda c: u(c)["volumes"].append(self.DATA + ":/data")),
                             ("the mailbox read-only", lambda c: u(c)["volumes"].__setitem__(1, self.DATA + "/updater:/mailbox:ro")),
                             ("an env var added", lambda c: u(c)["environment"].update(DEBUG="1")),
                             ("the socket in app too", lambda c: c["services"]["app"]["volumes"].append(
                                 "/var/run/docker.sock:/var/run/docker.sock")),
                             ("web mounting the data folder", lambda c: c["services"]["web"]["volumes"].append(self.DATA + ":/data:ro")),
                             ("receiver mounting the mailbox", lambda c: c["services"]["receiver"]["volumes"].append(
                                 self.DATA + "/updater:/mailbox"))):
            with self.subTest(what):
                c = copy.deepcopy(self.compose)
                change(c)
                self.assertTrue(self.fails(c), what)
        checkout = copy.deepcopy(self.checkout)
        checkout["services"]["updater"] = copy.deepcopy(self.compose["services"]["updater"])
        got = self.fails(self.compose, checkout)
        self.assertTrue(got and all("compose.yaml has no updater" in f for f in got), got)


class TrueNASLibrary(unittest.TestCase):
    """(#1758) lib_version is the newest library at the catalog commit deploy/catalogs.env gives (library/hashes.yaml there), and
    lib_version_hash its hash, as TrueNAS's generate_metadata.py fills it in; versions compare as numbers."""

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)
        self.lib = tempfile.mkdtemp(prefix="sanguity-truenas-lib-")
        self.addCleanup(shutil.rmtree, self.lib)
        with open(os.path.join(self.lib, "hashes.yaml"), "w", encoding="utf-8") as f:
            f.write("0.0.1: a\n2.3.9: b\n2.3.22: c\n2.3.23: d\n")
        for v in ("2.3.9", "2.3.22", "2.3.23"):
            os.mkdir(os.path.join(self.lib, v))

    def run_lib(self, version, digest):
        del self.check.failed[:], self.check.passed[:]
        got = self.check.truenas_library({"lib_version": version, "lib_version_hash": digest}, self.lib)
        return got, list(self.check.failed)

    def test_the_newest_with_its_hash(self):
        self.assertEqual(self.run_lib("2.3.23", "d"), (os.path.join(self.lib, "2.3.23"), []))
        with open(os.path.join(ROOT, "deploy", "truenas", "sanguity", "app.yaml"), encoding="utf-8") as f:
            app = yaml.safe_load(f)
        # owner OK 2026-12-22 (#1757 slices 5-8 Q2): was 2.3.23 at truenas/apps ef9dc240; the newest at 2a91d653
        self.assertEqual((app["lib_version"], app["lib_version_hash"]),
                         ("2.3.24", "e7d267a3d06a268abd65e89f72f8b1d71bf4e958056a96bf69de145786bbdf06"))

    def test_a_name_that_isnt_a_version(self):
        """(#1758 review M4) A key of hashes.yaml that isn't a dotted number never stops the check: it isn't the newest."""
        with open(os.path.join(self.lib, "hashes.yaml"), "a", encoding="utf-8") as f:
            f.write("latest: e\n2.3.x: f\n")
        self.assertEqual(self.run_lib("2.3.23", "d"), (os.path.join(self.lib, "2.3.23"), []))

    def test_each_mistake_fails(self):
        for version, digest, said in (("2.3.22", "c", "is the newest library"), ("2.3.9", "b", "is the newest library"),
                                      ("2.3.23", "", "lib_version_hash"), ("2.3.23", "c", "lib_version_hash")):
            with self.subTest(version=version, digest=digest):
                _, failed = self.run_lib(version, digest)
                self.assertEqual(len(failed), 1, failed)
                self.assertIn(said, failed[0])
        os.rmdir(os.path.join(self.lib, "2.3.23"))
        got, failed = self.run_lib("2.3.23", "d")
        self.assertIsNone(got)
        self.assertEqual(len(failed), 1, failed)
        self.assertIn("library 2.3.23 is there", failed[0])


def attr(node, *names):
    """The question under node at names: each a dict's attr or a list's item, by its variable."""
    for n in names:
        s = node["schema"]
        node = next(c for c in (s.get("attrs") or s.get("items")) if c["variable"] == n)
    return node


class TrueNASCatalog(unittest.TestCase):
    """(#1758) The TrueNAS app as its catalog's CONTRIBUTIONS.md and scripts (generate_metadata.py, port_validation.py,
    at the commit deploy/catalogs.env gives) want it, as far as its files show: the repo's own passes, each mistake fails alone."""
    DIR = os.path.join(ROOT, "deploy", "truenas", "sanguity")

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)

        def load(*p):
            with open(os.path.join(self.DIR, *p), encoding="utf-8") as f:
                return yaml.safe_load(f)
        self.app, self.item, self.questions = load("app.yaml"), load("item.yaml"), load("questions.yaml")
        with open(os.path.join(self.DIR, "templates", "docker-compose.yaml"), encoding="utf-8") as f:
            self.template = f.read()
        self.tvs = {t: load("templates", "test_values", t)
                    for t in sorted(os.listdir(os.path.join(self.DIR, "templates", "test_values")))}

    def failed(self, change=None):
        p = {"app": copy.deepcopy(self.app), "item": copy.deepcopy(self.item), "questions": copy.deepcopy(self.questions),
             "template": self.template, "tvs": copy.deepcopy(self.tvs)}
        if change:
            change(p)
        del self.check.failed[:], self.check.passed[:]
        self.check.truenas_conventions(p["app"], p["item"], p["questions"], p["template"], p["tvs"])
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_the_repos_own(self):
        self.assertEqual(self.failed(), [])

    def test_each_mistake_fails_alone(self):
        def q(p, v):
            return next(x for x in p["questions"]["questions"] if x["variable"] == v)

        def default(var, value):
            def f(p):
                attr(q(p, "network"), var, "port_number")["schema"]["default"] = value
            return f

        def enum(question, *names, drop=None, add=None):
            def f(p):
                e = attr(q(p, question), *names)["schema"]["enum"]
                e[:] = [x for x in e if x["value"] != drop] + ([{"value": add, "description": add}] if add else [])
            return f

        def template(old, new):
            def f(p):
                self.assertIn(old, p["template"])
                p.update(template=p["template"].replace(old, new))
            return f

        def both(**kw):   # app.yaml and item.yaml changed alike
            def f(p):
                p["app"].update(kw)
                p["item"].update({"icon_url" if k == "icon" else k: v for k, v in kw.items()})
            return f
        cases = [
            ("one category, health", both(categories=["productivity"])),
            ("one category, health", both(categories=["health", "productivity"])),
            ("item.yaml mirrors app.yaml", lambda p: p["item"].update(tags=["x"])),
            ("item.yaml mirrors app.yaml", lambda p: p["item"].update(extra="x")),
            ("media host or this repository's", both(icon="https://example.test/icon.png")),
            ("media host or this repository's", both(screenshots=[])),
            ("first steps", lambda p: p.update(template=re.sub(r"{% do tpl\.notes\.add_info\(.*\) %}\n", "", p["template"]))),
            ("first steps", lambda p: p.update(template=p["template"] + '{% do tpl.notes.add_info("x") %}\n')),
            ("Labels Configuration", lambda p: p["questions"].update(
                groups=[g for g in p["questions"]["groups"] if g["name"] != "Labels Configuration"])),
            ("Labels Configuration", lambda p: q(p, "labels").update(group="Resources Configuration")),
            ("container list", enum("labels", "label", "containers", "container", drop="receiver")),
            ("container list", enum("labels", "label", "containers", "container", add="permissions")),
            ("no network but the app's internal one", lambda p: q(p, "network")["schema"]["attrs"].append(
                {"variable": "networks", "label": "Networks", "schema": {"type": "list", "default": [], "items": []}})),
            ("no network but the app's internal one",
             lambda p: p["tvs"]["changed-values.yaml"]["network"].update(networks=[{"name": "x", "containers": [{"name": "web"}]}])),
            ("no network but the app's internal one", template("{% do web.add_network(net) %}\n",
                                                               '{% do web.add_network(net) %}\n{% do web.add_network("other") %}\n')),
            ("no network but the app's internal one", template("{% do web.add_network(net) %}\n",
                                                               '{% do web.add_network(net) %}\n{% do tpl.networks.register("other") %}\n')),
            ("no legacy question", lambda p: q(p, "sanguity")["schema"]["attrs"].append(
                {"variable": "cookie_secure", "label": "x", "schema": {"type": "string", "default": "auto"}})),
            ("30000-40000", default("web_port", 29999)),
            ("30000-40000", default("https_port", 40001)),
            ("30000-40000", default("receiver_port", 38730)),   # the web port's
            ("ports other than the defaults",
             lambda p: p["tvs"]["changed-values.yaml"]["network"]["receiver_port"].update(port_number=38731)),
            ("setup_as_helper", template('{% do setup.setup_as_helper(profile="") %}',
                                         '{% do setup.restart.set_policy("on-failure", 1) %}')),
            ("setup_as_helper", template('{% do setup.setup_as_helper(profile="") %}\n',
                                         '{% do setup.setup_as_helper(profile="") %}\n{% do setup.healthcheck.disable() %}\n')),
            ("internal network", template("{% do web.add_network(net) %}\n", "")),
            ("internal network", template('{% set net = tpl.networks.create_internal("net") %}', '{% set net = "bridge" %}')),
        ]
        for said, change in cases:
            with self.subTest(said):
                got = self.failed(change)
                self.assertEqual(len(got), 1, got)
                self.assertIn(said, got[0])


FIRST_STEPS = ("After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the logs "
               "of the app container (Apps, Sanguity, Workloads), and in setup-code.txt in the Sanguity Data Storage. Keep a copy "
               "of the Sanguity Encryption Key Storage somewhere other than the data and its backups: without it, the records "
               "can't be read.")
NET = "ix-internal-sanguity-net"


class TrueNASRendered(unittest.TestCase):
    """(#1758) The TrueNAS app as the library renders it: setup runs once on no network (setup_as_helper), app, web and
    receiver share one internal network of the app's and no other, and the notes say where the setup code is."""

    def setUp(self):
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        self.check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.check)

    def good(self):
        return {"services": {"setup": {"restart": "on-failure:1", "network_mode": "none", "healthcheck": {"disable": True}},
                             **{n: {"restart": "unless-stopped", "networks": {NET: {}}} for n in ("app", "web", "receiver")}},
                "networks": {NET: {"name": NET}}, "x-notes": "# Sanguity\n\n## Info\n\n- " + FIRST_STEPS + "\n"}

    def failed(self, change=None):
        rendered = self.good()
        if change:
            change(rendered)
        del self.check.failed[:], self.check.passed[:]
        self.check.truenas_rendered("truenas (x.yaml)", rendered)
        self.assertTrue(self.check.passed or self.check.failed, "it checked something")
        return list(self.check.failed)

    def test_as_rendered(self):
        self.assertEqual(self.failed(), [])

    def test_each_mistake_fails_alone(self):
        def svc(name, **kw):
            return lambda r: r["services"][name].update(kw)

        cases = [
            ("setup runs once", svc("setup", restart="unless-stopped")),
            ("setup runs once", lambda r: r["services"]["setup"].pop("network_mode")),
            ("setup runs once", svc("setup", network_mode="host")),
            ("setup runs once", svc("setup", healthcheck={"test": ["CMD", "true"]})),
            ("setup runs once", lambda r: r["services"]["setup"].pop("healthcheck")),
            ("one internal network", svc("web", networks={})),
            ("one internal network", svc("receiver", networks={"other": {}})),
            ("one internal network", lambda r: [svc(n, networks={NET: {}, "other": {}})(r) for n in ("app", "web", "receiver")]),
            ("one internal network", lambda r: r.update(networks={})),
            ("one internal network", lambda r: [svc(n, networks={"bridge": {}})(r) for n in ("app", "web", "receiver")]),
            ("setup code", lambda r: r.update({"x-notes": "# Sanguity\n"})),
        ]
        for said, change in cases:
            with self.subTest(said):
                got = self.failed(change)
                self.assertEqual(len(got), 1, got)
                self.assertIn(said, got[0])


if __name__ == "__main__":
    unittest.main()
