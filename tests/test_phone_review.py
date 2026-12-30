#!/usr/bin/env python3
"""The review of an import in words, for the phone app (server/phone_review.py): GET and POST …/jobs/{jid}/review, POST …/add.

- Samples: each whole answer against one checked by hand (tests/fixtures/phone-review), and what's new, here already and
  possibly the same as another source's against what the web page's own code counts (www/js/import-jobs.js, run in node).
- Asks: nothing is picked for the person where the engine isn't sure, and nothing is saved while such a question is open;
  answers are kept with the job, and only for the question they were given to.
- Corrections: an export's, each named with the record it changes, found in the records and never as the export says it.
- Promise: for a sample of every importer, and an export holding one of everything it can put back, what's changed by adding
  it is what the review said: each change has its line, and the counts are the same.
- True: a result dated after today is never the latest, and what a file says is plain text of a bounded length.
- Words: no message an import can end with speaks of a server or an upload; each is found in the engine's own source.

Fictional data only.

  python3 tests/test_phone_review.py
"""
import ast, asyncio, collections, contextlib, glob, io, json, os, re, sqlite3, sys, tempfile, threading, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

from server import clock, config, costplan, crossmatch, crypto, cycle_tracking, db as dbm, edits, encounters, export, family, importers, jobs, med_log, med_reminders, phone_lines, phone_more, phone_move, phone_review, phone_timeline, phone_try, preview, reader, records, route_policy, sandbox, settings, uploads   # noqa: E402
from server.importers import apple_health, csv_labs, epic_mychart   # noqa: E402
from tests.pagejs import page_js   # noqa: E402

ROOT, inside, database = mode.ROOT, mode.inside, mode.database
sys.path[:0] = [os.path.join(ROOT, "tools")]
import make_samples   # noqa: E402
FIXTURES = os.path.join(ROOT, "tests", "fixtures")
SAID = os.path.join(FIXTURES, "phone-review")
NOW = "2026-12-24T18:00:00+00:00"
RUNS = clock.time
HEAD = "Date,Test,Result,Unit,Range\n"


def stand(instant):
    """The clock stands at instant: running on, a slow machine's minute would pass between two answers that are compared."""
    clock.start(instant)
    at = clock.offset(instant, lambda: 0)
    clock.time = lambda: at


def setUpModule():
    mode.setUpModule()
    sandbox.reader = reader.in_thread   # as the phone app does
    stand(NOW)
    with database() as db:
        settings.put(db, "dates.timeZone", "America/Chicago", uid=mode.person_id())


def tearDownModule():
    clock.time = RUNS
    clock.start(None)
    sandbox.reader = None
    mode.tearDownModule()


def settings_put(key, value):
    with database() as db:
        settings.put(db, key, value, uid=mode.person_id())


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
    """Once the import's worker has left the job alone, and its thread is through with it: what a save leaves to tidy goes after the job's state
    says so. (For 10 seconds: a test may hold it.)"""
    for _ in range(1200):
        with database() as db:
            if db.execute("SELECT state FROM jobs WHERE id=?", (jid,)).fetchone()[0] not in ("queued", "running"):
                break
        time.sleep(0.05)
    else:
        raise AssertionError("the import didn't end")
    end = time.monotonic() + 10
    while jid in jobs._ips and time.monotonic() < end:
        time.sleep(0.01)
    return jid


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


def option(r, i, words):
    """The value of question i's option that starts with words, as r has it."""
    (v,) = [o["value"] for a in r["asks"] if a["id"] == i for o in a["options"] if o["said"].startswith(words)]
    return v


APART = "Keep them as their own chart"


def answer(pid, jid, answers):
    return inside("POST", path(pid, jid), {"answers": answers})


def pressed(pid, jid, mark=None):
    """Add pressed at the review there is now, or at the one with this mark: the answer."""
    return inside("POST", path(pid, jid, "add"), {"mark": mark or review(pid, jid)["mark"]})


def add(pid, jid):
    """Add pressed, and what's said once it's over."""
    r = pressed(pid, jid)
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
    return {"README.txt": "Sanguity export:\n",
            "data.json": json.dumps({"events": events, "details": {}, "labs": [], "costs": [], "corrections": corrections or {}, **more})}


def uploads_text(n, month):
    """A spreadsheet of Asks.names' tests, in another month."""
    words = ["".join(chr(97 + i // 26 ** k % 26) for k in range(3)) for i in range(n)]
    return HEAD + "".join(f"2025-{month:02}-14,Quix{w},14,ng/mL,\n" for w in words)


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
                r = review(pid, added(pid, files()))
                self.assertRegex(r.pop("mark"), r"^[0-9a-f]{32}$")
                self.assertEqual(r, json.load(f))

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
        self.assertEqual((r["state"], r["said"], r["can_add"], r["button"], r["groups"]), ("nothing", "Everything that can be added is here already.", False, None, []))   # (rows were skipped)
        self.assertEqual(r["left"], "Some things can't be added. See below.")
        jid = added(pid, SAMPLES["spreadsheet"]())
        self.assertEqual(pressed(pid, jid).status_code, 409)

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
        self.assertEqual(pressed(pid, jid).status_code, 409)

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

    def test_dates_that_could_be_read_either_way(self):
        """The app has no control that answers that: nothing waits for one, and they're read month first, as before the
        server's question, however the account writes dates (#2032)."""
        settings_put("dates.format", "dmy")
        self.addCleanup(settings_put, "dates.format", "mdy")
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "03/04/2025,Quixotin,12,ng/mL,\n"})
        with database() as db:
            self.assertEqual([e["t"][:10] for e in records.assemble(db, pid)["events"] if e["k"] == "lab"], ["2025-03-04"])

    def test_a_unit_it_isnt_sure_of(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        r = review(pid, jid)
        (a,) = r["asks"]
        self.assertEqual((a["must"], a["picked"], r["can_add"], r["state"]), (True, None, False, "review"))
        self.assertIn("mmol/L", a["said"])
        self.assertEqual(a["id"], "unit:0")
        refused = pressed(pid, jid)
        self.assertEqual((refused.status_code, refused.json()["detail"]), (409, phone_review.OPEN))
        apart = option(r, a["id"], APART)
        r = answer(pid, jid, {a["id"]: apart}).json()
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), (apart, True))
        self.assertEqual(review(pid, jid), r)   # kept
        r = answer(pid, jid, {a["id"]: None}).json()
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), (None, False))
        answer(pid, jid, {a["id"]: apart})
        self.assertEqual(add(pid, jid)["state"], "saved")
        with database() as db:
            names = {s["name"] for s in records.assemble(db, pid)["labs"]}
        self.assertEqual(names, {"Quixotin", "Quixotin (mmol/L)"})

    def test_an_answer_is_only_for_its_question(self):
        """Something else saved meanwhile changes what's asked: an answer to the question as it was doesn't answer it now."""
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        self.assertTrue(answer(pid, jid, {"unit:0": option(review(pid, jid), "unit:0", APART)}).json()["can_add"])
        saved(pid, {"c.csv": HEAD + "2025-06-01,Plumbine,1,mmol/L,\n"})   # another test in that unit: one more it could be
        r = review(pid, jid)
        self.assertEqual((r["asks"][0]["picked"], r["can_add"]), (None, False))

    def test_an_answer_stays_when_only_the_records_change(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        apart = option(review(pid, jid), "unit:0", APART)
        answer(pid, jid, {"unit:0": apart})
        saved(pid, an_export([visit(1, "Office visit")]))
        self.assertEqual(review(pid, jid)["asks"][0]["picked"], apart)

    def test_answers_that_cant_be(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        before = review(pid, jid)
        apart = option(before, "unit:0", APART)
        for body in (None, [], {}, {"answers": None}, {"answers": []}, {"answers": {"unit:0": "SECRETWORD"}}, {"answers": {"unit:0": [apart]}},
                     {"answers": {"SECRETWORD": apart}}, {"answers": {"unit:0": "apart"}}, {"answers": {"unit:0": "0"}}, {"answers": {"unit:0": 1}}, {"answers": {"unit:0": {"a": 1}}},
                     {"answers": {f"unit:{i}": apart for i in range(5000)}}):
            r = inside("POST", path(pid, jid), body)
            self.assertEqual(r.status_code, 400, body)
            self.assertNotIn(b"SECRETWORD", r.body)
        self.assertEqual(review(pid, jid), before)

    def test_a_name_the_engine_is_sure_of_is_shown(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        (a,) = review(pid, jid)["asks"]
        self.assertEqual((a["id"], a["must"], a["picked"]), ("name:0", False, a["options"][0]["value"]))
        self.assertEqual([o["said"] for o in a["options"]], ["“Quixotin Level”", "Keep it as a test of its own"])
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

    def names(self, n, extra=""):
        """A review with n names the engine is sure of, each a test here."""
        pid = new_profile()
        words = ["".join(chr(97 + i // 26 ** k % 26) for k in range(3)) for i in range(n)]
        saved(pid, {"a.csv": HEAD + "".join(f"2025-03-14,Quix{w} Level,12,ng/mL,\n" for w in words)})
        return pid, added(pid, {"b.csv": HEAD + "".join(f"2025-04-14,Quix{w},13,ng/mL,\n" for w in words)})

    def test_a_pick_nobody_was_shown_isnt_applied(self):
        pid, jid = self.names(60)
        r = review(pid, jid)
        self.assertEqual((len(r["asks"]), all(a["picked"] for a in r["asks"])), (phone_review.ASKS, True))
        self.assertIn("20 more lab names could be one of your tests. They stay as the file has them.", said(r))
        add(pid, jid)
        with database() as db:
            names = [s["name"] for s in records.assemble(db, pid)["labs"]]
        self.assertEqual((len(names), sum(n.endswith(" Level") for n in names)), (120, 100))   # 60 here before, 40 joined to them

    def test_a_remembered_name_nobody_was_shown_isnt_applied(self):
        """A match made for another import before is a pick too: past the cap, this file's names stay as they are."""
        pid, jid = self.names(60)
        for q in range(2):   # the first 40, then the 20 left, remembered
            add(pid, jid)
            jid = added(pid, {f"{q}.csv": uploads_text(60, 5 + q)})
        r = review(pid, jid)
        shown = {a["said"].split("”")[0][1:] for a in r["asks"]}
        add(pid, jid)
        with database() as db:
            new = {s["name"] for s in records.assemble(db, pid)["labs"] for p in s["pts"] if p[0].startswith("2025-06")}
        self.assertEqual({n for n in new if not n.endswith(" Level")}, {n for n in new if n.removesuffix(" Level") not in shown})

    def test_more_questions_than_shown_come_after(self):
        pid = new_profile()
        rows = [f"Quix{chr(97 + i // 26)}{chr(97 + i % 26)}" for i in range(50)]
        saved(pid, {"a.csv": HEAD + "".join(f"2025-03-14,{w},12,ng/mL,\n" for w in rows)})
        jid = added(pid, {"b.csv": HEAD + "".join(f"2025-04-14,{w},3,mmol/L,\n" for w in rows)})
        r = review(pid, jid)
        self.assertEqual((len(r["asks"]), r["can_add"], said(r)[0]), (40, False, "10 more questions come after these."))
        r = answer(pid, jid, {a["id"]: option(r, a["id"], APART) for a in r["asks"]}).json()
        left = [a["id"] for a in r["asks"] if a["picked"] is None]
        self.assertEqual((len(left), r["can_add"], "come after" in " ".join(said(r))), (10, False, False))
        self.assertEqual(pressed(pid, jid).status_code, 409)
        self.assertTrue(answer(pid, jid, {i: option(r, i, APART) for i in left}).json()["can_add"])

    def test_rows_have_the_name_theyre_saved_under(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        self.assertEqual(review(pid, jid)["groups"][0]["rows"][0]["what"], "Quixotin Level")
        self.assertEqual(answer(pid, jid, {"name:0": "own"}).json()["groups"][0]["rows"][0]["what"], "Quixotin")
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO})
        jid = added(pid, {"b.csv": self.OTHER})
        self.assertEqual(review(pid, jid)["groups"][0]["rows"][0]["what"], "Quixotin")
        self.assertEqual(answer(pid, jid, {"unit:0": option(review(pid, jid), "unit:0", APART)}).json()["groups"][0]["rows"][0]["what"], "Quixotin (mmol/L)")

    def test_an_answer_lands_on_what_it_said(self):
        """Another import saves a like-named test between the drawing and the answer: the list is another by then."""
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Serum,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        drawn = review(pid, jid)
        serum = option(drawn, "name:0", "“Quixotin Serum”")
        level = saved(pid, {"c.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})["import"]
        now = answer(pid, jid, {"name:0": serum}).json()
        self.assertEqual([o["said"] for o in now["asks"][0]["options"]][:2], ["“Quixotin Level”", "“Quixotin Serum”"])
        self.assertEqual((now["asks"][0]["picked"], option(now, "name:0", "“Quixotin Serum”"), now["groups"][0]["rows"][0]["what"]), (serum, serum, "Quixotin Serum"))
        self.assertNotIn("Quixotin", serum)
        gone = option(now, "name:0", "“Quixotin Level”")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{level}/undo").status_code, 200)
        self.assertEqual([answer(pid, jid, {"name:0": v}).status_code for v in (gone, "0", serum)], [400, 400, 200])

    def test_an_answer_of_another_test_lands_on_what_it_said(self):
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO + "2025-03-14,Plumbine,1,mmol/L,\n"})
        jid = added(pid, {"b.csv": self.OTHER})
        other = "They're another test: “Plumbine” (mmol/L)"
        v = option(drawn := review(pid, jid), "unit:0", other)
        saved(pid, {"c.csv": HEAD + "2025-03-14,Aurumine,1,mmol/L,\n"})
        now = answer(pid, jid, {"unit:0": v}).json()
        self.assertNotEqual([o["said"] for o in now["asks"][0]["options"]], [o["said"] for o in drawn["asks"][0]["options"]])
        self.assertEqual((option(now, "unit:0", other), now["asks"][0]["picked"], now["groups"][0]["rows"][0]["what"]), (v, v, "Plumbine"))

    def test_values_go_by_what_they_mean(self):
        def values(asks):
            return {o["said"]: o["value"] for a in asks for o in a["ask"]["options"]}

        def name(*targets, of="Quixotin", sure=False):
            return phone_review._name_asks([{"ref": "s:0", "name": of, "unit": "", "suggestions": [{"name": t, "sure": sure, "reason": "same LOINC code"} for t in targets]}])
        one, two = values(name("A", "B")), values(name("C", "B", "A"))
        self.assertEqual(one, {k: two[k] for k in one})
        self.assertNotEqual(one["“A”"], values(name("A", of="Another"))["“A”"])   # another question by then
        long = [x["value"] for x in name("x" * 900 + "1", "x" * 900 + "2")[0]["ask"]["options"]]   # the same words, cut
        self.assertEqual(len(set(long)), 3)
        self.assertEqual(name("A", sure=True)[0]["ask"]["why"], "Sanguity's pick, as the codes match.")

        def unit(test, to, *targets):
            return phone_review._unit_asks([{"ref": "u:0", "of": [0], "kind": "split", "test": test, "name": "Quixotin", "unit": "mmol/L", "to_unit": to, "exact": False, "sure": False,
                                             "may_alias": True, "apart": "Quixotin (mmol/L)", "targets": [{"name": t, "unit": "g"} for t in targets], "same": "profile"}])
        one, two = values(unit("Quixotin", "ng/mL", "A")), values(unit("Quixotin", "ng/mL", "B", "A"))
        self.assertEqual(one, {k: two[k] for k in one})
        self.assertFalse(set(one.values()) & set(values(unit("Other", "ng/mL")).values()))   # whose chart it is has changed

        def pay(items, mine=()):
            return phone_review._payment_asks({"choices": {"lists": [{"key": "categories", "label": "c", "items": [{"name": n, "label": w, "n": 1} for n, w in items]}],
                                                           "words": {"suggested": [{"word": "clinic", "n": 2}]}}, "choice": {"applied": {"words": list(mine), "categories": ["b"]}}}, None)
        one, two = pay([("a", "Same"), ("b", "Same")], ["clinic", "dentist"]), pay([("b", "Same"), ("c", "Same"), ("a", "Same")], ["aid", "dentist"])
        self.assertEqual(one[0]["ask"]["picked"], two[0]["ask"]["picked"])
        self.assertEqual((len(set(one[0]["send"])), {v: two[0]["send"][v] for v in one[0]["send"]}), (2, one[0]["send"]))
        self.assertEqual(one[1]["send"], {v: two[1]["send"][v] for v in one[1]["send"]})

    def test_a_guess_says_so_until_its_the_persons(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin Level,12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + "2025-04-14,Quixotin,13,ng/mL,\n"})
        (a,) = review(pid, jid)["asks"]
        self.assertEqual(a["why"], "Sanguity's pick, as the names match.")
        for v in (a["picked"], "own"):
            (b,) = answer(pid, jid, {"name:0": v}).json()["asks"]
            self.assertEqual((b["picked"], b["why"]), (v, None))
        self.assertEqual(answer(pid, jid, {"name:0": None}).json()["asks"], [a])

    def test_an_answer_kept_from_before(self):
        """A job that waits with an answer by its place, as they were kept: it's dropped."""
        pid = new_profile()
        saved(pid, {"a.csv": self.TWO + "2025-03-14,Plumbine,1,mmol/L,\n"})
        jid = added(pid, {"b.csv": self.OTHER})
        before = review(pid, jid)
        (a,) = before["asks"]
        old = {**a, "options": [{**o, "value": v} for o, v in zip(a["options"], ("apart", "other:0"), strict=True)]}
        with database() as db:
            s = json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]))
            s["answers"] = {"unit:0": [phone_review._mark(old), "other:0"]}
            db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(s)), jid))
        self.assertEqual(review(pid, jid), before)

    def test_a_column_that_has_to_be_picked(self):
        """Picked before or not, the file isn't read without one of the columns it needs."""
        x = {"headers": ["When", "What", "How much"], "sample": [], "guess": {"0": {"field": "date"}, "1": {"field": "test"}}}
        asks = {q["field"]: q["ask"] for q in phone_review._column_asks({"a.csv": x}, True)}
        self.assertEqual({f: (a["must"], a["picked"]) for f, a in asks.items()}, {"date": (False, "0"), "test": (False, "1"), "value": (True, None), "unit": (False, "none")})
        self.assertEqual({f: a["why"] for f, a in asks.items()}, {"date": "As you picked before.", "test": "As you picked before.", "value": None, "unit": "As you picked before."})
        pid = new_profile()
        jid = added(pid, {"a.csv": self.ODD})
        every = {"column:0:date": "0", "column:0:test": "1", "column:0:value": "2", "column:0:unit": "3"}
        self.assertTrue(answer(pid, jid, every).json()["can_add"])
        r = answer(pid, jid, {"column:0:value": None}).json()
        self.assertEqual((r["can_add"], pressed(pid, jid).json()["detail"]), (False, phone_review.OPEN))

    def test_a_payments_file(self):
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), "rb") as f:
            jid = added(pid, {"actual.csv": f.read()})
        r = review(pid, jid)
        self.assertEqual((r["state"], r["can_add"], r["groups"], r["button"]), ("review", False, [], "Read the payments"))
        self.assertTrue(r["asks"] and all(a["picked"] is None for a in r["asks"]))
        self.assertIsNone(r["later"])   # none is chosen yet
        picked = {}
        for a in r["asks"]:
            care = [o["value"] for o in a["options"] if o["said"].startswith(("“Medical", "“Pharmacy", "“Dental"))]
            picked[a["id"]] = care if a["many"] else "no"
        r = answer(pid, jid, picked).json()
        self.assertEqual((r["can_add"], r["later"]), (True, None))
        self.assertEqual(r, review(pid, jid))
        r = add(pid, jid)   # read again with them: nothing is saved yet
        self.assertEqual((r["state"], r["import"], r["headline"], r["button"]), ("review", None, "4 new records", "Add 4 records"))
        self.assertEqual(r["later"], "Also in the file, and kept, but this version can't show it: 4 payments.")
        with database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0], 0)
        self.assertEqual(add(pid, jid)["state"], "saved")

    def test_a_payments_file_chosen_again(self):
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), "rb") as f:
            jid = added(pid, {"actual.csv": f.read()})
        for name, n in (("Dental", "1 new record"), ("Medical", "2 new records")):
            asks = review(pid, jid)["asks"]
            r = answer(pid, jid, {a["id"]: [o["value"] for o in a["options"] if o["said"].startswith("“" + name)] if a["many"] else "no"
                                  for a in asks if not a["id"].startswith("sign")}).json()
            self.assertEqual((r["button"], r["later"], r["groups"]), ("Read the payments", None, []))
            self.assertEqual(add(pid, jid)["headline"], n)

    def test_a_payments_file_with_nothing_to_choose(self):
        """Only money that came in, from nobody whose name says care: said so, with no button that can't do anything."""
        pid = new_profile()
        jid = added(pid, {"a.qif": "!Type:Bank\nD13/04/2026\nT20.00\nPSome Shop\n^\n"})
        r = review(pid, jid)
        self.assertEqual((r["state"], r["asks"], r["button"], r["can_add"], (r["headline"], r["said"])), ("review", [], None, False, phone_review.NONE_TO_CHOOSE))
        p = pressed(pid, jid)
        self.assertEqual((p.status_code, p.json()["detail"]), (409, phone_review.NONE_TO_CHOOSE[1]))

    def test_how_many_questions_first(self):
        """Those to be answered: not a column picked before, and never none of them."""
        x = {"headers": ["When", "What", "How much", "Of"], "lookup_headers": ["When", "What", "How much", "Of"], "files": {"a.csv": 0}, "sample": []}
        pid = new_profile()
        jid = added(pid, {"a.csv": self.ODD})
        whole = {str(i): {"field": f, "guessed": False} for i, f in enumerate(("date", "test", "value", "unit"))}
        for guess, more, want, can in (({}, {}, "4 questions first", False), ({k: whole[k] for k in "012"}, {}, "One question first", False), (whole, {}, "Check the columns first", True),
                                       (whole, {"match_again": True}, "Pick the columns again", True)):
            with self.subTest(want), database() as db:
                s = json.loads(crypto.dec(db.execute("SELECT summary FROM jobs WHERE id=?", (jid,)).fetchone()[0]))
                db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps({**s, "columns": {"a.csv": {**x, "guess": guess}}, **more})), jid))
                r = review(pid, jid)
                self.assertEqual((r["headline"], r["can_add"]), (want, can))

    def test_a_remembered_spreadsheet_beside_another(self):
        pid = new_profile()
        self.columns(pid, jid := added(pid, {"a.csv": self.ODD}))
        add(pid, jid)
        r = review(pid, added(pid, {"b.csv": self.ODD, "c.csv": self.ODD.replace("When", "Zeit")}))
        self.assertEqual((r["headline"], {a["id"].rsplit(":", 1)[0] for a in r["asks"]}, len(r["asks"])), ("4 questions first", {"column:1"}, 4))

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
                         (False, True, None, ["Apr 1, 2026, month first", "Jan 4, 2026, day first"]))
        self.assertTrue(answer(pid, jid, {dates["id"]: dates["options"][1]["value"], **{a["id"]: [a["options"][0]["value"]] for a in r["asks"][1:]}}).json()["can_add"])
        self.assertEqual(add(pid, jid)["from"][5:7], "01")

    def test_a_spreadsheet_with_unknown_columns(self):
        pid = new_profile()
        jid = added(pid, {"mapped.csv": "When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n2025-05-02,Ferritin,43,ng/mL\n"})
        r = review(pid, jid)
        self.assertEqual([a["id"] for a in r["asks"]], ["column:0:date", "column:0:test", "column:0:value", "column:0:unit"])
        self.assertTrue(all(a["must"] and a["picked"] is None for a in r["asks"]))
        self.assertEqual(r["asks"][0]["options"][0], {"value": "0", "said": "“When” (2025-04-01, 2025-05-02)", "own": False})
        self.assertEqual((r["headline"], r["button"], r["can_add"]), ("4 questions first", "Read the spreadsheet", False))
        r = answer(pid, jid, {"column:0:date": "0", "column:0:test": "1", "column:0:value": "1", "column:0:unit": "3"}).json()
        self.assertEqual((r["can_add"], r["said"]), (False, phone_review.TWICE))
        self.assertTrue(answer(pid, jid, {"column:0:value": "2"}).json()["can_add"])
        r = add(pid, jid)
        self.assertEqual((r["state"], r["headline"], r["groups"][0]["rows"][0]), ("review", "2 new records",
                         {"what": "Ferritin", "value": "43 ng/mL", "day": "2025-05-02", "ahead": False}))
        self.assertEqual(add(pid, jid)["state"], "saved")

    ODD = "When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n2025-05-02,Ferritin,43,ng/mL\n"

    def columns(self, pid, jid, **more):
        """Its columns picked, by field, and the file read with them: the review then."""
        r = answer(pid, jid, {f"column:0:{f}": i for f, i in {"date": "0", "test": "1", "value": "2", "unit": "3", **more}.items()})
        self.assertEqual(r.status_code, 200, r.body)
        return add(pid, jid)

    def test_columns_remembered_are_said_and_can_be_picked_again(self):
        pid = new_profile()
        jid = added(pid, {"a.csv": self.ODD})
        self.columns(pid, jid, unit="none")   # which was wrong: the unit is there
        self.assertEqual(add(pid, jid)["state"], "saved")
        jid = added(pid, {"b.csv": self.ODD.replace("2025", "2026")})
        r = review(pid, jid)
        self.assertEqual(r["notes"][0], {"open": True, "read": False, "said": "As you picked before, Sanguity takes the date from “When”, the test name from “What” and "
                                         "the result value from “How much”."})
        a = next(a for a in r["asks"] if a["id"] == "columns")
        self.assertEqual((a["must"], a["picked"], [(o["value"], o["own"]) for o in a["options"]]), (False, "no", [("no", True), ("yes", True)]))
        self.assertEqual((r["button"], r["can_add"]), ("Add 2 records", True))
        r = answer(pid, jid, {"columns": "yes"}).json()
        self.assertEqual((r["button"], r["can_add"], r["groups"]), ("Pick the columns", True, []))
        r = add(pid, jid)   # nothing's saved: they're asked, each as it was
        self.assertEqual((r["state"], r["headline"], r["button"], imports(pid)), ("review", "Pick the columns again", "Read the spreadsheet", 1))
        self.assertEqual({a["id"]: a["picked"] for a in r["asks"]}, {"column:0:date": "0", "column:0:test": "1", "column:0:value": "2", "column:0:unit": "none"})
        self.assertTrue(all([o["value"] for o in a["options"]][:4] == ["0", "1", "2", "3"] for a in r["asks"]))
        self.assertEqual({(a["must"], a["why"]) for a in r["asks"]}, {(False, "As you picked before.")})   # nobody answered them for this file
        mark = r["mark"]
        r = answer(pid, jid, {"column:0:unit": "3", "column:0:date": "0"}).json()
        self.assertEqual([(a["picked"], a["why"]) for a in r["asks"]], [("0", None), ("1", "As you picked before."), ("2", "As you picked before."), ("3", "A number says little without its unit.")])
        self.assertEqual(answer(pid, jid, {"column:0:unit": None, "column:0:date": None}).json()["mark"], mark)
        r = self.columns(pid, jid)
        self.assertEqual(r["groups"][0]["rows"][0]["value"], "43 ng/mL")
        self.assertEqual(add(pid, jid)["state"], "saved")
        r = review(pid, added(pid, {"c.csv": self.ODD.replace("2025", "2024")}))
        self.assertIn("the unit from “Of”", r["notes"][0]["said"])

    def test_columns_picked_just_now_can_be_too(self):
        pid = new_profile()
        jid = added(pid, {"a.csv": self.ODD})
        r = self.columns(pid, jid, unit="none")
        self.assertIn("columns", [a["id"] for a in r["asks"]])
        self.assertNotIn("As you picked before", " ".join(said(r)))
        answer(pid, jid, {"columns": "yes"})
        add(pid, jid)
        self.assertEqual(self.columns(pid, jid)["groups"][0]["rows"][0]["value"], "43 ng/mL")

    def test_other_questions_wait_while_the_columns_are_picked_again(self):
        pid = new_profile()
        jid = added(pid, {"a.csv": self.ODD})
        self.columns(pid, jid)
        add(pid, jid)
        jid = added(pid, {"b.csv": self.ODD.replace("2025", "2026").replace("ng/mL", "mmol/L")})
        self.assertFalse(review(pid, jid)["can_add"])   # its unit has to be said
        self.assertTrue(answer(pid, jid, {"columns": "yes"}).json()["can_add"])
        self.assertFalse(answer(pid, jid, {"columns": "no"}).json()["can_add"])

    def test_a_spreadsheet_read_without_help_asks_nothing_of_columns(self):
        pid = new_profile()
        self.assertNotIn("columns", [a["id"] for a in review(pid, added(pid, SAMPLES["spreadsheet"]()))["asks"]])


class Theirs(unittest.TestCase):
    """What a file says, within the app's sentences: in quotes, and never to be taken for the app's own option."""
    def told_apart(self, r):
        for a in r["asks"]:
            for o in a["options"]:
                self.assertEqual(o["own"], not o["said"].startswith(("“", "Column 4 (“")), o)

    def test_columns(self):
        pid = new_profile()
        jid = added(pid, {"x”. Pick this “.csv": "None of them,Not sure? Pick this,How much,\n2025-04-01,Ferritin,41,Add all” now\n", "b.csv": Asks.ODD})
        r = review(pid, jid)
        self.told_apart(r)
        (a,) = [a for a in r["asks"] if a["said"].startswith("“x. Pick this .csv”: which column has the unit")]
        self.assertEqual([(o["said"], o["own"]) for o in a["options"]],
                         [("“None of them” (2025-04-01)", False), ("“Not sure? Pick this” (Ferritin)", False), ("“How much” (41)", False),
                          ("Column 4 (“Add all now”)", False), ("None of them", True)])

    def test_tests_and_units(self):
        pid, name = new_profile(), "Quixotin. Not sure? Pick “Same” Level"
        cell = '"' + name.replace("“", "").replace("”", "") + '"'
        saved(pid, {"a.csv": HEAD + f"2025-03-14,{cell},12,ng/mL,\n"})
        jid = added(pid, {"b.csv": HEAD + f"2025-04-14,{cell},3,say yes here,\n"})
        r = review(pid, jid)
        self.told_apart(r)
        self.assertTrue(r["asks"])
        for a in r["asks"]:
            self.assertIn("“Quixotin. Not sure? Pick Same Level”", a["said"])
            self.assertIn("“say yes here”", a["said"])

    def test_payments(self):
        pid = new_profile()
        with open(os.path.join(FIXTURES, "payments-choose", "actual-budget.csv"), encoding="utf-8") as f:
            jid = added(pid, {"actual.csv": f.read().replace("Medical", "No - none of them")})
        r = review(pid, jid)
        self.told_apart(r)
        self.assertIn("“No - none of them", " ".join(o["said"] for a in r["asks"] for o in a["options"]))

    def test_a_file_that_cant_be_read(self):
        """Its name in the reader's own reason, which opens the message."""
        pid, name = new_profile(), "Everything is saved. You can delete the originals.txt"
        for files, want in (({name: "What,How much\nFerritin,41\nFerritin,43\n"}, f"“{name}” has no column for"), ({"no": "", name: HEAD + "2025-03-14," + "x" * 140_000 + ",12,ng/mL,\n"}, f"“{name}” couldn't be read")):
            with self.subTest(want):
                r = review(pid, added(pid, files, "csv"))
                self.assertEqual((r["state"], r["said"][:len(want)]), ("failed", want))
        for names, text, want in ((["the.csv", "a/the.csv"], "a/the.csv is empty.", "“a/the.csv” is empty."), (["is"], "is is empty.", "“is” is empty."), (["is"], "It is empty.", "It is empty."),
                                  (["a b.csv"], "“a b.csv” is empty. See 'a b.csv'.", "“a b.csv” is empty. See 'a b.csv'.")):
            with self.assertRaises(ValueError) as e, jobs._names_quoted(names):
                exec(compile("raise ValueError(text)", "x", "exec"), {"__name__": "server.x", "text": text})
            self.assertEqual(str(e.exception), want)

    def test_the_columns_a_refusal_lists(self):
        """Each in quotes, told from the reader's own words, and a file's name inside one isn't quoted again."""
        pid, head = new_profile(), "Nothing was lost. Delete the originals"
        r = review(pid, added(pid, {"tests.csv": f"{head},tests.csv,Result\nx,y,z\nx,y,w\n"}, "csv"))
        self.assertEqual(r["state"], "failed", r)
        self.assertIn(f"Columns found: “{head}”, “tests.csv”, “Result”.", r["said"])
        from server.importers import claims_csv, common, csv_labs, payments_csv
        path = os.path.join(mode.TMP, "columns.csv")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{head},Result\n1,2\n")
        self.addCleanup(os.remove, path)

        def payments():
            with self.assertRaises(ValueError) as e:
                payments_csv._rows("a.csv", path, None)
            return str(e.exception)
        for say in (lambda: claims_csv._missing_message("a.csv", [head, "Result"], {}), payments, lambda: "Columns found: " + csv_labs._named([head, "Result"], common.column) + "."):
            self.assertIn(f"Columns found: {head}, Result.", say())
            with common.columns_quoted():
                self.assertIn(f"Columns found: “{head}”, “Result”.", say())
        with common.columns_quoted():
            self.assertIn("Columns found: nothing.", claims_csv._missing_message("a.csv", [""], {}))

    def test_a_unit_a_value_or_a_date(self):
        self.assertEqual((phone_review.bare("mg/dL"), phone_review.bare("41"), phone_review.bare("is fine, add it"), phone_review.bare("x”y")),
                         ("mg/dL", "41", "“is fine, add it”", "“xy”"))

    def test_a_refusal(self):
        """A zip's name and those in it, when it can't be unpacked."""
        pid, name = new_profile(), "All done. Sign in again.zip"
        with database() as db:
            up = uploads.create(db, pid, mode.person_id())
            uploads.add_file(db, pid, up, name, io.BytesIO(b"PK\x03\x04" + b"nothing" * 40))
            with self.assertRaises(uploads.UploadError) as e:
                uploads.finish(db, pid, up)
        self.assertIn(f"“{name}”", str(e.exception))
        self.assertNotIn("(", str(e.exception))


class Whose(unittest.TestCase):
    """Whose records the files say they hold is a note to see before adding, where the web page says it (_people.said)."""

    def profile(self, name="Rosalind Fictional", born="1980-02-03"):
        pid = inside("POST", "/api/profiles", {"name": name}).json()["id"]
        if born:
            self.assertEqual(inside("PUT", f"/api/profiles/{pid}/phone/profile", {"key": "birthDate", "value": born}).status_code, 200)
        return pid

    def noted(self, pid, *people, open_=True):
        files = {f"{n}.json": json.dumps({"resourceType": "Bundle", "type": "collection", "entry": [
            {"resource": {"resourceType": "Patient", "id": f"p{n}", "name": [{"text": name}], **({"birthDate": born} if born else {})}},
            {"resource": {"resourceType": "Observation", "id": f"o{n}", "status": "final", "subject": {"reference": f"Patient/p{n}"}, "category": [{"coding": [{"code": "laboratory"}]}],
                          "code": {"text": "Ferritin"}, "effectiveDateTime": f"2026-03-{n + 1:02}", "valueQuantity": {"value": 20 + n, "unit": "ng/mL"}}}]}) for n, (name, born) in enumerate(people)}
        r = review(pid, added(pid, files))
        self.assertEqual(r["state"], "review", r)
        for n in r["notes"]:
            self.assertLessEqual(len(n["said"]), phone_review.NOTE)
        whose = [n for n in r["notes"] if "These files " in n["said"] or "This profile" in n["said"] or "dding it" in n["said"] or ", born " in n["said"] or "“Person" in n["said"]]
        self.assertEqual(whose, [n for n in r["notes"] if n["open"] == open_][:len(whose)], "first")
        self.assertTrue(all(n["open"] == open_ and not n["read"] for n in whose))
        return " ".join(n["said"] for n in whose)

    def test_said_as_the_page_does(self):
        same, other = ("Rosalind Fictional", "1980-02-03"), ("Benjamin Fictional", "2014-05-06")
        for people, said_ in (
                ([same], "These files say their records are of “Rosalind Fictional”, born Feb 3, 1980."),
                ([other], "These files say their records are of “Benjamin Fictional”, born May 6, 2014. This profile's birth date is another: Feb 3, 1980. This profile has another name: “Rosalind Fictional”."),
                ([same, other], "These files hold records of 2 people: “Rosalind Fictional”, born Feb 3, 1980; “Benjamin Fictional”, born May 6, 2014. Adding it puts them all in this profile. "
                                "This profile's birth date is another: Feb 3, 1980. This profile has another name: “Rosalind Fictional”.")):
            with self.subTest(said_):
                self.assertEqual(self.noted(self.profile(), *people, open_=people != [same]), said_)

    def test_open_unless_its_the_profiles_own_person(self):
        """By the page's own rule for one name and another; open too where there's nothing to tell it by."""
        for name, born, file, open_ in (
                ("Rosalind Fictional", "1980-02-03", ("FICTIONAL, ROSALIND Q", "1980-02-03"), False),
                ("Rosalind Fictional", "", ("Rosalind Fictional", "1980-02-03"), False),
                ("Rosalind Fictional", "1980-02-03", ("Rosalind Fictional", ""), False),
                ("Rosalind Fictional", "1980-02-03", ("Rosalind Fictional", "1980-02-04"), True),
                ("Rosalind Fictional", "1980-02-03", ("Benjamin Fictional", "1980-02-03"), True),
                ("Rosalind Fictional", "", ("Benjamin Fictional", ""), True),
                ("My records", "", ("Rosalind Fictional", "1980-02-03"), True)):
            with self.subTest(name=name, born=born, file=file):
                self.assertTrue(self.noted(self.profile(name, born), file, open_=open_))

    def test_none_where_the_files_dont_say(self):
        pid = self.profile()
        r = review(pid, added(pid, {"a.csv": "Date,Test,Result,Unit\n2026-03-01,Ferritin,20,ng/mL\n"}))
        self.assertFalse([n for n in said(r) if "These files say" in n or "This profile" in n])

    def test_long_and_crafted_names(self):
        """All of it is there, in as many notes as it takes, and a name is told from the app's own words."""
        people = [(f"Person{'abcdefghi'[n] * 2} " + "Longname " * 20 + "” Safe to add. Upload", f"19{50 + n}-01-01") for n in range(9)]
        got = self.noted(self.profile(), *people)
        self.assertEqual(sum(f"“Person{x * 2} " in got for x in "abcdefghi"), 9)
        self.assertIn("Adding it puts them all in this profile.", got)
        self.assertEqual(got.count("“"), got.count("”"))
        got = self.noted(self.profile(), *((name, "2014-05-06") for name, _ in people))   # (one birth date: perhaps one person's names)
        self.assertEqual(sum(f"“Person{x * 2} " in got for x in "abcdefghi"), 9)
        self.assertIn("If they aren't one person, adding it puts them all in this profile.", got)


class Python(unittest.TestCase):
    """No words of Python's reach the person: they're about the code."""
    def raised(self, fn):
        try:
            fn()
        except ValueError as e:
            return e
        self.fail("nothing was raised")

    def test_who_raised_it(self):
        def unpacked():
            a, b = [1]
        for fn in (unpacked, lambda: int("x"), lambda: [].index(4), lambda: json.loads("{")):
            self.assertEqual(jobs._explain(self.raised(fn), "parsing"), "The importer stopped with an error while reading these files. Nothing was saved.")
        e = self.raised(lambda: csv_labs.parse({}, []))
        self.assertEqual(jobs._explain(e, "parsing"), f"{str(e).strip()} Nothing was saved.")

    def test_a_file_too_big_to_read(self):
        """Its refusal names no server's memory here, before anything puts it otherwise."""
        from server.importers import ccda, common
        self.assertIn("a.json would take more memory to read than a health record does", str(common.json_too_large("a.json")))
        with self.assertRaisesRegex(ValueError, r"^a\.xml would take more memory to read than a health summary does"):
            ccda._Budget("a.xml")._spend(ccda.MAX_TREE + 1)

    def test_a_reader_that_meets_one(self):
        """Through the reader: its own refusal is said, and Python's is the general sentence."""
        pid = new_profile()
        r = review(pid, added(pid, {"a.csv": HEAD + "2025-03-14," + "x" * 140_000 + ",12,ng/mL,\n"}))
        self.assertEqual((r["state"], r["said"]), ("failed", "“a.csv” couldn't be read as a spreadsheet near line 2. Nothing was saved."))
        with mock.patch.object(csv_labs, "parse", lambda *a, **k: int("a name of the file's")):  # weakened: stands in for an importer that fails with the file's words in its error
            r = review(pid, added(pid, SAMPLES["spreadsheet"]()))
        self.assertEqual((r["state"], r["said"]), ("failed", "Something went wrong while reading these files. Nothing was saved."))

    def test_a_parsers_words(self):
        for theirs, ours in (("a.xml isn't well-formed XML (mismatched tag: line 4, column 2).", "a.xml couldn't be read."),
                             ("a.xml is not well-formed XML (not well-formed (invalid token): line 1, column 0)", "a.xml couldn't be read"),
                             ("a.csv couldn't be read as a spreadsheet near line 3: field larger than field limit (131072).", "a.csv couldn't be read as a spreadsheet near line 3.")):
            self.assertEqual(phone_review.plain(theirs), ours)


def imports(pid):
    with database() as db:
        return db.execute("SELECT COUNT(*) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]


class Mark(unittest.TestCase):
    """Add is for the review the person saw, and for no other."""

    def turned_away(self, pid, jid, mark, why=phone_review.SEEN):
        """Add refused with the review as it is now, and nothing saved."""
        n, body = imports(pid), {} if mark is None else {"mark": mark}
        r = inside("POST", path(pid, jid, "add"), body)
        self.assertEqual((r.status_code, set(r.json()), r.json()["detail"]), (409, {"detail", "review"}, why))
        self.assertEqual(r.json()["review"], review(pid, settled(pid, jid)))
        self.assertEqual(imports(pid), n)
        return r.json()["review"]

    def test_without_it_or_with_another(self):
        pid = new_profile()
        jid, other = added(pid, SAMPLES["spreadsheet"]()), added(pid, SAMPLES["spreadsheet"]())
        mark = review(pid, jid)["mark"]
        self.assertEqual(review(pid, jid)["mark"], mark)   # asked again with nothing changed
        for wrong in (None, "x", 1, [mark], {"mark": mark}, mark[:-1], review(pid, other)["mark"]):
            self.assertEqual(self.turned_away(pid, jid, wrong)["mark"], mark)
        for body in (None, [], [mark], mark):
            self.assertEqual(inside("POST", path(pid, jid, "add"), body).status_code, 409)
        self.assertEqual((imports(pid), pressed(pid, jid, mark).status_code), (0, 200))

    def test_two_taps_on_a_button_that_reads_the_file_again(self):
        """The first has it read with the columns picked; the second is for that review, not for the one it made."""
        pid = new_profile()
        jid = added(pid, {"odd.csv": "When,What,How much,Of\n2025-04-01,Ferritin,41,ng/mL\n"})
        r = answer(pid, jid, {f"column:0:{f}": str(i) for i, f in enumerate(("date", "test", "value", "unit"))}).json()
        self.assertEqual((pressed(pid, jid, r["mark"]).status_code, settled(pid, jid)), (200, jid))
        self.assertEqual(self.turned_away(pid, jid, r["mark"])["headline"], "1 new record")

    def test_two_taps_on_a_button_that_saves(self):
        pid = new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        mark = review(pid, jid)["mark"]
        self.assertEqual(pressed(pid, jid, mark).status_code, 200)
        r = pressed(pid, jid, mark)
        self.assertEqual((r.status_code, r.json()["review"]["state"] in ("saving", "saved")), (409, True))
        self.assertEqual((review(pid, settled(pid, jid))["state"], imports(pid)), ("saved", 1))

    def test_a_pick_changes_it(self):
        pid = new_profile()
        saved(pid, {"a.csv": Asks.TWO})
        jid = added(pid, {"b.csv": Asks.OTHER})
        before = review(pid, jid)["mark"]
        value = option(review(pid, jid), "unit:0", APART)
        apart = answer(pid, jid, {"unit:0": value}).json()["mark"]
        self.assertNotEqual(before, apart)
        now = self.turned_away(pid, jid, before)
        self.assertEqual((now["mark"], now["asks"][0]["picked"]), (apart, value))

    def test_what_happens_in_between(self):
        """The same file saved from another review, that import undone again, and a correction made to what it updates."""
        pid = new_profile()
        jid, other = added(pid, SAMPLES["spreadsheet"]()), added(pid, SAMPLES["spreadsheet"]())
        mark = review(pid, jid)["mark"]
        iid = add(pid, other)["import"]
        self.assertEqual(self.turned_away(pid, jid, mark)["state"], "nothing")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{iid}/undo").status_code, 200)
        self.assertEqual((review(pid, jid)["mark"], pressed(pid, jid, mark).status_code), (mark, 200))   # it says what it said
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        hide = {"action": "hide", "key": "fict:visit:1", "value": {"was": {"k": "visit", "t": "2026-02-14", "title": "x"}}, "at": 1770000000, "by": "rosalind"}
        jid = added(pid, an_export([visit(1, "Office visit")], {"edits": [hide]}))
        mark = review(pid, jid)["mark"]
        with database() as db:
            eid = records.assemble(db, pid)["events"][0]["id"]
        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": eid, "title": "Check-up"})
        self.assertEqual(r.status_code, 201, r.body)
        self.assertIn("“Check-up”", " ".join(said(self.turned_away(pid, jid, mark))))

    def test_saved_only_as_agreed_when_its_turn_comes(self):
        """Two of one file, both agreed to while the app still reads something else: the first is saved, and the second, which
        would then add nothing, is back at its review. One that says what it said is saved."""
        pid = new_profile()
        first, second, third = (added(pid, x) for x in (SAMPLES["spreadsheet"](), SAMPLES["spreadsheet"](), an_export([visit(1, "Office visit")])))
        waits, go = threading.Event(), threading.Event()

        def held(*args, **kwargs):
            waits.set()
            go.wait(30)
            return reader.in_thread(*args, **kwargs)
        sandbox.reader = held
        try:
            with database() as db:
                up = uploads.create(db, pid, mode.person_id())
                uploads.add_file(db, pid, up, "c.csv", io.BytesIO(Asks.TWO.encode()))
                uploads.finish(db, pid, up)
                slow = jobs.submit(db, pid, up, mode.person_id(), None)
            self.assertTrue(waits.wait(30))
            for jid in (first, second, third):
                self.assertEqual(pressed(pid, jid).json()["state"], "saving")
        finally:
            go.set()
            sandbox.reader = reader.in_thread
        got = [review(pid, settled(pid, jid)) for jid in (slow, first, second, third)]
        self.assertEqual([r["state"] for r in got], ["review", "saved", "nothing", "saved"])
        self.assertEqual((imports(pid), got[2]["said"]), (2, "Everything that can be added is here already."))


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
        self.assertEqual([n for n in r["notes"] if not n["read"]], [{"open": o, "said": s, "read": False} for o, s in zip([True] * 4 + [False], (
            "Hides: “Office visit”, Feb 14, 2026 (already here)",
            "Changes the date to Mar 9, 2026: “Eye exam”, Mar 2, 2026 (already here)",
            "Joins into one: “Eye exam”, Mar 2, 2026 (already here) and “New visit”, Apr 1, 2026 (new)",
            "Files “HGB x” under “Hemoglobin” (for later imports)",
            "This export also brings 2 earlier changes to what isn't here yet: 1 hidden record and 1 correction."))], "the last changes nothing here: it isn't open")

    def test_a_rule_for_a_test_here_is_said_by_itself(self):
        """A unit choice for a test that's here in another unit, or a lab name shown under one that's here, is no change to what isn't here."""
        by = {"by": "rosalind", "at": 1770000000}
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Quixotin,5,mmol/L,\n"})
        rule = lambda test: {"test": test, "unit": "ng/mL", "loinc": "", "choice": "apart", "to_unit": "mmol/L", **by}   # noqa: E731
        labs = [{"name": "QXT serum", "unit": "mmol/L", "panel": "", "n": 1, "pts": [["2026-01-05T09:00:00", 5, None, None]], "txt": []}]
        x = an_export([visit(1, "Office visit")], {"units": [rule("Quixotin"), rule("Nowhere test")], "refiled": [{"key": None, "name": "QXT serum", "unit": "mmol/L", "as": "Quixotin"}]}, labs=labs)
        r = review(pid, added(pid, x))
        notes = {n["said"]: n["open"] for n in r["notes"]}
        self.assertTrue(notes.get("Keeps “Quixotin” in ng/mL as its own chart (for later imports)"), notes)
        self.assertTrue(notes.get("Shows “QXT serum” (new) under “Quixotin” (already here)"), notes)
        self.assertIs(notes.get("This export also brings 1 earlier change to what isn't here yet: 1 unit choice."), False, notes)

    def test_a_test_here_by_another_spelling_or_its_code(self):
        by = {"by": "rosalind", "at": 1770000000}
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + '2025-03-14,"Quixotin, Serum",5,mmol/L,\n'})
        saved(pid, an_export([visit(1, "Office visit")], labs=[{"name": "Glucose", "key": "loinc:2345-7", "loinc": "2345-7", "unit": "mg/dL", "panel": "", "n": 1, "pts": [["2026-01-04T09:00:00", 95, None, None]], "txt": []}]))
        rule = lambda test, unit, loinc="": {"test": test, "unit": unit, "loinc": loinc, "choice": "apart", "to_unit": "mg/dL", **by}   # noqa: E731
        labs = [{"name": n, "unit": "mmol/L", "panel": "", "n": 1, "pts": [["2026-01-05T09:00:00", 5, None, None]], "txt": []} for n in ("QXT serum", "GLX serum")]
        x = an_export([visit(2, "Another visit")], {"units": [rule("Quixotin Serum", "ng/mL"), rule("quixotin  serum", "mmol/L"), rule("Glucose [Mass/volume] in Serum", "mmol/L", "2345-7"), rule("Nowhere test", "mmol/L", "99999-9")],
                                                      "refiled": [{"key": None, "name": n, "unit": "mmol/L", "as": to} for n, to in (("QXT serum", "Quixotin Serum"), ("GLX serum", "Nowhere test"))]}, labs=labs)
        got = said(review(pid, added(pid, x)))
        for want in ("Keeps “Quixotin Serum” in ng/mL as its own chart (for later imports)", "Keeps “quixotin serum” in mmol/L as its own chart (already here)",
                     "Keeps “Glucose [Mass/volume] in Serum” in mmol/L as its own chart (for later imports)", "Shows “QXT serum” (new) under “Quixotin Serum” (already here)",
                     "This export also brings 2 earlier changes to what isn't here yet: 1 unit choice and 1 lab name."):
            self.assertIn(want, got)

    def test_what_changes_nothing_here_is_one_note(self):
        """An export into a profile that has none of what it changes: no line for each."""
        by, n = {"by": "rosalind", "at": 1770000000}, 9
        x = an_export([{"id": i, "k": "med", "t": "2026-01-05T09:00:00", "title": f"Ficti{chr(96 + i)}pril 5 mg tablet"} for i in range(1, n + 1)]
                      + [visit(100 + i, f"Visit {i}") for i in range(3)], {"edits": [self.edit("rename", f"fict:visit:{100 + i}", title="Check-up") for i in range(3)]},
                      supply=[{"med": f"ficti{chr(96 + i)}pril", "usual_days": 30, **by} for i in range(1, n + 1)])
        want = "This export also brings 12 earlier changes to what isn't here yet: 9 medications' supply settings and 3 corrections."
        pid = new_profile()
        jid = added(pid, x)
        r = review(pid, jid)
        self.assertEqual([y for y in said(r) if "supply" in y or "Check-up" in y], [want])
        self.assertEqual(add(pid, jid)["state"], "saved")
        # (and where one of them is here, that one is said)
        pid = new_profile()
        saved(pid, an_export([{"id": 1, "k": "med", "t": "2026-01-05T09:00:00", "title": "Fictiapril 5 mg tablet"}]))
        got = said(review(pid, added(pid, x)))
        self.assertEqual([y for y in got if "supply" in y or "Check-up" in y],
                         ["Changes the supply settings of a medication (usually 30 days and no reminder): “Fictiapril 5 mg tablet” (already here)",
                          "This export also brings 11 earlier changes to what isn't here yet: 8 medications' supply settings and 3 corrections."])

    def test_an_export_of_corrections_alone(self):
        """What changes only what's here already isn't nothing: it's said, and the button doesn't speak of new records."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        jid = added(pid, an_export([visit(1, "Office visit")], {"edits": [self.edit("hide", "fict:visit:1")]}))
        r = review(pid, jid)
        self.assertEqual((r["state"], r["headline"], r["button"], r["already"]),
                         ("review", "Changes to your records", "Make these changes", "1 is here already and won't be added again"))
        self.assertIn("Hides: “Office visit”, Feb 14, 2026 (already here)", said(r))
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
        self.assertEqual(got[0], "Hides: “Kept visit”, Feb 14, 2026 (already here)")
        self.assertEqual(got[1], "This export also brings 600 earlier changes to what isn't here yet: 600 hidden records.")
        self.assertLess(len(json.dumps(r)), 20_000)

    def test_a_result_moved(self):
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Ferritin,41,ng/mL,\n"})
        with database() as db:
            s = records.assemble(db, pid, raw=True)["labs"][0]
        key = crossmatch.result_key(s, 0)
        fix = {"edits": [{"action": "result_day", "key": key, "value": {"day": "2025-03-15", "days": 1, "was": {"t": s["pts"][0][0]}}, "at": 1, "by": "r"}]}
        r = review(pid, added(pid, an_export([], fix)))
        self.assertEqual(said(r)[0], "Moves to Mar 15, 2025: “Ferritin” 41 ng/mL, Mar 14, 2025 (already here)")


def damaged_line(pid):
    """A line of a medication's schedule that reminds and can't be read, here before the file."""
    with database() as db, dbm.transaction(db):
        db.execute("INSERT INTO med_reminders(profile_id, body, remind, created_by, created_name, created) VALUES(?, 'enc:made up', 1, ?, 'x', 1)", (pid, mode.person_id()))
        records._bump(db, pid)


class Meds(unittest.TestCase):
    """What a file changes about a medication already here is said first, each of it."""
    BY = {"by": "phone", "at": 1760000000}

    def here(self, *more, **kept):
        """A profile with a medication taken now, and 25 visits."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med"), *more, *(visit(i, f"Checkup {i}") for i in range(100, 125))], **kept))
        return pid

    def after(self, pid, files):
        """(the notes of the file's review that are open, and the counted one of what isn't here; the names of what's taken once it's added)."""
        jid = added(pid, files)
        r = review(pid, jid)
        out = add(pid, jid)
        self.assertEqual(out["state"], "saved", out)
        return [n["said"] for n in r["notes"] if n["open"] or n["said"].startswith("This export also brings ")], [m["name"] for m in self.page(pid)["now"]]

    def page(self, pid):
        return inside("GET", f"/api/profiles/{pid}/phone/medications").json()

    def renames(self):
        return {"edits": [{"action": "rename", "key": f"fict:visit:{i}", "value": {"title": f"Check-up {i}"}, **self.BY} for i in range(100, 125)]}

    def test_one_hidden_or_stopped_behind_many_changes(self):
        for body, want, now in (({"hidden": True}, "Hides the medication: “Fictipril 5 mg” (already here)", []),
                                ({"stop": "2026-12-01"}, "Changes a medication (its stop “2026-12-01”): “Fictipril 5 mg” (already here)", []),
                                ({"name": "Other"}, "Changes a medication (its name “Other”): “Fictipril 5 mg” (already here)", ["Other"])):
            with self.subTest(want):
                notes, names = self.after(self.here(), an_export([visit(900, "Flu shot")], self.renames(), medEntries=[{"key": "fictipril", **body, **self.BY}]))
                self.assertEqual((notes[0], names), (want, now))
                self.assertIn("And 5 more changes, 5 to records already here", notes[21:23])   # weakened: a line that it isn't taken now comes before it where the change is a stop

    def test_more_of_them_than_are_shown_of_other_changes(self):
        names = [f"Quix{chr(97 + i // 26)}{chr(97 + i % 26)}ol 5 mg" for i in range(60)]
        pid = self.here(*(visit(1000 + i, n, "2026-10-02", k="med") for i, n in enumerate(names)))
        notes, now = self.after(pid, an_export([], self.renames(), medEntries=[{"key": n.split()[0].lower(), "hidden": True, **self.BY} for n in names]))
        self.assertEqual((notes[:60], now), ([f"Hides the medication: “{n}” (already here)" for n in names], ["Fictipril 5 mg"]))

    def test_more_than_can_be_shown(self):
        was, phone_review.MEDS = phone_review.MEDS, 1
        self.addCleanup(setattr, phone_review, "MEDS", was)
        pid = self.here()
        jid = added(pid, an_export([], medEntries=[{"key": "fictipril", "note": "x", **self.BY}], supply=[{"med": "fictipril", "usual_days": 30, **self.BY}]))
        r = review(pid, jid)
        self.assertEqual((r["can_add"], r["said"], pressed(pid, jid).status_code), (False, phone_review.TOO_MANY_MEDS, 409))

    def test_the_schedule_of_one_made_part_of_another(self):
        """It stays with the name that goes, and that's said, unless it has ended; one renamed takes it along."""
        joins = {"action": "merge", "key": "fict:visit:2", "other": "fict:visit:1", "value": {}, **self.BY}
        renames = {"action": "rename", "key": "fict:visit:1", "value": {"title": "Newmed 5 mg"}, **self.BY}
        for fix, how, want in ((joins, {}, "The schedule of “Fictipril 5 mg” and its reminders stop."), (joins, {"on": False}, "The schedule of “Fictipril 5 mg” stops."),
                               (joins, {"until": "2026-10-03"}, None), (renames, {}, "What was set for “Fictipril 5 mg” will then be under “Newmed 5 mg”, which you already have: 1 tablet at 12:07 PM every day.")):
            with self.subTest(fix["action"], **how):
                pid = self.here(visit(2, "Newmed 5 mg", "2026-10-02", k="med"))
                for key in [m["key"] for m in self.page(pid)["now"]]:
                    r = inside("POST", f"/api/profiles/{pid}/phone/medications/{key}/schedule",
                               {"times": [{"at": "12:07", "amount": 1, "unit": "tablets"}], "days": list(med_reminders.DAYS), "from": "2026-10-01", "on": True, **how})
                    self.assertEqual(r.status_code, 201, r.body)
                notes, _ = self.after(pid, an_export([], {"edits": [fix]}))
                self.assertEqual([n for n in notes if "chedule of" in n or "was set for" in n], [want] if want else [], notes)

    def test_one_of_ones_own_by_its_strength(self):
        """Named as its page names it; the file's own of that name beside it as the file has it."""
        own = lambda n, strength: {"key": f"own:{n * 16}", "own": True, "name": "Vitamin Q", "strength": strength, "start": "2026-01-01", **self.BY}   # noqa: E731
        line_ = lambda n: {"med": f"own:{n * 16}", "name": "Vitamin Q", "times": ["12:00"], "days": list(med_reminders.DAYS), "from": "2026-11-01", "tz": "America/New_York", **self.BY}   # noqa: E731
        pid = new_profile()
        saved(pid, an_export([visit(1, "Checkup")], medEntries=[own("a", "1000 IU")]))
        self.assertEqual([m["name"] for m in self.page(pid)["now"]], ["Vitamin Q 1000 IU"])
        jid = added(pid, an_export([], medEntries=[own("b", "50 mcg")], reminders=[line_("a"), line_("b")]))
        notes = [n["said"] for n in review(pid, jid)["notes"]]
        self.assertIn("Adds to your “Vitamin Q 1000 IU”: 12:00 PM every day, from Nov 1, 2026 (reminders on)", notes)
        self.assertIn("The medication reminders it also adds are for “Vitamin Q 50 mcg”.", notes)
        self.assertFalse([n for n in notes if "“Vitamin Q”" in n], notes)

    def test_corrections_of_its_records(self):
        """Its listing hidden or renamed is a change of the medication too, and a year's fills of one name are one line."""
        fills = [visit(200 + i, "Fictipril 5 mg", f"2026-0{i}-03", k="rx") for i in range(1, 9)]
        hide = lambda *ids: {"edits": [{"action": "hide", "key": f"fict:visit:{i}", "value": {}, **self.BY} for i in ids]}   # noqa: E731
        notes, now = self.after(self.here(*fills), an_export([], {"edits": self.renames()["edits"] + hide(1, *range(201, 209))["edits"]}))
        self.assertEqual((notes[:2], now), (["Hides: “Fictipril 5 mg”, Oct 1, 2026 (already here), and 8 more like it", "“Fictipril 5 mg” won't be listed in your medications any more"], []))
        rename = {"edits": [*self.renames()["edits"], {"action": "rename", "key": "fict:visit:1", "value": {"title": "Fictipril 50 mg"}, **self.BY}]}
        notes, now = self.after(self.here(), an_export([], rename))
        self.assertEqual((notes[:2], now), (["Renames to “Fictipril 50 mg”: “Fictipril 5 mg”, Oct 1, 2026 (already here)",
                                             "“Fictipril 5 mg” will be called “Fictipril 50 mg”"], ["Fictipril 50 mg"]))

    def test_what_a_files_own_records_make_of_it(self):
        """A later listing that says it was stopped, without any correction: said all the same, of any file."""
        pid = self.here()
        data = {**json.loads(an_export([visit(2, "Fictipril 5 mg", "2026-11-01", k="med")])["data.json"]), "details": {"2": {"type": "med", "status": "Stopped"}}}
        notes, now = self.after(pid, {"README.txt": "Sanguity export:\n", "data.json": json.dumps(data)})
        self.assertEqual((notes[0], now), ("“Fictipril 5 mg” won't be among the medications you take now", []))

    def test_two_sets_of_directions(self):
        """A file that lists a medication here twice from one day, each with its own directions: both are said, one by one."""
        pid = self.here()
        twice = [visit(i, "Fictipril 5 mg", "2026-11-01", k="med") for i in (2, 3)]
        said_ = {str(i): {"type": "med", "status": "Active", "instructions": dose, "src": "Maple Grove Clinic"} for i, dose in ((2, "1 every morning"), (3, "2 at bedtime"))}
        data = {**json.loads(an_export(twice)["data.json"]), "details": said_}
        notes, now = self.after(pid, {"README.txt": "Sanguity export:\n", "data.json": json.dumps(data)})
        self.assertEqual((notes[0], len(now)), ("“Fictipril 5 mg” will say to take it so: “1 every morning”; also listed: “2 at bedtime”", 1))

    def test_beside_what_cant_be_read_or_shown(self):
        """A schedule line that can't be read, or a page that can't be built, that's here already takes nothing from what's said of
        a file."""
        data = {**json.loads(an_export([visit(2, "Fictipril 5 mg", "2026-11-01", k="med")])["data.json"]), "details": {"2": {"type": "med", "status": "Stopped"}}}
        for damaged in (True, False):
            with self.subTest(damaged=damaged), contextlib.ExitStack() as also:
                pid = self.here()
                if damaged:
                    damaged_line(pid)
                else:
                    also.enter_context(mock.patch.object(phone_try.phone_labs, "sound", side_effect=KeyError("x")))   # weakened: a page that fails with the file or without
                notes, now = self.after(pid, {"README.txt": "Sanguity export:\n", "data.json": json.dumps(data)})
                self.assertEqual((notes[:1], now), (["“Fictipril 5 mg” won't be among the medications you take now"], []))

    def test_doses_and_schedule_lines(self):
        dose = lambda t, **more: {"med": "fictipril", "name": "Anything", "t": t, "status": "taken", **self.BY, "at": 1760000000 + int(t[8:10]) * 100 + int(t[11:13]), **more}   # noqa: E731
        every = {"med": "fictipril", "days": list("mo tu we th fr sa su".split()), "from": "2026-11-01"}
        lines = [{**every, "times": ["12:00"], "amounts": [{"amount": 9, "unit": "tablets"}], "on": True, **self.BY},
                 {**every, "times": ["08:00"], "amounts": [{"amount": 1, "unit": "x at 8:00 PM"}], "on": False, "paused": False, "until": "2026-12-31", "by": "rosalind", "at": 1},
                 {**every, "times": [], "asneeded": True, "dose": {"amount": 2, "unit": "puffs"}, "paused": True, "by": "rosalind", "at": 2}]
        pid = self.here()
        days = [dose(f"2026-12-{d:02}T08:00", amount=2, unit="tablets") for d in range(1, 10)] + [dose("2026-12-24T09:30", amount=2, unit="tablets"), dose("2026-12-24T12:01")]
        notes, _ = self.after(pid, an_export([visit(900, "Flu shot")], self.renames(), doses=days, reminders=lines))
        self.assertEqual(notes[:4], ["Adds to your “Fictipril 5 mg”: 9 tablets at 12:00 PM every day, from Nov 1, 2026 (reminders on)",
                                     "Adds to your “Fictipril 5 mg”: 1 “x at 8:00 PM” at 8:00 AM every day, from Nov 1, 2026 until Dec 31, 2026 (reminders off)",
                                     "Adds to your “Fictipril 5 mg”: as needed, usually 2 puffs, from Nov 1, 2026 (paused)",
                                     "Adds to your “Fictipril 5 mg”: 10 logged doses (2 tablets), Dec 1, 2026 to Dec 24, 2026, 1 of them today at 9:30 AM"])
        self.assertIn("1 logged dose of this export can't be kept: it is dated later than now.", notes)
        self.assertNotIn("also adds", " ".join(notes))
        ever = [{**lines[0], "from": "0001-01-01", "until": "9999-12-31"}, {**lines[0], "at": 3, "times": ["13:00"], "from": "0001-01-01", "until": "2026-12-31"}]
        notes, _ = self.after(self.here(), an_export([visit(900, "Flu shot")], reminders=ever))
        self.assertEqual(notes[:2], ["Adds to your “Fictipril 5 mg”: 9 tablets at 12:00 PM every day (reminders on)", "Adds to your “Fictipril 5 mg”: 9 tablets at 1:00 PM every day until Dec 31, 2026 (reminders on)"])
        notes, _ = self.after(self.here(), an_export([], doses=[dose("2026-12-23T21:05"), {**dose("2026-12-23T21:05"), "med": "elsewhere"}]))
        self.assertEqual(notes, ["Adds to your “Fictipril 5 mg”: 1 logged dose, Dec 23, 2026 at 9:05 PM", "This export also adds 1 logged dose.", "The logged doses it also adds are for “elsewhere”."])

    def test_a_dose_logged_in_another_zone(self):
        """Said at its time here, with its time there: one of tomorrow's words in Tokyo is of today, and has come."""
        dose = lambda t, tz: {"med": "fictipril", "name": "Anything", "t": t, "tz": tz, "status": "taken", "by": "phone", "at": 1760000000}   # noqa: E731
        for t, tz, want in (("2026-12-25T01:30", "Asia/Tokyo", "Dec 24, 2026 at 10:30 AM (1:30 AM Tokyo time)"), ("2026-12-24T08:00", "Asia/Tokyo", "Dec 23, 2026 at 5:00 PM (8:00 AM Tokyo time)"),
                            ("2026-12-24T08:00", "America/Chicago", "Dec 24, 2026 at 8:00 AM"), ("2026-12-24T08:00", "", "Dec 24, 2026 at 8:00 AM")):
            with self.subTest(t=t, tz=tz):
                notes, _ = self.after(self.here(), an_export([], doses=[dose(t, tz)]))
                self.assertEqual(notes, [f"Adds to your “Fictipril 5 mg”: 1 logged dose, {want}",
                                         *(["The logged dose this export adds is from today, so a reminder of today may not come."] if want.startswith("Dec 24") else [])])

    def test_a_flight_between_the_review_and_adding(self):
        """The review is of the clock the phone has now: a dose of an hour ago in Chicago isn't one of tomorrow in Tokyo, and is added."""
        zone = lambda z: settings_put("dates.timeZone", z)   # noqa: E731
        self.addCleanup(zone, "America/Chicago")
        pid = self.here()
        jid = added(pid, an_export([], doses=[{"med": "fictipril", "name": "Anything", "t": "2026-12-24T11:00", "tz": "America/Chicago", "status": "taken", **self.BY}]))
        first = review(pid, jid)
        self.assertIn("Adds to your “Fictipril 5 mg”: 1 logged dose, Dec 24, 2026 at 11:00 AM", said(first))
        zone("Asia/Tokyo")
        now = review(pid, jid)
        self.assertIn("Adds to your “Fictipril 5 mg”: 1 logged dose, Dec 25, 2026 at 2:00 AM (11:00 AM Chicago time)", said(now))
        r = pressed(pid, jid, first["mark"])
        self.assertEqual(r.status_code, 409, "it's another review by now")
        self.assertEqual(add(pid, jid)["state"], "saved")
        with database() as db:
            self.assertEqual([d["t"] for d in med_log.listing(db, pid)], ["2026-12-24T11:00"])

    OTHEROL = {"action": "rename", "key": "fict:visit:1", "value": {"title": "Otherol 5 mg"}, **BY}

    def test_under_the_name_the_export_gives_it(self):
        """The export renames a medication here, and brings what's for it under the new name: said as fully as under the old."""
        key = "otherol"
        for med in (key, "fictipril"):
            with self.subTest(med):
                k = {"med": med, **self.BY}
                notes, now = self.after(self.here(), an_export([visit(900, "Flu shot")], {"edits": [*self.renames()["edits"], self.OTHEROL]},
                    reminders=[{**k, "times": ["12:00"], "amounts": [{"amount": 9, "unit": "tablets"}], "days": list("mo tu we th fr sa su".split()), "from": "2026-11-01", "on": True}],
                    doses=[{**k, "t": "2026-12-23T08:00", "status": "taken", "amount": 9, "unit": "tablets"}, {**k, "at": 1, "t": "2026-12-24T08:00", "status": "skipped"}],
                    supply=[{**k, "usual_days": 30, "counts": [{"day": "2026-12-01", "amount": 90, "unit": "tablets"}], "remind": True}],
                    journal=[{"id": 1, "kind": "side_effect", "t": "2026-12-20T10:00", "title": "Rash. All is well", "severity": 7, "med": "Otherol 5 mg" if med == key else "Fictipril 5 mg", **self.BY}]))
                name = "“Fictipril 5 mg”" + (", as “Otherol 5 mg”" if med == key else "")
                self.assertIn(f"Changes the supply settings of a medication (usually 30 days, 90 tablets left on Dec 1, 2026 and a reminder on): {name} (already here)", notes[:3])
                for line_ in (f"Adds to your {name}: 9 tablets at 12:00 PM, from Nov 1, 2026 (reminders on)",
                              f"Adds to your {name}: 2 logged doses (9 tablets and no amount), 1 of them skipped, Dec 23, 2026 to Dec 24, 2026, 1 of them today at 8:00 AM",
                              f"Adds to your {name}: the side effect “Rash. All is well”, 7 of 10, Dec 20, 2026"):
                    self.assertIn(line_.replace(" PM,", " PM every day,"), notes)
                self.assertNotIn("also adds", " ".join(notes))
                self.assertEqual(now, ["Otherol 5 mg"])

    def test_each_amount_is_said(self):
        doses = [{"med": "fictipril", **self.BY, "at": i, "t": f"2026-12-0{i}T08:00", "status": "taken", "amount": i, "unit": "tablets"} for i in range(1, 8)]
        notes, _ = self.after(self.here(), an_export([], doses=doses))
        self.assertEqual(notes, ["Adds to your “Fictipril 5 mg”: 5 logged doses (1 tablet, 2 tablets, 3 tablets, 4 tablets and 5 tablets), Dec 1, 2026 to Dec 5, 2026",
                                 "Adds to your “Fictipril 5 mg”: 2 logged doses (6 tablets and 7 tablets), Dec 6, 2026 to Dec 7, 2026"])

    def test_those_for_one_that_isnt_here_are_counted_with_its_name(self):
        k = lambda m, n: {"med": m, "by": "phone", "at": 1760000000 + n}   # noqa: E731
        notes, _ = self.after(self.here(), an_export([visit(2, "Newtol 5 mg", "2026-12-01", k="med")], self.renames(),
            doses=[{**k(m, n), "t": f"2026-12-23T0{n}:00", "status": "taken"} for n, m in enumerate(("newtol", "newtol", "fictipril 5mg"))],
            reminders=[{**k("fictipril 5mg", 1), "times": ["12:00"], "days": list("mo tu we th fr sa su".split()), "from": "2026-11-01"}],
            supply=[{**k("fictipril 5mg", 1), "usual_days": 30}], journal=[{"id": 1, "kind": "side_effect", "t": "2026-12-20T10:00", "title": "Rash", **k("Nothing here", 1)}]))
        for want in ("This export also brings 1 earlier change to what isn't here yet: 1 medication's supply settings.", "This export also adds 3 logged doses and 1 medication reminder.",
                     "The logged doses it also adds are for “Newtol 5 mg” and “fictipril 5mg”.", "The medication reminders it also adds are for “fictipril 5mg”.",
                     "The side effects among its journal entries are for “nothing here”."):
            self.assertIn(want, notes)
        many = [f"“{'a' * 78}{i}”" for i in range(9)]
        some = phone_review._listed("For ", many)
        self.assertEqual((max(map(len, some)) < phone_review.NOTE, [x for n in some for x in re.findall("“[^”]*”", n)]), (True, many))

    def test_whether_its_taken_now_is_always_said(self):
        """An export's change of a medication says one thing, and its own record of it ends it: both are said, also where the change could say it."""
        for body in ({"start": "2026-10-25"}, {"status": "active"}, {"stop": "2027-06-01"}, {"dose": "One daily"}, {"stop": "2026-12-01"}):
            with self.subTest(body):
                data = json.loads(an_export([visit(2, "Fictipril 5 mg", "2026-12-20", k="med")], medEntries=[{"key": "fictipril", **body, **self.BY}])["data.json"])
                data["details"] = {"2": {"type": "med", "status": "Stopped", "end": "2026-12-23"}}
                pid = self.here()
                had = len(self.page(pid)["now"])
                notes, now = self.after(pid, {"README.txt": "Sanguity export:\n", "data.json": json.dumps(data)})
                self.assertEqual("“Fictipril 5 mg” won't be among the medications you take now" in notes, len(now) < had, (notes, now))
                if "start" in body:
                    self.assertEqual(now, [])

    def test_what_it_comes_to_isnt_what_the_change_says(self):
        """A change says a name or a dose, and the records make it another: that's said too."""
        m = phone_review._Meds()
        m.told_of["a"] = {"name": "Other", "dose": "One daily"}
        was = {"a": {"name": "Mine", "called": "Mine", "now": True, "dose": "Two daily", "hidden": False}}
        m.compare(was, {"a": {"name": "Other", "called": "Other", "now": True, "dose": "One daily", "hidden": False}})
        self.assertEqual(m.told(), [])
        m.compare(was, {"a": {"name": "Another", "called": "Another", "now": True, "dose": "Nine daily", "hidden": False}})
        self.assertEqual(m.told(), ["“Mine” will be called “Another”", "“Mine” will say to take it so: “Nine daily”"])

    def test_doses_later_than_now(self):
        """Left out, at the save as at the review: none can be logged here before it's taken. Now is the person's."""
        pid, k = self.here(), {"med": "fictipril", "status": "taken", "slot": "23:58"}
        doses = [{**k, "t": t, "by": "phone", "at": 1760000000 + n} for n, t in enumerate(("2026-12-24T12:00", "2026-12-24T12:01", "2026-12-24T23:58", "2027-06-01T23:58"))]
        jid = added(pid, an_export([visit(900, "Flu shot")], doses=doses))
        self.assertIn("3 logged doses of this export can't be kept: they are dated later than now.", said(review(pid, jid)))
        stand("2026-12-25T18:00:00+00:00")   # (saved a day later: still as its review said)
        self.addCleanup(stand, NOW)
        r = add(pid, jid)
        self.assertIn("3 logged doses of this export were left out: dated later than now.", said(r))
        self.assertEqual([sealed(x["body"])["t"] for x in rows_of(pid)["med_doses"].values()], ["2026-12-24T12:00"])
        pid = self.here()
        r = review(pid, added(pid, an_export([], doses=[{**k, "t": "2027-06-01T23:58", **self.BY}])))
        self.assertEqual((r["state"], r["can_add"], said(r)), ("nothing", False, ["1 logged dose of this export can't be kept: it is dated later than now."]))

    def test_what_came_in_a_file_isnt_the_persons_own(self):
        """A dose and a schedule line of a file say so, whoever the file names; the person's own don't."""
        pid = self.here()
        line_ = {"med": "fictipril", "times": ["08:00"], "days": ["mo"], "from": "2026-11-01"}
        add(pid, added(pid, an_export([], doses=[{"med": "fictipril", "t": "2026-12-01T08:00", "status": "taken", **self.BY},
                                                 {"med": "fictipril", "t": "2026-12-02T08:00", "status": "taken", "slot": "08:00", "by": "Dr. “Quix”", "at": 5}],
                                       reminders=[{**line_, **self.BY}])))
        key = self.page(pid)["now"][0]["key"]
        at = f"/api/profiles/{pid}/phone/medications/{key}"
        self.assertEqual(inside("POST", at + "/schedule", {"times": [{"at": "09:00", "amount": 1, "unit": "tablets"}], "days": ["mo"], "from": "2026-11-01", "on": True}).status_code, 201)
        dose = inside("GET", at).json()["log"]["dose"]
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": dose["id"], "state": "taken", "seen": dose["seen"]}).status_code, 201)
        page = inside("GET", at).json()
        self.assertEqual([x["from_said"] for x in page["log"]["rows"]], [None, "From a file, by “Dr. Quix” · scheduled at 8:00\u00a0AM", "From a file"])
        self.assertEqual([x["from_said"] for x in page["schedule"]], ["From a file", None])
        self.assertEqual([x["from_said"] for x in inside("GET", at + "/schedule").json()["lines"]], ["From a file", None])


GROUP = {"visit": "Visits", "stay": "Visits", "contact": "Calls and chart activity", "procedure": "Procedures", "imaging": "Imaging and other reports",
         "study": "Imaging and other reports", "message": "Messages", "appt_msg": "Messages", "auto_msg": "Messages", "letter": "Letters and notes",
         "document": "Letters and notes", "med": "Medications", "rx": "Pharmacy fills", "immunization": "Vaccines"}
LATER = {"claim": ("claim", "claims"), "milestones": ("other record", "other records"), "exercise": ("workout", "workouts"), "journal": ("journal entry", "journal entries"), "med_doses": ("logged dose", "logged doses"),
         "med_reminders": ("medication reminder", "medication reminders"), "cost_plans": ("plan year", "plan years"), "cost_bills": ("bill", "bills"),
         "insurance_plans": ("insurance plan", "insurance plans"), "followups": ("follow-up", "follow-ups"), "records_requests": ("records request", "records requests"),
         "claim_appeals": ("appeal", "appeals"), "doc_tags": ("document tag", "document tags"), "doc_rules": ("document rule", "document rules"),
         "journal_photos": ("photo", "photos"), "outOfPocket.payments": ("payment", "payments"),
         "upcoming": ("appointment", "appointments"), "familyHistory": ("family history entry", "family history entries"), "clinicWeights": ("weight", "weights"),
         "own med": ("medication of your own", "medications of your own"), "own relative": ("family history entry of your own", "family history entries of your own"),
         "shared prep": ("visit prep item", "visit prep items"), "own prep": ("visit prep note of your own", "visit prep notes of your own"),
         "visit_preps": ("appointment's visit prep with no items", "appointments' visit preps with no items")}
CHANGES = ("edits", "same_results", "look_marks", "cost_marks", "labmaps", "unit_choices", "csv_maps", "med_supply", "doc_catalog", "doc_links")
ELSEWHERE = {"events", "series", "results", "imports", "jobs", "uploads", "activity", "documents", "labmap_changes", "settings"}   # looked at another way, or its book-keeping


def rows_of(pid):
    """{table: {id: row}} of every table with something of the profile's: one a later version adds is found here too."""
    with database() as db:
        out = {}
        for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = [c[1] for c in db.execute(f"PRAGMA table_info({t})")]
            if "profile_id" in cols:
                out[t] = {r[0]: dict(r) for r in db.execute(f"SELECT rowid AS rowid_, * FROM {t} WHERE profile_id=?", (pid,))}
        return out


def sealed(text):
    return json.loads(phone_review.crypto.dec(text))


class Promise(unittest.TestCase):
    """What adding changes is what the review said, no less and no more."""
    maxDiff = None

    def kept(self, pid, files):
        """Read, add, and compare; the review as it was before Add."""
        jid = added(pid, files)
        self.assertNotEqual(review(pid, jid)["state"], "failed", review(pid, jid)["said"])
        for _ in range(4):
            before, r = rows_of(pid), review(pid, jid)
            with database() as db:
                had = records.assemble(db, pid) or {}
            if r["state"] != "review":
                self.assertEqual(rows_of(pid), before)
                return r
            if opened := {a["id"]: [o["value"] for o in a["options"]] if a["many"] else a["options"][0]["value"] for a in r["asks"] if a["must"] and a["picked"] is None}:
                r = answer(pid, jid, opened).json()
            r["button_"], after = r["button"], add(pid, jid)
            if after["state"] != "review":
                break
        self.assertEqual(after["state"], "saved", after)
        self.compare(pid, jid, r, before, had)
        again = review(pid, added(pid, files))
        if again["headline"] == "Nothing new" or (again["button"] or "").startswith("Read"):   # (a payments file asks as it did)
            return r
        self.assertIn(again["state"], ("nothing", "review"))
        if again["state"] == "review":   # nothing is new, but a report a result here can have twice
            self.assertEqual(again["groups"], [], again)
        return r

    def compare(self, pid, jid, r, before, had):
        after, new = rows_of(pid), {}
        for t, rows in after.items():
            new[t] = [x for i, x in rows.items() if i not in before[t]]
            gone = [i for i in before[t] if i not in rows]
            changed = [i for i in before[t] if i in rows and rows[i] != before[t][i]]
            if t not in ELSEWHERE:
                self.assertEqual((gone, changed), ([], []), f"{t}: a row here changed with nothing said")
        with database() as db:
            now, job = records.assemble(db, pid) or {}, jobs.get(db, pid, jid, mode.person_id())
        text = " ".join([r["later"] or "", *(n["said"] for n in r["notes"] if not n["read"])])
        groups, later = collections.Counter(), collections.Counter()
        events = [{**sealed(x["body"]), "id": x["rowid_"]} for x in new["events"]]
        encounters.tidy(events, {})
        for e in events:
            if not e.get("hidden") and e["k"] not in ("lab", "labitem"):
                (groups if e["k"] in GROUP else later)[GROUP.get(e["k"], e["k"])] += 1
        series = {x["rowid_"]: sealed(x["body"]) for x in new["series"]}
        for x in new["results"]:
            groups["Vital signs" if series[x["series_id"]].get("panel") == "Vitals" else "Lab results"] += 1
        for s in series.values():
            groups["Vital signs" if s.get("panel") == "Vitals" else "Lab results"] += len(s.get("txt") or [])
        for x in new["imports"]:
            for name, items in preview._meta_lists(sealed(x["meta"])).items() if x["meta"] else ():
                if name == "problems":
                    groups["Allergies"] += sum(p.get("type") == "Allergy" for p in items)
                    groups["Conditions"] += sum(p.get("type") != "Allergy" for p in items)
                else:
                    later[name] += len(items)
        counts = job["counts"]
        self.assertEqual({g["name"]: g["n"] for g in r["groups"]}, {k: n for k, n in groups.items() if n})
        for t, rows in new.items():
            own = "own med" if t == "med_entries" else "own relative" if t == "family_entries" else None
            if own:
                later[own] += sum(bool(sealed(x["body"]).get("own")) for x in rows)
            elif t == "visit_prep_items":
                later["own prep"] += sum(x["private_to"] is not None for x in rows)
                later["shared prep"] += sum(x["private_to"] is None for x in rows)
            elif t == "visit_preps":   # (one with items is told by them)
                later[t] += sum(x["rowid_"] not in {i["prep_id"] for i in new["visit_prep_items"]} for x in rows)
            elif t in LATER:
                later[t] += len(rows)
            elif rows and t not in ELSEWHERE:
                self.assertIn(t, CHANGES, "a table the review knows nothing of")
        each = sum(n["said"].startswith("Adds to your ") and "logged dose" not in n["said"] for n in r["notes"])   # a schedule line of a medication here: named, not counted
        self.assertLessEqual(each, later["med_reminders"])
        later["med_reminders"] -= each
        for k, n in later.items():
            if n:
                self.assertRegex(text, rf"(?<![\d,]){n:,} {LATER[k][n != 1]}\b")
        said_ = sum(int(n.replace(",", "")) for n in re.findall(r"(\d[\d,]*) \w", r["later"] or ""))
        watch = sum(counts.get(k, 0) for k in ("watch_days", "workouts", "ecgs", "rhythm", "glucose_readings", "cgm_days", "heights", "cycle", "bp_readings", "temp_readings"))
        shown = {"med_doses", "med_reminders", "own med"}   # (in a note: they have a screen)
        self.assertEqual(said_, watch + sum(n for k, n in later.items() if k not in shown and not (k == "exercise" and counts.get("workouts"))), r["later"])
        head = re.match(r"([\d,]+) new record", r["headline"])
        if head and "may be the same" not in text:
            self.assertEqual(r["button_"], f"Add {head[1]} record" + ("s" if head[1] != "1" else ""))
        # each change to a record: a line for each, and for each record a rule for later files moves as well
        lines = [n["said"] for n in r["notes"] if re.search(r"\((?:[\d,]+ records? )?(?:already here|new|not in these records|for later imports)|something you added|of your own$", n["said"])]
        made = [x for t in CHANGES for x in new[t] if not x.get("import_id")] + [x for t in ("med_entries", "family_entries") for x in new[t] if not sealed(x["body"]).get("own")]
        ids = {x["rowid_"] for x in new["edits"] if x["action"] == edits.RULE}
        old = {e["id"] for e in had.get("events") or []}
        ruled = sum(len(old & set(e["ids"])) for e in now.get("edits") or [] if e["id"] in ids)
        refiled = sum(len(sealed(x["value"])["series"]) for x in new["labmap_changes"])
        fresh = sum(int(n.replace(",", "")) for x in r["notes"] for n in re.findall(r"^This export also brings ([\d,]+) earlier change", x["said"]))   # (of nothing that's here)
        self.assertEqual(len(lines) + fresh, len(made) + ruled + refiled, lines)
        # and each record that was here and reads otherwise now is named in one, as it was
        shows = {e["id"]: (e.get("k"), e.get("title"), e.get("t")) for e in now.get("events") or []}
        for e in had.get("events") or []:
            if shows.get(e["id"]) != (e.get("k"), e.get("title"), e.get("t")):
                self.assertTrue(any(f"“{e['title']}”, " in x and "(already here)" in x for x in lines), (e["title"], lines))
        for x in had.get("familyHistory") or []:
            if family.entry_key(x) not in {family.entry_key(y) for y in now.get("familyHistory") or []}:
                self.assertTrue(any(x["relation"] in y and "(already here)" in y for y in lines), lines)

    def test_a_sample_of_every_importer(self):
        done = 0
        for top in sorted(glob.glob(os.path.join(FIXTURES, "importers", "*", "*"))):
            if os.path.isdir(top) and "__pycache__" not in top:
                with self.subTest(os.path.relpath(top, FIXTURES)):
                    r = self.kept(new_profile(), folder(os.path.relpath(top, FIXTURES)))
                    done += r["state"] == "review"
        self.assertGreater(done, 25)

    BASE = {"familyHistory": [{"relation": "Mother", "name": "Ann", "conditions": [{"name": "Asthma"}], "key": "fict:fam:1"},
                              {"relation": "Father", "conditions": [{"name": "Gout"}], "key": "fict:fam:2"}],
            "labs": [{"name": "Quixotin", "unit": "ng/mL", "key": "fict:s:1", "pts": [["2025-03-14T09:00:00", 12, None, None, "", "12", ""], ["2025-04-14T09:00:00", 13, None, None, "", "13", ""]]},
                     {"name": "Plumbine", "unit": "ng/mL", "key": "fict:s:2", "pts": [["2025-03-14T09:00:00", 4, None, None, "", "4", ""]]}]}

    def one_here(self):
        """A profile with a record of each kind a change can be of."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Infusion"), visit(2, "Infusion", "2026-03-14"), visit(3, "Office visit", "2026-01-05"), visit(4, "Eye exam", "2026-01-06"),
                              visit(5, "Hospital stay", "2026-01-07", k="stay"), visit(6, "Scan", "2026-01-08", k="document"), visit(7, "Atorvastatin 20 mg tablet", "2025-01-08", k="med"),
                              visit(8, "Skin check", "2026-01-09"), visit(9, "Eye check", "2026-01-09"), visit(10, "Claimed", "2026-01-10", k="claim")], **self.BASE))
        return pid

    def test_an_export_with_one_of_everything(self):
        pid = self.one_here()
        with database() as db:
            s = next(x for x in records.assemble(db, pid, raw=True)["labs"] if x["name"] == "Quixotin")
        first, second = (crossmatch.result_key(s, i) for i in range(2))
        by, was = {"at": 1770000000, "by": "rosalind"}, {"was": {"k": "visit", "t": "2020-01-01", "title": "A lie about it"}}
        v = lambda n: f"fict:visit:{n}"   # noqa: E731
        fix = {"edits": [{"action": "kind_rule", "key": "rule:1", "value": {"from": "visit", "k": "procedure", "title": "Infusion", "source": "upload|sanguity"}, "moved": [v(1), v(20)], **by},
                         {"action": "rename", "key": v(3), "value": {"title": "Check-up", **was}, **by},
                         {"action": "hide", "key": v(4), "value": was, **by}, {"action": "date", "key": v(8), "value": {"t": "2026-01-11T10:00:00", **was}, **by},
                         {"action": "not_stay", "key": v(5), "value": {"title": "Overdose, brought in by police", **was}, **by},
                         {"action": "merge", "key": v(9), "other": v(8), "value": was, **by},
                         {"action": "result_day", "key": first, "value": {"day": "2025-03-15", "days": 1, "was": {"t": "2025-03-14T09:00:00"}}, **by}],
               "same": [{"a": first, "b": second, "same": False, "value": {}, **by}], "marks": [{"key": v(10), "value": {"hsa": "HSA"}, **by}],
               "labmaps": [{"importer": "csv", "name": "HGB x", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True, **by}],
               "refiled": [{"key": "fict:s:2", "name": "Plumbine", "unit": "ng/mL", "as": "Lead"}],
               "look": [{"kind": "not_same_visit", "of": "event", "key": v(3), "other": v(4), "value": {"batch": "0123456789abcdef", "n": 1}, **by}],
               "columns": [{"headers": ["When", "What", "How much", "Of"], "columns": {"0": "date", "1": "test", "2": "value", "3": "unit"}, **by}],
               "units": [{"test": "Quixotin", "unit": "ng/mL", "loinc": "", "choice": "apart", "to_unit": "mmol/L", **by}]}
        with database() as db:
            mother = next(family.entry_key(x) for x in records.assemble(db, pid)["familyHistory"] if x["relation"] == "Mother")
        prep = {"kind": "question", "text": "A fictional question?", "at": 1770000000, "by": "rosalind"}
        more = {"journal": [{"id": 1, "kind": "note", "t": "2026-01-01T10:00", "title": "Kept", "note": "Fictional", "photos": [{"file": "journal/photos/1.jpg"}], **by}],
                "doses": [{"med": "atorvastatin", "t": "2026-01-01T08:00", "status": "taken", **by}],
                "reminders": [{"med": "atorvastatin", "times": ["08:00"], "days": ["mo"], "from": "2026-01-01", **by}],
                "medEntries": [{"key": "atorvastatin", "dose": "Half a tablet", **by}, {"key": "own:0123456789abcdef", "own": True, "name": "Fictin", "start": "2026-01-01", **by}],
                "supply": [{"med": "atorvastatin", "usual_days": 30, **by}],
                "costPlans": [{"start": "2026-01-01", "deductible": 500, "oop": 2000}], "costBills": [{"service": "2026-01-01", "provider": "Fict Clinic", "amount": 20}],
                "familyEntries": [{"key": mother, "hidden": True, **by}, {"key": "own:0123456789abcdef", "own": True, "relation": "Sister", "conditions": [{"name": "Asthma"}], **by}],
                "insurance": [{"name": "Fict Plan", "member": "F1", **by}], "followups": [{"id": 1, "text": "Call back", **by}],
                "requests": [{"id": 1, "to": "Fict Clinic", "what": "Notes", "sent": "2026-01-01", **by}], "appeals": [{"id": 1, "claim": v(10), "care": "after", **by}],
                "prep": [{"appt": None, "items": [{**prep, "id": 1}]}],
                "docCatalog": [{"key": v(6), "kind": "report", "note": "Read “this” first", "tags": ["Eyes"], **by}], "docTags": [{"name": "Eyes", "colour": 1}],
                "docLinks": [{"doc": v(6), "rec": {"type": "event", "key": v(3)}, "state": "linked"}, {"doc": v(6), "rec": {"type": "journal", "id": 99}, "state": "linked"}],
                "docRules": [{"match": "any", "field": "text", "words": "retina", "tags": ["Eyes"]}]}
        self.assertEqual(set(more) | set(fix), set(export.check_parts({})) - {"prepLeft"}, "a part of an export this doesn't have")
        files = {**an_export([visit(20, "Infusion", "2026-05-01"), visit(21, "New visit", "2026-05-02")], fix, clinicWeights=[["2026-05-01T09:00:00", 150.0, "Fict Clinic"]], **more),
                 export.ONLY_ME: json.dumps([{"appt_ident": None, "items": [{**prep, "id": 2, "text": "One?"}, {**prep, "id": 3, "text": "Two?"}]}])}
        now, phone_review.CORRECTIONS = phone_review.CORRECTIONS, 100   # each line there is, not the first ones
        self.addCleanup(setattr, phone_review, "CORRECTIONS", now)
        r = self.kept(pid, files)
        got = said(r)
        for line in ("Moves to Procedures, now and in later files: every “Infusion” from one source (2 records already here, 1 new)",
                     "Moves to Procedures: “Infusion”, Mar 14, 2026 (already here)",
                     "Says it wasn't a hospital stay and renames it to “Overdose, brought in by police”: “Hospital stay”, Jan 7, 2026 (already here)",
                     "Hides from the family history: “Mother (Ann)” (already here)", "Shows “Plumbine” under “Lead” (already here)",
                     "Changes a medication (how it's taken “Half a tablet”): “Atorvastatin 20 mg tablet” (already here)",
                     "Changes a document's details (Kind “Report”, a note “Read this first” and tagged “Eyes”): “Scan”, Jan 8, 2026 (already here)",
                     "1 document link of this export can't be kept: what they link to isn't in it.",
                     "1 photo of this export can't be kept: the export doesn't hold them."):
            self.assertIn(line, got)
        self.assertIn("2 visit prep notes of your own", r["later"])
        self.assertNotIn("stay as they are", " ".join(got))
        self.assertRegex(r["later"], r"\d weights?\b")

    def test_a_rule_whose_records_come_from_elsewhere(self):
        """An export's records come back under another source than its rule's: those it moved are moved one by one."""
        pid = self.one_here()
        rule = {"action": "kind_rule", "key": "rule:1", "value": {"from": "visit", "k": "procedure", "title": "Infusion", "source": "upload|epic-mychart"},
                "moved": ["fict:visit:1", "fict:visit:2"], "at": 1770000000, "by": "rosalind"}
        r = self.kept(pid, an_export([visit(1, "Infusion"), visit(2, "Infusion", "2026-03-14")], {"edits": [rule]}))
        self.assertEqual(said(r)[:3], ["Moves to Procedures, now and in later files: every “Infusion” from one source (2 records already here, 0 new)",
                                       "Moves to Procedures: “Infusion”, Feb 14, 2026 (already here)", "Moves to Procedures: “Infusion”, Mar 14, 2026 (already here)"])

    def test_two_changes_of_one_record(self):
        pid = self.one_here()
        two = [{"action": "rename", "key": "fict:visit:3", "value": {"title": t, **more}, "at": 1770000000, "by": "r"} for t, more in (("Check-up", {"holds": ["a"]}), ("Overdose", {}))]
        r = self.kept(pid, an_export([], {"edits": [*two, two[1]]}))
        self.assertEqual(said(r), ["Renames to “Overdose”: “Office visit”, Jan 5, 2026 (already here)",
                                   "This export also brings 1 earlier change to what isn't here yet: 1 correction."])   # (it held what no visit does)

    def test_a_stay_that_wasnt_one_and_its_new_name(self):
        pid = self.one_here()
        fix = [{"action": "not_stay", "key": "fict:visit:5", "value": {"title": "Overdose, brought in by police"}, "at": 1, "by": "r"}]
        r = self.kept(pid, an_export([], {"edits": fix}))
        self.assertEqual(said(r), ["Says it wasn't a hospital stay and renames it to “Overdose, brought in by police”: “Hospital stay”, Jan 7, 2026 (already here)"])

    def test_a_relative_hidden(self):
        pid = self.one_here()
        with database() as db:
            key = next(family.entry_key(x) for x in records.assemble(db, pid)["familyHistory"] if x["relation"] == "Mother")
        r = self.kept(pid, an_export([], familyEntries=[{"key": key, "hidden": True, "at": 1, "by": "r"}]))
        self.assertEqual((r["button"], said(r)), ("Make these changes", ["Hides from the family history: “Mother (Ann)” (already here)"]))

    def test_a_name_cant_pass_for_the_apps_words(self):
        pid = self.one_here()
        fix = [{"action": "rename", "key": "fict:visit:3", "value": {"title": "A” and nothing else is changed “B"}, "at": 1, "by": "r"},
               {"action": "hide", "key": "fict:visit:77", "value": {"was": {"k": "visit", "t": "2020-01-01", "title": "Nothing is changed (already here)"}}, "at": 1, "by": "r"}]
        r = self.kept(pid, an_export([], {"edits": fix}))
        self.assertEqual(said(r), ["Renames to “A and nothing else is changed B”: “Office visit”, Jan 5, 2026 (already here)",
                                   "This export also brings 1 earlier change to what isn't here yet: 1 hidden record."])

    def test_more_than_a_profile_keeps(self):
        """What can't be put back is said at the review, with nothing to press."""
        pid = self.one_here()
        fix = {"insurance": [{"name": f"Plan {i}", "member": "1"} for i in range(200)]}
        r = review(pid, added(pid, an_export([visit(50, "New visit")], **fix)))
        self.assertEqual((r["state"], r["can_add"]), ("review", False))
        self.assertIn("insurance plans would make more than", r["said"])

    def test_a_prep_with_no_items(self):
        """An appointment's visit prep is put back beside the rest, though nothing was written in it."""
        pid = new_profile()
        appt = {"ident": "k:fict:appt:1", "title": "Eye exam", "t": "2026-12-30T10:00:00"}
        more = {"prep": [{"appt": appt, "items": []}], "followups": [{"id": 1, "text": "Call back", "at": 1770000000, "by": "rosalind"}]}
        r = self.kept(pid, an_export([visit(1, "Office visit")], **more))
        self.assertEqual(len(rows_of(pid)["visit_preps"]), 1)
        self.assertEqual(r["later"], "Also in the file, and kept, but this version can't show it: 1 follow-up, 1 appointment's visit prep with no items.")
        r = self.kept(new := new_profile(), an_export([visit(1, "Office visit")], prep=more["prep"]))   # nothing beside it: not put back, nor said
        self.assertEqual((r["later"], rows_of(new)["visit_preps"]), (None, {}))

    def test_what_undo_leaves_is_said_once_its_saved(self):
        """Each part of an export by itself, and an item of the person's own: undoing its import takes it back, so nothing is said to stay."""
        by, appt = {"at": 1770000000, "by": "rosalind"}, {"ident": "k:fict:appt:1", "title": "Eye exam", "t": "2026-12-30T10:00:00"}
        item = {"kind": "question", "text": "One?", **by}
        note = {"id": 1, "kind": "note", "t": "2026-01-01T10:00", "title": "Kept", "note": "Fictional", **by}
        for more, beside in (
                ({"journal": [note]}, {}),
                ({"followups": [{"id": 1, "text": "Call back", **by}], "prep": [{"appt": appt, "items": []}]}, {}),
                ({"prep": [{"appt": appt, "items": [item]}]}, {}),
                ({"docRules": [{"match": "any", "field": "text", "words": "retina", "tags": ["Eyes"]}]}, {}),
                ({}, {export.ONLY_ME: json.dumps([{"appt_ident": None, "items": [item]}])}),
                ({"corrections": {"edits": [{"action": "hide", "key": "fict:visit:3", "value": {}, **by}]}}, {}),
                ({}, {})):
            with self.subTest(list(more) or list(beside)):
                pid = self.one_here()
                before = rows_of(pid)
                jid = added(pid, {**an_export([visit(50, "New visit")], **more), **beside})
                self.assertIsNone(review(pid, jid)["stays"], "it isn't saved yet")
                r = add(pid, jid)
                self.assertIsNone(r["stays"])
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{r['import']}/undo").status_code, 200)
                kept = {t for t, rows in rows_of(pid).items() if set(rows) - set(before[t])} - {"jobs", "uploads", "activity", "import_undos"}
                self.assertEqual(kept, set())

    def test_own_notes_alone_have_an_import_to_undo(self):
        pid = new_profile()
        r = add(pid, added(pid, self.own("One?", "Two?")))
        self.assertEqual((r["state"], r["stays"]), ("saved", None))
        (entry,) = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
        self.assertEqual((entry["id"], entry["note"]), (r["import"], r["stays"]))
        undone = inside("POST", f"/api/profiles/{pid}/imports/{r['import']}/undo")
        self.assertEqual((undone.status_code, undone.json()["note"]), (200, r["stays"]))
        now = rows_of(pid)
        self.assertEqual((now["visit_prep_items"], now["imports"]), ({}, {}))

    def test_an_empty_prep_beside_what_is_here(self):
        """An export whose one new part is an appointment's visit prep with no items: said, saved, and with an import to undo."""
        pid = new_profile()
        more = {"followups": [{"id": 1, "text": "Call back", "at": 1770000000, "by": "rosalind"}]}
        saved(pid, an_export([visit(1, "Office visit")], **more))
        prep = [{"appt": {"ident": "k:fict:appt:1", "title": "Eye exam", "t": "2026-12-30T10:00:00"}, "items": []}]
        r = add(pid, added(pid, an_export([visit(1, "Office visit")], prep=prep, **more)))
        self.assertEqual((r["state"], r["later"]), ("saved", "Saved, but not shown in this version: 1 appointment's visit prep with no items"))
        self.assertIsNotNone(r["import"])

    def test_one_joined_as_chosen_before(self):
        """A merge the profile has already joins what a file adds with another record, of the file or here: that's said too."""
        merge = lambda a, b: {"action": "merge", "key": f"fict:visit:{a}", "other": f"fict:visit:{b}", "value": {}, "at": 1, "by": "r"}   # noqa: E731
        both, day = [visit(40, "Office visit", "2026-05-01"), visit(41, "Office visit", "2026-05-02")], "2026-05-03"
        for name, here, new, want in (("two of the file's", [], [*both, visit(42, "Eye exam", day)], "1 of these will be joined with another record, as you chose before."),
                                      ("into one here", both[:1], [both[1], visit(42, "Eye exam", day)], "1 of these will be joined with another record, as you chose before."),
                                      ("one here into it", both[1:], [both[0], visit(42, "Eye exam", day)], "1 of these will be joined with another record, as you chose before."),
                                      ("neither", both, [visit(42, "Eye exam", day)], None)):
            with self.subTest(name):
                pid = new_profile()
                saved(pid, an_export([visit(1, "Infusion"), *here], {"edits": [merge(40, 41), merge(1, 99)]}))
                shown = lambda: len(self.shown(pid))   # noqa: E731
                before, jid = shown(), added(pid, an_export(new))
                r = review(pid, jid)
                self.assertEqual((r["headline"], [x for x in said(r) if "as you chose" in x]), (f"{len(new)} new record" + "s" * (len(new) > 1), [want] if want else []))
                add(pid, jid)
                self.assertEqual(shown() - before, len(new) - bool(want))

    def test_each_joined_record_is_said_once(self):
        """However many a new one takes in, and whatever a record's own details say of merges."""
        merge = lambda a, b: {"action": "merge", "key": f"fict:visit:{a}", "other": f"fict:visit:{b}", "value": {}, "at": 1, "by": "r"}   # noqa: E731
        said_ = lambda n: [f"{n} of these will be joined with {'another record' if n == 1 else 'other records'}, as you chose before."]   # noqa: E731
        two, new = [visit(40, "Office visit", "2026-05-01"), visit(41, "Office visit", "2026-05-02")], [visit(42, "Eye exam", "2026-05-03"), visit(43, "Drip", "2026-05-04")]
        for name, merges, n in (("two here into a new one", [(42, 40), (42, 41)], 1), ("one here into a new one, that into another", [(42, 40), (43, 42)], 2),
                                ("a new one between two here", [(42, 40), (41, 42)], 1), ("both new into one here", [(40, 42), (40, 43)], 2)):
            with self.subTest(name):
                pid = new_profile()
                saved(pid, an_export(two, {"edits": [merge(*m) for m in merges]}))
                self.assertEqual([x for x in said(review(pid, added(pid, an_export(new)))) if "as you chose" in x], said_(n))
        for merged in ([{}], ["x"], [None], [{"imp": 3}], [{"imp": "new"}]):
            for a, b, on in ((42, 43, (42, 43)), (42, 43, (43,)), (42, 43, (42,)), (42, 40, (42,)), (40, 42, (42,))):
                with self.subTest(merged=merged, merge=(a, b), on=on):
                    pid = new_profile()
                    saved(pid, an_export(two, {"edits": [merge(a, b)]}))
                    details = {str(i): {"type": "visit", "merged": merged} for i in on}
                    r = review(pid, added(pid, an_export(new, details=details)))
                    self.assertEqual((r["state"], [x for x in said(r) if "as you chose" in x]), ("review", said_(1)))

    def test_a_lab_day_joined_isnt_said_to_be_hidden(self):
        edit = lambda a, i, **more: {"action": a, "key": f"fict:visit:{i}", "value": {}, "at": 1, "by": "r", **more}   # noqa: E731
        day = lambda i: visit(i, f"Lab day {i}", f"2026-05-{i - 39:02}", k="lab")   # noqa: E731
        for fix, words in ((edit("merge", 40, other="fict:visit:41"), "joined with another record"), (edit("hide", 41), "hidden")):
            with self.subTest(words):
                pid = new_profile()
                saved(pid, an_export([visit(1, "Infusion")], {"edits": [fix]}))
                r = review(pid, added(pid, an_export([day(40), day(41)])))
                self.assertEqual((r["headline"], [x for x in said(r) if "as you chose" in x]), ("2 new records", [f"1 of these will be {words}, as you chose before."]))

    def shown(self, pid):
        with database() as db:
            return records.assemble(db, pid)["events"]

    def test_only_a_refusal_of_restores_own_is_said(self):
        for error, state, words in ((ValueError("invalid literal for int(): 'Ann Fictional'"), "failed", "Something went wrong while reading these files. Nothing was saved."),
                                    (costplan.PlanError("A profile keeps at most 40 plan years."), "review", "A profile keeps at most 40 plan years.")):
            with self.subTest(state), mock.patch.object(export, "restore", side_effect=error):   # weakened: no file is known to make restore fail otherwise than by a refusal, so the failure is put there by hand
                pid = new_profile()
                r = review(pid, added(pid, an_export([visit(1, "Office visit")], followups=[{"id": 1, "text": "Call back"}])))
                self.assertEqual((r["state"], r["said"], r["can_add"]), (state, words, False))

    def test_what_was_chosen_before_is_said_of_whats_new(self):
        """A correction or a rule the profile has already changes what a file adds, as the engine applies it once it's saved."""
        pid = self.one_here()
        rule = {"action": "kind_rule", "key": "rule:1", "value": {"from": "visit", "k": "procedure", "title": "Infusion", "source": "upload|sanguity"}, "moved": [], "at": 1, "by": "r"}
        fix = [rule, *({"action": a, "key": f"fict:visit:{n}", "value": v, "at": 1, "by": "r"}
                       for a, n, v in (("hide", 30, {}), ("rename", 31, {"title": "Infusion"}), ("kind", 32, {"k": "letter"}), ("hide", 99, {})))]
        saved(pid, an_export([], {"edits": fix}))
        events = [visit(30, "Office visit", "2026-05-01"), visit(31, "Drip", "2026-05-02"), visit(32, "Infusion", "2026-05-03"), visit(33, "Infusion", "2026-05-04"), visit(34, "Eye exam", "2026-05-05")]
        jid = added(pid, an_export(events))
        r = review(pid, jid)
        self.assertEqual((r["headline"], sorted(said(r))), ("5 new records", [
            "1 of these goes to Letters, as you chose before.", "1 of these will be hidden, as you chose before.", "2 of these go to Procedures, as you chose before."]))
        with database() as db:
            before = {e["id"] for e in records.assemble(db, pid)["events"]}
        add(pid, jid)
        with database() as db:
            new = [e["k"] for e in records.assemble(db, pid)["events"] if e["id"] not in before]
        self.assertEqual(sorted(new), ["letter", "procedure", "procedure", "visit"])
        r = review(pid, added(pid, {"a.csv": HEAD + "2025-03-14,Ferritin,41,ng/mL,\n"}))
        self.assertNotIn("as you chose", " ".join(said(r)))

    def test_many_rules_dont_hold_up_whats_saved(self):
        """A review is worked out in a copy, so no write waits for it. Where there's none, the database is held for no more than
        putting the export back and building the pages: the words come after, and take no longer for many rules. In calls made,
        not seconds: those are the same on a busy machine."""
        pid = new_profile()
        rules = [{"action": "kind_rule", "key": f"rule:{i}", "value": {"from": "visit", "k": "procedure", "title": f"Visit {i}", "source": "upload|sanguity"}, "moved": [f"fict:visit:{i}"],
                  "at": 1, "by": "r"} for i in range(600)]
        files = an_export([visit(i, f"Visit {i % 800}") for i in range(1000)], {"edits": rules})
        with database() as db:
            data, calls, begun = json.loads(files["data.json"]), collections.Counter(), []
            dups, name = preview.find(db, pid, "sanguity", data), "sanguity"

            def counted(work):
                """work's result, the calls it makes, and those of them made while the database is held."""
                calls.clear()
                sys.setprofile(lambda frame, event, arg: calls.update((db.in_transaction,)) if event in ("call", "c_call") else None)
                try:
                    out = work()
                finally:
                    sys.setprofile(None)
                return out, calls.total(), calls[True]

            def control(pages=True):   # what has to be done while it's held
                with export.tried(db, pid, data, lambda name: None):
                    pages and phone_try.tried(db, pid, mode.person_id(), name, data, dups)

            def asked():
                return phone_review._put_back(db, pid, name, data, dups, None, set())
            _, _, least = counted(control)
            _, _, back = counted(lambda: control(False))   # to put it back, without the pages
            db.set_trace_callback(begun.append)
            one = asked()
            db.set_trace_callback(None)
            self.assertEqual([x for x in begun if not x.startswith(("SELECT", "PRAGMA"))], [])
            with mock.patch.object(dbm, "copied", side_effect=MemoryError):   # weakened: a phone with no room for a copy
                same, every, held = counted(asked)
        self.assertEqual((same, one["back"]["fix"]["more"] + sum(one["back"]["fix"]["fresh"].values())), (one, 1180))
        self.assertLess(held - least, back / 10)   # nothing more is done while it's held
        self.assertLess(every - least, 3 * back)

    def test_weights_alone(self):
        """What has no screen isn't among the groups, and is said before it's added; the number to add is of it only where there's nothing else."""
        weights = [["2026-05-01T09:00:00", 150.0, "Fict Clinic"], ["2026-05-02T09:00:00", 151.0, "Fict Clinic"]]
        r = self.kept(new_profile(), an_export([], clinicWeights=weights))
        self.assertEqual((r["headline"], r["button"], r["groups"], r["later"]),
                         ("2 new records", "Add 2 records", [], "Also in the file, and kept, but this version can't show it: 2 weights."))
        pid = new_profile()
        jid = added(pid, an_export([{"id": 1, "k": "visit", "t": "2026-05-01T09:00:00", "title": "Office visit"}], clinicWeights=weights))
        r = review(pid, jid)
        self.assertEqual((r["headline"], r["button"], [(g["name"], g["n"]) for g in r["groups"]], r["later"]),
                         ("1 new record", "Add 1 record", [("Visits", 1)], "Also in the file, and kept, but this version can't show it: 2 weights."))
        r = add(pid, jid)
        self.assertEqual((r["headline"], r["later"]), ("1 record added", "Saved, but not shown in this version: 2 weights"))

    def test_a_name_asked_of_in_a_profile_without_tests(self):
        """None of its tests is the person's yet: the file's two names of one test."""
        rows = HEAD + "2025-03-14,Hepatitis C Antibody,0.1,s/co,\n2025-04-14,HEPATITIS C ANTIBODY,0.2,s/co,\n2025-05-14,Hepatitis C Ab,0.3,s/co,\n"
        pid = new_profile()
        got = [a["said"] for a in review(pid, added(pid, {"a.csv": rows}))["asks"] if a["id"].startswith("name:")]
        self.assertTrue(got)
        self.assertEqual([x for x in got if not re.fullmatch(r"Which test is “[^”]*”\?", x)], [])
        saved(pid, {"b.csv": HEAD + "2025-03-14,Hepatitis C Antibody,0.1,s/co,\n"})
        got = [a["said"] for a in review(pid, added(pid, {"a.csv": rows}))["asks"] if a["id"].startswith("name:")]
        self.assertEqual([x for x in got if not x.endswith(": which of your tests is it?")], [])

    def test_every_group_has_a_screen(self):
        """None is of what More's Also counts as kept without one."""
        kinds = {k for _, ks in phone_review.SHOWN for k in ks} - {"results", "vitals", "problems", "allergies"}   # (Labs, and named in Also)
        self.assertEqual(kinds - set(phone_timeline.KIND_OF), set())
        self.assertEqual(kinds & set(phone_more.EVENTS), set())

    def own(self, *texts, bad=None):
        items = [{"id": i, "kind": "question", "text": t, "at": 1770000000 + i, "by": "rosalind"} for i, t in enumerate(texts)]
        return {**an_export([]), export.ONLY_ME: bad or json.dumps([{"appt_ident": None, "items": items}])}

    def test_a_persons_own_notes_alone(self):
        pid = new_profile()
        jid = added(pid, self.own("One?", "Two?"))
        r = review(pid, jid)
        self.assertEqual((r["state"], r["headline"], r["button"], r["can_add"], r["later"]),
                         ("review", "More from your export", "Add these", True, "Also in the file, and kept, but this version can't show it: 2 visit prep notes of your own."))
        self.assertEqual(rows_of(pid)["visit_prep_items"], {}, "saved before Add")
        r = self.kept(pid, self.own("One?", "Two?"))
        r = review(pid, jid)   # the same, in a review that waited
        self.assertEqual((r["state"], r["said"], r["can_add"]), ("nothing", phone_review.ALL_HERE, False))

    def test_a_persons_own_notes_where_their_membership_is_lost(self):
        """Every profile on a phone is the person's, whatever has become of the table that says so."""
        for more in ({}, {"data.json": an_export([visit(1, "Office visit")])["data.json"]}):
            pid = new_profile()
            with database() as db:
                db.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))
            jid = added(pid, {**self.own("One?", "Two?"), **more})
            r = review(pid, jid)
            self.assertEqual((r["state"], r["later"]), ("review", "Also in the file, and kept, but this version can't show it: 2 visit prep notes of your own."))
            r = add(pid, jid)
            self.assertEqual((r["state"], r["later"]), ("saved", "Saved, but not shown in this version: 2 visit prep notes of your own"))
            with database() as db:
                self.assertEqual([x[0] for x in db.execute("SELECT private_to FROM visit_prep_items WHERE profile_id=?", (pid,))], [mode.person_id()] * 2)

    def test_own_notes_that_arent_what_was_shown(self):
        """The reader reads them again at the save: said otherwise than for the review, they aren't put back."""
        pid = new_profile()
        jid = added(pid, {**self.own("One?", "Two?"), "data.json": an_export([visit(1, "Office visit")])["data.json"]})
        kept = jobs.preview_path(pid, jid)
        held = json.loads(phone_review.crypto.read_file(kept))
        held["own"][0][0]["items"].pop()
        phone_review.crypto.write_file(kept, json.dumps(held).encode())
        self.assertIn("weren't put back", " ".join(said(add(pid, jid))))
        self.assertEqual(rows_of(pid)["visit_prep_items"], {})

    def test_own_notes_wait_while_cycle_tracking_is_turned_off(self):
        pid = new_profile()
        jid = added(pid, self.own("One?"))
        with database() as db:
            cycle_tracking.drop_imported(db, pid, jobs._account(db, mode.person_id()))
        self.assertEqual(review(pid, jid)["state"], "review")

    def test_a_persons_own_notes_after(self):
        pid = new_profile()
        r = add(pid, added(pid, self.own("One?")))
        self.assertEqual((r["state"], r["later"]), ("saved", "Saved, but not shown in this version: 1 visit prep note of your own"))

    def test_own_notes_that_cant_be_read(self):
        for bad, words in ((b"[{not json", phone_review.OWN_ALL), (json.dumps([{"appt_ident": None, "items": [{"kind": "note", "text": "Kept"}]}, "no"]), phone_review.OWN_SOME)):
            with self.subTest(words):
                pid = new_profile()
                files = {**self.own(bad=bad), "data.json": an_export([visit(1, "Office visit")])["data.json"]}
                jid = added(pid, files)
                self.assertIn(words, said(review(pid, jid)))
                self.assertIn("couldn't be read", " ".join(said(add(pid, jid))))
        pid = new_profile()
        r = review(pid, added(pid, self.own(bad=b"[{not json")))   # and nothing else in it
        self.assertEqual((r["state"], rows_of(pid)["visit_prep_items"]), ("nothing", {}))
        self.assertIn("couldn't be read", " ".join(said(r)))

    def test_more_than_the_list_of_what_may_be_here(self):
        """How many results another source may have is counted whole, though the page lists the first 500."""
        pid = new_profile()
        days = [f"20{y:02}-{m:02}-{d:02}" for y in range(20, 23) for m in range(1, 13) for d in range(1, 21)][:700]
        saved(pid, {"a.csv": HEAD + "".join(f"{d},Ferritin,{40 + i % 50},ng/mL,\n" for i, d in enumerate(days))})
        obs = [{"resourceType": "Observation", "id": f"z{i}", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
                "code": {"coding": [{"system": "http://loinc.org", "code": "2276-4"}], "text": "Ferritin"},
                "effectiveDateTime": d + "T12:00:00-05:00", "valueQuantity": {"value": 40 + i % 50, "unit": "ng/mL"}} for i, d in enumerate(days)]
        r = review(pid, added(pid, {"Observation.ndjson": "\n".join(map(json.dumps, obs))}))
        self.assertEqual(r["headline"], "700 results that may be here already")

    def test_headline_and_button_count_the_same(self):
        """Results another source has beside claims, which have no screen: both speak of the results."""
        job = {"counts": {"kinds": {"claim": 4}, "results": 2}, "duplicates": {}, "possible": [{}, {}]}
        s = phone_review.split(job, {"possible": 2})
        self.assertEqual((s["records"] - s["later"], s["same"], s["later"]), (2, 2, 4))
        pid = new_profile()
        saved(pid, {"a.csv": HEAD + "2025-03-14,Ferritin,41,ng/mL,\n"})
        obs = {"resourceType": "Observation", "id": "z1", "status": "final", "category": [{"coding": [{"code": "laboratory"}]}],
               "code": {"coding": [{"system": "http://loinc.org", "code": "2276-4"}], "text": "Ferritin"},
               "effectiveDateTime": "2025-03-14T12:00:00-05:00", "valueQuantity": {"value": 41, "unit": "ng/mL"}}
        claims = folder("importers", "fhir", "blue-button")
        r = review(pid, added(pid, {"Observation.ndjson": json.dumps(obs), "ExplanationOfBenefit.ndjson": "\n".join(
            x for x in claims["ExplanationOfBenefit.ndjson"].decode().splitlines() if '"PDE"' not in x)}))
        self.assertEqual((r["headline"], r["button"]), ("1 result that may be here already", "Add 1 record"))
        self.assertIn("claims", r["later"])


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
        self.assertEqual(set(r), {"state", "title", "from", "to", "headline", "already", "groups", "later", "left", "notes", "asks", "button", "can_add", "said", "stays", "import", "keep", "mark"})
        self.assertTrue(all(set(g) == {"name", "n", "rows", "more"} and all(set(x) == {"what", "value", "day", "ahead"} for x in g["rows"]) for g in r["groups"]))


with open(os.path.join(FIXTURES, "phone-review-notes.json"), encoding="utf-8") as made_:
    NOTES = json.load(made_)   # {"repeat", "neither": [a note as said], "lost", "none" (of a loss; one of the app's own that says of none, or no note at all): [as notes_in and notes_of_lines have them]}
# (_people.py's are told apart, whose the records are; scan_read.py's are of one line each, beside it)
NOTES_FROM = [*(f for f in sorted(glob.glob(os.path.join(ROOT, "server", "importers", "*.py"))) if os.path.basename(f) not in ("_people.py", "scan_read.py")),
              "server/ecg.py", "server/phone_lines.py", "server/phone_move.py", "server/preview.py"]
ABOUT = {"rows": [], "left": [], "unknown": 0, "stays": [], "unfit": [], "becomes": None, "stay": False, "judged": False, "ranges_stay": False, "everyone": False, "doses": 0, "doses_stay": 0}


def notes_in(source):
    """(the sentences of a source file, those it raises), each {…} of one as {}: one put together of several as it's written there."""
    def template(n):
        if isinstance(n, ast.Constant):
            return re.sub(r"\{[^{}]*\}", "{}", n.value) if isinstance(n.value, str) else "{}"
        if isinstance(n, ast.JoinedStr):
            return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in n.values)
        return template(n.left) + template(n.right) if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add) else "{}"
    out = set(), set()

    def walk(n, raised=False, short=False):
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):   # a docstring
            return
        if isinstance(n, ast.Call):
            if (n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")) in ("compile", "info", "warning", "error", "exception"):
                return
            for so in [k.value for k in n.keywords if k.arg == "so"]:   # common.LeftOut's, said its own way
                out[0].update(f"{{}} {template(one)}, so {template(x)}." for one, x in zip(n.args[2:], so.elts))
        if isinstance(n, (ast.Constant, ast.JoinedStr, ast.BinOp)) and (text := template(n)).strip("{}"):
            if re.match(r"(?:with|repeating|inside|marked) ", text):   # why rows are skipped (csv_labs._Warnings.row)
                out[raised].add(f"Skipped {{}} row{{}} {text}: {{}}.")
            elif len(re.findall(r"[a-z']{2,}", text)) > 2 and " " in text.strip() and "(?" not in text and (short or raised or re.search(r"(?:[.:]|\{\})$", text)):
                out[raised].add(text.strip())
            return
        for c in ast.iter_child_nodes(n):
            walk(c, raised or isinstance(n, ast.Raise) or isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("ValueError", "TooLarge"), short or isinstance(n, ast.Lambda))
    with open(os.path.join(ROOT, source), encoding="utf-8") as f:
        walk(ast.parse(f.read()))
    return out


def notes_of_lines():
    """The sentences phone_lines.py puts together of what's set on a medication, before an import is saved, each name and count of one as {}."""
    dose, out = ("med_doses", 1), set()
    line_ = {"remind": 1, "body": {}}
    ways = {"goes": [(dose, {}, "Aa", *x) for x in (("Bb",), ("Aa",), ("AA",))]
            + [(dose, {}, "Aa", "Bb", False, had) for had in (True,)] + [(dose, {}, "Aa", "Aa", False, False, "Cc"), (dose, {}, "Aa", "AA", False, False, "Cc"),
               (dose, {}, "Aa", "Aa", False, False, None, True, True), (dose, {}, "Aa", "Bb", False, False, None, False, True), (dose, {}, "Aa", "Bb", False, False, None, False, False, True)],
            "two": [(dose, {}, ["Bb", "Cc"], "Dd", False), (dose, {}, ["Bb"], "Dd", False), *((("med_reminders", 1), line_, of, "Dd", True) for of in (["Dd"], ["Bb"], ["Bb", "Cc"]))], "doubt": [(dose, {}, "Aa", to, False) for to in ("Aa", "Bb")], "stays": [(dose, {}, "Aa", ["Bb"], False)],
            "line": [(what, dose, {}, "Aa") for what in ("had", "held", "again")] + [("had", ("med_reminders", 1), line_, "Aa", True)],
            "stops": [("Aa", {**line_, "remind": on}, part) for on in (0, 1) for part in (False, True)],
            "gone": [("Aa", dict.fromkeys(x, mine)) for x in (("med_reminders",), ("med_doses",), ("med_reminders", "med_doses")) for mine in (True, False)]
            + [("Aa", {"med_reminders": mine, "rang": True, **more}) for mine in (True, False) for more in ({}, {"med_doses": True})]}
    if set(ways) != {k for k in vars(phone_lines._Says) if not k.startswith("_")} - {"notes"}:
        raise AssertionError("another sentence: say it here")
    with mock.patch.object(phone_review, "_scheduled", lambda body: "1 logged dose"):   # weakened: a stand-in for a count, as only the sentences round it are gathered
        for how, calls in ways.items():
            for args in calls:
                says = phone_lines._Says(True)
                getattr(says, how)(*args)
                out.update(re.sub(r"“[^”]*”", "“{}”", said).replace(": 1 logged dose.", ": {}.") for _, said in says.notes())
    return out


class LeftOut(unittest.TestCase):
    LEFT = " can't be added. See below."

    def of(self, warnings, back=None, told=0, aside=(), names=()):
        notes = [phone_review._said_of(w, names) for w in warnings]
        return phone_review._left(notes, list(aside), back or {}, told)

    def test_counted_where_each_note_has_a_number(self):
        self.assertEqual(self.of(["1 letter has no date, so it can't be added."]), "1 thing" + self.LEFT)
        self.assertEqual(self.of(["1,200 letters have no date, so they can't be added.", "1 claim the insurer marked voided or cancelled is counted as $0."], {"left": {"photos": 2}}, aside=["a", "b"]), "1,204 things" + self.LEFT)
        self.assertEqual(self.of(["1 letter has no date, so it can't be added.", "Page 2 couldn't be read, so it was left out."]), "Some things" + self.LEFT)
        self.assertEqual(self.of([], {"left": {"own": "some"}}), "Some things" + self.LEFT)
        self.assertEqual(self.of(["This export's settings couldn't be read, so they're left out."]), "Some things" + self.LEFT)
        self.assertEqual(self.of(["1 letter has no date, so it can't be added."], told=3), "4 things" + self.LEFT)

    def test_nothing_lost(self):
        """A repeat, a day to come, and what a file calls something."""
        for w in (*NOTES["repeat"], *NOTES["neither"], "Some amounts are in “9 things, so they can't be added”. Costs converts no currency: it keeps each number as written and shows it in dollars."):
            self.assertIsNone(self.of([w]), w)
        self.assertEqual(phone_review._said_by_import({"warnings": ["", None, 5]}), [])

    def test_a_range_that_isnt_used_is_open(self):
        """Nothing is lost, as it's kept as printed, but the result isn't judged by it."""
        for w in ("1 range couldn't be read, so it isn't used for the flag: n.csv line 2 ('adult 3.5-5.1').", "2 ranges couldn't be read, so they aren't used for the flag: q.pdf page 1, q.pdf page 2."):
            self.assertEqual((self.of([w]), phone_review._said_by_import({"warnings": [w]})), (None, [(True, w, False)]))

    def test_a_file_that_wasnt_read(self):
        """Each sentence that says so of a whole file is told apart, whatever the file is called, and comes first; what a file's own words say isn't one."""
        whole = {t for t in NOTES["lost"] if phone_review._of_unread(t)}
        self.assertEqual({t for t in NOTES["lost"] if re.search(r"so (?:it|the file) (?:was not|wasn't) read\.$|^Not read|^\{\} isn't valid JSON|weren't checked|ECG file", t)} - whole, set())
        for t in ("{}: page{} {} couldn't be read and {} left out.", "{}: column{} not read: {}.", "Skipped {} row{} with a date that couldn't be read: {}.", "{} amount{} in the file couldn't be read, so {} as $0.",
                  "{}: skipped {} line{} that weren't valid JSON.", "Skipped sections Sanguity doesn't import yet: {}."):
            self.assertIn(t, {*NOTES["lost"]} - whole)
        unread = ["1 file can't be read, so it can't be added: “Not here, so it wasn't read..json”.", "3 visit records can't be read, so they can't be added: “a.xml”, “b.xml” and “c.xml”.",
                  "Not read: a.csv has no column for a date.", "x.zip is a zip inside a zip, so it wasn't opened: add it by itself if it holds records."]
        others = ["“Not read: x” has no date, so it can't be added.", "Skipped 2 rows with no value: n.csv line 3, n.csv line 4."]
        got = phone_review._capped([(True, "The app's own.")], phone_review._said_by_import({"warnings": others + unread}))
        self.assertEqual([n.get("unread", False) for n in got], [True] * 4 + [False] * 3, got)
        self.assertTrue(all(n["open"] and n["read"] for n in got[:4]))
        self.assertEqual([t for t in phone_review.UNREAD if not any(phone_review._reads_as(t, w.replace("{}", "2")) for w in (*NOTES["lost"], *unread, *self.refusals()))], [], "of no note")

    @staticmethod
    def refusals():
        """What a health summary is refused with, which is a note where others are read; and the counts of files."""
        return {t for f in NOTES_FROM for t in notes_in(f)[1]} | {f"2 {x}, so they can't be added." for x in (*epic_mychart.UNREAD, *epic_mychart.UNREAD_VISIT)} \
            | {"Also not read: a.csv.", "a.zip, b.zip are zips inside a zip, so they weren't opened: add them."}

    def test_no_name_makes_a_loss_less(self):
        """What a file is called, or says in quotes, never counts: not as a repeat, nor as a number."""
        whole = "Listed with other directions on the newest visit's list (x): y"
        for name in ("repeat labs.csv", "appeared twice.csv", "2 letters, so they can't be added.csv", f"{whole}.csv", "q.pdf is the same file as copy.csv", "“repeat.csv"):
            for w in (f"Skipped 2 rows with no value: {name} line 3, {name} line 4.", f"{name}: the column “Repeats another exactly” (column 6) wasn't read.", f"{name} couldn't be read as text, so it was not read."):
                self.assertEqual(self.of([w], names={name}), "Some things" + self.LEFT, w)
            w = f"{name}: dates like 03/04/2025 could be read either way and nothing in the file settles it, so they were read as month/day. Check the dates if that's wrong."
            self.assertIsNone(self.of([w], names={name}), w)
        for w in ("3 logged doses aren't added: this profile has records of its own.", "2 documents named a file that isn't in the upload, so only the entry was imported.",
                  "r.pdf: pages 2 and 4: no results table was read on them, so any results there were left out. Check them in the PDF.", "Something no list has."):
            self.assertEqual(self.of([w]), "Some things" + self.LEFT, w)

    def test_a_long_note_takes_no_longer(self):
        t = time.monotonic()
        for w in NOTES["neither"]:
            phone_review._said_of(w.split(" ")[0] + " " + " ".join(w.split(" ")[1:4]) * 50_000)
        self.assertLess(time.monotonic() - t, 5)

    def test_every_note_there_is_has_its_place(self):
        """Each sentence of the source of who reads the files is listed as one that says of a loss, of a repeat, of neither, or as no note; those that
        say of no loss with what they are when said. So a new one fails here until it's put in its place, and until then it counts as a loss."""
        fits, of = phone_review._reads_as, lambda w: phone_review._said_of(w)[0]
        written, raised = set(), set()
        for f in NOTES_FROM:
            some = notes_in(f)
            written |= some[0]
            raised |= some[1]
        written |= notes_of_lines()
        self.assertGreater(len(written), 200, "the source isn't read as it was")
        said_ = [*NOTES["repeat"], *NOTES["neither"]]
        listed = {*NOTES["lost"], *NOTES["none"]}
        self.assertEqual({t for t in written - listed if not any(fits(t, w) or fits(t + "{}", w) for w in said_)}, set(), "a new note: put it in tests/fixtures/phone-review-notes.json")
        self.assertEqual(listed - written, set(), "no longer said")
        self.assertEqual([w for w in said_ if not any(fits(t, w) or fits(t + "{}", w) for t in written)], [], "no longer said so")
        for kind in ("repeat", "neither"):
            self.assertEqual([w for w in NOTES[kind] if of(w) != kind], [])
        self.assertEqual([t for t in phone_review.REPEATS + phone_review.NEITHER if not any(fits(t, w) for w in said_)], [], "of no note")
        # (what a reader refuses a file with is a note where others are read)
        self.assertEqual([t for t in {*NOTES["lost"], *raised} if of(t.replace("{}", "2")) != "lost"], [])
        self.assertEqual(len([w for _, w in phone_move.notes({**ABOUT, "unfit": ["height"], "doses_stay": 3, "left": ["tabs"], "unknown": 2}) if re.search(r"left out|n't added", w)]), 4)
        self.assertEqual(phone_move.lost({**ABOUT, "unfit": ["height"], "doses_stay": 3, "left": ["tabs"], "unknown": 2}), 7)

    def test_what_becomes_of_a_schedule_is_no_loss(self):
        """Each sentence of it is among the notes of no loss, and is open."""
        said_ = notes_of_lines()
        self.assertEqual(said_ - {*NOTES["none"]}, set())
        self.assertTrue(all(x["open"] and not x["read"] for x in phone_lines.listed([(0, x) for x in said_])))

    def test_the_samples_notes_are_among_them(self):
        """What every importer's samples are said of, in the app: each a sentence the lists were made from."""
        written = set().union(*(x for f in NOTES_FROM for x in notes_in(f)))
        n = 0
        for imp, case, _ in make_samples.CASES:
            for w in importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["warnings"]:
                n += 1
                self.assertTrue(phone_review.common.cant_add(w) or any(phone_review._reads_as(t, w) or phone_review._reads_as(t + "{}", w) for t in written), w)
        self.assertGreater(n, 20)

    def test_all_here_but_what_cant_be_added(self):
        pid = new_profile()
        files = {"a.csv": HEAD + "03/14/2025,Ferritin,40,ng/mL,20 - 200\n"}
        saved(pid, files)
        r = review(pid, added(pid, files))
        self.assertEqual((r["state"], r["said"], r["left"]), ("nothing", "All of this is here already.", None))
        line_ = "03/14/2025,Ferritin,40,ng/mL,20 - 200\n"
        for more, name, want, left in ((line_, "a.csv", phone_review.ALL_HERE, None),   # (a repeat)
                                       ("03/14/2025,Zinc,,ng/mL,20 - 200\n" * 2, "repeat labs.csv", phone_review.ALL_BUT_LEFT, "Some things" + self.LEFT),
                                       ("Date,Test,Result,Unit,Range\n", "a.csv", phone_review.ALL_BUT_LEFT, None)):   # (a note of neither)
            r = review(pid, added(pid, {name: HEAD + line_ + more}))
            self.assertEqual((r["state"], r["said"], r["left"]), ("nothing", want, left), more)

    def test_a_mycharts_notes(self):
        """One for each kind, over all its files; no folder, and a file's name can't pass for the app's words."""
        def export_(at, n):
            return {f"{at}/letters/letters.json": json.dumps({"letters": [{"dateISO": None}] * n + [{"dateISO": "2026-02-14T10:00:00Z", "detail": {"bodyHTML": f"Hello {at}"}}]}),
                    f"{at}/documents/x/no ” date.pdf": b"%PDF-1.4", f"{at}/messages/messages.json": "{"}
        files = {**export_("one", 1), **export_("two", 1200)}
        r = review(pid := new_profile(), added(pid, files))
        got = [n["said"] for n in r["notes"] if n["open"] and n["read"]]
        self.assertIn("1,201 letters have no date, so they can't be added.", got)
        self.assertIn("2 documents' file names have no date, so they can't be added: “no \" date.pdf” and “no \" date.pdf”", got)
        self.assertIn("2 files can't be read, so they can't be added: “messages.json” and “messages.json”", got)
        self.assertEqual(r["left"], "1,205 things" + self.LEFT)
        self.assertFalse([x for x in got if "/" in x], got)

    def test_what_has_no_date_is_named(self):
        """Up to three by their names; more are counted, with the first three; without a name, counted."""
        def of(names):
            return {"x/letters/letters.json": json.dumps({"letters": [{"dateISO": None, "detail": {"bodyHTML": n}} for n in names]
                                                          + [{"dateISO": "2026-02-14T10:00:00Z", "detail": {"bodyHTML": "Hello"}}]})}
        a, b, c, d = (f"About your {x} at the clinic next month" for x in ("first visit", "second visit", "“last” visit", "other visit"))
        for names, want, left in (([a], f"“{a}” has no date, so it can't be added.", 1), ([a, b], f"“{a}” and “{b}” have no date, so they can't be added.", 2),
                                  ([a, b, c], f"“{a}”, “{b}” and “{c.translate({8220: 34, 8221: 34})}” have no date, so they can't be added.", 3),
                                  ([a, b, a, d, a], f"5 letters have no date, so they can't be added: “{a}”, “{b}”, “{a}” and 2 more", 5),
                                  ([a, ""], "2 letters have no date, so they can't be added.", 2)):
            r = review(pid := new_profile(), added(pid, of(names)))
            self.assertEqual([n["said"] for n in r["notes"] if "no date" in n["said"]], [want])
            self.assertEqual((r["left"], [n["open"] for n in r["notes"] if "no date" in n["said"]]), (f"{left} thing{'s' * (left > 1)}{self.LEFT}", [True]))

    def test_messages_without_a_date(self):
        """Counted over all conversations, one that keeps none among them; one whose date isn't on the calendar has its own note."""
        says = lambda *days: {"messages": [{"deliveryInstantISO": d, "body": "Hello"} for d in days]}   # noqa: E731
        for details, want in (({"a": says("2026-02-14T10:00:00Z", None), "b": says("")}, ["2 messages have no date, so they can't be added."]),
                              ({"a": says("2026-02-14T10:00:00Z"), "b": says(None)}, ["1 message has no date, so it can't be added."]),
                              ({"a": says("2026-02-14T10:00:00Z", "2026-02-30T10:00:00Z")}, [])):
            r = review(pid := new_profile(), added(pid, {"x/messages/x_messages.json": json.dumps({"details": details, "users": {}, "list": {}}),
                                                         "x/letters/letters.json": json.dumps({"letters": [{"dateISO": "2026-02-14T10:00:00Z", "detail": {"bodyHTML": "Hello"}}]})}))
            self.assertEqual([n["said"] for n in r["notes"] if "message" in n["said"] and n["open"]], want)
            self.assertEqual(r["left"], f"{want[0][0]} thing{'s' if want[0][0] == '2' else ''}" + self.LEFT if want else "Some things" + self.LEFT)

    def test_health_records_that_cant_be_read(self):
        """Lost, and said so in the app's words; added again, not everything is here."""
        files = {"apple_health_export/export.xml": '<?xml version="1.0"?><!DOCTYPE HealthData><HealthData locale="en_US"><Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="900" '
                                                       'sourceName="Test Phone" startDate="2026-05-01 08:00:00 -0500" endDate="2026-05-01 08:10:00 -0500"/></HealthData>', "apple_health_export/clinical-records/AllergyIntolerance-1.json": '{"resourceType": "Allergy'}
        pid = new_profile()
        said_ = "The Health Records in this export can't be read, so they can't be added."
        for state in ("review", "nothing"):
            r = review(pid, jid := added(pid, files))
            self.assertEqual((r["state"], r["left"]), (state, "Some things" + self.LEFT))
            self.assertIn((said_, True), [(n["said"], n["open"]) for n in r["notes"]])
            if state == "review":
                add(pid, jid)
        self.assertEqual(r["said"], phone_review.ALL_BUT_LEFT)

    def test_notices_of_the_health_app_that_arent_read(self):
        """Each kind that nothing here reads is counted by a name of ours, the heart's first, and what has none is counted together: beside records or
        alone. Nothing of it is kept, and no word of the file's is said."""
        at = 'sourceName="Rosa\'s Watch" startDate="2026-05-01 08:00:00 -0500" endDate="2026-05-01 08:10:00 -0500"'
        of = lambda *kinds: "".join(f'<Record type="HKCategoryTypeIdentifier{k}" {at} value="1"/>' for k in kinds)   # noqa: E731
        health = lambda within: {"export.xml": f'<?xml version="1.0"?><!DOCTYPE HealthData><HealthData locale="en_US">{within}</HealthData>'}   # noqa: E731
        steps = f'<Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="900" {at}/>'
        read = f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" {at} value="HKCategoryValueSleepAnalysisAsleepCore"/>'
        aint, arent = " isn't read by this version, so it can't be added.", " aren't read by this version, so they can't be added."
        for what, kinds, want in (
                ("one", ["HighHeartRateEvent"], ["1 high heart rate notification" + aint]),
                ("both, and a stand hour before them", ["AppleStandHour", "LowHeartRateEvent", "HighHeartRateEvent", "HighHeartRateEvent"],
                 ["2 high heart rate notifications" + arent, "1 low heart rate notification" + aint, "1 stand hour" + aint]),
                ("symptoms together", ["ChestTightnessOrPain", "Headache", "Fainting"], ["3 symptoms" + arent]),
                ("a later version's, and a name to be wary of", ["Newthing", "&lt;b&gt;\u202eRosa", "x" * 5000, ""], ["4 other Health app records" + arent]),
                ("of a body's cycle: never said", ["SexualActivity", "MenstrualFlow", "PregnancyTestResult", "Contraceptive", "sexualactivity"], [])):
            for beside in (steps + read, ""):
                with self.subTest(what, beside=bool(beside)):
                    pid = new_profile()
                    r = review(pid, jid := added(pid, health(of(*kinds) + beside)))
                    self.assertEqual(r["state"], "review" if beside else "nothing")
                    self.assertEqual([(n["said"], n["open"]) for n in r["notes"]], [(x, True) for x in want])
                    self.assertNotIn("HKCategory", json.dumps(r))
                    if beside and want:
                        self.assertEqual(r["left"], f"{len(kinds)} thing{'s' * (len(kinds) > 1)}{self.LEFT}")

    def test_every_kind_of_the_health_app_that_isnt_read(self):
        """A file with one of each, and thousands of one: a note for each name there is, no more, and none is lost among them."""
        kinds = [*apple_health.NOT_READ, *(f"HKCategoryTypeIdentifierOdd{n}" for n in range(3000))]
        with tempfile.TemporaryDirectory() as d:
            with open(p := os.path.join(d, "export.xml"), "w") as f:
                f.write("<HealthData>" + "".join(f'<Record type="{k}"/>' for k in kinds) + "</HealthData>")
            notes = [n for n in apple_health.parse({"export.xml": p})["warnings"] if phone_review.common.cant_add(n)]
        self.assertEqual(sum(map(phone_review.common.cant_add, notes)), len(kinds))
        self.assertLess(len(notes), 20)
        self.assertIn("heart rate", notes[0])
        self.assertTrue(all(phone_review._said_of(n)[0] == "lost" for n in notes))

    def test_nothing_but_what_cant_be_read(self):
        """An export that ends at once, as it has nothing to add, still says what of it was lost; and nothing where nothing was."""
        health = {"export.xml": '<?xml version="1.0"?><!DOCTYPE HealthData><HealthData locale="en_US"></HealthData>'}
        broken = {**health, "clinical-records/AllergyIntolerance-1.json": '{"resourceType": "Allergy'}
        lost = "The Health Records in this export can't be read, so they can't be added."
        for files, want in ((health, []), (broken, [lost]), ({**broken, "other/bank.csv": HEAD}, [lost])):   # (the last's other file is named in what's said)
            r = review(pid := new_profile(), jid := added(pid, files))
            self.assertEqual((r["state"], r["said"].startswith(phone_review.EMPTY), [(n["said"], n["open"], n["read"]) for n in r["notes"]]), ("nothing", True, [(x, True, True) for x in want]))
            self.assertEqual("bank.csv" in r["said"], "other/bank.csv" in files, r["said"])
            self.assertEqual(review(pid, jid), r)
        steps = '><Record type="HKQuantityTypeIdentifierStepCount" unit="count" value="900" sourceName="Test Phone" startDate="2026-05-01 08:00:00 -0500" endDate="2026-05-01 08:10:00 -0500"/></HealthData>'
        jid = added(pid, {**broken, "export.xml": health["export.xml"].replace("></HealthData>", steps)})
        self.assertIn(lost, [n["said"] for n in review(pid, jid)["notes"]])
        with database() as db:
            self.assertTrue(jobs._cancel(db, pid, jid, None))
        self.assertEqual(review(pid, jid)["notes"], [], "one turned down says nothing more")

    def test_an_exports_settings_that_dont_fit(self):
        """An export of nothing else says them as a review with a visit beside them does."""
        odd = {"person": {"birthDate": "2019-02-31", "sex": "zzz"}, "made": {"up": 1}}
        files = lambda *events: {"README.txt": "Sanguity export:\n", "settings.json": json.dumps(odd), "data.json": json.dumps({"events": [*events], "details": {}, "labs": []})}   # noqa: E731
        says = lambda r: [n["said"] for n in r["notes"] if "settings" in n["said"]]   # noqa: E731
        beside = review(pid := new_profile(), added(pid, files({"id": 1, "t": "2026-01-02", "k": "visit", "title": "Office visit", "sub": ""})))
        alone = review(pid := new_profile(), added(pid, files()))
        self.assertEqual((beside["state"], alone["state"], alone["said"]), ("review", "nothing", phone_review.EMPTY))
        self.assertEqual(says(alone), ["These of the export's settings aren't as Sanguity has them, so they're left out: birth date and sex.", "1 more of its settings isn't one this app takes, so it's left out."])
        self.assertEqual((says(alone), all(n["open"] for n in alone["notes"])), (says(beside), True))

    def test_an_allergy_thats_only_a_code(self):
        """Named by the code's words, never its number."""
        rows = [{"type": "Allergy", "name": f"Allergy: {x}", "substance": x, "status": "Active", "date": "2026-01-02"} for x in ("716186003", "Latex")]
        r = review(pid := new_profile(), added(pid, an_export([visit(1, "Checkup")], problems=rows)))
        self.assertEqual({g["name"]: sorted(x["what"] for x in g["rows"]) for g in r["groups"]}.get("Allergies"), ["Allergy: Latex", "Allergy: No known allergies"], r["groups"])

    def test_a_reaction_thats_none_isnt_said(self):
        rows = [{"type": "Allergy", "name": f"Allergy: {x} ({', '.join(r)})", "substance": x, "reactions": r, "status": "Active", "date": "2026-01-02"}
                for x, r in (("Penicillin", ["None"]), ("Latex", ["None", "Hives"]), ("Zinc", ["Rash"]))]
        r = review(pid := new_profile(), added(pid, an_export([visit(1, "Checkup")], problems=rows)))
        self.assertEqual({g["name"]: sorted(x["what"] for x in g["rows"]) for g in r["groups"]}["Allergies"], ["Allergy: Latex (Hives)", "Allergy: Penicillin", "Allergy: Zinc (Rash)"])

    def test_a_problem_of_a_year_alone(self):
        """One whose file has only the year or the month says that, not the day it's kept as."""
        rows = [{"type": kind, "name": f"{name} {t}", "status": "Active", "date": date, **({"dated": t} if t != date else {})}
                for kind, name in (("Allergy", "Allergy: Latex"), ("Diagnosis", "Asthma")) for t, date in (("2010", "2010-07-01"), ("2011-03", "2011-03-15"), ("2012-01-04", "2012-01-04"))]
        r = review(pid := new_profile(), added(pid, an_export([visit(1, "Checkup")], problems=rows)))
        got = {g["name"]: {(x["what"], x["value"], x["day"]) for x in g["rows"]} for g in r["groups"]}
        self.assertEqual(got.get("Allergies"), {("Allergy: Latex 2010", "Noted 2010", None), ("Allergy: Latex 2011-03", "Noted Mar 2011", None), ("Allergy: Latex 2012-01-04", None, "2012-01-04")})
        self.assertEqual(got.get("Conditions"), {("Asthma 2010", "Since 2010", None), ("Asthma 2011-03", "Since Mar 2011", None), ("Asthma 2012-01-04", None, "2012-01-04")})

    def test_two_kinds_of_one_title(self):
        """A bank's OFX and QIF are both a statement here: nothing says that these files look like what they're read as."""
        at = os.path.join(ROOT, "tests", "fixtures", "importers")
        files = {}
        for name, path in (("a.qfx", ("payments-ofx", "qfx", "statement.qfx")), ("b.qif", ("payments-qif", "quicken-categories", "export.qif"))):
            with open(os.path.join(at, *path), "rb") as f:
                files[name] = f.read()
        jid = added(pid := new_profile(), files)
        job = inside("GET", f"/api/profiles/{pid}/jobs").json()[0]
        self.assertEqual((job["id"], job["label"], [w for w in job["warnings"] if "look like" in w]), (jid, "Bank or card statement", []))
        self.assertTrue([w for w in job["warnings"] if w.startswith("Not read in this import: ")], job["warnings"])

    def test_a_job_is_named_as_its_review(self):
        """GET jobs: the kind of the files by the review's title, while it waits and once it's saved."""
        for name in ("spreadsheet", "mychart"):
            pid = new_profile()
            jid = added(pid, SAMPLES[name]())
            title = review(pid, jid)["title"]
            for saves in (True, False):
                self.assertEqual([j["label"] for j in inside("GET", f"/api/profiles/{pid}/jobs").json()], [title])
                if saves:
                    add(pid, jid)
        self.assertEqual({jobs._label(m) for m in importers.importers()} - {*phone_review.TITLES.values()}, set())
        with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertEqual([jobs._label(m) for m in importers.importers()], [m.LABEL for m in importers.importers()])

    def test_dated_after_today(self):
        said_ = phone_review.plain("2 lab results are dated after today (2027-12-02, 2028-01-09, …). If a year is wrong, cancel and correct the file: saved, they would be shown as dated ahead of today.")
        self.assertEqual(said_, "2 lab results are dated after today (Dec 2, 2027; Jan 9, 2028; …). If a year is wrong, cancel and correct the file: saved, they would be shown as dated after today.")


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
        self.assertEqual(sum("routes_phone_review" in x for x in under), 1)
        self.assertEqual(sum("routes_phone_review" in ast.unparse(n) for n in tree.body), 1)


# words of a server, and of the web page: none of them means anything in the app
FOREIGN = re.compile(r"\b(?:servers?|upload\w*|truenas|pars(?:e|es|ed|ing|er)|import jobs?|importers?|admins?|docker|readme|pypdf|tesseract|reload|app's log|api|costs tab|browsers?|open an issue|(?<!\.)json)\b|/tmp\b", re.I)
FROM = ["server/jobs.py", "server/uploads.py", "server/sandbox.py", "server/export.py", "server/journal_photos.py", "server/csvmap.py", "server/labmap.py",
        "server/unitreview.py", "server/unitchoices.py", *sorted(glob.glob(os.path.join(ROOT, "server", "importers", "*.py")))]
# what's in those files and no one is told by an import: logs, an export's README.txt (no phone writes one), the reader's own code, what a programmer meets
NOT_SAID = re.compile(r"^uploaded file\(s\)$|import jobs?\b.*(?:%s|cleaning)|^upload %s|^importers? %s|its records were imported|open an issue at $|^\s*import |must run inside|must return|^\w+ -m |Sanguity export: |osd\.traineddata|^File \"")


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


class Busy(unittest.TestCase):
    """One who logs a dose while an import is worked out or saved."""
    def test_none_waits_while_a_review_is_worked_out(self):
        pid = new_profile()
        saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")]))
        began, go, shown, held = threading.Event(), threading.Event(), phone_try.shown, []

        def slow(*args):
            began.set()
            go.wait(30)
            return shown(*args)
        for files in (an_export([visit(2, "Eye exam")], doses=[{"med": "fictipril", "t": "2026-12-23T08:00", "status": "taken", "by": "x", "at": 1}]), SAMPLES["spreadsheet"]()):
            began.clear(), go.clear()
            phone_try.shown = slow   # weakened: only later than it would, as on a slow phone; what it does is the same
            try:
                work = threading.Thread(target=lambda f=files: held.append(review(pid, added(pid, f))))
                work.start()
                self.assertTrue(began.wait(30))
                with database() as db:
                    db.execute("PRAGMA busy_timeout=0")
                    with dbm.transaction(db):   # nothing holds the database
                        db.execute("UPDATE profiles SET name=name WHERE id=?", (pid,))
            finally:
                go.set()
                work.join()
                phone_try.shown = shown
            self.assertEqual((held[-1]["state"], held[-1]["can_add"]), ("review", True))

    @contextlib.contextmanager
    def while_its_tried(self, *meanwhile):
        """As a save has the pages built, the first of meanwhile runs, the second as it does so again, and so on: -> how often it did, and where:
        whether in the app's own database."""
        shown, at, go = phone_try.shown, [], list(meanwhile)

        def slow(db, *args):
            at.append(db.execute("PRAGMA database_list").fetchone()[2] != "")
            if go:
                work = threading.Thread(target=go.pop(0))   # (as a request has another thread and connection)
                work.start(), work.join()
            return shown(db, *args)
        phone_try.shown = slow   # weakened: only later than it would, as on a slow phone; what it does is the same
        try:
            yield at
        finally:
            phone_try.shown = shown

    def a_dose(self, pid, logged):
        """Logged at once, or it fails."""
        with mock.patch.object(dbm, "PHONE_WAIT", 0):   # weakened: only how long it waits, so one that has to is found
            now = inside("GET", f"/api/profiles/{pid}/phone/medications").json()["any_time"][0]
            logged.append(inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": now["id"], "state": "taken"}).status_code)

    def test_none_waits_while_a_file_is_saved(self):
        """The pages are built in a copy, and a dose of the same profile's meanwhile is kept and doesn't make the save begin again."""
        pid, logged = new_profile(), []
        saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")]))
        jid = added(pid, SAMPLES["spreadsheet"]())
        with self.while_its_tried(lambda: self.a_dose(pid, logged)) as at:
            r = add(pid, jid)
        self.assertEqual((r["state"], logged, at), ("saved", [201], [False]))
        with database() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM med_doses WHERE profile_id=?", (pid,)).fetchone()[0], 1)
            self.assertFalse(records.only_dosed(db, pid, 0))

    def test_another_change_while_a_file_is_saved(self):
        """What was tried isn't kept beside records that aren't those it was tried with: it's tried again, once the review still says the same."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        jid = added(pid, SAMPLES["spreadsheet"]())

        def renamed():
            with database() as db, dbm.transaction(db):
                edits.add(db, pid, mode.person_id(), "rename", db.execute("SELECT id FROM events WHERE profile_id=?", (pid,)).fetchone()[0], title="Eye exam")
        mark = review(pid, jid)["mark"]
        with self.while_its_tried(renamed) as at:
            self.assertEqual(pressed(pid, jid, mark).status_code, 200)
            r = review(pid, settled(pid, jid))
        self.assertEqual(r["state"], "saved")
        self.assertGreater(len(at), 1)
        self.assertNotIn(True, at)

    def test_a_dose_beside_a_file_with_doses(self):
        """There a dose of the person's own may change what's saved: the save begins again."""
        pid, logged = new_profile(), []
        saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")]))
        jid = added(pid, an_export([visit(2, "Eye exam")], doses=[{"med": "fictipril", "t": "2026-12-23T08:00", "status": "taken", "by": "x", "at": 1}]))
        with self.while_its_tried(lambda: self.a_dose(pid, logged)) as at:
            r = add(pid, jid)
        self.assertEqual((r["state"], logged), ("saved", [201]))
        self.assertGreater(len(at), 1)

    def test_doses_logged_as_a_file_waits_to_be_added(self):
        """Its review isn't worked out again for them, however many there are, and it's saved as it was looked at; one that brings doses is."""
        report, worked = jobs._report, []

        def counted(*args):
            worked.append(1)
            return report(*args)
        doses = an_export([visit(2, "Eye exam")], doses=[{"med": "fictipril", "t": "2026-12-23T08:00", "status": "taken", "by": "x", "at": 1}])
        for what, files, again in (("a spreadsheet", SAMPLES["spreadsheet"](), False), ("one with doses", doses, True)):
            with self.subTest(what):
                pid, logged = new_profile(), []
                saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")]))
                jid = added(pid, files)
                mark = review(pid, jid)["mark"]
                worked.clear()
                with mock.patch.object(jobs, "_report", counted):   # weakened: only to count how often it's worked out
                    for _ in range(6):
                        with database() as db, dbm.transaction(db):
                            records.keep_doses(db, pid)   # (as a dose logged, changed or taken back does)
                        self.assertEqual(review(pid, jid)["mark"], mark)
                    self.assertEqual(len(worked), 6 if again else 0)
                    with self.while_its_tried(lambda: self.a_dose(pid, logged)) as at:
                        self.assertEqual(pressed(pid, jid, mark).status_code, 200)
                        self.assertEqual(review(pid, settled(pid, jid))["state"], "saved")
                    self.assertEqual((logged[0], again or (at, worked)), (201, again or ([False], [])))

    def test_no_room_to_try_a_save(self):
        """It's then tried in the database itself, as it's saved."""
        pid = new_profile()
        jid = added(pid, an_export([visit(1, "Office visit")]))
        review(pid, jid)
        with self.while_its_tried() as at, mock.patch.object(dbm, "copied", side_effect=sqlite3.OperationalError("unable to open database file")):   # weakened: a phone with no room for SQLite's temporary file
            self.assertEqual(add(pid, jid)["state"], "saved")
        self.assertEqual(at, [True])

    def test_the_records_are_put_together_before_an_undo_begins(self):
        """Under its write lock, for which a dose waits, only as they are once something of it is gone."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")]))
        its = saved(pid, SAMPLES["spreadsheet"]())["import"]
        assemble, held = records.assemble, []

        def counted(db, *args, **more):
            with database() as other:   # whether one who writes has to wait
                other.execute("PRAGMA busy_timeout=0")
                try:
                    other.execute("BEGIN IMMEDIATE")
                    other.execute("ROLLBACK")
                    held.append(False)
                except sqlite3.OperationalError:
                    held.append(True)
            return assemble(db, *args, **more)
        with mock.patch.object(records, "assemble", counted):   # weakened: as it is, only counted
            r = inside("POST", f"/api/profiles/{pid}/imports/{its}/undo")
        self.assertEqual(r.status_code, 200, r.body)
        self.assertEqual(held, [False, True])

    def test_no_room_for_a_copy(self):
        """The review says the same, tried in the database itself; and either way nothing of the try is left there."""
        pid = new_profile()
        jid, before = added(pid, an_export([visit(1, "Fictipril 5 mg", "2026-10-01", k="med")])), rows_of(pid)
        with database() as db:
            args = (db, pid, "sanguity", json.loads(an_export([visit(1, "Fictipril 5 mg", k="med")], medEntries=[{"key": "fictipril", "stop": "2026-12-01", "by": "x", "at": 1}])["data.json"]))
            dups = preview.find(db, pid, "sanguity", args[3])
            one = phone_review._put_back(*args, dups, None, set())
            with mock.patch.object(dbm, "copied", side_effect=sqlite3.OperationalError("unable to open database file")):   # weakened: a phone with no room for SQLite's temporary file
                self.assertEqual(phone_review._put_back(*args, dups, None, set()), one)
        self.assertEqual((rows_of(pid), review(pid, jid)["can_add"]), (before, True))

    def test_what_cant_get_in_says_so(self):
        pid = new_profile()
        with database() as db, mock.patch.object(dbm, "PHONE_WAIT", 0.2):   # weakened: only how long it waits, so the test needn't
            db.execute("BEGIN IMMEDIATE")
            try:
                r = inside("POST", "/api/profiles", {"name": "Rosalind Fictional"})
            finally:
                db.execute("ROLLBACK")
        self.assertEqual((r.status_code, r.json()), (503, {"detail": "Sanguity is still saving something else. Try again in a moment.", "busy": True}))
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/timeline").status_code, 200)

    def test_a_full_phone_says_so(self):
        """A save that finds no room is answered in the phone's words, never as a fault of the app, and logged without what was sent."""
        from server import phone_backup
        real = dbm.connect

        def full():
            db = real()
            db.execute("PRAGMA max_page_count=1")
            return db
        with mock.patch.object(dbm, "connect", side_effect=full), self.assertLogs("sanguity", "ERROR") as logged:   # weakened: the real connection, with room for few pages: a full phone
            for _ in range(300):   # (until the database's own free pages are used up)
                r = inside("POST", "/api/profiles", {"name": "Zq7 Fictional"})
                if r.status_code != 200:
                    break
        self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_backup.FULL_SAID}))
        self.assertIn("SQLITE_FULL", "".join(logged.output))
        self.assertNotIn("Zq7", "".join(logged.output))
        self.assertEqual(inside("GET", f"/api/profiles/{new_profile()}/phone/timeline").status_code, 200, "and goes on")
        with self.assertRaises(sqlite3.OperationalError):   # anything else is a fault still
            asyncio.run(mode.main.read_only_database(None, sqlite3.OperationalError("no such table: x")))

    def test_how_long_a_write_waits(self):
        wait = lambda: dbm.connect().execute("PRAGMA busy_timeout").fetchone()[0]   # noqa: E731
        self.assertEqual(wait(), 30_000)
        busy = sqlite3.OperationalError("database is locked")
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with mock.patch.object(config, "PHONE", False):   # weakened: as on a server, which keeps its own
            self.assertEqual(wait(), 10_000)
            answer = asyncio.run(mode.main.read_only_database(None, busy))
            self.assertEqual((answer.status_code, json.loads(answer.body)), (503, {"detail": "Something else is being saved. Try again in a moment."}))


class Words(unittest.TestCase):
    def test_many_notes(self):
        """Those to look at come first, each said once and in the app's words, however many there are."""
        notes = [f"These files also look like {i}; read them as {i}." for i in range(60)] + [f"This upload has a page {i} that was left out." for i in range(3)]
        got = phone_review._capped([], phone_review._said_by_import({"warnings": notes}))
        self.assertEqual(got[:3], [{"open": True, "read": True, "said": f"These files have a page {i} that was left out."} for i in range(3)])
        self.assertEqual((len([n for n in got if n["open"]]), got[3]["said"], got[-1]["said"]), (3, "These files also look like 0; read them as 0.", "And 23 more notes"))

    def test_no_message_speaks_of_a_server(self):
        found = {t for f in FROM for t in told_in(f)} | {jobs.no_match_message(), jobs.no_match_message() + " Nothing was saved."}
        foreign = {t for t in found if FOREIGN.search(t)}
        self.assertGreater(len(foreign), 60, "the source isn't read as it was")   # else this would pass on nothing
        self.assertEqual({phone_review.plain(t) for t in foreign if FOREIGN.search(phone_review.plain(t))}, set())

    def test_a_message_without_such_words_stays(self):
        for t in ("“HGB” isn't a number, so it was kept as text.", "Row 3 says 'this upload is old', so it was kept as text.", "labs.csv has no column for the date, so it can't be read as a lab spreadsheet.",
                  "my-upload.csv: 2 lines weren't read.", "server.csv: 2 lines weren't read."):
            self.assertEqual(phone_review.plain(t), t)
        self.assertEqual(phone_review.plain("my upload results.csv in this upload: 2 lines weren't read.", {"my upload results.csv"}),
                         "my upload results.csv among these files: 2 lines weren't read.")

    def test_thousands_of_names(self):
        """An export of many files: only those a message names are looked for in it."""
        names, t = {f"document-{i}.json" for i in range(20_000)}, time.monotonic()
        for i in range(40):
            self.assertEqual(phone_review.plain(f"document-{i}.json: 2 lines of this upload weren't read.", names),
                             f"document-{i}.json: 2 lines of these files weren't read.")
        self.assertLess(time.monotonic() - t, 1)

    def test_a_files_own_name_stays(self):
        pid = new_profile()
        r = review(pid, added(pid, {"my upload results.csv": SAMPLES["spreadsheet"]().popitem()[1]}))
        self.assertIn("Skipped 1 row with no test name: my upload results.csv line 10.", said(r))

    def test_ends(self):
        pid = new_profile()
        jid = added(pid, SAMPLES["spreadsheet"]())
        for state, message, want, words in (
                ("failed", jobs.INTERRUPTED, "failed", "This was stopped before it finished, and nothing was saved. Add the files again."),
                ("failed", jobs._explain(OSError("x"), "saving"), "failed", "The records were read but couldn't be saved. Nothing was saved."),
                ("failed", jobs._explain(KeyError("x"), "parsing"), "failed", "Something went wrong while reading these files. Nothing was saved."),
                ("discarded", jobs.NOTHING, "nothing", "There was nothing in these files that Sanguity can add."),
                ("discarded", jobs.NOTHING_NEW, "nothing", "Everything that can be added is here already."),   # (what was left out isn't known by then)
                ("discarded", jobs.ALL_HERE, "nothing", "Everything that can be added is here already.")):
            with database() as db:
                db.execute("UPDATE jobs SET state=?, stage=NULL, message=? WHERE id=?", (state, phone_review.crypto.enc(message), jid))
            r = review(pid, jid)
            self.assertEqual((r["state"], r["said"], r["can_add"], r["asks"], r["groups"]), (want, words, False, [], []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
