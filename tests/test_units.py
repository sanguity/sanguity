#!/usr/bin/env python3
"""Unit preferences (#41, server/units.py): only exact conversions (a change of prefix, a molar mass for the tests
in units.TESTS, lb and kg by definition, °F and °C, cm and inches for heights, #194), never one for a test without a fixed factor; crossmatch's
comparison is the same table and still never uses a molar mass; the records the page loads carry each series'
conversions, the watch's weights too (a temperature change never); the "units" setting is per user and refuses
what it doesn't know. Fictional data only.

  python3 tests/test_units.py
"""
import json, os, re, sys, tempfile, unittest
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-units-test-")
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_CORRECTIONS=os.path.join(TMP, "none", "corrections.json"))
os.makedirs(os.path.join(TMP, "records"))
os.makedirs(os.path.join(TMP, "keys"))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crossmatch as cm, db as dbm, main, profiles as prof, records, units   # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites"}


def lab(name, unit, pts, loinc=None):
    return {"name": name, "unit": unit, "panel": "Fictional panel", "n": len(pts), "pts": pts, "txt": [],
            **({"loinc": loinc} if loinc else {})}


DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
        "events": [{"id": 1, "t": "2026-10-02T08:10:00", "k": "lab", "title": "Fictional panel"}],
        "details": {"1": {"type": "result", "rows": [["Glucose", "95", "mg/dL", "70-99", ""]]}},
        "labs": [lab("Glucose", "mg/dL", [["2026-10-02T08:10:00", 95.0, 70, 99, "", "95"]], loinc="2345-7"),
                 lab("Creatinine", "mg/dL", [["2026-10-02T08:10:00", 0.92, 0.7, 1.3, "", "0.92"]]),
                 lab("Hemoglobin", "g/L", [["2026-10-02T08:10:00", 141.0, 135, 175, "", "141"]]),
                 lab("Triglycerides", "mg/dL", [["2026-10-02T08:10:00", 120.0, None, 150, "", "120"]]),
                 lab("ALT", "U/L", [["2026-10-02T08:10:00", 24.0, 7, 56, "", "24"]]),
                 lab("Temperature", "°F", [["2026-10-02T08:10:00", 98.6, None, None, "", "98.6 [degF]"]])],
        "costs": [], "clinicWeights": [["2026-10-02T08:10:00", 176.4, "Fictional clinic"]]}


class Factors(unittest.TestCase):
    def test_prefix_changes_are_exact(self):
        self.assertEqual(units.exact_factor("Hemoglobin", "g/L", "g/dL"), Decimal("0.1"))
        self.assertEqual(units.exact_factor("Creatinine", "mmol/L", "umol/L"), Decimal(1000))
        self.assertEqual(units.exact_factor("Sodium, Blood", "mEq/L", "mmol/L"), 1)   # monovalent: the same
        self.assertIsNone(units.exact_factor("Calcium", "mEq/L", "mmol/L"))           # divalent: not the same
        self.assertIsNone(units.exact_factor("Glucose, Blood", "mg/dL", "mmol/L"))    # needs a molar mass

    def test_crossmatch_uses_the_same_table_and_no_molar_mass(self):
        self.assertIs(cm.factor, units.exact_factor)
        g = {"name": "Glucose", "loinc": "2345-7"}
        self.assertFalse(cm.same_value({**g, "unit": "mg/dL"}, ["t", 90.0, None, None, "", "90"],
                                       {**g, "unit": "mmol/L"}, ["t", 5.0, None, None, "", "5.0"]))

    def test_molar_conversions_only_for_listed_tests(self):
        self.assertEqual(units.lab_factor("Glucose, Blood", "mg/dL", "mmol/L"), Decimal(10) / Decimal("180.156"))
        self.assertEqual(units.lab_factor("Glucose, Blood", "mmol/L", "mg/dL"), Decimal("18.0156"))
        self.assertEqual(units.lab_factor("Creatinine", "mg/dL", "umol/L"), Decimal(10000) / Decimal("113.12"))
        self.assertIsNone(units.lab_factor("Triglycerides", "mg/dL", "mmol/L"))   # rests on an assumed molecule
        self.assertIsNone(units.lab_factor("Total Bilirubin", "mg/dL", "umol/L"))
        self.assertIsNone(units.lab_factor("ALT", "U/L", "ukat/L"))

    def test_conversions_by_choice(self):
        c = units.conversions("Glucose, Blood", "mg/dL")
        self.assertEqual(list(c), ["si"])
        self.assertEqual(c["si"][0], "mmol/L")
        self.assertAlmostEqual(95 * c["si"][1] + c["si"][2], 5.2732, places=4)
        self.assertEqual(units.conversions("Glucose, Blood", "mmol/L")["conventional"][:1], ["mg/dL"])
        self.assertEqual(units.conversions("Creatinine", "mg/dL")["si"][0], "µmol/L")
        self.assertEqual(units.conversions("Hemoglobin", "g/L")["conventional"], ["g/dL", 0.1, 0])
        self.assertEqual(units.conversions("Triglycerides", "mg/dL"), {})
        self.assertEqual(units.conversions("ALT", "U/L"), {})
        self.assertEqual(units.conversions(None, "lb"), {"kg": ["kg", 0.45359237, 0]})
        self.assertAlmostEqual(units.conversions(None, "kg")["lb"][1] * 0.45359237, 1, places=12)
        f = units.conversions(None, "°F")["C"]
        self.assertEqual(f[0], "°C")
        self.assertAlmostEqual(98.6 * f[1] + f[2], 37.0, places=9)
        c = units.conversions(None, "Cel")["F"]
        self.assertAlmostEqual(37 * c[1] + c[2], 98.6, places=9)
        self.assertEqual(units.conversions(None, "°C", change=True), {})   # a change has no offset to apply
        # #194: heights, cm and inches by definition; "ft and in" draws a series in inches
        self.assertEqual(units.conversions(None, "in"), {"cm": ["cm", 2.54, 0]})
        self.assertEqual(units.conversions(None, "[in_i]"), {"cm": ["cm", 2.54, 0]})
        self.assertAlmostEqual(units.conversions(None, "cm")["ftin"][1] * 2.54, 1, places=12)
        self.assertEqual(units.conversions(None, "cm")["ftin"][0], "in")
        self.assertEqual(units.conversions(None, "m"), {}, "metres (a watch's distance) aren't a height")


def page_js(expr, also=(), pre=""):
    """expr evaluated in node with ranges.js and units.js loaded as a page loads them (one scope), as JSON; also: more
    of www/js's files, loaded after them; pre: code run before them."""
    import json, subprocess
    js = ("const vm = require('vm'), fs = require('fs'); const ctx = vm.createContext({CFG: {units: {}}});"
          "vm.runInContext(process.env.PAGE_PRE || '', ctx);"
          "for (const f of process.argv.slice(1, -1)) vm.runInContext(fs.readFileSync(f, 'utf8'), ctx, {filename: f});"
          "console.log(JSON.stringify(vm.runInContext(process.argv.at(-1), ctx)));")
    files = [os.path.join(ROOT, "www", "js", n) for n in ("ranges.js", "units.js", *also)]
    r = subprocess.run(["node", "-e", js, *files, expr], capture_output=True, text=True, timeout=60, env={**os.environ, "PAGE_PRE": pre})
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(__import__("shutil").which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails
class PageFigures(unittest.TestCase):
    def test_a_converted_value_keeps_its_figures(self):
        """#898: units.js ucFmt wrote a converted value to as many significant figures as it was reported with (at least
        3), but to 6 decimal places at most, so a very small one lost them: Creatinine "1.2E-3 µmol/L" in mg/dL was
        "0.000014", about 3% off (1.36e-5). Now every value keeps its figures, however small, here against Decimal's
        rounding to the same figures; a large one is written whole, as before."""
        cr = units.conversions("Creatinine", "µmol/L")["conventional"]
        self.assertEqual(cr[0], "mg/dL")
        cases = [("1.2E-3", cr[1]), ("0.5", cr[1]), ("88.4", cr[1]), ("1.25E-6", 1), ("3.0E-9", 1e-3), ("7.123E-4", 0.1),
                 ("4,5", cr[1]), ("120", 1000), ("6.5E5", 1)]
        got = page_js("CASES.map(([t, a]) => ucText({a, b: 0}, t))".replace("CASES", __import__("json").dumps(cases)))
        for (t, a), g in zip(cases, got):
            with self.subTest(value=t, factor=a):
                x = Decimal(t.replace(",", ".")) * Decimal(repr(a))
                sig = max(3, len(Decimal(t.replace(",", ".")).as_tuple().digits))
                want = x.quantize(Decimal(1).scaleb(x.adjusted() - sig + 1)) if x.adjusted() - sig + 1 < 0 else x.quantize(Decimal(1))
                self.assertEqual(Decimal(g), want, f"{t} × {a}")
        self.assertEqual(got[0], "0.0000136", "1.2E-3 µmol/L of creatinine in mg/dL")
        self.assertEqual(page_js("[ucFmt(0, 3), ucFmt(NaN, 3), ucFmt(-1.5e-8, 2), ucFmt(1e-30, 3)]"), ["0", "", "-0.0000000150", "0." + "0" * 29 + "100"])

    def test_a_lab_change_said_alike_on_the_overview_and_latest(self):
        """#1201: an Overview key-lab tile wrote its change with fmtNum (2 places under 10), so PSA 0.018 then 0.021
        was "no change" and 0.012 then 0.018 "↑ 0.01", where Labs > Latest and the lab panel said "↑ 0.003" and
        "↑ 0.006" (to the places the results are printed with); and a converted unit "↑ 0.16" for Latest's "↑ 0.165".
        One rule now, lab-ledger.js labChgWords (labChgAmt), which every view of a lab's change says it by (#1321: moved
        there from lab-panel.js, owner OK 2026-12-18)."""
        with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
            chg = re.search(r"^const chgWords = .*$", f.read(), re.M).group()   # (util-app.js needs a page to load)
        pts = [[0, 0.018, None, None, None, "0.018"], [0, 0.021, None, None, None, "0.021"], [0, 0.012, None, None, None, "0.012"],
               [0, 0.835, None, None, None, "0.835"], [0, 1.0, None, None, None, "1.00"], [0, 88.4, None, None, None, "88.4"],
               [0, 85.75, None, None, None, "85.75"], [0, 14.8, None, None, None, "14.8"], [0, 14.8, None, None, None, "14.8"]]
        got = page_js(f"const P = {json.dumps(pts)}; [[0, 1], [2, 0], [1, 0], [3, 4], [5, 6], [7, 8]].map(([a, b]) => labChgWords(P[a], P[b]))",
                      also=("lab-ledger.js",), pre=chg)
        self.assertEqual(got, ["↑ 0.003", "↑ 0.006", "↓ 0.003", "↑ 0.165", "↓ 2.65", "no change"])
        # the tile and Latest each say it by that rule, and no view works out a lab's change's places on its own
        # (the tile's cells are a ledger row's, lab-ledger.js labLedgerCells, #1268)
        js = {n: open(os.path.join(ROOT, "www", "js", n), encoding="utf-8").read() for n in ("overview.js", "latest.js", "lab-panel.js", "lab-ledger.js")}
        tile = re.search(r"^function labTile\(.*?^}", js["overview.js"], re.S | re.M).group()
        cells = re.search(r"^function labLedgerCells\(.*?^}", js["lab-ledger.js"], re.S | re.M).group()
        self.assertIn("labLedgerCells(s, last, prev", tile)
        self.assertIn("labChgWords(prev, last)", cells)
        self.assertIn('el("span", {class: "sgn", text: c.chg})', tile, "the tile's figure is that change, said as Latest says it")   # (owner OK 2026-12-24)
        self.assertNotIn("fmtNum(Math.abs(d)", tile + cells)
        self.assertIn("labChgWords(prev, q)", re.search(r"^function ltChange\(.*?^}", js["latest.js"], re.S | re.M).group())
        self.assertEqual(sum(t.count("toFixed(Math.max(labDec") for t in js.values()), 1, "lab-ledger.js labChgAmt only")

    def test_a_unit_said_alike_on_the_page_and_the_server(self):
        """#1103: a unit as people write it, one rule in two places: util-app.js unitSaid (the pages) and units.said (what
        the server writes out: the visit summary's PDF, a share link's measures), each giving the same for every unit
        here; how it's written only, U/L (enzyme units) and the units people already write kept."""
        import json, re, subprocess
        src = open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8").read()
        rule = re.search(r"const UNIT_SUP = .*?\nfunction unitSaid\(u\) \{.*?\n\}\n", src, re.S).group()
        r = subprocess.run(["node", "-e", rule + "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(unitSaid)))", json.dumps(UNIT_CASES)],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [units.said(u) for u in UNIT_CASES])

    def test_a_unit_after_a_name_said_once_alike_on_the_page_and_the_server(self):
        """#1695: a lab's unit after its name only where the name doesn't end with it in brackets already ("Band
        neutrophils (%)" in %), letter case, spacing and µ/u aside: util-app.js unitAfter and units.unit_after give the
        same for every case of tests/fixtures/unit-after.json, and what it says"""
        import json, re, subprocess
        with open(os.path.join(ROOT, "tests", "fixtures", "unit-after.json"), encoding="utf-8") as f:
            cases = json.load(f)["cases"]
        want = [w for _, _, w in cases]
        self.assertEqual([units.unit_after(n, u) for n, u, _ in cases], want, "the server's")
        src = open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8").read()
        rule = re.search(r"\nconst unitNorm = .*?\nconst unitAfter = .*?\n\};\n", src, re.S).group()
        r = subprocess.run(["node", "-e", rule + "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(([n, u]) => unitAfter(n, u))))",
                            json.dumps(cases)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), want, "the pages'")


# units as reports code them, and as people write them (#1103: util-app.js unitSaid, units.said)
UNIT_SAID = {"10*3/uL": "10³/µL", "x10E3/uL": "10³/µL", "10^9/L": "10⁹/L", "x10E12/L": "10¹²/L", "10*6/uL": "10⁶/µL",
             "mm[Hg]": "mmHg", "[in_i]": "in", "Cel": "°C", "[degF]": "°F", "{beats}/min": "beats/min", "kg/m2": "kg/m²",
             "umol/L": "µmol/L", "uIU/mL": "µIU/mL", "ug/dL": "µg/dL", "mL/min/{1.73_m2}": "mL/min/1.73 m²",
             "mL/min/1.73m2": "mL/min/1.73m²", "10*3/mm3": "10³/mm³", "/[HPF]": "/HPF", "K/uL": "K/µL",
             "U/L": "U/L", "mg/dL": "mg/dL", "mEq/L": "mEq/L", "%": "%", "fL": "fL", "bpm": "bpm", "cm": "cm", "in": "in",
             "mm/h": "mm/h", "IU/L": "IU/L", "10³/µL": "10³/µL", "": ""}
UNIT_CASES = list(UNIT_SAID)


class OneUnitTwoSpellings(unittest.TestCase):
    """#1102: a FHIR file's platelets in "10*3/uL" (said 10³/µL) and a CSV's in "K/µL" were two series in Latest and the
    Overview, one unit spelled two ways. Each series carries its unit's comparable form (uk), which the page joins on."""

    def test_one_form(self):
        from server.importers import common
        for spellings in (["10*3/uL", "10³/µL", "10^3/uL", "x10E3/uL", "K/µL", "K/uL", "Thou/uL", "10³/μL",
                           # per cubic millimetre is per µL: a basophil count in "tho/cmm" was a chart apart from "x10E3/uL"
                           "tho/cmm", "Thou/cmm", "THOUSAND/CMM", "K/cmm", "K/cumm", "K/cu mm", "10^3/mm3", "10*3/mm3", "10³/mm³"],
                          ["10*6/uL", "x10E6/uL", "10⁶/µL", "M/uL", "mil/uL", "mil/cmm", "M/cmm", "10^6/mm3"], ["mm[Hg]", "mmHg"]):
            for f in (common.unit_norm, common.unit_key, lambda u: common.unit_for("Basophils Absolute", u)):
                self.assertEqual(len({f(u) for u in spellings}), 1, (f.__name__, spellings, [f(u) for u in spellings]))
        self.assertNotEqual(common.unit_key("10*3/uL"), common.unit_key("10*6/uL"))
        self.assertNotEqual(common.unit_key("tho/cmm"), common.unit_key("mil/cmm"))
        self.assertNotEqual(common.unit_key("mg/dL"), common.unit_key("mmol/L"))
        self.assertEqual(common.unit_key("mm/hr"), "mm/hr")   # a millimetre on top isn't a volume
        self.assertEqual(common.unit_ident("tho/cmm"), "tho/cmm")   # what's hashed and kept is never widened
        data = units.annotate({"labs": [{"name": "Platelet Count", "unit": "10*3/uL"}, {"name": "Platelet Count", "unit": "K/µL"},
                                        {"name": "Glucose, Blood", "unit": "mg/dL"}]})
        self.assertEqual([s["uk"] for s in data["labs"]], ["k/ul", "k/ul", "mg/dl"])


class SplitKeysKept(unittest.TestCase):
    """An importer that keeps one test in two units apart keys each series by its unit, and that key is how a re-upload
    finds what it already added. Per cubic millimetre joining per µL must not change what an importer splits, or a
    file imported before would come back as one series under a new key, its results added a second time."""

    def test_a_split_by_an_importer_stays_split(self):
        from server.importers import common, fhir

        def obs(i, day, unit):
            return {"resource": {"resourceType": "Observation", "id": f"o{i}", "status": "final",
                                 "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
                                 "code": {"coding": [{"system": "http://loinc.org", "code": "704-7"}], "text": "Basophils Absolute"},
                                 "effectiveDateTime": f"{day}T08:00:00Z", "valueQuantity": {"value": 0.05, "unit": unit}}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "b.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"resourceType": "Bundle", "type": "collection",
                           "entry": [obs(1, "2026-03-04", "10*3/uL"), obs(2, "2026-06-09", "10*3/mm3")]}, f)
            labs = units.annotate(fhir.parse({"b.json": path})["data"])["labs"]
        ba = [s for s in labs if s.get("loinc") == "704-7"]
        self.assertEqual(sorted(s["key"] for s in ba), ["loinc:704-7|10*3/mm3", "loinc:704-7|10*3/uL"])   # as before
        self.assertEqual({s["uk"] for s in ba}, {"k/ul"})   # and Labs charts them together
        for u, was in (("10*3/mm3", "k/mm3"), ("K/cumm", "k/cumm"), ("tho/cmm", "tho/cmm"), ("thou/uL", "k/ul"), ("X10E3/uL", "k/ul")):
            self.assertEqual(common.unit_split(u), was)   # frozen: never widened
        labs = {"Basophils Absolute": {"unit": "X10E3/uL"}}
        self.assertEqual(common.resolve_name("Basophils Absolute", "K/cumm", "Lab B", labs), "Basophils Absolute (Lab B)")
        self.assertEqual(common.resolve_name("Basophils Absolute", "tho/cmm", "Lab B", labs), "Basophils Absolute")


class UnitSaid(unittest.TestCase):
    def test_a_unit_as_people_write_it(self):   # #1103
        self.assertEqual({u: units.said(u) for u in UNIT_CASES}, UNIT_SAID)
        self.assertIsNone(units.said(None))

    def test_the_pdf_writes_a_power_it_has_no_glyph_for_plainly(self):   # #1103
        """The summary's PDF fonts (Windows-1252) have ¹ ² ³ but no other superscript: 10⁹/L is written 10^9/L, never
        "109/L", which reads as another number."""
        from server import pdfdoc
        self.assertEqual([pdfdoc.plain(u) for u in ("10³/µL", "10⁹/L", "10¹²/L", "10⁻³/L", "kg/m²")], ["10³/µL", "10^9/L", "10¹²/L", "10^-3/L", "kg/m²"])


class Joins(unittest.TestCase):
    """#1540: which series of a test join its first one ("join", units.annotate), converted exactly."""

    def test_never_two_tests_with_different_codes(self):
        """A urine creatinine named "Creatinine" (LOINC 14683-7, mmol/L) beside a serum one (2160-0, µmol/L) is another
        test: it never joins the serum chart x 1000. Two join only where their codes are the same or neither has one, a
        series without a code taking the one lab-aliases.json gives its name ("Creatinine" is 2160-0), so a code-less
        first series never takes in a coded one of another test."""
        pt = [["2026-10-02T08:10:00", 1.0, None, None, "", "1.0"]]
        serum = lambda unit, **kw: {"name": "Creatinine", "unit": unit, "pts": pt, "txt": [], **kw}
        joins = lambda *labs: [s.get("join") for s in units.annotate({"labs": list(labs)})["labs"]]
        self.assertEqual(joins(serum("umol/L", loinc="2160-0"), serum("mmol/L", loinc="14683-7")), [None, None])
        self.assertEqual(joins(serum("umol/L", loinc="2160-0"), serum("mmol/L", key="loinc:14683-7|mmol/L")), [None, None])
        self.assertEqual(joins(serum("umol/L", key="loinc:2160-0"), serum("mmol/L", loinc="2160-0")), [None, ["umol/L", 1000.0]])
        self.assertEqual(joins(serum("umol/L", loinc="2160-0"), serum("mmol/L")), [None, ["umol/L", 1000.0]])
        self.assertEqual(joins(serum("umol/L"), serum("mmol/L", loinc="14683-7")), [None, None])
        self.assertEqual(joins(serum("umol/L"), serum("mmol/L", loinc="2160-0")), [None, ["umol/L", 1000.0]])
        self.assertEqual(joins(serum("umol/L"), serum("mmol/L")), [None, ["umol/L", 1000.0]])
        marker = lambda unit, **kw: {"name": "Fictional Marker", "unit": unit, "pts": pt, "txt": [], **kw}   # (a name lab-aliases.json doesn't know)
        self.assertEqual(joins(marker("mg/dL"), marker("mg/L", loinc="99999-9")), [None, None])
        self.assertEqual(joins(marker("mg/dL"), marker("mg/L")), [None, ["mg/dL", 0.1]])


    def test_the_series_joined_is_the_first_with_results(self):
        """The series the others join is the first of the name with results and a unit: not one of text results alone
        (no number to chart), nor one with no unit. The page picks the same one (www/js/units.js applyUnits)."""
        pt = lambda day, x: [[f"2026-{day}T08:10:00", x, None, None, "", str(x)]]
        hb = lambda unit, pts, txt=(): {"name": "Hemoglobin", "unit": unit, "pts": pts, "txt": list(txt), "imp": 1}
        labs = [hb("g/dL", [], [["2026-09-01T08:00:00", "See note"]]), hb("g/L", pt("10-02", 131.0)), hb("g/dL", pt("11-05", 14.1))]
        self.assertEqual([s.get("join") for s in units.annotate({"labs": labs})["labs"]], [["g/L", 10.0], None, ["g/L", 10.0]])   # (its text results too)
        nounit = [hb(None, pt("09-01", 13.0)), hb("g/dL", pt("10-02", 14.1)), hb("g/L", pt("11-05", 131.0))]
        self.assertEqual([s.get("join") for s in units.annotate({"labs": nounit})["labs"]], [None, None, ["g/dL", 0.1]])
        if not (__import__("shutil").which("node") or os.environ.get("CI")):
            self.skipTest("needs node")   # weakened: never skips in CI, where a missing node fails (as the classes that need node)
        show = ("(L => { for (const s of L) for (const p of s.pts) p.ts = Date.parse(p[0]); applyUnits(L);"
                " return joinSeries(L).filter(s => s.pts.length).map(s => [s.unit, s.pts.map(p => +p[1].toFixed(9))]); })(%s)")
        self.assertEqual(page_js(show % json.dumps(labs), also=("same.js",)), [["g/L", [131.0, 141.0]]])
        self.assertEqual(page_js(show % json.dumps(nounit), also=("same.js",)), [[None, [13.0]], ["g/dL", [14.1, 13.1]]])


class NamedApart(unittest.TestCase):
    """(needs-a-look 4, #1648) A test's results in a unit with no exact conversion to its chart's are charted apart and
    named for their unit (units.name_apart, from records._assemble): never a second chart of the same name. A person's
    choice keeps them so (apart) or joins them by 1 (alias, only where may_alias allows); keys follow the test."""
    PT = [["2026-10-02T08:10:00", 1.0, None, None, "", "1.0"]]

    def vitd(self, unit, pts=None, **kw):
        return lab("Vitamin D, 25-OH", unit, self.PT if pts is None else pts, loinc="1989-3") | kw

    def test_a_unit_with_no_exact_conversion_is_named_for_it(self):
        labs = [self.vitd("ng/mL"), self.vitd("nmol/L"), self.vitd("nmol/l"), self.vitd(" nmol/L ", pts=[], txt=[["2026-10-03T08:00:00", "See note"]]),
                self.vitd("nmol/L", pts=[]),
                lab("Hemoglobin", "g/dL", self.PT), lab("Hemoglobin", "g/L", self.PT),
                lab("Creatinine", "mg/dL", self.PT, loinc="2160-0"), lab("Creatinine", "mmol/L", self.PT, loinc="14683-7"),
                lab("Weight", "lb", self.PT), lab("Weight", "kg", self.PT),
                lab("TSH", "mIU/L", self.PT), lab("TSH", "", self.PT), lab("TSH", "ratio", self.PT),
                {**lab("Vitamin D, 25-OH", "IU", self.PT), "watch": True}]
        asked = []
        data = units.name_apart({"labs": labs}, lambda *a: asked.append(a))
        named = "Vitamin D, 25-OH (nmol/L)"
        self.assertEqual([s["name"] for s in data["labs"]],
                         ["Vitamin D, 25-OH", named, named, named, "Vitamin D, 25-OH", "Hemoglobin", "Hemoglobin", "Creatinine",
                          "Creatinine", "Weight", "Weight", "TSH", "TSH", "TSH", "Vitamin D, 25-OH"])
        self.assertEqual(data["labs"][1][units.ASKED], {"test": "Vitamin D, 25-OH", "to": "ng/mL", "code": "1989-3", "chosen": None})
        self.assertEqual([units.ASKED in s for s in data["labs"]], [False, True, True, True] + [False] * 11)
        self.assertEqual([s["unit"] for s in data["labs"][1:4]], ["nmol/L", "nmol/l", " nmol/L "], "the units as reported")
        self.assertEqual(asked, [("Vitamin D, 25-OH", "1989-3", u) for u in ("nmol/L", "nmol/l", " nmol/L ")], "asked once a series")
        again = json.dumps(data, sort_keys=True)
        self.assertEqual(json.dumps(units.name_apart(data, lambda *a: None), sort_keys=True), again, "the same, named again")

    def test_a_choice_names_or_joins(self):
        said = lambda choice, to: (lambda test, code, unit: {"choice": choice, "to_unit": to})   # noqa: E731
        d = units.name_apart({"labs": [self.vitd("ng/mL"), self.vitd("nmol/L")]}, said("apart", "ng/mL"))
        self.assertEqual((d["labs"][1]["name"], d["labs"][1][units.ASKED]["chosen"]), ("Vitamin D, 25-OH (nmol/L)", "apart"))
        glucose = lambda: [lab("Glucose", "mg/dL", self.PT), lab("Glucose", "mg per dL", [["2026-11-02T08:10:00", 92.0, None, None, "", "92"]])]   # noqa: E731
        d = units.name_apart({"labs": glucose()}, said("alias", "mg/dL"))
        alias = d["labs"][1]
        self.assertEqual((alias["name"], alias[units.ALIAS], units.ASKED in alias), ("Glucose", "mg/dL", False))
        units.annotate(d)
        self.assertEqual(alias["join"], ["mg/dL", 1.0])
        self.assertEqual(alias["conv"], d["labs"][0]["conv"], "the chart's conversions: in the person's units as it is")
        self.assertTrue(alias["conv"])
        self.assertNotIn("join", d["labs"][0])
        # an alias made against another unit (the chart's unit since) is asked again; so is one may_alias refuses
        d = units.name_apart({"labs": glucose()}, said("alias", "mmol/L"))
        self.assertEqual((d["labs"][1]["name"], d["labs"][1][units.ASKED]["chosen"]), ("Glucose (mg per dL)", None))
        d = units.name_apart({"labs": [self.vitd("ng/mL"), self.vitd("nmol/L")]}, said("alias", "ng/mL"))
        self.assertEqual((d["labs"][1]["name"], d["labs"][1][units.ASKED]["chosen"], units.ALIAS in d["labs"][1]),
                         ("Vitamin D, 25-OH (nmol/L)", None, False))
        # without the marker (an exact factor since, or none said): annotate joins nothing by 1
        units.annotate(d)
        self.assertNotIn("join", d["labs"][1])
        # nothing to ask: the choices aren't read
        asked = []
        units.name_apart({"labs": [lab("Hemoglobin", "g/dL", self.PT), lab("Hemoglobin", "g/L", self.PT)]}, lambda *a: asked.append(a))
        self.assertEqual(asked, [])

    def test_may_alias(self):
        for canon, a, b, want in (("Glucose, Blood", "mg per dL", "mg/dL", True),
                                  ("Glucose, Blood", "mmol/L", "mg/dL", False),   # both placed: a molar mass, never by 1
                                  ("Lipase", "U/L", "units/L", True),
                                  ("TSH", "mIU/L", "uIU/mL", True),               # one unit (a thousandth per a thousandth)
                                  (None, "IU/mL", "IU/L", False),                 # a power of ten apart
                                  (None, "kg", "g", False),
                                  (None, "cells/uL", "cells/L", False),
                                  ("Hemoglobin A1c", "%", "mmol/mol", False),    # a percent beside a ratio of units
                                  (None, "%", "percent", True),
                                  (None, "mcg/L", "ug/L", False),                # both placed
                                  # (review I1) a prefix on the amount over a denominator that isn't a volume: 1000x apart
                                  (None, "mg/24h", "g/24h", False),
                                  (None, "ug/g", "mg/g", False),
                                  (None, "mg/kg", "g/kg", False),
                                  (None, "mg/g", "ug/mg", True),                  # one unit: a thousandth either way
                                  (None, "ug/g", "mg/kg", True)):                # one unit: a millionth either way
            with self.subTest(a=a, b=b):
                self.assertIs(units.may_alias(canon, a, b), want)
                self.assertIs(units.may_alias(canon, b, a), want, "either way round")

    def test_counts_are_never_said_alike(self):
        """Two counts of cells per volume are offered as one unit written two ways only where both are known and are one:
        never cells beside thousands, thousands beside millions, or one of a spelling nobody knows. Nor is a log beside the
        number itself, or D-dimer in FEU beside one that doesn't say or says DDU."""
        from server.importers import common
        anc = "Automated Abs Neutrophil Cnt"
        one = [["/uL", "cells/uL", "cells/mcL", "cell/uL", "/mcL", "/mm3", "cells/cmm", "#/uL", "cells/µL", "10*6/L", "cells/microliter", "cells per uL"],
               ["K/uL", "K/mcL", "x10E3/uL", "10*3/uL", "Thousand/uL", "10*9/L", "Tsd/uL", "/nL", "x10(3)/mcL", "10(3)/uL", "x10(9)/L", "x10*9/L", "10e9/L", "10⁹/L", "×10³/µL",
                "1000/uL", "x1000/mcL", "Thousands/uL", "bil/L", "billion/L", "G/L", "10*3 cells/uL", "x10^3 (cells)/mcL", "K cells/uL"],
               ["M/uL", "Million/uL", "million/mcL", "Mill/uL", "Mio/uL", "10*6/uL", "10*12/L", "T/L", "/pL", "x10(6)/mcL", "x10(12)/L", "10¹²/L", "trillion/L", "10*6 cells/uL",
                "1000000/uL"], ["cells/mL", "/mL"]]
        for n, spelled in enumerate(one):
            for a in spelled:
                for b in (u for m, us in enumerate(one) if m != n for u in us):
                    with self.subTest(a=a, b=b):
                        self.assertFalse(units.may_alias(anc, a, b))
                for b in spelled:
                    with self.subTest(a=a, b=b):
                        self.assertTrue(common.unit_key(a) == common.unit_key(b) or units.may_alias(anc, a, b), "one unit: the person may say so")
                for b in ("Thsnd/uL", "10-3/uL", "105/uL", "zz/uL", "g/L", "cells", "cells/HPF", "T/cumm"):
                    with self.subTest(a=a, b=b):
                        self.assertFalse(units.may_alias(anc, a, b) or units.may_alias(anc, b, a))
        self.assertFalse(units.may_alias(anc, "Thsnd/uL", "105/mcL"))
        for canon, a, b in ((anc, "cells/mcL", "/uL"), ("RBC", "Million/uL", "x10E6/uL"), ("CMV PCR", "copies/mL", "cp/mL"),
                            ("Glucose, Blood", "milligrams/dL", "mg/dL"), ("Prolactin", "milliunits/L", "mIU/L")):
            with self.subTest(a=a, b=b):
                self.assertTrue(units.may_alias(canon, a, b) and units.may_alias(canon, b, a), "one unit: the person may say so")
        for a, b, want in (("ng/mL", "ug/mL FEU", False), ("ug/mL", "ug/mL FEU", False), ("ug/mL DDU", "ug/mL FEU", False), ("mg/L FEU", "ug/mL FEU", True),
                           ("IU/mL", "log IU/mL", False), ("copies/mL", "log10 copies/mL", False), ("log IU/mL", "log10 IU/mL", True)):
            with self.subTest(a=a, b=b):
                self.assertIs(units.may_alias("D-Dimer", a, b), want)
                self.assertIs(units.may_alias("D-Dimer", b, a), want)
        # a count in cells/uL keeps a chart of its own beside one in thousands, and in millions beside x10E6/uL
        for name, a, b, v in ((anc, "x10E3/uL", "cells/uL", 4150.0), ("RBC", "x10E6/uL", "Million/uL", 4.6)):
            with self.subTest(b):
                self.assertIsNone(units.exact_factor(name, b, a))
                d = units.annotate(units.name_apart({"labs": [lab(name, a, self.PT), lab(name, b, [["2026-11-02T08:10:00", v, None, None, "", str(v)]])]}, lambda *a: None))
                self.assertEqual((d["labs"][1]["name"], d["labs"][1].get("join")), (f"{name} ({b})", None))

    def test_a_count_said_the_same_before_is_kept_unless_it_cant_be(self):
        """"They're the same unit", said before of two counts, holds however either is spelled: only where both sizes are
        known and differ is it asked again, the results in a chart of their own."""
        anc, pt = "Automated Abs Neutrophil Cnt", [["2026-11-02T08:10:00", 4.9, None, None, "", "4.9"]]
        for unit, to, kept in (("x10(3)/mcL", "x10E3/uL", True), ("G/L", "x10E3/uL", True), ("Thousands/uL", "x10E3/uL", True), ("10*3/mcL", "K/uL", True),
                               ("Thsnd/uL", "K/uL", True), ("K/uL", "Thsnd/uL", True), ("105/uL", "K/uL", True), ("Thsnd/uL", "x10 3/mcL", True), ("cells/mcL", "/uL", True),
                               ("T/cumm", "K/uL", True), ("T/uL", "x10E3/uL", True), ("T/L", "M/uL", True), ("T/L", "K/uL", False),   # (a T is 10^12 per litre alone)
                               ("cells/uL", "K/uL", False), ("cells/uL", "x10(3)/mcL", False), ("cells/uL", "G/L", False), ("K/uL", "/mcL", False), ("M/mcL", "K/uL", False), ("x10(6)/mcL", "x10(3)/mcL", False),
                               ("cells per uL", "K/uL", False), ("10*6 cells/uL", "10*3 cells/uL", False), ("IU/mL", "IU/L", False), ("mmol/L", "mg/dL", False)):
            with self.subTest(unit=unit, to=to):
                d = units.annotate(units.name_apart({"labs": [lab(anc, to, self.PT), lab(anc, unit, pt)]}, lambda *a: {"choice": "alias", "to_unit": to}))
                self.assertEqual((d["labs"][1]["name"], d["labs"][1].get("join"), units.ASKED in d["labs"][1]),
                                 (anc, [to, 1.0], False) if kept else (f"{anc} ({unit})", None, True))
                self.assertEqual(units.holds({"choice": "alias", "to_unit": to}, anc, unit, to), "alias" if kept else None)
                self.assertEqual(units.holds({"choice": "apart", "to_unit": to}, anc, unit, to), "apart")

    def test_the_test_not_the_name(self):
        from server import labmap
        before = self.vitd("nmol/L", key="loinc:1989-3|nmol/L")
        renamed = units.name_apart({"labs": [self.vitd("ng/mL"), dict(before)]}, lambda *a: None)["labs"][1]
        self.assertEqual((renamed["name"], units.test_of(renamed), units.test_of(before)), ("Vitamin D, 25-OH (nmol/L)", "Vitamin D, 25-OH", "Vitamin D, 25-OH"))
        self.assertEqual(units._canon(renamed), units._canon(before))
        self.assertEqual(cm.point_key(renamed, self.PT[0]), cm.point_key(before, self.PT[0]))
        self.assertNotIn(units.ASKED, labmap.series_body({**renamed}), "never kept from a file (WORKED_OUT)")
        self.assertNotIn(units.ALIAS, labmap.series_body({**renamed, units.ALIAS: "ng/mL"}))
        self.assertEqual(units.test_of({"name": "X", units.ASKED: "not a dict"}), "X", "a marker from a file isn't read")

    def test_a_files_own_word_flags_arent_kept(self):
        """(#1236) Which results in words their report flags is worked out from the report's rows, never read from a file."""
        from server import labmap
        body = labmap.series_body({"name": "Culture", "unit": "", "pts": [], "txt": [["2026-01-01T08:00:00", "No growth"]], "txtFlags": {"0": {"flag": "H", "range": ""}}})
        self.assertNotIn("txtFlags", body)

    @unittest.skipUnless(__import__("shutil").which("node") or os.environ.get("CI"), "needs node")   # weakened: never skips in CI, where a missing node fails (as the classes that need node)
    def test_the_page_says_a_same_unit_was_the_persons(self):
        """Labs charts results said to be the chart's unit written another way in that chart, the values as reported,
        and says beside each what was reported and that the person said it's the same unit: in the chart's unit, or in
        the person's own lab units (SI) as the chart is."""
        data = units.annotate(units.name_apart({"labs": [lab("Glucose", "mg/dL", [["2026-10-02T08:10:00", 95.0, 70, 99, "", "95"]]),
                                                         lab("Glucose", "mg per dL", [["2026-11-02T08:10:00", 92.0, None, None, "", "92"]])]},
                                               lambda test, code, unit: {"choice": "alias", "to_unit": "mg/dL"}))
        labs = json.dumps(data["labs"])
        show = ("(L => { for (const s of L) for (const p of s.pts) p.ts = Date.parse(p[0]); applyUnits(L);"
                " return joinSeries(L).map(s => [s.unit, s.pts.map(p => [+p[1].toFixed(9), p[5], ucOrig(s, p)])]); })(%s)")
        self.assertEqual(page_js(show % labs, also=("same.js",)),
                         [["mg/dL", [[95, "95", ""], [92, "92", "92 mg per dL; you said it's the same unit as mg/dL"]]]])
        si = page_js(show % labs, also=("same.js",), pre="CFG.units = {lab: 'si'};")
        self.assertEqual([(u, len(pts)) for u, pts in si], [("mmol/L", 2)])
        self.assertTrue(si[0][1][1][2].startswith("92 mg per dL"), si)
        self.assertTrue(si[0][1][1][2].endswith("; you said it's the same unit as mg/dL"), si)
        self.assertNotIn("you said", si[0][1][0][2], "the chart's own results: as reported")
        # (review I2) a chart named for its unit takes the range set in Settings for its test in that unit
        ranged = page_js("(L => { applyRangeOverrides(L, {sex: '', birthDate: '', overrides: [{lab: 'Vitamin D, 25-OH', unit: 'nmol/L', sex: 'any', low: 75, high: 250}]});"
                         " return L[0].pts.map(p => [p[2], p[3], p[4], p.rs]); })([{name: 'Vitamin D, 25-OH (nmol/L)', unit: 'nmol/L',"
                         " unitAsk: {test: 'Vitamin D, 25-OH', to: 'ng/mL'}, pts: [['2026-10-02T08:10:00', 40, null, null, '', '40']]}])",
                         also=("person.js",))
        self.assertEqual(ranged, [[75, 250, "L", "settings"]])
        # a share link's page (share.js shPts): what the server said was reported, with no conversion of the page's own
        self.assertEqual(page_js("ucOrig({}, {orig: {v: '131 g/L', own: true}})"), "131 g/L", "a share link's reported result: no uc, nothing more said")
        # the drawer's row of it (drawer.js rowOrig): what was reported, and the person's word
        with open(os.path.join(ROOT, "www", "js", "drawer.js"), encoding="utf-8") as f:
            fn = re.search(r"^function rowOrig\(.*?^}\n", f.read(), re.M | re.S).group(0)
        said = page_js("[['92', 'mg per dL', '', 'mg/dL'], ['131', 'g/L', '135-175']].map(o => { const row = ['X', '', '', '', '']; row.orig = o;"
                       " return rowOrig(row).map(e => e.text); })", pre="globalThis.el = (tag, o) => ({text: o.text});\n" + fn)
        self.assertEqual(said, [["Reported 92 mg per dL; you said it's the same unit as mg/dL"], ["Reported 131 g/L, ref 135-175"]])

    def test_a_unit_named_chart_offers_no_same_test_as(self):
        """(Ruling 8) A chart named for its unit is asked about in Waiting for you: Labs' Same test as… is left off its
        panel, and it isn't offered in another test's picker (its name isn't one labmap can match: a 404, or the test's
        other unit moved too)."""
        with open(os.path.join(ROOT, "www", "js", "lab-panel.js"), encoding="utf-8") as f:
            panel = f.read()
        self.assertRegex(panel, r'canRename\(\) && !s\.watch && !s\.unitAsk \? goBtn\("Same test as…"')
        if not (__import__("shutil").which("node") or os.environ.get("CI")):
            self.skipTest("needs node")   # weakened: never skips in CI, where a missing node fails (as the classes that need node)
        series = [{"name": "Vitamin D, 25-OH", "unit": "ng/mL", "pts": [[]]}, {"name": "Vitamin D, 25-OH (nmol/L)", "unit": "nmol/L", "pts": [[]],
                   "unitAsk": {"test": "Vitamin D, 25-OH"}}, {"name": "Vitamin B1", "unit": "nmol/L", "pts": [[]]}]
        got = page_js("(() => { let cap; lmPick = o => { cap = o.tests.map(t => t.name); return new Promise(() => {}); };"
                      " lmSameAs(SERIES[0]); return cap; })()", also=("lab-matches.js",),
                      pre=f"globalThis.SERIES = {json.dumps(series)}; globalThis.nice = n => n;")
        self.assertEqual(got, ["Vitamin B1"])


class ReviewRules(unittest.TestCase):
    """(needs-a-look 5) pair, holds and unit_targets: the one rule shared by name_apart, Waiting for you and an import's review."""
    PT = [["2026-10-02T08:10:00", 1.0, None, None, "", "1"]]

    def test_pair(self):
        self.assertEqual(units.pair(lab("Vitamin D, 25-OH", "nmol/L", self.PT, loinc="1989-3"),
                                    lab("Vitamin D, 25-OH", "ng/mL", self.PT, loinc="1989-3")), ("1989-3", None))
        hb_gl = lab("Hemoglobin", "g/L", self.PT)
        self.assertEqual(units.pair(hb_gl, lab("Hemoglobin", "g/dL", self.PT)), (units._code(hb_gl), Decimal("0.1")))
        for a, b in ((lab("Vitamin D, 25-OH", "nmol/L", self.PT, loinc="1989-3"), lab("Vitamin D, 25-OH", "NMOL/l", self.PT, loinc="1989-3")),
                     (lab("Weight", "lb", self.PT), lab("Weight", "kg", self.PT)),
                     (lab("TSH", "", self.PT), lab("TSH", "mIU/L", self.PT)),
                     (lab("Creatinine", "mg/dL", self.PT, loinc="2160-0"), lab("Creatinine", "mmol/L", self.PT, loinc="14683-7"))):
            with self.subTest(a=a["unit"], b=b["unit"]):
                self.assertIsNone(units.pair(a, b))

    def test_holds(self):
        self.assertEqual(units.holds({"choice": "alias", "to_unit": "U/L"}, "Lipase", "units/L", "U/L"), "alias")
        self.assertIsNone(units.holds({"choice": "alias", "to_unit": "mg/dL"}, "Lipase", "units/L", "U/L"))
        self.assertIsNone(units.holds({"choice": "alias", "to_unit": "ng/mL"}, "Vitamin D, 25-OH", "nmol/L", "ng/mL"))
        self.assertEqual(units.holds({"choice": "apart", "to_unit": "x"}, "Vitamin D, 25-OH", "nmol/L", "ng/mL"), "apart")
        self.assertIsNone(units.holds(None, "Vitamin D, 25-OH", "nmol/L", "ng/mL"))

    def test_unit_targets(self):
        labs = [lab("Vitamin B1", "nmol/L", self.PT),
                lab("Folate (fictional)", "pmol/L", self.PT),
                lab("Glucose", "mg/dL", self.PT, loinc="2345-7"),
                lab("Ferritin", "ng/mL", self.PT),
                {**lab("Vital marker (fictional)", "nmol/L", self.PT), "panel": "Vitals"},
                {**lab("Watch marker (fictional)", "nmol/L", self.PT), "watch": True},
                {**lab("Vitamin D, 25-OH (nmol/L)", "nmol/L", self.PT), units.ASKED: {"test": "Vitamin D, 25-OH"}},
                lab("Vitamin D, 25-OH", "nmol/L", self.PT)]
        want = [{"name": "Folate (fictional)", "unit": "pmol/L"}, {"name": "Vitamin B1", "unit": "nmol/L"}]
        self.assertEqual(units.unit_targets(labs, "Vitamin D, 25-OH", "nmol/L", 100), want)
        self.assertEqual(units.unit_targets(labs, "Vitamin D, 25-OH", "nmol/L", 1), want[:1])
        self.assertEqual(units.unit_targets(labs, "Vitamin D, 25-OH", "nmol/L", 100, skip=("Vitamin B1",)), want[:1])


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = TestClient(main.app, base_url="http://testserver").__enter__()
        db = dbm.connect()
        cls.uids = {n: accounts.create(db, n, password=pw)[0] for n, pw in PW.items()}
        cls.pid = prof.create_profile(db, "Fictional person", owner_id=cls.uids["robin"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (cls.uids["kim"], cls.pid))
        with dbm.transaction(db):
            records.store(db, cls.pid, DATA, "upload")
        db.close()
        cls.robin, cls.kim = cls.login("robin"), cls.login("kim")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    @staticmethod
    def login(name):
        c = TestClient(main.app, base_url="http://testserver")
        r = c.post("/api/login", json={"username": name, "password": PW[name]}, headers=H)
        assert r.status_code == 200, r.text
        return c

    def test_records_carry_each_series_conversions(self):
        d = self.robin.get(f"/api/profiles/{self.pid}/data").json()
        conv = {s["name"]: s.get("conv") for s in d["labs"]}
        self.assertEqual(conv["Glucose"]["si"][0], "mmol/L")
        self.assertEqual(conv["Creatinine"]["si"][0], "µmol/L")
        self.assertEqual(conv["Hemoglobin"], {"conventional": ["g/dL", 0.1, 0]})
        self.assertIsNone(conv["Triglycerides"])   # no exact conversion: left as reported
        self.assertIsNone(conv["ALT"])
        self.assertEqual(conv["Temperature"]["C"][0], "°C")
        self.assertEqual(d["unitConv"], {"lb": {"kg": ["kg", 0.45359237, 0]}})
        g = next(s for s in d["labs"] if s["name"] == "Glucose")
        self.assertEqual(g["unit"], "mg/dL")
        self.assertEqual(g["pts"][0][1], 95.0)   # the values themselves are as reported; the page converts

    def test_two_draws_on_one_day_one_chart(self):   # #1102, browser_check's #471 setup
        """An outside lab's Creatinine 1.6 H typed in on the day of the clinic's draw (0.92): both series of the test are
        served with one unit form (uk), so the page charts both results in one Creatinine (a series without one, made
        on the page, joins by its unit as written: same.js joinSeries), never one hidden behind the other."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Two draws (fictional)", owner_id=self.uids["robin"])
        with dbm.transaction(db):
            records.store(db, pid, DATA, "upload")
        db.close()
        row = {"date": "2026-10-02", "time": "14:30", "test": "Creatinine", "value": "1.6", "unit": "mg/dL", "range": "0.6-1.2",
               "flag": "H", "lab": "Fictional Outside Lab"}
        r = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": [row], "save": True}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        d = self.robin.get(f"/api/profiles/{pid}/data").json()
        cr = [s for s in d["labs"] if s["name"] == "Creatinine"]
        self.assertEqual(sorted(p[1] for s in cr for p in s["pts"]), [0.92, 1.6])
        self.assertEqual({s["uk"] for s in cr}, {"mg/dl"})
        self.assertEqual({s["unit"] for s in cr}, {"mg/dL"})

    def test_a_count_per_cmm_charts_with_one_per_ul(self):
        """Basophils Absolute from one import in "X10E3/uL" and from another (or a lab name matched to it) in "tho/cmm"
        was two series on Labs: the page joins on uk (common.unit_key), which had no rule for per cmm, though
        lab-names (common.unit_for) called them one unit. Both are served with one uk now, the page charts one series,
        and lab-names says the same."""
        from server import lab_names
        db = dbm.connect()
        pid = prof.create_profile(db, "Per cmm (fictional)", owner_id=self.uids["robin"])
        pts = lambda day, x: [[f"2026-{day}T08:10:00", x, 0.0, 0.2, "", str(x), "fictional"]]
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "labs": [lab("Basophils Absolute", "X10E3/uL", pts("03-04", 0.05))]},
                          "upload", "fhir")
            records.store(db, pid, {"events": [], "details": {}, "labs": [lab("Basophils Absolute", "tho/cmm", pts("06-09", 0.07))]},
                          "upload", "csv-labs")
        db.close()
        d = self.robin.get(f"/api/profiles/{pid}/data").json()
        ba = [s for s in d["labs"] if s["name"] == "Basophils Absolute"]
        self.assertEqual(sorted(s["unit"] for s in ba), ["X10E3/uL", "tho/cmm"])   # each kept as reported
        self.assertEqual({s["uk"] for s in ba}, {"k/ul"})
        self.assertTrue(lab_names._units_agree({"name": "Basophils Absolute", "units": ["X10E3/uL"]},
                                               {"name": "Basophils Absolute", "units": ["tho/cmm"]}))
        if not (__import__("shutil").which("node") or os.environ.get("CI")):
            self.skipTest("needs node")   # weakened: never skips in CI, where a missing node fails (as the classes that need node)
        joined = page_js(f"joinSeries({json.dumps(ba)}).map(s => [s.name, s.pts.length])", also=("same.js",))
        self.assertEqual(joined, [["Basophils Absolute", 2]])

    def test_a_result_typed_in_another_unit_joins_its_series(self):   # #1540
        """131 g/L of Hemoglobin typed in for a profile whose Hemoglobin is in g/dL was a second Hemoglobin series, so
        the lab's history and chart were split in two. Stored as typed (131 g/L), it's served with the exact factor to
        the first series' unit, and the page charts it in that one series, converted (13.1 g/dL), what was typed kept
        beside it. A unit with no exact conversion (Hemoglobin in mmol/L, typed in another time) still starts its own
        series."""
        db = dbm.connect()
        pid = prof.create_profile(db, "Another unit (fictional)", owner_id=self.uids["robin"])
        hb = lab("Hemoglobin", "g/dL", [["2026-10-02T08:10:00", 14.1, 13.5, 17.5, "", "14.1"]])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "labs": [hb]}, "upload")
        db.close()
        for row, units_pick in (
            ({"date": "2026-11-05", "time": "09:00", "test": "Hemoglobin", "value": "131", "unit": "g/L", "range": "135-175",
              "flag": "L", "lab": "Fictional Outside Lab"}, None),
            ({"date": "2026-11-20", "time": "09:00", "test": "Hemoglobin", "value": "8.4", "unit": "mmol/L", "range": "",
              "flag": "", "lab": "Fictional Outside Lab"}, {"choice": "apart"})):
            body = {"rows": [row], "save": True}
            if units_pick is not None:   # needs-a-look 6 (#1648): unconvertible unit asks before saving
                chk = self.robin.post(f"/api/profiles/{pid}/manual", json={"rows": [row], "save": False}, headers=H)
                self.assertEqual(chk.status_code, 200, chk.text)
                q = chk.json()["units"][0]
                body["units"] = {q["ref"]: {**units_pick, "key": q["key"]}}
            r = self.robin.post(f"/api/profiles/{pid}/manual", json=body, headers=H)
            self.assertEqual(r.status_code, 200, r.text)
        d = self.robin.get(f"/api/profiles/{pid}/data").json()
        hb = [s for s in d["labs"] if units.test_of(s) == "Hemoglobin"]   # (its test's: one is named for its unit, needs-a-look 4, #1648)  # owner OK 2026-12-18
        got = {s["unit"]: s for s in hb}
        self.assertEqual(sorted(got), ["g/L", "g/dL", "mmol/L"])
        self.assertEqual([p[1] for p in got["g/L"]["pts"]], [131.0], "stored as typed")
        self.assertEqual(got["g/L"]["join"], ["g/dL", 0.1])
        self.assertNotIn("join", got["g/dL"])   # the first series is the one the others join
        self.assertNotIn("join", got["mmol/L"])   # no exact factor: its own series, named for its unit
        self.assertEqual(got["mmol/L"]["name"], "Hemoglobin (mmol/L)", "no exact factor: named for its unit (needs-a-look 4, #1648)")   # owner OK 2026-12-18
        # the app's one table (lab_factor): a molar mass only for the tests it lists, a change of prefix for any
        one = [["2026-10-02T08:10:00", 1.0, None, None, "", "1.0"]]
        two = lambda name, u1, u2: [lab(name, u1, one), lab(name, u2, one)]
        joins = lambda labs: [s.get("join") for s in units.annotate({"labs": labs})["labs"]]
        self.assertEqual(joins(two("Glucose", "mg/dL", "mmol/L")), [None, ["mg/dL", float(Decimal("180.156") / 10)]])
        self.assertEqual(joins(two("C-Reactive Protein", "mg/dL", "mg/L")), [None, ["mg/dL", 0.1]])
        self.assertEqual(joins(two("Triglycerides", "mg/dL", "mmol/L")), [None, None])   # no fixed molar mass
        self.assertEqual(joins(two("ALT", "U/L", "ukat/L")), [None, None])
        if not (__import__("shutil").which("node") or os.environ.get("CI")):
            self.skipTest("needs node")   # weakened: never skips in CI, where a missing node fails (as the classes that need node)
        labs = json.dumps(hb)
        show = ("(L => { for (const s of L) for (const p of s.pts) p.ts = Date.parse(p[0]); applyUnits(L);"
                " return joinSeries(L).map(s => [s.unit, s.pts.map(p => [+p[1].toFixed(9), p[5], ucOrig(s, p)])]); })(%s)")
        self.assertEqual(page_js(show % labs, also=("same.js",)),
                         [["g/dL", [[14.1, "14.1", ""], [13.1, "13.1", "131 g/L, ref 135–175"]]], ["mmol/L", [[8.4, "8.4", ""]]]])
        # with the person's own lab units chosen, each series in those, as before (SI: both in g/L, one series)
        si = page_js(show % labs, also=("same.js",), pre="CFG.units = {lab: 'si'};")
        self.assertEqual([(u, [p[0] for p in pts]) for u, pts in si], [("g/L", [141.0, 131.0]), ("mmol/L", [8.4])])

    def test_a_joined_result_says_what_was_reported(self):   # #1540
        """A result shown in its test's first series' unit (131 g/L as 13.1 g/dL) says what was reported beside it in the
        visit summary's preview and PDF and on a share link, as Labs and the lab-day PDF do: a clinician reading 13.1 g/dL
        can see the lab said 131 g/L. One shown as reported says nothing more."""
        import io
        from pypdf import PdfReader
        db = dbm.connect()
        pid = prof.create_profile(db, "Reported (fictional)", owner_id=self.uids["robin"])
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "labs": [
                lab("Hemoglobin", "g/dL", [["2026-10-02T08:10:00", 14.1, 13.5, 17.5, "", "14.1"]])]}, "upload")
        with dbm.transaction(db):
            records.store(db, pid, {"events": [], "details": {}, "labs": [
                lab("Hemoglobin", "g/L", [["2026-11-05T09:00:00", 131.0, 135, 175, "L", "131"]])]}, "upload", fmt="fhir")
        db.close()
        body = {"appointment": None, "since": "2026-10-15", "sections": ["out_of_range", "trends"], "labs": ["Hemoglobin"]}
        s = self.robin.post(f"/api/profiles/{pid}/summary/preview", json=body, headers=H).json()
        oor = next(r for r in s["out_of_range"] if r["name"] == "Hemoglobin")
        self.assertEqual((oor["value"], oor["unit"], oor.get("reported")), ("13.1", "g/dL", "131 g/L"))
        tr = next(r for r in s["trends"] if r["name"] == "Hemoglobin")
        self.assertEqual((tr["then"]["value"], tr["then"].get("reported"), tr["now"]["value"], tr["now"].get("reported")),
                         ("14.1", None, "13.1", "131 g/L"))
        r = self.robin.post(f"/api/profiles/{pid}/summary/pdf", json=body, headers=H)
        self.assertEqual(r.status_code, 200, r.text[:200])
        text = " ".join(" ".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages).split())
        self.assertEqual(text.count("reported 131 g/L"), 2, "in the out-of-range table and the trend's Now")
        r = self.robin.post(f"/api/profiles/{pid}/links", json={"sections": ["results"]}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)
        view = TestClient(main.app, base_url="http://testserver").post("/api/share/view", json={"token": r.json()["path"].split("#", 1)[1]},
                                                                        headers=H).json()
        hb = next(x for x in view["results"] if x["name"] == "Hemoglobin")
        self.assertEqual((hb["unit"], [(q["value"], q.get("reported")) for q in hb["results"]]), ("g/dL", [("13.1", "131 g/L"), ("14.1", None)]))

    def test_watch_weights_but_never_a_temperature_change(self):
        summary = {"metrics": [{"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [["2026-10-01", 176.0]]},
                               {"key": "skin_temp", "name": "Skin temperature change", "unit": "°C", "group": "Other",
                                "pts": [["2026-10-01", 0.4]]},
                               {"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity", "pts": [["2026-10-01", 9000]]}],
                   "exercise": []}
        self.assertEqual(units.annotate_watch(summary)["metrics"][0]["conv"], {"kg": ["kg", 0.45359237, 0]})
        self.assertNotIn("conv", summary["metrics"][1])
        self.assertNotIn("conv", summary["metrics"][2])

    def test_the_setting_is_each_persons_own(self):
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/settings").json()["units"],
                         {"lab": "reported", "weight": "reported", "temperature": "reported", "height": "reported"})
        for bad in ("si", {"lab": "mmol"}, {"lab": "si", "volume": "l"}, {"weight": "stone"}, {"temperature": "K"}, {"height": "m"}):
            r = self.kim.put(f"/api/profiles/{self.pid}/settings/units", json={"value": bad}, headers=H)
            self.assertEqual(r.status_code, 400, bad)
        r = self.kim.put(f"/api/profiles/{self.pid}/settings/units", json={"value": {"lab": "si", "weight": "kg"}}, headers=H)
        self.assertEqual(r.status_code, 200, r.text)   # a viewer sets their own units
        self.assertEqual(r.json()["units"], {"lab": "si", "weight": "kg", "temperature": "reported", "height": "reported"})
        self.assertEqual(self.robin.get(f"/api/profiles/{self.pid}/settings").json()["units"]["lab"], "reported")
        secs = {st["key"]: st for sec in self.kim.get(f"/api/profiles/{self.pid}/settings/sections").json()["sections"]
                for st in sec["settings"]}
        self.assertEqual((secs["units"]["scope"], secs["units"]["kind"], secs["units"]["from"]), ("user", "units", "user"))
        self.assertEqual(list(secs["units"]["choices"]), ["lab", "weight", "temperature", "height"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
