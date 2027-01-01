"""(#1757) deploy/stores.py: the words, links and pictures every app store shows come from one file, deploy/store.yaml.
store.yaml's own rules (every key there, plain one-line text, the placeholders, pictures that exist); setting a value
in a YAML file or Unraid's XML in place, every other byte kept; what each store's files must say; and the stores'
files for a release (bundle), with a made-up digest.

Needs PyYAML, as deploy/stores.py does: check.yml's templates job runs this on the system Python with Ubuntu's.

  python3 tests/test_deploy_stores.py
"""
import ast, collections, copy, importlib.util, os, re, shutil, struct, subprocess, sys, tarfile, tempfile, unittest, zlib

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
        """A copy of what stores.py reads and writes (deploy/, README.md and LICENSE; docs/, only read, linked), removed after."""
        d = tempfile.mkdtemp(prefix="sanguity-stores-")
        self.addCleanup(shutil.rmtree, d)
        shutil.copytree(os.path.join(ROOT, "deploy"), os.path.join(d, "deploy"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(os.path.join(ROOT, "README.md"), d)
        shutil.copy(os.path.join(ROOT, "LICENSE"), d)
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
        self.assertEqual(len(store["screenshots"]), 5)   # owner OK 2026-12-19 (#1757 slice 2 Q2): 4 -> 5, Documents added
        # (#1757 review I1) TZ is taken in once, then set on the page: the words say so wherever the stores show them
        self.assertTrue(store["variables"]["TZ"].endswith("; after that it's set on Settings, Install, General, Phone receiver."))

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
            (put(["stores", "unraid", "media"], "https://media.example.test/"), "stores.unraid.media is TrueNAS's own"),
            (put(["stores", "casaos", "optional_ports"], "x"), "stores.casaos.optional_ports is Unraid's own"),
            (put(["stores", "truenas", "media"], "http://media.sys.truenas.net/apps/sanguity/"), "https"),
            (put(["stores", "truenas", "media"], "https://media.sys.truenas.net/apps/sanguity"), "ends with /"),
            (put(["stores", "casaos", "icon"], "docs/stores/nope.svg"), "stores.casaos.icon: docs/stores/nope.svg isn't there"),
            (put(["stores", "unraid", "icon"], "../icon.png"), "stores.unraid.icon: ../icon.png isn't a path in this repository"),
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

    def test_a_tag_with_a_space_before_its_end(self):
        """(review M3) <Overview > is the same element to an XML reader: it's set, and written as <Overview>."""
        t = "<C>\n  <Overview >old</Overview >\n  <Icon>i</Icon>\n  <Screenshot >s</Screenshot>\n</C>\n"
        got = self.s.xml_put(t, ("xml-text", "Overview"), "new")
        self.assertEqual(got, t.replace("<Overview >old</Overview >", "<Overview>new</Overview>"))
        got = self.s.xml_put(t, ("xml-list", "Screenshot", "Icon"), ["u"])
        self.assertEqual(got, t.replace("<Screenshot >s</Screenshot>", "<Screenshot>u</Screenshot>"))

    def test_app_yaml_in_the_catalogs_own_form(self):
        """(#1758) app.yaml and item.yaml as TrueNAS's generate_metadata.py writes them (common.py's write_yaml: the
        file's own key order, lines folded at 80), so its check finds nothing to change."""
        got = self.s.put("name: sanguity\ndescription: old\nrisks: []\n", ("dump", "description"), TAGLINE)
        self.assertEqual(got, "name: sanguity\ndescription: Your medical records, insurance claims and wearable data on one "
                              "private\n  timeline, on your own server\nrisks: []\n")
        self.assertEqual(got, yaml.dump(yaml.safe_load(got), default_flow_style=False, sort_keys=False))

    def test_a_jinja_calls_words(self):
        """(#1758) The words of a template's one {% do tpl.notes.add_info("...") %}: a " or \\ in them escaped, every other
        byte kept, so no words end the string early; none is refused, and two are named."""
        where = ("jinja-call", "tpl.notes.add_info")
        t = '{% set x = 1 %}\n{% do tpl.notes.add_info("old") %}\n{{ x }}\n'
        got = self.s.put(t, where, 'Say "hi" \\ there')
        self.assertEqual(got, '{% set x = 1 %}\n{% do tpl.notes.add_info("Say \\"hi\\" \\\\ there") %}\n{{ x }}\n')
        self.assertEqual(self.s.get(got, where), 'Say "hi" \\ there')
        sneaky = 'x") %}{{ 7 * 7 }}{% do tpl.notes.add_info("y\\'
        got = self.s.put(t, where, sneaky)
        self.assertEqual(self.s.get(got, where), sneaky)
        self.assertEqual(len(self.s.jinja_calls(got, where[1])), 1, got)
        self.assertEqual(got.count("%}"), t.count("%}") + 1, "the one inside the words, in the string")
        with self.assertRaisesRegex(ValueError, "tpl.notes.add_info"):
            self.s.put("{{ x }}\n", where, "x")
        with self.assertRaisesRegex(ValueError, "one line"):
            self.s.put(t, where, "a\nb")
        twice = t + '{% do tpl.notes.add_info("again") %}\n'
        self.assertEqual(self.s.repeated(twice, where), "tpl.notes.add_info is there 2 times (keep one)")
        self.assertIsNone(self.s.get(twice, where))
        with self.assertRaisesRegex(ValueError, "2 times"):
            self.s.put(twice, where, "x")
        # (#1758 review M2) read as Jinja reads a string literal: its escapes mean what they do there, and one that
        # doesn't read is no words at all
        for literal, words in (("a\\nb", "a\nb"), ("caf\\u00e9", "caf\u00e9"), ('a\\"b', 'a"b'), ("a\\\\b", "a\\b"),
                               ("a\\xZZ", None)):
            with self.subTest(literal=literal):
                self.assertEqual(self.s.get('{% do tpl.notes.add_info("' + literal + '") %}\n', where), words)

    def test_what_isnt_there_is_refused(self):
        with self.assertRaisesRegex(ValueError, "nope"):
            self.s.yaml_put("a:\n  b: 1\n", ["nope", "b"], "x")
        with self.assertRaisesRegex(ValueError, "Overview"):
            self.s.xml_put(XML, ("xml-text", "Overview"), "x")
        with self.assertRaisesRegex(ValueError, "/backups"):
            self.s.xml_put(XML, ("xml-attr", "/backups", "Description"), "x")

    def test_a_scalar_set_in_double_quotes(self):
        """(#1757) An image tag set in double quotes, as TrueNAS's catalog writes them, every other byte kept."""
        t = 'images:\n  image:\n    repository: r\n    tag: "1.2.3"   # the release\n  other:\n    tag: 4\n'
        d = "1.2.3@sha256:" + "a" * 64
        self.assertEqual(self.s.yaml_quote(t, ["images", "image", "tag"], d), t.replace('"1.2.3"', f'"{d}"'))
        self.assertEqual(self.s.yaml_quote(t, ["images", "other", "tag"], "5"), t.replace("tag: 4", 'tag: "5"'))
        with self.assertRaisesRegex(ValueError, "images.image.nope isn't there"):
            self.s.yaml_quote(t, ["images", "image", "nope"], "x")
        with self.assertRaisesRegex(ValueError, "images.image isn't a value on one line"):
            self.s.yaml_quote(t, ["images", "image"], "x")
        with self.assertRaisesRegex(ValueError, "can't go in double quotes"):
            self.s.yaml_quote(t, ["images", "image", "tag"], 'a"b')
        for bad in ("a\rb", "a\u2028b", "a\\b", "caf\u00e9"):
            with self.assertRaisesRegex(ValueError, "can't go in double quotes"):
                self.s.yaml_quote(t, ["images", "image", "tag"], bad)


FILES = "https://raw.githubusercontent.com/sanguity/sanguity/main/"
# owner OK 2026-12-19 (#1757 slice 2 Q2, Q3): the README's four screenshots -> the stores' five in docs/stores/
SHOTS = [FILES + f"docs/stores/screenshot-{n}-1280x800.png" for n in range(1, 6)]
ICON = "docs/stores/icon-512.png"   # (#1757 slice 2) store.yaml's icon: TrueNAS's and Unraid's; CasaOS's is icon.svg
TAGLINE = "Your medical records, insurance claims and wearable data on one private timeline, on your own server"
CATALOG_PAGE = "https://apps.truenas.com/catalog/sanguity_community/"
MEDIA = "https://media.sys.truenas.net/apps/sanguity/"   # (#1758) TrueNAS's picture host, stores.truenas.media
TRUENAS_ICON = MEDIA + "icons/icon.png"
TRUENAS_SHOTS = [MEDIA + f"screenshots/screenshot{n}.png" for n in range(1, 6)]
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

[Documentation](https://github.com/sanguity/sanguity#readme)
"""
# owner OK 2026-12-18 (#1758 Q3): TRUENAS_README was the same with the first steps last; they're the app's notes now,
# and the README ends with a link to the docs (CONTRIBUTIONS.md: brief, a link to the documentation)
FIRST_STEPS_TRUENAS = ("After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the "
                       "logs of the app container (Apps, Sanguity, Workloads), and in setup-code.txt in the Sanguity Data Storage. "
                       "Keep a copy of the Sanguity Encryption Key Storage somewhere other than the data and its backups: without "
                       "it, the records can't be read.")


class TrueNAS(Base):
    def setUp(self):
        super().setUp()
        self.store = self.s.load(ROOT)
        self.fs = self.s.fields(self.store, ROOT)

    def of(self, name):
        return {f.name: f.value for f in self.fs if f.file == TRUENAS + name}

    def test_app_and_item_yaml(self):
        keywords = ["health", "medical records", "lab results", "wearables"]
        # owner OK 2026-12-18 (#1758 Q2, Q4): categories productivity -> health; sources gains the catalog page, as
        # generate_metadata.py adds it; the icon and screenshots move from this repository's raw links to TrueNAS's media
        # host (generate_metadata.py refuses any other)
        self.assertEqual(self.of("app.yaml"), {
            "title": "Sanguity", "description": TAGLINE, "keywords": keywords, "categories": ["health"],
            "home": "https://github.com/sanguity/sanguity", "sources": [CATALOG_PAGE, "https://github.com/sanguity/sanguity"],
            "changelog_url": "https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md", "icon": TRUENAS_ICON,
            "screenshots": TRUENAS_SHOTS})
        self.assertEqual(self.of("item.yaml"), {"categories": ["health"], "icon_url": TRUENAS_ICON, "screenshots": TRUENAS_SHOTS,
                                                "tags": keywords})

    def test_without_media_the_pictures_are_the_repositorys(self):
        """(#1758) stores.truenas.media is TrueNAS's picture host; without it the links are the repository's; with it,
        each picture keeps its extension and the screenshots their order."""
        store = copy.deepcopy(self.store)
        del store["stores"]["truenas"]["media"]
        got = {f.name: f.value for f in self.s.fields(store, ROOT) if f.file == TRUENAS + "app.yaml"}
        self.assertEqual((got["icon"], got["screenshots"]), (FILES + ICON, SHOTS))
        store["stores"]["truenas"]["media"] = "https://media.example.test/apps/x/"
        store["icon"], store["screenshots"] = "docs/a.svg", ["docs/b.webp", "docs/c.png"]
        got = {f.name: f.value for f in self.s.fields(store, ROOT) if f.file == TRUENAS + "app.yaml"}
        self.assertEqual((got["icon"], got["screenshots"]),
                         ("https://media.example.test/apps/x/icons/icon.svg",
                          ["https://media.example.test/apps/x/screenshots/screenshot1.webp",
                           "https://media.example.test/apps/x/screenshots/screenshot2.png"]))

    def test_questions_descriptions_and_their_mounts(self):
        got = self.of("questions.yaml")
        self.assertEqual(set(got), {"TZ's description", "network.web_port's description", "network.receiver_port's description",
                                    "network.https_port's description", "network.sharing_port's description",
                                    "storage.data's description", "storage.key's description",
                                    "storage.backups's description", "storage.watch's description",
                                    "storage.records's description", "storage.config's description"})
        self.assertEqual(got["TZ's description"], self.store["variables"]["TZ"])
        self.assertEqual(got["network.https_port's description"], self.store["ports"]["https"])
        self.assertEqual(got["network.sharing_port's description"], self.store["ports"]["sharing"])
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

    def test_setup_and_the_app_share_the_larger_tmp_and_the_others_keep_the_small_one(self):
        with open(os.path.join(ROOT, TRUENAS, "templates", "docker-compose.yaml"), encoding="utf-8") as f:
            template = f.read()
        self.assertIn('setup.add_storage("/tmp", app_tmp)', template)
        self.assertIn('app.add_storage("/tmp", app_tmp)', template)
        for name in ("web", "receiver"):
            self.assertIn(f'{name}.add_storage("/tmp", tmp)', template)

    def test_the_readme(self):
        got = self.s.truenas_readme(self.store)
        self.assertEqual(got, TRUENAS_README)
        self.assertEqual(self.of("README.md"), {"the whole file": TRUENAS_README})
        for line in got.splitlines():
            self.assertLessEqual(len(line), 116, line)
            self.assertFalse(line.endswith("-"), line)

    def test_the_setup_note(self):
        """(#1758) The first steps are the app's notes on TrueNAS (tpl.notes.add_info), not its README."""
        self.assertEqual(self.of("templates/docker-compose.yaml"), {"tpl.notes.add_info": FIRST_STEPS_TRUENAS})
        self.assertNotIn("setup code", TRUENAS_README)
        with open(os.path.join(ROOT, TRUENAS, "templates", "docker-compose.yaml"), encoding="utf-8") as f:
            self.assertIn('{% do tpl.notes.add_info("' + FIRST_STEPS_TRUENAS + '") %}\n', f.read())

    def test_what_generate_metadata_writes(self):
        """(#1758) app.yaml and item.yaml are as TrueNAS's generate_metadata.py writes them (check.yml's templates job runs
        their check_metadata.py on a copy): its form (write_yaml: the file's own key order, folded at 80), and its own
        fields for this app: a context for each long-running container (setup and permissions restart on failure
        only), no risk, no capability, the library's hash, TrueNAS as maintainer."""
        for name in ("app.yaml", "item.yaml"):
            with open(os.path.join(ROOT, TRUENAS, name), encoding="utf-8") as f:
                text = f.read()
            self.assertEqual(text, yaml.dump(yaml.safe_load(text), default_flow_style=False, sort_keys=False), name)
        app = yaml.safe_load(read(ROOT, TRUENAS + "app.yaml"))
        self.assertEqual(app["run_as_context"], [
            {"description": f"Container [{c}] can run as any non-root user and group.", "gid": 568,
             "group_name": "Host group is [apps]", "uid": 568, "user_name": "Host user is [apps]"} for c in ("app", "receiver", "web")])
        self.assertEqual((app["risks"], app["capabilities"], app["host_mounts"]), ([], [], []))
        self.assertEqual(list(app).index("risks"), list(app).index("name") + 1, "where a sorted file has it")
        self.assertEqual(app["maintainers"], [{"email": "dev@truenas.com", "name": "truenas", "url": "https://www.truenas.com/"}])
        self.assertEqual((app["app_version"], app["version"], app["train"], app["name"]),
                         (self.s.yaml_get(yaml.safe_load(read(ROOT, TRUENAS + "ix_values.yaml")), ["images", "image", "tag"]),
                          "1.0.0", "community", "sanguity"))

    def test_the_repos_truenas_files_say_it(self):
        self.assertEqual([p for p in self.s.check(ROOT) if "deploy/truenas/" in p], [])


UNRAID = "deploy/unraid/sanguity.xml"
UNRAID_SUPPORT = "https://github.com/sanguity/sanguity/issues"   # store.yaml's stores.unraid.support, once the owner opened a thread (#1759)
FIRST_STEPS_UNRAID = ("After installing, open Sanguity and enter the one-time setup code to create the first account. It's in the "
                      "container's log (Docker, Sanguity's icon, Logs), and in setup-code.txt in the Data folder. Keep a copy of "
                      "the Encryption key folder somewhere other than the data and its backups: without it, the records can't be read.")
OPTIONAL_PORTS_UNRAID = (
    " Two optional ports aren't published: built-in HTTPS and the sharing port. To publish one, turn it on in Sanguity first "
    "(Settings, Install, General; give the sharing port the number 8444 there). Then edit the container in Unraid, choose Add "
    "another Path, Port, Variable, Label or Device, and set Config Type to Port, Container Port to 8443 for built-in HTTPS or "
    "8444 for the sharing port, and Host Port to a free port of the server. To stop publishing it, remove that port again: "
    "left there with no number, it's published on a port Docker picks.")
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
            "Name": "Sanguity", "Overview": OVERVIEW, "Requires": FIRST_STEPS_UNRAID + OPTIONAL_PORTS_UNRAID, "Category": "Productivity: Tools:",
            "Icon": FILES + ICON, "Screenshot": SHOTS,
            "Support": UNRAID_SUPPORT, "Project": "https://github.com/sanguity/sanguity",
            "Changes": "[b]See the changelog:[/b] https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md"})

    def test_every_config_has_words_but_the_legacy_ones(self):
        configs = {f.where[1]: f for f in self.fs if f.where[0] == "xml-attr"}
        self.assertEqual(set(configs), {"8080", "8081", "RECEIVER_PORT", "/data", "/run/secrets/sanguity", "/backups",
                                        "/watch", "/srv/records", "/config", "TZ", "PUID", "PGID", "SANGUITY_DEPLOYMENT"})
        self.assertEqual(configs["PUID"].name, "Config PUID's Description")
        self.assertEqual((configs["PUID"].value, configs["PUID"].source),
                         ("The user the app runs as, who owns its files (99 = nobody).", "stores.unraid.descriptions.PUID"))
        self.assertEqual(configs["TZ"].source, "variables.TZ")
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        self.assertEqual(self.s.UNRAID_OWN_WORDS, check.LEGACY)

    def test_a_second_copy_of_an_element_or_config_is_named(self):
        """(review M2) Unraid reads an element's first copy and CA's reading makes a list of them: a generated element,
        or a Config, that's there twice is named, and writing doesn't choose between the copies."""
        for change, said in (
                (lambda t: t.replace("</Overview>\n", "</Overview>\n  <Overview>Hand-written second overview</Overview>\n", 1),
                 "deploy/unraid/sanguity.xml: Overview is there 2 times (keep one)"),
                (lambda t: t.replace("<Support>", "<Support>https://example.org/support</Support>\n  <Support>", 1),
                 "deploy/unraid/sanguity.xml: Support is there 2 times (keep one)"),
                (lambda t: re.sub(r'(\n  <Config Name="Time zone"[^\n]*)', r"\1\1", t, count=1),
                 "deploy/unraid/sanguity.xml: Config TZ is there 2 times (keep one)")):
            with self.subTest(said):
                tmp = self.tree()
                self.edit(tmp, UNRAID, change)
                before = read(tmp, UNRAID)
                self.assertNotEqual(before, read(ROOT, UNRAID))
                got = self.s.check(tmp)
                self.assertEqual(got, [said])
                self.assertEqual(self.s.write(tmp), ([], got))
                self.assertEqual(read(tmp, UNRAID), before)

    def test_a_config_without_words_is_named(self):
        tmp = self.tree()
        self.edit(tmp, UNRAID, lambda t: t.replace("</Container>", '  <Config Name="N" Target="NEW_VAR" Default="" Mode="" '
                  'Description="" Type="Variable" Display="always" Required="false" Mask="false"></Config>\n</Container>'))
        self.assertIn("deploy/unraid/sanguity.xml: Config NEW_VAR's Description has no words in store.yaml (add variables: NEW_VAR)",
                      self.s.check(tmp))


class UnraidRun(Base):
    """(#1757) stores.py unraid-run: the docker command Unraid makes of the template (its webgui's xmlToCommand), which
    check.yml's release-image job and deploy-test.yml run."""
    def run_of(self, change=lambda t: t, **kw):
        path = os.path.join(tempfile.mkdtemp(prefix="sanguity-unraid-run-"), "sanguity.xml")
        self.addCleanup(shutil.rmtree, os.path.dirname(path))
        text = change(read(ROOT, UNRAID))
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return self.s.unraid_run(path, **kw)

    @staticmethod
    def after(args, flag):
        return [b for a, b in zip(args, args[1:]) if a == flag]

    def test_the_templates_own(self):
        args = self.run_of()
        self.assertEqual(args[:4], ["run", "-d", "--name=Sanguity", "--net=bridge"])
        self.assertEqual(self.after(args, "-p"), ["8730:8080/tcp", "8731:8081/tcp"], "built-in HTTPS and the sharing port aren't published (#2019)")
        at = "/mnt/user/appdata/sanguity"
        self.assertEqual(self.after(args, "-v"), [f"{at}/data:/data:rw", f"{at}-key:/run/secrets/sanguity:rw", f"{at}/backups:/backups:rw",
                                                  f"{at}/watch:/watch:rw", f"{at}/records:/srv/records:ro", f"{at}/config:/config:ro"])
        self.assertEqual(self.after(args, "-e"), ["HOST_OS=Unraid", "HOST_CONTAINERNAME=Sanguity", "RECEIVER_PORT=8731", "TZ=UTC", "PUID=99",
                                                  "PGID=100", "PUBLIC_ORIGINS=", "COOKIE_SECURE=", "SANGUITY_DEPLOYMENT=unraid"])
        self.assertEqual(self.after(args, "--cap-add"), ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL"])
        self.assertEqual(args[-2:], ["--", "ghcr.io/sanguity/sanguity:latest"])

    def test_a_field_filled_in_and_an_empty_folder(self):
        args = self.run_of(image="x:ci", name="aio", values={"8080": "8740", "/data": "/d/data", "/config": "", "TZ": "Europe/London"})
        self.assertIn("--name=aio", args)
        self.assertEqual(self.after(args, "-p")[0], "8740:8080/tcp")
        self.assertEqual(self.after(args, "-v")[0], "/d/data:/data:rw")
        self.assertFalse([v for v in self.after(args, "-v") if "/config" in v], "a folder left empty isn't mounted")
        self.assertIn("TZ=Europe/London", args)
        self.assertEqual(args[-1], "x:ci")

    def test_a_port_left_empty_is_still_passed(self):
        """(#2019) As Unraid does, and Docker then picks the server's port: why the template has no empty one."""
        args = self.run_of(lambda t: t.replace("</Container>", '  <Config Name="P" Target="8443" Default="" Mode="tcp" Type="Port"></Config>\n</Container>'))
        self.assertEqual(self.after(args, "-p")[2:], [":8443/tcp"])

    def test_what_it_refuses(self):
        for change, kw, said in ((lambda t: t, {"values": {"/nope": "x"}}, "no Config has the Target /nope"),
                                 (lambda t: t.replace("<ExtraParams>", "<ExtraParams>--label 'a b' "), {}, "more than plain words"),
                                 (lambda t: t.replace('Type="Path"', 'Type="Device"', 1), {}, "is a Device")):
            with self.subTest(said):
                with self.assertRaisesRegex(ValueError, said):
                    self.run_of(change, **kw)

    def test_the_command_line(self):
        got = subprocess.run([sys.executable, "-I", STORES, "unraid-run", "--name", "aio", "--set", "8080=8740"], capture_output=True, text=True)
        self.assertEqual((got.returncode, got.stderr), (0, ""))
        self.assertEqual(got.stdout.split("\0"), [*self.run_of(name="aio", values={"8080": "8740"}), ""])
        got = subprocess.run([sys.executable, "-I", STORES, "unraid-run", "--set", "/nope=1"], capture_output=True, text=True)
        self.assertEqual((got.returncode, got.stdout, got.stderr), (1, "", "FAIL   no Config has the Target /nope\n"))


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
        self.assertEqual(got["x-casaos.thumbnail"], FILES + "docs/stores/thumbnail-1200x630.png")
        self.assertEqual(got["x-casaos.icon"], FILES + "docs/stores/icon.svg")   # its own, stores.casaos.icon
        self.assertEqual(got["x-casaos.author"], "Sanguity")
        self.assertEqual(got["x-casaos.developer"], "Sanguity")
        self.assertEqual(got["x-casaos.category"], "Productivity")
        self.assertEqual(got["x-casaos.support"], "https://github.com/sanguity/sanguity/issues")
        self.assertEqual(got["x-casaos.release_notes.en_US"], "See https://github.com/sanguity/sanguity/blob/main/CHANGELOG.md")
        self.assertEqual(len(got), 19)

    def test_its_own_icon(self):
        """(#1757 slice 2) stores.<store>.icon: that store's icon, here CasaOS's SVG; the others keep store.yaml's icon."""
        store = copy.deepcopy(self.store)
        store["stores"]["casaos"]["icon"] = "docs/stores/icon.svg"
        got = {(f.file, f.name): f.value for f in self.s.fields(store, ROOT)}
        self.assertEqual(got[(CASAOS, "x-casaos.icon")], FILES + "docs/stores/icon.svg")
        self.assertEqual(got[(UNRAID, "Icon")], FILES + store["icon"])
        self.assertEqual(got[(TRUENAS + "app.yaml", "icon")], TRUENAS_ICON)
        self.assertEqual(self.s.casaos_pictures(store)[0], (["x-casaos", "icon"], "docs/stores/icon.svg", "icon.svg"))
        self.assertIn("<Icon>" + FILES + store["icon"] + "</Icon>", self.s.unraid_profile(store))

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

    def test_a_port_or_variable_given_twice_is_described_once(self):
        """(review M1) A container port published twice (IPv4 and IPv6, or tcp and udp) and a variable a list names
        twice are each described once, in their first place, as deploy/check.py counts them."""
        self.assertEqual(self.s._container_ports({"ports": ["0.0.0.0:8730:8080", "[::]:8730:8080", "8731:8081/udp",
                                                            {"target": 8080, "published": 8730}, "8731:8081/tcp"]}), ["8080", "8081"])
        self.assertEqual(self.s._env_names({"environment": ["TZ=UTC", "A", "TZ=Europe/London"]}), ["TZ", "A"])
        tmp = self.tree()
        self.edit(tmp, CASAOS, lambda t: self.s.yaml_put(t, ["services", "web", "ports"], ["8730:8080", "[::]:8730:8080"]))
        self.assertEqual(self.s.write(tmp), ([], []), "the block already describes 8080, once")
        with open(os.path.join(tmp, *CASAOS.split("/")), encoding="utf-8") as f:
            web = yaml.safe_load(f)["services"]["web"]
        self.assertEqual(len(web["ports"]), 2)
        self.assertEqual(web["x-casaos"]["ports"], [{"container": "8080", "description": {"en_US": "The web app."}}])
        spec = importlib.util.spec_from_file_location("deploy_check", CHECK)
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        del check.failed[:], check.passed[:]
        check.casaos_described("web", web)
        self.assertEqual(check.failed, [])

    def test_each_volume_form_gives_its_folder(self):
        for volume, folder in (("data:/data", "/data"), ("/srv/sanguity/config:/config:rw", "/config"),
                               ("./watch:/watch:ro", "/watch"), ("${VAR:-/default}:/data:ro", "/data"),
                               ("${VAR}/sub:/data/web", "/data/web"), ("$HOME/records:/srv/records", "/srv/records"),
                               ({"type": "bind", "source": "/a", "target": "/backups"}, "/backups"),
                               # what isn't source:target[:ro|rw] stays as it is written
                               ("/data/web", "/data/web"), ("data:/data:z", "data:/data:z"), ("${OPEN:/data", "${OPEN:/data"),
                               (":/data", ":/data"), ("data:", "data:"), ("a$:/data", "a$:/data")):
            with self.subTest(volume=volume):
                self.assertEqual(self.s._targets({"volumes": [volume]}), [folder])

    def test_a_long_odd_volume_is_answered_at_once(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import stores; v = '$ab' * 5000; "
                "assert stores._targets({'volumes': [v]}) == [v]")
        subprocess.run([sys.executable, "-B", "-c", code, os.path.dirname(STORES)], check=True, timeout=30)

    def test_a_variable_without_words_is_named(self):
        tmp = self.tree()
        self.edit(tmp, CASAOS, lambda t: self.s.yaml_put(t, ["services", "app", "environment", "NEW_VAR"], "1"))
        got = [p for p in self.s.check(tmp) if "services.app.x-casaos" in p]
        self.assertEqual(len(got), 1, got)
        self.assertIn("has no words in store.yaml (add variables: NEW_VAR)", got[0])


def read(root, file):
    with open(os.path.join(root, *file.split("/")), encoding="utf-8", newline="") as f:
        return f.read()


CDN = "https://cdn.jsdelivr.net/gh/IceWhaleTech/CasaOS-AppStore@main/Apps/Sanguity/"   # the AppStore's Apps/Sanguity/
FAKE = "sha256:" + "0123456789abcdef" * 4   # a made-up digest: no image has it
PROFILE = ('<?xml version="1.0"?>\n<CommunityApplications>\n'
           "  <Profile>The Unraid template for Sanguity. " + TAGLINE + ". Support: " + UNRAID_SUPPORT + "</Profile>\n"
           "  <Icon>" + FILES + ICON + "</Icon>\n"
           "  <WebPage>https://github.com/sanguity/sanguity</WebPage>\n"
           + (f"  <Forum>{UNRAID_SUPPORT}</Forum>\n" if UNRAID_SUPPORT.startswith("https://forums.unraid.net/") else "") + "</CommunityApplications>\n")


def files_under(top):
    """Every file under top, as paths from it with /, sorted."""
    return sorted(os.path.relpath(os.path.join(d, f), top).replace(os.sep, "/") for d, _, fs in os.walk(top) for f in fs)


def read_bytes(*path):
    with open(os.path.join(*path), "rb") as f:
        return f.read()


def without_service_blocks(text):
    """The CasaOS file without its services' own x-casaos blocks (from "    x-casaos:" to its last line indented more)."""
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if line == "    x-casaos:\n":
            inside = True
            continue
        if inside and re.match(r" {5,}\S", line):
            continue
        inside = False
        out.append(line)
    return "".join(out)


class Whole(Base):
    """The repo's own files say what store.yaml says; a hand edit to any field fails, naming its file and field;
    writing puts every file back byte for byte, and a second write changes nothing."""

    def test_the_repos_own_pass_and_writing_changes_nothing(self):
        self.assertEqual(self.s.check(ROOT), [])
        self.assertEqual(self.s.write(self.tree()), ([], []))

    def test_a_hand_edit_to_each_field_fails_naming_it(self):
        tmp = self.tree()
        fs = self.s.fields(self.s.load(tmp), tmp)
        # owner OK 2026-12-18 (#1758 Q3, Q4): 66 -> 67, the TrueNAS template's note (tpl.notes.add_info) is one more field
        # (#1339): 67 -> 69, sharing_port in TrueNAS questions.yaml and port 8444 in Unraid sanguity.xml
        # (#2019): 69 -> 67, Unraid's 24 -> 22: its template has no field for ports 8443 and 8444
        self.assertEqual(len(fs), 67)
        self.assertEqual(collections.Counter(f.file for f in fs), {
            TRUENAS + "app.yaml": 9, TRUENAS + "item.yaml": 4, TRUENAS + "README.md": 1, TRUENAS + "questions.yaml": 11,
            TRUENAS + "templates/docker-compose.yaml": 1, UNRAID: 22, CASAOS: 19})
        self.assertEqual(len({(f.file, f.name) for f in fs}), 67, "each field's name is its own")
        for f in fs:
            with self.subTest(file=f.file, field=f.name):
                old = read(tmp, f.file)
                self.edit(tmp, f.file, lambda t: self.s.put(t, f.where, ["x"] if isinstance(f.value, list) else "x"))
                self.assertNotEqual(read(tmp, f.file), old)
                got = self.s.check(tmp)
                self.edit(tmp, f.file, lambda t: old)
                self.assertEqual(len(got), 1, got)
                self.assertTrue(got[0].startswith(f"{f.file}: {f.name} isn't store.yaml's "), got[0])
        self.assertEqual(self.s.check(tmp), [])

    def test_writing_puts_every_file_back_byte_for_byte(self):
        tmp = self.tree()
        for f in self.s.fields(self.s.load(tmp), tmp):
            self.edit(tmp, f.file, lambda t: self.s.put(t, f.where, ["x"] if isinstance(f.value, list) else "x"))
        self.assertEqual(len(self.s.check(tmp)), 67)   # owner OK 2026-12-18 (#1758 Q4): 67; (#1339): +2 sharing port fields; (#2019): -2, Unraid's ports
        changed, left = self.s.write(tmp)
        self.assertEqual((sorted(changed), left), (sorted(self.s.FILES), []))
        for file in self.s.FILES:
            self.assertEqual(read(tmp, file), read(ROOT, file), file)
        self.assertEqual(self.s.write(tmp), ([], []), "a second write changes nothing")

    def test_a_service_without_its_block_gets_it_back(self):
        tmp = self.tree()
        self.edit(tmp, CASAOS, without_service_blocks)
        self.assertEqual(read(tmp, CASAOS).count("x-casaos:"), 1, "only the app's own is left")
        got = self.s.check(tmp)
        self.assertEqual(sorted(p.split(" ")[1] for p in got), sorted(f"services.{s}.x-casaos" for s in ("setup", "app", "web", "receiver")))
        self.assertEqual(self.s.write(tmp), ([CASAOS], []))
        self.assertEqual(read(tmp, CASAOS), read(ROOT, CASAOS))

    def test_a_change_to_store_yaml_names_every_file_it_reaches(self):
        tmp = self.tree()
        self.edit(tmp, "deploy/store.yaml", lambda t: self.s.yaml_put(t, ["tagline"], "Another line (fictional)"))
        got = self.s.check(tmp)
        self.assertEqual(len(got), 5, got)
        named = ("deploy/truenas/sanguity/app.yaml: description ", "deploy/truenas/sanguity/README.md: ",
                 "deploy/unraid/sanguity.xml: Overview ", "deploy/casaos/Sanguity/docker-compose.yml: x-casaos.tagline.en_US ",
                 "README.md: its first bold line ")
        self.assertEqual(sorted(next((n for n in named if p.startswith(n)), p) for p in got), sorted(named))

    def test_readme_opens_with_the_tagline(self):
        tmp = self.tree()
        self.edit(tmp, "README.md", lambda t: t.replace("**" + TAGLINE + ".**", "**Something else.**", 1))
        got = self.s.check(tmp)
        self.assertEqual(len(got), 1, got)
        self.assertTrue(got[0].startswith("README.md: "), got)
        readme = read(tmp, "README.md")
        self.assertEqual(self.s.write(tmp), ([], got), "it says so, and writes nothing")
        self.assertEqual(read(tmp, "README.md"), readme)

    def test_a_file_that_doesnt_parse_is_named_and_left_alone(self):
        tmp = self.tree()
        self.edit(tmp, CASAOS, lambda t: t + "services: [\n")
        broken = read(tmp, CASAOS)
        got = self.s.check(tmp)
        self.assertEqual(len(got), 1, got)
        self.assertTrue(got[0].startswith(f"{CASAOS} doesn't parse: "), got)
        self.assertIn("line ", got[0])
        self.assertEqual(self.s.write(tmp), ([], got))
        self.assertEqual(read(tmp, CASAOS), broken)

    def test_a_tag_with_a_space_is_written_back(self):
        """(review M3) A hand edit that leaves a space in a start tag: the file is the same to a reader, and writing puts
        it back in stores.py's own form, rather than saying the element isn't there."""
        tmp = self.tree()
        self.edit(tmp, UNRAID, lambda t: t.replace("<Overview>", "<Overview >").replace("<Screenshot>", "<Screenshot >", 1))
        self.assertEqual(self.s.check(tmp), [])
        self.assertEqual(self.s.write(tmp), ([UNRAID], []))
        self.assertEqual(read(tmp, UNRAID), read(ROOT, UNRAID))

    def test_a_key_given_twice_is_the_files_problem(self):
        """(review M3) A YAML key given twice: a reader keeps the last, a splice would set the first. It's named as the
        file's problem, and the file is left as it is, not blamed on stores.py."""
        for file, change, said in (
                (CASAOS, lambda t: t.replace("  tagline:\n", "  tagline:\n    en_US: Hand-written\n  tagline:\n", 1),
                 f"{CASAOS}: x-casaos.tagline is there 2 times (keep one)"),
                (TRUENAS + "questions.yaml", lambda t: t.replace("    label: Timezone\n", "    label: Timezone\n    label: Zone\n", 1),
                 f"{TRUENAS}questions.yaml: questions[0].label is there 2 times (keep one)"),
                (TRUENAS + "app.yaml", lambda t: t + "title: Hand-written\n", f"{TRUENAS}app.yaml: title is there 2 times (keep one)")):
            with self.subTest(said):
                tmp = self.tree()
                self.edit(tmp, file, change)
                before = read(tmp, file)
                got = self.s.check(tmp)
                self.assertEqual(got, [said])
                self.assertEqual(self.s.write(tmp), ([], got))
                self.assertEqual(read(tmp, file), before)

    def test_it_reaches_nothing_outside(self):
        """Nothing leaves the repo: stores.py imports only these (no network module), and nothing at run time."""
        with open(STORES, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
        # owner OK 2026-12-18 (#1757 Q3): + shutil and tarfile, the store files' copies and their .tar.gz
        self.assertLessEqual(imported, {"argparse", "collections", "os", "re", "shutil", "string", "sys", "tarfile", "textwrap",
                                        "xml.etree.ElementTree", "xml.sax.saxutils", "yaml"})
        self.assertFalse([n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id in ("__import__", "importlib", "eval", "exec")])


class Bundle(Base):
    """(#1757) stores.py bundle, with a made-up digest: the stores' files for a release, ready to copy. Only the TrueNAS
    app's image tag and the CasaOS app's picture links differ from this repository's files; nothing is sent anywhere."""
    def setUp(self):
        super().setUp()
        self.v = yaml.safe_load(read(ROOT, TRUENAS + "app.yaml"))["app_version"]   # the version the templates name
        self.out = os.path.join(tempfile.mkdtemp(prefix="sanguity-bundle-"), "dist")
        self.addCleanup(shutil.rmtree, os.path.dirname(self.out))
        self.written, self.bad = self.s.bundle(self.v, FAKE, self.out, ROOT)
        self.top = os.path.join(self.out, f"store-files-{self.v}")
        self.store = self.s.load(ROOT)

    def test_the_casaos_pictures_names(self):
        """(#1757) The AppStore's names: icon, thumbnail, screenshot-1..., each file's own extension, in store.yaml's order."""
        store = self.s.load(ROOT)
        self.assertEqual(self.s.casaos_pictures(store), [
            (["x-casaos", "icon"], "docs/stores/icon.svg", "icon.svg"),
            (["x-casaos", "thumbnail"], "docs/stores/thumbnail-1200x630.png", "thumbnail.png"),
            *((["x-casaos", "screenshot_link"], f"docs/stores/screenshot-{i}-1280x800.png", f"screenshot-{i}.png") for i in range(1, 6))])
        store["stores"]["casaos"]["icon"], store["screenshots"] = "docs/a.webp", ["docs/b.webp"]
        self.assertEqual([n for _, _, n in self.s.casaos_pictures(store)], ["icon.webp", "thumbnail.png", "screenshot-1.webp"])
        del store["stores"]["casaos"]["icon"]   # without its own, store.yaml's icon
        self.assertEqual(self.s.casaos_pictures(store)[0], (["x-casaos", "icon"], ICON, "icon.png"))

    def test_the_unraid_profile(self):
        """(#1757) CA's ca_profile.xml from store.yaml; a forum thread as the support link is also its <Forum>."""
        store = self.s.load(ROOT)
        self.assertEqual(self.s.unraid_profile(store), PROFILE)
        thread = "https://forums.unraid.net/topic/1-support-sanguity/"   # made up
        store["stores"]["unraid"]["support"] = thread
        got = self.s.unraid_profile(store)
        self.assertIn(f"Support: {thread}</Profile>", got)
        self.assertTrue(got.endswith(f"  <WebPage>https://github.com/sanguity/sanguity</WebPage>\n  <Forum>{thread}</Forum>\n</CommunityApplications>\n"))

    def test_what_it_writes(self):
        self.assertEqual((self.written, self.bad), ([os.path.join(self.out, f"store-files-{self.v}.tar.gz"),
                                                     os.path.join(self.out, "image-digest.txt")], []))
        pictures = ["casaos/Sanguity/" + n for _, _, n in self.s.casaos_pictures(self.store)]
        self.assertEqual(files_under(self.top), sorted([
            "image-digest.txt", "unraid/LICENSE", "unraid/ca_profile.xml", "unraid/templates/sanguity.xml",
            "casaos/Sanguity/docker-compose.yml", *pictures,
            *("truenas/sanguity/" + f for f in files_under(os.path.join(ROOT, "deploy", "truenas", "sanguity")))]))
        self.assertEqual(sorted(os.listdir(self.out)), ["image-digest.txt", f"store-files-{self.v}", f"store-files-{self.v}.tar.gz"])
        line = f"ghcr.io/sanguity/sanguity:{self.v}@{FAKE}\n"
        self.assertEqual((read(self.out, "image-digest.txt"), read(self.top, "image-digest.txt")), (line, line))

    def test_the_truenas_app_is_pinned_by_digest_and_nothing_else_differs(self):
        here = os.path.join(ROOT, "deploy", "truenas", "sanguity")
        old, new = f'    tag: "{self.v}"\n', f'    tag: "{self.v}@{FAKE}"\n'
        self.assertEqual(read(here, "ix_values.yaml").count(old), 1)
        for f in files_under(here):
            want = read(here, f)
            self.assertEqual(read(self.top, "truenas/sanguity/" + f), want.replace(old, new) if f == "ix_values.yaml" else want, f)
        images = yaml.safe_load(read(self.top, "truenas/sanguity/ix_values.yaml"))["images"]
        self.assertEqual(images["image"], {"repository": "ghcr.io/sanguity/sanguity", "tag": f"{self.v}@{FAKE}"})
        for name, image in images.items():   # every image the app runs, pinned as the catalog's apps pin theirs
            self.assertRegex(image["tag"], r"^[^@\s]+@sha256:[0-9a-f]{64}$", name)

    def test_the_casaos_app_links_its_pictures_through_jsdelivr(self):
        pics = self.s.casaos_pictures(self.store)
        for _, path, name in pics:
            self.assertEqual(read_bytes(self.top, "casaos", "Sanguity", name), read_bytes(ROOT, *path.split("/")), name)
        want = read(ROOT, CASAOS)
        for (key, path, name), lead in zip(pics, ["\n  icon: ", "\n  thumbnail: "] + ["\n    - "] * (len(pics) - 2)):
            self.assertEqual(want.count(lead + FILES + path + "\n"), 1, (key, path))
            want = want.replace(lead + FILES + path + "\n", lead + CDN + name + "\n")
        got = read(self.top, "casaos/Sanguity/docker-compose.yml")
        self.assertEqual(got, want)
        x = yaml.safe_load(got)
        self.assertEqual([x["x-casaos"]["icon"], x["x-casaos"]["thumbnail"], *x["x-casaos"]["screenshot_link"]],
                         [CDN + n for _, _, n in pics])
        for name, svc in x["services"].items():   # (Q1) the AppStore's build pins each architecture's digest itself
            self.assertEqual(svc["image"], f"ghcr.io/sanguity/sanguity:{self.v}", name)

    def test_the_unraid_files(self):
        self.assertEqual(read(self.top, "unraid/templates/sanguity.xml"), read(ROOT, UNRAID))
        self.assertIn("<Repository>ghcr.io/sanguity/sanguity:latest</Repository>", read(self.top, "unraid/templates/sanguity.xml"))
        self.assertEqual(read_bytes(self.top, "unraid", "LICENSE"), read_bytes(ROOT, "LICENSE"))
        self.assertTrue(read(self.top, "unraid/LICENSE").lstrip().startswith("GNU AFFERO GENERAL PUBLIC LICENSE"))
        self.assertEqual(read(self.top, "unraid/ca_profile.xml"), PROFILE)

    def test_the_tarball_is_the_folder(self):
        top = f"store-files-{self.v}"
        with tarfile.open(os.path.join(self.out, top + ".tar.gz"), "r:gz") as t:
            members = t.getmembers()
            files = {m.name[len(top) + 1:]: t.extractfile(m).read() for m in members if m.isfile()}
        self.assertTrue(all(m.name == top or m.name.startswith(top + "/") for m in members))
        self.assertTrue(all(m.isfile() or m.isdir() for m in members))
        self.assertEqual({m.mtime for m in members}, {0}, "no clock in the tarball")
        self.assertEqual(sorted(files), files_under(self.top))
        for f, data in files.items():
            self.assertEqual(data, read_bytes(self.top, *f.split("/")), f)
        self.assertEqual({(m.uid, m.gid, m.uname, m.gname) for m in members}, {(0, 0, "root", "root")})
        self.assertEqual(({m.mode for m in members if m.isfile()}, {m.mode for m in members if m.isdir()}), ({0o644}, {0o755}))

    def test_what_is_refused_writes_nothing(self):
        def refused(version, digest, root=ROOT):
            out = os.path.join(tempfile.mkdtemp(prefix="sanguity-bundle-"), "dist")
            self.addCleanup(shutil.rmtree, os.path.dirname(out))
            written, bad = self.s.bundle(version, digest, out, root)
            self.assertEqual(written, [])
            self.assertFalse(os.path.exists(out))
            return bad
        for version, digest, said in (
                (self.v + "-rc.1", FAKE, "isn't a release's version, X.Y.Z (stores take releases only"),
                ("v" + self.v, FAKE, "isn't a release's version"),
                ("\u0660.\u0661.\u0662", FAKE, "isn't a release's version"),   # Arabic-Indic digits
                (self.v, "sha256:" + "A" * 64, "isn't an image digest"),
                (self.v, FAKE[:-1], "isn't an image digest"),
                (self.v, "sha512:" + "0" * 64, "isn't an image digest")):
            with self.subTest(version=version, digest=digest):
                bad = refused(version, digest)
                self.assertEqual(len(bad), 1, bad)
                self.assertIn(said, bad[0])
        bad = refused("9.9.9", FAKE)   # the TrueNAS tag and app_version, CasaOS's version and its four images
        self.assertEqual(len(bad), 7, bad)
        self.assertEqual(bad[0], f"deploy/truenas/sanguity/ix_values.yaml: images.image.tag is {self.v}, not 9.9.9 "
                                 "(the templates name the release first: release.yml's header)")
        tmp = self.tree()
        self.edit(tmp, TRUENAS + "item.yaml", lambda t: self.s.put(t, ("dump", "tags"), ["x"]))
        bad = refused(self.v, FAKE, tmp)
        self.assertEqual(len(bad), 1, bad)
        self.assertTrue(bad[0].startswith("deploy/truenas/sanguity/item.yaml: tags isn't store.yaml's"), bad)
        tmp = self.tree()
        os.remove(os.path.join(tmp, "LICENSE"))
        self.assertEqual(refused(self.v, FAKE, tmp), ["LICENSE isn't there (the Unraid templates' repository needs it)"])
        written, bad = self.s.bundle(self.v, FAKE, self.out, ROOT)   # again, into the folder setUp filled
        self.assertEqual((written, len(bad)), ([], 3), bad)
        self.assertTrue(all(b.endswith(" is there already (remove it, or give another --out)") for b in bad), bad)

    def test_every_platform_a_store_names_is_built(self):
        """The CasaOS app's architectures, and TrueNAS's and Unraid's amd64, are among those release.yml builds the
        image for (its image job pulls and runs each one; the AppStore's build fails on one that's missing)."""
        with open(os.path.join(ROOT, ".github", "workflows", "release.yml"), encoding="utf-8") as f:
            steps = yaml.safe_load(f)["jobs"]["image"]["steps"]
        built = set(next(st for st in steps if st.get("id") == "app")["with"]["platforms"].split(","))
        arch = {"amd64": "linux/amd64", "arm64": "linux/arm64", "arm": "linux/arm/v7"}   # CasaOS's names
        claimed = {arch[a] for a in yaml.safe_load(read(ROOT, CASAOS))["x-casaos"]["architectures"]}
        self.assertEqual(claimed, {"linux/amd64", "linux/arm64", "linux/arm/v7"})
        self.assertLessEqual(claimed | {"linux/amd64"}, built)


def png(path, pixels=False):
    """(width, height, bit depth, colour type) from a PNG's IHDR; with pixels, also its rows, each a bytes of its
    samples, unfiltered (8-bit, not interlaced: what Chromium writes)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} isn't a PNG")
    pos, head, idat = 8, None, b""
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += n + 12
    w, h, depth, colour, _, _, interlace = head
    if not pixels:
        return w, h, depth, colour
    assert depth == 8 and interlace == 0, (depth, interlace)
    bpp = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
    raw, stride, rows, prev = zlib.decompress(idat), w * bpp, [], bytes(w * bpp)
    for y in range(h):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b, c = prev[x], prev[x - bpp] if x >= bpp else 0
            if kind == 1:
                line[x] = (line[x] + a) & 255
            elif kind == 2:
                line[x] = (line[x] + b) & 255
            elif kind == 3:
                line[x] = (line[x] + (a + b) // 2) & 255
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(line))
        prev = line
    return w, h, depth, colour, rows


class Assets(Base):
    """(#1757 slice 2) The stores' pictures in docs/stores/, which tools/make_store_assets.py draws: each at its size,
    the icons the mark on a transparent square with a 10% margin, and the ones store.yaml names linked by every store."""
    PICS = os.path.join(ROOT, "docs", "stores")
    N = 5   # make_store_assets.py's SHOTS: Overview, Documents, Labs, Timeline, Costs

    def setUp(self):
        super().setUp()
        self.store = self.s.load(ROOT)

    def test_the_files_and_their_sizes(self):
        want = {"icon.svg": None, "icon-1024.png": (1024, 1024), "icon-512.png": (512, 512), "icon-256.png": (256, 256),
                "thumbnail-1200x630.png": (1200, 630),
                **{f"screenshot-{i}-1280x800.png": (1280, 800) for i in range(1, self.N + 1)},
                **{f"gallery-{i}-2160x1350.png": (2160, 1350) for i in range(1, self.N + 1)}}
        self.assertEqual(sorted(os.listdir(self.PICS)), sorted(want), "only what make_store_assets.py draws")
        for name, size in want.items():
            if size:
                with self.subTest(name):
                    self.assertEqual(png(os.path.join(self.PICS, name))[:3], (*size, 8))

    def test_the_icons_are_the_mark_on_a_transparent_square(self):
        for size in (1024, 512, 256):
            self.assertEqual(png(os.path.join(self.PICS, f"icon-{size}.png"))[3], 6, f"icon-{size}.png has an alpha channel")
        w, h, _, _, rows = png(os.path.join(self.PICS, "icon-256.png"), pixels=True)
        edge = 25   # 10% of 256, rounded down: nothing of the mark there
        alpha = lambda x, y: rows[y][x * 4 + 3]
        seen = [(x, y) for y in range(h) for x in range(w) if (x < edge or y < edge or x >= w - edge or y >= h - edge) and alpha(x, y)]
        self.assertEqual(seen[:3], [], f"the margin is transparent: {len(seen)} pixels of it aren't")
        r, g, b, a = rows[128][128 * 4:128 * 4 + 4]   # the mark's (32, 32): inside the drop, off its line
        self.assertEqual(a, 255)
        for got, want in zip((r, g, b), (0x8a, 0x24, 0x38)):
            self.assertLessEqual(abs(got - want), 3, (r, g, b))

    def test_the_svg_icon_is_the_mark_with_its_margin(self):
        mark = read(ROOT, "docs/logo/sanguity-mark.svg")
        self.assertEqual(mark.count('viewBox="0 0 64 64"'), 1)
        self.assertEqual(read(ROOT, "docs/stores/icon.svg"), mark.replace('viewBox="0 0 64 64"', 'viewBox="-8 -8 80 80"'))

    def test_store_yaml_names_them(self):
        self.assertEqual(self.store["icon"], ICON)
        self.assertEqual(self.store["stores"]["casaos"]["icon"], "docs/stores/icon.svg")
        self.assertEqual(self.store["thumbnail"], "docs/stores/thumbnail-1200x630.png")
        self.assertEqual(self.store["screenshots"], [f"docs/stores/screenshot-{i}-1280x800.png" for i in range(1, self.N + 1)])

    def test_the_templates_link_them(self):
        xml = read(ROOT, UNRAID)
        links = re.findall(r"<(?:Icon|Screenshot)>([^<]*)</", xml)
        x = yaml.safe_load(read(ROOT, CASAOS))["x-casaos"]
        links += [x["icon"], x["thumbnail"], *x["screenshot_link"]]
        self.assertEqual(len(links), 2 * self.N + 3)
        for link in links:
            self.assertTrue(link.startswith(FILES + "docs/stores/"), link)
            self.assertTrue(os.path.isfile(os.path.join(ROOT, *link[len(FILES):].split("/"))), link)


class CommandLine(Base):
    def run_it(self, tmp, *args):
        p = subprocess.run([sys.executable, "-I", os.path.join(tmp, "deploy", "stores.py"), *args], capture_output=True,
                           text=True, timeout=120)
        return p.returncode, p.stdout.splitlines()

    def test_check_and_write(self):
        tmp = self.tree()
        code, lines = self.run_it(tmp, "--check")
        # owner OK 2026-12-18 (#1758 Q4): 66 -> 67; (#1339): 67 -> 69, sharing port in TrueNAS and Unraid; (#2019): 69 -> 67
        self.assertEqual((code, lines[-1:]), (0, ["67 fields from deploy/store.yaml, 0 not as it says"]), lines)
        item = TRUENAS + "item.yaml"
        self.edit(tmp, item, lambda t: self.s.put(t, ("dump", "tags"), ["x"]))
        code, lines = self.run_it(tmp, "--check")
        self.assertEqual(code, 1, lines)
        self.assertTrue([l for l in lines if l.startswith(f"FAIL   {item}: tags")], lines)
        self.assertEqual(lines[-1], "67 fields from deploy/store.yaml, 1 not as it says")
        code, lines = self.run_it(tmp)
        self.assertEqual(code, 0, lines)
        self.assertIn(f"wrote {item}", lines)
        self.assertEqual(read(tmp, item), read(ROOT, item))
        self.assertEqual(self.run_it(tmp, "--check")[0], 0)

        self.edit(tmp, "deploy/store.yaml", lambda t: self.s.yaml_put(t, ["tagline"], "a <b>"))
        before = {f: (os.stat(os.path.join(tmp, f)).st_mtime_ns, read(tmp, f)) for f in self.s.FILES}
        code, lines = self.run_it(tmp)
        self.assertEqual(code, 1, lines)
        self.assertTrue([l for l in lines if l.startswith("FAIL   deploy/store.yaml: tagline isn't plain text")], lines)
        self.assertFalse([l for l in lines if l.startswith("wrote")], lines)
        self.assertEqual({f: (os.stat(os.path.join(tmp, f)).st_mtime_ns, read(tmp, f)) for f in self.s.FILES}, before)

    def test_bundle(self):
        """(#1757) stores.py bundle, as release.yml's stores job and check.yml's templates job run it."""
        tmp = self.tree()
        v = yaml.safe_load(read(tmp, TRUENAS + "app.yaml"))["app_version"]
        out = os.path.join(tmp, "dist")
        args = ("bundle", "--version", v, "--digest", FAKE, "--out", out)
        self.assertEqual(self.run_it(tmp, *args), (0, [
            f"wrote {out}/store-files-{v}.tar.gz", f"wrote {out}/image-digest.txt",
            f"store files for {v}: the TrueNAS app's image is ghcr.io/sanguity/sanguity:{v}@{FAKE}"]))
        code, lines = self.run_it(tmp, *args)
        self.assertEqual((code, lines[-1]), (1, "no store files written, 3 wrong"))
        self.assertEqual(self.run_it(tmp, "bundle", "--version", v)[0], 2)   # --digest and --out are needed
        self.assertEqual(self.run_it(tmp, "--check")[1][-1], "67 fields from deploy/store.yaml, 0 not as it says")


if __name__ == "__main__":
    unittest.main()
