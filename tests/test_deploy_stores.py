"""(#1757) deploy/stores.py: the words, links and pictures every app store shows come from one file, deploy/store.yaml.
store.yaml's own rules (every key there, plain one-line text, the placeholders, pictures that exist); setting a value
in a YAML file or Unraid's XML in place, every other byte kept; and what each store's files must say.

Needs PyYAML, as deploy/stores.py does: check.yml's templates job runs this on the system Python with Ubuntu's.

  python3 tests/test_deploy_stores.py
"""
import copy, importlib.util, os, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORES = os.path.join(ROOT, "deploy", "stores.py")

try:
    import yaml  # noqa: F401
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


if __name__ == "__main__":
    unittest.main()
