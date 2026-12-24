#!/usr/bin/env python3
"""Results and a visit typed in on the phone (server/phone_type.py, server/routes_phone_type.py), asked as the app asks:

- the same records and flags as /manual gives the same rows, and what's said is what's kept, read back from Labs
- a slip is refused or said before the button: a comma, a value ten times the last one, a day to come, a range turned round
- the labs offered are those Labs lists, by its names, and what's typed by a name goes in that lab
- a unit that can't be converted, two labs of one name and a result here already are asked; nothing's saved meanwhile
- saved once however often it's sent; undone
- ten years of records, a hundred results
- a medication of their own added, changed and removed

Fictional data only.

  python3 tests/test_phone_type.py
"""
import datetime, json, logging, os, shutil, sys, time, unittest, uuid

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its records and ten years; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

from server import clock, db as dbm, labmap, phone, phone_labs, phone_type, records, routes_manual, series, units   # noqa: E402
from server.importers import common, csv_labs   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, lab, profile, bring, put = mode.inside, made.lab, made.profile, made.bring, made.put
NOW, TODAY = "2026-11-20T17:00:00+00:00", "2026-11-20"   # noon in New York, a Friday
DAY = "2026-11-18"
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


def ask(pid, rows=None, status=200, once=None, **sent):
    body = {"kind": "labs", "day": DAY, "rows": rows, **sent} if rows is not None else sent
    r = inside("POST", f"/api/profiles/{pid}/phone/type", body, {"X-Sanguity-Once": once} if once else None)
    assert r.status_code == status, (r.status_code, r.body)
    return r.json()


def save(pid, rows=None, status=201, **sent):
    return ask(pid, rows, status, save=True, **sent)


def form(pid):
    r = inside("GET", f"/api/profiles/{pid}/phone/type")
    assert r.status_code == 200, r.body
    return r.json()


def ready(pid):
    return series.ready(made.DB, pid, datetime.date.fromisoformat(TODAY), made.UID)


def shown(pid):
    return {s.name: s for s in ready(pid)}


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
        for time_, at in (("", ""), ("08:30", " at 08:30"), ("8:05", " at 08:05"), ("12:00", "")):   # (noon is kept as no time)
            pid = profile("Kept")
            first = ask(pid, self.ROWS, time=time_, lab="Quest")
            self.assertEqual([first["problems"], first["asks"], first["already"], first["button"], first["can_save"], first["import"]],
                             [[], [], None, "Save 7 results", True, None])
            self.assertEqual(first["said"][0], f"Wed 18 Nov 2026{at}, 2 days ago, from Quest")
            self.assertEqual(count(pid), [0, 0, 0])
            done = save(pid, self.ROWS, time=time_, lab="Quest", seen=first["seen"])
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
        self.assertTrue(got[4].startswith("Zinc 80 H µg/dL, flagged high, no reference range") or got[4].startswith("Zinc 80 µg/dL, flagged high, no reference range"), got[4])
        self.assertIn(", flagged low, range 70–140", got[5])
        self.assertEqual({s.name: s.points[0].flag for s in ready(pid)}, {"ALT": "high", "AST": None, "Ferritin": "low", "Zinc": "high", "Copper": "low"})

    def test_a_range_of_their_own(self):
        pid = profile("Own range")
        put(pid, ranges__overrides=[{"lab": "Ferritin", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 50, "high": 150}])
        rows = [{"test": "Ferritin", "value": "40", "unit": "ng/mL"}]
        self.assertEqual(save(pid, rows)["said"][1], "Ferritin 40 ng/mL, below 50–150 (range from settings)")
        self.assertEqual(said_of(pid), ["Ferritin 40 ng/mL, below 50–150 (range from settings)"])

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

    def test_a_comma_is_asked_to_be_a_point(self):
        for v, said in (("11,4", "Write it with a point, not a comma: 11.4."), ("<0,5", "Write it with a point, not a comma: 0.5."), (",5", "Write it with a point, not a comma: 0.5."),
                        ("11, 4", "Write it with a point, not a comma: 11.4."), ("1,250", "Write it without the comma: 1250, or 1.250 with a point."),
                        ("1,234.5", "Write it without the comma: 1234.5."), ("0,500", "Write it with a point, not a comma: 0.500.")):
            self.assertEqual(self.value(value=v), [("value", said)], v)
        self.assertEqual(self.value(low="11,7"), [("low", "Write it with a point, not a comma: 11.7.")])

    def test_a_number_written_wrong_is_never_kept_as_words(self):
        for v in ("11..4", "11.4.2", "11 4", "1O.2", "11·4", "1e999", "11."):
            self.assertEqual(self.value(value=v), [("value", phone_type.NOT_A_NUMBER)], v)
        for v in ("1+", "1:40", "2-5 /hpf", "Not detected", "Positive, weak"):
            self.assertEqual(ask(self.pid, [{"test": "Urine test", "value": v}])["said"][1], f"Urine test “{v}”, given in words, so not judged. {phone_type.NEW_LAB}")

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
        self.assertEqual(ask(self.pid, [HB], day=TODAY, time="11:59")["said"][0], "Fri 20 Nov 2026 at 11:59, today")
        self.addCleanup(made.seen_as)
        made.seen_as(zone="Asia/Tokyo")
        self.assertEqual(form(self.pid)["today"], "2026-11-21")
        self.assertEqual(ask(self.pid, [HB], day="2026-11-21")["problems"], [])
        self.assertEqual(self.problems(rows=[HB], day="2026-11-22"), [(None, "day", phone_type.AHEAD)])

    def test_day_and_month_swapped_can_be_read(self):
        self.assertEqual([ask(self.pid, [HB], day=d)["said"][0] for d in ("2026-04-03", "2026-03-04", "2024-03-04")],
                         ["Fri 3 Apr 2026, 7 months ago", "Wed 4 Mar 2026, 8 months ago", "Mon 4 Mar 2024, 2 years ago"])

    def test_far_from_the_last_one(self):
        line = lambda **r: ask(self.pid, [HB | r])["said"][1]   # noqa: E731
        self.assertEqual(line(value="114"), "Hemoglobin 114 g/dL, above 11.7–15.5. Last time it was 11.2 g/dL.")
        self.assertEqual(line(value="1.14"), "Hemoglobin 1.14 g/dL, below 11.7–15.5. Last time it was 11.2 g/dL.")
        self.assertEqual(line(), "Hemoglobin 11.4 g/dL, below 11.7–15.5")
        self.assertEqual(line(value="114", unit="g/L", low="117", high="155"), "Hemoglobin 114 g/L, below 117–155")   # (the same in another unit)
        self.assertIn("Last time it was 11.2 g/dL", line(unit="g/L"))
        self.assertEqual(line(unit=""), "Hemoglobin 11.4, below 11.7–15.5. No unit: last time it was in g/dL.")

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
            {"name": "Culture", "unit": "", "hint": None}, {"name": "Platelets", "unit": "K/uL", "hint": "Last time: 150–400 K/µL"},
            {"name": "Hemoglobin", "unit": "g/dL", "hint": "Last time: 11.7–15.5 g/dL"}, {"name": "Copper", "unit": "ug/dL", "hint": "Last time: µg/dL"},
            {"name": "Zinc", "unit": "ug/dL", "hint": "Last time: ≥ 60 µg/dL"}, {"name": "INR", "unit": "", "hint": None}])
        listed = [x["name"] for g in phone_labs.labs(made.DB, pid, made.UID)["groups"] for x in g["labs"]]
        self.assertEqual(sorted(set(listed)), sorted(x["name"] for x in got["yours"]))
        self.assertFalse({"Hemoglobin", "Platelets", "Platelet Count"} & set(got["labs"]))
        self.assertIn("Potassium", got["labs"])
        self.assertEqual(got["today"], TODAY)

    def test_the_hint_has_the_unit_range_and_laboratory_of_the_last_report(self):
        pid = profile("Hint")
        save(pid, [{**HB, "low": "", "high": ""}], day="2026-03-01", lab="Willow Creek")
        save(pid, [{**HB, "value": "114", "unit": "g/L", "low": "117", "high": "155"}], day="2026-06-01", lab="Quest")
        self.assertEqual(form(pid)["yours"], [{"name": "Hemoglobin", "unit": "g/L", "hint": "Last time: 117–155 g/L, Quest"}])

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
        self.assertEqual(save(pid, [{"test": "Ferr Lvl", "value": "3.5", "unit": "ng/mL"}])["said"][1], "Iron Store 3.5 ng/mL, no reference range")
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
                         ["You have more than one lab called “metal”. Which one is it?", True, None, ["Ferritin: 3 ng/mL, 1 Feb 2026", "Zinc: 90 µg/dL, 2 Feb 2026"]])
        self.assertEqual(save(pid, rows, 409)["detail"], "Answer the questions first.")
        zinc = next(o["value"] for o in a["options"] if o["said"].startswith("Zinc"))
        self.assertEqual(save(pid, rows, answers={a["id"]: zinc})["said"][1], "Metal 91 µg/dL, no reference range")
        self.assertEqual({s.recorded: len(s.points) for s in ready(pid)}, {"Ferritin": 1, "Zinc": 2})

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
        self.assertEqual([a["said"], a["must"], a["many"], a["picked"], [o["value"] for o in a["options"]]], ["Zinc: 1 result in furlongs. Your chart of it is in µg/dL.", True, False, None, ["apart", "alias"]])
        self.assertFalse(got["can_save"])
        was = count(pid)
        self.assertEqual(save(pid, [self.ZINC, HB], 409)["detail"], "Answer the questions first.")
        self.assertEqual(count(pid), was)
        self.assertEqual(ask(pid, [self.ZINC], 400, answers={a["id"]: "made up"})["detail"], "That isn't an answer to what's asked here. Look at the review again.")
        # an answer is to this question alone, wherever it comes in the list
        other = ask(pid, [{**self.ZINC, "test": "Copper"}, self.ZINC], answers={a["id"]: "apart"})["asks"]
        self.assertEqual([(x["said"].split(":")[0], x["picked"]) for x in other], [("Copper", None), ("Zinc", "apart")])
        done = save(pid, [self.ZINC, HB], answers={a["id"]: "apart", "unit:gone": "apart"})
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

    def test_the_same_result_twice(self):
        pid = profile("Twice")
        save(pid, [HB], time="08:30")
        was = count(pid)
        for time_ in ("08:30", ""):   # (with its day alone it may be the same)
            got = ask(pid, [HB], time=time_)
            self.assertEqual([got["already"], got["said"], got["button"], got["can_save"]], ["Hemoglobin 11.4 g/dL on 18 Nov 2026 is here already, so it won't be saved again.", [], None, False])
            self.assertEqual(save(pid, [HB], 409, time=time_)["detail"], "All of this is here already.")
        self.assertEqual(count(pid), was)
        two = [HB, {"test": "Ferritin", "value": "40", "unit": "ng/mL"}]
        got = ask(pid, two, time="08:30")
        a, = got["asks"]
        self.assertEqual([got["button"], len(got["said"]), a["must"], a["picked"], [o["value"] for o in a["options"]]], ["Save 1 result", 2, False, "leave", ["leave", "again"]])
        got = ask(pid, two, time="08:30", answers={a["id"]: "again"})
        self.assertEqual([got["already"], got["button"], len(got["said"])], ["Hemoglobin 11.4 g/dL on 18 Nov 2026 is here already, and it will be saved again.", "Save 2 results", 3])
        save(pid, two, time="08:30", answers={a["id"]: "again"})
        self.assertEqual(count(pid)[2], was[2] + 2)
        # the word given for one isn't one for another
        self.assertEqual(ask(pid, two, time="08:30", answers={a["id"]: "again"})["button"], None)

    def test_a_result_here_from_a_file(self):
        pid = profile("From a file", [hb(11.4, days=(DAY,))])
        self.assertEqual(ask(pid, [HB])["already"], "Hemoglobin 11.4 g/dL on 18 Nov 2026 is here already, so it won't be saved again.")
        self.assertIsNotNone(ask(pid, [HB | {"value": "114", "unit": "g/L", "low": "", "high": ""}])["already"])
        self.assertIsNone(ask(pid, [HB], day="2026-11-17")["already"])
        self.assertIsNone(ask(pid, [HB], time="19:00")["already"])   # (another draw that day)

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
        pid = profile("Seen")
        seen = ask(pid, [HB])["seen"]
        got = save(pid, [HB | {"value": "11.5"}], 409, seen=seen)
        self.assertEqual([got["detail"], got["said"][1], count(pid)], [phone_type.CHANGED, "Hemoglobin 11.5 g/dL, below 11.7–15.5", [0, 0, 0]])
        save(pid, [HB | {"value": "11.5"}], seen=got["seen"])


class Visit(unittest.TestCase):
    SENT = {"kind": "visit", "day": DAY, "time": "09:15", "title": "Checkup", "who": "Dr. Lee", "where": "Willow Creek", "dx": "Anemia", "note": "Sleeps well.\nBack in May."}

    def test_a_visit(self):
        pid = profile("Visit")
        got = ask(pid, **self.SENT)
        self.assertEqual(got["said"], ["Wed 18 Nov 2026 at 09:15, 2 days ago", "Checkup", "With: Dr. Lee", "At: Willow Creek", "Diagnosis: Anemia", "Note: Sleeps well. Back in May."])
        self.assertEqual([got["button"], count(pid)], ["Save this visit", [0, 0, 0]])
        done = ask(pid, status=201, save=True, seen=got["seen"], **self.SENT)
        self.assertEqual(done["said"], got["said"])
        d = records.assemble(made.DB, pid)
        e, = d["events"]
        x = d["details"][str(e["id"])]
        self.assertEqual([e["t"], e["k"], e["title"], x["who"], x["where"], x["dx"], x["note"]], [f"{DAY}T09:15:00", "visit", "Checkup", "Dr. Lee", "Willow Creek", "Anemia", self.SENT["note"]])
        again = ask(pid, **self.SENT)
        self.assertEqual([again["already"], again["button"]], ["Checkup on 18 Nov 2026 is here already, so it won't be saved again.", None])
        ask(pid, status=409, save=True, **self.SENT)
        ask(pid, status=201, save=True, answers={again["asks"][0]["id"]: "again"}, **self.SENT)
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
        self.assertLess(max(took.values()), .3, took)


class OwnMedication(unittest.TestCase):
    def test_added_changed_and_removed(self):
        pid = profile("Medication")
        at = f"/api/profiles/{pid}/medications/own"
        r = inside("POST", at, {"name": "Vitamin D", "strength": "1000 IU", "start": "2026-11-01"})
        self.assertEqual(r.status_code, 201, r.body)
        eid = r.json()["id"]
        now = lambda: [x["name"] for x in inside("GET", f"/api/profiles/{pid}/phone/medications").json()["now"]]   # noqa: E731
        self.assertEqual(now(), ["Vitamin D"])
        entry = next(x for x in json.loads(records.page(made.DB, pid)[0])["medications"] if x["name"] == "Vitamin D")["own"]
        r = inside("PUT", f"{at}/{eid}", {"name": "Vitamin D3", "strength": "1000 IU", "start": "2026-11-01", "was": entry.get("rev")})
        self.assertEqual((r.status_code, now()), (200, ["Vitamin D3"]), r.body)
        self.assertEqual((inside("DELETE", f"{at}/{eid}").status_code, now()), (200, []))


if __name__ == "__main__":
    unittest.main()
