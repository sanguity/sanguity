#!/usr/bin/env python3
"""Public demo mode (#1176): the route policy (server/route_policy.py).

- Every API route has a verdict in demo mode, written out in route_policy.DEMO: a new route fails here until it has one,
  and an entry for a route that's gone fails too.
- The verdicts themselves: what a visitor may read (ALLOW), what renders without saving (PREVIEW), what answers
  "read-only" (READ_ONLY); everything else HIDDEN.
- The policy fails closed: an unlisted GET is HIDDEN, an unlisted write READ_ONLY, an unknown mode HIDDEN for all.
- Which pages and folders of www/ the demo serves, and none other.

Fictional data only.

  python3 tests/test_demo_mode.py
"""
import os, re, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-demo-test-")
os.environ["CONNECTED_SOURCES"] = "1"   # connected sources on, so their routes are here to classify
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from server import config, main, route_policy as rp   # noqa: E402

P = "/api/profiles/{pid}"
EXPECTED_ALLOW = {("GET", p) for p in (
    "/api/me", "/api/healthz", "/api/lab-names", "/api/lab-test-pages", "/api/settings/user", "/api/settings/user/sections",
    *(P + x for x in ("/data", "/details", "/visit-workouts", "/watch", "/watch/ecg/{name}", "/documents/{doc}",
                      "/documents/{doc}/{part:path}", "/document-text/{doc}", "/imports", "/labmaps", "/settings",
                      "/settings/sections", "/calendar", "/journal", "/journal/photos/{photo_id}", "/summary", "/emergency",
                      "/costs/tax-report", "/person", "/medications/reminders", "/medications/doses",
                      "/medications/entries", "/insurance", "/insurance/{iid}/{side}", "/requests", "/latest/seen",
                      "/members")))} | {("HEAD", P + "/documents/{doc}"), ("POST", "/api/logout")}
EXPECTED_PREVIEW = {("POST", P + x) for x in ("/summary/preview", "/summary/pdf", "/summary/lab-day", "/emergency/preview",
                                              "/emergency/pdf", "/emergency/image", "/documents/search")}
EXPECTED_READ_ONLY = {
    ("POST", "/api/profiles"), ("POST", "/api/me/password"), ("POST", "/api/me/reauth"),
    ("POST", "/api/me/reauth/passkey/options"), ("POST", "/api/me/reauth/passkey"),
    ("PUT", "/api/settings/user/{key}"), ("POST", "/api/settings/user/reset"),
    ("PUT", P + "/settings/{key}"), ("DELETE", P + "/settings/{key}"), ("POST", P + "/settings/reset"),
    ("PUT", P + "/settings/{key}/name"),
    ("POST", P + "/calendar"), ("POST", P + "/calendar/rotate"), ("PATCH", P + "/calendar"), ("DELETE", P + "/calendar"),
    ("DELETE", P + "/calendar/{feed_id}"),
    ("PUT", P + "/latest/seen"), ("PUT", P + "/summary/questions"), ("DELETE", P + "/members/{uid}")}


def fill(template): return re.sub(r"\{[^}:]+(:path)?\}", "1", template)
def scope(method, path, **more): return {"type": "http", "method": method, "path": path, "root_path": "", "app": main.app, **more}


class Table(unittest.TestCase):
    def test_every_route_has_a_demo_verdict(self):
        self.assertEqual(rp.unclassified("demo", main.app), (set(), set()))
        self.assertEqual(len(rp.DEMO), 265)

    def test_the_verdicts(self):
        by = lambda v: {k for k, x in rp.DEMO.items() if x is v}
        self.assertEqual(by(rp.ALLOW), EXPECTED_ALLOW)          # 35
        self.assertEqual(by(rp.PREVIEW), EXPECTED_PREVIEW)      # 7
        self.assertEqual(by(rp.READ_ONLY), EXPECTED_READ_ONLY)  # 19
        self.assertEqual(len(by(rp.HIDDEN)), 204)

    def test_route_of_finds_each_route(self):
        for m, t in rp.api_pairs(main.app):
            self.assertEqual(rp.route_of(scope(m, fill(t))), (m, t))
        self.assertIsNone(rp.route_of(scope("GET", "/api/nothing")))
        self.assertIsNone(rp.route_of(scope("HEAD", "/api/me")))   # a GET route answers no HEAD

    def test_verdict_fails_closed(self):
        self.assertIs(rp.verdict("demo", "GET", None), rp.HIDDEN)
        self.assertIs(rp.verdict("demo", "GET", "/api/not-a-route"), rp.HIDDEN)
        self.assertIs(rp.verdict("demo", "POST", "/api/not-a-route"), rp.READ_ONLY)
        self.assertIs(rp.verdict("no-such-mode", "GET", "/api/me"), rp.HIDDEN)

    def test_mode_of(self):
        with mock.patch.object(config, "DEMO", False):
            self.assertIsNone(rp.mode_of(scope("GET", "/")))
        with mock.patch.object(config, "DEMO", True):
            self.assertEqual(rp.mode_of(scope("GET", "/")), "demo")
            self.assertEqual(rp.mode_of(scope("GET", "/", **{"sanguity.listener": "sharing"})), "sharing")

    def test_pages(self):
        self.assertEqual({p for p in rp.pages("demo") if p.endswith(".html")}, {"index.html", "account.html", "settings.html", "summary.html", "guide.html",
                                            "providers.html", "sharing.html", "login.html"})
        for path in ("/", "/index.html", "/login.html", "/css/app.css", "/js/app.js", "/fonts/x.woff2", "/icons/i.svg",
                     "/manifest.webmanifest", "/sw.js"):
            self.assertTrue(rp.served("demo", path), path)
        for path in ("/setup.html", "/admin.html", "/import.html", "/sources.html", "/connect.html", "/share.html",
                     "/connect/return", "/ok.json", "/css/../setup.html"):
            self.assertFalse(rp.served("demo", path), path)
        self.assertFalse(rp.served("no-such-mode", "/"))
        self.assertEqual(rp.pages("no-such-mode"), frozenset())


if __name__ == "__main__":
    unittest.main(verbosity=2)
