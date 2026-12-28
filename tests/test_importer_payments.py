#!/usr/bin/env python3
"""Payments files that are chosen from (#1164, finance 1): server/importers/_payments.py, what the finance formats share:
the choice and its check, the filter's helpers, keys, text cleaning, the care words and codes. Fictional data only.
Finance 4: server/importers/_ofx.py, OFX and QFX read safely (SGML by its own tokenizer, XML through a target that
builds no tree), and payments_ofx.py, the accounts, words and merchant codes chosen from.

  python3 tests/test_importer_payments.py
"""
import atexit, collections, decimal, json, os, re, shutil, sys, tempfile, types, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if "SANGUITY_DATA" not in os.environ:   # job_fakes' gate file lives in it; removed when this process ends
    os.environ["SANGUITY_DATA"] = tempfile.mkdtemp(prefix="sanguity-payments-test-")
    atexit.register(shutil.rmtree, os.environ["SANGUITY_DATA"], True)

from server import importers as reg, sandbox   # noqa: E402
from server.importers import _ofx, _payments as pay   # noqa: E402
from server.importers import _claims   # noqa: E402
from server.importers._claims import hkey   # noqa: E402
from server.importers.common import Check   # noqa: E402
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

    def test_long_numbers_masked(self):
        """(#1956) A run of 9 or more digits in a payee or memo, whitespace, a dash or a minus between, is "…" and its
        last four (in the digits it was written in); an account's name loses each run of 5 or more."""
        self.assertEqual([pay.masked(x) for x in ("CLINIC 4111111111111111", "4111 1111 1111 1111", "4111\u20131111\u20131111\u20131111",
                                                  "4111\u00a01111\u00a01111\u00a01111",
                                                  "\uff10\uff10\uff10\uff11\uff12\uff13\uff14\uff15\uff14\uff14\uff17\uff11")],
                         ["CLINIC …1111", "…1111", "…1111", "…1111", "…\uff14\uff14\uff17\uff11"])
        self.assertEqual([pay.masked(x) for x in ("RX 12345678", "ref 2026-03-02", "Check 1042")], ["RX 12345678", "ref 2026-03-02", "Check 1042"])
        self.assertEqual([pay.masked_account(x) for x in ("Card 4111 - 2222 - 3333 - 5678", "Acct 000,123,454,471", "Sav 1234_5678_9012",
                                                          "Sav 1234\u20135678\u20139012",
                                                          "HSA \uff10\uff10\uff10\uff11\uff12\uff13\uff14\uff15\uff14\uff14\uff17\uff11",
                                                          "HSA \u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")],
                         ["Card …5678", "Acct …4471", "Sav …9012", "Sav …9012", "HSA …\uff14\uff14\uff17\uff11", "HSA …\u0666\u0667\u0668\u0669"])
        self.assertEqual((pay.masked(None), pay.masked_account(None)), ("", ""))
        # (fix round 1, I1) what clean() takes out or folds can't keep a number whole past the mask: zero-width and
        # direction marks, controls, a soft hyphen between digits, runs of spaces and " - " between groups
        probes = ("CLINIC 4111\u200b1111\u200b1111\u200b1111", "4111\u202e1111\u202c1111 1111", "4111\x001111\x001111\x001111",
                  "4111  1111  1111  1111", "Card 4111 - 1111 - 1111 - 1111", "ACH 000\u00ad123\u00ad454\u00ad471")
        self.assertEqual([pay.masked(x) for x in probes], ["CLINIC …1111", "…1111", "…1111", "…1111", "Card …1111", "ACH …4471"])
        self.assertEqual([x for x in probes if re.search(r"\d{9}", pay.clean(pay.masked(x), 500))], [], "nothing left for clean() to join")
        for plain in ("RX 12345678", "  Lakeside\u202e  Clinic ", "ref 2026-03-02"):
            self.assertIs(pay.masked(plain), plain, "nothing masked: the text as given, so its key is as before")

    def test_long_numbers_masked_in_filenames(self):
        """(#1956) In a payments file's name, 9 or more digits joined by underscores or dots are masked too, on the stem
        without its extension so an extension never joins digits."""
        cases = [
            ("statement-000123454471.csv", "statement-…4471.csv"),
            ("statement_0001_2345_4471.csv", "statement_…4471.csv"),
            ("statement.0001.2345.4471.ofx", "statement.…4471.ofx"),
            ("statement.123456789.csv", "statement.…6789.csv"),
            ("0001_2345_4471", "…4471"),
            (".123456789", ".…6789"),
            ("rx-12345678.9", "rx-12345678.9"),
            ("statement-2026-03-02.csv", "statement-2026-03-02.csv"),
        ]
        for given, want in cases:
            with self.subTest(given=given):
                self.assertEqual(pay.masked_filename(given), want)
        self.assertEqual(pay.masked_filename(None), "")
        plain = "statement-2026-03-02.csv"
        self.assertIs(pay.masked_filename(plain), plain, "nothing masked: the text as given")

    def test_dates_and_extensions_in_filenames(self):
        """(#1956) A written date in a payments file's name is kept, beside another number too, and only a real extension
        is left out of what's masked; an account's number still keeps only its last four."""
        whole = ("2026-01-31_2026-02-28.csv", "export-2026-02-28 (2).csv", "labs 2026-01-31 to 2026-02-28.csv", "2026.01.31.csv",
                 "2026.01.31", "01_31_2026_02_28_2026.csv", "statement (3).ofx", "2026-01-31T10-15-30.csv")
        for given in whole:
            with self.subTest(given=given):
                self.assertEqual(pay.masked_filename(given), given)
        cases = [
            ("stmt 0001234567_2026-01-31.csv", "stmt …4567_2026-01-31.csv"),
            ("2026-01-31-4111111111111111.csv", "2026-01-31-…1111.csv"),
            ("4111 1111 1111 1111 2026-01-31.csv", "…1111 2026-01-31.csv"),
            ("card.4111111111111111", "card.…1111"),
            ("1234-5678-9012-3456.qif", "…3456.qif"),
            ("0001234567.csv", "…4567.csv"),
            ("411111112026-01-31.csv", "…0131.csv"),   # (a date run into other digits is no date)
            ("20260131_20260228.csv", "…0228.csv"),   # (dates without separators can't be told from a number)
        ]
        for given, want in cases:
            with self.subTest(given=given):
                self.assertEqual(pay.masked_filename(given), want)
                self.assertEqual(pay.masked_filename(want), want, "masked again: the same")

    def test_kinds_name_each_format_as_its_importer_does(self):   # (finance 6, #1164)
        from server.importers import payments_csv, payments_firefly, payments_ofx, payments_qif
        self.assertEqual(set(pay.KINDS), set(pay.FORMATS))
        for m in reg.importers():
            if getattr(m, "CHOOSES", None):
                self.assertEqual(pay.KINDS[m.CHOOSES]["label"], m.LABEL)
        self.assertEqual(pay.KINDS["firefly"]["lists"], dict(payments_firefly.LISTS))
        self.assertEqual(pay.KINDS["firefly"]["flags"], {"deposits": payments_firefly.DEPOSITS["label"]})
        self.assertEqual(pay.KINDS["ofx"]["lists"], {"whole": payments_ofx.WHOLE[1]})
        self.assertEqual(pay.KINDS["ofx"]["flags"]["codes"], payments_ofx.CODES[1].replace(" ({n})", ""))
        self.assertEqual(pay.KINDS["qif"]["lists"], {"categories": payments_qif.CATEGORIES[1]})
        for k, m in (("csv", payments_csv), ("qif", payments_qif)):
            self.assertLessEqual(set(m.REMEMBERS), set(pay.KINDS[k]["lists"]) | {"words"})
        for k, info in pay.KINDS.items():
            self.assertIn(info["words"], (pay.WORDS_LABEL, None), k)

    def test_group_of_is_shared(self):
        """(finance 7) What a payment was for lives in _payments, so the payments spreadsheet can import _payments: each
        imported first in a fresh process, with no cycle between them."""
        import subprocess
        for first, then in (("_payments", "payments_csv"), ("payments_csv", "_payments")):
            code = (f"import sys; sys.path.insert(0, {ROOT!r}); import server.importers.{first} as a, server.importers.{then} as b; "
                    "p, c = (a, b) if a.__name__.endswith('_payments') else (b, a); "
                    "print(c.group_of is p.group_of and c.GROUPS is p.GROUPS and c.KNOWN is p.KNOWN)")
            run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, env=os.environ)
            self.assertEqual((run.returncode, run.stdout.strip()), (0, "True"), run.stderr[-2000:])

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
        self.assertIn(_claims.currency_said({"EUR"}), out["warnings"], "and what's kept is said to be in it")
        self.assertEqual([w for w in self.chosen(MINE)["warnings"] if "currency" in w], [], "dollars: nothing said")

    def test_names_cleaned_before_they_are_matched(self):
        p = ff_csv(self.tmp, [ff_row(1, category="Medical\u202e"), ff_row(2, category=" Medical\u200b "), ff_row(3, tags="HSA\x00,", category="")])
        first = self.ff.parse({"ff.csv": p})["choices"]["lists"]
        self.assertEqual([[(i["name"], i["n"]) for i in x["items"]] for x in first[:2]], [[("Medical", 2)], [("HSA", 1)]])
        self.assertEqual(len(self.ff.parse({"ff.csv": p}, choose={**MINE, "tags": ["HSA"]})["data"]["outOfPocket"]["payments"]), 3)

    def test_a_long_number_in_a_payee_memo_or_account_keeps_only_its_last_four(self):
        """(#1956) A payee's or memo's run of 9 or more digits, and an account's of 5 or more, keep only their last four;
        the key is Firefly III's ids, the same as with plain text."""
        p = ff_csv(self.tmp, [ff_row(1, destination_name="LAKESIDE CLINIC ACCT 4111111111111111", description="ref 000099990921",
                                     source_name="Checking 000123454471"), ff_row(2)])
        out = self.ff.parse({"ff.csv": p}, choose=MINE)
        plain = self.ff.parse({"ff.csv": ff_csv(self.tmp, [ff_row(1), ff_row(2)], "plain.csv")}, choose=MINE)["data"]["outOfPocket"]["payments"]
        one = next(x for x in out["data"]["outOfPocket"]["payments"] if x["memo"] != "Visit")
        self.assertEqual((one["payee"], one["memo"], one["account"]), ("LAKESIDE CLINIC ACCT …1111", "ref …0921", "Checking …4471"))
        self.assertEqual(sorted(x["key"] for x in out["data"]["outOfPocket"]["payments"]), sorted(x["key"] for x in plain), "ids unchanged")
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in ("4111111111111111", "000099990921", "000123454471") if x in said], [])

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


SGML_HEAD = "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\nCHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n"
XML_HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n<?OFX OFXHEADER="200" VERSION="211" SECURITY="NONE" OLDFILEUID="NONE" NEWFILEUID="NONE"?>\n'
STMT = ("<STMTTRNRS><STMTRS><CURDEF>{cur}<BANKACCTFROM><BANKID>{bank}<ACCTID>{acct}<ACCTTYPE>CHECKING</BANKACCTFROM>"
        "<BANKTRANLIST>{rows}</BANKTRANLIST><LEDGERBAL><BALAMT>2450.17<DTASOF>20261130</LEDGERBAL></STMTRS></STMTTRNRS>")
ONE = "<OFX><BANKMSGSRSV1>" + STMT.replace("{cur}", "USD").replace("{bank}", "999999999").replace("{acct}", "000123454471") + "</BANKMSGSRSV1></OFX>"
ROW = "<STMTTRN><TRNTYPE>POS<DTPOSTED>{d}<TRNAMT>{a}<FITID>{f}<NAME>{n}<MEMO>{m}</STMTTRN>"
# ONE as OFX 2 writes it, every leaf closed
XML_ONE = ("<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD</CURDEF><BANKACCTFROM><BANKID>999999999</BANKID>"
           "<ACCTID>000123454471</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE></BANKACCTFROM><BANKTRANLIST>{rows}</BANKTRANLIST>"
           "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>")
OFXF = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-ofx")
SGML102, XML211 = os.path.join(OFXF, "sgml-102", "statement.ofx"), os.path.join(OFXF, "xml-211", "statement.ofx")
QFX, NOFITID = os.path.join(OFXF, "qfx", "statement.qfx"), os.path.join(OFXF, "no-fitid", "statement.ofx")


def ofx_rows(raw, how="sgml", room=10):
    return [r for s in _ofx.statements("s.ofx", raw, how, room) for r in s["rows"]]


class OfxReading(unittest.TestCase):
    """(finance 4) _ofx: OFX 1 (SGML) and 2 (XML) read into the statement fields alone, every limit held first."""

    def test_kind(self):
        k = _ofx.kind
        self.assertEqual([k("a.ofx", (SGML_HEAD + "<OFX>").encode()), k("a.ofx", (XML_HEAD + "<OFX/>").encode()),
                          k("a.qfx", b"\n\n<OFX><SIGNONMSGSRSV1>"), k("a.txt", b"<OFX>"), k("a.xml", b'<?OFX OFXHEADER="200"?><OFX/>'),
                          k("a.OFX", b" " * 5000 + b"<OFX>"), k("a.txt", b" " * 5000 + b"<OFX>"), k("a.csv", b"Date,Payee,Amount\n"),
                          k("a.ofx", (XML_HEAD + "<OFX/>").encode("utf-16")), k("a.ofx", b"\xef\xbb\xbf" + SGML_HEAD.encode() + b"<OFX>")],
                         ["sgml", "xml", "sgml", "sgml", "xml", "sgml", None, None, "xml", "sgml"])

    def test_sgml_reads_a_statements_fields(self):
        rows = (ROW.format(d="20261002120000[-5:EST]", a="-40.00", f="A1", n="LAKESIDE CLINIC (FICTIONAL)", m="Copay")
                + "<STMTTRN><TRNTYPE>CHECK<DTPOSTED>20261005<TRNAMT>-95.00<FITID>A2<CHECKNUM>1042<PAYEE><NAME>NORTHFIELD DENTAL (FICTIONAL)"
                  "<ADDR1>1 Main St (fictional)</PAYEE><SIC>8021<CURRENCY><CURRATE>1.0<CURSYM>CAD</CURRENCY></STMTTRN>")
        raw = (SGML_HEAD + ONE.format(rows=rows)).encode("cp1252")
        self.assertEqual(_ofx.statements("s.ofx", raw, "sgml", 10), [
            {"bank": "999999999", "acct": "000123454471", "type": "CHECKING", "cur": "USD", "rows": [
                {"TRNTYPE": "POS", "DTPOSTED": "20261002120000[-5:EST]", "TRNAMT": "-40.00", "FITID": "A1", "NAME": "LAKESIDE CLINIC (FICTIONAL)", "MEMO": "Copay"},
                {"TRNTYPE": "CHECK", "DTPOSTED": "20261005", "TRNAMT": "-95.00", "FITID": "A2", "CHECKNUM": "1042", "PAYEE": "NORTHFIELD DENTAL (FICTIONAL)",
                 "SIC": "8021", "CURSYM": "CAD"}]}], "no balance and no address")

    def test_the_same_rows_in_sgml_and_xml(self):
        with open(SGML102, "rb") as f:
            sgml = _ofx.statements("statement.ofx", f.read(), "sgml", 100)
        with open(XML211, "rb") as f:
            xml = _ofx.statements("statement.ofx", f.read(), "xml", 100)
        rows = lambda found: {r["FITID"]: (r.get("TRNTYPE"), r.get("TRNAMT"), r.get("NAME"), r.get("MEMO")) for s in found for r in s["rows"]}  # noqa: E731
        a, b = rows(sgml), rows(xml)
        for fitid in ("202610020001", "202610250001"):
            self.assertEqual(a[fitid], b[fitid], fitid)
        account = lambda s: (s["bank"], s["acct"], s["type"], s["cur"])  # noqa: E731
        self.assertEqual(account(sgml[0]), account(xml[0]))

    def test_sgml_tolerates_what_sgml_allows(self):
        rows = ("<STMTTRN><TRNTYPE>POS<DTPOSTED>20261002<TRNAMT>-1.00<FITID>B1<NAME>ONE"
                "<stmttrn><TRNTYPE>POS<DTPOSTED>20261003<TRNAMT>-2.00<FITID>B2<NAME>TWO</FOO></stmttrn>"
                "</STMTRS><!-- a note > here --><!ENTITY e \"boom\">")
        self.assertEqual([(r["FITID"], r["NAME"]) for r in ofx_rows((SGML_HEAD + ONE.format(rows=rows)).encode())],
                         [("B1", "ONE"), ("B2", "TWO")])

    def test_depth(self):
        self.assertEqual(_ofx.read_sgml("s.ofx", SGML_HEAD + "<OFX>" + "<BANKMSGSRSV1><STMTTRNRS>" * 40, 10).deepest, 3,
                         "an aggregate opened again closes the open one: 81 opens stay 3 deep")
        self.assertEqual(_ofx.statements("s.ofx", (XML_HEAD + "<OFX>" + "<A>" * 63 + "</A>" * 63 + "</OFX>").encode(), "xml", 10), [])
        with self.assertRaises(ValueError) as e:
            _ofx.statements("s.ofx", (XML_HEAD + "<OFX>" + "<A>" * 64 + "</A>" * 64 + "</OFX>").encode(), "xml", 10)
        self.assertEqual(str(e.exception), "s.ofx nests its parts more than 64 deep, far more than a bank or card statement does, so it was not read.")

    def test_a_leaf_is_capped(self):
        big = "X" * 4 * 1024 ** 2
        sgml = (SGML_HEAD + ONE.format(rows=ROW.format(d="20261002", a="-1.00", f="L1", n=big, m="m"))).encode()
        xml = (XML_HEAD + XML_ONE.format(rows=f"<STMTTRN><FITID>L1</FITID><NAME>{big}</NAME></STMTTRN>")).encode()
        self.assertEqual([ofx_rows(sgml)[0]["NAME"], ofx_rows(xml, "xml")[0]["NAME"]], ["X" * 4096] * 2)

    def test_entities(self):
        self.assertEqual([_ofx.unescape(s) for s in ("A &amp; B", "&lt;&gt;&quot;&apos;", "&#233;&#xE9;", "&nbsp;&e;&amp", "x&#0;&#xD800;&#1114112;y", "&amp;lt;")],
                         ["A & B", "<>\"'", "éé", "&nbsp;&e;&amp", "xy", "&lt;"])
        raw = (SGML_HEAD + '<!ENTITY e "boom">' + ONE.format(rows=ROW.format(d="20261002", a="-1.00", f="E1", n="&e;", m=""))).encode()
        self.assertEqual(ofx_rows(raw)[0]["NAME"], "&e;", "no entity but OFX's five and numeric references")

    def test_xml_declarations_and_entities_refused(self):
        decl = XML_HEAD.split("\n", 1)[0] + "\n"
        with open(os.path.join(ROOT, "tests", "fixtures", "ccda", "billion-laughs.xml"), encoding="utf-8") as f:
            laughs = f.read()
        doctype = laughs[laughs.index("<!DOCTYPE"):laughs.index("]>") + 2]
        utf16 = decl.replace("UTF-8", "UTF-16") + '<!DOCTYPE OFX [<!ENTITY a "b">]><OFX>&a;</OFX>'
        for raw in ((decl + '<!DOCTYPE OFX [<!ENTITY a "b">]><OFX>&a;</OFX>').encode(),
                    (decl + '<!DOCTYPE OFX SYSTEM "file:///etc/passwd"><OFX/>').encode(),
                    utf16.encode("utf-16"),
                    (decl + doctype.replace("ClinicalDocument", "OFX") + "<OFX><NAME>&lol9;</NAME></OFX>").encode()):
            with self.subTest(raw=raw[:60]), self.assertRaises(ValueError) as e:
                _ofx.statements("s.ofx", raw, "xml", 10)
            self.assertEqual(str(e.exception), _ofx.DECLARED.format(rel="s.ofx"))
            self.assertEqual(str(e.exception), "s.ofx contains a DOCTYPE or ENTITY declaration. Bank and card statements never need one, "
                                               "and it can be used to attack the server, so the file was not read.")
        for body, said in (("<OFX><NAME>&e;</NAME></OFX>", "s.ofx isn't well-formed XML (undefined entity"),
                           ("<OFX><STMTRS>", "s.ofx isn't well-formed XML (")):
            with self.assertRaises(ValueError) as e:
                _ofx.statements("s.ofx", (XML_HEAD + body).encode(), "xml", 10)
            self.assertTrue(str(e.exception).startswith(said), e.exception)
            self.assertTrue(str(e.exception).endswith(". It may be cut short or damaged; try downloading it again."), e.exception)

    def test_an_encoding_that_cant_be_read_is_refused_in_words(self):
        """(review M2) An OFX 2 file naming an encoding expat can't read (unknown, not a text encoding, multi-byte, a
        codec that fails) is refused in Q3's words, never a LookupError that crashed the child or a library's own."""
        said = "s.ofx isn't well-formed XML (the encoding it names can't be read). It may be cut short or damaged; try downloading it again."
        for enc in ("x-nonexistent", "mbcs", "rot13", "UTF-7", "shift_jis", "utf-32", "idna", "punycode"):
            raw = f'<?xml version="1.0" encoding="{enc}"?>\n<OFX><NAME>x\x80</NAME></OFX>'.encode("latin-1")
            with self.subTest(enc=enc):
                with self.assertRaises(ValueError) as e:
                    _ofx.statements("s.ofx", raw, "xml", 10)
                self.assertEqual(str(e.exception), said)
                with self.assertRaises(ValueError) as e:
                    _ofx.read_xml("s.ofx", raw, 10)
                self.assertEqual(str(e.exception), said)

    def test_whitespace_before_the_xml_declaration_is_read(self):
        """(review M3) An OFX 2 download that starts with a blank line, or a byte-order mark and one, before <?xml is
        read as without it, not refused as not well-formed; both of expat's passes see the same bytes, so a DOCTYPE
        after it is still refused."""
        body = (XML_HEAD + XML_ONE.format(rows="<STMTTRN><TRNTYPE>POS</TRNTYPE><DTPOSTED>20261002</DTPOSTED><TRNAMT>-1.00"
                                                "</TRNAMT><FITID>W1</FITID><NAME>LAKESIDE CLINIC</NAME></STMTTRN>")).encode()
        want = ofx_rows(body, "xml")
        self.assertEqual(len(want), 1)
        for lead in (b"\n", b"\r\n", b" \t\r\n\n", b"\xef\xbb\xbf\r\n"):
            with self.subTest(lead=lead):
                self.assertEqual(_ofx.kind("s.ofx", lead + body), "xml")
                self.assertEqual(ofx_rows(lead + body, "xml"), want)
                with self.assertRaises(ValueError) as e:
                    _ofx.statements("s.ofx", lead + XML_HEAD.split("\n", 1)[0].encode() + b'<!DOCTYPE OFX [<!ENTITY a "b">]><OFX>&a;</OFX>', "xml", 10)
                self.assertEqual(str(e.exception), _ofx.DECLARED.format(rel="s.ofx"))

    def test_caps(self):
        many = "s.ofx holds more than 3,000,000 tags, far more than a bank or card statement does, so it was not read."
        for raw, how in (((SGML_HEAD + "<A>" * 3_000_001).encode(), "sgml"), ((XML_HEAD + "<A>" * 3_000_001).encode(), "xml")):
            with self.assertRaises(ValueError) as e:
                _ofx.statements("s.ofx", raw, how, 10)
            self.assertEqual(str(e.exception), many)
        with self.assertRaises(ValueError) as e:
            _ofx.statements("s.ofx", b"<OFX>" + b" " * _ofx.MAX_BYTES, "sgml", 10)
        self.assertEqual(str(e.exception), "s.ofx is larger than 25 MB, too large for a bank or card statement, so it was not read.")
        two = (SGML_HEAD + ONE.format(rows=ROW.format(d="20261002", a="-1.00", f="T1", n="A", m="") + ROW.format(d="20261002", a="-2.00", f="T2", n="B", m=""))).encode()
        with self.assertRaises(_ofx.TooMany):
            _ofx.statements("s.ofx", two, "sgml", 1)
        self.assertEqual(len(ofx_rows(two, room=2)), 2)

    def test_attributes_capped_before_xml_is_parsed(self):
        """(review M1) An OFX 2 file is refused, before either parser reads it, past MAX_ATTRIBUTES "=" (every
        attribute has one, however it's spaced): one element with 3 M attributes took 9 s and 1 GB. In OFX 1 an "="
        is text, never counted."""
        many = "s.ofx holds more than 100,000 attributes, far more than a bank or card statement does, so it was not read."
        n = _ofx.MAX_ATTRIBUTES - XML_HEAD.count("=")
        one = XML_HEAD + "<OFX " + " ".join(f'a{i} = "x"' for i in range(n + 1)) + "/>"
        spread = XML_HEAD + "<OFX>" + "<A B=''/>" * (n + 1) + "</OFX>"
        with mock.patch.object(_ofx.common, "refuse_xml_decls", side_effect=AssertionError("read")), \
                mock.patch.object(_ofx, "read_xml", side_effect=AssertionError("read")):   # weakened: a tripwire, not a stand-in: it fails the test if either parser reads the file the cap must refuse first
            for raw in (one, spread):
                with self.subTest(raw=raw[len(XML_HEAD):][:20]), self.assertRaises(ValueError) as e:
                    _ofx.statements("s.ofx", raw.encode(), "xml", 10)
                self.assertEqual(str(e.exception), many)
            with self.assertRaises(ValueError):
                _ofx.statements("s.ofx", spread.encode("utf-16"), "xml", 10)
        self.assertEqual(_ofx.statements("s.ofx", (XML_HEAD + "<OFX>" + "<A B=''/>" * n + "</OFX>").encode(), "xml", 10), [])
        memo = ROW.format(d="20261002", a="-1.00", f="Q1", n="LAKESIDE CLINIC", m="=" * (n + 1))
        self.assertEqual(len(ofx_rows((SGML_HEAD + ONE.format(rows=memo)).encode())), 1)

    def test_rows_only_in_a_statements_list(self):
        row = ROW.format(d="20261002", a="-1.00", f="R1", n="LAKESIDE CLINIC", m="")
        for raw in ((SGML_HEAD + "<OFX><INVSTMTMSGSRSV1><INVSTMTTRNRS><INVSTMTRS><INVTRANLIST><INVBANKTRAN>" + row
                     + "</INVBANKTRAN></INVTRANLIST></INVSTMTRS></INVSTMTTRNRS></INVSTMTMSGSRSV1></OFX>"),
                    SGML_HEAD + "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD" + row + "</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>",
                    SGML_HEAD + ONE.format(rows="")):
            with self.subTest(raw=raw[len(SGML_HEAD):][:60]):
                self.assertEqual(_ofx.statements("s.ofx", raw.encode(), "sgml", 10), [])

    def test_encodings(self):
        body = ONE.format(rows=ROW.format(d="20261002", a="-1.00", f="C1", n="CAFÉ", m="Lunch"))
        utf8 = SGML_HEAD.replace("ENCODING:USASCII", "ENCODING:UTF-8").replace("CHARSET:1252", "CHARSET:NONE")
        for raw in ((SGML_HEAD + body).encode("cp1252"), (utf8 + body).encode("utf-8"), body.encode("latin-1"),
                    b"\xef\xbb\xbf" + (SGML_HEAD + body).encode("utf-8"), (SGML_HEAD + body).encode("utf-16")):
            with self.subTest(raw=raw[:40]):
                self.assertEqual(ofx_rows(raw)[0]["NAME"], "CAFÉ")
        lf = (SGML_HEAD + body.replace("<", "\n<")).encode("cp1252")
        self.assertEqual(ofx_rows(lf.replace(b"\n", b"\r\n")), ofx_rows(lf), "CRLF reads as LF")
        self.assertEqual(ofx_rows(lf)[0]["NAME"], "CAFÉ")

    def test_large_files_in_bounded_time_and_memory(self):
        import bounded
        for how, raw in (("xml", (XML_HEAD + "<OFX>" + '<A B=""/>' * 90_000 + "<ABCDEF/>" * 2_610_000 + "</OFX>").encode()),   # as many attributes as MAX_ATTRIBUTES lets through, the same 2.7 M elements and 24 MB (review M1)
                         ("sgml", (SGML_HEAD + "<OFX>" + "<NAME>x" * 2_900_000).encode()),
                         ("sgml", (SGML_HEAD + "<OFX><NAME>" + "x" * 20 * 1024 ** 2).encode())):
            with self.subTest(how=how, size=len(raw)):
                r = bounded.run(_ofx.statements, "big.ofx", raw, how, 50_000, cpu_seconds=60, seconds=180, memory_mb=300)
                self.assertTrue(r.ok, r.why)
                self.assertEqual(r.value, [])


KEY = "5a" * 32   # a profile's key, the shape jobs._account_key gives
FIXI = os.path.join(ROOT, "tests", "fixtures", "importers")
QIFF = os.path.join(FIXI, "payments-qif")
QK = os.path.join(QIFF, "quicken-categories", "export.qif")
QB = os.path.join(QIFF, "bank-no-categories", "checking.qif")
QC = os.path.join(QIFF, "card-dates-either-way", "card.qif")
QE = os.path.join(QIFF, "european-decimal-comma", "giro.qif")


def qif_file(tmp, text, name="s.qif", encoding="utf-8"):
    p = os.path.join(tmp, name)
    with open(p, "w", encoding=encoding, newline="") as f:
        f.write(text)
    return p


def qrec(d, t, p, extra=""):
    """One record of a QIF bank file: its date, amount and payee, then any other lines (each ending "\\n")."""
    return f"D{d}\nT{t}\nP{p}\n{extra}^\n"


READER = ("A line before any header\n"
          "!Type:Cat\nNMedical\nE\n^\n"
          "!Option:AutoSwitch\n!Account\nNEveryday Checking\nTBank\n^\nNRewards Visa\nTCCard\n^\n!Clear:AutoSwitch\n"
          "!Account\nNEveryday Checking\nTBank\n^\n"
          "!type: bank \nD1/ 2'26\nT-1.00\nU-9.00\nPFirst\nP Second \nLMedical\nA1 Road (fictional)\nC*\nF\n^\n"
          "!Account\nNRewards Visa\nTCCard\n^\n"
          "!TYPE:CCard\nD1/ 3'26\nU-2.00\nPThird\nLGroceries\nEignored\nSMedical\nEPart one\n$-1.50\nSGroceries\n$-0.50\n%25\n^\n"
          "!Account\nNBrokerage\nTInvst\n^\n!Type:Invst\nD1/ 4'26\nNBuy\nT5.00\n^\n"
          "!Account\nNCar Loan\nTOth L\n^\n!Type:Oth L\nD1/ 5'26\nT-3.00\nPFourth\n")   # the last record has no ^


class Ofx(unittest.TestCase):
    """(finance 4) payments_ofx: an OFX or QFX download's accounts, payee words and merchant codes chosen from."""

    def setUp(self):
        from server.importers import payments_ofx as po
        self.po, self.tmp = po, tempfile.mkdtemp(prefix="sanguity-ofx-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.CHK, self.CARD = po.lookup(KEY, "999999999", "000123454471"), po.lookup(KEY, "", "XXXXXXXXXXXX0921")
        self.MINE = {"whole": [self.CARD], "words": ["clinic", "dental", "pharmacy"]}

    def ofx_file(self, rows, name="s.ofx", body=None, head=SGML_HEAD, encoding="cp1252"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding=encoding, newline="") as f:
            f.write(head + (body if body is not None else ONE.format(rows="".join(rows))))
        return p

    def test_each_fixture_is_picked_above_the_others(self):
        for path in (SGML102, XML211, QFX, NOFITID):
            files = {os.path.basename(path): path}
            self.assertEqual(reg.match(files)["importer"].NAME, "payments-ofx", path)
            self.assertEqual([self.po.detect(files), reg.get("payments-csv").detect(files), reg.get("ccda").detect(files)], [0.98, 0.0, 0.0])
        plain = os.path.join(ROOT, "tests", "fixtures", "importers", "payments-csv", "budget-app")
        self.assertEqual(reg.match(reg.files_in(plain))["importer"].NAME, "payments-csv")
        self.assertEqual(self.po.detect({"firefly-export.csv": FF62}), 0.0)

    def test_a_first_read_offers_accounts_codes_and_words(self):
        out = self.po.parse({"statement.ofx": SGML102}, account_key=KEY)
        self.assertEqual((out["data"]["outOfPocket"]["payments"], out.get("choice"), out["warnings"]), ([], None, []))
        ch = out["choices"]
        self.assertEqual((ch["total"], ch["from"], ch["to"], ch["flags"]), (15, "2026-10-01", "2026-11-30", []))
        self.assertEqual(ch["lists"], [{"key": "whole", "label": "Accounts where every payment is care", "more": 0, "items": [
            {"name": self.CHK, "n": 6, "label": "Checking …4471"}, {"name": self.CARD, "n": 2, "label": "Card …0921"}]}])
        self.assertEqual(ch["words"], {"label": "Payees with these words", "of": 11, "suggested": [
            {"word": "clinic", "n": 2}, {"word": "dental", "n": 2}, {"word": "pharmacy", "n": 1}]})
        q = self.po.parse({"statement.qfx": QFX}, account_key=KEY)["choices"]
        self.assertEqual((q["total"], q["flags"], [(i["label"], i["n"]) for i in q["lists"][0]["items"]], q["words"]["suggested"], q["words"]["of"]),
                         (7, [{"key": "codes", "label": "Merchants whose code says health care (2)", "on": True}], [("Card …5678", 5)],
                          [{"word": "clinic", "n": 1}, {"word": "lab", "n": 1}], 7))
        self.assertEqual([self.po.parse({"statement.ofx": SGML102}, account_key=k)["choices"]["lists"] for k in (None, "not a key")], [[], []],
                         "no key: no accounts offered")

    def test_refusals_and_warnings(self):
        rows = [ROW.format(d=d, a=a, f=f"R{i}", n=n, m="") for i, (d, a, n) in enumerate((
            ("20260230", "-1.00", "A"), ("2026", "-1.00", "B"), ("20261002", "1e5", "C"), ("20261002", "1,234.56", "D"),
            ("20261002", "-0.004", "E"), ("20261002", "", "F"), ("20261002", "-1000000000000.01", "G"),
            ("20261002", "-40.00", "LAKESIDE CLINIC")), 1)]
        out = self.po.parse({"s.ofx": self.ofx_file(rows), "notes.csv": FF62}, account_key=KEY)
        ch = out["choices"]
        self.assertEqual((ch["total"], ch["lists"][0]["items"][0]["n"], ch["words"]["of"]), (8, 1, 1))
        self.assertEqual(out["warnings"][:5], [
            "Not read: notes.csv isn't an OFX or QFX file.",
            "Skipped 1 row with a date that couldn't be read: s.ofx transaction 2.",
            "Skipped 2 rows with an amount that couldn't be read: s.ofx transaction 3, s.ofx transaction 4.",
            "Skipped 2 rows with no amount: s.ofx transaction 5, s.ofx transaction 6.",
            "Skipped 1 row with an amount too large to be one (at most $1,000,000,000,000): s.ofx transaction 7."])
        said = " ".join(out["warnings"])
        self.assertIn("1 date in the upload doesn't exist on the calendar (like 2026-02-30)", said)
        self.assertNotIn("LAKESIDE", said)
        a = self.ofx_file([ROW.format(d="20261002", a="-1.00", f=f"A{i}", n="X", m="") for i in range(3)], "a.ofx")
        b = self.ofx_file([ROW.format(d="20261002", a="-1.00", f=f"B{i}", n="X", m="") for i in range(3)], "b.ofx")
        with mock.patch.object(pay, "MAX_ROWS", 5), self.assertRaises(ValueError) as e:   # weakened: cap shrunk to test it
            self.po.parse({"a.ofx": a, "b.ofx": b})
        self.assertEqual(str(e.exception), "b.ofx has more than 5 transactions. Download a shorter span of dates and upload that.")
        with mock.patch.object(pay, "MAX_ROWS", 6):   # weakened: cap shrunk to test it
            self.assertEqual(self.po.parse({"a.ofx": a, "b.ofx": b})["choices"]["total"], 6)
        with self.assertRaises(ValueError) as e:
            self.po.parse({"notes.csv": FF62})
        self.assertEqual(str(e.exception), "The upload has no OFX or QFX file (.ofx, .qfx or .qbo) to read.")

    NOT_KEPT_OFX = ("MAPLE COURT", "HARBOR MARKET", "EXAMPLE EMPLOYER", "TRANSFER TO HSA", "FSA DEPOSIT", "MONTHLY SERVICE FEE",
                    "INTEREST PAID", "CARD FEE", "CAFÉ", "October rent", "Payroll", "Groceries", "Lunch", "Election top-up",
                    "HSA contribution", "Example Bank", "000123454471", "00012345", "999999999", "XXXXXXXXXXXX", "202610010001",
                    "2450.17", "1450.0", "2300.0")

    def key_of(self, fitid, bank="999999999", acct="000123454471", account_key=KEY):
        """A payment's source key: its account's lookup (keyed by the profile's key) and its FITID, hashed."""
        return hkey("payments-ofx", self.po.lookup(account_key, bank, acct), fitid)

    def test_only_the_chosen_rows(self):
        out = self.po.parse({"statement.ofx": SGML102}, choose=self.MINE, account_key=KEY)
        k = self.key_of
        chk, card, cc = "Checking …4471", "Card …0921", ("", "XXXXXXXXXXXX0921")
        self.assertEqual(out["data"]["outOfPocket"]["payments"], [
            {"d": "2026-10-02", "payee": "LAKESIDE CLINIC (FICTIONAL)", "group": "Medical bills", "amount": 40.0, "account": chk, "memo": "Copay", "est": False, "key": k("202610020001")},
            {"d": "2026-10-03", "payee": "SUNRISE OPTICAL (FICTIONAL)", "group": "Vision", "amount": 18.4, "account": card, "memo": "Contact lenses", "est": False, "key": k("CC20261003A", *cc)},
            {"d": "2026-10-05", "payee": "NORTHFIELD DENTAL (FICTIONAL)", "group": "Dental", "amount": 95.0, "account": chk, "memo": "Check 1042", "est": False, "key": k("202610050002")},
            {"d": "2026-10-20", "payee": "LAKESIDE CLINIC (FICTIONAL)", "group": "Medical bills", "amount": -15.0, "account": chk, "memo": "Refund of overpayment", "est": False, "key": k("202610200001")},
            {"d": "2026-10-25", "payee": "CORNER PHARMACY & GIFTS (FICTIONAL)", "group": "Pharmacy", "amount": 12.5, "account": chk, "memo": "Prescription", "est": False, "key": k("202610250001")},
            {"d": "2026-11-12", "payee": "NORTHFIELD DENTAL (FICTIONAL)", "group": "Dental", "amount": 30.0, "account": card, "memo": "X-ray", "est": False, "key": k("CC20261112A", *cc)}])
        self.assertEqual(out["choice"], {"applied": {**self.MINE, "labels": [f"{self.CARD} Card …0921"]}, "read": 15, "kept": 6,
                                         "left_out": [{"n": 1, "what": "transfers"}, {"n": 3, "what": "fees and interest"}]})
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in self.NOT_KEPT_OFX if x in said], [])
        there = reg.in_child("server.importers:read", None, {"statement.ofx": SGML102}, False, None, None, {"ofx": self.MINE}, [], None, KEY)
        self.assertEqual((there["data"], there["choice"]), (out["data"], out["choice"]))

    def test_charges_written_as_plus_amounts_are_asked_about(self):
        """A card's file with its charges as plus amounts reads as refunds: the review says to look. One refund says nothing."""
        def said(*amounts):
            rows = [ROW.format(d="20261002", a=a, f=f"P{i}", n="LAKESIDE CLINIC", m="") for i, a in enumerate(amounts)]
            out = self.po.parse({"s.ofx": self.ofx_file(rows)}, choose={"words": ["clinic"]})
            return [(type(w), str(w)) for w in out["warnings"]]
        self.assertEqual((said("40.00"), said("-40.00", "-25.00", "40.00"), said("-40.00", "40.00")), ([], [], []))
        self.assertEqual(said("40.00", "25.00"), [(Check, "2 of the 2 payments chosen are money in by this file's signs, so they're counted as refunds. Some cards "
                         "write what you paid that way: if these are payments, cancel this file and use the card's CSV download, whose review can turn the signs.")])

    def test_whole_accounts_codes_and_refunds(self):
        def amounts(choose, path=QFX):
            return [(p["d"], p["amount"]) for p in self.po.parse({os.path.basename(path): path}, choose=choose, account_key=KEY)["data"]["outOfPocket"]["payments"]]
        self.assertEqual(amounts({"codes": True, "words": ["clinic", "lab"]}), [("2026-11-04", 27.8), ("2026-11-06", 150.0), ("2026-11-18", 12.0)])
        self.assertEqual(amounts({"codes": False, "words": ["clinic", "lab"]}), [("2026-11-18", 12.0)])
        self.assertEqual(amounts({"words": []}), [("2026-11-04", 27.8), ("2026-11-06", 150.0)], "codes are on unless switched off")
        self.assertEqual(amounts({"codes": True, "words": ["drug"]}), [("2026-11-04", 27.8), ("2026-11-06", 150.0), ("2026-11-10", -27.8)],
                         "money in with a word is a refund; with a code alone it isn't")
        self.assertEqual(amounts({"whole": [self.po.lookup(KEY, "", "4111222233335678")], "words": ["thank"]}),
                         [("2026-11-04", 27.8), ("2026-11-06", 150.0), ("2026-11-07", 45.1), ("2026-11-12", 9.99), ("2026-11-18", 12.0)],
                         "a whole account: every payment, no money in")
        payees = lambda choose: [p["payee"] for p in self.po.parse({"statement.ofx": SGML102}, choose=choose, account_key=KEY)["data"]["outOfPocket"]["payments"]]  # noqa: E731
        self.assertNotIn("FSA DEPOSIT (FICTIONAL)", payees({"whole": [self.CARD], "words": ["fsa", "deposit"]}))
        self.assertNotIn("TRANSFER TO HSA (FICTIONAL)", payees({"whole": [self.CHK]}))

    def test_amounts_read_exactly(self):
        rows = [ROW.format(d="20261002", a=a, f=f"X{i}", n="LAKESIDE CLINIC", m="") for i, a in enumerate(("-2.675", "-0,10", "-.5", "-19.999999999999", "+3.005"))]
        got = self.po.parse({"s.ofx": self.ofx_file(rows)}, choose={"words": ["clinic"]})["data"]["outOfPocket"]["payments"]
        self.assertEqual(sorted(p["amount"] for p in got), [-3.01, 0.1, 0.5, 2.68, 20.0], "half up in Decimal, away from zero, a decimal comma read")

    def test_keys_stable_across_downloads_and_kinds(self):
        keys = lambda path, choose=None, k=KEY: {p["key"] for p in self.po.parse({"statement.ofx": path}, choose=choose or self.MINE, account_key=k)["data"]["outOfPocket"]["payments"]}  # noqa: E731
        a, b = keys(SGML102), keys(XML211)
        self.assertEqual((len(a & b), len(b - a)), (3, 1), "OFX 1 and 2 downloads of one account: the same keys")
        self.assertTrue(all(re.fullmatch(r"payments-ofx:h:[0-9a-f]{16}", x) for x in a | b), a | b)
        self.assertEqual(keys(SGML102, k="a5" * 32) & a, set(), "another profile's keys are its own")
        self.assertNotIn(hkey("payments-ofx", "999999999", "000123454471", "202610020001"), a, "no key hashes the account number unkeyed")
        k = pay.Keys("payments-ofx")
        K, K3 = k("2026-10-02", "Lakeside Clinic (fictional)", "20.00", "Savings …0002", "Copay"), k("2026-10-09", "Harbor Market (fictional)", "7.50", "Savings …0002", "Snacks")
        got = self.po.parse({"statement.ofx": NOFITID}, choose={"whole": [self.po.lookup(KEY, "888888888", "77770002")]}, account_key=KEY)
        self.assertEqual([p["key"] for p in got["data"]["outOfPocket"]["payments"]], [K, K + ":2", K3])
        both = self.po.parse({"a.ofx": SGML102, "b.ofx": SGML102}, choose=self.MINE, account_key=KEY)
        self.assertEqual((both["choice"]["kept"], both["choice"]["read"], both["choice"]["left_out"][-1]), (6, 30, {"n": 11, "what": "listed twice in the upload"}))
        self.assertEqual({p["account"] for p in both["data"]["outOfPocket"]["payments"]}, {"Checking …4471", "Card …0921"})

    def test_currency(self):
        usd = STMT.format(cur="USD", bank="999999999", acct="000123454471", rows="".join((
            "<STMTTRN><TRNTYPE>POS<DTPOSTED>20261002<TRNAMT>-40.00<FITID>C1<NAME>LAKESIDE CLINIC<CURRENCY><CURRATE>1.1<CURSYM>EUR</CURRENCY></STMTTRN>",
            "<STMTTRN><TRNTYPE>POS<DTPOSTED>20261003<TRNAMT>-41.00<FITID>C2<NAME>LAKESIDE CLINIC<ORIGCURRENCY><CURRATE>1.1<CURSYM>EUR</ORIGCURRENCY></STMTTRN>",
            "<STMTTRN><TRNTYPE>POS<DTPOSTED>20261004<TRNAMT>-42.00<FITID>C3<NAME>LAKESIDE CLINIC<CURRENCY><CURSYM>USD</CURRENCY></STMTTRN>")))
        cad = STMT.format(cur="CAD", bank="999999999", acct="000555550001", rows=ROW.format(d="20261005", a="-43.00", f="C4", n="LAKESIDE CLINIC", m=""))
        out = self.po.parse({"s.ofx": self.ofx_file([], body="<OFX><BANKMSGSRSV1>" + usd + cad + "</BANKMSGSRSV1></OFX>")}, choose={"words": ["clinic"]})
        self.assertEqual(([p["amount"] for p in out["data"]["outOfPocket"]["payments"]], out["choice"]["left_out"]),
                         ([41.0, 42.0], [{"n": 2, "what": "in another currency"}]))
        self.assertEqual([w for w in out["warnings"] if "currency" in w], [], "dollars: nothing said")
        out = self.po.parse({"s.ofx": self.ofx_file([], body="<OFX><BANKMSGSRSV1>" + cad + "</BANKMSGSRSV1></OFX>")}, choose={"words": ["clinic"]})
        self.assertIn(_claims.currency_said({"CAD"}), out["warnings"])
        tie = (STMT.format(cur="USD", bank="1", acct="A", rows=ROW.format(d="20261002", a="-1.00", f="T1", n="LAKESIDE CLINIC", m=""))
               + STMT.format(cur="CAD", bank="1", acct="B", rows=ROW.format(d="20261002", a="-2.00", f="T2", n="LAKESIDE CLINIC", m="")))
        out = self.po.parse({"t.ofx": self.ofx_file([], "t.ofx", body="<OFX><BANKMSGSRSV1>" + tie + "</BANKMSGSRSV1></OFX>")}, choose={"words": ["clinic"]})
        self.assertEqual([p["amount"] for p in out["data"]["outOfPocket"]["payments"]], [2.0], "a tie goes to the code that sorts first")

    def test_labels(self):
        self.assertEqual([self.po._label({"type": t, "acct": a}) for t, a in (
            ("CHECKING", "000123454471"), ("CARD", "XXXXXXXXXXXX0921"), ("SAVINGS", "77770002"), ("CHECKING", "1234567"), ("MONEYMRKT", "12-34-56-78"),
            ("CD", "CD000099"), ("CREDITLINE", "LINE00000042"), ("ODD", "99990000"), ("checking", " 0001 2345 6789 "))],
            ["Checking …4471", "Card …0921", "Savings …0002", "Checking", "Money market …5678", "CD …0099", "Credit line …0042", "Other …0000", "Checking …6789"])
        two = (STMT.format(cur="USD", bank="999999999", acct="000123454471", rows=ROW.format(d="20261002", a="-1.00", f="L1", n="A", m=""))
               + STMT.format(cur="USD", bank="111111111", acct="999900004471", rows=ROW.format(d="20261002", a="-2.00", f="L2", n="B", m="")))
        out = self.po.parse({"s.ofx": self.ofx_file([], body="<OFX><BANKMSGSRSV1>" + two + "</BANKMSGSRSV1></OFX>")}, account_key=KEY)
        self.assertEqual(sorted(i["label"] for i in out["choices"]["lists"][0]["items"]), ["Checking …4471", "Checking …4471 (2)"])

    def test_lookups(self):
        mine = self.po.lookup(KEY, "999999999", "000123454471")
        self.assertRegex(mine, r"^[0-9a-f]{16}$")
        self.assertNotEqual(mine, self.po.lookup("a5" * 32, "999999999", "000123454471"))
        self.assertNotEqual(mine, self.po.lookup(KEY, "999999998", "000123454471"))
        self.assertEqual(self.po.parse({"statement.ofx": SGML102}, choose={"whole": [self.CARD, self.CHK]})["choice"]["kept"], 0,
                         "no key: no account matched")

    def test_labels_in_what_was_applied(self):
        out = self.po.parse({"statement.ofx": XML211}, account_key=KEY, choose={
            "whole": [self.CARD, "0" * 16, self.CHK], "words": [],
            "labels": [f"{self.CARD} Card …0921", f"{self.CHK} Old name", f"{'1' * 16} Savings …0002"]})
        self.assertEqual(out["choice"]["applied"]["labels"], sorted([f"{self.CARD} Card …0921", f"{self.CHK} Checking …4471"]),
                         "this file's label wins, a remembered one is kept for an account not in it, one not ticked is dropped")

    def test_the_key_reaches_only_an_importer_that_looks_up_accounts(self):
        read = "server.importers:read"
        got = reg.in_child(read, None, {"statement.ofx": SGML102}, False, None, None, None, [], None, KEY)
        self.assertEqual([i["label"] for i in got["choices"]["lists"][0]["items"]], ["Checking …4471", "Card …0921"])
        self.assertEqual(reg.in_child(read, None, {"statement.ofx": SGML102}, False, None, None, None, [], None)["choices"]["lists"], [])
        ff = reg.in_child(read, None, {"firefly-export.csv": FF62}, False, None, None, None, [], None, KEY)
        self.assertEqual((ff["importer"], ff["problems"]), ("payments-firefly", []))

    def test_a_long_number_in_a_payee_or_memo_keeps_only_its_last_four(self):
        """(#1956) An OFX payee's or memo's run of 9 or more digits is "…" and its last four."""
        p = self.ofx_file([ROW.format(d="20261002", a="-40.00", f="R1", n="CLINIC ACCT 4111111111111111", m="Transfer to 000099990921")])
        out = self.po.parse({"s.ofx": p}, choose={"whole": [], "words": ["clinic"], "codes": False}, account_key=KEY)
        self.assertEqual([(x["payee"], x["memo"]) for x in out["data"]["outOfPocket"]["payments"]], [("CLINIC ACCT …1111", "Transfer to …0921")])
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in ("4111111111111111", "000099990921") if x in said], [])

    def test_no_advice_and_nothing_that_contacts_anything(self):
        for name, allowed in (("payments_ofx.py", "collections|decimal|hashlib|hmac|re"), ("_ofx.py", "re|xml")):
            with open(os.path.join(ROOT, "server", "importers", name), encoding="utf-8") as f:
                src = f.read()
            with self.subTest(name=name):
                self.assertEqual(re.findall(rf"^(?:import|from)\s+(?!(?:{allowed})\b|\.)(\S+)", src, re.M), [])
                self.assertEqual(re.findall(r"\bshould\b|\bmust\b|need to|\brecommend", src, re.I), [])


class QifReading(unittest.TestCase):
    """(#1164, finance 5) QIF read safely: recognised by its first header, a line at a time, its records, accounts,
    split parts, amounts and categories, under the upload's caps."""

    def setUp(self):
        from server.importers import payments_qif as q
        self.q, self.tmp = q, tempfile.mkdtemp(prefix="sanguity-qif-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_detect(self):
        heads = {"!Type:Bank\nD1/2'26\n": 0.98, "\ufeff\n\n  !type: ccard \n": 0.98, "!Account\nNChecking\n^\n": 0.98,
                 "!Option:AutoSwitch\n": 0.98, "!Clear:AutoSwitch\n": 0.98, "!Type:Cat\nNMedical\n^\n": 0.98,
                 "!Type:Invst\n": 0.98, "! TYPE : Oth A\n": 0.98, "Date,Payee,Amount\n2026-03-02,Lakeside,-40\n": 0.0,
                 "OFXHEADER:100\n": 0.0, "": 0.0, "D1/2'26\nT-1\n^\n": 0.0}
        for text, want in heads.items():
            with self.subTest(text=text[:20]):
                self.assertEqual(self.q.detect({"x.txt": qif_file(self.tmp, text, "x.txt")}), want)
        self.assertEqual(self.q.detect({"x.qif": qif_file(self.tmp, "!Type:Bank\n", "x.qif", "utf-16")}), 0.98)
        for name in sorted(os.listdir(FIXI)):   # no other importer's fixture is taken for QIF
            for case in sorted(os.listdir(os.path.join(FIXI, name))) if name != "payments-qif" else []:
                root = os.path.join(FIXI, name, case)
                if os.path.isdir(root) and not case.startswith(("_", ".")):
                    self.assertEqual(self.q.detect(reg.files_in(root)), 0.0, f"{name}/{case}")

    def test_sections_accounts_and_records(self):
        self.assertEqual(self.q._records(READER, 100, 100), ([
            {"account": "Everyday Checking", "D": "1/ 2'26", "T": "-1.00", "U": "-9.00", "P": "Second", "M": "", "N": "",
             "L": "Medical", "parts": [], "over": False},
            {"account": "Rewards Visa", "D": "1/ 3'26", "T": "", "U": "-2.00", "P": "Third", "M": "", "N": "", "L": "Groceries",
             "parts": [{"S": "Medical", "E": "Part one", "$": "-1.50"}, {"S": "Groceries", "E": "", "$": "-0.50"}], "over": False},
            {"account": "Car Loan", "D": "1/ 5'26", "T": "-3.00", "U": "", "P": "Fourth", "M": "", "N": "", "L": "",
             "parts": [], "over": False}], 2))
        self.assertEqual(self.q._records(READER.replace("\n", "\r\n"), 100, 100), self.q._records(READER, 100, 100), "CRLF as LF")

    def test_split_lines_and_caps(self):
        recs, split = self.q._records("!Type:Bank\nD1/2'26\nT-2.51\n" + "SMedical\n$-0.01\n" * 251 + "^\n", 100, 1000)
        self.assertEqual((len(recs), len(recs[0]["parts"]), recs[0]["over"], split), (1, 250, True, 251))
        with self.assertRaises(self.q.TooMany) as e:
            self.q._records("!Type:Bank\n" + "D1/2'26\nT-1\n^\n" * 3, 2, 100)
        self.assertEqual(e.exception.what, "transactions")
        with self.assertRaises(self.q.TooMany) as e:
            self.q._records("!Type:Bank\nD1/2'26\n" + "SMedical\n" * 4 + "^\n", 100, 3)
        self.assertEqual(e.exception.what, "split lines")

    def test_a_date_or_amount_cut_short_is_unreadable(self):
        """A date or amount line longer than MAX_LINE, or its value longer than MAX_FIELD, is cut: it reads as "?" and is
        warned as unreadable, never read as the shorter date or amount its start writes. A payee is cut and kept."""
        pad = " " * 8190
        body = ("!Type:Bank\n" + f"D3/20'26{pad}/1999\nT-40.00\nPA\n^\n" + f"D3/21'26\nT-40.00{pad}123\nPB\n^\n"
                + f"D3/22'26\nT-40.00{' ' * 5000}1\nPC\n^\n" + f"D3/23'26\nPD\nSMedical\n$-1.00{' ' * 5000}2\n^\n"
                + f"D3/24'26\nT-1.00\nP{'x' * 9000}\n^\n")
        recs, _ = self.q._records(body, 100, 100)
        self.assertEqual([(r["D"], r["T"], [p["$"] for p in r["parts"]], len(r["P"])) for r in recs],
                         [("?", "-40.00", [], 1), ("3/21'26", "?", [], 1), ("3/22'26", "?", [], 1), ("3/23'26", "", ["?"], 1),
                          ("3/24'26", "-1.00", [], 4096)])
        self.assertEqual(self.q.parse({"s.qif": qif_file(self.tmp, body)})["warnings"], [
            "Skipped 1 row with a date that couldn't be read: s.qif transaction 1.",
            "Skipped 3 rows with an amount that couldn't be read: s.qif transaction 2, s.qif transaction 3, s.qif transaction 4."])

    def test_refusals(self):
        one = qif_file(self.tmp, "!Type:Bank\n" + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC") * 3, "a.qif")
        two = qif_file(self.tmp, "!Type:Bank\n" + qrec("3/21'26", "-41.00", "LAKESIDE CLINIC") * 3, "b.qif")
        with self.assertRaises(ValueError) as e:
            self.q.parse({"notes.csv": FF62})
        self.assertEqual(str(e.exception), "The upload has no QIF file (.qif) to read.")
        self.assertEqual(self.q.parse({"a.qif": one, "notes.csv": FF62})["warnings"], ["Not read: notes.csv isn't a QIF file."])
        lists = qif_file(self.tmp, "!Type:Cat\nNMedical\n^\n!Type:Invst\nD1/ 4'26\nNBuy\nT5.00\n^\n", "lists.qif")
        with self.assertRaises(ValueError) as e:
            self.q.parse({"lists.qif": lists})
        self.assertEqual(str(e.exception), "The upload's QIF files hold no bank, card or cash transactions. Investment accounts "
                                           "and category lists aren't read as payments.")
        with mock.patch.object(pay, "MAX_ROWS", 5), self.assertRaises(ValueError) as e:   # weakened: cap shrunk to test it
            self.q.parse({"a.qif": one, "b.qif": two})
        self.assertEqual(str(e.exception), "b.qif has more than 5 transactions. Export or download a shorter span of dates and upload that.")
        self.assertEqual(self.q.parse({"a.qif": one, "b.qif": two})["choices"]["total"], 6)
        c = qif_file(self.tmp, "!Type:Bank\nD3/20'26\nT-4.00\n" + "SMedical\n$-1.00\n" * 4 + "^\n", "c.qif")
        with mock.patch.object(self.q, "MAX_PARTS", 3), self.assertRaises(ValueError) as e:   # weakened: cap shrunk to test it
            self.q.parse({"c.qif": c})
        self.assertEqual(str(e.exception), "c.qif holds more than 3 split lines, far more than a QIF file of payments does, so it was not read.")
        big = os.path.join(self.tmp, "big.qif")
        with open(big, "wb") as f:
            f.write(b"!Type:Bank\n")
            f.truncate(50 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError) as e:
            self.q.parse({"big.qif": big})
        self.assertEqual(str(e.exception), "big.qif is larger than 50 MB, too large for a QIF file of payments, so it was not read.")

    def test_a_file_that_cant_be_read_as_text_is_refused_whole(self):
        """A UTF-16 file whose bytes end half a character in (or hold half a surrogate pair, past its first 4 KB or in
        them) can't be decoded: it is still a QIF file, and the whole upload is refused in words, never read in part,
        never called not QIF and never with the decoder's own message."""
        for raw in ("!Type:Bank\n".encode("utf-16") + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC").encode("utf-16-le") + b"\x00",
                    ("!Type:Bank\n" + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC") * 100).encode("utf-16") + b"\x00\xd8" + "\n".encode("utf-16-le"),
                    ("!Type:Bank\n" + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC")).encode("utf-16") + b"\x00\xd8" + "\n".encode("utf-16-le")):
            with self.subTest(raw=raw[-6:]):
                p = os.path.join(self.tmp, "odd.qif")
                with open(p, "wb") as f:
                    f.write(raw)
                self.assertEqual(self.q.detect({"odd.qif": p}), 0.98)
                with self.assertRaises(ValueError) as e:
                    self.q.parse({"odd.qif": p})
                self.assertEqual(str(e.exception), "odd.qif couldn't be read as text, so it was not read.")

    def test_amounts_read_exactly(self):
        D, a, c = decimal.Decimal, self.q._amount, self.q._comma
        self.assertEqual([a(x, False) for x in ("-1,450.00", "2,300.00", "-.5", "-2.675", "+3.005", "-19.999999999999", "-1,234,567.891", " -40.00 ")],
                         [D("-1450.00"), D("2300.00"), D("-0.50"), D("-2.68"), D("3.01"), D("-20.00"), D("-1234567.89"), D("-40.00")])
        self.assertEqual([a(x, False) for x in ("1e5", "-12,50", "", "-", ".", "1,23.00", "--1", "-\u0664\u0660.00", "$-1.00", "1 234.00")], [None] * 10)
        self.assertEqual([a(x, True) for x in ("-1.234,56", "-40,00", "1.850,00", "-1,5", "-,5")],
                         [D("-1234.56"), D("-40.00"), D("1850.00"), D("-1.50"), D("-0.50")])
        self.assertEqual([a(x, True) for x in ("-1,234.56", "-1.23", "1.2345,00")], [None] * 3)
        self.assertEqual([c(v) for v in (["-12,50", "-3,00", "-1.234,56"], ["-12,50", "-1.50"], ["-1,450.00"], ["-1,234"], [])],
                         [True, False, False, False, False])

    def test_categories_and_accounts(self):
        self.assertEqual([self.q._category(x) for x in ("Medical:Doctor/Family", " Medical : Doctor ", "Medical::Doctor:", "[Everyday Checking]",
                                                        "[Savings]/Family", "/Family", "", "Groceries")],
                         [("Medical:Doctor", False), ("Medical:Doctor", False), ("Medical:Doctor", False), ("", True), ("", True),
                          ("", False), ("", False), ("Groceries", False)])
        self.assertEqual([self.q._account(x) for x in ("Checking 000123454471", "Visa 0921", "HSA 12345", "  Everyday   Checking ",
                                                       "Card 4111 2222 3333 5678", "Checking 0001-2345-6789", "Joint 2026", "")],
                         ["Checking …4471", "Visa 0921", "HSA …2345", "Everyday Checking", "Card …5678", "Checking …6789", "Joint 2026", ""])

    def test_no_account_number_is_split_past_the_mask(self):
        """A run of digits broken by up to three of what isn't a letter or a digit (two spaces, a tab, a non-breaking
        space, dots as an old Dutch account number writes them, slashes, " - ", commas, underscores, en dashes), or
        written in another script's digits (full-width, Arabic-Indic), is one number all the same: only its last four
        are shown."""
        self.assertEqual([self.q._account(x) for x in ("Card 4111  2222  3333  5678", "Card 4111\t2222\t3333\t5678",
                                                       "Card 4111\u00a02222\u00a03333\u00a05678", "Giro 12.34.56.789",
                                                       "Loan 12/34/56/78", "Savings\u200b 1234",
                                                       "Card 4111 - 2222 - 3333 - 5678", "Acct 000,123,454,471", "Sav 1234_5678_9012",
                                                       "Sav 1234\u20135678\u20139012", "HSA \uff10\uff10\uff10\uff11\uff12\uff13\uff14\uff15\uff14\uff14\uff17\uff11",
                                                       "HSA \u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")],
                         ["Card …5678", "Card …5678", "Card …5678", "Giro …6789", "Loan …5678", "Savings 1234",
                          "Card …5678", "Acct …4471", "Sav …9012", "Sav …9012", "HSA …\uff14\uff14\uff17\uff11", "HSA …\u0666\u0667\u0668\u0669"])
        self.assertEqual(self.q._category("Medical:\u200b:Doctor"), ("Medical:Doctor", False), "a level that cleans to nothing is dropped")

    def test_dates_shaped(self):
        self.assertEqual([self.q._date(s) for s in ("3/ 2'26", " 1/ 2' 7", "12/21'2020", "02.03'26", "03/02/2026", "2026-03-02",
                                                    "25 December 2006", "3/2'206", "3-2'26", "3/2'0026")],
                         ["3/2/2026", "1/2/2007", "12/21/2020", "02.03.2026", "03/02/2026", "2026-03-02", "25 December 2006",
                          "3/2'206", "3-2-2026", "3/2/0026"])

    def test_dates_read_by_their_file(self):
        d = self.q._dates
        self.assertEqual(d(["1/2/2026", "1/13/2026", "2/30/2026"]), [("2026-01-02", "read"), ("2026-01-13", "read"), (None, "gone")])
        self.assertEqual(d(["13/1/2026", "2/3/2026"]), [("2026-01-13", "read"), ("2026-03-02", "read")])
        self.assertEqual(d(["2/3/2026", "4/5/2026", "6/6/2026"]), [(None, "either"), (None, "either"), ("2026-06-06", "read")])
        self.assertEqual(d(["2/3/2026", "4/5/2026"], "month first"), [("2026-02-03", "either"), ("2026-04-05", "either")])
        self.assertEqual(d(["2/3/2026", "4/5/2026"], "day first"), [("2026-03-02", "either"), ("2026-05-04", "either")])
        self.assertEqual(d(["2/3/2026"], "sideways"), [(None, "either")])
        self.assertEqual(d(["13/1/2026", "1/13/2026", "2/3/2026"]), [("2026-01-13", "read"), ("2026-01-13", "read"), (None, "either")],
                         "both orders in one file: nothing settles the rest")
        self.assertEqual(d(["02.03.2026", "05.04.2026"]), [(None, "either"), (None, "either")], "dots asked too: never guessed")
        self.assertEqual(d(["02.03.2026", "15.04.2026"]), [("2026-03-02", "read"), ("2026-04-15", "read")])
        self.assertEqual(d(["3/ 2'26", "3/13'26"]), [("2026-03-02", "read"), ("2026-03-13", "read")])
        self.assertEqual(d(["3/2/26", "3/13/26", "3/2/99", "2026-03-02", "25 December 2006"]),
                         [("2026-03-02", "read"), ("2026-03-13", "read"), ("1999-03-02", "read"), ("2026-03-02", "read"), ("2006-12-25", "read")])
        self.assertEqual(d(["\u0663/\u0662/\u0662\u0660\u0662\u0666", "3/2/2026 12:00", "", "tomorrow", "3/2'206"]), [(None, "bad")] * 5)
        self.assertEqual(d(["0000-03-02"]), [(None, "bad")], "a year 0000 is no date, and is warned as one")
        self.assertEqual(d(["4/1/0026", "4/1/0000", "0026-03-02", "00260302", "25 December 0026", "3/2'0026", "2/3/2026"]),
                         [(None, "bad")] * 6 + [(None, "either")],
                         "a year written below 1000 is no year: never 2026 or 2000 by the pivot, never asked about, and the rest still asked")
        self.assertEqual(d(["13/1/0999"]), [(None, "bad")])
        self.assertEqual(d(["13/1/1000", "1000-01-02"]), [("1000-01-13", "read"), ("1000-01-02", "read")])

    def test_a_zero_day_or_month_is_no_day_in_either_order(self):
        """0/5/2026 is on no calendar whichever number is the day: it is noted as such (says_impossible_dates), never
        asked about, so the question's sample is always a date either way."""
        self.assertEqual(self.q._dates(["0/5/2026", "2/3/2026", "7/0/2026"]), [(None, "gone"), (None, "either"), (None, "gone")])

    def test_large_files_in_bounded_time_and_memory(self):
        import bounded
        q = self.q

        def go(build, field=None):
            def run():
                try:
                    recs, split = q._records(build(), pay.MAX_ROWS, q.MAX_PARTS)
                except q.TooMany as e:
                    return e.what
                return [len(recs), split] + ([len(recs[0][field])] if field else [])
            return run
        for build, field, want in (
                (lambda: "!Type:Bank\n" + "P\n" * 25_000_000, None, [1, 0]),   # 50 MB of one-letter lines
                (lambda: "!Type:Bank\nP" + "x" * 50 * 1024 ** 2 + "\n^\n", "P", [1, 0, 4096]),   # one 50 MB line
                (lambda: "!Type:Bank\n" + ("D1/2'26\nT-2.50\n" + "SMedical\n$-0.01\n" * 250 + "^\n") * 1001, None, "split lines"),
                (lambda: "!Type:Bank\n" + "D1/2'26\nT-1\n^\n" * 50_001, None, "transactions")):
            with self.subTest(want=want):
                r = bounded.run(go(build, field), cpu_seconds=120, seconds=300, memory_mb=300)
                self.assertTrue(r.ok, r.why)
                self.assertEqual(r.value, want)

    def test_categories_past_the_cap_refuse_the_upload_in_bounded_memory(self):
        """Each split part's category its own, 30 levels deep, inside every other cap (1,000 records of 250 parts, 33
        MB): counted by level, as the review counts them, they would take gigabytes. Past MAX_CATEGORIES categories and
        levels in the upload, all its files together, it is refused whole, in bounded memory, naming no one file; at the
        cap it is read, the categories past the first 500 counted as more."""
        import bounded
        deep = ":".join(f"L{i:02d}" for i in range(1, 30))
        many = qif_file(self.tmp, "!Type:Bank\n" + "".join("D1/13'26\nT-2.50\n" + "".join(f"S{r * 250 + s:07d}:{deep}\n$-0.01\n" for s in range(250))
                                                           + "^\n" for r in range(1000)), "many.qif")

        def run():
            try:
                self.q.parse({"many.qif": many})
            except ValueError as e:
                return str(e)
        r = bounded.run(run, cpu_seconds=120, seconds=300, memory_mb=300)
        self.assertTrue(r.ok, r.why)
        self.assertEqual(r.value, "The upload's QIF files hold more than 5,000 categories and subcategories, far more than QIF files of payments do, so none of them was read.")
        cats = lambda a, b: "!Type:Bank\n" + "".join(qrec("1/13'26", "-1", f"P{i}", f"Lc{i}\n") for i in range(a, b))  # noqa: E731
        a, b = qif_file(self.tmp, cats(0, 3_000), "a.qif"), qif_file(self.tmp, cats(3_000, 5_001), "b.qif")
        with self.assertRaises(ValueError) as e:
            self.q.parse({"a.qif": a, "b.qif": b})
        self.assertEqual(str(e.exception), "The upload's QIF files hold more than 5,000 categories and subcategories, far more than QIF files of payments do, so none of them was read.")
        b = qif_file(self.tmp, cats(3_000, 5_000), "b.qif")
        self.assertEqual(self.q.parse({"a.qif": a, "b.qif": b})["choices"]["lists"][0]["more"], 5_000 - 500)


class Qif(unittest.TestCase):
    """(#1164, finance 5) payments_qif: the first read offers categories by level, or files, accounts and words, and
    asks how dates read when the file can't say; the chosen read keeps only the chosen rows."""

    def setUp(self):
        from server.importers import payments_qif as q
        self.q, self.tmp = q, tempfile.mkdtemp(prefix="sanguity-qif-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_each_fixture_is_picked_above_the_others(self):
        for path in (QK, QB, QC, QE):
            files = {os.path.basename(path): path}
            self.assertEqual(reg.match(files)["importer"].NAME, "payments-qif", path)
            self.assertEqual([reg.get(n).detect(files) for n in ("payments-qif", "payments-csv", "payments-ofx", "payments-firefly")],
                             [0.98, 0.0, 0.0, 0.0])
        plain = os.path.join(FIXI, "payments-csv", "budget-app")
        self.assertEqual(reg.match(reg.files_in(plain))["importer"].NAME, "payments-csv")

    def test_first_reads(self):
        read = lambda p: self.q.parse({os.path.basename(p): p})   # noqa: E731
        k = read(QK)
        self.assertEqual((k["data"]["outOfPocket"]["payments"], k.get("choice"), k["warnings"]), ([], None, []))
        ch = k["choices"]
        self.assertEqual((ch["total"], ch["from"], ch["to"], ch["flags"], ch["words"]), (13, "2026-01-01", "2026-01-28", [], None))
        self.assertEqual(ch["lists"], [{"key": "categories", "label": "Categories", "more": 0, "items": [
            {"name": "Medical", "n": 6, "label": "Medical and its subcategories"}, {"name": "Medical:Doctor", "n": 2},
            {"name": "Medical:Pharmacy", "n": 2}, {"name": "Dining", "n": 1}, {"name": "Groceries", "n": 1},
            {"name": "Housing", "n": 1, "label": "Housing and its subcategories"}, {"name": "Housing:Rent", "n": 1},
            {"name": "Medical:Dental", "n": 1}, {"name": "Medical:Vision", "n": 1}, {"name": "Salary", "n": 1}]}])
        b = read(QB)["choices"]
        self.assertEqual((b["total"], b["from"], b["to"], b["flags"]), (8, "2026-03-02", "2026-03-31", []))
        self.assertEqual(b["lists"], [{"key": "whole", "label": "Accounts or files where every payment is care", "more": 0,
                                       "items": [{"name": "checking.qif", "n": 6}]}])
        self.assertEqual(b["words"], {"label": "Payees with these words", "of": 8,
                                      "suggested": [{"word": "clinic", "n": 2}, {"word": "pharmacy", "n": 1}]})
        c = read(QC)
        self.assertEqual((c["warnings"], c["choices"]["total"], c["choices"]["from"], c["choices"]["to"]), ([], 8, None, None))
        self.assertEqual(c["choices"]["lists"], [
            {"key": "dates", "label": "Dates such as 4/1/2026 mean", "more": 0, "items": [
                {"name": "month first", "n": 7, "label": "1 April 2026, month first"},
                {"name": "day first", "n": 7, "label": "4 January 2026, day first"}]},
            {"key": "whole", "label": "Accounts or files where every payment is care", "more": 0, "items": [{"name": "card.qif", "n": 6}]}])
        self.assertEqual((c["choices"]["words"]["of"], c["choices"]["words"]["suggested"]), (8, [{"word": "clinic", "n": 2}, {"word": "lab", "n": 2}]))
        e = read(QE)["choices"]
        self.assertEqual((e["total"], e["from"], e["to"]), (5, "2026-03-02", "2026-03-25"))
        self.assertEqual([(i["name"], i["n"], i.get("label")) for i in e["lists"][0]["items"]], [
            ("Health", 2, "Health and its subcategories"), ("Health:Doctor", 1, None), ("Health:Pharmacy", 1, None),
            ("Housing", 1, "Housing and its subcategories"), ("Housing:Rent", 1, None),
            ("Income", 1, "Income and its subcategories"), ("Income:Salary", 1, None)])

    def test_charges_written_as_plus_amounts_are_asked_about(self):
        said = lambda *amounts: self.q.parse({"s.qif": qif_file(self.tmp, "!Type:CCard\n" + "".join(   # noqa: E731
            qrec("3/20'26", a, f"Lakeside Clinic {i}") for i, a in enumerate(amounts)))}, choose={"words": ["clinic"]})["warnings"]
        self.assertEqual((said("40.00"), said("-40.00", "-25.00", "5.00")), ([], []))
        self.assertEqual(said("40.00", "25.00"), [pay.mostly_refunds([{"amount": -40}, {"amount": -25}])])

    def test_row_warnings(self):
        body = "!Type:Bank\n" + "".join((
            qrec("2/30'26", "-1.00", "A"), qrec("someday", "-1.00", "B"), qrec("3/20'26", "1e5", "C"), qrec("3/20'26", "-12,50", "D"),
            qrec("3/20'26", "", "E"), qrec("3/20'26", "-0.004", "F"), qrec("3/20'26", "-1000000000000.01", "G"),
            qrec("3/20'26", "-40.00", "LAKESIDE CLINIC", "LMedical:Doctor\n"),
            "D3/21'26\nT-2.51\nPH\n" + "SMedical\n$-0.01\n" * 251 + "^\n",
            "D3/22'26\nPI\n" + "SMedical\n$-600000000000.00\n" * 2 + "^\n"))   # each part under the most, their sum past it
        out = self.q.parse({"s.qif": qif_file(self.tmp, body), "notes.csv": FF62})
        ch = out["choices"]
        self.assertEqual((ch["total"], [(i["name"], i["n"]) for i in ch["lists"][0]["items"]]), (10, [("Medical", 1), ("Medical:Doctor", 1)]))
        self.assertEqual(out["warnings"][:6], [
            "Not read: notes.csv isn't a QIF file.",
            "Skipped 1 row with a date that couldn't be read: s.qif transaction 2.",
            "Skipped 2 rows with an amount that couldn't be read: s.qif transaction 3, s.qif transaction 4.",
            "Skipped 2 rows with no amount: s.qif transaction 5, s.qif transaction 6.",
            "Skipped 2 rows with an amount too large to be one (at most $1,000,000,000,000): s.qif transaction 7, s.qif transaction 10.",
            "Skipped 1 row with more than 250 split lines: s.qif transaction 9."])
        said = " ".join(out["warnings"])
        self.assertIn("1 date in the upload doesn't exist on the calendar (like 2026-02-30)", said)
        self.assertNotIn("LAKESIDE", said)

    NOT_KEPT_QIF = ("MAPLE COURT", "EXAMPLE EMPLOYER", "CAFÉ", "CASH WITHDRAWAL", "PAYMENT TO CARD", "THANK YOU", "Opening Balance",
                    "January rent", "Payroll", "Lunch", "Weekly shop", "Harbor Road", "Springfield", "INDEX FUND", "Brokerage",
                    "FICTIONAL checking", "household", "Family", "1450.0", "2300.0", "23.75", "57.6", "45.1")
    QK_PAID = [   # (d, payee, group, amount, account, memo, the record's own total and memo in its key) with Medical chosen
        ("2026-01-06", "LAKESIDE CLINIC (FICTIONAL)", "Medical bills", 40.0, "Everyday Checking", "Copay", "40.00", "Copay"),
        ("2026-01-08", "HARBOR MARKET (FICTIONAL)", "Pharmacy", 12.5, "Everyday Checking", "Prescription", "57.60", ""),
        ("2026-01-09", "NORTHFIELD DENTAL (FICTIONAL)", "Dental", 95.0, "Everyday Checking", "Check 1042", "95.00", "Check 1042"),
        ("2026-01-13", "SUNRISE OPTICAL (FICTIONAL)", "Vision", 18.4, "Rewards Visa", "Contact lenses", "18.40", "Contact lenses"),
        ("2026-01-17", "CORNER PHARMACY (FICTIONAL)", "Pharmacy", 36.2, "Rewards Visa", "", "36.20", ""),
        ("2026-01-20", "LAKESIDE CLINIC (FICTIONAL)", "Medical bills", -15.0, "Everyday Checking", "Refund of overpayment", "-15.00",
         "Refund of overpayment")]

    def test_only_the_chosen_rows(self):
        out = self.q.parse({"export.qif": QK}, choose={"categories": ["Medical"]})
        self.assertEqual(out["data"]["outOfPocket"]["payments"], [
            {"d": d, "payee": p, "group": g, "amount": a, "account": acct, "memo": m, "est": False,
             "key": hkey("payments-qif", d, p, own, acct, own_memo)} for d, p, g, a, acct, m, own, own_memo in self.QK_PAID])
        self.assertEqual(out["choice"], {"applied": {"categories": ["Medical"]}, "read": 13, "kept": 6,
                                         "left_out": [{"n": 3, "what": "transfers"}, {"n": 1, "what": "with no category"}]})
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in self.NOT_KEPT_QIF if x in said], [])
        there = reg.in_child("server.importers:read", None, {"export.qif": QK}, False, None, None, {"qif": {"categories": ["Medical"]}}, [])
        self.assertEqual((there["importer"], there["data"], there["choice"]), ("payments-qif", out["data"], out["choice"]))

    def test_categories_by_level(self):
        def got(cats, path=QK, field="memo"):
            return [(p["d"], p["amount"], p[field]) for p in self.q.parse({"x.qif": path}, choose={"categories": cats})["data"]["outOfPocket"]["payments"]]
        self.assertEqual(got(["Medical:Pharmacy"]), [("2026-01-08", 12.5, "Prescription"), ("2026-01-17", 36.2, "")])
        self.assertEqual(got(["Groceries", "Medical:Pharmacy"]), [("2026-01-08", 57.6, "Weekly shop; Prescription"), ("2026-01-17", 36.2, "")])
        self.assertEqual(got(["Groceries"]), [("2026-01-08", 45.1, "Weekly shop")])
        self.assertEqual(got(["Salary"]), [("2026-01-15", -2300.0, "Payroll")], "money in under a chosen category is a refund")
        for cats in (["Medic"], ["Medical:Doctor:Other"], []):
            with self.subTest(cats=cats):
                self.assertEqual(got(cats), [], "by level, never by letters")
        self.assertEqual(got(["Health"], QE), [("2026-03-05", 40.0, "Copay"), ("2026-03-16", 12.5, "")])
        self.assertEqual(got(["Health"], QE, "account"), [("2026-03-05", 40.0, "Giro …4471"), ("2026-03-16", 12.5, "Giro …4471")])
        self.assertEqual(got(["Housing"], QE), [("2026-03-02", 1234.56, "")])

    def test_splits(self):
        body = "!Type:Bank\n" + "".join((
            "D3/20'26\nT-100.00\nPLAKESIDE CLINIC\nSMedical\nECopay\n$-40.00\nS[Savings]\n$-60.00\n^\n",
            "D3/21'26\nT-10.00\nPMOVED\nS[Savings]\n$-4.00\nS[Checking]\n$-6.00\n^\n",
            "D3/22'26\nT-5.00\nPNOWHERE\nS\n$-5.00\n^\n",
            "D3/23'26\nT0.00\nPEVEN\nSMedical\n$-5.00\nSMedical:Doctor\n$5.00\n^\n",
            "D3/24'26\nT-7.00\nPBLANK PART\nSMedical\n$\n^\n"))
        out = self.q.parse({"s.qif": qif_file(self.tmp, body)}, choose={"categories": ["Medical"]})
        self.assertEqual([(p["payee"], p["amount"], p["memo"]) for p in out["data"]["outOfPocket"]["payments"]], [("LAKESIDE CLINIC", 40.0, "Copay")])
        self.assertEqual((out["choice"]["kept"], out["choice"]["left_out"]), (1, [{"n": 1, "what": "transfers"}, {"n": 1, "what": "with no category"}]))
        self.assertEqual(out["warnings"], ["Skipped 1 row with an amount that couldn't be read: s.qif transaction 5."])

    def test_a_long_number_in_a_payee_or_memo_keeps_only_its_last_four(self):
        """A run of 9 or more digits in a payee or a memo (a card's, an account's or another number, single spaces or
        hyphens between) is "…" and its last four, a split part's memo too; shorter numbers, a check's among them, are
        kept as written."""
        body = "!Type:Bank\n" + "".join((
            qrec("3/20'26", "-40.00", "CLINIC ACCT 4111111111111111", "MTransfer to 000099990921 ref 123-45-6789\nLMedical\n"),
            "D3/21'26\nT-10.00\nPLAKESIDE LAB\nSMedical\nECard 4111 1111 1111 1111\n$-10.00\n^\n",
            qrec("3/22'26", "-5.00", "RX 12345678", "N1042\nLMedical\n"),
            "D3/23'26\nT-6.00\nM5555-4444-3333-2222 refund\nLMedical\n^\n"))
        out = self.q.parse({"s.qif": qif_file(self.tmp, body)}, choose={"categories": ["Medical"]})
        self.assertEqual([(p["payee"], p["memo"]) for p in out["data"]["outOfPocket"]["payments"]], [
            ("CLINIC ACCT …1111", "Transfer to …0921 ref …6789"), ("LAKESIDE LAB", "Card …1111"), ("RX 12345678", "Check 1042"),
            ("…2222 refund", "…2222 refund")])
        said = json.dumps(out, ensure_ascii=False)
        for number in ("4111111111111111", "000099990921", "123-45-6789", "4111 1111 1111 1111", "5555-4444-3333-2222"):
            self.assertNotIn(number, said)

    def test_a_number_with_other_dashes_or_spaces_is_masked_too(self):
        """(#1956) En dashes between a card number's groups don't keep it whole."""
        body = "!Type:Bank\n" + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC", "MCard 4111\u20131111\u20131111\u20131111\nLMedical\n")
        out = self.q.parse({"s.qif": qif_file(self.tmp, body)}, choose={"categories": ["Medical"]})
        self.assertEqual([p["memo"] for p in out["data"]["outOfPocket"]["payments"]], ["Card …1111"])

    def test_plain_path_files_accounts_and_words(self):
        def read(choose, path=QB):
            return self.q.parse({os.path.basename(path): path}, choose=choose)
        out = read({"words": ["clinic", "pharmacy"]})
        pays = out["data"]["outOfPocket"]["payments"]
        self.assertEqual([(p["d"], p["amount"]) for p in pays], [("2026-03-02", 40.0), ("2026-03-20", -15.0), ("2026-03-25", 12.5)])
        self.assertEqual([(p["payee"], p["group"], p["account"], p["memo"]) for p in pays], [
            ("POS DEBIT LAKESIDE CLINIC (FICTIONAL)", "Medical bills", "", ""), ("LAKESIDE CLINIC REFUND (FICTIONAL)", "Medical bills", "", ""),
            ("CORNER PHARMACY (FICTIONAL)", "Pharmacy", "", "RX 0042")])
        self.assertEqual(out["choice"], {"applied": {"words": ["clinic", "pharmacy"]}, "read": 8, "kept": 3, "left_out": []})
        self.assertEqual([(p["d"], p["amount"]) for p in read({"whole": ["checking.qif"], "words": ["clinic"]})["data"]["outOfPocket"]["payments"]],
                         [("2026-03-02", 40.0), ("2026-03-05", 86.2), ("2026-03-09", 95.0), ("2026-03-25", 12.5), ("2026-03-27", 60.0),
                          ("2026-03-31", 1450.0)], "a whole file keeps every payment, and never money in")
        hsa = qif_file(self.tmp, "!Account\nNHSA Card 000099990921\nTCCard\n^\n!Type:CCard\n" + qrec("3/20'26", "-40.00", "ANY SHOP")
                       + qrec("3/21'26", "15.00", "ANY SHOP"), "hsa.qif")
        self.assertEqual(read(None, hsa)["choices"]["lists"][0]["items"], [{"name": "HSA Card …0921", "n": 1}])
        self.assertEqual([(p["d"], p["amount"], p["account"]) for p in read({"whole": ["HSA Card …0921"], "words": []}, hsa)["data"]["outOfPocket"]["payments"]],
                         [("2026-03-20", 40.0, "HSA Card …0921")])

    def test_dates_answered_or_not(self):
        def read(choose):
            return self.q.parse({"card.qif": QC}, choose=choose)
        days = lambda out: [(p["d"], p["amount"]) for p in out["data"]["outOfPocket"]["payments"]]   # noqa: E731
        mf = {"dates": ["month first"], "whole": [], "words": ["clinic", "lab"]}
        out = read(mf)
        self.assertEqual((days(out), out["choices"]["from"], out["choices"]["to"], out["warnings"]),
                         ([("2026-04-04", 12.0), ("2026-04-11", 12.0)], "2026-04-01", "2026-04-11", []))
        self.assertEqual(out["choice"]["applied"], mf)
        out = read({"dates": ["day first"], "words": ["clinic", "lab"]})
        self.assertEqual((days(out), out["choices"]["from"], out["choices"]["to"]), ([("2026-04-04", 12.0), ("2026-11-04", 12.0)], "2026-01-04", "2026-11-04"))
        for dates in ({}, {"dates": []}, {"dates": ["day first", "month first"]}, {"dates": ["sideways"]}):
            with self.subTest(dates=dates):
                out = read({**dates, "whole": ["card.qif"], "words": []})
                self.assertEqual((days(out), out["choice"]["read"], out["choices"]["from"]), ([("2026-04-04", 12.0)], 8, None))
                self.assertEqual(out["warnings"], [
                    "Dates such as 4/1/2026 could be month first or day first, and nothing in their file settles it. Choose which under Change to read those rows.",
                    "Skipped 7 rows with a date that could be month first or day first: card.qif transaction 1, card.qif transaction 2, "
                    "card.qif transaction 3, card.qif transaction 5, card.qif transaction 6 and 2 more."])
        self.assertEqual(self.q.parse({"export.qif": QK}, choose={"categories": ["Medical"], "dates": ["day first"]})["choice"]["applied"],
                         {"categories": ["Medical"]}, "no question asked, so no answer applied")

    def test_a_choice_for_the_other_kind_of_file_is_no_choice_yet(self):
        for path, choose in ((QK, {"words": ["clinic"]}), (QK, {"whole": ["export.qif"]}), (QB, {"categories": ["Medical"]}), (QB, {})):
            with self.subTest(path=os.path.basename(path), choose=choose):
                files = {os.path.basename(path): path}
                out = self.q.parse(files, choose=choose)
                self.assertEqual((out.get("choice"), out["data"]["outOfPocket"]["payments"]), (None, []))
                self.assertEqual(out, self.q.parse(files))
        self.assertEqual(self.q.parse({"checking.qif": QB}, choose={"whole": []})["choice"]["kept"], 0,
                         "an empty choice from the review is read, and nothing is chosen")

    def test_keys_and_files_listed_twice(self):
        mine = {"categories": ["Medical"]}
        both = self.q.parse({"a.qif": QK, "b.qif": QK}, choose=mine)
        self.assertEqual([both["choice"][k] for k in ("read", "kept", "left_out")], [26, 6, [
            {"n": 6, "what": "transfers"}, {"n": 10, "what": "listed twice in the upload"}, {"n": 1, "what": "with no category"}]])
        one = self.q.parse({"export.qif": QK}, choose=mine)["data"]["outOfPocket"]["payments"]
        self.assertEqual(both["data"]["outOfPocket"]["payments"], one)
        self.assertNotIn("(2)", json.dumps(both, ensure_ascii=False))
        pharmacy = self.q.parse({"export.qif": QK}, choose={"categories": ["Medical:Pharmacy"]})["data"]["outOfPocket"]["payments"]
        self.assertEqual([p["key"] for p in pharmacy], [p["key"] for p in one if p["d"] in ("2026-01-08", "2026-01-17")],
                         "a key doesn't change with the choice")
        same = qif_file(self.tmp, "!Type:Bank\n" + qrec("3/20'26", "-20.00", "LAKESIDE CLINIC", "MCopay\n") * 2, "same.qif")
        K = pay.Keys("payments-qif")("2026-03-20", "LAKESIDE CLINIC", "20.00", "", "Copay")
        self.assertEqual([p["key"] for p in self.q.parse({"same.qif": same}, choose={"words": ["clinic"]})["data"]["outOfPocket"]["payments"]],
                         [K, K + ":2"])
        twice = self.q.parse({"a.qif": same, "b.qif": same}, choose={"words": ["clinic"]})["choice"]
        self.assertEqual((twice["kept"], twice["left_out"]), (2, [{"n": 2, "what": "listed twice in the upload"}]))

    def test_no_advice_and_nothing_that_contacts_anything(self):
        with open(os.path.join(ROOT, "server", "importers", "payments_qif.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(re.findall(r"^(?:import|from)\s+(?!(?:collections|decimal|os|re)\b|\.)(\S+)", src, re.M), [])
        self.assertEqual(re.findall(r"\bshould\b|\bmust\b|need to|\brecommend", src, re.I), [])

    def test_accounts_told_apart_by_name_and_labelled_once(self):
        """Two accounts whose names mask alike are told apart by " (2)", in order of first appearance across the
        upload's files (sorted); one name in two files keeps one label, and a section with no account is its file."""
        a = qif_file(self.tmp, "!Account\nNChecking 000123454471\n^\n!Type:Bank\n" + qrec("3/20'26", "-1.00", "X")
                     + "!Account\nNChecking 999900004471\n^\n!Type:Bank\n" + qrec("3/20'26", "-2.00", "X"), "a.qif")
        b = qif_file(self.tmp, "!Account\nNChecking 999900004471\n^\n!Type:Bank\n" + qrec("3/21'26", "-3.00", "X")
                     + "!Type:CCard\n" + qrec("3/21'26", "-4.00", "X"), "b.qif")
        items = self.q.parse({"a.qif": a, "b.qif": b})["choices"]["lists"][0]["items"]
        self.assertEqual(sorted((i["name"], i["n"]) for i in items), [("Checking …4471", 1), ("Checking …4471 (2)", 3)],
                         "a section after an account's own (!Type:CCard after its !Type:Bank) keeps that account")
        c = qif_file(self.tmp, "!Type:Bank\n" + qrec("3/20'26", "-1.00", "X"), "c.qif")
        items = self.q.parse({"a.qif": a, "b.qif": b, "c.qif": c})["choices"]["lists"][0]["items"]
        self.assertEqual(sorted(i["name"] for i in items), ["Checking …4471", "Checking …4471 (2)", "c.qif"])


class Plain(unittest.TestCase):
    """(#1956, finance 7) payments_csv, a payments spreadsheet: long numbers kept as their last four, text cleaned, keys
    made from that text, and a row's key as the 0.3 reader made it kept as "before" while the review waits."""
    LONG = ("Date,Paid to,Amount,Paid with,Memo\n"
            "2026-03-02,CLINIC ACCT 4111111111111111,40.00,Visa 4111 1111 1111 1111,Transfer to 000099990921 ref 123-45-6789\n"
            "2026-03-03,RX 12345678,5.00,HSA card,ref 2026-03-02\n")

    def setUp(self):
        from server.importers import payments_csv as pc
        self.pc, self.tmp = pc, tempfile.mkdtemp(prefix="sanguity-plain-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, text, name="p.csv"):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        return {name: p}

    def pays(self, out):
        return out["data"]["outOfPocket"]["payments"]

    def test_a_long_number_in_a_payee_memo_or_account_keeps_only_its_last_four(self):
        out = self.pc.parse(self.write(self.LONG))
        self.assertEqual([(p["payee"], p["account"], p["memo"]) for p in self.pays(out)],
                         [("CLINIC ACCT …1111", "Visa …1111", "Transfer to …0921 ref …6789"), ("RX 12345678", "HSA card", "ref 2026-03-02")])
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in ("4111111111111111", "4111 1111 1111 1111", "000099990921", "123-45-6789") if x in said], [])

    def test_keys_as_before_without_a_long_number_and_before_with_one(self):
        clinic, rx = self.pays(self.pc.parse(self.write(self.LONG)))
        self.assertEqual(rx["key"], hkey("payments-csv", "2026-03-03", "RX 12345678", "5.00", "HSA card", "ref 2026-03-02"))
        self.assertNotIn("before", rx)
        self.assertEqual(clinic["key"], hkey("payments-csv", "2026-03-02", "CLINIC ACCT …1111", "40.00", "Visa …1111", "Transfer to …0921 ref …6789"))
        old = hkey("payments-csv", "2026-03-02", "CLINIC ACCT 4111111111111111", "40.00", "Visa 4111 1111 1111 1111",
                   "Transfer to 000099990921 ref 123-45-6789")
        self.assertEqual(clinic["before"], old)
        twice = self.LONG.splitlines()[1]
        both = [p for p in self.pays(self.pc.parse(self.write(self.LONG + twice + "\n", "twice.csv"))) if p["d"] == "2026-03-02"]
        self.assertEqual(sorted((p["key"], p["before"]) for p in both), sorted([(clinic["key"], old), (clinic["key"] + ":2", old + ":2")]))
        odd = self.pays(self.pc.parse(self.write("Date,Paid to,Amount\n2026-03-02,LAKESIDE\u202e  CLINIC,40.00\n", "odd.csv")))
        self.assertEqual([(p["payee"], p["key"], "before" in p) for p in odd],
                         [("LAKESIDE CLINIC", hkey("payments-csv", "2026-03-02", "LAKESIDE\u202e  CLINIC", "40.00", "", ""), False)],
                         "cleaned to keep, the key from the stripped text as before")

    BANK = ("Date,Description,Amount\n"
            "2026-03-02,LAKESIDE CLINIC (FICTIONAL) COPAY,-40.00\n"
            "2026-03-03,HARBOR MARKET (FICTIONAL),-86.20\n"
            "2026-03-04,CORNER PHARMACY (FICTIONAL),-12.50\n"
            "2026-03-05,MAPLE COURT RENTALS (FICTIONAL),-1450.00\n"
            "2026-03-06,PAYROLL EXAMPLE CO (FICTIONAL),2500.00\n"
            "2026-03-09,LAKESIDE CLINIC (FICTIONAL) REFUND,15.00\n"
            "2026-03-10,NORTHFIELD DENTAL (FICTIONAL),-95.00\n"
            "2026-03-12,RIVERSIDE FUEL (FICTIONAL),-38.40\n")
    CATS = ("Date,Payee,Category,Amount\n"
            "2026-03-02,Lakeside Clinic (fictional),Medical,-40.00\n"
            "2026-03-03,Harbor Market (fictional),Groceries,-86.20\n"
            "2026-03-04,Corner Pharmacy (fictional),Pharmacy,-12.50\n"
            "2026-03-09,Lakeside Clinic (fictional),Medical,15.00\n"
            "2026-03-10,Example Co payroll (fictional),Income,-2300.00\n")

    def test_a_first_read_keeps_every_row_and_offers_the_choice(self):
        """(finance 7) A payments spreadsheet is read whole first, as a hand-made file is all care, and its review offers
        to choose: Every row is care, its own categories, payee words."""
        files = self.write(self.CATS)
        out = self.pc.parse(files)
        self.assertEqual([(p["payee"], p["amount"]) for p in self.pays(out)], [
            ("Lakeside Clinic (fictional)", 40.0), ("Harbor Market (fictional)", 86.2), ("Corner Pharmacy (fictional)", 12.5),
            ("Lakeside Clinic (fictional)", -15.0), ("Example Co payroll (fictional)", 2300.0)])
        self.assertEqual(out["choice"], {"applied": {"all": True}, "read": 5, "kept": 5, "left_out": []})
        ch = out["choices"]
        self.assertEqual((ch["total"], ch["from"], ch["to"], ch["flags"]),
                         (5, "2026-03-02", "2026-03-10", [{"key": "all", "label": "Every row is care", "on": True}]))
        self.assertEqual(ch["lists"], [{"key": "categories", "label": "Categories", "more": 0, "items": [
            {"name": "Medical", "n": 2}, {"name": "Groceries", "n": 1}, {"name": "Income", "n": 1}, {"name": "Pharmacy", "n": 1}]}])
        self.assertEqual(ch["words"], {"label": "Payees with these words", "of": 5, "suggested": [{"word": "clinic", "n": 2}, {"word": "pharmacy", "n": 1}]})
        bank = self.pc.parse(self.write(self.BANK, "bank.csv"))["choices"]
        self.assertEqual((bank["lists"], [(w["word"], w["n"]) for w in bank["words"]["suggested"]]), ([], [("clinic", 2), ("dental", 1), ("pharmacy", 1)]))
        there = reg.in_child("server.importers:read", None, files, False)
        self.assertEqual((there["importer"], there["problems"], there["data"], there["choice"]), ("payments-csv", [], out["data"], out["choice"]))
        held = reg.in_child("server.importers:read", None, files, False, None, None, {"csv": {"words": ["clinic"]}})
        self.assertEqual((held["data"], held["choice"]["applied"]), (out["data"], {"all": True, "words": ["clinic"]}),
                         "a remembered choice prefills, and every row is still read first")

    def test_read_by_words_or_categories_keeps_only_those(self):
        files = self.write(self.CATS)
        for choose, kept in (({"all": False, "words": ["clinic"]}, [("Lakeside Clinic (fictional)", 40.0), ("Lakeside Clinic (fictional)", -15.0)]),
                             ({"all": False, "categories": ["Medical", "Pharmacy"]},
                              [("Lakeside Clinic (fictional)", 40.0), ("Corner Pharmacy (fictional)", 12.5), ("Lakeside Clinic (fictional)", -15.0)])):
            with self.subTest(choose=choose):
                out = self.pc.parse(files, choose=choose)
                self.assertEqual([(p["payee"], p["amount"]) for p in self.pays(out)], kept)
                self.assertEqual((out["choice"]["applied"], out["choice"]["read"], out["choice"]["kept"]), (choose, 5, len(kept)))
                said = repr({k: v for k, v in out.items() if k != "choices"})
                self.assertEqual([x for x in ("Harbor", "Example Co", "86.2", "2300") if x in said], [])

    def test_keys_dont_change_with_the_choice(self):
        files = self.write(self.CATS + "2026-03-02,Lakeside Clinic (fictional),Dental,-40.00\n")
        whole = {(p["d"], p["group"], p["amount"]): p["key"] for p in self.pays(self.pc.parse(files))}
        for choose in ({"all": False, "words": ["pharmacy"]}, {"all": False, "categories": ["Dental"]}, {"all": False, "categories": ["Medical"]}):
            with self.subTest(choose=choose):
                for p in self.pays(self.pc.parse(files, choose=choose)):
                    self.assertEqual(p["key"], whole[p["d"], p["group"], p["amount"]])
        dental = self.pays(self.pc.parse(files, choose={"all": False, "categories": ["Dental"]}))
        medical = [p for p in self.pays(self.pc.parse(files, choose={"all": False, "categories": ["Medical"]})) if p["amount"] == 40.0]
        self.assertEqual((dental[0]["key"], medical[0]["key"] + ":2"), (medical[0]["key"] + ":2", dental[0]["key"]),
                         "two rows alike but for their category: the second keeps its \":2\" when it's the only one chosen")

    def test_a_row_not_chosen_is_never_warned(self):
        files = self.write("Date,Paid to,Amount\n2026-03-02,Lakeside Clinic (fictional),40.00\nnot a day,Harbor Market (fictional),9.00\n"
                           "2026-03-04,Harbor Market (fictional),\n2026-03-05,Harbor Market (fictional),1e999\n")
        out = self.pc.parse(files, choose={"all": False, "words": ["clinic"]})
        self.assertEqual((len(self.pays(out)), out["warnings"]), (1, []))
        said = " ".join(self.pc.parse(files)["warnings"])
        for bit in ("with a date that couldn't be read", "with no amount that could be read", "p.csv line 3", "p.csv line 4"):
            self.assertIn(bit, said)

    def test_another_currency_is_said(self):
        """Two currencies in one spreadsheet are added up as written, in dollars: the review says so, of the rows kept."""
        out = self.pc.parse(self.write("Date,Payee,Amount\n2026-03-01,Lakeside Clinic,€12.50\n2026-03-02,Lakeside Clinic,$10.00\n"))
        self.assertEqual([p["amount"] for p in self.pays(out)], [12.5, 10.0])
        self.assertEqual([w for w in out["warnings"] if "currency" in w], [_claims.currency_said({"EUR"})])
        self.assertIsInstance(next(w for w in out["warnings"] if "currency" in w), Check)
        rows = "Date,Payee,Amount,Currency\n2026-03-01,Lakeside Clinic,5000,JPY\n2026-03-02,Book shop,10.00,EUR\n2026-03-03,Pine Clinic,10.00,USD\n"
        w = self.pc.parse(self.write(rows))["warnings"]
        self.assertEqual(w, [_claims.currency_said({"JPY", "EUR"})], "and Currency isn't named as not read")
        self.assertIn("in EUR and JPY", w[0])
        w = self.pc.parse(self.write(rows.replace("JPY", "Japanese yen").replace("USD", "Not set")))["warnings"]
        self.assertEqual((w[0].endswith("column not read: Currency."), w[1:]), (True, [_claims.currency_said({"EUR"})]), "in words, it's named")
        chosen = lambda word: self.pc.parse(self.write(rows), choose={"all": False, "words": [word]})["warnings"]   # noqa: E731
        self.assertEqual((chosen("lakeside"), chosen("pine")), ([_claims.currency_said({"JPY"})], []))

    def test_signs_decided_by_every_row_said_of_those_kept(self):
        out = self.pc.parse(self.write(self.BANK, "bank.csv"), choose={"all": False, "words": ["clinic", "dental", "pharmacy"]})
        self.assertEqual(out["signs"], {"bank.csv": {"out": "negative", "payments": 3, "refunds": 1, "chosen": False}})
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 12.5, -15.0, 95.0])
        self.assertEqual(len(out["warnings"]), 1)
        self.assertTrue(out["warnings"][0].endswith("so they were read as payments and the one positive as a refund."), out["warnings"])
        mine = self.pc.parse(self.write(self.BANK, "bank.csv"), choose={"all": False, "words": ["dental"]})
        self.assertEqual((mine["signs"], mine["warnings"]), ({"bank.csv": {"out": "negative", "payments": 1, "refunds": 0, "chosen": False}},
                         ["bank.csv: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read as payments."]),
                         "the file's other sign is still there to flip to, and every amount isn't said to be negative")

    def test_zero_rows_are_left_out(self):
        files = self.write("Date,Paid to,Amount\n2026-03-02,Lakeside Clinic (fictional),40.00\n2026-03-03,Hospital visit (fictional),0.00\n")
        out = self.pc.parse(files)
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0])
        self.assertEqual(out["choice"], {"applied": {"all": True}, "read": 2, "kept": 1, "left_out": [{"n": 1, "what": "with an amount of zero"}]})
        self.assertEqual((out["choices"]["words"]["of"], out["choices"]["to"]), (1, "2026-03-02"), "nor counted among what's offered")
        self.assertEqual(self.pc.parse(files, choose={"all": False, "words": ["clinic"]})["choice"]["left_out"], [],
                         "a row of zero not chosen isn't said")

    def test_a_file_authors_marks_and_long_runs(self):
        """(finance 7) What a file's author can write: a payee of nothing but direction and zero-width marks is no payee,
        and a cell of 100,000 digits is kept as its last four, read in bounded time."""
        out = self.pc.parse(self.write("Date,Paid to,Amount,Memo\n2026-03-02,\u202e\u200b,40.00,\n2026-03-03,Lakeside Clinic (fictional),5.00,"
                                       + "4" * 100_000 + "\n"))
        self.assertEqual([(p["payee"], p["memo"]) for p in self.pays(out)], [("Lakeside Clinic (fictional)", "…4444")])
        self.assertEqual(out["warnings"], ["Skipped 1 row with no payee: p.csv line 2."])

    def test_a_number_clean_would_join_is_masked_in_every_field(self):
        """(fix round 1, I1) A number split by marks clean() takes out, or by runs of spaces, is masked all the same."""
        out = self.pc.parse(self.write("Date,Paid to,Amount,Paid with,Memo\n"
                                       "2026-03-02,CLINIC 4111\u200b1111\u200b1111\u200b1111,40.00,Visa 4111  1111  1111  1111,"
                                       "ACH 000\u2060123\u2060454\u2060471\n"))
        self.assertEqual([(p["payee"], p["account"], p["memo"]) for p in self.pays(out)], [("CLINIC …1111", "Visa …1111", "ACH …4471")])
        said = json.dumps(out, ensure_ascii=False)
        self.assertEqual([x for x in ("4111111111111111", "4111 1111 1111 1111", "000123454471") if x in said], [])

    def test_a_file_none_of_whose_rows_are_chosen_says_no_signs(self):
        """(fix round 1, M1) Read by words, a file with none of its rows chosen gets no signs line and no warning of them."""
        a = "Date,Paid to,Amount\n2026-03-02,Lakeside Clinic (fictional),-40.00\n2026-03-03,Lakeside Clinic (fictional),15.00\n2026-03-04,Harbor Market (fictional),-9.00\n"
        b = "Date,Paid to,Amount\n2026-03-02,Harbor Market (fictional),-86.20\n2026-03-03,Payroll Example Co (fictional),2500.00\n2026-03-04,Riverside Fuel (fictional),-38.40\n"
        files = {**self.write(a, "a.csv"), **self.write(b, "b.csv")}
        out = self.pc.parse(files, choose={"all": False, "words": ["clinic"]})
        self.assertEqual((sorted(out["signs"]), [w.split(":")[0] for w in out["warnings"]]), (["a.csv"], ["a.csv"]))
        self.assertEqual(sorted(self.pc.parse(files)["signs"]), ["a.csv", "b.csv"], "read whole, each says its signs")

    def test_files_that_overlap_are_counted_once(self):
        """Two files of one upload with payments in common: each once, as when they're uploaded one after the other; two
        copays of one day within a file stay two."""
        rows = "Date,Paid to,Amount\n2026-03-02,Lakeside Clinic (fictional),40.00\n2026-03-02,Lakeside Clinic (fictional),40.00\n"
        out = self.pc.parse({**self.write(rows, "a.csv"), **self.write(rows + "2026-04-02,Lakeside Clinic (fictional),25.00\n", "b.csv")})
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 40.0, 25.0])
        self.assertEqual(len({p["key"] for p in self.pays(out)}), 3)
        self.assertEqual((out["choice"]["read"], out["choice"]["kept"], out["choice"]["left_out"]), (5, 3, [{"n": 2, "what": "listed twice in the upload"}]))
        self.assertEqual(out["warnings"], ["Left out 2 payments that another file of this upload has too."])

    def test_contributions_are_no_payments(self):
        """An HSA's export with more contributions than payments: its payments are payments, the money put in is left out and
        said, and never decides which sign is money out; a clinic's deposit is a payment, and a row chosen by hand is kept."""
        head, paid = "Date,Description,Amount\n", "2026-02-03,Lakeside Clinic (fictional),{0}40.00\n2026-03-03,Corner Pharmacy (fictional),{0}10.00\n"
        for what in ("Employer contribution", "HSA deposit", "Deposit", "Payroll direct deposit"):
            rows = "".join(f"2026-0{m}-01,{what},150.00\n" for m in range(1, 7))
            for sign in ("-", ""):
                with self.subTest(what, sign=sign):
                    out = self.pc.parse(self.write(head + rows + paid.format(sign)))
                    self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 10.0])
                    self.assertEqual(out["choice"]["left_out"], [{"n": 6, "what": "that say contribution or deposit"}])
                    self.assertEqual(out["choices"]["total"], 8, "Change still offers them")
                    (w,) = [w for w in out["warnings"] if "contribution" in w]
                    self.assertTrue(w.startswith("Left out 6 rows that say contribution or deposit"), w)
        out = self.pc.parse(self.write("Date,Description,Amount,Transaction Type\n2026-01-01,Example Bank,150.00,Deposit\n2026-02-03,Lakeside Clinic (fictional),40.00,Debit\n"
                                       "2026-02-09,Lakeside Clinic (fictional) refund,15.00,Deposit\n"))
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, -15.0], "a deposit that is a refund is one")
        out = self.pc.parse(self.write(head + "2026-02-03,Deposit for a crown (fictional dentist),200.00\n2026-02-04,Lakeside Clinic (fictional),40.00\n"))
        self.assertEqual(([p["amount"] for p in self.pays(out)], out["warnings"]), ([200.0, 40.0], []))
        out = self.pc.parse(self.write(head + "2026-02-01,Employee contribution,150.00\n2026-02-05,Contribution correction,-150.00\n" + paid.format("-")))
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 10.0], "one taken back is no payment either")
        # a list made by hand: what a payment's memo or category says of it leaves it a payment
        for memo in ("Deposit", '"Deposit, HSA card"', "Patient contribution"):
            for col in ("Memo", "Category"):
                out = self.pc.parse(self.write(f"Date,Paid to,Amount,{col}\n2026-03-01,Bayview Surgery (fictional),500.00,{memo}\n2026-04-01,Bayview Surgery (fictional),300.00,Balance\n"))
                self.assertEqual(([p["amount"] for p in self.pays(out)], out["warnings"]), ([500.0, 300.0], []), (memo, col))
        out = self.pc.parse(self.write("Date,Description,Debit,Credit,Memo\n2026-02-01,Example Employer,,150.00,Contribution\n2026-02-03,Lakeside Clinic (fictional),40.00,,Deposit\n"))
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0], "its columns say it's money in")
        # an export that names them in another column, as its payments' sign says the others are money in
        for col, what in (("Category", "Employer contribution"), ("Memo", "Payroll contribution"), ("Type", "Contribution"), ("Category", "HSA deposit")):
            rows = "".join(f"2026-0{m}-01,Example Bank,150.00,{what}\n" for m in range(1, 7))
            for sign in ("negative", None):
                with self.subTest(col, what=what, chosen=sign):
                    out = self.pc.parse(self.write(f"Date,Description,Amount,{col}\n" + rows + paid.format("-").replace("\n", ",\n")), money_out=sign)
                    self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 10.0])
        with_refund = f"Date,Description,Amount,Category\n{rows}2026-02-03,Lakeside Clinic (fictional),-40.00,\n2026-02-09,Lakeside Clinic (fictional) refund,15.00,\n"
        self.assertEqual([p["amount"] for p in self.pays(self.pc.parse(self.write(with_refund)))], [40.0, -15.0])
        # a deposit that came back from whoever was paid it is a refund, by the file's sign or its own columns
        sign = "Date,Description,Amount,Memo\n2026-03-01,Bayview Surgery (fictional){a},-500.00,{b}\n2026-04-01,Bayview Surgery (fictional){c},500.00,{d}\n2026-04-03,Corner Pharmacy (fictional),-60.00,\n"
        cols = "Date,Description,Debit,Credit,Memo\n2026-03-01,Bayview Surgery (fictional){a},500.00,,{b}\n2026-04-01,Bayview Surgery (fictional){c},,500.00,{d}\n2026-04-03,Corner Pharmacy (fictional),60.00,,\n"
        for a, b, c, d in ((" deposit", "", " deposit", ""), (" deposit", "", " deposit returned", ""), ("", "Deposit", "", "Deposit reversed"),
                           ("", "", " deposit 0401", ""), ("", "", "", '"Deposit, HSA card"')):
            for form in (sign, cols):
                with self.subTest(c, memo=d, form=form[:35]):
                    out = self.pc.parse(self.write(form.format(a=a, b=b, c=c, d=d)))
                    self.assertEqual([p["amount"] for p in self.pays(out)], [500.0, -500.0, 60.0])
        # returned, with what was paid not in the file
        out = self.pc.parse(self.write(head + "2026-04-01,Bayview Surgery (fictional) deposit returned,500.00\n" + paid.format("-")))
        self.assertEqual([p["amount"] for p in self.pays(out)], [40.0, 10.0, -500.0])
        # a refund written negative says positive is money out, however few the rows
        out = self.pc.parse(self.write("Date,Paid to,Amount,Memo\n2026-03-01,Bayview Surgery (fictional),500.00,Deposit\n2026-04-01,Bayview Surgery (fictional),-20.00,Refund\n"))
        self.assertEqual([p["amount"] for p in self.pays(out)], [500.0, -20.0])
        for rows, want in (("500.00,Deposit|300.00,Deposit|-20.00,Refund", [500.0, 300.0, -20.0]), ("500.00,Deposit|-20.00,overcharged", [500.0, -20.0])):
            out = self.pc.parse(self.write("Date,Paid to,Amount,Memo\n" + "".join(f"2026-03-0{n},Bayview Surgery (fictional),{r}\n" for n, r in enumerate(rows.split("|"), 1))))
            self.assertEqual([p["amount"] for p in self.pays(out)], want)
        # money put in stays that where the bank it came through also took a fee
        for what in ("Contribution", "HSA deposit", "Deposit"):
            rows = "".join(f"2026-0{m}-01,Example Bank,150.00,{what}\n" for m in range(1, 7))
            with self.subTest("a fee", what=what):
                out = self.pc.parse(self.write("Date,Description,Amount,Category\n" + rows + "2026-02-02,Example Bank,-5.00,Fee\n" + paid.format("-").replace("\n", ",\n")))
                self.assertEqual([p["amount"] for p in self.pays(out)], [5.0, 40.0, 10.0])
        # an employer's or payroll's are never a payment for care, with no payment yet or taken back
        rows = "Date,Description,Amount,Category\n2026-01-01,Example Bank,150.00,Employer contribution\n"
        for more, want in (("", []), ("2026-01-09,Example Bank,-150.00,Employer contribution correction\n2026-02-03,Lakeside Clinic (fictional),-40.00,\n", [40.0])):
            self.assertEqual([p["amount"] for p in self.pays(self.pc.parse(self.write(rows + more)))], want)
        # a patient's contribution is what they paid, in a bank's file as in a list made by hand
        for what in ("Lakeside Clinic (fictional) patient contribution", "Patient's contribution, Lakeside Clinic (fictional)"):
            for sign in ("-", ""):
                out = self.pc.parse(self.write(f'{head}2026-03-01,"{what}",{sign}45.00\n2026-03-03,Corner Pharmacy (fictional),{sign}10.00\n'))
                self.assertEqual([p["amount"] for p in self.pays(out)], [45.0, 10.0], (what, sign))
        out = self.pc.parse(self.write(head + "2026-02-03,Patient contribution (fictional),20.00\n"), choose={"all": False, "words": ["contribution"]})
        self.assertEqual([p["amount"] for p in self.pays(out)], [20.0], "chosen by its words")

    def test_a_deposit_beside_other_rows(self):
        """Whether a deposit is a payment, money put into an account or a payee's money coming back, by the rows beside it;
        where they don't settle it, it counts as any other row does, and the review says so."""
        hand, bank, cols = "Date,Paid to,Amount,Memo\n", "Date,Description,Amount,Category\n", "Date,Description,Debit,Credit,Memo\n"
        care = "2026-02-03,Lakeside Clinic (fictional),-40.00,\n2026-03-03,Corner Pharmacy (fictional),-20.00,\n"
        cared = "2026-02-03,Lakeside Clinic (fictional),40.00,,\n2026-03-03,Lakeside Clinic (fictional),40.00,,\n"
        dated = lambda *rows: "".join(f"2026-0{n}-01,{r}\n" for n, r in enumerate(rows, 1))   # noqa: E731
        put = [f"Example Bank,150.00,{{}}\n2026-0{n}-28,Example Bank,-3.00,Fee" for n in range(1, 7)]
        put_cols = [f"Example Bank,,150.00,Deposit\n2026-0{n}-28,Example Bank,3.00,,Fee" for n in range(1, 7)]
        surgery, said = "Bayview Surgery (fictional)", "Counted {} as money paid back"
        for what, text, want, line in (
                ("return visits", hand + dated(f"{surgery},500.00,Surgery deposit", "Lakeside Clinic (fictional),40.00,Return visit", "Lakeside Clinic (fictional),30.00,Return visit"), 570.0, None),
                ("to be reimbursed", hand + dated(f"{surgery},500.00,Deposit", "Lakeside Clinic (fictional),45.00,to be reimbursed by HSA"), 545.0, None),
                ("a refund written negative", hand + dated(f"{surgery},500.00,Deposit", "Harbor Rental (fictional),-20.00,Refund"), 480.0, None),
                ("two deposits and a correction", hand + dated(f"{surgery},500.00,Deposit", "Harbor Rental (fictional),300.00,Deposit", f"{surgery},-20.00,overcharged"), 780.0, None),
                *((f"reimbursements from an HSA, {w}", bank + dated(*[f"Example Bank,150.00,{w}"] * 6, "Lakeside Clinic (fictional),-40.00,Reimbursement", "Corner Pharmacy (fictional),-40.00,Reimbursement"), 80.0, "Left out 6 rows")
                  for w in ("Contribution", "Payroll contribution", "Deposit")),
                ("a monthly fee", bank + dated(*[x.format("Deposit") for x in put]) + care, 78.0, "Left out 6 rows"),
                ("a monthly fee, nobody else paid", bank + dated(*[x.format("Contribution") for x in put]), 18.0, "Left out 6 rows"),
                ("a monthly fee, in columns", cols + dated(*put_cols) + cared, 98.0, "Left out 6 rows"),
                ("back in two parts", bank + dated(f"{surgery} deposit,-500.00,", f"{surgery} deposit,300.00,", f"{surgery} deposit,200.00,") + care, 60.0, said.format("2 deposits")),
                ("back in two parts, in columns", cols + dated(f"{surgery} deposit,500.00,,", f"{surgery} deposit,,300.00,", f"{surgery} deposit,,200.00,") + cared, 80.0, said.format("2 deposits")),
                ("back, paid the year before", bank + dated(f"{surgery},-300.00,Balance", f"{surgery},500.00,Deposit") + care, -140.0, said.format("1 deposit"))):
            with self.subTest(what):
                out = self.pc.parse(self.write(text))
                self.assertEqual(round(sum(p["amount"] for p in self.pays(out)), 2), want)
                lines = [w for w in out["warnings"] if w.startswith(("Left out", "Counted"))]
                self.assertEqual([w[:len(line or "")] for w in lines], [line] if line else [], out["warnings"])

    def test_nothing_chosen_is_no_refusal(self):
        out = self.pc.parse(self.write(self.CATS), choose={"all": False, "words": []})
        self.assertEqual((self.pays(out), out["choice"]["kept"], out["choice"]["read"]), ([], 0, 5))
        with self.assertRaises(ValueError) as e:
            self.pc.parse(self.write("Date,Paid to,Amount\nnot a day,Lakeside Clinic (fictional),1.00\n", "none.csv"))
        self.assertTrue(str(e.exception).startswith("No payments could be read from the spreadsheet."), e.exception)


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

    def test_ofx_row_with_such_a_day_or_amount_is_left_out(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-pay-")
        self.addCleanup(shutil.rmtree, tmp, True)
        rows = "".join(ROW.format(d=d, a=a, f=f"N{i}", n="LAKESIDE CLINIC", m="") for i, (d, a) in enumerate((
            ("٢٠٢٦١٠٠٢", "-40.00"), ("20261002", "-٤٠.00"), ("20261002", "-40.00"))))
        p = os.path.join(tmp, "s.ofx")
        with open(p, "w", encoding="utf-8") as f:
            f.write(SGML_HEAD.replace("ENCODING:USASCII", "ENCODING:UTF-8") + ONE.format(rows=rows))
        out = reg.get("payments-ofx").parse({"s.ofx": p}, choose={"words": ["clinic"]})
        self.assertEqual(([x["d"] for x in out["data"]["outOfPocket"]["payments"]], out["choices"]["total"]), (["2026-10-02"], 3))
        said = " ".join(out["warnings"])
        self.assertIn("with a date that couldn't be read", said)
        self.assertIn("with an amount that couldn't be read", said)

    def test_qif_row_with_such_a_day_or_amount_is_left_out(self):
        tmp = tempfile.mkdtemp(prefix="sanguity-pay-")
        self.addCleanup(shutil.rmtree, tmp, True)
        body = "!Type:Bank\n" + qrec("\u0663/\u0662'\u0662\u0666", "-40.00", "LAKESIDE CLINIC") + qrec("3/20'26", "-\u0664\u0660.00", "LAKESIDE CLINIC") \
            + qrec("3/20'26", "-40.00", "LAKESIDE CLINIC")
        out = reg.get("payments-qif").parse({"s.qif": qif_file(tmp, body)}, choose={"words": ["clinic"]})
        self.assertEqual(([x["d"] for x in out["data"]["outOfPocket"]["payments"]], out["choices"]["total"]), (["2026-03-20"], 3))
        said = " ".join(out["warnings"])
        self.assertIn("with a date that couldn't be read", said)
        self.assertIn("with an amount that couldn't be read", said)

    def test_the_first_reads_span_ignores_such_days(self):
        out = pay.choices(2, [self.ARABIC_DAY, "2026-03-05"], [])
        self.assertEqual((out["from"], out["to"]), ("2026-03-05", "2026-03-05"))


class PageWords(unittest.TestCase):
    """(finance 6, #1164) sgChoiceSaid and sgLeftOut in www/js/util-app.js, shared by the review and Settings."""
    def run_js(self, expr):
        import subprocess
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            src = f.read()
        a = re.search(r"const SG_CHOICE_SAY = .*?function sgChoiceSaid\([^)]*\) \{.*?\n\}", src, re.S)
        b = re.search(r"const SG_LEFT_ONE = .*?function sgLeftOut\([^)]*\) \{.*?\n\}", src, re.S)
        self.assertTrue(a and b, "sgChoiceSaid / sgLeftOut not found in www/js/util-app.js")
        code = a.group(0) + "\n" + b.group(0) + f"\nconsole.log(JSON.stringify({expr}));\n"
        r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_a_choice_said(self):
        ff = [{ "key": "categories", "label": "Categories", "items": [{"name": "Medical"}, {"name": "Pharmacy"}, {"name": "Rent"}] },
              { "key": "tags", "label": "Tags", "items": [{"name": "HSA"}] }]
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'categories': ['Medical', 'Pharmacy'], 'tags': ['HSA']})}, {json.dumps(ff)})"),
                         "categories Medical, Pharmacy; tag HSA")
        ofx = [{"key": "whole", "label": "Accounts where every payment is care", "items": [{"name": "a1", "label": "Card …0921"}]}]
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'whole': ['a1'], 'words': ['pharmacy']})}, {json.dumps(ofx)})"),
                         "every payment from Card …0921; word pharmacy")
        qif = [{"key": "categories", "label": "Categories", "items": [{"name": "Medical", "label": "Medical and its subcategories"}]}]
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'categories': ['Medical']})}, {json.dumps(qif)})"),
                         "category Medical and its subcategories")
        dates = [{"key": "dates", "label": "Dates such as 4/1/2026 mean", "items": [{"name": "month first", "label": "1 April 2026, month first"}]}]
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'dates': ['month first']})}, {json.dumps(dates)})"),
                         "dates such as 4/1/2026 mean 1 April 2026, month first")
        self.assertEqual(self.run_js("sgChoiceSaid({}, [])"), "")
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'codes': True})}, [])"),
                         "merchants whose code says health care")
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'whole': ['a1'], 'words': ['pharmacy'], 'codes': True})}, {json.dumps(ofx)})"),
                         "every payment from Card …0921; word pharmacy; merchants whose code says health care")
        self.assertEqual(self.run_js(f"sgChoiceSaid({json.dumps({'codes': False})}, [])"), "")

    def editor(self, script):
        """What `script` logs, with paymentChoicesEditor (www/js/settings.js) run in node on a small stand-in for the DOM."""
        import subprocess
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            util_app = f.read()
        with open(os.path.join(ROOT, "www", "js", "settings.js"), encoding="utf-8") as f:
            settings_js = f.read()
        said = re.search(r"const SG_CHOICE_SAY = .*?function sgChoiceSaid\([^)]*\) \{.*?\n\}", util_app, re.S)
        ed = re.search(r"function paymentChoicesEditor\([^)]*\) \{.*?\n\}", settings_js, re.S)
        self.assertTrue(said and ed, "sgChoiceSaid / paymentChoicesEditor not found")
        kinds = {
            "ofx": {"label": "OFX or QFX", "lists": {"whole": "Accounts where every payment is care"},
                    "flags": {"codes": "Merchants whose code says health care"}, "words": "Payees with these words"},
            "firefly": {"label": "Firefly III", "lists": {"categories": "Categories"},
                        "flags": {"deposits": "Count deposits in these as refunds"}, "words": None},
        }
        code = f"""
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
function mkNode(tag, attrs = {{}}, ...kids) {{
  const n = {{
    tag, attrs: {{}}, children: [], parent: null, hidden: false, checked: false, value: "", textContent: "",
    className: "", listeners: {{}},
    setAttribute(k, v) {{ this.attrs[k] = String(v); }},
    getAttribute(k) {{ return k in this.attrs ? this.attrs[k] : null; }},
    append(...xs) {{
      for (const x of xs.flat()) {{
        if (x == null || x === false) continue;
        const c = typeof x === "string" ? {{tag: "#text", textContent: x, children: []}} : x;
        if (c.parent) c.parent.children.splice(c.parent.children.indexOf(c), 1);
        c.parent = this;
        this.children.push(c);
      }}
    }},
    replaceChildren(...xs) {{ this.children = []; this.append(...xs); }},
    remove() {{ if (!this.parent) return; const i = this.parent.children.indexOf(this); if (i >= 0) this.parent.children.splice(i, 1); this.parent = null; }},
    insertBefore(x, ref) {{
      if (x.parent) x.remove();
      x.parent = this;
      const i = ref ? this.children.indexOf(ref) : -1;
      if (i >= 0) this.children.splice(i, 0, x); else this.children.push(x);
    }},
    get nextElementSibling() {{
      if (!this.parent) return null;
      const i = this.parent.children.indexOf(this);
      return i >= 0 ? this.parent.children[i + 1] || null : null;
    }},
    focus() {{}},
    addEventListener(ev, fn) {{ (this.listeners[ev] ||= []).push(fn); }},
    querySelectorAll(sel) {{
      const out = [];
      const match = x => {{
        if (sel.startsWith(".")) return (x.className || "").split(/\\s+/).includes(sel.slice(1));
        return sel.split(",").map(s => s.trim()).includes(x.tag);
      }};
      const walk = x => {{ for (const c of x.children || []) {{ if (match(c)) out.push(c); walk(c); }} }};
      walk(this);
      return out;
    }},
    querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }},
  }};
  for (const [k, v] of Object.entries(attrs || {{}})) {{
    if (v == null || v === false) continue;
    if (k === "text") n.textContent = String(v);
    else if (k === "class") n.className = v;
    else if (k === "checked") n.checked = !!v;
    else if (k === "value") n.value = String(v);
    else if (k.startsWith("on")) n.listeners[k.slice(2)] = [v];
    else n.attrs[k] = String(v);
  }}
  n.append(...kids);
  return n;
}}
const el = mkNode;
const editSaid = (msg, text) => {{ msg.textContent = String(text); }};
{said.group(0)}
{ed.group(0)}
const ST = {{choices: {json.dumps(kinds)}}};
const textOf = n => (n.textContent || "") + (n.children || []).map(textOf).join("");
const run = val => {{
  let dirty = 0;
  const ed = paymentChoicesEditor(val, () => {{ dirty++; }}, false, ST);
  return {{ed, node: ed.node, dirty: () => dirty, line: () => textOf(ed.node.querySelector(".set-paychoice-line")),
    open() {{ const b = ed.node.querySelector(".set-pc-change"); (b.onclick || b.listeners.click[0])(); }},
    press(label) {{ ed.node.querySelectorAll("button").find(b => b.attrs["aria-label"] === label).listeners.click[0](); }},
    type(text) {{ const i = ed.node.querySelectorAll("input").find(i => i.attrs.type === "text"); i.value = text; i.listeners.input[0](); }},
    checks() {{ return ed.node.querySelectorAll("input").filter(i => i.attrs.type === "checkbox"); }},
    toggle(i) {{ i.checked = !i.checked; if (i.onchange) i.onchange(); (i.listeners.change || []).forEach(fn => fn()); }},
  }};
}};
{script}
"""
        r = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_payment_choices_editor_codes_switch(self):
        """(finance 6, #1164) An OFX choice by merchant codes alone is kept and described, and opening Change without
        toggling a switch never writes that switch into the saved choice."""
        out = self.editor("""
const c1 = run({ofx: {codes: true}});
const c1Line = c1.line();
c1.open();
const c1Kept = c1.ed.get();
const c1Box = c1.checks()[0];
c1.toggle(c1Box);
const c1DroppedLine = c1.line();
const c1Dropped = c1.ed.get();

const origNoSwitch = {ofx: {whole: ["a1"], labels: ["a1 Card …0921"]}};
const c2 = run(origNoSwitch);
c2.open();
const c2Untouched = c2.ed.get() === origNoSwitch;
const c2Boxes = c2.checks();
c2.toggle(c2Boxes[1]);
const c2Off = c2.ed.get();
c2.toggle(c2Boxes[1]);
const c2On = c2.ed.get();
const c2OnLine = c2.line();

const origFf = {firefly: {categories: ["Medical"]}};
const c3 = run(origFf);
c3.open();
const c3Untouched = c3.ed.get() === origFf;

console.log(JSON.stringify({c1Line, c1Kept, c1DroppedLine, c1Dropped, c2Untouched, c2Off, c2On, c2OnLine, c3Untouched}));
""")
        self.assertEqual(out["c1Line"], "OFX or QFX: merchants whose code says health care")
        self.assertEqual(out["c1Kept"], {"ofx": {"codes": True}})
        self.assertEqual(out["c1DroppedLine"], "OFX or QFX: nothing chosen")
        self.assertEqual(out["c1Dropped"], {})
        self.assertTrue(out["c2Untouched"], "untouched OFX form must not add codes or mark changed")
        self.assertEqual(out["c2Off"]["ofx"]["codes"], False)
        self.assertEqual(out["c2On"]["ofx"]["codes"], True)
        self.assertIn("merchants whose code says health care", out["c2OnLine"])
        self.assertTrue(out["c3Untouched"], "untouched Firefly form must not add deposits or mark changed")

    def test_payment_choices_editor_every_mix(self):
        """(#1164) Every mix of accounts, words and the codes switch: Change opened and nothing touched keeps the choice
        as it was, an empty one too; with the accounts and words then taken out, what's saved is what the line says, a
        ticked switch counted; a word typed is saved with the switches as they show."""
        out = self.editor("""
const rows = [];
for (const whole of [null, [], ["a1"]]) for (const words of [null, ["pharmacy"]]) for (const codes of [null, true, false]) {
  const choice = {};
  if (whole) choice.whole = whole;
  if (words) choice.words = words;
  if (codes != null) choice.codes = codes;
  const val = {ofx: choice}, open = () => { const c = run(val); c.open(); return c; };
  const kept = open().ed.get() === val;
  const c = open();
  const taken = !!((whole || []).length || words);
  if ((whole || []).length) c.toggle(c.checks()[0]);
  if (words) c.press("Remove pharmacy");
  const typed = open();
  typed.type("Dental");
  rows.push({name: JSON.stringify(choice), ticked: codes !== false, kept, taken, line: c.line(), saved: c.ed.get(),
    typedCodes: typed.ed.get().ofx.codes, typedWords: typed.ed.get().ofx.words, typedLine: typed.line(), had: words || []});
}
console.log(JSON.stringify(rows));
""")
        self.assertEqual(len(out), 18)
        for r in out:
            with self.subTest(choice=r["name"]):
                self.assertTrue(r["kept"], "opened and untouched: as it was")
                if r["taken"]:
                    self.assertEqual(r["line"], "OFX or QFX: " + ("merchants whose code says health care" if r["ticked"] else "nothing chosen"))
                    self.assertEqual((r["saved"].get("ofx") or {}).get("codes"), True if r["ticked"] else None)
                    self.assertEqual("ofx" in r["saved"], r["ticked"], "saved when the line says something is chosen")
                self.assertEqual((r["typedCodes"], r["typedWords"]), (r["ticked"], [*r["had"], "dental"]))
                self.assertEqual("merchants whose code" in r["typedLine"], r["ticked"])

    def test_left_out_said(self):
        cases = [
            ([{"n": 1, "what": "transfers"}, {"n": 1, "what": "balance entries"}, {"n": 1, "what": "in another currency"}],
             "1 transfer, 1 balance entry and 1 in another currency"),
            ([{"n": 1, "what": "transfers"}, {"n": 3, "what": "fees and interest"}],
             "1 transfer and 3 fees and interest"),
            ([{"n": 1, "what": "fees and interest"}], "1 fee or interest charge"),
            ([{"n": 3, "what": "transfers"}, {"n": 1, "what": "with no category"}],
             "3 transfers and 1 with no category"),
            ([], ""),
        ]
        for given, want in cases:
            with self.subTest(given=given):
                self.assertEqual(self.run_js(f"sgLeftOut({json.dumps(given)})"), want)


if __name__ == "__main__":
    unittest.main(verbosity=2)
