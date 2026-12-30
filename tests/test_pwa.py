#!/usr/bin/env python3
"""Install as a phone app (#56): the manifest, icons and service worker are served with the right types and the
pages' own headers (by nginx.conf and by the development server alike), the worker keeps every file of the app but
nothing from /api/, every page links the manifest and registers the worker, every file it keeps is UTF-8 (#248), and
/api/me says when the sign-in ends (the offline copy of records is deleted then). The browser side (install, offline
view, clearing) is in tests/browser_check.py.

  pip install -r requirements-dev.txt
  python3 tests/test_pwa.py
"""
import json, os, re, struct, subprocess, sys, tempfile, shutil, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WWW = os.path.join(ROOT, "www")
PAGES = ["index", "login", "setup", "account", "import", "settings", "providers", "connect", "summary", "share", "admin", "sources", "sharing", "guide", "household", "help"]
# (#1321, cold-load 2) the records page's scripts that load when their tab is first opened (app.js TAB_FILES), in
# index.html's order: Labs' charts call Body's (trends.js chartCard → health.js vitalLink)
TAB_SCRIPTS = {"labs": ["growth", "trends", "trends-views", "lab-panel", "lab-matches", "event-track", "heatmap", "compare", "latest", "health"],
               "health": ["growth", "health"], "costs": ["costs"]}
# (#1321) the records page's scripts in their order, early.js and theme.js first: its markup's, with TAB_FILES' in their places. One a
# line: a script added to the records page (its markup, the first load, unless it only draws a waiting tab) is a line here
RECORDS_SCRIPTS = [
    "early",
    "theme",
    "util",
    "pwa",
    "util-app",
    "groups",
    "nav",
    "palette",
    "drop",
    "offline",
    "dates",
    "core",
    "store",
    "filters",
    "person",
    "targets",
    "growth",
    "ranges",
    "sources",
    "rename",
    "same",
    "units",
    "chartkit",
    "lab-ledger",
    "timeline",
    "details",
    "drawer",
    "ecg",
    "explain",
    "trends",
    "trends-views",
    "charts",
    "lab-panel",
    "lab-matches",
    "event-track",
    "journal-body",
    "journal",
    "journal-spots",
    "cycle",
    "doserow",
    "meds",
    "medlog",
    "supply",
    "medmine",
    "family",
    "medications",
    "overview",
    "followups",
    "requests",
    "appeals",
    "prep",
    "news",
    "heatmap",
    "compare",
    "latest",
    "costs",
    "documents",
    "doc-add",
    "doc-details",
    "doc-bulk",
    "doc-links",
    "doc-views",
    "health-data",
    "health",
    "ins-desk",
    "app",
]
# (#1321) where a first-load script names a tab script's name, and why that's safe: {(file, place): names}
TAB_CROSSINGS = {
    ("app.js", "renderAll"): {"labAgain", "renderCosts", "renderHealth"},   # only once the tab's scripts are in (tabIn), else tabWait
    ("app.js", "load"): {"renderCharts"},   # #optMarks and #optSmooth's onchange: in #view-labs, hidden while Labs waits
    ("charts.js", "load"): {"drawChart", "drawTrack", "hRange", "hSpan", "hmLabs", "labAxisDraw", "labMatch", "renderCharts",
                            "renderHealth", "renderHeatmap"},   # panZoom's callbacks, on charts a tab's own scripts drew
    ("charts.js", "renderLabs"): {"renderCharts", "renderCompare", "renderHeatmap", "renderLatest", "renderSeriesList"},   # renderAll's Labs, once in; #labsView, in #view-labs
    ("charts.js", "stripWin"): {"hRange"},   # only with Body's scripts in
    ("cycle.js", "cycleControls"): {"renderCharts"}, ("journal.js", "load"): {"renderCharts"},
    ("medlog.js", "medLogControls"): {"renderCharts"}, ("meds.js", "load"): {"renderCharts"},   # Show on charts toggles, in #view-labs
    ("drawer.js", "openEvent"): {"openHealth"},   # through tabThen
    ("health-data.js", "hAgain"): {"renderHealth"},   # only with Body's scripts in
    ("overview.js", "homeTiles"): {"openVital"},   # through tabThen
    ("appeals.js", "aplCostsCard"): {"costHead"},   # Costs' Appeals card, called only from costs.js (claim appeals 2, #1673), so Costs' scripts are in
    # the whole palette (SgPalette, one IIFE) counts as one place: a new call in it to a tab script's function passes
    # unseen if the name's listed here, so gate it as openLab's and costJump's are (tabIn/tabThen) and list it
    ("palette.js", "SgPalette"): {"costJump", "openLab"},   # costJump through tabThen; openLab is the palette's own, which waits for Labs'
    ("nav.js", "SgNav"): {"footH"},   # nav's own function of that name (trends.js has one too)
}
# (#1321) what the first load uses of the tab scripts, moved into first-load files word for word: {file: names}
MOVED_1321 = {"core.js": "latest nice tvLabs startLabs ltSeen ltSeenLoad costState sumOf usd2 summaryState costBuckets",
              "charts.js": "CHART_LAYERS MARK_KINDS LEGEND_HAS markEvents",
              "lab-ledger.js": "labDec labChgAmt labChgWords labSure",
              "health-data.js": "hState hKey hLoad H HV H_NONE hVisitsOf hAsk hAgain sha256Hex rulesPrint rolling hVitals VITALS "
                                "clinicReadings vitalSource vitalCode notHome onceTyped TYPED toScale tempScale minuteOf bpText G G_MEAL "
                                "G_STD gData gKey gOpt gHrs gPct workoutZones Z_C Z_PCT aboutLink zMin zoneBasis zoneBounds zoneName "
                                "zoneOf zoneRange zonesNeed"}

# run in a process of its own: the development server's static routes exist only when SANGUITY_SERVE_STATIC is set
# before server.main is imported, which other test files in the same run may already have done without it
SERVED = r"""
import json, mimetypes, os, sys
sys.path.insert(0, sys.argv[1])
# (#1178) as a Python that knows none of www/'s types (the image's knew no woff2): the app must give them itself
mimetypes.init(files=[])
for strict in (True, False):
    for ext in [e for e in mimetypes._db.types_map[strict] if e in (".html", ".css", ".js", ".json", ".svg", ".png", ".woff2", ".txt", ".webmanifest")]:
        del mimetypes._db.types_map[strict][ext]
assert mimetypes.guess_type("x.woff2")[0] is None and mimetypes.guess_type("x.css")[0] is None
from fastapi.testclient import TestClient
from server import atrest, db as dbm, main, security
dbm.init(); db = dbm.connect(); atrest.check_key(db); atrest.load_pepper(db)
from server import settings_import; settings_import.take(db, say=lambda *a: None)   # PUBLIC_ORIGINS, taken in (#1158)
db.execute("INSERT INTO users(username, pw_hash, is_admin, created) VALUES('pwa', ?, 1, 0)", (security.hash_password("a long test passphrase"),))
db.close()
import logging
class Keep(logging.Handler):
    def __init__(self): super().__init__(1); self.lines = []
    def emit(self, rec): self.lines.append(rec.getMessage() + " " + str(rec.args) + " " + (rec.exc_text or ""))
keep = Keep(); logging.getLogger().addHandler(keep); logging.getLogger().setLevel(1)
c = TestClient(main.app)
out = {}
for path in ("/manifest.webmanifest", "/sw.js", "/js/pwa.js", "/js/offline.js", "/icons/icon-192.png", "/fonts/inter-v4.001-latin.woff2", "/index.html",
             "/css/app.css", "/icons/sprite.svg", "/js/growth-lms.json", "/fonts/inter-OFL.txt"):
    r = c.get(path)
    out[path] = {"status": r.status_code, "type": r.headers.get("content-type", ""), "cache": r.headers.get("cache-control"),
                 "csp": r.headers.get("content-security-policy")}
# (#1321) a sign-in form sent before login.js arrived: a POST to the page itself, with the words in its body
for page in ("/login.html", "/setup.html"):
    r = c.post(page, data={"username": "leakyname", "password": "leakyword", "code": "leakycode"})
    out["post" + page] = r.status_code
    out["post-allow" + page] = r.headers.get("allow")
seen = "\n".join(keep.lines)
for root, _, files in os.walk(os.environ["SANGUITY_DATA"]):
    for f in files:
        with open(os.path.join(root, f), "rb") as fh:
            seen += fh.read().decode("latin-1")
out["leaked"] = [w for w in ("leakyname", "leakyword", "leakycode") if w in seen]
out["login"] = c.post("/api/login", json={"username": "pwa", "password": "a long test passphrase"}, headers={"X-Sanguity": "1"}).status_code
r = c.get("/api/me")
out["me"] = {"status": r.status_code, "cache": r.headers.get("cache-control"), "body": r.json()}
out["types"] = sorted(main.STATIC_TYPES)
# (#1321) a page's joined scripts, which only the published image has: the same server over a folder with one
import tempfile
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
with tempfile.TemporaryDirectory() as d:
    os.makedirs(os.path.join(d, "js"))
    for name in ("joined-index-1.0123456789ab.js", "joined-index.js"):
        open(os.path.join(d, "js", name), "w").close()
    pages = FastAPI(); pages.mount("/", main.Headed(StaticFiles(directory=d)))
    j = TestClient(pages)
    out["joined"] = {n: [r.status_code, r.headers.get("cache-control"), r.headers.get("x-content-type-options")] for n in
                     ("joined-index-1.0123456789ab.js", "joined-index-2.0123456789ab.js", "joined-index.js") for r in [j.get("/js/" + n)]}
print(json.dumps(out))
"""


# ---- (#1332) the names a script declares at its top level, for test_no_two_scripts_of_a_page_declare_one_name: each
# declarator of a const/let/var statement (read to its ";" past brackets, strings, template literals, regular
# expressions and comments), and each function and class, at a line's start as the scripts write them

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_DECL = re.compile(r"^(?:(?:async\s+)?function\*?|class)\s+([A-Za-z_$][\w$]*)|^(const|let|var)\s+", re.M)
_REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")   # a "/" after one of these (or nothing) starts a regular expression
# and so does one after a word that ends an expression nowhere ("return /x/.test(s)")
_REGEX_WORD = re.compile(r"(?<![\w$])(?:return|typeof|instanceof|case|in|of|delete|void|throw|new|yield|await|else|do)\s*\Z")


def _scan(src, i, until):
    """The index of the first character of until in src from i that's outside brackets, strings, template literals,
    regular expressions and comments (len(src) if none)."""
    depth, prev, n = 0, "", len(src)
    while i < n:
        c = src[i]
        if c in "\"'":
            j = i + 1
            while j < n and src[j] not in (c, "\n"):
                j += 2 if src[j] == "\\" else 1
            i, prev = j + 1, "a"
            continue
        if c == "`":
            j = i + 1
            while j < n and src[j] != "`":
                if src[j] == "\\":
                    j += 2
                elif src.startswith("${", j):
                    j = _scan(src, j + 2, "}") + 1
                else:
                    j += 1
            i, prev = j + 1, "a"
            continue
        if src.startswith("//", i):
            i = src.find("\n", i) if "\n" in src[i:] else n
            continue
        if src.startswith("/*", i):
            i = src.find("*/", i) + 2
            continue
        if c == "/" and (prev == "" or prev in _REGEX_AFTER or (prev == "a" and _REGEX_WORD.search(src, max(0, i - 12), i))):
            j, cls = i + 1, False
            while j < n and (src[j] != "/" or cls) and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                cls = True if src[j] == "[" else False if src[j] == "]" else cls
                j += 1
            i, prev = j + 1, "a"
            continue
        if depth == 0 and c in until:
            return i
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if not c.isspace():
            prev = "a" if c.isalnum() or c in "_$" else c
        i += 1
    return n


def top_level_names(src):
    """[(name, kind)] for each name a script declares at its top level (a line starting with the declaration): kind
    "lexical" for const, let and class, "var" for var and function. Every declarator of a const/let/var, not only the
    first (settings.js's "let ME, PID = null, LAB_NAMES = [], ..."). A destructuring one raises, so it's never missed."""
    out = []
    for m in _DECL.finditer(src):
        if m.group(1):
            out.append((m.group(1), "lexical" if m.group(0).startswith("class") else "var"))
            continue
        kind, i, end = "var" if m.group(2) == "var" else "lexical", m.end(), _scan(src, m.end(), ";")
        while i < end:
            j = min(_scan(src, i, ",;"), end)
            piece = re.sub(r"/\*.*?\*/|//[^\n]*", "", src[i:j], flags=re.S).strip()
            if piece[:1] in "{[":
                raise ValueError(f"a destructuring declaration: {piece[:40]}")
            got = _IDENT.match(piece)
            if not got:
                raise ValueError(f"no name in a declaration: {piece[:40]!r}")
            out.append((got.group(0), kind))
            i = j + 1
    return out


def markup_scripts(page):
    """the names of the scripts a page's markup loads, in order ("theme", "util", …)"""
    with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
        return re.findall(r'<script src="js/([\w-]+)\.js"', f.read())


def tab_files():
    """(#1321) app.js's TAB_FILES, the one line that lists them ({} before it has one)"""
    with open(os.path.join(WWW, "js", "app.js"), encoding="utf-8") as f:
        got = re.findall(r"^const TAB_FILES = (\{.*\});", f.read(), re.M)
    return json.loads(got[0]) if got else {}


def top_statements(code):
    """(#1321) code (test_firm_rules.strip_js's: comments gone, strings emptied, lines kept) cut into its top-level
    statements: a line at column 0 with no bracket open before it starts one -> [their text]"""
    out, depth = [], 0
    for line in code.split("\n"):
        if depth == 0 and line[:1].strip() or not out:
            out.append("")
        out[-1] += line + "\n"
        depth += sum(line.count(c) for c in "([{") - sum(line.count(c) for c in ")]}")
    return out


_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def names_used(code):
    """(#1321) the identifiers code names: not a property (after a ".", but a spread's "..." is a use) and not an
    object's key ("{name:", ", name:")"""
    got = set()
    for m in _WORD.finditer(code):
        a, b = m.start(), m.end()
        if a and (re.match(r"[\w$]", code[a - 1]) or code[a - 1] == "." and code[max(0, a - 3):a] != "..."):
            continue
        if re.match(r"\s*:(?!:)", code[b:]) and re.search(r"[{,]\s*\Z", code[max(0, a - 40):a]):
            continue
        got.add(m.group(0))
    return got


def crossings(sources, tab_names):
    """(#1321) {(file, place): the names of tab_names its code names} for sources {file: its text}; a statement's place
    is its first declared name, else "load" """
    sys.path.insert(0, ROOT)
    from tests.test_firm_rules import strip_js
    out = {}
    for file, src in sources.items():
        own = {n for n, _ in top_level_names(src)}
        for st in top_statements(strip_js(src)[0]):
            declared = top_level_names(st)
            got = (names_used(st) & tab_names) - own
            if got:
                out.setdefault((file, declared[0][0] if declared else "load"), set()).update(got)
    return out


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", path
    return struct.unpack(">II", head[16:24])


class Pwa(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp(prefix="sanguity-pwa-")
        try:
            env = {**os.environ, "SANGUITY_SERVE_STATIC": "1", "SANGUITY_DATA": tmp, "SANGUITY_RECORDS": os.path.join(tmp, "records"),
                   "SANGUITY_KEY_FILE": os.path.join(tmp, "keys", "data_key"), "SANGUITY_WATCH_FILE": os.path.join(tmp, "watch", "daily.json"),
                   "PUBLIC_ORIGINS": "http://sanguity.lan:8740, https://sanguity.example.test:8443"}
            os.makedirs(os.path.join(tmp, "records"))
            r = subprocess.run([sys.executable, "-c", SERVED, ROOT], env=env, capture_output=True, text=True, timeout=120)
            if r.returncode:
                raise RuntimeError(r.stderr[-2000:])
            cls.served = json.loads(r.stdout.strip().splitlines()[-1])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        with open(os.path.join(ROOT, "nginx.conf"), encoding="utf-8") as f:
            cls.nginx = f.read()

    def test_dev_server_sends_the_types_and_page_headers(self):
        from_nginx = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', self.nginx).group(1)
        want = {"/manifest.webmanifest": "application/manifest+json", "/sw.js": "text/javascript",
                "/js/pwa.js": "javascript", "/js/offline.js": "javascript", "/icons/icon-192.png": "image/png",
                "/fonts/inter-v4.001-latin.woff2": "font/woff2", "/index.html": "text/html", "/css/app.css": "text/css",
                "/icons/sprite.svg": "image/svg+xml", "/js/growth-lms.json": "application/json", "/fonts/inter-OFL.txt": "text/plain"}
        for path, kind in want.items():
            got = self.served[path]
            self.assertEqual(got["status"], 200, path)
            self.assertIn(kind, got["type"], path)
        # (#1178) every kind of file in www/ has its type given by the app, whatever Python's own list knows
        kinds = {os.path.splitext(n)[1] for _, _, names in os.walk(WWW) for n in names}
        self.assertEqual(kinds - set(self.served["types"]), set(), "a kind of file in www/ the app gives no type")
        for path in ("/manifest.webmanifest", "/sw.js"):
            self.assertEqual(self.served[path]["cache"], "no-store", path)   # the worker is checked for updates on every visit
            self.assertEqual(self.served[path]["csp"], from_nginx, path)

    def test_nginx_serves_them_with_the_same_types_and_headers(self):
        self.assertRegex(self.nginx, r"location = /manifest\.webmanifest \{ types \{ \} default_type application/manifest\+json; \}")
        self.assertRegex(self.nginx, r"location = /sw\.js \{ types \{ \} default_type text/javascript; \}")
        self.assertIn("location /icons/ { }", self.nginx)
        # none of them sets its own headers, which in nginx would drop the server's no-store, CSP and the rest
        for loc in re.findall(r"location (?:= )?/(?:manifest\.webmanifest|sw\.js|icons/) \{[^\n]*\}", self.nginx):
            self.assertNotIn("add_header", loc)
        # the fonts (#253): a long cache, as woff2, and the headers a font needs, since their own add_header replaces the
        # server's set (no CSP needed: the pages' default-src 'self' covers font-src)
        fonts = re.search(r"location /fonts/ \{(.*?)\n    \}", self.nginx, re.S).group(1)
        self.assertIn("font/woff2 woff2;", fonts)
        self.assertIn('add_header Cache-Control "public, max-age=31536000, immutable" always;', fonts)
        self.assertIn('add_header X-Content-Type-Options "nosniff" always;', fonts)
        self.assertTrue(all(re.fullmatch(r"[\w-]+-v\d[\d.]*-[\w-]+\.woff2|[\w-]+-OFL\.txt", n) for n in os.listdir(os.path.join(WWW, "fonts"))),
                        "each font's file name has its version (so the long cache never serves an old one), beside its licence")
        # (#1321) a page's joined scripts: each named by its contents (tools/join.py), so kept a year too, by nginx and the
        # app alike; one that isn't there never is
        loc, joined = re.search(r'location ~ "([^"]+)" \{(.*?)\n    \}', self.nginx, re.S).groups()
        self.assertIn("add_header Cache-Control $sg_joined_cache always;", joined)
        by_status = re.search(r"map \$status \$sg_joined_cache \{(.*?)\n\}", self.nginx, re.S).group(1)
        self.assertEqual(dict(re.findall(r'(\w+) +"([^"]+)";', by_status)),
                         {"default": "no-store", "200": "public, max-age=31536000, immutable", "304": "public, max-age=31536000, immutable"})
        self.assertIn('add_header X-Content-Type-Options "nosniff" always;', joined)
        self.assertIn("gzip_comp_level 5;", joined)
        for path, kept in {"/js/joined-index-1.0123456789ab.js": True, "/js/joined-index.js": False, "/js/app.js": False,
                           "/js/joined-index-1.0123456789ab.js.map": False}.items():
            self.assertEqual(bool(re.search(loc, path)), kept, path)
        self.assertEqual(self.served["joined"], {"joined-index-1.0123456789ab.js": [200, "public, max-age=31536000, immutable", "nosniff"],
                                                 "joined-index-2.0123456789ab.js": [404, None, None],
                                                 "joined-index.js": [200, "no-store", "nosniff"]})
        # the CSP's default-src 'self' covers the worker and the manifest; nothing wider was added for them
        csp = re.search(r'add_header Content-Security-Policy "([^"]+)" always;', self.nginx).group(1)
        self.assertIn("default-src 'self'", csp)
        self.assertNotRegex(csp, r"(worker|manifest)-src [^;]*(\*|https?:|blob:)")

    def test_nginx_compresses_what_the_app_sends_as_text(self):
        # (#1321) nginx gzips the stylesheets, scripts, JSON and the SVG icons: each by the type the app sends it as
        # (STATIC_TYPES, read from server/main.py without importing it: see SERVED's note) and a script by nginx's own
        # name for it too (application/javascript in its mime.types), so a cold load's scripts go compressed whichever
        # name nginx gives them; 1 KB and more
        import ast
        with open(os.path.join(ROOT, "server", "main.py"), encoding="utf-8") as f:
            types = next(ast.literal_eval(n.value) for n in ast.parse(f.read()).body
                         if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "STATIC_TYPES")
        gzipped = set(re.search(r"(?m)^\s*gzip_types\s+([^;]+);", self.nginx).group(1).split())
        self.assertEqual(({types[e] for e in (".css", ".js", ".json", ".svg")} | {"application/javascript"}) - gzipped, set(),
                         "a type nginx.conf's gzip_types leaves out")
        self.assertRegex(self.nginx, r"(?m)^\s*gzip_min_length 1024;")
        self.assertEqual(re.findall(r"(?m)^\s*location (\S+) \{ gzip_comp_level (\d); \}$", self.nginx), [("/css/", "5"), ("/js/", "5")],
                         "(#1321) the stylesheets and scripts at level 5; tests/test_performance.py's nginx_level reads these lines")

    def test_the_sign_in_and_setup_forms_post_and_a_too_early_post_is_refused_unlogged(self):
        for page in ("login", "setup"):
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                self.assertRegex(f.read(), r'<form class="card" id="f" method="post"', page)
            self.assertEqual(self.served["post/%s.html" % page], 405, page)   # the app's pages answer GET only
            self.assertEqual(self.served["post-allow/%s.html" % page], "GET")
        self.assertEqual(self.served["leaked"], [], "nothing of the body is in a log or a file the app writes")
        # nginx: access_log off, and a static page answers a POST 405 without reading the body into a file
        self.assertRegex(self.nginx, r"(?m)^\s*access_log off;")

    def test_manifest_is_installable(self):
        with open(os.path.join(WWW, "manifest.webmanifest"), encoding="utf-8") as f:
            m = json.load(f)
        for key in ("name", "short_name", "start_url", "scope", "display", "theme_color", "background_color", "icons"):
            self.assertIn(key, m)
        self.assertEqual(m["display"], "standalone")
        self.assertFalse(m["start_url"].startswith(("/", "http")), "relative, so the app works under a sub-path too")
        sizes = {}
        for icon in m["icons"]:
            path = os.path.join(WWW, icon["src"])
            self.assertTrue(os.path.isfile(path), icon["src"])
            if icon["type"] == "image/png":
                w, h = png_size(path)
                self.assertEqual(icon["sizes"], f"{w}x{h}", icon["src"])
                sizes.setdefault(icon.get("purpose", "any"), set()).add(w)
        self.assertTrue({192, 512} <= sizes["any"])
        self.assertIn(512, sizes["maskable"])
        self.assertEqual(png_size(os.path.join(WWW, "icons", "apple-touch-icon.png")), (180, 180))

    def test_every_page_links_the_manifest_and_registers_the_worker(self):
        for page in PAGES:
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                html = f.read()
            self.assertIn('<link rel="manifest" href="manifest.webmanifest">', html, page)
            self.assertIn('<link rel="apple-touch-icon" href="icons/apple-touch-icon.png">', html, page)
            self.assertEqual(len(re.findall(r'<meta name="theme-color" content="#[0-9a-f]{6}"(?: data-cool="#[0-9a-f]{6}")? media="\(prefers-color-scheme: (light|dark)\)">', html)), 2, page)
            if page == "share":   # (#1590) a share link's visitor gets no service worker: nothing is kept in their browser
                self.assertNotIn("js/pwa.js", html)
            else:
                self.assertIn('<script src="js/util.js" defer></script>\n<script src="js/pwa.js" defer></script>', html, page)
            # no font is preloaded (#328): on a slow connection Inter's preload shared the bandwidth with the stylesheets
            # and held up the first paint by 0.15 to 0.3 s; the text shows at once in the metric-matched fallback instead
            # (base.css), and the stylesheets come first
            self.assertNotIn('rel="preload"', html, page)
            self.assertIn('<link rel="stylesheet" href="css/tokens.css">\n<link rel="stylesheet" href="css/base.css">', html, page)
        with open(os.path.join(WWW, "index.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertLess(html.index('src="js/offline.js"'), html.index('src="js/app.js"'), "before app.js asks the API anything")
        with open(os.path.join(WWW, "settings.html"), encoding="utf-8") as f:   # its You → This device (#991; Account before)
            html = f.read()
        self.assertIn('id="offlineRecords"', html)
        self.assertLess(html.index('id="installApp"'), html.index('id="offlineRecords"'), "how to install, then what it keeps offline")
        with open(os.path.join(WWW, "index.html"), encoding="utf-8") as f:
            self.assertIn('id="installBtn" type="button"', f.read())

    def test_no_two_scripts_of_a_page_declare_one_name(self):
        # (#1332) a page's scripts share one global scope: a name two of them declare at the top level, one with const,
        # let or class, is a SyntaxError that stops the second from loading at all, and nothing but the browser check
        # would see it (util.js's labNameShown was first named as lab-panel.js's labShown). Every name of a statement
        # counts (settings.js's "let ME, PID = null, ..., LAB_SHOWN = {}", not ME alone). A var or function declared
        # twice loads, but the later one silently replaces the earlier, so it counts too
        with open(os.path.join(WWW, "js", "settings.js"), encoding="utf-8") as f:
            names = dict(top_level_names(f.read()))
        self.assertLessEqual({"ME", "PID", "LAB_NAMES", "LABS", "NICK", "LAB_SHOWN", "HAS_CLAIMS"}, set(names), "each of a statement's names")
        self.assertEqual(top_level_names("const a = f(1, [2, 3]), b = `${{x: 1, y: 2}.x}`, c = /[,;]/g, d = 'x;y'; // e, f\n"
                                         "var g;\nfunction h() {}\nclass K {}\n"),
                         [("a", "lexical"), ("b", "lexical"), ("c", "lexical"), ("d", "lexical"), ("g", "var"), ("h", "var"), ("K", "lexical")])
        # a regular expression after "return" holding a quote, and a division by a name ending in "in" or "of" (not a word of its own)
        self.assertEqual(top_level_names('const f = s => { return /"/.test(s); }, SECOND = 1, x = margin / 2, y = 1;\n'),
                         [("f", "lexical"), ("SECOND", "lexical"), ("x", "lexical"), ("y", "lexical")])
        twice = []
        for page in PAGES:
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                scripts = re.findall(r'<script src="(js/[^"]+)"', f.read())
            if page == "index":   # (#1321) and the scripts it inserts as a tab is first opened (app.js TAB_FILES)
                scripts += [f"js/{n}.js" for n in dict.fromkeys(n for g in tab_files().values() for n in g)]
            seen = {}
            for s in scripts:
                with open(os.path.join(WWW, s), encoding="utf-8") as f:
                    for name, kind in top_level_names(f.read()):
                        if name in seen:
                            twice.append(f"{page}.html: {name} in {seen[name][0]} and {s}")
                        seen.setdefault(name, (s, kind))
        self.assertEqual(twice, [], "a top-level name two scripts of one page declare")

    def test_the_first_load_names_tab_scripts_only_where_listed(self):
        # (#1321, cold-load 2) the records page's first load is its markup's scripts: Labs', Body and activity's and
        # Costs' come after its ready mark (app.js TAB_FILES). A first-load script that names one of theirs at load, or
        # in what the first load or the drawer runs, would fail until they're in: each place it does is listed here
        # (TAB_CROSSINGS) with why that's safe, so a new one is seen
        tab = {f for g in TAB_SCRIPTS.values() for f in g}
        first = [f for f in markup_scripts("index") if f not in tab]
        sources = {}
        for f in first:
            with open(os.path.join(WWW, "js", f + ".js"), encoding="utf-8") as fh:
                sources[f + ".js"] = fh.read()
        first_names = {n for src in sources.values() for n, _ in top_level_names(src)}
        tab_names = set()
        for f in tab:
            with open(os.path.join(WWW, "js", f + ".js"), encoding="utf-8") as fh:
                tab_names |= {n for n, _ in top_level_names(fh.read())}
        tab_names -= first_names
        # (the test's own reading: a call planted in a copy of overview.js is found, in the function it's in)
        planted = crossings({"overview.js": sources["overview.js"] + "\nfunction x() { renderCosts(); }\n"}, tab_names)
        self.assertEqual(planted.get(("overview.js", "x")), {"renderCosts"})
        self.assertEqual(crossings(sources, tab_names), TAB_CROSSINGS,
                         "a first-load script calls a tab script's name: move what it needs into a first-load file, or wait for the "
                         "tab's scripts (app.js tabThen), and list it here with why")

    def test_tab_scripts_load_once_in_order_and_are_kept_offline(self):
        # (#1321, cold-load 2) app.js's TAB_FILES: the plan's groups (TAB_SCRIPTS), each a script of www/js named safely
        # (the loader inserts js/<name>.js), none in index.html's markup, which with them in their places is the records
        # page's scripts in their order (RECORDS_SCRIPTS: each group's files in the order they ran when all were in the
        # markup); and every one kept by the service worker, so a tab opened offline has them
        tabs = tab_files()
        self.assertTrue(tabs, "app.js has one line const TAB_FILES = {...};")
        self.assertEqual(tabs, TAB_SCRIPTS)
        self.assertEqual(list(tabs), list(TAB_SCRIPTS), "Labs, Body and activity, Costs: the background load's order")
        names = {n for g in tabs.values() for n in g}
        self.assertEqual([n for n in sorted(names) if not re.fullmatch(r"[a-z][a-z-]*", n) or not os.path.isfile(os.path.join(WWW, "js", n + ".js"))], [])
        markup = markup_scripts("index")
        self.assertEqual(sorted(names & set(markup)), [], "a tab script is in index.html's markup too")
        self.assertEqual(markup, [n for n in RECORDS_SCRIPTS if n not in names], "index.html's scripts are RECORDS_SCRIPTS less TAB_FILES'")
        self.assertLessEqual(names, set(RECORDS_SCRIPTS))
        for g in tabs.values():
            self.assertEqual(g, sorted(g, key=RECORDS_SCRIPTS.index), "a group's files in the records page's order")
        with open(os.path.join(WWW, "sw.js"), encoding="utf-8") as f:
            listed = set(json.loads("[" + re.search(r"const FILES = \[(.*?)\];", f.read(), re.S).group(1).strip().rstrip(",") + "]"))
        self.assertEqual(sorted(f"js/{n}.js" for n in names if f"js/{n}.js" not in listed), [])

    def test_moved_names_live_in_the_first_load(self):
        # (#1321) what the first load uses of the tab scripts lives in a first-load file, and in no tab script
        tab = {}
        for f in {f for g in TAB_SCRIPTS.values() for f in g}:
            with open(os.path.join(WWW, "js", f + ".js"), encoding="utf-8") as fh:
                tab[f] = {n for n, _ in top_level_names(fh.read())}
        wrong = []
        for file, names in MOVED_1321.items():
            path = os.path.join(WWW, "js", file)
            have = set()
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    have = {n for n, _ in top_level_names(fh.read())}
            wrong += [f"{n}: not in {file}" for n in names.split() if n not in have]
            wrong += [f"{n}: in {f}.js too" for n in names.split() for f, ns in sorted(tab.items()) if n in ns]
        self.assertEqual(wrong, [])
        self.assertIn("health-data", markup_scripts("index"))

    def test_sign_in_loads_only_the_shared_core(self):
        # (#1321) util.js is split by need: sign-in, setup and the moved pages load it alone, the shared core; every
        # other page loads util-app.js too, right after pwa.js (a share link's page, which has no pwa.js: right after
        # util.js). So the core, login.js, setup.js, pwa.js and moved.js name none of util-app.js's top-level names (a
        # name after a "." is a property, not one of them; comments' and strings' text don't count: test_firm_rules.py
        # strip_js)
        sys.path.insert(0, ROOT)
        from tests.test_firm_rules import strip_js
        with open(os.path.join(WWW, "js", "util-app.js"), encoding="utf-8") as f:
            app = {name for name, _ in top_level_names(f.read())}
        self.assertTrue(app, "util-app.js declares the app's pages' helpers")
        named = []
        for script in ("util.js", "login.js", "setup.js", "pwa.js", "moved.js"):
            with open(os.path.join(WWW, "js", script), encoding="utf-8") as f:
                code, _ = strip_js(f.read())
            named += [f"{script}: {n}" for n in sorted(set(re.findall(r"(?<![\w$.])[A-Za-z_$][\w$]*", code)) & app)]
        self.assertEqual(named, [], "a name of util-app.js's in a script sign-in, setup or a moved page loads")
        for page in PAGES:
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                scripts = re.findall(r'<script src="(js/[^"]+)"', f.read())
            if page in ("login", "setup", "account", "import", "providers", "connect", "summary", "admin"):
                self.assertNotIn("js/util-app.js", scripts, page)
            else:
                after = "js/util.js" if page == "share" else "js/pwa.js"
                self.assertEqual(scripts[scripts.index(after) + 1:scripts.index(after) + 2], ["js/util-app.js"], page)

    def test_every_page_defers_its_scripts(self):
        # (#1321) a page paints without waiting for its scripts: every script in its body is deferred, so the browser
        # runs them in order once the page is read, and the first paint waits for the stylesheets alone. theme.js stays
        # in the head, not deferred: it sets the theme before that first paint. On index.html, early.js comes first in
        # the head too, not deferred (cold-load 3b: owner OK 2026-12-21): it starts the boot's first API reads before
        # the stylesheets arrive. While deferred scripts run the document is "interactive", never "loading", so no script
        # waits on that: it waits for what it needs (pwa.js datesReady)
        for page in PAGES:
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                head, body = f.read().split("<body", 1)
            want_head = ['<script src="js/early.js">', '<script src="js/theme.js">'] if page == "index" else ['<script src="js/theme.js">']
            self.assertEqual(re.findall(r"<script\b[^>]*>", head), want_head, page)
            tags = re.findall(r"<script\b[^>]*>", body)
            self.assertTrue(tags, page)
            self.assertEqual([t for t in tags if not re.fullmatch(r'<script src="js/[\w-]+\.js" defer>', t)], [], page)
        waits = []
        for name in sorted(os.listdir(os.path.join(WWW, "js"))):
            if name.endswith(".js"):
                with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                    if re.search(r"readyState\s*===?\s*[\"']loading[\"']", f.read()):
                        waits.append(name)
        self.assertEqual(waits, [], "a script that waits on the document's \"loading\": deferred, it never is")

    def test_the_records_page_asks_early_and_hands_over_to_api(self):
        # (#1321, cold-load 3b) early.js starts the boot's first GETs from index.html's <head> before any stylesheet,
        # declares one global (sgEarlyEnd), is kept by the service worker, is called by app.js right after the ready
        # mark, and matches util.js api()'s GET call shape.
        with open(os.path.join(WWW, "index.html"), encoding="utf-8") as f:
            head = f.read().split("<body", 1)[0]
        self.assertIn('<script src="js/early.js"></script>', head)
        self.assertLess(head.index('<script src="js/early.js"></script>'), head.index('<link rel="stylesheet"'))
        for page in PAGES:
            if page == "index":
                continue
            with open(os.path.join(WWW, page + ".html"), encoding="utf-8") as f:
                self.assertNotIn("early.js", f.read(), page)
        with open(os.path.join(WWW, "sw.js"), encoding="utf-8") as f:
            listed = set(json.loads("[" + re.search(r"const FILES = \[(.*?)\];", f.read(), re.S).group(1).strip().rstrip(",") + "]"))
        self.assertIn("js/early.js", listed)
        with open(os.path.join(WWW, "js", "early.js"), encoding="utf-8") as f:
            self.assertEqual({n for n, _ in top_level_names(f.read())}, {"sgEarlyEnd"})
        with open(os.path.join(WWW, "js", "app.js"), encoding="utf-8") as f:
            app_lines = f.read().splitlines()
        mark = next(i for i, l in enumerate(app_lines) if 'performance.mark("sanguity:ready")' in l)
        self.assertIn("sgEarlyEnd()", app_lines[mark + 1])
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            self.assertIn('fetch("api/" + path, {cache: "no-store", credentials: "same-origin", ...opts,', f.read(),
                          "early.js hands its answers to api()'s GET as it makes them: change both")

    def test_early_end_clears_and_stops_prefetches(self):
        # (#1321) sgEarlyEnd() clears unused prefetches and stops a late me answer from starting more;
        # app.js calls it on every early exit in boot() as well as after sanguity:ready.
        from pagejs import page_js
        pre = r"""
var REAL_CALLS = [], RESOLVE_ME = null, window = {}, location = {search: '', hash: ''};
var localStorage = {getItem() { return null; }};
window.fetch = (input) => {
  REAL_CALLS.push(input);
  if (input === 'api/me') return new Promise(r => { RESOLVE_ME = r; });
  return Promise.resolve({ok: true, clone() { return this; }, json: async () => ({})});
};
"""
        out = page_js(r"""(async () => {
          RESOLVE_ME({ok: true, clone() { return this; }, json: async () => ({user: {}, profiles: [{id: 1, role: 'owner'}]})});
          for (let i = 0; i < 10; i++) await Promise.resolve();
          const beforeEnd = REAL_CALLS.length;
          sgEarlyEnd();
          const left = sgEarlyEnd.left;
          await window.fetch('api/profiles/1/watch', {cache: 'no-store', credentials: 'same-origin', headers: {}});
          return {beforeEnd, afterEnd: REAL_CALLS.length, lastCall: REAL_CALLS.at(-1), left};
        })()""", ["early.js"], pre)
        self.assertIn("profiles/1/watch", out["left"])
        self.assertEqual(out["afterEnd"], out["beforeEnd"] + 1)
        self.assertEqual(out["lastCall"], "api/profiles/1/watch")

        out_late = page_js(r"""(async () => {
          sgEarlyEnd();
          RESOLVE_ME({ok: true, clone() { return this; }, json: async () => ({user: {}, profiles: [{id: 1, role: 'owner'}]})});
          for (let i = 0; i < 10; i++) await Promise.resolve();
          return {calls: REAL_CALLS};
        })()""", ["early.js"], pre)
        self.assertEqual(out_late["calls"], ["api/settings/user", "api/me"])

        with open(os.path.join(WWW, "js", "app.js"), encoding="utf-8") as f:
            app_js = f.read()
        self.assertIn('catch (e) { if (typeof sgEarlyEnd === "function") sgEarlyEnd(); emptyCard(', app_js)
        self.assertGreaterEqual(app_js.count("sgEarlyEnd()"), 4)

    def test_early_drops_failed_and_server_error_prefetches(self):
        # (#1321) a rejected early fetch (offline blip) or a 5xx response is dropped so boot retries once the server
        # is back; 4xx and 2xx responses stay cached for the first matching api() call.
        from pagejs import page_js
        pre = r"""
var REAL_CALLS = [], window = {}, location = {search: '', hash: ''};
var localStorage = {getItem() { return null; }};
var REPLIES = {
  'api/me': () => Promise.resolve({ok: true, status: 200, clone() { return this; }, json: async () => ({user: {}, profiles: [{id: 1, role: 'owner'}]})}),
  'api/profiles/1/watch': () => Promise.reject(new TypeError('offline')),
  'api/profiles/1/data': () => Promise.resolve({ok: false, status: 502}),
  'api/profiles/1/settings': () => Promise.resolve({ok: false, status: 500}),
  'api/profiles/1/latest/seen': () => Promise.resolve({ok: false, status: 404}),
  'api/explanations': () => Promise.resolve({ok: true, status: 200}),
};
window.fetch = (input) => {
  REAL_CALLS.push(input);
  const fn = REPLIES[input];
  return fn ? fn() : Promise.resolve({ok: true, status: 200, clone() { return this; }, json: async () => ({})});
};
"""
        out = page_js(r"""(async () => {
          for (let i = 0; i < 12; i++) await Promise.resolve();
          const before = REAL_CALLS.slice();
          const opts = {cache: 'no-store', credentials: 'same-origin', headers: {}};
          const got = {};
          for (const p of ['profiles/1/watch', 'profiles/1/data', 'profiles/1/settings', 'profiles/1/latest/seen', 'explanations']) {
            REPLIES['api/' + p] = () => Promise.resolve({ok: true, status: 200, retried: true});
            const r = await window.fetch('api/' + p, opts);
            got[p] = {status: r.status, retried: !!r.retried};
          }
          sgEarlyEnd();
          return {before, after: REAL_CALLS.slice(before.length), got, left: sgEarlyEnd.left};
        })()""", ["early.js"], pre)
        self.assertEqual(out["got"]["profiles/1/watch"], {"status": 200, "retried": True})
        self.assertEqual(out["got"]["profiles/1/data"], {"status": 200, "retried": True})
        self.assertEqual(out["got"]["profiles/1/settings"], {"status": 200, "retried": True})
        self.assertEqual(out["got"]["profiles/1/latest/seen"], {"status": 404, "retried": False})
        self.assertEqual(out["got"]["explanations"], {"status": 200, "retried": False})
        self.assertEqual(out["after"], ["api/profiles/1/watch", "api/profiles/1/data", "api/profiles/1/settings"])
        # what the page does without isn't asked for again: a failed answer is handed over as it is
        failed = page_js(r"""(async () => {
          REPLIES['api/explanations'] = () => Promise.resolve({ok: false, status: 500});
          REPLIES['api/lab-test-pages'] = () => Promise.reject(new TypeError('offline'));
          for (let i = 0; i < 12; i++) await Promise.resolve();
          const opts = {cache: 'no-store', credentials: 'same-origin', headers: {}}, got = [];
          for (const p of ['explanations', 'lab-test-pages']) got.push(await window.fetch('api/' + p, opts).then(r => r.status, e => e.name));
          return {got, asked: REAL_CALLS.filter(c => c === 'api/explanations' || c === 'api/lab-test-pages').length};
        })()""", ["early.js"], pre)
        self.assertEqual(failed, {"got": [500, "TypeError"], "asked": 2})

        pre_me = r"""
var REAL_CALLS = [], window = {}, location = {search: '', hash: ''};
var localStorage = {getItem() { return null; }};
var FIRST = true;
window.fetch = (input) => {
  REAL_CALLS.push(input);
  if (input === 'api/me' && FIRST) { FIRST = false; return Promise.resolve({ok: false, status: 502}); }
  return Promise.resolve({ok: true, status: 200, retried: true, clone() { return this; }, json: async () => ({})});
};
"""
        out_me = page_js(r"""(async () => {
          for (let i = 0; i < 12; i++) await Promise.resolve();
          const r = await window.fetch('api/me', {cache: 'no-store', credentials: 'same-origin', headers: {}});
          sgEarlyEnd();
          return {calls: REAL_CALLS, retried: !!r.retried, left: sgEarlyEnd.left};
        })()""", ["early.js"], pre_me)
        self.assertEqual(out_me["calls"], ["api/settings/user", "api/me", "api/me"])
        self.assertTrue(out_me["retried"])
        self.assertNotIn("me", out_me["left"])

    def test_a_late_me_answer_asks_for_the_records_once(self):
        # (#2014) the scripts already waiting for "me" when it answers: early.js asks for the profile's records before
        # it hands "me" over, so the boot takes those instead of asking again; the same when "me" answers first. What
        # nobody took is let go: its body cancelled, and only its (never one handed over).
        # weakened: fetch is a stand-in, so which answer comes first is exact; early_requests_check loads the real page
        from pagejs import page_js
        pre = r"""
var REAL_CALLS = [], CANCELLED = [], RESOLVE_ME = null, window = {}, location = {search: '', hash: ''};
var localStorage = {getItem() { return null; }};
var reply = (path, body, status = 200) => {
  const r = {ok: status < 400, status, body: {cancel: async () => { CANCELLED.push(path); }}, json: async () => body};
  r.clone = () => ({...r});
  return r;
};
window.fetch = input => {
  REAL_CALLS.push(input);
  if (input === 'api/me') return new Promise(r => { RESOLVE_ME = r; });
  return Promise.resolve(reply(input, {}));
};
var api = path => window.fetch('api/' + path, {cache: 'no-store', credentials: 'same-origin', headers: {}});
var ticks = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
var boot = async () => {   // app.js boot(), the asks alone
  const m = await api('me'), me = m.ok ? await m.json() : null;
  if (!me || me.user.must_change_pw || me.user.needs_two_factor) return {status: m.status};
  const pid = me.profiles[0].id;
  api('explanations'); api('lab-test-pages');
  await api(`profiles/${pid}/data`);
  for (const p of ['settings', 'watch', 'latest/seen', 'cycle', 'news']) await api(`profiles/${pid}/${p}`);
  return {status: m.status};
};
"""
        run = r"""(async () => {
          const me = reply('api/me', %s, %d), first = %s;
          await api('settings/user');
          if (first) { RESOLVE_ME(me); await ticks(); }
          const b = boot();
          await ticks();
          if (!first) RESOLVE_ME(me);
          const got = await b;
          sgEarlyEnd();
          await ticks();
          return {calls: REAL_CALLS, got, left: sgEarlyEnd.left, cancelled: CANCELLED};
        })()"""
        owner = "{user: {}, profiles: [{id: 7, role: 'owner'}]}"
        records = ["api/profiles/7/" + p for p in ("data", "settings", "watch", "latest/seen", "cycle", "news")]   # (news: owner OK 2026-12-22, #1321)
        for first in ("true", "false"):
            with self.subTest(me_answers_first=first):
                out = page_js(run % (owner, 200, first), ["early.js"], pre)
                self.assertEqual(sorted(out["calls"]),
                                 sorted(["api/settings/user", "api/me", "api/explanations", "api/lab-test-pages"] + records))
                self.assertEqual((out["got"], out["left"], out["cancelled"]), ({"status": 200}, [], []))
            for flag in ("must_change_pw", "needs_two_factor"):
                with self.subTest(me_answers_first=first, pending=flag):
                    out = page_js(run % ("{user: {%s: true}, profiles: [{id: 7, role: 'owner'}]}" % flag, 200, first), ["early.js"], pre)
                    self.assertEqual(out["calls"], ["api/settings/user", "api/me"])
        with self.subTest("me fails while the boot waits for it"):   # its own answer: no records asked, no second ask
            out = page_js(run % ("{}", 502, "false"), ["early.js"], pre)
            self.assertEqual((out["calls"], out["got"]), (["api/settings/user", "api/me"], {"status": 502}))
        with self.subTest("the boot stops after the records"):
            out = page_js(r"""(async () => {
              await api('settings/user');
              const m = api('me');
              RESOLVE_ME(reply('api/me', %s));
              await m; await api('profiles/7/data');
              const asked = REAL_CALLS.length;
              sgEarlyEnd();
              await ticks();
              return {cancelled: CANCELLED, more: REAL_CALLS.length - asked};
            })()""" % owner, ["early.js"], pre)
            self.assertEqual(sorted(out["cancelled"]), sorted(records[1:] + ["api/explanations", "api/lab-test-pages"]))
            self.assertEqual(out["more"], 0)

    def test_whats_new_and_the_workout_visits_are_asked_early(self):
        # (#1321) both read the records .../data puts together, so neither is asked before it answers; the visits only once
        # the settings, before or after the records, say there are workout rules; none after a refused .../data or one with
        # no records (204: the boot may open the guide). The page's own ask takes each, a failed one too: asked once
        # weakened: fetch is a stand-in, so which answer comes first is exact; early_requests_check loads the real page
        from pagejs import page_js
        pre = r"""
var CALLS = [], ANSWER = {}, window = {}, location = {search: '', hash: ''};
var localStorage = {getItem() { return null; }};
var reply = (body, status = 200) => { const r = {ok: status < 400, status, body: {cancel: async () => {}}, json: async () => body}; r.clone = () => ({...r}); return r; };
window.fetch = input => { CALLS.push(input); return new Promise(ok => { ANSWER[input] = ok; }); };
var ticks = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };
var later = () => CALLS.filter(c => /news|visit-workouts/.test(c));
"""
        run = r"""(async () => {
          ANSWER['api/me'](reply({user: {}, profiles: [{id: 7, role: 'viewer'}]}));
          await ticks();
          const seen = [later()];
          for (const [part, body, status] of %s) { ANSWER['api/profiles/7/' + part](reply(body, status)); await ticks(); seen.push(later()); }
          const asked = later(), took = [];
          for (const path of asked) {
            ANSWER[path](reply({}, 502));
            await ticks();
            took.push((await window.fetch(path, {cache: 'no-store', credentials: 'same-origin', headers: {}})).status);
          }
          return {seen, took, again: later().length - asked.length};
        })()"""
        news, visits = "api/profiles/7/news", "api/profiles/7/visit-workouts"
        rules, none = '["settings", {visitWorkouts: [{match: "physical therapy"}]}, 200]', '["settings", {visitWorkouts: []}, 200]'
        for steps, want in ((f'[["data", {{}}, 200], {rules}]', [[], [news], [news, visits]]),
                            (f'[{rules}, ["data", {{}}, 200]]', [[], [], [news, visits]]),
                            (f'[["data", {{}}, 200], {none}]', [[], [news], [news]]),
                            (f'[{rules}, ["data", {{}}, 502]]', [[], [], []]),
                            (f'[{rules}, ["data", null, 204]]', [[], [], []]),
                            (f'[["data", {{}}, 200], ["settings", {{}}, 502]]', [[], [news], [news]])):
            with self.subTest(steps):
                self.assertEqual(page_js(run % steps, ["early.js"], pre), {"seen": want, "took": [502] * len(want[-1]), "again": 0})

    def test_save_before_restore_leaves_saved_view_alone(self):
        # (#1968) clicking a tab while the page loads can call save() before restore() has read ht-state:<profile>
        from pagejs import page_js
        pre = r"""
var STORE = new Map();
var localStorage = {
  getItem: k => STORE.has(k) ? STORE.get(k) : null,
  setItem: (k, v) => STORE.set(k, String(v)),
  removeItem: k => STORE.delete(k),
};
var stub = () => ({append() {}, after() {}, before() {}, close() {}, addEventListener() {}, setAttribute() {}, style: {}, dataset: {}, classList: {add() {}, toggle() {}}});
var el = stub, menuSheet = () => {}, phoneSheet = stub, openDialog = () => {}, SgNav = {menu: () => ({})};
var PHONE = {matches: false, addEventListener() {}}, matchMedia = () => PHONE, addEventListener = () => {};
var MutationObserver = function() { this.observe = () => {}; };
var CATS = [{k: 'lab'}], savedCats = s => new Set(s && s.cats || ['lab']), zParse = () => NaN, labNameShown = n => n;
var document = {addEventListener() {}, fonts: {addEventListener() {}}, querySelector: () => null, querySelectorAll: () => []};
var $ = stub;
"""
        out = page_js(r"""(() => {
          PROFILE = {id: 1};
          const saved = JSON.stringify({tab: 'labs', preset: '1y', v: 2});
          localStorage.setItem('ht-state:1', saved);
          state.tab = 'medications';
          state.preset = '2y';
          save();
          const kept = localStorage.getItem('ht-state:1');
          restore();
          const restored = [state.tab, state.preset];
          state.tab = 'timeline';
          save();
          const after = JSON.parse(localStorage.getItem('ht-state:1'));
          return {kept: kept === saved, restored, afterTab: after.tab, afterPreset: after.preset};
        })()""", ["core.js"], pre)
        self.assertTrue(out["kept"], "save() before restore() must not overwrite the saved view")
        self.assertEqual(out["restored"], ["labs", "1y"])
        self.assertEqual((out["afterTab"], out["afterPreset"]), ("timeline", "1y"))

        empty = page_js(r"""(() => {
          PROFILE = {id: 2};
          save();
          const before = localStorage.getItem('ht-state:2');
          restore();
          state.tab = 'health';
          save();
          const after = JSON.parse(localStorage.getItem('ht-state:2'));
          return {before, afterTab: after && after.tab};
        })()""", ["core.js"], pre)
        self.assertIsNone(empty["before"], "save() before restore() must write nothing when no view is saved")
        self.assertEqual(empty["afterTab"], "health", "save() after restore() works even with no prior saved view")

    # core.js alone in node, with a localStorage: what restore() and the period need of the page (#1968)
    PERIOD_PAGE = r"""
var STORE = new Map();
var localStorage = {
  getItem: k => STORE.has(k) ? STORE.get(k) : null,
  setItem: (k, v) => STORE.set(k, String(v)),
  removeItem: k => STORE.delete(k),
};
var stub = () => ({append() {}, after() {}, before() {}, close() {}, addEventListener() {}, setAttribute() {}, style: {}, dataset: {}, classList: {add() {}, toggle() {}}});
var el = stub, menuSheet = () => {}, phoneSheet = stub, openDialog = () => {}, SgNav = {menu: () => ({})};
var PHONE = {matches: false, addEventListener() {}}, matchMedia = () => PHONE, addEventListener = () => {};
var MutationObserver = function() { this.observe = () => {}; };
var CATS = [{k: 'lab'}], savedCats = s => new Set(s && s.cats || ['lab']), zParse = () => NaN, labNameShown = n => n;
var document = {addEventListener() {}, fonts: {addEventListener() {}}, querySelector: () => null, querySelectorAll: () => []};
var $ = stub;
"""

    def test_period_picked_before_restore_is_kept(self):
        # (#1968) picking a period before restore() runs must not be overwritten when restore() reads the old saved view
        from pagejs import page_js
        pre = self.PERIOD_PAGE
        out = page_js(r"""(() => {
          renderAll = () => save();
          PROFILE = {id: 1};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          const saved = JSON.stringify({tab: 'labs', preset: '1y', v: 2});
          localStorage.setItem('ht-state:1', saved);
          applyPreset('90d');
          const kept = localStorage.getItem('ht-state:1') === saved;
          restore();
          const after = JSON.parse(localStorage.getItem('ht-state:1'));
          return {kept, tab: state.tab, preset: state.preset, savedTab: after.tab, savedPreset: after.preset};
        })()""", ["core.js"], pre)
        self.assertEqual(out, {"kept": True, "tab": "labs", "preset": "90d", "savedTab": "labs", "savedPreset": "90d"})

        same_default = page_js(r"""(() => {
          renderAll = () => save();
          PROFILE = {id: 2};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          localStorage.setItem('ht-state:2', JSON.stringify({tab: 'labs', preset: '1y', v: 2}));
          applyPreset('2y');
          restore();
          return {preset: state.preset, savedPreset: JSON.parse(localStorage.getItem('ht-state:2')).preset};
        })()""", ["core.js"], pre)
        self.assertEqual(same_default, {"preset": "2y", "savedPreset": "2y"})

        custom = page_js(r"""(() => {
          renderAll = () => save();
          PROFILE = {id: 3};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          localStorage.setItem('ht-state:3', JSON.stringify({tab: 'labs', preset: '1y', v: 2}));
          setRange(1710000000000, 1720000000000, true);
          restore();
          const after = JSON.parse(localStorage.getItem('ht-state:3'));
          return {preset: state.preset, from: state.from, to: state.to, savedPreset: after.preset, savedFrom: after.from, savedTo: after.to};
        })()""", ["core.js"], pre)
        self.assertEqual(custom, {"preset": "custom", "from": 1710000000000, "to": 1720000000000,
                                  "savedPreset": "custom", "savedFrom": 1710000000000, "savedTo": 1720000000000})

        empty = page_js(r"""(() => {
          renderAll = () => save();
          PROFILE = {id: 4};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          applyPreset('90d');
          const before = localStorage.getItem('ht-state:4');
          restore();
          const after = JSON.parse(localStorage.getItem('ht-state:4') || 'null');
          return {before, preset: state.preset, savedPreset: after && after.preset};
        })()""", ["core.js"], pre)
        self.assertEqual(empty, {"before": None, "preset": "90d", "savedPreset": "90d"})

        visit = page_js(r"""(() => {
          renderAll = () => save();
          PROFILE = {id: 5};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          localStorage.setItem('ht-state:5', JSON.stringify({tab: 'labs', preset: '1y', v: 2}));
          periodVisit('all');
          restore();
          return state.preset;
        })()""", ["core.js"], pre)
        self.assertEqual(visit, "1y")

    def test_a_tiles_period_is_for_the_tab_it_opens(self):
        # the Overview's sleep tile opens Body and activity at 30 days: the period picked stays the one saved, and is back on another tab
        from pagejs import page_js
        run = lambda start, then="": page_js(r"""(() => {   // noqa: E731
          renderAll = () => save();
          PROFILE = {id: 8};
          state.min = 1700000000000; state.max = state.last = 1730000000000; stateRestored = true;
          START; save();
          const was = [state.preset, state.from, state.to, lastPeriod], saved = () => JSON.parse(localStorage.getItem('ht-state:8')).preset;
          periodVisit('30d', 'health'); state.tab = 'health'; periodLeave('health'); save();
          const there = [state.preset, saved()];
          THEN; periodLeave('labs'); state.tab = 'labs'; save();
          return {there, back: JSON.stringify([state.preset, state.from, state.to, lastPeriod]) === JSON.stringify(was), preset: state.preset, saved: saved()};
        })()""".replace("START", start).replace("THEN", then), ["core.js"], self.PERIOD_PAGE)
        self.assertEqual(run("setPeriod('2y')"), {"there": ["30d", "2y"], "back": True, "preset": "2y", "saved": "2y"})
        self.assertEqual(run("setRange(1710000000000, 1720000000000)"), {"there": ["30d", "custom"], "back": True, "preset": "custom", "saved": "custom"})
        # one picked there is the person's own, on every tab
        self.assertEqual(run("setPeriod('2y')", "applyPreset('90d')"), {"there": ["30d", "2y"], "back": False, "preset": "90d", "saved": "90d"})
        with open(os.path.join(WWW, "js", "overview.js"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(re.findall(r"\bsetPeriod\((.*?)\);", page), ["ovSpanPeriod()"], "only a lab's row, which opens Labs, sets the period kept")

    def test_the_only_lab_on_file_is_charted(self):
        # Labs' Chart with nothing chosen and none of the default labs on file: the one lab there is; of several, none is guessed
        from pagejs import page_js
        start = lambda *labs: page_js("(() => { CFG.trends = {views: [], defaultLabs: ['Hemoglobin']}; SERIES = %s; return [...startLabs()]; })()"   # noqa: E731
                                      % json.dumps([{"name": n, "watch": w, "pts": [[]] if n != "Rubella IgG" else []} for n, w in labs]), ["core.js"], self.PERIOD_PAGE + "var SERIES, CFG = {};")
        self.assertEqual(start(("Potassium", False), ("Rubella IgG", False), ("Steps", True)), ["Potassium"])
        self.assertEqual(start(("Potassium", False), ("Sodium", False)), [])
        self.assertEqual(start(("Potassium", False), ("Hemoglobin", False)), ["Hemoglobin"])
        self.assertEqual(start(("Steps", True),), [])

    def test_reset_after_custom_dates_picked_before_restore(self):
        # (#1968) custom dates picked while the page loads: Reset goes back to the saved period, and its button says so
        from pagejs import page_js
        run = lambda pid, saved: page_js(r"""(() => {   // noqa: E731
          renderAll = () => save();
          $ = () => Object.assign(stub(), {checkVisibility: () => true, focus() {}});
          PROFILE = {id: PID};
          state.min = 1700000000000;
          state.max = 1730000000000;
          state.last = state.max;
          localStorage.setItem('ht-state:PID', JSON.stringify(SAVED));
          setRange(1710000000000, 1720000000000, true);
          restore();
          const picked = [state.preset, state.from, state.to], words = backWords();
          periodBack();
          return {picked, words, preset: state.preset, days: Math.round((state.to - state.from) / DAY),
            saved: JSON.parse(localStorage.getItem('ht-state:PID')).preset};
        })()""".replace("PID", str(pid)).replace("SAVED", json.dumps(saved)), ["core.js"], self.PERIOD_PAGE)
        picked = ["custom", 1710000000000, 1720000000000]
        self.assertEqual(run(6, {"tab": "labs", "preset": "1y", "v": 2}),
                         {"picked": picked, "words": "Back to the last year", "preset": "1y", "days": 365, "saved": "1y"})
        # saved custom dates name no period to go back to: the page's first, 2 years
        self.assertEqual(run(7, {"tab": "labs", "preset": "custom", "from": 1705000000000, "to": 1706000000000, "v": 2}),
                         {"picked": picked, "words": "Back to the last 2 years", "preset": "2y", "days": 730, "saved": "2y"})

    def test_worker_keeps_every_app_file_and_nothing_from_the_api(self):
        with open(os.path.join(WWW, "sw.js"), encoding="utf-8") as f:
            sw = f.read()
        listed = set(json.loads("[" + re.search(r"const FILES = \[(.*?)\];", sw, re.S).group(1).strip().rstrip(",") + "]"))
        have = {p + ".html" for p in PAGES} | {"", "manifest.webmanifest"}
        for sub in ("css", "js"):
            have |= {f"{sub}/{n}" for n in os.listdir(os.path.join(WWW, sub))}
        have |= {f"icons/{n}" for n in os.listdir(os.path.join(WWW, "icons")) if not n.endswith(".txt")}   # not Lucide's licence (#257)
        self.assertIn("icons/sprite.svg", have)
        have |= {f"fonts/{n}" for n in os.listdir(os.path.join(WWW, "fonts")) if n.endswith(".woff2")}   # not the licences
        have.discard("js/connect-return.js")   # only for where a connected source's sign-in comes back, never offline
        self.assertEqual(listed, have, "sw.js FILES lists every page, style, script, font and icon in www/")
        self.assertFalse(any(f.startswith("api/") or "connect-return" in f for f in listed))
        # requests it answers are only the app's own files: never /api/, documents or connect/return. The API's one
        # mention is its route around the worker, to the network (#453)
        self.assertIn("if (path == null) return;", sw)
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", sw, flags=re.S)
        route = 'e.addRoutes({condition: {urlPattern: new URLPattern({pathname: SCOPE.pathname + "api/*"})}, source: "network"})'
        self.assertIn(route, code)
        self.assertNotIn("api/", code.replace(route, ""))
        # it never writes the offline records' cache (the page does, only when turned on)
        self.assertNotIn("sanguity-offline", re.sub(r"/\*.*?\*/|//[^\n]*", "", sw, flags=re.S))

    def test_every_app_file_is_utf8(self):
        # #248: the pages say they're UTF-8 and are sent as such, so a byte of another encoding (a Windows-1252 "…",
        # 0x85) shows as a garbled character. Every file under www/ but the images and fonts decodes.
        bad = []
        for root, _, files in os.walk(WWW):
            for n in files:
                if n.endswith((".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp", ".woff2")):
                    continue
                path = os.path.join(root, n)
                with open(path, "rb") as f:
                    data = f.read()
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError as e:
                    bad.append(f"{os.path.relpath(path, ROOT)}: byte {data[e.start]:#04x} at {e.start}")
        self.assertEqual(bad, [], "files under www/ that aren't valid UTF-8")

    def test_the_offline_copy_knows_the_persons_own_settings(self):
        # #428: the records page offline answers settings/user from the copy, and a profile's settings saved on Settings
        # give the copy the person's own: pwa.js names them (SgOffline.mine), so they must be the server's of scope "user"
        with open(os.path.join(WWW, "js", "pwa.js"), encoding="utf-8") as f:
            mine = json.loads(re.search(r"const MINE = (\[[^\]]*\]);", f.read()).group(1))
        sys.path.insert(0, ROOT)
        from server import settings
        # (documents 5, #1402: one kept by profile, documents.views, is each profile's own, never copied across; owner OK 2026-12-18)
        self.assertEqual(sorted(mine), sorted(k for k, d in settings.SETTINGS.items() if d.scope == "user" and not d.by_profile))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
    def test_profile_initials_skip_punctuation(self):
        # (#1974) "Demo (fictional)" showed "D(" when the switcher took the first character of each word as typed
        with open(os.path.join(WWW, "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        self.assertIn('"data-i": profileInitials(p.name)', nav)
        m = re.search(r"function profileInitials\(name\) \{.*?\n\}", nav, re.S)
        self.assertIsNotNone(m, "profileInitials helper missing from www/js/nav.js")
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            util = f.read()
        bidi = re.search(r"const BIDI_CONTROLS = [^\n]+;", util).group(0)
        plain = re.search(r"const plainText = [^\n]+;", util).group(0)
        cases = [
            ("Demo (fictional)", "DF"),
            ("Alice Smith", "AS"),
            ("Alice", "A"),
            ("Alice Marie Smith", "AS"),
            ('"Alice" (Smith)', "AS"),
            ("“Alice” ‘Smith’", "AS"),
            ("Jean-Luc Picard", "JP"),
            ("- Alice -", "A"),
            ("Demo - (fictional)", "DF"),
            ("(Demo)", "D"),
            ("Mary-Jane", "M"),
            ("O'Brien", "O"),
            ("() — ...", "?"),
            ("", "?"),
            ("   ", "?"),
            ("Person 2", "P2"),
            ("😀 Alex", "A"),
            ("Élodie Åberg", "ÉÅ"),
            ("\u202eDemo (fictional)", "DF"),
        ]
        script = f"{bidi}\n{plain}\n{m.group(0)}\nconsole.log(JSON.stringify({json.dumps([c[0] for c in cases])}.map(profileInitials)));"
        r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got, [c[1] for c in cases], list(zip(cases, got)))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
    def test_profile_initials_all_emoji(self):
        # (#1974) an all-emoji name showed "?" instead of its emoji
        with open(os.path.join(WWW, "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        m = re.search(r"function profileInitials\(name\) \{.*?\n\}", nav, re.S)
        self.assertIsNotNone(m, "profileInitials helper missing from www/js/nav.js")
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            util = f.read()
        bidi = re.search(r"const BIDI_CONTROLS = [^\n]+;", util).group(0)
        plain = re.search(r"const plainText = [^\n]+;", util).group(0)
        cases = [
            ("😀", "😀"),
            ("🩺 ❤️", "🩺"),
            ("👨‍👩‍👧‍👦", "👨‍👩‍👧‍👦"),
            ("👍🏽", "👍🏽"),
            ("🇺🇸", "🇺🇸"),
            ("() 😀", "😀"),
            ("\u202e😀", "😀"),
        ]
        script = f"{bidi}\n{plain}\n{m.group(0)}\nconsole.log(JSON.stringify({json.dumps([c[0] for c in cases])}.map(profileInitials)));"
        r = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        self.assertEqual(got, [c[1] for c in cases], list(zip(cases, got)))

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: runs the page's own JS in node; skipped only off CI, where node may be missing (in CI a missing node fails)
    def test_el_leaves_direction_controls_out_of_a_tooltip_as_of_every_other_said_word(self):
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            util = f.read()
        src = util[util.index("const BIDI_CONTROLS"):util.index("/* the background to a part of a page")]
        script = """
        const mk = t => ({a: {}, setAttribute(k, v) { this.a[k] = String(v); }, addEventListener() {}, append() {}, style: {},
                          set textContent(v) { this.t = v; }});
        const document = {createElement: mk, createElementNS: (n, t) => mk(t), createTextNode: t => ({nodeType: 3, t})};
        const el = new Function("document", process.argv[1] + ";return el")(document);
        const s = "Glucose \u202elamron", e = el("th", {"data-tip": s, "aria-label": s, title: s, text: s});
        console.log(JSON.stringify([e.t, e.a.title, e.a["aria-label"], e.a["data-tip"]]));"""
        r = subprocess.run(["node", "-e", script, src], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), ["Glucose lamron"] * 4)

    def test_me_says_when_the_sign_in_ends(self):
        self.assertEqual(self.served["login"], 200)
        me = self.served["me"]
        self.assertEqual(me["status"], 200)
        self.assertEqual(me["cache"], "no-store")
        import time
        self.assertEqual(me["body"]["https_address"], "https://sanguity.example.test:8443", "for installing from a plain-HTTP page")
        ends = me["body"]["session_ends"]
        self.assertTrue(time.time() < ends <= time.time() + 12 * 3600 + 60, "12 hours without a second factor")


# app.js's boot, whole, over a page where every global it names and isn't given here is a stub that takes anything.
# ANSWER: a path's last part -> its status (0: the network failed; "held": no answer yet), or a list of them, one an ask; NODES: what el() made
APP = r"""
var ANY = new Proxy(function () {}, {get: (t, k) => k === Symbol.toPrimitive ? () => "" : k === Symbol.iterator ? function* () {} : k === "then" ? undefined : ANY,
  apply: () => ANY, construct: () => ANY, set: () => true});
Object.setPrototypeOf(globalThis, new Proxy({}, {has: (t, k) => typeof k === "string", get: (t, k) => typeof k !== "string" ? undefined : k in t ? t[k] : ANY}));
$ = () => ANY;
var ANSWER = {}, ASKED = [], NODES = [], CARD = [], LATER = [], DREW = 0, THEMED = 0, HAD = {};
var el = (tag, attrs, ...kids) => { const x = {tag, attrs: attrs || {}, kids: kids.flat().filter(k => k != null), text: () => (attrs?.text || "") + x.kids.map(k => typeof k === "string" ? k : k.text()).join(""),
  gone: false, remove() { x.gone = true; }, replaceChildren(...k) { x.kids = k.flat().filter(c => c != null); }}; NODES.push(x); return x; };
var setTimeout = (f, ms) => { LATER.push([ms, f]); return LATER.length; }, clearTimeout = n => { if (LATER[n - 1]) LATER[n - 1][1] = () => {}; };
var location = {search: "", hash: "", pathname: "/", replace(u) { HAD.went = u; }, reload() { HAD.reloaded = true; }};
var SgNav = {TABS: ["overview", "health"], profiles: () => 1, layout: () => ({order: ["overview", "health"], hidden: new Set()}), fit() {}, synced() {}};
var CFG = {visitWorkouts: []}, DATA = null, WATCH = null, EV = [], MEDS = [], PROFILE = null, ME = null, RANGES_LOST = false, RANGES_USED = 0, OFFLINE = {on: false};
var state = {tab: "overview", preset: "2y", sel: new Set(["Hemoglobin"]), from: 0, to: 1}, TAB_ALIAS = {}, LABS_VIEWS = [];
document.getElementById = id => NODES.find(n => n.attrs.id === id && !n.gone) || null; document.querySelector = q => q === 'main' ? {prepend() {}, before() {}, replaceChildren() {}, childNodes: []} : null; document.querySelectorAll = () => [];
var applySettings = s => { HAD.settings = s; }, applyTheme = () => { THEMED++; }, renderOverview = () => { DREW++; };
var drawerHolds = () => false, drawerStale = () => false, catsKept = null, sgConnected = () => false, present = (...k) => k.flat().filter(x => x != null);
var keepFocus = f => f(), sgEarlyEnd = () => {}, drawer = {classList: {contains: () => false}}, medCostsArrive = () => null;
var storeRecords = d => { DATA = d; }, datesReady = async () => {}, hAsk = async () => {}, newsLoad = () => load("news"), ltSeenLoad = () => load("seen"), explainLoad = () => load("explanations"), cycleLoad = () => load("cycle");
var load = async p => { try { return await api(p); } catch (e) {} };
var api = p => { const k = p.split("/").at(-1); ASKED.push(k); let s = ANSWER[k] ?? 200; if (Array.isArray(s)) s = s.length > 1 ? s.shift() : s[0];
  if (s === 0) return Promise.reject(new TypeError("Failed to fetch"));
  const r = {ok: s < 400, status: s, statusText: "Failed", json: async () => k === "me" ? {user: {username: "robin"}, profiles: [{id: 1, name: "Robin", role: "owner"}]}
    : k === "data" ? {imports: {1: {}}, events: [], labs: [], journal: []} : k === "settings" ? {theme: "dark"} : {metrics: []}};
  return s === "held" ? new Promise(ok => { HAD.letGo = () => ok({...r, ok: true, status: 200}); }) : Promise.resolve(r); };
var turns = async (n = 300) => { for (let i = 0; i < n; i++) await 0; };
"""


def records_page(answer, then="return {}", files=("app.js",)):
    """the records page started with ANSWER; then: what to do and give back once it's settled"""
    from pagejs import page_js
    return page_js("(async () => { await turns(); " + then + " })()", files, APP + "ANSWER = " + json.dumps(answer) + ";")


class RecordsPageStart(unittest.TestCase):
    """The records page as it starts, when some of what it asks for fails, is slow, or the server can't be reached"""
    MISS = "NODES.filter(n => n.attrs.id === 'missedSay' && !n.gone).map(n => n.text())"

    def test_settings_not_loaded_are_said_and_asked_for_twice(self):
        out = records_page({"settings": 500}, "return {asked: ASKED.filter(k => k === 'settings').length, RANGES_LOST, THEMED, DREW, said: %s}" % self.MISS)
        self.assertEqual(out, {"asked": 2, "RANGES_LOST": True, "THEMED": 0, "DREW": 1, "said": [
            "Your settings couldn't be loaded, so your own ranges, milestones, names and units aren't used. Try again"]})
        for answer in ({}, {"settings": [500, 200]}):   # loaded, or loaded when asked again: nothing said
            with self.subTest(answer):
                out = records_page(answer, "return {RANGES_LOST, THEMED, had: HAD.settings, said: %s}" % self.MISS)
                self.assertEqual(out, {"RANGES_LOST": False, "THEMED": 1, "had": {"theme": "dark"}, "said": []})

    def test_nothing_is_said_to_be_in_range_without_the_settings(self):
        from pagejs import page_js
        run = """(() => { useDates("UTC", "mdy"); Date.now = () => Date.parse("2026-12-18T12:00:00Z"); RANGES_LOST = true;
          const draw = Date.parse("2026-11-18T09:00:00Z");
          SERIES.push({name: "Fictional lab", pts: [Object.assign([draw, 11, null, null, "", "11"], {ts: draw})]});
          return [drawFinding(draw), drawFinding(draw, {flags: ["", "H"]}), labsOutWords(12, 0, 0, () => "at its latest result"), labsOutWords(12, 3, 0, () => "at their latest results"),
            drawFinding(draw, {flags: ["", "A"]})]; })()"""
        unsaid, more = "Whether %s is outside its reference range can't be said: your own ranges couldn't be loaded", "; your own ranges couldn't be loaded, so there may be more"
        self.assertEqual(page_js(run, ["dates.js", "ranges.js", "lab-ledger.js"], "var DAY = 864e5, SERIES = [];"),
                         [unsaid % "anything from the Nov 18 draw", "1 of 2 results from the Nov 18 draw is outside its reference range" + more, unsaid % "any of the 12 labs",
                          "3 of 12 labs are outside their reference range at their latest results" + more, unsaid % "anything from the Nov 18 draw" + "; 1 is flagged on its report"])

    def test_one_labs_words_without_the_settings_say_only_what_its_reports_do(self):
        from pagejs import page_js
        run = """(() => { useDates("UTC", "mdy"); RANGES_LOST = true;
          const at = ([lo, hi, flag], i) => Object.assign([0, 11, lo, hi, flag, "11"], {ts: Date.parse("2026-0" + (i + 1) + "-18T09:00:00Z")});
          const say = (...rs) => { const pts = rs.map(at); return labFinding({name: "Fictional lab", unit: "g/dL", pts}, pts); };
          const none = [null, null, ""], within = [10, 12, ""], high = [1, 2, "H"];
          return [say(none), say(within, none), say(none, within), say(within, within), say(none, high, within), say(none, high)]; })()"""
        latest = "Whether Fictional lab at its latest result is outside its reference range can't be said: your own ranges couldn't be loaded"
        self.assertEqual(page_js(run, ["dates.js", "ranges.js", "lab-ledger.js"], "var DAY = 864e5, nice = n => n, SERIES = [];"),
                         [latest, latest, "Fictional lab: 1 of the 2 results in this period came with no reference range; your own ranges couldn't be loaded",
                          "Fictional lab stayed within its reference range over this period",
                          "Fictional lab has been within its reference range since March 2026, after 1 result outside it in this period; your own ranges couldn't be loaded, so there may be more",
                          "Fictional lab is High at 11 g/dL, as of Feb 18, 2026"])

    def test_the_timeline_and_latest_say_what_is_known_without_the_settings(self):
        from pagejs import page_js
        cut = {}
        for name, a, b in (("timeline.js", "  const out = !res ? null", "  const more = said"), ("latest.js", "f.flagged && !f.q ? ", " : \"No lab matches these filters")):
            with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                src = f.read()
            cut[name] = src[src.index(a):src.index(b, src.index(a))]
        run = "[[0, 'its'], [2, 'their']].map(([abn, its]) => { const res = 9, what = 'result', odd = ''; " + cut["timeline.js"] + " return out; }).concat(['new', 'latest'].map(show => { const f = {flagged: true}, unsure = []; return " + cut["latest.js"] + " : ''; }))"
        lost = "can't be said: your own ranges couldn't be loaded."
        self.assertEqual(page_js("(RANGES_LOST = true, " + run + ")", ["dates.js", "ranges.js"], "var tlN = (n, w) => n + ' ' + w + 's';"),
                         ["Whether any result is outside its reference range " + lost, "2 of 9 results are outside their reference range; your own ranges couldn't be loaded, so there may be more.",
                          "Whether any lab's new result in this period is outside its reference range " + lost, "Whether any lab's latest result in this period is outside its reference range " + lost])

    def test_a_view_isnt_saved_while_the_settings_are_missing(self):
        from pagejs import page_js
        out = page_js("""(() => { PROFILE = {id: 1};
          const saved = JSON.stringify({tab: 'labs', preset: 'm0', v: 2});
          localStorage.setItem('ht-state:1', saved);
          restore(); setPeriod(state.preset); save();
          return [state.preset, localStorage.getItem('ht-state:1') === saved]; })()""", ["core.js"],
                      Pwa.PERIOD_PAGE + "var RANGES_LOST = true, CFG = {milestones: []};")
        self.assertEqual(out, ["all", True])

    def test_workouts_without_a_workout_rule_print_no_null(self):
        out = records_page({}, "ckCalendar = () => el('svg'); return hWorkouts([{t: 5 * 864e5, name: 'run', min: 40}], 0, 9 * 864e5, 'over 9 days').map(n => n === null ? null : n.tag)", ["health.js"])
        self.assertTrue(out)
        self.assertNotIn(None, out)

    def test_a_phones_data_isnt_said_to_come_from_one_phones_app(self):
        for name in ("health.js", "drawer.js"):   # (an iPhone's comes from Apple Health)
            with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                self.assertNotIn("via Health Connect", f.read(), name)

    def test_watch_data_or_cycle_not_loaded_isnt_none(self):
        watch = "The watch data couldn't be loaded, so readings from a phone, watch or scale are missing here. Try again"
        cycle = "Cycle tracking, where it's on, couldn't be loaded. Try again"
        empty = "emptyState = (what, next) => ({what, next: next && [next.text, next.href || null]}); $ = () => ({childNodes: [], classList: ANY, replaceChildren() {}, append(x) { EMPTY ||= x; }}); var EMPTY = null; try { renderHealth(); } catch (e) {}"
        files = ["health.js", "cycle.js", "app.js"]
        for answer, says, card in (({"watch": 500}, [watch], ["The watch data couldn't be loaded.", ["Try again", None]]), ({"watch": 0}, [watch], None),
                                   ({"cycle": 502}, [cycle], None), ({"cycle": 404}, [], None),   # (the demo's)
                                   ({"watch": 204}, [], ["Steps, sleep, heart rate and weight from a phone, watch or smart scale appear here once a phone sends them.",
                                                         ["Connect a phone", "sources.html?profile=1#phone"]])):
            with self.subTest(answer):
                out = records_page(answer, "const said = %s; canEdit = () => true; %s return [said, EMPTY && [EMPTY.what, EMPTY.next]]" % (self.MISS, empty), files)
                self.assertEqual(out[0], says)
                if card:
                    self.assertEqual(out[1], card)
        # read again (an import saved): there now, no longer said
        out = records_page({"watch": [500, 500, 200]}, "ANSWER.watch = 200; await recordsAgain(DATA); await turns(); return %s" % self.MISS, files)
        self.assertEqual(out, [])

    def test_loading_is_said_and_the_page_isnt_held_by_what_it_can_do_without(self):
        run = """const line = () => NODES.some(n => !n.gone && n.text() === 'Loading your records…'), after = async ms => { LATER.filter(x => x[0] === ms).forEach(x => x[1]()); await turns(); };
          const got = []; await after(400); got.push([line(), DREW]); await after(2000); got.push([line(), DREW]); HAD.letGo(); await turns(); got.push([line(), DREW]); return got;"""
        self.assertEqual(records_page({"watch": "held"}, run), [[True, 0], [True, 0], [False, 1]], "said until what must be there is in")
        for part in ("news", "seen", "explanations"):
            with self.subTest(part):
                self.assertEqual(records_page({part: "held"}, run), [[True, 0], [False, 1], [False, 2]], "drawn without it after 2 s, and again with it")
        self.assertEqual(records_page({}, "LATER.forEach(x => x[1]()); await turns(); return [DREW, NODES.filter(n => /^Loading/.test(n.text())).length]"), [1, 0], "all in at once: drawn once, nothing said")


# offline.js or offline-page.js over a page: SERVER: a path's last part -> its status (0: no answer), COPY: the device's kept copy, or null
AWAY_PAGE = r"""
class Request {}
class Response { constructor(body, {status = 200, headers = {}} = {}) { Object.assign(this, {body, status, ok: status < 400, headers: {get: k => headers[k] || null}}); }
  clone() { return this; } async json() { return JSON.parse(this.body); } async text() { return this.body; } }
var SERVER = {}, COPY = null, HAD = {reloads: 0, banner: []}, TICKS = [], SAID = [];
var CLASSES = new Set(), window = {fetch: async u => { const s = SERVER[String(u).split("/").at(-1)] ?? 200; if (s === 0) throw new TypeError("Failed to fetch");
  return new Response(JSON.stringify({user: {username: "robin"}, profiles: []}), {status: s}); }};
var location = {href: "https://sanguity.example.test/", origin: "https://sanguity.example.test", reload() { HAD.reloads++; }};
var setInterval = f => TICKS.push(f), setTimeout = (f, ms) => { if (!ms) f(); }, clearTimeout = () => {}, addEventListener = () => {}, MutationObserver = function () { this.observe = () => {}; };
var node = () => ({before(x) { HAD.banner.push(x); }, prepend(x) { HAD.banner.push(x); }, classList: {add() {}, remove() {}}, hidden: false});
var MAIN = node(), document = {title: "Settings · Sanguity", hidden: false, addEventListener() {}, getElementById: () => null, querySelectorAll: () => [], querySelector: q => q === "main" ? MAIN : null, createTextNode: t => ({data: t, text: () => t}),
  body: {classList: {contains: c => CLASSES.has(c), add: c => CLASSES.add(c), remove: c => CLASSES.delete(c)}}};
var el = (tag, attrs, ...kids) => { const x = {tag, attrs: attrs || {}, kids: kids.flat().filter(k => k != null), isConnected: false, replaceChildren(...k) { x.kids = k; }, remove() { HAD.banner = HAD.banner.filter(b => b !== x); },
  text: () => (attrs?.text || "") + x.kids.map(k => typeof k === "string" ? k : k.text()).join("")}; return x; };
var SgOffline = {base: new URL("https://sanguity.example.test/"), on: () => !!COPY, load: async () => COPY, down: r => r.status >= 502 && r.status <= 504, mine: s => s, drop: async () => {}, still: async () => {}, forget() {}, save: async () => {}};
var background = o => o, plainText = s => s, fmtDT = () => "Dec 20, 2026", datesReady = async () => {}, sgSignedOut = () => {}, putRows = () => [];
var turns = async (n = 300) => { for (let i = 0; i < n; i++) await 0; }, get = p => window.fetch("api/" + p, {}).then(r => r.status, e => e.message);
"""


def away_page(run, files=("offline.js",)):
    from pagejs import page_js
    return page_js("(async () => { " + run + " })()", files, AWAY_PAGE)


class ServerAway(unittest.TestCase):
    """A server that's off or restarting behind a proxy, which answers 502, 503 or 504 for it, is one that can't be reached"""

    def test_the_kept_copy_opens_and_stays_until_the_server_is_back(self):
        kept = 'COPY = {profile: {id: 1, name: "Robin", role: "owner"}, user: "robin", ends: 9e9, loaded: 0, data: "{}", settings: "{}"};'
        for status in (0, 502, 503, 504):
            with self.subTest(status):
                out = away_page(kept + "SERVER.me = SERVER.user = %d; const user = await get('settings/user'), me = await (await window.fetch('api/me', {})).json(), on = OFFLINE.on;" % status
                                + "SERVER.me = 502; TICKS.forEach(f => f()); await turns(); const still = [HAD.reloads, OFFLINE.on];"
                                  "SERVER.me = 200; TICKS.forEach(f => f()); await turns(); return [user, me.offline, on, still, HAD.reloads];")
                self.assertEqual(out, [200, True, True, [0, True], 1])
        self.assertEqual(away_page("SERVER.me = 502; return [await get('me'), OFFLINE.on]"), [502, False], "no copy kept: the page says what's wrong")
        self.assertEqual(away_page(kept + "SERVER.me = 500; return [await get('me'), OFFLINE.on]"), [500, False], "the server's own failure is its own")

    def test_a_proxys_answer_leaves_the_kept_copy_as_it_was(self):
        """The records opened just as the server goes down: what this device kept stays, to open next; the server's own
        answers count as before"""
        run = """COPY = {v: 1, profile: {id: 1, name: "Robin", role: "owner"}, user: "robin", ends: 9e9, loaded: 0, data: "{}", settings: "{}", watch: "{}", details: {}, cards: {plans: [7], photos: {}}};
          SgOffline.drop = async () => { COPY = null; }; SgOffline.save = async c => { COPY = JSON.parse(JSON.stringify(c)); };
          Object.assign(SERVER, %s);
          for (const p of ["me", "profiles/1/data", "profiles/1/settings", "profiles/1/watch"]) await get(p); await turns(900);
          return COPY && [!!COPY.settings, !!COPY.watch, (COPY.cards || {plans: null}).plans];"""
        pre = AWAY_PAGE.replace("return new Response(JSON.stringify({user", 'if (String(u).endsWith("/me")) return new Response(\'{"user": {"username": "robin"}, "session_ends": 9e9, "profiles": [{"id": 1, "name": "Robin", "role": "owner"}]}\', {status: s}); return new Response(JSON.stringify({plans: [8], user')
        from pagejs import page_js
        got = lambda server: page_js("(async () => { " + run % json.dumps(server) + " })()", ["offline.js"], pre)   # noqa: E731
        for status in (502, 503, 504):
            for part, want in (("data", [True, True, [7]]), ("settings", [True, True, [8]]), ("watch", [True, True, [8]]), ("insurance", [True, True, [7]])):
                with self.subTest(status=status, part=part):
                    self.assertEqual(got({part: status}), want)
        self.assertIsNone(got({"data": 500}))
        self.assertEqual([got({"settings": 500}), got({"insurance": 404})], [[False, True, [8]], [True, True, None]])

    def test_another_page_stays_offline_until_the_server_is_back(self):
        out = away_page("SERVER.me = 0; await get('me'); SERVER.me = 502; TICKS.forEach(f => f()); await turns(); const still = [HAD.reloads, OFFLINE.on];"
                        "SERVER.me = 200; TICKS.forEach(f => f()); await turns(); return [still, HAD.reloads]", ["offline-page.js"])
        self.assertEqual(out, [[0, True], 1])

    def test_the_worker_gives_its_kept_page_when_a_proxy_answers(self):
        from pagejs import page_js
        run = """(async () => { const out = []; for (const [status, kept] of [[502, "kept"], [503, "kept"], [504, "kept"], [502, null], [500, "kept"], [200, "kept"]]) {
          fetch = async () => ({status, ok: status < 400, clone: () => ({})}); caches = {match: async () => kept, open: async () => ({put() {}})};
          const r = await fromNetworkThenKept({}, "index.html"); out.push(r.status || r); } return out; })()"""
        src = page_js(run, ["../sw.js"], "var self = {addEventListener() {}, registration: {scope: 'https://sanguity.example.test/'}, location: {href: 'https://sanguity.example.test/sw.js'}}, fetch, caches, location = self.location;")
        self.assertEqual(src, ["kept", "kept", "kept", 502, 500, 200])

    def test_another_page_says_when_it_cant_start(self):
        said = "return HAD.banner.map(b => b.text())"
        for status in (500, 502, 503):
            with self.subTest(status):
                self.assertEqual(away_page("SERVER.me = %d; await get('me'); %s" % (status, said), ["offline-page.js"]),
                                 ["Sanguity can't be reached just now. Try again"])
        for run in ("await get('me'); SERVER.me = 502; await get('me');", "SERVER.me = 401; await get('me');"):   # started already; the sign-in page's
            self.assertEqual(away_page(run + said, ["offline-page.js"]), [])


class WorkerRegistered(unittest.TestCase):
    """(#2141) The worker's install fetches every file of the app, so it's registered once the page no longer needs the
    connection: the records page at its ready mark, every other page once loaded; always in the end, and once"""

    def registered(self, run, records=True, state="interactive", pre=""):
        """run, over pwa.js's registration on a page (records: the records page, which has early.js): REGS, the
        registrations asked for; loaded(): the page's load event; ready(): app.js's mark; later(ms): the timers of ms"""
        with open(os.path.join(WWW, "js", "pwa.js"), encoding="utf-8") as f:
            src = f.read()
        code = """var REGS = [], HEARD = {}, LATER = [], real = setTimeout, window = globalThis, isSecureContext = true, caches = {};
          Object.defineProperty(globalThis, "navigator", {value: {serviceWorker: {register: async (u, o) => { REGS.push([String(u), o.scope]); }}}});
          var document = {readyState: %s, currentScript: {src: "https://sanguity.example.test/app/js/pwa.js"}};
          var addEventListener = (t, f) => (HEARD[t] ??= []).push(f); setTimeout = (f, ms) => { LATER.push([ms, f]); };
          var turns = () => new Promise(r => real(r, 30)), loaded = async () => { document.readyState = "complete"; (HEARD.load || []).splice(0).forEach(f => f()); await turns(); };
          var ready = async () => { performance.mark("sanguity:ready"); await turns(); }, later = async ms => { LATER.filter(x => x[0] === ms).forEach(x => x[1]()); await turns(); };
          """ % json.dumps(state) + ("var sgEarlyEnd = () => {};" if records else "") + pre \
            + src[src.index("const SgOffline = (() => {"):src.index("/* (#220) the lab series picked")]
        r = subprocess.run(["node", "-e", code + "(async () => { await turns(); " + run + " })().then(v => console.log(JSON.stringify(v)));"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_records_page_registers_at_its_ready_mark_and_once(self):
        got = self.registered("""const n = [REGS.length]; await loaded(); n.push(REGS.length); performance.mark("other"); await turns(); n.push(REGS.length);
          await ready(); n.push(REGS.length); await ready(); await later(10000); return [n, REGS];""")
        self.assertEqual(got, [[0, 0, 0, 1], [["https://sanguity.example.test/app/sw.js", "/app/"]]])
        self.assertEqual(self.registered("await ready(); const n = REGS.length; await loaded(); await later(10000); return [n, REGS.length]"), [1, 1], "ready before the load event")

    def test_a_ready_mark_made_before_the_script_ran_is_heard(self):
        self.assertEqual(self.registered("const n = REGS.length; await later(10000); return [n, REGS.length]", state="complete", pre='performance.mark("sanguity:ready");'), [1, 1])

    def test_a_records_page_never_ready_registers_in_the_end(self):
        run = "await loaded(); const n = REGS.length; await later(10000); return [n, REGS.length]"
        self.assertEqual(self.registered(run), [0, 1], "the records not loaded, or no profile")
        self.assertEqual(self.registered(run, pre="PerformanceObserver = undefined;"), [0, 1], "a browser that can't hear the mark")

    def test_every_other_page_registers_once_loaded(self):
        self.assertEqual(self.registered("const n = REGS.length; await loaded(); await ready(); return [n, REGS.length, LATER.length]", records=False), [0, 1, 0])
        self.assertEqual(self.registered("return REGS.length", records=False, state="complete"), 1, "loaded already")

    def test_nothing_where_workers_are_off(self):
        self.assertEqual(self.registered("await loaded(); await ready(); return [REGS.length, LATER.length]", pre="isSecureContext = false;"), [0, 0], "plain HTTP")


class SignInEnded(unittest.TestCase):
    """(#1400) A change refused because the sign-in has ended: said in one way on every page, with a link that signs in
    again in a new tab, and the page stays with what's typed on it"""
    # util.js's part for this, over a fetch that answers ANSWER [status, detail]
    PRE = AWAY_PAGE + "var ANSWER = [401, 'Not signed in.'], fetch = async () => new Response(JSON.stringify({detail: ANSWER[1]}), {status: ANSWER[0]});"

    def util(self, run):
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            src = f.read()
        cut = lambda a, b: src[src.index(a):src.index(b)]   # noqa: E731
        code = cut("const apiHeard = [];", "/* (#1206) one create") + "function onceKey() { return {}; } function sendingFrom() {} var ONCE = null, plainText = s => s, announce = Object.assign(() => {}, {unsay() {}});" \
            + cut("function sayIn(", "/* ---- the app's own dialog")
        r = subprocess.run(["node", "-e", self.PRE + code + "(async () => { " + run + " })().then(v => console.log(JSON.stringify(v)));"], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_change_says_so_with_the_link_and_a_read_or_a_wrong_password_is_as_it_was(self):
        words = "Your sign-in has ended. Sign in again in a new tab, then try again: this page stays as it is."
        out = self.util("""const line = {kids: [], textContent: "", getAttribute: () => null, classList: {toggle() {}}, replaceChildren(...k) { this.kids = k; }};
          const said = async o => { const r = await api("profiles/1/journal", o); return [r.status, (await r.json()).detail]; };
          const change = await said({method: "POST", body: "{}"}), read = await said({}); sayIn(line, "Not added: " + change[1], true);
          ANSWER = [401, "Wrong username or password."]; const wrong = await said({method: "POST"}); ANSWER = [200, "x"];
          return [change, read, wrong, await said({method: "PUT"}), line.kids.map(k => k.tag ? [k.tag, k.attrs.href, k.attrs.target, k.text()] : k)];""")
        self.assertEqual(out[:4], [[401, words], [401, "Not signed in."], [401, "Wrong username or password."], [200, "x"]])
        self.assertEqual(out[4], ["Not added: Your sign-in has ended. ", ["a", "login.html", "_blank", "Sign in again in a new tab"], ", then try again: this page stays as it is."])
        with open(os.path.join(ROOT, "server", "main.py"), encoding="utf-8") as f:
            self.assertIn('said.Coded(401, "Not signed in.", "not_signed_in")', f.read(), "the words util.js knows it by")

    # a page of a sign-in: util.js's part above, all of pwa.js, and the two callers with a request of their own. WHO is
    # signed in in this browser (null: nobody; 0: the server isn't reached; 1 is robin, whose page it is, 2 sam); show(): the tab
    # shown again; focus(): its window; signIn(who): login.js in another tab, this one ASLEEP or not; UNSAVED: something
    # typed the page guards; NOW: ms gone by, of LEFT seconds; GATE: answers held till it's done; AT_CLEAR: hidden as it was cleared
    OPEN = AWAY_PAGE + r"""var WHO = 1, SENT = [], WENT = [], HEARD = {}, HID = [], KEPT = 1;
      var hear = (t, f) => (HEARD[t] ??= []).push(f), fire = async (t, e = {}) => { for (const f of HEARD[t] || []) f(e); await turns(); };
      var part = () => ({children: [], addEventListener() {}, contains: () => false, querySelectorAll: () => [], replaceChildren() { WENT.push("cleared"); AT_CLEAR = root.hidden; }, append(x) { UP.push(x); }, dataset: {}});
      var AT_CLEAR = null, UP = [], ASLEEP = false, UNSAVED = false, NOW = 0, LEFT = 1e6, GATE = null, T0 = Date.now(), BUS = [], MARKS = {}; Date.now = () => T0 + NOW;
      var el0 = el; el = (...a) => Object.assign(el0(...a), {addEventListener() {}, close() {}, focus() {}, contains: () => false}); var openDialog = d => { d.open = true; };
      var inside = (x, f) => !x || typeof x === "string" ? null : f(x) ? x : (x.kids || []).reduce((a, k) => a || inside(k, f), null);
      var says = () => (inside(UP.at(-1), x => x.attrs.id === "sgEndedS") || {}).textContent, press = async t => { inside(UP.at(-1), x => x.attrs.text === t).attrs.onclick(); await turns(); };
      var BroadcastChannel = window.BroadcastChannel = class { constructor(n) { this.n = n; this.f = []; BUS.push(this); } addEventListener(t, f) { this.f.push(f); } removeEventListener() {}
        postMessage(data) { if (!ASLEEP) for (const c of BUS) if (c !== this && c.n === this.n) c.f.forEach(f => f({data})); } };
      if (!CHANNEL) delete window.BroadcastChannel;
      var root = part(); Object.defineProperty(root, "hidden", {get: () => HID.at(-1) || false, set: v => HID.push(v)});
      addEventListener = hear; scrollX = scrollY = 0; scrollTo = () => {}; navigator = {}; sgLeaving = false; HTMLIFrameElement = Event = class {}; dispatchEvent = e => { if (UNSAVED) e.defaultPrevented = true; return true; };
      Object.assign(document, {currentScript: {src: "https://sanguity.example.test/js/pwa.js"}, documentElement: root, body: part(), addEventListener: hear});
      Object.assign(location, {pathname: "/index.html", replace: u => WENT.push(String(u).split("/").at(-1))});
      var bag = () => ({getItem: () => null, setItem() {}, removeItem() {}, length: 0}), localStorage = {...bag(), getItem: k => MARKS[k] ?? null, setItem(k, v) { MARKS[k] = v; if (!ASLEEP) fire("storage", {key: k}); }}, sessionStorage = bag();
      var fetch = window.fetch = async (u, o = {}) => { SENT.push([o.method || "GET", String(u).replace("api/", ""), WHO]);
        const who = WHO; if (GATE) await GATE;
        if (globalThis.ODD) return new Response("{}", ODD);
        if (who === 0) throw new TypeError("Failed to fetch");
        if (FROM_COPY) { FROM_COPY = false; return new Response(JSON.stringify({user: {id: 0, username: "robin"}, profiles: [], offline: true})); }
        return new Response(JSON.stringify(!who ? {detail: "Not signed in."} : {user: {id: who, username: who === 1 ? "robin" : "sam"}, session: {}, session_left: LEFT}), {status: who ? 200 : 401}); };
      window.addEventListener = hear; window.caches = caches = {delete: async () => { KEPT = 0; }, match: async () => KEPT ? new Response(JSON.stringify({v: 1, ends: KEPT_ENDS, profile: {id: 1}, data: "{}"})) : null};
      var KEPT_ENDS = T0 / 1000 + 60;   // (the kept copy's own end: a minute on)
      var show = () => fire("visibilitychange"), focus = () => fire("focus");
      var save = (p = "profiles/1/journal") => api(p, {method: "POST", body: "{}"}).then(async r => r.ok || (await r.json()).detail, e => e.message);
      """

    def open_page(self, run, copy=False, channel=True):   # copy: opened from the kept offline copy, which says a user name and no id; channel: the browser has BroadcastChannel
        def cut(name, a, b):
            with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                src = f.read()
            return src[src.index(a):src.index(b, src.index(a))]
        with open(os.path.join(WWW, "js", "pwa.js"), encoding="utf-8") as f:
            pwa = f.read().replace('"use strict";', "", 1)
        code = self.OPEN.replace("var SgOffline = ", "var STUB = ").replace("sgSignedOut = () => {}, ", "") + cut("util.js", "const apiHeard = [];", "/* (#1206) one create") \
            + "function onceKey() { return {}; } function sendingFrom() {} var ONCE = null;" + pwa \
            + "var jobs = (() => { " + cut("import-jobs.js", "function call(path, opts) {", "async function detail(") + " return call; })();" \
            + cut("scan-check.js", "async function post(job, body) {", "// -----") \
            + "var signIn = (() => { const location = {replace() {}}, askedPage = async () => './', applyTheme = () => {}, api = async () => ({ok: false});" \
            + cut("pwa.js", "const SgLogout = (() => {", "/* and in every tab") + cut("login.js", "function signedIn(j) {", "pkBtn.addEventListener") \
            + "return async who => { WHO = who; signedIn({}); await turns(); }; })();"
        r = subprocess.run(["node", "-e", "var FROM_COPY = %s, CHANNEL = %s;" % (json.dumps(copy), json.dumps(channel)) + code + "(async () => { await api('me'); await turns(); SENT = []; " + run + " })().then(v => console.log(JSON.stringify(v)));"],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        return json.loads(r.stdout)

    def test_someone_else_signed_in_after_a_refused_change_gets_a_page_of_their_own(self):
        """The tab shown again, its window focused, or the next change sent, whichever way: who's signed in is asked first,
        and for someone else the page leaves with what's on it, the change not sent"""
        for back in ("await show();", "await focus();", "await save();", "await jobs('profiles/1/uploads', {method: 'POST'});", "await post({profile_id: 1, id: 2}, {});"):
            with self.subTest(back):
                self.assertEqual(self.open_page("WHO = null; await save(); WHO = 2; SENT = []; " + back + " await save(); return [WENT, [...new Set(SENT.map(String))]];"),
                                 [["cleared", "login.html"], ["GET,me,2"]])
        self.assertEqual(self.open_page("WHO = null; await show(); WHO = 2; SENT = []; await show(); await focus(); return [SENT, WENT];"), [[], []], "nothing refused: as before")
        for lost in ("jobs('profiles/1/uploads', {method: 'POST'})", "post({profile_id: 1, id: 2}, {})"):   # refused there, noticed here
            self.assertEqual(self.open_page("WHO = null; await " + lost + "; WHO = 2; await show(); return WENT;"), ["cleared", "login.html"], lost)

    def test_the_same_person_signed_in_again_goes_on_where_they_were(self):
        words = "Your sign-in has ended. Sign in again in a new tab, then try again: this page stays as it is."
        out = self.open_page("WHO = null; const first = await save(), second = await save(); await show(); await focus(); const at = [WENT.length, root.hidden]; WHO = 1; SENT = [];"
                             "const third = await save(); await save(); return [first, second, at, third, SENT, WENT];")
        self.assertEqual(out, [words, words, [0, False], True, [["GET", "me", 1], ["POST", "profiles/1/journal", 1], ["POST", "profiles/1/journal", 1]], []])
        self.assertEqual(self.open_page("WHO = null; await save(); WHO = 1; HID = []; SENT = []; await show(); await save(); return [HID, SENT.map(s => s[1]), WENT];"),
                         [[True, False], ["me", "profiles/1/journal"], []], "out of sight only until the answer")

    # how the page's first sign-in ended, as the page came to know it or didn't
    ENDS = {"a change refused": "WHO = null; await save();", "an upload refused": "WHO = null; await jobs('profiles/1/uploads', {method: 'POST'});",
            "a read refused": "WHO = null; await api('profiles/1/x'); await turns();",
            "the version question refused": "WHO = null; await api('me', {headers: {'X-Sanguity-Background': '1'}}); await turns();",
            "ended elsewhere, not noticed here": "WHO = null;", "not ended": ""}
    # how the page hears of the next one: told at once, or asleep then and shown again (from the browser's back too)
    HEARS = {"told": "await signIn(%d);", "told, then shown": "await signIn(%d); await show(); await focus();", "asleep, then shown": "ASLEEP = true; await signIn(%d); await show();",
             "asleep, then gone back to": "ASLEEP = true; await signIn(%d); await fire('pageshow', {persisted: true});"}

    def test_a_sign_in_in_another_tab_whoever_it_is_and_however_the_first_ended(self):
        """The page's own person goes on with what's typed, their change sent once; for anyone else the page is cleared out of
        sight, and nothing is sent; the same for a page opened from the kept copy"""
        run = "UNSAVED = true; %s SENT = []; %s const ok = await save(), sent = SENT.filter(s => s[1] !== 'me'); return [ok === true, sent, WENT, AT_CLEAR, root.hidden, UP.length];"
        for copy in (False, True):
            for end, ended in self.ENDS.items():
                for hear, heard in self.HEARS.items():
                    with self.subTest(copy=copy, end=end, hear=hear, who="the same person"):
                        self.assertEqual(self.open_page(run % (ended, heard % 1), copy), [True, [["POST", "profiles/1/journal", 1]], [], None, False, 0])
                    with self.subTest(copy=copy, end=end, hear=hear, who="someone else"):
                        self.assertEqual(self.open_page(run % (ended, heard % 2), copy)[:4], [False, [], ["cleared", "login.html"], True])

    def test_a_sign_in_that_reached_its_own_end_keeps_whats_typed_for_its_person(self):
        """Out of sight with the question up, the page comes back by itself once its person has signed in; someone else is told
        it isn't theirs, and it stays out of sight; past the kept copy's end too (offline.js)"""
        for copy, over in ((False, "NOW += 2e9; WHO = null; await show();"), (True, "NOW += 2e9; WHO = null; SgIdle.copyOver(); await turns();"), (True, "WHO = 0; SgIdle.copyOver(); await turns();")):
            for hear in self.HEARS.values():
                with self.subTest(over=over, hear=hear):
                    run = "UNSAVED = true; " + over + "const up = UP.length, title = inside(UP[0], x => x.tag === 'h2').text(); SENT = []; "
                    self.assertEqual(self.open_page(run + hear % 1 + "return [up, title, WENT, await save(), SENT.filter(s => s[1] !== 'me').length];", copy),
                                     [1, "Your sign-in has ended", [], True, 1])
                    self.assertEqual(self.open_page(run + hear % 2 + "const said = says(); await save(); return [up, WENT, said.split(':')[0], SENT.filter(s => s[1] !== 'me')];", copy),
                                     [1, [], "Someone else is signed in in this browser now", []])
        self.assertEqual(self.open_page("WHO = null; SgIdle.copyOver(); await turns(); return [WENT, AT_CLEAR];", True), [["cleared", "login.html"], True], "nothing typed: it leaves, as before")
        self.assertEqual(self.open_page("SgIdle.copyOver(); await turns(); return [WENT, root.hidden];", True), [[], False], "signed in still, as the server says")
        kept = 'COPY = {profile: {id: 1, name: "Robin", role: "owner"}, user: "robin", ends: 1, loaded: 0, data: "{}", settings: "{}"}; SERVER.me = 0;'
        self.assertEqual(away_page("var LEFT = []; SgIdle = {copyOver: () => LEFT.push('asked')}; sgSignedOut = () => LEFT.push('left');" + kept + "await get('me'); return LEFT;"), ["asked"])

    def test_the_kept_copy_goes_at_its_end_and_whats_typed_stays(self):
        """With no server to say so too; a newer copy, from a tab signed in since, isn't this one and stays"""
        run = "UNSAVED = true; const was = KEPT; NOW += 61000; %s SgIdle.copyOver(); await turns(); return [was, KEPT, WENT, UP.length];"
        self.assertEqual(self.open_page(run % "WHO = 0;", True), [1, 0, [], 1])
        self.assertEqual(self.open_page(run % "KEPT_ENDS += 3600;", True), [1, 1, [], 0])

    def test_two_windows_side_by_side_hear_of_a_sign_in(self):
        """The page in sight all along, never shown again: asked once, in a browser without the channel too"""
        for channel in (True, False):
            for focus in ("", "await focus();"):
                run = "UNSAVED = true; SENT = []; await signIn(%d); " + focus + " const asked = SENT.length; await save(); return [asked, SENT.filter(s => s[1] !== 'me'), WENT, root.hidden];"
                with self.subTest(channel=channel, focus=focus):
                    self.assertEqual(self.open_page(run % 1, channel=channel), [1, [["POST", "profiles/1/journal", 1]], [], False])
                    self.assertEqual(self.open_page(run % 2, channel=channel)[:3], [1, [], ["cleared", "login.html"]])

    def test_after_a_sign_in_nothing_is_shown_or_sent_until_who_it_is_is_known(self):
        words = "Couldn't reach the server: check the connection and try again."
        for copy in (False, True):
            run = "%s SENT = []; await signIn(0); const said = await save(), up = [UP.length, inside(UP[0], x => x.tag === 'h2').text(), WENT.length]; await press('Try again'); const again = says(); await show(); WHO = %d; await press('Try again');"
            for ended in ("", "WHO = null; await save();"):
                with self.subTest(copy=copy, ended=ended):
                    self.assertEqual(self.open_page(run % (ended, 1) + "return [said, up, again, WENT, await save(), SENT.filter(s => s[1] !== 'me').length];", copy),
                                     [words, [1, "Someone signed in in this browser", 0], words, [], True, 1])
                    self.assertEqual(self.open_page(run % (ended, 2) + "await save(); return [WENT, says().split(':')[0], SENT.filter(s => s[1] !== 'me')];", copy),
                                     [[], "Someone else is signed in in this browser now", []])
        # a proxy's 502, or an answer that names nobody, is no answer
        for answer in ("{status: 502}", "{status: 200}"):
            with self.subTest(answer):
                self.assertEqual(self.open_page("ODD = " + answer + "; await signIn(2); await save(); return [UP.length, WENT, SENT.filter(s => s[1] !== 'me')];"), [1, [], []])

    def test_an_answer_asked_for_before_the_sign_in_doesnt_settle_whose_it_is(self):
        """Asked while the first person was still signed in, answered after someone else had signed in"""
        hold = "let go; GATE = new Promise(r => { go = r; }); const p = %s; await turns(); await signIn(2); GATE = null; go(); await p; await turns(); return [WENT, SENT.filter(s => s[1] !== 'me' && s[2] === 2)];"
        for asks, before in (("save()", "WHO = null; await save(); WHO = 1;"), ("show()", "WHO = null; await save(); WHO = 1;"), ("api('me')", ""), ("show()", "NOW += 2e9;")):
            with self.subTest(asks=asks, before=before):
                self.assertEqual(self.open_page(before + hold % asks), [["cleared", "login.html"], []])

    def test_a_page_left_for_someone_else_saves_nothing_as_it_goes(self):
        self.assertEqual(self.open_page("WHO = 2; await api('me'); await turns(); SENT = []; await api('settings/user/units', {method: 'PUT', body: '{}', keepalive: true}); return [WENT, SENT];"),
                         [["cleared", "login.html"], []])

    def test_a_file_of_an_upload_on_its_way_waits_for_who_is_signed_in(self):
        with open(os.path.join(WWW, "js", "import.js"), encoding="utf-8") as f:
            src = f.read()
        put = src[src.index("async function putFile("):src.index("  /* send the files into")]
        xhr = "class XMLHttpRequest { constructor() { this.upload = {}; } open(m, u) { SENT.push([m, u, WHO]); } setRequestHeader() {} send() { this.status = 200; this.onload(); } }" + put \
            + "const file = () => putFile(1, 7, {path: 'a.xml', file: {size: 1}}, new Set(), () => {}).then(() => true, e => e.message), put = () => SENT.filter(s => s[0] === 'PUT').map(s => s[2]);"
        self.assertEqual(self.open_page(xhr + "return [await file(), put()];"), [True, [1]])
        self.assertEqual(self.open_page(xhr + "await signIn(1); return [await file(), put()];"), [True, [1]])
        self.assertEqual(self.open_page(xhr + "signIn(2); await file(); return [WENT, put()];"), [["cleared", "login.html"], []])
        self.assertEqual(self.open_page(xhr + "signIn(0); return [await file(), put()];"), ["Couldn't reach the server: check the connection and try again.", []])

    def test_typed_rows_can_be_saved_once_signed_in_again(self):
        """Type records in: the check that runs while typing met the ended sign-in; back on the page, it runs again"""
        with open(os.path.join(WWW, "js", "import-manual.js"), encoding="utf-8") as f:
            src = f.read()
        code = src[src.index("  function soon() {"):src.index("  const plural = (n, one, many)")] + src[src.index("  // a check that failed"):src.index("  /* ---------------------------------------------------------------- start */")]
        pre = """var HEARD = {}, T = [], SAID = [], ASKED = 0, STATUS = 401, dirty = false, checking = false, saving = false, failed = false, unchecked = false, lastCheckedBody = null, timer = 0, seq = 0;
          var saveBtn = {disabled: false}, keepBox = {}, BODY_MAX = 1e9, recs = {values: () => []}, rows = () => [1], valueOf = () => ({test: "Ferritin", value: "40"}), blank = () => false, pid = () => 1,
            currentUnits = () => ({}), tell = t => SAID.push(t), show = () => { saveBtn.disabled = false; }, setTimeout = f => T.push(f), clearTimeout = () => {};
          var addEventListener = (t, f) => { HEARD[t] = f; }, document = {hidden: false, addEventListener}, turns = async () => { for (let i = 0; i < 50; i++) await 0; };
          var api = async () => { ASKED++; return {ok: STATUS < 400, status: STATUS, json: async () => STATUS < 400 ? {rows: []} : {detail: "Ended (fictional)."}}; };"""
        for back in ("visibilitychange", "focus", "online"):
            run = pre + code + "(async () => { const out = []; HEARD.%s(); soon(); await T.pop()(); out.push(saveBtn.disabled, SAID.at(-1), ASKED); STATUS = 200; HEARD.%s(); HEARD.%s(); await turns(); return [...out, saveBtn.disabled, ASKED]; })().then(v => console.log(JSON.stringify(v)));" % ((back,) * 3)
            with self.subTest(back):
                r = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(json.loads(r.stdout), [True, "Couldn't check the rows: Ended (fictional).", 1, False, 2])

    def test_a_page_found_signed_out_twice_leaves_once(self):
        """Shown again, the version line and the sign-in's end each ask who's signed in: a second leaving cut the first off"""
        self.assertEqual(self.open_page("WHO = 2; api('me'); api('me'); await turns(); return WENT;"), ["cleared", "login.html"])

    def test_what_the_device_kept_goes_once_the_server_says_signed_out(self):
        for run in ("save()", "jobs('profiles/1/uploads', {method: 'POST'})", "post({profile_id: 1, id: 2}, {})", "api('me')", "api('profiles/1/data')"):
            with self.subTest(run):
                self.assertEqual(self.open_page("await save(); const was = KEPT; WHO = null; await " + run + "; await turns(); return [was, KEPT, WENT];"), [1, 0, []])

    def test_a_change_isnt_sent_while_who_is_signed_in_cant_be_asked(self):
        out = self.open_page("WHO = null; await save(); WHO = 0; SENT = []; const said = await save(); await show(); return [said, SENT.map(s => s[1]), WENT, root.hidden];")
        self.assertEqual(out, ["Couldn't reach the server: check the connection and try again.", ["me", "me"], [], False])

    def test_no_page_leaves_for_the_sign_in_page_on_a_refused_change(self):
        """Each caller that goes to the sign-in page on a 401 is one that only reads, or does so for a read alone"""
        from pagejs import page_js
        for name, run in (("settings", "call('x', 'PUT', {})"), ("insurance", "insCall('x', 'POST', {})"), ("lab-matches", "lmCall('x', 'POST', {})")):
            pre = ("var WENT = [], location = {pathname: '/settings.html', hash: '', replace: u => WENT.push(u)}, addEventListener = () => {}, SG_PAGES = {}, setTimeout = () => {}, zToday = () => '', el = () => ({}), logOut = () => {}, Blob = function () {};"
                   "$ = () => ({}); var api = async () => ({ok: false, status: 401, json: async () => ({detail: 'Ended (fictional).'})});")
            with self.subTest(name):
                self.assertEqual(page_js(f"{run}.catch(e => [e.message, WENT])", [name + ".js"], pre), ["Ended (fictional).", []])
                read = run.split(",")[0] + ")"
                self.assertEqual(page_js(f"{read}.catch(e => [e.message, WENT])", [name + ".js"], pre), ["signed out", ["login.html"]])

    def test_a_server_not_reached_is_said_in_plain_words(self):
        words = "Couldn't reach the server: check the connection and try again."
        out = self.util("const at = field => ({closest: () => ({querySelector: () => field})}); return [noServer(), noServer(null), noServer({closest: () => null}), noServer(at(null)), noServer(at({}))];")
        self.assertEqual(out, [words] * 4 + [words + " What you typed is still here."])
        away = "noServer = () => 'plain words'; SERVER.data = 0; return get('profiles/1/data')"   # the records page's own requests, whoever says what went wrong
        self.assertEqual(away_page(away.replace("noServer", "globalThis.noServer")), "plain words")
        for name in os.listdir(os.path.join(WWW, "js")):
            with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                self.assertNotRegex(f.read(), r"""reach the server: ["'] \+ \w+\.message""", name)

    def test_signing_out_leaves_no_lab_or_medication_name_in_the_browser(self):
        with open(os.path.join(WWW, "js", "pwa.js"), encoding="utf-8") as f:
            src = f.read()
        code = src[src.index("function forgetPicks()"):src.index("/* (#936)")] + src[src.index("function forgetWaiting()"):src.index("// signing out (any page's")]
        run = """const box = o => Object.defineProperties(o, {length: {get() { return Object.keys(this).length; }}, key: {value(i) { return Object.keys(this)[i]; }}, getItem: {value(k) { return this[k] ?? null; }},
            setItem: {value(k, v) { this[k] = v; }}, removeItem: {value(k) { delete this[k]; }}});
          const localStorage = box({"ht-state:1": JSON.stringify({tab: "labs", preset: "1y", sel: ["Fictional A"], labTable: {"Fictional B": true}}), "ht-latest:1": JSON.stringify({q: "Fictional C", out: true})});
          const sessionStorage = box({"sanguity-med-often-lost": "Fictional D is added, but its schedule isn't saved", "sg-palette": "{}"}), document = {documentElement: {dataset: {}}};
          """ + code + "forgetPicks(); forgetWaiting(); console.log(JSON.stringify([JSON.parse(localStorage['ht-state:1']), JSON.parse(localStorage['ht-latest:1']), Object.keys(sessionStorage)]));"
        r = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [{"tab": "labs", "preset": "1y"}, {"out": True}, []])
        with open(os.path.join(WWW, "js", "medmine.js"), encoding="utf-8") as f:
            self.assertIn('MM_OFTEN_LOST = "sanguity-med-often-lost"', f.read(), "the name pwa.js clears")

    def test_an_address_ending_in_a_malformed_percent_starts_the_page(self):
        with open(os.path.join(WWW, "js", "util.js"), encoding="utf-8") as f:
            line = next(x for x in f if x.startswith("const hashName"))
        r = subprocess.run(["node", "-e", "const location = {hash: '#100%'};" + line + "console.log(JSON.stringify([hashName(), hashName('#labs%2Dchart'), hashName('')]));"], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, '["","labs-chart",""]'), r.stderr)
        for name in os.listdir(os.path.join(WWW, "js")):   # moved.js: before util.js, with its own
            if name not in ("util.js", "moved.js"):
                with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                    self.assertNotRegex(f.read(), r"decodeURIComponent\((location\.|u\.)?hash", name)

    def test_a_page_open_across_an_update_offers_to_load_again(self):
        with open(os.path.join(WWW, "js", "nav.js"), encoding="utf-8") as f:
            nav = f.read()
        code = nav[nav.index("let ranVersion = null"):nav.index('/* (#1597) for an admin, once after an update: "Updated')]
        run = AWAY_PAGE + """var apiHeard = [], SHOWN = null, NOW = 1e12, ASKED = 0, SAYS = "0.4.0"; document.addEventListener = (e, f) => { SHOWN = f; }; Date.now = () => NOW;
          document.getElementById = id => HAD.banner.find(b => b.attrs.id === id) || null;
          var fetch = async () => ({ok: true}), api = (path, opts = {}) => { const got = Promise.resolve(new Response(JSON.stringify({version: SAYS}))); ASKED++; apiHeard.forEach(f => f(path, opts, got)); return got; };
          """ + code + """(async () => { const said = () => HAD.banner.map(b => b.text()), out = [];
            await api("me"); await turns(); out.push(said()); SAYS = "0.4.1"; SHOWN(); await turns(); out.push([said(), ASKED]);
            NOW += 700000; SHOWN(); await turns(); out.push([said(), ASKED]); await api("me"); await turns(); out.push(said().length); return out; })().then(v => console.log(JSON.stringify(v)));"""
        r = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [[], [[], 1], [["Sanguity was updated while this page was open. Reload the page"], 2], 1])

    def test_an_answer_with_no_words_of_its_own_is_said_in_plain_ones(self):
        self.assertEqual(self.util("return [500, 502, 404].map(status => noAnswer({status, statusText: 'Internal Server Error'}));"),
                         ["The server couldn't answer just now (500). Try again in a moment.", "The server couldn't answer just now (502). Try again in a moment.", "The server answered 404."])
        for name in os.listdir(os.path.join(WWW, "js")):
            with open(os.path.join(WWW, "js", name), encoding="utf-8") as f:
                self.assertNotIn("statusText", f.read(), name)

    def test_settings_says_when_sign_ins_or_two_factor_cant_be_loaded(self):
        from pagejs import page_js
        with open(os.path.join(WWW, "js", "account.js"), encoding="utf-8") as f:
            src = f.read()
        part = lambda a: src[src.index(a):src.index("\n}\n", src.index(a)) + 3]   # noqa: E731
        code = part("async function loadSessions()") + part("async function loadTwoFactor(")
        out = page_js("(async () => { await loadSessions(); await loadTwoFactor(); return SAID; })()", [],
                      "var SAID = [], sessLasts = () => {}, call = async () => { throw new Error('Failed (fictional).'); }, say = (...a) => SAID.push(a);" + code)
        self.assertEqual(out, [["#sessMsg", "Your sign-ins couldn't be loaded. Failed (fictional).", True],
                               ["#tfMsg", "Two-factor sign-in couldn't be loaded. Failed (fictional).", True]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
