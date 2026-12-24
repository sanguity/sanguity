#!/usr/bin/env python3
"""The review of an import in words, for the phone app (server/phone_review.py): GET and POST …/jobs/{jid}/review, POST …/add.

- Samples: each whole answer against one checked by hand (tests/fixtures/phone-review), and what's new, here already and
  possibly the same as another source's against what the web page's own code counts (www/js/import-jobs.js, run in node).
- Asks: nothing is picked for the person where the engine isn't sure, and nothing is saved while such a question is open;
  answers are kept with the job, and only for the question they were given to.
- Corrections: an export's, each named with the record it changes, found in the records and never as the export says it.
- True: a result dated after today is never the latest, and what a file says is plain text of a bounded length.
- Words: no message an import can end with speaks of a server or an upload; each is found in the engine's own source.

Fictional data only.

  python3 tests/test_phone_review.py
"""
import ast, glob, io, json, os, re, time, unittest

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

from server import clock, config, cycle_tracking, export, jobs, phone_review, reader, records, route_policy, sandbox, settings, uploads   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

ROOT, inside, database = mode.ROOT, mode.inside, mode.database
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
SAID = os.path.join(FIXTURES, "phone-review")
NOW = "2026-12-24T18:00:00+00:00"
HEAD = "Date,Test,Result,Unit,Range\n"


def setUpModule():
    mode.setUpModule()
    sandbox.reader = reader.in_thread   # as the phone app does
    clock.start(NOW)
    with database() as db:
        settings.put(db, "dates.timeZone", "America/Chicago", uid=mode.person_id())


def tearDownModule():
    clock.start(None)
    sandbox.reader = None
    mode.tearDownModule()


def new_profile():
    return inside("POST", "/api/profiles", {"name": "Rosalind Fictional"}).json()["id"]


def folder(*parts):
    """{path: bytes} of a fixture's folder."""
    top = os.path.join(FIXTURES, *parts)
    out = {}
    for p in sorted(glob.glob(top + "/**", recursive=True)):
        if os.path.isfile(p):
            with open(p, "rb") as f:
                out[os.path.relpath(p, top)] = f.read()
    return out


def settled(pid, jid):
    """Once the import's worker has left the job alone."""
    for _ in range(1200):
        with database() as db:
            if db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0] not in ("queued", "running"):
                return jid
        time.sleep(0.05)
    raise AssertionError("the import didn't end")


def added(pid, files, importer=None):
    """Files read, up to their review: the job's id."""
    with database() as db:
        up = uploads.create(db, pid, mode.person_id())
        for rel, raw in files.items():
            uploads.add_file(db, pid, up, rel, io.BytesIO(raw if isinstance(raw, bytes) else raw.encode()))
        uploads.finish(db, pid, up)
        cycle_tracking.strip_uploads(db, pid, up, on=False)
        export.strip_uploads(db, pid, up)
        jid = jobs.submit(db, pid, up, mode.person_id(), importer)
    return settled(pid, jid)


def path(pid, jid, what="review"):
    return f"/api/profiles/{pid}/jobs/{jid}/{what}"


def review(pid, jid):
    r = inside("GET", path(pid, jid))
    assert r.status_code == 200, (r.status_code, r.body)
    return r.json()


def answer(pid, jid, answers):
    return inside("POST", path(pid, jid), {"answers": answers})


def add(pid, jid):
    """Add pressed, and what's said once it's over."""
    r = inside("POST", path(pid, jid, "add"))
    assert r.status_code == 200, (r.status_code, r.body)
    return review(pid, settled(pid, jid))


def saved(pid, files):
    """Files read and added, each open question answered with its first option."""
    jid = added(pid, files)
    r = review(pid, jid)
    if opened := {a["id"]: a["options"][0]["value"] for a in r["asks"] if a["must"] and a["picked"] is None}:
        answer(pid, jid, opened)
    out = add(pid, jid)
    assert out["state"] == "saved", out
    return out


def said(r):
    return [n["said"] for n in r["notes"]]


def an_export(events, corrections=None, **more):
    return {"README.txt": "Sanguity export: a fictional one\n",
            "data.json": json.dumps({"events": events, "details": {}, "labs": [], "costs": [], "corrections": corrections or {}, **more})}


def visit(i, title, day="2026-02-14", **more):
    return {"id": i, "t": day + "T10:00:00", "k": "visit", "title": title, "key": f"fict:visit:{i}", **more}


SAMPLES = {
    "mychart": lambda: folder("importers", "epic-mychart", "willowbrook-export"),
    "health-summary": lambda: folder("importers", "ccda", "maple-grove-ccd"),
    "fhir": lambda: folder("importers", "fhir", "portal-everything"),
    "medicare": lambda: folder("importers", "fhir", "blue-button"),
    "spreadsheet": lambda: folder("importers", "csv", "us_comma"),
    "apple-health": lambda: folder("importers", "apple-health", "ecg"),
    "claims": lambda: folder("importers", "bcbs", "member-export"),
}


class Samples(unittest.TestCase):
    maxDiff = None

    def test_whole_answers(self):
        for name, files in SAMPLES.items():
            with self.subTest(name), open(os.path.join(SAID, name + ".json"), encoding="utf-8") as f:
                pid = new_profile()
                self.assertEqual(review(pid, added(pid, files())), json.load(f))

    def test_agrees_with_the_web_page(self):
        """The page's own split and its rule for nothing new, of the same job: each sample in an empty profile, then beside
        a copy of itself saved, and results another source has too."""
        jobs_ = []
        for name, files in SAMPLES.items():
            pid = new_profile()
            jobs_.append((name, pid, added(pid, files())))
            add(pid, jobs_[-1][2])
            jobs_.append((name + " again", pid, added(pid, files())))
        pid = new_profile()
        saved(pid, folder("importers", "csv", "us_comma"))
        jobs_.append(("more", pid, added(pid, {"b.csv": HEAD + "03/14/2025,Hemoglobin,12.9,g/dL,13.5 - 17.5\n05/02/2025,Hemoglobin,13,g/dL,13.5 - 17.5\n"})))
        fhir = {"resourceType": "Observation", "id": "z1", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                "code": {"coding": [{"system": "http://loinc.org", "code": "718-7"}], "text": "Hemoglobin"},
                "effectiveDateTime": "2025-03-14T12:00:00-05:00", "valueQuantity": {"value": 12.9, "unit": "g/dL"}}
        jobs_.append(("another source", pid, added(pid, {"Observation.ndjson": json.dumps(fhir)})))
        told, mine = [], []
        for _, pid, jid in jobs_[1:]:
            with database() as db:
                j = jobs.get(db, pid, jid, mode.person_id())
            if j["state"] != "preview":
                continue
            told.append(j)
            s = phone_review.split(j)
            mine.append([s["new"], s["here"], s["same"], not j["new"]])
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            page = f.read()
        self.assertEqual(page.count("  window.sanguityImport = {"), 1)
        script = os.path.join(mode.TMP, "import-jobs.js")
        with open(script, "w", encoding="utf-8") as f:
            f.write(page.replace("  window.sanguityImport = {", "  window.splitParts = splitParts;\n  window.sanguityImport = {"))
        got = page_js(f"{json.dumps(told)}.map(j => [...splitParts(j).parts.map(p => p[1]), !j.new])", [script],
                      pre="var window = globalThis, OTHER = '', kindIcon = () => null, icon = () => null, CAT_OF = {};")
        self.assertEqual(mine, got)
        self.assertGreater(len(told), 8)
        self.assertEqual([any(row[i] for row in got) for i in range(4)], [True] * 4, "a count none of these has")

    def test_what_the_headline_says_is_whats_added(self):
        """The headline's records, those possibly here and those with no screen are what the page counts as brought."""
        pid = new_profile()
        jid = added(pid, SAMPLES["medicare"]())
        r = review(pid, jid)
        with database() as db:
            s = phone_review.split(jobs.get(db, pid, jid, mode.person_id()))
        self.assertEqual(sum(g["n"] for g in r["groups"]) + s["later"], s["records"])

    def test_nothing_new(self):
        pid = new_profile()
        saved(pid, SAMPLES["spreadsheet"]())
        r = review(pid, added(pid, SAMPLES["spreadsheet"]()))
        self.assertEqual((r["state"], r["said"], r["can_add"], r["button"], r["groups"]), ("nothing", "All of this is here already.", False, None, []))
        jid = added(pid, SAMPLES["spreadsheet"]())
        self.assertEqual(inside("POST", path(pid, jid, "add")).status_code, 409)

    def test_states(self):
        pid = new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        out = add(pid, jid)
        self.assertEqual((out["state"], out["headline"], out["can_add"], out["asks"]), ("saved", "7 records added", False, []))
        self.assertIsInstance(out["import"], int)
        bad = review(pid, added(pid, {"notes.bin": b"\x00\x01"}))
        self.assertEqual((bad["state"], bad["said"], bad["headline"]), ("failed", phone_review.NOT_KNOWN, None))
        for state, stage, want in (("queued", None, "reading"), ("running", "parsing", "reading"), ("running", "saving", "saving"), ("queued", "saving", "saving")):
            with database() as db:
                db.execute("UPDATE jobs SET state=?, stage=? WHERE id=?", (state, stage, jid))
            r = review(pid, jid)
            self.assertEqual((r["state"], r["can_add"], r["button"]), (want, False, None))
        self.assertEqual(inside("POST", path(pid, jid, "add")).status_code, 409)

    def test_turned_down(self):
        pid = new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        with database() as db:
            jobs.discard(db, pid, jid, {"id": mode.person_id(), "username": "x"})
        r = review(pid, jid)
        self.assertEqual((r["state"], r["said"]), ("nothing", "This wasn't added. Nothing was saved."))


class Asks(unittest.TestCase):
    TWO = HEAD + "2025-03-14,Quixotin,12,ng/mL,\n"   # a test no list knows
    OTHER = HEAD + "2025-04-14,Quixotin,3,mmol/L,\n"

    def test_a_unit_it_isnt_sure_of(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        r = review(pid, jid)
        (a,) = r["asks"]
        self.assertEqual((a["must"], a["picked"], r["can_add"], r["state"]), (True, None, False, "review"))
        self.assertIn("mmol/L", a["said"])
        self.assertEqual(a["id"], "unit:0")
        refused = inside("POST", path(pid, jid, "add"))
        self.assertEqual((refused.status_code, refused.json()["detail"]), (409, phone_review.OPEN))
        r = answer(pid, jid, {a["id"]: "apart"}).json()
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), ("apart", True))
        self.assertEqual(review(pid, jid), r)   # kept
        r = answer(pid, jid, {a["id"]: None}).json()
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), (None, False))
        answer(pid, jid, {a["id"]: "apart"})
        self.assertEqual(add(pid, jid)["state"], "saved")
        with database() as db:
            names = {s["name"] for s in records.assemble(db, pid)["labs"]}
        self.assertEqual(names, {"Quixotin", "Quixotin (mmol/L)"})

    def test_an_answer_is_only_for_its_question(self):
        """Something else saved meanwhile changes what's asked: an answer to the question as it was doesn't answer it now."""
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        self.assertTrue(answer(pid, jid, {"unit:0": "apart"}).json()["can_add"])
        saved(pid, {"c.csv": HEAD + "2025-06-01,Plumbine,1,mmol/L,\n"})   # another test in that unit: one more it could be
        r = review(pid, jid)
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), (None, False))

    def test_an_answer_stays_when_only_the_records_change(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        answer(pid, jid, {"unit:0": "apart"})
        saved(pid, an_export([visit(1, "Office visit")]))
        self.assertEqual(review(pid, jid)["asks"][0]["picked"], "apart")

    def test_answers_that_cant_be(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        before = review(pid, jid)
        for body in (None, [], {}, {"answers": None}, {"answers": []}, {"answers": {"unit:0": "SECRETWORD"}}, {"answers": {"unit:0": ["apart"]}},
                     {"answers": {"SECRETWORD": "apart"}}, {"answers": {"unit:0": 1}}, {"answers": {"unit:0": {"a": 1}}},
                     {"answers": {f"unit:{i}": "apart" for i in range(5000)}}):
            r = inside("POST", path(pid, jid), body)
            self.assertEqual(r.status_code, 400, body)
            self.assertNotIn(b"SECRETWORD", r.body)
        self.assertEqual(review(pid, jid), before)

    def test_a_name_the_engine_is_sure_of_is_shown(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        (a,) = review(pid, jid)["asks"]
        self.assertEqual((a["id"], a["must"], a["picked"]), ("name:0", False, "0"))
        self.assertEqual([o["said"] for o in a["options"]], ["Quixotin Level", "Keep it as a test of its own"])
        add(pid, jid)
        with database() as db:
            self.assertEqual({s["name"] for s in records.assemble(db, pid)["labs"]}, {"Quixotin Level"})

    def test_a_name_kept_on_its_own(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        answer(pid, jid, {"name:0": "own"})
        add(pid, jid)
        with database() as db:
            self.assertEqual({s["name"] for s in records.assemble(db, pid)["labs"]}, {"Quixotin", "Quixotin Level"})

    def test_a_payments_file(self):
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), "rb") as f:
            jid = added(pid, {"actual.csv": f.read()})
        r = review(pid, jid)
        self.assertEqual((r["state"], r["can_add"], r["groups"], r["button"]), ("review", False, [], "Read the payments"))
        self.assertTrue(r["asks"] and all(a["picked"] is None for a in r["asks"]))
        picked = {}
        for a in r["asks"]:
            care = [o["value"] for o in a["options"] if o["said"].startswith(("Medical", "Pharmacy", "Dental"))]
            picked[a["id"]] = care if a["many"] else "no"
        r = answer(pid, jid, picked).json()
        self.assertTrue(r["can_add"])
        self.assertEqual(r, review(pid, jid))
        r = add(pid, jid)   # read again with them: nothing is saved yet
        self.assertEqual((r["state"], r["import"], r["headline"], r["button"]), ("review", None, "4 new records", "Add 4 records"))
        self.assertEqual(r["later"], "Saved, but not shown in this version: 4 payments")
        with database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        self.assertEqual(add(pid, jid)["state"], "saved")

    def test_a_payments_file_chosen_again(self):
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), "rb") as f:
            jid = added(pid, {"actual.csv": f.read()})
        for name, n in (("Dental", "1 new record"), ("Medical", "2 new records")):
            asks = review(pid, jid)["asks"]
            r = answer(pid, jid, {a["id"]: [o["value"] for o in a["options"] if o["said"].startswith(name)] if a["many"] else "no"
                                  for a in asks if not a["id"].startswith("sign")}).json()
            self.assertEqual(r["button"], "Read the payments")
            self.assertEqual(add(pid, jid)["headline"], n)

    def test_every_payment_is_for_care(self):
        """Said once, the rest needn't be; which sign is money paid can be changed after, and that's still said."""
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), "rb") as f:
            jid = added(pid, {"actual.csv": f.read()})
        self.assertTrue(answer(pid, jid, {"flag:0": "yes"}).json()["can_add"])
        r = add(pid, jid)
        self.assertEqual((r["headline"], r["button"]), ("9 new records", "Add 9 records"))
        self.assertEqual(answer(pid, jid, {"sign:0": "positive", "flag:0": "no"}).status_code, 400)   # each reads the file again
        self.assertEqual(answer(pid, jid, {"sign:0": "positive"}).json()["button"], "Read the payments")
        r = add(pid, jid)
        self.assertEqual([(a["id"], a["picked"]) for a in r["asks"] if not a["many"]], [("flag:0", "yes"), ("sign:0", "positive")])
        self.assertEqual(r["button"], "Add 9 records")

    def test_dates_that_read_either_way(self):
        pid = new_profile()
        jid = added(pid, folder("importers", "payments-qif", "card-dates-either-way"))
        r = review(pid, jid)
        dates = r["asks"][0]
        self.assertEqual((dates["many"], dates["must"], dates["picked"], [o["said"] for o in dates["options"]]),
                         (False, True, None, ["1 April 2026, month first", "4 January 2026, day first"]))
        self.assertTrue(answer(pid, jid, {dates["id"]: "1", **{a["id"]: ["0"] for a in r["asks"][1:]}}).json()["can_add"])
        self.assertEqual(add(pid, jid)["from"][5:7], "01")

    def test_a_spreadsheet_with_unknown_columns(self):
        pid = new_profile()
        jid = added(pid, {"mapped.csv": "When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n2025-05-02,Ferritin,43,ng/mL\n"})
        r = review(pid, jid)
        self.assertEqual([a["id"] for a in r["asks"]], ["column:0:date", "column:0:test", "column:0:value", "column:0:unit"])
        self.assertTrue(all(a["must"] and a["picked"] is None for a in r["asks"]))
        self.assertEqual(r["asks"][0]["options"][0], {"value": "0", "said": "When (2025-04-01, 2025-05-02)"})
        self.assertEqual((r["headline"], r["button"], r["can_add"]), ("4 questions first", "Read the spreadsheet", False))
        r = answer(pid, jid, {"column:0:date": "0", "column:0:test": "1", "column:0:value": "1", "column:0:unit": "3"}).json()
        self.assertEqual((r["can_add"], r["said"]), (False, phone_review.TWICE))
        self.assertTrue(answer(pid, jid, {"column:0:value": "2"}).json()["can_add"])
        r = add(pid, jid)
        self.assertEqual((r["state"], r["headline"], r["groups"][0]["rows"][0]), ("review", "2 new records",
                         {"what": "Ferritin", "value": "43 ng/mL", "day": "2025-05-02", "ahead": False}))
        self.assertEqual(add(pid, jid)["state"], "saved")


class Corrections(unittest.TestCase):
    def edit(self, action, key, was="A lie about it", **value):
        other = {"other": value.pop("other")} if "other" in value else {}
        return {"action": action, "key": key, "value": {"was": {"k": "visit", "t": "2020-01-01", "title": was}, **value}, "at": 1770000000, "by": "rosalind", **other}

    def test_each_is_named_with_its_record(self):
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit"), visit(2, "Eye exam", "2026-03-02")]))
        fix = {"edits": [self.edit("rename", "fict:visit:3", title="Check-up"), self.edit("hide", "fict:visit:1"),
                         self.edit("date", "fict:visit:2", t="2026-03-09T10:00:00"), self.edit("hide", "fict:visit:99", was="Gone"),
                         self.edit("merge", "fict:visit:2", other="fict:visit:3")],
               "labmaps": [{"importer": "csv", "name": "HGB x", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True, "at": 1, "by": "r"}]}
        r = review(pid, added(pid, an_export([visit(3, "New visit", "2026-04-01")], fix)))
        self.assertEqual([n for n in r["notes"] if n["open"]], [{"open": True, "said": s} for s in (
            "Hides: Office visit, 14 Feb 2026 (already here)",
            "Changes the date to 9 Mar 2026: Eye exam, 2 Mar 2026 (already here)",
            "Joins into one: Eye exam, 2 Mar 2026 (already here) and New visit, 1 Apr 2026 (new)",
            "Renames to “Check-up”: New visit, 1 Apr 2026 (new)",
            "Hides: Gone, 1 Jan 2020 (not in these records)",
            "Files “HGB x” under Hemoglobin (for later imports)")])

    def test_an_export_of_corrections_alone(self):
        """What changes only what's here already isn't nothing: it's said, and the button doesn't speak of new records."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        jid = added(pid, an_export([visit(1, "Office visit")], {"edits": [self.edit("hide", "fict:visit:1")]}))
        r = review(pid, jid)
        self.assertEqual((r["state"], r["headline"], r["button"], r["already"]),
                         ("review", "Changes to your records", "Make these changes", "1 is here already and won't be added again"))
        self.assertIn("Hides: Office visit, 14 Feb 2026 (already here)", said(r))
        add(pid, jid)
        with database() as db:
            self.assertEqual(records.assemble(db, pid)["events"], [])

    def test_one_made_here_already_isnt_named(self):
        pid = new_profile()
        x = an_export([visit(1, "Office visit")], {"edits": [self.edit("hide", "fict:visit:1")]})
        saved(pid, x)
        r = review(pid, added(pid, x))
        self.assertNotIn("Hides", " ".join(said(r)))

    def test_many(self):
        pid = new_profile()
        saved(pid, an_export([visit(700, "Kept visit")]))
        fix = {"edits": [self.edit("hide", f"fict:visit:{i}") for i in range(1, 601)] + [self.edit("hide", "fict:visit:700")]}
        r = review(pid, added(pid, an_export([visit(i, f"Visit {i}") for i in range(1, 601)], fix)))
        got = said(r)
        self.assertEqual(got[0], "Hides: Kept visit, 14 Feb 2026 (already here)")
        self.assertEqual(got[phone_review.CORRECTIONS], f"And {601 - phone_review.CORRECTIONS} more changes, none to records already here")
        self.assertLess(len(json.dumps(r)), 20_000)

    def test_a_result_moved(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Ferritin,41,ng/mL,\n"})
        with database() as db:
            s = records.assemble(db, pid, raw=True)["labs"][0]
        from server import crossmatch
        key = crossmatch.result_key(s, 0)
        fix = {"edits": [{"action": "result_day", "key": key, "value": {"day": "2025-03-15", "days": 1, "was": {"t": s["pts"][0][0]}}, "at": 1, "by": "r"}]}
        r = review(pid, added(pid, an_export([], fix)))
        self.assertEqual(said(r)[0], "Moves to 15 Mar 2025: Ferritin 41 ng/mL, 14 Mar 2025 (already here)")


class True_(unittest.TestCase):
    def test_a_result_dated_ahead_is_never_the_latest(self):
        pid = new_profile()
        rows = [f"2025-0{i}-14,Ferritin,4{i},ng/mL,\n" for i in range(1, 6)] + [f"2028-0{i}-14,Ferritin,9{i},ng/mL,\n" for i in range(1, 6)]
        r = review(pid, added(pid, {"a.csv": HEAD + "".join(rows)}))
        (g,) = r["groups"]
        self.assertEqual([(x["day"], x["ahead"]) for x in g["rows"]], [("2025-05-14", False), ("2025-04-14", False), ("2028-05-14", True)])
        self.assertEqual((g["n"], g["more"], r["from"], r["to"]), (10, 7, "2025-01-14", "2025-05-14"))
        self.assertTrue(any(n["open"] and "dated after today" in n["said"] for n in r["notes"]))

    def test_units_as_on_labs(self):
        pid = new_profile()
        r = review(pid, added(pid, {"a.csv": HEAD + "2025-03-14,Platelet Count,212,10*3/uL,\n"}))
        self.assertEqual(r["groups"][0]["rows"][0]["value"], "212 10³/µL")

    def test_a_time_is_on_the_persons_day(self):
        pid = new_profile()
        r = review(pid, added(pid, an_export([visit(1, "Late visit", t="2026-02-15T03:30:00Z")])))
        self.assertEqual(r["groups"][0]["rows"][0]["day"], "2026-02-14")

    def test_a_long_or_crooked_name(self):
        pid = new_profile()
        names = [f"\u202eevil\u0007 {i} " + "x" * 3000 for i in range(400)]
        jid = added(pid, an_export([visit(i, n) for i, n in enumerate(names, 1)]))
        r = review(pid, jid)
        self.assertEqual((r["groups"][0]["n"], len(r["groups"][0]["rows"]), r["groups"][0]["more"]), (400, 3, 397))
        self.assertTrue(all(len(x["what"]) <= phone_review.LINE for x in r["groups"][0]["rows"]))
        self.assertNotRegex(json.dumps(r, ensure_ascii=False), "[\u202e\u0007]")
        self.assertLess(len(json.dumps(r)), 5000)

    def test_no_key_of_the_job_goes_along(self):
        pid = new_profile()
        r = review(pid, added(pid, SAMPLES["mychart"]()))
        self.assertEqual(set(r), {"state", "title", "from", "to", "headline", "already", "groups", "later", "notes", "asks", "button", "can_add", "said", "import"})
        self.assertTrue(all(set(g) == {"name", "n", "rows", "more"} and all(set(x) == {"what", "value", "day", "ahead"} for x in g["rows"]) for g in r["groups"]))


class Doors(unittest.TestCase):
    def test_someone_elses(self):
        pid, other = new_profile(), new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        for method, what in (("GET", "review"), ("POST", "review"), ("POST", "add")):
            self.assertEqual(inside(method, path(other, jid, what), {"answers": {}}).status_code, 404)
            self.assertEqual(inside(method, path(pid, 999999, what), {"answers": {}}).status_code, 404)
            self.assertEqual(inside(method, path(999999, jid, what), {"answers": {}}).status_code, 404)
            self.assertEqual(inside(method, path(pid, "9" * 30, what), {"answers": {}}).status_code, 404)
            self.assertEqual(mode.client.request(method, path(pid, jid, what), headers=mode.H).status_code, 404)   # no mark
        self.assertEqual(review(pid, jid)["state"], "review")

    def test_only_in_phone_mode(self):
        for pair in ((m, "/api/profiles/{pid}/jobs/{jid}/" + w) for m, w in (("GET", "review"), ("POST", "review"), ("POST", "add"))):
            self.assertIs(route_policy.PHONE[pair], route_policy.ALLOW)
        with open(os.path.join(ROOT, "server", "main.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        under = [ast.unparse(n) for n in tree.body if isinstance(n, ast.If) and ast.unparse(n.test) == "config.PHONE"]
        self.assertEqual([("routes_phone_review" in x) for x in under], [True])
        self.assertEqual(sum("routes_phone_review" in ast.unparse(n) for n in tree.body), 1)


# words of a server, and of the web page: none of them means anything in the app
FOREIGN = re.compile(r"\b(?:servers?|upload\w*|truenas|pars(?:e|es|ed|ing|er)|import jobs?|importers?|admins?|docker|readme|pypdf|tesseract|reload|app's log|api)\b|/tmp\b", re.I)
FROM = ["server/jobs.py", "server/uploads.py", "server/sandbox.py", "server/export.py", "server/journal_photos.py", "server/csvmap.py", "server/labmap.py",
        "server/unitreview.py", "server/unitchoices.py", *sorted(glob.glob(os.path.join(ROOT, "server", "importers", "*.py")))]
# what's in those files and no one is told by an import: logs, the reader's own code, what a programmer meets
NOT_SAID = re.compile(r"import jobs?\b.*(?:%s|cleaning)|^upload %s|^importers? %s|its records were imported|^\s*import |must run inside|must return|^\w+ -m |Sanguity export: |osd\.traineddata|^File \"")


def told_in(source):
    """Every sentence of a source file that isn't a docstring, each {…} of it as x."""
    with open(os.path.join(ROOT, source), encoding="utf-8") as f:
        tree = ast.parse(f.read())
    skip = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.ClassDef)) and isinstance(n.body[0], ast.Expr):
            skip.add(id(n.body[0].value))
        if isinstance(n, ast.JoinedStr):
            skip |= {id(c) for c in ast.walk(n) if c is not n}
    for n in ast.walk(tree):
        if id(n) in skip:
            continue
        text = "".join(v.value if isinstance(v, ast.Constant) else "x" for v in n.values) if isinstance(n, ast.JoinedStr) else \
            re.sub(r"\{[^{}]*\}", "x", n.value) if isinstance(n, ast.Constant) and isinstance(n.value, str) else ""
        if len(text) > 14 and " " in text.strip() and not re.match(r"\s*(?:SELECT|UPDATE|INSERT|DELETE|BEGIN|WITH)\b", text) and not NOT_SAID.search(text):
            yield text


class Words(unittest.TestCase):
    def test_many_notes(self):
        """Those to look at come first, each said once and in the app's words, however many there are."""
        notes = [f"Note {i}." for i in range(60)] + [f"This upload has a page {i} that was left out." for i in range(3)]
        got = phone_review._capped(phone_review._said_by_import({"warnings": notes}))
        self.assertEqual(got[:3], [{"open": True, "said": f"These files have a page {i} that was left out."} for i in range(3)])
        self.assertEqual((len([n for n in got if n["open"]]), got[3]["said"], got[-1]["said"]), (3, "Note 0.", "And 23 more notes"))

    def test_no_message_speaks_of_a_server(self):
        found = {t for f in FROM for t in told_in(f)} | {jobs.no_match_message(), jobs.no_match_message() + " Nothing was saved."}
        foreign = {t for t in found if FOREIGN.search(t)}
        self.assertGreater(len(foreign), 60, "the source isn't read as it was")   # else this would pass on nothing
        self.assertEqual({phone_review.plain(t) for t in foreign if FOREIGN.search(phone_review.plain(t))}, set())

    def test_a_message_without_such_words_stays(self):
        for t in ("“HGB” isn't a number, so it was kept as text.", "labs.csv has no column for the date, so it can't be read as a lab spreadsheet.",
                  "my-upload.csv: 2 lines weren't read.", "server.csv: 2 lines weren't read."):
            self.assertEqual(phone_review.plain(t), t)

    def test_ends(self):
        pid = new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        for state, message, want, words in (
                ("failed", jobs.INTERRUPTED, "failed", "This was stopped before it finished, and nothing was saved. Add the files again."),
                ("failed", jobs._explain(OSError("x"), "saving"), "failed", "The records were read but couldn't be saved. Nothing was saved."),
                ("failed", jobs._explain(KeyError("x"), "parsing"), "failed", "Something went wrong while reading these files. Nothing was saved."),
                ("discarded", jobs.NOTHING, "nothing", "There was nothing in these files that Sanguity can add."),
                ("discarded", jobs.NOTHING_NEW, "nothing", "All of this is here already."),
                ("discarded", jobs.ALL_HERE, "nothing", "All of this is here already.")):
            with database() as db:
                db.execute("UPDATE jobs SET state=?, stage=NULL, message=? WHERE id=?", (state, phone_review.crypto.enc(message), jid))
            r = review(pid, jid)
            self.assertEqual((r["state"], r["said"], r["can_add"], r["asks"], r["groups"]), (want, words, False, [], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
