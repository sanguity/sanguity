"""(#1757) deploy/stores.py: the words, links and pictures every app store shows come from one file, deploy/store.yaml.
store.yaml's own rules (every key there, plain one-line text, the placeholders, pictures that exist); setting a value
in a YAML file or Unraid's XML in place, every other byte kept; and what each store's files must say.

Needs PyYAML, as deploy/stores.py does: check.yml's templates job runs this on the system Python with Ubuntu's.

  python3 tests/test_deploy_stores.py
"""
import copy, importlib.util, os, shutil, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORES = os.path.join(ROOT, "deploy", "stores.py")
CHECK = os.path.join(ROOT, "deploy", "check.py")

try:
    import yaml
    HAVE_YAML = True
except ImportError:
    HAVE_YAML = False


def stores():
    """deploy/stores.py as a module (it isn't a package's)."""
    spec = importlib.util.spec_from_file_location("deploy_stores", STORES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def texts(value):
    """Every string in value, recursively."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from texts(v)


class Base(unittest.TestCase):
    def setUp(self):   # not a skip: a missing PyYAML fails, saying how to fix it
        if not HAVE_YAML:
            self.fail("PyYAML is missing: install the dev requirements into the venv (uv pip install -r requirements-dev.txt) so this test can run")
        self.s = stores()

    def tree(self):
        """A copy of what stores.py reads and writes (deploy/ and README.md; docs/, only read, linked), removed after."""
        d = tempfile.mkdtemp(prefix="sanguity-stores-")
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(os.path.join(ROOT, "deploy"), os.path.join(d, "deploy"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "README.md"), d)
        os.symlink(os.path.join(ROOT, "docs"), os.path.join(d, "docs"))
        return d

    def edit(self, root, file, change):
        path = os.path.join(root, *file.split("/"))
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(change(text))


class StoreFile(Base):
    def test_the_repos_own_is_whole(self):
        store = self.s.load(ROOT)
        self.assertEqual(self.s.problems(store, ROOT), [])
        self.assertEqual(store["tagline"], "Your medical records, insurance claims and wearable data on one private timeline, on your own server")
        self.assertEqual(store["description"][1], "Several people, one install: each person signs in with their own account, "
                                                  "and profiles can be shared as owner, editor or viewer.")
        self.assertFalse([t for t in texts(store) if "\n" in t])
        self.assertEqual(len(store["screenshots"]), 4)

    def test_each_mistake_is_named(self):
        store = self.s.load(ROOT)

        def drop(path):
            def f(d):
                for k in path[:-1]:
                    d = d[k]
                del d[path[-1]]
            return f

        def put(path, value):
            def f(d):
                for k in path[:-1]:
                    d = d[k]
                d[path[-1]] = value
            return f

        cases = [
            (drop(["tagline"]), "deploy/store.yaml: tagline is missing"),
            (put(["extra"], 1), "extra isn't one of its keys"),
            (put(["tagline"], "a\nb"), "one line"),
            (put(["tagline"], "a <b>"), "plain text"),
            (put(["not_advice"], "$HOME"), "plain text"),
            (put(["folders", "/data"], "see [b]"), "plain text"),
            (put(["tagline"], "Settings → Install"), "plain text"),
            (put(["first_run"], "It's in {log}."), "{log} and {data}"),
            (put(["first_run"], "It's in {log}, and in {data}, ask {who}."), "{log} and {data}"),
            (put(["key_note"], "x"), "{key}"),
            (put(["screenshots"], ["docs/screenshots/nope.png"]), "docs/screenshots/nope.png isn't there"),
            (drop(["stores", "casaos"]), "stores.casaos is missing"),
            (put(["stores", "unraid", "descriptions"], {"NOPE": "x"}), "NOPE isn't a folder, port or variable store.yaml has words for"),
            (put(["links", "home"], "http://x"), "https"),
            (put(["links", "files"], store["links"]["files"].rstrip("/")), "ends with /"),
        ]
        for change, said in cases:
            with self.subTest(said=said):
                s = copy.deepcopy(store)
                change(s)
                got = self.s.problems(s, ROOT)
                self.assertEqual(len(got), 1, got)
                self.assertIn(said, got[0])
                self.assertTrue(got[0].startswith("deploy/store.yaml: "), got[0])


XML = ('<?xml version="1.0"?>\n<Container version="2">\n  <Name>A</Name>\n  <Icon>i</Icon>\n  <Screenshot>s1</Screenshot>\n'
       '  <Requires/>\n  <Config Name="D" Target="/data" Default="x" Description="old" Type="Path">x</Config>\n</Container>\n')


class Splice(Base):
    """A value set in place: the key's own text replaced, every other byte as it was."""

    def test_a_scalar_is_replaced_and_nothing_else(self):
        self.assertEqual(self.s.yaml_put("a: 1  # one\nb:\n  c: old words\n  d: [x]\n# end\n", ["b", "c"], "new: words"),
                         "a: 1  # one\nb:\n  c: 'new: words'\n  d: [x]\n# end\n")

    def test_a_block_scalar_and_what_follows_it(self):
        block = "x:\n  en_US: |\n    one\n\n    two\n  tips: t\n"
        got = self.s.yaml_put(block, ["x", "en_US"], "p\n\nq\n")
        self.assertEqual(got, "x:\n  en_US: |\n    p\n\n    q\n  tips: t\n")
        got = self.s.yaml_put(got, ["x", "en_US"], "r")
        self.assertEqual(got, "x:\n  en_US: r\n  tips: t\n")
        self.assertEqual(self.s.yaml_put(got, ["x", "en_US"], "one\n\ntwo\n"), block)

    def test_a_list_keeps_its_indentation(self):
        self.assertEqual(self.s.yaml_put("k:\n  l:\n    - a\n    - b\n\n  m: 1\n", ["k", "l"], ["c"]),
                         "k:\n  l:\n    - c\n\n  m: 1\n")

    def test_a_missing_key_goes_after_its_sibling_or_last(self):
        self.assertEqual(self.s.yaml_put("s:\n  label: L\n  schema: {}\n", ["s", "description"], "D", after="label"),
                         "s:\n  label: L\n  description: D\n  schema: {}\n")
        self.assertEqual(self.s.yaml_put("svc:\n  a: 1\n  b:\n    - x   # c\n\nnext: 2\n", ["svc", "x-casaos"],
                                         {"envs": [{"container": "TZ", "description": {"en_US": "T."}}]}),
                         "svc:\n  a: 1\n  b:\n    - x   # c\n  x-casaos:\n    envs:\n      - container: TZ\n        description:\n"
                         "          en_US: T.\n\nnext: 2\n")

    def test_a_list_item_by_its_variable(self):
        text = "questions:\n  - variable: TZ\n    description: old\n  - variable: x\n    description: y\n"
        got = self.s.yaml_put(text, ["questions", {"variable": "TZ"}, "description"], "new")
        self.assertEqual(got, text.replace("old", "new"))
        doc = yaml.safe_load(got)
        self.assertEqual(self.s.yaml_get(doc, ["questions", {"variable": "TZ"}, "description"]), "new")
        self.assertEqual(self.s.yaml_get(doc, ["questions", {"variable": "x"}, "description"]), "y")
        self.assertIsNone(self.s.yaml_get(doc, ["questions", {"variable": "nope"}, "description"]))
        self.assertIsNone(self.s.yaml_get(doc, ["questions", {"variable": "x"}, "label"]))

    def test_xml_text_list_and_attribute(self):
        def same_but(got, *changed):
            """Every line of XML but those changed is in got, unchanged and in order."""
            kept = [l for l in XML.splitlines() if not any(c in l for c in changed)]
            self.assertEqual([l for l in got.splitlines() if l in kept], kept)

        got = self.s.xml_put(XML, ("xml-text", "Requires"), "a & b")
        self.assertIn("  <Requires>a &amp; b</Requires>\n", got)
        self.assertEqual(self.s.xml_get(got, ("xml-text", "Requires")), "a & b")
        same_but(got, "<Requires")
        self.assertEqual(got.replace("  <Requires>a &amp; b</Requires>\n", "  <Requires/>\n"), XML)

        got = self.s.xml_put(XML, ("xml-list", "Screenshot", "Icon"), ["u1", "u2"])
        self.assertEqual(got, XML.replace("  <Screenshot>s1</Screenshot>\n",
                                          "  <Screenshot>u1</Screenshot>\n  <Screenshot>u2</Screenshot>\n"))
        self.assertEqual(self.s.xml_get(got, ("xml-list", "Screenshot", "Icon")), ["u1", "u2"])

        got = self.s.xml_put(XML, ("xml-attr", "/data", "Description"), "S > here")
        self.assertEqual(got, XML.replace('Description="old"', 'Description="S &gt; here"'))
        self.assertEqual(self.s.xml_get(got, ("xml-attr", "/data", "Description")), "S > here")

    def test_what_isnt_there_is_refused(self):
        with self.assertRaisesRegex(ValueError, "nope"):
            self.s.yaml_put("a:\n  b: 1\n", ["nope", "b"], "x")
        with self.assertRaisesRegex(ValueError, "Overview"):
            self.s.xml_put(XML, ("xml-text", "Overview"), "x")
        with self.assertRaisesRegex(ValueError, "/backups"):
            self.s.xml_put(XML, ("xml-attr", "/backups", "Description"), "x")


FILES = "https://raw.githubusercontent.com/sanguity/sanguity/main/"
SHOTS = [FILES + f"docs/screenshots/{n}.png" for n in ("overview", "trends", "timeline", "costs")]
TAGLINE = "Your medical records, insurance claims and wearable data on one private timeline, on your own server"
TRUENAS = "deploy/truenas/sanguity/"
TRUENAS_README = """# Sanguity

Your medical records, insurance claims and wearable data on one private timeline, on your own server.

Sanguity brings together what your patient portals, insurers, phone and watch know about you: lab trends, visits,
hospital stays, medications, documents and what your care actually cost. Upload the exports you can download, type
records in, and let your phone send its readings. It runs on hardware you control, encrypts what it keeps, and talks
to no one you haven't connected.

Several people, one install: each person signs in with their own account, and profiles can be shared as owner,
editor or viewer.

Not medical advice: Sanguity shows what your records say. It does not diagnose, interpret results or recommend
treatment.

After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the logs of
the app container (Apps, Sanguity, Workloads), and in setup-code.txt in the Sanguity Data Storage. Keep a copy of
the Sanguity Encryption Key Storage somewhere other than the data and its backups: without it, the records can't be
read.
"""


class TrueNAS(Base):
    def setUp(self):
        super().setUp()
        self.store = self.s.load(ROOT)
        self.fs = self.s.fields(self.store, ROOT)

    def of(self, name):
        return {f.name: f.value for f in self.fs if f.file == TRUENAS + name}

    def test_app_and_item_yaml(self):
        icon = FILES + "docs/logo/sanguity-avatar.png"
        keywords = ["health", "medical records", "lab results", "wearables"]
        self.assertEqual(self.of("app.yaml"), {
            "title": "Sanguity", "description": TAGLINE, "keywords": keywords, "categories": ["productivity"],
            "home": "https://github.com/sanguity/sanguity", "sources": ["https://github.com/sanguity/sanguity"],
            "changelog_url": "https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md", "icon": icon, "screenshots": SHOTS})
        self.assertEqual(self.of("item.yaml"), {"categories": ["productivity"], "icon_url": icon, "screenshots": SHOTS,
                                                "tags": keywords})

    def test_questions_descriptions_and_their_mounts(self):
        got = self.of("questions.yaml")
        self.assertEqual(set(got), {"TZ's description", "network.web_port's description", "network.receiver_port's description",
                                    "network.https_port's description", "storage.data's description", "storage.key's description",
                                    "storage.backups's description", "storage.watch's description",
                                    "storage.records's description", "storage.config's description"})
        self.assertEqual(got["TZ's description"], self.store["variables"]["TZ"])
        self.assertEqual(got["network.https_port's description"], self.store["ports"]["https"])
        with open(os.path.join(ROOT, TRUENAS, "templates", "docker-compose.yaml"), encoding="utf-8") as f:
            template = f.read()
        with open(os.path.join(ROOT, TRUENAS, "ix_values.yaml"), encoding="utf-8") as f:
            consts = yaml.safe_load(f)["consts"]
        storages = [(place[1], key) for place, key in self.s.TRUENAS_PLACES if place[0] == "storage"]
        self.assertEqual(len(storages), 6)
        for v, mount in storages:
            with self.subTest(storage=v):
                self.assertEqual(got[f"storage.{v}'s description"], self.store["folders"][mount])
                if v == "key":   # the key's mount is the app's constant
                    self.assertIn("add_storage(values.consts.key_path, values.storage.key)", template)
                    self.assertEqual(consts["key_path"], mount)
                else:
                    self.assertTrue(f'add_storage("{mount}", values.storage.{v})' in template
                                    or f'add_storage("{mount}", {v}_ro)' in template, (v, mount))

    def test_the_readme(self):
        got = self.s.truenas_readme(self.store)
        self.assertEqual(got, TRUENAS_README)
        self.assertEqual(self.of("README.md"), {"the whole file": TRUENAS_README})
        for line in got.splitlines():
            self.assertLessEqual(len(line), 116, line)
            self.assertFalse(line.endswith("-"), line)

    def test_the_repos_truenas_files_say_it(self):
        self.assertEqual([p for p in self.s.check(ROOT) if "deploy/truenas/" in p], [])


UNRAID = "deploy/unraid/sanguity.xml"
FIRST_STEPS_UNRAID = ("After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the "
                      "container's log (Docker, Sanguity's icon, Logs), and in setup-code.txt in the Data folder. Keep a copy of "
                      "the Encryption key folder somewhere other than the data and its backups: without it, the records can't be read.")
OVERVIEW = ("Your medical records, insurance claims and wearable data on one private timeline, on your own server. Sanguity "
            "brings together what your patient portals, insurers, phone and watch know about you: lab trends, visits, hospital "
            "stays, medications, documents and what your care actually cost. Upload the exports you can download, type records "
            "in, and let your phone send its readings. It runs on hardware you control, encrypts what it keeps, and talks to no "
            "one you haven't connected.[br][br]Several people, one install: each person signs in with their own account, and "
            "profiles can be shared as owner, editor or viewer.[br][br]Not medical advice: Sanguity shows what your records "
            "say. It does not diagnose, interpret results or recommend treatment.[br][br]" + FIRST_STEPS_UNRAID)


class Unraid(Base):
    def setUp(self):
        super().setUp()
        self.store = self.s.load(ROOT)
        self.fs = [f for f in self.s.fields(self.store, ROOT) if f.file == UNRAID]

    def test_overview_requires_and_links(self):
        got = {f.name: f.value for f in self.fs if f.where[0] != "xml-attr"}
        self.assertEqual(len(OVERVIEW), 1077)
        self.assertEqual(got, {
            "Name": "Sanguity", "Overview": OVERVIEW, "Requires": FIRST_STEPS_UNRAID, "Category": "Productivity: Tools:",
            "Icon": FILES + "docs/logo/sanguity-avatar.png", "Screenshot": SHOTS,
            "Support": "https://github.com/sanguity/sanguity/issues", "Project": "https://github.com/sanguity/sanguity",
            "Changes": "[b]See the changelog:[/b] https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md"})

    def test_every_config_has_words_but_the_legacy_ones(self):
        configs = {f.where[1]: f for f in self.fs if f.where[0] == "xml-attr"}
        self.assertEqual(set(configs), {"8080", "8081", "8443", "RECEIVER_PORT", "/data", "/run/secrets/sanguity", "/backups",
                                        "/watch", "/srv/records", "/config", "TZ", "PUID", "PGID", "SANGUITY_DEPLOYMENT"})
        self.assertEqual(configs["PUID"].name, "Config PUID's Description")
        self.assertEqual((configs["PUID"].value, configs["PUID"].source),
                         ("The user the app runs as, who owns its files (99 = nobody).", "stores.unraid.descriptions.PUID"))
        self.assertEqual((configs["8443"].value, configs["8443"].source), (self.store["ports"]["https"], "ports.https"))
        self.assertEqual(configs["TZ"].source, "variables.TZ")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        self.assertEqual(self.s.UNRAID_OWN_WORDS, check.LEGACY)

    def test_a_config_without_words_is_named(self):
        tmp = self.tree()
        self.edit(tmp, UNRAID, lambda t: t.replace("</Container>", '  <Config Name="N" Target="NEW_VAR" Default="" Mode="" '
                  'Description="" Type="Variable" Display="always" Required="false" Mask="false"></Config>\n</Container>'))
        self.assertIn("deploy/unraid/sanguity.xml: Config NEW_VAR's Description has no words in store.yaml (add variables: NEW_VAR)",
                      self.s.check(tmp))


CASAOS = "deploy/casaos/Sanguity/docker-compose.yml"
TIPS = ("After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the logs of the "
        "sanguity-app container, and in setup-code.txt in /DATA/AppData/sanguity/data.\n\nKeep a copy of the encryption key's "
        "folder (/DATA/AppData/sanguity/key) somewhere other than the data and its backups: without it, the records can't be read.\n")


class CasaOS(Base):
    def setUp(self):
        super().setUp()
        self.store = self.s.load(ROOT)
        self.got = {f.name: f.value for f in self.s.fields(self.store, ROOT) if f.file == CASAOS}

    def test_words_links_and_pictures(self):
        store, got = self.store, self.got
        self.assertEqual(got["x-casaos.description.en_US"], "\n\n".join([*store["description"], store["not_advice"]]) + "\n")
        self.assertEqual(got["x-casaos.tips.before_install.en_US"], TIPS)
        self.assertEqual(got["x-casaos.title.en_US"], "Sanguity")
        self.assertEqual(got["x-casaos.tagline.en_US"], TAGLINE)
        self.assertEqual(got["x-casaos.screenshot_link"], SHOTS)
        self.assertEqual(got["x-casaos.thumbnail"], FILES + "docs/screenshots/overview.png")
        self.assertEqual(got["x-casaos.icon"], FILES + "docs/logo/sanguity-avatar.png")
        self.assertEqual(got["x-casaos.author"], "Sanguity")
        self.assertEqual(got["x-casaos.developer"], "Sanguity")
        self.assertEqual(got["x-casaos.category"], "Productivity")
        self.assertEqual(got["x-casaos.support"], "https://github.com/sanguity/sanguity/issues")
        self.assertEqual(got["x-casaos.release_notes.en_US"], "See https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md")
        self.assertEqual(len(got), 19)

    def test_each_service_is_described(self):
        folders, ports = self.store["folders"], self.store["ports"]

        def said(container, text):
            return {"container": container, "description": {"en_US": text}}

        self.assertEqual(self.got["services.setup.x-casaos"], {
            "envs": [said("PUID", "The user the app runs as, who owns its files."), said("PGID", "The group the app runs as.")],
            "volumes": [said(m, folders[m]) for m in ("/run/secrets/sanguity", "/config", "/data", "/backups", "/watch", "/srv/records")]})
        self.assertEqual(self.got["services.web.x-casaos"]["ports"], [said("8080", "The web app.")])
        self.assertEqual(self.got["services.web.x-casaos"]["volumes"], [said("/data/web", folders["/data/web"])])
        self.assertEqual(self.got["services.receiver.x-casaos"]["ports"], [said("8080", ports["receiver"])])
        self.assertEqual([e["container"] for e in self.got["services.receiver.x-casaos"]["envs"]], ["DATA", "SECRET_FILE", "TZ"])
        app = self.got["services.app.x-casaos"]
        self.assertEqual([e["container"] for e in app["envs"]], ["SANGUITY_DEPLOYMENT", "RECEIVER_PORT", "TZ"])
        self.assertNotIn("ports", app, "its 8443 isn't published (commented out)")
        self.assertEqual(len(app["volumes"]), 6)
        self.assertIn(said("/watch/keys", folders["/watch/keys"]), app["volumes"])

    def test_a_variable_without_words_is_named(self):
        tmp = self.tree()
        self.edit(tmp, CASAOS, lambda t: self.s.yaml_put(t, ["services", "app", "environment", "NEW_VAR"], "1"))
        got = [p for p in self.s.check(tmp) if "services.app.x-casaos" in p]
        self.assertEqual(len(got), 1, got)
        self.assertIn("has no words in store.yaml (add variables: NEW_VAR)", got[0])


if __name__ == "__main__":
    unittest.main()
