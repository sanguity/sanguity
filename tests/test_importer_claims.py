#!/usr/bin/env python3
"""Tests for the insurer claims importers: UHC and BCBS claims.json (server/importers/claims_uhc.py, claims_bcbs.py)
and the generic EOB spreadsheet (claims_csv.py), on the fictional uploads in tests/fixtures/importers/{uhc,bcbs,
claims-csv}/ and files written on the fly.

The UHC and BCBS importers are build.py's claims readers moved into plug-ins (build.py now reads claims through
them), so `SameAsBuild` runs build.py on
the same claims.json files (through a sources.json in a temporary folder) and compares the claim events, their
details and the Costs rows. Allowed differences: event ids, source keys, document links (none here), the `visit`
hint each claim detail gains, and the one place build.py looks beyond the claims: a facility bill inside a hospital
stay from another source is "Hospital stay (facility)" in the build and "Hospital outpatient (facility)" in an
import of the claims alone, with `visit.facility` set so a later step can re-file it.

  python -m unittest tests/test_importer_claims.py -v
"""
import itertools, json, os, shutil, subprocess, sys, tempfile, time, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
IMP = os.path.join(FIXTURES, "importers")
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers.common import Check   # noqa: E402
from server.importers import _claims, claims_bcbs, claims_csv, claims_uhc, csv_labs, payments_csv   # noqa: E402

INSURERS = {"uhc": "UnitedHealthcare", "bcbs": "Blue Cross Blue Shield"}


def fixture(name, case):
    return reg.files_in(os.path.join(IMP, name, case))


class Written(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sanguity-claims-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, rel, text, encoding="utf-8"):
        path = os.path.join(self.dir, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding=encoding, newline="") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))
        return {rel: path}


# ------------------------------------------------------------------ the same results as build.py
class SameAsBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.path.exists(os.path.join(ROOT, "corrections.json")):
            raise unittest.SkipTest("a corrections.json next to build.py changes its output")
        with tempfile.TemporaryDirectory() as d:
            conf = {"root": FIXTURES,
                    "primary": {"dir": "build/mychart-*", "org": "Example Health System"},
                    "claims": [{"format": f, "dir": f"importers/{f}/member-export", "insurer": ins} for f, ins in INSURERS.items()]}
            with open(os.path.join(d, "sources.json"), "w", encoding="utf-8") as f:
                json.dump(conf, f)
            out = os.path.join(d, "data.json")
            env = {k: v for k, v in os.environ.items() if k != "RECORDS_ROOT"}
            subprocess.run([sys.executable, "-I", os.path.join(ROOT, "build.py"), "--config", os.path.join(d, "sources.json"),
                            "--out", out], check=True, stdout=subprocess.DEVNULL, env=env)
            with open(out, encoding="utf-8") as f:
                cls.build = json.load(f)

    def built(self, insurer):
        """(events, details, costs) for one insurer's claims in the build, ids renumbered 1.. in timeline order."""
        b = self.build
        evs = [e for e in b["events"] if e["k"] in ("claim", "rx") and b["details"][str(e["id"])]["insurer"] == insurer]
        new = {e["id"]: n for n, e in enumerate(sorted(evs, key=lambda e: e["id"]), 1)}   # creation order, like the importer
        events = [{**e, "id": new[e["id"]]} for e in evs]
        details = {new[e["id"]]: b["details"][str(e["id"])] for e in evs}
        costs = [{**c, "id": new[c["id"]]} for c in b["costs"] if c["id"] in new]
        return events, details, costs

    def compare(self, mod):
        insurer = INSURERS[mod.NAME]
        out = mod.parse(fixture(mod.NAME, "member-export"))
        self.assertEqual(out["warnings"], [])
        data = json.loads(json.dumps(out["data"]))   # as stored: detail keys become strings
        events, details, costs = self.built(insurer)
        self.assertTrue(events and len(events) == len(data["events"]))
        for e in data["events"]:
            self.assertTrue(e.pop("key").startswith(mod.NAME + ":"))
        self.assertEqual(data["events"], events)
        hints = {int(k): d.pop("visit") for k, d in data["details"].items()}
        self.assertEqual({int(k): d for k, d in data["details"].items()}, details)
        for i, h in hints.items():   # the key-based hint for a later link to visits: date and provider
            self.assertEqual(h["date"], next(e["t"][:10] for e in events if e["id"] == i))
            if details[i].get("provider"):
                self.assertEqual(h["provider"], details[i]["provider"])
        moved = [(b, g) for b, g in zip(costs, data["costs"]) if b != g]
        for b, g in moved:   # the only allowed difference: a facility bill during another source's hospital stay
            self.assertEqual((b["cat"], g["cat"]), ("Hospital stay (facility)", "Hospital outpatient (facility)"))
            self.assertEqual({**b, "cat": ""}, {**g, "cat": ""})
            self.assertTrue(hints[g["id"]].get("facility"))
            self.assertTrue(any(e["k"] == "stay" and e["t"][:10] <= g["d"] <= e["end"][:10] for e in self.build["events"]))
        return data, moved

    def test_uhc(self):
        data, moved = self.compare(claims_uhc)
        self.assertEqual([c["d"] for _, c in moved], ["2026-03-03"])   # the fixture's one claim inside a stay
        cats = {c["title"]: c["cat"] for c in data["costs"]}
        self.assertEqual(cats["OFFICE O/P EST MOD 30 MIN"], "Doctor visits")
        self.assertEqual(cats["PET IMAGE W/CT SKULL-THIGH"], "Imaging & tests")
        self.assertEqual(cats["Ondansetron 8mg tablet"], "Pharmacy")
        denied = next(c for c in data["costs"] if c["status"] == "DENIED")
        self.assertEqual((denied["owe"], denied["paid"]), (2150.0, 0.0))

    def test_bcbs(self):
        data, moved = self.compare(claims_bcbs)
        self.assertEqual(moved, [])
        denied = next(c for c in data["costs"] if c["status"] == "DENIED")
        self.assertEqual((denied["cat"], denied["title"]), ("Physical therapy", "Therapeutic exercises"))
        self.assertIn("· denied", next(e["sub"] for e in data["events"] if e["id"] == denied["id"]))


# ------------------------------------------------------------------ UHC and BCBS details
class Insurers(Written):
    def test_detect_only_own_format(self):
        uhc, bcbs = fixture("uhc", "member-export"), fixture("bcbs", "member-export")
        self.assertGreaterEqual(claims_uhc.detect(uhc), 0.9)
        self.assertEqual(claims_bcbs.detect(uhc), 0.0)
        self.assertGreaterEqual(claims_bcbs.detect(bcbs), 0.9)
        self.assertEqual(claims_uhc.detect(bcbs), 0.0)
        self.assertEqual(claims_uhc.detect(fixture("sanguity", "export")), 0.0)

    def test_insurer_name(self):
        out = claims_bcbs.parse(fixture("bcbs", "member-export"), insurer="BCBS Nebraska")
        self.assertEqual({c["ins"] for c in out["data"]["costs"]}, {"BCBS Nebraska"})

    def test_deductible_where_the_file_gives_it(self):
        """#1163: UHC's balance or its lines' adjudication, BCBS's claim or its lines: the part toward the deductible
        is the Costs row's ded; a claim that says none has none (not 0)"""
        with open(fixture("uhc", "member-export")["claims.json"], encoding="utf-8") as f:
            uhc = json.load(f)
        uhc["list"][0]["balance"]["deductible"] = {"value": "25.00"}
        out = claims_uhc.parse(self.write("claims.json", uhc))["data"]["costs"]
        self.assertEqual(out[0].get("ded"), 25.0)
        self.assertTrue(all("ded" not in c for c in out[1:]), "no deductible part said, none kept")
        with open(fixture("bcbs", "member-export")["claims.json"], encoding="utf-8") as f:
            bcbs = json.load(f)
        first = next(iter(bcbs["details"].values()))
        for ln in first["serviceLines"]:
            ln["deductibleAmount"] = 10.0
        out = claims_bcbs.parse(self.write("claims.json", bcbs))["data"]["costs"]
        self.assertEqual(sorted(c.get("ded") for c in out if "ded" in c), [round(10.0 * len(first["serviceLines"]), 2)])

    def test_no_date_and_repeats_warn(self):
        files = self.write("claims.json", {"details": {
            "a": {"claimId": "X1", "serviceFromDate": "2026-01-02", "billedChargeAmount": 1, "memberPayableAmount": 1},
            "b": {"claimId": "X1", "serviceFromDate": "2026-01-02", "billedChargeAmount": 1, "memberPayableAmount": 1},
            "c": {"claimId": "X1", "serviceFromDate": "2026-01-09", "billedChargeAmount": 1, "memberPayableAmount": 1},
            "d": {"claimId": "X2", "billedChargeAmount": 5, "memberPayableAmount": 5}}})
        out = claims_bcbs.parse(files)
        self.assertEqual(reg.check(out, files), [])
        self.assertEqual([e["key"] for e in out["data"]["events"]], ["bcbs:id:a", "bcbs:id:b", "bcbs:X1|2026-01-09"])
        self.assertEqual(out["warnings"], ["1 claim had no service date and was left out."])

    def test_an_impossible_date_is_said_once_not_also_as_no_date(self):   # review of #1360
        out = claims_bcbs.parse(self.write("claims.json", {"details": {
            "a": {"claimId": "X1", "serviceFromDate": "2026-01-02", "billedChargeAmount": 1, "memberPayableAmount": 1},
            "b": {"claimId": "X2", "serviceFromDate": "2026-02-30", "billedChargeAmount": 1, "memberPayableAmount": 1},
            "c": {"claimId": "X3", "billedChargeAmount": 5, "memberPayableAmount": 5}}}))
        self.assertEqual(len([w for w in out["warnings"] if "exist on the calendar" in w]), 1, out["warnings"])
        self.assertEqual([w for w in out["warnings"] if "no service date" in w], ["1 claim had no service date and was left out."])
        out = claims_uhc.parse(self.write("claims.json", {"list": [
            {"claimKey": "k1", "claimId": "U1", "serviceDate": "2026-02-30", "claimStatus": "PROCESSED", "balance": {"patientResponsibility": 1}},
            {"claimKey": "k2", "claimId": "U2", "serviceDate": "2026-01-02", "claimStatus": "PROCESSED", "balance": {"patientResponsibility": 1}}], "details": {}}))
        self.assertEqual(len([w for w in out["warnings"] if "exist on the calendar" in w]), 1, out["warnings"])
        self.assertFalse([w for w in out["warnings"] if "no service date" in w], out["warnings"])

    def test_an_amount_past_the_largest_number(self):   # final review of batch 2
        """An amount written as a 400-digit whole number failed the whole import with a message of no help; it reads
        as no amount, as Infinity written out does, and the claim's other amounts are kept."""
        out = claims_bcbs.parse(self.write("claims.json", {"details": {
            "a": {"claimId": "X1", "serviceFromDate": "2026-01-02", "billedChargeAmount": 10 ** 400, "memberPayableAmount": 12.5,
                  "bcbsnePaidAmount": -10 ** 400}}}))
        (row,) = out["data"]["costs"]
        self.assertEqual((row["billed"], row["paid"], row["owe"]), (0.0, 0.0, 12.5))
        self.assertEqual(_claims.money({"value": 10 ** 400}), 0.0)

    def test_an_amount_written_as_text(self):
        """An insurer's file may write an amount as text, "$1,250.00": it's read, and one that can't be is said, not $0 in silence."""
        def bcbs(*v):
            out = claims_bcbs.parse(self.write("claims.json", {"details": {"a": {"claimId": "X1", "serviceFromDate": "2026-01-02", **dict(
                zip(("billedChargeAmount", "bcbsnePaidAmount", "memberPayableAmount"), v))}}}))
            return [out["data"]["costs"][0][k] for k in ("billed", "paid", "owe")], out["warnings"]
        self.assertEqual(bcbs("$1,250.00", "1,000", "-$12.50"), ([1250.0, 1000.0, -12.5], []))
        self.assertEqual(bcbs("1,000.00", "($5.00)", "$ 12"), ([1000.0, -5.0, 12.0], []))
        self.assertEqual(bcbs("", "-", "N/A"), ([0.0, 0.0, 0.0], []))
        self.assertEqual(bcbs(100, "see letter", 12.5), ([100.0, 0.0, 12.5], ["1 amount in the file couldn't be read, so it counts as $0."]))
        uhc = claims_uhc.parse(self.write("claims.json", {"list": [{"claimKey": "k2", "claimId": "U2", "serviceDate": "2026-01-02", "claimStatus": "PROCESSED",
              "balance": {"patientResponsibility": {"value": "$1,142.00"}, "totalBilledAmount": "$2,000", "healthPlanPays": "1,2,3"}}], "details": {}}))
        self.assertEqual([uhc["data"]["costs"][0][k] for k in ("billed", "paid", "owe")], [2000.0, 0.0, 1142.0])
        self.assertEqual(uhc["warnings"], ["1 amount in the file couldn't be read, so it counts as $0."])
        self.assertIsInstance(uhc["warnings"][0], Check, "shown open in the review: the claim's amounts are to be checked")

    def test_an_amount_too_large_to_be_one(self):   # release 0.3.0 security pass
        """An amount past common.MAX_MONEY ($1,000,000,000,000) was read as 0.0, so a claim billed 1e308 looked fully
        covered, unsaid: it is left out (None) and the import says so; the claim's other amounts are kept."""
        out = claims_bcbs.parse(self.write("claims.json", {"details": {
            "a": {"claimId": "X1", "serviceFromDate": "2026-01-02", "billedChargeAmount": 1e308, "memberPayableAmount": 12.5,
                  "bcbsnePaidAmount": 0}}}))
        (row,) = out["data"]["costs"]
        self.assertEqual((row["billed"], row["paid"], row["owe"]), (None, 0.0, 12.5))
        self.assertTrue([w for w in out["warnings"] if "too large" in w], out["warnings"])
        out = claims_uhc.parse(self.write("claims.json", {"list": [
            {"claimKey": "k2", "claimId": "U2", "serviceDate": "2026-01-02", "claimStatus": "PROCESSED",
             "balance": {"patientResponsibility": "2000000000000", "totalBilledAmount": 40}}], "details": {}}))
        (row,) = out["data"]["costs"]
        self.assertEqual((row["billed"], row["owe"]), (40.0, None))
        self.assertTrue([w for w in out["warnings"] if "too large" in w], out["warnings"])
        self.assertEqual((_claims.money(1e308), _claims.money(-1e13), _claims.money(MAX := 1e12)), (None, None, MAX))

    def test_unreadable(self):
        files = self.write("claims.json", '{"list": [{"claimKey": "k", "patientResponsibility": 1}')
        with self.assertRaisesRegex(ValueError, "isn't readable JSON"):
            claims_uhc.parse(files)
        with self.assertRaisesRegex(ValueError, "no UnitedHealthcare claims"):
            claims_uhc.parse(self.write("other.json", {"hello": 1}))

    def test_keys_stable(self):
        a = claims_uhc.parse(fixture("uhc", "member-export"))
        b = claims_uhc.parse(fixture("uhc", "member-export"))
        self.assertEqual([e["key"] for e in a["data"]["events"]], [e["key"] for e in b["data"]["events"]])
        self.assertIn("uhc:UH26091500033", [e["key"] for e in a["data"]["events"]])


class VisitLink(unittest.TestCase):
    """Within one import a facility bill on a stay's day is a stay's, as in build.py; otherwise the hint says how to link."""

    LINES = [{"code": "00120", "desc": "Room and board", "billed": 100}, {"code": "00250", "desc": "Pharmacy", "billed": 50}]

    def test_stay_in_same_import(self):
        stay = [{"k": "stay", "t": "2026-03-01T00:00:00", "end": "2026-03-05T23:59:00"}]
        self.assertEqual(_claims.care_category("medical", "", self.LINES, "", "2026-03-03", stay), "Hospital stay (facility)")
        self.assertEqual(_claims.care_category("medical", "", self.LINES, "", "2026-03-07", stay), "Hospital outpatient (facility)")

    def test_hint(self):
        out = claims_uhc.parse(fixture("uhc", "member-export"))
        stay_claim = next(e for e in out["data"]["events"] if e["t"].startswith("2026-03-03"))
        self.assertEqual(out["data"]["details"][stay_claim["id"]]["visit"],
                         {"date": "2026-03-03", "end": "2026-03-05", "provider": "NORTHFIELD GENERAL HOSPITAL", "facility": True})


# ------------------------------------------------------------------ the generic spreadsheet
class Spreadsheet(Written):
    def test_detect_against_labs(self):
        for case in sorted(os.listdir(os.path.join(IMP, "csv"))):   # lab spreadsheets: the lab importer wins
            if not os.path.isdir(os.path.join(IMP, "csv", case)):
                continue
            with self.subTest(case):
                files = fixture("csv", case)
                self.assertLess(claims_csv.detect(files), 0.2)
                self.assertEqual(reg.match(files)["importer"].NAME, "csv")
        for name in os.listdir(os.path.join(FIXTURES, "csv")):
            with self.subTest(name):
                self.assertLess(claims_csv.detect({name: os.path.join(FIXTURES, "csv", name)}), 0.2)
        claims = fixture("claims-csv", "eob")   # a claims spreadsheet: the claims importer wins
        self.assertGreater(claims_csv.detect(claims), csv_labs.detect(claims))
        self.assertEqual(reg.match(claims)["importer"].NAME, "claims-csv")

    def test_lab_sheet_with_provider_and_description(self):
        files = self.write("labs.csv", "Date,Description,Result,Units,Provider\n2026-01-02,Hemoglobin,13.1,g/dL,Valley Lab\n")
        self.assertEqual(reg.match(files)["importer"].NAME, "csv")
        self.assertEqual(claims_csv.detect(files), 0.0)

    def test_fixture(self):
        out = claims_csv.parse(fixture("claims-csv", "eob"))
        costs = out["data"]["costs"]
        self.assertEqual(len(costs), 5)
        lab = next(c for c in costs if c["prov"] == "Valley Reference Laboratory")   # two rows, one claim
        self.assertEqual((lab["billed"], lab["paid"], lab["owe"], lab["cat"]), (200.0, 92.38, 17.45, "Lab & pathology"))
        denied = next(c for c in costs if c["status"] == "Denied")
        self.assertEqual((denied["owe"], denied["cat"]), (1840.0, "Imaging & tests"))
        rx = next(c for c in costs if c["kind"] == "pharmacy")
        self.assertEqual((rx["title"], rx["cat"]), ("Ondansetron 8mg tablet", "Pharmacy"))
        self.assertEqual([e["k"] for e in out["data"]["events"]], ["claim", "claim", "claim", "rx", "claim"])
        self.assertTrue(out["data"]["events"][-1]["key"].startswith("claims-csv:h:"))

    def test_mapping(self):
        text = "When,Who,Charged,Covered,Mine\n2026-04-01,Dr. Rowan Pike,200.00,150.00,50.00\n"
        files = self.write("eob.csv", text)
        self.assertEqual(claims_csv.detect(files), 0.0)
        with self.assertRaisesRegex(ValueError, "has no column for the date of service, the provider, what the plan paid and what you owe"):
            claims_csv.parse(files)
        by_name = claims_csv.parse(files, mapping={"date": "When", "provider": "Who", "billed": "Charged", "paid": "Covered", "owe": "Mine"})
        by_index = claims_csv.parse(files, mapping={"date": 0, "provider": 1, "billed": 2, "paid": 3, "owe": 4})
        self.assertEqual(by_name, by_index)
        self.assertEqual(by_name["data"]["costs"][0]["owe"], 50.0)
        with self.assertRaisesRegex(ValueError, "no column called 'Nope'"):
            claims_csv.parse(files, mapping={"date": "Nope"})

    def test_european_amounts_and_bad_rows(self):
        text = ("Datum;Provider;Billed;Plan paid;Member owes;Insurer\n"
                "03.04.2026;Klinik Am See;1.234,50;1.000,00;234,50;Example Kasse\n"
                "15.04.2026;Klinik Am See;(10,00);0;-;Example Kasse\n"
                "16.04.2026;Klinik Am See;zehn;0;0;Example Kasse\n"
                ";Klinik Am See;1,00;0;0;Example Kasse\n")
        out = claims_csv.parse(self.write("eob.csv", text, "utf-16"), mapping={"date": "Datum"})
        costs = out["data"]["costs"]
        self.assertEqual([(c["d"], c["billed"], c["paid"], c["owe"], c["ins"]) for c in costs],
                         [("2026-04-03", 1234.5, 1000.0, 234.5, "Example Kasse"), ("2026-04-15", -10.0, 0.0, 0.0, "Example Kasse")])
        self.assertEqual(len(out["warnings"]), 2)
        self.assertTrue(any("amount that couldn't be read" in w and "'zehn'" in w for w in out["warnings"]))
        self.assertTrue(any("no date of service" in w for w in out["warnings"]))

    def test_thousands_with_a_point_in_a_decimal_comma_file(self):
        """Beside "1.250,00", "1.250" is 1250 too; "12.50" there, or "1.250" in a file with decimal points, is as it was."""
        self.assertEqual([claims_csv._money(x, True) for x in ("1.250", "(1.250)", "€ 12.345.678", "1.250,00", "12.50", "0.250")],
                         [1250, -1250, 12345678, 1250, 12.5, 0.25])
        self.assertEqual(claims_csv._money("1.250", False), 1.25)

    def test_another_currency_is_said(self):
        """Costs shows every amount in dollars, as written: a file with euros, by a sign or a Currency column, says so."""
        head = "Service date,Provider,Billed,Plan paid,You owe{}\n2026-04-03,Lakeside Clinic,{},{},{}{}\n"
        said = lambda text: [w for w in claims_csv.parse(self.write("eob.csv", text))["warnings"] if "currency" in w]   # noqa: E731
        self.assertEqual(said(head.format("", "$100.00", "60", "40", "")), [])
        self.assertEqual(said(head.format(",Currency", "100", "60", "40", ",usd")), [])
        for text in (head.format("", "€100.00", "60", "40", ""), head.format(",Currency", "100", "60", "40", ",EUR")):
            w, = said(text)
            self.assertIsInstance(w, Check)
            self.assertIn("in EUR", w)
            self.assertIn("converts no currency", w)

    def test_a_currency_in_words_is_named_as_not_read(self):
        """A Currency column whose cells aren't all a code or a sign is named among the columns not read; no word is a code."""
        head = "Service date,Provider,Billed,Plan paid,You owe,Currency\n2026-04-03,Lakeside Clinic,100,60,40,{}\n"
        said = lambda cell: list(claims_csv.parse(self.write("eob.csv", head.format(cell)))["warnings"])   # noqa: E731
        for cell in ("Euro", "Canadian Dollar", "Swiss franc", "Not set"):
            self.assertEqual(said(cell), ["eob.csv: column not read: Currency."], cell)
        for cell in ("", "usd", "$", "US$"):
            self.assertEqual(said(cell), [], cell)
        for cell in ("eur", "€"):
            w, = said(cell)
            self.assertIn("in EUR", w)

    def test_duplicate_rows(self):
        row = "2026-05-01,Dr. Rowan Pike,Office visit,99213,120,80,40\n"
        files = self.write("eob.csv", "Service date,Provider,Service,CPT,Billed,Plan paid,You owe\n" + row + row)
        out = claims_csv.parse(files)
        self.assertEqual(len(out["data"]["events"]), 1)
        self.assertEqual(out["warnings"], ["Left out 1 claim listed twice (same date, provider and amounts)."])
        self.assertEqual(reg.check(out, files), [])

    def test_files_that_overlap_are_counted_once(self):
        """Two spreadsheets of one upload with claims in common: each claim once, as when they're uploaded one after the
        other; two equal lines within one file stay two; other lines are added up, other amounts of one aren't, and the review says so."""
        head = "Service date,Provider,Service,Billed,Plan paid,You owe,Claim number\n"
        a = "2026-05-01,Dr. Rowan Pike,Office visit,142.00,100.00,12.35,EX-1\n"
        line = "2026-05-02,Dr. Rowan Pike,Injection,50,40,10,EX-2\n"
        files = {**self.write("q1.csv", head + a + line + line), **self.write("year.csv", head + a + line + line + a.replace("EX-1", "EX-3"))}
        out = claims_csv.parse(files)
        self.assertEqual([(c["billed"], c["owe"]) for c in out["data"]["costs"]], [(142.0, 12.35), (100.0, 20.0), (142.0, 12.35)])
        self.assertEqual(out["warnings"], ["Left out 3 rows that another file of this upload has too."])
        out = claims_csv.parse({**self.write("old.csv", head + a), **self.write("new.csv", head + a.replace("12.35", "10.00"))})
        self.assertEqual([c["owe"] for c in out["data"]["costs"]], [12.35])
        self.assertIn("1 claim number has other amounts in another file", out["warnings"][0])
        out = claims_csv.parse({**self.write("old.csv", head + a), **self.write("new.csv", head + a.replace("Office visit,142", "Injection,50"))})
        self.assertEqual([c["owe"] for c in out["data"]["costs"]], [24.7])
        self.assertIn("1 claim number has different rows in two files", out["warnings"][0])

    def test_a_voided_claim_isnt_counted(self):
        """A claim marked voided or cancelled keeps its status and counts as $0 beside its replacement, under the key it had
        before it was voided; not where the file takes it back itself."""
        head = "Service date,Provider,Service,Billed,Plan paid,You owe,Claim number,Status\n"
        a = "2026-05-01,Dr. Rowan Pike,Office visit,142,100,42,EX-1,"
        out = claims_csv.parse(self.write("eob.csv", head + a + "Voided\n" + a.replace("EX-1", "EX-1A") + "Processed\n"))
        self.assertEqual([(c["owe"], c["billed"], c["status"]) for c in out["data"]["costs"]], [(42.0, 142.0, "Processed"), (0.0, 0.0, "Voided")])
        self.assertEqual(out["warnings"], ["1 claim the insurer marked voided or cancelled is counted as $0."])
        for n in ("EX-1", ""):   # (with no claim number, its key is made of what it was)
            before, after = (claims_csv.parse(self.write("eob.csv", head + a.replace("EX-1", n) + s))["data"] for s in ("Processed\n", "Voided\n"))
            self.assertEqual((before["events"][0]["key"], after["costs"][0]["owe"], after["details"][1]["owe"]), (after["events"][0]["key"], 0.0, 0.0))
        twins = claims_csv.parse(self.write("eob.csv", head + a.replace("EX-1", "") + "Voided\n" + a.replace("EX-1", "") + "Processed\n"))
        self.assertEqual([c["owe"] for c in twins["data"]["costs"]], [42.0], "the live one, with no claim number to tell them apart")
        same = head + a + "Voided\n" + a.replace("42", "12") + "Processed\n"
        self.assertEqual([(c["owe"], c["status"]) for c in claims_csv.parse(self.write("eob.csv", same))["data"]["costs"]], [(12.0, "Processed")], "corrected under its own number")
        two = {**self.write("a.csv", head + a + "Processed\n"), **self.write("b.csv", head + a + "Voided\n")}
        self.assertEqual([(c["owe"], c["status"]) for c in claims_csv.parse(two)["data"]["costs"]], [(0.0, "Voided")], "voided by a later file of the upload")
        out = claims_csv.parse(self.write("eob.csv", head + a + "Voided\n" + "2026-05-01,Dr. Rowan Pike,Office visit,-142,-100,-42,EX-1R,Reversal\n"
                                          + a.replace("EX-1", "EX-1A") + "Processed\n"))
        self.assertEqual(sum(c["owe"] for c in out["data"]["costs"]), 42.0)

    def test_a_voided_claim_in_an_insurers_file(self):
        c = {"serviceFromDate": "2026-05-01", "billedChargeAmount": 142, "bcbsnePaidAmount": 100, "memberPayableAmount": 42, "claimType": "Medical"}
        files = self.write("claims.json", json.dumps({"details": {"1": {**c, "claimId": "A", "claimStatus": "Voided"}, "2": {**c, "claimId": "B", "claimStatus": "Processed"}}}))
        out = claims_bcbs.parse(files)
        self.assertEqual(([x["owe"] for x in out["data"]["costs"]], out["warnings"]), ([0.0, 42.0], ["1 claim the insurer marked voided or cancelled is counted as $0."]))
        c = {"serviceDate": "2026-05-01", "claimType": "MEDICAL", "providerName": "Dr. Rowan Pike",
             "balance": {"totalBilledAmount": 142, "healthPlanPays": 100, "patientResponsibility": 42}}
        files = self.write("claims.json", json.dumps({"list": [{**c, "claimId": "A", "claimKey": "a", "claimStatus": "CANCELLED"}, {**c, "claimId": "B", "claimKey": "b", "claimStatus": "PROCESSED"}],
                                                      "details": {}}))
        out = claims_uhc.parse(files)
        self.assertEqual(([x["owe"] for x in out["data"]["costs"]], out["warnings"]), ([0.0, 42.0], ["1 claim the insurer marked voided or cancelled is counted as $0."]))

    def test_deductible_column(self):
        """#1163: an EOB spreadsheet's deductible column: a claim's lines add up; a row left empty says none"""
        files = self.write("eob.csv", "Service date,Provider,Service,Billed,Plan paid,You owe,Applied to deductible,Claim number\n"
                           "2026-05-01,Dr. Rowan Pike,Office visit,120,80,40,30,C-1\n2026-05-01,Dr. Rowan Pike,Lab draw,60,40,20,$5.00,C-1\n"
                           "2026-06-02,Dr. Rowan Pike,Office visit,120,80,40,,C-2\n")
        costs = {c["d"]: c for c in claims_csv.parse(files)["data"]["costs"]}
        self.assertEqual((costs["2026-05-01"]["ded"], costs["2026-05-01"]["owe"]), (35.0, 60.0))
        self.assertNotIn("ded", costs["2026-06-02"])
        self.assertEqual(reg.check(claims_csv.parse(files), files), [])

    def test_template(self):
        files = self.write("template.csv", claims_csv.TEMPLATE)
        self.assertEqual(reg.match(files)["importer"].NAME, "claims-csv")
        self.assertEqual(len(claims_csv.parse(files)["data"]["costs"]), 2)

    def test_nothing_readable(self):
        with self.assertRaisesRegex(ValueError, "No claims could be read"):
            claims_csv.parse(self.write("eob.csv", "Date,Provider,Billed,Plan paid,You owe\n,,,,\nx,y,1,1,1\n"))


# ------------------------------------------------------------------ one claim, several files of an upload
class LatestWord(Written):
    """One claim number that several files of one upload, or several rows of one file, give in different states: the
    insurer's latest word counts, whatever the files are called and however their rows are ordered. A file with a claim both
    voided and live has it sent again after the void: the live one counts."""
    HEAD = "Service date,Provider,Service,Billed,Plan paid,You owe,Status,Claim number\n"

    def csv(self, rows):
        return self.HEAD + "".join(f"2026-06-01,Harbor Imaging,MRI,{b},{p},{o},{s},{n}\n" for n, s, b, p, o in rows)

    def uhc(self, rows):
        return {"list": [{"claimKey": "k" + n, "claimId": n, "claimType": "MEDICAL", "serviceDate": "2026-06-01", "providerName": "HARBOR IMAGING", "claimStatus": s,
                          "balance": {"totalBilledAmount": b, "healthPlanPays": p, "patientResponsibility": o}} for n, s, b, p, o in rows], "details": {}}

    def bcbs(self, rows):
        return {"details": {f"d{i}-{n}": {"claimId": n, "claimType": "Medical", "serviceFromDate": "2026-06-01", "claimStatus": s, "billedChargeAmount": b,
                                          "bcbsnePaidAmount": p, "memberPayableAmount": o} for i, (n, s, b, p, o) in enumerate(rows)}}

    def read(self, mod, ext, make, files):
        """What parse gives for the files, the same for every order of their names and of their rows."""
        seen = []
        for order in itertools.permutations(files):
            for turn in (1, -1):
                shutil.rmtree(self.dir, True)
                out = mod.parse({k: v for i, rows in enumerate(order) for k, v in self.write(f"{'abc'[i]}.{ext}", make(rows[::turn])).items()})
                seen.append((sorted((c["status"].lower(), c["billed"], c["owe"]) for c in out["data"]["costs"]), sorted(e["key"] for e in out["data"]["events"]), sorted(out["warnings"])))
        for x in seen[1:]:
            self.assertEqual(x, seen[0])
        return seen[0]

    def test_every_order(self):
        done, void, pend = ("7", "Processed", 800, 600, 200), ("7", "Voided", 800, 600, 200), ("7", "Pending", 800, 0, 0)
        eight = ("8", "Processed", 800, 650, 150)
        check = "Left out 1 voided "
        zero, still, live = "1 claim the insurer marked voided or cancelled is counted as $0.", "Left out 1 pending ", ("processed", 800.0, 200.0)
        for what, files, want, says in (
                ("voided and replaced in the later file", [[done], [void, eight]], [("processed", 800.0, 150.0), ("voided", 0.0, 0.0)], [zero]),
                ("voided, its share gone", [[done], [("7", "Voided", 800, 0, 0)]], [("voided", 0.0, 0.0)], [zero]),
                ("voided, all its amounts gone", [[done], [("7", "CANCELLED", 0, 0, 0)]], [("cancelled", 0.0, 0.0)], [zero]),
                ("both in one file, voided and sent again", [[done, void]], [live], [check]),
                ("that file beside an older one", [[done], [void, done]], [live], [check, "Left out 1 "]),
                ("that file beside one that has it only voided", [[void], [void, done]], [live], [check, "Left out 1 "]),
                ("that file beside one with its amounts gone", [[("7", "Voided", 0, 0, 0)], [void, done]], [live], ["Left out "]),
                ("sent again, and other amounts elsewhere", [[("7", "Processed", 800, 650, 150)], [void, done]], [live], [check, "1 claim number has other amounts"]),
                ("sent again and still pending", [[void, pend]], [("pending", 800.0, 0.0)], [check]),
                ("sent again and still pending, processed elsewhere", [[done], [void, pend]], [live], [check, still]),
                ("corrected under its own number", [[done], [void, ("7", "Processed", 800, 650, 150)]], [("processed", 800.0, 150.0)], ["Left out 1 voided "]),
                ("pending, then processed", [[pend], [done]], [live], [still]),
                ("pending with no amounts yet", [[("7", "In process", 0, 0, 0)], [done]], [live], [still]),
                ("pending and processed in one file", [[pend, done]], [live], [still]),
                ("all three", [[pend], [done], [void]], [("voided", 0.0, 0.0)], [zero, still]),
                ("three files, two of them alike", [[done], [done, eight], [void, eight]], [("processed", 800.0, 150.0), ("voided", 0.0, 0.0)], [zero, "Left out 2 "])):
            for mod, ext, make in ((claims_csv, "csv", self.csv), (claims_uhc, "json", self.uhc), (claims_bcbs, "json", self.bcbs)):
                with self.subTest(what, importer=mod.NAME):
                    costs, keys, warnings = self.read(mod, ext, make, files)
                    self.assertEqual(costs, want)
                    self.assertIn(f"{mod.NAME}:7", keys, "the key of the claim saved before, so it's the one updated")
                    self.assertEqual(len(warnings), len(says), warnings)
                    for w in says:
                        self.assertTrue([x for x in warnings if x.startswith(w)], (w, warnings))

    def test_another_word_for_the_same_state(self):
        for mod, ext, make in ((claims_csv, "csv", self.csv), (claims_uhc, "json", self.uhc), (claims_bcbs, "json", self.bcbs)):
            with self.subTest(mod.NAME):
                out = mod.parse({**self.write("a." + ext, make([("7", "Processed", 800, 600, 200)])), **self.write("b." + ext, make([("7", "Paid", 800, 600, 200)]))})
                self.assertEqual([c["owe"] for c in out["data"]["costs"]], [200.0])

    def test_two_that_differ_at_one_stage(self):
        """Counted once, never both: the file with later claims says it, else the higher share; and the review says to check."""
        for mod, ext, make in ((claims_csv, "csv", self.csv), (claims_uhc, "json", self.uhc), (claims_bcbs, "json", self.bcbs)):
            with self.subTest(mod.NAME):
                costs, keys, (w,) = self.read(mod, ext, make, [[("7", "Processed", 800, 600, 200)], [("7", "Processed", 800, 650, 150)]])
                self.assertEqual((costs, keys), ([("processed", 800.0, 200.0)], [f"{mod.NAME}:7"]))
                self.assertTrue(w.startswith("1 claim number has other amounts in another file"), w)
                june, july = make([("7", "Denied", 800, 0, 800)]), make([("7", "Processed", 800, 650, 150), ("8", "Processed", 90, 60, 30)])
                july = json.loads(json.dumps(july)[::-1].replace("2026-06-01"[::-1], "2026-07-09"[::-1], 1)[::-1])   # its last claim
                for names in ("ab", "ba"):
                    out = mod.parse({**self.write(f"{names[0]}.{ext}", june), **self.write(f"{names[1]}.{ext}", july)})
                    self.assertEqual(sorted(c["owe"] for c in out["data"]["costs"]), [30.0, 150.0])

    def lines(self, *files):
        """[(billed, owe, status)] and the warnings of spreadsheets whose rows are (service, billed, owe, status, claim number)."""
        got = []
        for order in itertools.permutations(files):
            shutil.rmtree(self.dir, True)
            out = claims_csv.parse({k: v for i, rows in enumerate(order) for k, v in self.write(
                f"{'abc'[i]}.csv", self.HEAD + "".join(f"2026-06-01,Harbor Imaging,{d},{b},0,{o},{s},{n}\n" for d, b, o, s, n in rows)).items()})
            got.append((sorted((c["billed"], c["owe"], c["status"]) for c in out["data"]["costs"]), sorted(out["warnings"])))
        for x in got[1:]:
            self.assertEqual(x, got[0])
        return got[0]

    def test_a_claims_lines(self):
        scan, dye = ("MRI", 700, 150, "Processed", "7"), ("Contrast", 100, 50, "Processed", "7")
        gone = (*dye[:3], "Voided", "7")
        says = "Left out 1 voided row of a claim that has others: check its amounts."
        self.assertEqual(self.lines([scan, dye], [scan, gone]), ([(700.0, 150.0, "Processed")], ["Left out 1 row that another file of this upload has too.", says]))
        self.assertEqual(self.lines([scan, gone]), ([(700.0, 150.0, "Processed")], [says]))
        self.assertEqual(self.lines([scan], [gone])[0], [(700.0, 150.0, "Processed")], "a line in a file of its own")
        self.assertEqual(self.lines([scan, dye], [(*scan[:3], "Voided", "7"), gone]), ([(0.0, 0.0, "Voided")], ["1 claim the insurer marked voided or cancelled is counted as $0."]))
        # another service of the same day and amounts isn't the one voided; of two alike, one is
        self.assertEqual(self.lines([("Flu shot", 100, 50, "Processed", "7"), gone])[0], [(100.0, 50.0, "Processed")])
        self.assertEqual(self.lines([dye, dye], [dye, gone])[0], [(100.0, 50.0, "Processed")])
        self.assertEqual(self.lines([dye, gone], [dye, dye, gone])[0], [(200.0, 100.0, "Processed")])
        self.assertEqual(self.lines([scan, dye, gone]), ([(800.0, 200.0, "Processed")], [says]))
        # a line still pending beside others that aren't stays
        self.assertEqual(self.lines([scan, ("Contrast", 100, 0, "Pending", "7")])[0][0][:2], (800.0, 150.0))

    def test_voided_and_taken_back(self):
        """A file that takes a voided claim back in a negative row, beside another that has it as it was: nothing owed; one that
        has it live as well, sent again: owed once."""
        was, void, back = ("MRI", 800, 200, "Processed", "7"), ("MRI", 800, 200, "Voided", "7"), ("MRI", -800, -200, "Reversal", "7R")
        for files in ([was], [void, back]), ([was], [void, (*back[:4], "7")]):
            with self.subTest(files):
                self.assertEqual(sum(o for _, o, _ in self.lines(*files)[0]), 0.0)
        for number in ("7", "7R"):
            again = [void, (*back[:4], number), was]
            for files in ([again], [[was], again]):
                with self.subTest(files):
                    costs = self.lines(*files)[0]
                    self.assertEqual(sum(o for _, o, _ in costs), 200.0)
                    if number == "7":
                        self.assertEqual(costs, [(800.0, 200.0, "Processed")], "one claim, and what's owed isn't called voided")
        for mod, ext, make in ((claims_uhc, "json", self.uhc), (claims_bcbs, "json", self.bcbs)):
            rows = [("7", "Voided", 800, 600, 200), ("7", "Reversal", -800, -600, -200), ("7", "Processed", 800, 600, 200)]
            for files in ([rows], [rows[2:], rows]):
                with self.subTest(mod.NAME, files=files):
                    out = mod.parse({k: v for i, x in enumerate(files) for k, v in self.write(f"{mod.NAME}{i}.{ext}", make(x)).items()})
                    self.assertEqual(sum(c["owe"] for c in out["data"]["costs"]), 200.0)

    def test_no_claim_number(self):
        """With no number, the day, provider, service and amounts tell a claim, as when files are added one after the other."""
        was, void = ("MRI", 800, 200, "Processed", ""), ("MRI", 800, 200, "Voided", "")
        self.assertEqual(self.lines([was], [void])[0], [(0.0, 0.0, "Voided")])
        self.assertEqual(self.lines([was], [void, was])[0], [(800.0, 200.0, "Processed")], "voided and sent again in one file")
        self.assertEqual(self.lines([void], [void, was])[0], [(800.0, 200.0, "Processed")])
        self.assertEqual(self.lines([(*was[:3], "Pending", "")], [was])[0], [(800.0, 200.0, "Processed")])

    def test_every_file_of_an_insurer_is_read(self):
        """Two claims.json of one insurer: both read, neither named as not read; one that can't be is, and the other is kept."""
        a, b = self.uhc([("7", "PROCESSED", 800, 600, 200)]), self.uhc([("8", "PROCESSED", 800, 650, 150)])
        files = {**self.write("june/claims.json", a), **self.write("july/claims.json", b)}
        self.assertEqual(claims_uhc.reads(files), set(files))
        self.assertEqual(sorted(c["owe"] for c in claims_uhc.parse(files)["data"]["costs"]), [150.0, 200.0])
        files.update(self.write("aug.json", json.dumps(a)[:-9]))
        out = claims_uhc.parse(files)
        self.assertEqual((len(out["data"]["costs"]), [w.file for w in out["warnings"]]), (2, ["aug.json"]))
        files = {**self.write("a.json", self.bcbs([("7", "Processed", 800, 600, 200)])), **self.write("b.json", self.bcbs([("8", "Processed", 800, 650, 150)]))}
        self.assertEqual((claims_bcbs.reads(files), len(claims_bcbs.parse(files)["data"]["costs"])), (set(files), 2))

    def test_thousands_of_rows_of_one_number(self):
        rows = [("MRI", n % 7, 0, ("Pending", "Processed", "Voided")[n % 3], "7") for n in range(30000)]
        start = time.monotonic()
        self.lines(rows[:15000], rows[15000:])
        self.assertLess(time.monotonic() - start, 20)


class Payments(Written):
    """The payments spreadsheet (payments_csv.py, #1163): an export someone downloaded themselves."""

    def pays(self, text, **kw):
        return payments_csv.parse(self.write("payments.csv", text), **kw)

    def test_columns_not_read_are_named_and_a_declined_payment_left_out(self):
        out = self.pays("Date,Description,Amount,Status,Member,Extra\n2026-03-21,Lakeside Clinic,40.00,Declined,Ann,\n"
                         "2026-03-22,Lakeside Clinic,40.00,Posted,Ann,\n2026-03-23,Corner Pharmacy,12.00,Pending,Ben,\n2026-03-24,Corner Pharmacy,9.00,CANCELLED,Ben,\n")
        self.assertEqual([p["d"] for p in out["data"]["outOfPocket"]["payments"]], ["2026-03-22", "2026-03-23"])
        self.assertEqual(out["warnings"], ["payments.csv: column not read: Member.",
                                           "Skipped 2 rows marked declined, failed or cancelled: payments.csv line 2, payments.csv line 5."])
        out = claims_csv.parse(self.write("claims.csv", "Member,Date of service,Provider,Billed,Allowed amount,Plan paid,You owe\nAnn,2025-03-14,Lab,142,90,61,29\n"))
        self.assertEqual(out["warnings"], ["claims.csv: columns not read: Member, Allowed amount."])

    def test_detect_against_claims_and_labs(self):
        pay = self.write("payments.csv", "Date,Description,Amount,Account\n2026-01-02,Lakeside Clinic,40.00,HSA\n")
        self.assertEqual(reg.match(pay)["importer"].NAME, "payments-csv", "above the lab sheet's Date, Description, Amount")
        self.assertGreater(payments_csv.detect(pay), csv_labs.detect(pay))
        self.assertEqual(payments_csv.detect(fixture("claims-csv", "eob")), 0.0)
        self.assertEqual(payments_csv.detect(self.write("labs.csv", "Date,Name,Amount,Unit\n2026-01-02,Ferritin,30,ng/mL\n")), 0.0)
        self.assertEqual(payments_csv.detect(self.write("t.csv", payments_csv.TEMPLATE)), 0.85)
        self.assertEqual(claims_csv.detect(self.write("t.csv", payments_csv.TEMPLATE)), 0.0)

    def test_columns_and_what_it_was_for(self):
        out = self.pays("Posted Date,Merchant,Debit Amount,Payment Method,Notes,Category,HSA/FSA\n"
                        "2026-02-01,Corner Pharmacy,12.50,Visa,,,\n2026-02-03,Example Health,186.00,Checking,Monthly insurance premium,,\n"
                        "2026-02-05,Bright Smile Dental,90.00,Card,,Dentist,FSA\n")["data"]["outOfPocket"]["payments"]
        self.assertEqual([(p["payee"], p["group"], p["account"], p.get("hsa")) for p in out],
                         [("Corner Pharmacy", "Pharmacy", "Visa", None), ("Example Health", "Health insurance premiums", "Checking", None),
                          ("Bright Smile Dental", "Dental", "Card", "FSA")])
        self.assertTrue(all(p["key"].startswith("payments-csv:h:") for p in out))

    def test_mapping(self):
        text = "When,Who,How much\n2026-03-01,Lakeside Clinic,40\n"
        with self.assertRaisesRegex(ValueError, "no column for the date, who was paid and the amount"):
            self.pays(text)
        by_name = self.pays(text, mapping={"date": "When", "payee": "Who", "amount": "How much"})["data"]["outOfPocket"]["payments"]
        by_index = self.pays(text, mapping={"date": 0, "payee": 1, "amount": 2})["data"]["outOfPocket"]["payments"]
        self.assertEqual(by_name, by_index)
        self.assertEqual((by_name[0]["d"], by_name[0]["amount"]), ("2026-03-01", 40.0))
        with self.assertRaisesRegex(ValueError, "no column called"):
            self.pays(text, mapping={"date": "Nope"})

    def test_signs_repeats_and_bad_rows(self):
        out = self.pays("Date,Payee,Amount\n2026-04-01,Lakeside Clinic,-40.00\n2026-04-01,Lakeside Clinic,-40.00\n"
                        "2026-04-02,Lakeside Clinic,(15.00)\n2026-04-03,,-5\n2026-04-04,Lakeside Clinic,lots\n")
        pays, warns = out["data"]["outOfPocket"]["payments"], out["warnings"]
        self.assertEqual([p["amount"] for p in pays], [40.0, 40.0, 15.0], "every amount negative: money out, read as payments")
        self.assertEqual(len({p["key"] for p in pays}), 3, "two copays on one day are two payments, keyed apart")
        self.assertTrue(pays[1]["key"].endswith(":2"))
        self.assertTrue(any("every amount is negative" in w for w in warns))
        self.assertTrue(any("with no payee" in w for w in warns) and any("no amount that could be read" in w for w in warns), warns)
        mixed = self.pays("Date,Payee,Amount\n2026-04-01,Lakeside Clinic,40.00\n2026-04-09,Lakeside Clinic,-10.00\n")
        self.assertEqual([p["amount"] for p in mixed["data"]["outOfPocket"]["payments"]], [40.0, -10.0])
        self.assertIn("payments.csv: 1 amount is negative, read as a refund.", mixed["warnings"])
        with self.assertRaisesRegex(ValueError, "No payments could be read"):
            self.pays("Date,Payee,Amount\n,,\n")
        self.assertEqual(reg.check(out, None), [])

    MARCH = ("Date,Payee,Amount,Account,Memo,Category\n03/02/2026,Lakeside Clinic,-40.00,HSA debit card,Office visit copay,Doctor\n"
             "03/10/2026,Northfield General Hospital,-750.00,Checking,Hospital bill,Medical\n"
             "04/03/2026,Example Health Plan,-186.00,Checking,Monthly premium,Insurance\n05/05/2026,Corner Pharmacy,-10.00,FSA card,,Pharmacy\n")
    JUNE = MARCH + "06/01/2026,Corner Pharmacy,10.00,FSA card,Refund,Pharmacy\n06/12/2026,Lakeside Clinic,-55.00,HSA debit card,Office visit copay,Doctor\n"

    def amounts(self, out):
        return [(p["payee"], p["amount"]) for p in out["data"]["outOfPocket"]["payments"]]

    def test_signs_by_most_of_a_file(self):   # #1199
        """A budgeting app's export (money out negative) with one refund row: its payments are payments and the refund a
        refund, keyed as the same export without the refund row is, so an overlapping upload adds only what's new"""
        march, june = self.pays(self.MARCH), self.pays(self.JUNE)
        self.assertEqual(self.amounts(june), [("Lakeside Clinic", 40.0), ("Northfield General Hospital", 750.0), ("Example Health Plan", 186.0),
                                              ("Corner Pharmacy", 10.0), ("Corner Pharmacy", -10.0), ("Lakeside Clinic", 55.0)])
        keys = {p["key"] for p in march["data"]["outOfPocket"]["payments"]}
        self.assertEqual(sum(p["key"] in keys for p in june["data"]["outOfPocket"]["payments"]), 4, "the 4 March payments are the same 4")
        self.assertEqual(june["signs"], {"payments.csv": {"out": "negative", "payments": 5, "refunds": 1, "chosen": False}})
        self.assertIn("payments.csv: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read as "
                      "payments and the one positive as a refund.", june["warnings"])
        self.assertNotIn("signs", march, "all one sign: nothing to choose")
        # the review's choice, the other way round: the payments are refunds then, as it says
        other = self.pays(self.JUNE, money_out={"payments.csv": "positive"})
        self.assertEqual([a for _, a in self.amounts(other)], [-40.0, -750.0, -186.0, -10.0, 10.0, -55.0])
        self.assertEqual(other["signs"]["payments.csv"], {"out": "positive", "payments": 1, "refunds": 5, "chosen": True})
        self.assertEqual(self.pays(self.JUNE, money_out="negative")["data"], june["data"])
        # most positive (a card's or an HSA's way): the negative ones are the refunds, as before
        hsa = self.pays("Transaction Date,Description,Amount,Paid From\n2026-02-01,Lakeside Clinic,40.00,HSA\n"
                        "2026-02-03,Corner Pharmacy,$12.50,HSA\n2026-02-09,Corner Pharmacy,($12.50),HSA\n")
        self.assertEqual([a for _, a in self.amounts(hsa)], [40.0, 12.5, -12.5])
        self.assertEqual(hsa["signs"]["payments.csv"]["out"], "positive")
        # even: a row saying it's a refund settles it
        even = self.pays("Date,Payee,Amount,Memo\n2026-04-01,Lakeside Clinic,-40.00,Copay\n2026-04-09,Lakeside Clinic,10.00,Refund\n")
        self.assertEqual([a for _, a in self.amounts(even)], [40.0, -10.0])

    def test_signs_from_a_files_own_columns(self):   # #1199
        """A bank's Debit and Credit, a budgeting app's Outflow and Inflow, a Transaction Type of debit or credit: each
        row says which it is, whatever most amounts are, and there's nothing to flip; a row whose Transaction Type doesn't
        say goes by the file's signs, and those can be flipped"""
        bank = self.pays("Date,Description,Debit,Credit,Balance\n2026-05-01,Lakeside Clinic,40.00,,960.00\n"
                         "2026-05-02,Lakeside Clinic,,15.00,975.00\n2026-05-03,Corner Pharmacy,-12.50,,962.50\n")
        self.assertEqual(sorted(a for _, a in self.amounts(bank)), [-15.0, 12.5, 40.0])
        ynab = self.pays("Account,Flag,Date,Payee,Category Group/Category,Memo,Outflow,Inflow,Cleared\n"
                         "HSA,,05/01/2026,Lakeside Clinic,Health: Doctor,,$40.00,$0.00,Cleared\n"
                         "HSA,,05/04/2026,Lakeside Clinic,Health: Doctor,Refund,$0.00,$10.00,Cleared\n"
                         "HSA,,05/06/2026,Bright Smile Dental,Health: Dental,,$90.00,$0.00,Cleared\n")
        self.assertEqual(self.amounts(ynab), [("Lakeside Clinic", 40.0), ("Lakeside Clinic", -10.0), ("Bright Smile Dental", 90.0)])
        mint = self.pays("Date,Description,Original Description,Amount,Transaction Type,Category,Account Name\n"
                         "5/01/2026,Lakeside Clinic,LAKESIDE CLINIC,40.00,debit,Doctor,Visa\n"
                         "5/04/2026,Lakeside Clinic,LAKESIDE CLINIC,10.00,credit,Doctor,Visa\n")
        self.assertEqual(self.amounts(mint), [("Lakeside Clinic", 40.0), ("Lakeside Clinic", -10.0)])
        self.assertFalse([x for x in (bank, ynab, mint) if "signs" in x])
        # a Transaction Type left blank, or not a debit or credit word (POS), says nothing: those rows go by the file's signs
        blank = self.pays("Date,Payee,Amount,Transaction Type\n2026-01-10,Lakeside Clinic,-40.00,\n2026-02-11,Corner Pharmacy,-12.50,\n")
        self.assertEqual([a for _, a in self.amounts(blank)], [40.0, 12.5])
        self.assertTrue(any("every amount is negative" in w for w in blank["warnings"]), blank["warnings"])
        pos = self.pays("Date,Payee,Amount,Transaction Type\n2026-01-10,Lakeside Clinic,-40.00,POS\n"
                        "2026-02-11,Corner Pharmacy,15.00,ACH_CREDIT\n2026-02-12,Corner Pharmacy,-12.50,POS\n")
        self.assertEqual(self.amounts(pos), [("Lakeside Clinic", 40.0), ("Corner Pharmacy", -15.0), ("Corner Pharmacy", 12.5)])
        self.assertEqual(pos["signs"]["payments.csv"], {"out": "negative", "payments": 2, "refunds": 0, "chosen": False})
        self.assertIn("payments.csv: 2 rows with a blank or unknown Transaction Type were read by the file's signs, negative "
                      "amounts as money paid out, as most of the file's amounts are negative.", pos["warnings"])
        flipped = self.pays("Date,Payee,Amount,Transaction Type\n2026-01-10,Lakeside Clinic,-40.00,POS\n"
                            "2026-02-11,Corner Pharmacy,15.00,ACH_CREDIT\n2026-02-12,Corner Pharmacy,-12.50,POS\n", money_out="positive")
        self.assertEqual([a for _, a in self.amounts(flipped)], [-40.0, -15.0, -12.5], "the flip turns the unsaid rows only")
        part = self.pays("Date,Payee,Amount,Transaction Type\n2026-01-10,Lakeside Clinic,-40.00,debit\n"
                         "2026-02-11,Corner Pharmacy,-12.50,\n2026-02-12,Corner Pharmacy,10,\n")
        self.assertEqual([a for _, a in self.amounts(part)], [40.0, 12.5, -10.0])
        self.assertEqual(part["signs"]["payments.csv"]["refunds"], 1)

    def test_twenty_copays_and_one_refund(self):   # #1574
        """A bank export filtered to medical payees, no Transaction Type: twenty negative copays and one positive refund.
        The negatives are payments, the positive one a refund, and the preview says so"""
        rows = "".join(f"2026-03-{d:02d},Lakeside Clinic,-40.00,Checking\n" for d in range(1, 21))
        out = self.pays("Date,Description,Amount,Account\n" + rows + "2026-03-25,Lakeside Clinic,25.00,Checking\n")
        amounts = [a for _, a in self.amounts(out)]
        self.assertEqual(sorted(amounts), [-25.0] + [40.0] * 20, "the copays are payments, the positive one a refund")
        self.assertEqual(out["signs"]["payments.csv"], {"out": "negative", "payments": 20, "refunds": 1, "chosen": False})
        self.assertIn("payments.csv: most amounts are negative, as a bank or budgeting app writes money paid out, so they were read "
                      "as payments and the one positive as a refund.", out["warnings"])

    def test_premium_only_where_it_says_insurance(self):   # #1573
        """A payee or memo with the word premium alone (Premium Eyewear Outlet, premium lens fitting) is medical
        spending, not an insurance premium; the category column, or "insurance premium" in a memo or payee, still files one"""
        out = self.pays("Date,Payee,Amount,Memo,Category\n"
                        "2026-03-01,Premium Eyewear Outlet,120.00,Glasses frames,\n"
                        "2026-03-02,Lakeside Optical,60.00,premium lens fitting,\n"
                        "2026-03-03,Example Health Plan,186.00,Monthly insurance premium,\n"
                        "2026-03-04,Example Health Plan,186.00,,Dental insurance premiums\n"
                        "2026-03-05,Premium Medical Supply,30.00,,\n")["data"]["outOfPocket"]["payments"]
        self.assertEqual([(p["payee"], p["group"]) for p in out],
                         [("Premium Eyewear Outlet", "Vision"), ("Lakeside Optical", "Vision"),
                          ("Example Health Plan", "Health insurance premiums"), ("Example Health Plan", "Dental insurance premiums"),
                          ("Premium Medical Supply", "Equipment & supplies")])

    def test_insurance_premium_with_a_hyphen_or_extra_spaces(self):   # #1573
        out = self.pays("Date,Payee,Amount,Memo\n2026-03-01,Example Health Plan,186.00,Health Insurance-Premium\n"
                        "2026-03-02,Example Health Plan,186.00,insurance  premium\n")["data"]["outOfPocket"]["payments"]
        self.assertEqual([p["group"] for p in out], ["Health insurance premiums"] * 2)

    def test_a_money_in_column_that_isnt_money(self):   # #1199
        """A Refund column of Yes and No isn't money in: the amounts keep their signs, read by the file's; an HSA's
        Deposit column is contributions, not refunds, and isn't read as payments at all"""
        flag = self.pays("Date,Payee,Amount,Refund\n2026-01-10,Lakeside Clinic,40.00,No\n2026-02-11,Corner Pharmacy,-12.50,Yes\n"
                         "2026-02-12,Corner Pharmacy,30,No\n")
        self.assertEqual([a for _, a in self.amounts(flag)], [40.0, -12.5, 30.0])
        self.assertEqual(flag["signs"]["payments.csv"]["refunds"], 1)
        hsa = self.pays("Date,Description,Withdrawal,Deposit,Balance\n2026-01-05,Payroll contribution,,200.00,200.00\n"
                        "2026-01-10,Lakeside Clinic,40.00,,160.00\n2026-02-05,Payroll contribution,,200.00,360.00\n"
                        "2026-02-11,Corner Pharmacy,12.50,,347.50\n")
        self.assertEqual(self.amounts(hsa), [("Lakeside Clinic", 40.0), ("Corner Pharmacy", 12.5)])
        self.assertTrue(any("no amount that could be read" in w for w in hsa["warnings"]), hsa["warnings"])


class NonAsciiDigits(Written):
    """Another script's digits in an amount or date: unread, like any malformed one (#1866)."""
    def test_amount_is_unread(self):
        for v in ("\u0661\u0662\u066b\u0665", "1,\u0662\u0663\u0664", "$\u0664\u0665"):
            self.assertIsNone(claims_csv._money(v, False), v)
        self.assertEqual(claims_csv._money("$45", False), 45.0)

    def test_claim_dated_in_other_digits_is_left_out(self):
        for mod in (claims_uhc, claims_bcbs):
            self.assertEqual(mod.iso("\u0662\u0660\u0662\u0666-\u0660\u0663-\u0660\u0662"), None)


if __name__ == "__main__":
    unittest.main()
