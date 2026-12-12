#!/usr/bin/env python3
"""The sharing port (#1339, docs/superpowers/specs/2026-12-11-sharing-port-design.md): the route policy's "sharing" mode
(server/route_policy.py).

- The SHARING table is three real routes, each ALLOW: a share link's view (POST /api/share/view) and a calendar feed
  (GET and HEAD /api/profiles/{pid}/calendar.ics). Deny by default: every other route is HIDDEN in that mode, whatever
  the method (demo mode's "an unlisted write is READ_ONLY" doesn't apply).
- The mode is the listener's mark in the ASGI scope (scope["sanguity.listener"] == "sharing"), which wins over demo
  mode; never a header. Any other mark is its own, unknown mode, refused for everything (fail closed).
- A refusal in that mode is the share route's own bare 404 (routes_share_links._bare()), so a refused route can't be
  told from a wrong token.
- pages("sharing") is the share page and exactly the files it loads (its src/href and its stylesheets' fonts), without
  the manifest (owner decision), so it stays equal to www/share.html as that changes.

Fictional data only.

  python3 tests/test_sharing_port.py
"""
import html.parser, os, re, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-sharing-port-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to be hidden
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import config, main, route_policy, routes_share_links   # noqa: E402

CLIENT = None


def setUpModule():
    global CLIENT
    CLIENT = TestClient(main.app)
    CLIENT.__enter__()   # start-up: the schema and the app's state, as a real start does


def tearDownModule():
    CLIENT.__exit__(None, None, None)


class _Refs(html.parser.HTMLParser):
    """Every src and href attribute value of a page (script, link, svg use, img...)."""
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        self.refs += [v for k, v in attrs if k in ("src", "href") and v]

    handle_startendtag = handle_starttag


def share_page_files() -> frozenset:
    """www/share.html and the files it loads: its src/href that are files (data: dropped, #fragment cut), the fonts its
    stylesheets name (url("../fonts/...")), minus manifest.webmanifest (not served on the sharing port: owner decision)."""
    www = os.path.join(ROOT, "www")
    p = _Refs()
    with open(os.path.join(www, "share.html"), encoding="utf-8") as f:
        p.feed(f.read())
    files = {"share.html"} | {r.split("#", 1)[0] for r in p.refs if not r.startswith("data:")}
    files.discard("")
    for css in sorted(f for f in files if f.startswith("css/") and f.endswith(".css")):
        with open(os.path.join(www, css), encoding="utf-8") as f:
            files |= set(re.findall(r"""url\(["']?\.\./(fonts/[^"')]+)""", f.read()))
    return frozenset(files - {"manifest.webmanifest"})


class Table(unittest.TestCase):
    def test_the_sharing_table_is_three_real_routes(self):
        routes = {(m, r.path) for r in route_policy.api_routes(main.app) for m in r.methods}
        self.assertEqual(set(route_policy.SHARING), {("POST", "/api/share/view"),
                         ("GET", "/api/profiles/{pid}/calendar.ics"), ("HEAD", "/api/profiles/{pid}/calendar.ics")})
        self.assertLessEqual(set(route_policy.SHARING), routes)
        self.assertEqual(set(route_policy.SHARING.values()), {route_policy.Verdict.ALLOW})
        for k in route_policy.SHARING:
            self.assertIs(route_policy.verdict("sharing", *k), route_policy.Verdict.ALLOW, k)

    def test_everything_else_is_hidden_whatever_the_method(self):
        for r in route_policy.api_routes(main.app):
            for m in r.methods:
                if (m, r.path) not in route_policy.SHARING:
                    self.assertIs(route_policy.verdict("sharing", m, r.path), route_policy.Verdict.HIDDEN, (m, r.path))
        self.assertIs(route_policy.verdict("sharing", "GET", "/api/share/view"), route_policy.Verdict.HIDDEN)
        for m in ("POST", "PUT", "PATCH", "DELETE", "GET", "HEAD"):   # a route no table lists, and none matched
            self.assertIs(route_policy.verdict("sharing", m, "/api/no-such-route"), route_policy.Verdict.HIDDEN, m)
            self.assertIs(route_policy.verdict("sharing", m, None), route_policy.Verdict.HIDDEN, m)

    def test_the_mark_is_the_mode(self):
        self.assertEqual(route_policy.LISTENER, "sanguity.listener")
        self.assertEqual(route_policy.SHARING_MODE, "sharing")
        with mock.patch.object(config, "DEMO", False):
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
            self.assertIsNone(route_policy.mode_of({"type": "http", "headers": [(b"sanguity-listener", b"sharing")]}))
            # a mark no listener should set is its own mode, unknown, so refused: a mistyped listener serves nothing
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "other"}), "other")
            self.assertIs(route_policy.verdict("other", "GET", "/api/me"), route_policy.Verdict.HIDDEN)
            self.assertIsNone(route_policy.mode_of({"type": "http"}))
        with mock.patch.object(config, "DEMO", True):   # the mark first (demo §5.3)
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "sharing"}), "sharing")
            self.assertEqual(route_policy.mode_of({"type": "http", "sanguity.listener": "other"}), "other")
            self.assertEqual(route_policy.mode_of({"type": "http"}), "demo")

    def test_share_page_files_match_share_html(self):
        # www/share.html's src/href (script, link, svg use), data: dropped, #fragment cut; plus url("../fonts/…") in
        # each stylesheet it links; minus manifest.webmanifest (owner decision)
        self.assertEqual(route_policy.pages("sharing"), share_page_files())
        self.assertIn("share.html", route_policy.pages("sharing"))
        for p in route_policy.pages("sharing"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "www", p)), p)
        self.assertFalse({"index.html", "login.html", "sw.js", "js/pwa.js", "manifest.webmanifest"} & route_policy.pages("sharing"))
        self.assertEqual(route_policy.MODES["sharing"].dirs, ())   # no folder served whole: each file named

    def test_a_refusal_is_the_share_routes_bare_404(self):
        answer = route_policy.MODES["sharing"].answer
        self.assertIsNone(answer(route_policy.Verdict.ALLOW))
        bare = routes_share_links._bare()
        for v in (route_policy.Verdict.HIDDEN, route_policy.Verdict.READ_ONLY, route_policy.Verdict.PREVIEW):
            got = answer(v)
            self.assertIsNotNone(got, v)
            self.assertEqual(got.status_code, 404, v)
            self.assertEqual(got.body, bare.body, v)
            self.assertEqual(got.body, b"Not found.\n", v)
            self.assertEqual(got.media_type, bare.media_type, v)
            self.assertEqual(got.headers.get("content-type"), "text/plain; charset=utf-8", v)
            self.assertEqual(got.headers.get("cache-control"), "no-store", v)
            self.assertEqual(sorted(got.headers.items()), sorted(bare.headers.items()), v)


if __name__ == "__main__":
    unittest.main()
