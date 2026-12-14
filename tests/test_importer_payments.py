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

    def test_a_payment_with_its_formats_own_key(self):
        k = pay.Keys("x")
        p = pay.payment("2026-03-02", "Lakeside", 40.0, "", "", "", k, key="payments-firefly:h:0123456789abcdef")
        self.assertEqual((p["key"], k.seen), ("payments-firefly:h:0123456789abcdef", collections.Counter()))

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


FF = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-firefly")
FF62, FF61 = os.path.join(FF, "v6-2", "firefly-export.csv"), os.path.join(FF, "v6-1", "firefly-export.csv")


def ff_csv(tmp, rows, name="ff.csv", path=FF62):
    """A Firefly file with the fixture's header and these rows ({column: value}; the rest empty), in tmp."""
    import csv as _csv
    with open(path, encoding="utf-8") as f:
        header = next(_csv.reader(f))
    p = os.path.join(tmp, name)
    with open(p, "w", encoding="utf-8", newline="") as f:
        w = _csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header][:-1])   # one short, as Firefly writes
    return p


def ff_row(j, kind="Withdrawal", amount="-40.00", day="2026-03-02", **kw):
    return {"group_id": str(j), "journal_id": str(j), "type": kind, "currency_code": "USD", "amount": amount,
            "description": "Visit", "date": day + "T00:00:00-05:00", "source_name": "Checking (fictional)",
            "destination_name": "Lakeside Clinic (fictional)", "category": "Medical", **kw}


MINE = {"categories": ["Dental", "Medical", "Pharmacy"], "tags": [], "budgets": [], "deposits": True}
NOT_KEPT = ("Harbor Market", "Maple Court", "Example Employer", "Apotheke", "Weekly shop", "March rent", "Salary", "Snacks",
            "1450", "86.2", "2300", "NL00FICT", "4471", "HSA contribution")
NEEDED_FF = ("journal_id", "group_id", "type", "amount", "date", "description", "source_name", "destination_name", "category", "tags")


class Firefly(unittest.TestCase):
    def setUp(self):
        from server.importers import payments_firefly as ff
        self.ff, self.tmp = ff, tempfile.mkdtemp(prefix="sanguity-firefly-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_both_headers_picked_above_the_payments_spreadsheet(self):
        for path in (FF62, FF61):
            files = {"firefly-export.csv": path}
            self.assertEqual(reg.match(files)["importer"].NAME, "payments-firefly")
            self.assertEqual((self.ff.detect(files), reg.get("payments-csv").detect(files)), (0.95, 0.85))
        plain = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-csv", "budget-app")
        self.assertEqual(reg.match(reg.files_in(plain))["importer"].NAME, "payments-csv")
        self.assertEqual(self.ff.detect({"x.csv": ff_csv(self.tmp, [])}), 0.95, "a header alone, no rows")
        no_tags = os.path.join(self.tmp, "no-tags.csv")
        with open(no_tags, "w") as f:
            f.write("journal_id,group_id,type,amount,date,description,source_name,destination_name,category\n")
        self.assertEqual(self.ff.detect({"no-tags.csv": no_tags}), 0.0)

    def test_a_first_read_offers_categories_tags_and_budgets(self):
        out = self.ff.parse({"firefly-export.csv": FF62})
        self.assertEqual((out["data"]["outOfPocket"]["payments"], out.get("choice")), ([], None))
        ch = out["choices"]
        self.assertEqual((ch["total"], ch["from"], ch["to"], ch["words"]), (12, "2026-01-01", "2026-03-26", None))
        self.assertEqual([(x["key"], x["label"], [(i["name"], i["n"]) for i in x["items"]]) for x in ch["lists"]],
                         [("categories", "Categories", [("Groceries", 2), ("Medical", 2), ("Pharmacy", 2), ("Dental", 1), ("Income", 1), ("Rent", 1)]),
                          ("tags", "Tags", [("HSA", 3), ("dental-2026", 1)]),
                          ("budgets", "Budgets", [("Health", 3), ("Household", 2)])])
        self.assertEqual(ch["flags"], [{"key": "deposits", "label": "Count deposits in these as refunds", "on": True}])
        self.assertEqual(self.ff.parse({"firefly-export.csv": FF61})["choices"], ch, "6.1 offers the same")

    def test_refusals_and_warnings(self):
        rows = [ff_row(j) for j in range(1, 7)]
        with mock.patch.object(pay, "MAX_ROWS", 5), self.assertRaises(ValueError) as e:   # weakened: cap shrunk to test it
            self.ff.parse({"ff.csv": ff_csv(self.tmp, rows)})
        self.assertEqual(str(e.exception), "ff.csv has more than 5 transactions. Export a shorter span of dates from Firefly III and upload that.")
        with self.assertRaises(ValueError) as e:
            self.ff.parse({"ff.csv": ff_csv(self.tmp, [ff_row(1, description="x" * 200_000)])})
        self.assertTrue(str(e.exception).startswith("ff.csv couldn't be read as a Firefly III export near line"), e.exception)
        out = self.ff.parse({"ff.csv": ff_csv(self.tmp, [ff_row(1, day="2026-02-30"), ff_row(2, amount="1e5"), ff_row(3, amount="0.00"), ff_row(4)]),
                             "notes.csv": ff_csv(self.tmp, [], "notes.csv", os.path.join(ROOT, "tests", "fixtures", "payments-choose", "actual-budget.csv"))})
        self.assertEqual((out["choices"]["total"], out["choices"]["lists"][0]["items"]), (4, [{"name": "Medical", "n": 1}]))
        said = " ".join(out["warnings"])
        for bit in ("Not read: notes.csv isn't a Firefly III transactions export.", "with an amount that couldn't be read",
                    "1 date in the upload doesn't exist on the calendar (like 2026-02-30)"):
            self.assertIn(bit, said)
        with self.assertRaises(ValueError) as e:
            self.ff.parse({"notes.csv": os.path.join(ROOT, "tests", "fixtures", "payments-choose", "actual-budget.csv")})
        self.assertEqual(str(e.exception), "The upload has no Firefly III transactions export (.csv) to read.")

    def test_warnings_name_the_file_and_line_never_a_cells_text(self):
        secret = dict(description="Zebra visit (fictional)", destination_name="Quokka Clinic (fictional)", category="Wombat care")
        out = self.ff.parse({"ff.csv": ff_csv(self.tmp, [ff_row(1, amount="12,50", **secret), ff_row(2, day="03/02/2026", **secret),
                                                         ff_row(3, amount="1e5", **secret), ff_row(4)])})
        said = " ".join(out["warnings"])
        self.assertIn("ff.csv line 2", said)
        self.assertEqual([x for x in ("Zebra", "Quokka", "Wombat", "12,50", "03/02", "1e5") if x in said], [])

    def test_only_fireflys_own_columns_are_kept(self):
        p = os.path.join(self.tmp, "wide.csv")
        with open(p, "w", encoding="utf-8") as f:
            f.write(",".join(("Category",) + NEEDED_FF[:-1] + ("tags", "TAGS")) + "".join(f",x{i}" for i in range(5000)) + "\n")
            f.write("Medical,1,1,Withdrawal,-40.00,2026-03-02T00:00:00-05:00,Visit,Checking,Lakeside,Rent,HSA,other\n")
        rows = self.ff._rows("wide.csv", p)
        self.assertEqual((len(rows), sorted(rows[0]), rows[0]["category"], rows[0]["tags"], rows[0].line),
                         (1, sorted(NEEDED_FF), "Medical", "HSA", 2), "the first of two columns of one name; x0... left out")

    def chosen(self, choice, path=FF62):
        return self.ff.parse({"firefly-export.csv": path}, choose=choice)

    def test_only_the_chosen_rows(self):
        out = self.chosen(MINE)
        self.assertEqual([(p["d"], p["payee"], p["amount"], p["account"], p["memo"], p["group"]) for p in out["data"]["outOfPocket"]["payments"]], [
            ("2026-03-02", "Lakeside Clinic (fictional)", 40.0, "HSA – Fidelity (fictional)", "Office visit copay", "Medical bills"),
            ("2026-03-05", "Corner Pharmacy (fictional)", 12.5, "Checking (fictional)", "Prescription", "Pharmacy"),
            ("2026-03-20", "Lakeside Clinic (fictional)", -15.0, "Checking (fictional)", "Refund of overpayment", "Medical bills"),
            ("2026-03-21", "Northfield Dental (fictional)", 95.0, "Checking (fictional)", "Cleaning", "Dental"),
            ("2026-03-24", "Corner Pharmacy (fictional)", 9.99, "Checking (fictional)", "Allergy tablets", "Pharmacy")])
        self.assertEqual(out["choice"], {"applied": MINE, "read": 12, "kept": 5, "left_out": [
            {"n": 1, "what": "transfers"}, {"n": 1, "what": "balance entries"}, {"n": 1, "what": "in another currency"}]})
        said = repr({k: v for k, v in out.items() if k != "choices"})
        self.assertEqual([x for x in NOT_KEPT if x in said], [], "nothing unchosen, no IBAN, no note leaves the parse")
        there = reg.in_child("server.importers:read", None, {"firefly-export.csv": FF62}, False, None, None, {"firefly": MINE}, [])
        self.assertEqual(there["data"]["outOfPocket"]["payments"], out["data"]["outOfPocket"]["payments"])
        self.assertEqual(self.chosen(MINE, FF61)["data"], out["data"], "6.1 reads alike, signs as stored")

    def test_by_tag_or_budget(self):
        n = lambda c: [p["amount"] for p in self.chosen({**MINE, **c})["data"]["outOfPocket"]["payments"]]  # noqa: E731
        self.assertEqual(n({"categories": [], "tags": ["HSA"]}), [40.0, -15.0, 95.0])
        self.assertEqual(n({"categories": [], "budgets": ["Health"]}), [40.0, 12.5, 95.0])

    def test_deposits_and_transfers(self):
        self.assertEqual([p["amount"] for p in self.chosen({**MINE, "deposits": False})["data"]["outOfPocket"]["payments"]],
                         [40.0, 12.5, 95.0, 9.99])
        p = ff_csv(self.tmp, [ff_row(1, "Transfer", "200.00", destination_name="HSA – Fidelity (fictional)"),
                              ff_row(2, "Liability credit", "50.00"), ff_row(3, "Reconciliation", "1.00"), ff_row(4, "Invalid"),
                              ff_row(5, currency_code="EUR")])
        out = self.ff.parse({"ff.csv": p}, choose=MINE)
        self.assertEqual((out["data"]["outOfPocket"]["payments"], out["choice"]["left_out"]), ([], [
            {"n": 1, "what": "transfers"}, {"n": 2, "what": "balance entries"}, {"n": 1, "what": "in another currency"},
            {"n": 1, "what": "of another type"}]))

    def test_amounts_read_exactly(self):
        p = ff_csv(self.tmp, [ff_row(1, amount="-2.675"), ff_row(2, amount="-0.1"), ff_row(3, amount="+19.999999999999")])
        self.assertEqual(sorted(x["amount"] for x in self.ff.parse({"ff.csv": p}, choose=MINE)["data"]["outOfPocket"]["payments"]),
                         [0.1, 2.68, 20.0], "half up in Decimal (a float would give 2.67)")

    def test_an_amount_under_a_cent_is_no_amount_in_both_reads(self):
        p = ff_csv(self.tmp, [ff_row(1, amount="-0.001"), ff_row(2, amount="0.004", category="Dental"), ff_row(3, amount="-0.005", category="Pharmacy")])
        first = self.ff.parse({"ff.csv": p})
        self.assertEqual([(i["name"], i["n"]) for i in first["choices"]["lists"][0]["items"]], [("Pharmacy", 1)],
                         "what rounds to 0.00 isn't offered")
        out = self.ff.parse({"ff.csv": p}, choose=MINE)
        self.assertEqual([x["amount"] for x in out["data"]["outOfPocket"]["payments"]], [0.01])
        self.assertEqual((out["warnings"], out["choice"]["read"]), (first["warnings"], 3), "the first and chosen reads agree")
        self.assertEqual(sum("with no amount" in w for w in first["warnings"]), 1, first["warnings"])
        big = ff_csv(self.tmp, [ff_row(1, amount="-1000000000000.01"), ff_row(2, amount="-1000000000000.00", category="Dental")])
        first = self.ff.parse({"ff.csv": big})
        self.assertEqual([(i["name"], i["n"]) for i in first["choices"]["lists"][0]["items"]], [("Dental", 1)], "too large for a payment: not offered")
        out = self.ff.parse({"ff.csv": big}, choose=MINE)
        self.assertEqual(([x["amount"] for x in out["data"]["outOfPocket"]["payments"]], out["warnings"]), ([1e12], first["warnings"]))
        self.assertIn("with an amount too large to be one", " ".join(first["warnings"]))

    def test_keys_stable_across_exports_and_apart_across_installs(self):
        a = {p["memo"]: p["key"] for p in self.chosen(MINE)["data"]["outOfPocket"]["payments"]}
        self.assertRegex(a["Prescription"], r"^payments-firefly:h:[0-9a-f]{16}$")
        self.assertEqual(a, {p["memo"]: p["key"] for p in self.chosen(MINE, FF61)["data"]["outOfPocket"]["payments"]})
        one = ff_csv(self.tmp, [ff_row(17, day="2026-03-02")], "one.csv")
        other = ff_csv(self.tmp, [ff_row(17, day="2026-03-09")], "other.csv")
        keys = [self.ff.parse({n: p}, choose=MINE)["data"]["outOfPocket"]["payments"][0]["key"] for n, p in (("one.csv", one), ("other.csv", other))]
        self.assertNotEqual(*keys)
        both = self.ff.parse({"a.csv": one, "b.csv": ff_csv(self.tmp, [ff_row(17, day="2026-03-02")], "b.csv")}, choose=MINE)
        self.assertEqual((len(both["data"]["outOfPocket"]["payments"]), both["choice"]["left_out"]), (1, [{"n": 1, "what": "listed twice in the upload"}]))

    def test_currency(self):
        p = ff_csv(self.tmp, [ff_row(1, currency_code="EUR"), ff_row(2, currency_code="USD"), ff_row(3, currency_code="")])
        out = self.ff.parse({"ff.csv": p}, choose=MINE)
        self.assertEqual((len(out["data"]["outOfPocket"]["payments"]), out["choice"]["left_out"]), (2, [{"n": 1, "what": "in another currency"}]),
                         "a tie goes to EUR (first by code); blank counts as the file's")

    def test_names_cleaned_before_they_are_matched(self):
        p = ff_csv(self.tmp, [ff_row(1, category="Medical\u202e"), ff_row(2, category=" Medical\u200b "), ff_row(3, tags="HSA\x00,", category="")])
        first = self.ff.parse({"ff.csv": p})["choices"]["lists"]
        self.assertEqual([[(i["name"], i["n"]) for i in x["items"]] for x in first[:2]], [[("Medical", 2)], [("HSA", 1)]])
        self.assertEqual(len(self.ff.parse({"ff.csv": p}, choose={**MINE, "tags": ["HSA"]})["data"]["outOfPocket"]["payments"]), 3)

    def test_no_advice_and_nothing_that_contacts_anything(self):
        with open(os.path.join(ROOT, "server", "importers", "payments_firefly.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(re.findall(r"^(?:import|from)\s+(?!(?:collections|csv|decimal|io|re)\b|\.)(\S+)", src, re.M), [])
        self.assertEqual(re.findall(r"\bshould\b|\bmust\b|need to|\brecommend", src, re.I), [])

    def test_the_row_cap_counts_the_whole_upload(self):
        a = ff_csv(self.tmp, [ff_row(j) for j in range(1, 4)], "a.csv")
        b = ff_csv(self.tmp, [ff_row(j) for j in range(4, 7)], "b.csv")
        with mock.patch.object(pay, "MAX_ROWS", 5), self.assertRaises(ValueError) as e:   # weakened: cap shrunk to test it
            self.ff.parse({"a.csv": a, "b.csv": b})
        self.assertEqual(str(e.exception), "b.csv has more than 5 transactions. Export a shorter span of dates from Firefly III and upload that.")
        with mock.patch.object(pay, "MAX_ROWS", 6):   # weakened: cap shrunk to test it
            self.assertEqual(self.ff.parse({"a.csv": a, "b.csv": b})["choices"]["total"], 6)


class NonAsciiDigits(unittest.TestCase):
    """A date or amount in another script's digits is refused like any malformed one, never stored as written (#1866)."""
    ARABIC_DAY = "\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662"   # 2026-03-02

    def test_firefly_row_with_such_a_day_or_amount_is_left_out(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-pay-")
        self.addCleanup(shutil.rmtree, tmp, True)
        rows = [ff_row(1, day=self.ARABIC_DAY), ff_row(2, amount="-\u0664\u0660.00"), ff_row(3)]
        out = reg.get("payments-firefly").parse({"ff.csv": ff_csv(tmp, rows)}, choose=MINE)
        got = out["data"]["outOfPocket"]["payments"]
        self.assertEqual(len(got), 1)
        self.assertTrue(all(re.fullmatch(r"[0-9-]+", p["d"][:10]) for p in got), got)
        self.assertIn("with a date that couldn't be read", " ".join(out["warnings"]))
        self.assertEqual(out["choices"]["total"], 3)

    def test_the_first_reads_span_ignores_such_days(self):
        out = pay.choices(2, [self.ARABIC_DAY, "2026-03-05"], [])
        self.assertEqual((out["from"], out["to"]), ("2026-03-05", "2026-03-05"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
