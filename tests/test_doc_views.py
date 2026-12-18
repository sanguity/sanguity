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

from server import db as dbm, docviews, main, ocr  # noqa: E402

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

    def test_the_whole_is_kept_by_profile(self):
        self.assertEqual(docviews.check_map({"p1.0": [{"name": "A (fictional)"}]}),
                         {"p1.0": [{"name": "A (fictional)", "filters": {}, "q": "", "sort": "new", "pin": False}]})
        for bad in ([], {"": []}, {5: []}, {"x" * 65: []}, {f"p{i}": [] for i in range(501)}):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(docviews.ViewError):
                docviews.check_map(bad)


if __name__ == "__main__":
    unittest.main(verbosity=1)
