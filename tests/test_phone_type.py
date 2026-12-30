#!/usr/bin/env python3
"""Results and a visit typed in on the phone (server/phone_type.py, server/routes_phone_type.py), asked as the app asks:

- the same records and flags as /manual gives the same rows, and what's said is what's kept, read back from Labs
- a slip is refused or said before the button: a comma that can be two things, a value ten times the last one, a day to come, a range turned round
- the labs offered are those Labs lists, by its names, and what's typed by a name goes in that lab
- a unit that can't be converted, two labs of one name and a result here already are asked; nothing's saved meanwhile
- an answer is to what it was given for, and what's remembered of one is said the next time
- saved once however often it's sent; undone
- ten years of records, a hundred results
- a medication of their own added, changed and removed

Fictional data only.

  python3 tests/test_phone_type.py
"""
import datetime, itertools, json, logging, os, random, re, shutil, sys, time, unittest, uuid
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its records and ten years; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

from server import clock, crypto, db as dbm, labmap, med_reminders, med_supply, medications, phone, phone_labs, phone_own, phone_type, records, routes_manual, series, units   # noqa: E402
from server.importers import common, csv_labs   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, lab, profile, bring, put = mode.inside, made.lab, made.profile, made.bring, made.put
NOW, TODAY = "2026-11-20T17:00:00+00:00", "2026-11-20"   # noon in New York, a Friday
DAY = "2026-11-18"
SCRAP = crypto.FIELD + "A" * 56   # looks sealed, and opens with no key
HB = {"test": "Hemoglobin", "value": "11.4", "unit": "g/dL", "low": "11.7", "high": "15.5"}


def setUpModule():
    mode.setUpModule()
    made.DB = dbm.connect()
    made.UID = phone.person_id(made.DB)
    clock.start(NOW)
    made.seen_as()


def tearDownModule():
    clock.start(None)
    made.DB.close()
    shutil.rmtree(made.TMP, True)
    mode.tearDownModule()


WAYS = {"Keep them as their own chart": "apart", "It's the same unit as": "alias", "Show them together": "together", "They're another test": "other"}


def way(option):
    """Which way of taking a unit an option is, by its words: its value is a mark that says nothing."""
    return next((w for words, w in WAYS.items() if option["said"].startswith(words)), None)


def the_way(question, wanted):
    return next(o["value"] for o in question["options"] if way(o) == wanted)


def ask(pid, rows=None, status=200, once=None, **sent):
    body = {"kind": "labs", "day": DAY, "rows": rows, **sent} if rows is not None else sent
    r = inside("POST", f"/api/profiles/{pid}/phone/type", body, {"X-Sanguity-Once": once} if once else None)
    assert r.status_code == status, (r.status_code, r.body)
    return r.json()


def save(pid, rows=None, status=201, **sent):
    """Looked at, then saved with the mark of what was read, as the app does; mark given: that one (None: none)."""
    if "mark" not in sent:
        body = {"kind": "labs", "day": DAY, "rows": rows, **sent} if rows is not None else sent
        sent["mark"] = inside("POST", f"/api/profiles/{pid}/phone/type", {k: v for k, v in body.items() if k != "save"}).json().get("mark")
    return ask(pid, rows, status, save=True, **sent)


def form(pid):
    r = inside("GET", f"/api/profiles/{pid}/phone/type")
    assert r.status_code == 200, r.body
    return r.json()


def ready(pid):
    return series.ready(made.DB, pid, datetime.date.fromisoformat(TODAY), made.UID)


def shown(pid):
    return {s.name: s for s in ready(pid)}


def unit_of(got, wanted):
    """The answers to what's asked of results without a unit: the option of these words."""
    return {q["id"]: next(o["value"] for o in q["options"] if o["said"] == wanted) for q in got["asks"] if q["id"].startswith("no-unit:")}


def count(pid):
    return [made.DB.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for t in ("imports", "events", "results")]


def hb(*values, unit="g/dL", days=("2026-05-04", "2026-08-04"), name="Hemoglobin", low=11.7, high=15.5):
    return lab(name, unit, [[f"{d}T08:00:00", v, low, high, "", str(v)] for d, v in zip(days, values)])


def said_of(pid, day=DAY):
    """What Labs has of that day's results, in the words the form says them in."""
    out = []
    for s in ready(pid):
        for p in s.points:
            if p.day == day:
                where = {None: "within", "low": "below", "high": "above"}[p.flag]
                out.append(f"{s.name} {p.said}{' ' + s.unit if s.unit else ''}, {f'{where} {p.range_said}' if p.range_said else 'no reference range'}")
        out += [f"{s.name} “{p.said}”, given in words, so not judged" for p in s.texts if p.day == day]
    return sorted(out)


class Said(unittest.TestCase):
    maxDiff = None
    ROWS = [HB, {"test": "HGB A1c", "value": "5.4", "unit": "%", "low": "4", "high": "5.6"}, {"test": "Glucose", "value": "131", "unit": "mg/dL", "low": "70", "high": "99"},
            {"test": "Ferritin", "value": "40", "unit": "ng/mL"}, {"test": "Hepatitis B surface antigen", "value": "Negative"},
            {"test": "INR", "value": "1.0", "low": "0.8", "high": "1.2"}, {"test": "Platelets", "value": "250", "unit": "10*3/uL", "low": "150", "high": "400"}]

    def test_the_same_records_as_the_web_page_makes_of_the_same_rows(self):
        a, b = profile("Phone"), profile("Page")
        got = save(a, self.ROWS, time="08:30", lab="Quest")
        body = routes_manual.Rows(rows=[{"date": DAY, "time": "08:30", "lab": "Quest", **r} for r in self.ROWS], save=True)
        who = {"id": made.UID, "username": "phone"}
        routes_manual.save(made.DB, b, body, who, routes_manual.checked(made.DB, b, body, None), routes_manual._Files(made.DB, b))

        def kept(pid):
            d = records.assemble(made.DB, pid)
            at = {e["id"]: n for n, e in enumerate(d["events"])}   # (an id is its row's)
            detail = {at[int(i)]: {**x, "ids": [at[n] for n in x["ids"]]} if "ids" in x else x for i, x in d["details"].items()}
            return ([{k: v for k, v in e.items() if k not in ("id", "imp")} for e in d["events"]], detail, [{k: v for k, v in s.items() if k != "imp"} for s in d["labs"]])
        self.assertEqual(kept(a), kept(b))
        self.assertEqual(got["button"], None)
        self.assertEqual(got["import"], made.DB.execute("SELECT id FROM imports WHERE profile_id=?", (a,)).fetchone()[0])

    def test_what_is_said_is_what_is_kept(self):
        for time_, at in (("", "Nov 18, 2026"), ("08:30", "Wed, Nov 18, 2026, 8:30\u00a0AM"), ("8:05 am", "Wed, Nov 18, 2026, 8:05\u00a0AM"), ("12:00", "Nov 18, 2026")):   # (noon is kept as no time)
            pid = profile("Kept")
            first = ask(pid, self.ROWS, time=time_, lab="Quest")
            self.assertEqual([first["problems"], first["asks"], first["already"], first["button"], first["can_save"], first["import"]],
                             [[], [], None, "Save 7 results", True, None])
            self.assertEqual(first["said"][0], f"{at}, 2 days ago, from Quest" + (". A result at noon is kept as the day alone." if time_ == "12:00" else ""))
            self.assertEqual(count(pid), [0, 0, 0])
            done = save(pid, self.ROWS, time=time_, lab="Quest", mark=first["mark"])
            self.assertEqual(done["said"], first["said"])
            self.assertEqual(sorted(x.split(". A new name")[0] for x in done["said"][1:]), said_of(pid))
            self.assertIn("Hemoglobin 11.4 g/dL, below 11.7–15.5", done["said"])
            self.assertIn("Platelets 250 10³/µL, within 150–400", done["said"])

    def test_limits_bounds_and_flags(self):
        pid = profile("Limits")
        rows = [{"test": "ALT", "value": "50", "unit": "U/L", "high": "40"}, {"test": "AST", "value": "20", "unit": "U/L", "high": "40"},
                {"test": "Ferritin", "value": "<5", "unit": "ng/mL", "low": "20", "high": "200"}, {"test": "Zinc", "value": "80 H", "unit": "ug/dL"},
                {"test": "Copper", "value": "90 L", "unit": "ug/dL", "low": "70", "high": "140"}]
        got = save(pid, rows)["said"]
        self.assertEqual(got[1:3] + got[3:4], ["ALT 50 U/L, above its range, ≤ 40", "AST 20 U/L, within its range, ≤ 40", "Ferritin <5 ng/mL, below 20–200"])
        self.assertEqual(got[4:], [f"Zinc 80 µg/dL, flagged high, no reference range. {phone_type.NEW_LAB}", f"Copper 90 µg/dL, flagged low, range 70–140. {phone_type.NEW_LAB}"])
        self.assertEqual({s.name: s.points[0].flag for s in ready(pid)}, {"ALT": "high", "AST": None, "Ferritin": "low", "Zinc": "high", "Copper": "low"})

    def test_a_range_of_their_own(self):
        pid = profile("Own range")
        put(pid, ranges__overrides=[{"lab": "Ferritin", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 50, "high": 150}])
        rows = [{"test": "Ferritin", "value": "40", "unit": "ng/mL"}]
        self.assertEqual(save(pid, rows)["said"][1], "Ferritin 40 ng/mL, below 50–150 (range from settings)")
        self.assertEqual(said_of(pid), ["Ferritin 40 ng/mL, below 50–150 (range from settings)"])

    def test_a_range_of_their_own_on_a_chart_kept_apart(self):
        for test, first, unit, low, high, value in (("Hemoglobin", "g/dL", "mmol/L", 8.5, 11, "7.4"), ("Zinc", "ug/dL", "furlongs", 20, 30, "1.")):
            pid = profile("Own range apart", [lab(test, first, [["2026-02-01T08:00:00", 90, None, None, "", "90"]])])
            put(pid, ranges__overrides=[{"lab": test, "unit": unit, "sex": "any", "ageFrom": None, "ageTo": None, "low": low, "high": high}])
            for n, day in enumerate((DAY, "2026-11-10")):
                rows = [{"test": test, "value": f"{value}{n + 1}", "unit": unit}]
                got = save(pid, rows, day=day, answers={q["id"]: the_way(q, "apart") for q in ask(pid, rows, day=day)["asks"]})
                self.assertEqual(got["said"][1].partition(". ")[0] if ". " in got["said"][1] else got["said"][1], said_of(pid, day)[0])
                self.assertIn(f"{test} ({unit}) {value}{n + 1} {unit}, below {low:g}–{high}", got["said"][1])

    def test_a_text_is_kept_as_it_is_said(self):
        """Nothing that can't be seen is kept: a mark that turns the words after it round, a control character."""
        pid = profile("Marks")
        got = save(pid, [{**HB, "test": "Hemo\u202eglobin\x00"}], lab="Qu\u200best\n")
        self.assertIn("from Quest", got["said"][0])
        self.assertEqual(list(shown(pid)), ["Hemoglobin"])
        pid = profile("Marked", [lab("Zi\u202enc", "ug/dL", [["2026-02-01T08:00:00", 90, None, None, "", "90"]])])   # (nor does one in a file's name keep it from its lab)
        name, = [x["name"] for x in form(pid)["yours"]]
        self.assertEqual(save(pid, [{"test": name, "value": "91", "unit": "ug/dL"}])["said"][1], "Zinc 91 µg/dL, no reference range")
        self.assertEqual([len(s.points) for s in ready(pid)], [2])


class NoUnit(unittest.TestCase):
    """A result typed without its unit, of a test that had one last time: it's asked, never left to be another chart of that name."""
    A1C = {"test": "a1c", "value": "6,5"}

    def setUp(self):
        self.pid = profile("Walter (fictional)", [lab("Hemoglobin A1c", "%", [["2024-03-30T08:00:00", 5.4, 4, 5.6, "", "5.4"]])])

    def test_yes_is_as_if_it_was_typed(self):
        got = ask(self.pid, [self.A1C])
        self.assertEqual([[q["said"], q["must"], q["many"], [o["said"] for o in q["options"]], q["picked"]] for q in got["asks"]],
                         [["Last time Hemoglobin A1c was in %. Is this one too?", True, False, ["Yes, in %", "No unit"], None]])
        self.assertEqual([got["can_save"], got["problems"]], [False, []])
        save(self.pid, [self.A1C], 409)
        yes = {"answers": unit_of(got, "Yes, in %")}
        said, typed = ask(self.pid, [self.A1C], **yes), ask(self.pid, [self.A1C | {"unit": "%"}])
        self.assertEqual([said[k] for k in ("said", "flags", "already", "can_save", "button")], [typed[k] for k in ("said", "flags", "already", "can_save", "button")])
        self.assertEqual([typed["asks"], said["can_save"]], [[], True])
        save(self.pid, [self.A1C], **yes)
        self.assertEqual([(s.name, s.unit, [p.said for p in s.points]) for s in ready(self.pid)], [("Hemoglobin A1c", "%", ["5.4", "6.5"])])
        again = ask(self.pid, [self.A1C], **yes)
        self.assertEqual(again["already"], "Hemoglobin A1c 6.5 % on Nov 18, 2026 is already here.")

    def test_no_unit_is_a_chart_of_its_own_and_said(self):
        no = {"answers": unit_of(ask(self.pid, [self.A1C]), "No unit")}
        got = save(self.pid, [self.A1C], **no)
        self.assertIn("No unit: last time it was in %.", got["said"][1])
        self.assertEqual(sorted(s.unit for s in ready(self.pid)), ["", "%"])
        self.assertEqual(len(ask(self.pid, [self.A1C | {"value": "6.7"}])["asks"]), 1, "the last one with a unit counts")

    def test_the_answer_is_for_that_result_alone(self):
        yes = unit_of(ask(self.pid, [self.A1C]), "Yes, in %")
        self.assertIsNone(ask(self.pid, [self.A1C | {"value": "48"}], answers=yes)["asks"][0]["picked"])
        for r in ({"test": "Hemoglobin A1c", "value": "6.5", "unit": "%"}, {"test": "Ferritin", "value": "40"}, {"test": "a1c", "value": "Normal"}):   # (not asked: the answer is none)
            got = ask(self.pid, [r], answers=yes)
            self.assertEqual([got["asks"], got["can_save"]], [[], True], r)
        both = ask(self.pid, [self.A1C, self.A1C | {"value": "6.6"}])["asks"]
        self.assertEqual([q["said"] for q in both], ["Last time Hemoglobin A1c was in %. Is 6.5 too?", "Last time Hemoglobin A1c was in %. Is 6.6 too?"])

    def test_the_same_result_with_and_without_its_unit(self):
        rows = [self.A1C, self.A1C | {"unit": "%"}]
        self.assertEqual(self.said(rows, "Yes, in %"), [{"row": 1, "field": "test", "said": "This is the same as result 1."}])
        self.assertEqual(self.said(rows, "No unit"), [])

    def said(self, rows, wanted):
        return ask(self.pid, rows, answers=unit_of(ask(self.pid, rows), wanted))["problems"]

    def two(self, *labs):
        return profile("Two units (fictional)", [lab(name, unit, [[f"{d}T08:00:00", v, None, None, "", str(v)] for d, v in pts]) for name, unit, pts in labs])

    def test_a_test_in_two_units(self):
        """Which it is, is asked, the latest first: a unit that can't be turned into the other has a chart of its own, by a name with that unit."""
        a1c = "Hemoglobin A1c"
        for said, options, value, *labs in (
                ("You have Neutrophils in K/µL and in %. Which unit is it in?", ["In K/µL", "In %"], "3.4", ("Neutrophils", "%", [("2024-03-01", 55)]), ("Neutrophils", "K/uL", [("2026-03-01", 3.2)])),
                ("You have Neutrophils in % and in K/µL. Which unit is it in?", ["In %", "In K/µL"], "3.4", ("Neutrophils", "%", [("2024-03-01", 55), ("2026-05-01", 56)]), ("Neutrophils", "K/uL", [("2026-03-01", 3.2)])),
                (f"You have {a1c} in mmol/mol and in %. Which unit is it in?", ["In mmol/mol", "In %"], "40", (a1c, "%", [("2024-03-01", 5.4)]), (a1c, "mmol/mol", [("2026-03-01", 38)])),
                ("You have Glucose in mmol/L and in mg/dL. Which unit is it in?", ["In mmol/L", "In mg/dL"], "5.5", ("Glucose", "mg/dL", [("2024-03-01", 99)]), ("Glucose", "mmol/L", [("2026-03-01", 5.2)]))):
            with self.subTest(said):
                pid, row = self.two(*labs), {"test": labs[0][0], "value": value}
                got = ask(pid, [row])
                self.assertEqual([[q["said"], q["must"], [o["said"] for o in q["options"]], q["picked"]] for q in got["asks"]], [[said, True, [*options, "No unit"], None]])
                self.assertFalse(got["can_save"])
                for way, unit in ((f"In {units.said(x[1])}", x[1]) for x in labs):
                    a, b = ask(pid, [row], answers=unit_of(got, way)), ask(pid, [row | {"unit": unit}])
                    self.assertEqual(*([x[k] for k in ("said", "flags", "problems", "button")] for x in (a, b)), way)
                    self.assertEqual(len(a["asks"]), len(b["asks"]) + 1)
                none = ask(pid, [row], answers=unit_of(got, "No unit"))["said"][1]
                self.assertIn(f"No unit: last time it was in {options[0][3:]}.", none)
                self.assertNotIn("Last time it was 55", none)

    def test_the_last_one_said_is_the_newest(self):
        pid = self.two(("Neutrophils", "%", [("2024-03-01", 55)]), ("Neutrophils", "K/uL", [("2026-03-01", 3.2)]))
        said = ask(pid, [{"test": "Neutrophils", "value": "3.4", "unit": "%"}])["said"][1]
        self.assertIn("An earlier one was 55 %.", said)
        self.assertNotIn("ast time", said)

    def test_the_newest_had_no_unit(self):
        pid = self.two(("Hemoglobin A1c", "%", [("2024-03-01", 5.4)]), ("Hemoglobin A1c", "", [("2026-03-01", 5.5)]))
        got = ask(pid, [self.A1C])
        self.assertEqual([q["said"] for q in got["asks"]], ["The last Hemoglobin A1c with a unit was in %. Is this one too?"])
        self.assertIn("No unit: the last one with a unit was in %.", ask(pid, [self.A1C], answers=unit_of(got, "No unit"))["said"][1])
        self.assertEqual([q["said"] for q in ask(pid, [self.A1C, self.A1C | {"value": "6.6"}])["asks"]],
                         [f"The last Hemoglobin A1c with a unit was in %. Is {v} too?" for v in ("6.5", "6.6")])

    def test_a_unit_too_long_to_type_isnt_asked_about(self):
        long = "milligrams per decilitre of blood"
        self.assertGreater(len(long), phone_type.MOST["unit"])
        got = ask(self.two(("Zzyzx factor", long, [("2026-03-01", 5)])), [{"test": "Zzyzx factor", "value": "6"}])
        self.assertEqual([got["asks"], got["can_save"]], [[], True])
        got = ask(self.two(("Zzyzx factor", "\u3164", [("2026-03-01", 5)])), [{"test": "Zzyzx factor", "value": "6"}])
        self.assertEqual([got["asks"], got["can_save"]], [[], True], "nor one that can't be seen")

    def test_a_unit_is_said_without_what_cant_be_seen(self):
        pid = self.two(("Zzyzx factor", "mg\u200b/\u3164dL", [("2026-03-01", 5)]))
        got = ask(pid, [{"test": "Zzyzx factor", "value": "6"}])
        got = ask(pid, [{"test": "Zzyzx factor", "value": "6"}], answers=unit_of(got, "Yes, in mg/dL"))
        self.assertIn("Zzyzx factor 6 mg/dL,", got["said"][1])
        self.assertNotRegex(json.dumps(got, ensure_ascii=False), "[\u200b\u3164]")

    def test_never_had_one(self):
        pid = profile("No unit at all", [lab("INR", "", [["2026-01-01T08:00:00", 1.0, None, None, "", "1.0"]])])
        self.assertEqual(ask(pid, [{"test": "INR", "value": "1.1"}])["asks"], [])


class Slips(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.pid = profile("Slips", [hb(12.1, 11.2)])

    def problems(self, status=200, rows=None, **sent):
        got = ask(self.pid, rows, status, **sent)
        self.assertFalse(got["can_save"])
        return [(p["row"], p["field"], p["said"]) for p in got["problems"]]

    def value(self, **r):
        was = count(self.pid)
        said = self.problems(rows=[HB | {"value": "12.3"}, HB | r])
        self.assertEqual(self.problems(400, rows=[HB | {"value": "12.3"}, HB | r], save=True), said)
        self.assertEqual(count(self.pid), was)
        self.assertEqual({p[0] for p in said}, {1})
        return [p[1:] for p in said]

    def test_a_comma_that_can_be_two_things_is_asked_about(self):
        for v, said in (("11, 4", "Write it with a point, not a comma: 11.4."), ("1,250", "It can be read two ways. Type 1250, or 1.25."),
                        ("1,234.5", "Write it without the comma: 1234.5."), ("0,500", "Write it with a point, not a comma: 0.500."), ("1,234,567", "Write it without the comma: 1234567."),
                        ("1,25,5", phone_type.NOT_A_NUMBER), ("1.2,5", phone_type.NOT_A_NUMBER), ("2,5-3.5", "Write it with a point, not a comma: 2.5-3.5."),
                        ("2,5-1,250", "Write it as 2.5-1250."), ("11\u066c4", "Write it with a point, not a comma: 11.4.")):
            self.assertEqual(self.value(value=v), [("value", said)], v)
            self.assertEqual([p["said"] for p in ask(self.pid, [{"test": "Urine test", "value": v}])["problems"]], [said], v)   # (whatever the row)
        for end in ("low", "high"):
            self.assertEqual(self.value(**{end: "11, 7"}), [(end, "Write it with a point, not a comma: 11.7.")])
            self.assertEqual(self.value(**{end: "1,250"}), [(end, "It can be read two ways. Type 1250, or 1.25.")])

    def test_a_comma_read_two_ways(self):
        """In thousands or for the decimals: both are said, and each as typed is just that number. Beside words, in a row that takes a list, it may be one too, and that's asked."""
        for v, thousand, point in (("1,000", "1000", "1"), ("10,500", "10500", "10.5"), ("100,050", "100050", "100.05"), ("1,250", "1250", "1.25")):
            self.assertEqual(self.value(value=v), [("value", f"It can be read two ways. Type {thousand}, or {point}.")], v)
            for typed in (thousand, point):
                self.assertTrue(ask(self.pid, [HB | {"value": typed, "low": "", "high": ""}])["said"][1].startswith(f"Hemoglobin {typed} g/dL"), typed)
        got = lambda v: ask(self.pid, [{"test": "HPV types", "value": v}])["problems"]   # noqa: E731
        for v, one, two in (("16,180 detected", "16180 detected, or 16.18 detected", "16 and 180 detected"), ("HPV 16,180", "HPV 16180, or HPV 16.18", "HPV 16 and 180")):
            self.assertEqual([p["said"] for p in got(v)], [f"Is this a list, or one number? Write {one} for a number, or {two} for a list."])
            self.assertEqual([got(x) for x in (*one.split(", or "), two)], [[]] * 3)
        for v, thousand, point in (("HPV 1,000", "HPV 1000", "HPV 1"), ("1,000 seen", "1000 seen", "1 seen"), ("more than 1,050", "more than 1050", "more than 1.05")):   # (no list has a 000 in it)
            self.assertEqual([p["said"] for p in got(v)], [f"It can be read two ways. Type {thousand}, or {point}."])
        self.assertEqual([p["said"] for p in got("6,05 detected")], ["Write it with a point, not a comma: 6.05 detected."])
        self.assertEqual(got("6,05 abnormal"), [])

    def test_whats_beside_the_number_is_in_whats_to_type(self):
        """A sign, a span's other end, a flag, a unit: what's proposed, typed, is that value with all of it, and nothing that isn't taken is proposed."""
        two, tests = "It can be read two ways. Type {}, or {}.", {"test": "Bare"}
        for v, said, typed in (
                ("<1,000", two, (("<1000", "Bare <1000, "), ("<1", "Bare <1, "))), (">1,250", two, ((">1250", "Bare >1250, "), (">1.25", "Bare >1.25, "))),
                ("≥1,250", two, (("≥1250", "Bare ≥1250, "), ("≥1.25", "Bare ≥1.25, "))), ("< 1,000", two, (("< 1000", "Bare < 1000, "), ("< 1", "Bare < 1, "))),
                ("<1,000 copies/mL", two, (("<1000 copies/mL", "Bare <1000 copies/mL, "), ("<1 copies/mL", "Bare <1 copies/mL, "))),
                ("1,250 H", two, (("1250 H", "Bare 1250, flagged high"), ("1.25 H", "Bare 1.25, flagged high"))),
                ("1,250 mg/L L", two, (("1250 mg/L L", "Bare 1250 mg/L, flagged low"), ("1.25 mg/L L", "Bare 1.25 mg/L, flagged low"))),
                ("-1,250", two, (("-1250", "Bare -1250, "), ("-1.25", "Bare -1.25, "))), ("1-1,250", two, (("1-1250", "Bare “1-1250”"), ("1-1.25", "Bare “1-1.25”"))),
                ("2-1,250", "Write it without the comma: {}.", (("2-1250", "Bare “2-1250”"),)),   # (1.25 is no end of a span from 2)
                ("<0,500", "Write it with a point, not a comma: {}.", (("<0.500", "Bare <0.500, "),)), ("0,500 mg/L H", "Write it with a point, not a comma: {}.", (("0.500 mg/L H", "Bare 0.500 mg/L, flagged high"),)),
                (">1,234,567 H", "Write it without the comma: {}.", ((">1234567 H", "Bare >1234567, flagged high"),)), ("<1 250,5", "Write it as {}.", (("<1250.5", "Bare <1250.5, "),))):
            with self.subTest(v):
                self.assertEqual([p["said"] for p in ask(self.pid, [tests | {"value": v}])["problems"]], [said.format(*(x for x, _ in typed))])
                for x, read in typed:
                    got = ask(self.pid, [tests | {"value": x}])
                    self.assertEqual(got["problems"], [])
                    self.assertTrue(got["said"][1].startswith(read), got["said"])
        both = "Its commas can be read two ways. Type both numbers without the comma, or with a point."
        for v in ("1,250-1,500", "1,250 to 1,500", "1,250-1,500 mg/L"):
            self.assertEqual([p["said"] for p in ask(self.pid, [tests | {"value": v}])["problems"]], [both], v)
            for x in (v.replace(",", ""), v.replace(",", ".")):
                self.assertEqual(ask(self.pid, [tests | {"value": x}])["problems"], [], x)
        self.assertEqual(self.value(value="1,500-1,250"), [("value", phone_type.SPAN_TURNED)])
        self.assertEqual([self.value(value=v) for v in ("about 1,250", "1,250 mg/L")], [[("value", phone_type.ALONE)], [("value", phone_type.OWN_FIELD)]])
        for end in ("low", "high"):   # (a limit is a number alone)
            for v in ("<1,250", "1,250 g/dL", "<0,500"):
                self.assertEqual(self.value(**{end: v}), [(end, phone_type.NO_LIMIT)], v)
            self.assertEqual(self.value(**{end: "-1,250"}), [(end, two.format(-1250, -1.25))])

    def test_the_hint_names_the_whole_number(self):
        """A space or an apostrophe between its thousands, as papers with a decimal comma have them: never a part of it alone, for the value or a limit."""
        for v, said in (("1 250,5", "1250.5"), ("1\u00a0250,5", "1250.5"), ("1\u202f250,5", "1250.5"), ("1'250,5", "1250.5"), ("1’250,5", "1250.5"), ("12 500,25", "12500.25"), ("250 000,5", "250000.5"),
                        ("1 250 000,5", "1250000.5"), ("-1 250,5", "-1250.5"), ("2-1 250,5", "2-1250.5"), ("<1 250,5", "<1250.5"), ("1 250,5 g/dL", "1250.5 g/dL"), ("1 25,5", None), ("5 1 250,5", None), ("1.2 250,5", None),
                        ("1 250,500", None), ("0 250,5", None), ("1,250 300", None), ("1,250'300", None), ("6,11 16", None)):
            said = f"Write it as {said}." if said else phone_type.NOT_A_NUMBER
            for f in ("value", "low", "high"):
                self.assertEqual(self.value(**{f: v}), [(f, phone_type.NO_LIMIT if f != "value" and v in ("2-1 250,5", "<1 250,5", "1 250,5 g/dL") else said)], (f, v))   # (a limit is a number alone)
        self.assertEqual(self.value(value="0,500 10^9/L"), [("value", phone_type.OWN_FIELD)])   # (beside a unit's field that's filled in)

    def test_a_dash_after_something_isnt_a_minus(self):
        for v, said in (("2-3,500", "It can be read two ways. Type 2-3500, or 2-3.5."), ("2 -3,500", "It can be read two ways. Type 2 -3500, or 2 -3.5."),
                        ("neg-6,11", phone_type.ALONE), ("-3,500", "It can be read two ways. Type -3500, or -3.5.")):
            self.assertEqual(self.value(value=v), [("value", said)], v)

    def test_another_mark_between_figures_is_no_word(self):
        for v in ("11\u060c4", "11;4", "11\u061b4", "11；4", "<11;4 g/dL"):
            self.assertEqual(self.value(value=v), [("value", phone_type.NOT_A_NUMBER)], v)
            self.assertEqual([p["said"] for p in ask(self.pid, [{"test": "Urine test", "value": v}])["problems"]], [phone_type.NOT_A_NUMBER], v)

    def test_a_flag_or_a_span_after_what_may_be_a_list(self):
        """Asked about where nothing in the row or its lab says it's a number; else it's one."""
        for v, one, two in (("16,18 abnormal", "16.18", "16 and 18"), ("16,18 critical", "16.18", "16 and 18"), ("16,18 A", "16.18", "16 and 18"), ("6,11-16", "6.11", "6 and 11"), ("6,11 to 16", "6.11", "6 and 11")):
            self.assertEqual([p["said"] for p in ask(self.pid, [{"test": "HPV types", "value": v}])["problems"]], [f"Is this a list, or one number? Write {v.replace(one.replace('.', ','), one)} for a number, or {v.replace(one.replace('.', ','), two)} for a list."], v)
            for wrote in (one, two):   # (what it says to write is taken)
                self.assertEqual(ask(self.pid, [{"test": "HPV types", "value": v.replace(one.replace(".", ","), wrote)}])["problems"], [], (v, wrote))
            for more in ({"unit": "g/dL"}, {"high": "20"}, {"test": "Hemoglobin"}):   # (its unit, its range, its lab's numbers)
                self.assertEqual(ask(self.pid, [{"test": "HPV types", "value": v, **more}])["problems"], [], (v, more))
        for v in ("0,5 abnormal", "<6,11 abnormal", "0,5-1,5", "11,4 g/dL H", "2,5-3,5 %", "6,11"):
            self.assertEqual(ask(self.pid, [{"test": "HPV types", "value": v}])["problems"], [], v)

    def test_a_list_is_never_made_a_number(self):
        """"6,11 detected" is types 6 and 11 on a paper: asked about, with the list's form only where a list is taken."""
        for v, one, two in (("6,11 detected", "6.11", "6 and 11"), ("6,11 seen", "6.11", "6 and 11"), ("16,18 positive", "16.18", "16 and 18"), ("16,18 negative", "16.18", "16 and 18"),
                            ("6,11 reactive", "6.11", "6 and 11"), ("6, 11 detected", "6.11", "6 and 11"), ("6,11 and 16", "6.11", "6 and 11"), ("HPV 6,11", "6.11", "6 and 11")):
            as_one, as_list = (re.sub(r"\d+, ?\d+", x, v) for x in (one, two))
            why = f"Is this a list, or one number? Write {as_one} for a number"
            self.assertEqual([p["said"] for p in ask(self.pid, [{"test": "HPV types", "value": v}])["problems"]], [f"{why}, or {as_list} for a list."], v)
            self.assertEqual(self.value(value=v), [("value", f"{why}." if v.endswith(("detected", "seen")) else phone_type.NOT_A_NUMBER if v == "6,11 and 16" else phone_type.ALONE)], v)   # (a row of numbers takes few words)
            self.assertEqual(ask(self.pid, [{"test": "HPV types", "value": as_list}])["said"][1].split("”")[0], f"HPV types “{as_list}")   # (what it says to write is taken)
        for v in ("<0,5 detected", "0,5 detected", "-1,5 seen"):   # (never a list)
            self.assertIn("Write it with a point, not a comma: ", self.value(value=v)[0][1])

    def test_a_comma_for_the_decimals_is_a_point(self):
        """Said, marked and kept as if it had been typed with a point; no comma reaches the records."""
        for v, point in (("11,4", "11.4"), ("<0,5", "<0.5"), (",5", "0.5"), ("-,5", "-0.5"), ("11,75", "11.75"), ("1,2345", "1.2345"), ("1234,5", "1234.5"), ("１１，４", "11.4"), ("11,4 H", "11.4 H"),
                         ("11,4 g/dL", "11.4 g/dL"), ("2,5-3", "2.5-3"), ("2-3,5", "2-3.5"), ("6,11", "6.11"), ("11,4 g/dL H", "11.4 g/dL H"), ("none to 2,5", "none to 2.5")):
            pid = profile("Comma")
            got, want = (ask(pid, [HB | r]) for r in ({"value": v, "low": "11,7", "high": "15，5"}, {"value": point}))
            self.assertEqual([got["problems"], got], [[], want], v)
            save(pid, [HB | {"value": v, "low": "11,7", "high": "15,5"}], mark=want["mark"])
            d = records.assemble(made.DB, pid)
            kept = [x for s in d["labs"] for p in [*s["pts"], *s["txt"]] for x in p] + [r for x in d["details"].values() for r in x.get("rows") or []]
            self.assertNotRegex(json.dumps(kept, ensure_ascii=False, separators=(", ", ": ")), r"\d,\d")
            self.assertIn(point if "-" in point[1:] else point.replace(" g/dL", ""), [str(x) for x in kept if isinstance(x, (str, float))])
            for again in (v, point):   # (here already, typed either way)
                self.assertIsNotNone(ask(pid, [HB | {"value": again}])["already"], v)
        self.assertEqual(self.value(value="12,3"), [("test", "This is the same as result 1.")])
        self.assertEqual(self.value(low="15,5", high="11,7"), [("low", phone_type.TURNED)])
        for r in ({"value": "55,5", "unit": "mL/min/1.73 m2"}, {"value": "55,5 mL/min/1.73 m2"}):
            self.assertTrue(ask(self.pid, [{"test": "eGFR", **r}])["said"][1].startswith("eGFR 55.5 mL/min/1.73 m"), r)
        self.assertEqual(ask(self.pid, [{"test": "Reticulocytes", "value": "2,5-3,5 %"}])["said"][1].split(",")[0], "Reticulocytes “2.5-3.5 %”")
        self.assertEqual(self.value(value="2,5-3,5 %"), [("value", phone_type.OWN_FIELD)])   # (as with points, beside a unit's field that's filled in)
        self.assertIn("“Positive, weak”", ask(self.pid, [{"test": "Culture", "value": "Positive, weak"}])["said"][1])

    def test_a_number_written_wrong_is_never_kept_as_words(self):
        for v in ("11..4", "11.4.2", "11 4", "1O.2", "11·4", "1e999", "11."):
            self.assertEqual(self.value(value=v), [("value", phone_type.NOT_A_NUMBER)], v)
        for v in ("1+", "1:40", "2-5 /hpf", "Not detected", "Positive, weak"):
            self.assertEqual(ask(self.pid, [{"test": "Urine test", "value": v}])["said"][1], f"Urine test “{v}”, given in words, so not judged. {phone_type.NEW_LAB}")

    def test_a_value_with_a_figure_is_a_number_where_numbers_are(self):
        for v in ("114 g/L", "11.4 mg/dL", "11.4 mmol/L", "11.4%", "11.4 g/L H"):
            self.assertEqual(self.value(value=v), [("value", phone_type.OWN_FIELD)], v)
        odd = ("O", "l", "1S", "S1", "11.4e", "11.4*", "11_4", "–11.4", "A1", "11²")
        for v in odd:
            self.assertEqual(self.value(value=v), [("value", phone_type.NOT_A_NUMBER)], v)
            if v != "1S":   # (with no unit of its own that's a second, and said so)
                self.assertEqual(self.value(value=v, unit="", low=""), [("value", phone_type.NOT_A_NUMBER)], v)   # (a range alone)
            if v != "1S":
                self.assertEqual(self.value(value=v, unit="", low="", high=""), [("value", phone_type.NOT_A_NUMBER)], v)   # (its lab has numbers)
        for v in ("1+", "4+", "1:80", "Positive", "Non-reactive"):
            self.assertEqual(ask(self.pid, [HB | {"value": v, "unit": "", "low": "", "high": ""}])["problems"], [], v)
        for v in ("O", "A1", "1+", "1:80", "Type 2"):
            self.assertEqual(ask(self.pid, [{"test": "Blood group", "value": v}])["said"][1], f"Blood group “{v}”, given in words, so not judged. {phone_type.NEW_LAB}")
        self.assertEqual(ask(self.pid, [HB | {"value": "Positive"}])["problems"], [])

    SHAPES = ("2-5", "2 – 5", "2 to 5", "0.5-1.5", "1:80", "<1:80", "≥ 1:80", "1+", "4+", "<20 detected", "5 seen", "5 cells seen", "-5 observed", "2-5 seen", "2 or a found", "none to 2", "Rare - 5")

    def test_words_with_figures_as_papers_have_them(self):
        """A span, a titer, a step, a number with plain words after it: kept as words with a unit, a range and a lab of numbers, never a point."""
        for v in self.SHAPES:
            pid = profile("Shapes", [lab("Urine WBC", "/hpf", [["2026-02-01T08:00:00", 3, 0, 5, "", "3"]])])
            for n, (sent, said) in enumerate((({"unit": "/hpf", "low": "0", "high": "5"}, f"“{v}” /hpf, kept as words, so not compared with the range 0–5"),
                                              ({"high": "5"}, f"“{v}”, kept as words, so not compared with the range ≤ 5"), ({"unit": "/hpf"}, f"“{v}” /hpf, given in words, so not judged"),
                                              ({}, f"“{v}”, given in words, so not judged"))):
                day = f"2026-10-0{n + 1}"
                got = save(pid, [{"test": "Urine WBC", "value": v, **sent}], day=day)
                self.assertEqual([got["problems"], got["asks"], got["said"][1]], [[], [], f"Urine WBC {said}"], (v, sent))
                self.assertEqual([(t.said, t.flag, s.unit) for s in ready(pid) for t in s.texts if t.day == day], [(v, None, sent.get("unit", ""))])
            self.assertEqual([p.day for s in ready(pid) for p in s.points], ["2026-02-01"])   # (no point on the chart)
            row = [x["value"] for g in phone_labs.labs(made.DB, pid, made.UID)["groups"] if g["name"] == phone_labs.IN_WORDS for x in g["labs"]]
            self.assertIn((v, None), [(x["said"], x["flag"]) for x in row])

    def test_what_is_still_a_number_written_wrong(self):
        for v, why in (("114 g/L approx", phone_type.OWN_FIELD), ("2-5 mg/dL", phone_type.OWN_FIELD), ("2-5%", phone_type.OWN_FIELD), ("11.4e", phone_type.NOT_A_NUMBER), ("5seen", phone_type.NOT_A_NUMBER),
                       ("2-S", phone_type.NOT_A_NUMBER), ("1:8O", phone_type.NOT_A_NUMBER), ("11:4", phone_type.NOT_A_NUMBER), ("--5 seen", phone_type.NOT_A_NUMBER), ("2--5", phone_type.NOT_A_NUMBER),
                       ("5+", phone_type.NOT_A_NUMBER), ("about 11.4", phone_type.ALONE), ("5 seen 3", phone_type.NOT_A_NUMBER), ("5.1.2 seen", phone_type.NOT_A_NUMBER),
                       ("5-2", phone_type.SPAN_TURNED), ("5 to 2 seen", phone_type.SPAN_TURNED),
                       ("2-5-7", phone_type.SPAN_LONG), ("2 to 5 to 7", phone_type.SPAN_LONG), ("1:80:2", phone_type.SPAN_LONG)):
            self.assertEqual(self.value(value=v), [("value", why)], v)
            if why in (phone_type.SPAN_TURNED, phone_type.SPAN_LONG):   # (whatever the row)
                self.assertEqual([p["said"] for p in ask(self.pid, [{"test": "Urine test", "value": v}])["problems"]], [why], v)

    def test_only_listed_words_may_stand_by_a_number(self):
        """A number with any other word by it is asked for alone: "7.1 verified" is mostly a critical one, which as words nothing would flag."""
        for v in ("7.1 repeated", "7.1 verified", "7.1 low repeated", "7.1 ok", "7.1 crit low", "7.1 is low", "7.1 seen verified", "2-5 repeated", "11.4 gdL", "7.1 mmols", "7.1 per cent", "7 point one",
                  "<20 confirmed", "Hb-7.1", "HGB - 7.1", "approx - 7.1", "up to 5", "Hb 7.1", "seen to 5"):
            for more in ({}, {"unit": "", "low": ""}, {"unit": "", "low": "", "high": ""}):   # (a unit and a range, a limit alone, a lab with numbers)
                self.assertEqual(self.value(value=v, **more), [("value", phone_type.ALONE)], (v, more))
        for v in ("7.1 of", "7.1 to a", "7.1 not"):   # (words that only join)
            self.assertEqual(self.value(value=v), [("value", phone_type.ALONE)], v)
        for v in ("1200 cells", "1.2 cells", "50000 copies", "1200 cells low"):   # (a count and its unit: a low or high one is flagged as a number)
            self.assertEqual(self.value(value=v), [("value", phone_type.OWN_FIELD)], v)
        for v in ("none to 2", "No - 1", "few–5", "occasional to 3", "Trace - 1", "negative to 1", "5 cells or colonies found", "<20 copies detected", "20 weeks", "7.1 detected (present)", "<20 not detected"):
            self.assertEqual(ask(self.pid, [HB | {"value": v}])["problems"], [], v)

    def test_a_flag_of_words_is_said_as_labs_has_it(self):
        for v, flag in (("2-5 seen high", "high"), ("<20 detected HH", "high"), ("2-5 L", "low"), ("Positive H", None), ("5 seen low", "low"), ("2-5 seen", None), ("Positive", None)):
            for n, more in enumerate(({"unit": "g/dL", "low": "11.7", "high": "15.5"}, {})):
                pid = profile("Word flags")
                got = save(pid, [{"test": "Hemoglobin", "value": v, **more}])
                (s, t), = [(s, t) for s in ready(pid) for t in s.texts]
                self.assertEqual((t.said, t.flag, len(s.points)), (v, flag, 0))
                self.assertEqual(got["said"][1], f"Hemoglobin “{v}”{'' if n else ' g/dL'}, " + (f"flagged {t.flag}, " if t.flag else "")
                                 + ("given in words, so not judged" if n else "kept as words, so not compared with the range 11.7–15.5"))

    def test_words_are_said_in_their_charts_unit(self):
        pid = profile("Chart's unit")
        got = save(pid, [{"test": "Hemoglobin", "value": "11.4", "unit": "g/dL"}, {"test": "Hemoglobin", "value": "5 seen", "unit": "mg/L"}])
        s, = [s for s in ready(pid) if s.texts]
        self.assertTrue(got["said"][2].startswith(f"{s.name} “5 seen” {s.unit}, "), (got["said"], s.unit))

    def test_other_keyboards_figures(self):
        line = lambda **r: ask(self.pid, [HB | r])["said"][1]   # noqa: E731
        for v in ("１１.４", "１１．４", "١١٫٤", "११.४"):
            self.assertEqual(line(value=v), "Hemoglobin 11.4 g/dL, below 11.7–15.5", v)
        self.assertEqual(line(low="１１.７", high="١٥٫٥"), "Hemoglobin 11.4 g/dL, below 11.7–15.5")
        self.assertTrue(line(value="−11.4").startswith("Hemoglobin -11.4 g/dL, below"))

    def test_the_unit_is_said_once(self):
        pid = profile("Once said")
        for n, (v, unit, said) in enumerate((("11.4g/dL", "g/dL", "11.4"), ("11.4 g/dL", "", "11.4"), ("11.4 g/dL H", "g/dL", "11.4"), ("<5 g/dL", "g/dL", "<5"))):
            day = f"2026-10-0{n + 1}"
            got = save(pid, [{"test": "Hemoglobin", "value": v, "unit": unit}], day=day)
            self.assertTrue(got["said"][1].startswith(f"Hemoglobin {said} g/dL, "), got["said"])
            self.assertEqual([(p.said, s.unit) for s in ready(pid) for p in s.points if p.day == day], [(said, "g/dL")])
        pid = profile("Theirs", [lab("Body temperature", "Cel", [["2026-02-01T08:00:00", 37, None, None, "", "37 Cel"]])])
        self.assertIn("Last time it was 37 °C.", ask(pid, [{"test": "Body temperature", "value": "3.7", "unit": "Cel"}])["said"][1])   # (an import's own, too)

    def test_what_is_missing_or_turned_round(self):
        self.assertEqual(self.value(value=""), [("value", phone_type.NO_VALUE)])
        self.assertEqual(self.value(test=" "), [("test", phone_type.NO_TEST)])
        self.assertEqual(self.value(low="15.5", high="11.7"), [("low", phone_type.TURNED)])
        self.assertEqual(self.value(high="about 15"), [("high", phone_type.NO_LIMIT)])
        self.assertEqual(self.value(value="12.30"), [("test", "This is the same as result 1.")])
        self.assertEqual(self.value(test="HGB", value="12.3"), [("test", "This is the same as result 1.")])   # (the same lab by another name)
        self.assertEqual(self.value(unit="g" * 31), [("unit", "This unit is too long: 30 characters at most.")])
        self.assertEqual(self.value(test="x" * 121), [("test", "This name is too long: 120 characters at most.")])

    def test_a_day_or_time_to_come(self):
        """The person's own day: past midnight in Tokyo it's tomorrow, which a clock in New York wouldn't take."""
        for day, time_, field, said in (("2026-11-21", "", "day", phone_type.AHEAD), ("2027-04-03", "", "day", phone_type.AHEAD), (TODAY, "12:01", "time", phone_type.TIME_AHEAD),
                                        ("", "", "day", phone_type.NO_DAY), ("18/11/2026", "", "day", phone_type.NOT_A_DAY), ("2026-02-30", "", "day", phone_type.NOT_A_DAY),
                                        ("2026-11-18T10:00", "", "day", phone_type.NOT_A_DAY), ("0226-11-18", "", "day", phone_type.NOT_A_DAY), (DAY, "25:00", "time", phone_type.NOT_A_TIME)):
            for sent in ({"rows": [HB]}, {"kind": "visit", "title": "Checkup"}):
                self.assertEqual(self.problems(day=day, time=time_, **sent), [(None, field, said)], (day, time_))
                self.problems(400, day=day, time=time_, save=True, **sent)
        self.assertEqual(ask(self.pid, [HB], day=TODAY, time="11:59")["said"][0], "Fri, Nov 20, 2026, 11:59\u00a0AM, today")
        self.assertEqual(ask(self.pid, [HB], day=TODAY, time="12:00")["problems"], [])   # (this very minute has come)
        for time_, at in (("8:30 AM", "8:30\u00a0AM"), ("08:30", "8:30\u00a0AM"), ("8:30\u00a0am", "8:30\u00a0AM"), ("8:30 p.m.", "8:30\u00a0PM"), ("12:05AM", "12:05\u00a0AM"), ("12:30 PM", "12:30\u00a0PM"),
                          ("8 AM", "8:00\u00a0AM"), ("8.30 pm", "8:30\u00a0PM"), ("8 p.m.", "8:00\u00a0PM"), ("12am", "12:00\u00a0AM")):
            self.assertEqual(ask(self.pid, [HB], day=DAY, time=time_)["said"][0], f"Wed, Nov 18, 2026, {at}, 2 days ago", time_)
        for time_ in ("13:05 PM", "0:30 AM", "8:30 XM", "8:3 AM", "8:300 AM", "24:00", "13 PM", "0 AM", "8.3 pm", "8", "8.30", "٨ AM"):
            self.assertEqual(self.problems(rows=[HB], day=DAY, time=time_), [(None, "time", "Write the time like 8:30 AM.")], time_)
        self.addCleanup(made.seen_as)
        made.seen_as(zone="Asia/Tokyo")
        self.assertEqual(form(self.pid)["today"], "2026-11-21")
        self.assertEqual(ask(self.pid, [HB], day="2026-11-21")["problems"], [])
        self.assertEqual(self.problems(rows=[HB], day="2026-11-22"), [(None, "day", phone_type.AHEAD)])

    def test_day_and_month_swapped_can_be_read(self):
        self.assertEqual([ask(self.pid, [HB], day=d)["said"][0] for d in ("2026-04-03", "2026-03-04", "2024-03-04")],
                         ["Apr 3, 2026, 7 months ago", "Mar 4, 2026, 8 months ago", "Mar 4, 2024, 2 years ago"])

    def test_a_flag_beside_each_line(self):
        """"flags": one for each line said, the day's none."""
        got = ask(self.pid, [HB, {"test": "Platelets", "value": "250", "unit": "K/uL", "low": "150", "high": "400"}, {"test": "Culture", "value": "Positive"}])
        self.assertEqual(len(got["flags"]), len(got["said"]))
        self.assertEqual(got["flags"], [None, {"flag": "low", "flag_said": phone_labs.FLAG_SAID["low"]}, None, None])
        visit = ask(self.pid, kind="visit", day=DAY, title="Checkup", who="Dr. Lee")
        self.assertEqual(visit["flags"], [None] * len(visit["said"]))

    def test_far_from_the_last_one(self):
        line = lambda **r: ask(self.pid, [HB | r])["said"][1]   # noqa: E731
        self.assertEqual(line(value="114"), "Hemoglobin 114 g/dL, above 11.7–15.5. Last time it was 11.2 g/dL.")
        self.assertEqual(line(value="1.14"), "Hemoglobin 1.14 g/dL, below 11.7–15.5. Last time it was 11.2 g/dL.")
        self.assertEqual(line(), "Hemoglobin 11.4 g/dL, below 11.7–15.5")
        self.assertEqual(line(value="114", unit="g/L", low="117", high="155"), "Hemoglobin 114 g/L, below 117–155")   # (the same in another unit)
        self.assertIn("Last time it was 11.2 g/dL", line(unit="g/L"))
        self.assertIn("Last time it was 11.2 g/dL", line(value="0"))
        self.assertEqual(line(unit=""), "Hemoglobin 11.4, below 11.7–15.5. No unit: last time it was in g/dL. It starts another chart of this lab.")

    def test_two_values_for_one_time(self):
        two = [HB, HB | {"value": "11.5"}, {"test": "Culture", "value": "Negative"}, {"test": "Culture", "value": "Positive"}]
        got = ask(self.pid, two)
        self.assertEqual([got["problems"], got["can_save"]], [[], True])
        self.assertEqual([x.partition("Result ")[2] for x in got["said"][1:]], ["", "1 is the same test at the same time.", "", "3 is the same test at the same time."])
        pid = profile("Another value", [hb(12.1, days=(DAY,)), lab("Culture", "", [], txt=[[f"{DAY}T08:00:00", "Negative"]])])
        line = lambda r, **more: ask(pid, [r], **more)["said"][1]   # noqa: E731
        self.assertTrue(line(HB).endswith(". That day has another already: 12.1 g/dL."), line(HB))
        self.assertTrue(line(HB, time="08:10").endswith(". That time has another already: 12.1 g/dL."))
        self.assertTrue(line({"test": "Culture", "value": "Positive"}).endswith(". That day has another already: “Negative”."))
        self.assertNotIn("another", line(HB, time="19:00"))
        self.assertNotIn("another", line(HB, day="2026-11-17"))
        self.assertTrue(ask(pid, [HB])["can_save"])

    def test_a_day_before_they_were_born(self):
        pid = profile("Born")
        put(pid, person__birthDate="1980-04-03")
        born = "This is before the birth date, Apr 3, 1980."
        for sent in ({"rows": [HB]}, {"kind": "visit", "title": "Checkup"}):
            self.assertTrue(ask(pid, day="1926-04-03", **sent)["said"][0].endswith(f"100 years ago. {born}"))
            self.assertEqual([ask(pid, day="1926-04-03", **sent)["can_save"], ask(pid, day="1980-04-03", **sent)["said"][0].count(born)], [True, 0])

    def test_nothing_is_cut_unsaid(self):
        """White space and marks are taken out before a length is judged, and what's far too long is said to be."""
        got = ask(self.pid, kind="visit", day=DAY, note="a" + " " * 16500 + "END")
        self.assertEqual(got["said"][-1], "Note: a END")
        self.assertEqual(ask(self.pid, [HB | {"test": "Hemo" + "\u200b" * 3000 + "globin"}])["said"][1], "Hemoglobin 11.4 g/dL, below 11.7–15.5")
        long = " " * 50000 + "END"
        self.assertEqual(ask(self.pid, kind="visit", day=DAY, title="Checkup", note="a" + long)["problems"], [{"row": None, "field": "note", "said": "This note is too long: 4,000 characters at most."}])
        self.assertEqual([(p["field"], p["said"][:-9]) for p in ask(self.pid, [HB | {"test": "a" + long, "value": "1" + long}])["problems"]],
                         [("test", f"This name is too long: {phone_type.MOST['test']} characters"), ("value", "This result is too long: 60 characters")])

    def test_a_name_nobody_knows(self):
        self.assertEqual(ask(self.pid, [HB | {"test": "Hemglobin"}])["said"][1], f"Hemglobin 11.4 g/dL, below 11.7–15.5. {phone_type.NEW_LAB}")

    def test_nothing_sent_is_said_back_where_it_cannot_be_read(self):
        for body in (None, [], "Secret", {"kind": "Secret"}, {"kind": ["Secret"]}, {"kind": "labs", "rows": "Secret"}, {"kind": "labs", "rows": ["Secret"]},
                     {"kind": "labs", "day": DAY, "rows": [{"test": {"Secret": 1}}]}, {"kind": "labs", "day": 5, "rows": []}, {"kind": "visit", "note": ["Secret"]},
                     {"kind": "labs", "day": DAY, "rows": [HB], "answers": ["Secret"]}, {"kind": "labs", "day": DAY, "rows": [{}] * 101}):
            r = inside("POST", f"/api/profiles/{self.pid}/phone/type", body)
            self.assertEqual(r.status_code, 400, body)
            self.assertNotIn(b"Secret", r.body)
        self.assertEqual(ask(self.pid, [{}, {"unit": "g/dL"}])["button"], None)
        self.assertEqual(save(self.pid, [{}], 400)["detail"], phone_type.NOTHING)
        self.assertEqual(inside("POST", "/api/profiles/999/phone/type", {"kind": "labs", "rows": []}).status_code, 404)
        self.assertEqual(inside("GET", "/api/profiles/999/phone/type").status_code, 404)


class Yours(unittest.TestCase):
    maxDiff = None

    def lands(self, pid, name, unit, value="3.3"):
        """What's typed by the name is said by it, and is on that lab afterwards, no other lab made or changed."""
        was = {s.key: (s.name, len(s.points)) for s in ready(pid)}
        key = shown(pid)[name].key
        got = save(pid, [{"test": name, "value": value, "unit": unit}])
        self.assertTrue(got["said"][1].startswith(f"{name} {value}"), got["said"])
        now = {s.key: (s.name, len(s.points)) for s in ready(pid)}
        self.assertEqual(now, {**was, key: (name, was[key][1] + 1)})

    def test_the_labs_labs_lists_by_its_names_the_latest_first(self):
        pid = profile("Yours", [hb(12.1, 11.2), lab("Platelet Count", "K/uL", [["2026-09-01T08:00:00", 250, 150, 400, "", "250"]]), lab("INR", "", [["2026-01-01T08:00:00", 1.0, None, None, "", "1.0"]]),
                                lab("Zinc", "ug/dL", [["2026-02-01T08:00:00", 90, 60, None, "", "90"]]), lab("Culture", "", [], txt=[["2026-10-01T08:00:00", "Negative"]]),
                                lab("Copper", "ug/dL", [["2026-03-01T08:00:00", 90, None, None, "", "90"]])])
        got = form(pid)
        self.assertEqual(got["yours"], [
            {"name": "Culture", "unit": "", "hint": None}, {"name": "Platelets", "unit": "K/uL", "hint": "Range last time: 150–400 K/µL"},
            {"name": "Hemoglobin", "unit": "g/dL", "hint": "Range last time: 11.7–15.5 g/dL"}, {"name": "Copper", "unit": "ug/dL", "hint": "Unit last time: µg/dL"},
            {"name": "Zinc", "unit": "ug/dL", "hint": "Range last time: ≥ 60 µg/dL"}, {"name": "INR", "unit": "", "hint": None}])
        listed = [x["name"] for g in phone_labs.labs(made.DB, pid, made.UID)["groups"] for x in g["labs"]]
        self.assertEqual(sorted(set(listed)), sorted(x["name"] for x in got["yours"]))
        self.assertFalse({"Hemoglobin", "Platelets", "Platelet Count"} & set(got["labs"]))
        self.assertIn("Potassium", got["labs"])
        self.assertEqual(got["today"], TODAY)

    def test_the_hint_has_the_unit_range_and_laboratory_of_the_last_report(self):
        pid = profile("Hint")
        save(pid, [{**HB, "low": "", "high": ""}], day="2026-03-01", lab="Willow Creek")
        save(pid, [{**HB, "value": "114", "unit": "g/L", "low": "117", "high": "155"}], day="2026-06-01", lab="Quest")
        self.assertEqual(form(pid)["yours"], [{"name": "Hemoglobin", "unit": "g/L", "hint": "Range last time: 117–155 g/L, Quest"}])

    def test_the_hint_after_a_result_without_a_unit(self):
        pid = profile("No unit", [hb(12.1, 11.2)])
        was = form(pid)["yours"]
        self.assertEqual(was[0]["hint"], "Range last time: 11.7–15.5 g/dL")
        for day in ("2026-11-10", "2026-11-11"):
            rows = [{"test": "Hemoglobin", "value": "11.9"}]
            save(pid, rows, day=day, answers=unit_of(ask(pid, rows, day=day), "No unit"))
        self.assertEqual(form(pid)["yours"], was)
        self.assertIn("No unit: the last one with a unit was in g/dL.", ask(pid, [{"test": "Hemoglobin", "value": "11.8"}])["said"][1])
        pid = profile("No unit first", [lab("Hemoglobin", "", [["2026-01-04T08:00:00", 11.9, None, None, "", "11.9"]]), hb(12.1, 11.2)])
        self.assertIn("No unit: last time it was in g/dL.", ask(pid, [{"test": "Hemoglobin", "value": "11.8"}])["said"][1])

    def test_every_name_offered_goes_in_its_lab(self):
        empty = profile("Every name")
        names = form(empty)["labs"]
        self.assertEqual(len(names), len(common.lab_defs()))
        got = [x for i in range(0, len(names), 100) for x in save(empty, [{"test": n, "value": "1", "unit": "x"} for n in names[i:i + 100]])["said"][1:]]
        self.assertEqual(sorted(got), sorted(f"{n} 1 x, no reference range" for n in names))
        self.assertEqual({s.recorded for s in ready(empty)}, set(common.lab_defs()))
        self.assertEqual(sorted(x["name"] for x in form(empty)["yours"]), sorted(names))
        self.assertEqual(form(empty)["labs"], [])

    def test_a_lab_with_a_name_of_their_own(self):
        """Named "Iron" by them: what's typed as Iron is that lab's, though Iron is another test's name."""
        pid = profile("Own name", [lab("Ferritin", "ng/mL", [["2026-02-01T08:00:00", 3, None, None, "", "3"]])])
        put(pid, labNicknames={"Ferritin": "Iron"})
        self.assertEqual([x["name"] for x in form(pid)["yours"]], ["Iron"])
        self.lands(pid, "Iron", "ng/mL")

    def test_a_hidden_lab(self):
        """Its record hidden, a result is still in Labs (crossmatch.unlisted), so it's still theirs here."""
        pid = profile("Hidden")
        save(pid, [{"test": "Zinc", "value": "3", "unit": "ug/dL"}], day="2026-02-01")
        for e in [e for e in records.assemble(made.DB, pid)["events"] if e["k"] == "lab"]:
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": e["id"]}).status_code, 201)
        self.assertEqual([x["name"] for x in form(pid)["yours"]], [s.name for s in ready(pid)])
        self.assertEqual([x["name"] for x in form(pid)["yours"]], ["Zinc"])
        self.lands(pid, "Zinc", "ug/dL")

    def test_a_merged_lab(self):
        """One lab filed under another: the two are one here, and what's typed by either name goes in it."""
        pid = profile("Merged", [lab("Ferr Lvl", "ng/mL", [["2026-02-01T08:00:00", 3, None, None, "", "3"]], key="csv:ferr lvl|ng/mL"),
                                 lab("Iron Store", "ng/mL", [["2026-03-01T08:00:00", 3.1, None, None, "", "3.1"]], key="csv:iron store|ng/mL")])
        with dbm.transaction(made.DB):
            labmap.set_matches(made.DB, pid, [("csv-labs", "Ferr Lvl", "ng/mL", ""), ("csv", "Ferr Lvl", "ng/mL", "")], "Iron Store", {"id": made.UID, "username": "phone"})
        self.assertEqual([s.name for s in ready(pid)], ["Iron Store"])
        self.assertEqual([x["name"] for x in form(pid)["yours"]], ["Iron Store"])
        self.lands(pid, "Iron Store", "ng/mL")
        self.assertEqual(save(pid, [{"test": "Ferr Lvl", "value": "3.5", "unit": "ng/mL"}], day="2026-11-17")["said"][1], "Iron Store 3.5 ng/mL, no reference range")
        self.assertEqual({s.name: len(s.points) for s in ready(pid)}, {"Iron Store": 4})

    def test_a_lab_kept_beside_the_one_its_name_is_a_spelling_of(self):
        """"HGB" is a lab of its own here, beside Hemoglobin: what's typed as HGB is that one's, not Hemoglobin's."""
        pid = profile("Beside", [hb(12.1, 11.2), lab("HGB", "g/dL", [["2026-02-01T08:00:00", 3, None, None, "", "3"]])])
        self.lands(pid, "HGB", "g/dL")
        self.lands(pid, "Hemoglobin", "g/dL", "11.9")

    def test_a_remembered_match_never_moves_what_is_typed_by_a_labs_name(self):
        pid = profile("Remembered", [lab("Sample one", "mg/L", [["2026-02-01T08:00:00", 3, None, None, "", "3"]]), lab("Sample two", "mg/L", [["2026-02-02T08:00:00", 5, None, None, "", "5"]])])
        with dbm.transaction(made.DB):
            labmap.set_matches(made.DB, pid, [("csv", "Sample one", "mg/L", "")], "Sample two", {"id": made.UID, "username": "phone"}, move=False)
        self.lands(pid, "Sample one", "mg/L")

    def test_two_labs_of_one_name(self):
        pid = profile("Two", [lab("Ferritin", "ng/mL", [["2026-02-01T08:00:00", 3, None, None, "", "3"]]), lab("Zinc", "ug/dL", [["2026-02-02T08:00:00", 90, None, None, "", "90"]])])
        put(pid, labNicknames={"Ferritin": "Metal", "Zinc": "Metal"})
        self.assertEqual([x["name"] for x in form(pid)["yours"]], ["Metal"])
        rows = [{"test": "metal", "value": "91", "unit": "ug/dL"}]
        got = ask(pid, rows)
        a, = got["asks"]
        self.assertEqual([a["said"], a["must"], a["picked"], sorted(o["said"] for o in a["options"])],
                         ["You have more than one lab called “metal”. Which one is it?", True, None, ["Ferritin: 3 ng/mL, Feb 1, 2026", "Zinc: 90 µg/dL, Feb 2, 2026"]])
        self.assertEqual(save(pid, rows, 409)["detail"], "Answer the questions first.")
        zinc = next(o["value"] for o in a["options"] if o["said"].startswith("Zinc"))
        self.assertEqual(save(pid, rows, answers={a["id"]: zinc})["said"][1], "Metal 91 µg/dL, no reference range")
        self.assertEqual({s.recorded: len(s.points) for s in ready(pid)}, {"Ferritin": 1, "Zinc": 2})

    def creatinines(self):
        """A blood and a urine creatinine, each with its own code, recorded by one name."""
        return profile("Creatinines (fictional)", {"labs": [
            lab("Creatinine", "mg/dL", [["2026-02-01T08:00:00", 1.0, 0.6, 1.2, "", "1.0"]], loinc="2160-0", key="loinc:2160-0|mg/dL"),
            lab("Creatinine", "g/L", [["2026-03-02T08:00:00", 1.4, None, None, "", "1.4"]], "Urinalysis", loinc="2161-8", key="loinc:2161-8|g/L")],
            "events": [{"id": 1, "t": "2026-03-02T08:00:00", "k": "labitem", "title": "Creatinine", "sub": "", "hidden": 1}],
            "details": {"1": {"type": "result", "specimen": "urine", "rows": [["Creatinine", "1.4", "g/L", "", ""]]}}})

    def points(self, pid):
        return sorted((s.recorded, s.unit, [p.said for p in s.points]) for s in ready(pid))

    def test_two_tests_of_one_name(self):
        """Told apart by their codes: which it is, is asked, and none is turned into the other's unit."""
        pid, serum, urine = self.creatinines(), "Creatinine: 1.0 mg/dL, Feb 1, 2026", "Creatinine: 1.4 g/L, Mar 2, 2026, urine"
        rows = [{"test": "Creatinine", "value": "1.1", "unit": "g/L"}]
        got = ask(pid, rows)
        a, = got["asks"]
        self.assertEqual([a["said"], a["must"], a["picked"], [o["said"] for o in a["options"]]], ["You have more than one lab called “Creatinine”. Which one is it?", True, None, [serum, urine]])
        self.assertFalse(got["can_save"])
        way = {o["said"]: o["value"] for o in a["options"]}
        wrong = ask(pid, rows, answers={a["id"]: way[serum]})
        self.assertEqual([[p["field"], p["said"]] for p in wrong["problems"]], [["unit", "That Creatinine is in mg/dL here, and in g/L it would be another lab's. Type it in mg/dL."]])
        self.assertEqual([q["picked"] for q in wrong["asks"]], [way[serum]], "it can be picked again")
        said = save(pid, rows, answers={a["id"]: way[urine]})["said"][1]
        self.assertTrue(said.startswith("Creatinine 1.1 g/L"), said)
        self.assertNotIn("mg/dL", said)
        self.assertEqual(self.points(pid), [("Creatinine", "g/L", ["1.4", "1.1"]), ("Creatinine", "mg/dL", ["1.0"])])
        again = ask(pid, rows, answers={q["id"]: next(o["value"] for o in q["options"] if o["said"].endswith("urine")) for q in ask(pid, rows)["asks"] if q["id"].startswith("lab:")})
        self.assertIn("is already here", again["already"])

    def test_two_tests_of_one_name_without_the_unit(self):
        """The chart that's picked says which unit is asked about."""
        pid = self.creatinines()
        rows = [{"test": "Creatinine", "value": "1.1"}]
        a, = ask(pid, rows)["asks"]
        for of, unit, points in (("urine", "g/L", [("Creatinine", "g/L", ["1.4", "1.1"]), ("Creatinine", "mg/dL", ["1.0"])]), ("2026", "mg/dL", [("Creatinine", "g/L", ["1.4"]), ("Creatinine", "mg/dL", ["1.0", "1.1"])])):
            pid = self.creatinines()
            first, = ask(pid, rows)["asks"]
            answers = {first["id"]: next(o["value"] for o in first["options"] if o["said"].endswith(of))}
            got = ask(pid, rows, answers=answers)
            self.assertEqual([q["said"] for q in got["asks"]], [first["said"], f"Last time Creatinine was in {unit}. Is this one too?"])
            save(pid, rows, answers={**answers, **unit_of(got, f"Yes, in {unit}")})
            self.assertEqual(self.points(pid), points)

    def told_apart(self, name, other, **code):
        """Two tests of one name as an import names them now: the second told apart in its name."""
        return profile("Told apart (fictional)", {"labs": [
            lab(name, "mg/dL", [["2026-02-01T08:00:00", 1.0, 0.6, 1.2, "", "1.0"]]), lab(other, "g/L", [["2026-03-02T08:00:00", 1.4, None, None, "", "1.4"]], **code)]})

    def test_one_the_importer_told_apart_by_its_name(self):
        """By its code or by what it was measured in: which it is, is asked where the plain name is typed, never where the chart's own whole name is."""
        blood = common.canonical_lab("Glucose")
        for name, typed, other, code, plain in (("Creatinine", "creatinine", common.series_name("Creatinine", "2161-8"), {"loinc": "2161-8", "key": "loinc:2161-8"}, "Creatinine"),
                                                (blood, "Glucose", common.series_name("Glucose", None, "Urinalysis"), {}, "Glucose (urine)")):
            self.assertNotIn(other, (name, plain if code else None))
            for value, unit, on_blood, on_other in (("1.1", "g/L", "110", "1.1"), ("140", "mg/dL", "140", "1.40")):
                with self.subTest(other, unit=unit):
                    rows, pid = [{"test": typed, "value": value, "unit": unit}], self.told_apart(name, other, **code)
                    got = ask(pid, rows)
                    a, = got["asks"]
                    self.assertEqual([a["said"], a["picked"], [o["said"] for o in a["options"]], got["can_save"]],
                                     [f"You have more than one lab called “{typed}”. Which one is it?", None, [f"{name}: 1.0 mg/dL, Feb 1, 2026", f"{plain}: 1.4 g/L, Mar 2, 2026"], False])
                    save(pid, rows, answers={a["id"]: a["options"][1]["value"]})
                    self.assertEqual(self.points(pid), sorted([(name, "mg/dL", ["1.0"]), (other, "g/L", ["1.4", on_other])]))
                    pid = self.told_apart(name, other, **code)
                    a, = ask(pid, rows)["asks"]
                    save(pid, rows, answers={a["id"]: a["options"][0]["value"]})
                    self.assertEqual(self.points(pid), sorted([(name, "mg/dL", ["1.0", on_blood]), (other, "g/L", ["1.4"])]))
                    pid = self.told_apart(name, other, **code)
                    self.assertEqual(ask(pid, [{"test": other, "value": value, "unit": unit}])["asks"], [])
                    save(pid, [{"test": other, "value": value, "unit": unit}])
                    self.assertEqual(self.points(pid), sorted([(name, "mg/dL", ["1.0"]), (other, "g/L", ["1.4", on_other])]))
            pid = self.told_apart(name, other, **code)
            a, = ask(pid, [{"test": typed, "value": "1.2"}])["asks"]
            got = ask(pid, [{"test": typed, "value": "1.2"}], answers={a["id"]: a["options"][1]["value"]})
            self.assertIn("was in g/L. Is this one too?", got["asks"][1]["said"])

    def test_a_unit_that_has_a_chart_here(self):
        """A test with a chart for each of two units that can't be converted: the unit, typed or picked, says which, and nothing more is asked."""
        t = "2026-02-01T08:00:00"
        for first, (unit, other) in itertools.product(("K/µL", "%"), (("K/µL", "%"), ("%", "K/µL"))):
            two = sorted([lab("Neutrophils", "K/µL", [[t, 4.1, None, None, "", "4.1"]]), lab("Neutrophils", "%", [[t, 60, None, None, "", "60"]])], key=lambda s: s["unit"] != first)
            for typed in ("", unit):
                with self.subTest(first=first, unit=unit, typed=typed):
                    pid, rows, answers = profile("Two charts (fictional)", {"labs": two}), [{"test": "Neutrophils", "value": "4.3", "unit": typed}], {}
                    if not typed:
                        a, = ask(pid, rows)["asks"]
                        answers = {a["id"]: next(o["value"] for o in a["options"] if o["said"] == f"In {unit}")}
                    got, was = ask(pid, rows, answers=answers), {s.unit: s.recorded for s in ready(pid)}
                    self.assertEqual((len(got["asks"]), got["can_save"]), (len(answers), True))
                    self.assertTrue(got["said"][1].startswith(f"{was[unit]} 4.3 {unit}"), got["said"])
                    save(pid, rows, answers=answers)
                    self.assertEqual({(s.recorded, s.unit): len(s.points) for s in ready(pid)}, {(was[unit], unit): 2, (was[other], other): 1})
            for units_ in ((unit, other), (other, unit)):   # (both in one form, as a differential has them)
                pid, was = profile("Both (fictional)", {"labs": two}), {"K/µL": "Neutrophils (K/µL)", "%": "Neutrophils (%)", first: "Neutrophils"}
                rows = [{"test": "Neutrophils", "value": "4.3" if u == "K/µL" else "61", "unit": u} for u in units_]
                self.assertEqual(ask(pid, rows)["asks"], [])
                save(pid, rows)
                self.assertEqual({(s.recorded, s.unit): len(s.points) for s in ready(pid)}, {(was[u], u): 2 for u in units_})
        pid = profile("One chart (fictional)", {"labs": two[:1]})
        self.assertEqual(len(ask(pid, [{"test": "Neutrophils", "value": "4.3", "unit": "K/µL"}])["asks"]), 1, "a new chart is said first")

    def on(self, pid):
        return sorted((s.recorded, s.unit, len(s.points)) for s in ready(pid))

    def test_a_chart_with_a_code_the_list_has_not(self):
        """The records' code goes with what's typed for that chart, so it's on it and no other's begun beside it."""
        t, name = "2026-02-01T08:00:00", "Lipoprotein (a)"
        of = lambda unit, code=None: lab(name, unit, [[t, 9, None, None, "", "9"]], **({"loinc": code, "key": f"loinc:{code}|{unit}"} if code else {"key": f"csv:{name}|{unit}"}))   # noqa: E731
        row = {"test": name, "value": "52", "unit": "nmol/L"}
        for a in ("30522-7", None):
            with self.subTest(a):
                pid = profile("Coded (fictional)", {"labs": [of("mg/dL", a), of("nmol/L", "30522-7")]})
                was = {s.unit: s.recorded for s in ready(pid)}
                got = ask(pid, [row])
                self.assertEqual((got["asks"], got["said"][1].split(",")[0]), ([], f"{was['nmol/L']} 52 nmol/L"))
                save(pid, [row])
                self.assertEqual(self.on(pid), sorted([(was["mg/dL"], "mg/dL", 1), (was["nmol/L"], "nmol/L", 2)]))

        labs = {"labs": [of("mg/dL", "30522-7"), of("nmol/L", "30522-7"), {**of("nmol/L"), "key": "csv:beside"}]}   # (one with it and one without, in one unit: two charts)
        for n in (0, 1):
            pid = profile("One of the two (fictional)", labs)
            a, = ask(pid, [row])["asks"]
            self.assertEqual([a["said"], a["picked"], [o["said"].split(":")[0] for o in a["options"]]], [f"You have more than one lab called “{name}”. Which one is it?", None, [f"{name} (nmol/L)", name]])
            save(pid, [row], answers={a["id"]: a["options"][n]["value"]})
            self.assertEqual(self.on(pid), sorted([(name, "mg/dL", 1), (f"{name} (nmol/L)", "nmol/L", 2 - n), (name, "nmol/L", 1 + n)]))

    def test_one_chart_by_its_name_and_by_its_tests(self):
        name, t = "Creatinine (LOINC 2161-8)", "2026-02-01T08:00:00"
        pid = profile("Named for its unit (fictional)", {"labs": [lab(name, u, [[t, 9, None, None, "", "9"]], loinc="2161-8", key=f"loinc:2161-8|{u}") for u in ("g/L", "umol/L")]})
        save(pid, [{"test": name, "value": "71.5", "unit": "umol/L"}, {"test": f"{name} (umol/L)", "value": "44", "unit": "umol/L"}])
        self.assertEqual(self.on(pid), [(name, "g/L", 1), (f"{name} (umol/L)", "µmol/L", 3)])

    def test_a_chart_without_a_unit(self):
        t = "2026-02-01T08:00:00"
        rows = [{"test": "Neutrophils", "value": "61", "unit": "%"}, {"test": "Neutrophils", "value": "2.2", "unit": ""}]
        for typed in (rows, rows[::-1]):
            pid = profile("No unit (fictional)", {"labs": [lab("Neutrophils", u, [[t, 9, None, None, "", "9"]], key=f"csv:neutrophils|{u}") for u in ("%", "")]})
            save(pid, typed, answers=unit_of(ask(pid, typed), "No unit"))
            self.assertEqual(self.on(pid), [("Neutrophils", "", 2), ("Neutrophils", "%", 2)])

    def test_wherever_it_goes_is_said(self):
        """Random records of one test, with a code, another or none, in two units and none, and what's typed for them: each result is on the chart it's said to be on,
        of the test that was picked; a chart is begun only where that's said, and none in a unit that has one but where it's said."""
        tests = (("Lipoprotein (a)", ("mg/dL", "nmol/L"), "30522-7"), ("Neutrophils", ("K/µL", "%"), "770-8"), ("Creatinine (LOINC 2161-8)", ("g/L", "µmol/L"), "2161-8"),
                 ("Fictin", ("mg/L", "U"), "99999-1"), ("Hemoglobin", ("g/dL", "%"), "718-7"))
        for seed in range(int(os.environ.get("TYPE_WALK", 24))):
            r = random.Random(seed)
            name, its, code = r.choice(tests)
            other = r.random() < .3

            def an_import(n, month):
                out = []
                for i, unit in enumerate(r.sample((*its, ""), n)):
                    c, v = r.choice((None, code, "88888-8" if other else code)), r.choice((3, 5, 7))
                    out.append(lab(name, unit, [[f"2026-0{month}-0{i + 1}T08:00:00", v, None, None, "", str(v)]], key=f"loinc:{c}|{unit}|{i}" if c else f"csv:{name}|{unit}|{i}", **({"loinc": c} if c else {})))
                return {"labs": out}
            pid = profile("Walk (fictional)", an_import(r.choice((1, 2, 2, 3)), 1))
            for step in range(2):
                before = {s.key: s for s in ready(pid)}
                rows = [{"test": r.choice([name, *(s.recorded for s in before.values())]), "value": f"{r.randint(2, 9)}.{step}{n}1", "unit": r.choice((*its, "")).replace("µ", r.choice("µu"))}
                        for n in range(r.randint(1, 3))]
                answers = {}
                while (left := [q for q in ask(pid, rows, answers=answers)["asks"] if q["must"] and q["picked"] is None]):
                    answers[left[0]["id"]] = r.choice(left[0]["options"])["value"]
                got = ask(pid, rows, answers=answers)
                with self.subTest(seed=seed, step=step, rows=rows, said=got["said"]):
                    if got["can_save"]:
                        save(pid, rows, answers=answers)
                        after = {s.key: s for s in ready(pid)}
                        where = [next(s for s in after.values() if x["value"] in [p.said for p in s.points]) for x in rows]
                        self.assertEqual([w.startswith(f"{s.name} {x['value']}") for w, s, x in zip(got["said"][1:], where, rows, strict=True)], [True] * len(rows))
                        was = {(s.recorded, s.unit) for s in before.values()}
                        begun = [(s.recorded, s.unit) not in was for s in where]
                        asked = any("own chart" in o["said"] for q in got["asks"] for o in q["options"] if o["value"] == q["picked"])
                        for new, w in zip(begun, got["said"][1:], strict=True):
                            self.assertTrue(phone_type.NEW_CHART in w or asked if new else phone_type.NEW_CHART not in w, w)
                        self.assertFalse(any(new and s.unit in {u for _, u in was} and phone_type.NEW_CHART not in w for new, s, w in zip(begun, where, got["said"][1:], strict=True)))
                        picked = [before[q["picked"]] for q in got["asks"] if q["picked"] in before]
                        if len(rows) == len(picked) == 1:
                            self.assertEqual(*((s.code or common.loinc_of(name) or "") for s in (where[0], picked[0])))
                    else:
                        self.assertTrue(got["problems"])
                if not step and r.random() < .5:
                    bring(pid, an_import(1, 2))

    def test_two_alike_of_one_name_in_one_form(self):
        """Meant for two tests: typed by its whole name, the other is told from the first. Where neither has a name of its own there's none to type."""
        for other, code in (("Glucose (urine)", {}), (common.series_name("Creatinine", "2161-8"), {"loinc": "2161-8", "key": "loinc:2161-8"})):
            name = "Creatinine" if code else common.canonical_lab("Glucose")
            row = {"test": "Creatinine" if code else "Glucose", "value": "1.4", "unit": "g/L"}
            pid = self.told_apart(name, other, **code)
            a, = ask(pid, [row, row])["asks"]
            urine = {a["id"]: a["options"][1]["value"]}
            self.assertEqual(ask(pid, [row, row], answers=urine)["problems"],
                             [{"row": 1, "field": "test", "said": f"This is the same as result 1. If one of them is another test, pick that one above, and type “{other}” for the other."}])
            self.assertEqual(ask(pid, [row, row | {"test": other}], answers=urine)["can_save"], False, "both are that one still")
            for picked in ({}, {a["id"]: a["options"][0]["value"]}):
                self.assertEqual(ask(pid, [row, row], answers=picked)["problems"],
                                 [{"row": 1, "field": "test", "said": f"This is the same as result 1. If it's another test, type its whole name, like “{other}”."}])
            self.assertEqual(ask(pid, [row, row | {"test": other}], answers=picked)["problems"], [])
            save(pid, [row, row | {"test": other}], answers=picked)
            self.assertEqual([len(said) for _, _, said in self.points(pid)], [2, 2], "one on each")
        row = {"test": "Creatinine", "value": "1.4", "unit": "g/L"}
        self.assertEqual(ask(self.creatinines(), [row, row])["problems"], [{"row": 1, "field": "test", "said": "This is the same as result 1."}])

    def test_both_of_one_name_in_one_form(self):
        pid = self.creatinines()
        rows = [{"test": "Creatinine", "value": "1.1", "unit": "g/L"}, {"test": "Creatinine", "value": "1.2", "unit": "mg/dL"}]
        asks = ask(pid, rows)["asks"]
        self.assertEqual([q["said"] for q in asks], [f"You have more than one lab called “Creatinine”. Which one is {x}?" for x in ("1.1 g/L", "1.2 mg/dL")])
        save(pid, rows, answers={q["id"]: next(o["value"] for o in q["options"] if o["said"].endswith("urine") == ("g/L" in q["said"])) for q in asks})
        self.assertEqual(self.points(pid), [("Creatinine", "g/L", ["1.4", "1.1"]), ("Creatinine", "mg/dL", ["1.0", "1.2"])])

    def test_the_units_are_read_as_written(self):
        got = form(profile("Units"))["units"]
        self.assertEqual(len(got), len(set(got)))
        self.assertEqual([u for u in got if not csv_labs._is_unit(u)], [])
        known = {u for a, b, _ in units.TESTS.values() for u in (a, b)}
        self.assertEqual({units._unit_norm(u) for u in known} - {units._unit_norm(u) for u in got}, set())
        self.assertEqual([units.exact_factor("White Blood Cells", "10^3/µL", u) for u in ("10^9/L", "K/µL")], [1, 1])


class Asked(unittest.TestCase):
    maxDiff = None
    ZINC = {"test": "Zinc", "value": "12", "unit": "furlongs"}

    def zinc(self):
        return profile("Zinc", [lab("Zinc", "ug/dL", [["2026-02-01T08:00:00", 90, 60, 120, "", "90"]]), lab("Copper", "ug/dL", [["2026-02-01T08:00:00", 90, 60, 120, "", "90"]])])

    def test_a_unit_that_cannot_be_converted(self):
        pid = self.zinc()
        got = ask(pid, [self.ZINC, HB])
        a, = got["asks"]
        self.assertEqual([a["said"], a["must"], a["many"], a["picked"], [way(o) for o in a["options"]]], ["“Zinc”: 1 result in furlongs. Your chart of it is in µg/dL.", True, False, None, ["apart", "alias"]])
        apart = the_way(a, "apart")
        self.assertFalse(got["can_save"])
        was = count(pid)
        self.assertEqual(save(pid, [self.ZINC, HB], 409)["detail"], "Answer the questions first.")
        self.assertEqual(count(pid), was)
        for v in ("made up", None, 5, [apart], {apart: 1}):   # (one that doesn't fit is no answer: asked again)
            again = ask(pid, [self.ZINC], answers={a["id"]: v})
            self.assertEqual([again["asks"], again["can_save"]], [ask(pid, [self.ZINC])["asks"], False], v)
        for bad in ("made up", "column:1", ""):   # (nothing of that kind is ever asked)
            self.assertEqual(ask(pid, [self.ZINC], 400, answers={bad: apart})["detail"], "That isn't an answer to what's asked here. Look at the review again.")
        # an answer is to this question alone, wherever it comes in the list
        other = ask(pid, [{**self.ZINC, "test": "Copper"}, self.ZINC], answers={a["id"]: apart})["asks"]
        self.assertEqual([(x["said"].split(":")[0], x["picked"]) for x in other], [("“Copper”", None), ("“Zinc”", apart)])
        done = save(pid, [self.ZINC, HB], answers={a["id"]: apart, "unit:gone": apart})
        self.assertEqual(done["said"][1], "Zinc (furlongs) 12 furlongs, no reference range")
        self.assertEqual(shown(pid)["Zinc (furlongs)"].points[0].said, "12")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{done['import']}/undo").status_code, 200)
        self.assertEqual(count(pid), was)

    def test_two_units_typed_for_one_test(self):
        a, = ask(profile("Split"), [{"test": "Zinc", "value": "90", "unit": "ug/dL"}, self.ZINC])["asks"]
        self.assertNotIn("file", a["said"])
        self.assertIn("You've typed it in", a["said"])

    def test_whatever_is_answered_is_what_is_said_and_kept(self):
        """Every answer to a question of units, its chart's or two typed at once: each result is on the lab it was said to be."""
        def two(name="Zinc"):
            return [{"test": name, "value": "90", "unit": "ug/dL"}, {"test": name, "value": "12", "unit": "furlongs"}]
        for make, rows in ((self.zinc, [self.ZINC]), (self.zinc, two()), (lambda: profile("New"), two("Selenium")),
                           (lambda: profile("Exact"), [{"test": "Hemoglobin", "value": "11.4", "unit": "g/dL"}, {"test": "Hemoglobin", "value": "121", "unit": "g/L"}])):
            a, = ask(make(), rows)["asks"]
            self.assertGreater(len(a["options"]), 1)
            for option in [o["value"] for o in a["options"]]:
                pid = make()
                got = save(pid, rows, answers={a["id"]: option})
                labs = {(x["name"], p[5], units.said(x["unit"])) for x in records.assemble(made.DB, pid)["labs"] for p in x["pts"] if p[0][:10] == DAY}
                self.assertEqual({f"{n} {v} {u}" for n, v, u in labs}, {x.split(", ")[0] for x in got["said"][1:]}, (rows, option))

    def test_noon_is_said_to_be_kept_as_the_day(self):
        """The records have a day alone as its noon, so a time of noon can't be told from none: it's never dropped in silence."""
        pid = profile("Noon")
        for time_ in ("12:00 PM", "12:00", "12 pm"):
            for sent, what in (({"rows": [HB]}, "A result"), ({"kind": "visit", "title": "Checkup"}, "A visit")):
                got = ask(pid, day=DAY, time=time_, **sent)
                self.assertEqual((got["problems"], got["said"][0]), ([], f"Nov 18, 2026, 2 days ago. {what} at noon is kept as the day alone."), (time_, what))

    def test_the_same_result_twice(self):
        pid = profile("Twice")
        save(pid, [HB], time="08:30")
        was = count(pid)
        for time_ in ("08:30", ""):   # (with its day alone it may be the same)
            got = ask(pid, [HB], time=time_)
            self.assertEqual([got["already"], got["said"], got["button"], got["can_save"]], ["Hemoglobin 11.4 g/dL on Nov 18, 2026 is already here.", [], None, False])
            self.assertEqual(save(pid, [HB], 409, time=time_)["detail"], "All of this is here already.")
        self.assertEqual(count(pid), was)
        two = [HB, {"test": "Ferritin", "value": "40", "unit": "ng/mL"}]
        got = ask(pid, two, time="08:30")
        a, = got["asks"]
        self.assertEqual([got["button"], len(got["said"]), a["must"], a["picked"], [o["value"] for o in a["options"]]], ["Save 1 result", 2, False, "leave", ["leave", "again"]])
        got = ask(pid, two, time="08:30", answers={a["id"]: "again"})
        self.assertEqual([got["already"], got["button"], len(got["said"])], ["Hemoglobin 11.4 g/dL on Nov 18, 2026 is already here. Both will be kept.", "Save 2 results", 3])
        save(pid, two, time="08:30", answers={a["id"]: "again"})
        self.assertEqual(count(pid)[2], was[2] + 2)
        self.assertEqual([x["said"] for q in ask(pid, [HB, two[1]], time="08:30")["asks"] for x in q["options"]], ["No, leave them out", "Yes, save them again"])
        self.assertEqual([x["said"] for x in a["options"]], ["No, leave it out", "Yes, keep both"])
        # the word given for one isn't one for another
        self.assertEqual(ask(pid, two, time="08:30", answers={a["id"]: "again"})["button"], None)

    def test_a_result_here_from_a_file(self):
        pid = profile("From a file", [hb(11.4, days=(DAY,))])
        self.assertTrue(ask(pid, [HB])["already"].startswith("Hemoglobin 11.4 g/dL on Nov 18, 2026 is already here."))
        self.assertIsNotNone(ask(pid, [HB | {"value": "114", "unit": "g/L", "low": "", "high": ""}])["already"])
        self.assertIsNone(ask(pid, [HB], day="2026-11-17")["already"])
        self.assertIsNone(ask(pid, [HB], time="19:00")["already"])   # (another draw that day)

    def test_a_result_in_words_here_from_a_file(self):
        pid = profile("Words", [lab("HIV 1/2 Antibody", "", [], txt=[[f"{DAY}T08:00:00", "Non-reactive"]])])
        for v in ("Non-reactive", "non-REACTIVE", " Non-reactive  "):
            self.assertIsNotNone(ask(pid, [{"test": "HIV 1/2 Antibody", "value": v}])["already"], v)
        self.assertIsNone(ask(pid, [{"test": "HIV 1/2 Antibody", "value": "Reactive"}])["already"])
        self.assertIsNone(ask(pid, [{"test": "HIV 1/2 Antibody", "value": "Non-reactive"}], day="2026-11-17")["already"])
        pid = profile("Typed words")
        save(pid, [{"test": "Culture", "value": "Negative"}])
        self.assertIsNotNone(ask(pid, [{"test": "Culture", "value": "negative"}])["already"])

    def test_the_day_is_the_persons_day(self):
        """An evening's result kept in another zone's time is on the day Labs has it on."""
        pid = profile("Evening", [lab("Ferritin", "ng/mL", [["2026-11-19T02:00:00+00:00", 40, None, None, "", "40"], ["2026-11-17T17:00:00Z", 41, None, None, "", "41"]]),
                                  lab("Culture", "", [], txt=[["2026-11-19T02:00:00Z", "Negative"]])])
        self.assertEqual([p.day for p in shown(pid)["Ferritin"].points], ["2026-11-17", DAY])
        row, words = {"test": "Ferritin", "value": "40", "unit": "ng/mL"}, {"test": "Culture", "value": "Negative"}
        for r in (row, words):
            self.assertEqual([bool(ask(pid, [r], day=d, time=t)["already"]) for d, t in ((DAY, ""), (DAY, "21:05"), (DAY, "08:00"), ("2026-11-19", ""))], [True, True, False, False], r)
        noon = {**row, "value": "41"}   # (exactly noon there, a time all the same)
        self.assertEqual([bool(ask(pid, [noon], day="2026-11-17", time=t)["already"]) for t in ("12:05", "08:00", "")], [True, False, True])

    def test_saved_once_and_undone(self):
        pid, once = profile("Once"), str(uuid.uuid4())
        self.assertEqual(ask(pid, [HB], once=once)["import"], None)   # (what's only looked at is never remembered)
        first = save(pid, [HB], once=once)
        self.assertEqual(save(pid, [HB], once=once), first)
        self.assertEqual(count(pid)[0], 1)
        self.assertEqual(save(pid, [HB], 409)["detail"], "All of this is here already.")   # (nor by another tap with a key of its own)
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{first['import']}/undo").status_code, 200)
        self.assertEqual(count(pid), [0, 0, 0])
        self.assertEqual(ask(pid, [HB])["already"], None)

    def test_only_what_was_read_is_saved(self):
        pid = profile("Mark")
        mark = ask(pid, [HB])["mark"]
        for sent, why in ((mark, phone_type.CHANGED), ("made up", phone_type.CHANGED), (None, phone_type.UNREAD_YET), (["x"], phone_type.CHANGED)):
            got = save(pid, [HB | {"value": "11.5"}], 409, mark=sent)
            self.assertEqual([got["detail"], got["said"][1], count(pid)], [why, "Hemoglobin 11.5 g/dL, below 11.7–15.5", [0, 0, 0]])
        self.assertEqual(ask(pid, [HB], 409, save=True)["detail"], phone_type.UNREAD_YET)
        save(pid, [HB | {"value": "11.5"}], mark=got["mark"])
        # what's cut short as it's said counts whole
        one, two = ({"kind": "visit", "day": DAY, "title": "Checkup", "note": "x" * 1000 + end} for end in "ab")
        mark = ask(pid, **one)["mark"]
        self.assertEqual(save(pid, status=409, mark=mark, **two)["detail"], phone_type.CHANGED)

    def test_records_changed_while_it_is_being_saved(self):
        """Something else saved between the look and the lock: nothing is, and the answer is the new one."""
        real = routes_manual.save
        self.addCleanup(setattr, routes_manual, "save", real)
        for how in ("same", "unit"):
            pid = profile("Meanwhile", [lab("Copper", "ug/dL", [["2026-02-01T08:00:00", 90, None, None, "", "90"]])])

            def slow(db, pid, body, who, c, files, **more):
                routes_manual.save = real
                save(pid, [HB] if how == "same" else [{"test": "Zinc", "value": "90", "unit": "ug/dL"}])
                return real(db, pid, body, who, c, files, **more)
            rows = [HB, {"test": "Zinc", "value": "12", "unit": "furlongs"}]
            mark = ask(pid, rows)["mark"]
            routes_manual.save = slow   # weakened: the real save, after another that comes in between, which no request can time
            got = save(pid, rows, 409, mark=mark)
            self.assertEqual([got["detail"], count(pid)[0]], [phone_type.CHANGED, 2], how)
            self.assertTrue(got["already"] if how == "same" else got["asks"], how)
        for status, say in ((409, phone_type.CHANGED), (400, phone_type.CHANGED)):   # (a refusal of its own, which never reaches the app as it is)
            pid = profile("Refused")
            routes_manual.save = lambda *a, **k: phone_type.JSONResponse({"detail": "Theirs"}, status_code=status)   # weakened: a refusal the form's own checks leave nothing to cause
            self.assertEqual(save(pid, [HB], 409)["detail"], say)

    def test_an_answer_is_to_the_lab_it_names(self):
        """"Another test" is that test, whatever else is typed: a row more or less never makes it another."""
        pid = profile("Targets", [hb(12.1, 11.2), *(lab(n, "mmol/L", [["2026-02-01T08:00:00", v, None, None, "", str(v)]]) for n, v in (("Glucose", 5.1), ("Potassium", 4.1)))])
        one, more = {"test": "Hemoglobin", "value": "5.4", "unit": "mmol/L"}, {"test": "Calcium", "value": "2.4", "unit": "mmol/L"}
        a, = ask(pid, [one])["asks"]
        value = {o["said"]: o["value"] for o in a["options"]}
        glucose = next(v for k, v in value.items() if "Glucose" in k)
        for rows in ([one], [one, more], [more, one]):
            got = ask(pid, rows, answers={a["id"]: glucose})
            b, = got["asks"]
            self.assertEqual(next(o["said"] for o in b["options"] if o["value"] == b["picked"]), next(k for k in value if "Glucose" in k))
            self.assertTrue([x for x in got["said"] if x.startswith("Glucose 5.4 mmol/L")], got["said"])
        # its target gone from what's offered: asked again, never refused or another
        b, = ask(pid, [one, more])["asks"]
        calcium = next(o["value"] for o in b["options"] if "Calcium" in o["said"])
        got = ask(pid, [one], answers={a["id"]: calcium})
        self.assertEqual([got["asks"][0]["picked"], got["can_save"]], [None, False])
        got = save(pid, [one, more], answers={a["id"]: glucose})
        self.assertEqual([p.day for p in shown(pid)["Glucose"].points], ["2026-02-01", DAY])

    def test_said_is_kept_each_time_after_an_answer(self):
        """Every answer there is, then the same typed on two other days: whatever's remembered, each is on the lab it's said to be."""
        def two(name):
            return [{"test": name, "value": "90", "unit": "ug/dL"}, {"test": name, "value": "12", "unit": "furlongs"}]
        nick = lambda: self.nicked()   # noqa: E731
        molar = lambda: profile("Molar", [hb(12.1, 11.2), lab("Glucose", "mmol/L", [["2026-02-01T08:00:00", 5.1, None, None, "", "5.1"]])])   # noqa: E731
        metal = [{"test": "Metal", "value": "12", "unit": "furlongs"}]
        done = set()
        for make, rows in ((self.zinc, [self.ZINC]), (self.zinc, two("Zinc")), (lambda: profile("New"), two("Selenium")), (molar, [{"test": "Hemoglobin", "value": "5.4", "unit": "mmol/L"}]),
                           (nick, metal), (lambda: profile("Exact"), [{"test": "Hemoglobin", "value": "11.4", "unit": "g/dL"}, {"test": "Hemoglobin", "value": "121", "unit": "g/L"}])):
            a, = ask(make(), rows)["asks"]
            for option, how in [(o["value"], way(o)) for o in a["options"]]:
                pid = make()
                for n, day in enumerate((DAY, "2026-10-01", "2026-09-01")):
                    typed_ = [{**r, "value": str(float(r["value"]) + n)} for r in rows]
                    got = ask(pid, typed_, day=day)
                    answers = {q["id"]: option if any(o["value"] == option for o in q["options"]) else q["options"][0]["value"] for q in got["asks"] if q["must"] or n == 0}
                    got = save(pid, typed_, day=day, answers=answers)
                    done.add((how, n, bool(answers)))
                    labs = {(x["name"], p[5], units.said(x["unit"])) for x in records.assemble(made.DB, pid)["labs"] for p in x["pts"] if p[0][:10] == day}
                    names = {x["name"]: s.name for x in records.assemble(made.DB, pid)["labs"] for s in ready(pid) if s.recorded == x["name"]}
                    self.assertEqual({f"{names[n_]} {v} {u}" for n_, v, u in labs}, {x.split(", ")[0] for x in got["said"][1:]}, (rows, option, day))
        self.assertLessEqual({(o, n, False) for o in ("apart", "alias") for n in (1, 2)}, done)   # (remembered, so not asked again)
        self.assertLessEqual({"other", "together"}, {o for o, *_ in done})

    def nicked(self):
        pid = self.zinc()
        put(pid, labNicknames={"Zinc": "Metal"})
        return pid

    def test_said_is_kept_each_time_after_a_lab_was_picked_and_after_again(self):
        pid = profile("Two again", [lab("Ferritin", "ng/mL", [["2026-02-01T08:00:00", 3, None, None, "", "3"]]), lab("Zinc", "ug/dL", [["2026-02-02T08:00:00", 90, None, None, "", "90"]])])
        put(pid, labNicknames={"Ferritin": "Metal", "Zinc": "Metal"})
        for n, day in enumerate((DAY, "2026-10-01", "2026-09-01")):
            rows = [{"test": "Metal", "value": f"9{n}", "unit": "furlongs"}]
            q, = ask(pid, rows, day=day)["asks"]
            answers = {q["id"]: next(o["value"] for o in q["options"] if o["said"].startswith("Zinc"))}
            asked = [q for q in ask(pid, rows, day=day, answers=answers)["asks"] if q["must"] and q["picked"] is None]
            self.assertEqual(len(asked), 0 if n else 1)
            answers.update({q["id"]: the_way(q, "apart") for q in asked})
            for again in ({}, {"again": 1}):
                if again:
                    answers.update({q["id"]: "again" for q in ask(pid, rows, day=day, answers=answers)["asks"] if q["id"].startswith("already:")})
                got = save(pid, rows, day=day, answers=answers)
                x = next(s for s in ready(pid) if any(p.day == day for p in s.points))
                self.assertEqual([got["said"][1].split(", ")[0], x.recorded], [f"{x.name} 9{n} furlongs", "Zinc (furlongs)"])


class Visit(unittest.TestCase):
    SENT = {"kind": "visit", "day": DAY, "time": "09:15", "title": "Checkup", "who": "Dr. Lee", "where": "Willow Creek", "dx": "Anemia", "note": "Sleeps well.\nBack in May."}

    def test_a_visit(self):
        pid = profile("Visit")
        got = ask(pid, **self.SENT)
        self.assertEqual(got["said"], ["Wed, Nov 18, 2026, 9:15\u00a0AM, 2 days ago", "Checkup", "With: Dr. Lee", "At: Willow Creek", "Diagnosis: Anemia", "Note: Sleeps well. Back in May."])
        self.assertEqual([got["button"], count(pid)], ["Save this visit", [0, 0, 0]])
        done = ask(pid, status=201, save=True, mark=got["mark"], **self.SENT)
        self.assertEqual(done["said"], got["said"])
        d = records.assemble(made.DB, pid)
        e, = d["events"]
        x = d["details"][str(e["id"])]
        self.assertEqual([e["t"], e["k"], e["title"], x["who"], x["where"], x["dx"], x["note"]], [f"{DAY}T09:15:00", "visit", "Checkup", "Dr. Lee", "Willow Creek", "Anemia", self.SENT["note"]])
        again = ask(pid, **self.SENT)
        self.assertEqual([again["already"], again["button"]], ["Checkup on Nov 18, 2026 is already here.", None])
        ask(pid, status=409, save=True, **self.SENT)
        save(pid, answers={again["asks"][0]["id"]: "again"}, **self.SENT)
        self.assertEqual(len(records.assemble(made.DB, pid)["events"]), 2)
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{done['import']}/undo").status_code, 200)

    def test_an_empty_one(self):
        pid = profile("Empty visit")
        self.assertEqual([ask(pid, kind="visit", day=DAY)[k] for k in ("problems", "button", "can_save")], [[], None, False])
        self.assertEqual(ask(pid, status=400, kind="visit", day=DAY, save=True)["problems"], [{"row": None, "field": "title", "said": phone_type.NO_VISIT}])
        self.assertEqual(ask(pid, kind="visit", day=DAY, title="x" * 301)["problems"], [{"row": None, "field": "title", "said": "This title is too long: 300 characters at most."}])


class Big(unittest.TestCase):
    def test_ten_years_and_a_whole_paper(self):
        """A hundred results against ten years of records, each lab's own name typed: said right, and soon enough to be asked as
        they type. The time is the best of three, so one busy moment of the machine doesn't count."""
        pid = made.ten_years()
        yours = form(pid)["yours"]
        self.assertEqual([x["name"] for x in yours if x["name"] not in shown(pid)], [])
        self.assertTrue(any(", " in x["hint"] for x in yours if x["hint"]))
        rows = [{"test": x["name"], "value": "7", "unit": x["unit"]} for x in yours][:100]
        rows += [{"test": f"Made up {n}", "value": "7", "unit": "mg/L"} for n in range(100 - len(rows))]
        took = {}
        for what, do in (("form", lambda: form(pid)), ("twenty", lambda: ask(pid, rows[:20])), ("hundred", lambda: ask(pid, rows))):
            each = []
            for _ in range(3):
                t = time.perf_counter()
                got = do()
                each.append(time.perf_counter() - t)
            took[what] = min(each)
        self.assertEqual([len(got["said"]), got["problems"]], [101, []])
        print({k: round(v * 1000) for k, v in took.items()}, "ms", file=sys.stderr)
        self.assertLess(max(took.values()), 1, took)   # (a fifth of a second as a rule, a third on GitHub's slowest machine: this finds work that grows with the records)


class OwnMedication(unittest.TestCase):
    def test_added_changed_and_removed(self):
        pid = profile("Medication")
        at = f"/api/profiles/{pid}/medications/own"
        r = inside("POST", at, {"name": "Vitamin D", "strength": "1000 IU", "start": "2026-11-01"})
        self.assertEqual(r.status_code, 201, r.body)
        eid = r.json()["id"]
        page = r.json()["page"]
        self.assertEqual(r.json(), {"id": eid, "page": page}, "none of the records")
        now = lambda: [x["name"] for x in inside("GET", f"/api/profiles/{pid}/phone/medications").json()["now"]]   # noqa: E731
        self.assertEqual(now(), ["Vitamin D 1000 IU"])
        entry = next(x for x in json.loads(records.page(made.DB, pid)[0])["medications"] if x["name"] == "Vitamin D")["own"]
        r = inside("PUT", f"{at}/{eid}", {"name": "Vitamin D3", "strength": "1000 IU", "start": "2026-11-01", "was": entry.get("rev")})
        self.assertEqual((r.status_code, now()), (200, ["Vitamin D3 1000 IU"]), r.body)
        self.assertEqual(r.json(), {"id": eid, "page": page})
        r = inside("DELETE", f"{at}/{eid}")
        self.assertEqual((r.status_code, now(), r.json()), (200, [], {}))

    def test_what_the_phone_lets_in(self):
        """Cleaned as what's typed elsewhere is, a start that can't be one refused, and nothing sent said back."""
        pid = profile("Their own")
        at = f"/api/profiles/{pid}/medications/own"
        kept = lambda: [{k: v for k, v in x.items() if k in ("name", "note", "start")} for x in medications.listing(made.DB, pid)]   # noqa: E731
        r = inside("POST", at, {"name": "Vita\x00min\u202e D", "start": "2026-11-01", "note": "One\x07\nTwo"})
        self.assertEqual((r.status_code, kept()), (201, [{"name": "Vitamin D", "note": "One\nTwo", "start": "2026-11-01"}]), r.body)
        eid = r.json()["id"]
        good = {"name": "Vitamin D", "start": "2026-11-01"}
        for sent, why in (({"start": "2062-11-01"}, phone_type.START_FAR), ({"start": "1826-11-01"}, phone_type.START_OLD), ({"start": "Secret"}, None), ({"name": ["Secret"]}, phone_type.UNREAD),
                          ({"name": {"Secret": 1}}, phone_type.UNREAD), ({"links": "Secret"}, phone_type.UNREAD), ({"again": "Secret", "key": "Secret"}, None), ({"note": "Secret" * 5000}, None)):
            for method, path in (("POST", at), ("PUT", f"{at}/{eid}")):
                r = inside(method, path, {**good, **sent})
                self.assertIn(r.status_code, (400, 409) if method == "PUT" else (400,), (sent, r.body))
                self.assertNotIn(b"Secret", r.body)
                if why:
                    self.assertEqual(r.json()["detail"], why)
        for body in ("Secret", ["Secret"], None):
            r = inside("POST", at, body)
            self.assertEqual((r.status_code, r.json()), (400, {"detail": phone_type.UNREAD, "field": None}))
        self.assertEqual(len(kept()), 1)
        # taken away and put back as it was
        was = medications.get(made.DB, pid, eid)
        self.assertEqual(inside("DELETE", f"{at}/{eid}").status_code, 200)
        r = inside("POST", at, {**{k: v for k, v in was.items() if isinstance(v, str)}, "links": []})
        self.assertEqual((r.status_code, kept()), (201, [{"name": "Vitamin D", "note": "One\nTwo", "start": "2026-11-01"}]), r.body)
        r = inside("POST", at, {**good, "key": "own:0123456789abcdef", "stop": "2026-11-02", "again": [{"from": "2026-11-03", "to": "2026-11-04", "reason": "Ra\x00sh"}]})
        self.assertEqual((r.status_code, [x["again"] for x in medications.listing(made.DB, pid) if x.get("again")]), (201, [[{"from": "2026-11-03", "to": "2026-11-04", "reason": "Rash"}]]), r.body)
        self.assertEqual(inside("POST", "/api/profiles/999/medications/own", good).status_code, 404)
        self.assertEqual(inside("PUT", "/api/profiles/999/medications/own/1", good).status_code, 404)
        self.assertEqual(inside("POST", at, {**good, "name": "Next month", "start": "2026-12-20"}).status_code, 201)

    # what its page says, and what goes with it

    NONE = {k: "" for k in ("name", "strength", "dose", "route", "prescriber", "note", "reason", "start", "stop")}

    def one(self, pid, **more):
        """(its path, its page's) of a medication added."""
        r = inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictinol", "start": "2026-11-01", **more})
        self.assertEqual(r.status_code, 201, r.body)
        return f"/api/profiles/{pid}/medications/own/{r.json()['id']}", f"/api/profiles/{pid}/phone/medications/{r.json()['page']}"

    def own(self, page):
        r = inside("GET", page)
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()["own"]

    def line(self, page, **more):
        r = inside("POST", f"{page}/schedule", {"times": [{"at": "20:00", "amount": 1, "unit": "tablets"}], "days": list(med_reminders.DAYS), "from": TODAY, "on": True, **more})
        self.assertEqual(r.status_code, 201, r.body)
        return r.json()["lines"][-1]["id"]

    def left(self, pid):
        return {t: made.DB.execute(f"SELECT COUNT(*) FROM {t} WHERE profile_id=?", (pid,)).fetchone()[0] for t in ("med_entries", "med_reminders", "med_supply", "med_doses", "journal")}

    def rings(self, pid):
        return sum(x["profile"] == pid for x in inside("GET", "/api/phone/reminders").json()["reminders"])

    def refused(self, at, page, why):
        """It can't be removed, in the same words by its page and by its Remove, which writes nothing."""
        pid, own = int(at.split("/")[3]), self.own(page)
        self.assertEqual(own["remove"], {"asks": None, "refused": why})
        was = self.left(pid)
        r = inside("DELETE", at)
        self.assertEqual((r.status_code, r.json(), self.left(pid)), (409, {"detail": why, "field": None}, was))

    def test_what_its_page_says(self):
        pid = profile("Its page")
        at, page = self.one(pid, strength="5 mg", note="One\nTwo")
        own = self.own(page)
        self.assertEqual({k: own[k] for k in ("id", "fields", "remove")}, {"id": int(at.rsplit("/", 1)[1]), "fields": {**self.NONE, "name": "Fictinol", "strength": "5 mg", "note": "One\nTwo", "start": "2026-11-01"},
                                                                          "remove": {"asks": "It goes from your medications.", "refused": None}})
        self.assertEqual(set(own), {"id", "fields", "was", "remove"})

    def test_a_refusal_names_its_field(self):
        pid = profile("Its fields")
        at, page = self.one(pid)
        good = {"name": "Fictinol", "start": "2026-11-01", "was": self.own(page)["was"]}
        for sent, field in (({"name": " "}, "name"), ({"name": "x" * 201}, "name"), ({"strength": "x" * 101}, "strength"), ({"dose": "x" * 501}, "dose"), ({"route": "x" * 101}, "route"),
                            ({"prescriber": "x" * 201}, "prescriber"), ({"note": "x" * 2001}, "note"), ({"reason": "x" * 501}, "reason"), ({"start": ""}, "start"), ({"start": "2026-02-30"}, "start"),
                            ({"start": "2062-11-01"}, "start"), ({"start": "1826-11-01"}, "start"), ({"stop": "soon"}, "stop"), ({"stop": "2026-10-01"}, "stop"), ({"name": 5}, None)):
            for method, path in (("POST", at.rsplit("/", 1)[0]), ("PUT", at)):
                r = inside(method, path, {**good, **sent})
                self.assertEqual((r.status_code, r.json()["field"], set(r.json())), (400, field, {"detail", "field"}), (method, sent, r.body))
        self.assertEqual(self.left(pid)["med_entries"], 1)

    def test_changed_since_or_sent_again(self):
        pid = profile("Twice")
        at, page = self.one(pid)
        self.line(page)
        was = self.own(page)["was"]
        sent = {**self.NONE, "name": "Fictinol XR", "start": "2026-11-02", "was": was}
        for _ in range(2):   # (the answer was lost: the same is sent again, with the same key)
            r = inside("PUT", at, sent, {"X-Sanguity-Once": "a"})
            self.assertEqual((r.status_code, r.json()["page"]), (200, page.rsplit("/", 1)[1]), r.body)
        r = inside("PUT", at, {**sent, "name": "Other"})
        self.assertEqual((r.status_code, "detail" in r.json(), self.own(page)["fields"]["name"]), (409, True, "Fictinol XR"))
        self.assertEqual(inside("PUT", at, {k: v for k, v in sent.items() if k != "was"} | {"name": "Other"}).status_code, 409)
        self.assertEqual(len(inside("GET", f"{page}/schedule").json()["lines"]), 1, "its schedule stays")

    def test_a_status_and_an_old_start_it_has_stay(self):
        """What a file or a server gave it and the form can't: kept by a change of something else."""
        pid = profile("Status")
        at, page = self.one(pid)
        eid = int(at.rsplit("/", 1)[1])
        with dbm.transaction(made.DB):
            medications.change_own(made.DB, pid, {"id": made.UID, "username": "me"}, eid, {"name": "Fictinol", "start": "1890-01-01", "stop": "2026-11-05", "status": "completed"})
        own = self.own(page)
        self.assertEqual(inside("PUT", at, {**own["fields"], "note": "Hello", "was": own["was"]}).status_code, 200)
        self.assertEqual([medications.get(made.DB, pid, eid).get(k) for k in ("status", "note", "start")], ["completed", "Hello", "1890-01-01"])
        own = self.own(page)
        self.assertEqual(inside("PUT", at, {**own["fields"], "stop": "", "was": own["was"]}).status_code, 200)
        self.assertFalse(medications.get(made.DB, pid, eid).get("status"), "said of a stop it hasn't now")
        self.assertTrue(inside("GET", page).json()["current"])

    def test_its_schedule_goes_with_it(self):
        pid = profile("Schedule")
        (at, page), (_, other) = self.one(pid), self.one(pid, name="Otheramide")
        self.line(other)
        n = self.rings(pid)
        paused = self.line(page)
        self.assertEqual(inside("PATCH", f"{page}/schedule/{paused}", {"paused": True}).status_code, 200)
        self.assertEqual(self.own(page)["remove"]["asks"], "It goes from your medications. Its schedule goes too.", "a paused one doesn't remind")
        self.line(page, times=[{"at": "21:00", "amount": 1, "unit": "tablets"}])
        with dbm.transaction(made.DB):
            med_supply.put(made.DB, pid, {"id": made.UID, "username": "me"}, {"med": medications.get(made.DB, pid, int(at.rsplit("/", 1)[1]))["key"], "usual_days": 30})
        self.assertEqual(self.own(page)["remove"], {"asks": "It goes from your medications. Its schedule and supply settings go too, and its reminders stop.", "refused": None})
        self.assertGreater(self.rings(pid), n)
        r = inside("DELETE", at, headers={"X-Sanguity-Once": "b"})
        self.assertEqual((r.status_code, r.json()), (200, {}))
        self.assertEqual((self.left(pid), self.rings(pid)), ({"med_entries": 1, "med_reminders": 1, "med_supply": 0, "med_doses": 0, "journal": 0}, n))
        r = inside("DELETE", at, headers={"X-Sanguity-Once": "b"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, phone_own.GONE))
        self.assertEqual(inside("GET", page).status_code, 404)

    def test_what_hangs_on_it_keeps_it(self):
        pid = profile("Hangs")
        at, page = self.one(pid)
        end = " To end it, choose Change and give the day it stopped."
        dose = inside("GET", page).json()["log"]["dose"]
        r = inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": dose["id"], "state": "taken", "seen": dose["seen"]})
        self.assertEqual(r.status_code, 201, r.body)
        self.refused(at, page, phone_own.DOSED + end)
        own = self.own(page)
        self.assertEqual(inside("PUT", at, {**own["fields"], "stop": TODAY, "was": own["was"]}).status_code, 200)
        self.refused(at, page, phone_own.DOSED)
        # a side effect, linked by its name: not where another has that name too
        at, page = self.one(pid, name="Otheramide")
        with dbm.transaction(made.DB):
            made.DB.execute("INSERT INTO journal(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'me', 1)", (pid, records._enc({"kind": "side_effect", "t": "2026-11-05T10:00", "title": "Rash", "med": "Otheramide"}), made.UID))
            records._bump(made.DB, pid)
        self.refused(at, page, phone_own.IN_JOURNAL + end)
        self.one(pid, name="Otheramide")
        self.assertEqual(inside("DELETE", at).status_code, 200)

    def test_a_new_name_leaves_anothers_side_effect(self):
        """The journal's entries are linked by name: they go along to a new one, but not where another medication has the old one."""
        pid = profile("Names")
        meds = [self.one(pid), self.one(pid)]
        with dbm.transaction(made.DB):
            made.DB.execute("INSERT INTO journal(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'me', 1)", (pid, records._enc({"kind": "side_effect", "t": "2026-11-05T10:00", "title": "Rash", "med": "Fictinol"}), made.UID))
            records._bump(made.DB, pid)
        linked = lambda: [records._dec(b)["med"] for b, in made.DB.execute("SELECT body FROM journal WHERE profile_id=?", (pid,))]   # noqa: E731
        for (at, page), name, want in zip(meds, ("Otheramide", "Fictizole"), ("Fictinol", "Fictizole")):
            own = self.own(page)
            r = inside("PUT", at, {**own["fields"], "name": name, "was": own["was"]})
            self.assertEqual((r.status_code, self.own(page)["fields"]["name"], linked()), (200, name, [want]), r.body)

    def test_one_that_has_ended_isnt_said_to_be_ended_by_change(self):
        """Ended by its status alone, or started again since, when its stop can't end it: the refusal of that says what can be done."""
        pid, me = profile("Ended"), {"id": made.UID, "username": "me"}
        again = [{"from": "2026-11-10", "to": None, "reason": ""}]
        for n, (more, said) in enumerate((({}, True), ({"status": "Stopped"}, False), ({"stop": "2026-11-05"}, False), ({"stop": "2026-11-05", "again": again}, False))):
            at, page = self.one(pid, name=f"Fictinol {n}")
            eid = int(at.rsplit("/", 1)[1])
            key = medications.get(made.DB, pid, eid)["key"]
            with dbm.transaction(made.DB):
                medications._save(made.DB, pid, me, {"key": key, "own": True, "name": f"Fictinol {n}", "start": "2026-11-01", **more}, eid)
                made.DB.execute("INSERT INTO med_doses(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'me', 1)", (pid, records._enc({"med": key, "name": "Fictinol", "t": "2026-11-02T08:00", "status": "taken"}), made.UID))
                records._bump(made.DB, pid)
            self.refused(at, page, phone_own.DOSED + (" To end it, choose Change and give the day it stopped." if said else ""))
        own = self.own(page)
        r = inside("PUT", at, {**own["fields"], "stop": TODAY, "was": own["was"]})
        self.assertEqual((r.status_code, r.json()["field"]), (400, "stop"))
        self.assertTrue(r.json()["detail"].endswith(phone_own.PAUSE), r.body)

    def test_what_cant_be_read(self):
        """A damaged entry is refused in words; a damaged dose, line or journal entry of who knows what keeps nothing from being removed."""
        pid = profile("Damaged")
        at, _ = self.one(pid)
        with dbm.transaction(made.DB):
            for t in ("med_doses", "med_reminders", "journal"):
                made.DB.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, 'damaged', 'me', 1)", (pid,))
        self.assertEqual(inside("DELETE", at).status_code, 200)
        at, _ = self.one(pid)
        with dbm.transaction(made.DB):
            made.DB.execute("UPDATE med_entries SET body='damaged' WHERE id=?", (int(at.rsplit("/", 1)[1]),))
        for method in ("PUT", "DELETE"):
            r = inside(method, at, {"name": "Fictinol", "start": "2026-11-01", "was": ""} if method == "PUT" else None)
            self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_own.DAMAGED, "field": None}))
        self.assertEqual(self.left(pid)["med_entries"], 1)

    def test_a_dose_the_index_lacks(self):
        """A wrong index never hides a logged dose: the medication stays, by its page and by its Remove."""
        pid = profile("Index")
        at, page = self.one(pid)
        dose = inside("GET", page).json()["log"]["dose"]
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": dose["id"], "state": "taken", "seen": dose["seen"]}).status_code, 201)
        whole = made.DB.execute("SELECT sql FROM sqlite_master WHERE name='med_doses_profile'").fetchone()[0]

        def says(sql):
            made.DB.execute("PRAGMA writable_schema=ON")
            made.DB.execute("UPDATE sqlite_master SET sql=? WHERE name='med_doses_profile'", (sql,))
            made.DB.execute("PRAGMA writable_schema=RESET")
        says(whole + " WHERE profile_id < 0")   # made again as one of no row, then said to be of them all
        made.DB.execute("REINDEX med_doses_profile")
        says(whole)
        try:
            self.assertIsNone(made.DB.execute("SELECT 1 FROM med_doses INDEXED BY med_doses_profile WHERE profile_id=?", (pid,)).fetchone())
            own = self.own(page)
            self.assertEqual(own["remove"], {"asks": None, "refused": phone_own.DOSED + phone_own.END_IT})
            r = inside("DELETE", at)
            self.assertEqual((r.status_code, r.json()["detail"], self.left(pid)["med_entries"]), (409, phone_own.DOSED + phone_own.END_IT, 1))
        finally:
            made.DB.execute("REINDEX med_doses_profile")

    def test_beside_a_damaged_record(self):
        """What can't be told of its journal entries for another's damage: nothing is changed, and that's what is said."""
        pid = profile("Beside")
        (at, page), (other, _) = self.one(pid), self.one(pid, name="Otheramide")
        with dbm.transaction(made.DB):
            made.DB.execute("INSERT INTO journal(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'me', 1)", (pid, records._enc({"kind": "side_effect", "t": "2026-11-05T10:00", "title": "Rash", "med": "Fictinol"}), made.UID))
            records._bump(made.DB, pid)
        own = self.own(page)
        with dbm.transaction(made.DB):
            made.DB.execute("UPDATE med_entries SET body=? WHERE id=?", (SCRAP, int(other.rsplit("/", 1)[1]),))
            records._bump(made.DB, pid)
        was = made.DB.execute("SELECT * FROM med_entries WHERE profile_id=? ORDER BY id", (pid,)).fetchall()
        for name, said in (("Beside", "Some of Beside's records can't be read, so nothing was changed. Save what can be read, or bring back a backup."),
                           (None, "Some of the records on this phone can't be read, so nothing was changed. Save what can be read, or bring back a backup.")):
            if name is None:
                made.DB.execute("UPDATE profiles SET name='' WHERE id=?", (pid,))
            for method, sent in (("PUT", {**own["fields"], "name": "Fictizole", "was": own["was"]}), ("DELETE", None)):
                r = inside(method, at, sent)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": said, "damaged": True}), method)
            with mock.patch.object(phone_own, "add", side_effect=ValueError("made up")):   # weakened: a save that meets the damage once it's written
                r = inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictiline", "start": "2026-11-01"})
            self.assertEqual((r.status_code, r.json()), (409, {"detail": said.replace("nothing was changed", "this medication may not be saved"), "damaged": True}))
        self.assertEqual([tuple(r) for r in made.DB.execute("SELECT * FROM med_entries WHERE profile_id=? ORDER BY id", (pid,))], [tuple(r) for r in was])

    def test_only_ones_own(self):
        """Not a change to the records' own, one that's gone, or another profile's."""
        pid, other = profile("Mine"), profile("Another")
        at, _ = self.one(other)
        eid = at.rsplit("/", 1)[1]
        with dbm.transaction(made.DB):
            change = medications._save(made.DB, pid, {"id": made.UID, "username": "me"}, {"key": "fictipril", "hidden": True})
        for path in (f"/api/profiles/{pid}/medications/own/{eid}", f"/api/profiles/{pid}/medications/own/{change}", f"/api/profiles/999/medications/own/{eid}"):
            for method in ("PUT", "DELETE"):
                self.assertEqual(inside(method, path, {"name": "Fictinol", "start": "2026-11-01"} if method == "PUT" else None).status_code, 404, (method, path))
        self.assertEqual((self.left(pid)["med_entries"], self.left(other)["med_entries"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
