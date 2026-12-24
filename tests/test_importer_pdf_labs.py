#!/usr/bin/env python3
"""PDF lab report importer (issue #95): server/importers/pdf_labs.py and its layouts in server/importers/pdf_layouts/.

The fixtures are fictional Quest-like and Labcorp-like reports written by tests/fixtures/importers/pdf-labs/generate.py,
whose tables are the source of truth here: every value, unit, range and flag printed in the PDF must come back.

  python3 tests/test_importer_pdf_labs.py
"""
import hashlib, os, re, shutil, sys, tempfile, types, unittest, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from server import importers as reg   # noqa: E402
from server.importers import pdf_labs, pdf_layouts   # noqa: E402

BASE = os.path.join(ROOT, "tests", "fixtures", "importers", "pdf-labs")
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
gen = types.ModuleType("pdf_fixture_generator")   # run from source: no __pycache__ among the fixtures
gen.__file__ = os.path.join(BASE, "generate.py")
with open(gen.__file__, encoding="utf-8") as _f:
    exec(compile(_f.read(), gen.__file__, "exec"), gen.__dict__)


def rows_of(out):
    """{(order, test): [name, value, unit, range, flag]} from the labitems."""
    d = out["data"]
    return {(e["title"], r[0]): r for e in d["events"] if e["k"] == "labitem" for r in d["details"][e["id"]]["rows"]}


_STREAM = re.compile(rb"stream\n(.*?)\nendstream", re.S)


def pdf_content(raw):
    """What a fixture PDF holds, whatever zlib compressed it: its objects with every stream decompressed, and without
    the stream lengths and byte offsets that depend on how well the streams compressed (zlib builds differ)."""
    parts = _STREAM.split(raw)   # [text, stream, text, stream, ..., text]
    out = []
    for i, part in enumerate(parts):
        if i % 2:
            out.append(zlib.decompress(part))
        else:
            part = re.sub(rb"/Length \d+", b"/Length ?", part)
            part = re.sub(rb"xref\n.*?trailer", b"xref ? trailer", part, flags=re.S)
            out.append(re.sub(rb"startxref\n\d+", b"startxref ?", part))
    return out


class Base(unittest.TestCase):
    def setUp(self):
        pdf_labs._cache.clear()
        self.tmp = tempfile.mkdtemp(prefix="sanguity-pdf-labs-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def pdf(self, name, pages=None, image=None):
        path = os.path.join(self.tmp, name)
        gen.write(path, pages or [], image=image)
        return path

    def run_files(self, **named):
        return reg.run({rel: path for rel, path in named.items()})


class Reports(Base):
    def test_quest_every_row_matches_the_pdf(self):
        out = reg.run(reg.files_in(os.path.join(BASE, "quest")))
        self.assertEqual(out["importer"], "pdf-labs")
        self.assertEqual(out["warnings"], [])
        got, want, panel = rows_of(out), {}, ""
        for r in gen.QUEST_ROWS:
            if r == "PAGE":
                continue
            if r[1] is None:
                panel = r[0]
                continue
            name, value, flag, rng, unit = r
            order = name if name in gen.QUEST_LONE else panel
            want[(order, name)] = [name, value, unit.replace(" (calc)", ""), rng, flag]
        self.assertEqual(got, want)
        self.assertEqual(len(got), 27)
        d = out["data"]
        item = next(e for e in d["events"] if e["title"] == "COMPREHENSIVE METABOLIC PANEL")
        det = d["details"][item["id"]]
        self.assertEqual(item["t"], "2026-03-14T08:32:00-04:00")   # EDT kept as an offset
        self.assertEqual((det["provider"], det["specimen"], det["lab"]), ("LIN, AVERY", "ZX918273A", "Quest Diagnostics"))
        self.assertEqual(item["key"], "pdf-labs:quest:ZX918273A|comprehensive metabolic panel")
        self.assertEqual(item["abn"], 2)
        labs = {s["name"]: s for s in d["labs"]}
        self.assertEqual(labs["Creatinine"]["pts"], [["2026-03-14T08:32:00-04:00", 1.32, 0.5, 1.05, "H", "1.32", "Quest"]])
        self.assertEqual(labs["Creatinine"]["key"], "loinc:2160-0")
        self.assertEqual(labs["BUN"]["pts"][0][1:4], [14, 7, 25])       # "UREA NITROGEN (BUN)", by lab-aliases.json
        self.assertEqual(labs["EGFR"]["pts"][0][1:5] + labs["EGFR"]["pts"][0][7:], [47, 60, None, "L"])   # "> OR = 60", 60 kept in it
        self.assertEqual(labs["TSH"]["pts"][0][1:6], [0.01, 0.4, 4.5, "L", "<0.01"])
        self.assertEqual(labs["HEPATITIS C ANTIBODY"]["txt"], [["2026-03-14T08:32:00-04:00", "NON-REACTIVE"]])
        day = next(e for e in d["events"] if e["k"] == "lab")
        self.assertEqual((day["title"], day["key"], day["abn"]), ("27 lab results", "pdf-labs:labday:2026-03-14", 6))
        doc = next(e for e in d["events"] if e["k"] == "document")
        self.assertEqual(d["details"][doc["id"]], {"type": "file", "url": "quest-report.pdf", "ext": "pdf"})
        with open(os.path.join(BASE, "quest", "quest-report.pdf"), "rb") as f:
            self.assertEqual(doc["key"], "pdf-labs:file:" + hashlib.sha256(f.read()).hexdigest()[:16])

    def test_labcorp_every_row_matches_the_pdf(self):
        out = reg.run(reg.files_in(os.path.join(BASE, "labcorp")))
        self.assertEqual((out["importer"], out["warnings"]), ("pdf-labs", []))
        got, want, panel = rows_of(out), {}, ""
        for r in gen.LABCORP_ROWS:
            if r == "PAGE":
                continue
            if r[1] is None:
                panel = r[0]
                continue
            name, value, flag, unit, rng = r
            want[(panel, name)] = [name, value, unit, rng, flag]
        self.assertEqual(got, want)
        self.assertEqual(len(got), 21)
        d = out["data"]
        labs = {s["name"]: s for s in d["labs"]}
        self.assertEqual(labs["RBC"]["pts"], [["2026-05-02T07:45:00-05:00", 4.09, 4.14, 5.8, "L", "4.09", "Labcorp"]])
        self.assertEqual(labs["Glucose, Blood"]["pts"][0][4], "H")   # "High"
        self.assertEqual(labs["Neutrophils"]["pts"][0][2:4], [None, None])   # "Not Estab."
        self.assertEqual(labs["Platelet Count"]["key"], "loinc:777-3")   # "Platelets"
        item = next(e for e in d["events"] if e["title"] == "Lipid Panel")
        self.assertEqual(d["details"][item["id"]]["provider"], "P SALAZAR")
        self.assertEqual(item["key"], "pdf-labs:labcorp:126-418-2290-0|lipid panel")

    def test_the_same_upload_parses_the_same(self):
        a = pdf_labs.parse(reg.files_in(os.path.join(BASE, "quest")))
        pdf_labs._cache.clear()
        b = pdf_labs.parse(reg.files_in(os.path.join(BASE, "quest")))
        self.assertEqual(a, b)

    def test_both_labs_in_one_upload(self):
        files = {"q.pdf": os.path.join(BASE, "quest", "quest-report.pdf"),
                 "l.pdf": os.path.join(BASE, "labcorp", "labcorp-report.pdf"),
                 "copy/q.pdf": os.path.join(BASE, "quest", "quest-report.pdf")}
        out = reg.run(files)
        self.assertEqual(reg.check({"data": out["data"], "warnings": out["warnings"]}, files), [])
        self.assertEqual(out["warnings"], ["q.pdf is the same file as copy/q.pdf and was read once."])
        self.assertEqual(len(rows_of(out)), 48)
        self.assertEqual(len([e for e in out["data"]["events"] if e["k"] == "lab"]), 2)
        hgb = next(s for s in out["data"]["labs"] if s["name"] == "Hemoglobin")
        self.assertEqual([p[6] for p in hgb["pts"]], ["Quest", "Labcorp"])

    def test_a_flag_that_says_no_way_is_kept(self):
        """A report's own flag comes first (#752): a printed "A", "AA", "Abnormal" or "Critical" that doesn't say which way
        is placed by the range (the one rule) where it can be, and kept on the point as "A" where it can't (a value inside
        its printed range, or with none printed), as the drawer's row says it; before, it was kept with no flag, so Labs,
        the heatmap, the summary and share links never said it, and since #782 the drawer, which reads Labs' flag, didn't
        either."""
        quest = self.pdf("quest.pdf", gen.quest([("FLAGS PANEL (FICTIONAL)", None), ("RDW", "13.1", "A", "11.0-15.0", "%"),
                                                 ("MCH", "35.0", "A", "27.0-33.0", "pg"), ("FIBRINOGEN", "300", "AA", "", "mg/dL"),
                                                 ("MPV", "9.9", "", "7.5-12.5", "fL"), ("UREA NITROGEN (BUN)", "30", "H", "7-25", "mg/dL")]))
        out = self.run_files(**{"quest.pdf": quest})
        self.assertEqual(out["warnings"], [])
        labs = {s["name"]: s["pts"][0][1:5] for s in out["data"]["labs"]}
        self.assertEqual(labs, {"RDW": [13.1, 11.0, 15.0, "A"], "MCH": [35.0, 27.0, 33.0, "H"], "Fibrinogen": [300, None, None, "AA"],   # (owner OK 2026-12-24)
                                "MPV": [9.9, 7.5, 12.5, ""], "BUN": [30, 7, 25, "H"]})
        self.assertEqual({r[0]: r[4] for r in rows_of(out).values()}, {"RDW": "A", "MCH": "A", "FIBRINOGEN": "AA", "MPV": "", "UREA NITROGEN (BUN)": "H"},
                         "the rows keep the flags as printed")
        pdf_labs._cache.clear()
        crit = self.pdf("quest2.pdf", gen.quest([("FLAGS PANEL (FICTIONAL)", None), ("RDW", "19.1", "HH", "11.0-15.0", "%")]))
        self.assertEqual(self.run_files(**{"quest2.pdf": crit})["data"]["labs"][0]["pts"][0][4], "HH", "critically high kept on the point")
        pdf_labs._cache.clear()
        lab = self.pdf("labcorp.pdf", gen.labcorp([("Flags Panel (Fictional)", None), ("Neutrophils", "58", "Abnormal", "%", "40-74"),
                                                   ("Basophils", "3", "Abnormal", "%", "0-2"), ("Eosinophils", "2", "Critical", "%", "Not Estab.")]))
        labs = {s["name"]: s["pts"][0][1:5] for s in self.run_files(**{"labcorp.pdf": lab})["data"]["labs"]}
        self.assertEqual(labs, {"Neutrophils": [58, 40, 74, "A"], "Basophils": [3, 0, 2, "H"], "Eosinophils": [2, None, None, "AA"]})   # (owner OK 2026-12-24)


class Whose(unittest.TestCase):
    def test_each_patient_a_file_names(self):
        """Every name printed as the patient's, each with its own birth date; not a comment that starts the same way."""
        from server.importers import common

        def heard(*pages):
            with common.whose_heard() as whom:
                with mock.patch.object(pdf_labs, "_lines", lambda p: p):   # weakened: a page's lines, given here instead of drawn in a PDF
                    pdf_labs._whose(pages)
            return whom
        self.assertEqual(heard(["Patient: ROE, ANN  DOB: 01/02/1950", "GLUCOSE 88"], ["Patient: ROE, BOB  DOB: 03/04/1960"]),
                         [("ROE, ANN", "1950-01-02"), ("ROE, BOB", "1960-03-04")])
        self.assertEqual(heard(["DOB: 01/02/1950", "Patient: ROE, ANN"]), [("ROE, ANN", "1950-01-02")])
        self.assertEqual(heard(["Comment", "Patient: fasting status unknown", "DOB: 01/02/1950"]), [("", "1950-01-02")])


class NotBlood(Base):
    """A result in a urinalysis, or another panel of what isn't blood, is charted by its test's name and what it was
    measured in, never with the blood test of the same name: a printed panel is all that tells them apart, as a PDF has
    no codes."""
    def test_a_urinalysis_keeps_its_own_charts(self):
        q = self.pdf("q.pdf", gen.quest([("COMPREHENSIVE METABOLIC PANEL", None), ("GLUCOSE", "88", "", "65-99", "mg/dL"), ("CREATININE", "0.90", "", "0.50-1.05", "mg/dL"),
                                         ("URINALYSIS, COMPLETE", None), ("GLUCOSE", "3+", "A", "NEGATIVE", ""), ("KETONES", "NEGATIVE", "", "NEGATIVE", ""),
                                         ("MICROALBUMIN, RANDOM URINE", None), ("CREATININE", "110", "", "20-275", "mg/dL"),
                                         ("CREATININE CLEARANCE, URINE AND SERUM", None), ("CREATININE", "0.91", "", "0.50-1.05", "mg/dL")]))
        labs = {s["name"]: s for s in self.run_files(**{"q.pdf": q})["data"]["labs"]}
        self.assertEqual({n: ([p[1] for p in s["pts"]], [t[1] for t in s["txt"]]) for n, s in labs.items()},
                         {"Glucose, Blood": ([88], []), "Glucose (urine)": ([], ["3+"]), "KETONES": ([], ["NEGATIVE"]),
                          "Creatinine": ([0.9, 0.91], []), "Creatinine (urine)": ([110], [])})
        self.assertEqual({n: s["key"] for n, s in labs.items() if "loinc" in s}, {"Glucose, Blood": "loinc:2345-7", "Creatinine": "loinc:2160-0"})
        self.assertEqual(labs["Creatinine (urine)"]["key"], "pdf-labs:creatinine (urine)|mg/dL")


class NeverGuess(Base):
    def test_a_value_read_by_the_one_reader_of_a_number(self):
        """#870: a report's value is read by common.value_number and its range by common.range_text, each with the decimal
        mark its layout says its lab writes (DECIMAL_COMMA). Quest and Labcorp are US labs, so "1,250" is 1250 (a B12 or
        a ferritin over 1,000 is common) and "0,500" isn't read, a value kept as text and a range not used for the flag,
        which the upload says; "0,05" and "4,5" (a comma that can't group thousands), "=<5", Quest's "> OR = 60" and
        scientific notation ("1.2E-3", a range "4.0E-2") are read. A layout whose lab doesn't say reads as a source that
        doesn't (#859): "0,500" is 0.5 and "1,250" isn't read. The layouts' own reader read "0,500" as 500 (Troponin I ▲
        High) whatever the lab, and "0,05", "4,5", "=<5", "> OR = 60" and "1.2E-3" weren't values, so their rows were
        left out."""
        rows = [("COMMAS (FICTIONAL)", None), ("TROPONIN I", "0,500", "", "<0.040", "ng/mL"), ("CREATININE", "0,05", "", "0.60-1.30", "mg/dL"),
                ("PLATELET COUNT", "1,250", "", "140-400", "Thousand/uL"), ("WHITE BLOOD CELL COUNT", "12,500", "", "3.8-10.8", "Thousand/uL"),
                ("POTASSIUM", "4,5", "", "3.5-5.3", "mmol/L"), ("C-REACTIVE PROTEIN", "=<5", "", "<8.0", "mg/L"),
                ("EGFR", "> OR = 60", "", "> OR = 60", "mL/min/1.73m2"), ("LIPASE", "5", "", "<0,500", "U/L")]
        quest = self.pdf("quest.pdf", gen.quest(rows))
        out = self.run_files(**{"quest.pdf": quest})
        self.assertEqual(out["warnings"], ["quest.pdf: 1 value couldn't be read as a number, so it was kept as text, not charted: TROPONIN I ('0,500').",
                                           "quest.pdf: 1 range couldn't be read, so it isn't used for the flag: LIPASE ('<0,500')."])
        said = lambda out: {s["name"]: [p[1:6] for p in s["pts"]] + [t[1] for t in s["txt"]] for s in out["data"]["labs"]}   # noqa: E731
        self.assertEqual(said(out), {"TROPONIN I": ["0,500"], "Creatinine": [[0.05, 0.6, 1.3, "L", "0,05"]],
                                     "Platelet Count": [[1250, 140, 400, "H", "1,250"]], "WBC": [[12500, 3.8, 10.8, "H", "12,500"]],
                                     "Potassium, Blood": [[4.5, 3.5, 5.3, "", "4,5"]], "CRP": [[5, None, 8.0, "", "=<5"]],
                                     "EGFR": [[60, 60, None, "", "> OR = 60"]], "Lipase": [[5, None, None, "", "5"]]})
        pdf_labs._cache.clear()   # a layout whose lab doesn't say its decimal mark: Quest's, but for its DECIMAL_COMMA
        unsaid = types.ModuleType("unsaid")
        unsaid.__dict__.update({k: v for k, v in vars(pdf_layouts.quest).items() if not k.startswith("__") and k != "DECIMAL_COMMA"})
        with mock.patch.object(pdf_layouts, "layouts", lambda: [unsaid]):
            out = self.run_files(**{"quest.pdf": quest})
        self.assertEqual(out["warnings"], ["quest.pdf: 2 values couldn't be read as a number, so they were kept as text, not charted: "
                                           "PLATELET COUNT ('1,250'), WHITE BLOOD CELL COUNT ('12,500')."])
        self.assertEqual({n: said(out)[n] for n in ("TROPONIN I", "Platelet Count", "WBC", "Lipase")},
                         {"TROPONIN I": [[0.5, None, 0.04, "H", "0,500"]], "Platelet Count": ["1,250"], "WBC": ["12,500"],
                          "Lipase": [[5, None, 0.5, "H", "5"]]})
        pdf_labs._cache.clear()
        lab = self.pdf("labcorp.pdf", gen.labcorp([("Scientific (Fictional)", None), ("Troponin I", "1.2E-3", "", "ng/mL", "<4.0E-2"),
                                                   ("Creatinine", "1.5E0", "", "mg/dL", "6.0E-1-1.3E0"), ("Vitamin B12", "1,250", "", "pg/mL", "232-1,245")]))
        labs = {s["name"]: s["pts"][0][1:5] for s in self.run_files(**{"labcorp.pdf": lab})["data"]["labs"]}
        self.assertEqual(labs, {"Troponin I": [0.0012, None, 0.04, ""], "Creatinine": [1.5, 0.6, 1.3, "H"], "Vitamin B12": [1250, 232, 1245, "H"]})

    def test_lines_the_layout_doesnt_read_are_warnings(self):
        rows = list(gen.QUEST_ROWS)
        rows.insert(3, "Specimen slightly hemolyzed; repeat if needed")          # a comment under a result
        rows.insert(5, ("FERRITIN", "SEE NOTE", "", "", "ng/mL"))                  # no value
        rows.insert(6, "MAGNESIUM 2.0 1.5-2.5 mg/dL AMD")                         # columns run together
        path = self.pdf("report.pdf", gen.quest(rows))
        out = self.run_files(**{"report.pdf": path})
        self.assertEqual(len(out["warnings"]), 1, out["warnings"])
        w = out["warnings"][0]
        self.assertTrue(w.startswith("report.pdf: 3 lines in the results table didn't match the Quest Diagnostics layout"), w)
        for where in ("page 1 line 14", "page 1 line 16", "page 1 line 17"):
            self.assertIn(where, w)
        self.assertIn('"MAGNESIUM 2.0 1.5-2.5 mg/dL AMD"', w)
        self.assertIn('"FERRITIN SEE NOTE ng/mL AMD"', w)
        names = {k[1] for k in rows_of(out)}
        self.assertNotIn("FERRITIN", names)
        self.assertFalse({n for n in names if "MAGNESIUM" in n or "hemolyzed" in n})
        self.assertEqual(len(names), 27)

    # ---- several reports, or several pages, in one PDF
    def report(self, rows, specimen="ZX918273A", collected="03/14/2026 / 08:32 EDT", reported="03/15/2026 / 06:45 EDT", provider="LIN, AVERY", status=None):
        """One Quest-like report's pages with a header of its own."""
        pages = [[(x, y, t.replace("Specimen: ZX918273A", f"Specimen: {specimen}").replace("03/15/2026 / 06:45 EDT", reported)
                   .replace("LIN, AVERY", provider), size, bold) for x, y, t, size, bold in page] for page in gen.quest(rows, collected)]
        if status:
            pages[0].append(gen._t(230, 634, status))
        return pages

    CMP = ("COMPREHENSIVE METABOLIC PANEL", None)

    def test_two_reports_of_one_panel_in_a_pdf(self):
        """Each report's results keep its own specimen, provider and collection time; one whose own date can't be read
        is left out and said, never dated by the report before it."""
        potassium = lambda v: [self.CMP, ("POTASSIUM", v, "", "3.5-5.3", "mmol/L")]   # noqa: E731
        pages = self.report(potassium("4.3")) + self.report(potassium("4.8"), "ZX555000B", "04/20/2026 / 09:00 EDT", provider="ROE, SAM")
        out = self.run_files(**{"r.pdf": self.pdf("r.pdf", pages)})
        d = out["data"]
        items = [(e["key"], e["t"][:10], d["details"][e["id"]]["specimen"], d["details"][e["id"]]["provider"]) for e in d["events"] if e["k"] == "labitem"]
        self.assertEqual(items, [("pdf-labs:quest:ZX918273A|comprehensive metabolic panel", "2026-03-14", "ZX918273A", "LIN, AVERY"),
                                 ("pdf-labs:quest:ZX555000B|comprehensive metabolic panel", "2026-04-20", "ZX555000B", "ROE, SAM")])
        self.assertEqual([p[1] for p in d["labs"][0]["pts"]], [4.3, 4.8])
        self.assertEqual(out["warnings"], [])
        # another panel's: the key it had when a PDF's results all took its first specimen number, so it's found as here again
        pages = self.report(potassium("4.3")) + self.report([("LIPID PANEL", None), ("HDL CHOLESTEROL", "50", "", ">40", "mg/dL")], "ZX555000B", "04/20/2026 / 09:00 EDT")
        d = self.run_files(**{"p.pdf": self.pdf("p.pdf", pages)})["data"]
        lipid = next(e for e in d["events"] if e["title"] == "LIPID PANEL")
        self.assertEqual((lipid["key"], d["details"][lipid["id"]]["specimen"]), ("pdf-labs:quest:ZX918273A|lipid panel", "ZX555000B"))
        # one specimen number at two times
        pages = self.report(potassium("4.3")) + self.report(potassium("4.8"), collected="03/14/2026 / 12:00 EDT")
        d = self.run_files(**{"s.pdf": self.pdf("s.pdf", pages)})["data"]
        keys = [e["key"] for e in d["events"] if e["k"] == "labitem"]
        self.assertEqual((keys[0], len(set(keys))), ("pdf-labs:quest:ZX918273A|comprehensive metabolic panel", 2))
        pages = self.report(potassium("4.3")) + self.report(potassium("4.8"), "ZX555000B", "pending")
        out = self.run_files(**{"u.pdf": self.pdf("u.pdf", pages)})
        self.assertEqual([p[1] for p in out["data"]["labs"][0]["pts"]], [4.3])
        self.assertEqual(out["warnings"], ["u.pdf: 1 result came before any collection date and was left out."])

    def test_a_corrected_report_beside_the_original(self):
        rows = lambda v, f: [self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL"), ("POTASSIUM", v, f, "3.5-5.3", "mmol/L")]   # noqa: E731
        a = self.pdf("a.pdf", self.report(rows("4.2", ""), reported="03/17/2026 / 10:00 EDT"))
        b = self.pdf("b.pdf", self.report(rows("6.2", "H")))
        out = self.run_files(**{"a.pdf": a, "b.pdf": b})
        labs = {s["name"]: [p[1] for p in s["pts"]] for s in out["data"]["labs"]}
        self.assertEqual(labs, {"Potassium, Blood": [4.2], "Glucose, Blood": [88]})
        self.assertIn("Left out 1 result that a later report of the same specimen gives another value: POTASSIUM 6.2 (4.2 in the report of 2026-03-17).", out["warnings"])
        pdf_labs._cache.clear()   # reported at one time: which is right can't be told, so both, as they're printed
        c = self.pdf("c.pdf", self.report(rows("4.2", "")))
        labs = {s["name"]: [p[1] for p in s["pts"]] for s in self.run_files(**{"b.pdf": b, "c.pdf": c})["data"]["labs"]}
        self.assertEqual(labs["Potassium, Blood"], [4.2, 6.2])

    def test_a_page_without_a_results_table_is_said(self):
        first = self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL")])
        lost = [gen._t(40, 750, "Quest Diagnostics", 16, True), gen._t(50, 700, "POTASSIUM"), gen._t(330, 700, "6.2 H"), gen._t(420, 700, "3.5-5.3 mmol/L"), gen._t(566, 700, "AMD")]
        words = [gen._t(40, 700, "About your results: talk with your doctor.")]
        out = reg.read(lambda name: None, "pdf-labs", {"r.pdf": self.pdf("r.pdf", first + [lost, words, []])}, False)
        said = [w for w in out["warnings"] if "results table" in w]
        self.assertEqual(said, ["r.pdf: pages 2 and 4: no results table was read on them, so any results there were left out. Check them in the PDF.",
                                "r.pdf: page 3: no results table was read on it."])
        self.assertEqual([w in out["check"] for w in said], [True, False])

    def test_a_name_on_two_lines_isnt_read_as_its_second(self):
        out = self.run_files(**{"r.pdf": self.pdf("r.pdf", self.report([("LIPID PANEL", None), "NON HDL", ("CHOLESTEROL", "150", "H", "<130", "mg/dL"),
                                                                       "Verified by repeat analysis.", ("TRIGLYCERIDES", "96", "", "<150", "mg/dL")]))})
        self.assertEqual([s["name"] for s in out["data"]["labs"]], ["Triglycerides"])
        self.assertIn('("NON HDL"), page 1 line 13 ("CHOLESTEROL 150 H <130 mg/dL AMD")', out["warnings"][0])

    def test_a_comment_in_capitals_keeps_the_result_under_it(self):
        """A comment printed over a result isn't the start of its name where the name is a listed lab's by itself: only
        the comment is left out and said, never the result (an abnormal one's is the likeliest to have one)."""
        for said in ("VERIFIED BY REPEAT ANALYSIS", "SLIGHT HEMOLYSIS", "NO VISIBLE HEMOLYSIS", "FASTING", "CRITICAL VALUE CALLED TO DR LIN",
                     "RESULTS CONFIRMED BY REPEAT TESTING", "CORRECTED REPORT PREVIOUSLY REPORTED AS 6.0"):
            with self.subTest(said):
                pdf_labs._cache.clear()
                out = self.run_files(**{"r.pdf": self.pdf("r.pdf", self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL"), said, ("POTASSIUM", "6.2", "H", "3.5-5.3", "mmol/L")]))})
                self.assertEqual({s["name"]: [p[1] for p in s["pts"]] for s in out["data"]["labs"]}, {"Glucose, Blood": [88], "Potassium, Blood": [6.2]})
                self.assertNotIn("POTASSIUM", " ".join(out["warnings"]))
        # nor where the list doesn't know the name, or can't tell which the line is: the result is kept by the name printed beside it
        for first, name, want in (("VERIFIED BY REPEAT ANALYSIS", "ABSOLUTE NEUTROPHILS", "ABSOLUTE NEUTROPHILS"), ("SLIGHT HEMOLYSIS", "LACTIC ACID", "LACTIC ACID"),
                                  ("CONFIRMED ON DILUTION", "TROPONIN I", "TROPONIN I"), ("PLATELET CLUMPS SEEN", "MPV", "MPV"), ("SPECIMEN SLIGHTLY HEMOLYZED,", "POTASSIUM", "Potassium, Blood"),
                                  ("VERIFIED BY REPEAT ANALYSIS -", "GLOBULIN", "GLOBULIN"), ("POTASSIUM VERIFIED -", "POTASSIUM", "Potassium, Blood"), ("ZORBLAX", "FACTOR", "FACTOR"),
                                  ("TOTAL", "CHOLESTEROL", "Total Cholesterol")):
            with self.subTest(first):
                pdf_labs._cache.clear()
                out = self.run_files(**{"r.pdf": self.pdf("r.pdf", self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL"), first, (name, "9", "H", "3-8", "mg/dL")]))})
                self.assertEqual({s["name"]: [p[1] for p in s["pts"]] for s in out["data"]["labs"]}, {"Glucose, Blood": [88], want: [9]})
                self.assertIn(f'("{first}")', out["warnings"][0])
        # the start of another listed lab's name, or of a name cut at a slash: both lines left out and said
        for first, name in (("NON HDL", "CHOLESTEROL"), ("CHOLESTEROL, NON-", "HDL"), ("RANDOM URINE", "POTASSIUM"), ("GLYCATED", "HEMOGLOBIN"), ("CHOLESTEROL, TOTAL/", "HDL CHOLESTEROL")):
            with self.subTest(first):
                pdf_labs._cache.clear()
                out = self.run_files(**{"r.pdf": self.pdf("r.pdf", self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL"), first, (name, "9", "", "3-12", "mg/dL")]))})
                self.assertEqual([s["name"] for s in out["data"]["labs"]], ["Glucose, Blood"])
                self.assertIn("2 lines", out["warnings"][0])

    def test_a_preliminary_report_says_so(self):
        for status, want in ((None, "Final"), ("Report Status: PRELIMINARY", "Preliminary"), ("PRELIMINARY REPORT", "Preliminary"), ("Report Status: Final", "Final"),
                             ("Report Status: Corrected", "Corrected"), ("PRELIMINARY", "Preliminary"), ("Report Status  Preliminary", "Preliminary"),
                             ("** PRELIMINARY REPORT **", "Preliminary"), ("Preliminary Report - Not all tests complete", "Preliminary"), ("Report Status: CORRECTED FINAL", "Corrected"),
                             ("Final Report (replaces preliminary report)", "Final"), ("PARTIAL", "Partial"), ("Partial fill of the tube", "Final"),
                             ("A corrected report is sent when a result is changed after it was first reported.", "Final")):
            with self.subTest(status):
                pdf_labs._cache.clear()
                path = self.pdf("r.pdf", self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL")], status=status))
                d = self.run_files(**{"r.pdf": path})["data"]
                self.assertEqual([x["status"] for x in d["details"].values() if x["type"] == "result"], [want])
        # what a header says of another report, or of results in general, isn't this one's status
        final = "Report Status: Final"
        for lines, want in (((final, "This report supersedes any preliminary report"), "Final"), ((final, "Report includes partial results"), "Final"),
                            ((final, "See final report for amended ranges"), "Final"), ((final, "Preliminary results may change before the final report"), "Final"),
                            ((final, "Corrected results are marked C"), "Final"), ((final, "Partial thromboplastin time report"), "Final"), (("Previous report: Preliminary, see page 2",), "Final"),
                            (("Report Status: Preliminary", "The final report will follow"), "Preliminary"), (("THIS IS A PRELIMINARY REPORT",), "Preliminary"),
                            (("PRELIMINARY - FINAL REPORT TO FOLLOW",), "Preliminary"), (("Preliminary results",), "Preliminary"), ((final + "  Amended Copy",), "Amended"),
                            (("CORRECTED REPORT", final), "Corrected"), ((final, "CORRECTED REPORT"), "Corrected"), (("Report Status: Final, corrected",), "Corrected"),
                            # a heading with its date or number, or its words the other way round
                            (("CORRECTED REPORT 03/16/2026",), "Corrected"), (("Corrected Report Issued 03/16/2026",), "Corrected"), (("Corrected Report Date: 03/16/2026 06:45 AM EDT",), "Corrected"),
                            (("AMENDED REPORT #2",), "Amended"), (("AMENDED REPORT NO. 2",), "Amended"), (("PRELIMINARY LAB REPORT",), "Preliminary"), (("PRELIMINARY LABORATORY REPORT 03/15/2026",), "Preliminary"),
                            (("REPORT CORRECTED",), "Corrected"), (("Report corrected 03/16/2026",), "Corrected"), (("This report has been corrected",), "Corrected"),
                            (("FINAL REPORT - CORRECTED",), "Corrected"), ((final, "CORRECTED REPORT 03/16/2026"), "Corrected"),
                            # ... but a sentence with them, or the date of an earlier report, isn't this one's status
                            (("Preliminary report 24 hours after receipt",), "Final"), (("Corrected report issued when a result changes",), "Final"), (("Amended report 2 replaces the first",), "Final"),
                            (("This lab report supersedes any preliminary lab report",), "Final"), (("Lab report corrected results are marked C",), "Final"), (("Report amended ranges to your doctor",), "Final"),
                            (("Final report, corrected results are marked C",), "Final"), (("Previous report corrected 03/14/2026",), "Final"),
                            ((final, "Preliminary report issued 03/14/2026"), "Final"), (("Preliminary Report 03/14/2026", final), "Final"),
                            (("Preliminary Report 03/14/2026", "Final Report 03/16/2026"), "Final"), (("Final Report 03/16/2026", "Preliminary Report 03/14/2026"), "Final"),
                            (("Report Status: Preliminary", "Final Report"), "Preliminary")):
            with self.subTest(lines):
                pdf_labs._cache.clear()
                pages = self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL")])
                for n, line in enumerate(lines):
                    for i, cell in enumerate(line.split("  ")):
                        pages[0].append(gen._t(40 + 260 * i, 722 - 7 * n, cell, 6))
                d = self.run_files(**{"r.pdf": self.pdf("r.pdf", pages)})["data"]
                self.assertEqual([x["status"] for x in d["details"].values() if x["type"] == "result"], [want])
        pdf_labs._cache.clear()   # the second of two reports, its status printed above its specimen number
        pages = self.report([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL")]) + self.report([self.CMP, ("GLUCOSE", "90", "", "65-99", "mg/dL")], "ZX555000B", "04/20/2026 / 09:00 EDT")
        pages[1].append(gen._t(230, 720, "PRELIMINARY REPORT"))
        d = self.run_files(**{"r.pdf": self.pdf("two.pdf", pages)})["data"]
        self.assertEqual([x["status"] for x in d["details"].values() if x["type"] == "result"], ["Final", "Preliminary"])

    def test_urinalysis_microscopy_is_read(self):
        q = self.pdf("q.pdf", gen.quest([("URINALYSIS, COMPLETE", None), ("WBC", "10-20", "A", "< OR = 5", "/HPF"), ("RBC", "NONE SEEN", "", "< OR = 2", "/HPF"),
                                         ("CASTS", "0-5", "", "", "")]))
        out = self.run_files(**{"q.pdf": q})
        self.assertEqual(rows_of(out), {("URINALYSIS, COMPLETE", "WBC"): ["WBC", "10-20", "/HPF", "< OR = 5", "A"],
                                        ("URINALYSIS, COMPLETE", "RBC"): ["RBC", "NONE SEEN", "/HPF", "< OR = 2", ""]})
        self.assertEqual({s["name"]: (s["pts"], [t[1] for t in s["txt"]]) for s in out["data"]["labs"]}, {"WBC (urine)": ([], ["10-20"]), "RBC (urine)": ([], ["NONE SEEN"])})
        self.assertIn('"CASTS 0-5 AMD"', out["warnings"][0])   # a range alone may be the expected one: never taken for a result
        lab = self.pdf("l.pdf", gen.labcorp([("Urinalysis, Routine", None), ("WBC", "6-10", "Abnormal", "/hpf", "0-5")]))
        self.assertEqual(rows_of(self.run_files(**{"l.pdf": lab})), {("Urinalysis, Routine", "WBC"): ["WBC", "6-10", "/hpf", "0-5", "Abnormal"]})

    def test_words_that_say_there_is_no_result(self):
        out = self.run_files(**{"q.pdf": self.pdf("q.pdf", gen.quest([self.CMP, ("GLUCOSE", "88", "", "65-99", "mg/dL"), ("CALCIUM", "NOT REPORTED", "", "8.6-10.4", "mg/dL"),
                                                                      ("SODIUM", "DUPLICATE", "", "135-146", "mmol/L"), ("POTASSIUM", "SPECIMEN HEMOLYZED", "", "3.5-5.3", "mmol/L")]))})
        self.assertEqual([s["name"] for s in out["data"]["labs"]], ["Glucose, Blood"])
        self.assertTrue(out["warnings"][0].startswith("q.pdf: 3 lines in the results table"), out["warnings"])

    def test_no_collection_date(self):
        path = self.pdf("report.pdf", gen.quest(collected="pending"))
        with self.assertRaises(ValueError) as e:
            self.run_files(**{"report.pdf": path})
        self.assertIn("looks like a Quest Diagnostics report, but no results could be read", str(e.exception))

    def test_unrecognised_pdf_is_refused(self):
        files = {"unrecognised.pdf": os.path.join(BASE, "unrecognised.pdf")}
        self.assertEqual(reg.match(files)["importer"].NAME, "pdf-labs")   # its message, not "nothing matched"
        with self.assertRaises(ValueError) as e:
            reg.run(files)
        self.assertEqual(str(e.exception), "unrecognised.pdf isn't a lab report layout Sanguity knows. It can read "
                         "reports from Labcorp, Quest Diagnostics. If yours is from one of those labs, its layout may "
                         "have changed: please open an issue with an anonymised sample.")

    def test_scanned_pdf_is_refused(self):
        with self.assertRaises(ValueError) as e:
            reg.run({"scan.pdf": os.path.join(BASE, "scanned.pdf")})
        self.assertIn("scan.pdf has no text in it: it looks like a scan", str(e.exception))
        self.assertIn("can't read scanned reports yet", str(e.exception))
        self.assertIn("add it as a document and choose “Read lab results from this…” in it", str(e.exception))   # what does read one

    def test_a_refused_pdf_beside_a_report_is_a_warning(self):
        out = reg.run({"a.pdf": os.path.join(BASE, "quest", "quest-report.pdf"), "b.pdf": os.path.join(BASE, "scanned.pdf")})
        self.assertEqual(len(out["warnings"]), 1)
        self.assertTrue(out["warnings"][0].startswith("Not read: b.pdf has no text in it"))


class Hostile(Base):
    def test_not_a_pdf(self):
        path = os.path.join(self.tmp, "x.pdf")
        with open(path, "wb") as f:
            f.write(b"MZ\x90\x00 not a pdf")
        self.assertEqual(pdf_labs.detect({"x.pdf": path}), 0.0)
        with self.assertRaises(ValueError) as e:
            pdf_labs.parse({"x.pdf": path})
        self.assertIn("isn't a PDF", str(e.exception))

    def test_damaged_pdf(self):
        path = os.path.join(self.tmp, "x.pdf")
        with open(path, "wb") as f:
            f.write(b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 9 0 R >> garbage\n%%EOF")
        with self.assertRaises(ValueError) as e:
            pdf_labs.parse({"x.pdf": path})
        self.assertIn("x.pdf", str(e.exception))

    def test_limits(self):
        files = {"r.pdf": os.path.join(BASE, "quest", "quest-report.pdf")}
        with mock.patch.object(pdf_labs, "MAX_BYTES", 1000):
            with self.assertRaises(ValueError) as e:
                pdf_labs.parse(files)
            self.assertIn("larger than 0 MB", str(e.exception))
        with mock.patch.object(pdf_labs, "MAX_PAGES", 1):
            with self.assertRaises(ValueError) as e:
                pdf_labs.parse(files)
            self.assertIn("has 2 pages; lab reports of more than 1 pages aren't read", str(e.exception))
        pdf_labs._cache.clear()
        with mock.patch.object(pdf_labs, "TIMEOUT", 0.001):
            with self.assertRaises(ValueError) as e:
                pdf_labs.parse(files)
            self.assertIn("took more than 0.001 seconds to read", str(e.exception))

    def test_password_protected(self):
        import pypdf
        w = pypdf.PdfWriter(clone_from=os.path.join(BASE, "quest", "quest-report.pdf"))
        w.encrypt("a fictional password")
        path = os.path.join(self.tmp, "locked.pdf")
        with open(path, "wb") as f:
            w.write(f)
        with self.assertRaises(ValueError) as e:
            pdf_labs.parse({"locked.pdf": path})
        self.assertIn("locked.pdf is password-protected", str(e.exception))


class Detect(Base):
    def test_only_uploads_of_pdfs(self):
        q = os.path.join(BASE, "quest", "quest-report.pdf")
        self.assertEqual(pdf_labs.detect({"q.pdf": q}), 0.9)
        self.assertEqual(pdf_labs.detect({"q.pdf": q, "__MACOSX/._q.pdf": q, ".DS_Store": q}), 0.9)   # junk ignored
        self.assertEqual(pdf_labs.detect({"q.pdf": q, "notes.txt": q}), 0.0)
        self.assertEqual(pdf_labs.detect({}), 0.0)
        self.assertEqual(pdf_labs.detect({"u.pdf": os.path.join(BASE, "unrecognised.pdf")}), 0.3)

    def test_pdfs_inside_other_exports_are_left_to_their_importers(self):
        for case in ("ccda/maple-grove-ccd", "fhir/bundle", "carespace/full", "epic-mychart/willowbrook-export",
                     "sanguity/export"):
            with self.subTest(case=case):
                files = reg.files_in(os.path.join(FIXTURES, "importers", *case.split("/")))
                self.assertEqual(pdf_labs.detect(files), 0.0)
                self.assertNotEqual(reg.match(files)["importer"].NAME, "pdf-labs")
        self.assertEqual(pdf_labs.detect(reg.files_in(os.path.join(FIXTURES, "build"))), 0.0)
        self.assertTrue(any(p.endswith(".pdf") for p in reg.files_in(os.path.join(FIXTURES, "importers", "fhir", "bundle"))))


class Layouts(unittest.TestCase):
    def test_each_layout_has_a_fixture(self):
        names = [lay.NAME for lay in pdf_layouts.layouts()]
        self.assertEqual(names, ["labcorp", "quest"])
        for n in names:
            self.assertTrue(os.path.isfile(os.path.join(BASE, n + ".expected.json")), n)

    def test_fixtures_are_what_the_generator_writes(self):
        with tempfile.TemporaryDirectory() as d:
            gen.main(d)
            for rel in ("quest/quest-report.pdf", "labcorp/labcorp-report.pdf", "unrecognised.pdf", "scanned.pdf"):
                with open(os.path.join(d, rel), "rb") as a, open(os.path.join(BASE, rel), "rb") as b:
                    self.assertEqual(pdf_content(a.read()), pdf_content(b.read()),
                                     f"{rel}: run tests/fixtures/importers/pdf-labs/generate.py")

    def test_helpers(self):
        from server.importers.common import range_text
        from server.importers.pdf_layouts import is_range, is_unit, is_value, range_and_unit
        # a range cell's low, high and edge by the one parser of a range as text, the whole cell (#850: the layouts had
        # their own, which read no words), whether a one-sided limit leaves its edge out (#780)
        bounds = lambda s: range_text(s, whole=True)   # noqa: E731
        self.assertEqual([bounds(s) for s in ("65-99", "<200", "> OR = 60", ">59", "NEGATIVE", "9-3", "< OR = 5", "<=5", "=>60",
                                              "less than or equal to 5", "greater than or equal to 60", "<5 see note")],
                         [(65, 99, ""), (None, 200, "<"), (60, None, ""), (59, None, ">"), (None, None, ""), (None, None, ""),
                          (None, 5, ""), (None, 5, ""), (60, None, ""), (None, 5, ""), (60, None, ""), (None, None, "")])
        self.assertEqual([range_and_unit(s) for s in ("> OR = 60 mL/min/1.73m2", "less than or equal to 5 mg/L", "=>60 mL/min/1.73m2")],
                         [("> OR = 60", "mL/min/1.73m2"), ("less than or equal to 5", "mg/L"), ("=>60", "mL/min/1.73m2")])
        self.assertTrue(all(map(is_range, ("less than 5", "greater than or equal to 60", "=>60"))))
        self.assertFalse(any(map(is_range, ("88", "<5 mg/L"))))
        self.assertTrue(all(map(is_value, ("88", "<0.01", "1,250", "NON-REACTIVE", "2+", "1:40"))))
        # #870: a number as the one reader of a number reads one (common.NUMBER): "0,05", "4,5", "=<5", "1.2E-3" were none
        self.assertTrue(all(map(is_value, ("0,05", "4,5", "0,500", "=<5", "< 5", "≥ 60", "1.2E-3", "5,0E3", ".5"))))
        self.assertFalse(any(map(is_value, ("12 34", "5 mg", "1.2E"))))
        self.assertFalse(any(map(is_value, ("SEE NOTE", "TNP", "", "88 H 4"))))
        self.assertTrue(all(map(is_unit, ("mg/dL", "x10E3/uL", "%", "fL", "mL/min/1.73m2"))))
        self.assertFalse(any(map(is_unit, ("NEGATIVE", "65-99"))))
        self.assertTrue(all(map(is_range, ("65-99", "Not Estab.", "Non Reactive", "<= 5"))))
        self.assertEqual(range_and_unit("<5.7 % of total Hgb"), ("<5.7", "% of total Hgb"))
        self.assertEqual(range_and_unit("mg/dL"), ("", "mg/dL"))
        self.assertEqual(range_and_unit("NEGATIVE"), ("NEGATIVE", ""))
        self.assertIsNone(range_and_unit("65-99 mg/dL <3"))


if __name__ == "__main__":
    unittest.main()
