#!/usr/bin/env python3
"""Tests for tools/join.py (#1321): each app page's deferred scripts joined into a few files for the published image:
every script whole and in the page's order, each file named by its contents and kept by the browser, the service
worker's list with them, and anything it doesn't recognise stops it.

  python3 tests/test_join.py    # needs node on the PATH for the whole-www test
"""
import collections, hashlib, json, os, re, shutil, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WWW = os.path.join(ROOT, "www")
sys.path.insert(0, ROOT)
from server.route_policy import SHARING_PAGES   # noqa: E402
from tools import join, slim   # noqa: E402

DEFERRED = re.compile(r'<script src="js/([\w-]+\.js)" defer></script>')
JOINED = re.compile(r"js/joined-([a-z-]+)-(\d)\.([0-9a-f]{12})\.js")
APP = 'const TAB_FILES = {"labs": ["tab"]};'


def small(names, **over):
    """a www/ of one page with these scripts, app.js last"""
    names = [*names, "app"]
    tags = "".join(f'<script src="js/{n}.js" defer></script>\n' for n in names)
    return {"index.html": f'<script src="js/early.js"></script>\n<main></main>\n{tags}</body>\n',
            **{f"js/{n}.js": f'"use strict";\nconst at_{n} = "{n}";\n' for n in (*names, "early", "tab")},
            "js/app.js": f'"use strict";\n{APP}\n',
            "sw.js": 'const SHELL = "sanguity-shell-v9";\nconst FILES = [\n  "", "index.html",\n'
                     + "".join(f'  "js/{n}.js",\n' for n in (*names, "early", "tab")) + "];\n", **over}


NAMES = ["s0", "pwa", *(f"s{i}" for i in range(1, 12))]


class Joined(unittest.TestCase):
    def test_a_pages_scripts_whole_and_in_order(self):
        files = small(NAMES)
        got = join.join(files)
        srcs = re.findall(r'<script src="([^"]+)" defer></script>', got["index.html"])
        self.assertEqual(len(srcs), join.PARTS + 1)
        text = "".join(got[s].split("\n", 1)[1] for s in srcs)
        self.assertEqual(text, "".join(files[f"js/{n}.js"] + ";\n" for n in (*NAMES, "app")), "every script, whole, in the page's order")
        self.assertIn('<script src="js/early.js"></script>\n<main></main>\n', got["index.html"], "the rest of the page is as it was")
        for s in srcs:
            self.assertEqual(JOINED.fullmatch(s)[3], hashlib.sha256(got[s].encode()).hexdigest()[:12], "named by its contents")
            lines = got[s].split("\n")
            for name, n in re.findall(r"([\w-]+\.js) (\d+)", lines[0]):   # the first line says where each starts
                self.assertEqual(lines[int(n) - 1], '"use strict";')
                self.assertEqual(lines[int(n)], files["js/" + name].split("\n")[1])

    def test_other_contents_are_another_address_and_another_kept_copy(self):
        a = join.join(small(NAMES))
        b = join.join(small(NAMES, **{"js/s11.js": '"use strict";\nconst at_s11 = "changed";\n'}))
        self.assertEqual(a, join.join(small(NAMES)))
        name = lambda got: {p for p in got if p.startswith("js/")}   # noqa: E731
        self.assertEqual(len(name(a) - name(b)), 1, "only the file that changed is fetched again")
        shell = lambda got: re.search(r'SHELL = "(.*)"', got["sw.js"])[1]   # noqa: E731
        self.assertRegex(shell(a), r"^sanguity-shell-v9-[0-9a-f]{12}$")
        self.assertNotEqual(shell(a), shell(b))

    def test_the_workers_list(self):
        files = small(NAMES, **{"js/s3.js": '"use strict";\nawaitLater("js/s2.js");\n'})
        got = join.join(files)
        listed = re.findall(r'"([^"]*)"', got["sw.js"].split("FILES = [")[1])
        made = sorted(p for p in got if p.startswith("js/"))
        self.assertEqual(listed, ["", "index.html", "js/s2.js", "js/early.js", "js/tab.js", *made],
                         "what's asked for by name stays: a page's own tag, a script's, a tab's")

    def test_it_stops_on_what_it_doesnt_recognise(self):
        files = small(NAMES)
        tag = '<script src="js/s4.js" defer></script>\n'
        for why, over in {
            'starts with "use strict"': {"js/s4.js": "const a = 1;\n"},
            "aren't one run": {"index.html": files["index.html"].replace(tag, tag + "<p></p>\n")},
            "not written": {"index.html": files["index.html"].replace(tag, tag.replace("<script", '<script type="module"'))},
            "not written ": {"index.html": re.sub(r'<script (src="[^"]+") defer>', r"<script defer \1>", files["index.html"])},
            "not written  ": {"index.html": files["index.html"].replace('.js" defer', '.js?v=1" defer')},
            "a script twice": {"index.html": files["index.html"].replace(tag, tag + tag)},
            "isn't there": {"index.html": files["index.html"].replace(tag, tag.replace("s4", "nowhere"))},
            "no TAB_FILES": {"js/app.js": '"use strict";\n'},
            "no FILES or SHELL": {"sw.js": "const FILES = [];\n"},
            "no page has scripts": {"index.html": "<p></p>"},
        }.items():
            with self.subTest(why), self.assertRaises(join.JoinError) as cm:
                join.join({**files, **over})
            self.assertIn(why.strip(), str(cm.exception))


# the published image's sw.js, run with a cache and a server of the test's own: HAD (the shell's kept copies by path),
# SERVER (path: [status, text], none: no connection), ASKED (each fetch: [path, cache mode])
WORKER = r"""
const {AT, HAD, SERVER, DO} = JSON.parse(require("fs").readFileSync(0, "utf8")), ASKED = [], ON = {}, B = "https://s.example.test/";
const rel = u => String(u.url || u).slice(B.length), kept = new Map(Object.entries(HAD));
const one = {match: async k => kept.has(rel(k)) ? new Response(kept.get(rel(k))) : undefined, put: async (k, r) => { kept.set(rel(k), await r.text()); }};
globalThis.caches = {open: async () => one, match: k => one.match(k), keys: async () => [], delete: async () => true};
globalThis.self = {registration: {scope: B}, location: {href: B + "sw.js"}, addEventListener: (t, f) => { ON[t] = f; }, skipWaiting() {}, clients: {claim() {}}};
globalThis.Request = class { constructor(url, o) { this.url = String(url); Object.assign(this, o); } };
globalThis.fetch = async r => { ASKED.push([rel(r), r.cache || ""]); const got = SERVER[rel(r)]; if (!got) throw new TypeError("no connection");
  const a = new Response(got[1], {status: got[0]}); Object.defineProperty(a, "type", {value: "basic"}); a.clone = () => { const c = new Response(got[1], {status: got[0]}); return c; }; return a; };
(0, eval)(require("fs").readFileSync(AT, "utf8"));
(async () => {
  const out = [];
  for (const path of DO) {
    let w; const wait = [];
    if (path === "install") { ON.install({waitUntil: p => wait.push(p)}); await Promise.all(wait); continue; }
    ON.fetch({request: {method: "GET", url: B + path}, respondWith: p => { w = p; }});
    const r = await w; out.push([r.status, await r.text()]); await new Promise(ok => setTimeout(ok, 20));
  }
  console.log(JSON.stringify({out, kept: Object.fromEntries(kept), ASKED}));
})();
"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs on CI and wherever node is installed (same pattern as tests/test_slim.py)
class Worker(unittest.TestCase):
    """what the service worker does with the joined files while the server is updated under it"""
    def run_worker(self, do, had, server):
        got = join.published(WWW)
        with tempfile.TemporaryDirectory(prefix="sanguity-join-sw-") as tmp:
            at = os.path.join(tmp, "sw.js")
            with open(at, "w", encoding="utf-8") as f:
                f.write(got["sw.js"])
            r = subprocess.run(["node", "-e", WORKER], input=json.dumps({"AT": at, "HAD": had, "SERVER": server, "DO": do}), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout), got

    def test_a_kept_pages_scripts_are_served_when_an_updated_server_has_others(self):
        old = "js/joined-index-1.aaaaaaaaaaaa.js"
        ran, _ = self.run_worker([old, "js/app.js"], {old: "kept", "js/app.js": "kept"}, {old: [404, ""], "js/app.js": [200, "new"]})
        self.assertEqual(ran["out"], [[200, "kept"], [200, "new"]], "a joined file's name is its contents; any other script is asked for first")
        self.assertEqual(ran["ASKED"], [["js/app.js", ""]])

    def test_a_page_is_kept_only_with_the_scripts_it_names(self):
        page = join.published(WWW)["index.html"]
        newer = re.sub(r"(js/joined-index-2\.)[0-9a-f]{12}", r"\1bbbbbbbbbbbb", page)
        for path in ("index.html", ""):
            for text, keeps in ((page, True), ("<p>none joined</p>", True), (newer, False)):
                ran, _ = self.run_worker([path], {path: "before"}, {path: [200, text]})
                self.assertEqual(ran["out"], [[200, text]], "the page itself is always the server's")
                self.assertEqual(ran["kept"][path], text if keeps else "before")

    def test_the_install_takes_joined_files_the_browser_has(self):
        ran, got = self.run_worker(["install"], {}, {})
        asked = dict(ran["ASKED"])
        self.assertEqual({p for p in asked if JOINED.fullmatch(p)}, {p for p in got if JOINED.fullmatch(p)})
        self.assertEqual({p: how for p, how in asked.items() if how != ("default" if JOINED.fullmatch(p) else "no-store")}, {})


class Www(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files, cls.got = join.read(WWW), join.published(WWW)
        cls.pages = {p: DEFERRED.findall(s) for p, s in cls.files.items() if p.endswith(".html")}
        cls.joined = {p for p in cls.pages if p in cls.got}

    def test_the_app_pages_are_joined_and_the_share_page_isnt(self):
        self.assertEqual(self.joined, {"index.html", "settings.html", "sources.html", "sharing.html", "guide.html", "household.html", "help.html"})
        for page in self.joined:
            parts = [s for s in re.findall(r'<script src="([^"]+)" defer></script>', self.got[page])]
            self.assertEqual([(JOINED.fullmatch(s)[1], JOINED.fullmatch(s)[2]) for s in parts], [(page[:-5], str(i)) for i in range(1, len(parts) + 1)])
            self.assertIn(len(parts), (4, 5), page)
            names = [n for s in parts for n in re.findall(r"([\w-]+\.js) \d+", self.got[s].split("\n", 1)[0])]
            self.assertEqual(names, self.pages[page], "every script of the page, in its order")
            # a script that can leave the page as it loads ends its file, so nothing runs after it: a page opened signed
            # out (#422) is emptied by pwa.js, which goes to the sign-in page; moved.js goes to an old address's new one
            ends = [re.findall(r"([\w-]+\.js) \d+", self.got[s].split("\n", 1)[0])[-1] for s in parts]
            self.assertEqual({"moved.js", "pwa.js"} & set(names) - set(ends), set(), page)
            self.assertIn("pwa.js", ends, page)
            text = "".join(self.got[s].split("\n", 1)[1] for s in parts)
            self.assertEqual(text, "".join(re.sub(r"(?<!\n)\Z", "\n", self.got["js/" + n]) + ";\n" for n in names), page)
        self.assertNotIn("share.html", self.got)
        self.assertEqual({"js/" + n for n in self.pages["share.html"]} - SHARING_PAGES, set(), "the sharing port's own list of files")

    def test_the_worker_keeps_every_file_the_pages_ask_for(self):
        sw = self.got["sw.js"]
        listed = re.findall(r'"([^"]*)"', re.search(r"^const FILES = \[\n(.*?)^\];$", sw, re.M | re.S)[1])
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual({p for p in self.got if JOINED.fullmatch(p)} - set(listed), set())
        for page in [p for p in self.pages if p in listed]:
            for src in re.findall(r'<script[^>]* src="([^"]+)"', self.got.get(page, self.files[page])):
                self.assertIn(src, listed, page)
        # the scripts loaded later, by name (app.js tabFiles, drop.js script): the only two places a script tag is made
        makes = {p: s.count('el("script"') + s.count("createElement(\"script\"") for p, s in self.files.items() if p.startswith("js/")}
        self.assertEqual({p: n for p, n in makes.items() if n}, {"js/app.js": 1, "js/drop.js": 1},
                         "a new place that loads a script by name: join.py _asked_by_name has to know how it names it")
        later = {f"js/{n}.js" for n in ("growth", "trends", "trends-views", "lab-panel", "heatmap", "compare", "latest", "health", "costs")}
        self.assertEqual((later | {"js/chartkit.js", "js/import-jobs.js", "js/scan-check.js", "js/import.js"}) - set(listed), set())
        # and the rest of the list is the checkout's
        old = set(re.findall(r'"([^"]*)"', re.search(r"^const FILES = \[\n(.*?)^\];$", self.files["sw.js"], re.M | re.S)[1]))
        self.assertTrue(all(f.startswith("js/") for f in old - set(listed)))

    def test_no_name_is_declared_twice_on_a_page(self):
        # in one file a function is there from the file's start, so a second one of its name would stand in for the first
        for page in self.joined:
            names = collections.Counter(n for s in self.pages[page] for n in re.findall(
                r"^(?:async )?(?:function\*? ?|class |const |let |var )([\w$]+)", self.files["js/" + s], re.M))
            self.assertEqual([n for n, c in names.items() if c > 1], [], page)

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs on CI and wherever node is installed (same pattern as tests/test_slim.py)
    def test_every_joined_script_parses_with_node(self):
        with tempfile.TemporaryDirectory(prefix="sanguity-join-node-") as tmp:
            for path in [p for p in self.got if JOINED.fullmatch(p) or p == "sw.js"]:
                dest = os.path.join(tmp, os.path.basename(path))
                with open(dest, "w", encoding="utf-8", newline="") as f:
                    f.write(self.got[path])
                r = subprocess.run(["node", "--check", dest], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{path}: {r.stderr}")

    def test_the_command_line_as_the_image_runs_it(self):
        with tempfile.TemporaryDirectory(prefix="sanguity-join-cli-") as tmp:
            www = shutil.copytree(WWW, os.path.join(tmp, "www"))
            for tool in ("slim.py", "join.py"):
                r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "tools", tool), www], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout, f"{sum(bool(JOINED.fullmatch(p)) for p in self.got)} joined scripts for 7 pages\n")
            for path, text in self.got.items():
                with open(os.path.join(www, path), encoding="utf-8", newline="") as f:
                    self.assertEqual(f.read(), text, path)
            for name in os.listdir(os.path.join(WWW, "js")):
                self.assertTrue(os.path.exists(os.path.join(www, "js", name)), "the scripts themselves stay")
            with open(os.path.join(www, "js", "core.js"), "w", encoding="utf-8") as f:
                f.write("let a;\n")
            r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "tools", "join.py"), www], capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("tools/join.py: ", r.stderr)
        with open(os.path.join(ROOT, "docker", "app.Dockerfile"), encoding="utf-8") as f:
            docker = f.read()
        self.assertLess(docker.index("RUN python3 -I /slim.py /pages"), docker.index("RUN python3 -I /join.py /pages"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
