#!/usr/bin/env python3
"""Saved views of the Documents tab (documents 5, #1402): server/docviews.py's check and save, the setting documents.views
kept by profile, PUT …/doc-views, and who sees a view. Fictional data only.

  python3 tests/test_doc_views.py
"""
import contextlib, io, json, os, sys, tempfile, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-doc-views-test-")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, docviews, main, ocr, settings  # noqa: E402
from server import profiles as prof  # noqa: E402

db = None


def setUpModule():
    global db
    # weakened: the text-recognition worker isn't started; these tests read no document's text
    with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):
        setUpModule.ctx = TestClient(main.app).__enter__()
    db = dbm.connect()


def tearDownModule():
    db.close()
    setUpModule.ctx.__exit__(None, None, None)


class Check(unittest.TestCase):
    """docviews.check: a profile's views as the tab keeps them, refused in words."""

    def test_a_view_is_kept_as_the_tab_shows_it(self):
        got = docviews.check([{"name": "  Dental   letters (fictional) ", "q": " crown ", "sort": "old", "pin": True,
                               "filters": {"view": "inbox", "kind": ["letter", "letter"], "tag": [3], "from": ["Dr. Lin (fictional)"],
                                           "year": ["2026"], "source": [], "linked": ["none"], "key": False}},
                              {"name": "Everything (fictional)", "filters": {"view": "all"}}])
        self.assertEqual(got, [{"name": "Dental letters (fictional)", "q": "crown", "sort": "old", "pin": True,
                                "filters": {"view": "inbox", "kind": ["letter"], "tag": [3], "from": ["Dr. Lin (fictional)"],
                                            "year": ["2026"], "linked": ["none"]}},
                               {"name": "Everything (fictional)", "filters": {}, "q": "", "sort": "new", "pin": False}])

    def test_refused_in_words(self):
        v = {"name": "A (fictional)"}
        f = lambda **x: [{**v, "filters": x}]   # noqa: E731
        for bad, said in (("x", docviews.NOT_A_LIST), ([1], docviews.NOT_A_VIEW), ([{**v, "colour": 1}], docviews.NOT_A_VIEW),
                          ([{"name": " "}], docviews.NO_NAME), ([{"name": 3}], docviews.NO_NAME),
                          ([{"name": "x" * 61}], docviews.NAME_LONG),
                          ([v, {"name": "a (FICTIONAL)"}], "There's more than one saved view called “a (FICTIONAL)”."),
                          ([{**v, "q": "x" * 201}], docviews.Q_LONG), ([{**v, "q": 5}], docviews.Q_LONG),
                          ([{**v, "sort": "date"}], docviews.SORT), ([{**v, "pin": "yes"}], docviews.PIN),
                          ([{**v, "filters": []}], docviews.FILTERS), (f(colour=[1]), docviews.FILTERS),
                          (f(kind=["memo"]), docviews.FILTERS), (f(tag=[True]), docviews.FILTERS), (f(tag=["3"]), docviews.FILTERS),
                          (f(tag=[0]), docviews.FILTERS), (f(year=["26"]), docviews.FILTERS), (f(linked=["some"]), docviews.FILTERS),
                          (f(view="outbox"), docviews.FILTERS), (f(key=1), docviews.FILTERS), (f(kind="letter"), docviews.FILTERS),
                          (f(**{"from": [""]}), docviews.FILTERS), (f(**{"from": ["x" * 201]}), docviews.FILTERS),
                          (f(source=[str(i) for i in range(51)]), docviews.VALUES),
                          (f(kind=[["letter"]]), docviews.FILTERS), (f(year=[{"2026": 1}]), docviews.FILTERS),   # (unhashable: words, not a 500)
                          ([{**v, "sort": ["new"]}], docviews.SORT), ([{**v, "filters": None}], docviews.FILTERS)):
            with self.subTest(bad=str(bad)[:60]):
                with self.assertRaises(docviews.ViewError) as e:
                    docviews.check(bad)
                self.assertEqual(str(e.exception), said)

    def test_at_most_twenty_and_three_pinned(self):
        many = [{"name": f"View {i} (fictional)"} for i in range(21)]
        self.assertEqual(len(docviews.check(many[:20])), 20)
        with self.assertRaises(docviews.ViewError) as e:
            docviews.check(many)
        self.assertEqual(str(e.exception), "At most 20 saved views on a profile.")
        pins = [{"name": f"Pinned {i} (fictional)", "pin": True} for i in range(4)]
        self.assertEqual(sum(v["pin"] for v in docviews.check(pins[:3])), 3)
        with self.assertRaises(docviews.ViewError) as e:
            docviews.check(pins)
        self.assertEqual(str(e.exception), "At most 3 saved views are pinned to the Overview.")

    def test_a_profiles_views_are_capped_in_all(self):   # each ~10,200 characters: three fit, four don't
        big = [{"name": f"V{i} (fictional)", "filters": {"from": [f"{j:03d}" + "x" * 197 for j in range(50)]}} for i in range(4)]
        self.assertEqual(len(docviews.check(big[:3])), 3)
        with self.assertRaises(docviews.ViewError) as e:
            docviews.check(big)
        self.assertEqual(str(e.exception), docviews.LIST_LONG)

    def test_kept_by_profile_is_a_sealed_setting_of_ones_own(self):
        d = settings.SETTINGS["documents.views"]
        self.assertEqual((d.scope, d.section, d.private, d.screen, d.by_profile, d.default, d.label),
                         ("user", "documents", True, False, True, [], "Saved document views"))   # (its default: a profile's part, as a page gets it)
        for i, kw in enumerate(({"scope": "profile"}, {"private": False}, {"screen": True})):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                settings.define(f"test.byprofile{i}", "documents", "T", {}, dict, **{"scope": "user", "private": True, "screen": False, "by_profile": True, **kw})
            self.assertNotIn(f"test.byprofile{i}", settings.SETTINGS)

    def test_the_whole_is_kept_by_profile(self):
        self.assertEqual(docviews.check_map({"p1.0": [{"name": "A (fictional)"}]}),
                         {"p1.0": [{"name": "A (fictional)", "filters": {}, "q": "", "sort": "new", "pin": False}]})
        for bad in ([], {"": []}, {5: []}, {"x" * 65: []}, {f"p{i}": [] for i in range(501)}):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(docviews.ViewError):
                docviews.check_map(bad)



PW = "harbour lantern pebble crow"   # fictional
H = {"X-Sanguity": "1"}
ROLES = {"robin": None, "eddie": "editor", "vera": "viewer", "stan": None}   # robin owns each profile; stan's isn't shared
UID, CLIENT = {}, {}
VIEW = {"name": "Dental letters (fictional)", "filters": {"tag": [1]}, "q": "", "sort": "title", "pin": True}


def signed_in():
    """The four accounts, each signed in once for the module."""
    if not UID:
        for n in ROLES:
            UID[n] = accounts.create(db, n, password=PW)[0]
        for n in ROLES:
            c = TestClient(main.app)
            r = c.post("/api/login", json={"username": n, "password": PW}, headers=H)
            assert r.status_code == 200, r.text
            CLIENT[n] = c
    return CLIENT


def uid_of(pid):
    return db.execute("SELECT uid FROM profiles WHERE id=?", (pid,)).fetchone()[0]


class RouteCase(unittest.TestCase):
    """A profile of robin's, shared with eddie (editor) and vera (viewer); and a second of robin's, shared with eddie
    (editor). Each test starts with no saved views anywhere."""

    @classmethod
    def setUpClass(cls):
        cls.c = signed_in()
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=UID["robin"])
        for n, role in ROLES.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (UID[n], cls.pid, role))
        cls.other = prof.create_profile(db, "Robin's other (fictional)", owner_id=UID["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (UID["eddie"], cls.other))

    def setUp(self):
        with dbm.transaction(db):
            db.execute("DELETE FROM settings WHERE key='documents.views'")

    def call(self, who, method, url, body=None):
        c = self.c[who] if who else TestClient(main.app)
        return c.request(method, url, json=body, headers=H) if body is not None else c.request(method, url, headers=H)

    def stored_views(self, who):
        return settings.whole_of(db, "documents.views", UID[who])

    def views(self, who, pid=None):
        r = self.call(who, "GET", f"/api/profiles/{pid or self.pid}/settings")
        self.assertEqual(r.status_code, 200, r.text[:200])
        return r.json()["documents"]["views"]


class Views(RouteCase):
    """documents.views: each account's own, this profile's list alone, changed by its own route only."""

    def test_merged_gives_this_profiles_list_alone(self):
        other = {**VIEW, "name": "Other (fictional)"}
        with dbm.transaction(db):
            settings.put(db, "documents.views", {uid_of(self.pid): [VIEW], uid_of(self.other): [other]}, uid=UID["robin"])
        self.assertEqual(self.views("robin"), [VIEW])
        self.assertEqual(self.views("robin", pid=self.other), [other])
        self.assertEqual(self.views("eddie"), [])
        self.assertEqual(self.views("eddie", pid=self.other), [])
        self.assertEqual(self.views("vera"), [])
        mine = self.call("robin", "GET", "/api/settings/user")
        self.assertEqual(mine.status_code, 200)
        self.assertNotIn("documents.views", mine.json())
        answers = [self.call(who, "GET", url) for who, url in (
            ("robin", f"/api/profiles/{self.pid}/settings"), ("robin", f"/api/profiles/{self.other}/settings"),
            ("eddie", f"/api/profiles/{self.pid}/settings"), ("vera", f"/api/profiles/{self.pid}/settings"),
            ("robin", "/api/settings/user"), ("robin", f"/api/profiles/{self.pid}/settings/sections"),
            ("robin", "/api/settings/user/sections"))]
        for r in answers:
            with self.subTest(url=r.url):
                self.assertEqual(r.status_code, 200)
                self.assertNotIn(uid_of(self.pid), r.text)
                self.assertNotIn(uid_of(self.other), r.text)
        for r in answers[-2:]:   # (Ruling 7) no new section on the Settings screen: the setting has none
            self.assertNotIn("documents", [x["id"] for x in r.json()["sections"]])
        self.assertNotIn("Other (fictional)", answers[0].text)
        self.assertNotIn("Dental letters (fictional)", answers[2].text + answers[3].text)

    def test_the_settings_routes_never_change_it(self):
        with dbm.transaction(db):
            settings.put(db, "documents.views", {uid_of(self.pid): [VIEW]}, uid=UID["robin"])
        had = self.stored_views("robin")
        p = f"/api/profiles/{self.pid}/settings"
        for method, url, body in (("PUT", "/api/settings/user/documents.views", {"value": {}}),
                                  ("PUT", p + "/documents.views", {"value": []}),
                                  ("DELETE", p + "/documents.views", None),
                                  ("PUT", p + "/documents.views/name", {"name": "x", "to": "y"})):
            for who in ("robin", "vera"):
                with self.subTest(who=who, method=method, url=url):
                    r = self.call(who, method, url, body)
                    self.assertEqual((r.status_code, r.json()), (404, {"detail": "That setting is saved from its own page."}))
        for url in ("/api/settings/user/reset", p + "/reset"):
            with self.subTest(url=url):
                r = self.call("robin", "POST", url, {"section": "documents"})
                self.assertEqual((r.status_code, r.json()), (404, {"detail": "There's no such section."}))
        self.assertEqual(self.stored_views("robin"), had)
        self.assertEqual(self.views("robin"), [VIEW])

if __name__ == "__main__":
    unittest.main(verbosity=1)
