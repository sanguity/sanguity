#!/usr/bin/env python3
"""The medication timeline (server/medications.py, issue #50): listings grouped by medication, laid out as spans
with their dose changes, stops, prescribers and RxNorm codes, and pharmacy fills marked; hidden records left out;
the result in the records the page loads (only when there are medications, never stored from an import), with a
correction applied; and the FHIR importer's prescriber, end date and RxNorm code. Fictional data only.

  python3 tests/test_medications.py
"""
import json, os, shutil, sys, tempfile, unittest
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-meds-test-")
BUILD = os.path.join(TMP, "build")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=BUILD,
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "config", "corrections.json"))
for d in ("records", "keys", "build", "config"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, db as dbm, main, medications, records, summary   # noqa: E402
from server.importers import fhir   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = "harbour lantern pebble crow"


def med(i, t, title, **d):
    return {"id": i, "t": t, "k": "med", "title": title}, {"type": "med", **d}


def records_of(*rows, rx=()):
    events, details = [], {}
    for e, d in rows:
        events.append(e)
        details[str(e["id"])] = d
    events += list(rx)
    return {"events": events, "details": details}


def fill(i, t, title, **extra):
    return {"id": i, "t": t, "k": "rx", "title": title, "sub": extra.pop("sub", "Pharmacy fill"), **extra}


class Rules(unittest.TestCase):
    def test_grouped_by_the_drug_not_its_strength_or_spelling(self):
        for name in ("Fictorin 5 mg tablet", "FICTORIN 10MG TAB", "fictorin (Brandix) 2.5 mg oral tablet", "Fictorin HCl 5 mg"):
            self.assertEqual(medications.med_key(name), "fictorin", name)
        self.assertEqual(medications.med_key("Examplo acid 400 mg"), "examplo acid")
        self.assertEqual(medications.med_key("Examplomab"), "examplomab")

    def test_names_apart_after_a_digit_and_combinations_apart(self):   # #1191
        """Vitamin B12 and Vitamin B6 (names differing after a digit) are two medications, as are a drug and its
        combination product; a name starting with a form word (Potassium chloride) groups its strengths as one."""
        k = medications.med_key
        for a, b in (("Vitamin B12 1000 mcg tablet", "Vitamin B6 50 mg tablet"), ("Vitamin D3 2000 unit capsule", "Vitamin D2 50000 unit capsule"),
                     ("Coenzyme Q10 100 mg", "Coenzyme 100 mg"), ("Omega-3 1000 mg", "Omega-6"),
                     ("Amlodipine 5 mg tablet", "Amlodipine 5 mg-benazepril 20 mg capsule"),
                     ("Acetaminophen 325 MG Oral Tablet", "Acetaminophen 325 MG / Oxycodone Hydrochloride 5 MG Oral Tablet"),
                     ("Losartan 50 mg", "Losartan 50 mg-hydrochlorothiazide 12.5 mg")):
            self.assertNotEqual(k(a), k(b), (a, b))
        for a, b in (("Vitamin B12 1000 mcg tablet", "VITAMIN B-12 500MCG TAB"), ("Potassium chloride ER 20 mEq tablet", "Potassium chloride ER 10 mEq tablet"),
                     ("Amlodipine 5 mg-benazepril 20 mg capsule", "Amlodipine-benazepril 5-20 mg capsule"), ("Insulin glargine 100 unit/mL", "Insulin glargine"),
                     ("Losartan potassium 50 mg", "Losartan 100 mg tablet"), ("Humalog Mix 75/25", "Humalog Mix 50/50"), ("5-fluorouracil cream", "5-Fluorouracil 5% cream"),
                     # a unit's denominator isn't a second ingredient (RxNorm names)
                     ("albuterol 0.09 MG/ACTUAT Metered Dose Inhaler", "Albuterol 90 mcg inhaler"),
                     ("fluticasone propionate 0.05 MG/ACTUAT Nasal Spray", "Fluticasone propionate 50 mcg nasal spray"),
                     ("fentanyl 0.025 MG/HR Transdermal System", "Fentanyl 25 mcg/hr patch"),
                     ("Fluticasone-salmeterol 250-50 mcg/dose inhaler", "fluticasone-salmeterol"),
                     ("Amoxicillin 250 MG/5ML Oral Suspension", "Amoxicillin 500 mg capsule"),
                     ("mupirocin 20 MG/G Topical Ointment 22 g", "Mupirocin 2% ointment"),
                     ("hydrocortisone 10 MG/G topical cream 30 g tube", "hydrocortisone 10 MG/G Topical Cream")):
            self.assertEqual(k(a), k(b), (a, b))
        self.assertEqual([k(n) for n in ("Vitamin B12 1000 mcg tablet", "Potassium chloride ER 20 mEq tablet", "Sodium chloride 0.9% nasal spray",
                                         "Amlodipine 5 mg-benazepril 20 mg capsule", "Oral rehydration salts")],
                         ["vitamin b12", "potassium chloride", "sodium chloride", "amlodipine-benazepril", "oral rehydration salts"])
        data = records_of(*[med(i, "2025-01-10" if i < 4 else "2025-02-01", t, status="Active") for i, t in enumerate((
            "Vitamin B12 1000 mcg tablet", "Amlodipine 5 mg tablet", "Potassium chloride ER 20 mEq tablet",
            "Fictorin 5 mg tablet", "Vitamin B6 50 mg tablet", "Amlodipine 5 mg-benazepril 20 mg capsule", "Potassium chloride ER 10 mEq tablet"))])
        meds = medications.history(data)
        self.assertEqual(sorted((m["name"], len(m["spans"]), m["spans"][-1]["open"], len(m["changes"])) for m in meds),
                         [("Amlodipine 5 mg tablet", 1, True, 0), ("Amlodipine 5 mg-benazepril 20 mg capsule", 1, True, 0), ("Fictorin 5 mg tablet", 1, True, 0),
                          ("Potassium chloride ER 10 mEq tablet", 2, True, 1), ("Vitamin B12 1000 mcg tablet", 1, True, 0), ("Vitamin B6 50 mg tablet", 1, True, 0)],
                         "each current; potassium chloride's strength a dose change")

    def test_a_medicine_last_on_an_earlier_visits_list_isnt_current_nor_said_to_be_stopped(self):
        """The newest visit's list hasn't got it: its history ends on the day it was last listed, and nothing says it was
        stopped. Where any listing still has it, that one is its latest, and it's current."""
        last = "Last on a visit's list 2026-03-14"

        def spans(*rows):
            data = records_of(*[med(i, t, "Fictorin 5 mg tablet", instructions=dose, status=status, **more)
                                for i, (t, dose, status, more) in enumerate(rows)])
            (m,) = medications.history(data)
            return [(s["from"], s["to"], s["open"], s["stopped"], s["status"]) for s in m["spans"]], bool(summary._medications({**data, "medications": [m]}, "2026-12-20"))
        self.assertEqual(spans(("2025-01-10", "1 daily", last, {})), ([("2025-01-10", "2026-03-14", False, False, last)], False))
        self.assertEqual(spans(("2025-01-10", "1 daily", last, {"end": "2027-01-10"})), ([("2025-01-10", "2026-03-14", False, False, last)], False),
                         "an end date its list since then no longer gives")
        self.assertEqual(spans(("2025-01-10", "1 daily", last, {"end": "2025-02-10"}))[0][0][1:4], ("2025-02-10", False, True), "it ended before")
        for name, t in (("dated earlier", "2024-06-01"), ("the same day", "2025-01-10"), ("dated later", "2026-06-14")):
            with self.subTest(name):
                got, current = spans(("2025-01-10", "1 daily", last, {}), (t, "2 daily", "Active", {}))
                self.assertEqual(([s for s in got if s[2]], current), ([(t, None, True, False, "Active")], True))
        for one, two in ((last, "Active"), ("Active", last)):
            self.assertEqual(spans(("2025-01-10", "1 daily", one, {}), ("2025-01-10", "1 daily", two, {})),
                             ([("2025-01-10", None, True, False, "Active")], True), "another source still lists it")
        self.assertEqual([medications.last_listed(s) for s in (last, "Active", "", None, "Last on a visit's list")], ["2026-03-14", None, None, None, None])

    def test_a_strength_last_listed_beside_others(self):
        """One strength last on an earlier visit's list is never current, ends none that's listed still, and isn't said to be
        stopped; the medication is known by one that's current, else by the one listed last, its history from its first day."""
        def last(day):
            return "Last on a visit's list " + day
        A, on = "Active", "2026-03-14"

        def m(*rows):
            (one,) = medications.history(records_of(*[med(i, t, f"Fictorin {n} mg tablet", instructions=f"{n} daily", status=status, **({"end": end[0]} if end else {}))
                                                      for i, (t, n, status, *end) in enumerate(rows)]))
            return one
        for why, rows, known, current, stop, ended in (
                ("dated after a live one", [("2025-01-10", 5, A), ("2025-06-01", 10, last(on))], 5, [5], None, None),
                ("dated before it", [("2025-01-10", 10, last(on)), ("2025-06-01", 5, A)], 5, [5], None, None),
                ("the same strength, dated after", [("2025-01-10", 5, A), ("2025-03-01", 10, A), ("2025-06-01", 5, last(on))], 10, [5, 10], None, None),
                ("the same strength alone", [("2025-01-10", 5, A), ("2025-06-01", 5, last(on))], 5, [5], None, None),
                ("between two live ones", [("2025-01-10", 5, A), ("2025-02-01", 5, last(on)), ("2025-03-01", 10, A)], 10, [5, 10], None, None),
                ("both last listed", [("2025-01-10", 5, last("2025-05-01")), ("2025-06-01", 10, last(on))], 10, [], None, None),
                ("both, the earlier one listed later", [("2025-01-10", 5, last(on)), ("2025-06-01", 10, last("2025-09-01"))], 5, [], None, None),
                ("another stopped after it", [("2025-01-10", 5, last(on)), ("2025-06-01", 10, "Stopped", "2025-09-01")], 5, [], None, "2025-09-01"),
                ("the same strength stopped after it", [("2025-01-10", 5, last(on)), ("2025-06-01", 5, "Stopped", "2025-09-01")], 5, [], "2025-09-01", None),
                ("one stopped before it", [("2025-01-10", 5, "Stopped", "2025-02-01"), ("2025-06-01", 10, last(on))], 10, [], None, None),
                ("a live one, one stopped, one last listed", [("2025-01-10", 5, A), ("2025-03-01", 10, "Stopped", "2025-04-01"), ("2025-06-01", 20, last(on))], 5, [5], None, "2025-04-01"),
                ("a live one with an end to come", [("2025-01-10", 5, A, "2027-06-01"), ("2025-06-01", 10, last(on))], 5, [5], "2027-06-01", None)):
            with self.subTest(why):
                one = m(*rows)
                self.assertEqual((one["name"], one["start"], one["stop"], one.get("ended")), (f"Fictorin {known} mg tablet", "2025-01-10", stop, ended))
                self.assertEqual([s["from"] for s in one["spans"]], sorted(s["from"] for s in one["spans"]))
                self.assertEqual(medications.periods(one)[0][0], "2025-01-10")
                self.assertEqual(sorted(int(s["title"].split()[1]) for s in one["spans"] if medications.runs(s, "2026-12-20")), current)
                gone = [s for s in one["spans"] if medications.last_listed(s["status"])]
                self.assertEqual([(s["stopped"], s["open"], medications.till(s)) for s in gone], [(False, False, "")] * len(gone))
                self.assertEqual([s["to"] for s in gone if s is medications.lead(one["spans"])], [on] * bool(gone and not current and not stop))
                self.assertEqual(sorted(r["name"] for r in summary._medications({"medications": [one]}, "2026-12-20")), sorted(f"Fictorin {n} mg tablet" for n in current))
        # of one listing from two sources, one that still has it stands, whichever is read first; of two that don't, the later day
        for one, two, want in ((last(on), "", ""), ("", last(on), ""), (last(on), last("2025-02-01"), last(on)), (last("2025-02-01"), last(on), last(on))):
            (s,) = m(("2025-01-10", 5, one), ("2025-01-10", 5, two))["spans"]
            self.assertEqual((s["status"], s["open"]), (want, not want))
        for one, two in ((last(on), A), (A, last(on))):
            (s,) = m(("2025-01-10", 5, one, *["2026-06-01"] * (one != A)), ("2025-01-10", 5, two, *["2026-06-01"] * (two != A)))["spans"]
            self.assertEqual((s["status"], s["open"]), (A, True), "an end only the list that hasn't got it since gave")

    def test_start_dose_change_and_stop_as_spans_with_fills_marked(self):
        data = records_of(
            med(1, "2025-02-03T09:00:00", "Fictorin 5 mg tablet", instructions="Take 1 tablet daily", status="Active",
                src="Fictional Clinic", prescriber="Dr. Rowan Vale", rxnorm="9990001"),
            med(2, "2025-05-12T10:00:00", "Fictorin 10 mg tablet", instructions="Take 1 tablet daily", status="Active",
                src="Fictional Clinic", prescriber="Dr. Rowan Vale", rxnorm="9990002"),
            med(3, "2025-08-20T10:00:00", "Fictorin 10 mg tablet", instructions="Take 1 tablet daily", status="Discontinued",
                src="Fictional Clinic", end="2025-09-30"),
            rx=[fill(4, "2025-02-05T17:00:00", "FICTORIN 5MG TAB", sub="Pharmacy fill · 30-day supply"),
                fill(5, "2025-05-14T17:00:00", "FICTORIN 10MG TAB")])
        data["details"]["5"] = {"type": "claim", "kind": "Pharmacy", "provider": "Corner Pharmacy", "daysSupply": 90}
        (m,) = medications.history(data)
        self.assertEqual((m["name"], m["key"], m["rxnorm"], m["start"], m["stop"]),
                         ("Fictorin 10 mg tablet", "fictorin", ["9990001", "9990002"], "2025-02-03", "2025-09-30"))
        self.assertEqual([(s["from"], s["to"], s["open"], s["stopped"], s["title"]) for s in m["spans"]],
                         [("2025-02-03", "2025-05-12", False, False, "Fictorin 5 mg tablet"),
                          ("2025-05-12", "2025-09-30", False, True, "Fictorin 10 mg tablet")])
        self.assertEqual(m["spans"][1]["ids"], [2, 3])   # listed again, unchanged, then stopped: one span
        self.assertEqual(m["spans"][1]["status"], "Discontinued")
        self.assertEqual(m["spans"][0]["prescriber"], "Dr. Rowan Vale")
        self.assertEqual(m["changes"], [{"t": "2025-05-12", "from": "Fictorin 5 mg tablet · Take 1 tablet daily",
                                         "to": "Fictorin 10 mg tablet · Take 1 tablet daily", "id": 2}])
        self.assertEqual([(f["t"], f["id"], f["pharmacy"], f["supply"], f["quantity"], f["void"]) for f in m["fills"]],
                         [("2025-02-05", 4, None, 30, None, None), ("2025-05-14", 5, "Corner Pharmacy", 90, None, None)])

    def test_a_supply_of_thousands_of_digits_is_none(self):
        """(#1186) a fill's supply written as 5,000 digits (in daysSupply, or its sub's "-day supply") made its profile's
        records answer 500 until the import was undone: int() refuses more than 4,300 digits. And "²", which isdigit()
        passes and int() refuses. At most 4 digits are read. And 1e999, which json reads as infinity and writes as Infinity."""
        rx = [fill(1, "2025-02-05T17:00:00", "FICTORIN 5MG TAB", sub="Pharmacy fill · " + "9" * 5000 + "-day supply"),
              fill(2, "2025-03-05T17:00:00", "FICTORIN 5MG TAB", sub="Pharmacy fill · 9999-day supply"),
              fill(3, "2025-04-05T17:00:00", "FICTORIN 5MG TAB"), fill(4, "2025-05-05T17:00:00", "FICTORIN 5MG TAB"),
              fill(5, "2025-06-05T17:00:00", "FICTORIN 5MG TAB"), fill(6, "2025-07-05T17:00:00", "FICTORIN 5MG TAB")]
        data = records_of(med(9, "2025-02-01T09:00:00", "Fictorin 5 mg tablet", status="Active"), rx=rx)
        data["details"].update({"3": {"type": "claim", "daysSupply": "9" * 5000}, "4": {"type": "claim", "daysSupply": "\u00b2"},
                                "5": {"type": "claim", "daysSupply": " 30 "}, "6": {"type": "claim", "daysSupply": 1e999}})
        (m,) = medications.history(data)
        self.assertEqual([(f["id"], f["supply"]) for f in m["fills"]], [(1, None), (2, 9999), (3, None), (4, None), (5, 30), (6, None)])
        self.assertIsNone(medications.SUPPLY.search("9" * 5000 + "-day supply"))   # the FHIR export's too

    def test_a_fill_keeps_its_quantity(self):   # refill 1: the count reads "60 TAB" against the schedule's unit
        rx = [fill(i, f"2025-0{i}-05T17:00:00", "FICTORIN 5MG TAB") for i in range(1, 7)]
        data = records_of(med(9, "2025-01-01", "Fictorin 5 mg tablet", status="Active"), rx=rx)
        data["details"].update({"1": {"type": "med", "quantity": "60 TAB", "daysSupply": 30}, "2": {"type": "med", "quantity": 60},
                                "3": {"type": "med", "quantity": "9" * 5000}, "4": {"type": "med", "quantity": {"value": 60}},
                                "5": {"type": "med", "quantity": ["60"]}})
        (m,) = medications.history(data)
        self.assertEqual([f["quantity"] for f in m["fills"]], ["60 TAB", "60", "9" * 40, None, None, None])

    def test_a_denied_or_replaced_claim_is_void(self):   # refill 1: kept, marked, never the count's
        said = {"Denied": "denied", "PROVIDER_DENIED": "denied", "DENIED - NOT COVERED": "denied", "Rejected": "denied",
                "Not covered": "denied", "Replaced": "replaced", "Paid": None, "PROCESSED": None, "Pending": None, "": None}
        rx = [fill(i, f"2025-02-{i:02d}T12:00:00", "FICTORIN 5MG TAB") for i in range(1, len(said) + 4)]
        data = records_of(med(99, "2025-01-01", "Fictorin 5 mg tablet", status="Active"), rx=rx)
        for i, status in enumerate(said, 1):
            data["details"][str(i)] = {"type": "claim", "kind": "Pharmacy", "status": status}
        n = len(said)
        data["details"][str(n + 1)] = {"type": "claim", "kind": "Pharmacy", "status": "Paid", "denied": ["Quantity limit"]}   # paid: filled
        data["details"][str(n + 2)] = {"type": "claim", "kind": "Pharmacy", "status": "Paid", "replacedBy": "fhir:EOB/2"}
        data["details"][str(n + 3)] = {"type": "med", "status": "Denied"}   # a dispense, never a claim's verdict
        (m,) = medications.history(data)
        self.assertEqual([f["void"] for f in m["fills"]], [*said.values(), None, "replaced", None])
        self.assertEqual(len(m["fills"]), n + 3, "every fill kept")

    def test_a_hidden_replaced_claim_stays_out(self):   # the importer hides a replaced claim (_fhir_claims.py:319)
        data = records_of(med(9, "2025-01-01", "Fictorin 5 mg tablet", status="Active"),
                          rx=[fill(1, "2025-02-05T12:00:00", "FICTORIN 5MG TAB", hidden=1), fill(2, "2025-02-06T12:00:00", "FICTORIN 5MG TAB")])
        data["details"]["1"] = {"type": "claim", "status": "Replaced", "replacedBy": "x"}
        (m,) = medications.history(data)
        self.assertEqual([(f["id"], f["void"]) for f in m["fills"]], [(2, None)])

    def test_no_end_in_the_records_is_open(self):
        (m,) = medications.history(records_of(med(1, "2026-01-10", "Examplomab 10 mg", instructions="Once daily", status="Active")))
        self.assertEqual((m["spans"][0]["to"], m["spans"][0]["open"], m["stop"]), (None, True, None))

    def test_stopped_without_a_date_ends_where_it_was_listed(self):
        (m,) = medications.history(records_of(med(1, "2026-01-10", "Examplomab 10 mg", status="Completed")))
        self.assertEqual((m["spans"][0]["from"], m["spans"][0]["to"], m["spans"][0]["stopped"]), ("2026-01-10", "2026-01-10", True))

    def test_stopped_then_started_again_is_not_a_dose_change(self):
        (m,) = medications.history(records_of(
            med(1, "2025-01-01", "Examplomab 10 mg", instructions="Once daily", status="Active", end="2025-02-01"),
            med(2, "2025-06-01", "Examplomab 20 mg", instructions="Once daily", status="Active")))
        self.assertEqual([(s["from"], s["to"]) for s in m["spans"]], [("2025-01-01", "2025-02-01"), ("2025-06-01", None)])
        self.assertEqual(m["changes"], [])

    def test_the_same_listing_from_two_sources_is_one(self):
        (m,) = medications.history(records_of(
            med(1, "2025-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active", src="Clinic A"),
            med(2, "2025-03-01", "fictorin 5 mg tablet", instructions="once daily", src="Clinic B", prescriber="Dr. Ash Imaginary")))
        (s,) = m["spans"]
        self.assertEqual((s["ids"], s["sources"], s["prescriber"], s["status"]), ([1, 2], ["Clinic A", "Clinic B"], "Dr. Ash Imaginary", "Active"))

    def test_an_end_after_the_next_listing_gives_way_to_it(self):
        (m,) = medications.history(records_of(
            med(1, "2025-01-01", "Fictorin 5 mg", instructions="Once daily", end="2025-12-31"),
            med(2, "2025-04-01", "Fictorin 5 mg", instructions="Twice daily")))
        self.assertEqual([(s["from"], s["to"], s["stopped"]) for s in m["spans"]], [("2025-01-01", "2025-04-01", False), ("2025-04-01", None, False)])
        self.assertEqual(len(m["changes"]), 1)

    def test_one_strength_written_two_ways_is_one(self):
        """RxNorm's spellings beside a clinic's (UNT and unit, MG/G or MG/ML and %), a count, or a pack's size only
        one gives: one strength, so one current listing; strengths that differ stay two."""
        apart = lambda a, b: medications.apart(medications._strengths(a), medications._strengths(b))   # noqa: E731
        for a, b in (("Insulin glargine 100 UNT/ML Injectable Solution", "Insulin glargine 100 unit/mL"), ("Vitamin D3 1,000 IU", "Vitamin D3 1000 unit capsule"),
                     ("Mupirocin 20 MG/G Topical Ointment", "Mupirocin 2% ointment"), ("Hydrocortisone 10 MG/G Topical Cream", "Hydrocortisone 1% cream"),
                     ("Timolol 5 MG/ML Ophthalmic Solution", "Timolol 0.5% eye drops"), ("Metformin 500 mg (#60)", "Metformin 500 mg (#180)"),
                     ("Heparin 5000 UNT/ML", "Heparin 5,000 units/mL"), ("Lispro 100 [IU]/mL", "Lispro 100 unit/mL"), ("Lispro 100 unit/mL 3 mL pen", "Lispro 100 unit/mL"),
                     ("Tacrolimus 1mg capsule, 90 day supply", "Tacrolimus 1 mg capsule 30 ct"), ("Levothyroxine 0.05 MG", "Levothyroxine 50 mcg"),
                     ("Morphine 10 MG/ML", "Morphine 10 mg"), ("Lisinopril 10", "Lisinopril 10 mg tablet"), ("Lisinopril", "Lisinopril 10 mg")):
            self.assertEqual((apart(a, b), apart(b, a)), (False, False), (a, b))
        for a, b in (("Tacrolimus 1 mg", "Tacrolimus 0.5 mg"), ("Insulin 100 unit/mL", "Insulin 300 unit/mL"), ("Insulin 100 UNT/ML", "Insulin 300 unit/mL"), ("Humalog Mix 75/25", "Humalog Mix 50/50"),
                     ("Humalog Mix 75/25 100 unit/mL", "Humalog Mix 50/50 100 unit/mL"), ("Hydrocortisone 1%", "Hydrocortisone 2.5%"), ("Hydrocortisone 10 MG/G", "Hydrocortisone 2.5%"),
                     ("Amlodipine-benazepril 5-20 mg", "Amlodipine-benazepril 10-20 mg"), ("Warfarin 5 mg (#30)", "Warfarin 1 mg (#30)"), ("Lisinopril 10", "Lisinopril 20"),
                     ("Lisinopril 10", "Lisinopril 20 mg"), ("Amoxicillin 125 mg/5 mL", "Amoxicillin 250 mg/5 mL")):
            self.assertEqual((apart(a, b), apart(b, a)), (True, True), (a, b))
        from server import summary
        data = records_of(med(1, "2026-01-05", "Insulin glargine 100 UNT/ML Injectable Solution", status="Active"), med(2, "2026-03-05", "Insulin glargine 100 unit/mL", status="Active"))
        data["medications"] = medications.history(data)
        self.assertEqual([x["since"] for x in summary._medications(data, "2026-11-29")], ["2026-03-05"])

    def test_two_strengths_are_never_taken_for_one(self):
        """However a title writes a strength, another is another: what can't be read makes two differ, as a strength left out
        is worse than one listed twice. One strength in two ways that are read is one."""
        apart = lambda a, b: medications.apart(medications._strengths(a), medications._strengths(b))   # noqa: E731
        for a, b in (("Sinemet 25 mg-100 mg tablet", "Sinemet 25 mg-250 mg tablet"), ("Losartan-hydrochlorothiazide 100 mg-12.5 mg", "Losartan-hydrochlorothiazide 100 mg-25 mg"),
                     ("Lisinopril-hydrochlorothiazide 20 mg-12.5 mg", "Lisinopril-hydrochlorothiazide 20 mg-25 mg"), ("Exforge HCT 5-160-12.5 mg", "Exforge HCT 5-160-25 mg"),
                     ("Prednisone 2,5 mg", "Prednisone 25 mg"), ("Levothyroxine 12,5 mcg", "Levothyroxine 125 mcg"), ("Digoxin 0,125 mg", "Digoxin 125 mg"), ("Vitamin C 1.000 mg", "Vitamin C 1 mg"),
                     ("Insulin glargine 100u/mL", "Insulin glargine 300u/mL"), ("Warfarin 5mgs", "Warfarin 1mgs"), ("Levothyroxine 100mcgs", "Levothyroxine 25mcgs"), ("Warfarin 5-mg tablet", "Warfarin 1-mg tablet"),
                     ("Enoxaparin 100 mg/mL 0.4 mL syringe", "Enoxaparin 100 mg/mL 0.6 mL syringe"), ("Enoxaparin 40 mg/0.4 mL", "Enoxaparin 60 mg/0.6 mL"), ("Lispro 100 unit/mL 3 mL pen", "Lispro 100 unit/mL 10 mL vial"),
                     ("Warfarin 2½ mg", "Warfarin 2 mg"), ("Warfarin 2 1/2 mg", "Warfarin 2 mg"), ("Warfarin ½ mg", "Warfarin 5 mg"), ("Morphine 20 mg/mL", "Morphine 20 mg/5 mL"),
                     # the same numbers another way round, or one of them twice
                     ("Perindopril arginine 5 mg/10 mg", "Perindopril arginine 10 mg/5 mg"), ("Vytorin 10-10 mg", "Vytorin 10-20 mg"), ("Lamotrigine 25mg/100mg starter", "Lamotrigine 100 mg"), ("Novolin 70/30 100 unit/mL", "Novolin 100 unit/mL"),
                     # a unit that isn't known, and numbers that can't be told
                     ("Thyroid 5 grains", "Thyroid 5 mg"), ("Thyroid 1 grain", "Thyroid 2 grain"), ("Penicillin 1.2 million units", "Penicillin 2.4 million units"), ("Heparin 1 000 units", "Heparin 2 000 units"),
                     ("Fictorin 5\u338e", "Fictorin 1\u338e"), ("Fictorin 1e3 mg", "Fictorin 2e3 mg"), ("Fictorin 5 mg 2 widgets", "Fictorin 5 mg 3 widgets"), ("Fictorin 9" + "9" * 400, "Fictorin 8" + "9" * 400),
                     ("Metoprolol 50 ER", "Metoprolol 100 ER"), ("Tylenol #3", "Tylenol #4")):
            self.assertEqual((apart(a, b), apart(b, a)), (True, True), (a, b))
        for a, b in (("hydrochlorothiazide 12.5 MG / lisinopril 10 MG Oral Tablet", "Lisinopril-hydrochlorothiazide 10-12.5 mg tablet"), ("Carbidopa-levodopa 25 mg-100 mg", "Carbidopa-levodopa 25-100 mg"), ("Amoxicillin 250 mg/5 mL", "Amoxicillin 250 mg per 5 mL"), ("Amoxicillin 250 mg/5 mL", "Amoxicillin 250 MG / 5 ML"),
                     ("Ezetimibe 10 MG / simvastatin 10 MG", "Ezetimibe-simvastatin 10-10 mg"), ("Levothyroxine 50 mcg (0.05 mg)", "Levothyroxine 50 mcg"), ("Vitamin D3 25 mcg (1000 units)", "Vitamin D3 25 mcg"),
                     ("Humalog Mix 75/25 100 unit/mL", "Humalog Mix 75/25 KwikPen"), ("Prednisone 5 mg 30 tablets", "Prednisone 5 mg"), ("Fictorin 5 widgets", "Fictorin 5 widgets")):
            self.assertEqual((apart(a, b), apart(b, a)), (False, False), (a, b))
        ways = [lambda n: f"Fictorin {n:g} mg tablet", lambda n: f"FICTORIN {n:g}MG TAB", lambda n: f"Fictorin {n:g}-mg", lambda n: f"Fictorin {n * 1000:.9g} mcg", lambda n: f"Fictorin {n * 1000:.9g}µg (#30)",
                lambda n: f"Fictorin {n / 1000:.7f} g", lambda n: f"Fictorin ({n:g} milligrams) capsule", lambda n: f"Fictorin {n:g}".replace(".", ",") + " mgs", lambda n: f"Fictorin {n:g}", lambda n: f"Fictorin {n:g} MG/ML"]
        for x in (0.25, 1, 2.5, 5, 12.5, 25, 125, 1500):
            for y in (0.25, 1, 2.5, 5, 12.5, 25, 125, 1500):
                for a in ways:
                    for b in ways:
                        self.assertEqual(apart(a(x), b(y)), x != y, (a(x), b(y)))
        for title in ("9" * 200000, "½" * 200000, "5 mg/" * 40000, "1," * 100000, "a" * 200000):   # (read once through)
            medications._strengths("Fictorin 1 mg " + title)

    def test_one_prescription_from_two_portals_is_listed_once(self):
        """The same strength listed from the same day by two sources, in each one's words, is one current medicine on the
        summary, the card, a share link and the page; two strengths from the same day are two."""
        from server import summary

        def current(*rows):
            data = records_of(*rows)
            data["medications"] = medications.history(data)
            m = data["medications"][0]
            shared = [medications.lead(m["spans"]), *medications.beside(m["spans"])]
            got = sorted(x["name"] for x in summary._medications(data, "2026-11-29"))
            self.assertEqual(sorted(s["title"] for s in shared), got)
            if shutil.which("node") or os.environ.get("CI"):
                from pagejs import page_js
                self.assertEqual(page_js(f"DATA.medications = {json.dumps([m])}, medsLoad(), [medLead(MEDS[0]), ...medBeside(MEDS[0])].map(s => s.title).sort()",
                                         ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;"), got)
            return got
        a = lambda i=1, t="2026-01-05", **k: med(i, t, "Lisinopril 10 mg tablet", **{"instructions": "Take 1 tablet by mouth daily", "status": "Active", "src": "Clinic A", **k})   # noqa: E731
        b = lambda i=2, t="2026-01-05", **k: med(i, t, "LISINOPRIL 10 MG TAB", **{"instructions": "1 po qd", "status": "Active", "src": "Hospital B", **k})   # noqa: E731
        five = lambda i, t="2026-01-05", **k: med(i, t, "Lisinopril 5 mg tablet", **{"instructions": "1 at night", "status": "Active", **k})   # noqa: E731
        self.assertEqual(current(a(), b()), ["LISINOPRIL 10 MG TAB"])
        self.assertEqual(current(a(), b(), med(3, "2026-01-05", "Lisinopril", status="Active", instructions="daily")), ["Lisinopril"])
        self.assertEqual(current(a(), b(), five(3)), ["LISINOPRIL 10 MG TAB", "Lisinopril 5 mg tablet"])
        # the two of them beside a later strength, taken or stopped
        self.assertEqual(current(a(), b(), five(3, "2026-03-05")), ["LISINOPRIL 10 MG TAB", "Lisinopril 5 mg tablet"])
        self.assertEqual(current(a(), b(), five(3, "2026-03-05", status="Stopped")), ["LISINOPRIL 10 MG TAB"])
        data = records_of(a(), b(status="Intended"))
        self.assertEqual([x["name"] for x in summary._medications({**data, "medications": medications.history(data)}, "2026-11-29")], ["Lisinopril 10 mg tablet"], "one not said to be taken hides none")
        # stopped by one of the two only: the one that says it's taken, beside another strength too, whichever is first
        self.assertEqual(current(a(), b(status="Stopped")), ["Lisinopril 10 mg tablet"])
        self.assertEqual(current(a(), b(status="Stopped"), five(3, "2026-03-05")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        self.assertEqual(current(a(2), b(1, status="Stopped"), five(3, "2026-03-05")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        # an end given by one of the two only (to come, or past), or by both: the one that's taken the longest
        for end in ("2999-01-01", "2026-06-01"):
            self.assertEqual(current(a(), b(end=end)), ["Lisinopril 10 mg tablet"])
            self.assertEqual(current(a(2), b(1, end=end)), ["Lisinopril 10 mg tablet"])
            self.assertEqual(current(a(), b(end=end), five(3, "2026-03-05")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        self.assertEqual(current(a(end="2999-01-02"), b(end="2999-01-01")), ["Lisinopril 10 mg tablet"])
        # a strength with an end to come beside one without, and two with one each
        self.assertEqual(current(a(), five(3, "2026-03-05", end="2999-01-01")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        self.assertEqual(current(a(end="2999-01-02"), five(3, "2026-03-05", end="2999-01-01")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        self.assertEqual(current(a(instructions="1 daily"), five(3, "2026-03-05", instructions="1 daily", end="2999-01-01")), ["Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])
        # a schedule from before one of them ended still ends with it, though the other goes on
        for words in ("1 daily", "2 daily"):
            (m,) = medications.history(records_of(a(instructions="1 daily"), five(3, "2026-03-05", instructions=words, end="2026-06-01")))
            self.assertEqual((m["name"], m["stop"], m["ended"]), ("Lisinopril 10 mg tablet", None, "2026-06-01"))
        # one with no strength given doesn't stand for two
        self.assertEqual(current(a(), five(2), med(3, "2026-01-05", "Lisinopril", status="Active", instructions="daily")), ["Lisinopril", "Lisinopril 10 mg tablet", "Lisinopril 5 mg tablet"])

    def test_one_on_hold_isnt_taken_until_its_stop(self):
        """On hold with a stop still to come is still on hold: not current anywhere, whether it's one's own entry, a listing
        set to On hold with a stop, or one the records have on hold that is given one."""
        from server import summary
        now, ahead = "2026-11-29", "2026-12-08"
        row = {"id": 1, "key": "methotrexate", "own": False}
        def listed(status, *more):   # noqa: E306
            return medications.history(records_of(med(1, "2026-01-05", "Methotrexate 2.5 mg", instructions="weekly", status=status), *more))[0]
        for word in ("On hold", "held", "Suspended", "Completed"):
            for m in (medications._own_med({"key": "own:0a1b2c3d", "name": "Methotrexate", "start": "2026-01-05", "stop": ahead, "status": word}),
                      medications.apply(listed("Active"), {**row, "status": word, "stop": ahead}), medications.apply(listed(word), {**row, "stop": ahead}),
                      medications.apply(listed("Active", med(2, "2026-03-05", "Methotrexate 10 mg", instructions="weekly", status="Active")), {**row, "status": word, "stop": ahead})):
                self.assertEqual((medications.current(m, now), summary._medications({"medications": [m]}, now)), (False, []), (word, m["spans"]))
        for word in ("Stopped", "Active", ""):   # a planned stop
            m = medications.apply(listed("Active"), {**row, "status": word, "stop": ahead})
            self.assertEqual((medications.current(m, now), len(summary._medications({"medications": [m]}, now))), (True, 1), word)

    def test_two_strengths_listed_as_active_are_both_current(self):
        """A listing the records give as active isn't ended by a later one of another strength: which it is, taken together
        or a dose changed, can't be told, so the summary and the card list both. One the records stopped, or one listed
        again in its own strength, isn't."""
        from server import summary
        T1 = med(1, "2026-02-01", "Tacrolimus 1 mg capsule", instructions="2 capsules twice daily", status="Active", src="Clinic A")
        T2 = med(2, "2026-03-10", "Tacrolimus 0.5 mg capsule", instructions="1 capsule every morning", status="Active", src="Clinic A")

        def current(*rows, now="2026-11-29"):
            data = records_of(*rows)
            data["medications"] = medications.history(data)
            return data["medications"][0], [(x["name"], x["instructions"], x["since"]) for x in summary._medications(data, now)]
        m, got = current(T1, T2)
        self.assertEqual(got, [("Tacrolimus 0.5 mg capsule", "1 capsule every morning", "2026-03-10"), ("Tacrolimus 1 mg capsule", "2 capsules twice daily", "2026-02-01")])
        self.assertEqual((m["stop"], medications.current(m, "2026-11-29")), (None, True))
        # the later one stopped: the first is still what's taken, by its own name, with no stop
        m, got = current(med(1, "2026-01-05", "Warfarin 5 mg tablet", instructions="1 tablet daily", status="Active"),
                         med(2, "2026-04-01", "Warfarin 1 mg tablet", instructions="1 tablet with the 5 mg", status="Stopped"))
        self.assertEqual((got, m["name"], m["stop"], medications.current(m, "2026-11-29"), medications.gaps(m), medications.listed(m)["dose"]),
                         ([("Warfarin 5 mg tablet", "1 tablet daily", "2026-01-05")], "Warfarin 5 mg tablet", None, True, [], "1 tablet daily"))
        # with the same instructions: listed both, while the later one isn't stopped
        same = {"instructions": "1 tablet daily", "status": "Active"}
        self.assertEqual(len(current(med(1, "2026-01-05", "Warfarin 5 mg tablet", **same), med(2, "2026-04-01", "Warfarin 2 mg tablet", **same))[1]), 2)
        # listed on one day; each listed again; an end of its own given
        self.assertEqual(len(current(T1, ({**T2[0], "t": "2026-02-01"}, T2[1]))[1]), 2)
        again = [({**e, "id": e["id"] + 2, "t": f"2026-0{4 + n}-01"}, d) for n, (e, d) in enumerate((T1, T2))]
        self.assertEqual([x[2] for x in current(T1, T2, *again)[1]], ["2026-05-01", "2026-04-01"])
        ends = (T1[0], {**T1[1], "end": "2026-06-30"})
        self.assertEqual([len(current(ends, T2, now=d)[1]) for d in ("2026-06-01", "2026-07-01")], [2, 1])
        # the page counts it as the server does
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            m = current(T1, T2)[0]
            w = current(med(1, "2026-01-05", "Warfarin 5 mg tablet", instructions="1 tablet daily", status="Active"),
                        med(2, "2026-04-01", "Warfarin 1 mg tablet", instructions="1 tablet with the 5 mg", status="Stopped"))[0]
            both = json.dumps([m, w, current(ends, T2)[0]])
            self.assertEqual(page_js(f"DATA.medications = {both}, medsLoad(), MEDS.map(m => [mrCurrent(m), mrStarted(m), medListed(m), mrOff(m, '2026-05-01')])",
                                     ["dates.js", "meds.js", "medications.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});"),
                             [[True, True, "Tacrolimus 0.5 mg capsule · 1 capsule every morning (listed Mar 10, 2026); also listed: Tacrolimus 1 mg capsule · 2 capsules twice daily (listed Feb 1, 2026)", False],
                              [True, True, "1 tablet daily (listed Jan 5, 2026)", False], [True, True, "1 capsule every morning", False]])   # (owner OK 2026-12-24)
        # replaced: stopped by the records, the same strength said another way, or none given to tell by
        for a, b in (((T1[0], {**T1[1], "status": "Completed"}), T2), (T1, ({**T2[0], "title": "TACROLIMUS 1000MCG CAP"}, T2[1])),
                     (T1, ({**T2[0], "title": "Tacrolimus capsule"}, T2[1]))):
            self.assertEqual([x[0] for x in current(a, b)[1]], [b[0]["title"]])

    def test_fills_alone_and_hidden_records(self):
        data = records_of(med(1, "2025-01-01", "Examplomab 10 mg"), rx=[fill(2, "2025-02-01", "Fictazole 2 mg"), fill(3, "2025-03-01", "Fictazole 2 mg")])
        data["events"][0]["hidden"] = True
        (m,) = medications.history(data)
        self.assertEqual((m["name"], m["spans"], len(m["fills"]), m["start"], m["stop"]), ("Fictazole 2 mg", [], 2, "2025-02-01", None))
        self.assertEqual(medications.history({"events": [{"id": 1, "t": "2025-01-01", "k": "visit", "title": "Visit"}]}), [])

    def test_says_nothing_beyond_the_records(self):
        (m,) = medications.history(records_of(med(1, "2025-01-01", "Fictorin 5 mg", instructions="Once daily", status="Active")))
        self.assertEqual(set(m), {"name", "key", "rxnorm", "spans", "changes", "fills", "start", "stop"})
        self.assertEqual(set(m["spans"][0]), {"from", "to", "open", "stopped", "dose", "title", "status", "prescriber", "sources", "ids", "rxnorm"})


BUILT = {
    "built": "2026-11-01T00:00:00+00:00", "source": "fictional",
    "events": [
        {"id": 1, "t": "2026-02-10T09:15:00", "k": "visit", "title": "Outpatient visit", "sub": "Dr. Fictional"},
    ],
    "details": {}, "labs": [], "upcoming": [], "problems": [], "milestones": [], "costs": [],
}


class InTheRecords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(BUILD, "data.json"), "w", encoding="utf-8") as f:
            json.dump(BUILT, f)
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        uid = accounts.create(db, "robin", password=PW)[0]
        cls.pid = db.execute("SELECT id FROM profiles WHERE linked_build=1").fetchone()[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'owner')", (uid, cls.pid))
        db.close()
        cls.c = TestClient(main.app, base_url="http://testserver")
        assert cls.c.post("/api/login", json={"username": "robin", "password": PW}, headers=H).status_code == 200

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)
        shutil.rmtree(TMP, True)

    def data(self):
        r = self.c.get(f"/api/profiles/{self.pid}/data")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_only_when_there_are_medications_and_never_stored_from_an_import(self):
        self.assertNotIn("medications", self.data())
        db = dbm.connect()
        with dbm.transaction(db):
            e1, d1 = med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic")
            e2, d2 = med("b", "2026-06-01T08:00:00", "Fictorin 10 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic")
            iid = records.store(db, self.pid, {"events": [e1, e2, fill("c", "2026-03-03T12:00:00", "FICTORIN 5MG TAB")],
                                               "details": {"a": d1, "b": d2},
                                               "medications": [{"name": "Planted", "spans": [], "fills": []}]}, "upload")
        db.close()
        try:
            data = self.data()
            (m,) = data["medications"]
            ids = {e["title"]: e["id"] for e in data["events"]}
            self.assertEqual((m["name"], len(m["spans"]), len(m["changes"]), [f["id"] for f in m["fills"]]),
                             ("Fictorin 10 mg tablet", 2, 1, [ids["FICTORIN 5MG TAB"]]))
            self.assertEqual(m["spans"][0]["ids"], [ids["Fictorin 5 mg tablet"]])   # the ids the page has
            # a correction (edits.py) that hides the first listing leaves one span, open, and no change
            r = self.c.post(f"/api/profiles/{self.pid}/edits", headers=H,
                            json={"event": ids["Fictorin 5 mg tablet"], "action": "hide"})
            self.assertEqual(r.status_code, 201, r.text)
            (m,) = self.data()["medications"]
            self.assertEqual([(s["from"], s["open"]) for s in m["spans"]], [("2026-06-01", True)])
            self.assertEqual(m["changes"], [])
        finally:
            db = dbm.connect()
            with dbm.transaction(db):
                db.execute("DELETE FROM edits")
                records.drop(db, self.pid, [iid])
            db.close()
        self.assertNotIn("medications", self.data())

    def test_your_own_medications_and_your_changes(self):   # #1091, #1093
        """A medication of the profile's own: added, changed, deleted (its dose logged kept) and put back by its key. A
        change to one of the records': applied over them, what they said beside it, and kept through a later pull of
        the same source that says something new; put back as listed. One hidden: out of the medications, its records
        kept, still hidden after a pull, shown again. A viewer can do none of it; the bodies are encrypted; the
        profile's deletion takes them."""
        from server import crypto, profiles
        db = dbm.connect()
        pid = profiles.create_profile(db, "Own medications (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        vid = accounts.create(db, "sam", password=PW)[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (vid, pid))
        with dbm.transaction(db):
            first = records.store(db, pid, records_of(
                med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic"),
                med("b", "2026-02-01T08:00:00", "Placebex 2 mg tablet", instructions="At night", status="Active")), "connection:9", fmt="fhir")
        db.close()
        p = f"/api/profiles/{pid}"

        def data():
            r = self.c.get(p + "/data")
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        def meds():
            return {m["name"]: m for m in data().get("medications") or []}

        def pull(dose):   # the same source again, saying something new of Fictorin: its import in place of the first
            nonlocal first
            db = dbm.connect()
            with dbm.transaction(db):
                records.drop(db, pid, [first])
                first = records.store(db, pid, records_of(
                    med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic"),
                    med("c", "2026-09-01T08:00:00", "Fictorin 5 mg tablet", instructions=dose, status="Active", src="Fictional clinic"),
                    med("b", "2026-02-01T08:00:00", "Placebex 2 mg tablet", instructions="At night", status="Active")), "connection:9", fmt="fhir")
            db.close()

        # an own entry: added (it's current, a span from its start), changed, deleted with its dose kept, put back
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "strength": "10 mg", "dose": "1 tablet in the morning",
                                                                  "start": "2026-10-01", "status": "Active", "note": "Fictional"})
        self.assertEqual(r.status_code, 201, r.text)
        eid, key = r.json()["id"], r.json()["key"]
        self.assertTrue(key.startswith("own:"))
        self.assertIn("Calmora", {m["name"] for m in r.json()["records"]["medications"]}, "the reply carries the records")
        m = meds()["Calmora"]
        self.assertEqual((m["key"], m["own"]["id"], m["spans"][0]["from"], m["spans"][0]["open"], m["spans"][0]["title"], m["spans"][0]["dose"], m["note"]),
                         (key, eid, "2026-10-01", True, "Calmora 10 mg", "1 tablet in the morning", "Fictional"))
        self.assertEqual(self.c.post(p + "/medications/own", headers=H, json={"name": "No start"}).status_code, 400)
        r = self.c.put(f"{p}/medications/own/{eid}", headers=H, json={"name": "Calmora XR", "strength": "20 mg", "dose": "1 tablet",
                                                                        "start": "2026-10-01", "stop": "2026-11-01", "status": "Stopped",
                                                                        "was": m["own"]["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        m = meds()["Calmora XR"]
        self.assertEqual((m["key"], m["stop"], m["spans"][0]["open"]), (key, "2026-11-01", False), "the same key; stopped")
        r = self.c.post(p + "/medications/doses", headers=H, json={"med": key, "t": "2026-10-20T08:00", "status": "taken"})
        self.assertEqual(r.status_code, 201, r.text)
        r = self.c.delete(f"{p}/medications/own/{eid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        gone = r.json()["removed"]
        d = data()
        self.assertNotIn("Calmora XR", {m["name"] for m in d["medications"]})
        self.assertEqual([x["med"] for x in d["doses"]], [key], "its dose stays in the log")
        r = self.c.post(p + "/medications/own", headers=H, json=gone)   # Undo
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(meds()["Calmora XR"]["key"], key, "put back with its key: its dose finds it again")
        self.assertEqual(self.c.post(p + "/medications/own", headers=H, json=gone).status_code, 400, "not twice")

        # a change to Fictorin of the records: what Edit shows, the dose changed
        fic = meds()["Fictorin 5 mg tablet"]
        r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], "name": "Fictorin 5 mg tablet", "strength": "",
                                                                    "dose": "Twice daily", "start": "2026-03-01", "stop": "", "status": "Active", "note": "Fictional",
                                                                    "was": ""})   # (#1563) none changed yet
        self.assertEqual(r.status_code, 200, r.text)
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual((m["spans"][-1]["dose"], m["listed"]["dose"], m["listed"]["spans"][-1]["dose"], m["note"]),
                         ("Twice daily", "Once daily", "Once daily", "Fictional"))
        self.assertEqual({k for k in m["change"] if k in medications.FIELDS}, {"dose", "note"}, "only what it changes is kept")
        pull("Once daily with food")
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual((m["spans"][-1]["dose"], m["listed"]["dose"]), ("Twice daily", "Once daily with food"), "a pull keeps the change")
        listed = {k: v for k, v in m["listed"].items() if k in medications.FIELDS}
        r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], **listed, "was": m["change"]["rev"]})   # Put back as listed
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["id"])
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual((m["spans"][-1]["dose"], "change" in m), ("Once daily with food", False))
        self.assertEqual(self.c.put(p + "/medications/listed", headers=H, json={"key": "no such", "dose": "x", "was": ""}).status_code, 404)

        # Placebex hidden: out of the medications, its records kept, hidden still after a pull; shown again
        from datetime import date
        from server import med_reminders

        def feed():   # (#1093) its schedule: the calendar feed's reminders
            db = dbm.connect()
            try:
                return len(med_reminders.feed_events(db, pid, False, date(2026, 11, 20))[0])
            finally:
                db.close()
        plc = meds()["Placebex 2 mg tablet"]["key"]
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": plc, "times": ["21:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"],
                                                                        "start": "2026-11-01", "tz": "America/New_York"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(feed(), 1)
        r = self.c.put(p + "/medications/hidden", headers=H, json={"key": plc, "hidden": True})
        self.assertEqual(r.status_code, 200, r.text)
        pull("Once daily")
        d = data()
        self.assertNotIn("Placebex 2 mg tablet", {m["name"] for m in d["medications"]})
        self.assertEqual([(h["key"], h["name"]) for h in d["hiddenMeds"]], [(plc, "Placebex 2 mg tablet")])
        self.assertIn("Placebex 2 mg tablet", {e["title"] for e in d["events"]}, "its records stay")
        self.assertEqual((feed(), [x["med"] for x in d["reminders"]]), (0, [plc]), "out of the feed, its reminder kept")
        self.assertEqual(self.c.put(p + "/medications/hidden", headers=H, json={"key": plc, "hidden": False}).status_code, 200)
        d = data()
        self.assertIn("Placebex 2 mg tablet", {m["name"] for m in d["medications"]})
        self.assertNotIn("hiddenMeds", d)
        self.assertEqual(feed(), 1, "shown again: in the feed again")

        # a viewer reads them and changes none
        sam = TestClient(main.app, base_url="http://testserver")
        self.assertEqual(sam.post("/api/login", json={"username": "sam", "password": PW}, headers=H).status_code, 200)
        self.assertEqual(sam.get(p + "/medications/entries").status_code, 200)
        for method, path, body in (("POST", "/medications/own", {"name": "X", "start": "2026-01-01"}), ("PUT", f"/medications/own/{eid}", {"name": "X", "start": "2026-01-01"}),
                                   ("DELETE", f"/medications/own/{eid}", None), ("PUT", "/medications/listed", {"key": plc, "dose": "x"}),
                                   ("PUT", "/medications/hidden", {"key": plc, "hidden": True})):
            self.assertEqual(sam.request(method, p + path, headers=H, json=body).status_code, 403, (method, path))

        db = dbm.connect()
        try:
            bodies = [r[0] for r in db.execute("SELECT body FROM med_entries WHERE profile_id=?", (pid,))]
            self.assertTrue(bodies and all(b.startswith(crypto.FIELD) for b in bodies), "encrypted")
            profiles.delete_profile(db, pid)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM med_entries WHERE profile_id=?", (pid,)).fetchone()[0], 0, "gone with the profile")
        finally:
            db.close()

    def test_a_date_before_1900_is_kept_as_given(self):   # #1359, review round 2
        """A start or stop before 1900 is the form's question (Add or Edit asks when one is typed), never the server's
        refusal: an entry with one is added, edited (its dose, and a new date before 1900 too), removed and added back
        by Undo, a medication of the records changed to one, and it goes into Export everything and loads back. A
        refusal here lost an entry for good: Remove, then Undo, was refused."""
        from server import export, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()
        pid = profiles.create_profile(db, "Old start (fictional)", owner_id=uid["id"])
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active")),
                          "connection:9", fmt="fhir")
        db.close()
        p = f"/api/profiles/{pid}"
        meds = lambda: {m["name"]: m for m in self.c.get(p + "/data", headers=H).json()["medications"]}
        for body in ({"start": "1899-12-31"}, {"start": "1890-01-01", "stop": "1899-12-31"}):
            r = self.c.post(p + "/medications/own", headers=H, json={"name": "Oldmed", **body})
            self.assertEqual(r.status_code, 201, r.text)
            eid = r.json()["id"]
            r = self.c.delete(f"{p}/medications/own/{eid}", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            r = self.c.post(p + "/medications/own", headers=H, json=r.json()["removed"])   # Undo
            self.assertEqual(r.status_code, 201, f"Undo of Remove puts it back: {r.text}")
            eid = r.json()["id"]
            self.assertEqual(self.c.delete(f"{p}/medications/own/{eid}", headers=H).status_code, 200)
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Oldmed", "start": "1899-12-31"})
        eid = r.json()["id"]
        body = {"name": "Oldmed", "start": "1899-12-31", "dose": "1 tablet"}
        self.assertEqual(self.c.put(f"{p}/medications/own/{eid}", headers=H, json={**body, "was": meds()["Oldmed"]["own"]["rev"]}).status_code, 200, "its dose edited")
        r = self.c.put(f"{p}/medications/own/{eid}", headers=H, json={**body, "start": "1899-12-30", "was": meds()["Oldmed"]["own"]["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(meds()["Oldmed"]["spans"][0]["from"], "1899-12-30")
        fic = meds()["Fictorin 5 mg tablet"]
        r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], "name": "Fictorin 5 mg tablet", "start": "1899-06-01", "was": ""})
        self.assertEqual(r.status_code, 200, r.text)
        db = dbm.connect()
        raw = records.assemble(db, pid, raw=True)
        db.close()
        got = export.check_parts({"medEntries": raw["medEntries"]})["medEntries"]
        self.assertEqual(sorted(b.get("start") for _, b in got), ["1899-06-01", "1899-12-30"], "they load back")

    def test_a_date_after_2200_is_refused_and_2200_is_kept(self):   # #1742
        """The calendar's last day is the upper end of a start or stop (a year like 9999 went past it); the lower end is the
        form's question (#1359, above), so the same message names neither 1900 nor a refusal of old dates."""
        from server import profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()
        pid = profiles.create_profile(db, "Far start (fictional)", owner_id=uid["id"])
        db.close()
        p = f"/api/profiles/{pid}/medications/own"
        for body in ({"start": "2201-01-01"}, {"start": "9999-06-01"}, {"start": "2020-01-01", "stop": "2201-01-01"}, {"start": "2020-01-01", "stop": "9999-12-31"}):
            r = self.c.post(p, headers=H, json={"name": "Farmed", **body})
            self.assertEqual(r.status_code, 400, body)
            self.assertIn("2200", r.json()["detail"])
            self.assertIn("start" if "stop" not in body else "stop", r.json()["detail"])
        r = self.c.post(p, headers=H, json={"name": "Farmed", "start": "2200-12-31", "stop": "2200-12-31"})
        self.assertEqual(r.status_code, 201, "the last day is kept: " + r.text)
        eid = r.json()["id"]
        self.assertEqual(self.c.delete(f"{p}/{eid}", headers=H).status_code, 200)
        r = self.c.post(p, headers=H, json={"name": "Farmed", "start": "2020-01-01"})
        self.assertEqual(r.status_code, 201, r.text)
        r = self.c.put(f"{p}/{r.json()['id']}", headers=H, json={"name": "Farmed", "start": "2020-01-01", "stop": "2201-01-01"})
        self.assertEqual(r.status_code, 400, "an edit too")
        self.assertIn("2200", r.json()["detail"])

    def test_an_end_in_the_year_1_reads_the_same_everywhere(self):   # #2138
        """Four listings whose end is 0001-01-01: the two still taken are current, with their schedules, in the page's data and lists, the visit
        summary, a share link (of today, and of an earlier day), the card, supply, the calendar feed and the FHIR export; the two whose status says
        they're over are in none. No place says a day of the year 1."""
        import datetime as dt, io, zipfile
        from server import clock, crypto, emergency, fhir_export, med_reminders, profiles, share_links, supply
        today, first = clock.today(), "0001-01-01"
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        names = {"Activol": "Active", "Plainol": "", "Stopol": "Stopped", "Expirol": "Expired"}
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "No end (fictional)", owner_id=uid)
        try:
            with dbm.transaction(db):
                records.store(db, pid, records_of(*[med(n, iso(-100), n, instructions="1 tablet daily", status=s, end=first) for n, s in names.items()],
                                                  rx=[{**fill("f" + n, iso(-5), n, sub="Pharmacy fill · 30-day supply")} for n in names]), "connection:9", fmt="fhir")
            for n in names:
                line = med_reminders.line(["08:00"], None, list(med_reminders.DAYS), iso(-50), None)
                med_reminders.add(db, pid, {"id": uid, "username": "robin"}, {"med": n.lower(), "name": n, **line, "tz": ""})
            p, taken = f"/api/profiles/{pid}", {"Activol", "Plainol"}
            data = self.c.get(p + "/data").json()
            self.assertEqual({m["name"] for m in data["medications"] if m["stop"] is None}, taken)
            said = self.c.post(p + "/summary/preview", json={"appointment": None, "since": None, "sections": ["medications"], "labs": []}, headers=H).json()["medications"]
            self.assertEqual({m["name"] for m in said}, taken)
            self.assertEqual({x["text"].split(":")[0] for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"}, taken)
            for to in (None, iso(-10)):
                link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": to})), "profile_id": pid,
                        "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
                shared = share_links._build(db, link, iso(0), None)["medications"]
                self.assertEqual({m["name"] for m in shared if not m["until"]}, taken, to)
                self.assertNotIn(first, json.dumps(shared))
            current = med_reminders.current(db, pid)
            self.assertEqual({m["name"] for m in current.values() if m["current"]}, taken)
            self.assertEqual({r["name"] for r in med_reminders.listing(db, pid) if med_reminders.ends(r, current[r["med"]]) == (None, None)}, taken)
            feed = med_reminders.feed_events(db, pid, True, today)[0]
            self.assertEqual({e["summary"] for e in feed}, taken)
            self.assertNotIn("UNTIL", json.dumps(feed, default=str))
            self.assertEqual({e["name"] for e in supply.estimate(db, pid, today).values() if not e.get("ended")}, taken)
            plan = fhir_export.plan(db, pid, set(fhir_export.PART_KEYS))
            with zipfile.ZipFile(io.BytesIO(b"".join(fhir_export.stream(plan, "robin", zone="UTC")))) as z:
                out = [e["resource"] for e in json.loads(z.read("bundle.json"))["entry"]]
            out = {r["medicationCodeableConcept"]["text"]: r for r in out if r["resourceType"] == "MedicationStatement"}
            self.assertEqual({n: r["status"] for n, r in out.items()}, {"Activol": "active", "Plainol": "active", "Stopol": "stopped", "Expirol": "completed"})
            self.assertFalse([r for r in out.values() if "end" in r["effectivePeriod"]])
            if shutil.which("node") or os.environ.get("CI"):
                from pagejs import page_js
                self.assertEqual(set(page_js(f"DATA.medications = {json.dumps(data['medications'])}, medsLoad(), MEDS.filter(mrCurrent).map(m => m.name)",
                                             ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")), taken)
        finally:
            profiles.delete_profile(db, pid)
            db.close()

    @unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skips only outside CI where node is absent; CI fails without it
    def test_a_records_drawer_says_no_stop_in_the_year_1(self):   # #2138
        import re
        from pagejs import page_js
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            src = f.read()
        code = re.search(r"^function recordedEnd\(.*?^}$", src, re.M | re.S).group(0)
        self.assertIn('["Stopped", recordedEnd(d, e)', src)
        first, real = "0001-01-01", "2026-03-01"
        cases = [({"end": first}, {}, ""), ({"end": first + "T00:00:00Z"}, {}, ""), ({}, {}, ""), ({"end": real}, {}, real), ({"end": first, "stop": real}, {}, real),
                 ({"end": first}, {"end": real}, real), ({"end": None}, {}, "")]
        self.assertEqual(page_js(f"{json.dumps([c[:2] for c in cases])}.map(([d, e]) => recordedEnd(d, e))", [], code), [c[2] for c in cases])

    def test_one_list_for_the_summary_share_links_and_fhir(self):   # #1091
        """The visit summary (preview and PDF), a share link and the FHIR export read the medications the page shows:
        one hidden is in none of them; your own entry is, and one you changed is, as changed. A profile with nothing
        imported but a medication of its own has records of it: the page's data lists it, and the summary too."""
        import io, zipfile
        from pypdf import PdfReader
        from server import profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "One list (fictional)", owner_id=uid)
        empty = profiles.create_profile(db, "Nothing imported (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(
                med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active"),
                med("b", "2026-02-01T08:00:00", "Placebex 2 mg tablet", instructions="At night", status="Active")), "upload")
        db.close()
        p = f"/api/profiles/{pid}"
        meds = {m["name"]: m["key"] for m in self.c.get(p + "/data").json()["medications"]}
        for name in ("Placebex 2 mg tablet", "Fictorin 5 mg tablet"):   # a dose of each, logged before one's hidden
            r = self.c.post(p + "/medications/doses", headers=H, json={"med": meds[name], "t": "2026-11-20T08:00", "status": "taken", "note": name + " DOSENOTE"})
            self.assertEqual(r.status_code, 201, r.text)
            r = self.c.post(p + "/journal", headers=H, json={"kind": "side_effect", "t": "2026-11-20T09:00", "title": "Nausea " + name[:4],
                                                             "severity": 2, "med": name})   # and a side effect of each
            self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.c.put(p + "/medications/hidden", headers=H, json={"key": meds["Placebex 2 mg tablet"], "hidden": True}).status_code, 200)
        self.assertEqual(self.c.put(p + "/medications/listed", headers=H, json={"key": meds["Fictorin 5 mg tablet"], "dose": "Twice daily CHANGED", "was": ""}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora OWNENTRY", "dose": "1 tablet", "start": "2026-10-01"}).status_code, 201)

        def said(text, where):
            self.assertIn("Calmora OWNENTRY", text, where)
            self.assertIn("Twice daily CHANGED", text, where)
            self.assertNotIn("Once daily", text, where + ": the records' words, changed")
            self.assertNotIn("Placebex", text, where + ": the hidden one")

        opts = {"sections": ["medications"]}
        r = self.c.post(p + "/summary/preview", headers=H, json=opts)
        self.assertEqual(r.status_code, 200, r.text)
        said(json.dumps(r.json()), "the summary")
        r = self.c.post(p + "/summary/pdf", headers=H, json=opts)
        self.assertEqual(r.status_code, 200, r.text[:300])
        said("\n".join(x.extract_text() for x in PdfReader(io.BytesIO(r.content)).pages), "the summary's PDF")
        r = self.c.post(p + "/links", headers=H, json={"sections": ["medications"]})
        self.assertEqual(r.status_code, 200, r.text)
        r = TestClient(main.app, base_url="http://testserver").post("/api/share/view", headers=H, json={"token": r.json()["path"].split("#", 1)[1]})
        self.assertEqual(r.status_code, 200, r.text)
        said(json.dumps(r.json()["medications"]), "the share link")
        # (#1093) its medication log: the hidden one's dose left out, as the medication is; the log keeps it
        r = self.c.post(p + "/links", headers=H, json={"sections": ["medlog"]})
        self.assertEqual(r.status_code, 200, r.text)
        r = TestClient(main.app, base_url="http://testserver").post("/api/share/view", headers=H, json={"token": r.json()["path"].split("#", 1)[1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Fictorin 5 mg tablet DOSENOTE", r.text, "the medication log in the link")
        self.assertNotIn("Placebex", r.text, "not the hidden one's dose")
        r = self.c.post(p + "/summary/preview", headers=H, json={"sections": ["medlog"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("Fictorin 5 mg tablet DOSENOTE", r.text)
        self.assertNotIn("Placebex", r.text, "nor in the visit summary's")
        self.assertEqual(len(self.c.get(p + "/data").json()["doses"]), 2, "both kept in the log")
        # your own entry deleted: its dose left out of both medication logs, as a hidden one's; the log keeps it
        own = next(m for m in self.c.get(p + "/data").json()["medications"] if m.get("own"))
        r = self.c.post(p + "/medications/doses", headers=H, json={"med": own["key"], "t": "2026-11-21T08:00", "status": "taken", "note": "OWNDOSE"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIn("OWNDOSE", self.c.post(p + "/summary/preview", headers=H, json={"sections": ["medlog"]}).text, "while it's there")
        self.assertEqual(self.c.delete(p + f"/medications/own/{own['own']['id']}", headers=H).status_code, 200)
        r = self.c.post(p + "/summary/preview", headers=H, json={"sections": ["medlog"]})
        self.assertNotIn("OWNDOSE", r.text, "the summary's log, once it's deleted")
        self.assertIn("Fictorin 5 mg tablet DOSENOTE", r.text)
        r = self.c.post(p + "/links", headers=H, json={"sections": ["medlog"]})
        r = TestClient(main.app, base_url="http://testserver").post("/api/share/view", headers=H, json={"token": r.json()["path"].split("#", 1)[1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("OWNDOSE", r.text, "nor a share link's")
        self.assertNotIn("Calmora", json.dumps(r.json().get("medlog")), "nor its name")
        self.assertIn("OWNDOSE", json.dumps(self.c.get(p + "/data").json()["doses"]), "kept in the log")
        self.assertEqual(self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora OWNENTRY", "dose": "1 tablet", "start": "2026-10-01"}).status_code, 201)
        # (#1093) a journal entry in a link says the other medication, not the hidden one's name; the entry is still in
        # it, and in the journal with its medication; the journal form's picker leaves the hidden one out
        r = self.c.post(p + "/links", headers=H, json={"sections": ["journal"]})
        self.assertEqual(r.status_code, 200, r.text)
        r = TestClient(main.app, base_url="http://testserver").post("/api/share/view", headers=H, json={"token": r.json()["path"].split("#", 1)[1]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(sorted((j["title"], j.get("med")) for j in r.json()["journal"]),
                         [("Nausea Fict", "Fictorin 5 mg tablet"), ("Nausea Plac", None)])
        self.assertNotIn("Placebex", r.text, "not the hidden one's name")
        j = self.c.get(p + "/journal").json()
        self.assertIn("Placebex 2 mg tablet", [e["med"] for e in j["entries"]], "the journal keeps it")
        self.assertNotIn("Placebex 2 mg tablet", j["medications"], "the picker leaves it out")
        self.assertIn("Fictorin 5 mg tablet", j["medications"])
        r = self.c.get(p + "/export?format=fhir")
        self.assertEqual(r.status_code, 200, r.text[:300])
        z = zipfile.ZipFile(io.BytesIO(r.content))
        bundle = json.loads(z.read(next(n for n in z.namelist() if n.endswith(".json"))))
        sts = {x["resource"]["medicationCodeableConcept"]["text"]: x["resource"] for x in bundle["entry"]
               if x["resource"]["resourceType"] == "MedicationStatement"}
        self.assertEqual(sts["Calmora OWNENTRY"]["dosage"], [{"text": "1 tablet"}], "your own, as a MedicationStatement")
        self.assertEqual(sts["Calmora OWNENTRY"]["status"], "active")
        self.assertEqual(sts["Fictorin 5 mg tablet"]["dosage"], [{"text": "Twice daily CHANGED"}], "your change made")

        # nothing imported, a medication of its own: records of it, the summary listing it
        e = f"/api/profiles/{empty}"
        self.assertEqual(self.c.get(e + "/data").status_code, 204)
        self.assertEqual(self.c.post(e + "/medications/own", headers=H, json={"name": "Solely OWN", "start": "2026-10-01"}).status_code, 201)
        r = self.c.get(e + "/data")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(([m["name"] for m in r.json()["medications"]], r.json()["events"], r.json()["imports"]), (["Solely OWN"], [], {}))
        r = self.c.post(e + "/summary/preview", headers=H, json=opts)
        self.assertIn("Solely OWN", json.dumps(r.json()))
        (own,) = self.c.get(e + "/medications/entries").json()["entries"]
        self.assertEqual(self.c.delete(f"{e}/medications/own/{own['id']}", headers=H).status_code, 200)
        self.assertEqual(self.c.get(e + "/data").status_code, 204, "deleted: no records again")
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
            profiles.delete_profile(db, empty)
        finally:
            db.close()

    def test_stopped_taking_kept_in_the_history(self):   # #1161
        """Stopped taking: one of your own and one of the records' marked stopped on a day with a reason or none, out of
        Current with their dates and reason, the schedule ended there (the calendar feed, the doses a day gives), not on
        the visit summary or the emergency card's suggestions, the FHIR export saying stopped with the end date; kept through a
        re-import of the records; Undo puts each back; Started again a span after the time before, current again, and
        stopped again; what can't be (stopped already, a day before it started) refused; a viewer can do none of it.
        Records that later give an end date show as stopped the same way."""
        import io, zipfile
        from datetime import date
        from server import emergency, export, med_log, med_reminders, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Stopped taking (fictional)", owner_id=uid)
        vid = accounts.create(db, "kit", password=PW)[0]
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (vid, pid))

        def store(*rows):
            db = dbm.connect()
            with dbm.transaction(db):
                for (iid,) in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchall():
                    records.drop(db, pid, [iid])
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            db.close()
        FIC = med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic")
        PLC = med("b", "2026-02-01T08:00:00", "Placebex 2 mg tablet", instructions="At night", status="Active", src="Fictional clinic")
        store(FIC, PLC)
        db.close()
        p = f"/api/profiles/{pid}"

        def meds():
            return {m["name"]: m for m in self.c.get(p + "/data").json().get("medications") or []}

        def current():
            return sorted(m["name"] for m in meds().values() if m["spans"] and m["spans"][-1]["open"])

        def summary_and_card():
            r = self.c.post(p + "/summary/preview", headers=H, json={"sections": ["medications"]})
            self.assertEqual(r.status_code, 200, r.text)
            db = dbm.connect()
            try:
                card = [s["text"] for s in emergency.suggestions(db, pid, uid) if s["section"] == "medications"]
            finally:
                db.close()
            return [n for n in ("Calmora", "Fictorin", "Placebex") if n in json.dumps(r.json())], [t.split(":")[0].split()[0] for t in card]

        def fhir():
            r = self.c.get(p + "/export?format=fhir")
            self.assertEqual(r.status_code, 200, r.text[:300])
            z = zipfile.ZipFile(io.BytesIO(r.content))
            bundle = json.loads(z.read(next(n for n in z.namelist() if n.endswith(".json"))))
            return sorted((x["resource"]["medicationCodeableConcept"]["text"].split()[0], x["resource"]["status"],
                           x["resource"]["effectivePeriod"].get("end"), [c.get("text") for c in x["resource"].get("statusReason") or []])
                          for x in bundle["entry"] if x["resource"]["resourceType"] == "MedicationStatement")

        def feed():
            db = dbm.connect()
            try:
                return len(med_reminders.feed_events(db, pid, False, date(2026, 11, 20))[0])
            finally:
                db.close()

        def doses(key, day):
            db = dbm.connect()
            try:
                m = med_reminders.current(db, pid)[key]
                return med_log.scheduled([r for r in self.c.get(p + "/data").json()["reminders"] if r["med"] == key], date.fromisoformat(day), m.get("stop"))
            finally:
                db.close()

        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2026-10-01", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        own, fic, plc = r.json()["key"], meds()["Fictorin 5 mg tablet"]["key"], meds()["Placebex 2 mg tablet"]["key"]
        for k in (own, fic):
            r = self.c.post(p + "/medications/reminders", headers=H, json={"med": k, "times": ["21:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"],
                                                                            "start": "2026-11-01", "tz": "America/New_York"})
            self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((current(), feed(), summary_and_card()), (["Calmora", "Fictorin 5 mg tablet", "Placebex 2 mg tablet"], 2,
                                                                    (["Calmora", "Fictorin", "Placebex"], ["Calmora", "Fictorin", "Placebex"])))

        # marked stopped: your own with a reason, the records' without
        r = self.c.post(p + "/medications/stopped", headers=H, json={"key": own, "day": "2026-11-10", "reason": "  Made me dizzy, my words  "})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("records", r.json())
        was_own = r.json()["was"]
        r = self.c.post(p + "/medications/stopped", headers=H, json={"key": fic, "day": "2026-11-12"})
        self.assertEqual(r.status_code, 200, r.text)
        was_fic = r.json()["was"]
        self.assertEqual(was_fic, {}, "nothing changed of it before")
        m = meds()
        self.assertEqual(current(), ["Placebex 2 mg tablet"])
        self.assertEqual([(x["stop"], x["spans"][-1]["to"], x["spans"][-1]["stopped"], x["spans"][-1].get("reason"), x["spans"][0]["from"]) for x in (m["Calmora"], m["Fictorin 5 mg tablet"])],
                         [("2026-11-10", "2026-11-10", True, "Made me dizzy, my words", "2026-10-01"), ("2026-11-12", "2026-11-12", True, None, "2026-03-01")])
        self.assertEqual(m["Fictorin 5 mg tablet"]["listed"]["spans"][-1]["open"], True, "the records stay as they are")
        self.assertEqual((feed(), doses(own, "2026-11-10"), doses(own, "2026-11-11"), doses(fic, "2026-11-13")),
                         (0, [("21:00", {"amount": None, "unit": ""})], [], []), "the schedule ends on the day it stopped")
        self.assertEqual(summary_and_card(), (["Placebex"], ["Placebex"]), "the summary and the card list current ones only")
        self.assertEqual(fhir(), [("Calmora", "stopped", "2026-11-10", ["Made me dizzy, my words"]), ("Fictorin", "stopped", "2026-11-12", []),
                                  ("Placebex", "active", None, [])])
        for body, why in (({"key": own, "day": "2026-11-11"}, "stopped already"), ({"key": plc, "day": "2026-01-31"}, "before it started"),
                          ({"key": plc, "day": "2026-02-30"}, "no such day"), ({"key": plc, "day": "soon"}, "not a day"),
                          ({"key": plc, "day": "2026-11-11", "reason": "x" * 501}, "too long")):
            self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json=body).status_code, 400, why)
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "no such", "day": "2026-11-11"}).status_code, 404)

        # a re-import that says something new of Fictorin keeps the mark; Undo puts each back
        store(FIC, med("c", "2026-06-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily with food", status="Active", src="Fictional clinic"), PLC)
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual((m["stop"], m["spans"][-1]["dose"], m["listed"]["dose"]), ("2026-11-12", "Once daily with food", "Once daily with food"), "kept through it")
        r = self.c.put(p + "/medications/taking", headers=H, json={"key": fic, "was": was_fic})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("change", meds()["Fictorin 5 mg tablet"], "Undo: as the records list it, nothing kept")
        self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": own, "was": was_own}).status_code, 200)
        self.assertEqual((current(), feed()), (["Calmora", "Fictorin 5 mg tablet", "Placebex 2 mg tablet"], 2))
        self.assertEqual(meds()["Calmora"]["own"]["status"], "Active")

        # Started again: stopped, then taken again from a later day; the time before kept, current again; stopped again
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": own, "day": "2026-10-20", "reason": "Ran out"}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": own, "day": "2026-10-19"}).status_code, 400, "before it stopped")
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": plc, "day": "2026-11-19"}).status_code, 400, "taken now")
        r = self.c.post(p + "/medications/again", headers=H, json={"key": own, "day": "2026-11-05"})
        self.assertEqual(r.status_code, 200, r.text)
        was_again = r.json()["was"]
        m = meds()["Calmora"]
        self.assertEqual([(s["from"], s["to"], s["open"], s.get("reason"), bool(s.get("again"))) for s in m["spans"]],
                         [("2026-10-01", "2026-10-20", False, "Ran out", False), ("2026-11-05", None, True, None, True)])
        self.assertEqual((m["stop"], "Calmora" in current(), feed(), summary_and_card()[1]), (None, True, 2, ["Calmora", "Fictorin", "Placebex"]))
        r = self.c.put(f"{p}/medications/own/{m['own']['id']}", headers=H, json={**{k: m["own"].get(k, "") for k in medications.FIELDS}, "note": "Edited",
                                                                                   "was": m["own"]["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(meds()["Calmora"]["spans"]), 2, "Edit keeps the times it was started again")
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": own, "day": "2026-11-15", "reason": "Done"}).status_code, 200)
        m = meds()["Calmora"]
        self.assertEqual([(s["from"], s["to"], s.get("reason")) for s in m["spans"]], [("2026-10-01", "2026-10-20", "Ran out"), ("2026-11-05", "2026-11-15", "Done")])
        self.assertEqual((m["stop"], feed()), ("2026-11-15", 1))
        self.assertIn(("Calmora", "stopped", "2026-11-15", ["Done"]), fhir())
        self.assertIn(("Calmora", "stopped", "2026-10-20", ["Ran out"]), fhir(), "each time, its own statement")
        # an export carries the times it was started again, and an import of it takes them
        (row,) = [x for x in self.c.get(p + "/medications/entries").json()["entries"] if x["key"] == own]
        self.assertEqual(export._med_entry(row)["again"], [{"from": "2026-11-05", "to": "2026-11-15", "reason": "Done"}])
        with self.assertRaises(ValueError):
            export._med_entry({**row, "again": [{"from": "2026-11-05", "to": "2026-11-01"}]})
        self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": own, "was": was_again}).status_code, 200)
        self.assertEqual([(s["from"], s["to"]) for s in meds()["Calmora"]["spans"]], [("2026-10-01", "2026-10-20")], "Undo of Started again")

        # records that later give an end date: stopped the same way, current no more
        store(FIC, med("c", "2026-06-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Completed", end="2026-11-01", src="Fictional clinic"), PLC)
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual((m["stop"], "Fictorin 5 mg tablet" in current(), summary_and_card()[1]), ("2026-11-01", False, ["Placebex"]))
        r = self.c.post(p + "/medications/again", headers=H, json={"key": fic, "day": "2026-11-20"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(([s["from"] for s in meds()["Fictorin 5 mg tablet"]["spans"]][-1], "Fictorin 5 mg tablet" in current()), ("2026-11-20", True))

        kit = TestClient(main.app, base_url="http://testserver")
        self.assertEqual(kit.post("/api/login", json={"username": "kit", "password": PW}, headers=H).status_code, 200)
        for method, path, body in (("POST", "/medications/stopped", {"key": plc, "day": "2026-11-11"}), ("POST", "/medications/again", {"key": own, "day": "2026-11-11"}),
                                   ("PUT", "/medications/taking", {"key": own, "was": {}})):
            self.assertEqual(kit.request(method, p + path, headers=H, json=body).status_code, 403, path)
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_a_stop_stays_on_the_listing_it_was_made_on(self):   # #1191
        """Stopped taking on a medication of the records, and records that list it again later (prescribed again): the
        stop stays on the day it was made, with its reason, and the later listing is a new time it's taken, current
        (the visit summary, the schedule), not stopped on its own day. Stopping the later listing keeps the first stop;
        Undo puts it back as it was; Started again and stopped after it, each time its own."""
        import io, zipfile
        from datetime import date
        from server import med_log, profiles, summary
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "A stop stays (fictional)", owner_id=uid)
        db.close()
        p = f"/api/profiles/{pid}"

        def store(*rows):
            db = dbm.connect()
            with dbm.transaction(db):
                for (iid,) in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchall():
                    records.drop(db, pid, [iid])
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            db.close()

        def med_now():
            (m,) = self.c.get(p + "/data").json()["medications"]
            return m

        def spans(m):
            return [(s["from"], s["to"], s["stopped"], s.get("reason"), s["dose"]) for s in m["spans"]]
        FIRST = med("a", "2025-01-10T08:00:00", "Fictorin 10 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic")
        store(FIRST)
        key = med_now()["key"]
        r = self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2025-06-01", "reason": "cough"})
        self.assertEqual(r.status_code, 200, r.text)
        for later in (med("b", "2026-02-01T08:00:00", "Fictorin 20 mg tablet", instructions="Once daily", status="Active", src="Fictional clinic"),
                      med("b", "2026-02-01T08:00:00", "Fictorin 10 mg tablet", instructions="Once daily with water", status="Active", src="Fictional clinic")):
            store(FIRST, later)
            m = med_now()
            self.assertEqual(spans(m), [("2025-01-10", "2025-06-01", True, "cough", "Once daily"),
                                        ("2026-02-01", None, False, None, later[1]["instructions"])], later[0]["title"])
            self.assertEqual((m["stop"], m["spans"][-1]["title"]), (None, later[0]["title"]))
            self.assertEqual([x["name"] for x in summary._medications(self.c.get(p + "/data").json(), "2026-11-29")], [later[0]["title"]],
                             "prescribed again: current")
            self.assertEqual(medications.gaps(m), [("2025-06-02", "2026-01-31")])
            r = self.c.get(p + "/export?format=fhir")
            self.assertEqual(r.status_code, 200, r.text[:300])
            z = zipfile.ZipFile(io.BytesIO(r.content))
            bundle = json.loads(z.read(next(n for n in z.namelist() if n.endswith(".json"))))
            self.assertEqual(sorted((x["medicationCodeableConcept"]["text"], x["status"], x["effectivePeriod"].get("end", "")[:10],
                                     [c.get("text") for c in x.get("statusReason") or []])
                                    for x in (e["resource"] for e in bundle["entry"]) if x["resourceType"] == "MedicationStatement"),
                             sorted([("Fictorin 10 mg tablet", "stopped", "2025-06-01", ["cough"]), (later[0]["title"], "active", "", [])]),
                             "the FHIR export: the stop on the listing it was made on, the later listing active")
            lines = [{"times": ["09:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"], "from": "2025-01-01"}]
            self.assertEqual([len(med_log.scheduled(lines, date.fromisoformat(d), m.get("stop"), medications.gaps(m))) for d in ("2025-09-01", "2026-03-01")],
                             [0, 1], "no dose between, doses again from the later listing")
        # stopping the later listing too: the first stop kept, each with its own day and reason; Undo
        r = self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-05-01", "reason": "rash"})
        self.assertEqual(r.status_code, 200, r.text)
        was = r.json()["was"]
        self.assertEqual(spans(med_now()), [("2025-01-10", "2025-06-01", True, "cough", "Once daily"),
                                            ("2026-02-01", "2026-05-01", True, "rash", "Once daily with water")])
        self.assertEqual(med_now()["stop"], "2026-05-01")
        self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": key, "was": was}).status_code, 200)
        self.assertEqual(spans(med_now())[-1], ("2026-02-01", None, False, None, "Once daily with water"))
        # Started again after both, then stopped: each time its own
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-05-01"}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": key, "day": "2026-07-01"}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-08-01", "reason": "done"}).status_code, 200)
        self.assertEqual([(s[0], s[1], s[3]) for s in spans(med_now())], [("2025-01-10", "2025-06-01", "cough"), ("2026-02-01", "2026-05-01", None),
                                                                         ("2026-07-01", "2026-08-01", "done")])
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_two_strengths_stopped_and_shared(self):
        """Two strengths of a medication the records list as active: Stopped taking ends both, and Undo brings both back; a
        share link, Household and the emergency card list both; with the later one stopped, it's current by the earlier
        one: a schedule can be set, and Stopped taking ends it."""
        from server import crypto, household, med_reminders, profiles, share_links, summary
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Two strengths (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(
                med("a", "2026-02-01T08:00:00", "Fictorin 5 mg tablet", instructions="2 daily", status="Active", src="Fictional clinic"),
                med("b", "2026-03-01T08:00:00", "Fictorin 1 mg tablet", instructions="1 at night", status="Active", src="Fictional clinic"),
                med("c", "2026-02-01T08:00:00", "Placebex 5 mg tablet", instructions="1 daily", status="Active", src="Fictional clinic"),
                med("d", "2026-04-01T08:00:00", "Placebex 1 mg tablet", instructions="1 for 2 weeks", status="Stopped", src="Fictional clinic")), "connection:9", fmt="fhir")
        p = f"/api/profiles/{pid}"

        def current():
            return [x["name"] for x in summary._medications(self.c.get(p + "/data").json(), "2026-11-29")]
        every = ["Fictorin 1 mg tablet", "Fictorin 5 mg tablet", "Placebex 5 mg tablet"]
        self.assertEqual(current(), every)
        self.assertEqual({k: m["current"] for k, m in med_reminders.current(db, pid).items()}, {"fictorin": True, "placebex": True})
        self.assertTrue(all(household.started(m, "2026-11-29") for m in household._meds(db, pid, None).values()))
        link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": None})), "profile_id": pid,
                "profile_name": "Two strengths (fictional)", "created_by": uid, "label": None, "expires": "", "created": ""}
        self.assertEqual([x["name"] for x in share_links._build(db, link, "2026-11-29", None)["medications"]], every)
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": "placebex", "times": ["21:00"], "days": ["mo"], "start": "2026-11-01"})
        self.assertEqual(r.status_code, 201, r.text)
        for key, left in (("fictorin", every[2:]), ("placebex", every[:2])):
            r = self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-11-10"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(current(), left)
            self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-11-11"}).status_code, 400, "stopped already")
            (m,) = [m for m in self.c.get(p + "/data").json()["medications"] if m["key"] == key]
            self.assertEqual(m["stop"], "2026-11-10")
            self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": key, "was": r.json()["was"]}).status_code, 200)
            self.assertEqual(current(), every)
        profiles.delete_profile(db, pid)
        db.close()

    def test_a_name_and_its_instructions_are_one_listings(self):
        """Whatever the person does to a medication in two strengths, its name, instructions and day are one listing's, on the
        summary, the card, a share link, Medications and in the calendar feed; and Stopped taking, or On hold, is every strength's."""
        import datetime as dt
        from server import clock, crypto, emergency, med_reminders, profiles, share_links
        today, every = clock.today(), ["mo", "tu", "we", "th", "fr", "sa", "su"]
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        said = {"Fictorin 5 mg tablet": ("1 tablet daily", iso(-300)), "Fictorin 1 mg tablet": ("3 tablets daily", iso(-60)), "Fictorin 20 mg tablet": ("2 daily", iso(-2)),
                "Fictorin 5 mg tablet 7 mg": ("as I take it", iso(-300))}
        five = med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1 tablet daily", status="Active")
        one = med("b", iso(-60), "Fictorin 1 mg tablet", instructions="3 tablets daily", status="Stopped")
        course = med("c", iso(-2), "Fictorin 20 mg tablet", instructions="2 daily", status="Active", end=iso(8))
        made = []

        def of(*rows):   # a profile with these records -> its address, and what each place says is current, the same in all
            pid = profiles.create_profile(db, f"One listing {len(made)} (fictional)", owner_id=uid)
            made.append(pid)
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            p = f"/api/profiles/{pid}"

            def places():
                s = self.c.post(p + "/summary/preview", json={"appointment": None, "since": None, "sections": ["medications"], "labs": []}, headers=H).json()["medications"]
                card = [x["text"].split(" (listed")[0] for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"]
                link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": None})), "profile_id": pid,
                        "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
                share = [(" ".join(x for x in (m["name"], m.get("strength")) if x), m["instructions"], m["since"], m["until"], m["status"]) for m in share_links._build(db, link, iso(0), None)["medications"]]
                got = [(m["name"], m["instructions"], m["since"]) for m in s]
                for name, dose, since in got + [x[:3] for x in share]:
                    self.assertEqual((dose, since), said[name])
                self.assertEqual(card, [f"{n}: {d}" for n, d, _ in got])
                self.assertEqual([x[:3] for x in share if not x[3] or x[3] > iso(0)], got)
                (m,) = self.c.get(p + "/data").json()["medications"]
                known = medications.lead(m["spans"])
                self.assertEqual(said[" ".join(x for x in (m["name"], medications.typed_strength(m)) if x)][0], known["dose"])
                for e in med_reminders.feed_events(db, pid, True, today)[0]:
                    self.assertEqual((e["summary"], e["dose"]), (m["name"], known["dose"]))
                if shutil.which("node") or os.environ.get("CI"):
                    from pagejs import page_js
                    page = page_js(f"DATA.medications = {json.dumps([m])}, medsLoad(), (m => [mrCurrent(m), [medLead(m), ...medBeside(m)].map(s => [s.title, s.dose]), medLead(m).dose, medStopFrom(m), medLead(m).reason || ''])(MEDS[0])",
                                   ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
                    self.assertEqual((page[0], page[2]), (bool(got), known["dose"]))
                    self.assertEqual(sorted(map(tuple, page[1])), sorted({(n, d) for n, d, _ in got} or {(known["title"], known["dose"])}))
                    places.page = page
                return [n.replace("Fictorin ", "").replace(" tablet", "") for n, _, _ in got], share
            return p, places

        def stop(p, n, code=200, **k):
            r = self.c.post(p + "/medications/stopped", headers=H, json={"key": "fictorin", "day": iso(n), **k})
            self.assertEqual(r.status_code, code, r.text)
            return r.json()

        def edit(p, **k):
            r = self.c.put(p + "/medications/listed", headers=H, json={"key": "fictorin", "start": iso(-300), "was": "", **k})
            self.assertEqual(r.status_code, 200, r.text)
        # a later strength stopped by the records: a stop planned, then a sooner one, then started again
        p, places = of(five, one)
        self.assertEqual(self.c.post(p + "/medications/reminders", headers=H, json={"med": "fictorin", "times": ["21:00"], "days": every, "start": iso(0)}).status_code, 201)
        was = stop(p, 5, reason="My own words")["was"]
        self.assertEqual(places(), (["5 mg"], [("Fictorin 5 mg tablet", "1 tablet daily", iso(-300), iso(5), "Stopped")]))
        if hasattr(places, "page"):
            self.assertEqual(places.page[4], "My own words")
        self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": "fictorin", "was": was}).status_code, 200)
        stop(p, -10)
        self.assertEqual(places(), ([], [("Fictorin 5 mg tablet", "1 tablet daily", iso(-300), iso(-10), "Stopped")]))
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "fictorin", "day": iso(-20)}).status_code, 400)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "fictorin", "day": iso(-3)}).status_code, 200)
        said["Fictorin 5 mg tablet"] = ("1 tablet daily", iso(-3))
        self.assertEqual([m["instructions"] for m in self.c.post(p + "/summary/preview", json={"appointment": None, "since": None, "sections": ["medications"], "labs": []}, headers=H).json()["medications"]], ["1 tablet daily"])
        said["Fictorin 5 mg tablet"] = ("1 tablet daily", iso(-300))
        # a course with an end to come beside it: listed in every place, until its end; stopped, both are
        p, places = of(five, course)
        both = [("Fictorin 20 mg tablet", "2 daily", iso(-2), iso(8), "Active"), ("Fictorin 5 mg tablet", "1 tablet daily", iso(-300), None, "Active")]
        self.assertEqual(places(), (["20 mg", "5 mg"], both))
        self.assertIn(iso(-2), stop(p, -10, 400)["detail"], "the course hadn't begun")
        stop(p, 3)
        self.assertEqual(places()[0], ["20 mg", "5 mg"])
        self.assertEqual({x[3] for x in places()[1]}, {iso(3)})
        stop(p, 0)
        self.assertEqual(places(), ([], [("Fictorin 5 mg tablet", "1 tablet daily", iso(-300), iso(0), "Stopped")]))
        # two with an end to come each; the strength and the words typed in stay with the listing they're for, stopped too
        p, places = of((five[0], {**five[1], "end": iso(30)}), course)
        self.assertEqual(places()[0], ["20 mg", "5 mg"])
        edit(p, strength="7 mg", dose="as I take it")
        self.assertEqual(places()[0], ["20 mg", "5 mg 7 mg"])
        stop(p, 0)
        self.assertEqual(places(), ([], [("Fictorin 5 mg tablet 7 mg", "as I take it", iso(-300), iso(0), "Stopped")]))
        # a name or a strength typed in for one, whatever it says, neither hides the other nor makes two of what two portals list as one
        twin = med("d", iso(-300), "FICTORIN 5MG TAB", instructions="1 po qd", status="Active", src="Hospital B")
        for typed in ({"name": "My pill"}, {"strength": "20 mg"}, {"name": "My pill", "strength": "7 mg"}):
            p, places = of(five, twin, course)
            edit(p, dose="as I take it", **typed)
            mine = " ".join([typed.get("name", "FICTORIN 5MG TAB"), typed.get("strength", "")]).strip()
            said[mine], n = ("as I take it", iso(-300)), mine.replace("Fictorin ", "")
            self.assertEqual(places()[0], ["20 mg", n], typed)
            stop(p, -1)
            self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "fictorin", "day": iso(0)}).status_code, 200)
            said[mine] = ("as I take it", iso(0))
            self.assertEqual([m["name"] for m in self.c.get(p + "/data").json()["medications"]], [typed.get("name", "FICTORIN 5MG TAB")])
        # On hold: neither is taken
        for rows in ((five, course), ((five[0], {**five[1], "end": iso(30)}), course), (five, one)):
            p, places = of(*rows)
            edit(p, status="On hold")
            got = places()
            self.assertEqual((got[0], [x[0::4] for x in got[1]]), ([], [("Fictorin 5 mg tablet", "On hold")]))
        for pid in made:
            profiles.delete_profile(db, pid)
        db.close()

    def test_a_stop_is_the_day_of_the_listing_its_known_by(self):
        """A later listing the records have as on hold or completed, with an end still to come, neither puts off the day a
        medication stops (on a share link, Medications, its schedule and the calendar feed) nor counts as a time it was taken."""
        import datetime as dt
        from server import clock, crypto, household, med_log, med_reminders, profiles, share_links
        today, every = clock.today(), ["mo", "tu", "we", "th", "fr", "sa", "su"]
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        made = []

        def of(*rows):   # its address, and what's said of it: (the share link's until, Medications' words, the days it gives a dose, the feed's last)
            pid = profiles.create_profile(db, f"A stop's day {len(made)} (fictional)", owner_id=uid)
            made.append(pid)
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            p = f"/api/profiles/{pid}"
            self.c.post(p + "/medications/reminders", headers=H, json={"med": "fictorin", "times": ["08:00"], "days": every, "start": iso(-9)})

            def said():
                link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": None})), "profile_id": pid,
                        "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
                (row,) = share_links._build(db, link, iso(0), None)["medications"]
                m, lines = med_reminders.current(db, pid)["fictorin"], med_reminders.listing(db, pid)
                self.assertEqual((row["name"], row["instructions"], m["stop"]), ("Fictorin 5 mg tablet", "1 daily", row["until"]))
                days = [n for n in range(-9, 50) if med_log.scheduled(lines, today + dt.timedelta(days=n), m["stop"], medications.gaps(m), m["start"], m.get("ended"))]
                feed = " ".join(x for e in med_reminders.feed_events(db, pid, True, today)[0] for x in e["lines"])
                if shutil.which("node") or os.environ.get("CI"):
                    from pagejs import page_js
                    page = page_js(f"DATA.medications = {json.dumps([m])}, DATA.reminders = {json.dumps(lines)}, medsLoad(), {json.dumps([iso(n) for n in range(-9, 50)])}.flatMap((d, i) => mrDoses(MEDS[0], d).length ? [i - 9] : [])",
                                   ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
                    self.assertEqual(page, days)
                    where = page_js(f"DATA.medications = {json.dumps([m])}, medsLoad(), (m => [medPastWhen(m).join('').split(' – ')[1], medSince(m) === dayTs(m.spans.findLast(s => s.open)?.from || m.spans[0].from), mrStarted(m)])(MEDS[0])",
                                    ["dates.js", "meds.js", "medications.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});")
                    self.assertEqual(where[1:], [True, household.started(household._meds(db, pid, None)["fictorin"], iso(0))])
                    if m["stop"]:
                        d = dt.date.fromisoformat(m["stop"])
                        self.assertEqual(where[0].split(" · ")[0], f"{d:%b} {d.day}, {d.year}")
                return row["until"], days, feed
            return p, said
        five = med("a", iso(-100), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")
        for status in ("On hold", "Completed"):
            other = med("b", iso(-60), "Fictorin 2 mg tablet", instructions="2 daily", status=status, end=iso(40))
            for n in (0, 3):
                p, said = of(five, other)
                self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "fictorin", "day": iso(n), "reason": "why"}).status_code, 200)
                until, days, feed = said()
                self.assertEqual((until, days), (iso(n), list(range(-9, n + 1))))
                self.assertNotIn(iso(40).replace("-", "")[:6], feed)
            # stopped, then started again: the days between aren't days it was taken
            p, said = of(five, other)
            self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "fictorin", "day": iso(-6)}).status_code, 200)
            self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "fictorin", "day": iso(-2)}).status_code, 200)
            self.assertEqual(said()[:2], (None, [n for n in range(-9, 50) if n not in range(-5, -2)]))
            # nothing pressed: ended by the records, that day; then started again
            p, said = of((five[0], {**five[1], "end": iso(-20)}), other)
            self.assertEqual(said()[0], iso(-20))
            self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "fictorin", "day": iso(-2)}).status_code, 200)
            self.assertEqual(said()[0], None)
            m = self.c.get(p + "/data").json()["medications"][0]
            self.assertEqual(medications.gaps(m), [(iso(-19), iso(-3))])
        # the FHIR export has the end the records give, not the next listing's day, of one whose words the person changed
        from server import fhir_export
        (m,) = medications.history(records_of((five[0], {**five[1], "end": iso(20)}), med("b", iso(-60), "Fictorin 2 mg tablet", status="Completed")))
        medications.apply(m, {"id": 1, "key": "fictorin", "own": False, "dose": "as I take it"})
        self.assertEqual([(s["dose"], fhir_export._med_said(s)["end"]) for s in m["spans"]], [("as I take it", iso(20)), ("", iso(-60))])
        # "Since" is from the first day of one that's taken still, whatever stopped after it
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            (m,) = medications.history(records_of(five, med("b", iso(-60), "Fictorin 1 mg tablet", status="Stopped"), med("c", iso(-30), "Fictorin 2 mg tablet", status="On hold", end=iso(40))))
            (k,) = medications.history(records_of(five, med("b", iso(-60), "Fictorin 1 mg tablet", status="Stopped"), med("c", iso(-30), "Fictorin 2 mg tablet", status="Active")))
            self.assertEqual(page_js(f"DATA.medications = {json.dumps([m, k])}, medsLoad(), MEDS.map(m => medSince(m) === dayTs({json.dumps(iso(-100))}))", ["dates.js", "meds.js", "medications.js"],
                                     "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});"), [True, True])
        for pid in made:
            profiles.delete_profile(db, pid)
        db.close()

    def scheduled_med(self, db, *rows):
        """A new profile with these records of Fictorin and a dose of it at 08:00 every day, reminded: its id."""
        from server import clock, med_reminders, profiles
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Scheduled (fictional)", owner_id=uid)
        self.addCleanup(profiles.delete_profile, db, pid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            med_reminders.add(db, pid, {"id": uid, "username": "robin"}, {
                "med": "fictorin", "name": "Fictorin", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": list(med_reminders.DAYS),
                "from": (clock.today() - timedelta(days=60)).isoformat(), "until": None, "tz": "UTC", "asneeded": False, "dose": None}, True)
        return pid

    def doses_today(self, db, pid):
        """(how many of its reminders go out today, how many doses Household lists, whether its calendar goes on)"""
        from server import clock, household, med_reminders, notify
        zone = med_reminders._zone("UTC")
        at = notify._at(clock.today(), "08:00", zone)
        return (len(notify._open_doses(db, pid, notify._dose_times(db, pid, at, at))),
                len(household.part(db, {"id": pid, "name": "x", "role": "owner"}, clock.today(), zone)["doses"]),
                bool(med_reminders.feed_events(db, pid, True, clock.today())[0]))

    def test_a_strength_stopped_with_an_end_ahead_ends_the_schedule(self):
        """5 mg listed as active, then 10 mg listed as stopped already, its end still to come: a schedule from before ended on
        the day of the record that says so, as the medication's own stop would, with no reminder, dose or calendar entry since."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = self.scheduled_med(db, med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1 daily", status="Active"),
                                 med("b", iso(-30), "Fictorin 10 mg tablet", instructions="2 daily", status="Stopped", end=iso(20)))
        (m,) = self.c.get(f"/api/profiles/{pid}/data").json()["medications"]
        self.assertEqual((m["name"], m["stop"], m["ended"], self.doses_today(db, pid)), ("Fictorin 5 mg tablet", None, iso(-30), (0, 0, False)))

    def press(self, db, pid, rid, how):
        """Someone turns a schedule line on, changes it, or removes it and sets a new one, through the app."""
        from server import clock, med_reminders
        path, start = f"/api/profiles/{pid}/medications/reminders", lambda n: (clock.today() - timedelta(days=n)).isoformat()
        line = {"med": "fictorin", "times": ["08:00"], "amounts": [{"amount": 2, "unit": "tablet"}], "days": list(med_reminders.DAYS), "start": start(60)}
        if how == "on":
            r = self.c.patch(f"{path}/{rid}", headers=H, json={"on": True, "paused": False})
        elif how == "changed":
            r = self.c.put(f"{path}/{rid}", headers=H, json={**line, "was": med_reminders.listing(db, pid, [rid])[0]["rev"]})
        else:
            self.assertEqual(self.c.delete(f"{path}/{rid}", headers=H).status_code, 200)
            r = self.c.post(path, headers=H, json={**line, "start": start(0), "on": True})
        self.assertIn(r.status_code, (200, 201), r.text)

    def test_a_schedule_goes_by_what_was_known_when_it_was_set(self):
        """med_reminders.stopped_on's rule, for a line never touched, turned on, changed, and a new one, with records that change
        or arrive on the way: 5 mg active, 10 mg stopped or with an end planned. What was known when the line was set doesn't
        end it, nor the planned end when it comes, nor a later end of the same record; a stop that came later does. The page the same."""
        from server import clock, household, med_reminders
        first, was = clock.today(), clock.OFFSET
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(records._cache.clear)
        self.addCleanup(setattr, clock, "OFFSET", was)
        days, pages = (0, 1, 4, 5, 9, 10, 11, 14, 15, 16, 19, 20, 21, 30, 35, 36, 41, 60), []

        def rec(t, mg, status, end=None):
            return med(f"r{t}-{mg}", iso(t), f"Fictorin {mg} mg tablet", instructions=f"{mg} mg daily", status=status, **({} if end is None else {"end": iso(end)}))
        five, stopped, planned = rec(-300, 5, "Active"), rec(-30, 10, "Stopped"), rec(-30, 10, "Active", 20)

        def gives(how, *steps, on=0):   # steps: (from this day, the records then); on: the day it's pressed, or days -> the days it gives its dose on
            clock.OFFSET, got = was, []
            pid = self.scheduled_med(db, *steps[0][1])
            (rid,) = [x["id"] for x in med_reminders.listing(db, pid)]
            for n in days:
                clock.OFFSET = was + n * 86400
                now, changed = [rows for d, rows in steps if d <= n][-1], [rows for d, rows in steps if d <= max([x for x in days if x < n], default=-1)][-1:]
                if changed and changed[0] is not now:   # (as its source sends them again: the ones before gone)
                    with dbm.transaction(db):
                        db.execute("DELETE FROM events WHERE profile_id=?", (pid,))
                        records.store(db, pid, records_of(*now), "connection:9", fmt="fhir")
                records._cache.clear()
                if how and n in (on if isinstance(on, tuple) else (on,)):
                    self.press(db, pid, rid, how)
                    rid = max(x["id"] for x in med_reminders.listing(db, pid)) if how == "new" else rid
                sent, listed, feed = self.doses_today(db, pid)
                self.assertEqual((sent, listed), (1, 1) if sent else (0, 0), n)
                self.assertTrue(feed or not sent, n)
                m, lines = med_reminders.current(db, pid)["fictorin"], med_reminders.listing(db, pid)
                if lines:
                    pages.append((iso(n), m, lines, bool(sent), (how, n, steps[-1])))
                got += [n] * sent
            clock.OFFSET = was
            return got

        def upto(n, frm=0):
            return [d for d in days if frm <= d <= n]
        every, new, twenty = days[-1], rec(10, 10, "Stopped"), rec(-60, 20, "Active")
        for name, steps, untouched, set_, on in (
                ("1 stopped, its end ahead", [(0, [five, rec(-30, 10, "Stopped", 20)])], [], upto(every), 0),
                ("1 its source moves that end", [(0, [five, rec(-30, 10, "Stopped", 20)]), (10, [five, rec(-30, 10, "Stopped", 35)])], [], upto(every), 0),
                ("1 or takes it back", [(0, [five, rec(-30, 10, "Stopped", 20)]), (10, [five, stopped])], [], upto(every), 0),
                ("2 stopped, no end; one added later", [(0, [five, stopped]), (5, [five, rec(-30, 10, "Stopped", 20)])], [], upto(every), 0),
                ("2 stopped, an end behind added", [(0, [five, stopped]), (5, [five, rec(-30, 10, "Stopped", -3)])], [], upto(every), 0),
                ("3 an end planned", [(0, [five, planned])], upto(20), upto(every), 0),
                ("3 moved later", [(0, [five, planned]), (10, [five, rec(-30, 10, "Active", 35)])], upto(35), upto(every), 0),
                ("3 moved earlier", [(0, [five, planned]), (10, [five, rec(-30, 10, "Active", 15)])], upto(15), upto(15), 0),
                ("3 listed again with that end", [(0, [five, planned]), (10, [five, planned, rec(10, 10, "Active", 20)])], upto(20), upto(every), 0),
                ("3 prescribed again to a later end", [(0, [five, planned]), (10, [five, planned, rec(10, 10, "Active", 35)])], upto(35), upto(35), 0),
                ("4 stopped by a new record", [(0, [five, planned]), (10, [five, planned, new])], upto(10), upto(10), 0),
                ("4 with an end before", [(0, [five, planned]), (10, [five, planned, rec(10, 10, "Stopped", 5)])], upto(10), upto(10), 0),
                ("4 with an end after", [(0, [five, planned]), (10, [five, planned, rec(10, 10, "Stopped", 35)])], upto(10), upto(10), 0),
                ("4 with that same end", [(0, [five, planned]), (10, [five, planned, rec(10, 10, "Stopped", 20)])], upto(10), upto(10), 0),
                ("4 dated before the line was set", [(0, [five, planned]), (10, [five, planned, rec(-1, 10, "Stopped")])], upto(9), upto(9), 0),
                ("5 its own record stopped", [(0, [five, planned]), (10, [five, stopped])], upto(9), upto(9), 0),
                ("5 its end as it was", [(0, [five, planned]), (10, [five, rec(-30, 10, "Stopped", 20)])], upto(9), upto(9), 0),
                ("5 its end that day", [(0, [five, planned]), (10, [five, rec(-30, 10, "Stopped", 10)])], upto(9), upto(9), 0),
                ("5 its end later", [(0, [five, planned]), (10, [five, rec(-30, 10, "Stopped", 35)])], upto(9), upto(9), 0),
                ("6 stopped, listed again, stopped again", [(0, [five, stopped]), (5, [five, stopped, rec(5, 10, "Active")]), (10, [five, stopped, rec(5, 10, "Active"), new])], upto(10, 5), upto(10), 0),
                ("7 the 5 mg stops too", [(0, [five, stopped]), (10, [five, stopped, rec(10, 5, "Stopped")])], upto(10, 10), upto(10), 0),   # (the last day of the medicine itself)
                ("7 by its own record", [(0, [five, stopped]), (10, [rec(-300, 5, "Stopped"), stopped])], [], upto(9), 0),
                ("7 and the 10 mg to its end", [(0, [five, planned]), (10, [rec(-300, 5, "Stopped"), planned])], upto(20), upto(20), 0),
                # set only once the planned end had come: its record's status, or a later end, says nothing more; another's stop does
                ("set after its end", [(0, [five, planned])], upto(20), upto(20) + upto(every, 30), 30),
                ("set after its end, then marked stopped", [(0, [five, planned]), (35, [five, stopped])], upto(20), upto(20) + upto(every, 30), 30),
                ("set after its end, then another stops", [(0, [five, planned]), (35, [five, planned, rec(35, 10, "Stopped")])], upto(20) + [35], upto(20) + upto(35, 30), 30),
                # three strengths, a later one stopped already: another that was taken stops too
                ("8 an earlier one's own record stopped", [(0, [five, twenty, stopped]), (10, [five, rec(-60, 20, "Stopped"), stopped])], [], upto(9), 0),
                ("8 its end that day", [(0, [five, twenty, stopped]), (10, [five, rec(-60, 20, "Stopped", 10), stopped])], [], upto(9), 0),
                ("8 its end ahead", [(0, [five, twenty, stopped]), (10, [five, rec(-60, 20, "Stopped", 35), stopped])], [], upto(9), 0),
                ("8 an end planned for it", [(0, [five, twenty, stopped]), (10, [five, rec(-60, 20, "Active", 15), stopped])], [], upto(15), 0),
                ("8 by a new record", [(0, [five, twenty, stopped]), (10, [five, twenty, stopped, rec(10, 20, "Stopped")])], upto(10, 10), upto(10), 0),
                ("8 by one that came late", [(0, [five, twenty, stopped]), (10, [five, twenty, stopped, rec(-40, 20, "Stopped")])], [], upto(9), 0),
                ("8 while a later one is taken still", [(0, [five, twenty, planned]), (10, [five, rec(-60, 20, "Stopped"), planned])], upto(20), upto(20), 0),
                ("8 the first of them", [(0, [five, twenty, stopped]), (10, [rec(-300, 5, "Stopped"), twenty, stopped])], [], upto(every), 0),
                ("8 two of one day", [(0, [five, rec(-30, 20, "Active"), rec(-30, 40, "Stopped")]), (10, [five, rec(-30, 20, "Stopped"), rec(-30, 40, "Stopped")])], [], upto(9), 0),
                ("8 and nothing more stops", [(0, [five, twenty, stopped]), (10, [five, twenty, rec(-30, 10, "Completed", 5)])], [], upto(every), 0),
                # pressed again while its record said active: what was kept before is replaced
                ("9 listed again, set, stopped again", [(0, [five, stopped]), (5, [five, rec(-30, 10, "Active")]), (10, [five, stopped])], upto(9, 5), upto(9), (0, 9)),
                ("9 the same in new records, and one before", [(0, [five, stopped]), (5, [five, rec(-30, 10, "Active")]), (10, [five, stopped, rec(-45, 20, "Stopped")])], upto(9, 5), upto(9), (0, 9)),
                # a record gone, and what's left was known
                ("10 the latest stop's record gone", [(0, [five, rec(-60, 10, "Stopped"), rec(-30, 20, "Stopped")]), (10, [five, rec(-60, 10, "Stopped")])], [], upto(every), 0),
                ("10 the record of one taken gone, stopped before", [(0, [five, rec(-60, 20, "Stopped"), rec(-30, 20, "Active")]), (10, [five, rec(-60, 20, "Stopped")])], upto(9), upto(every), 0),
                ("10 the same, that one to have ended later", [(0, [five, rec(-60, 20, "Stopped", -20), rec(-30, 20, "Active")]), (10, [five, rec(-60, 20, "Stopped", -20)])], upto(9), upto(every), 0),
                # the planned end came, and its record says so
                ("11 then Completed", [(0, [five, planned]), (21, [five, rec(-30, 10, "Completed", 20)])], upto(20), upto(every), 0),
                ("11 Completed, a later end", [(0, [five, planned]), (21, [five, rec(-30, 10, "Completed", 21)])], upto(20), upto(every), 0),
                ("11 Completed before it, an earlier end", [(0, [five, planned]), (10, [five, rec(-30, 10, "Completed", 5)])], upto(9), upto(9), 0),
                ("11 Completed, with no end", [(0, [five, planned]), (10, [five, rec(-30, 10, "Completed")])], upto(9), upto(9), 0),
                ("11 one with no end planned", [(0, [five, rec(-30, 10, "Active")]), (10, [five, rec(-30, 10, "Completed", 10)])], upto(9), upto(9), 0),
                ("11 of an earlier strength", [(0, [five, rec(-60, 20, "Active", 20), stopped]), (21, [five, rec(-60, 20, "Completed", 20), stopped])], [], upto(every), 0),
                # an old record that comes late
                ("12 before the stop known", [(0, [five, stopped]), (10, [five, stopped, rec(-60, 20, "Stopped")])], [], upto(every), 0),
                ("12 before the one with an end planned", [(0, [five, planned]), (10, [five, planned, rec(-60, 20, "Stopped")])], upto(20), upto(every), 0),
                ("12 after the only one", [(0, [five]), (10, [five, rec(-60, 20, "Stopped")])], upto(9), upto(9), 0)):
            for how in (None, "on", "changed", "new"):
                with self.subTest(name, how=how):
                    self.assertEqual(gives(how, *steps, on=on), set_ if how else untouched)
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            for k in range(0, len(pages), 100):
                part = pages[k:k + 100]
                got = page_js("CS.map(([day, m, lines]) => { Date.now = () => Date.parse(day + 'T12:00:00Z'); DATA.medications = [m]; DATA.reminders = lines; medsLoad(); "
                              "return [mrDoses(MEDS[0], zToday()).length > 0, lines.every(r => mrState(r, MEDS[0]).cls === 'ended')]; })", ["dates.js", "meds.js"],
                              "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null; var CS = " + json.dumps([x[:3] for x in part]) + ";")
                for x, y in zip(part, got):   # (its dose, and a line with none is said to have ended)
                    self.assertEqual((y[0], x[3] or y[1]), (x[3], True), x[4])

    def test_a_stop_over_before_a_line_begins_doesnt_end_it(self):
        """5 mg active, its reminder set today; then a second hospital's file with another strength. A course over before the
        line begins, however short, leaves its reminder, Household's dose and its calendar as they were, and the page says it's
        on. A stop after the line begins, one with no day given, and one of a strength taken when the line was set end it."""
        from server import clock, med_reminders
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        rec = lambda t, mg, status, **k: med(f"r{mg}{status}", iso(t), f"Fictorin {mg} mg tablet", instructions=f"{mg} mg daily", status=status, **k)   # noqa: E731
        five, ten = rec(-400, 5, "Active"), rec(-300, 10, "Active")
        cases = [("a finished course", [five], "new", rec(-200, 40, "Completed", end=iso(-195)), True),
                 ("a course of one day", [five], "new", rec(-200, 40, "Completed", end=iso(-200)), True),
                 ("one stopped early", [five], "new", rec(-200, 40, "Stopped", end=iso(-195)), True),
                 ("a line begun before now", [five], "on", rec(-200, 40, "Completed", end=iso(-195)), True),
                 ("over since the line began", [five], "on", rec(-40, 40, "Completed", end=iso(-30)), False),
                 ("over on the day it began", [five], "on", rec(-70, 40, "Completed", end=iso(-60)), False),
                 ("stopped, and not when", [five], "new", rec(-200, 40, "Stopped"), False),
                 ("stopped, its end still ahead", [five], "new", rec(-200, 40, "Stopped", end=iso(5)), False),
                 ("a strength taken then", [five, ten], "new", rec(-200, 10, "Stopped", end=iso(-195)), False)]
        for name, before, how, comes, goes_on in cases:
            with self.subTest(name):
                pid = self.scheduled_med(db, *before)
                (rid,) = [x["id"] for x in med_reminders.listing(db, pid)]
                self.press(db, pid, rid, how)
                self.assertEqual(self.doses_today(db, pid), (1, 1, True))
                with dbm.transaction(db):
                    records.store(db, pid, records_of(comes), "connection:10", fmt="fhir")
                self.assertEqual(self.doses_today(db, pid), (1, 1, True) if goes_on else (0, 0, False))
                if shutil.which("node") or os.environ.get("CI"):
                    from pagejs import page_js
                    data = self.c.get(f"/api/profiles/{pid}/data").json()
                    js = page_js(f"DATA.medications = {json.dumps(data['medications'])}, DATA.reminders = {json.dumps(med_reminders.listing(db, pid))}, medsLoad(), "
                                 "[mrDoses(MEDS[0], zToday()).length, mrAll(MEDS[0]).every(r => mrState(r, MEDS[0]).cls === 'ended')]",
                                 ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
                    self.assertEqual(js, [1, False] if goes_on else [0, True])

    def said_everywhere(self, db, pid):
        """What each place lists of a profile's medications: {"summary": [(name, instructions)], "pdf": its text,
        "card", "share", "then" (a link with a last day, today): the same, "notes": every note said,
        "page": for each medication [whether it's current, Current's words, Edit's directions, the sentence said with it]}"""
        import io
        from pypdf import PdfReader
        from server import clock, crypto, emergency, share_links
        p, today = f"/api/profiles/{pid}", clock.today().isoformat()
        body = {"appointment": None, "since": None, "sections": ["medications"], "labs": []}
        s = self.c.post(p + "/summary/preview", json=body, headers=H).json()
        pdf = " ".join(" ".join(x.extract_text() for x in PdfReader(io.BytesIO(self.c.post(p + "/summary/pdf", json=body, headers=H).content)).pages).split())
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        card = [x for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"]

        def link(to):
            return share_links._build(db, {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": to})), "profile_id": pid,
                                           "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}, today, None)["medications"]
        share, then = link(None), link(today)
        out = {"summary": [(m["name"], m["instructions"]) for m in s["medications"]], "pdf": pdf, "card": [x["text"] for x in card],
               "share": [(m["name"], m["instructions"]) for m in share], "then": [(m["name"], m["instructions"]) for m in then],
               "notes": {s.get("medications_note"), *(x.get("note") for x in card + share + then)}, "page": None}
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            out["page"] = page_js(f"DATA.medications = {json.dumps(self.c.get(p + '/data').json()['medications'])}, medsLoad(), MEDS.map(m => [mrCurrent(m), medListed(m), mmListed(m).dose, medNote(m)])",
                                  ["dates.js", "meds.js", "medications.js", "medmine.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});")
        return out

    def stored(self, db, *imports):   # a new profile with these imports, each a list of records
        from server import profiles
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Listings (fictional)", owner_id=uid)
        self.addCleanup(profiles.delete_profile, db, pid)
        for n, rows in enumerate(imports):
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), f"connection:{n + 20}", fmt="fhir")
        return pid

    def test_a_course_taken_to_its_end_doesnt_end_the_strength_before_it(self):
        """5 mg active, then 40 mg with the very same instructions: Completed with its end, the 5 mg is listed everywhere, with
        the note that the records don't say whether one replaced the other. Stopped, Discontinued, On hold, or Completed with
        no end: both ended, as before."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        five = med("a", iso(-400), "Fictorin 5 mg tablet", instructions="Take 1 tablet daily", status="Active")
        for status, end, stays in (("Completed", -195, True), ("Ended", -195, True), ("completed", -200, True), ("Completed", 5, True), ("Completed", None, False), ("Stopped", -195, False),
                                   ("Discontinued", -195, False), ("On hold", None, False), ("On hold", -195, False)):
            with self.subTest(status, end=end):
                got = self.said_everywhere(db, self.stored(db, [five], [med("b", iso(-200), "Fictorin 40 mg tablet", instructions="take 1 tablet daily",
                                                                            status=status, **({"end": iso(end)} if end else {}))]))
                want = [("Fictorin 5 mg tablet", "Take 1 tablet daily")] if stays else []
                self.assertEqual((got["summary"], len(got["card"])), (want, len(want)))
                if stays:
                    self.assertEqual((got["share"], got["then"], got["notes"]), (want, want, {medications.LATER}))
                    self.assertIn(medications.LATER, got["pdf"])
                if got["page"]:
                    self.assertEqual(got["page"][0][0], stays)

    def test_two_sets_of_directions_are_each_listed(self):
        """One source lists one strength twice from one day, in the morning and at bedtime, or its dose changed: the records don't
        say which, so every place lists each by itself, with the day and a sentence, never one instruction made of two, and
        counts one medication. A newer file's words are never hidden behind an older one's two: its own two are the ones listed, or
        its one; another source's one is listed with them. One of them ended or stopped, the same words twice, two sources' words
        for one prescription, or a newer file's of the same day: one row and no sentence, as it was."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        name = "Insulin fictargine 100 unit/mL"
        am, noon, pm, more = "10 units every morning", "5 units at noon", "22 units at bedtime", "28 units at bedtime"

        def one(i, dose, t=-30, src="Maple Grove Clinic", title=name, **k):
            return med(i, iso(t), title, instructions=dose, src=src, **{"status": "Active", **k})
        ahead = {"status": "Active", "end": iso(9)}
        for case, imports, want in (
                ("one document", [[one("a", am), one("b", pm)]], [am, pm]),
                ("the records' order", [[one("a", pm), one("b", am)]], [pm, am]),
                ("no source named", [[one("a", am, src=None), one("b", pm, src=None)]], [am, pm]),
                ("three", [[one("a", am), one("b", noon), one("c", pm)]], [am, noon, pm]),
                ("one of them twice", [[one("a", pm), one("b", am), one("c", pm.upper(), title=name + " pen")]], [am, pm.upper()]),
                ("one with an end to come", [[one("a", am, **ahead), one("b", pm)]], [am, pm]),
                ("both with one", [[one("a", am, **ahead), one("b", pm, end=iso(12))]], [am, pm]),
                ("another source has one of them in its own words", [[one("a", am), one("b", pm)], [one("c", "22 u qhs", src="Hospital B")]], [am, pm, "22 u qhs"]),
                ("another source's newer dose of one of them", [[one("a", am), one("b", pm)], [one("c", more, src="Hospital B")]], [am, pm, more]),
                ("a newer file with one of them changed", [[one("a", am), one("b", pm)], [one("c", am), one("d", more)]], [am, more]),
                ("the same, the changed one first", [[one("a", am), one("b", pm)], [one("c", more), one("d", am)]], [am, more]),
                ("the same, another source's", [[one("a", am), one("b", pm)], [one("c", am, src="Hospital B"), one("d", more, src="Hospital B")]], [am, more]),
                ("a newer file with both changed", [[one("a", am), one("b", pm)], [one("c", "12 units every morning"), one("d", more)]], ["12 units every morning", more]),
                ("a newer file with one alone", [[one("a", am), one("b", pm)], [one("c", more)]], [more]),
                ("the same, no source named", [[one("a", am, src=None), one("b", pm, src=None)], [one("c", more, src=None)]], [more]),
                ("one ended", [[one("a", am, end=iso(-3)), one("b", pm)]], [pm]),
                ("one stopped", [[one("a", am), one("b", pm, status="Stopped")]], [am]),
                ("one on hold", [[one("a", am, status="On hold"), one("b", pm)]], [pm]),
                ("the same words", [[one("a", pm), one("b", pm.upper(), title=name + " pen")]], [pm.upper()]),
                ("one with none", [[one("a", ""), one("b", pm)]], [pm]),
                ("two sources", [[one("a", am)], [one("b", "10 u qam", src="Hospital B")]], ["10 u qam"]),
                ("two sources in one file", [[one("a", am), one("b", "10 u qam", src="Hospital B")]], ["10 u qam"]),
                ("a newer file", [[one("a", am)], [one("b", "12 units every morning")]], ["12 units every morning"]),
                ("another day", [[one("a", am, -50), one("b", pm)]], [pm])):
            with self.subTest(case):
                got = self.said_everywhere(db, self.stored(db, *imports))
                for place in ("summary", "share", "then"):
                    self.assertEqual([x[1] for x in got[place]], want, place)
                self.assertEqual([x.split(" (listed")[0].split(": ", 1)[1] for x in got["card"]], want)
                self.assertEqual([" (listed" in x for x in got["card"]], [len(want) > 1] * len(want))
                self.assertIn("Current medications (1)", got["pdf"])
                for x in want:
                    self.assertIn(x, got["pdf"])
                say = medications.DIRECTIONS if len(want) > 1 else None
                if case != "one stopped":
                    self.assertEqual(got["notes"], {say})
                    self.assertEqual(medications.DIRECTIONS in got["pdf"], len(want) > 1)
                if got["page"]:
                    ((current, words, edit, note),) = got["page"]
                    self.assertEqual((current, edit in want, note), (True, True, say))
                    self.assertEqual([x.split(" (listed")[0].split(" · ")[-1] for x in words.replace("; also listed: ", "; ").split("; ")], want)
                    self.assertEqual("; also listed: " in words, len(want) > 1)
        # beside another strength, taken still or not: each a row, the newest first, and one sentence true of both
        for case, last, rows in (("taken", {}, [("Insulin fictargine 300 unit/mL", noon), (name, am), (name, pm)]), ("over", {"status": "Completed", "end": iso(-2)}, [(name, am), (name, pm)])):
            with self.subTest("another strength " + case):
                got = self.said_everywhere(db, self.stored(db, [one("a", am), one("b", pm), one("c", noon, -5, title="Insulin fictargine 300 unit/mL", **last)]))
                for place in ("summary", "share", "then"):
                    self.assertEqual(got[place], rows, place)
                self.assertEqual(got["notes"], {medications.BOTH})
                if got["page"]:
                    self.assertEqual(got["page"][0][3], medications.BOTH)
        # nor is a newer listing of a strength hidden behind an older two of it where another strength leads
        five, one_mg, evening = "Fictarin 5 mg tablet", "Fictarin 1 mg tablet", "1 tablet every evening"
        pair = [one("a", "1 tablet on Mon and Fri", title=five), one("b", "2 tablets on other days", title=five)]
        with_it = (one_mg, "1 tablet with the 5 mg")
        for case, src, rows, say in (("the same source", "Maple Grove Clinic", [with_it, (five, evening)], medications.SEVERAL),
                                     ("another source", "Hospital B", [with_it, (five, "1 tablet on Mon and Fri"), (five, "2 tablets on other days"), (five, evening)], medications.BOTH)):
            with self.subTest("another strength leads, a newer listing of " + case):
                got = self.said_everywhere(db, self.stored(db, pair, [one("c", evening, title=five, src=src), one("d", with_it[1], title=one_mg, src=src)]))
                for place in ("summary", "share", "then"):
                    self.assertEqual(got[place], rows, place)
                self.assertEqual(got["notes"], {say})
                if got["page"]:
                    self.assertEqual(got["page"][0][3], say)
        # a listing with a strength isn't one of two that give none
        (m,) = medications.history(records_of(*[med(n, iso(-30), title, instructions=dose, src=src, status="Active") for n, title, dose, src in (
            (1, "Fictarin", am, "Hospital B"), (2, "Fictarin", pm, "Hospital B"), (3, five, evening, "Maple Grove Clinic"))]))
        self.assertEqual([bool(s.get("together")) for s in m["spans"]], [True, True, False])
        # another medication's rows and sentence aren't touched
        got = self.said_everywhere(db, self.stored(db, [one("a", am), one("b", pm), one("c", noon, title="Placebex 5 mg tablet")]))
        self.assertEqual((got["summary"], got["card"][2]), ([(name, am), (name, pm), ("Placebex 5 mg tablet", noon)], "Placebex 5 mg tablet: " + noon))
        self.assertIn("Current medications (2)", got["pdf"])

    def test_the_newest_of_one_day_is_by_the_records_number(self):
        """Of two listings of one day, the later record's is the newest, 100 after 99 too (not as text)."""
        for first in (9, 99, 9999):
            events = [{"id": first + n, "k": "med", "t": "2026-05-01", "title": "Fictorin 5 mg tablet", "imp": n} for n in (1, 0)]
            details = {str(first + n): {"instructions": dose, "status": "Active", "src": "Maple Grove Clinic"} for n, dose in enumerate(("Take 1 daily", "Take 2 daily"))}
            (m,) = medications.history({"events": events, "details": details})
            self.assertEqual(medications.lead(m["spans"])["dose"], "Take 2 daily", first)

    def test_hundreds_of_listings_current_at_once(self):
        """A file with hundreds of same-day listings of one medicine, all current, doesn't hold up its profile (or a save, or
        the reminders), and one of two sets of directions among them is still listed."""
        import time

        def of(*rows):   # (its title, instructions, status, end, source)
            return records_of(*[med(n, "2026-05-01", title, instructions=dose, status=status, src=src, **({"end": end} if end else {}))
                                for n, (title, dose, status, end, src) in enumerate(rows, 1)])
        kinds = [(f"Fictorin 5 mg {n} {unit}", f"take {n}", "Active", None, src) for unit, src, first in (("meq", "Maple Grove Clinic", 1), ("units", "Hospital B", 5001)) for n in range(first, first + 200)]
        ended = [(f"Fictorin {n} mg", f"take {n}", status, end, "Maple Grove Clinic") for n, status, end in
                 [(n, "Last on a visit's list 2026-05-05", None) for n in range(1, 251)] + [(n, "Stopped", "2026-05-06") for n in range(5001, 5251)]]
        two = [("Fictorin 7 mg", dose, "Active", None, "Maple Grove Clinic") for dose in ("1 in the morning", "2 at bedtime")]
        for what, rows in (("two kinds of strengths", kinds + two), ("no longer listed, and stopped", ended)):
            with self.subTest(what):
                began = time.monotonic()
                (m,) = medications.history(of(*rows))
                self.assertLess(time.monotonic() - began, 3)
                if rows[-1] is two[-1]:
                    self.assertEqual(sorted(s["dose"] for s in m["spans"] if s["title"] == "Fictorin 7 mg" and not s.get("twin")), ["1 in the morning", "2 at bedtime"])

    def test_an_end_in_the_year_1_is_no_end(self):   # #2138
        """An end of 0001-01-01, some portals' "none", ends nothing its status doesn't say is over; another end beside it is read, whichever comes first."""
        first, real = "0001-01-01", "2026-03-01"
        taken = ("Active", "", "Unknown", "Not yet finished", "Expired, still taking", "Zzyzx", "Not started", "Currently taking", "Take until finished",
                 "Active until finished", "Active, still taking", "Never stopped", "Not yet started", "Active, not paused", "Resumed", "Resumed after being paused", "Restarted 2025 after being on hold",
                 "Taking: Yes", "Discontinue if a rash appears", "Active, never replaced", "Not removed")
        over = ("Stopped", "Completed", "On hold", "On-hold", "Expired", "No longer taking", "Not taking", "not currently taking", "Finished", "Past", "Inactive", "Complete",
                "Discontinued by the clinic", "Prescription expired", "Currently on hold", "Discontinued until further notice", "Entered in error", "Aborted", "Terminated",
                "Active - on hold", "Active (not taking)", "Active; discontinued 2024", "Current, on hold", "Taking: No", "Active: no", "Paused", "Ceased", "Withdrawn", "Revoked", "No longer prescribed",
                "Active, paused", "On hold until finished", "Stopped, not yet restarted", "Resumed, then stopped", "Resumed after being paused; stopped 2024", "Not resumed after being paused",
                "Replaced", "Replaced by another strength", "Superseded", "Discontinue", "D/C", "DC'd", "Historical", "Removed", "Deleted", "Refused", "Declined", "Nullified")
        for status in (*taken, *over):
            for end in (first, first + "T00:00:00Z"):
                for start in ("2026-01-01", first):
                    with self.subTest(status, end=end, start=start):
                        data = records_of(med(1, start, "Fictorin 5 mg tablet", status=status, end=end))
                        (m,) = medications.history(data)
                        self.assertEqual((m["stop"], m["spans"][0]["open"]), (None, True) if status in taken else (start, False))
                        (then,) = medications.as_on({**data, "medications": [m]}, "2026-06-01")
                        self.assertEqual(then["stop"], m["stop"])
        for d, more, want in (({"end": first, "stop": real}, {}, real), ({"end": first}, {"end": real}, real), ({"stop": first}, {"end": real}, real),
                              ({"end": first, "stop": first}, {"end": first}, None), ({"end": real, "stop": first}, {}, real), ({"end": "9999-12-31"}, {}, None)):
            with self.subTest(d, more=more):
                e, det = med(1, "2026-01-01", "Fictorin 5 mg tablet", status="Active", **d)
                data = records_of(({**e, **more}, det))
                (m,) = medications.history(data)
                self.assertEqual(m["stop"], want)
                self.assertEqual(medications.as_on({**data, "medications": [m]}, "2026-02-01")[0]["stop"], None)

    def test_an_end_of_9999_is_no_end(self):
        """An end of 9999-12-31 (or a start of 0001-01-01), some systems' "none": the times taken are read, with no gap after it."""
        for days in (("2026-01-05", "2026-05-20"), ("2026-01-05", "2026-01-05"), ("0001-01-01", "2026-05-20")):
            with self.subTest(days):
                (m,) = medications.history(records_of(med(1, days[0], "Fictorin 5 mg tablet", instructions="Take 1 daily", status="Active", end="9999-12-31"),
                                                      med(2, days[1], "Fictorin 10 mg tablet", instructions="Take 1 daily", status="Active")))
                self.assertEqual((medications.periods(m)[0][0], len(medications.periods(m)), medications.gaps(m)), (days[0], 1, []))

    def test_started_again_over_thousands_of_listings(self):
        """A medication listed on thousands of days, started again over all of them, doesn't hold up its page."""
        import time
        day = lambda n: (date(2015, 1, 1) + timedelta(days=n)).isoformat()   # noqa: E731
        (m,) = medications.history(records_of(*[med(n, day(n), f"Fictorin {n} mg", instructions=f"take {n}", status="Stopped") for n in range(1, 3001)]))
        began = time.monotonic()
        medications.with_entries([m], [{"id": 1, "key": m["key"], "own": False, "changed": 1, "at": 1, "again": [{"from": day(0), "to": "2026-12-01"}]}])
        self.assertLess(time.monotonic() - began, 1)

    def test_directions_from_real_files_are_never_joined(self):
        """Through the importers: one C-CDA document with a morning and a bedtime entry; two documents of one clinic in one upload,
        the dose changed between them; an order and its statement in one FHIR file; and two uploads' directions after Export
        everything is loaded elsewhere. No place says one instruction made of two; where both are listed the sentence is with them."""
        from server import clock, export, importers, profiles
        from server.importers import ccda
        db = dbm.connect()
        self.addCleanup(db.close)
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        folder = tempfile.mkdtemp(dir=TMP)

        def entry(n, name, dose):
            return (f'<entry><substanceAdministration classCode="SBADM" moodCode="EVN"><id root="2.16.840.1.113883.19.5.9" extension="{n}"/><text>{dose}</text><statusCode code="active"/>'
                    f'<effectiveTime xsi:type="IVL_TS"><low value="{iso(-400).replace("-", "")}"/></effectiveTime><consumable><manufacturedProduct><manufacturedMaterial>'
                    f'<code code="1" codeSystem="2.16.840.1.113883.6.88" displayName="{name}"/></manufacturedMaterial></manufacturedProduct></consumable></substanceAdministration></entry>')

        def documents(*docs):   # each (the day it was made, its entries)
            files = {}
            for i, (made, entries) in enumerate(docs):
                files[f"DOC{i}.XML"] = path = os.path.join(folder, f"DOC{i}.XML")
                with open(path, "w", encoding="utf-8") as f:
                    f.write('<ClinicalDocument xmlns="urn:hl7-org:v3" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><templateId root="2.16.840.1.113883.10.20.22.1.2"/>'
                            f'<effectiveTime value="{iso(made).replace("-", "")}"/><custodian><assignedCustodian><representedCustodianOrganization><name>Maple Grove Clinic</name>'
                            '</representedCustodianOrganization></assignedCustodian></custodian><component><structuredBody><component><section>'
                            f'<code code="10160-0" codeSystem="2.16.840.1.113883.6.1"/><title>Medications</title>{"".join(entries)}</section></component></structuredBody></component></ClinicalDocument>')
            return files

        def profile(*parsed):
            pid = self.stored(db)
            for n, data in enumerate(parsed):
                with dbm.transaction(db):
                    records.store(db, pid, data, f"connection:{n + 30}", fmt="ccda")
            return pid

        def check(pid, want, order=True):
            got = self.said_everywhere(db, pid)
            places = [[x[1] for x in got[k]] for k in ("summary", "share", "then")] + [[x.split(" (listed")[0].split(": ", 1)[1] for x in got["card"]]]
            for x in places:
                self.assertEqual(x if order else sorted(x), want if order else sorted(want))
            say = medications.DIRECTIONS if len(want) > 1 else None
            self.assertEqual(got["notes"], {say})
            if got["page"]:
                self.assertEqual(got["page"][0][3], say)
        insulin, tablet = "insulin fictargine 100 unit/mL", "fictorin 500 mg tablet"
        with self.subTest("one document"):
            check(profile(ccda.parse(documents((-20, [entry("m1", insulin, "10 units every morning"), entry("m2", insulin, "22 units at bedtime")])))["data"]),
                  ["10 units every morning", "22 units at bedtime"])
        for ids in (("m1", "m1"), ("m1", "m2")):
            with self.subTest("two documents in one upload", ids=ids):
                out = importers.run(documents((-200, [entry(ids[0], tablet, "Take 1 tablet twice daily")]), (-20, [entry(ids[1], tablet, "Take 2 tablets twice daily")])))
                check(profile(out["data"]), ["Take 1 tablet twice daily", "Take 2 tablets twice daily"], order=False)
        with self.subTest("an order and its statement"):
            path, drug = os.path.join(folder, "b.json"), {"text": tablet}
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"resourceType": "Bundle", "type": "collection", "entry": [{"resource": r} for r in (
                    {"resourceType": "Patient", "id": "1", "name": [{"text": "Mira"}]},
                    {"resourceType": "MedicationRequest", "id": "q", "status": "active", "intent": "order", "medicationCodeableConcept": drug, "authoredOn": iso(-100),
                     "dosageInstruction": [{"text": "Take 1 tablet by mouth twice daily with meals"}]},
                    {"resourceType": "MedicationStatement", "id": "s", "status": "active", "medicationCodeableConcept": drug, "effectivePeriod": {"start": iso(-100)},
                     "basedOn": [{"reference": "MedicationRequest/q"}], "dosage": [{"text": "1 tablet, oral, 2 times daily"}]})]}, f)
            check(profile(fhir.parse({"b.json": path})["data"]), ["Take 1 tablet by mouth twice daily with meals", "1 tablet, oral, 2 times daily"], order=False)
        with self.subTest("two uploads, moved"):
            pid = profile(*(ccda.parse(documents((made, [entry(n, insulin, dose)])))["data"] for made, n, dose in ((-200, "m1", "10 units every morning"), (-20, "m2", "14 units every morning"))))
            check(pid, ["14 units every morning"])
            r, archive = self.c.get(f"/api/profiles/{pid}/export"), os.path.join(folder, "moved.zip")
            self.assertEqual(r.status_code, 200)
            with open(archive, "wb") as f:
                f.write(r.content)
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            there = profiles.create_profile(db, "Moved (fictional)", owner_id=uid)
            self.addCleanup(profiles.delete_profile, db, there)
            export.import_archive(db, there, archive)
            check(there, ["10 units every morning", "14 units every morning"], order=False)

    def test_two_sets_of_directions_changed_stopped_and_reminded(self):
        """Two sets of directions through the app: Edit starts from the leading one's, the person's own stand for both, a name, a
        strength or a prescriber typed in leaves both listed, Stopped taking stops both, Started again has the leading one's; the
        calendar's entry lists both, its reminder and Supply's count go by the schedule set, once; a card saved with one of
        them has it from the records still."""
        from server import clock, emergency, med_reminders, supply
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        am, pm = "2 tablets every morning", "1 tablet at bedtime"
        rows = [med("a", iso(-90), "Fictorin 5 mg tablet", instructions=am, status="Active", src="Fictional clinic"),
                med("b", iso(-90), "Fictorin 5 mg tablet", instructions=pm, status="Active", src="Fictional clinic")]
        pid = self.scheduled_med(db, *rows)
        p = f"/api/profiles/{pid}/medications"
        now = lambda: self.c.get(f"/api/profiles/{pid}/data").json()["medications"][0]   # noqa: E731
        self.assertEqual((self.doses_today(db, pid), len(med_reminders.feed_events(db, pid, True, clock.today())[0])), ((1, 1, True), 1))
        self.assertEqual({e["dose"] for e in med_reminders.feed_events(db, pid, True, clock.today())[0]}, {f"{am}; also listed: {pm}"})
        self.assertEqual({e["dose"] for e in med_reminders.feed_events(db, pid, False, clock.today())[0]}, {""})
        self.assertEqual(supply.use_on(med_reminders.listing(db, pid), clock.today(), now(), "tablet"), 1)
        found = [x for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"]
        line = f"Fictorin 5 mg tablet: {pm}"
        for frm in (found[1]["key"], ""):   # (added from the records, or typed in the same words)
            card = {"detailsFrom": {}, "details": {}, "saved": iso(-1), "seen": [], "sections": {"medications": {"lines": [{"text": line, "from": frm}]}}}
            offered, gone = emergency.offered(card, found)
            self.assertEqual(([x["text"].split(" (listed")[0] for x in offered], gone), ([f"Fictorin 5 mg tablet: {am}"], []))

        def edit(**k):
            was = (now().get("change") or {}).get("rev", "")
            r = self.c.put(p + "/listed", headers=H, json={"key": "fictorin", "start": iso(-90), "dose": pm, "status": "Active", "was": was, **k})
            self.assertEqual(r.status_code, 200, r.text)
        for typed, title in (({"prescriber": "Dr. Fiction"}, "Fictorin 5 mg tablet"), ({"name": "My pill"}, "My pill"), ({"name": "My pill", "strength": "7 mg"}, "My pill 7 mg")):
            edit(**typed)
            got = self.said_everywhere(db, pid)
            self.assertEqual((got["summary"], got["notes"], "dose" in now()["change"]), ([(title, am), (title, pm)], {medications.DIRECTIONS}, False))
        edit(dose="As I take it")
        got = self.said_everywhere(db, pid)
        self.assertEqual((got["summary"], [x[1] for x in got["share"]], got["notes"]), ([("Fictorin 5 mg tablet", "As I take it")], ["As I take it"], {None}))
        self.assertEqual({e["dose"] for e in med_reminders.feed_events(db, pid, True, clock.today())[0]}, {"As I take it"})
        if got["page"]:
            self.assertEqual(got["page"], [[True, "As I take it", pm, None]])
        pid = self.stored(db, rows)
        p = f"/api/profiles/{pid}/medications"
        self.assertEqual(self.c.post(p + "/stopped", headers=H, json={"key": "fictorin", "day": iso(-10)}).status_code, 200)
        got = self.said_everywhere(db, pid)
        self.assertEqual((got["summary"], [x[1] for x in got["share"]]), ([], [pm]))
        self.assertEqual(self.c.post(p + "/again", headers=H, json={"key": "fictorin", "day": iso(-3)}).status_code, 200)
        got = self.said_everywhere(db, pid)
        self.assertEqual(([x[1] for x in got["summary"]], got["notes"]), ([pm], {None}))

    def test_a_schedule_turned_on_stays_on_past_an_end_ahead(self):
        """5 mg active, 10 mg listed as stopped already, its end still to come: a schedule turned on (or set, or changed) today
        gives its dose before that end, on it and after it, with nothing pressed, as the drawer says. One not turned on
        stays off, and a later record that stops a strength, on that very end too, ends it again."""
        from server import clock, export, med_log, med_reminders, supply
        first = clock.today()
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        end, node = 20, shutil.which("node") or os.environ.get("CI")
        rows = [med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1 daily", status="Active"),
                med("b", iso(-30), "Fictorin 10 mg tablet", instructions="2 daily", status="Stopped", end=iso(end))]
        def walk(does, later=None, stale=False):   # the days after today it gives a dose on, in every place
            pid, was = self.scheduled_med(db, *rows), clock.OFFSET
            (rid,) = [x["id"] for x in med_reminders.listing(db, pid)]
            if does:
                self.press(db, pid, rid, does)
            got = []
            try:
                for n in (1, 5, end - 1, end, end + 1, end + 2, end + 20):
                    clock.OFFSET = was + n * 86400
                    if not stale:
                        records._cache.clear()
                    if later is not None and n >= later:
                        with dbm.transaction(db):
                            records.store(db, pid, records_of(med("c", iso(later), "Fictorin 10 mg tablet", instructions="2 daily", status="Stopped")), "connection:9", fmt="fhir")
                    today, lines = clock.today(), med_reminders.listing(db, pid)
                    m = med_reminders.current(db, pid)["fictorin"]
                    gives = [bool(med_log.scheduled(lines, today + timedelta(days=d), m["stop"], medications.gaps(m), m["start"], m.get("ended"), m.get("ended_by"))) for d in (0, 1)]
                    self.assertEqual((self.doses_today(db, pid), gives), ((1, 1, True), [True, n != later]) if gives[0] else ((0, 0, False), [False, False]))
                    self.assertEqual(bool(supply.use_on(lines, today, m, "tablet")), gives[0])
                    for x in lines:
                        self.assertEqual([export._reminder(x).get(k) for k in med_reminders.KNOWN], [x.get(k) for k in med_reminders.KNOWN])
                    if node:
                        from pagejs import page_js
                        js = page_js(f"Date.now = () => Date.parse('{today.isoformat()}T12:00:00Z'), DATA.medications = {json.dumps(self.c.get(f'/api/profiles/{pid}/data').json()['medications'])}, "
                                     f"DATA.reminders = {json.dumps(lines)}, medsLoad(), [mrDoses(MEDS[0], zToday()).length > 0, mrDoses(MEDS[0], {json.dumps(iso(-10))}).length > 0, "
                                     "mrAll(MEDS[0]).map(r => mrState(r, MEDS[0]).cls).filter(c => c !== 'ended').length > 0]",
                                     ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
                        self.assertEqual([js[0], js[2]], [gives[0]] * 2)
                        if does in ("on", "new"):
                            self.assertFalse(js[1], "none for the days before it was turned on")
                    if gives[0]:
                        got.append(n)
            finally:
                clock.OFFSET = was
                records._cache.clear()
            return got
        every = [1, 5, end - 1, end, end + 1, end + 2, end + 20]
        for does in ("on", "changed", "new"):
            for stale in (False, True):   # (stale: the records as put together today, kept until they change)
                with self.subTest(does=does, stale=stale):
                    self.assertEqual(walk(does, stale=stale), every)
        self.assertEqual(walk(None), [])
        for later in (5, end, end + 2):   # a later record: that day's dose the last again
            with self.subTest(later=later):
                self.assertEqual(walk("on", later), [n for n in every if n <= later])

    def test_a_supply_reminder_waits_after_a_strength_stopped(self):
        """5 mg active, 10 mg stopped since its last fill: Supply's Remind me gives no notification or calendar entry for that
        fill's count, as the schedule gives no dose, until a later fill or count, or the schedule is turned on."""
        from server import clock, med_reminders, med_supply, supply
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        robin = {"id": db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0], "username": "robin"}

        def waits(filled, *then, stopped=-20):   # a 90-day fill this many days ago -> (whether it's running low, waits, is reminded of)
            pid = self.scheduled_med(db, med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1 daily", status="Active"),
                                     med("b", iso(-200), "Fictorin 10 mg tablet", instructions="2 daily", status="Active"))
            data = {"events": [fill("f", iso(filled), "FICTORIN 10MG TAB")], "details": {"f": {"type": "claim", "kind": "Pharmacy", "daysSupply": -filled + 5}}}
            e, d = med("c", iso(stopped), "Fictorin 10 mg tablet", instructions="2 daily", status="Stopped")
            with dbm.transaction(db):
                records.store(db, pid, {"events": [*data["events"], e], "details": {**data["details"], "c": d}}, "connection:9", fmt="fhir")
                med_supply.put(db, pid, robin, med_supply.with_settings(None, "fictorin", "Fictorin", {"remind": True}))
            for f in then:
                f(pid)
            (e,) = supply.estimate(db, pid, clock.today()).values()
            due = [x["key"] for x in supply.remind_due(db, pid, clock.today())]
            self.assertEqual(bool(due), bool(supply.feed_events(db, pid, True, clock.today())))
            return e["low"], bool(e.get("waits")), due

        def on(pid):
            (line,) = med_reminders.listing(db, pid)
            r = self.c.patch(f"/api/profiles/{pid}/medications/reminders/{line['id']}", headers=H, json={"on": True, "paused": False})
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(waits(-85), (True, True, []))
        self.assertEqual(waits(-20), (True, True, []), "filled the day it stopped")
        self.assertEqual(waits(-19), (True, False, ["fictorin"]), "filled since")
        self.assertEqual(waits(-85, on), (True, False, ["fictorin"]))

    def test_a_supply_reminder_of_a_strength_still_current_goes_on(self):
        """A fill, or a count noted after one, of a strength the records still list as current is reminded of though another
        strength stopped since, with a schedule or none, whatever the day; one of the strength stopped waits, and one whose strength can't be told."""
        from server import clock, med_reminders, med_supply, supply
        first = clock.today()
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(records._cache.clear)
        self.addCleanup(setattr, clock, "OFFSET", clock.OFFSET)
        robin, was = {"id": db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0], "username": "robin"}, clock.OFFSET
        one = lambda i, n, mg, status, **more: med(i, iso(n), f"Fictorin {mg} mg tablet", instructions=f"{mg} daily", status=status, **more)   # noqa: E731
        rows = [one("a", -300, 5, "Active"), one("b", -200, 10, "Active"), one("c", -20, 10, "Stopped")]

        def waits(*fills, rows=rows, sched=True, on=0):   # -> (waits, reminded of); on: that many days from now
            pid = self.scheduled_med(db, *rows)
            if not sched:
                (x,) = med_reminders.listing(db, pid)
                self.assertEqual(self.c.delete(f"/api/profiles/{pid}/medications/reminders/{x['id']}", headers=H).status_code, 200)
            put = med_supply.with_settings(None, "fictorin", "Fictorin", {"remind": True})
            with dbm.transaction(db):
                records.store(db, pid, {"events": [fill(f"f{i}", iso(n), title) for i, (n, title) in enumerate(fills)],
                                        "details": {f"f{i}": {"type": "claim", "kind": "Pharmacy", "daysSupply": on - n + 5 if i == len(fills) - 1 else 30} for i, (n, _) in enumerate(fills)}}, "connection:9", fmt="fhir")
                med_supply.put(db, pid, robin, put)
            clock.OFFSET = was + on * 86400
            records._cache.clear()
            try:
                e, today = supply.estimate(db, pid, clock.today())["fictorin"], clock.today()
                due = bool(supply.remind_due(db, pid, today))
                self.assertEqual(due, bool(supply.feed_events(db, pid, True, today)))
                return bool(e.get("waits")), due
            finally:
                clock.OFFSET = was
                records._cache.clear()
        goes, held = (False, True), (True, False)
        five, ten = (-85, "FICTORIN 5MG TAB"), (-85, "FICTORIN 10MG TAB")
        for sched in (True, False):
            with self.subTest(sched=sched):
                self.assertEqual(waits(five, sched=sched), goes)
                self.assertEqual(waits(ten, sched=sched), held)
                self.assertEqual(waits((-85, "FICTORIN TAB"), sched=sched), held, "its strength isn't said")
                self.assertEqual(waits((-85, "FICTORIN 2MG TAB"), sched=sched), held, "neither's")
                self.assertEqual(waits((-95, "FICTORIN 10MG TAB"), (-40, "FICTORIN 5MG TAB"), sched=sched), goes, "the latest fill")
                self.assertEqual(waits((-95, "FICTORIN 5MG TAB"), (-40, "FICTORIN 10MG TAB"), sched=sched), held)
        two = [one("z", -310, 1, "Active"), *rows]
        for mg, want in ((1, goes), (5, goes), (10, held)):
            self.assertEqual(waits((-85, f"FICTORIN {mg}MG TAB"), rows=two), want, "two current, a third stopped")
        self.assertEqual(waits(five, rows=[one("y", -400, 5, "Stopped"), *rows]), goes, "stopped once, current again")
        self.assertEqual(waits((-85, "FICTORIN 5 TAB")), goes, "its number alone")
        # an end still to come, passed since: with nothing pressed, the strength taken still is reminded of, before and after
        ahead = [rows[0], one("b", -30, 10, "Stopped", end=iso(20))]
        for on in (0, 19, 20, 21, 40):
            with self.subTest(on=on):
                self.assertEqual([waits(five, rows=ahead, sched=s, on=on) for s in (True, False)], [goes, goes])
                self.assertEqual(waits(ten, rows=ahead, on=on), held)
        # a count goes by the latest fill before it
        m = lambda *f: medications.history(records_of(*rows, rx=[fill(f"f{i}", iso(n), t) for i, (n, t) in enumerate(f)]))[0]   # noqa: E731
        line = {"med": "fictorin", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": list(med_reminders.DAYS), "from": iso(-20), "until": None,
                "resumed": [], "asneeded": False}
        for f, want in (((five,), False), ((ten,), True), ((five, (-60, "FICTORIN 10MG TAB")), True), ((ten, (-60, "FICTORIN 5MG TAB")), False), ((), True)):
            with self.subTest(fills=f):
                e = supply.count(m(*f), [line], [], first, {"remind": True, "counts": [{"day": iso(-25), "amount": 20, "unit": "tablet"}]})
                self.assertEqual((e["basis"], bool(e.get("waits"))), ("count", want))

    def test_a_supply_reminder_of_a_strength_stopped_by_its_own_record(self):
        """A fill's strength stopped since by its own record, dated before the fill: its count waits. With no end there, or
        one to come, nobody can tell it stopped after the fill, which is said; not once the schedule is set since."""
        from server import clock, med_reminders, supply
        first = clock.today()
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        one = lambda t, mg, status, end=None, w="tablet": med(f"r{t}-{mg}{w}", iso(t), f"Fictorin {mg} mg {w}", instructions=f"{mg} daily", status=status, **({} if end is None else {"end": iso(end)}))   # noqa: E731
        five, held, unsure, goes = one(-300, 5, "Active"), (True, False), (True, True), (False, False)
        line = {"med": "fictorin", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": list(med_reminders.DAYS), "from": iso(-90), "until": None, "asneeded": False}
        for name, rows, title, want in (
                ("no end", [five, one(-60, 10, "Stopped")], "10MG", unsure),
                ("from two sources", [five, one(-60, 10, "Stopped"), one(-60, 10, "Stopped", w="tab")], "10MG", unsure),
                ("an end since the fill", [five, one(-60, 10, "Stopped", -10)], "10MG", held),
                ("an end before it", [five, one(-60, 10, "Stopped", -30)], "10MG", goes),
                ("an end to come", [five, one(-60, 10, "Stopped", 10)], "10MG", unsure),
                ("stopped by a record of its own", [five, one(-60, 10, "Active"), one(-30, 10, "Stopped")], "10MG", goes),
                ("the strength taken still", [five, one(-60, 10, "Stopped")], "5MG", goes),
                ("no strength said", [five, one(-60, 10, "Stopped")], "TAB", goes),
                ("beside another stopped before", [five, one(-60, 20, "Stopped", -10), one(-30, 10, "Stopped")], "20MG", held),
                ("the same, with no end", [five, one(-60, 20, "Stopped"), one(-30, 10, "Stopped")], "20MG", unsure)):
            (m,) = medications.history(records_of(*rows, rx=[fill("f", iso(-20), "FICTORIN " + title, sub="25-day supply")]))
            for how, line_, then in (("set before", line, want), ("set since", med_reminders.turned_on(line, m, iso(0)), goes), ("none", None, want)):
                with self.subTest(name, how=how):
                    e = supply.count(m, [line_] if line_ else [], [], first, {"remind": True})
                    self.assertEqual((e["end"], (bool(e.get("waits")), bool(e.get("unsure")))), (iso(5), then))
                    self.assertEqual(supply.remind_day(e, first), None if then[0] else first)

    def test_a_schedule_after_stopped_taking_and_started_again(self):
        """Turned on after one strength stopped, then Stopped taking, Started again, paused and resumed: a later record's stop ends it;
        one known when it was resumed doesn't."""
        from server import clock, med_reminders
        first, was = clock.today(), clock.OFFSET
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(records._cache.clear)
        self.addCleanup(setattr, clock, "OFFSET", was)
        robin = {"id": db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0], "username": "robin"}
        rec = lambda t, mg, status: med(f"r{t}-{mg}", iso(t), f"Fictorin {mg} mg tablet", instructions=f"{mg} mg daily", status=status)   # noqa: E731
        pid = self.scheduled_med(db, rec(-300, 5, "Active"), rec(-30, 10, "Stopped"))
        (rid,) = [x["id"] for x in med_reminders.listing(db, pid)]

        def store(*rows):
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")

        def by_hand(what, n):
            with dbm.transaction(db):
                what(db, pid, robin, "fictorin", iso(n))
                records._bump(db, pid)

        def switch(**how):
            self.assertEqual(self.c.patch(f"/api/profiles/{pid}/medications/reminders/{rid}", headers=H, json=how).status_code, 200)
        does = {0: lambda: self.press(db, pid, rid, "on"), 5: lambda: by_hand(medications.mark_stopped, 5), 10: lambda: by_hand(medications.started_again, 10),
                15: lambda: store(rec(14, 20, "Stopped")), 20: lambda: switch(on=True, paused=False), 25: lambda: switch(paused=True),
                26: lambda: store(rec(26, 40, "Stopped")), 30: lambda: switch(paused=False), 35: lambda: store(rec(35, 10, "Stopped"))}
        got = []
        for n in range(40):
            clock.OFFSET = was + n * 86400
            records._cache.clear()
            does.get(n, lambda: None)()
            got += [n] * bool(self.doses_today(db, pid)[1])
        self.assertEqual(got, [*range(0, 5), *range(10, 15), *range(20, 25), *range(30, 36)])

    def test_one_the_records_stopped_has_no_doses_until_their_end(self):
        """A medicine its records have as stopped, on hold or completed, their end for it still to come: it stopped by the
        latest record, so its schedule, reminders and calendar give nothing after that. A stop day the person gave stands."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        old = med("a", iso(-90), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")
        for status in ("Completed", "Stopped", "On hold"):
            for rows, end, day in (((), 20, -10), ((old,), 20, -10), ((), -5, -5)):
                with self.subTest(status=status, rows=len(rows), end=end):
                    pid = self.scheduled_med(db, *rows, med("b", iso(-10), "Fictorin 5 mg tablet", instructions="1 daily", status=status, end=iso(end)))
                    (m,) = self.c.get(f"/api/profiles/{pid}/data").json()["medications"]
                    self.assertEqual((medications.current(m, iso(0)), m["stop"], self.doses_today(db, pid)), (False, iso(day), (0, 0, False)))
            (m,) = medications.history(records_of(old, med("b", iso(10), "Fictorin 5 mg tablet", instructions="1 daily", status=status, end=iso(20))))
            self.assertEqual(m["stop"], iso(20), "a record dated ahead: its own end")
            (m,) = medications.history(records_of(old))
            medications.apply(m, {"id": 1, "key": "fictorin", "own": False, "status": status, "stop": iso(9)})
            self.assertEqual(m["stop"], iso(9))

    def test_one_source_ended_it_after_anothers_list_last_had_it(self):
        """One source says it ended, on or after the day another's list last had the same strength, in other words: it
        stopped then, with nothing to remind of. Last listed after that end, or another strength, it stays no longer listed."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        for status, end, last, title, stop in (
                ("Completed", -5, -20, "FICTORIN 5MG TAB", -5), ("Stopped", -20, -20, "FICTORIN 5MG TAB", -20), ("Active", -5, -20, "FICTORIN 5MG TAB", -5),
                ("Completed", -20, -5, "FICTORIN 5MG TAB", None), ("Completed", -5, -20, "FICTORIN 2MG TAB", None)):
            with self.subTest(status=status, end=end, last=last, title=title):
                for a, b in ((-90, -80), (-80, -90))[:2 if stop else 1]:   # (a record of it after the list's says more than the list)
                    pid = self.scheduled_med(
                        db, med("a", iso(a), "Fictorin 5 mg tablet", instructions="1 daily", status=status, end=iso(end), src="Clinic A"),
                        med("b", iso(b), title, instructions="one a day", status="Last on a visit's list " + iso(last), src="Hospital B"))
                    (m,) = self.c.get(f"/api/profiles/{pid}/data").json()["medications"]
                    n = stop is None
                    self.assertEqual((m["stop"], self.doses_today(db, pid)), (stop and iso(stop), (n, n, n)))

    def test_a_record_that_only_says_stopped_doesnt_move_the_persons_stop(self):
        """Stopped taking was pressed for three days ago, then a record of today says it's on hold, or stopped: the stop stays
        the day the person gave, with no dose today. A record that it's taken again, or was for a time since, moves it."""
        from server import clock
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        self.addCleanup(db.close)
        old = med("a", iso(-90), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")
        for status, day, end, title, stop, doses in (
                ("On hold", 0, None, "Fictorin 5 mg tablet", -3, (0, 0, False)), ("Stopped", 0, None, "Fictorin 2 mg tablet", -3, (0, 0, False)),
                ("Completed", 0, 20, "Fictorin 5 mg tablet", -3, (0, 0, False)), ("On hold", -1, None, "Fictorin 5 mg tablet", -3, (0, 0, False)),
                ("Completed", -2, -1, "Fictorin 5 mg tablet", -1, (0, 0, False)), ("Active", 0, None, "Fictorin 5 mg tablet", None, (1, 1, True))):
            with self.subTest(status=status, day=day, end=end):
                pid = self.scheduled_med(db, old)
                self.assertEqual(self.c.post(f"/api/profiles/{pid}/medications/stopped", headers=H, json={"key": "fictorin", "day": iso(-3)}).status_code, 200)
                with dbm.transaction(db):
                    records.store(db, pid, records_of(med("b", iso(day), title, instructions="2 daily", status=status, **({"end": iso(end)} if end else {}))), "connection:9", fmt="fhir")
                (m,) = self.c.get(f"/api/profiles/{pid}/data").json()["medications"]
                self.assertEqual((m["stop"], self.doses_today(db, pid)), (None if stop is None else iso(stop), doses))

    def test_a_planned_stop_makes_none_on_hold_current(self):
        """Started again, then a later record of another strength on hold (or completed, or stopped): a stop planned leaves
        what's taken as it is until then, the one on hold in none of the places."""
        import datetime as dt
        from server import clock, profiles, summary
        iso = lambda n: (clock.today() + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        for status in ("On hold", "Completed", "Stopped"):
            pid = profiles.create_profile(db, "Held beside (fictional)", owner_id=uid)
            p = f"/api/profiles/{pid}"
            with dbm.transaction(db):
                records.store(db, pid, records_of(med("a", iso(-100), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")), "connection:9", fmt="fhir")
            for what, n in (("stopped", -10), ("again", -5)):
                self.assertEqual(self.c.post(p + f"/medications/{what}", headers=H, json={"key": "fictorin", "day": iso(n)}).status_code, 200)
            with dbm.transaction(db):
                records.store(db, pid, records_of(med("b", iso(-1), "Fictorin 10 mg tablet", instructions="2 daily", status=status)), "connection:9", fmt="fhir")
            current = lambda n=0: [(x["name"], x["instructions"]) for x in summary._medications(self.c.get(p + "/data").json(), iso(n))]   # noqa: E731
            self.assertEqual(current(), [("Fictorin 5 mg tablet", "1 daily")])
            self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "fictorin", "day": iso(3)}).status_code, 200)
            (m,) = self.c.get(p + "/data").json()["medications"]
            self.assertEqual((current(), current(3), m["name"], m["stop"]), ([("Fictorin 5 mg tablet", "1 daily")], [], "Fictorin 5 mg tablet", iso(3)), status)
            self.assertEqual([s["title"] for s in m["spans"] if medications.runs(s, iso(0))], ["Fictorin 5 mg tablet"])
            profiles.delete_profile(db, pid)
        db.close()

    def test_strengths_listed_together_say_when_and_that_it_isnt_known(self):
        """Where the records list more than one strength as current, each has the day its record is from, the newest first,
        and a sentence says the records don't say whether one replaced another: on the summary (its PDF too), the emergency
        card's suggestions, a share link (each with its own From) and Medications. The medication is counted once."""
        import io
        from pypdf import PdfReader
        from server import crypto, emergency, profiles, share_links
        say = "The records list more than one strength and don't say whether one replaced another."
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Three strengths (fictional)", owner_id=uid)
        p = f"/api/profiles/{pid}"
        one = lambda i, t, mg, **k: med(i, t + "T08:00:00", f"Fictorin {mg} mg tablet", instructions="1 daily", status="Active", src="Fictional clinic", **k)   # noqa: E731
        other = med("z", "2025-05-05T08:00:00", "Placebex 5 mg tablet", instructions="1 daily", status="Active", src="Fictional clinic")
        body = {"appointment": None, "since": None, "sections": ["medications"], "labs": []}

        def places():
            s = self.c.post(p + "/summary/preview", json=body, headers=H).json()
            pdf = " ".join(" ".join(x.extract_text() for x in PdfReader(io.BytesIO(self.c.post(p + "/summary/pdf", json=body, headers=H).content)).pages).split())
            card = [x for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"]
            link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": None})), "profile_id": pid,
                    "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
            return s, pdf, card, share_links._build(db, link, "2026-11-29", None)["medications"]
        with dbm.transaction(db):
            records.store(db, pid, records_of(one("a", "2022-01-10", 5), one("a2", "2022-06-10", 5), other), "connection:9", fmt="fhir")
        s, pdf, card, share = places()
        plain = card[0]["key"]
        self.assertEqual(([(m["name"], m.get("listed")) for m in s["medications"]], "medications_note" in s), ([("Fictorin 5 mg tablet", None), ("Placebex 5 mg tablet", None)], False))
        self.assertTrue(say not in pdf and "listed" not in str(card) + str(share))
        with dbm.transaction(db):
            records.store(db, pid, records_of(one("b", "2024-03-03", 2), one("c", "2025-11-04", 1)), "connection:9", fmt="fhir")
        s, pdf, card, share = places()
        days = [("Fictorin 1 mg tablet", "2025-11-04"), ("Fictorin 2 mg tablet", "2024-03-03"), ("Fictorin 5 mg tablet", "2022-06-10"), ("Placebex 5 mg tablet", None)]
        self.assertEqual([(m["name"], m.get("listed")) for m in s["medications"]], days)
        self.assertEqual((s["medications_note"], [m["since"] for m in s["medications"]][:3]), (say, ["2025-11-04", "2024-03-03", "2022-01-10"]))
        self.assertIn("Current medications (2)", pdf)
        self.assertIn(say, pdf)
        self.assertIn("listed Mar 3, 2024", pdf)
        self.assertEqual([x["text"] for x in card], ["Fictorin 1 mg tablet: 1 daily (listed Nov 4, 2025)", "Fictorin 2 mg tablet: 1 daily (listed Mar 3, 2024)",
                                                     "Fictorin 5 mg tablet: 1 daily (listed Jun 10, 2022)", "Placebex 5 mg tablet: 1 daily"])
        self.assertEqual([x.get("note") for x in card], [say] * 3 + [None])
        # one put on the card before it had a day is still the one on it
        self.assertEqual(card[2]["key"], plain)
        saved = {"detailsFrom": {}, "details": {}, "saved": "2026-11-01", "seen": [], "sections": {"medications": {"lines": [{"text": "Fictorin 5 mg tablet: 1 daily", "from": ""}]}}}
        self.assertEqual([x["text"].split(" mg")[0] for x in emergency.offered(saved, card)[0]], ["Fictorin 1", "Fictorin 2", "Placebex 5"])
        self.assertEqual([(m["name"], m["since"], m.get("listed"), m.get("note")) for m in share],
                         [(n, d if n != "Fictorin 5 mg tablet" else "2022-01-10", d, say) for n, d in days[:3]] + [("Placebex 5 mg tablet", "2025-05-05", None, None)])
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            js = page_js(f"DATA.medications = {json.dumps(self.c.get(p + '/data').json()['medications'])}, medsLoad(), [MED_SEVERAL, sumMeds({json.dumps(s)}), MEDS.map(medListed)]",
                         ["dates.js", "meds.js", "medications.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});"
                         + next(x for x in open(os.path.join(ROOT, "www", "js", "summary.js"), encoding="utf-8").read().splitlines() if x.startswith("const sumMeds")).replace("const ", "var "))
            self.assertEqual(js[:2], [say, 2])
            self.assertEqual(sorted(js[2]), ["1 daily", "Fictorin 1 mg tablet · 1 daily (listed Nov 4, 2025); also listed: Fictorin 2 mg tablet · 1 daily (listed Mar 3, 2024); Fictorin 5 mg tablet · 1 daily (listed Jun 10, 2022)"])
        profiles.delete_profile(db, pid)
        db.close()

    def test_a_strength_listed_before_one_that_stopped_says_when(self):
        """5 mg listed as active, a later 10 mg stopped: where the 5 mg is current it says the day it was listed, and that the
        records don't say whether one replaced the other: summary, PDF, card, share link and Medications. Not where the one
        stopped is the same strength, or came first."""
        from server import crypto, emergency, profiles, share_links
        db = dbm.connect()
        self.addCleanup(db.close)
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        one = lambda i, t, mg, status: med(i, t, f"Fictorin {mg} mg tablet", instructions=f"{mg} mg daily", status=status)   # noqa: E731
        body = {"appointment": None, "since": None, "sections": ["medications"], "labs": []}

        def said(*rows):   # -> (listed day, sentence) in the summary, on the card, on a share link; the page's words and sentence
            from pagejs import page_js
            pid = profiles.create_profile(db, "Listed before (fictional)", owner_id=uid)
            self.addCleanup(profiles.delete_profile, db, pid)
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            p = f"/api/profiles/{pid}"
            s = self.c.post(p + "/summary/preview", json=body, headers=H).json()
            (row,), (card,) = s["medications"], [x for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications"]
            link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": None})), "profile_id": pid,
                    "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
            (share,) = share_links._build(db, link, "2026-11-29", None)["medications"]
            self.assertNotIn("note", row, "said once, under the table")
            js = page_js(f"DATA.medications = {json.dumps(self.c.get(p + '/data').json()['medications'])}, medsLoad(), [medListed(MEDS[0]), medLater(MEDS[0]) && MED_LATER]",
                         ["dates.js", "meds.js", "medications.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => ({addEventListener() {}, closest() {}, before() {}, after() {}});")
            return (row.get("listed"), s.get("medications_note")), (card["text"], card.get("note")), (share.get("listed"), share.get("note")), js
        if not (shutil.which("node") or os.environ.get("CI")):
            self.skipTest("node isn't here")   # weakened: the page's own function can't run without node; CI has it
        why = medications.LATER
        self.assertEqual(said(one("a", "2025-01-10", 5, "Active"), one("b", "2025-06-10", 10, "Active"), one("c", "2025-09-10", 10, "Stopped")),
                         (("2025-01-10", why), ("Fictorin 5 mg tablet: 5 mg daily (listed Jan 10, 2025)", why), ("2025-01-10", why), ["5 mg daily (listed Jan 10, 2025)", why]))
        plain = (None, None), ("Fictorin 5 mg tablet: 5 mg daily", None), (None, None), ["5 mg daily", False]
        self.assertEqual(said(one("a", "2025-01-10", 10, "Stopped"), one("b", "2025-06-10", 5, "Active")), plain)
        self.assertEqual(said(one("a", "2025-01-10", 5, "Active")), plain)

    def test_a_strength_still_to_begin_isnt_said_to_be_over(self):
        """5 mg listed as active, a 10 mg course dated ahead with its end: that one is "no longer taken" from its end on, not
        before it began: summary, card, share link (with a last day, or none) and Medications. One that stopped already, its end
        still to come, is from the day of the record that says so."""
        from server import clock, crypto, emergency, profiles, share_links
        db = dbm.connect()
        self.addCleanup(db.close)
        self.addCleanup(records._cache.clear)
        first, was = clock.today(), clock.OFFSET
        self.addCleanup(setattr, clock, "OFFSET", was)
        iso = lambda n: (first + timedelta(days=n)).isoformat()   # noqa: E731
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        body = {"appointment": None, "since": None, "sections": ["medications"], "labs": []}

        def said(on, *rows):   # -> whether each place says it, on days from now
            pid = profiles.create_profile(db, "Begins ahead (fictional)", owner_id=uid)
            self.addCleanup(profiles.delete_profile, db, pid)
            with dbm.transaction(db):
                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
            clock.OFFSET, today = was + on * 86400, iso(on)
            records._cache.clear()
            try:
                s = self.c.post(f"/api/profiles/{pid}/summary/preview", json=body, headers=H).json()
                got = [s.get("medications_note"), *(x.get("note") for x in emergency.suggestions(db, pid, uid) if x["section"] == "medications")]
                for to in (None, today, iso(on + 60)):
                    link = {"scope": crypto.enc(json.dumps({"sections": ["medications"], "labs": [], "from": None, "to": to})), "profile_id": pid,
                            "profile_name": "x", "created_by": uid, "label": None, "expires": "", "created": ""}
                    got += [x.get("note") for x in share_links._build(db, link, today, None)["medications"]]
                if shutil.which("node") or os.environ.get("CI"):
                    from pagejs import page_js
                    got.append(page_js(f"Date.now = () => Date.parse('{today}T12:00:00Z'), DATA.medications = {json.dumps(self.c.get(f'/api/profiles/{pid}/data').json()['medications'])}, "
                                       "medsLoad(), medLater(MEDS[0]) ? MED_LATER : null", ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;"))
            finally:
                clock.OFFSET = was
                records._cache.clear()
            return set(got)
        five = med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1", status="Active")
        course = med("b", iso(5), "Fictorin 10 mg tablet", instructions="2", status="Active", end=iso(20))
        stopped = med("b", iso(-30), "Fictorin 10 mg tablet", instructions="2", status="Stopped", end=iso(20))
        for n in (0, 4, 5, 6, 19):
            self.assertNotIn(medications.LATER, said(n, five, course), n)
        self.assertEqual([said(n, five, course) for n in (20, 21, 40)], [{medications.LATER}] * 3)
        off = med("b", iso(5), "Fictorin 10 mg tablet", instructions="2", status="Stopped", end=iso(20))   # (stopped by a record dated ahead)
        self.assertEqual([said(n, five, off) for n in (0, 4, 5, 21)], [{None}] * 2 + [{medications.LATER}] * 2)
        self.assertEqual([said(n, five, stopped) for n in (0, 19, 20, 21, 40)], [{medications.LATER}] * 5)

    def test_the_calendar_says_the_strength_thats_taken(self):
        """A Full calendar feed's event has the instructions of the strength it's named for, not those of a later one stopped."""
        from server import clock, med_reminders, profiles
        db = dbm.connect()
        pid = profiles.create_profile(db, "A feed (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        with dbm.transaction(db):
            records.store(db, pid, records_of(
                med("a", "2026-02-01T08:00:00", "Fictorin 5 mg tablet", instructions="1 tablet daily", status="Active"),
                med("b", "2026-03-01T08:00:00", "Fictorin 1 mg tablet", instructions="1 with the 5 mg for 2 weeks", status="Stopped")), "connection:9", fmt="fhir")
        today = clock.today()
        r = self.c.post(f"/api/profiles/{pid}/medications/reminders", headers=H, json={"med": "fictorin", "times": ["21:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"], "start": today.isoformat()})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual([(e["summary"], e["dose"]) for e in med_reminders.feed_events(db, pid, True, today)[0]], [("Fictorin 5 mg tablet", "1 tablet daily")])
        profiles.delete_profile(db, pid)
        db.close()

    def test_a_schedule_that_ended_stays_ended_until_turned_on(self):
        """A schedule set before the records stopped a later strength ended then: with the earlier strength listed as active
        still, it doesn't start again by itself, on Today, in Household, the counts, the supply or the calendar feed. Someone turns it on: it gives doses from that day, none for the days between. A new one runs."""
        import datetime as dt
        from server import clock, export, household, med_log, med_reminders, profiles, supply
        today, every = clock.today(), ["mo", "tu", "we", "th", "fr", "sa", "su"]
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "An old schedule (fictional)", owner_id=uid)
        p = f"/api/profiles/{pid}"
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", iso(-60), "Fictorin 20 mg tablet", instructions="2 daily", status="Active")), "connection:9", fmt="fhir")
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": "fictorin", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": every, "start": iso(-60)})
        self.assertEqual(r.status_code, 201, r.text)
        rid = r.json()["id"]
        need = self.c.post(p + "/medications/reminders", headers=H, json={"med": "fictorin", "asneeded": True, "days": every, "start": iso(-60)}).json()["id"]
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("b", iso(-50), "Fictorin 5 mg tablet", instructions="1 daily for 5 days", status="Completed")), "connection:9", fmt="fhir")

        def runs():   # the days each place gives its 8:00 dose of: 11 days ago to tomorrow's, -50 the last before
            m, lines = med_reminders.current(db, pid)["fictorin"], [x for x in med_reminders.listing(db, pid) if not x["asneeded"]]
            self.assertTrue(m["current"])
            days = [n for n in (-51, -50, -49, -2, -1, 0, 1)]
            got = [n for n in days if med_log.scheduled(lines, today + dt.timedelta(days=n), m["stop"], medications.gaps(m), m["start"], m.get("ended"))]
            self.assertEqual([n for n in days if supply.use_on(lines, today + dt.timedelta(days=n), m, "tablet")], got)
            self.assertEqual([n for n in days if household.today_doses(household._meds(db, pid, None), lines, [], today + dt.timedelta(days=n))[0]], got)
            n = med_log.schedule_counts(lines, [], [today + dt.timedelta(days=n) for n in days], dt.datetime.combine(today, dt.time(23, 59)), m["stop"], medications.gaps(m), m["start"], m.get("ended"))
            self.assertEqual(n["scheduled"], len([n for n in got if n <= 0]))
            if shutil.which("node") or os.environ.get("CI"):
                from pagejs import page_js
                data = self.c.get(p + "/data").json()
                js = page_js(f"DATA.medications = {json.dumps(data['medications'])}, DATA.reminders = {json.dumps(med_reminders.listing(db, pid))}, medsLoad(), "
                             f"{json.dumps([iso(n) for n in days])}.map(d => [mrDoses(MEDS[0], d).length, !!mrAsNeeded(MEDS[0], d)])",
                             ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
                self.assertEqual([n for n, (d, _) in zip(days, js) if d], got)
                needed = [n for n in days if household._as_needed(household._meds(db, pid, None)["fictorin"], [x for x in med_reminders.listing(db, pid) if x["asneeded"]], iso(n))]
                self.assertEqual([n for n, (_, d) in zip(days, js) if d], needed)
            return got, len(med_reminders.feed_events(db, pid, True, today)[0])
        self.assertEqual(runs(), ([-51, -50], 0))
        if shutil.which("node") or os.environ.get("CI"):   # what the drawer says of it
            from pagejs import page_js
            state = lambda: page_js(f"DATA.medications = {json.dumps(self.c.get(p + '/data').json()['medications'])}, medsLoad(), "   # noqa: E731
                                    f"(r => [mrAsleep(r, MEDS[0]), mrState(r, MEDS[0]).cls, mrState(r, MEDS[0]).text.replace(/^Ended .*?: /, '')])({json.dumps(med_reminders.listing(db, pid, [rid])[0])})",
                                    ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")
            self.assertEqual(state(), [True, "ended", "one listing of this medication stopped then. It stays off until it’s turned on"])
        # Remind me off, or paused, isn't turning it on
        for off in ({"on": False}, {"paused": True}):
            self.assertEqual(self.c.patch(p + f"/medications/reminders/{rid}", headers=H, json=off).status_code, 200)
        self.assertNotIn("resumed", med_reminders.get(db, pid, rid))
        r = self.c.patch(p + f"/medications/reminders/{rid}", headers=H, json={"on": True, "paused": False})
        self.assertEqual((r.status_code, r.json()["reminder"]["resumed"]), (200, [[iso(-50), iso(0)]]))
        self.assertEqual(runs(), ([-51, -50, 0, 1], 1))
        if shutil.which("node") or os.environ.get("CI"):
            self.assertEqual(state()[:2], [False, "remind"])
        m = med_reminders.current(db, pid)["fictorin"]
        self.assertIsNone(household._as_needed(m, [x for x in med_reminders.listing(db, pid) if x["id"] == need], iso(0)), "the other line is still ended")
        # changed after: still on, the days between still none; its export has it, and one that isn't a day isn't kept
        line = med_reminders.listing(db, pid, [rid])[0]
        r = self.c.put(p + f"/medications/reminders/{rid}", headers=H, json={"med": "fictorin", "times": ["09:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": every, "start": iso(-60), "was": line["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(runs(), ([-51, -50, 0, 1], 1))
        line = med_reminders.listing(db, pid, [rid])[0]
        self.assertEqual(export._reminder(line)["resumed"], [[iso(-50), iso(0)]])
        for bad in ("x", [["2026-01-01"]], [["<b>", None]], [[iso(-50), 5]], [[iso(-50), None, "x"]], [[iso(-50), None, iso(9), iso(9)]], {"a": 1}, [[iso(-50), None]] * 500):
            self.assertRaises(ValueError, export._reminder, {**line, "resumed": bad})
        taken = {"strength": "20mg", "stopped": None, "end": None}
        known = {"latest": iso(-50), "taken": [taken]}
        self.assertEqual(export._reminder(line)["answered"], known)
        ends = {**known, "taken": [{**taken, "stopped": iso(-70), "end": "2031-02-30"}]}   # (a day as a record gives it, not on the calendar)
        self.assertEqual(export._reminder({**line, "answered": ends})["answered"], ends)
        for bad in ("x", [], {}, [known], {**known, "latest": "<b>"}, {**known, "latest": None}, {**known, "more": 1}, {**known, "taken": taken}, {**known, "taken": ["x"]}, {**known, "taken": [taken] * 21},
                    *({**known, "taken": [{**taken, **x}]} for x in ({"end": "<b>"}, {"stopped": 1}, {"strength": None}, {"strength": "9" * 61}, {"strength": "1\n2"}, {"more": 1}))):
            self.assertRaises(ValueError, export._reminder, {**line, "answered": bad})
        # a new one, set with the records as they are, runs
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": "fictorin", "times": ["20:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": every, "start": iso(-1)})
        self.assertEqual(r.status_code, 201, r.text)
        for gone in [x["id"] for x in med_reminders.listing(db, pid) if x["times"] == ["09:00"] or x["until"]]:   # (with the days before the change, a line of their own)
            self.assertEqual(self.c.delete(p + f"/medications/reminders/{gone}", headers=H).status_code, 200)
        self.assertEqual(runs(), ([-1, 0, 1], 1))
        # the records stop a later one still: ended again
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("c", iso(-1), "Fictorin 10 mg tablet", instructions="1 once", status="Completed")), "connection:9", fmt="fhir")
        self.assertEqual(runs(), ([-1], 0))
        profiles.delete_profile(db, pid)
        db.close()

    def test_a_schedule_of_a_medication_with_an_unseen_character_is_exported(self):
        """A title with a character that doesn't print in its strength (a zero-width space): the export of its schedule can be read back."""
        from server import clock, export, med_reminders, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        for title in ("Fictorin pen 3 mL \u200bU100", "Fictorin pen 3 mL U100"):
            with self.subTest(title=ascii(title)):
                pid = profiles.create_profile(db, "Unseen character (fictional)", owner_id=uid)
                with dbm.transaction(db):
                    records.store(db, pid, records_of(med("a", "2026-10-01", title, instructions="daily", status="Active")), "connection:9", fmt="fhir")
                key = self.c.get(f"/api/profiles/{pid}/data").json()["medications"][0]["key"]
                r = self.c.post(f"/api/profiles/{pid}/medications/reminders", headers=H,
                                json={"med": key, "times": ["08:00"], "days": list(med_reminders.DAYS), "start": clock.today().isoformat()})
                self.assertEqual(r.status_code, 201, r.text)
                line = med_reminders.listing(db, pid)[0]
                self.assertEqual(export._reminder(line)["answered"], line["answered"])
                self.assertTrue(line["answered"]["taken"][0]["strength"])
                profiles.delete_profile(db, pid)
        db.close()

    def test_a_line_that_ended_is_changed_with_and_without_a_dose_logged(self):
        """Changed, a line that ended with its strength runs again from today, or from tomorrow with a dose of today's logged:
        the days it ran before keep what it gave, those between none; the days before, a line of their own, offer no Turn on"""
        import datetime as dt
        from server import clock, med_log, med_reminders, profiles
        today, every = clock.today(), ["mo", "tu", "we", "th", "fr", "sa", "su"]
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        for logged in (False, True):
            with self.subTest(logged=logged):
                pid = profiles.create_profile(db, f"A line changed {logged} (fictional)", owner_id=uid)
                p = f"/api/profiles/{pid}/medications"
                with dbm.transaction(db):
                    records.store(db, pid, records_of(med("a", iso(-60), "Fictorin 20 mg tablet", instructions="2 daily", status="Active")), "connection:9", fmt="fhir")
                line = {"med": "fictorin", "times": ["08:00"], "amounts": [{"amount": 1, "unit": "tablet"}], "days": every, "start": iso(-60)}
                rid = self.c.post(p + "/reminders", headers=H, json=line).json()["id"]
                with dbm.transaction(db):
                    records.store(db, pid, records_of(med("b", iso(-50), "Fictorin 5 mg tablet", instructions="1 daily for 5 days", status="Completed")), "connection:9", fmt="fhir")
                if logged:
                    self.assertEqual(self.c.post(p + "/doses", headers=H, json={"med": "fictorin", "t": iso(0) + "T00:01", "status": "taken"}).status_code, 201)
                r = self.c.put(p + f"/reminders/{rid}", headers=H, json={**line, "times": ["09:00", "21:00"], "amounts": [{"amount": 1, "unit": "tablet"}] * 2,
                                                                                    "was": med_reminders.listing(db, pid, [rid])[0]["rev"]})
                self.assertEqual((r.status_code, bool(r.json().get("tomorrow"))), (200, logged), r.text)
                m, lines = med_reminders.current(db, pid)["fictorin"], med_reminders.listing(db, pid)
                gives = {n: [t for t, _ in med_log.scheduled(lines, today + dt.timedelta(days=n), m["stop"], medications.gaps(m), m["start"], m.get("ended"))] for n in (-60, -50, -49, -1, 0, 1)}
                self.assertEqual(gives, {-60: ["08:00"], -50: ["08:00"], -49: [], -1: [], 0: [] if logged else ["09:00", "21:00"], 1: ["09:00", "21:00"]})
                feed = med_reminders.feed_events(db, pid, True, today)[0]
                self.assertEqual([e["lines"][0].split(":", 1)[1][:8] for e in feed], [iso(int(logged)).replace("-", "")] * 2)
                if shutil.which("node") or os.environ.get("CI"):
                    from pagejs import page_js
                    data = self.c.get(f"/api/profiles/{pid}/data").json()
                    self.assertEqual(page_js(f"DATA.medications = {json.dumps(data['medications'])}, medsLoad(), {json.dumps(sorted(lines, key=lambda x: x['times']))}.map(r => [mrAsleep(r, MEDS[0]), mrState(r, MEDS[0]).cls])",
                                             ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;"), [[False, "ended"], [False, "remind"]])
                profiles.delete_profile(db, pid)
        db.close()

    def test_stopped_and_started_again_with_a_strength_last_listed(self):
        """Stopped taking ends the medication whatever was last listed after its day; one last listed can be started again from
        that day, stopped again and put back, and a newer list without it doesn't start it again."""
        import datetime as dt
        from server import clock, med_reminders, profiles
        today = clock.today()
        iso = lambda n: (today + dt.timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        last = "Last on a visit's list " + iso(-20)

        def profile(*rows):
            pid = profiles.create_profile(db, "Last listed (fictional)", owner_id=uid)
            self.addCleanup(lambda: [profiles.delete_profile(c, pid) for c in [dbm.connect()]])
            with dbm.transaction(db):
                records.store(db, pid, records_of(*[med(i, iso(n), t, instructions=t.split()[1] + " daily", status=status) for i, (n, t, status) in enumerate(rows)]), "connection:9", fmt="fhir")
            return pid, f"/api/profiles/{pid}/medications"
        state = lambda pid: (lambda m: (m["current"], m["stop"], [s["status"] for s in m["spans"] if medications.last_listed(s["status"])]))(med_reminders.current(db, pid)["fictorin"])   # noqa: E731
        post = lambda p, what, **more: self.c.post(f"{p}/{what}", headers=H, json={"key": "fictorin", **more})   # noqa: E731
        # one strength taken, another last listed after the day given
        pid, p = profile((-90, "Fictorin 5 mg tablet", "Active"), (-60, "Fictorin 10 mg tablet", last))
        self.assertEqual(state(pid), (True, None, [last]))
        self.assertEqual(post(p, "stopped", day=iso(-70)).status_code, 200)
        self.assertEqual(state(pid), (False, iso(-70), [last]))
        self.assertEqual(post(p, "again", day=iso(-65)).status_code, 200)
        self.assertEqual(state(pid), (True, None, [last]))
        self.assertEqual(post(p, "stopped", day=iso(0)).status_code, 200)
        self.assertEqual(state(pid), (False, iso(0), [last]))
        # both last listed, the one dated first on the later list: not stopped, so not said to be
        pid, p = profile((-90, "Fictorin 5 mg tablet", last), (-60, "Fictorin 10 mg tablet", "Last on a visit's list " + iso(-40)))
        self.assertEqual(state(pid)[:2], (False, None))
        self.assertEqual(post(p, "stopped", day=iso(0)).status_code, 400)
        r = post(p, "again", day=iso(-30))
        self.assertEqual((r.status_code, r.json()["detail"]), (400, f"It was last listed on {iso(-20)}: give that day or a later one."))
        self.assertEqual(post(p, "again", day=iso(-20)).status_code, 200)
        self.assertEqual(state(pid)[:2], (True, None))
        r = post(p, "stopped", day=iso(-20))
        self.assertEqual((r.status_code, state(pid)[:2]), (200, (False, iso(-20))))
        self.assertEqual(self.c.put(p + "/taking", headers=H, json={"key": "fictorin", "was": r.json()["was"]}).status_code, 200)
        self.assertEqual(state(pid)[:2], (True, None))
        # started again on the very day it began and was last listed; put back as listed, and that undone
        pid, p = profile((-20, "Fictorin 5 mg tablet", last))
        self.assertEqual(post(p, "again", day=iso(-20)).status_code, 200)
        self.assertEqual(state(pid), (True, None, [last]))
        # stopped, then listed again until a later visit
        pid, p = profile((-90, "Fictorin 5 mg tablet", "Active"))
        self.assertEqual(post(p, "stopped", day=iso(-80)).status_code, 200)
        self.assertEqual(post(p, "again", day=iso(-75)).status_code, 200)
        self.assertEqual(post(p, "stopped", day=iso(-70)).status_code, 200)
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("n", iso(-60), "Fictorin 10 mg tablet", instructions="1 daily", status=last)), "connection:9", fmt="fhir")
        self.assertEqual(state(pid), (False, iso(-70), [last]))
        db.close()

    def test_a_stop_to_come_is_current_until_then(self):
        """A stop dated ahead (a course of one's own, a stop planned with Stopped taking, an end the records give) leaves the
        medication current until that day, everywhere: a schedule can be set, its supply counted, Household gives its doses,
        the summary and the page list it; on the day it isn't. Stopped sooner, the planned day gives way; listed as stopped,
        it's stopped whatever its end."""
        import io, zipfile
        from datetime import date, timedelta
        from server import clock, household, med_reminders, profiles, summary, supply
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "A stop to come (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(
                med("a", iso(-9), "Fictorin 5 mg tablet", instructions="1 daily", status="Active", end=iso(9), src="Fictional clinic"),
                med("b", iso(-9), "Placebex 5 mg tablet", instructions="1 daily", status="Discontinued", end=iso(9), src="Fictional clinic"),
                med("c", iso(-9), "Examplomab 5 mg", instructions="1 daily", status="Active", src="Fictional clinic")), "connection:9", fmt="fhir")
        p = f"/api/profiles/{pid}"
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": iso(0), "stop": iso(9)})
        self.assertEqual(r.status_code, 201, r.text)
        own = r.json()["key"]
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "examplomab", "day": iso(5)}).status_code, 200)

        def meds():
            return {m["name"].split()[0]: m for m in self.c.get(p + "/data").json()["medications"]}
        page = None
        if shutil.which("node") or os.environ.get("CI"):
            from pagejs import page_js
            page = lambda: page_js(f"DATA.medications = {json.dumps(list(meds().values()))}, medsLoad(), MEDS.filter(mrCurrent).map(m => m.name.split(' ')[0]).sort()",   # noqa: E731
                                   ["dates.js", "meds.js"], "var state = {}, byId = new Map(), DAY = 864e5; $ = () => null;")

        def current(n):
            data, names = self.c.get(p + "/data").json(), {m["key"]: m["name"].split()[0] for m in meds().values()}
            got = [sorted(names[k] for k, m in names.items() if medications.current(meds()[m], iso(n))),
                   sorted(x["name"].split()[0] for x in summary._medications(data, iso(n))),
                   sorted(names[k] for k, m in household._meds(db, pid, None).items() if household.started(m, iso(n))),
                   sorted(names[k] for k in supply.estimate(db, pid, clock.today() + timedelta(days=n)))]
            if n == 0:
                got += [sorted(names[k] for k, m in med_reminders.current(db, pid).items() if m["current"])] + ([page()] if page else [])
            for x in got[1:]:
                self.assertEqual(x, got[0], n)
            return got[0]
        self.assertEqual([current(n) for n in (0, 4, 5, 8, 9)], [["Calmora", "Examplomab", "Fictorin"]] * 2 + [["Calmora", "Fictorin"]] * 2 + [[]])
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": own, "times": ["08:00"], "days": ["mo"], "start": iso(0)})
        self.assertEqual(r.status_code, 201, r.text)
        z = zipfile.ZipFile(io.BytesIO(self.c.get(p + "/export?format=fhir").content))
        bundle = json.loads(z.read(next(n for n in z.namelist() if n.endswith(".json"))))
        self.assertEqual({x["resource"]["medicationCodeableConcept"]["text"].split()[0]: x["resource"]["status"] for x in bundle["entry"]
                          if x["resource"]["resourceType"] == "MedicationStatement"},
                         {"Calmora": "active", "Examplomab": "active", "Fictorin": "active", "Placebex": "stopped"})
        # stopped sooner: yesterday, not a second time taken; Undo has the planned day back
        for key, name, day in (("examplomab", "Examplomab", iso(5)), (own, "Calmora", iso(9)), ("fictorin", "Fictorin", iso(9))):
            start = iso(-1) if name != "Calmora" else iso(0)
            r = self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": start})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((meds()[name]["stop"], len(meds()[name]["spans"]), name in current(0)), (start, 1, False))
            self.assertEqual(self.c.put(p + "/medications/taking", headers=H, json={"key": key, "was": r.json()["was"]}).status_code, 200)
            self.assertEqual((meds()[name]["stop"], name in current(0)), (day, True))
        # started again, that time's stop to come moved sooner too
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "examplomab", "day": iso(-5)}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": "examplomab", "day": iso(-3)}).status_code, 200)
        for n in (4, -1):
            self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "examplomab", "day": iso(n)}).status_code, 200)
            self.assertEqual(([(s["from"], s["to"]) for s in meds()["Examplomab"]["spans"]], "Examplomab" in current(0)),
                             ([(iso(-9), iso(-5)), (iso(-3), iso(n))], n > 0))
        profiles.delete_profile(db, pid)
        db.close()

    def test_a_time_it_was_started_again_ends_every_listing(self):
        """One listed before it and taken still ends with it: listed since the stop, or the records' own stop taken back since. """
        iso = lambda n: (date(2026, 11, 20) + timedelta(days=n)).isoformat()   # noqa: E731
        five = med("a", iso(-300), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")
        for rows, entry in (((five, med("b", iso(-5), "Fictorin 5 mg tablet", status="Active")), {"stop": iso(-6), "status": "Stopped"}), ((five,), {})):
            for to in (iso(-1), iso(3)):
                (m,), _ = medications.with_entries(medications.history(records_of(*rows)), [{"id": 1, "key": "fictorin", "own": False, "hidden": False, **entry, "again": [{"from": iso(-3), "to": to, "reason": ""}]}])
                self.assertEqual([medications.current(m, iso(n)) for n in (0, 4)], [to > iso(0), False])
                self.assertEqual(m["stop"], to)

    def test_stopped_started_again_listed_and_stopped_again(self):
        """Stopped, started again, and the records list it once more: stopping it then ends it, and the times it was started
        again never overlap, so the profile's export can be read back."""
        from server import clock, export, profiles
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        walks = {   # the steps in their order, and the times it was started again after them
            "listed between the two": ((("stop", -5), ("again", -2), ("list", -4), ("stop", 0)), [(-2, 0)]),
            "listed the day after the stop": ((("stop", -10), ("again", -8), ("stop", -2), ("list", -1), ("stop", 0)), [(-8, -2), (-2, 0)]),
        }
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            who = {"id": uid, "username": "robin"}
            for name, (steps, times) in walks.items():
                with self.subTest(name):
                    pid = profiles.create_profile(db, "Listed once more (fictional)", owner_id=uid)
                    rows = [med("a", iso(-200), "Fictorin 5 mg tablet", instructions="1 daily", status="Active")]
                    with dbm.transaction(db):
                        records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
                    for do, n in steps:
                        with dbm.transaction(db):
                            if do == "stop":
                                medications.mark_stopped(db, pid, who, "fictorin", iso(n))
                            elif do == "again":
                                medications.started_again(db, pid, who, "fictorin", iso(n))
                            else:
                                rows.append(med("b", iso(n), "Fictorin 5 mg tablet", instructions="1 daily with water", status="Active"))
                                records.drop(db, pid, [iid for (iid,) in db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchall()])
                                records.store(db, pid, records_of(*rows), "connection:9", fmt="fhir")
                    m = medications._med_now(db, pid, "fictorin")
                    self.assertEqual((medications.current(m, iso(0)), medications.current(m, iso(5)), m["stop"]), (False, False, iso(0)))
                    (body,) = medications.listing(db, pid)
                    self.assertEqual([(a["from"], a["to"]) for a in medications.check_again(body["again"])], [(iso(a), iso(b)) for a, b in times])
                    self.assertEqual(export._med_entry(body)["again"], body["again"])
                    profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_overlapping_times_kept_by_an_older_version(self):
        """Times started again that 0.3.7 kept overlapping are read in order: the export
        they're in can be brought back, one already made too, and Undo puts them back."""
        from server import clock, crypto, export, profiles
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        times = lambda *ps: [{"from": iso(a), "to": "" if b is None else iso(b), "reason": ""} for a, b in ps]   # noqa: E731
        for kept, want in ((((-5, -3), (-5, -1)), ((-5, -3), (-3, -1))), (((-7, None), (0, None)), ((-7, 0), (0, None))), (((0, None), (0, None)), ((0, None),)),
                           (((-9, -3), (-8, -5)), ((-9, -3),)), (((-9, -3), (-8, None)), ((-9, -3), (-3, None)))):
            self.assertEqual(medications.check_again(medications.in_order(times(*kept))), times(*want), kept)
        for ok in (times((-9, -5), (-5, -3), (-1, None)), [{**times((-2, None))[0], "anew": True}], [], [{"from": iso(0), "to": iso(-1)}], "x", [1]):
            self.assertEqual(medications.in_order(ok), ok)
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid, who = profiles.create_profile(db, "Kept overlapping (fictional)", owner_id=uid), {"id": uid, "username": "robin"}
            old = {"key": "fictorin", "stop": iso(-8), "status": "Stopped", "again": times((-5, -3), (-5, -1))}
            with dbm.transaction(db):
                records.store(db, pid, records_of(med("a", iso(-200), "Fictorin 5 mg tablet", instructions="1 daily", status="Active"),
                                                  med("b", iso(-2), "Fictorin 5 mg tablet", instructions="1 daily with water", status="Active")), "connection:9", fmt="fhir")
                eid = medications._save(db, pid, who, old)
            self.assertEqual(json.loads(crypto.dec(db.execute("SELECT body FROM med_entries WHERE id=?", (eid,)).fetchone()[0])), old)
            (row,) = medications.listing(db, pid)
            self.assertEqual(export._med_entry(row)["again"], times((-5, -3), (-3, -1)))
            self.assertEqual(export._med_entry({**row, "again": old["again"]})["again"], times((-5, -3), (-3, -1)), "an export made before")
            self.assertEqual(medications.get(db, pid, eid)["again"], row["again"])
            m = medications._med_now(db, pid, "fictorin")
            self.assertEqual((medications.current(m, iso(0)), m["stop"], medications.periods(m)[1:]), (False, iso(-1), [(iso(-5), iso(-1))]))
            with dbm.transaction(db):
                was = medications.started_again(db, pid, who, "fictorin", iso(0))
                self.assertTrue(medications.current(medications._med_now(db, pid, "fictorin"), iso(0)))
                medications.put_taking(db, pid, who, "fictorin", was)
            self.assertEqual(medications.listing(db, pid)[0]["again"], row["again"])
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_started_again_after_an_end_the_records_gave(self):
        """Started again on the day of a listing with an end of its own, and once more after that end: two times, the first over at that end."""
        from server import clock, profiles
        iso = lambda n: (clock.today() + timedelta(days=n)).isoformat()   # noqa: E731
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid = profiles.create_profile(db, "Started twice (fictional)", owner_id=uid)
            with dbm.transaction(db):
                records.store(db, pid, records_of(med("a", iso(-20), "Fictorin 5 mg tablet", status="Active", end=iso(-9))), "connection:9", fmt="fhir")
            who = {"id": uid, "username": "robin"}
            with dbm.transaction(db):
                medications._save(db, pid, who, {"key": "fictorin", "again": [{"from": iso(-20), "to": "", "reason": ""}]})
            with dbm.transaction(db):
                medications.started_again(db, pid, who, "fictorin", iso(-2))
            (body,) = medications.listing(db, pid)
            self.assertEqual(medications.check_again(body["again"]), [{"from": iso(-20), "to": iso(-9), "reason": ""}, {"from": iso(-2), "to": "", "reason": ""}])
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_your_own_started_again_the_day_it_began_and_stopped(self):
        """It's taken from that day; so it is once its stop was undone and once it was removed and put back."""
        from server import clock, export, phone_type, profiles
        day = clock.today().isoformat()
        db = dbm.connect()
        try:
            uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
            pid, who, key = profiles.create_profile(db, "One day (fictional)", owner_id=uid), {"id": uid, "username": "robin"}, "own:abcdef12"
            now = lambda: medications.current(medications._med_now(db, pid, key), day)   # noqa: E731
            with dbm.transaction(db):
                medications._save(db, pid, who, {"key": key, "own": True, "name": "Fictorin", "start": day, "stop": day, "status": "Stopped"})
                self.assertFalse(now())
                medications.started_again(db, pid, who, key, day)
                self.assertTrue(now())
                was = medications.mark_stopped(db, pid, who, key, day)
                self.assertFalse(now())
                medications.put_taking(db, pid, who, key, json.loads(json.dumps(was)))
                self.assertTrue(now())
                (row,) = medications.listing(db, pid)
                self.assertEqual(row["again"], [{"from": day, "to": "", "reason": "", "anew": True}])
                self.assertEqual(export._med_entry(row)["again"], row["again"])
                self.assertEqual(phone_type.own_medication(db, uid, {"key": key, "again": row["again"]})["again"], row["again"])
                self.assertEqual(medications.check_again(row["again"]), row["again"])   # (what its removal's Undo sends back)
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_put_back_as_listed_after_started_again(self):   # #1531
        """Stopped taking, Started again and stopped again on a medication of the records, then Put back as listed: the
        times it was started again go with the change, so it's current as the records list it (Current, the visit
        summary), the reply's "was" keeping them; Undo (the fields as they were, and those times) brings both back. A
        stop changed to a day after it was first started again, or to none, is refused in a sentence, on one of the
        records and on one of your own; a day on or before it is kept."""
        from server import profiles, summary
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Put back as listed (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active",
                                                  src="Fictional clinic")), "connection:9", fmt="fhir")
        db.close()
        p = f"/api/profiles/{pid}"

        def meds():
            return {m["name"]: m for m in self.c.get(p + "/data").json()["medications"]}

        def spans(name):
            return [(s["from"], s["to"]) for s in meds()[name]["spans"]]

        def current():
            return [x["name"] for x in summary._medications(self.c.get(p + "/data").json(), "2026-11-29")]

        def edit(m, **fields):   # what Edit shows of it, fields changed
            shown = {k: v for k, v in m["listed"].items() if k in medications.FIELDS} if "listed" in m else {k: m["own"].get(k, "") for k in medications.FIELDS}
            shown.update({k: m["change"][k] for k in medications.FIELDS if k in m.get("change", {})}, **fields)
            return self.c.put(f"{p}/medications/own/{m['own']['id']}" if "own" in m else p + "/medications/listed", headers=H,
                              json={**shown, **({} if "own" in m else {"key": m["key"]}), "was": (m.get("own") or m.get("change") or {}).get("rev", "")})

        key = meds()["Fictorin 5 mg tablet"]["key"]
        for path, body in (("stopped", {"day": "2026-09-01", "reason": "rash"}), ("again", {"day": "2026-10-01"}), ("stopped", {"day": "2026-11-01"})):
            r = self.c.post(f"{p}/medications/{path}", headers=H, json={"key": key, **body})
            self.assertEqual(r.status_code, 200, r.text)
        stopped = [("2026-03-01", "2026-09-01"), ("2026-10-01", "2026-11-01")]
        self.assertEqual((spans("Fictorin 5 mg tablet"), current()), (stopped, []))
        m = meds()["Fictorin 5 mg tablet"]
        was = {**{k: v for k, v in m["listed"].items() if k in medications.FIELDS}, **{k: m["change"][k] for k in medications.FIELDS if k in m["change"]}}
        r = self.c.put(p + "/medications/listed", headers=H, json={"key": key, **{k: v for k, v in m["listed"].items() if k in medications.FIELDS},
                                                                    "was": m["change"]["rev"]})
        self.assertEqual(r.status_code, 200, r.text)
        again = r.json()["was"].get("again")
        self.assertEqual(again, [{"from": "2026-10-01", "to": "2026-11-01", "reason": ""}], "kept in was, for Undo")
        m = meds()["Fictorin 5 mg tablet"]
        self.assertEqual(("change" in m, spans("Fictorin 5 mg tablet"), current()), (False, [("2026-03-01", None)], ["Fictorin 5 mg tablet"]),
                         "Put back as listed: current, as the records list it, and on the visit summary")
        r = self.c.put(p + "/medications/listed", headers=H, json={"key": key, **was, "again": again, "was": ""})   # Undo (#1563: none left to read)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((spans("Fictorin 5 mg tablet"), current()), (stopped, []), "Undo: the stop and the time it was started again, both back")

        # a stop later than the first time it was started again, or none, refused; on or before it, kept
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2026-01-01", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        own = r.json()["key"]
        for path, day in (("stopped", "2026-06-01"), ("again", "2026-07-01"), ("stopped", "2026-08-01")):
            self.assertEqual(self.c.post(f"{p}/medications/{path}", headers=H, json={"key": own, "day": day}).status_code, 200)
        for name, first in (("Fictorin 5 mg tablet", "2026-10-01"), ("Calmora", "2026-07-01")):
            before = spans(name)
            for stop in ("2026-12-01", first[:8] + "02", ""):
                r = edit(meds()[name], stop=stop)
                self.assertEqual(r.status_code, 400, (name, stop, r.text))
                detail = r.json()["detail"]
                self.assertTrue(first in detail and detail.endswith(".") and detail[0].isupper(), detail)
                self.assertEqual(spans(name), before, "nothing saved")
            r = edit(meds()[name], stop=first)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(spans(name)[0][1], first)
            r = edit(meds()[name], note="Only the note")
            self.assertEqual(r.status_code, 200, "an edit that leaves the stop as it is is kept")
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_times_started_again_given_are_checked_against_the_stop(self):   # #1531
        """The times it was started again, given whole (Put back as listed's Undo, Stopped taking's and Started again's
        Undo, an own entry's removal undone), are refused in a sentence when the first begins before the stop or the
        medication isn't stopped at all, whether the stop changes or not; nothing is saved. Given after the stop, kept."""
        from server import profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Started again, given (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active",
                                                  src="Fictional clinic")), "connection:9", fmt="fhir")
        db.close()
        p = f"/api/profiles/{pid}"

        def spans():
            return {m["name"]: [(s["from"], s["to"]) for s in m["spans"]] for m in self.c.get(p + "/data").json()["medications"]}
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2026-01-01", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        own, fic = r.json()["key"], next(m["key"] for m in self.c.get(p + "/data").json()["medications"] if m["name"].startswith("Fictorin"))
        listed = {"name": "Fictorin 5 mg tablet", "start": "2026-03-01", "dose": "Once daily", "status": "Active"}
        early = [{"from": "2026-05-01", "to": "", "reason": ""}]
        before = spans()
        for method, path, body, why in (
                ("PUT", "/medications/listed", {"key": fic, **listed, "again": early, "was": ""}, "listed: still current"),
                ("PUT", "/medications/listed", {"key": fic, **listed, "stop": "2026-06-01", "status": "Stopped", "again": early, "was": ""}, "listed: stop after it"),
                ("PUT", "/medications/taking", {"key": fic, "was": {"again": early}}, "taking: still current"),
                ("PUT", "/medications/taking", {"key": fic, "was": {"stop": "2026-06-01", "status": "Stopped", "again": early}}, "taking: stop after it"),
                ("PUT", "/medications/taking", {"key": own, "was": {"again": early}}, "taking, your own: still current"),
                ("POST", "/medications/own", {"name": "Placebex", "start": "2026-01-01", "stop": "2026-06-01", "key": "own:" + "ab" * 8, "again": early},
                 "your own put back: stop after it")):
            r = self.c.request(method, p + path, headers=H, json=body)
            self.assertEqual(r.status_code, 400, (why, r.text))
            self.assertIn("2026-05-01", r.json()["detail"], why)
            self.assertEqual(spans(), before, ("nothing saved", why))
        for path, body in (("/medications/taking", {"key": fic, "was": {"stop": "2026-04-01", "status": "Stopped", "again": early}}),
                           ("/medications/taking", {"key": own, "was": {"stop": "2026-05-01", "status": "Stopped", "again": early}})):
            r = self.c.put(p + path, headers=H, json=body)
            self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((spans()["Fictorin 5 mg tablet"], spans()["Calmora"]), ([("2026-03-01", "2026-04-01"), ("2026-05-01", None)],
                                                                             [("2026-01-01", "2026-05-01"), ("2026-05-01", None)]))
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_marks_kept_by_a_key_from_before_keyed_again(self):   # #1191
        """A reminder, a dose and Stopped taking saved when Vitamin B12 and B6 shared the key "vitamin b" (B6 its newest
        listing, its name), and a change kept by a name starting with a form word ("potassium chloride er 20 meq
        tablet"): once, at start-up, each is keyed as its medication is now; again, nothing changes. An export from
        before is keyed the same way as it's loaded (export.restore: medications.rekeyed)."""
        from server import crypto, edits, med_log, med_reminders, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Keys from before (fictional)", owner_id=uid)
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", "2026-01-10T08:00:00", "Vitamin B12 1000 mcg tablet", status="Active"),
                                              med("b", "2026-02-01T08:00:00", "Vitamin B6 50 mg tablet", status="Active"),
                                              med("c", "2026-02-01T08:00:00", "Potassium chloride ER 20 mEq tablet", status="Active")), "upload")
        db.close()
        p = f"/api/profiles/{pid}"
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": "vitamin b6", "times": ["08:00"], "days": ["mo"], "start": "2026-11-01", "tz": "UTC"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.c.post(p + "/medications/doses", headers=H, json={"med": "vitamin b6", "t": "2026-11-02T08:00", "status": "taken"}).status_code, 201)
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": "vitamin b6", "day": "2026-11-10"}).status_code, 200)
        self.assertEqual(self.c.put(p + "/medications/hidden", headers=H, json={"key": "potassium chloride", "hidden": True}).status_code, 200)

        def keys():
            db = dbm.connect()
            try:
                return sorted((t, json.loads(crypto.dec(b)).get("med") or json.loads(crypto.dec(b)).get("key"))
                              for t in ("med_reminders", "med_doses", "med_entries") for (b,) in db.execute(f"SELECT body FROM {t} WHERE profile_id=?", (pid,)))
            finally:
                db.close()
        now = keys()
        self.assertEqual(now, [("med_doses", "vitamin b6"), ("med_entries", "potassium chloride"), ("med_entries", "vitamin b6"), ("med_reminders", "vitamin b6")])
        old = {"vitamin b6": "vitamin b", "potassium chloride": "potassium chloride er 20 meq tablet"}
        db = dbm.connect()
        with dbm.transaction(db):   # as saved before #1191
            for t, field, enc in (("med_reminders", "med", med_reminders._enc), ("med_doses", "med", med_log._enc), ("med_entries", "key", medications._enc)):
                for i, b in db.execute(f"SELECT id, body FROM {t} WHERE profile_id=?", (pid,)).fetchall():
                    b = json.loads(crypto.dec(b))
                    db.execute(f"UPDATE {t} SET body=? WHERE id=?", (enc({**b, field: old[b[field]]}), i))
            dbm.meta_set(db, medications.OLD_KEYS, None)
        try:
            self.assertEqual(sorted(m["key"] for m in self.c.get(p + "/data").json()["medications"]), ["vitamin b12", "vitamin b6"])
            self.assertEqual(medications.rekeyed(records.assemble(db, pid)), {"vitamin b": "vitamin b6", "potassium chloride er 20 meq tablet": "potassium chloride"})
            self.assertGreaterEqual(medications.rekey_old(db), 1)
            self.assertEqual(keys(), now, "keyed as the medications are now")
            self.assertEqual(dbm.meta_get(db, medications.OLD_KEYS), "done")
            self.assertEqual(medications.rekey_old(db), 0, "once")
            d = self.c.get(p + "/data").json()
            self.assertEqual([(m["key"], m["stop"]) for m in d["medications"]], [("vitamin b12", None), ("vitamin b6", "2026-11-10")])
            self.assertEqual([h["key"] for h in d["hiddenMeds"]], ["potassium chloride"])
            # an export from before, loaded: its marks keyed as its records' medications are now
            from server import export
            two = profiles.create_profile(db, "An export from before (fictional)", owner_id=uid)
            data = {**records_of(med("a", "2026-01-10T08:00:00", "Vitamin B12 1000 mcg tablet", status="Active"),
                                 med("b", "2026-02-01T08:00:00", "Vitamin B6 50 mg tablet", status="Active")),
                    "doses": [{"med": "vitamin b", "name": "Vitamin B6 50 mg tablet", "t": "2026-11-02T08:00", "status": "taken"}],
                    "medEntries": [{"key": "vitamin b", "stop": "2026-11-10", "status": "Stopped"}],
                    "supply": [{"med": "vitamin b", "name": "Vitamin B6 50 mg tablet", "usual_days": 30}]}
            with dbm.transaction(db):
                export.restore(db, two, data, lambda name: None, [])
            self.assertEqual([medications.get(db, two, x["id"])["key"] for x in medications.listing(db, two)], ["vitamin b6"])
            self.assertEqual([x["med"] for x in med_log.listing(db, two)], ["vitamin b6"])
            from server import med_supply
            self.assertEqual([x["med"] for x in med_supply.listing(db, two)], ["vitamin b6"])
            profiles.delete_profile(db, two)
            # ...its records as its renames have them: a dose kept by the renamed title's key from before
            three = profiles.create_profile(db, "An export from before, renamed (fictional)", owner_id=uid)
            data = {**records_of(med("a", "2026-01-10T08:00:00", "Pyridoxine 50 mg tablet", status="Active")),
                    "doses": [{"med": "vitamin b", "name": "Vitamin B6 50 mg tablet", "t": "2026-11-02T08:00", "status": "taken"}]}
            data["corrections"] = {"edits": [{"action": "rename", "key": edits.key_of(data["events"][0]),
                                              "value": {"title": "Vitamin B6 50 mg tablet", "was": {"title": "Pyridoxine 50 mg tablet"}}}]}
            with dbm.transaction(db):
                export.restore(db, three, data, lambda name: None, [])
            self.assertEqual([x["med"] for x in med_log.listing(db, three)], ["vitamin b6"], "keyed as the renamed medication is now")
            profiles.delete_profile(db, three)
        finally:
            profiles.delete_profile(db, pid)
            db.close()

    def test_an_exports_rename_leaves_what_hangs_on_it(self):
        """An export put back that renames a medication here: its reminders and doses stay by the name they were set on, and are
        its own again when that correction is undone. What the export itself keeps by the new name is beside them. (On a phone they
        go along: test_phone_undo.py.)"""
        from server import crypto, edits, export, med_log, med_reminders, profiles
        db = dbm.connect()
        self.addCleanup(db.close)
        pid = profiles.create_profile(db, "An export that renames (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        self.addCleanup(profiles.delete_profile, db, pid)
        mine = records_of(med("a", "2026-01-10T08:00:00", "Pyridoxine 50 mg tablet", status="Active"))
        with dbm.transaction(db):
            records.store(db, pid, {**mine, "events": [{**mine["events"][0], "id": 1}], "details": {"1": mine["details"]["a"]}, "labs": [], "costs": []}, "upload", fmt="ccda")
            for t, enc in (("med_reminders", med_reminders._enc), ("med_doses", med_log._enc)):
                db.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'robin', 1)",
                           (pid, enc({"med": "pyridoxine", "name": "Pyridoxine 50 mg tablet", "times": ["08:00"], "days": [], "tz": "UTC", "t": "2026-11-01T08:00", "status": "taken"})))

        def keys():
            return [[json.loads(crypto.dec(b))["med"] for (b,) in db.execute(f"SELECT body FROM {t} WHERE profile_id=? ORDER BY id", (pid,))] for t in ("med_reminders", "med_doses")]
        with dbm.transaction(db):
            export.restore(db, pid, {**mine, "corrections": {"edits": [{"action": "rename", "key": edits.key_of(mine["events"][0]),
                                                                        "value": {"title": "Vitamin B6 50 mg tablet", "was": {"title": "Pyridoxine 50 mg tablet"}}}]},
                                     "doses": [{"med": "vitamin b6", "name": "Vitamin B6 50 mg tablet", "t": "2026-11-02T08:00", "status": "taken"}]}, lambda name: None, [])
        self.assertEqual([m["key"] for m in medications.of_records(db, pid)], ["vitamin b6"])
        self.assertEqual(keys(), [["pyridoxine"], ["pyridoxine", "vitamin b6"]])
        eid = db.execute("SELECT id FROM edits WHERE profile_id=?", (pid,)).fetchone()[0]
        r = self.c.delete(f"/api/profiles/{pid}/edits/{eid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(keys()[1][0], "pyridoxine")
        self.assertEqual(keys()[0], ["pyridoxine"])

    def test_undo_of_removing_your_own_keeps_its_times_started_again(self):   # #1191
        """Removing your own medication that was stopped and started again (taken now), then Undo: it comes back with
        the times it was started again, current as it was, not stopped at its first stop."""
        from server import profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Undo keeps again (fictional)", owner_id=uid)
        db.close()
        p = f"/api/profiles/{pid}"
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2025-01-10", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        key = r.json()["key"]
        for path, body in (("stopped", {"day": "2025-03-01", "reason": "stomach"}), ("again", {"day": "2025-04-01"}),
                           ("stopped", {"day": "2025-05-01"}), ("again", {"day": "2025-06-01"})):
            self.assertEqual(self.c.post(f"{p}/medications/{path}", headers=H, json={"key": key, **body}).status_code, 200, path)

        def spans():
            (m,) = self.c.get(p + "/data").json()["medications"]
            return [(s["from"], s["to"], s["open"]) for s in m["spans"]]
        before = spans()
        self.assertEqual(before, [("2025-01-10", "2025-03-01", False), ("2025-04-01", "2025-05-01", False), ("2025-06-01", None, True)])
        (eid,) = [x["id"] for x in self.c.get(p + "/medications/entries").json()["entries"]]
        r = self.c.delete(f"{p}/medications/own/{eid}", headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        gone = r.json()["removed"]
        self.assertEqual(len(gone["again"]), 2)
        r = self.c.post(p + "/medications/own", headers=H, json=gone)   # Undo, as medmine.js posts it
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(spans(), before, "back with the times it was started again, taken now")
        (row,) = self.c.get(p + "/medications/entries").json()["entries"]
        self.assertEqual(row["again"], gone["again"])
        # what isn't a time it was started again is refused; a new entry (no key) takes none
        db = dbm.connect()
        with dbm.transaction(db):
            db.execute("DELETE FROM med_entries WHERE profile_id=?", (pid,))
        db.close()
        self.assertEqual(self.c.post(p + "/medications/own", headers=H, json={**gone, "again": [{"from": "2025-04-01", "to": "2025-03-01"}]}).status_code, 400)
        r = self.c.post(p + "/medications/own", headers=H, json={k: v for k, v in gone.items() if k != "key"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("again", self.c.get(p + "/medications/entries").json()["entries"][0], "only an Undo brings them")
        db = dbm.connect()
        try:
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_a_schedule_runs_from_its_medications_start(self):   # #1412
        """A medication added with a start after today (2031), given a schedule from before it (Add a schedule's From
        was today): the calendar feed's event starts on the medication's start, and the visit summary counts none of
        its doses before it as missed (one logged then is another dose, not one of the schedule's)."""
        from datetime import date, timedelta
        from server import measures, med_log, med_reminders, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "Starts later (fictional)", owner_id=uid)
        db.close()
        p, day = f"/api/profiles/{pid}", (date.today() - timedelta(days=1)).isoformat()
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2031-01-01", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        key = r.json()["key"]
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": key, "times": ["00:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"],
                                                                        "start": day, "tz": "UTC"})
        self.assertEqual(r.status_code, 201, r.text)
        r = self.c.post(p + "/medications/doses", headers=H, json={"med": key, "t": day + "T00:00", "status": "skipped", "slot": "00:00"})
        self.assertEqual(r.status_code, 201, r.text)
        db = dbm.connect()
        try:
            (e,) = med_reminders.feed_events(db, pid, False, date.today())[0]
        finally:
            db.close()
        self.assertEqual([x for x in e["lines"] if x.startswith("DTSTART")], ["DTSTART;TZID=UTC:20310101T000000"],
                         "the feed's event starts on the medication's start, not the schedule's From")
        d = self.c.get(p + "/data").json()
        b = measures.blocks(measures.Ctx({"tz": "UTC"}, d, {"dates": {"timeZone": "UTC"}}), ["medlog"], lambda x: True)["medlog"]
        self.assertEqual(b["lead"], ["Calmora: No scheduled doses in this period; 1 other dose logged"], "no dose missed before 2031")
        # an imported file's start that isn't a day (2031-02-30): read by its text, as the page reads it, nothing
        # before it and a dose on 1 March, the server and the page alike; the feed starts on the next real day
        db = dbm.connect()
        try:
            with dbm.transaction(db):
                records.store(db, pid, {"events": [{"id": 1, "t": "2031-02-30T08:00:00", "k": "med", "title": "Fictorin 5 mg tablet"}],
                                        "details": {"1": {"type": "med", "status": "Active"}}}, "upload")
        finally:
            db.close()
        m = next(m for m in self.c.get(p + "/data").json()["medications"] if m["name"].startswith("Fictorin"))
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": m["key"], "times": ["08:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"],
                                                                        "start": day, "tz": "UTC"})
        self.assertEqual(r.status_code, 201, r.text)
        d = self.c.get(p + "/data").json()
        lines = [x for x in d["reminders"] if x["med"] == m["key"]]
        self.assertEqual([len(med_log.scheduled(lines, x, m.get("stop"), (), m["start"])) for x in (date(2031, 2, 28), date(2031, 3, 1))],
                         [0, 1], "the server's")
        if shutil.which("node") or os.environ.get("CI"):   # the page's (meds.js mrDoses), the same
            import subprocess
            js = ("const vm = require('vm'), fs = require('fs'), [f, data, med] = process.argv.slice(1);"
                  "const ctx = vm.createContext({CHART_LAYERS: [], TL_LANES: {}, $: () => null, storeOn: () => {}, DATA: JSON.parse(data)});"
                  "vm.runInContext(fs.readFileSync(f, 'utf8'), ctx, {filename: f});"
                  "ctx.m = JSON.parse(med); console.log(JSON.stringify(vm.runInContext('[\"2031-02-28\", \"2031-03-01\"].map(x => mrDoses(m, x).length)', ctx)));")
            out = subprocess.run(["node", "-e", js, os.path.join(ROOT, "www", "js", "meds.js"), json.dumps(d), json.dumps(m)],
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(json.loads(out.stdout or "null"), [0, 1], "the page's: " + out.stderr)
        db = dbm.connect()
        try:
            starts = sorted(x for e in med_reminders.feed_events(db, pid, False, date.today())[0] for x in e["lines"] if x.startswith("DTSTART"))
            self.assertEqual(starts, ["DTSTART;TZID=UTC:20310101T000000", "DTSTART;TZID=UTC:20310301T080000"])
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_the_days_between_the_times_it_was_taken(self):   # #1161
        """Started again after it stopped: the days between give no dose. Its schedule's counts don't take them as
        missed, the doses a day gives are none on them, the calendar feed starts its event on the day it was started
        again, and the visit summary lists it only while it's taken (not before a Started again to come)."""
        from datetime import date, datetime
        from server import med_log, med_reminders, profiles
        db = dbm.connect()
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = profiles.create_profile(db, "The days between (fictional)", owner_id=uid)
        db.close()
        p = f"/api/profiles/{pid}"
        r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2026-10-01", "status": "Active"})
        self.assertEqual(r.status_code, 201, r.text)
        key = r.json()["key"]
        r = self.c.post(p + "/medications/reminders", headers=H, json={"med": key, "times": ["21:00"], "days": ["mo", "tu", "we", "th", "fr", "sa", "su"],
                                                                        "start": "2026-10-01", "tz": "UTC"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-10-10"}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": key, "day": "2026-10-20"}).status_code, 200)
        d = self.c.get(p + "/data").json()
        (m,) = d["medications"]
        lines = [x for x in d["reminders"] if x["med"] == key]
        db = dbm.connect()
        try:
            events, _ = med_reminders.feed_events(db, pid, False, date(2026, 11, 20))
        finally:
            db.close()
        self.assertEqual([[x for x in e["lines"] if x.startswith("DTSTART")] for e in events], [["DTSTART;TZID=UTC:20261020T210000"]],
                         "the feed's event starts on the day it was started again, the time before over")
        self.assertEqual((medications.periods(m), medications.gaps(m)), ([("2026-10-01", "2026-10-10"), ("2026-10-20", None)], [("2026-10-11", "2026-10-19")]))
        gaps = medications.gaps(m)
        self.assertEqual([len(med_log.scheduled(lines, date(2026, 10, n), m.get("stop"), gaps)) for n in (10, 11, 19, 20)], [1, 0, 0, 1])
        days = [date(2026, 10, n) for n in range(1, 32)]
        n = med_log.schedule_counts(lines, [{"t": "2026-10-05T21:00", "status": "taken"}], days, datetime(2026, 10, 31, 22, 0), m.get("stop"), gaps)
        self.assertEqual((n["scheduled"], n["taken"]), (31 - 9, 1), "the nine days between aren't counted as missed")
        # a Started again to come: today falls between, so it's not current on the summary
        self.assertEqual(self.c.post(p + "/medications/stopped", headers=H, json={"key": key, "day": "2026-10-25"}).status_code, 200)
        self.assertEqual(self.c.post(p + "/medications/again", headers=H, json={"key": key, "day": "2099-01-01"}).status_code, 200)
        r = self.c.post(p + "/summary/preview", headers=H, json={"sections": ["medications"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("Calmora", json.dumps(r.json()), "not taken today")
        db = dbm.connect()
        try:
            (e,) = med_reminders.feed_events(db, pid, False, date(2026, 11, 20))[0]
            self.assertIn("DTSTART;TZID=UTC:20990101T210000", e["lines"], "the feed: from the day it's taken again")
            profiles.delete_profile(db, pid)
        finally:
            db.close()

    def test_a_rename_takes_what_hangs_on_its_medication(self):   # #921, #954
        """A rename groups a medication as it's shown (as before #921): it joins a medication of its new name, or
        leaves one it shared a key with. What hangs on a medication's key goes with it in the same save (#954): its
        reminders (and so the calendar feed's events) and the side effects linked to it by name go to the medication
        its newest listing is in now, and undoing the rename puts them back. Four renames, each undone:
        - Lisinopril renamed Zestril (#921's case): Zestril takes the reminder and the side effect, its fill (still
          "LISINOPRIL") a medication of fills alone; the feed still has the reminder.
        - Zestril, another clinic's listing of it, renamed Lisinopril: one medication, Zestril's reminder with it.
        - Fictorin 10 mg renamed Placebex (it and Fictorin 5 mg shared the key "fictorin", named for 10 mg, its newest
          listing): two medications, the reminder with Placebex, Fictorin 5 mg alone under "fictorin".
        - Lisinopril renamed Zestril, then back: the reminder back on Lisinopril, and Undo leaves it there."""
        from datetime import date
        from server import journal, med_reminders
        ALL = ["mo", "tu", "we", "th", "fr", "sa", "su"]

        def store(*rows, rx=()):
            db = dbm.connect()
            with dbm.transaction(db):
                iid = records.store(db, self.pid, {"events": [e for e, _ in rows] + list(rx), "details": {e["id"]: d for e, d in rows}}, "upload")
            db.close()
            return iid

        def remind(key):
            r = self.c.post(f"/api/profiles/{self.pid}/medications/reminders", headers=H,
                            json={"med": key, "times": ["08:00"], "days": ALL, "start": "2026-11-01", "tz": "America/New_York"})
            self.assertEqual(r.status_code, 201, r.text)

        def rename(title, new):
            eid = next(e["id"] for e in self.data()["events"] if e["k"] == "med" and e["title"] == title)
            r = self.c.post(f"/api/profiles/{self.pid}/edits", headers=H, json={"event": eid, "action": "rename", "title": new})
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]

        def undo(edit):
            self.assertEqual(self.c.delete(f"/api/profiles/{self.pid}/edits/{edit}", headers=H).status_code, 200)

        def state():
            d = self.data()
            db = dbm.connect()
            try:
                feed = len(med_reminders.feed_events(db, self.pid, False, date(2026, 11, 20))[0])
                side = [e["med"] for e in journal.listing(db, self.pid) if e.get("med")]
            finally:
                db.close()
            return (sorted((m["key"], m["name"], len(m["spans"]), len(m["fills"])) for m in d["medications"]),
                    sorted(r["med"] for r in d.get("reminders") or []), feed, side)

        def clean(*iids):
            db = dbm.connect()
            with dbm.transaction(db):
                for t in ("edits", "med_reminders", "journal", "med_entries"):
                    db.execute(f"DELETE FROM {t}")
                records.drop(db, self.pid, list(iids))
            db.close()

        # Lisinopril, with its pharmacy's fill, renamed Zestril
        iid = store(med("a", "2026-01-05T08:00:00", "Lisinopril 10 mg tablet", instructions="One tablet daily", status="Active"),
                    rx=[fill("f", "2026-01-06T12:00:00", "LISINOPRIL 10MG TAB")])
        try:
            remind("lisinopril")
            r = self.c.post(f"/api/profiles/{self.pid}/journal", headers=H,
                            json={"kind": "side_effect", "t": "2026-11-02", "title": "Dry cough", "severity": 3, "med": "Lisinopril 10 mg tablet"})
            self.assertEqual(r.status_code, 201, r.text)
            before = state()
            self.assertEqual(before, ([("lisinopril", "Lisinopril 10 mg tablet", 1, 1)], ["lisinopril"], 1, ["Lisinopril 10 mg tablet"]))
            edit = rename("Lisinopril 10 mg tablet", "Zestril 10 mg tablet")
            self.assertEqual(state(), ([("lisinopril", "LISINOPRIL 10MG TAB", 0, 1), ("zestril", "Zestril 10 mg tablet", 1, 0)], ["zestril"], 1,
                                       ["Zestril 10 mg tablet"]), "the reminder and the side effect with the renamed medication")
            undo(edit)
            self.assertEqual(state(), before, "undone: each where it was")
        finally:
            clean(iid)

        # another clinic's Zestril, renamed Lisinopril to make the two one
        iid = store(med("a", "2025-01-05T08:00:00", "Lisinopril 10 mg tablet", instructions="One tablet daily", status="Active"),
                    med("b", "2026-01-05T08:00:00", "Zestril 10 mg tablet", instructions="One tablet daily", status="Active"))
        try:
            remind("zestril")
            before = state()
            edit = rename("Zestril 10 mg tablet", "Lisinopril 10 mg tablet")
            self.assertEqual(state()[:3], ([("lisinopril", "Lisinopril 10 mg tablet", 1, 0)], ["lisinopril"], 1), "merged, the reminder with it")
            undo(edit)
            self.assertEqual(state(), before, "undone: two again, the reminder with Zestril")
        finally:
            clean(iid)

        # Fictorin 10 mg (another drug, listed by mistake under that name) renamed Placebex, to tell it from Fictorin 5 mg
        iid = store(med("a", "2026-01-10T08:00:00", "Fictorin 5 mg tablet", instructions="One daily", status="Active"),
                    med("b", "2026-03-01T08:00:00", "Fictorin 10 mg tablet", instructions="One daily", status="Active"))
        try:
            remind("fictorin")
            before = state()
            self.assertEqual(before[0], [("fictorin", "Fictorin 10 mg tablet", 2, 0)])
            edit = rename("Fictorin 10 mg tablet", "Placebex 10 mg tablet")
            self.assertEqual(state()[:3], ([("fictorin", "Fictorin 5 mg tablet", 1, 0), ("placebex", "Placebex 10 mg tablet", 1, 0)],
                                           ["placebex"], 1), "split, the reminder with the one it was set on, by its name")
            undo(edit)
            self.assertEqual(state(), before)
        finally:
            clean(iid)

        # (#1191) Zestril marked stopped, and Zestril hidden, renamed Lisinopril: the stop and the hiding go with it
        iid = store(med("a", "2025-01-10T08:00:00", "Zestril 10 mg tablet", instructions="One tablet daily", status="Active"))
        try:
            remind("zestril")
            r = self.c.post(f"/api/profiles/{self.pid}/medications/stopped", headers=H, json={"key": "zestril", "day": "2025-06-01", "reason": "cough"})
            self.assertEqual(r.status_code, 200, r.text)

            def taken():
                d = self.data()
                return ([(m["key"], m["stop"], m["spans"][-1].get("reason")) for m in d.get("medications") or []], [h["key"] for h in d.get("hiddenMeds") or []],
                        sorted((x["key"], x.get("stop")) for x in self.c.get(f"/api/profiles/{self.pid}/medications/entries").json()["entries"]))
            before = taken()
            self.assertEqual(before, ([("zestril", "2025-06-01", "cough")], [], [("zestril", "2025-06-01")]))
            edit = rename("Zestril 10 mg tablet", "Lisinopril 10 mg tablet")
            self.assertEqual(taken(), ([("lisinopril", "2025-06-01", "cough")], [], [("lisinopril", "2025-06-01")]), "still stopped, under its new key")
            self.assertEqual(sorted(r["med"] for r in self.data()["reminders"]), ["lisinopril"])
            undo(edit)
            self.assertEqual(taken(), before, "undone: the stop back on Zestril")
            r = self.c.put(f"/api/profiles/{self.pid}/medications/hidden", headers=H, json={"key": "zestril", "hidden": True})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(taken()[:2], ([], ["zestril"]))
            edit = rename("Zestril 10 mg tablet", "Lisinopril 10 mg tablet")
            self.assertEqual(taken()[:2], ([], ["lisinopril"]), "still hidden")
            undo(edit)
            self.assertEqual(taken()[:2], ([], ["zestril"]))
        finally:
            clean(iid)

        # renamed, then back
        iid = store(med("a", "2026-01-05T08:00:00", "Lisinopril 10 mg tablet", instructions="One tablet daily", status="Active"))
        try:
            remind("lisinopril")
            before = state()
            rename("Lisinopril 10 mg tablet", "Zestril 10 mg tablet")
            self.assertEqual(state()[1], ["zestril"])
            edit = rename("Zestril 10 mg tablet", "Lisinopril 10 mg tablet")
            self.assertEqual(state(), before, "named as it was: the reminder back")
            undo(edit)
            self.assertEqual(state(), before, "and its undoing leaves it so")
        finally:
            clean(iid)

    def test_a_dose_of_a_removed_medicine_keeps_its_name_when_changed(self):
        url = f"/api/profiles/{self.pid}/medications"
        r = self.c.post(url + "/own", headers=H, json={"name": "Pretendium", "start": "2026-01-01"})
        self.assertEqual(r.status_code, 201, r.text)
        own = next(x for x in self.c.get(url + "/entries").json()["entries"] if x["name"] == "Pretendium")
        try:
            r = self.c.post(url + "/doses", headers=H, json={"med": own["key"], "t": "2026-04-01T08:00", "status": "taken"})
            self.assertEqual(r.status_code, 201, r.text)
            did = r.json()["id"]
            r = self.c.delete(f"{url}/own/{own['id']}", headers=H)
            self.assertEqual(r.status_code, 200, r.text)
            for t in ("2026-04-01T09:00", "2026-04-01T10:00"):
                r = self.c.put(f"{url}/doses/{did}", headers=H, json={"med": own["key"], "t": t, "status": "late"})
                self.assertEqual(r.status_code, 200, r.text)
                dose = r.json()["doses"][0]
                self.assertEqual((dose["med"], dose["name"], dose["t"]), (own["key"], "Pretendium", t))
        finally:
            db = dbm.connect()
            with dbm.transaction(db):
                for t in ("med_doses", "med_entries"):
                    db.execute(f"DELETE FROM {t}")
            db.close()

    def test_a_rename_takes_its_supply_settings(self):   # refill 3 (#1667), beside test_a_rename_takes_what_hangs_on_its_medication
        """A medication's supply settings (med_supply) go with its key as its reminders do (#954): renamed, they're the
        new name's; undone, back. Renamed into a medication with its own, both stay where they were. Undone after a row
        was set on the old key since, the moved one stays where it went."""
        from server import med_supply
        db = dbm.connect()
        robin = {"id": db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0], "username": "robin"}
        db.close()

        def store(*rows, rx=()):
            db = dbm.connect()
            with dbm.transaction(db):
                iid = records.store(db, self.pid, {"events": [e for e, _ in rows] + list(rx), "details": {e["id"]: d for e, d in rows}}, "upload")
            db.close()
            return iid

        def rename(title, new):
            eid = next(e["id"] for e in self.data()["events"] if e["k"] == "med" and e["title"] == title)
            r = self.c.post(f"/api/profiles/{self.pid}/edits", headers=H, json={"event": eid, "action": "rename", "title": new})
            self.assertEqual(r.status_code, 201, r.text)
            return r.json()["id"]

        def undo(edit):
            self.assertEqual(self.c.delete(f"/api/profiles/{self.pid}/edits/{edit}", headers=H).status_code, 200)

        def supply(key, days):
            db = dbm.connect()
            with dbm.transaction(db):
                med_supply.put(db, self.pid, robin, med_supply.clean({"med": key, "usual_days": days}))
            db.close()

        def state():
            db = dbm.connect()
            try:
                kept = sorted((x["med"], x["usual_days"]) for x in med_supply.listing(db, self.pid))
            finally:
                db.close()
            self.assertEqual(sorted((x["med"], x["usual_days"]) for x in self.data().get("supply") or []), kept, "the records carry them as kept")
            return kept

        def clean(*iids):
            db = dbm.connect()
            with dbm.transaction(db):
                for t in ("edits", "med_supply"):
                    db.execute(f"DELETE FROM {t}")
                records.drop(db, self.pid, list(iids))
            db.close()

        # Lisinopril, with its pharmacy's fill, renamed Zestril: its supply settings with it; undone, back
        iid = store(med("a", "2026-01-05T08:00:00", "Lisinopril 10 mg tablet", instructions="One tablet daily", status="Active"),
                    rx=[fill("f", "2026-01-06T12:00:00", "LISINOPRIL 10MG TAB")])
        try:
            supply("lisinopril", 30)
            edit = rename("Lisinopril 10 mg tablet", "Zestril 10 mg tablet")
            self.assertEqual(state(), [("zestril", 30)])
            undo(edit)
            self.assertEqual(state(), [("lisinopril", 30)])
            # renamed again, then a row set on what's left under the old key (the fill alone): undone, the moved one stays
            edit = rename("Lisinopril 10 mg tablet", "Zestril 10 mg tablet")
            supply("lisinopril", 90)
            undo(edit)
            self.assertEqual(state(), [("lisinopril", 90), ("zestril", 30)])
        finally:
            clean(iid)

        # another clinic's Zestril renamed Lisinopril: one medication, and Lisinopril keeps its own
        iid = store(med("a", "2025-01-05T08:00:00", "Lisinopril 10 mg tablet", instructions="One tablet daily", status="Active"),
                    med("b", "2026-01-05T08:00:00", "Zestril 10 mg tablet", instructions="One tablet daily", status="Active"))
        try:
            supply("lisinopril", 30)
            supply("zestril", 45)
            edit = rename("Zestril 10 mg tablet", "Lisinopril 10 mg tablet")
            self.assertEqual(state(), [("lisinopril", 30), ("zestril", 45)], "the one it joins keeps its own")
            undo(edit)
            self.assertEqual(state(), [("lisinopril", 30), ("zestril", 45)])
        finally:
            clean(iid)

    def test_chained_renames_and_swap_undo(self):   # #1942
        """Two listings retitled together keep one row per key for both med_entries and med_supply:
        - A chain into a key that already has its own row (A->B, B->C with C staying) leaves every row where it is,
          never putting A and B on the same key.
        - A chain into a free key (A->B, B->C) moves both, and back() puts both back.
        - A swap (A->B, B->A) swaps both, and back() puts both back instead of leaving them swapped."""
        from server import med_supply
        db = dbm.connect()
        self.addCleanup(db.close)
        robin = {"id": db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0], "username": "robin"}

        def reset():
            with dbm.transaction(db):
                for t in ("med_entries", "med_supply"):
                    db.execute(f"DELETE FROM {t} WHERE profile_id=?", (self.pid,))

        def seed(entries, supplies):
            reset()
            eids, sids = {}, {}
            with dbm.transaction(db):
                for key, reason in entries:
                    eids[key] = db.execute(
                        "INSERT INTO med_entries(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                        (self.pid, medications._enc({"key": key, "own": False, "reason": reason}), robin["id"], robin["username"], 1)
                    ).lastrowid
                for key, days in supplies:
                    sids[key] = med_supply.put(db, self.pid, robin, med_supply.clean({"med": key, "usual_days": days}))
            return eids, sids

        def state():
            entries = sorted((b["key"], b["reason"]) for _, b in medications._rows(db, self.pid) if not b.get("own"))
            supplies = sorted((b["med"], b["usual_days"]) for _, b in med_supply._rows(db, self.pid))
            return entries, supplies

        try:
            # 1. Chained rename into an occupied key (A -> B, B -> C, C stays): nothing moves, no duplicate key
            seed([("a", "ra"), ("b", "rb"), ("c", "rc")], [("a", 10), ("b", 20), ("c", 30)])
            before = state()
            with dbm.transaction(db):
                moved = medications._move(db, self.pid, {"a": {"key": "b"}, "b": {"key": "c"}}, names=False)
            self.assertEqual(moved, {})
            self.assertEqual(state(), before, "neither A nor B moves when C is taken")

            # 2. Chained rename into a free key (A -> B, B -> C): both move, and undo puts both back
            seed([("a", "ra"), ("b", "rb")], [("a", 10), ("b", 20)])
            before = state()
            with dbm.transaction(db):
                moved = medications._move(db, self.pid, {"a": {"key": "b"}, "b": {"key": "c"}}, names=False)
            self.assertEqual(state(), ([("b", "ra"), ("c", "rb")], [("b", 10), ("c", 20)]))
            with dbm.transaction(db):
                n = medications.back(db, self.pid, moved)
            self.assertEqual(n, 4)
            self.assertEqual(state(), before, "undone: both back on A and B")

            # 3. Swap (A -> B, B -> A): both swap, and undo puts both back
            seed([("a", "ra"), ("b", "rb")], [("a", 10), ("b", 20)])
            before = state()
            with dbm.transaction(db):
                moved = medications._move(db, self.pid, {"a": {"key": "b"}, "b": {"key": "a"}}, names=False)
            self.assertEqual(state(), ([("a", "rb"), ("b", "ra")], [("a", 20), ("b", 10)]))
            with dbm.transaction(db):
                n = medications.back(db, self.pid, moved)
            self.assertEqual(n, 4)
            self.assertEqual(state(), before, "swap undone: both back where they started")

            # 4. Partial swap undo when one key was taken since: neither collides
            eids, sids = seed([("a", "ra"), ("b", "rb")], [("a", 10), ("b", 20)])
            with dbm.transaction(db):
                moved = medications._move(db, self.pid, {"a": {"key": "b"}, "b": {"key": "a"}}, names=False)
                db.execute("UPDATE med_entries SET body=? WHERE id=?", (medications._enc({"key": "x", "own": False, "reason": "rb"}), eids["b"]))
                db.execute("INSERT INTO med_entries(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, ?)",
                           (self.pid, medications._enc({"key": "a", "own": False, "reason": "new"}), robin["id"], robin["username"], 1))
                db.execute("UPDATE med_supply SET body=? WHERE id=?", (med_supply._enc(med_supply.clean({"med": "x", "usual_days": 20})), sids["b"]))
                med_supply.put(db, self.pid, robin, med_supply.clean({"med": "a", "usual_days": 99}))
            after = state()
            with dbm.transaction(db):
                n = medications.back(db, self.pid, moved)
            self.assertEqual(n, 0)
            self.assertEqual(state(), after)
        finally:
            reset()

    def test_a_save_from_an_older_page_is_refused(self):   # #1563
        """A medication of your own and your change to one of the records are listed with their version (own.rev,
        change.rev; one of the records not changed yet has none, sent as ""): Edit's save, and Put back as listed, sent
        with the one its page read (was) are refused (409, in a sentence) once someone has saved it since (Stopped taking
        included), as is one sent with none, and change nothing; with the one it has now they save"""
        from server import profiles
        db = dbm.connect()
        pid = profiles.create_profile(db, "Older page (fictional)", owner_id=db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0])
        with dbm.transaction(db):
            records.store(db, pid, records_of(med("a", "2026-03-01T08:00:00", "Fictorin 5 mg tablet", instructions="Once daily", status="Active")),
                          "connection:9", fmt="fhir")
        db.close()
        p = f"/api/profiles/{pid}"
        meds = lambda: {m["name"]: m for m in self.c.get(p + "/data").json()["medications"]}
        refused = lambda r: (r.status_code, r.json().get("detail", "").startswith("Someone changed this since you opened it: "))
        try:
            # your own: Edit from a page read before someone's save
            r = self.c.post(p + "/medications/own", headers=H, json={"name": "Calmora", "dose": "1 tablet", "start": "2026-10-01", "status": "Active"})
            self.assertEqual(r.status_code, 201, r.text)
            eid, url = r.json()["id"], f"{p}/medications/own/{r.json()['id']}"
            old = meds()["Calmora"]["own"]
            self.assertRegex(old["rev"], r"^[0-9a-f]{20}$")
            fields = {"name": "Calmora", "dose": "1 tablet", "start": "2026-10-01", "status": "Active"}
            r = self.c.put(url, headers=H, json={**fields, "dose": "2 tablets", "was": old["rev"]})
            self.assertEqual(r.status_code, 200, r.text)
            now = meds()["Calmora"]["own"]
            self.assertNotEqual(now["rev"], old["rev"], "another version")
            for body in ({**fields, "note": "Typed on the older page", "was": old["rev"]}, {**fields, "note": "Typed on the older page"}):
                self.assertEqual(refused(self.c.put(url, headers=H, json=body)), (409, True), body)
                self.assertEqual(meds()["Calmora"]["own"], now, "unchanged")
            r = self.c.put(url, headers=H, json={**fields, "dose": "2 tablets", "note": "Read again", "was": now["rev"]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((meds()["Calmora"]["own"]["dose"], meds()["Calmora"]["own"]["note"]), ("2 tablets", "Read again"))
            self.assertEqual(self.c.put(f"{p}/medications/own/{eid + 999}", headers=H, json={**fields, "was": now["rev"]}).status_code, 404)

            # one of the records: none changed yet ("" read), then someone's change, then Stopped taking
            fic = meds()["Fictorin 5 mg tablet"]
            self.assertNotIn("change", fic)
            listed = {"name": "Fictorin 5 mg tablet", "start": "2026-03-01", "dose": "Once daily", "status": "Active"}   # as the records say
            r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], **listed, "dose": "Twice daily", "was": ""})
            self.assertEqual(r.status_code, 200, r.text)
            ch = meds()["Fictorin 5 mg tablet"]["change"]
            self.assertRegex(ch["rev"], r"^[0-9a-f]{20}$")
            for was in ("", None):   # read before any change; none sent
                body = {"key": fic["key"], **listed, "dose": "Three times daily", **({} if was is None else {"was": was})}
                self.assertEqual(refused(self.c.put(p + "/medications/listed", headers=H, json=body)), (409, True), was)
                self.assertEqual(meds()["Fictorin 5 mg tablet"]["change"], ch, "unchanged")
            r = self.c.post(p + "/medications/stopped", headers=H, json={"key": fic["key"], "day": "2026-11-01", "reason": "Fictional"})
            self.assertEqual(r.status_code, 200, r.text)
            stopped = meds()["Fictorin 5 mg tablet"]["change"]
            self.assertNotEqual(stopped["rev"], ch["rev"], "Stopped taking: another version")
            r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], **listed, "was": ch["rev"]})   # Put back as listed, read before it
            self.assertEqual(refused(r), (409, True), r.text)
            self.assertEqual(meds()["Fictorin 5 mg tablet"]["change"], stopped, "unchanged")
            r = self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], **listed, "was": stopped["rev"]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("change", meds()["Fictorin 5 mg tablet"], "put back as listed")
            self.assertEqual(refused(self.c.put(p + "/medications/listed", headers=H, json={"key": fic["key"], **listed, "dose": "x", "was": stopped["rev"]})),
                             (409, True), "its change gone since: the one read refused")
            self.assertEqual(self.c.put(p + "/medications/listed", headers=H, json={"key": "no such", "dose": "x", "was": ""}).status_code, 404)
        finally:
            db = dbm.connect()
            try:
                profiles.delete_profile(db, pid)
            finally:
                db.close()


class Fhir(unittest.TestCase):
    def test_prescriber_end_and_rxnorm(self):
        bundle = {"resourceType": "Bundle", "type": "collection", "entry": [
            {"resource": {"resourceType": "Practitioner", "id": "pr1", "name": [{"given": ["Rowan"], "family": "Vale", "prefix": ["Dr."]}]}},
            {"resource": {"resourceType": "MedicationRequest", "id": "mr1", "status": "active", "intent": "order",
                          "authoredOn": "2025-02-03", "requester": {"reference": "Practitioner/pr1"},
                          "medicationCodeableConcept": {"text": "Fictorin 5 mg tablet", "coding": [
                              {"system": "http://www.nlm.nih.gov/research/umls/rxnorm", "code": "9990001"}]},
                          "dosageInstruction": [{"text": "Take 1 tablet daily"}]}},
            {"resource": {"resourceType": "MedicationStatement", "id": "ms1", "status": "completed",
                          "effectivePeriod": {"start": "2024-01-01", "end": "2024-03-01"},
                          "medicationCodeableConcept": {"text": "Examplomab 10 mg"}}},
        ]}
        folder = os.path.join(TMP, "fhir-in")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "bundle.json"), "w", encoding="utf-8") as f:
            json.dump(bundle, f)
        data = fhir.parse({"bundle.json": os.path.join(folder, "bundle.json")})["data"]
        details = {str(k): v for k, v in data["details"].items()}
        meds = {e["title"]: details[str(e["id"])] for e in data["events"] if e["k"] == "med"}
        self.assertEqual({k: meds["Fictorin 5 mg tablet"].get(k) for k in ("prescriber", "rxnorm", "end")},
                         {"prescriber": "Dr. Rowan Vale", "rxnorm": "9990001", "end": None})
        self.assertTrue(str(meds["Examplomab 10 mg"].get("end", "")).startswith("2024-03-01"), meds["Examplomab 10 mg"])
        self.assertNotIn("prescriber", meds["Examplomab 10 mg"])
        (m,) = [m for m in medications.history({**data, "details": details}) if m["key"] == "examplomab"]
        self.assertEqual((m["spans"][0]["to"], m["stop"]), ("2024-03-01", "2024-03-01"))


class Page(unittest.TestCase):
    """The Medications tab and a medication's drawer as drawn, in node over a small document (tests/pagejs.py DOM_PAGE)."""
    FILES = ["util.js", "dates.js", "util-app.js", "meds.js", "medications.js"]
    PRE = """
N.prototype.getBoundingClientRect = () => ({width: 0});
var state = {preset: "all", from: 0, to: 0, cats: new Set()}, MILESTONES = [], PROFILE = {id: 1}, DOSES = [], JOURNAL = [], EVENTS = [], byId = new Map(), DAY = 864e5;
var drawerHeld = () => false, BODY = new N("div"), drawer = new N("aside"); document.body.append(BODY, drawer);
{ const v = new N("div"); v.id = "view-medications"; document.body.append(v); }
$ = s => document.querySelector(s); var drawerHead = () => { BODY.replaceChildren(); return BODY; }, showDrawer = () => {}, renderTimeline = () => {}, drawerFacts = () => null, dosesOf = () => [];
var ckSoloRO = {observe() {}}, ckSpanStrip = () => new N("i"), ckMonth = t => "M" + t, medMineSection = () => [], supplyPart = () => [el("div", {class: "sect", text: "Supply"})], medLogSection = () => [];
var hideTip = () => {}, ckK = () => 1, doseCounts = () => ({}), canEdit = () => false, shownTabs = () => [], tabHead = () => {}, todayDoses = () => null, supplyCard = () => null, supplyEst = () => null, supplyCurrentSays = () => "", medAddBtn = () => null, medHiddenCard = () => null, importName = () => "";
"""

    def run_js(self, expr, m):
        from pagejs import DOM_PAGE, page_js
        return page_js(f"DATA.medications = {json.dumps([m])}, medsLoad(), drawMedLane = () => {{}}, {expr}", self.FILES, DOM_PAGE + self.PRE)

    M = {"name": "Fictorin", "key": "fictorin", "rxnorm": [], "changes": [], "start": "2025-01-05", "stop": None,
         "spans": [{"from": "2025-01-05", "to": None, "open": True, "stopped": False, "dose": "", "title": "Fictorin", "status": "active", "sources": ["A"], "ids": [1], "lead": True}],
         "fills": [{"t": "2025-01-06", "id": 2, "title": "Fictorin", "pharmacy": "", "supply": 30}, {"t": "2025-02-07", "id": 3, "title": "Fictorin 5 mg", "pharmacy": "", "supply": 60}]}

    def test_the_drawer_lists_the_newest_fill_first_its_date_seen_once(self):
        rows, heads = self.run_js("""openMedication(MEDS[0]), [BODY.querySelectorAll("ul.medfills > li").map(li => { const r = li.querySelector(".r");
            return [li.querySelector(".n").textContent, r.querySelector(".vh").textContent, r.childNodes.filter(n => n.nodeType === 3).map(n => n.textContent).join("")]; }),
            BODY.querySelectorAll(".sect").map(x => x.textContent)]""", self.M)
        self.assertEqual([[r[0], r[2]] for r in rows], [["Fictorin 5 mg", " 60 days\u2019 supply"], ["30 days\u2019 supply", ""]])
        self.assertTrue(all("2025" in r[1] for r in rows), rows)
        self.assertLess(heads.index("Supply"), heads.index("Pharmacy fills"))

    def test_the_six_months_strips_have_a_key(self):
        said = self.run_js("""renderMedications(), $("#medCurrent .about-words").textContent""", self.M)
        for words in ("bar for each listing", "triangle under it for each pharmacy fill", "each dose logged, shorter for one skipped"):
            self.assertIn(words, said)


if __name__ == "__main__":
    unittest.main()
