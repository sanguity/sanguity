#!/usr/bin/env python3
"""What a file may hold on a phone (server/phone_try.py): one the app couldn't show is refused at its review, and nothing of it
is kept, so the records there are stay as they can be read.

- Shapes: a field that's worked out isn't taken from a file, and one of another shape than an importer gives refuses it.
- Built once: whatever else can't be shown refuses the file, at the review and again as it's saved; a fault that was there
  before isn't the file's.
- Any file: exports changed at random, from fixed seeds: each is refused, or saved with every page answering, and undoing it
  leaves what was.

Fictional data only.

  python3 tests/test_phone_file.py
"""
import collections, contextlib, copy, json, os, random, unittest

import test_phone_review as told   # sets phone mode's environment, before the app is imported
from test_phone_review import added, an_export, answer, database, folder, imports, inside, new_profile, path, pressed, review, saved, settled, visit

from server import crypto, jobs, phone_labs, phone_try, records   # noqa: E402

mode = told.mode
setUpModule, tearDownModule = told.setUpModule, told.tearDownModule


def pages(pid):
    """{address: status} of every page there is of the profile, each record's, lab's and medication's too."""
    at = f"/api/profiles/{pid}"
    out = {}

    def get(url):
        r = inside("GET", url)
        out[url.replace(at, "")] = r.status_code
        return r.json() if r.status_code == 200 else {}
    month = get(at + "/phone/timeline")
    labs, meds = get(at + "/phone/labs"), get(at + "/phone/medications")
    for url in ("/phone/timeline?q=ferritin", "/phone/labs?show=outside", "/phone/labs?show=since", "/imports", "/jobs"):
        get(at + url)
    get("/api/phone/reminders")
    for g in month.get("groups") or []:
        for r in g["rows"][:40]:
            get(at + f"/phone/records/{r['id']}")
    for g in labs.get("groups") or []:
        for r in g["labs"][:12]:
            get(at + f"/phone/labs/{r['key']}?span=all")
    for m in [*(meds.get("now") or []), *(meds.get("ended") or [])][:12]:
        get(at + f"/phone/medications/{m['key']}")
        get(at + f"/phone/medications/{m['key']}/schedule")
    return out


def rows(pid):
    """{table: its rows of the profile} but for the book-keeping of imports."""
    left = {"jobs", "uploads", "activity", "import_undos"}
    return {t: r for t, r in told.rows_of(pid).items() if t not in left}


class Shapes(unittest.TestCase):
    LAB = {"name": "Ferritin", "unit": "ng/mL", "pts": [["2025-03-14T09:00:00", 41, None, None, "", "41", ""]]}

    def one(self, event=None, detail=None, lab=None, **more):
        """An export of a lab draw with one result and its lab, and what's changed in each."""
        events = [{"id": 1, "t": "2025-03-14T09:00:00", "k": "lab", "title": "Lab results", "sub": "Blood", **(event or {})},
                  {"id": 2, "t": "2025-03-14T09:00:00", "k": "labitem", "title": "Ferritin", "sub": "", "hidden": 1}]
        details = {"1": {"type": "labday", "ids": [2], **(detail or {})}, "2": {"type": "result", "rows": [["Ferritin", "41", "ng/mL", "", ""]]}}
        return {"README.txt": "Sanguity export: a fictional one\n",
                "data.json": json.dumps({"events": events, "details": details, "labs": [{**self.LAB, **(lab or {})}], "costs": [], **more})}

    def refused(self, files):
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        before = rows(pid)
        r = review(pid, jid := added(pid, files))
        self.assertEqual((r["state"], r["said"], r["can_add"]), ("failed", phone_try.CANT, False))
        self.assertEqual((pressed(pid, jid).status_code, rows(pid)), (409, before))
        self.assertEqual(set(pages(pid).values()), {200})

    def test_one_of_another_shape_refuses_the_file(self):
        for part, k, v in (("event", "sub", ["a"]), ("event", "title", {"a": 1}), ("event", "k", ["visit"]), ("event", "abn", "3"), ("event", "end", 5),
                           ("detail", "ids", 5), ("detail", "ids", [2] * 20_000), ("detail", "ids", ["2"]), ("detail", "rows", "x"), ("detail", "rows", ["ab"]), ("detail", "messages", [1]),
                           ("detail", "coverage", "x"), ("lab", "pts", [5]), ("lab", "pts", [["2025-03-14", "41"]]), ("lab", "txt", [[1, "x"]]), ("lab", "panel", 7)):
            with self.subTest(part=part, k=k, v=v):
                self.refused(self.one(**{part: {k: v}}))
        for more in ({"clinicWeights": [["2026-01-01", "150"]]}, {"problems": ["x"]}, {"upcoming": [5]}, {"costs": [[1]]}):
            with self.subTest(more):
                self.refused(self.one(**more))

    def test_a_field_worked_out_isnt_taken_from_a_file(self):
        """Every version works these out again, so a file made by an older or a later one with them in it is read all the same."""
        pid, other = new_profile(), new_profile()
        self.assertEqual(saved(other, self.one())["state"], "saved")
        odd = self.one(event={"folded": [[1, "2025-03-14", ["x"]]], "synthetic": True, "orig": 5, "keyDoc": 1, "_keys": 1, "more": {"a": 1}}, detail={"merged": "x", "series": 5, "same": 5, "rowsFrom": [[1, "2025-03-14"]]},
                       lab={"same": {}, "conv": 5, "watch": True, "more": [1]}, _unlisted=5, medications=[5], labNames=5, hiddenMeds=[5], possible=5, oop=5)
        self.assertEqual(saved(pid, odd)["state"], "saved")
        self.assertEqual(set(pages(pid).values()), {200})
        with database() as db:
            mine, plain = (records.assemble(db, p, raw=True) for p in (pid, other))
        for x in (mine, plain):
            for e in x["events"]:
                e.pop("id"), e.pop("imp")
        self.assertEqual(mine["events"], plain["events"])

    def test_every_importers_own_files_pass(self):
        """What the importers give holds nothing tidy() takes away, and nothing it refuses."""
        done = 0
        for name in sorted(os.listdir(os.path.join(told.FIXTURES, "importers"))):
            for sample in sorted(os.listdir(os.path.join(told.FIXTURES, "importers", name))):
                if not os.path.isdir(os.path.join(told.FIXTURES, "importers", name, sample)) or sample == "__pycache__":
                    continue
                with self.subTest(name + "/" + sample):
                    pid = new_profile()
                    jid = added(pid, folder("importers", name, sample))
                    self.assertNotEqual(review(pid, jid)["said"], phone_try.CANT)
                    with database() as db:
                        at = jobs.preview_path(pid, jid)
                        if os.path.exists(at):
                            data = json.loads(crypto.read_file(at))["data"]
                            self.assertEqual(phone_try.tidy(copy.deepcopy(data)), data)
                            done += 1
        self.assertGreater(done, 25)


class Built(unittest.TestCase):
    @contextlib.contextmanager
    def no_page_for(self, title):
        """While the records hold one of this title, a page can't be built."""
        asked = phone_labs.sound

        def fails(db, pid, uid):
            if any(e["title"] == title for e in records.assemble(db, pid)["events"]):
                raise TypeError("x")
            return asked(db, pid, uid)
        phone_labs.sound = fails   # weakened: a field of another shape is read as none since, so no record is known whose page can't be built: the failure is put there by hand
        try:
            yield
        finally:
            phone_labs.sound = asked

    def test_a_fault_there_before_isnt_the_files(self):
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        with self.no_page_for("Office visit"):
            with database() as db:
                self.assertRaises(TypeError, phone_try.shown, db, pid, mode.person_id())
            self.assertEqual(saved(pid, an_export([visit(2, "Eye exam")]))["state"], "saved")

    def test_whatever_no_shape_tells(self):
        """The records and the pages are built with the file's in them before anything is kept: that alone refuses it too."""
        for damaged in (False, True):   # (a line of a schedule here already that can't be read isn't the file's, nor its excuse)
            pid = new_profile()
            saved(pid, an_export([visit(1, "Office visit")]))
            if damaged:
                told.damaged_line(pid)
            before = rows(pid)
            with self.no_page_for("Eye exam"):
                r = review(pid, added(pid, an_export([visit(2, "Eye exam")])))
            self.assertEqual((r["state"], r["said"], rows(pid)), ("failed", phone_try.CANT, before))

    def test_asked_again_as_its_saved(self):
        """What its review couldn't know of is found at the save, and nothing is kept: here a page fails only by then."""
        pid = new_profile()
        saved(pid, an_export([visit(1, "Office visit")]))
        jid, before = added(pid, an_export([visit(2, "Eye exam")])), rows(pid)
        mark, asked = review(pid, jid)["mark"], phone_try.shown

        def fails(db, *args):
            if db.in_transaction:
                raise KeyError("x")
            return asked(db, *args)
        phone_try.shown = fails   # weakened: no file is known that is shown at its review and not at its save, so the failure is put there by hand
        try:
            pressed(pid, jid, mark)
            r = review(pid, settled(pid, jid))
        finally:
            phone_try.shown = asked
        self.assertEqual((r["state"], r["said"], rows(pid)), ("failed", phone_try.CANT, before))
        self.assertEqual(set(pages(pid).values()), {200})


POOL = [None, True, False, 0, -1, 1, 3.7, 1e308, -1e308, 10**15, "", "x", "<b>hi</b>", "2026-01-01", "2026-01-01T10:00:00", "2026-01-01T10:00:00+14:00",
        "9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00", "2026-13-45", "24:00", "H", "<5", "1e400", "5-10", "\u202eevil", [], {}, [[]], [None], ["a"], [1, 2, 3],
        {"a": 1}, [["a", "b"]], "A" * 3000, "9" * 400, "\u0000"]
ADDED = ["folded", "ids", "same", "series", "rows", "keyDoc", "edited", "unlisted", "apart", "txtFlags", "conv", "watch", "synthetic", "imp", "hidden", "end",
         "by", "link", "type", "ver", "denied", "coverage", "merged"]


def places(x):
    """Every place in a JSON value: (what holds it, its key or index)."""
    for k, v in list(x.items() if isinstance(x, dict) else enumerate(x)):
        yield x, k
        if isinstance(v, (dict, list)):
            yield from places(v)


def exports():
    """The samples' records as an export has them, and one of what a person keeps beside them."""
    out = []
    for name in sorted(told.SAMPLES):
        pid = new_profile()
        jid = added(pid, told.SAMPLES[name]())
        data = json.loads(crypto.read_file(jobs.preview_path(pid, jid)))["data"]
        data.pop("watch", None)
        out.append(json.dumps(data))
        inside("POST", path(pid, jid, "discard"))
    by = {"at": 1770000000, "by": "rosalind"}
    meds = [{"id": 1, "t": "2025-01-08", "k": "med", "title": "Fictipril 5 mg", "key": "f:m:1"}, visit(2, "Office visit"), visit(3, "Eye exam")]
    out.append(json.dumps({"events": meds, "details": {"1": {"type": "med", "instructions": "One daily"}}, "labs": [], "costs": [],
                           "corrections": {"edits": [{"action": "rename", "key": "fict:visit:2", "value": {"title": "Check-up"}, **by},
                                                     {"action": "date", "key": "fict:visit:3", "value": {"t": "2026-01-11T10:00:00"}, **by}]},
                           "doses": [{"med": "fictipril", "t": "2026-01-01T08:00", "status": "taken", "amount": 1, "unit": "tablet", **by}],
                           "reminders": [{"med": "fictipril", "times": ["08:00"], "days": ["mo"], "from": "2026-01-01", **by}],
                           "medEntries": [{"key": "fictipril", "dose": "Half", **by}], "supply": [{"med": "fictipril", "usual_days": 30, **by}],
                           "familyHistory": [{"relation": "Mother", "conditions": [{"name": "Asthma"}], "key": "f:f:1"}], "clinicWeights": [["2026-01-01", 150.0, "x"]]}))
    return out


def changed(rnd, samples):
    data = json.loads(rnd.choice(samples))
    part = rnd.choice([("events", "details"), ("labs",), ("events",), ("details",), tuple(sorted(set(data) - {"events", "details", "labs"}))])
    at = [x for p in part if isinstance(data.get(p), (dict, list)) for x in places(data[p])]
    for _ in range(rnd.choice([1, 2, 4, 10, 30]) if at else 0):
        x, k = rnd.choice(at)
        x[rnd.choice(ADDED) if isinstance(x, dict) and rnd.random() < .2 else k] = copy.deepcopy(rnd.choice(POOL))
    return data


class Any(unittest.TestCase):
    """One seed's files after another in a profile with records of its own."""
    N = 24

    def held(self, pid):
        """The records, as the web page has them."""
        with database() as db:
            return records.assemble(db, pid)

    def run_seed(self, seed, n):
        rnd, ends = random.Random(seed), collections.Counter()
        samples = exports()
        pid = new_profile()
        saved(pid, told.SAMPLES["mychart"]())
        for i in range(n):
            data = changed(rnd, samples)
            with self.subTest(seed=seed, n=i):
                before, was = rows(pid), self.held(pid)
                r = review(pid, jid := added(pid, an_export([]) | {"data.json": json.dumps(data)}))
                ends[r["state"]] += 1
                if opened := {a["id"]: a["options"][0]["value"] for a in r["asks"] if a["must"] and a["picked"] is None}:
                    r = answer(pid, jid, opened).json()
                if not r["can_add"]:
                    self.assertEqual(rows(pid), before)
                    inside("POST", path(pid, jid, "discard"))
                    continue
                self.assertEqual(pressed(pid, jid).status_code, 200)
                r = review(pid, settled(pid, jid))
                ends[r["state"]] += 1
                self.assertIn((r["state"], r["said"]), (("saved", None), ("failed", phone_try.CANT)))
                self.assertEqual({u: s for u, s in pages(pid).items() if s != 200}, {})
                if r["state"] == "saved" and r["import"]:
                    self.assertEqual(inside("POST", f"/api/profiles/{pid}/imports/{r['import']}/undo").status_code, 200)
                    self.assertEqual({u: s for u, s in pages(pid).items() if s != 200}, {})
                    self.assertEqual(self.held(pid), was)
                    self.assertEqual({t: len(x) for t, x in rows(pid).items()}, {t: len(x) for t, x in before.items()})
        self.assertEqual(imports(pid), 1)
        return ends

    def test_from_fixed_seeds(self):
        ends = sum((self.run_seed(seed, self.N) for seed in (1, 2)), collections.Counter())
        self.assertGreater(min(ends["failed"], ends["saved"]), 10, ends)   # some of each, or this shows little


if __name__ == "__main__":
    unittest.main(verbosity=2)
