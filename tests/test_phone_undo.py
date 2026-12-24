#!/usr/bin/env python3
"""Undo in the phone app (server/phone_undo.py): it takes back everything an import wrote for the profile, in every table,
while it's still as the import left it. What the person changed since is theirs: it stays, and is said.

- The rule is read from the schema: a table added later is taken back too, or named with the reason it isn't.
- An export with something of every kind, added to a profile with records of its own and undone: every table and every file
  as before.
- An import never keeps its own undo from working: a merge it brought, a note or records that can't be read.
- What can't be read any more closes neither the list nor the Undo: it goes with it, or stays and is said, one value at a time.
- What hangs on a medication goes where the medication goes; a schedule or a dose left without one is said by name.

The corrections and choices of several imports undone in any order are tests/test_phone_add.py's.

Fictional data only.

  python3 tests/test_phone_undo.py
"""
import atexit, contextlib, hashlib, json, logging, os, random, re, shutil, sqlite3, struct, sys, unittest, zlib
from datetime import date, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_add as adding   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)
from test_phone_add import CSV, PDF, TMP, inside, job, mode, new_profile, sealed_files, undone, zipped   # noqa: E402,F401

from server import atrest, crossmatch, crypto, db as dbm, doccat, edits, export, family, history, jobs, journal_photos, med_reminders, medications   # noqa: E402
from server import phone_damage, phone_undo, records, sandbox, settings, visitprep   # noqa: E402

atexit.register(shutil.rmtree, TMP, True)
OLD, NEW, SOON = ((date.today() + timedelta(days=n)).isoformat() for n in (-60, -5, 30))
BY = {"at": 1770000000, "by": "rosalind"}
# what an import and its undo leave of themselves: the import, its upload and job, the history and the log
BOOKS = {"imports", "uploads", "jobs", "import_undos", "activity"}


SCRAP = crypto.FIELD + "A" * 56   # looks sealed, and opens with no key


def setUpModule():
    adding.setUpModule()


def tearDownModule():
    adding.tearDownModule()


def png(n):
    """A small picture of its own for each n."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(bytes([0, n, n, 0, n, n]))) + chunk(b"IEND", b"")


def opened(table, row):
    sealed = {col for t, _, col in atrest.FIELDS if t == table}
    return {k: crypto.dec(v) if k in sealed and v is not None else v for k, v in dict(row).items()}


def tables(db):
    """Each table of the schema with a column profile_id."""
    names = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
    return [t for t in names if any(c[1] == "profile_id" for c in db.execute(f"PRAGMA table_info({t})"))]


def everything(pid):
    """Every row of the profile in every table but BOOKS, as it opens, every file of its folder, and the records as served."""
    with mode.database() as db:
        out = {t: [opened(t, r) for r in db.execute(f"SELECT * FROM {t} WHERE profile_id=? ORDER BY rowid", (pid,))] for t in tables(db) if t not in BOOKS}
        for t in ("labmaps", "csv_maps", "unit_choices"):
            out[t] = [{k: v for k, v in r.items() if k != "used"} for r in out[t]]   # (when an import was last read with it)
        out["served"] = json.loads(records.served(db, pid) or "null", object_hook=lambda x: {k: v for k, v in x.items() if k != "rev"})   # (another each time a row is sealed)
    base, out["files"] = os.path.join(TMP, "profiles", str(pid)), {}
    for top, _, names in os.walk(base):
        for n in names:
            with open(os.path.join(top, n), "rb") as f:
                out["files"][os.path.relpath(os.path.join(top, n), base)] = hashlib.sha256(f.read()).hexdigest()
    return out


def rows_of(pid, table):
    with mode.database() as db:
        return {r["id"]: opened(table, r) for r in db.execute(f"SELECT * FROM {table} WHERE profile_id=?", (pid,))}


def dump():
    """All that the database holds."""
    with mode.database() as db:
        return "\n".join(db.iterdump())


def named(pid):
    with mode.database() as db:
        return db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]


def an_export(events=(), details=None, corrections=None, files=None, **more):
    data = {"events": list(events), "details": details or {}, "labs": [], "costs": [], "corrections": corrections or {}, **more}
    return {"export.zip": zipped({"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps(data).encode(), **(files or {})})}


def record(i, title, day="2026-02-14", k="visit"):
    return {"id": i, "t": day + "T10:00:00", "k": k, "title": title, "sub": "", "key": f"f:{i}"}


def edit(action, i, was, **value):
    """A correction of record(i) as an export has it (was: the record)."""
    more = {k: value.pop(k) for k in ("other",) if k in value}
    return {"action": action, "key": f"f:{i}", "value": {"was": {k: was[k] for k in ("k", "t", "title")}, **value}, **more, **BY}


def full(n, held):
    """An export with something of every kind export.restore puts back, its nth of the kind (n: 1 to 9), but for held
    (what the profile holds already that it changes: {"mother": a key, "results": two})."""
    k = lambda i: f"f:{i}"   # noqa: E731
    own = f"own:0123456789abcde{n}"
    here = [record(i, t, d, k_) for i, t, d, k_ in ((1, "Infusion", "2026-02-14", "visit"), (2, "Office visit", "2026-01-05", "visit"), (3, "Eye exam", "2026-01-06", "visit"),
                                                    (4, "Hospital stay", "2026-01-07", "stay"), (5, "Skin check", "2026-01-09", "visit"), (6, "Fictipril 5 mg", OLD, "med"),
                                                    (7, "Claimed", "2026-01-10", "claim"))]
    was = {x["id"]: x for x in here}
    new = [record(n * 10 + i, f"{t} {n}", f"2026-03-{n * 2 + i:02}", kind) for i, (t, kind) in enumerate((("New visit", "visit"), ("Letter", "letter"), ("Fictinol 5 mg", "med")))]
    fix = {} if not held else {
        "edits": [{"action": "kind_rule", "key": "rule:1", "value": {"from": "visit", "k": "procedure", "title": "Infusion", "source": "upload|sanguity"}, "moved": [k(1)], **BY},
                  edit("rename", 2, was[2], title="Check-up"), edit("hide", 3, was[3]), edit("date", 5, was[5], t="2026-01-11T10:00:00"),
                  edit("not_stay", 4, was[4]), edit("rename", 6, was[6], title="Otheramide 5 mg"),
                  edit("merge", 5, was[5], other=new[0]["key"])],
        "same": [{"a": held["results"][0], "b": held["results"][1], "same": False, "value": {}, **BY}], "marks": [{"key": k(7), "value": {"hsa": True}, **BY}],
        "labmaps": [{"importer": "csv", "name": "HGB x", "unit": "g/dL", "loinc": "", "target": "Hemoglobin", "checked": True, **BY}],
        "refiled": [{"key": "f:s:2", "name": "Plumbine", "unit": "ng/mL", "as": "Lead"}],
        "look": [{"kind": "not_same_visit", "of": "event", "key": k(2), "other": k(3), "value": {"batch": "0123456789abcdef", "n": 1}, **BY}],
        "columns": [{"headers": ["When", "What", "How much", "Of"], "columns": {"0": "date", "1": "test", "2": "value", "3": "unit"}, **BY}],
        "units": [{"test": "Quixotin", "unit": "ng/mL", "loinc": "", "choice": "apart", "to_unit": "mmol/L", **BY}]}
    by = {"at": 1770000000 + n, "by": "rosalind"}
    appt = {"ident": f"k:f:appt:{n}", "title": f"Eye exam {n}", "t": f"{SOON}T10:00:00"}
    item = lambda i, text, **x: {"id": i, "kind": "question", "text": f"{text} {n}?", **x, **by}   # noqa: E731
    med, kept = ("otheramide", "fictinol") if held else ("fictipril", "fictipril")
    more = {"journal": [{"id": 1, "kind": "note", "t": f"2026-01-0{n}T10:00", "title": "Kept", "note": f"Fictional {n}",
                         "photos": [{"file": "journal/photos/1.png", "alt": "A rash", "spot": {"name": f"Left arm {n}"}}, {"file": "journal/photos/2.png"}], **by},
                        {"id": 2, "kind": "side_effect", "t": f"2026-01-0{n}T11:00", "title": "Fictional rash", "med": med.title(), **by}],
            "doses": [{"med": med, "name": med.title(), "t": f"2026-01-0{n}T08:00", "status": "taken", **by}],
            "reminders": [{"med": med, "name": med.title(), "times": [f"0{n}:00"], "days": ["mo"], "from": "2026-01-01", "tz": "UTC", **by}],
            "medEntries": [{"key": kept, "hidden": True, **by}, {"key": own, "own": True, "name": f"Fictin {n}", "start": "2026-01-01", **by}],
            "supply": [{"med": kept, "usual_days": 30, **by}],
            "costPlans": [{"id": 1, "start": f"202{n}-01-01", "deductible": 500, "oop": 2000}], "costBills": [{"id": 1, "service": f"2026-01-0{n}", "provider": "Fict Clinic", "amount": 20}],
            "familyEntries": [*([{"key": held["mother"], "hidden": True, **by}] if held else []),
                              {"key": own, "own": True, "relation": "Sister", "conditions": [{"name": "Asthma"}], **by}],
            "insurance": [{"name": f"Fict Plan {n}", "member": "F1", "front": "insurance/1.png", "back": "insurance/2.png", **by}],
            "followups": [{"id": 1, "text": f"Call back {n}", **by}], "requests": [{"id": 1, "to": "Fict Clinic", "what": "Notes", "sent": f"2026-01-0{n}", **by}],
            "appeals": [{"id": 1, "claim": k(7), "care": "after", **by}, {"id": 2, "claim": k(7), "care": "after", "prev": 1, **by}],
            "prep": [{"appt": None, "items": [item(1, "A general question")]}, {"appt": appt, "items": [item(2, "A question"), item(3, "Another", carried_from=2)]}],
            "docCatalog": [{"key": k(n * 10 + 1), "kind": "report", "note": "Read this first", "tags": [f"Eyes {n}"], **by}], "docTags": [{"name": f"Eyes {n}", "colour": 1}],
            "docLinks": [{"doc": k(n * 10 + 1), "rec": rec, "state": "linked"} for rec in ({"type": "event", "key": k(2)}, {"type": "journal", "id": 1}, {"type": "bill", "id": 1})],
            "docRules": [{"match": "any", "field": "text", "words": f"retina {n}", "tags": [f"Eyes {n}"]}]}
    files = {"journal/photos/1.png": png(n), "journal/photos/2.png": png(n + 20), "insurance/1.png": png(n + 40), "insurance/2.png": png(n + 60), "documents/a.pdf": PDF + b"%" + bytes([n]),
             export.ONLY_ME: json.dumps([{"appt_ident": None, "items": [item(9, "Only for me")]}]).encode()}
    labs = [{"name": "Quixotin", "unit": "ng/mL", "key": "f:s:1", "pts": [["2025-03-14T09:00:00", 12, None, None, "", "12", ""], ["2025-04-14T09:00:00", 13, None, None, "", "13", ""]]},
            {"name": "Plumbine", "unit": "ng/mL", "key": "f:s:2", "pts": [["2025-03-14T09:00:00", 4, None, None, "", "4", ""]]}]
    out = an_export([*([] if held else here), *new], {str(n * 10 + 1): {"type": "file", "url": "documents/a.pdf", "ext": "pdf"}}, fix, files, **more)
    data = {"labs": [{"name": f"Newtin {n}", "unit": "ng/mL", "key": f"f:s:{n}0", "pts": [["2026-03-14T09:00:00", 4, None, None, "", "4", ""]]}] if held else labs,
            "familyHistory": [] if held else [{"relation": "Mother", "name": "Ann", "conditions": [{"name": "Asthma"}], "key": "f:fam:1"}]}
    return out, {**json.loads(unzipped(out)["data.json"]), **data}, files


def unzipped(files):
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(files["export.zip"])) as z:
        return {n: z.read(n) for n in z.namelist()}


def earlier(pid):
    """The profile's imports so far as an earlier build noted them, without what each was set on."""
    with mode.database() as db, dbm.transaction(db):
        for i, note in db.execute("SELECT id, note FROM imports WHERE profile_id=? AND note IS NOT NULL", (pid,)).fetchall():
            db.execute("UPDATE imports SET note=? WHERE id=?", (records._enc({k: v for k, v in records._dec(note).items() if k != "of"}), i))


class Undo(adding.Adding):
    maxDiff = 6000

    def added(self, pid, files):
        """files added through the routes, every question of the review answered with its first choice."""
        j, at = self.reviewed(pid, files), f"/api/profiles/{pid}/jobs"
        r = inside("GET", f"{at}/{j['id']}/review").json()
        if opened_ := {a["id"]: a["options"][0]["value"] for a in r["asks"] if a["must"] and a["picked"] is None}:
            self.assertEqual(inside("POST", f"{at}/{j['id']}/review", {"answers": opened_}).status_code, 200)
        j = adding.saved(pid, j["id"])
        self.assertEqual(j["state"], "done", j)
        self.assertIsNotNone(j["import_id"], "something to undo")
        return j["import_id"]

    def full(self, pid, n, held=None):
        _, data, files = full(n, held)
        return self.added(pid, {"export.zip": zipped({"README.txt": b"Sanguity export: a fictional one\n", "data.json": json.dumps(data).encode(), **files})})

    def undo(self, pid, iid):
        r = undone(pid, iid)
        self.assertEqual(r.status_code, 200, r.body)
        return r.json().get("note")

    def note(self, pid, iid):
        return next(x["note"] for x in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"] if x["id"] == iid)

    def told(self, pid, iid):
        """What undoing the import would leave, as its review says it once it's saved, and as the history does."""
        with mode.database() as db:
            jid = db.execute("SELECT id FROM jobs WHERE import_id=?", (iid,)).fetchone()[0]
        r = inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()
        self.assertEqual((r["state"], r["import"]), ("saved", iid))
        return r["stays"], self.note(pid, iid)

    def held(self, pid):
        with mode.database() as db:
            data = records.assemble(db, pid, raw=True)
            s = next(x for x in data["labs"] if x["name"] == "Quixotin")
            return {"results": [crossmatch.result_key(s, i) for i in range(2)], "mother": next(family.entry_key(x) for x in data["familyHistory"] if x["relation"] == "Mother")}

    def medications(self, pid):
        return inside("GET", f"/api/profiles/{pid}/phone/medications").json()["now"]

    def scheduled(self, pid, key):
        r = inside("POST", f"/api/profiles/{pid}/phone/medications/{key}/schedule",
                   {"times": [{"at": "23:58", "amount": 1, "unit": "tablets"}], "days": list(med_reminders.DAYS), "from": OLD, "on": True})
        self.assertEqual(r.status_code, 201, r.body)

    def dosed(self, pid, name, day=NEW):
        """A dose logged by hand of the medication of that name."""
        with mode.database() as db, dbm.transaction(db):
            return db.execute("INSERT INTO med_doses(profile_id, body, created_name, created) VALUES(?, ?, 'me', ?)",
                              (pid, records._enc({"med": medications.med_key(name), "name": name, "t": f"{day}T08:00", "status": "taken"}), dbm.now())).lastrowid

    def rename(self, pid, name, title):
        """The person's own rename of the newest listing of the medication of that name. -> the correction's id"""
        with mode.database() as db:
            i = medications._newest(next(m for m in medications.of_records(db, pid) if m["name"] == name))
        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": i, "title": title})
        self.assertEqual(r.status_code, 201, r.body)
        return r.json()["id"]

    def hangs(self, pid):
        """{table: the medications its rows are kept for, by key}."""
        keys = {t: sorted(json.loads(r["body"]).get(f) or "" for r in rows_of(pid, t).values()) for t, f in phone_undo.BY_MED.items()}
        return {t: ks for t, ks in keys.items() if any(ks)}

    def reminders(self, pid):
        """How many reminders the phone is given for the profile, as if it were alone: it's given so many at most, of all of them, and those of
        an earlier test's would take the places of these."""
        with mode.database() as db, dbm.transaction(db):
            others = [i for (i,) in db.execute("SELECT id FROM med_reminders WHERE profile_id<>? AND NOT paused", (pid,)).fetchall()]
            db.executemany("UPDATE med_reminders SET paused=1 WHERE id=?", [(i,) for i in others])
        try:
            return sum(x["profile"] == pid for x in inside("GET", "/api/phone/reminders").json()["reminders"])
        finally:
            with mode.database() as db, dbm.transaction(db):
                db.executemany("UPDATE med_reminders SET paused=0 WHERE id=?", [(i,) for i in others])


class Rule(Undo):
    def test_every_table_is_taken_back_or_named(self):
        """Each table with rows of a profile, by its own column or by what it hangs on, is noted, or in NOT_NOTED with why."""
        with mode.database() as db:
            names = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            to = {t: {r[2] for r in db.execute(f"PRAGMA foreign_key_list({t})")} for t in names}
            theirs = set(tables(db))
            while more := {t for t in names if t not in theirs and to[t] & theirs}:
                theirs |= more
            noted = set(phone_undo.tables(db))
        self.assertEqual(noted | set(phone_undo.NOT_NOTED), theirs)
        self.assertEqual(noted & set(phone_undo.NOT_NOTED), set())
        self.assertEqual(noted, set(phone_undo.WORDS), "a table's words, for what stays of it")
        for t, why in phone_undo.NOT_NOTED.items():
            self.assertGreater(len(why), 10, t)

    def test_a_full_export_leaves_nothing(self):
        """Something of every kind, beside records and rows of the profile's own; then what the profile had goes too."""
        pid = new_profile()
        empty = everything(pid)
        first = self.full(pid, 1)
        held, before = self.held(pid), everything(pid)
        second = self.full(pid, 2, held)
        now = everything(pid)
        with mode.database() as db:
            for t in phone_undo.tables(db):
                if t != "settings":   # (a payments file's: below)
                    self.assertGreater(len(now[t]), len(before[t]), t)
        self.assertEqual(sum(f.startswith(("journal/", "insurance/")) for f in set(now["files"]) - set(before["files"])), 4)
        self.assertIsNone(self.note(pid, second))
        self.assertIsNone(self.undo(pid, second))
        after = everything(pid)
        for k in before:
            self.assertEqual(after[k], before[k], k)
        self.assertIsNone(self.undo(pid, first))
        after = everything(pid)
        for k in empty:
            self.assertEqual(after[k], empty[k], k)

    def test_two_of_them_in_the_other_order(self):
        pid = new_profile()
        self.full(pid, 1)
        held, before = self.held(pid), everything(pid)
        second = self.full(pid, 2, held)
        third = self.full(pid, 3, held)
        self.undo(pid, second)
        self.assertTrue(rows_of(pid, "journal"))
        self.undo(pid, third)
        after = everything(pid)
        for k in before:
            self.assertEqual(after[k], before[k], k)

    def test_a_medication_ended_or_hidden_by_an_import_is_back(self):
        """The person's own medication, with its schedule: hidden or stopped by a line of an export, there again after Undo."""
        for what in ({"hidden": True}, {"stop": NEW}):
            with self.subTest(what):
                pid = new_profile()
                visits = [record(i, f"Checkup {i}", f"2026-02-{i:02}") for i in range(2, 27)]
                self.added(pid, an_export([record(1, "Fictipril 5 mg", OLD, "med"), *visits]))
                (mine,) = self.medications(pid)
                self.scheduled(pid, mine["key"])
                before, n = everything(pid), self.reminders(pid)
                self.assertGreater(n, 0)
                iid = self.added(pid, an_export([record(900, "Flu shot", "2026-03-01")], corrections={"edits": [edit("rename", x["id"], x, title=f"Check-up {x['id']}") for x in visits]},
                                                medEntries=[{"key": medications.med_key(mine["name"]), **what, **BY}]))
                self.assertEqual((self.medications(pid), self.reminders(pid)), ([], 0))
                self.assertIsNone(self.undo(pid, iid))
                self.assertEqual((everything(pid), self.reminders(pid)), (before, n))

    def test_what_the_person_changed_since_stays_and_is_said(self):
        pid = new_profile()
        self.full(pid, 1)
        before = {t: set(rows_of(pid, t)) for t in ("journal", "journal_photos", "med_doses", "followups")}
        iid = self.full(pid, 2, self.held(pid))
        with mode.database() as db, dbm.transaction(db):
            mine = {}
            for t in ("journal", "med_doses", "followups"):
                mine[t] = max(i for i in rows_of(pid, t) if i not in before[t] and (t != "journal" or json.loads(rows_of(pid, t)[i]["body"])["kind"] == "note"))
                body = {**json.loads(rows_of(pid, t)[mine[t]]["body"]), "note": "In my own words"}
                db.execute(f"UPDATE {t} SET body=?, changed=? WHERE id=?", (crypto.enc(json.dumps(body)), dbm.now(), mine[t]))
        said = "You changed or used part of what this import brought, and that stays: 1 journal entry, 1 logged dose and 1 follow-up."
        self.assertEqual(self.note(pid, iid), said)
        self.assertEqual(self.undo(pid, iid), said)
        self.assertEqual(self.note(pid, iid), said, "in the history too")
        for t, i in mine.items():
            self.assertEqual(set(rows_of(pid, t)) - before[t], {i}, t)
        photos = {i: r for i, r in rows_of(pid, "journal_photos").items() if i not in before["journal_photos"]}
        self.assertEqual({r["entry_id"] for r in photos.values()}, {mine["journal"]}, "an entry's photos stay with it")
        self.assertEqual(len(photos), 2)
        for r in photos.values():
            self.assertTrue(os.path.isfile(os.path.join(journal_photos.folder(pid), r["file"])))
        self.assertFalse([x for x in rows_of(pid, "insurance_plans").values() if "Fict Plan 2" in x["body"]])

    def test_the_review_the_history_and_undo_say_the_same(self):
        """Of an export with something of every kind: untouched, all of it goes; what the person changed or hung something on stays."""
        def untouched(db, pid, new):
            pass

        def theirs(db, pid, new):
            for t in ("med_reminders", "journal", "med_doses", "cost_bills"):
                i = max(new[t])
                db.execute(f"UPDATE {t} SET body=?, changed=? WHERE id=?", (records._enc({**json.loads(rows_of(pid, t)[i]["body"]), "note": "In my own words"}), dbm.now(), i))

        def hung(db, pid, new):
            doc = min(rows_of(pid, "doc_catalog").items(), key=lambda x: x[0])
            db.execute("UPDATE doc_catalog SET body=? WHERE id=?", (records._enc({**json.loads(doc[1]["body"]), "tags": [max(new["doc_tags"])]}), doc[0]))
        yours = "You changed or used part of what this import brought, and that stays: "
        for do, said in ((untouched, None), (theirs, f"{yours}1 schedule line, 1 journal entry, 1 logged dose and 1 bill."), (hung, f"{yours}1 document tag.")):
            with self.subTest(do.__name__):
                pid = new_profile()
                self.full(pid, 1)
                names = ("med_reminders", "journal", "med_doses", "cost_bills", "doc_tags")
                was = {t: set(rows_of(pid, t)) for t in names}
                iid = self.full(pid, 2, self.held(pid))
                self.assertEqual(self.told(pid, iid), (None, None), "as it's saved")
                with mode.database() as db, dbm.transaction(db):
                    do(db, pid, {t: set(rows_of(pid, t)) - was[t] for t in names})
                self.assertEqual(self.told(pid, iid), (said, said))
                self.assertEqual(self.undo(pid, iid), said)
                left = {t: len(set(rows_of(pid, t)) - was[t]) for t in names}
                self.assertEqual(left, {t: int(bool(said) and phone_undo.WORDS[t][0] in said) for t in names}, "and that's what is left")
                self.assertEqual(self.note(pid, iid), said, "in the history once it's undone")

    def test_what_holds_something_of_the_persons_stays(self):
        """An appointment's prep with a question they added, a tag on a document of theirs, a spot of their photo."""
        pid = new_profile()
        self.full(pid, 1)
        was = {t: set(rows_of(pid, t)) for t in ("visit_preps", "visit_prep_items", "doc_tags", "journal_spots")}
        iid = self.full(pid, 2, self.held(pid))
        with mode.database() as db, dbm.transaction(db):
            me = db.execute("SELECT * FROM users").fetchone()
            new = {t: next(iter(set(rows_of(pid, t)) - ids)) for t, ids in was.items() if t != "visit_prep_items"}
            mine = db.execute("INSERT INTO visit_prep_items(prep_id, profile_id, position, body, created_by, created_name, created) VALUES(?, ?, 9, ?, ?, 'me', 1)",
                              (new["visit_preps"], pid, visitprep._seal({"kind": "question", "text": "Mine?"}), me["id"])).lastrowid
            doc, photo = min(rows_of(pid, "doc_catalog").items(), key=lambda x: x[0]), min(rows_of(pid, "journal_photos"))
            db.execute("UPDATE doc_catalog SET body=? WHERE id=?", (records._enc({**json.loads(doc[1]["body"]), "tags": [new["doc_tags"]]}), doc[0]))
            db.execute("UPDATE journal_photos SET spot_id=? WHERE id=?", (new["journal_spots"], photo))
        said = self.undo(pid, iid)
        self.assertEqual(said, "You changed or used part of what this import brought, and that stays: 1 place of a photo, 1 appointment's visit prep and 1 document tag.")
        for t, i in new.items():
            self.assertEqual(set(rows_of(pid, t)) - was[t], {i}, t)
        self.assertEqual(set(rows_of(pid, "visit_prep_items")) - was["visit_prep_items"], {mine})
        self.assertEqual(rows_of(pid, "journal_photos")[photo]["spot_id"], new["journal_spots"])

    def test_a_file_another_row_names_stays(self):
        pid = new_profile()
        self.full(pid, 1)
        with mode.database() as db, dbm.transaction(db):   # as only a backup made by hand has
            iid = db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
            card = next(iter(rows_of(pid, "insurance_plans").values()))
            db.execute("INSERT INTO insurance_plans(profile_id, body, front, front_type, created_name, created) VALUES(?, ?, ?, 'png', 'me', 1)",
                       (pid, crypto.enc(json.dumps({"name": "Mine", "member": "1", "group": "", "phones": []})), card["front"]))
        self.undo(pid, iid)
        self.assertEqual([f for f in everything(pid)["files"] if not f.startswith("watch")], [f"insurance/{card['front']}"])

    def test_an_undo_that_fails_keeps_the_files(self):
        pid = new_profile()
        iid = self.full(pid, 1)
        before = everything(pid)
        with mock.patch.object(records, "drop", side_effect=adding.FULL):   # weakened: no room, half-way through the undo
            self.assertGreaterEqual(undone(pid, iid).status_code, 500)
        self.assertEqual(everything(pid), before)

    def test_a_setting_and_a_row_it_took_out(self):
        """What it remembered of a payments file goes back to what was remembered, and a row it removed is there again."""
        choice = lambda word: {"csv": {"words": [word]}}   # noqa: E731
        for theirs in (None, "clinic"):
            for removes in (False, True):
                with self.subTest(theirs=theirs, removes=removes), mode.database() as db:
                    pid = new_profile()
                    with dbm.transaction(db):
                        me = db.execute("SELECT * FROM users").fetchone()
                        if theirs:
                            settings.put(db, "costs.paymentChoices", choice(theirs), pid=pid, by=me["id"])
                        db.execute("INSERT INTO followups(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, crypto.enc('{"text": "Mine"}')))
                    before = everything(pid)
                    with dbm.transaction(db):
                        was = phone_undo.before(db, pid)
                        iid = records.store(db, pid, {"events": [record(1, "New")], "details": {}, "labs": [], "costs": []}, "upload", fmt="csv")
                        settings.put(db, "costs.paymentChoices", choice("pharmacy"), pid=pid, by=me["id"])
                        if removes:
                            db.execute("DELETE FROM followups WHERE profile_id=?", (pid,))
                        phone_undo.keep(db, pid, iid, was)
                    self.assertNotEqual(everything(pid)["settings"], before["settings"])
                    history.undo(db, pid, iid, me)
                    after = everything(pid)
                    self.assertEqual(after, before)


class Medications(Undo):
    def renamed(self, pid):
        """An export that gives a medication here another name, and brings a newer listing of it. -> its import"""
        was, new = record(1, "Fictionamide 5 mg", OLD, "med"), record(2, "Fictionamide 5 mg", NEW, "med")
        self.added(pid, an_export([was]))
        before = self.medications(pid)
        iid = self.added(pid, an_export([new], corrections={"edits": [edit("rename", x["id"], x, title="Otheramide 5 mg") for x in (was, new)]}))
        (now,) = self.medications(pid)
        self.assertEqual((now["name"], before[0]["name"]), ("Otheramide 5 mg", "Fictionamide 5 mg"))
        return iid, now["key"], before[0]["key"]

    def test_a_schedule_set_since_follows_its_medication_back(self):
        pid = new_profile()
        iid, key, old = self.renamed(pid)
        self.scheduled(pid, key)
        n = self.reminders(pid)
        self.assertGreater(n, 0)
        self.assertIsNone(self.undo(pid, iid))
        self.assertEqual([m["key"] for m in self.medications(pid)], [old])
        self.assertEqual([json.loads(r["body"])["med"] for r in rows_of(pid, "med_reminders").values()], ["fictionamide"])
        self.assertEqual(self.reminders(pid), n)

    def test_an_entry_of_ones_own_a_file_brought(self):
        """It's the person's to remove, changed or not. The import's undo then has nothing left to say of it or its schedule, and
        the same export brings it again, as its review says; each import's undo takes back its own alone."""
        by, key = {"at": 1770000000, "by": "rosalind"}, "own:0123456789abcdef"
        file = lambda: an_export([record(1, "Infusion")], medEntries=[{"key": key, "own": True, "name": "Fictinol", "start": OLD, **by}],   # noqa: E731
                                 reminders=[{"med": key, "name": "Fictinol", "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", **by}])
        rows = lambda pid: (len(rows_of(pid, "med_entries")), len(rows_of(pid, "med_reminders")))   # noqa: E731
        for changed in (False, True):
            for first_undone_last in (False, True):
                with self.subTest(changed=changed, first_undone_last=first_undone_last):
                    pid = new_profile()
                    first = self.added(pid, file())
                    page = f"/api/profiles/{pid}/phone/medications/{self.medications(pid)[0]['key']}"
                    own = inside("GET", page).json()["own"]
                    at = f"/api/profiles/{pid}/medications/own/{own['id']}"
                    if changed:
                        self.assertEqual(inside("PUT", at, {**own["fields"], "note": "Mine", "was": own["was"]}).status_code, 200)
                    self.assertIsNone(inside("GET", page).json()["own"]["remove"]["refused"])
                    self.assertEqual((inside("DELETE", at).status_code, rows(pid), self.reminders(pid)), (200, (0, 0), 0))
                    # the same export again
                    j = self.reviewed(pid, file())
                    r = inside("GET", f"/api/profiles/{pid}/jobs/{j['id']}/review").json()
                    second = adding.saved(pid, j["id"])["import_id"]
                    self.assertIsNotNone(second)
                    self.assertEqual((rows(pid), len(self.medications(pid))), ((1, 1), 1))
                    self.assertGreater(self.reminders(pid), 0)
                    if first_undone_last:
                        self.assertIsNone(self.undo(pid, second))
                        self.assertEqual(rows(pid), (0, 0))
                        self.assertIsNone(self.undo(pid, first))
                    else:
                        self.assertIsNone(self.undo(pid, first))
                        self.assertEqual((rows(pid), len(self.medications(pid))), ((1, 1), 1), "the second import's stays")
                        self.assertIsNone(self.undo(pid, second))
                    self.assertEqual((rows(pid), self.medications(pid), self.hangs(pid)), ((0, 0), [], {}))

    def test_an_entry_of_ones_own_changed_since_whose_schedule_goes(self):
        """The medication stays, as the person changed it, and Undo says that the file's schedule and doses of it are gone."""
        key, by = "own:0123456789abcdef", {"at": 1770000000, "by": "rosalind"}
        line = {"med": key, "name": "Fictinol", "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", **by}
        dose = lambda day: {"med": key, "name": "Fictinol", "t": f"2026-02-0{day}T08:00", "status": "taken", **by}   # noqa: E731
        stays = "You changed or used part of what this import brought, and that stays: 1 medication you added or changed."
        for more, mine, then, since in (
                ({"reminders": [line]}, False, "Its schedule came from the file and goes, so it won't remind any more.", "Its schedule came from the file and is gone, so it no longer reminds."),
                ({"reminders": [line], "doses": [dose(1), dose(2)]}, False, "Its schedule and 2 logged doses came from the file and go, so it won't remind any more.",
                 "Its schedule and 2 logged doses came from the file and are gone, so it no longer reminds."),
                ({"doses": [dose(1)]}, False, "Its 1 logged dose came from the file and goes.", "Its 1 logged dose came from the file and is gone."),
                ({"reminders": [{**line, "paused": True}]}, False, "Its schedule came from the file and goes.", "Its schedule came from the file and is gone."),
                ({"reminders": [line]}, True, "Part of its schedule came from the file and goes.", "Part of its schedule came from the file and is gone."),
                ({}, False, "", "")):
            with self.subTest(more, mine=mine):
                pid = new_profile()
                iid = self.added(pid, an_export([record(1, "Infusion")], medEntries=[{"key": key, "own": True, "name": "Fictinol", "start": OLD, **by}], **more))
                page = self.medications(pid)[0]["key"]
                own = inside("GET", f"/api/profiles/{pid}/phone/medications/{page}").json()["own"]
                r = inside("PUT", f"/api/profiles/{pid}/medications/own/{own['id']}", {**own["fields"], "strength": "10 mg", "was": own["was"]})
                self.assertEqual(r.status_code, 200, r.body)
                if mine:
                    self.scheduled(pid, page)
                self.assertEqual(self.told(pid, iid), (f"{stays} {then}".strip(),) * 2)
                self.assertEqual(self.undo(pid, iid), f"{stays} {since}".strip())
                self.assertEqual(self.note(pid, iid), f"{stays} {since}".strip(), "in the history too")
                self.assertEqual((len(self.medications(pid)), len(rows_of(pid, "med_reminders")), len(rows_of(pid, "med_doses"))), (1, int(mine), 0))
                self.assertEqual(self.reminders(pid) > 0, mine)

    def test_two_of_ones_own_changed_since(self):
        """Each is named, and a damaged line beside them is no reason to say nothing."""
        by, keys = {"at": 1770000000, "by": "rosalind"}, {f"own:{n}123456789abcdef": name for n, name in enumerate(("Fictinol", "Fictin"))}
        pid = new_profile()
        iid = self.added(pid, an_export([record(1, "Infusion")], medEntries=[{"key": k, "own": True, "name": name, "start": OLD, **by} for k, name in keys.items()],
                                        reminders=[{"med": k, "name": name, "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", **by} for k, name in keys.items()]))
        for m in self.medications(pid):
            own = inside("GET", f"/api/profiles/{pid}/phone/medications/{m['key']}").json()["own"]
            self.assertEqual(inside("PUT", f"/api/profiles/{pid}/medications/own/{own['id']}", {**own["fields"], "strength": "10 mg", "was": own["was"]}).status_code, 200)
        with mode.database() as db, dbm.transaction(db):
            for body in (SCRAP, records._enc({"med": ["own"]})):
                db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, body))
        self.assertEqual(self.undo(pid, iid), "You changed or used part of what this import brought, and that stays: 2 medications you added or changed. "
                         + " ".join(f"“{name}”'s schedule came from the file and is gone, so it no longer reminds." for name in keys.values()))

    def test_a_document_linked_to_ones_own(self):
        """Removing the medication asks with it named, and takes the link alone; the import it's of is undone as ever."""
        pid = new_profile()
        iid = self.full(pid, 1)
        eid, page = inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictizole", "start": OLD}).json().values()
        links, docs = len(rows_of(pid, "doc_links")), len(rows_of(pid, "doc_catalog"))
        with mode.database() as db, dbm.transaction(db):
            doccat.link(db, pid, "f:11", {"type": "med", "id": eid}, db.execute("SELECT id FROM users").fetchone()[0], False)
            records._bump(db, pid)
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/medications/{page}").json()["own"]["remove"],
                         {"asks": "It goes from your medications. The document linked to it stays.", "refused": None})
        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/medications/own/{eid}").status_code, 200)
        self.assertEqual((len(rows_of(pid, "doc_links")), len(rows_of(pid, "doc_catalog"))), (links, docs))
        self.assertIsNone(self.undo(pid, iid))

    def test_what_is_left_without_its_medication_is_said_by_name(self):
        """A schedule or a dose the person set on a medication only the import had; not one there was none of before it."""
        own = {"key": "own:0123456789abcdef", "own": True, "name": "Fictin", "start": OLD, **BY}
        for brought, more in ((an_export([record(1, "Fictinol 5 mg", NEW, "med")]), "Fictinol 5 mg"), (an_export(medEntries=[own]), "Fictin")):
            with self.subTest(more), mode.database() as db:
                pid = new_profile()
                me = db.execute("SELECT * FROM users").fetchone()
                with dbm.transaction(db):
                    med_reminders.add(db, pid, me, {"med": "long gone", "name": "Long gone", "times": ["08:00"], "days": [], "tz": "UTC"})
                iid = self.added(pid, brought)
                (m,) = self.medications(pid)
                self.scheduled(pid, m["key"])
                with dbm.transaction(db):
                    db.execute("INSERT INTO med_doses(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)",
                               (pid, records._enc({"med": own["key"] if more == "Fictin" else medications.med_key(more), "name": m["name"], "t": f"{NEW}T08:00", "status": "taken"})))
                said = f"“{more}” isn't among your medications any more. Its schedule and logged doses stay."
                self.assertEqual(self.told(pid, iid), (said.replace("isn't among your medications any more", "goes with this import"),) * 2)
                self.assertEqual(self.undo(pid, iid), said)
                self.assertEqual(self.note(pid, iid), said)
                self.assertEqual(len(rows_of(pid, "med_reminders")), 2)

    WAS = record(1, "Fictionamide 5 mg", OLD, "med")
    NAMED = {"edits": [edit("rename", 1, WAS, title="Otheramide 5 mg")]}

    def mine(self, pid):
        """A medication of the profile's own with a schedule, a dose, a side effect, supply settings and a change of the person's. -> how many reminders"""
        self.added(pid, an_export([self.WAS]))
        self.scheduled(pid, self.medications(pid)[0]["key"])
        self.dosed(pid, "Fictionamide")
        with mode.database() as db, dbm.transaction(db):
            for t, body in (("journal", {"kind": "side_effect", "t": f"{NEW}T09:00", "title": "Fictional rash", "med": "Fictionamide 5 mg"}),
                            ("med_supply", {"med": "fictionamide", "usual_days": 30}), ("med_entries", {"key": "fictionamide", "note": "With food"})):
                db.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(body)))
            records._bump(db, pid)
        return self.reminders(pid)

    ALL = lambda key, name: {"med_reminders": [key], "med_doses": [key], "med_entries": [key], "med_supply": [key], "journal": [name]}   # noqa: E731
    THEN, NOW = ALL("fictionamide", "Fictionamide 5 mg"), ALL("otheramide", "Otheramide 5 mg")

    def test_what_hangs_on_a_medication_goes_with_an_exports_rename(self):
        """And the review says so; Undo puts it back."""
        pid = new_profile()
        n, before = self.mine(pid), everything(pid)
        self.assertGreater(n, 0)
        jid = self.reviewed(pid, an_export(corrections=self.NAMED))["id"]
        r = inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()
        self.assertIn("The schedule and logged doses of “Fictionamide 5 mg” go with it to “Otheramide 5 mg”", [x["said"] for x in r["notes"] if x["open"]])
        self.assertEqual((everything(pid)["med_reminders"], self.hangs(pid)), (before["med_reminders"], self.THEN), "nothing yet")
        iid = adding.saved(pid, jid)["import_id"]
        self.assertEqual([m["name"] for m in self.medications(pid)], ["Otheramide 5 mg"])
        self.assertEqual((self.hangs(pid), self.reminders(pid)), (self.NOW, n))
        self.assertEqual(self.told(pid, iid), (None, None))
        self.assertIsNone(self.undo(pid, iid))
        after = everything(pid)
        self.assertEqual((after, self.reminders(pid)), (before, n))

    def test_an_exports_rename_undone_after_the_persons_own(self):
        """Of the same listing: theirs stays, with what hangs on it. Of a newer one the import brought: that goes, and it's back
        where it was. Theirs undone first or after ends the same."""
        newer = record(2, "Fictionamide 5 mg", NEW, "med")
        both = {"edits": [*self.NAMED["edits"], edit("rename", 2, newer, title="Otheramide 5 mg")]}
        for brought, name in ((an_export(corrections=self.NAMED), "Mine 57"), (an_export([newer], corrections=both), "Fictionamide 5 mg")):
            for first in ("import", "own"):
                with self.subTest(name, first=first):
                    pid = new_profile()
                    n = self.mine(pid)
                    iid = self.added(pid, brought)
                    own = self.rename(pid, "Otheramide 5 mg", "Mine 57")
                    self.assertEqual(self.reminders(pid), n)
                    if first == "own":
                        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{own}").status_code, 200)
                    self.assertEqual(self.told(pid, iid), (None, None))
                    self.assertIsNone(self.undo(pid, iid))
                    if first == "import":
                        self.assertIn(name, [m["name"] for m in self.medications(pid)])
                        self.assertEqual((set(self.hangs(pid)["med_reminders"]), self.reminders(pid)), ({medications.med_key(name)}, n))
                        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{own}").status_code, 200)
                    self.assertEqual((self.hangs(pid), self.reminders(pid)), (self.THEN, n))

    def test_an_exports_rename_undone_by_hand(self):
        """Each of two takes back what it took along, and no more."""
        pid = new_profile()
        n, other = self.mine(pid), record(3, "Fictinol 5 mg", OLD, "med")
        self.added(pid, an_export([other]))
        self.dosed(pid, "Fictinol")
        self.added(pid, an_export(corrections={"edits": [*self.NAMED["edits"], edit("rename", 3, other, title="Newinol 5 mg")]}))
        self.assertEqual(self.hangs(pid)["med_doses"], ["newinol", "otheramide"])
        ids = {json.loads(r["value"])["title"]: i for i, r in rows_of(pid, "edits").items()}
        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{ids['Newinol 5 mg']}").status_code, 200)
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictinol", "otheramide"])
        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{ids['Otheramide 5 mg']}").status_code, 200)
        self.assertEqual((self.hangs(pid)["med_doses"], self.reminders(pid)), (["fictinol", "fictionamide"], n))

    def test_set_under_a_name_the_import_gave(self):
        """And that's gone since, as the person renamed it: their rename undone, or the import, it goes with the medication."""
        newer = record(2, "Fictionamide 5 mg", NEW, "med")
        for brought, first in ((an_export(corrections=self.NAMED), "own"), (an_export([newer], corrections={"edits": [*self.NAMED["edits"], edit("rename", 2, newer, title="Otheramide 5 mg")]}), "import")):
            with self.subTest(first=first):
                pid = new_profile()
                self.added(pid, an_export([self.WAS]))
                iid = self.added(pid, brought)
                self.scheduled(pid, self.medications(pid)[0]["key"])
                n = self.reminders(pid)
                with mode.database() as db:   # the listing that was here first
                    i = next(e["id"] for e in records.assemble(db, pid)["events"] if e["key"] == "f:1")
                own = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": i, "title": "Mine 57"}).json()["id"]
                if first == "own":
                    self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{own}").status_code, 200)
                    self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide"], n))
                self.assertEqual(self.told(pid, iid), (None, None))
                self.assertIsNone(self.undo(pid, iid))
                self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide" if first == "own" else "mine"], n))

    def test_two_imports_that_rename_it_in_either_order(self):
        """With a dose logged before, between and after them."""
        newer = record(2, "Fictionamide 5 mg", NEW, "med")
        for name in ("Otheramide 5 mg", "Newinol 5 mg"):
            for older_first in (True, False):
                with self.subTest(name, older_first=older_first):
                    pid = new_profile()
                    self.added(pid, an_export([self.WAS]))
                    self.dosed(pid, "Fictionamide")
                    one = self.added(pid, an_export(corrections=self.NAMED))
                    self.dosed(pid, "Otheramide")
                    two = self.added(pid, an_export([newer], corrections={"edits": [edit("rename", x["id"], x, title=name) for x in (self.WAS, newer)]}))
                    self.dosed(pid, name.split()[0])
                    for iid in (one, two) if older_first else (two, one):
                        self.assertEqual(self.told(pid, iid), (None, None))
                        self.assertIsNone(self.undo(pid, iid))
                    self.assertEqual(self.hangs(pid)["med_doses"], ["fictionamide"] * 3)

    def test_two_made_one_and_one_of_them_renamed(self):
        """The person's rename of the newer takes along what hangs on it alone: the import undone, each has its own again. That renamed
        both to a new name, or the newer to the older's."""
        other = record(3, "Fictinol 5 mg", NEW, "med")
        for title, fix in (("Otheramide 5 mg", self.NAMED["edits"]), ("Fictionamide 5 mg", [])):
            for again in (False, True):   # another import in between
                with self.subTest(title, again=again):
                    pid = new_profile()
                    self.added(pid, an_export([self.WAS, other]))
                    for name in ("Fictionamide", "Fictinol"):
                        self.dosed(pid, name)
                    iid = self.added(pid, an_export(corrections={"edits": [*fix, edit("rename", 3, other, title=title)]}))
                    self.rename(pid, title if fix else "Fictionamide 5 mg", "Mine 57")
                    self.assertEqual(self.hangs(pid)["med_doses"], sorted([medications.med_key(title), "mine"]))
                    if again:
                        self.added(pid, an_export([record(5, "Newinol 5 mg", NEW, "med")]))
                    self.assertIsNone(self.undo(pid, iid))
                    self.assertEqual(self.hangs(pid)["med_doses"], ["fictionamide", "mine"])

    def test_what_an_undo_moves_under_another_imports_name(self):
        """It goes back with that import's undo, though it wasn't there as that one was saved."""
        pid = new_profile()
        other, newer = record(3, "Fictinol 5 mg", OLD, "med"), record(4, "Fictinol 5 mg", NEW, "med")
        self.added(pid, an_export([self.WAS, other]))
        self.dosed(pid, "Fictinol")
        one = self.added(pid, an_export([newer]))
        two = self.added(pid, an_export(corrections={"edits": [edit("rename", 1, self.WAS, title="Newinol 5 mg"), edit("rename", 3, other, title="Fictionamide 5 mg")]}))
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictinol"], "with its newest listing")
        self.assertIsNone(self.undo(pid, one))
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictionamide"])
        self.assertIsNone(self.undo(pid, two))
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictinol"])

    def test_what_a_file_says_moved_isnt_taken(self):
        """A correction in an export says which rows of the other install it took along: they're none of this one's."""
        pid, own = new_profile(), record(4, "Otheramide 5 mg", OLD, "med")
        self.mine(pid)
        self.added(pid, an_export([own]))
        dose, visit = self.dosed(pid, "Otheramide"), record(9, "Office visit")
        for moved in (5, [[1]], {"doses": 5}, {"doses": [[dose, "fictionamide", "otheramide"]]}):
            with self.subTest(moved):
                before = self.hangs(pid)
                iid = self.added(pid, an_export([visit], corrections={"edits": [edit("rename", 9, visit, title="Check-up", moved=moved)]}))
                (i,) = [i for i, r in rows_of(pid, "edits").items()]
                self.assertNotIn("moved", json.loads(rows_of(pid, "edits")[i]["value"]))
                self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{i}").status_code, 200)
                self.assertEqual(self.hangs(pid), before)
                self.undo(pid, iid)
                self.assertEqual(self.hangs(pid), before)

    def test_two_medications_an_export_makes_one(self):
        """What hangs on each goes back to its own, and what hung on the name already stays on it."""
        pid = new_profile()
        other, third = record(3, "Fictinol 5 mg", NEW, "med"), record(4, "Otheramide 5 mg", OLD, "med")
        self.mine(pid)
        self.added(pid, an_export([other, third]))
        for name in ("Fictinol", "Otheramide"):
            self.dosed(pid, name)
        before = self.hangs(pid)
        iid = self.added(pid, an_export(corrections={"edits": [*self.NAMED["edits"], edit("rename", 3, other, title="Otheramide 5 mg")]}))
        self.assertEqual(self.hangs(pid)["med_doses"], ["otheramide"] * 3)
        self.assertIsNone(self.undo(pid, iid))
        self.assertEqual(self.hangs(pid), before)

    def hide(self, pid, name):
        """Each listing of the medication of that name hidden, as the app does it. -> the corrections' ids"""
        with mode.database() as db:
            ids = list(phone_undo._where([m for m in medications.of_records(db, pid) if m["name"] == name]))
        got = [inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}) for i in ids]
        self.assertEqual({r.status_code for r in got}, {201}, got[0].body)
        return [r.json()["id"] for r in got]

    def test_one_hidden_while_an_import_is_undone(self):
        """What hangs on it is back under its own name, there once it's shown again: brought before the import or set since."""
        for since in (False, True):
            with self.subTest(since=since):
                pid = new_profile()
                n = self.mine(pid)
                iid = self.added(pid, an_export(corrections=self.NAMED))
                if since:
                    self.dosed(pid, "Otheramide")
                hidden = self.hide(pid, "Otheramide 5 mg")
                self.assertEqual((self.medications(pid), self.told(pid, iid)), ([], (None, None)))
                self.assertIsNone(self.undo(pid, iid))
                for i in hidden:
                    self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{i}").status_code, 200)
                self.assertEqual([m["name"] for m in self.medications(pid)], ["Fictionamide 5 mg"])
                self.assertEqual((self.hangs(pid), self.reminders(pid)), ({**self.THEN, "med_doses": ["fictionamide"] * (1 + since)}, n))

    def test_set_while_an_import_had_made_two_one(self):
        """It's said with every name, before and at Undo, and a schedule line is paused; what was set before isn't."""
        pid, other = new_profile(), record(3, "Fictinol 5 mg", NEW, "med")
        self.added(pid, an_export([self.WAS, other]))
        self.scheduled(pid, next(m["key"] for m in self.medications(pid) if m["name"] == "Fictionamide 5 mg"))
        iid = self.added(pid, an_export(corrections={"edits": [edit("rename", x["id"], x, title="Thirdol 5 mg") for x in (self.WAS, other)]}))
        self.assertEqual(self.told(pid, iid), (None, None), "nothing set since")
        r = inside("POST", f"/api/profiles/{pid}/phone/medications/{self.medications(pid)[0]['key']}/schedule",
                   {"times": [{"at": "23:57", "amount": 3, "unit": "tablets"}], "days": list(med_reminders.DAYS), "from": OLD, "on": True})
        self.assertEqual(r.status_code, 201, r.body)
        self.dosed(pid, "Thirdol")
        self.dosed(pid, "Thirdol")
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual((then, self.note(pid, iid)), (note, said))
        for words in (then, said):
            for x in ("“Thirdol 5 mg”", "“Fictionamide 5 mg” and “Fictinol 5 mg”", "3 tablets", "2 logged doses", "under “Fictinol 5 mg”"):
                self.assertIn(x, words)
        self.assertIn("The schedule will be paused until you resume it.", then)
        self.assertIn("The schedule is paused until you resume it.", said)
        self.assertEqual({(json.loads(r["body"])["med"], r["paused"]) for r in rows_of(pid, "med_reminders").values()}, {("fictionamide", 0), ("fictinol", 1)})
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictinol"] * 2)

    def line(self, pid, name):
        """A schedule line set on the medication of that name. -> its id"""
        was = set(rows_of(pid, "med_reminders"))
        self.scheduled(pid, next(m["key"] for m in self.medications(pid) if m["name"] == name))
        (i,) = set(rows_of(pid, "med_reminders")) - was
        return i

    def lines(self, pid):
        return {i: (json.loads(r["body"])["med"], r["paused"]) for i, r in rows_of(pid, "med_reminders").items()}

    def test_two_imports_that_cross_two_names(self):
        """Each has what was set before them again, whichever of them is the newer and whichever import goes first."""
        for days in ((OLD, NEW), (NEW, OLD)):
            for older_first in (True, False):
                with self.subTest(days=days, older_first=older_first):
                    pid, one, two = new_profile(), record(1, "Fictionamide 5 mg", days[0], "med"), record(3, "Fictinol 5 mg", days[1], "med")
                    self.added(pid, an_export([one, two]))
                    want = {self.line(pid, x["title"]): (medications.med_key(x["title"]), 0) for x in (one, two)}
                    self.dosed(pid, "Fictionamide")
                    iids = [self.added(pid, an_export(corrections={"edits": [edit("rename", i, x, title=y["title"])]})) for i, x, y in ((1, one, two), (3, two, one))]
                    for iid in iids if older_first else reversed(iids):
                        self.assertEqual(self.told(pid, iid), (None, None))
                        self.assertIsNone(self.undo(pid, iid))
                    self.assertEqual((self.lines(pid), self.hangs(pid)["med_doses"]), (want, ["fictionamide"]))

    def test_two_imports_that_give_one_name(self):
        """What was set while one alone had it is that one's; while both did, it's said and paused as the name goes."""
        one, two = self.WAS, record(3, "Fictinol 5 mg", NEW, "med")
        for older_first in (True, False):
            with self.subTest(older_first=older_first):
                pid = new_profile()
                self.added(pid, an_export([one, two]))
                before = [self.line(pid, x["title"]) for x in (one, two)]
                first = self.added(pid, an_export(corrections={"edits": [edit("rename", 1, one, title="Thirdol 5 mg")]}))
                alone = self.line(pid, "Thirdol 5 mg")
                last = self.added(pid, an_export(corrections={"edits": [edit("rename", 3, two, title="Thirdol 5 mg")]}))
                both = self.line(pid, "Thirdol 5 mg")
                self.dosed(pid, "Thirdol")
                said = []
                for iid in (first, last) if older_first else (last, first):
                    then, note = self.told(pid, iid)
                    said.append(self.undo(pid, iid))
                    self.assertEqual((then, then is None), (note, said[-1] is None))
                self.assertIsNone(said[0], "the name is still there")
                for x in ("“Thirdol 5 mg”", "“Fictionamide 5 mg”", "“Fictinol 5 mg”", "1 logged dose", "is paused until you resume it"):
                    self.assertIn(x, said[1])
                got = self.lines(pid)
                self.assertEqual([got[i] for i in (*before, alone)], [("fictionamide", 0), ("fictinol", 0), ("fictionamide", 0)])
                self.assertEqual(got[both][1], 1)

    ONE, TWO = WAS, record(3, "Fictinol 5 mg", NEW, "med")   # the older, and the newer one

    def named(self, *of):
        """An export that renames records: (record, its new name)."""
        return an_export(corrections={"edits": [edit("rename", x["id"], x, title=name) for x, name in of]})

    def test_an_import_of_an_earlier_build(self):
        """Its note doesn't say what each was set on, and a later one's never overrules where it moved things from."""
        for then in ([], [(self.TWO, "Thirdol 5 mg")]):
            for older_first in (True, False):
                with self.subTest(then=bool(then), older_first=older_first):
                    pid = new_profile()
                    self.added(pid, an_export([self.ONE, self.TWO]))
                    want = {self.line(pid, x["title"]): (medications.med_key(x["title"]), 0) for x in (self.ONE, self.TWO)}
                    self.dosed(pid, "Fictionamide")
                    first = self.added(pid, self.named((self.ONE, "Fictinol 5 mg")))
                    earlier(pid)
                    last = self.added(pid, self.named(*then) if then else an_export([record(9, "Office visit")]))
                    for iid in (first, last) if older_first else (last, first):
                        self.assertEqual(self.told(pid, iid), (None, None))
                        self.assertIsNone(self.undo(pid, iid))
                        if iid == first:
                            self.assertEqual([m for m, _ in self.lines(pid).values()], ["fictionamide", "thirdol" if then and older_first else "fictinol"])
                    self.assertEqual((self.lines(pid), self.hangs(pid)["med_doses"]), (want, ["fictionamide"]))

    def reviewed_notes(self, pid, files):
        """(what the review of the files says of medications, the import once it's added)."""
        jid = self.reviewed(pid, files)["id"]
        notes = [x["said"] for x in inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()["notes"]]
        return notes, adding.saved(pid, jid)["import_id"]

    def test_a_hidden_one_gets_the_name_of_one_thats_shown(self):
        """The review says its schedule doesn't go along; it does as the record is shown again, and comes back at Undo."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE, self.TWO]))
        self.line(pid, "Fictionamide 5 mg")
        n, (hidden,) = self.reminders(pid), self.hide(pid, "Fictionamide 5 mg")
        notes, iid = self.reviewed_notes(pid, self.named((self.ONE, "Fictinol 5 mg")))
        self.assertIn("The schedule of “Fictionamide 5 mg” stays with it while it's hidden, and won't remind under “Fictinol 5 mg”", notes)
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide"], 0))
        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{hidden}").status_code, 200)
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictinol"], n))
        self.assertIsNone(self.undo(pid, iid))
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide"], n))

    def test_a_hidden_name_thats_shown_again(self):
        """By a new record of that name, in any file, or by another one renamed to it: the review says so where its schedule reminds."""
        again = "“Fictionamide 5 mg” is shown again with this, and its schedule reminds again"
        new = record(9, "Fictionamide 5 mg", NEW, "med")
        for what, files in (("a record", an_export([new])), ("a file with more", an_export([new], medEntries=[{"key": "own:0123456789abcdef", "own": True, "name": "Fictin", "start": OLD, **BY}])),
                            ("a rename", self.named((self.TWO, "Fictionamide 5 mg"))), ("neither", an_export([record(9, "Fictionil 5 mg", NEW, "med")]))):
            for state in ("on", "paused", "shown"):
                with self.subTest(what, state=state):
                    pid = new_profile()
                    self.added(pid, an_export([self.ONE, self.TWO]))
                    i = self.line(pid, "Fictionamide 5 mg")
                    if state == "paused":
                        with mode.database() as db, dbm.transaction(db):
                            db.execute("UPDATE med_reminders SET paused=1 WHERE id=?", (i,))
                    if state != "shown":
                        self.hide(pid, "Fictionamide 5 mg")
                    before = self.reminders(pid)
                    notes, _ = self.reviewed_notes(pid, files)
                    said = what != "neither" and state == "on"
                    self.assertEqual([x for x in notes if "again" in x], [again] if said else [])
                    self.assertEqual(self.reminders(pid) > before, said)

    def test_an_import_parts_two_that_another_made_one(self):
        """What was set on either goes with its own, and what was set on both is said and paused. Undo has all of it as it was."""
        for days in ((OLD, NEW), (NEW, OLD)):   # whichever is the newer
            with self.subTest(days):
                pid, one, two = new_profile(), record(1, "Fictionamide 5 mg", days[0], "med"), record(3, "Fictinol 5 mg", days[1], "med")
                self.added(pid, an_export([one, two]))
                a, b = (self.line(pid, x["title"]) for x in (one, two))
                self.added(pid, self.named((one, "Fictinol 5 mg")))
                c, before = self.line(pid, "Fictinol 5 mg"), self.lines(pid)
                notes, iid = self.reviewed_notes(pid, self.named((two, "Thirdol 5 mg")))
                self.assertEqual(self.lines(pid), {a: ("fictinol", 0), b: ("thirdol", 0), c: ("fictinol", 1)})
                self.assertTrue([x for x in notes if x.startswith("What was set for “Fictionamide 5 mg” will then be under “Fictinol 5 mg”")], notes)
                self.assertTrue([x for x in notes if x.startswith("What was set while “Fictinol 5 mg” was “") and x.endswith("The schedule will be paused until you resume it")], notes)
                self.undo(pid, iid)
                self.assertEqual(self.lines(pid), before)

    def hung(self, pid, name):
        """A schedule line, a dose and a side effect set on the medication of that name. -> [(table, id)]"""
        with mode.database() as db, dbm.transaction(db):
            side = db.execute("INSERT INTO journal(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)",
                              (pid, records._enc({"kind": "side_effect", "t": f"{NEW}T09:00", "title": "Fictional rash", "med": name}))).lastrowid
            dose = db.execute("INSERT INTO med_doses(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)",
                              (pid, records._enc({"med": medications.med_key(name), "name": name, "t": f"{NEW}T08:00", "status": "taken"}))).lastrowid
        return [("med_reminders", self.line(pid, name)), ("med_doses", dose), ("journal", side)]

    def under(self, pid, hung):
        """The key of the medication each of hung is kept by, each once, and whether its schedule line is paused."""
        rows = [rows_of(pid, t)[i] for t, i in hung]
        return sorted({phone_undo._key(t, json.loads(r["body"])["med"]) for (t, _), r in zip(hung, rows)}), rows[0]["paused"]

    def called(self, pid, x, title):
        """The person's own rename of record x. -> (the correction's id, what the answer says of it)"""
        with mode.database() as db:
            i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == x["key"])
        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": i, "title": title})
        self.assertEqual(r.status_code, 201, r.body)
        return r.json()["id"], r.json().get("note")

    def back(self, pid, eid):
        r = inside("DELETE", f"/api/profiles/{pid}/edits/{eid}")
        self.assertEqual(r.status_code, 200, r.body)
        return r.json().get("note")

    def test_the_persons_own_rename_parts_two_an_import_made_one(self):
        """Whichever of them it names, and whichever is the newer: what was set on each stays with it, and what was set on both is said and paused.
        The rename undone, all is as before it, but that a record the import had renamed has its own name then; the import undone too, or
        first, each is back on its own."""
        for days in ((OLD, NEW), (NEW, OLD)):
            for first in (True, False):
                for order in ("rename", "import", "rename, set since"):
                    with self.subTest(days=days, first=first, order=order):
                        pid, one, two = new_profile(), record(1, "Fictionamide 5 mg", days[0], "med"), record(3, "Fictinol 5 mg", days[1], "med")
                        self.added(pid, an_export([one, two]))
                        a, b = self.hung(pid, "Fictionamide 5 mg"), self.hung(pid, "Fictinol 5 mg")
                        iid = self.added(pid, self.named((one, "Fictinol 5 mg")))
                        both = self.hung(pid, "Fictinol 5 mg")
                        eid, note = self.called(pid, one if first else two, "Mine 7 mg")
                        mine, stays = (["mine"], 0), (["fictinol"], 0)
                        self.assertEqual((self.under(pid, a), self.under(pid, b)), (mine, stays) if first else (stays, mine))
                        self.assertEqual(self.under(pid, both), (["fictinol"], 1))
                        self.assertIn("What was set while “Fictinol 5 mg” was “", note)
                        self.assertIn(" in one is now under “Fictinol 5 mg”: ", note)
                        self.assertIn(f"What was set for “{(one if first else two)['title']}” is now under “Mine 7 mg”: ", note)
                        self.assertTrue(note.endswith("1 logged dose; 1 journal entry. Check that it belongs there. The schedule is paused until you resume it."), note)
                        if order == "import":
                            self.undo(pid, iid)
                            self.assertEqual((self.under(pid, a), self.under(pid, b)), (mine if first else (["fictionamide"], 0), stays if first else mine))
                            self.back(pid, eid)
                        else:
                            since = self.hung(pid, "Mine 7 mg") if "since" in order else None
                            self.assertIsNone(self.back(pid, eid))
                            alone = (["fictionamide"], 0)
                            self.assertEqual([self.under(pid, x) for x in (a, b, both)], [alone, stays, (["fictinol"], 1)] if first else [stays] * 3)
                            if since:
                                self.assertEqual(self.under(pid, since), alone if first else stays)
                            self.undo(pid, iid)
                            if since:
                                self.assertEqual(self.under(pid, since), (["fictionamide" if first else "fictinol"], 0))
                        self.assertEqual((self.under(pid, a), self.under(pid, b)), ((["fictionamide"], 0), (["fictinol"], 0)))
                        at, paused = self.under(pid, both)
                        self.assertEqual((paused, at == ["fictinol"] or paused == 1), (int(first or order == "import"), True))

    def test_the_persons_own_rename_beside_a_hidden_one(self):
        """One of the two an import made one is hidden, before it or since, and the person names the other."""
        for first in (True, False):   # which is hidden
            for since in (True, False):
                with self.subTest(first=first, since=since):
                    pid = new_profile()
                    self.added(pid, an_export([self.ONE, self.TWO]))
                    a, b = self.hung(pid, "Fictionamide 5 mg"), self.hung(pid, "Fictinol 5 mg")
                    x, y, kept, goes = (self.ONE, self.TWO, a, b) if first else (self.TWO, self.ONE, b, a)

                    def hide():
                        with mode.database() as db:
                            i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == x["key"])
                        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i})
                        self.assertEqual(r.status_code, 201, r.body)
                        return r.json()["id"]
                    hidden = None if since else hide()
                    iid = self.added(pid, self.named((self.ONE, "Fictinol 5 mg")))
                    hidden = hidden or hide()
                    before = self.under(pid, a), self.under(pid, b)
                    eid, note = self.called(pid, y, "Mine 7 mg")
                    self.assertEqual(self.under(pid, goes), (["mine"], 0))
                    self.assertEqual(self.under(pid, kept), before[0 if first else 1], "it stays by its name")
                    self.assertIn(f"What was set for “{y['title']}” is now under “Mine 7 mg”: ", note)
                    self.assertNotIn("paused", note)
                    self.assertIsNone(self.back(pid, eid))
                    self.assertEqual((self.under(pid, a), self.under(pid, b)), before if first else ((["fictionamide"], 0), before[1]))
                    self.assertIsNone(self.back(pid, hidden))
                    self.undo(pid, iid)
                    self.assertEqual((self.under(pid, a), self.under(pid, b)), ((["fictionamide"], 0), (["fictinol"], 0)))

    def test_the_persons_own_rename_made_two_one(self):
        """Undone, it parts them as an import's undo does; a line resumed since stays as the person left it, and one medication renamed says nothing."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE, self.TWO]))
        a, b = self.hung(pid, "Fictionamide 5 mg"), self.hung(pid, "Fictinol 5 mg")
        eid, note = self.called(pid, self.ONE, "Fictinol 5 mg")
        self.assertIsNone(note)
        both = self.hung(pid, "Fictinol 5 mg")
        self.assertIn(" in one is now under “Fictinol 5 mg”: ", self.back(pid, eid))
        self.assertEqual([self.under(pid, x) for x in (a, b, both)], [(["fictionamide"], 0), (["fictinol"], 0), (["fictinol"], 1)])
        eid, note = self.called(pid, self.TWO, "Mine 7 mg")
        self.assertIsNone(note)
        self.assertEqual((self.under(pid, b), self.back(pid, eid), self.under(pid, b)), ((["mine"], 0), None, (["fictinol"], 0)))

    def test_a_line_the_rename_paused_and_the_person_changed(self):
        """The rename undone, it stays as the person left it."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE, self.TWO]))
        self.added(pid, self.named((self.ONE, "Fictinol 5 mg")))
        both = self.hung(pid, "Fictinol 5 mg")
        eid, _ = self.called(pid, self.ONE, "Mine 7 mg")
        with mode.database() as db, dbm.transaction(db):
            body = {**json.loads(rows_of(pid, "med_reminders")[both[0][1]]["body"]), "times": ["09:00"]}
            db.execute("UPDATE med_reminders SET body=?, changed=? WHERE id=?", (records._enc(body), dbm.now(), both[0][1]))
        self.back(pid, eid)
        self.assertEqual(self.under(pid, both), (["fictinol"], 1))

    def test_paused_as_another_import_brought_it(self):
        """Its undo still takes the schedule line away."""
        pid, other = new_profile(), record(3, "Fictinol 5 mg", NEW, "med")
        self.added(pid, an_export([self.WAS, other]))
        one = self.added(pid, an_export(corrections={"edits": [edit("rename", x["id"], x, title="Thirdol 5 mg") for x in (self.WAS, other)]}))
        line = {"med": "thirdol", "name": "Thirdol 5 mg", "times": ["08:00"], "days": list(med_reminders.DAYS), "tz": "UTC", "from": OLD, "remind": True, "paused": False, **BY}
        two = self.added(pid, an_export(reminders=[line]))
        self.assertIn("paused", self.undo(pid, one))
        self.assertEqual([r["paused"] for r in rows_of(pid, "med_reminders").values()], [1])
        self.assertIsNone(self.undo(pid, two))
        self.assertEqual(rows_of(pid, "med_reminders"), {})

    def test_set_on_a_name_a_hidden_medication_has(self):
        """An import gives another that name: what's set since goes with the one it was set on, and what hung on the hidden one stays."""
        for hidden_after in (False, True):
            with self.subTest(hidden_after=hidden_after):
                pid, other = new_profile(), record(4, "Otheramide 5 mg", NEW, "med")
                self.added(pid, an_export([self.WAS, other]))
                old = self.dosed(pid, "Otheramide")
                if not hidden_after:
                    self.hide(pid, "Otheramide 5 mg")
                iid = self.added(pid, an_export(corrections=self.NAMED))
                self.scheduled(pid, self.medications(pid)[0]["key"])
                new, n = self.dosed(pid, "Otheramide"), self.reminders(pid)
                self.assertGreater(n, 0)
                if hidden_after:   # (set while both were seen as one: whose it is can't be told)
                    with mode.database() as db:
                        i = next(e["id"] for e in records.assemble(db, pid)["events"] if e["key"] == "f:4")
                    self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}).status_code, 201)
                then = self.told(pid, iid)
                said = self.undo(pid, iid)
                self.assertEqual(self.hangs(pid)["med_reminders"], ["fictionamide"])
                self.assertEqual({i: json.loads(r["body"])["med"] for i, r in rows_of(pid, "med_doses").items()}, {old: "otheramide", new: "fictionamide"})
                if hidden_after:
                    self.assertIn("will be paused until", then[0])
                    self.assertIn("is paused until", said)
                    self.assertEqual(self.reminders(pid), 0)
                else:
                    self.assertEqual((then, said, self.reminders(pid)), ((None, None), None, n))

    def test_an_export_renames_a_hidden_medication(self):
        """What hangs on it stays with it, goes along as it's shown again, and is back at Undo."""
        for shown in (False, True):
            with self.subTest(shown=shown):
                pid = new_profile()
                n = self.mine(pid)
                if shown:
                    self.added(pid, an_export([record(4, "Otheramide 5 mg", NEW, "med")]))
                hidden = self.hide(pid, "Fictionamide 5 mg")
                self.assertEqual(self.reminders(pid), 0)
                iid = self.added(pid, an_export(corrections=self.NAMED))
                self.assertEqual((self.hangs(pid), self.reminders(pid)), (self.THEN, 0))
                if not shown:
                    for i in hidden:
                        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{i}").status_code, 200)
                    self.assertEqual(([m["name"] for m in self.medications(pid)], self.hangs(pid), self.reminders(pid)), (["Otheramide 5 mg"], self.NOW, n))
                self.assertIsNone(self.undo(pid, iid))
                self.assertEqual(self.hangs(pid), self.THEN)

    HOLDS = {"med_reminders": "body", "med_doses": "body", "med_entries": "body", "med_supply": "body", "journal": "body", "followups": "body", "edits": "value", "events": "body"}

    def spoil(self, pid, t, third):
        """A value of t's no key opens: of the person's own, or for a record or a correction the third import's. -> (its id, what it was)"""
        with mode.database() as db, dbm.transaction(db):
            if t in ("edits", "events"):
                i = next(iter(phone_undo.noted(db, third)["brought"]["edits"])) if t == "edits" else db.execute("SELECT id FROM events WHERE import_id=?", (third,)).fetchone()[0]
                was = db.execute(f"SELECT {self.HOLDS[t]} FROM {t} WHERE id=?", (i,)).fetchone()[0]
                db.execute(f"UPDATE {t} SET {self.HOLDS[t]}=? WHERE id=?", (SCRAP, i))
            else:
                i, was = db.execute(f"INSERT INTO {t}(profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, 'me', 1)", (pid, SCRAP, mode.person_id())).lastrowid, None
            records._bump(db, pid)
        return i, was

    def mended(self, pid, t, spoilt):
        with mode.database() as db, dbm.transaction(db):
            if spoilt[1] is None:
                self.assertEqual(db.execute(f"DELETE FROM {t} WHERE id=? AND body=?", (spoilt[0], SCRAP)).rowcount, 1, "it stays as it is")
            else:
                db.execute(f"UPDATE {t} SET {self.HOLDS[t]}=? WHERE id=?", (spoilt[1], spoilt[0]))
            records._bump(db, pid)

    def beside(self, case, t=None):
        """What's said and what's left of an import that renames a medication, beside a hidden one: "renamed" (it's the hidden one),
        "named" (a hidden one has the name) or "after" (that one is hidden once the import is saved); and beside a value of t's no
        key opens, of the person's own or a third import's. A schedule line is there before the file, any other once it's saved: a
        file isn't added beside it."""
        pid, visit = new_profile(), record(5, "Office visit")
        third = self.added(pid, an_export([visit], corrections={"edits": [edit("rename", 5, visit, title="Check-up")]}))
        if case == "renamed":
            self.mine(pid)
            self.hide(pid, "Fictionamide 5 mg")
        else:
            self.added(pid, an_export([self.WAS, record(4, "Otheramide 5 mg", NEW, "med")]))
            self.dosed(pid, "Otheramide")
        if case == "named":
            self.hide(pid, "Otheramide 5 mg")

        spoilt = self.spoil(pid, t, third) if t == "med_reminders" else None
        j = self.reviewed(pid, an_export(corrections=self.NAMED))
        review = inside("GET", f"/api/profiles/{pid}/jobs/{j['id']}/review").json()
        iid = adding.saved(pid, j["id"])["import_id"]
        if case != "renamed":
            self.scheduled(pid, self.medications(pid)[0]["key"])
            self.dosed(pid, "Otheramide")
        if case == "after":
            with mode.database() as db:
                i = next(e["id"] for e in records.assemble(db, pid)["events"] if e["key"] == "f:4")
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}).status_code, 201)
            with mode.database() as db, dbm.transaction(db):
                db.execute("UPDATE edits SET at=at+60 WHERE profile_id=? AND action='hide'", (pid,))
        if t and not spoilt:
            spoilt = self.spoil(pid, t, third)
        listed = {x["id"] - third: x["note"] for x in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]}
        told = self.told(pid, iid)
        said = self.undo(pid, iid)
        if t:
            self.mended(pid, t, spoilt)
        return {"review": [review["groups"], review["notes"], review["headline"]], "listed": listed, "told": told, "said": said, "hangs": self.hangs(pid),
                "reminds": self.reminders(pid) > 0, "listed since": sorted(m["name"] for m in self.medications(pid))}

    def test_a_hidden_medication_beside_a_damaged_row(self):
        """All of it as without the damage: the review, the list, the undo, what hangs on each and what reminds."""
        for case in ("renamed", "named", "after"):
            sound = self.beside(case)
            self.assertEqual("paused until" in str(sound["said"]), case == "after")
            self.assertEqual(sound["reminds"], case == "named")
            for t in self.HOLDS:
                with self.subTest(case, damaged=t):
                    got = self.beside(case, t)
                    if t == "edits":   # (its own row, of the third import)
                        self.assertIn("1 correction can't be read, and goes with it", got["listed"].pop(0))
                        got["listed"][0] = None
                    if t == "events" and case == "named":   # (nothing tells that the record was no medication: what was set since goes on, said)
                        self.assertIn("was “Fictionamide 5 mg” and possibly another in one is now under “Fictionamide 5 mg”", got["said"])
                        self.assertEqual((got["hangs"], got["reminds"], got["said"].count("paused until")), (sound["hangs"], False, 1))
                        self.assertEqual(got["told"], (got["listed"][2],) * 2)
                        continue
                    self.assertEqual(got, sound)

    def damaged(self, pid, t, i, column=None):
        """A value of row i of t no key opens. -> what puts it back"""
        column = column or self.HOLDS[t]
        with mode.database() as db, dbm.transaction(db):
            was = db.execute(f"SELECT {column} FROM {t} WHERE id=?", (i,)).fetchone()[0]
            db.execute(f"UPDATE {t} SET {column}=? WHERE id=?", (SCRAP, i))
            records._bump(db, pid)

        def mend():
            with mode.database() as db, dbm.transaction(db):
                db.execute(f"UPDATE {t} SET {column}=? WHERE id=?", (was, i))
                records._bump(db, pid)
        return mend

    def test_set_on_two_and_one_of_the_renames_is_damaged(self):
        """What was set while an import had made two one is said as it's undone, and paused, whichever of its renames can't be read by then,
        and with one of the two hidden as it was set."""
        for hidden in (None, self.ONE, self.TWO):
            for n in (0, 1):
                for column in ("value", "target_key"):
                    with self.subTest(hidden=hidden and hidden["title"], damaged=n, column=column):
                        pid = new_profile()
                        self.added(pid, an_export([self.ONE, self.TWO]))
                        iid = self.added(pid, self.named((self.ONE, "Thirdol 5 mg"), (self.TWO, "Thirdol 5 mg")))
                        if hidden:
                            with mode.database() as db:
                                i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == hidden["key"])
                            self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}).status_code, 201)
                        hung = self.hung(pid, "Thirdol 5 mg")
                        self.damaged(pid, "edits", sorted(rows_of(pid, "edits"))[n], column)
                        then, _ = self.told(pid, iid)
                        said, (at, paused) = self.undo(pid, iid), self.under(pid, hung)
                        there = {medications.med_key(m["name"]) for m in self.medications(pid)}
                        if at == ["thirdol"]:   # (all that can be read of it was hidden then: it stays by its name)
                            self.assertNotIn("thirdol", there)
                            self.assertIn("“Thirdol 5 mg” isn't among your medications any more. Its schedule and logged doses stay.", said)
                            continue
                        (key,) = at
                        name = next(x["title"] for x in (self.ONE, self.TWO) if medications.med_key(x["title"]) == key)
                        for words, does in ((then, "will then be"), (said, "is now")):
                            self.assertIn(f"What was set while “Thirdol 5 mg” was “{name}” and possibly another in one {does} under “{name}”: 1 tablet", words)
                            self.assertIn("1 logged dose; 1 journal entry.", words)
                            self.assertEqual(words.count("paused until you resume it"), 1)
                        self.assertEqual(paused, 1)
                        self.assertIn(key, there)

    def test_the_record_it_was_set_on_is_damaged(self):
        """What was set on a medication before an import made it one with another is by its own name again once that's undone, though its
        record can't be read, or is lost: never under the other's."""
        for x, y in ((self.ONE, self.TWO), (self.TWO, self.ONE)):
            for how in ("damaged", "mended", "lost"):
                with self.subTest(x["title"], how=how):
                    pid = new_profile()
                    self.added(pid, an_export([self.ONE, self.TWO]))
                    hung, others = self.hung(pid, x["title"]), self.hung(pid, y["title"])
                    iid = self.added(pid, self.named((x, y["title"])))
                    with mode.database() as db:
                        i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == x["key"])
                    mend = self.damaged(pid, "events", i)
                    if how == "lost":
                        with mode.database() as db, dbm.transaction(db):
                            db.execute("DELETE FROM events WHERE id=?", (i,))
                            records._bump(db, pid)
                    self.told(pid, iid)
                    self.undo(pid, iid)
                    if how == "mended":
                        mend()
                    self.assertEqual((self.under(pid, hung), self.under(pid, others)), (([medications.med_key(x["title"])], 0), ([medications.med_key(y["title"])], 0)))

    def test_its_record_goes_and_another_has_its_name(self):
        """What was set on a medication an import brought isn't left, unsaid, under one that a later import has given its name."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE]))
        first = self.added(pid, an_export([record(7, "Newinol 5 mg", NEW, "med")]))
        hung = self.hung(pid, "Newinol 5 mg")
        self.added(pid, self.named((self.ONE, "Newinol 5 mg")))
        then, _ = self.told(pid, first)
        said = self.undo(pid, first)
        self.assertEqual(self.under(pid, hung), (["newinol"], 1))
        self.assertIn("What was set while “Newinol 5 mg” was “Newinol 5 mg” and possibly another in one is now under “Newinol 5 mg”: 1 tablet", said)
        self.assertEqual([x.count("paused until you resume it") for x in (then, said)], [1, 1])

    def parted_beside(self, t=None):
        """What's said and where each line is, step by step: an earlier build's import made two medications one, another parts them, a
        third renames a hidden one that's shown again, and all are undone; beside a value of t's no key opens (as beside() has it)."""
        pid, visit, out = new_profile(), record(5, "Office visit"), []
        third = self.added(pid, an_export([visit], corrections={"edits": [edit("rename", 5, visit, title="Check-up")]}))
        self.added(pid, an_export([self.ONE, self.TWO]))
        own = [self.line(pid, x["title"]) for x in (self.ONE, self.TWO)]
        first = self.added(pid, self.named((self.ONE, "Fictinol 5 mg")))
        earlier(pid)
        own.append(self.line(pid, "Fictinol 5 mg"))
        spoilt = self.spoil(pid, t, third) if t == "med_reminders" else None

        def seen(*said):
            out.append((*said, self.of_lines(pid, own)))
        notes, second = self.reviewed_notes(pid, self.named((self.TWO, "Thirdol 5 mg")))
        seen(notes)
        hidden = self.hide(pid, "Thirdol 5 mg")
        if t and not spoilt:
            spoilt = self.spoil(pid, t, third)
        for i in hidden:
            self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{i}").status_code, 200)
        seen()
        for iid in (second, first):
            seen(self.told(pid, iid), self.undo(pid, iid))
        if t:
            self.mended(pid, t, spoilt)
        return [[n - own[0] if isinstance(n, int) else n for n in x[:-1]] + [list(x[-1].values())] for x in out]

    def of_lines(self, pid, ids):
        """lines()', of these alone."""
        with mode.database() as db:
            return {i: (records._dec(r["body"])["med"], r["paused"]) for i in ids for r in db.execute("SELECT body, paused FROM med_reminders WHERE id=?", (i,))}

    def test_an_earlier_build_and_two_parted_beside_a_damaged_row(self):
        """All of it as without the damage."""
        sound = self.parted_beside()
        self.assertEqual(sound[0][-1], [("fictinol", 0), ("thirdol", 0), ("fictinol", 1)])
        self.assertEqual([m for m, _ in sound[-1][-1]], ["fictionamide", "fictinol", "fictinol"])
        for t in self.HOLDS:
            with self.subTest(damaged=t):
                self.assertEqual(self.parted_beside(t), sound)

    def test_one_listing_of_two_hidden(self):
        """The one that's shown says where what hangs on it goes, though the hidden one is newer."""
        pid, newer = new_profile(), record(2, "Fictionamide 5 mg", NEW, "med")
        n = self.mine(pid)
        self.added(pid, an_export([newer]))
        with mode.database() as db:
            i = next(e["id"] for e in records.assemble(db, pid)["events"] if e["key"] == "f:2")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}).status_code, 201)
        iid = self.added(pid, an_export(corrections=self.NAMED))
        self.assertEqual((self.hangs(pid), self.reminders(pid)), (self.NOW, n))
        self.dosed(pid, "Otheramide")
        self.assertIsNone(self.undo(pid, iid))
        self.assertEqual((self.hangs(pid)["med_doses"], self.reminders(pid)), (["fictionamide"] * 2, n))

    def test_the_copy_for_the_save_sheet_goes(self):
        """With its document, and not with another import."""
        from server import phone_documents
        pid, visit = new_profile(), record(9, "Office visit")
        with_file = an_export([record(1, "A letter", k="doc")], {"1": {"type": "file", "url": "documents/a.pdf"}}, files={"documents/a.pdf": PDF})
        kept, other = self.added(pid, with_file), self.added(pid, an_export([visit]))
        doc = inside("GET", f"/api/profiles/{pid}/phone/documents").json()["rows"][0]["id"]
        r = inside("POST", f"/api/profiles/{pid}/phone/documents/{doc}/copy")
        self.assertEqual(r.status_code, 200, r.body)
        folder = phone_documents._folder()
        self.assertEqual(len(os.listdir(folder)), 1)
        self.undo(pid, other)
        self.assertEqual(len(os.listdir(folder)), 1, "its document is still listed")
        self.undo(pid, kept)
        self.assertFalse(os.path.exists(folder))

    def test_a_name_only_the_import_gives_is_said_to_go_with_it(self):
        """A medication here takes the name of a newer one the import brought: what's set on it since is that one's."""
        pid = new_profile()
        self.added(pid, an_export([self.WAS]))
        iid = self.added(pid, an_export([record(2, "Otheramide 5 mg", NEW, "med")], corrections=self.NAMED))
        (m,) = self.medications(pid)
        self.scheduled(pid, m["key"])
        self.dosed(pid, "Otheramide")
        said = "“Otheramide 5 mg” isn't among your medications any more. Its schedule and logged doses stay."
        self.assertEqual(self.told(pid, iid), (said.replace("isn't among your medications any more", "goes with this import"),) * 2)
        self.assertEqual(self.undo(pid, iid), said)


class Walk(unittest.TestCase):
    """Made-up histories by seed: two or three imports that rename medications here, some to one name, with schedule lines, doses and side
    effects set, records hidden and shown and renamed by the person, and imports undone in any order. Once all are undone, each is on the
    medication it was set on, or it was said, and a line is paused. SEEDS=0-400 python3 tests/test_phone_undo.py Walk walks more of them."""
    NAMES = ["Fictionamide 5 mg", "Fictinol 5 mg", "Otheramide 5 mg", "Newinol 5 mg"]
    KEYS = [medications.med_key(n) for n in NAMES]

    def store(self, pid, events, edits_=(), told=None, old=False):
        data = {"events": events, "details": {}, "labs": [], "costs": [], "corrections": {"edits": list(edits_)}}
        with mode.database() as db, dbm.transaction(db):
            was = phone_undo.before(db, pid)
            with mock.patch.object(phone_undo, "parted", lambda *a: (a[6], {})) if old else contextlib.nullcontext():   # weakened: an earlier build had none
                export.restore(db, pid, data, lambda n: None, [], told=told)
            iid = records.store(db, pid, data, "upload", fmt="sanguity")
            phone_undo.keep(db, pid, iid, was)
        if old:
            earlier(pid)
        return iid

    def unsaid(self, pid):
        """Whether an import's note doesn't say what each was set on."""
        with mode.database() as db:
            return any(n["of"] is None for n in phone_undo._others(db, pid, None).values())

    def meds(self, pid):
        """{key: the source keys of its records} of the medications that are shown."""
        with mode.database() as db:
            data = records.assemble(db, pid)
            of = {e["id"]: e["key"] for e in data["events"]}
            return {m["key"]: {of[i] for i in phone_undo._where([m])} for m in medications.of_records(db, pid)}

    def edited(self, pid, key, body, spoil=None):
        """spoil: makes a row one that can't be read, till what it answers is called."""
        with mode.database() as db:
            i = next(e["id"] for e in records.assemble(db, pid)["events"] if e["key"] == key)
        mend = spoil and spoil()
        r = inside("POST", f"/api/profiles/{pid}/edits", {**body, "event": i})
        if mend:
            mend()
            if r.status_code != 201:
                self.assertEqual(r.status_code, 409, r.body)
                r = inside("POST", f"/api/profiles/{pid}/edits", {**body, "event": i})
        self.assertEqual(r.status_code, 201, r.body)
        return r.json()["id"], r.json().get("note")

    def beside(self, pid):
        """{(table, id): the key it's kept by} of the doses and the side effects."""
        return {(t, i): phone_undo._key(t, json.loads(r["body"])["med"]) for t in ("med_doses", "journal") for i, r in rows_of(pid, t).items()}

    def spoiled(self, pid, R):
        """A record, a correction or something set that no key opens, by R. -> (what it is, what puts it back while the row is there)"""
        t = R.choice(("edits", "edits", "events", "events", "med_reminders", "med_doses", "journal"))
        if not (got := rows_of(pid, t)):
            return None, lambda: None
        i, column = R.choice(sorted(got)), R.choice(("value", "target_key")) if t == "edits" else "body"

        def put(value, was):
            with mode.database() as db, dbm.transaction(db):
                db.execute(f"UPDATE {t} SET {column}=? WHERE id=? AND {column}=?", (value, i, was))
                records._bump(db, pid)
        with mode.database() as db:
            was = db.execute(f"SELECT {column} FROM {t} WHERE id=?", (i,)).fetchone()[0]
        whose = got[i].get("import_id")
        put(SCRAP, was)
        return (t, i, column, whose), lambda: put(was, SCRAP)

    def walk(self, seed, hurt=False):
        """hurt: with a damaged row at each undo, and at some of the person's own corrections, that's whole again after it."""
        R, H, pid = random.Random(seed), random.Random(f"hurt {seed}") if hurt else None, new_profile()
        base = [record(i + 1, self.NAMES[i % 3], day, "med") for i, day in enumerate(R.sample([(date.today() - timedelta(days=n)).isoformat() for n in range(20, 60)], R.choice((2, 3, 3, 4))))]
        self.store(pid, base)
        imports, lines, hidden, trace, notes, own, old, blind, since = [], {}, {}, [], [], {}, [], set(), {}   # lines: {id: (the key it was set on, the records that had)}
        title, updated = {x["key"]: x["title"] for x in base}, R.choice((0, 0, 1, 2))   # updated: how many imports are an earlier build's
        todo = ["import"] * R.choice((2, 3)) + ["line"] * 4 + [x for x in ("hide", "hide", "show", "own") if R.random() < .5]
        R.shuffle(todo)

        def undo():
            iid = imports.pop(R.randrange(len(imports)))
            was = before() if hurt else None
            spoilt, mend = self.spoiled(pid, H) if hurt else (None, None)
            if spoilt and spoilt[0] == "events" and spoilt[3] == iid:   # (it can't be undone then, which is said)
                with mode.database() as db, self.assertRaises(crypto.KeyError_):
                    history.undo(db, pid, iid, db.execute("SELECT * FROM users").fetchone())
                mend()
            with mode.database() as db:
                then = phone_undo.left(db, pid, iid)
                note = history.undo(db, pid, iid, db.execute("SELECT * FROM users").fetchone())["note"]
            trace.append(("undo", iid, note, *([spoilt] if hurt else ())))
            notes.append(note or "")
            if hurt:   # (that the damaged one goes with it is said before alone)
                then = re.sub("Of what this import brought or changed, 1 [a-z ]+ can't be read, and goes with it. ?", "", then or "") or None
                mend()
                blind.add((spoilt or ())[:2])   # (a line that can't be read never reminds, and nobody can tell where it was set)
                looked(*was, [note or ""])
                settled([note or ""])
            self.assertEqual((then or "").count("paused until"), notes[-1].count("paused until"), (then, trace))
            self.assertEqual(then is None, note is None, (then, trace))

        def whole():
            """{a record's source key: the key of the medication it's of, be that hidden}"""
            with mode.database() as db:
                of = {e["id"]: e["key"] for e in medications.raw(db, pid)["events"]}
                return {of[i]: m["key"] for i, m in phone_undo._where(phone_undo.medicines(db, pid)).items()}

        def astray():
            """What's under another medication than one of a record it was set on, but by the name it was set on. One that
            came in under the same name is the same."""
            there, out = self.meds(pid), {}
            here = set().union(*there.values(), hidden)
            within = whole() if hurt else {}
            rows = {("med_reminders", i): (json.loads(r["body"])["med"], r["paused"]) for i, r in rows_of(pid, "med_reminders").items()}

            def well(at, paused, key, of):
                if hurt and at in {within.get(k) for k in of}:
                    return True   # (of the same medication as one it was set on, be that hidden)
                return at == key and not hurt or at not in there or {title[k] for k in there[at]} & {title[k] for k in of} or not here & of or paused
            for x, now in {**rows, **{x: (at, 0) for x, at in self.beside(pid).items()}}.items():
                on = [lines[x], *since.get(x, ())]
                if not any(well(*now, *one) for one in on):
                    out[x] = [[n for k in (key, now[0]) for n in (*self.NAMES, "Mine 57") if medications.med_key(n) == k] for key, _ in on]
            return out

        def kept():
            return {**{("med_reminders", i): json.loads(r["body"])["med"] for i, r in rows_of(pid, "med_reminders").items()}, **self.beside(pid)}

        def settled(told):
            """With damage: what was said to be under a medication now, to be checked there, can be that one's from then on."""
            within, name = whole(), {medications.med_key(n): n for n in (*self.NAMES, "Mine 57")}
            paused = {("med_reminders", i) for i, r in rows_of(pid, "med_reminders").items() if r["paused"]}
            for x, at in kept().items():
                if (x[0] != "med_reminders" or x in paused) and any(
                        f"What was set while “{name[key]}” was " in y and f"is now under “{name[at]}”" in y for y in re.split("(?=What was set while)", " ".join(told))
                        for key, _ in (lines[x], *since.get(x, ()))):
                    since.setdefault(x, []).append((at, {k for k, m in within.items() if m == at}))

        def looked(was, asleep, told):
            for x, names in astray().items():
                self.assertTrue(x in was or x in blind or (x, kept()[x]) in asleep or any(all(n in y for n in one) for y in told for one in names), (seed, x, names, told, trace))

        def before():
            shows = self.meds(pid)
            return astray(), {(x, at) for x, at in kept().items() if at not in shows}   # (the second: by a name that can be shown again)

        def spoil():
            spoilt, mend = self.spoiled(pid, H)
            blind.add((spoilt or ())[:2])
            trace.append(("damaged", spoilt))
            return mend

        def show(k):
            was = before() if hurt else None
            spoilt, mend = self.spoiled(pid, H) if hurt and H.random() < .5 else (None, lambda: None)
            r = inside("DELETE", f"/api/profiles/{pid}/edits/{hidden[k]}")
            trace.append(("show", k, *([spoilt, r.status_code] if hurt else ())))
            mend()
            if spoilt and r.status_code != 200:
                self.assertEqual(r.status_code, 409, trace)
                r = inside("DELETE", f"/api/profiles/{pid}/edits/{hidden[k]}")
            self.assertEqual(r.status_code, 200)
            del hidden[k]
            if hurt:
                blind.add((spoilt or ())[:2])
                looked(*was, [])
        for n, what in enumerate(todo):
            if what == "import":
                new = [record(10 + n, R.choice(self.NAMES), (date.today() - timedelta(days=R.randrange(1, 60))).isoformat(), "med")] if R.random() < .3 else []
                title.update({x["key"]: x["title"] for x in new})
                fixes = [edit("rename", x["id"], x, title=to) for x in R.sample([*base, *new], R.choice((1, 1, 2))) if (to := R.choice(self.NAMES)) != x["title"]]
                was, told = before(), []
                imports.append(self.store(pid, new, fixes, told, updated > 0))
                trace.append(("import", imports[-1], [(x["key"], x["title"]) for x in new], [(f["key"], f["value"]["title"]) for f in fixes]))
                notes += told
                early = updated > 0
                if early:
                    updated -= 1
                    old.append(1)
                    blind.update(lines)   # (no note has it which records these were set on, so one can stay by its name)
                if not early:
                    looked(*was, told)
                if len(imports) > 1 and R.random() < .2:
                    undo()
            elif what == "line" and (meds := self.meds(pid)):
                key = R.choice(sorted(meds))
                name = next(n for n in (*self.NAMES, "Mine 57") if medications.med_key(n) == key)
                body = {"med": key, "name": name, "times": ["08:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [], "asneeded": False}
                with mode.database() as db, dbm.transaction(db):
                    i = db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(body))).lastrowid
                    dose = db.execute("INSERT INTO med_doses(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)",
                                      (pid, records._enc({"med": key, "name": name, "t": f"{OLD}T08:00", "status": "taken"}))).lastrowid
                    side = db.execute("INSERT INTO journal(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(
                        {"kind": "side_effect", "t": f"{OLD}T09:00", "title": "x", "med": name}))).lastrowid
                for x in (("med_reminders", i), ("med_doses", dose), ("journal", side)):
                    lines[x] = key, meds[key]
                    blind.update([x] if self.unsaid(pid) else ())
                trace.append(("line", i, key, sorted(meds[key])))
            elif what == "hide" and (k := R.choice(base)["key"]) not in hidden and any(k in of for of in self.meds(pid).values()):
                hidden[k], _ = self.edited(pid, k, {"action": "hide"}, spoil if hurt and H.random() < .5 else None)
                trace.append(("hide", k))
            elif what == "show" and hidden:
                show(R.choice(sorted(hidden)))
            elif what == "own" and (k := R.choice(base)["key"]) not in hidden and any(k in of for of in self.meds(pid).values()):
                was = before()
                eid, note = self.edited(pid, k, {"action": "rename", "title": "Mine 57"}, spoil if hurt and H.random() < .5 else None)
                own[k] = eid
                trace.append(("own", k, note))
                notes.append(note or "")
                looked(*was, [note or ""])
                if hurt:
                    settled([note or ""])
                if R.random() < .3:
                    was = before()
                    note = inside("DELETE", f"/api/profiles/{pid}/edits/{own.pop(k)}").json().get("note")
                    trace.append(("own back", k, note))
                    notes.append(note or "")
                    looked(*was, notes)
        for k in sorted(hidden) if R.random() < .5 else ():
            show(k)
        while imports:
            undo()
        for k in sorted(hidden):
            show(k)
        if hurt:
            return   # (what's set can be paused, or stay by its name, where nothing would be without the damage)
        final = {k: next((m for m, of in self.meds(pid).items() if k in of), None) or medications.med_key(t) for k, t in title.items()}
        now, mine = kept(), {i for i, r in rows_of(pid, "med_reminders").items() if r["paused"]}
        for x, (key, of) in lines.items():
            at, may, paused, line = now[x], {final[k] for k in of}, x[0] != "med_reminders" or x[1] in mine, x[0] == "med_reminders"   # (what's no line is only said)
            one = {title[k] for k in of}   # (what came in under one name is one medication, whatever the person calls some of it since)
            may |= {final[k] for k, name in title.items() if name in one}
            why = (seed, x, key, at, may, trace)
            if at == key and any("isn't among" in x for x in notes) and not any(key in m for m in [self.meds(pid)]):
                continue   # (said by its name, which is gone)
            said = any(" in one is now under " in y or " in one will then be under " in y for y in notes)
            self.assertIn(at, may | ({key} if paused or x in blind else set()) | ({at} if paused and said else set()), why)
            if at != key and len(one) > 1 and len(may) > 1:
                self.assertTrue(paused and said, why)
            elif line and len(may) == 1 and at in may and not old:   # (whose it is can't always be told then)
                self.assertFalse(paused, why)

    def test_a_line_is_never_on_another_without_a_word(self):
        first, _, last = os.environ.get("SEEDS", "").partition("-")
        for seed in range(int(first), int(last)) if last else (*range(20), 35, 45, 62, 73, 74, 80, 84, 128, 183, 222, 223, 242, 353, 420, 441, 733, 1048, 1088, 1096, 1196, 1201, 2171, 6142, 6588):   # (these went wrong once)
            with self.subTest(seed=seed):
                self.walk(seed)

    def test_nor_beside_a_damaged_row(self):
        first, _, last = os.environ.get("SEEDS", "").partition("-")
        for seed in range(int(first), int(last)) if last else (*range(20), 44, 97, 128, 281, 522, 791, 915, 1006, 1056, 1392, 1541, 1553, 2167, 2852, 3461, 3819, 5176, 5439, 7851, 8578, 10492):   # (these went wrong once)
            with self.subTest(seed=seed):
                self.walk(seed, hurt=True)


class NeverStuck(Undo):
    def test_a_merge_it_brought(self):
        """Of its own record, with a document, into one that was here; and it hid another."""
        pid = new_profile()
        mine, theirs = record(1, "Letter of mine", "2026-02-01", "letter"), record(9, "New letter", "2026-02-09", "letter")
        self.added(pid, an_export([mine, record(2, "My checkup")]))
        before = everything(pid)
        iid = self.added(pid, an_export([theirs], {"9": {"type": "file", "url": "documents/a.pdf", "ext": "pdf"}},
                                        {"edits": [edit("merge", 1, mine, other="f:9"), edit("hide", 2, record(2, "My checkup"))]}, {"documents/a.pdf": PDF}))
        self.assertNotEqual(everything(pid)["served"], before["served"])
        self.assertIsNone(self.undo(pid, iid))
        self.assertEqual(everything(pid), before)

    def test_a_lab_day_that_lists_very_many(self):
        """The same one over and over, and more of them than one question to the database holds."""
        for ids in ([2] * 300_000, [*range(10**9, 10**9 + 300_000)]):
            with self.subTest(len(set(ids))):
                pid = new_profile()
                self.added(pid, an_export([record(1, "Mine")]))
                before = everything(pid)
                iid = self.added(pid, an_export([record(2, "Ferritin", "2026-03-01", "labitem"), record(3, "Lab day", "2026-03-01", "lab")],
                                                {"2": {"type": "labs", "rows": [["Ferritin", "41 ng/mL", "", ""]]}, "3": {"type": "labday", "ids": [2]}}))
                with mode.database() as db, dbm.transaction(db):
                    day = next(i for i, r in rows_of(pid, "events").items() if json.loads(r["body"])["k"] == "lab")
                    db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc({"type": "labday", "ids": ids}), day))
                    records._bump(db, pid)
                self.undo(pid, iid)
                self.assertEqual(everything(pid), before)

    def test_very_many_marks(self):
        """What another import brought is looked through once, not once for each mark."""
        class Counted(dict):
            read = 0

            def values(self):
                Counted.read += 1
                return super().values()
        pid, many = new_profile(), 40
        marks = lambda word: {"marks": [{"key": f"f:{word}{i}", "value": {"hsa": True}, **BY} for i in range(many)]}   # noqa: E731
        first = self.added(pid, an_export(corrections=marks("a")))
        self.added(pid, an_export(corrections=marks("b")))
        others = phone_undo._others

        def counted(*of):
            return {k: {**x, "brought": {t: Counted(v) for t, v in x["brought"].items()}} for k, x in others(*of).items()}
        with mode.database() as db, mock.patch.object(phone_undo, "_others", counted):   # weakened: the same notes, which count how often they're gone through
            plan = phone_undo._Plan(db, pid, first, phone_undo.noted(db, first))
        self.assertEqual(len(plan.gone["cost_marks"]), many)
        self.assertLess(Counted.read, 5)

    def damaged(self, iid, note):
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET note=? WHERE id=?", (note, iid))

    def hidden(self):
        """A profile with a visit, and an import that brought another and hid the first."""
        pid = new_profile()
        self.added(pid, an_export([record(1, "Mine")]))
        before = everything(pid)
        return pid, self.added(pid, an_export([record(2, "New", "2026-03-01")], corrections={"edits": [edit("hide", 1, record(1, "Mine"))]})), before

    NOTES = ("enc:broken", "no JSON", "[]", "7", '"x"', '{"brought": 1, "replaced": {}}', '{"brought": {"edits": 5}}', '{"brought": {"edits": {"1": 7}}}',
             '{"brought": {"edits": {"x": "y"}}}', '{"used": []}', '{"made": 1}', '{"hung": []}', '{"moved": []}', '{"moved": {"journal": {"1": ["a"]}}}', '{"moved": {"journal": {"1": ["a", 2]}}}', '{"hung": {"journal": 7}}', '{"removed": [["followups"]]}',
             '{"replaced": [1]}', '{"replaced": [["edits", {}, "x", "y"]]}', '{"replaced": [["edits", [], 1, "y"]]}', "[" * 5000, '{"of": {}}', '{"of": {"sets": [["a", "A", 1]], "rows": {"journal": {"1": 1}}}}',
             '{"of": {"sets": [["a", "A", {}]], "rows": {}}}', '{"of": {"sets": [["a", "A"]], "rows": {}}}')

    def test_a_note_that_cant_be_read(self):
        """Not taken for none: nothing is changed, and it says what can be done."""
        pid, iid, _ = self.hidden()
        after = everything(pid)
        for note in self.NOTES:
            with self.subTest(note[:60]):
                self.damaged(iid, note if note.startswith("enc:") else crypto.enc(note))
                r = undone(pid, iid)
                self.assertEqual((r.status_code, r.json()["detail"]), (409, phone_undo.UNREADABLE))
                self.assertEqual(everything(pid), after)
                self.assertIsNone(self.note(pid, iid))
        self.damaged(iid, None)
        self.undo(pid, iid)   # none: there's nothing to put back
        self.assertEqual(len(rows_of(pid, "edits")), 1)

    def test_a_note_with_what_the_tables_dont_have(self):
        """As only a backup made by hand has, but shaped as one: ids and tables there aren't, and a row the table won't take in
        place of one that's there. The undo goes on, and leaves alone what it can't tell."""
        row = {"id": 10**30, "profile_id": 1, "pair": "x", "same": 7, "value": [1], "at": None, "no_such": 1}
        for note in ({"brought": {"users": {"1": "x"}, "journal": {str(10**30): "x", "-1": "x"}}, "hung": {"journal": [10**30], "users": [1]}},
                     {"removed": [["same_results", row], ["users", {"id": 1}], ["no table", {}]]}, "its row"):
            with self.subTest(str(note)[:40]):
                pid = new_profile()
                self.added(pid, an_export([record(1, "Mine")], corrections={"same": [{"a": "f:a", "b": "f:b", "same": False, "value": {}, **BY}]}))
                before = everything(pid)
                iid = self.added(pid, an_export([record(2, "New", "2026-03-01")]))
                if note == "its row":
                    ((i, there),) = rows_of(pid, "same_results").items()
                    note = {"replaced": [["same_results", row, i, phone_undo._print("same_results", there)]]}
                self.damaged(iid, crypto.enc(json.dumps(note)))
                self.assertIsNone(self.undo(pid, iid))
                self.assertEqual(everything(pid), before)

    def test_a_note_of_another_import_that_cant_be_read(self):
        pid, iid, before = self.hidden()
        other = self.added(pid, an_export([record(3, "Another", "2026-04-01")], followups=[{"id": 1, "text": "Call back", **BY}]))
        self.damaged(other, "enc:broken")
        self.undo(pid, iid)
        self.assertEqual(rows_of(pid, "edits"), {})

    def test_records_that_cant_be_put_together(self):
        """Undo is the way out of an import whose records can't be: with a document, a schedule, and even with no readable note."""
        for note in (True, False):
            with self.subTest(note=note):
                pid = new_profile()
                self.added(pid, an_export([record(1, "Fictipril 5 mg", OLD, "med")]))
                (m,) = self.medications(pid)
                self.scheduled(pid, m["key"])
                before, n = everything(pid), self.reminders(pid)
                iid = self.added(pid, an_export([record(2, "A letter", "2026-03-02", "letter")], {"2": {"type": "file", "url": "documents/a.pdf", "ext": "pdf"}}, files={"documents/a.pdf": PDF},
                                                corrections={} if not note else {"edits": [edit("rename", 1, record(1, "Fictipril 5 mg", OLD, "med"), title="Otheramide 5 mg")]}))
                with mode.database() as db, dbm.transaction(db):
                    db.execute("UPDATE events SET body=? WHERE import_id=?", (crypto.enc("[1]"), iid))
                    records._bump(db, pid)
                    self.assertIsNone(phone_undo.readable(lambda: medications.of_records(db, pid)), "they can't be")
                if not note:
                    self.damaged(iid, "enc:broken")
                self.assertIsNone(self.undo(pid, iid))
                self.assertEqual((everything(pid), self.reminders(pid)), (before, n))

    SHAPES = (3.7, 5, True, "x", {"a": 1}, [1], [[]], [[1]], [None], [[[1], "2026-03-01", ["x"]]], [[1, {"a": 1}, []]], [[1, 2, 3, 4]], [{"a": 1}, 2**70, 1.5])

    def test_a_lab_day_and_a_merged_lab_of_any_shape(self):
        """As a file has them: the lab events a lab day lists (ids), and those merged into one (folded)."""
        for what in ("ids", edits.FOLDED):
            for shape in self.SHAPES:
                with self.subTest(what, shape=shape):
                    pid = new_profile()
                    self.added(pid, an_export([record(1, "Mine")]))
                    before = everything(pid)
                    lab, day = {**record(2, "Ferritin", "2026-03-01", "labitem")}, record(3, "Lab day", "2026-03-01", "lab")
                    iid = self.added(pid, an_export([lab, day], {"2": {"type": "labs", "rows": [["Ferritin", "41 ng/mL", "", ""]]}, "3": {"type": "labday", "ids": [2]}},
                                                    labs=[{"name": "Ferritin", "unit": "ng/mL", "key": "f:s:1", "pts": [["2026-03-01T10:00:00", 41, None, None, "", "41"]]}]))
                    with mode.database() as db, dbm.transaction(db):
                        for i, r in rows_of(pid, "events").items():
                            body, detail = json.loads(r["body"]), json.loads(r["detail"]) if r["detail"] else None
                            if what == "ids" and body["k"] == "lab":
                                db.execute("UPDATE events SET detail=? WHERE id=?", (records._enc({**detail, "ids": shape}), i))
                            elif what != "ids" and body["k"] == "labitem":
                                db.execute("UPDATE events SET body=? WHERE id=?", (records._enc({**body, what: shape}), i))
                        records._bump(db, pid)
                    for page in ("timeline", "labs", "medications"):
                        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/{page}").status_code, 200, page)
                    self.undo(pid, iid)
                    self.assertEqual(everything(pid), before)


class Damaged(Undo):
    """What an import brought and can't be read any more, one value at a time."""
    PLAIN = "made up"   # no seal, and no JSON
    SIGNLESS = ("doc_tags", "journal_spots")   # the person can rename one, and nothing plain tells

    def whole(self):
        """Two full imports, and all of it again before each case (again). -> the second's id"""
        self.pid = new_profile()
        self.first = self.full(self.pid, 1)
        self.before = everything(self.pid)
        self.second = self.full(self.pid, 2, self.held(self.pid))
        self.keep()
        return self.second

    def keep(self):
        """again() brings back what there is now."""
        self.kept, copy = sqlite3.connect(":memory:"), os.path.join(TMP, f"kept-files-{self.pid}")
        self.addCleanup(self.kept.close)
        self.addCleanup(shutil.rmtree, copy, True)
        with mode.database() as db:
            db.backup(self.kept)
        folder = os.path.join(TMP, "profiles", str(self.pid))
        shutil.rmtree(copy, True)
        shutil.copytree(folder, copy)

        def again():
            with mode.database() as db:
                self.kept.backup(db)
            records.forget()
            shutil.rmtree(folder)
            shutil.copytree(copy, folder)
        self.again = again

    def damage(self, t, i, column, value=SCRAP, **more):
        with mode.database() as db, dbm.transaction(db):
            sets = {column: value, **more}
            db.execute(f"UPDATE {t} SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), i))
            records._bump(db, self.pid)

    def entries(self):
        r = inside("GET", f"/api/profiles/{self.pid}/imports")
        self.assertEqual(r.status_code, 200, r.body)
        return {x["id"]: x for x in r.json()["imports"]}

    def there(self, t, i):
        with mode.database() as db:
            return db.execute(f"SELECT 1 FROM {t} WHERE id=?", (i,)).fetchone() is not None

    def values(self):
        """[(table, a row of the second import, a sealed column of it)]: each table's first, and those made in the person's name."""
        with mode.database() as db:
            brought, out = phone_undo.noted(db, self.second)["brought"], []
            for t, ids in brought.items():
                sealed = sorted(c for x, _, c in atrest.FIELDS if x == t)
                rs = [dict(db.execute(f"SELECT * FROM {t} WHERE id=?", (i,)).fetchone()) for i in ids]
                rs.sort(key=lambda r: (r.get("action") or "", r["id"]))   # (a correction of a date, not a name: which comes first in an export varies)
                for r in [rs[0], *(r for r in rs[1:] if r.get("created_by") is not None)]:
                    out += [(t, r["id"], c) for c in sealed if r[c] is not None]
            self.assertEqual({t for t, _, _ in out}, {t for t in phone_undo.tables(db) if any(x == t for x, _, _ in atrest.FIELDS)} - {"settings"}, "(a payments file's)")
        return out

    def test_each_value(self):
        """The list and the question say so, another import is as it was, and the Undo takes the row along: the person has no
        use for it. One that nothing plain tells about stays, and is said."""
        self.whole()
        sound = self.entries()
        both, first = "Its schedule and logged doses stay.", sound[self.first]
        self.assertIn(both, first["note"])
        less = {"med_doses": "Its schedule stays.", "med_reminders": "Its logged doses stay."}   # (what that says is of the very row that can't be read)
        for t, i, column in self.values():
            other = {**first, "note": first["note"].replace(both, less.get(t, both))}
            for value in (SCRAP, self.PLAIN) if column in ("body", "value", "mapping") else (SCRAP,):
                with self.subTest(t, column=column, value=value):
                    self.again()
                    self.damage(t, i, column, value)
                    now, one = self.entries(), f"Of what this import brought or changed, 1 {phone_undo.WORDS[t][0]} can't be read, and"
                    note = f"{one} stays." if t in self.SIGNLESS else f"{one} goes with it."
                    self.assertEqual(now, {self.first: other, self.second: {**sound[self.second], "note": note}})
                    self.assertEqual(self.told(self.pid, self.second), (note, note))
                    self.assertEqual((self.undo(self.pid, self.second), self.there(t, i)), (note, True) if t in self.SIGNLESS else (None, False))
                    if t not in self.SIGNLESS:
                        self.assertEqual(everything(self.pid), self.before)

    def test_the_correction_that_names_a_medication(self):
        """Without it the medication hasn't that name, and what hangs on it goes back as ever."""
        self.whole()
        with mode.database() as db:
            i = next(r["id"] for r in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (self.pid,)).fetchall() if records._dec(r["value"])["title"] == "Otheramide 5 mg")
        self.damage("edits", i, "value")
        self.assertEqual({k: x["note"] for k, x in self.entries().items()},
                         {self.first: None, self.second: "Of what this import brought or changed, 1 correction can't be read, and goes with it."})
        self.assertIsNone(self.undo(self.pid, self.second))
        self.assertEqual(everything(self.pid), self.before)

    def test_each_the_person_changed(self):
        self.whole()
        with mode.database() as db:
            uid, signed = mode.person_id(), {t for t in phone_undo.tables(db) if any(c[1] == "changed_by" for c in db.execute(f"PRAGMA table_info({t})"))}
        done = set()
        for t, i, column in self.values():
            if t not in signed or t in done:
                continue
            done.add(t)
            with self.subTest(t):
                self.again()
                self.damage(t, i, column, changed_by=uid)
                note = f"Of what this import brought or changed, 1 {phone_undo.WORDS[t][0]} can't be read, and stays."
                self.assertIn(note, self.entries()[self.second]["note"])
                said = self.undo(self.pid, self.second)
                self.assertIn(note, said)
                self.assertNotIn("You changed", said)
                self.assertTrue(self.there(t, i))
        self.assertGreater(len(done), 12)

    def test_a_row_of_another_import(self):
        """The first import's damaged row is said of that one alone, and the second's Undo goes on."""
        self.whole()
        sound = self.entries()
        with mode.database() as db:
            brought = phone_undo.noted(db, self.first)["brought"]
        for t in ("journal", "med_doses", "med_reminders", "followups", "family_entries", "doc_catalog", "doc_links"):
            with self.subTest(t):
                self.again()
                self.damage(t, next(iter(brought[t])), "body")
                now = self.entries()
                self.assertEqual({k: x for k, x in now.items() if k != self.first}, {k: x for k, x in sound.items() if k != self.first})
                self.assertIn("goes with it", now[self.first]["note"])
                self.undo(self.pid, self.second)
                self.undo(self.pid, self.first)

    def test_several(self):
        self.whole()
        with mode.database() as db:
            brought = phone_undo.noted(db, self.second)["brought"]
        for i in brought["journal"]:
            self.damage("journal", i, "body")
        self.damage("doc_tags", *brought["doc_tags"], "name")
        self.damage("med_supply", *brought["med_supply"], "body", changed_by=mode.person_id())
        stays = "Of what this import brought or changed, 1 medication's supply settings and 1 document tag can't be read, and stay."
        self.assertEqual(self.note(self.pid, self.second), f"{stays} Of what this import brought or changed, 2 journal entries can't be read, and go with it.")
        self.assertEqual(self.undo(self.pid, self.second), stays)

    def test_the_persons_own_under_a_number_that_was_the_imports(self):
        """SQLite gives the number of a row that's gone to the next: that one is the person's, and stays."""
        self.whole()
        with mode.database() as db, dbm.transaction(db):
            i = max(phone_undo.noted(db, self.second)["brought"]["med_doses"])
            db.execute("DELETE FROM med_doses WHERE id=?", (i,))
            db.execute("INSERT INTO med_doses(id, profile_id, body, created_by, created_name, created) VALUES(?, ?, ?, ?, 'x', ?)",
                       (i, self.pid, SCRAP, mode.person_id(), dbm.now() + 5))
        self.assertIn("1 logged dose can't be read, and stays.", self.undo(self.pid, self.second))
        self.assertTrue(self.there("med_doses", i))

    def test_a_row_a_later_import_changed(self):
        """In either order it's that import's: taken back, it's as the first had left it; else it goes with the later one."""
        self.whole()
        with mode.database() as db, dbm.transaction(db):
            i = next(iter(phone_undo.noted(db, self.first)["brought"]["followups"]))
            was = dict(db.execute("SELECT * FROM followups WHERE id=?", (i,)).fetchone())
            db.execute("UPDATE followups SET body=? WHERE id=?", (records._enc({**records._dec(was["body"]), "text": "Another"}), i))
            note = phone_undo.noted(db, self.second)   # weakened: no file is known that changes one, so what it would have noted is put there by hand
            left = phone_undo._of("followups", db.execute("SELECT * FROM followups WHERE id=?", (i,)).fetchone())
            phone_undo._note(db, self.second, {**note, "replaced": [["followups", phone_undo.rowprint.opened("followups", was), i, left]]})
            db.execute("UPDATE followups SET body=? WHERE id=?", (SCRAP, i))
            db.commit()
            db.execute("BEGIN")
            db.backup(self.kept)
        self.assertIsNone(self.undo(self.pid, self.second))
        self.assertIn("Call back 1", json.dumps(rows_of(self.pid, "followups")))
        self.again()
        self.undo(self.pid, self.first)
        self.assertTrue(self.there("followups", i))
        self.undo(self.pid, self.second)
        self.assertFalse(self.there("followups", i))

    def test_adding_beside_one(self):
        """A file is reviewed as ever, or it's said that the records are damaged: not the file, which a reader's own failure is."""
        self.whole()
        said, ends = phone_damage.NOT_ADDED_SAID.format(named(self.pid)), {}
        for t, i, column in self.values():
            for value in (SCRAP, self.PLAIN):
                with self.subTest(t, column=column, value=value):
                    self.again()
                    self.damage(t, i, column, value)
                    j = adding.ended(self.pid, adding.sent(self.pid, an_export([record(77, "New visit")])).json()["id"], "preview")
                    self.assertIn((j["state"], j["message"]), (("preview", None), ("failed", said)))
                    ends.setdefault(j["state"], set()).add(t)
        self.assertEqual({"journal", "med_doses", "followups", "labmap_changes"} - ends["failed"], set())
        self.assertIn("med_reminders", ends["preview"])
        with mode.database() as db:
            for e in (sandbox.Crashed(""), jobs.Failed("Made up.")):
                self.assertNotIn("records can't be read", jobs._explain(e, "parsing", db, self.pid))
            self.assertEqual(jobs._explain(KeyError("x"), "saving", db, self.pid), said)
            db.execute("UPDATE profiles SET name='' WHERE id=?", (self.pid,))
            self.assertEqual(jobs._explain(KeyError("x"), "saving", db, self.pid), phone_damage.NOT_ADDED_SOME)

    def test_what_the_list_itself_reads(self):
        """The app's own values of an import: its name, its job's, its upload's, what was typed, and an undone one's. Without them
        there's less to say; the list, the other entries and the undo are as ever."""
        self.whole()
        day = {"kind": "labs", "day": "2026-03-03", "rows": [{"test": "Ferritin", "value": "40", "unit": "ng/mL"}]}
        ask = lambda **more: inside("POST", f"/api/profiles/{self.pid}/phone/type", {**day, **more}).json()   # noqa: E731
        typed = ask(save=True, mark=ask()["mark"])["import"]
        third = self.added(self.pid, an_export([record(99, "Another", "2026-04-01")]))
        self.undo(self.pid, third)
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET name=? WHERE id=?", (crypto.enc("Mine"), self.second))
            row = db.execute("SELECT id, at FROM import_undos WHERE profile_id=?", (self.pid,)).fetchone()
        self.keep()
        sound, own = self.entries(), self.second
        self.assertEqual(sound[own]["name"], "Mine")
        gone = {"id": third, "at": row["at"], "label": history.NOT_KEPT, "state": "undone", "can_undo": False, "undone_at": row["at"], "undone_by": sound[third]["undone_by"],
                "files": [], "file_count": 0, "counts": {}, "removal": False, "watch": False, "lab_matches": 0}
        for t, column, one, what in (("imports", "name", own, {"name": None}), ("jobs", "summary", own, {"range": None}), ("uploads", "manifest", own, {"files": [], "file_count": 0}),
                                     ("imports", "note", typed, {}), ("import_undos", "entry", third, {**dict.fromkeys(sound[third]), **gone})):
            for value in (SCRAP, self.PLAIN, crypto.enc("[1]")) if column != "name" else (SCRAP,):
                with self.subTest(t, column=column, value=value[:12]):
                    self.again()
                    i = row["id"] if one == third else sound[one]["upload"] if t == "uploads" else sound[one]["job"] if t == "jobs" else one
                    self.damage(t, i, column, value)
                    now = self.entries()
                    self.assertEqual({k: x for k, x in now.items() if k != one}, {k: x for k, x in sound.items() if k != one})
                    self.assertEqual({k: x for k, x in now[one].items() if k != "counts"}, {**{k: x for k, x in sound[one].items() if k != "counts"}, **{k: x for k, x in what.items() if k != "counts"}})
                    self.assertTrue(isinstance(now[one]["counts"], dict))
                    if one != third:
                        files = len(sealed_files(self.pid))
                        self.assertEqual(undone(self.pid, one).status_code, 200)
                        self.assertEqual(self.entries()[one]["state"], "undone")
                        self.assertEqual(len(sealed_files(self.pid)) < files, one == own, "its upload goes")

    def test_a_document_whose_path_cant_be_read(self):
        """Its file could be any, so no upload goes; no undo is refused for it."""
        self.whole()
        for whose in (self.first, self.second):
            for value in (SCRAP, self.PLAIN):
                with self.subTest(own=whose == self.second, value=value):
                    self.again()
                    with mode.database() as db:
                        i = db.execute("SELECT id FROM documents WHERE import_id=?", (whose,)).fetchone()[0]
                    self.damage("documents", i, "path", value)
                    files = len(sealed_files(self.pid))
                    self.undo(self.pid, self.second)
                    self.assertEqual(len(sealed_files(self.pid)) < files, whose == self.second)

    BESIDE = ("followups", "cost_bills", "cost_plans", "claim_appeals", "records_requests", "family_entries", "doc_catalog", "doc_links", "doc_rules", "events", "series",
              "results", "imports")

    def test_what_the_person_set_beside_another_imports_damage(self):
        """Their own schedule goes back with the medication when the import that renamed it is undone, whatever of a third import
        can't be read."""
        self.pid = new_profile()
        was = record(901, "Quillapril 5 mg", OLD, "med")
        self.added(self.pid, an_export([was]))
        third = self.full(self.pid, 1)
        second = self.added(self.pid, an_export([record(902, "A letter", "2026-03-02", "letter")], corrections={"edits": [edit("rename", 901, was, title="Otherol 5 mg")]}))
        m = next(m for m in self.medications(self.pid) if m["name"] == "Otherol 5 mg")
        self.scheduled(self.pid, m["key"])
        self.keep()
        self.undo(self.pid, second)
        want = self.hangs(self.pid)["med_reminders"]
        self.assertIn("quillapril", want)
        self.assertNotIn("otherol", want)
        for t in self.BESIDE:
            with self.subTest(t):
                self.again()
                with mode.database() as db:
                    i = db.execute(f"SELECT max(id) FROM {t} WHERE {'id' if t == 'imports' else 'import_id'}=?", (third,)).fetchone()[0] if t in ("events", "series", "results", "imports") \
                        else next(iter(phone_undo.noted(db, third)["brought"][t]))
                self.damage(t, i, "meta" if t == "imports" else "body")
                said = self.undo(self.pid, second)
                if t == "events":   # (it could have been a medication of that name)
                    self.assertRegex(said, "was “Quillapril 5 mg” and possibly another in one .* The schedule is paused")
                else:
                    self.assertIsNone(said)
                self.assertEqual(self.hangs(self.pid)["med_reminders"], want)

    def test_a_note_that_cant_be_read_beside_damage(self):
        """What the import changed can't be told, and undoing it wouldn't mend the other's: it's refused in the words for that, and
        nothing is changed. Without a note to read, only an import whose own records can't be put together is undone."""
        self.whole()
        with mode.database() as db:
            i = next(iter(phone_undo.noted(db, self.first)["brought"]["followups"]))
        self.damage("followups", i, "body")
        self.damage("imports", self.second, "note")
        whole = dump()
        r = undone(self.pid, self.second)
        self.assertEqual((r.status_code, r.json()["detail"]), (409, phone_undo.UNREADABLE))
        self.assertEqual(dump(), whole)

    def test_a_link_of_the_persons_own(self):
        """Damaged, under a number that was the import's: it goes with what it points to, and isn't said to stay."""
        self.whole()
        with mode.database() as db, dbm.transaction(db):
            brought = phone_undo.noted(db, self.second)["brought"]
            links, h = list(brought["doc_links"]), doccat.rec_hash(db, {"type": "journal", "id": next(iter(brought["journal"]))})
            db.execute("UPDATE doc_links SET body=?, doc_hash='another', rec_hash=?, created_by=?, created=? WHERE id=?", (SCRAP, h, mode.person_id(), dbm.now() + 5, links[0]))
            records._bump(db, self.pid)
        self.assertIsNone(self.undo(self.pid, self.second))
        self.assertFalse(self.there("doc_links", links[0]))

    def test_a_record_of_it(self):
        """One of its records that can't be read still refuses its undo, in words of its own, and closes no list."""
        self.whole()
        with mode.database() as db:
            i = db.execute("SELECT max(id) FROM events WHERE import_id=?", (self.second,)).fetchone()[0]
        self.damage("events", i, "body")
        whole = dump()
        self.assertEqual(set(self.entries()), {self.first, self.second})
        r = undone(self.pid, self.second)
        self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.NOT_UNDONE_SAID.format(named(self.pid)), "damaged": True}))
        self.assertEqual(dump(), whole)

    def test_where_it_cant_be_undone(self):
        """In words of its own, with nothing changed; the list stays open."""
        self.whole()
        with mode.database() as db:
            i = next(iter(phone_undo.noted(db, self.second)["brought"]["journal"]))
        self.damage("journal", i, "body")
        whole, name = dump(), named(self.pid)
        for fails in ("take_back", "_Plan"):
            with mock.patch.object(phone_undo, fails, side_effect=crypto.KeyError_("made up")):   # weakened: whatever else of it can't be read
                r = undone(self.pid, self.second)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": phone_damage.NOT_UNDONE_SAID.format(name), "damaged": True}))
                self.assertEqual(dump(), whole)
                if fails == "_Plan":
                    self.assertEqual(self.told(self.pid, self.second), (phone_undo.UNREAD_SAID,) * 2)
        with mode.database() as db, mock.patch.object(phone_undo, "_Plan", side_effect=RuntimeError("made up")), self.assertRaises(RuntimeError):   # weakened: no damage, so not said to be
            phone_undo.left(db, self.pid, self.second)


if __name__ == "__main__":
    unittest.main()
