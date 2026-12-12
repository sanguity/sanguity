#!/usr/bin/env python3
"""Payments files that are chosen from (#1164, finance 1): server/importers/_payments.py, what the finance formats share:
the choice and its check, the filter's helpers, keys, text cleaning, the care words and codes. Fictional data only.

  python3 tests/test_importer_payments.py
"""
import atexit, collections, os, re, shutil, sys, tempfile, types, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if "SANGUITY_DATA" not in os.environ:   # job_fakes' gate file lives in it; removed when this process ends
    os.environ["SANGUITY_DATA"] = tempfile.mkdtemp(prefix="sanguity-payments-test-")
    atexit.register(shutil.rmtree, os.environ["SANGUITY_DATA"], True)

from server import importers as reg, sandbox   # noqa: E402
from server.importers import _payments as pay   # noqa: E402
import job_fakes   # noqa: E402

OFFERED = pay.choices(9, ["2026-03-01", "2026-03-22", "not a day"],
                      lists=[pay.offer("categories", "Categories", collections.Counter({"Medical": 2, "Dental": 1, "Groceries": 1})),
                             pay.offer("accounts", "Accounts", collections.Counter({"Checking": 7, "HSA card": 1}))],
                      flags=[{"key": "deposits", "label": "Count money in under these as refunds", "on": True}],
                      words=pay.suggest(["Lakeside Clinic (fictional) Copay", "Corner Pharmacy (fictional)", "Harbor Market (fictional)"],
                                        ["lakeside"]))


class Shared(unittest.TestCase):
    def test_text_is_cleaned_and_capped(self):
        self.assertEqual(pay.clean("  Lakeside‮ Clinic\x00\t(fictional)​ ", pay.PAYEE_MAX), "Lakeside Clinic (fictional)")
        self.assertEqual(len(pay.clean("x" * 5000, pay.NAME_MAX)), 120)
        self.assertEqual([pay.clean(v, 10) for v in (None, 12, "")], ["", "", ""])

    def test_a_word_matches_at_a_words_start(self):
        h = pay.hits
        self.assertEqual([h("LAKESIDE-CLINIC (fictional)", "clinic"), h("Corner Pharmacy", "pharm"), h("Lab Corp", "lab"),
                          h("Collaborative", "lab"), h("Urgent  Care of X", "urgent care"), h("", "x"), h("x", "")],
                         [True, True, True, False, True, False, False])

    def test_suggested_words_with_their_counts(self):
        self.assertEqual(OFFERED["words"], {"label": "Payees with these words", "of": 3, "suggested": [
            {"word": "clinic", "n": 1}, {"word": "lakeside", "n": 1}, {"word": "pharmacy", "n": 1}]})

    def test_offered_lists_by_count_and_capped(self):
        self.assertEqual(OFFERED["lists"][0]["items"], [{"name": "Medical", "n": 2}, {"name": "Dental", "n": 1}, {"name": "Groceries", "n": 1}])
        self.assertEqual((OFFERED["total"], OFFERED["from"], OFFERED["to"]), (9, "2026-03-01", "2026-03-22"))
        many = pay.offer("categories", "Categories", collections.Counter({f"Cat {i:04}": 1 for i in range(pay.MAX_OFFERED + 12)}))
        self.assertEqual((len(many["items"]), many["more"]), (pay.MAX_OFFERED, 12))
        self.assertEqual(pay.offer("c", "C", collections.Counter({"‮": 3, "x" * 5000: 1}))["items"], [{"name": "x" * 120, "n": 1}])

    def test_a_choice_is_checked_against_what_was_offered(self):
        ok = pay.check({"categories": ["Medical", "Dental", "Medical"], "words": [" Lakeside ", "lakeside", "dental"]}, OFFERED)
        self.assertEqual(ok, {"categories": ["Dental", "Medical"], "accounts": [], "deposits": True, "words": ["Lakeside", "dental"]})
        for bad in ([], "Medical", {}, {"categories": ["Groceries!"]}, {"tags": []}, {"categories": "Medical"}, {"deposits": "yes"},
                    {"words": ["w"] * 61}, {"words": ["x" * 41]}, {"words": ["‮"]}, {"categories": [1]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as e:
                pay.check(bad, OFFERED)
            self.assertEqual(str(e.exception), pay.REFUSED, "never the text sent")
        with self.assertRaises(ValueError):
            pay.check({"words": ["clinic"]}, {**OFFERED, "words": None})

    def test_a_remembered_choice_keeps_its_shape(self):
        v = {"categories": ["Medical"], "deposits": False, "words": ["clinic"]}
        self.assertEqual(pay.clean_choice(v), v)
        for bad in (None, [], {"Bad Key": []}, {"categories": "x"}, {"categories": ["x"] * (pay.MAX_OFFERED + 1)},
                    {"words": ["x" * 41]}, {"k" + "a" * i: [] for i in range(11)}, {"categories": [{"a": 1}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pay.clean_choice(bad)

    def test_picked_by_a_list_or_a_word(self):
        c = {"categories": ["Medical"], "accounts": ["HSA card"], "words": ["lakeside"]}
        p = lambda cat, acct, text: pay.picked(c, {"categories": cat, "accounts": acct}, text)  # noqa: E731
        self.assertEqual([p("Medical", "Checking", ""), p("Groceries", "HSA card", ""), p("Groceries", "Checking", "Lakeside Clinic"),
                          p("Groceries", "Checking", "Harbor Market"), p(["Rent", "Medical"], "Checking", "")],
                         [True, True, True, False, True])

    def test_keys_count_repeats(self):
        k = pay.Keys("choosing-test")
        a, b, c = k("2026-03-02", "Lakeside", "40.00"), k("2026-03-02", "Lakeside", "40.00"), k("2026-03-02", "Lakeside", "41.00")
        self.assertRegex(a, r"^choosing-test:h:[0-9a-f]{16}$")
        self.assertEqual((b, c == a), (a + ":2", False))

    def test_a_payment_entry(self):
        k = pay.Keys("choosing-test")
        p = pay.payment("2026-03-05", "Corner Pharmacy (fictional)‮", 12.5, "HSA card", "Prescription", "Pharmacy", k)
        self.assertEqual({x: p[x] for x in ("d", "payee", "group", "amount", "account", "memo", "est")},
                         {"d": "2026-03-05", "payee": "Corner Pharmacy (fictional)", "group": "Pharmacy", "amount": 12.5,
                          "account": "HSA card", "memo": "Prescription", "est": False})
        self.assertEqual([pay.payment("2026-03-05", "X", a, "", "", "", k) for a in (float("inf"), 2e12, float("nan"))], [None] * 3)

    def test_what_was_applied_said_in_counts(self):
        self.assertEqual(pay.applied({"categories": ["Medical"]}, 9, 4, [(2, "transfers"), (0, "in another currency")]),
                         {"applied": {"categories": ["Medical"]}, "read": 9, "kept": 4, "left_out": [{"n": 2, "what": "transfers"}]})

    def test_care_codes_and_words_as_the_design_lists_them(self):
        self.assertEqual(sorted(pay.CARE_CODES), ["4119", "5047", "5122", "5912", "5975", "5976", "8011", "8021", "8031", "8041",
                                                  "8042", "8043", "8049", "8050", "8062", "8071", "8099"])
        self.assertEqual(pay.CARE_WORDS, ("pharmacy", "dental", "dentist", "medical", "clinic", "hospital", "optometr",
                                          "urgent care", "lab", "physical therapy", "orthodont"))

    def test_a_value_that_is_neither_text_nor_a_list_is_nothing(self):   # a missing column gives None
        c = {"categories": ["Medical"], "words": ["clinic"]}
        self.assertFalse(pay.picked(c, {"categories": None}, "Corner Market"))
        self.assertFalse(pay.picked(c, {"categories": 5}, "Corner Market"))
        self.assertTrue(pay.picked(c, {"categories": None}, "Lakeside Clinic"))
        self.assertTrue(pay.picked(c, {"categories": ["Medical"]}, "x"))

    def test_suggest_folds_each_word_once(self):
        calls = []
        real = pay.even
        pay.even = lambda t: calls.append(t) or real(t)
        try:
            pay.suggest(["a clinic"] * 5, hints=())
        finally:
            pay.even = real
        self.assertEqual(len(calls), len(pay.CARE_WORDS) + 5, "each word folded once, each text once")

    def test_no_advice_and_nothing_that_contacts_anything(self):
        bad = re.compile(r"\bshould\b|\bmust\b|need to|\brecommend", re.I)
        self.assertEqual([s for s in (pay.REFUSED, pay.WORDS_LABEL) if bad.search(s)], [])
        with open(os.path.join(ROOT, "server", "importers", "_payments.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(re.findall(r"^(?:import|from)\s+(?!(?:collections|hashlib|math|re|unicodedata)\b|\.)(\S+)", src, re.M), [])


CSV = os.path.join(ROOT, "tests", "fixtures", "payments-choose", "actual-budget.csv")
OTHERS = ("Harbor Market", "Maple Court", "Example Employer", "Transfer from", "Transfer to", "1450", "86.2", "2300")


class Registry(unittest.TestCase):
    def setUp(self):
        # weakened: the test-only payments stand-in; the real importers come in finance 2-6
        for p in (mock.patch.object(reg, "importers", job_fakes.importers),
                  mock.patch.object(sandbox, "PRELOAD", [(os.path.dirname(os.path.abspath(__file__)), "job_fakes")])):
            p.start()
            self.addCleanup(p.stop)
        self.files = {"actual-budget.csv": CSV}

    def read(self, choose=None, hints=()):
        return reg.in_child("server.importers:read", None, self.files, False, None, None, choose, list(hints))

    def test_the_gate_follows_the_data_folder_at_use(self):
        with mock.patch.dict(os.environ, {"SANGUITY_DATA": "/elsewhere"}):
            self.assertEqual(job_fakes.GATE.path, os.path.join("/elsewhere", "gate-open"))

    def test_the_stand_in_is_picked_above_the_payments_spreadsheet(self):
        self.assertEqual(reg.match(self.files)["importer"].NAME, "choosing-test")
        self.assertEqual(reg.get("payments-csv").detect(self.files), 0.85)

    def test_a_first_read_offers_choices_and_holds_no_payments(self):
        out = self.read(hints=["lakeside"])
        self.assertEqual((out["importer"], out["problems"], out["data"]["outOfPocket"]["payments"], out["choice"]), ("choosing-test", [], [], None))
        ch = out["choices"]
        self.assertEqual((ch["total"], ch["from"], ch["to"]), (9, "2026-03-01", "2026-03-22"))
        self.assertEqual([(x["key"], [(i["name"], i["n"]) for i in x["items"]]) for x in ch["lists"]],
                         [("categories", [("Medical", 2), ("Dental", 1), ("Groceries", 1), ("Income", 1), ("Pharmacy", 1), ("Rent", 1)]),
                          ("accounts", [("Checking", 7), ("HSA card", 1), ("Savings", 1)])])
        self.assertEqual([(w["word"], w["n"]) for w in ch["words"]["suggested"]], [("clinic", 2), ("lakeside", 2), ("dental", 1), ("pharmacy", 1)])

    def test_with_a_choice_only_the_chosen_rows_leave_the_child(self):
        mine = {"categories": ["Dental", "Medical", "Pharmacy"], "accounts": [], "deposits": True, "words": []}
        out = self.read({"actual": mine})
        self.assertEqual(sorted((p["payee"], p["amount"]) for p in out["data"]["outOfPocket"]["payments"]),
                         [("Corner Pharmacy (fictional)", 12.5), ("Lakeside Clinic (fictional)", -15.0),
                          ("Lakeside Clinic (fictional)", 40.0), ("Northfield Dental (fictional)", 95.0)])
        self.assertEqual(out["choice"], {"applied": mine, "read": 9, "kept": 4, "left_out": [{"n": 2, "what": "transfers"}]})
        said = repr({k: v for k, v in out.items() if k != "choices"})   # (the names offered are the review's to show)
        self.assertEqual([x for x in OTHERS if x in said], [])
        self.assertEqual(len(self.read({"actual": {**mine, "deposits": False}})["data"]["outOfPocket"]["payments"]), 3)
        self.assertEqual(len(self.read({"actual": {"accounts": ["HSA card"]}})["data"]["outOfPocket"]["payments"]), 1)
        self.assertEqual(len(self.read({"actual": {"words": ["clinic"]}})["data"]["outOfPocket"]["payments"]), 2)

    def test_another_formats_choice_is_a_first_read(self):
        out = self.read({"firefly": {"categories": ["Medical"]}})
        self.assertEqual((out["data"]["outOfPocket"]["payments"], out["choice"]), ([], None))

    def test_payments_before_a_choice_are_a_problem(self):
        leak = {"events": [], "details": {}, "labs": [], "costs": [],
                "outOfPocket": {"payments": [{"d": "2026-03-06", "payee": "Harbor Market (fictional)", "amount": 86.2}]}}
        leaky = types.SimpleNamespace(NAME="leaky-test", LABEL="Leaky test format", CHOOSES="actual", detect=lambda files: 1.0,
                                      parse=lambda files, choose=None, hints=(): {"data": leak, "warnings": [], "choices": {}})
        # weakened: one made-up importer that chooses nothing, the case under test
        with mock.patch.object(reg, "importers", lambda: reg.accept([leaky])):
            self.assertEqual(reg.read(lambda name: None, None, self.files, False), {"importer": "leaky-test", "problems": [reg.CHOSE_NOTHING]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
