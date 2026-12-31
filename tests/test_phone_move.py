#!/usr/bin/env python3
"""A whole profile brought to the phone (server/phone_move.py): the Export everything zip of a self-hosted Sanguity, or of
another phone, added in the app.

- There and back: the records, settings, watch data, home readings, medications with their schedules and doses and the journal
  are the same in the export made of it again, and in one loaded on a server.
- The settings come only into a profile without records, beside those the person chose there; any other keeps its own. What stays is said.
- An export for someone born on another day is asked about before anything else.
- Whatever the settings and the watch data of a file hold, what can't be used costs itself alone and is said.
- Undo takes the settings back too, but for what the person has changed since.
- A server's export, and what its import page says of one, stay as they are, but for the units in settings.json.

Fictional data only.

  python3 tests/test_phone_move.py
"""
import contextlib, datetime, errno, io, json, logging, os, re, shutil, sqlite3, sys, unittest, zipfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_mode as mode   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its ten years; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

import test_phone_review as rev   # noqa: E402
from test_phone_review import add, added, answer, new_profile, pressed, review, said, visit   # noqa: E402
from test_phone_undo import SCRAP, everything   # noqa: E402

from server import (clock, config, crypto, db as dbm, export, importers, jobs, journal, med_log, med_reminders, med_supply, medications, phone, phone_damage, phone_move, phone_undo,   # noqa: E402
                    profiles as prof, records, settings, watch_store)

inside = mode.inside
README = {"README.txt": "Sanguity export: a fictional one\n"}
UNITS = {"lab": "si", "weight": "kg", "temperature": "C", "height": "cm"}
RANGE = {"lab": "Ferritin", "unit": "ng/mL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 20, "high": 200}
BORN = "1986-03-14"
ABOUT = {"_format": settings.FORMAT, "_display": {"units": UNITS},
         "person": {"birthDate": BORN, "sex": "male", "heights": [{"date": "2010-05-01", "cm": 181, "unit": "cm"}]},
         "ranges": {"overrides": [RANGE, {**RANGE, "lab": "Zinc", "unit": "ug/dL"}, {**RANGE, "lab": "Glucose", "unit": "mg/dL"}]},
         "labNicknames": {**settings.SETTINGS["labNicknames"].default, **{f"Quix{x}": f"Mine {x}" for x in "abcde"}},
         "milestones": [{"date": "2024-01-02", "label": "Began (fictional)", "primary": True}]}
WATCH = {"updated": "2026-11-20T07:00:00", "tz": "America/New_York", "last_payload": None,
         "metrics": [{"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity", "pts": [["2026-03-01", 4000], ["2026-03-02", 5000.5]]},
                     {"key": "glucose_dist", "name": "CGM readings", "unit": "readings", "group": "Glucose", "pts": [["2026-03-01", [80, 1, 0, 2]]]}],
         "exercise": [{"start": "2026-03-01T12:00:00+00:00", "end": "2026-03-01T12:30:00+00:00", "name": "walking", "kind": "walking", "minutes": 30,
                       "hr": {"avg": 101.5, "max": 120, "hist": [[100, 60], [101, 1740]]}}],
         "bp_readings": [["2026-03-01T12:53:00+00:00", 132, 78, None, "Fictional Cuff", "Health Connect"]],
         "temp_readings": [["2026-03-01T13:36:00+00:00", 37.5, "Fictional Thermometer", "Health Connect"]],
         "med_doses": [["2026-03-01T08:00:00-05:00", "Fictipril", "taken", 1, "tablet", "Apple Health"]]}
OWN_STAY = "This profile's own settings stay as they are."


def setUpModule():
    rev.setUpModule()
    logging.getLogger("sanguity").setLevel(logging.CRITICAL)   # failures are expected here
    made.DB = dbm.connect()
    made.UID = mode.person_id()


def tearDownModule():
    made.DB.close()
    shutil.rmtree(made.TMP, True)
    rev.tearDownModule()


@contextlib.contextmanager
def a_server():
    """The app as it is self-hosted."""
    with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch, read at call time
        yield


def exported(pid):
    """Export everything of a profile: the zip."""
    p = export.plan(made.DB, pid, reader=made.UID)
    return b"".join(export.stream(p, "rosalind", uid=made.UID))


def parts(blob):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        return {n: z.read(n) for n in z.namelist()}


def files_of(events=(), about=None, watch=None, files=None, **more):
    """An export by hand, as its unpacked files."""
    data = {"events": [visit(1, "Eye exam")] if events == () else list(events), "details": {}, "labs": [], "costs": [], **more}
    text = lambda x: x if isinstance(x, (str, bytes)) else json.dumps(x)   # noqa: E731
    return {**README, "data.json": json.dumps(data), **({} if about is None else {"settings.json": text(about)}),
            **({} if watch is None else {"watch/daily.json": text(watch)}), **(files or {})}


def own(pid):
    """The profile's own settings, by key."""
    return settings.stored(made.DB, "profile", pid)


def units():
    return settings.stored(made.DB, "user", uid=made.UID).get("units")


def no_units():
    with dbm.transaction(made.DB):
        settings.clear(made.DB, ["units"], "user", uid=made.UID)


def about_of(r):
    """{what: value} of the review's group about the person, or None; of its own ranges and lab names, each value in a list."""
    (g,) = [g for g in r["groups"] if g["name"].startswith("About ")] or [None]
    out = {}
    for x in g["rows"] if g else ():
        if x["what"] in ("Own range", "Lab name"):
            out.setdefault(x["what"], []).append(x["value"])
        else:
            out[x["what"]] = x["value"]
    return g and out


def brought(pid, files):
    """Added, with nothing to answer: (its review before, and once it's saved)."""
    jid = added(pid, files)
    r = review(pid, jid)
    out = add(pid, jid)
    assert out["state"] == "saved", out
    return r, out


def field(pid, key, value):
    """A field of the profile changed in the app; one that isn't on its page yet, as it'd be kept."""
    if key == "bloodType":
        with dbm.transaction(made.DB):
            return settings.put(made.DB, f"person.{key}", value, "profile", pid)
    r = inside("PUT", f"/api/profiles/{pid}/phone/profile", {"key": key, "value": value})
    assert r.status_code == 200, r.body


def scheduled(pid, times=("08:00", "20:00")):
    """Its one medication, at times each day in Chicago."""
    (key,) = [m["key"] for m in medications.whole(made.DB, pid)[0]]
    with dbm.transaction(made.DB):
        med_reminders.add(made.DB, pid, dict(phone.person(made.DB)),
                          med_reminders.check(made.DB, pid, key, list(times), list(med_reminders.DAYS), "2026-12-01", None, "America/Chicago"))


def undone(pid, iid):
    r = inside("POST", f"/api/profiles/{pid}/imports/{iid}/undo")
    assert r.status_code == 200, r.body
    return r.json()


def scrubbed(x):
    """x without what's another's on another install: ids, when something was kept, and by whom or from a file."""
    if isinstance(x, dict):
        return {k: scrubbed(v) for k, v in x.items() if k not in ("id", "imp", "via", "ver", "rev", "at", "by", "changed", "changed_by", "created", "built", "file", "filed", "src_fmt")}
    return [scrubbed(v) for v in x] if isinstance(x, list) else x


def compared(blob):
    """What an export holds, as it must come back: {part: its entries as text, sorted}."""
    files = parts(blob)
    d, out = json.loads(files["data.json"]), {}
    said_ = {e["id"]: f"{e['k']} {e['t']} {e['title']}" for e in d["events"]}
    details = d.pop("details")
    d.pop("imports", None)   # (each install's own list of what came in)

    def detail(e):
        x = details.get(str(e["id"]))
        if not isinstance(x, dict):
            return x
        return {**x, **({"ids": sorted(said_[i] for i in x["ids"])} if "ids" in x else {}), **({"url": x["url"] and x["url"].rsplit("/", 1)[-1]} if "url" in x else {})}
    d["events"] = [[e, detail(e)] for e in d["events"]]
    d["labs"] = [[s.get("key"), s["name"], s["unit"], s.get("panel"), p]
                 for s in d["labs"] for k in ("pts", "txt") for p in s.get(k) or []]
    d["costs"] = [{**c, "of": said_.get(c["id"], c["id"])} for c in d["costs"]]
    for k, v in d.items():
        for part, x in (v.items() if isinstance(v, dict) else ((None, v),)):
            out[f"{k} {part or ''}"] = sorted(json.dumps(scrubbed(y), sort_keys=True) for y in (x if isinstance(x, list) else [x]))
    return {**out, "settings": json.loads(files["settings.json"]), "watch": json.loads(files.get("watch/daily.json") or "null")}


def lived_in(pid):
    """What a person has besides: settings of every kind, their own medication with its schedule and doses, a note."""
    who = dict(phone.person(made.DB))
    with dbm.transaction(made.DB):
        for k, v in {"person.heights": [{"date": "2010-05-01", "cm": 166, "unit": "cm"}], "person.bloodType": "O+", "person.contacts": [{"name": "Lee Fictional", "relationship": "Friend", "phone": "555 0100"}],
                     "labNicknames": {**settings.SETTINGS["labNicknames"].default, "Magnesium": "Mg (mine)"}, "milestones": ABOUT["milestones"], "overview.keyLabs": ["Ferritin"],
                     "journal.groups": [{"name": "Migraine day", "symptoms": ["Headache", "Nausea"]}], "meds.refillLead": 10}.items():
            settings.put(made.DB, k, v, "profile", pid)
        key = medications.add_own(made.DB, pid, who, {"name": "Fictinol 5 mg", "start": "2026-01-05"})
        key = key if isinstance(key, str) else next(m["key"] for m in medications.whole(made.DB, pid)[0] if m["name"] == "Fictinol 5 mg")
        med_reminders.add(made.DB, pid, who, {"name": "Fictinol 5 mg", "med": key, "from": "2026-01-05", "times": ["08:00"]})
        med_log.add(made.DB, pid, who, med_log.check(made.DB, pid, key, "2026-03-08T09:00", "taken", today=clock.today()))
        journal.add(made.DB, pid, who, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well (fictional)"})


class ThereAndBack(unittest.TestCase):
    maxDiff = 3000

    def the_same(self, a, b, but=()):
        a, b = compared(a), compared(b)
        self.assertEqual(sorted(a), sorted(b))
        for part in a:
            if part not in but and a[part] != b[part]:
                if isinstance(a[part], list):
                    self.fail((part, len(a[part]), len(b[part]), [x[:700] for x in a[part] if x not in b[part]][:2], [x[:700] for x in b[part] if x not in a[part]][:2]))
                self.assertEqual(a[part], b[part], part)
        return a

    def test_there_and_back(self):
        """Ten years from a server, on the phone and back on a server."""
        no_units()
        with a_server():
            src = made.ten_years()
            with open(os.path.join(made.TMP, "ten-years", "watch", "daily.json"), encoding="utf-8") as f:
                watch = json.load(f)
            with dbm.transaction(made.DB):
                watch_store.save_import(made.DB, src, {**watch, "med_doses": WATCH["med_doses"]})
            lived_in(src)
            made.put(units=UNITS)
            blob = exported(src)
        self.assertEqual(json.loads(parts(blob)["settings.json"])["_display"], {"units": UNITS})
        no_units()   # (the phone's own person has chosen none)
        pid = new_profile()
        jid = added(pid, {"export.zip": blob})
        r = review(pid, jid)
        self.assertEqual([a for a in r["asks"] if a["must"]], [])
        got = about_of(r)
        self.assertEqual((got["Birth date"], got["Sex"], got["Blood type"], got["Height"]), ("Jun 15, 1960", "Female", "O+", "1 height"), got)
        self.assertEqual(len(got["Own range"]), len(own(src)["ranges.overrides"]))
        self.assertFalse([x for x in said(r) if "aren't added" in x or "left out" in x and "watch" in x], said(r))
        self.assertEqual(add(pid, jid)["state"], "saved")
        self.assertEqual(units(), UNITS)
        back = exported(pid)
        a = self.the_same(blob, back)
        self.assertGreater(len(a["events "]), 1000)
        self.assertGreater(len(a["watch"]["metrics"]), 30)
        self.assertTrue(a["medEntries "] and a["doses "] and a["reminders "] and a["journal "])
        with a_server():
            to = prof.create_profile(made.DB, "Loaded (fictional)", owner_id=made.UID)
            path = os.path.join(made.TMP, "back.zip")
            with open(path, "wb") as f:
                f.write(back)
            export.import_archive(made.DB, to, path)
            self.the_same(back, exported(to))

    def test_an_export_from_before(self):
        """0.3.7's settings.json says nothing of units; one from before version 30 has the birth date's old name; one older
        still has its milestones among the records."""
        no_units()
        pid = new_profile()
        r, _ = brought(pid, files_of(about={k: v for k, v in ABOUT.items() if k != "_display"}, watch=WATCH))
        self.assertNotIn("Units", about_of(r))
        self.assertIsNone(units())
        self.assertEqual(own(pid)["person.birthDate"], BORN)
        pid = new_profile()
        brought(pid, files_of(about={"_format": "sanguity-settings/2", "ranges": {"birthDate": BORN, "sex": "female"}},
                              milestones=[{"date": "2020-02-03", "label": "Old (fictional)"}]))
        have = own(pid)
        self.assertEqual((have["person.birthDate"], have["person.sex"], have["milestones"]), (BORN, "female", [{"date": "2020-02-03", "label": "Old (fictional)"}]))

    def test_the_samples_of_its_recordings_come_too(self):
        key = "ecg:0123456789abcdef"
        wave = {"key": key, "rate": 512, "unit": "µV", "lead": "Lead I", "samples": [1, 2.5, -3] * 100}
        heard = {"key": key, "type": "ecg", "start": "2026-03-01T14:00:00+00:00", "classification": "Sinus Rhythm", "rate": 512, "samples": 300, "unit": "µV", "wave": True}
        pid = new_profile()
        brought(pid, files_of(watch={**WATCH, "ecg": [heard]}, files={"watch/ecg/0123456789abcdef.json": json.dumps(wave), "watch/ecg/ffffffffffffffff.json": "{}"}))
        self.assertEqual(watch_store.wave(made.DB, pid, "0123456789abcdef"), wave)
        self.assertEqual(json.loads(parts(exported(pid))["watch/ecg/0123456789abcdef.json"]), wave)
        for bad in ({**wave, "samples": ["1"] * 9}, {**wave, "key": "ecg:ffffffffffffffff"}, [], "[" * 100_000):
            pid = new_profile()
            r, _ = brought(pid, files_of(watch={**WATCH, "ecg": [heard]}, files={"watch/ecg/0123456789abcdef.json": bad if isinstance(bad, str) else json.dumps(bad)}))
            self.assertIn("The recording of 1 ECG in this export couldn't be read, so it's left out.", said(r))
            self.assertIsNone(watch_store.wave(made.DB, pid, "0123456789abcdef"))


class Whose(unittest.TestCase):
    maxDiff = 3000

    def setUp(self):
        no_units()

    def test_what_the_review_says(self):
        pid = new_profile()
        with dbm.transaction(made.DB):
            made.DB.execute("UPDATE profiles SET name='Ben' WHERE id=?", (pid,))
        r, out = brought(pid, files_of(about=ABOUT, watch=WATCH))
        self.assertEqual(r["groups"][0], {"name": "About Ben", "n": 13, "more": 0, "rows": [
            {"what": what, "value": value, "day": None, "ahead": False} for what, value in (
                ("Birth date", "Mar 14, 1986"), ("Sex", "Male"), ("Height", "1 height"), ("Own range", "Ferritin: 20 to 200 ng/mL"), ("Own range", "Zinc: 20 to 200 ug/dL"),
                ("Own range", "Glucose: 20 to 200 mg/dL"), *(("Lab name", f"Quix{x} is shown as “Mine {x}”") for x in "abcde"), ("Milestones", "1 milestone"),
                ("Units", "mmol/L, g/L (SI), kg, °C, cm"))]})
        self.assertNotIn(OWN_STAY, said(r))
        self.assertIn("This export also adds 1 dose a phone or watch logged.", said(r))
        self.assertIn("Also from this export: birth date, sex, 1 height, 3 own ranges, 5 lab names, 1 milestone, units and 1 dose a phone or watch logged.", said(out))
        want = settings.from_file(ABOUT)
        self.assertEqual({k: own(pid).get(k) for k in want}, want)
        self.assertEqual(units(), UNITS)
        self.assertEqual(watch_store.load(made.DB, pid), WATCH)
        self.assertEqual(r["button"], "Add 1 record", r)   # (its visit; the home readings, the days of steps and the workout are said to have no screen yet)

    def test_each_range_and_lab_name_is_shown(self):
        """They change how results read, so the review has each in words, however many, and says what the ranges do."""
        note = "Results whose report gives no range, also ones you add later, are judged by these ranges."
        names = settings.SETTINGS["labNicknames"].default
        about = {"_format": settings.FORMAT, "ranges": {"overrides": [{"lab": "Potassium", "unit": "mmol/L", "low": 1, "high": 10}, {"lab": "Sodium", "unit": "mmol/L", "low": 100, "sex": "female"},
                                                                      {"lab": "Sodium", "unit": "mmol/L", "high": 200, "sex": "male", "ageFrom": 3, "ageTo": 90},
                                                                      {"lab": "A \u202elab", "unit": "of mine", "low": 1.5, "high": 2}]},
                 "labNicknames": {**{k: v for k, v in names.items() if k != "Platelet Count"}, "Potassium": "Magnesium", "Sodium": "So \u202edium”, fine"}}
        labs = [{"name": "Potassium", "unit": "mmol/L", "key": "x:k", "pts": [["2026-02-14T10:00:00", 7.5, None, None, "", "7.5"]]}]
        r, out = brought(new_profile(), files_of(about=about, labs=labs))
        self.assertEqual(about_of(r), {"Own range": ["Potassium: 1 to 10 mmol/L", "Sodium: 100 mmol/L or more, female", "Sodium: 200 mmol/L or less, male, ages 3 to 90", "“A lab”: 1.5 to 2 “of mine”"],
                                       "Lab name": ["“Platelet Count” isn't shown as Platelets", "Potassium is shown as Magnesium", "Sodium is shown as “So dium, fine”"]})
        self.assertIn(note, said(r))
        self.assertIn("Also from this export: 4 own ranges and 3 lab names.", said(out))
        many = {"_format": settings.FORMAT, "ranges": {"overrides": [{**RANGE, "lab": f"Lab {i}"} for i in range(200)]}, "labNicknames": {f"Lab {i}": f"Mine {i}" for i in range(500)}}
        r, _ = brought(new_profile(), files_of(about=many))
        got = about_of(r)
        self.assertEqual((len(got["Own range"]), len(got["Lab name"])), (200, 500 + len(names)))
        self.assertEqual((r["groups"][0]["n"], r["groups"][0]["more"]), (700 + len(names), 0))
        self.assertNotIn(note, said(brought(new_profile(), files_of(about={"person": {"sex": "male"}}))[0]))

    def test_only_settings(self):
        """An export with no records: there's something to add all the same."""
        pid = new_profile()
        r, out = brought(pid, files_of(events=[], about=ABOUT))
        self.assertEqual((r["headline"], r["button"], r["can_add"]), ("More from your export", "Add these", True))
        self.assertEqual(own(pid)["person.birthDate"], BORN)
        undone(pid, out["import"])
        self.assertEqual(own(pid), {})

    def test_one_with_records_keeps_its_own(self):
        pid = new_profile()
        brought(pid, files_of(events=[visit(9, "Here already")]))
        r, _ = brought(pid, files_of(about=ABOUT, watch=WATCH))
        self.assertIsNone(about_of(r))
        self.assertIn(OWN_STAY, said(r))
        self.assertIn("1 dose a phone or watch logged isn't added: this profile has records of its own.", said(r))
        self.assertEqual((own(pid), units()), ({}, None))
        have = watch_store.load(made.DB, pid)
        self.assertEqual((have["bp_readings"], have.get("med_doses")), (WATCH["bp_readings"], None))
        r, _ = brought(pid, files_of(events=[visit(3, "Another")]))   # (an export with none says nothing of them)
        self.assertNotIn(OWN_STAY, said(r))

    def test_what_is_a_record(self):
        """One result typed in, a line of a schedule, a scan, a note: with any of them the profile keeps its own settings."""
        who = phone.session(made.DB)

        def do(fn):
            def one(pid):
                with dbm.transaction(made.DB):
                    fn(pid)
            return one

        def typed(pid):
            body = {"kind": "labs", "day": "2026-11-18", "rows": [{"test": "Hemoglobin", "value": "13.4", "unit": "g/dL"}]}
            mark = inside("POST", f"/api/profiles/{pid}/phone/type", body).json()["mark"]
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/phone/type", {**body, "save": True, "mark": mark}).status_code, 201)

        for name, does in {
                "typed": typed, "schedule": do(lambda pid: med_reminders.add(made.DB, pid, who, {"text": "Made up", "from": "2026-01-01", "times": ["08:00"]})),
                "note": do(lambda pid: journal.add(made.DB, pid, who, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept"})),
                "own medication": do(lambda pid: medications.add_own(made.DB, pid, who, {"name": "Zinc", "start": "2026-01-05"})),
                "document": do(lambda pid: made.DB.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?,?,?,'pdf')", (f"doc{pid}", pid, crypto.enc("/nowhere"))))}.items():
            with self.subTest(name):
                pid = new_profile()
                does(pid)
                was = own(pid)
                r, _ = brought(pid, files_of(about=ABOUT))
                self.assertEqual((about_of(r), OWN_STAY in said(r)), (None, True), said(r))
                self.assertEqual((own(pid), units()), (was, None))

    def test_what_they_chose_stays_and_the_rest_comes(self):
        """Settings typed in More before their own export is added: those stay, and are named where the export says something else."""
        want = settings.from_file(ABOUT)
        for chosen, stays in (({"birthDate": BORN}, None), ({"sex": "female"}, "Your sex here stays as it is."), ({"sex": "female", "birthDate": BORN, "bloodType": "O+"}, "Your sex here stays as it is."),
                              ({"sex": "female", "units.weight": "lb"}, "Your sex and weight unit here stay as they are."), ({"units.weight": "lb"}, "Your weight unit here stays as it is."), ({"units.weight": "kg"}, None)):
            with self.subTest(chosen):
                no_units()
                pid = new_profile()
                for k, v in chosen.items():
                    field(pid, k, v)
                was, had = own(pid), units()
                r, out = brought(pid, files_of(about=ABOUT, watch=WATCH))
                self.assertEqual([x for x in said(r) if "stay" in x], [stays] if stays else [])
                self.assertEqual({k: own(pid).get(k) for k in want}, {**want, **{k: v for k, v in was.items() if k in want}})
                self.assertEqual({k: own(pid)[k] for k in was}, was)
                self.assertEqual(units(), {**UNITS, "weight": (had or UNITS)["weight"]})   # (each unit by itself)
                self.assertEqual(about_of(r)["Units"], "mmol/L, g/L (SI), °C, cm" if had else "mmol/L, g/L (SI), kg, °C, cm")
                self.assertEqual({k: k in about_of(r) for k in ("Birth date", "Sex", "Own range")},
                                 {"Birth date": "birthDate" not in chosen, "Sex": "sex" not in chosen, "Own range": True})
                self.assertIn("This export also adds 1 dose a phone or watch logged.", said(r))   # (doses go by the records alone)
                self.assertEqual(watch_store.load(made.DB, pid), WATCH)
                undone(pid, out["import"])   # only what came
                self.assertEqual((own(pid), units()), (was, had))
                self.assertEqual(about_of(brought(pid, files_of(about=ABOUT))[0]), about_of(r))
        no_units()
        pid = new_profile()   # one that's taken back to what every profile has is no choice of theirs
        field(pid, "sex", "female")
        field(pid, "sex", "")
        brought(pid, files_of(about=ABOUT))
        self.assertEqual(own(pid)["person.sex"], "male")

    def test_units_all_chosen_or_unread(self):
        """With none that comes, they're named as one; a row that can't be read is all theirs, and isn't written over."""
        mine, note = {"lab": "conventional", "weight": "lb", "temperature": "F", "height": "ftin"}, "Your units here stay as they are."
        made.put(units=mine)
        r, _ = brought(new_profile(), files_of(about=ABOUT))
        self.assertEqual(([x for x in said(r) if "stay" in x], about_of(r).get("Units"), units()), ([note], None, mine))
        self.assertNotIn("The units are for every profile on this phone.", said(r))
        r, _ = brought(new_profile(), files_of(about={**ABOUT, "_display": {"units": {"weight": "kg", "height": "ftin"}}}))   # (what it leaves as reported says nothing)
        self.assertEqual(([x for x in said(r) if "stay" in x], units()), ([note], mine))
        for value, stays, after in (("[", note, "["), ('{"weight": [], "x": 1}', note, '{"weight": [], "x": 1}'),
                                    ('{"weight": "lb"}', "Your weight unit here stays as it is.", json.dumps({**UNITS, "weight": "lb"}, separators=(",", ":")))):
            with self.subTest(value), dbm.transaction(made.DB):
                made.DB.execute("UPDATE settings SET value=? WHERE key='units' AND user_id=?", (value, made.UID))
            r, _ = brought(new_profile(), files_of(about=ABOUT))
            self.assertEqual([x for x in said(r) if "stay" in x], [stays])
            self.assertEqual(made.DB.execute("SELECT value FROM settings WHERE key='units' AND user_id=?", (made.UID,)).fetchone()[0], after)

    def test_own_ranges_are_one_set(self):
        """Theirs or the export's, never both, as two sets can say two things of a test; and it's said that the export's don't come."""
        note, theirs = "The export's own ranges don't come, as you have your own here.", ABOUT["ranges"]["overrides"]
        for mine, told in (([{**RANGE, "low": 30}], True), (theirs[:1], True), (theirs, False), ([*theirs, {**RANGE, "lab": "Quixotin"}], False)):
            with self.subTest(mine):
                pid = new_profile()
                with dbm.transaction(made.DB):
                    settings.put(made.DB, "ranges.overrides", mine, "profile", pid)
                was = own(pid)["ranges.overrides"]
                r, _ = brought(pid, files_of(about=ABOUT))
                self.assertEqual([x for x in said(r) if "ranges" in x], [note] if told else [])
                self.assertEqual((own(pid)["ranges.overrides"], own(pid)["person.birthDate"]), (was, BORN))
        self.assertNotIn(note, said(brought(new_profile(), files_of(about=ABOUT))[0]))

    def test_one_they_chose_that_cant_be_read(self):
        """It's theirs all the same: it isn't written over, and all else comes."""
        pid = new_profile()
        with dbm.transaction(made.DB):
            made.DB.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('person.sex', ?, ?, 1)", (pid, SCRAP))
        r, out = brought(pid, files_of(about=ABOUT))
        self.assertIn("Your sex here stays as it is.", said(r))
        self.assertEqual((about_of(r)["Birth date"], own(pid)["person.birthDate"], "person.sex" in own(pid)), ("Mar 14, 1986", BORN, False))
        undone(pid, out["import"])
        self.assertEqual(made.DB.execute("SELECT key, sealed FROM settings WHERE profile_id=?", (pid,)).fetchone()[:], ("person.sex", SCRAP))

    def test_what_doesnt_fit_with_what_they_chose(self):
        """A birth date and a height are checked together, whoever said them: what the person chose wins."""
        old = {**ABOUT, "person": {"birthDate": BORN, "sex": "male", "dueDate": "1986-04-01"}}
        for key, value, about, left, comes in (
                ("person.heights", [{"date": "1970-01-01", "cm": 170, "unit": "cm"}], old, "The export's birth date and due date don't fit with what you chose here, so they're left out.", {"person.sex"}),
                ("person.heights", [{"date": "1970-01-01", "cm": 170, "unit": "cm"}], {"person": {"birthDate": BORN, "sex": "male"}},
                 "The export's birth date doesn't fit with what you chose here, so it's left out.", {"person.sex"})):
            with self.subTest(left):
                pid = new_profile()
                with dbm.transaction(made.DB):
                    settings.put(made.DB, key, value, "profile", pid)
                r, _ = brought(pid, files_of(about=about))
                self.assertIn(left, said(r))
                self.assertNotIn("Birth date", about_of(r))
                self.assertEqual(comes, comes & set(own(pid)))
                self.assertFalse({"person.birthDate", "person.dueDate"} & set(own(pid)))

    def test_born_another_day_without_records(self):
        """Their birth date typed here, another in the export: asked, and the review follows the answer."""
        both = {**ABOUT, "person": {**ABOUT["person"], "bloodType": "O+"}}

        def asked():
            no_units()
            pid = new_profile()
            field(pid, "birthDate", "2015-05-02")
            field(pid, "bloodType", "A+")
            return pid, added(pid, files_of(about=both))
        pid, jid = asked()
        r = review(pid, jid)
        self.assertEqual(([a["id"] for a in r["asks"]], r["can_add"]), (["born"], False))
        self.assertEqual([x for x in said(r) if "stay" in x or "fit" in x], [])   # (it isn't known yet)
        self.assertEqual(set(about_of(r)), {"Sex", "Own range", "Lab name", "Milestones", "Units"})
        keep, use, _ = (o["value"] for o in r["asks"][0]["options"])
        answer(pid, jid, {"born": use})
        r = review(pid, jid)
        self.assertEqual((about_of(r)["Birth date"], about_of(r)["Height"], [x for x in said(r) if "stay" in x or "fit" in x]), ("Mar 14, 1986", "1 height", ["Your blood type here stays as it is."]))
        answer(pid, jid, {"born": keep})
        r = review(pid, jid)
        self.assertEqual([x for x in said(r) if "stay" in x or "fit" in x],
                         ["Your birth date and blood type here stay as they are.", "The export's heights don't fit with what you chose here, so they're left out."])
        self.assertFalse({"Birth date", "Height", "Blood type"} & set(about_of(r)))
        add(pid, jid)
        have = own(pid)
        self.assertEqual((have["person.birthDate"], have["person.sex"], have["person.bloodType"], "person.heights" in have, units()), ("2015-05-02", "male", "A+", False, UNITS))
        pid, jid = asked()
        answer(pid, jid, {"born": use})
        out = add(pid, jid)
        have = own(pid)
        self.assertEqual((have["person.birthDate"], have["person.sex"], have["person.bloodType"], len(have["person.heights"])), (BORN, "male", "A+", 1))
        undone(pid, out["import"])
        self.assertEqual((own(pid), units()), ({"person.birthDate": "2015-05-02", "person.bloodType": "A+"}, None))

    def test_only_another_birth_date(self):
        """An export that holds nothing else: it's asked about, and there's nothing to add with the one here kept."""
        pid = new_profile()
        field(pid, "birthDate", "2015-05-02")
        jid = added(pid, files_of(events=[], about={"person": {"birthDate": BORN}}))
        r = review(pid, jid)
        self.assertEqual((r["state"], [a["id"] for a in r["asks"]], r["can_add"]), ("review", ["born"], False))
        keep, use, _ = (o["value"] for o in r["asks"][0]["options"])
        answer(pid, jid, {"born": keep})
        r = review(pid, jid)
        self.assertEqual((r["headline"], r["said"], r["can_add"], len(r["asks"])), ("Nothing new", "With this answer there's nothing to add.", False, 1))
        answer(pid, jid, {"born": use})
        r = review(pid, jid)
        self.assertEqual((r["headline"], about_of(r), r["can_add"]), ("More from your export", {"Birth date": "Mar 14, 1986"}, True))
        self.assertEqual(add(pid, jid)["state"], "saved")
        self.assertEqual(own(pid), {"person.birthDate": BORN})

    def test_the_units_are_for_everyone(self):
        """They're the person's: said where another profile's numbers change with them."""
        note = "The units are for every profile on this phone."
        new_profile()
        self.assertIn(note, said(brought(new_profile(), files_of(about=ABOUT))[0]))
        self.assertNotIn(note, said(brought(new_profile(), files_of(about=ABOUT))[0]))   # (chosen by now)
        no_units()
        self.assertNotIn(note, said(brought(new_profile(), files_of(about={k: v for k, v in ABOUT.items() if k != "_display"}))[0]))
        with mock.patch.object(phone_move, "_others", lambda db, pid: False):   # weakened: only that there's one profile, where these tests have many
            self.assertNotIn(note, said(brought(new_profile(), files_of(about=ABOUT))[0]))

    def test_the_review_is_of_the_profile_as_it_is(self):
        """A setting typed while the review waits: what it said isn't what's saved."""
        pid = new_profile()
        jid = added(pid, files_of(about=ABOUT))
        r = review(pid, jid)
        field(pid, "sex", "female")
        self.assertEqual(pressed(pid, jid, r["mark"]).status_code, 409)
        self.assertIn("Your sex here stays as it is.", said(review(pid, jid)))
        self.assertEqual(add(pid, jid)["state"], "saved")
        self.assertEqual((own(pid)["person.sex"], own(pid)["person.birthDate"]), ("female", BORN))

    def test_someone_born_on_another_day(self):
        """Asked first, and alone: which of the two is right, or that it's someone else."""
        lab = {"name": "HGB x", "unit": "g/dL", "key": "x:l", "pts": [["2026-02-14T10:00:00", 13, 12, 16, "", "13"]]}
        more = {"labs": [lab, {**lab, "name": "Hemoglobin", "key": "x:m", "unit": "g/L", "pts": [["2026-02-15T10:00:00", 130, 120, 160, "", "130"]]}]}

        def asked(born="2015-05-02", about=ABOUT):
            pid = new_profile()
            made.bring(pid, [made.lab("Hemoglobin", "g/dL", [["2025-02-14T10:00:00", 13.1, 12, 16, "", "13.1"]])])
            with dbm.transaction(made.DB):
                settings.put(made.DB, "person.birthDate", born, "profile", pid)
            jid = added(pid, files_of(about=about, **more))
            return pid, jid, review(pid, jid)
        pid, jid, r = asked()
        (q,) = r["asks"]
        self.assertEqual((q["said"], q["must"], q["picked"], r["can_add"]), ("This export is for someone born Mar 14, 1986. This profile says May 2, 2015.", True, None, False))
        self.assertEqual([o["said"] for o in q["options"]], ["The same person, born May 2, 2015", "The same person, born Mar 14, 1986", "Someone else"])
        self.assertTrue(all(o["own"] for o in q["options"]))
        whose = lambda r: [x for x in said(r) if "their records are of" in x or "birth date is another" in x]   # noqa: E731
        theirs = ["These files say their records are of “a fictional one”, born Mar 14, 1986. This profile has another name: “Rosalind Fictional”."]
        self.assertEqual((whose(r), r["notes"][0]["said"]), (theirs, theirs[0]), "the two days are the question's to say")
        self.assertEqual(pressed(pid, jid).status_code, 409)
        keep, use, other = (o["value"] for o in q["options"])
        answer(pid, jid, {q["id"]: other})
        r = review(pid, jid)
        self.assertEqual((r["can_add"], len(r["asks"]), r["said"]), (False, 1, "Then this isn't added here. Open the profile it's for, or make one, and add it there."))
        self.assertEqual(pressed(pid, jid).status_code, 409)
        becomes = "This profile's birth date becomes Mar 14, 1986. Its other settings stay as they are."
        self.assertEqual([x for x in said(r) if "stay" in x], [])
        for picked, note in ((use, becomes), (keep, OWN_STAY), (use, becomes), (keep, OWN_STAY)):   # (it follows the answer)
            answer(pid, jid, {q["id"]: picked})
            r = review(pid, jid)
            self.assertEqual(whose(r), theirs)
            self.assertFalse(any(n["open"] for n in r["notes"] if n["said"] in theirs))   # (the same person: folded)
            self.assertEqual(([x for x in said(r) if "stay" in x], about_of(r)), ([note], {"Birth date": "Mar 14, 1986"} if picked == use else None))
        self.assertTrue(r["can_add"])
        self.assertEqual(add(pid, jid)["state"], "saved")
        self.assertEqual(own(pid), {"person.birthDate": "2015-05-02"})
        pid, jid, r = asked()
        answer(pid, jid, {"born": use})
        out = add(pid, jid)
        self.assertEqual(own(pid), {"person.birthDate": BORN})
        undone(pid, out["import"])
        self.assertEqual(own(pid), {"person.birthDate": "2015-05-02"})
        self.assertEqual([a for a in asked(BORN)[2]["asks"] if a["id"] == "born"], [])
        self.assertEqual([a for a in asked(about={**ABOUT, "person": {"birthDate": "14/3/1986"}})[2]["asks"] if a["id"] == "born"], [])
        pid = new_profile()   # what's here can't be so with the export's day: it isn't offered
        with dbm.transaction(made.DB):
            settings.put(made.DB, "person.birthDate", "1950-01-01", "profile", pid)
            settings.put(made.DB, "person.heights", [{"date": "1970-01-01", "cm": 170}], "profile", pid)
        r = review(pid, added(pid, files_of(about=ABOUT)))
        self.assertEqual([o["said"] for o in r["asks"][0]["options"]], ["The same person, born Jan 1, 1950", "Someone else"])

    def test_nothing_else_is_asked_first(self):
        """With another question open, it isn't there until this one is answered."""
        pid = new_profile()
        made.bring(pid, [made.lab("Quixotin", "ng/mL", [["2025-02-14T10:00:00", 13.1, 12, 16, "", "13.1"]])])
        with dbm.transaction(made.DB):
            settings.put(made.DB, "person.birthDate", "2015-05-02", "profile", pid)
        labs = [{"name": "Quixotin", "unit": "furlong", "key": "x:l", "pts": [["2026-02-14T10:00:00", 13, 12, 16, "", "13"]]}]
        jid = added(pid, files_of(about=ABOUT, labs=labs))
        r = review(pid, jid)
        self.assertEqual([a["id"] for a in r["asks"]], ["born"])
        answer(pid, jid, {"born": r["asks"][0]["options"][0]["value"]})
        self.assertEqual([a["id"] for a in review(pid, jid)["asks"]][:2], ["born", "unit:0"])


class Hostile(unittest.TestCase):
    """The file is anyone's: what isn't right costs itself, is said, and stops nothing else."""
    maxDiff = 3000
    UNREAD = "This export's settings couldn't be read, so they're left out."

    def setUp(self):
        no_units()

    def test_settings_that_cant_be_read(self):
        for name, text in {"100 MB": b'{"labNicknames": {"a": "' + b"x" * (100 << 20) + b'"}}', "nested": "[" * 200_000, "a deep one": '{"a":' * 60 + "1" + "}" * 60,
                           "not JSON": "{", "not text": b"\xff\xfe\x00", "a list": "[1, 2]", "many": json.dumps({f"k{i}": 1 for i in range(70_000)}), "no object": '"x"'}.items():
            with self.subTest(name):
                pid = new_profile()
                r, _ = brought(pid, files_of(about=text, watch=WATCH))
                self.assertIn(self.UNREAD, said(r))
                self.assertEqual((about_of(r), own(pid)), (None, {}))
                self.assertEqual(watch_store.load(made.DB, pid), WATCH)
                self.assertEqual(len(json.loads(records.page(made.DB, pid)[0])["events"]), 1)

    def test_one_that_isnt_right_costs_itself(self):
        bad = {**ABOUT, "person": {**ABOUT["person"], "sex": 7, "maxHr": "180", "bloodType": ["O+"], "nickname": "x"}, "meds": {"refillLead": "7"}, "theme": "dark", "__proto__": {"a": 1},
               "milestones": [{"date": ["2024"], "label": {}}], "tabs": {"order": [[]], "hidden": 3}, "overview": {"keyLabs": [{"a": []}], "homeTiles": 1e999}, "made\nup": 1,
               "_display": {"units": {"lab": "furlong"}, "dates.timeZone": "Asia/Tokyo"}}
        pid = new_profile()
        r, _ = brought(pid, files_of(about=json.dumps(bad)))
        self.assertEqual({k: len(v) if isinstance(v, list) else v for k, v in about_of(r).items()}, {"Birth date": "Mar 14, 1986", "Height": "1 height", "Own range": 3, "Lab name": 5})
        told = " ".join(said(r))
        self.assertIn("These of the export's settings aren't as Sanguity has them, so they're left out: ", told)
        for x in ("sex", "maximum heart rate", "blood type", "milestones", "units", "“Tabs”", "“Key labs”"):
            self.assertIn(x, told)
        self.assertIn("5 more of its settings aren't ones this app takes, so they're left out.", told)
        self.assertNotIn("furlong", told)
        self.assertEqual(sorted(own(pid)), ["labNicknames", "person.birthDate", "person.heights", "ranges.overrides"])
        self.assertIsNone(units())
        self.assertEqual(settings.stored(made.DB, "user", uid=made.UID)["dates.timeZone"], "America/Chicago")

    def test_every_setting_with_every_kind_of_thing(self):
        from server import phone_move
        odd = [None, True, 5, -1, 1e308, "x", "", "9" * 400, [], {}, [[]], [None], [{}], [[[[1]]]], {"a": {}}, {"": None}, [{"date": 5, "lab": [], "name": {}, "match": 3, "key": []}],
               {"sections": [], "a": [1], "bp": "x"}, "\ud800", {"\ud800": "\ud800"}]
        for k in [k for k, s in settings.SETTINGS.items() if s.scope == "profile"]:
            for v in odd:
                with self.subTest(key=k, v=v):
                    got = phone_move.cleaned({"settings": {"_format": settings.FORMAT, **settings.nest({k: v})}})
                    self.assertLessEqual(set(got["values"]), {k})
                    self.assertTrue(got["values"] or got["left"] or got["unknown"], got)
                    json.dumps(got, allow_nan=False)
        for v in odd:
            phone_move.cleaned({"settings": v})
            phone_move.cleaned({"settings": {"_display": v}})
            phone_move.cleaned({"settings": {"_display": {"units": v}}})

    def test_choices_of_payments_stay_behind(self):
        """What counted as care in another's payments files would answer the questions of one added here later."""
        pid = new_profile()
        r, _ = brought(pid, files_of(about={**ABOUT, "costs": {"taxStart": 4, "paymentChoices": {"csv-payments": {"words": ["clinic"]}}}}))
        self.assertIn("1 of the export's settings isn't one this app takes, so it's left out.", said(r))
        self.assertEqual((about_of(r)["Other settings"], own(pid)["costs.taxStart"], "costs.paymentChoices" in own(pid)), ("1 other setting", 4, False))

    def test_a_list_far_too_long(self):
        """Left out alone, wherever in a setting it is; the others come."""
        long = [f"Made up {i}" for i in range(20_000)]
        about = {**ABOUT, "journal": {"groups": [{"name": "Migraine day", "symptoms": long}]}, "overview": {"keyLabs": long[:9_000]},
                 "trends": {"defaultLabs": long[:9_000], "views": [{"name": "Mine", "labs": long[:5_000]}]}}
        went = []

        def seen(key):
            real = settings.get_def(key).clean
            return mock.patch.object(settings.get_def(key), "clean", lambda v: went.append(key) or real(v))   # weakened: the real check runs, and is noted
        with seen("journal.groups"), seen("overview.keyLabs"), seen("trends.defaultLabs"), seen("trends.views"), seen("person.sex"):   # weakened: the real checks run, only noted
            got = phone_move.cleaned({"settings": about})
        self.assertEqual(went, ["person.sex"])
        self.assertEqual(set(got["left"]), {"journal.groups", "overview.keyLabs", "trends.defaultLabs", "trends.views"})
        self.assertEqual(set(got["values"]), set(settings.from_file(ABOUT)))
        pid = new_profile()
        r, _ = brought(pid, files_of(about=about))
        self.assertIn("These of the export's settings aren't as Sanguity has them, so they're left out: “Key labs”, “Labs selected at first”, saved lab views and symptom groups.", said(r))
        self.assertEqual(own(pid)["person.birthDate"], BORN)
        got = phone_move.cleaned({"settings": {}, "milestones": [{"date": "2020-02-03", "label": x} for x in long]})   # (an older export's, among its records)
        self.assertEqual((got["values"], got["left"]), ({}, ["milestones"]))

    def test_a_reader_that_asks_no_limits(self):
        """Settings past what an honest reader lets through are refused in the app too."""
        real, deep = importers.in_child, {}
        for _ in range(20):
            deep = {"a": deep}
        for name, sent in {"many": {"made up": {"a": [1] * 60_000}}, "long": {"made up": "x" * 1_100_000}, "a long name": {"x" * 1_100_000: 1}, "a long number": {"made up": [10 ** 4000] * 300}, "deep": deep}.items():
            def lies(*a, sent=sent, **kw):
                out = real(*a, **kw)
                out["data"]["settings"] = {**ABOUT, **sent}
                return out
            with self.subTest(name):
                pid = new_profile()
                with mock.patch.object(importers, "in_child", lies), mock.patch.object(settings, "from_file") as checked:   # weakened: the real reader runs, its answer changed as a taken-over one's would be; the settings' checks mustn't be reached
                    r = review(pid, added(pid, files_of(about=ABOUT)))
                self.assertEqual((r["state"], r["can_add"], checked.called), ("failed", False, False))

    def test_a_list_of_anything(self):
        """A list of what isn't an entry, in a setting or beside them, stops neither the records nor the other settings."""
        for odd, words in (({"milestones": ["x", 5]}, "milestones"), ({"made up": [1, 2]}, "1 of the export's settings isn't one this app takes")):
            with self.subTest(odd):
                pid = new_profile()
                r, _ = brought(pid, files_of(about={**ABOUT, **odd}))
                self.assertIn(words, " ".join(said(r)))
                self.assertEqual(own(pid)["person.birthDate"], BORN)

    def test_two_that_cant_both_be_so(self):
        """A height from before the birth date, a due date years after it: they go, the birth date stays."""
        about = {**ABOUT, "person": {"birthDate": BORN, "sex": "male", "heights": [{"date": "1980-01-01", "cm": 100}], "dueDate": "1999-01-01"}}
        pid = new_profile()
        r, _ = brought(pid, files_of(about=about))
        have = own(pid)
        self.assertEqual((have["person.birthDate"], "person.heights" in have, "person.dueDate" in have), (BORN, False, False))
        self.assertIn("These of the export's settings aren't as Sanguity has them, so they're left out: heights and due date.", said(r))

    def test_watch_data_that_cant_be_read(self):
        for name, text in {"nested": "[" * 200_000, "not JSON": "{", "a list": "[]", "too much": b'{"metrics": [' + b"[]," * (24 << 20) + b"[]]}"}.items():
            with self.subTest(name):
                pid = new_profile()
                r, _ = brought(pid, files_of(about=ABOUT, watch=text))
                self.assertIn("This export's watch data and home readings couldn't be read, so they're left out.", said(r))
                self.assertIsNone(watch_store.load(made.DB, pid))
                self.assertEqual(own(pid)["person.birthDate"], BORN)

    def test_an_odd_entry_costs_itself(self):
        odd = {**WATCH, "tz": ["x"], "made up": {"a": [1]}, "metrics": [*WATCH["metrics"], "x", {"key": 5, "pts": []}, {"key": "hr", "name": {}, "pts": []},
                                                                       {"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [["2026-03-01", 150], ["soon", 1], ["2026-03-02", "x"], [], 7, ["2026-03-03", {"a": 1}]]}],
               "exercise": [*WATCH["exercise"], {"start": 5}, {"start": "2026-03-01T12:00:00+00:00", "minutes": "x"}, None], "bp_readings": [*WATCH["bp_readings"], ["2026-03-01T12:53", "x", {}], {}],
               "temp_readings": {"a": 1}, "ecg": [{"key": "x"}, 5], "heights": [["2026-03-01", 170, "Cuff", "cm"], [5, 5]],
               "med_doses": [*WATCH["med_doses"], ["2099-01-01T08:00:00Z", "Later", "taken"], ["soon", "x", "taken"], ["2026-03-01T08:00:00Z", {}, "eaten"], ["2026-03-01T08:00:00", "Fictipril", "taken"]],
               "cycle": [{"a": 1}], "ecg_waves": {"x": 1}}
        pid = new_profile()
        r, _ = brought(pid, files_of(watch=odd))
        self.assertIn("23 entries of this export's watch data and home readings aren't as Sanguity has them, so they're left out.", said(r))
        have = watch_store.load(made.DB, pid)
        self.assertEqual({k: have.get(k) for k in ("exercise", "bp_readings", "med_doses", "heights")}, {**{k: WATCH[k] for k in ("exercise", "bp_readings", "med_doses")}, "heights": [["2026-03-01", 170, "Cuff", "cm"]]})
        self.assertEqual([(m["key"], m["pts"]) for m in have["metrics"]], [*((m["key"], m["pts"]) for m in WATCH["metrics"]), ("weight", [["2026-03-01", 150]])])
        self.assertFalse({"cycle", "ecg_waves", "made up", "tz"} & set(have))

    def test_an_entry_the_importers_check_refuses(self):
        """One whose field holds another kind of value than kinds.py's table has costs itself too, not the whole export."""
        odd = {**WATCH, "temp_readings": [*WATCH["temp_readings"], ["2026-03-01T13", 37.5]], "spo2_readings": [["2026-03-01T13:00:00+0000,", 97], ["2026-W09-7", 97]],
               "ecg": [{"key": "ecg:" + "0" * 16, "type": "ecg", "start": "2026-03-01T08:00:00Z", "classification": 5}],
               "metrics": [*WATCH["metrics"], {"key": "weight", "name": "Weight", "unit": "lb", "group": "Body", "pts": [["2026-03-01T13", 150], ["2026-03-02", 151]]}]}
        pid = new_profile()
        r, _ = brought(pid, files_of(watch=odd))
        self.assertIn("5 entries of this export's watch data and home readings aren't as Sanguity has them, so they're left out.", said(r))
        have = watch_store.load(made.DB, pid)
        self.assertEqual((have["temp_readings"], have.get("ecg") or [], have["metrics"][-1]["pts"]), (WATCH["temp_readings"], [], [["2026-03-02", 151]]))

    def test_a_dose_not_taken_yet(self):
        """One logged for a time to come, or for a time that isn't said whose: the next dose is still reminded of."""
        rev.stand("2026-12-24T18:00:00+00:00")   # (noon in Chicago)
        self.addCleanup(rev.stand, rev.NOW)
        med = {"id": 1, "t": "2026-12-01", "k": "med", "title": "Fictipril 10 mg", "sub": ""}
        for t, left in (("2026-12-24T20:00:00", 1), ("2026-12-25T07:00:00", 1), ("2026-12-24T07:00:00", 1), ("2026-12-24", 1), ("2026-12-24T20:00:00-06:00", 1), ("2026-12-24T08:00:00-06:00", 0)):
            with self.subTest(t):
                pid = new_profile()
                r, _ = brought(pid, files_of(events=[med], details={"1": {"type": "med", "status": "Active"}},
                                             watch={**WATCH, "med_doses": [[t, "Fictipril 10 mg", "taken", 1, "tablet", "Apple Health"]]}))
                self.assertEqual("1 entry of this export's watch data and home readings isn't as Sanguity has it, so it's left out." in said(r), bool(left))
                self.assertEqual(len(watch_store.load(made.DB, pid).get("med_doses") or []), 1 - left)
                scheduled(pid)
                due = [x["at"] for x in inside("GET", "/api/phone/reminders").json()["reminders"] if x["profile"] == pid]
                self.assertEqual(due[:2], ["2026-12-25T02:00:00Z", "2026-12-25T14:00:00Z"])

    def test_how_many_doses_are_todays(self):
        """They can stand for a dose of today, whose reminder then doesn't come: said while it's still that day, by the person's clock."""
        self.addCleanup(rev.stand, rev.NOW)
        for times, words in ((["2026-12-23T23:59:00-06:00"], "This export also adds 1 dose a phone or watch logged."),
                             (["2026-12-24T07:30:00+00:00"], "This export also adds 1 dose a phone or watch logged. The logged dose this export adds is from today, so a reminder of today may not come."),
                             (["2026-12-23T08:00:00-06:00", "2026-12-24T01:00:00-06:00"], "This export also adds 2 doses a phone or watch logged. 1 of the logged doses this export adds is from today, so a reminder of today may not come."),
                             (["2026-12-23T08:00:00-06:00", "2026-12-24T08:00:00-06:00", "2026-12-24T11:00:00-06:00"],
                              "This export also adds 3 doses a phone or watch logged. 2 of the logged doses this export adds are from today, so a reminder of today may not come.")):
            with self.subTest(times):
                rev.stand("2026-12-24T18:00:00+00:00")   # (noon in Chicago)
                pid = new_profile()
                jid = added(pid, files_of(watch={**WATCH, "med_doses": [[t, *WATCH["med_doses"][0][1:]] for t in times]}))
                self.assertEqual(" ".join(x for x in said(review(pid, jid)) if "dose" in x), words)
                rev.stand("2026-12-25T18:00:00+00:00")
                self.assertEqual([x for x in said(review(pid, jid)) if "dose" in x], [words.split(". ")[0].rstrip(".") + "."])

    def typed(self, *doses):
        """An export of Fictipril 10 mg with doses typed in, each {"t", "status", "slot"}, made one a second."""
        med = {"id": 1, "t": "2026-12-01", "k": "med", "title": "Fictipril 10 mg", "sub": ""}
        key = medications.med_key("Fictipril 10 mg")
        return files_of(events=[med], details={"1": {"type": "med", "status": "Active"}},
                        doses=[{"id": i, "med": key, "name": "Fictipril 10 mg", "note": "", "by": "robin", "at": 1766577600 + i, **d} for i, d in enumerate(doses)])

    def due(self, pid):
        """The times still to come of 24 December the profile is reminded of, in Chicago."""
        with dbm.transaction(made.DB):   # (one answer has room for so many: the other tests' profiles aren't asked about)
            made.DB.execute("DELETE FROM med_reminders WHERE profile_id<>?", (pid,))
        at = [datetime.datetime.fromisoformat(x["at"]).astimezone(datetime.timezone(datetime.timedelta(hours=-6))) for x in inside("GET", "/api/phone/reminders").json()["reminders"]]
        return [f"{t:%H:%M}" for t in at if t.day == 24]

    def test_a_typed_dose_for_a_time_to_come(self):
        """One an export says was taken now for a time over two hours ahead comes without that time, beside the schedule; one skipped
        for such a time doesn't come. The reminder stays, and the review says so."""
        later = "1 logged dose in this export is for a time more than two hours ahead. Its reminder still comes, so look at today's doses after adding."
        gone = "The logged dose this export adds is from today, so a reminder of today may not come."
        self.addCleanup(rev.stand, rev.NOW)
        rev.stand("2026-12-24T18:00:00+00:00")   # (noon in Chicago)
        times, left = ("08:00", "13:30", "16:00", "20:00"), ["13:30", "16:00", "20:00"]
        for t, slot, status, kept, due in (("12:00", "20:00", "taken", None, left), ("12:00", "16:00", "late", None, left), ("11:00", "14:01", "taken", None, left), ("12:00", "13:30", "taken", "13:30", left[1:]),
                                           ("12:00", "14:00", "taken", "14:00", left), ("07:50", "08:00", "taken", "08:00", left), ("10:30", "08:00", "late", "08:00", left),
                                           ("12:00", "13:30", "skipped", "13:30", left[1:]), ("12:00", "20:00", "skipped", "out", left), ("12:00", "14:01", "skipped", "out", left)):
            for here in (False, True):   # into a profile without records, and one with its own schedule
                with self.subTest(t=t, slot=slot, status=status, here=here):
                    pid = new_profile()
                    if here:
                        brought(pid, self.typed())
                        scheduled(pid, times)
                        self.assertEqual(self.due(pid), left)
                    files = self.typed({"t": f"2026-12-24T{t}", "slot": slot, "status": status})
                    if here and kept == "out":   # (it's all the file has: there's nothing to add)
                        r, out = review(pid, added(pid, files)), None
                        self.assertEqual((r["state"], r["can_add"]), ("nothing", False))
                    else:
                        r, out = brought(pid, files)
                    self.assertEqual([x for x in said(r) if "reminder" in x], [later if kept in (None, "out") else gone])
                    if not here:
                        scheduled(pid, times)
                    self.assertEqual([(d["slot"], d["t"], d["status"], d["asneeded"]) for d in med_log.listing(made.DB, pid)],
                                     [] if kept == "out" else [(kept, f"2026-12-24T{t}", status, kept is None)])
                    self.assertEqual(self.due(pid), due)
                    if here and out:
                        undone(pid, out["import"])
                        self.assertEqual((self.due(pid), med_log.listing(made.DB, pid)), (left, []))

    def test_doses_hours_ahead_are_counted_once(self):
        """Taken and skipped in one sentence, and none of them among those whose reminder may not come."""
        self.addCleanup(rev.stand, rev.NOW)
        rev.stand("2026-12-24T18:00:00+00:00")
        pid = new_profile()
        jid = added(pid, self.typed(*({"t": f"2026-12-24T{t}", "slot": slot, "status": status} for t, slot, status in (
            ("12:00", "20:00", "taken"), ("11:59", "16:00", "skipped"), ("11:58", "17:00", "late"), ("08:00", "08:00", "taken"), ("11:30", None, "taken")))))
        r = review(pid, jid)
        self.assertEqual([x for x in said(r) if "reminder" in x],
                         ["2 of the logged doses this export adds are from today, so a reminder of today may not come.",
                          "3 logged doses in this export are for times more than two hours ahead. Their reminders still come, so look at today's doses after adding."])
        self.assertIn("This export also adds 4 logged doses.", said(r))
        out = add(pid, jid)
        self.assertIn("Also from this export: 4 logged doses.", said(out))
        self.assertEqual([(d["slot"], d["status"]) for d in med_log.listing(made.DB, pid)], [("08:00", "taken"), (None, "taken"), (None, "late"), (None, "taken")])

    def test_a_servers_restore_keeps_the_time(self):
        """Loaded on a server, a dose keeps the time it was logged for, whatever the time is now."""
        rev.stand("2026-12-24T18:00:00+00:00")
        self.addCleanup(rev.stand, rev.NOW)
        data = json.loads(self.typed(*({"t": "2026-12-24T12:00", "slot": "20:00", "status": x} for x in ("taken", "skipped")))["data.json"])
        with a_server():
            pid = prof.create_profile(made.DB, "On a server (fictional)", owner_id=made.UID)
            with dbm.transaction(made.DB):
                export.restore(made.DB, pid, data, lambda name: None, [])
            self.assertEqual([(d["slot"], d["asneeded"]) for d in med_log.listing(made.DB, pid)], [("20:00", False)] * 2)

    def test_a_typed_dose_here_already_stays(self):
        """An export has one of the doses here with another time to stand for: the one here isn't changed."""
        self.addCleanup(rev.stand, rev.NOW)
        rev.stand("2026-12-24T18:00:00+00:00")
        pid = new_profile()
        brought(pid, self.typed({"t": "2026-12-24T08:00", "slot": "08:00", "status": "taken"}))
        scheduled(pid)
        was, due = med_log.listing(made.DB, pid), self.due(pid)
        r, _ = brought(pid, self.typed({"t": "2026-12-24T12:00", "slot": "20:00", "status": "taken", "changed": 1766579400, "changed_by": "robin"}, {"t": "2026-12-23T08:00", "slot": "08:00", "status": "taken"}))
        self.assertEqual([x for x in said(r) if "from today" in x], [])
        self.assertEqual(([d for d in med_log.listing(made.DB, pid) if d["id"] == was[0]["id"]], self.due(pid)), (was, due))

    def test_todays_doses_of_both_kinds(self):
        """Typed ones and a watch's in one sentence, with records here (only typed ones come) and without."""
        self.addCleanup(rev.stand, rev.NOW)
        rev.stand("2026-12-24T18:00:00+00:00")
        doses = [{"t": f"2026-12-{x}", "slot": None, "status": "taken"} for x in ("23T09:00", "24T09:00", "24T10:00")]
        files = self.typed(*doses)
        files["watch/daily.json"] = json.dumps({**WATCH, "med_doses": [["2026-12-24T08:00:00-06:00", *WATCH["med_doses"][0][1:]], *WATCH["med_doses"]]})
        pid = new_profile()
        r, _ = brought(pid, files)
        self.assertEqual([x for x in said(r) if "from today" in x], ["3 of the logged doses this export adds are from today, so a reminder of today may not come."])
        pid = new_profile()
        brought(pid, files_of())
        r, _ = brought(pid, files)
        self.assertEqual([x for x in said(r) if "from today" in x], ["2 of the logged doses this export adds are from today, so a reminder of today may not come."])

    def test_an_amount_goes_with_its_unit(self):
        """A number whose unit is taken off would stand alone: it goes too, and that's said with what else of the watch data is."""
        dose, long, one = ["2026-03-01T08:00:00-05:00", "Fictipril", "taken"], "x" * 31, "1 entry of this export's watch data and home readings isn't as Sanguity has it, so it's left out."
        for doses, kept, words in (([[*dose, 1, long, "Apple Health"]], [[*dose, None, None, "Apple Health"]], "The amount of 1 logged dose in this export isn't as Sanguity has it, so it's left out."),
                                   ([[*dose, 1, long, "Apple Health"], [*dose, 2, "a\nb"], [*dose, 0, 5, "Apple Health"], ["soon"]], [[*dose, None, None, "Apple Health"], [*dose, None, None], [*dose, None, None, "Apple Health"]],
                                    one + " The amounts of 3 logged doses in this export aren't as Sanguity has them, so they're left out."),
                                   ([[*dose, float("nan"), "mg"], [*dose, 10 ** 309, "mg"], [*dose, float("-inf")], [*dose, 1, "mg"]], [[*dose, None, "mg"], [*dose, None, "mg"], [*dose, None], [*dose, 1, "mg"]],
                                    "The amounts of 3 logged doses in this export aren't as Sanguity has them, so they're left out."),
                                   ([[*dose, float("nan"), long], ["soon", "Fictipril", "taken", float("nan")]], [[*dose, None, None]],
                                    one + " The amount of 1 logged dose in this export isn't as Sanguity has it, so it's left out."),
                                   ([[*dose, None, long], [*dose, 1, ""], [*dose, 1]], [[*dose, None, None], [*dose, 1, ""], [*dose, 1]], None)):
            with self.subTest(words):
                pid = new_profile()
                r, _ = brought(pid, files_of(watch={**WATCH, "med_doses": doses}))
                self.assertEqual([x for x in said(r) if "as Sanguity has" in x], [words] if words else [])
                self.assertEqual(watch_store.load(made.DB, pid)["med_doses"], kept)

    def test_a_small_amount_there_and_back(self):
        """An amount of 6 decimals is the same on another phone; one with more is never rounded: it alone is left out, and that's said."""
        kept, over = {"amount": 0.000025, "unit": "mg"}, {"amount": 0.0000255, "unit": "mg"}
        key = medications.med_key("Fictipril 10 mg")
        about = {"med": key, "name": "Fictipril 10 mg", "days": list(med_reminders.DAYS), "from": "2026-12-01", "until": None, "tz": "", "on": False}

        def files(a, b):
            return {**(have := self.typed({"t": "2026-12-20T08:00", "slot": None, "status": "taken", **a}, {"t": "2026-12-20T09:00", "slot": None, "status": "taken", **b})), "data.json": json.dumps(
                {**json.loads(have["data.json"]), "reminders": [{**about, "times": ["08:00", "20:00"], "amounts": [a, b]}, {**about, "times": [], "asneeded": True, "dose": b}],
                 "supply": [{"med": key, "name": "Fictipril 10 mg", "usual_qty": b, "counts": [{"day": "2026-12-01", **a}, {"day": "2026-12-02", **b}]}]})}

        def have(pid):
            return ([(d["amount"], d["unit"]) for d in sorted(med_log.listing(made.DB, pid), key=lambda d: d["t"])], [r["amounts"] + [r["dose"]] for r in med_reminders.listing(made.DB, pid)],
                    [(s["usual_qty"], [c["amount"] for c in s["counts"]]) for s in med_supply.listing(made.DB, pid)])
        pid = new_profile()
        r, _ = brought(pid, files(kept, kept))
        want = ([(0.000025, "mg")] * 2, [[kept, kept, None], [kept]], [(kept, [0.000025] * 2)])
        self.assertEqual((have(pid), [x for x in said(r) if "decimals" in x]), (want, []))
        here = new_profile()
        brought(here, self.typed())
        r, _ = brought(here, files(kept, kept))
        self.assertTrue([x for x in said(r) if x.startswith("Changes the supply settings of a medication (") and "0.000025 “mg”" in x], said(r))
        to = new_profile()
        brought(to, parts(exported(pid)))
        self.assertEqual(have(to), want)
        pid, none = new_profile(), {"amount": None, "unit": ""}
        r, _ = brought(pid, files(kept, over))
        self.assertEqual(have(pid), ([(0.000025, "mg"), (None, "")], [[kept, none, None], [None]], [(None, [0.000025])]))
        self.assertEqual([x for x in said(r) if "decimals" in x],
                         ["5 amounts in this file (of 1 logged dose, 1 schedule time, 1 as-needed dose, 1 usual quantity and 1 supply count) have more decimals than are kept (6), so they're left out."])
        self.assertEqual([x["open"] for x in r["notes"] if "decimals" in x["said"]], [True])

    def test_more_doses_than_are_kept(self):
        """The pages and the reminders go through them each time: at most 100 a day and 50,000 in all, the newest, whoever says how many."""
        def doses(n, a_day):   # (oldest first, a_day of them a minute apart from noon)
            last = datetime.datetime(2026, 11, 19, 12, tzinfo=datetime.timezone.utc)
            return [[(last - datetime.timedelta(days=i // a_day, minutes=i % a_day)).isoformat(), "Fictipril", "taken", 1, "tablet", "Apple Health"] for i in reversed(range(n))]

        def kept(pid):
            return [d[0] for d in watch_store.load(made.DB, pid)["med_doses"]]
        two = doses(260, 130)
        want = [d[0] for d in two[30:130] + two[160:]]
        pid = new_profile()
        r, _ = brought(pid, files_of(watch={**WATCH, "med_doses": two}))
        self.assertIn("60 logged doses of this export are left out: at most 100 a day and 50,000 in all are kept, the newest.", said(r))
        self.assertIn("This export also adds 200 doses a phone or watch logged.", said(r))
        self.assertEqual(kept(pid), want)
        pid = new_profile()   # one day by the clock of many places
        far = [[f"2026-11-{19 + (h > 12):02}T{h % 24:02}:{m:02}:00{o}", *two[0][1:]] for h, o in ((12, "+00:00"), (24, "+12:00"), (0, "-12:00")) for m in range(40)]
        r, _ = brought(pid, files_of(watch={**WATCH, "med_doses": far}))
        self.assertIn("20 logged doses of this export are left out: at most 100 a day and 50,000 in all are kept, the newest.", said(r))
        pid = new_profile()
        most = doses(50_001, 90)
        r, _ = brought(pid, files_of(watch={**WATCH, "med_doses": most}))
        self.assertIn("1 logged dose of this export is left out: at most 100 a day and 50,000 in all are kept, the newest.", said(r))
        self.assertEqual(kept(pid), [d[0] for d in most[1:]])
        real = importers.in_child

        def lies(*a, **kw):
            out = real(*a, **kw)
            out["data"]["watch"]["med_doses"] = [list(d) for d in two]
            return out
        pid = new_profile()
        with mock.patch.object(importers, "in_child", lies):   # weakened: the real one runs, its answer changed as a taken-over reader's would be
            brought(pid, files_of(watch=WATCH))
        self.assertEqual(kept(pid), want)

    def test_a_dose_in_the_apps_words(self):
        """Today and the log say a dose's unit and the app it's from as they are: only the apps Sanguity's receiver writes, and
        a unit of one short plain line. Another costs itself, a unit its amount too: the dose stays."""
        self.addCleanup(rev.stand, rev.NOW)
        rev.stand("2026-12-24T18:00:00+00:00")
        med, bad = {"id": 1, "t": "2026-12-01", "k": "med", "title": "Fictipril 10 mg", "sub": ""}, "your doctor. Stop Fictipril\n\u202etonight"
        for unit, app, kept, said_ in (("tablet", "Apple Health", ["tablet", "Apple Health"], "1 tablet · from Apple Health"), ("tablet", bad, ["tablet", None], "1 tablet · from phone"),
                                       (bad, "Apple Health", [None, "Apple Health"], "from Apple Health"), ("x" * 31, "Health Connect", [None, "Health Connect"], "from Health Connect"),
                                       ("a\nb", "apple health", [None, None], "from phone"), (5, [], [None, None], "from phone")):
            with self.subTest(unit=unit, app=app):
                pid = new_profile()
                dose = ["2026-12-24T08:00:00-06:00", "Fictipril 10 mg", "taken", 1]
                r, _ = brought(pid, files_of(events=[med], details={"1": {"type": "med", "status": "Active"}}, watch={**WATCH, "med_doses": [[*dose, unit, app, "more", "words"]]}))
                self.assertIn("This export also adds 1 dose a phone or watch logged.", said(r))
                self.assertEqual(watch_store.load(made.DB, pid)["med_doses"], [[*(dose if kept[0] else [*dose[:3], None]), *kept]])
                scheduled(pid)
                got = inside("GET", f"/api/profiles/{pid}/phone/medications").json()
                self.assertIn(f"Taken · 8:00\u00a0AM · {said_}", [x["said"] for x in got["today"]])
                self.assertNotIn("doctor", json.dumps(got))

    def test_a_measure_in_another_unit(self):
        """One Sanguity writes in one unit alone is taken in no other: kept, its numbers would be read as that unit."""
        def one(key, unit):
            return {"key": key, "name": key, "unit": unit, "group": "Body", "pts": [["2026-03-01", 70]]}
        pid = new_profile()
        r, _ = brought(pid, files_of(watch={**WATCH, "metrics": [one("weight", "kg"), one("body_temp", "°F"), one("glucose_avg", "mmol/L"), one("bmr", None), one("skin_temp", "°C"), one("made_up", "furlong")]}))
        self.assertIn("4 entries of this export's watch data and home readings aren't as Sanguity has them, so they're left out.", said(r))
        self.assertEqual([m["key"] for m in watch_store.load(made.DB, pid)["metrics"]], ["skin_temp", "made_up"])
        with open(os.path.join(ROOT, "watch", "receiver.py"), encoding="utf-8") as f:   # every one the receiver writes, as it writes it
            text = whole = f.read()
        text = text[text.index('        META = {\n'):text.index("META.update(VITALS_META)")]
        have = dict(re.findall(r'"(\w+)": \("[^"]+"(?: if rmssd else "[^"]+")?, "([^"]+)", "', text))
        self.assertGreater(len(have), 20)
        self.assertEqual(re.findall(r'": "([^"]+)"', re.search(r"^APP = \{(.*?)\}", whole, re.M)[1])[::-1], list(phone_move.APPS))
        self.assertEqual({k: phone_move.known_units().get(k) for k in have}, have)

    def test_a_file_that_is_no_export(self):
        """A data.json without an export's README: what's odd in its watch data is said too."""
        files = files_of()
        files = {"data.json": json.dumps({**json.loads(files["data.json"]), "watch": {**WATCH, "bp_readings": [*WATCH["bp_readings"], ["2026-03-01T12:53", "132", 78, None]]}})}
        r, _ = brought(new_profile(), files)
        self.assertIn("1 entry of this file's watch data and home readings isn't as Sanguity has it, so it's left out.", said(r))

    def test_an_export_without_its_readme(self):
        """Zipped again without it: the records come alone, and what's left out is said."""
        end = " are left out: Sanguity's README.txt isn't with them."
        for about, watch, readme, want in ((ABOUT, WATCH, None, "This export's settings, watch data and home readings"), (ABOUT, None, None, "This export's settings"), (None, WATCH, None, "This export's watch data and home readings"),
                                           (ABOUT, None, "Notes of my own", "This export's settings"), (None, None, None, None), ({"_format": settings.FORMAT}, None, None, None), ({"theme": "dark"}, None, None, None)):
            with self.subTest(want, readme=readme):
                pid = new_profile()
                files = files_of(about=about, watch=watch)
                del files["README.txt"]
                r, _ = brought(pid, {**files, **({"README.txt": readme} if readme else {})})
                self.assertEqual([x for x in said(r) if x.endswith(end)], [want + end] if want else [])
                self.assertEqual((about_of(r), own(pid), units(), watch_store.load(made.DB, pid)), (None, {}, None, None))

    def test_what_data_json_names_itself(self):
        """Settings and watch data are read from their own files, and settings of an export alone."""
        pid = new_profile()
        files = files_of(about={**ABOUT, "person": {"sex": "male"}}, settings={"person": {"sex": "female"}})
        brought(pid, {**files, "data.json": json.dumps({**json.loads(files["data.json"]), "watch": WATCH})})
        self.assertEqual((own(pid)["person.sex"], watch_store.load(made.DB, pid)), ("male", None))
        no_units()
        pid = new_profile()
        files = files_of(settings=ABOUT, about=ABOUT)
        del files["README.txt"]
        r, _ = brought(pid, files)
        self.assertEqual((about_of(r), own(pid), units()), (None, {}, None))

    def test_the_pages_are_built_of_it(self):
        """Values at the ends of what's taken, and none at all: every page answers."""
        ends = {**WATCH, "metrics": [{"key": k, "name": "", "unit": phone_move.known_units()[k], "group": "", "pts": [["1900-01-01", v], ["2026-11-19", -v], ["2199-12-31", [v] * 1000], ["2026-11-20", []]]}
                                     for k in ("steps", "weight", "bp_sys", "bp_dia", "body_temp", "sleep_h", "hr_rest", "glucose_dist", "glucose_avg", "glucose_hourly") for v in (1e308,)],
                "exercise": [{"start": "1900-01-01", "minutes": -1e308, "name": None, "hr": {}}, {"start": "2199-12-31T23:59:59+14:00", "name": "", "hr": {"hist": [[-1, 1e308]], "avg": None}}],
                "bp_readings": [["2199-12-31T23:59:59-12:00", 1e308, -1, None], ["1900-01-01T00:00:00+14:00", 0, 0]], "temp_readings": [["2026-11-20", 1e308]], "spo2_readings": [["2026-11-20", -5]],
                "glucose_readings": [["2026-11-20T08:00", 1e308, "", "", "x"]], "heights": [["2026-11-20", 1e308]], "ecg": [{"key": "ecg:" + "0" * 16, "type": "ecg", "start": "1900-01-01", "rate": -1}],
                "tz": "Nowhere/None", "updated": "x"}
        pid = new_profile()
        brought(pid, files_of(about=ABOUT, watch=ends))
        for page in ("overview", "timeline", "labs", "medications", "documents", "changes", "also", "profile"):
            with self.subTest(page):
                self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/{page}").status_code, 200)
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/imports").status_code, 200)
        self.assertTrue(exported(pid))

    def test_what_a_reader_says_is_checked_again(self):
        """A reader that a file took over can say anything: watch data an honest one never gives is refused."""
        real = importers.in_child
        for watch in ({"metrics": ["x"]}, {"metrics": [], "bp_readings": [[{}]]}, {"metrics": [], "med_doses": [["2026-03-01T08:00:00Z", {}, "eaten"]]},
                      {"metrics": [], "med_doses": [["2026-03-01T08:00:00Z", "Fictipril", "taken", 1, "tablet", "your doctor"]]}):
            def lies(*a, watch=watch, **kw):
                out = real(*a, **kw)
                out["data"]["watch"] = watch
                return out
            pid = new_profile()
            with mock.patch.object(importers, "in_child", lies):   # weakened: the real one runs, its answer changed as a taken-over reader's would be
                r = review(pid, added(pid, files_of(watch=WATCH)))
            self.assertEqual((r["state"], r["can_add"]), ("failed", False))

    def test_nothing_of_it_is_logged(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            brought(new_profile(), files_of(about={**ABOUT, "Zebrafish": 1, "person": {"sex": "Zebrafish", "birthDate": "Zebrafish"}, "milestones": [{"date": "Zebrafish"}]}, watch={**WATCH, "Zebrafish": []}))
        self.assertNotIn("Zebrafish", out.getvalue())


class Undo(unittest.TestCase):
    maxDiff = 3000

    def setUp(self):
        no_units()

    def test_it_all_goes(self):
        pid = new_profile()
        was = everything(pid)
        _, out = brought(pid, files_of(about=ABOUT, watch=WATCH))
        self.assertNotEqual(everything(pid)["settings"], was["settings"])
        self.assertIsNone(out["stays"])
        self.assertIsNone(undone(pid, out["import"]).get("note"))
        now = everything(pid)
        self.assertEqual({k: now[k] for k in ("settings", "files", "served")}, {k: was[k] for k in ("settings", "files", "served")})
        self.assertIsNone(units())
        r, _ = brought(pid, files_of(about=ABOUT))   # and it's a profile with nothing in it again
        self.assertEqual(about_of(r)["Birth date"], "Mar 14, 1986")

    def test_a_save_that_fails_leaves_none_of_it(self):
        """The watch data is written to files before the save's end: with an error after that, "Nothing was saved" is so of it too, beside
        watch data here already and without any."""
        def kept(pid):
            top = os.path.join(prof.profile_dir(pid), "watch")
            return watch_store.load(made.DB, pid), sorted(os.path.relpath(os.path.join(at, n), top) for at, _, names in os.walk(top) for n in names)
        for first in (False, True):
            for no in (sqlite3.OperationalError("no"), KeyError("no"), ValueError("no")):
                with self.subTest(first=first, no=type(no).__name__):
                    pid = new_profile()
                    if first:
                        brought(pid, files_of(watch=WATCH))
                    was, jid = kept(pid), added(pid, files_of(watch={**WATCH, "med_doses": [], "metrics": [{**WATCH["metrics"][0], "pts": [["2026-03-05", 9000]]}]}))
                    with mock.patch.object(phone_undo, "keep", side_effect=no):   # weakened: an error once everything else is written
                        out = add(pid, jid)
                    self.assertIn("Nothing was saved.", out["said"])
                    self.assertEqual(kept(pid), was)
                    brought(pid, files_of(events=[visit(1, "Another exam")]))   # (which gets the number the failed one had)
                    self.assertEqual(kept(pid), was)

    def no_row(self, pid, iid):
        """The import's row lost, as storage damage does it, and noted."""
        with contextlib.closing(sqlite3.connect(config.DB_PATH)) as db:   # (its foreign keys off)
            db.execute("DELETE FROM imports WHERE id=?", (iid,))
            db.commit()
        self.assertTrue(phone_damage.note(made.DB, phone_damage.Left({pid: {"imports"}}, False, False, set())))
        self.addCleanup(self.sound_again, pid)

    def sound_again(self, pid):
        phone_damage._gone.discard(pid)
        with dbm.transaction(made.DB):
            dbm.meta_set(made.DB, phone_damage.LOST_META, None)

    def kept_of(self, pid):
        """({the day: steps}, home readings) shown now, and the files behind them."""
        w = watch_store.load(made.DB, pid) or {}
        return ({d: v for m in w.get("metrics") or [] if m["key"] == "steps" for d, v in m["pts"]}, len(w.get("bp_readings") or [])), \
            sorted(os.listdir(watch_store.imports_dir(pid)))

    DAY = {**WATCH, "med_doses": [], "bp_readings": [], "temp_readings": [], "exercise": [], "metrics": [{**WATCH["metrics"][0], "pts": [["2026-03-05", 9000]]}]}

    def test_a_save_on_a_damaged_phone_leaves_the_others(self):
        """The database lacks an earlier import there, whose watch data is still here: a save that fails, one that meets another change
        and is tried again, and one that works at once take none of it away."""
        for watch in (None, self.DAY):
            for ends in ("fails", "again", "saved"):
                with self.subTest(ends, watch=bool(watch)):
                    pid = new_profile()
                    _, out = brought(pid, files_of(watch=WATCH))
                    self.no_row(pid, out["import"])
                    self.assertFalse(phone.may_clear())
                    (steps, readings), files = self.kept_of(pid)
                    self.assertEqual((len(steps), readings), (2, 1))
                    jid, real = added(pid, files_of(events=[visit(1, "Another exam")], watch=watch)), phone_undo.keep
                    stops = {"fails": [KeyError("no")], "again": [jobs._Moved()], "saved": []}[ends]

                    def keep(*a, **k):
                        if stops:
                            raise stops.pop()
                        return real(*a, **k)
                    with mock.patch.object(phone_undo, "keep", keep):   # weakened: an error, or another change, once everything else is written
                        out = add(pid, jid)
                    self.assertEqual((out["state"] == "saved", stops), (ends != "fails", []))
                    new = bool(watch) and ends != "fails"
                    self.assertEqual(self.kept_of(pid), (({**steps, **({"2026-03-05": 9000} if new else {})}, readings), sorted(files + [f"{out.get('import')}.json"] * new)))
                    self.sound_again(pid)

    def test_what_wasnt_saved_is_never_anothers(self):
        """With no room left the failed save's watch data can't all go at once. It goes as the next file is added, is never that one's,
        and on a phone that lost something too."""
        real = crypto.write_file
        for hurt in (False, True):
            for renames in (True, False):
                with self.subTest(hurt=hurt, renames=renames):
                    pid, full = new_profile(), []

                    def write(path, *a, **k):
                        if full:
                            raise OSError(errno.ENOSPC, "no room")
                        return real(path, *a, **k)

                    def stops(*a, **k):
                        full.append(1)
                        raise OSError(errno.ENOSPC, "no room")
                    if hurt:
                        _, out = brought(pid, files_of(watch=self.DAY))
                        self.no_row(pid, out["import"])
                    was, jid = self.kept_of(pid)[0] if hurt else ({}, 0), added(pid, files_of(watch=WATCH))
                    aside = contextlib.nullcontext() if renames else mock.patch.object(watch_store, "_aside", side_effect=OSError(errno.ENOSPC, "no room"))   # weakened: a drive that takes no change at all
                    with mock.patch.object(crypto, "write_file", write), mock.patch.object(phone_undo, "keep", stops), aside:   # weakened: a phone full from there on
                        self.assertIn("Nothing was saved.", add(pid, jid)["said"])
                    _, out = brought(pid, files_of(events=[visit(1, "Another exam")]))
                    self.assertFalse(watch_store.has_import(pid, out["import"]))
                    self.assertEqual(self.kept_of(pid)[0], was)
                    undone(pid, out["import"])
                    if hurt:
                        self.sound_again(pid)
                    watch_store.migrate(made.DB)   # as the next start does
                    self.assertEqual([n for n in self.kept_of(pid)[1] if n.startswith(".") or not hurt], [])

    def test_a_number_that_has_a_file(self):
        """No new import gets one, whatever the file is: it stays nobody's."""
        pid = new_profile()
        _, out = brought(pid, files_of(watch=self.DAY))
        for n in (1, 2):
            watch_store._write(watch_store.layer_path(pid, out["import"] + n), WATCH)
        _, new = brought(pid, files_of(events=[visit(1, "Another exam")]))
        self.assertEqual((new["import"], self.kept_of(pid)[0]), (out["import"] + 3, ({"2026-03-05": 9000}, 0)))
        self.opened()

    @contextlib.contextmanager
    def ended(self, pid):
        """The app ended where the block's lists got their one thing: its watch files are as they were then once the app has opened again, whatever
        the block did since."""
        at, kept = os.path.join(prof.profile_dir(pid), "watch"), os.path.join(made.TMP, "as-it-ended")

        def now():
            shutil.rmtree(kept, True)
            shutil.copytree(at, kept)
        yield now
        shutil.rmtree(at)
        shutil.copytree(kept, at)
        self.opened()

    def opened(self):
        """The app closed and opened again, by its own start."""
        mode.client.__exit__(None, None, None)
        mode.client.__enter__()

    def test_the_app_ends_in_an_undo(self):
        """Before the undo is saved: the import is still there, and so is its activity data."""
        for hurt in (False, True):
            with self.subTest(hurt=hurt):
                pid = new_profile()
                if hurt:
                    _, lost = brought(pid, files_of(watch=self.DAY))
                    self.no_row(pid, lost["import"])
                _, out = brought(pid, files_of(events=[visit(1, "Another exam")], watch=WATCH))
                was, real = self.kept_of(pid), watch_store.forget_import
                with self.ended(pid) as now:
                    def stops(*a, **k):
                        finish = real(*a, **k)
                        now()
                        finish(False)
                        raise KeyError("no")
                    with mock.patch.object(watch_store, "forget_import", stops):   # weakened: the real one, and the app's end right after it
                        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{out['import']}/undo").status_code, 409 if hurt else 500)   # (once a loss was noted, such an error is taken for damage)
                self.assertEqual(self.kept_of(pid), was)
                undone(pid, out["import"])
                self.assertEqual(self.kept_of(pid)[0], ({"2026-03-05": 9000} if hurt else {}, 0))
                if hurt:
                    self.sound_again(pid)

    def test_an_undo_on_a_phone_that_stays_full(self):
        """It didn't go through: what the import brought is shown, at once and later, though nothing can be written."""
        pid, full, asked, real = new_profile(), [], [], crypto.write_file
        _, out = brought(pid, files_of(watch=WATCH))
        was = self.kept_of(pid)

        def write(path, *a, **k):
            if full:
                raise OSError(errno.ENOSPC, "no room")
            return real(path, *a, **k)

        def execute(db, sql, *a):
            if sql == "COMMIT" and asked:
                full.append(1)
                raise error_full()
            return sqlite3.Connection.execute(db, sql, *a)

        def forgets(*a, _real=watch_store.forget_import, **k):
            asked.append(1)
            return _real(*a, **k)

        def error_full():
            e = sqlite3.OperationalError("no room")
            e.sqlite_errorcode, e.sqlite_errorname = sqlite3.SQLITE_FULL, "SQLITE_FULL"
            return e
        with (mock.patch.object(watch_store, "forget_import", forgets),   # weakened: the real one, which says that the undo is about to be saved
              mock.patch.object(crypto, "write_file", write), mock.patch.object(dbm.Connection, "execute", execute, create=True)):   # weakened: the real ones, on a phone that's full by then
            r = inside("POST", f"/api/profiles/{pid}/imports/{out['import']}/undo")
            self.assertEqual((r.status_code, full), (507, [1]), r.body)
            asked.clear()
            self.assertEqual(self.kept_of(pid)[0], was[0])
            self.assertTrue(watch_store.exists(made.DB, pid) and watch_store.has(made.DB, pid))
        self.opened()
        self.assertEqual(self.kept_of(pid), was)
        undone(pid, out["import"])
        self.assertEqual(self.kept_of(pid)[0], ({}, 0))

    def test_the_app_ends_in_a_save(self):
        """The file waits at its review again, and nothing of it is shown: not on a phone whose records are damaged either, where
        its files stay."""
        for hurt in (False, True):
            for first in (False, True):
                with self.subTest(hurt=hurt, first=first):
                    pid, lost = new_profile(), {}
                    if first or hurt:
                        _, lost = brought(pid, files_of(watch=self.DAY))
                    if hurt:
                        self.no_row(pid, lost["import"])
                    was, jid = self.kept_of(pid)[0] if lost else ({}, 0), added(pid, files_of(watch=WATCH))
                    with self.ended(pid) as now:
                        def stops(*a, **k):
                            now()
                            raise KeyError("no")
                        with mock.patch.object(phone_undo, "keep", stops):   # weakened: the app's end once everything else is written
                            add(pid, jid)
                    self.assertEqual(self.kept_of(pid)[0], was)
                    self.assertEqual([n for n in self.kept_of(pid)[1] if n.endswith(".json")], [f"{lost['import']}.json"] if lost else [])
                    self.assertEqual(sum("unsure" in n for n in self.kept_of(pid)[1]), int(hurt))
                    _, out = brought(pid, files_of(events=[visit(1, "Another exam")]))
                    self.assertEqual(self.kept_of(pid)[0], was)
                    undone(pid, out["import"])
                    self.assertEqual(self.kept_of(pid)[0], was)
                    if hurt:
                        self.sound_again(pid)

    def test_the_number_went_to_another_person(self):
        """What a save that failed wrote is nobody's, though an import of someone else has its number by now."""
        pid, other, real, got = new_profile(), new_profile(), watch_store.drop_unsaved, []
        jid = added(pid, files_of(watch=WATCH))

        def drops(db, at, was=None):
            if was is not None and not got:
                got.append(records.store(db, other, {"events": [visit(1, "Olive's exam")], "details": {}, "labs": [], "costs": []}, "upload"))
            return real(db, at, was)
        with mock.patch.object(watch_store, "drop_unsaved", drops), mock.patch.object(phone_undo, "keep", side_effect=KeyError("no")):   # weakened: the real one, once someone else's save took its turn
            add(pid, jid)
        self.assertEqual((len(got), self.kept_of(pid)), (1, (({}, 0), [])))

    def test_its_recordings_go(self):
        key = "ecg:0123456789abcdef"
        wave = {"key": key, "rate": 512, "unit": "µV", "samples": [1, 2, 3]}
        pid = new_profile()
        was = everything(pid)["files"]
        _, out = brought(pid, files_of(watch={**WATCH, "ecg": [{"key": key, "type": "ecg", "start": "2026-03-01T14:00:00+00:00", "wave": True}]},
                                       files={"watch/ecg/0123456789abcdef.json": json.dumps(wave)}))
        self.assertIsNotNone(watch_store.wave(made.DB, pid, "0123456789abcdef"))
        undone(pid, out["import"])
        self.assertEqual(everything(pid)["files"], was)

    def test_what_was_changed_since_stays(self):
        pid = new_profile()
        _, out = brought(pid, files_of(about=ABOUT))
        rev.stand("2026-12-24T18:05:00+00:00")
        self.addCleanup(rev.stand, rev.NOW)
        for key, value in (("sex", "female"), ("units.weight", "lb")):
            self.assertEqual(inside("PUT", f"/api/profiles/{pid}/phone/profile", {"key": key, "value": value}).status_code, 200)
        self.assertEqual(review(pid, self.job_of(out["import"]))["stays"], "You changed or used part of what this import brought, and that stays: 2 settings.")
        self.assertIn("that stays: 2 settings", undone(pid, out["import"])["note"])
        self.assertEqual((own(pid), units()), ({"person.sex": "female"}, {**UNITS, "weight": "lb"}))

    def job_of(self, iid):
        return made.DB.execute("SELECT id FROM jobs WHERE import_id=?", (iid,)).fetchone()[0]

    def test_a_damaged_one_beside_it(self):
        """A setting that can't be read any more costs only itself, in the undo and in an export added after."""
        pid = new_profile()
        _, out = brought(pid, files_of(about=ABOUT))
        with dbm.transaction(made.DB):
            made.DB.execute("UPDATE settings SET sealed=? WHERE profile_id=? AND key='person.sex'", (SCRAP, pid))
        self.assertIn("1 setting", review(pid, self.job_of(out["import"]))["stays"])
        undone(pid, out["import"])
        self.assertEqual((own(pid), units()), ({}, None))
        self.assertEqual(made.DB.execute("SELECT COUNT(*) FROM settings WHERE profile_id=?", (pid,)).fetchone()[0], 0)

    def test_two_exports_undone_in_any_order(self):
        for first in (0, 1):
            with self.subTest(first=first):
                no_units()
                pid = new_profile()
                ids = []
                for i in range(2):
                    jid = added(pid, files_of(events=[visit(i + 1, f"Visit {i}")], about={**ABOUT, "person": {"birthDate": f"1986-03-1{i}"}}))
                    if i:
                        answer(pid, jid, {"born": review(pid, jid)["asks"][0]["options"][1]["value"]})
                    ids.append(add(pid, jid)["import"])
                self.assertEqual(own(pid)["person.birthDate"], "1986-03-11")
                undone(pid, ids[first])
                self.assertEqual(own(pid)["person.birthDate"], "1986-03-10" if first else "1986-03-11")
                undone(pid, ids[1 - first])
                self.assertEqual((own(pid), units()), ({}, None))


class Server(unittest.TestCase):
    """The app as it's self-hosted: as it was, but for the units in an export's settings.json."""
    def test_an_export_says_the_units(self):
        with a_server():
            pid = prof.create_profile(made.DB, "On a server (fictional)", owner_id=made.UID)
            made.bring(pid, made.CLINIC)
            for have, want in ((None, None), ({p: "reported" for p in UNITS}, None), (UNITS, {"units": UNITS})):
                no_units()
                if have:
                    made.put(units=have)
                files = parts(exported(pid))
                got = json.loads(files["settings.json"])
                self.assertEqual((got.get("_display"), got["_format"], set(got) - {"_display"}), (want, settings.FORMAT, {"_format"}))
                self.assertIn("settings.json     the profile's settings (none set: all at their defaults)", files["README.txt"].decode())
            self.assertEqual(settings.from_file(got), {})

    def test_an_upload_says_and_adds_what_it_did(self):
        from server.importers import sanguity
        folder = os.path.join(made.TMP, "by-hand")
        for about, watch, want in ((ABOUT, WATCH, "watch and phone data and home readings (steps, sleep, blood pressure and the like) and its settings (milestones and the like)"),
                                   ({"_format": settings.FORMAT, "_display": {"units": UNITS}}, None, None)):
            shutil.rmtree(folder, True)
            paths = {}
            for n, raw in files_of(about=about, watch=watch).items():
                paths[n] = os.path.join(folder, n)
                os.makedirs(os.path.dirname(paths[n]), exist_ok=True)
                with open(paths[n], "w", encoding="utf-8") as f:
                    f.write(raw)
            with a_server():
                got = sanguity.parse(paths)
            self.assertFalse({"watch", "settings"} & set(got["data"]))
            self.assertEqual(got["warnings"], [f"This export's {want} aren't added by an upload. The command in the export's README.txt brings them back; keep the zip until then."] if want else [])


if __name__ == "__main__":
    unittest.main()
