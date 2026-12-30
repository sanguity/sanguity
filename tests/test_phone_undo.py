#!/usr/bin/env python3
"""Undo in the phone app (server/phone_undo.py): it takes back everything an import wrote for the profile, in every table,
while it's still as the import left it. What the person changed since is theirs: it stays, and is said.

- The rule is read from the schema: a table added later is taken back too, or named with the reason it isn't.
- An export with something of every kind, added to a profile with records of its own and undone: every table and every file
  as before.
- An import never keeps its own undo from working: a merge it brought, a note or records that can't be read.
- What can't be read any more closes neither the list nor the Undo: it goes with it, or stays and is said, one value at a time.
- A phone that's full in the middle of an undo, or of any other change, says so, and nothing has changed.
- What hangs on a medication goes where the medication goes; a schedule or a dose left without one is said by name.

The corrections and choices of several imports undone in any order are tests/test_phone_add.py's; imports, renames, schedule lines
and undos in any order tests/test_phone_undo_walk.py's.

Fictional data only.

  python3 tests/test_phone_undo.py
"""
import atexit, contextlib, errno, hashlib, json, logging, os, re, shutil, sqlite3, struct, sys, unittest, zlib
from datetime import date, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_add as adding   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)
from test_phone_add import CSV, PDF, TMP, inside, job, mode, new_profile, sealed_files, undone, zipped   # noqa: E402,F401

from server import activity, atrest, costplan, crossmatch, crypto, db as dbm, doccat, edits, export, family, history, jobs, journal_photos, med_reminders, medications   # noqa: E402
from server import phone_add, phone_backup, phone_damage, phone_lines, phone_meds, phone_undo, records, sandbox, settings, uploads, visitprep, watch_store   # noqa: E402

atexit.register(shutil.rmtree, TMP, True)
OLD, NEW, SOON, YESTERDAY, TODAY = ((date.today() + timedelta(days=n)).isoformat() for n in (-60, -5, 30, -1, 0))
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
        "same": [{"a": held["results"][0], "b": held["results"][1], "same": False, "value": {}, **BY}], "marks": [{"key": k(7), "value": {"hsa": "HSA"}, **BY}],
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


TENSES = {"will then be": "is now", "will be paused": "is paused", "Check then that": "Check that", "you already have:": "you already had:", "you already have.": "you already had.", "won't start again by itself": "isn't started again by itself", "will run again": "runs again",
        "will stay paused": "stays paused", "” goes too. ": "” isn't among your medications any more. ", "its reminders stop": "its reminders have stopped", "” stops": "” has stopped"}

HERE = {"It": "It's", "They": "They're", "it": "it's", "they": "they're"}
PAUSED = "(is|are|will be) paused"   # (what stays paused isn't paused by it)


def done(then):
    """What's said beforehand, in the words of it done; what can't be read and goes along is said beforehand alone."""
    then = re.sub(r"\b([Ii]t|[Tt]hey) will then be under (“[^”]*”)\.", lambda m: f"{HERE[m[1]]} under {m[2]} now.", then or "")
    then = re.sub("((?:The|[0-9,]+) schedules(?: “[^”]*”(?:,| and)?)*(?: (?:and )?[0-9,]+ more)?) will be paused", r"\1 are paused", then)
    for a, b in TENSES.items():
        then = then.replace(a, b)
    return re.sub("Of what this import brought or changed, 1 [^.]+ can't be read, and goes with it. ?", "", then).strip() or None


DOUBT = "Some of your records can't be read, so it isn't certain that what was set for “{}” belongs under “{}”"   # (and what, to be checked)


def moved(said):
    """[(from, to)] of the medications whose names what was set on them is said to have changed."""
    return sorted((b, a) if again else (a, b) for a, again, b in re.findall("What was set for “([^”]*)” is now under (it again, and no longer under )?“([^”]*)”", said or ""))


class Undo(adding.Adding):
    maxDiff = 6000

    def undone_so(self, pid, iid, *moves):
        """Undoes the import: the review, the history and its answer say the same, and of what's set on medications these moves. -> the words"""
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual((then, done(then), moved(said)), (note, said, sorted(moves)))
        return said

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
        for do, said in ((untouched, None), (theirs, f"{yours}1 schedule, 1 journal entry, 1 logged dose and 1 bill."), (hung, f"{yours}1 document tag.")):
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

    def test_two_imports_that_rename_it_in_either_order(self):
        """With a dose logged before, between and after them: each that's under another name by that is said."""
        newer = record(2, "Fictionamide 5 mg", NEW, "med")
        for name in ("Otheramide 5 mg", "Newinol 5 mg"):
            for older_first in (True, False):
                went = {("Otheramide 5 mg", True): ([("Otheramide 5 mg", "Fictionamide 5 mg")],) * 2, ("Otheramide 5 mg", False): ([], []),
                        ("Newinol 5 mg", True): ([], [("Newinol 5 mg", "Fictionamide 5 mg")]), ("Newinol 5 mg", False): ([("Newinol 5 mg", "Otheramide 5 mg")], [])}[name, older_first]
                with self.subTest(name, older_first=older_first):
                    pid = new_profile()
                    self.added(pid, an_export([self.WAS]))
                    self.dosed(pid, "Fictionamide")
                    one = self.added(pid, an_export(corrections=self.NAMED))
                    self.dosed(pid, "Otheramide")
                    two = self.added(pid, an_export([newer], corrections={"edits": [edit("rename", x["id"], x, title=name) for x in (self.WAS, newer)]}))
                    self.dosed(pid, name.split()[0])
                    for iid, moves in zip((one, two) if older_first else (two, one), went):
                        self.undone_so(pid, iid, *moves)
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
        self.undone_so(pid, one, ("Fictinol 5 mg", "Fictionamide 5 mg"))
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictionamide"])
        self.undone_so(pid, two)
        self.assertEqual(self.hangs(pid)["med_doses"], ["fictinol"])

    def hide(self, pid, name):
        """Each listing of the medication of that name hidden, as the app does it. -> the corrections' ids"""
        with mode.database() as db:
            ids = list(phone_undo._where([m for m in medications.of_records(db, pid) if m["name"] == name]))
        got = [inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": i}) for i in ids]
        self.assertEqual({r.status_code for r in got}, {201}, got[0].body)
        return [r.json()["id"] for r in got]

    def line(self, pid, name):
        """A schedule line set on the medication of that name. -> its id"""
        was = set(rows_of(pid, "med_reminders"))
        self.scheduled(pid, next(m["key"] for m in self.medications(pid) if m["name"] == name))
        (i,) = set(rows_of(pid, "med_reminders")) - was
        return i

    def lines(self, pid):
        return {i: (json.loads(r["body"])["med"], r["paused"]) for i, r in rows_of(pid, "med_reminders").items()}

    ONE, TWO = WAS, record(3, "Fictinol 5 mg", NEW, "med")   # the older, and the newer one

    def named(self, *of):
        """An export that renames records: (record, its new name)."""
        return an_export(corrections={"edits": [edit("rename", x["id"], x, title=name) for x, name in of]})

    def reviewed_notes(self, pid, files):
        """(what the review of the files says of medications, the import once it's added). What becomes of a schedule is open, and no loss of the file's."""
        jid = self.reviewed(pid, files)["id"]
        r = inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()
        self.assertEqual((r["left"], [x for x in r["notes"] if not x["open"] and ("chedule" in x["said"] or "was set" in x["said"])]), (None, []))
        return [x["said"] for x in r["notes"]], adding.saved(pid, jid)["import_id"]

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
        """The person's own rename of record x. -> (the correction's id, what the answer says of it: its notes, else None)"""
        with mode.database() as db:
            i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == x["key"])
        r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": i, "title": title})
        self.assertEqual(r.status_code, 201, r.body)
        return r.json()["id"], self.noted(r)

    @staticmethod
    def noted(r):
        """What an answer's notes say, as one text; None for none."""
        return " ".join(x["said"] for x in r.json().get("notes") or ()) or None

    def back(self, pid, eid):
        r = inside("DELETE", f"/api/profiles/{pid}/edits/{eid}")
        self.assertEqual(r.status_code, 200, r.body)
        return self.noted(r)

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


class Rings(Undo):
    """No schedule line rings for another medication, or in doubt, without a word: whatever changed the names, how things are before and after
    it is compared in one place (phone_lines.compared), which pauses a line and says so."""
    F, G, O = record(1, "Fictionamide 5 mg", OLD, "med"), record(3, "Fictinol 5 mg", NEW, "med"), record(4, "Otheramide 5 mg", OLD, "med")
    NEWER = record(2, "Fictionamide 5 mg", NEW, "med")
    line, lines, hide, named, called, back, reviewed_notes = (getattr(Medications, n) for n in ("line", "lines", "hide", "named", "called", "back", "reviewed_notes"))
    damaged, HOLDS = Medications.damaged, Medications.HOLDS
    noted = staticmethod(Medications.noted)
    ONCE = "paused until you resume it"

    def left_behind(self):
        """A schedule of a medication whose import is undone, beside another medication. -> (the profile, the line)"""
        pid = new_profile()
        self.added(pid, an_export([self.O]))
        iid = self.added(pid, an_export([self.F]))
        i = self.line(pid, "Fictionamide 5 mg")
        self.assertEqual(self.undo(pid, iid), "“Fictionamide 5 mg” isn't among your medications any more. The schedule you made for it stays, but its reminders have stopped.")
        self.assertEqual((self.reminders(pid), self.lines(pid)[i]), (0, ("fictionamide", 0)))
        return pid, i

    def test_what_is_kept_answers_only_the_same_question(self):
        """Not one without a correction, of what was read before, or beside what can't be read, whose doubt is told each time."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.O]))
        eid = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": self.event(pid, self.F)[0], "title": "Fictinol 5 mg"}).json()["id"]
        names = lambda got: {m["name"] for m in got[0]}   # noqa: E731
        with mode.database() as db, medications.ahead(db, pid):
            given = medications.kept(db, pid)
            with mock.patch.object(medications, "_whole", side_effect=AssertionError("asked again")):   # weakened: so that only what's kept can answer
                self.assertEqual(names(medications.whole(db, pid, lost=set())), {"Fictinol 5 mg", "Otheramide 5 mg"})
                for more in ({"but": {eid}}, {"given": given}, {"lost": {0}}):
                    with self.assertRaises(AssertionError):
                        medications.whole(db, pid, **more)
            self.assertEqual(names(medications.whole(db, pid, but={eid})), {"Fictionamide 5 mg", "Otheramide 5 mg"})
            self.assertEqual(names(medications.whole(db, pid)), {"Fictinol 5 mg", "Otheramide 5 mg"})
        with mode.database() as db:
            db.execute("UPDATE edits SET value='no field' WHERE id=?", (eid,))
            alone, inside_ = set(), (set(), set())
            medications.whole(db, pid, lost=alone)
            with medications.ahead(db, pid):
                for lost in inside_:
                    medications.whole(db, pid, lost=lost)
        self.assertGreater(len(alone), 1)
        self.assertEqual(inside_, (alone, alone))

    def event(self, pid, x):
        with mode.database() as db:
            return [e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == x["key"]]

    def changed(self, pid, name, i, **more):
        """Line i changed as the app does it. -> the answer"""
        at = f"/api/profiles/{pid}/phone/medications/{next(m['key'] for m in self.medications(pid) if m['name'] == name)}/schedule"
        x = next(x for x in inside("GET", at).json()["lines"] if x["id"] == i)
        r = inside("PUT", f"{at}/{i}", {**x, **more})
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()

    VISIT = record(9, "Office visit")

    def joined(self, *of):
        """An export that joins records: (the one that stays, the one that goes into it)."""
        return an_export(corrections={"edits": [edit("merge", x["id"], x, other=y["key"]) for x, y in of]})

    def edit_of(self, pid, action):
        """The id of the profile's only correction of that kind."""
        (i,) = (i for i, r in rows_of(pid, "edits").items() if r["action"] == action)
        return i

    def test_a_correction_with_an_odd_note_is_taken_back(self):
        """What a file says a correction took along is kept of none of any kind; and one that was saved with it can be taken back."""
        stay = record(8, "Hospital stay", k="stay")
        for action, x, value in (("kind", self.VISIT, {"k": "procedure"}), ("not_stay", stay, {}), ("date", self.F, {"t": NEW + "T10:00:00"}), ("rename", self.F, {"title": "Newinol 5 mg"}),
                                 ("hide", self.F, {}), ("merge", self.F, {"other": self.G["key"]})):
            for odd in ({"paused": 5}, 7, [1], {"reminders": [[1, 2]], "doses": {"a": 1}, "journal": [[[], "a", "b"], 3], 5: None}):
                with self.subTest(action, odd=odd):
                    pid = new_profile()
                    self.added(pid, an_export([self.F, self.G, self.VISIT, stay]))
                    self.added(pid, an_export(corrections={"edits": [edit(action, x["id"], x, **value, moved=odd)]}))
                    eid = self.edit_of(pid, action)
                    kept = json.loads(rows_of(pid, "edits")[eid]["value"])
                    self.assertNotIn("moved", kept)
                    with mode.database() as db, dbm.transaction(db):
                        db.execute("UPDATE edits SET value=? WHERE id=?", (records._enc({**kept, "moved": odd}), eid))
                    self.back(pid, eid)
                    self.assertEqual(rows_of(pid, "edits"), {})

    ACTIVE, ENDED = {"type": "med", "status": "Active"}, {"type": "med", "status": "Completed", "end": NEW}

    def sent_again(self, *of, more=()):
        """An export with records here again, as it has them by now: (record, its details)."""
        return an_export([*(x for x, _ in of), *more], {str(x["id"]): d for x, d in of})

    def kept_line(self, pid):
        """A schedule line of Fictionamide as one that's kept: on one that has ended the app sets none."""
        body = {"med": "fictionamide", "name": "Fictionamide 5 mg", "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [], "asneeded": False}
        with mode.database() as db, dbm.transaction(db):
            return db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(body))).lastrowid

    def test_the_words_for_what_was_set_on_two(self):
        """As one name, it's said as of that one; where that's the medication it's under, only of a line that's paused."""
        dose, line = (("med_doses", 1), {}), (("med_reminders", 1), {"body": {"times": ["08:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [{"amount": 1, "unit": "tablet"}], "asneeded": False}})
        many = [f"{x}ol" for x in ("Fictin", "Second", "Third", "Fourth", "Fifth")]
        for will, x, parts, off, want in (
                (True, dose, many[:2], False, "What was set when “Fictinol” and “Secondol” were one medication will then be under “Fictinol”: 1 logged dose. Check then that it belongs there."),
                (False, dose, many, False, "What was set when “Fictinol”, “Secondol”, “Thirdol” and 2 more were one medication is now under “Fictinol”: 1 logged dose. Check that it belongs there."),
                (False, dose, ["Secondol"] * 2, False, "What was set for “Secondol” is now under “Fictinol”: 1 logged dose. Check that it belongs there."),
                (False, dose, ["Fictinol"] * 2, False, None),
                (False, line, ["Fictinol"], True, "The schedule “1 tablet at 8:00 AM every day” is paused. It's under “Fictinol” now. If it belongs there, open that medication and resume it."),
                (True, line, many[:2], True, "The schedule “1 tablet at 8:00 AM every day” will be paused. It was set when “Fictinol” and “Secondol” were one medication, and it will then be under “Fictinol”. If it belongs there, open that medication and resume it."),
                (False, line, ["Secondol"] * 2, True, "The schedule “1 tablet at 8:00 AM every day” is paused. It was set for “Secondol”, and it's under “Fictinol” now. If it belongs there, open that medication and resume it.")):
            with self.subTest(want):
                says = phone_lines._Says(will)
                says.two(*x, parts, "Fictinol", off)
                self.assertEqual([said for _, said in says.notes()], [want] if want else [])

    def test_whats_paused_is_said_first(self):
        """Before the doses beside it and the schedules that go on; of two, what to do is said once, for both."""
        dose, at = (("med_doses", 1), {}), lambda *times: (("med_reminders", 1), {"body": {"times": list(times), "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [{"amount": 1, "unit": "tablet"}] * len(times), "asneeded": False}})
        one, two = "1 tablet at 8:00 AM every day", "1 tablet at 9:00 PM every day"
        both, beside = ["Fictinol", "Secondol"], "What else was set while they were one is now under “Fictinol”: "
        when = "when “Fictinol” and “Secondol” were one medication"
        for will, things, want in (
                (False, [(dose, False), (at("08:00"), True)], f"The schedule “{one}” is paused. It was set {when}, and it's under “Fictinol” now. If it belongs there, open that medication and resume it. {beside}1 logged dose. Check that it belongs there."),
                (False, [(at("21:00"), False), (at("08:00"), True)], f"The schedule “{one}” is paused. It was set {when}, and it's under “Fictinol” now. If it belongs there, open that medication and resume it. {beside}{two}. Check that it belongs there."),
                (False, [(at("08:00"), True), (at("21:00"), True)], f"The schedules “{one}” and “{two}” are paused. They were set {when}, and they're under “Fictinol” now. If they belong there, open that medication and resume them."),
                (True, [(at("08:00"), True), (at("21:00"), True)], f"The schedules “{one}” and “{two}” will be paused. They were set {when}, and they will then be under “Fictinol”. If they belong there, open that medication and resume them.")):
            with self.subTest(want):
                says = phone_lines._Says(will)
                for x, off in things:
                    says.two(*x, both, "Fictinol", off)
                self.assertEqual([said for _, said in says.notes()], [want])
        says = phone_lines._Says(False)
        says.two(("med_reminders", 1), {"body": {"times": 8}}, both, "Fictinol", True)
        self.assertEqual([said for _, said in says.notes()], [f"1 schedule is paused. It was set {when}, and it's under “Fictinol” now. If it belongs there, open that medication and resume it."], "it has no words of its own")
        for size in (30, 70, 200):   # (what it was called is cut first, never left out; that of the medication it's under last)
            for more in (0, 3):
                for will in (True, False):
                    for beside_ in (False, True):
                        with self.subTest(size=size, more=more, will=will, beside=beside_):
                            says, to, names = phone_lines._Says(will), "T" * size, ["Q" * size, "R" * size, *(f"{n}" * size for n in range(more))]
                            for x, off in ((at("08:00"), True), *([(dose, False), (at("21:00"), False), ((("journal", 1), {}), False)] if beside_ else [])):
                                says.two(*x, names, to, off)
                            (said,) = [y for _, y in says.notes()]
                            self.assertLessEqual(len(said), phone_lines.MOST)
                            self.assertTrue("“" + "Q" * 20 in said and "“" + "R" * 20 in said and "paused. " in said, said)
                            self.assertTrue(beside_ or "It was set when “QQ" in said and "“" + "T" * min(size, 79) in said, said)
        says = phone_lines._Says(False)
        for x, off in ((dose, False), (at("08:00"), True), (at("21:00"), True)):
            says.doubt(*x, "Secondol", "Fictinol", off)
        self.assertEqual([said for _, said in says.notes()], [f"The schedules “{one}” and “{two}” are paused until you resume them. {DOUBT.format('Secondol', 'Fictinol')}: 1 logged dose. Check it."])


class Refusal(Exception):
    """The app says that what's damaged is in the way."""


class NeverStuck(Undo):

    def damaged(self, iid, note):
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET note=? WHERE id=?", (note, iid))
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
        marks = lambda word: {"marks": [{"key": f"f:{word}{i}", "value": {"hsa": "HSA"}, **BY} for i in range(many)]}   # noqa: E731
        first = self.added(pid, an_export(corrections=marks("a")))
        self.added(pid, an_export(corrections=marks("b")))
        others = phone_undo._others

        def counted(*of):
            return {k: {**x, "brought": {t: Counted(v) for t, v in x["brought"].items()}} for k, x in others(*of).items()}
        with mode.database() as db, mock.patch.object(phone_undo, "_others", counted):   # weakened: the same notes, which count how often they're gone through
            plan = phone_undo._Plan(db, pid, first, phone_undo.noted(db, first))
        self.assertEqual(len(plan.gone["cost_marks"]), many)
        self.assertLess(Counted.read, 5)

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

    def test_what_a_record_was_cant_be_read(self):
        """A record that an import changed in place can't be put back where what it was, or what a later import found it as, can't be read: the undo is refused in the
        words for a note that can't be, the history says so beforehand, and nothing is changed."""
        one, details = record(1, "Fictionamide 5 mg", k="med"), {"type": "med", "status": "Active"}
        pid = new_profile()
        self.added(pid, an_export([one, record(2, "Mine")], {"1": details}))
        first, second = (self.added(pid, an_export([{**one, "title": title}, record(2, "Mine")], {"1": details})) for title in ("Fictionamide 10 mg", "Fictionamide 20 mg"))
        with mode.database() as db:
            kept = {r["import_id"]: (r["id"], r["previous"]) for r in db.execute("SELECT c.* FROM sync_changes c JOIN imports i ON i.id=c.import_id WHERE i.profile_id=?", (pid,))}
        self.assertEqual({*kept}, {first, second})
        whole = everything(pid)

        def put(iid, value):
            with mode.database() as db, dbm.transaction(db):
                db.execute("UPDATE sync_changes SET previous=? WHERE id=?", (value, kept[iid][0]))
        was = records._dec(kept[second][1])
        for value in ("enc:broken", *(crypto.enc(x) for x in ("no JSON", "[]", "7", "{}", '{"body": 7, "detail": null}', json.dumps({"body": was["body"]}),
                                                              json.dumps({**was, "detail": 7}), json.dumps({**was, "results": 5})))):
            for hurt, refused in ((second, (first, second)), (first, (first,))):
                with self.subTest(value[:30], hurt=hurt == first):
                    put(hurt, value)
                    changed = everything(pid)
                    for iid in refused:
                        r = undone(pid, iid)
                        self.assertEqual((r.status_code, r.json()["detail"]), (409, phone_undo.UNREADABLE))
                        self.assertEqual((self.note(pid, iid), everything(pid)), (phone_undo.CANT_SAID, changed))
                    if hurt == first:
                        self.assertIsNone(self.note(pid, second))
                    put(hurt, kept[hurt][1])
        self.assertEqual(everything(pid), whole)
        put(second, "enc:broken")   # (what's typed in can change one here too)
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET origin='manual' WHERE id=?", (second,))
        self.assertEqual((undone(pid, second).json()["detail"], self.note(pid, second)), (phone_undo.UNREADABLE, phone_undo.CANT_SAID))
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET origin='upload' WHERE id=?", (second,))
        put(second, kept[second][1])
        for iid in (first, second):
            self.undo(pid, iid)
        self.assertEqual([m["name"] for m in self.medications(pid)], ["Fictionamide 5 mg"])

    def test_the_heading_of_one_that_added_nothing(self):
        """An import that changed records and added none says so over what can't be undone; where it can be, they're updated."""
        pid, one = new_profile(), record(1, "Fictionamide 5 mg", k="med")
        listed_ = lambda t: an_export([{**one, "title": t}], {"1": {"type": "med", "status": "Active"}})   # noqa: E731
        self.added(pid, listed_(one["title"]))
        jid = self.reviewed(pid, listed_("Fictionamide 10 mg"))["id"]
        adding.saved(pid, jid)
        later = self.added(pid, listed_("Fictionamide 20 mg"))
        read = lambda: inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()   # noqa: E731
        got = read()
        self.assertEqual((got["state"], got["headline"]), ("saved", "Your records are updated"))
        self.assertNotEqual(got["stays"], phone_undo.CANT_SAID)
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE sync_changes SET previous='enc:broken' WHERE import_id=?", (later,))
        got = read()
        self.assertEqual((got["headline"], got["stays"]), ("This import changed your records", phone_undo.CANT_SAID))

    def test_only_the_next_import_of_a_record_is_asked(self):
        """Of three that changed one record in place, the first's undo needs what the second kept, not what the third did: with that damaged it goes on, and the
        second has what the first found. A lab report goes back row by row, through every later one: then it's refused."""
        one, titles = record(1, "Fictionamide 5 mg", k="med"), ("Fictionamide 10 mg", "Fictionamide 20 mg", "Fictionamide 30 mg")
        for hurt, rows, refused in ((2, False, False), (1, False, True), (2, True, True)):
            with self.subTest(hurt=hurt, rows=rows):
                pid = new_profile()
                imports = [self.added(pid, an_export([{**one, "title": t}, record(2, "Mine")], {"1": {"type": "med", "status": "Active"}})) for t in (one["title"], *titles)][1:]
                kept = lambda k: records._dec(self.kept_forms(pid)[imports[k]])   # noqa: B023, E731
                found = kept(0)
                with mode.database() as db, dbm.transaction(db):
                    if rows:
                        db.execute("UPDATE sync_changes SET previous=? WHERE import_id=?", (records._enc({**found, "detail": {"type": "labs", "rows": []}}), imports[0]))
                    db.execute("UPDATE sync_changes SET previous='enc:broken' WHERE import_id=?", (imports[hurt],))
                entry = next(x for x in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"] if x["id"] == imports[0])
                self.assertEqual((entry["note"], entry["can_undo"]), (phone_undo.CANT_SAID, False) if refused else (None, True))
                if refused:
                    whole, r = everything(pid), undone(pid, imports[0])
                    self.assertEqual((r.status_code, r.json()["detail"], everything(pid)), (409, phone_undo.UNREADABLE, whole))
                else:
                    self.undo(pid, imports[0])
                    self.assertEqual(kept(1)["body"], found["body"])
                    self.assertEqual([m["name"] for m in self.medications(pid)], [titles[2]])

    @staticmethod
    def kept_forms(pid):
        """{an import: what it kept of the one record it changed in place, sealed}"""
        with mode.database() as db:
            return {r["import_id"]: r["previous"] for r in db.execute("SELECT c.import_id, c.previous FROM sync_changes c JOIN imports i ON i.id=c.import_id WHERE i.profile_id=?", (pid,))}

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


class FullPhone(Undo):
    """The database really has no more room, in the middle of a transaction: SQLite then takes all of it back by itself."""

    def setUp(self):
        super().setUp()
        self.found = []   # what SQLite said, each time

    def no_room(self, module, name, when=lambda *a: True):
        """module's function called name, with the database full from its first call on for which when is true, until it has said so."""
        real = getattr(module, name)

        def full(db, *a, **k):
            if not self.found and when(*a):
                self.assertTrue(db.in_transaction)
                most = db.execute("PRAGMA max_page_count").fetchone()[0]
                db.execute("PRAGMA max_page_count=1")   # (as many as it has)
                try:
                    db.execute("INSERT INTO meta(k, v) VALUES('fill', zeroblob(50000000))")
                except sqlite3.OperationalError as e:
                    self.found.append((e.sqlite_errorname, db.in_transaction))
                    raise
                finally:
                    db.execute(f"PRAGMA max_page_count={most}")
            return real(db, *a, **k)
        return mock.patch.object(module, name, full)   # weakened: the real one, once the database has said that it's full

    def answered(self, r, words):
        self.assertEqual(self.found, [("SQLITE_FULL", False)])
        self.assertEqual((r.status_code, r.json()), (507, {"detail": words}))

    def test_a_save(self):
        pid = new_profile()
        self.full(pid, 1)
        with mode.database() as db:
            i = next(i for m in medications.of_records(db, pid) if isinstance(i := medications._newest(m), int))
        before, body = everything(pid), {"action": "rename", "event": i, "title": "Quixotol"}
        with self.no_room(activity, "log", lambda action, *_: action == "edit"):
            r = inside("POST", f"/api/profiles/{pid}/edits", body)
        self.answered(r, phone_backup.FULL_SAID)
        self.assertEqual(everything(pid), before)
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", body).status_code, 201)

    def test_an_undo(self):
        for module, name in ((phone_undo, "take_back"), (records, "drop"), (activity, "log")):
            with self.subTest(name):
                self.found.clear()
                pid = new_profile()
                self.full(pid, 1)
                last = self.full(pid, 2, self.held(pid))
                before = everything(pid)
                with self.no_room(module, name):
                    r = undone(pid, last)
                self.answered(r, phone_backup.FULL_SAID)
                self.assertEqual(everything(pid), before)
                self.undo(pid, last)

    def test_as_a_row_is_put_back(self):
        pid = new_profile()
        self.full(pid, 1)
        before = everything(pid)
        i = next(iter(rows_of(pid, "journal")))
        with mode.database() as db, self.no_room(phone_undo, "_refs"), self.assertRaises(sqlite3.OperationalError) as e, dbm.transaction(db):
            phone_undo._put(db, pid, "journal", rows_of(pid, "journal")[i], i)
        self.assertEqual((e.exception.sqlite_errorname, self.found), ("SQLITE_FULL", [("SQLITE_FULL", False)]))
        self.assertEqual(everything(pid), before)

    def test_a_scan(self):
        pid, pages = new_profile(), os.path.join(adding.PLAIN, "scan")
        os.makedirs(pages)
        shutil.copy(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.jpg"), os.path.join(pages, "0"))
        before, body = everything(pid), {"pages": 1, "title": "A letter", "day": None}
        with self.no_room(activity, "log", lambda action, *_: action == "documents"):
            r = inside("POST", f"/api/profiles/{pid}/phone/scan", body)
        self.answered(r, phone_add.SCAN_FULL_SAID)
        self.assertEqual((everything(pid), adding.held(pid)), (before, []))
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/phone/scan", body).status_code, 201)

    def test_a_review_given_up(self):
        """Its upload is taken out with it, in a part of the transaction that can fail alone: not when all of it has gone."""
        pid = new_profile()
        j = self.reviewed(pid, {"a.csv": CSV})
        before, at = (everything(pid), adding.held(pid)), f"/api/profiles/{pid}/jobs/{j['id']}/discard"
        with self.no_room(uploads, "take_out"):
            r = inside("POST", at)
        self.answered(r, phone_backup.FULL_SAID)
        self.assertEqual((everything(pid), adding.held(pid), job(pid, j["id"])["state"]), (*before, "preview"))
        self.assertEqual(inside("POST", at).status_code, 200)
        self.assertEqual(adding.held(pid), [])

    def test_an_import(self):
        """Full as it's added: it failed, in the phone's words, and nothing of it is kept; nor when its end finds no room at first."""
        for module, name, when in ((activity, "log", lambda action, *_: action == "import"),
                                   (uploads, "take_out", lambda *_: True)):
            with self.subTest(name):
                self.found.clear()
                pid = new_profile()
                j = self.reviewed(pid, {"a.csv": CSV})
                before = everything(pid)
                fails = contextlib.nullcontext() if name == "log" else mock.patch.object(records, "store", side_effect=OSError(28, "full"))   # weakened: the import fails, and then its end does
                with fails, self.no_room(module, name, when):
                    j = adding.saved(pid, j["id"])
                self.assertEqual(self.found, [("SQLITE_FULL", False)])
                self.assertEqual((j["state"], j["message"]), ("failed", phone_add.FULL_SAID))
                after = everything(pid)
                self.assertEqual({k: v for k, v in after.items() if k != "files"}, {k: v for k, v in before.items() if k != "files"})
                self.assertEqual(inside("GET", f"/api/profiles/{pid}/imports").json()["imports"], [])


    def test_the_files_of_an_undo(self):
        """No room for the watch data left, a file: it's written once the undo is saved, which is answered as done, and the next start tidies up
        what it couldn't."""
        def health(day):
            return {"export.xml": f'<?xml version="1.0"?>\n<!DOCTYPE HealthData>\n<HealthData locale="en_US">\n <Record type="HKQuantityTypeIdentifierStepCount" unit="count" '
                                  f'value="900" sourceName="Test Phone" startDate="{day} 08:00:00 -0500" endDate="{day} 08:10:00 -0500"/>\n</HealthData>\n'.encode()}
        real, pid, writes = crypto.write_file, new_profile(), []
        self.added(pid, health("2026-05-01"))
        iid = self.added(pid, health("2026-05-02"))

        def full(path, data):
            writes.append(path)
            if len(writes) == 1:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), path)
            return real(path, data)
        with mock.patch.object(crypto, "write_file", full):   # weakened: the real one, but for one write on a full phone
            r = undone(pid, iid)
        # weakened: no file is written any more before the undo is saved, so there's no refusal for want of room to see
        self.assertEqual((len(writes), r.status_code, r.json()["state"]), (1, 200, "undone"), r.body)
        with mode.database() as db:
            days = lambda: [d for m in watch_store.load(db, pid)["metrics"] for d, _ in m["pts"]]   # noqa: E731
            aside = lambda: [n for n in os.listdir(watch_store.imports_dir(pid)) if n.startswith(watch_store.UNDOING)]   # noqa: E731
            self.assertEqual((days(), len(aside())), (["2026-05-01"], 1))
            waves = watch_store.waves_dir(pid)   # a recording only the undone import had
            os.makedirs(waves, exist_ok=True)
            with open(os.path.join(waves, "0" * 16 + ".json.gz"), "wb"):
                pass
            watch_store.migrate(db)
            self.assertEqual((days(), aside(), len(os.listdir(waves))), (["2026-05-01"], [], 0), "made again at a start")

    def test_any_other_file(self):
        """A request that ends on a file there's no room for says so; one that ends on another fault of a file is a fault still."""
        for code, status in ((errno.ENOSPC, 507), (errno.EDQUOT, 507), (errno.EACCES, 500)):
            with mock.patch.object(history, "undo", side_effect=OSError(code, os.strerror(code), "/a/path")), self.assertLogs("sanguity", logging.ERROR) if status == 507 else contextlib.nullcontext() as logged:   # weakened: only what a full phone raises
                r = undone(new_profile(), 1)
            self.assertEqual(r.status_code, status)
            if status == 507:
                self.assertEqual(r.json(), {"detail": phone_backup.FULL_SAID})
                self.assertNotIn("/a/path", "".join(logged.output))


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
        out = {x["id"]: x for x in r.json()["imports"]}
        for x in out.values():
            self.assertEqual(x["note"], " ".join(n["said"].removesuffix(".") + "." for n in x.pop("notes", [])) or None, "what's in the one is in the other")
        return out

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
            if t in ("doc_catalog", "doc_rules") and column == "body":   # (its file can have named the first one's tag)
                other["note"] = f"Something that can't be read may use part of what this import brought, and that stays: 1 document tag. {other['note']}"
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
        """Without it the medication hasn't that name, and what hangs on it goes back as ever. The first import's Undo says what it says of it undamaged."""
        self.whole()
        with mode.database() as db:
            i = next(r["id"] for r in db.execute("SELECT id, value FROM edits WHERE profile_id=? AND action='rename'", (self.pid,)).fetchall() if records._dec(r["value"])["title"] == "Otheramide 5 mg")
        self.damage("edits", i, "value")
        self.assertEqual({k: x["note"] for k, x in self.entries().items()},
                         {self.first: "“Otheramide” goes too. Its schedule and logged doses stay.",
                          self.second: "Of what this import brought or changed, 1 correction can't be read, and goes with it."})
        self.assertIsNone(self.undo(self.pid, self.second))
        self.assertEqual(everything(self.pid), self.before)
        self.again()
        self.damage("edits", i, "value")
        self.assertEqual(self.undo(self.pid, self.first), "“Otheramide” isn't among your medications any more. Its schedule and logged doses stay.")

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


class ByTheEngine(Undo):
    """Imports saved by the engine's own hand (jobs.confirm), with no review asked for: what's noted of each as it's saved, and its Undo through its address."""

    def added(self, pid, files):
        j = self.reviewed(pid, files)
        with mode.database() as db:
            self.assertTrue(jobs.confirm(db, pid, j["id"], mode.person_id()))
        j = adding.ended(pid, j["id"])
        self.assertEqual(j["state"], "done", j)
        return j["import_id"]

    def lined(self, pid, med):
        """A schedule line and a dose the person set on the medication of that key and name. -> the line's id"""
        body = {"med": medications.med_key(med), "name": med, "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC"}
        with mode.database() as db, dbm.transaction(db):
            i = db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', ?)", (pid, records._enc(body), dbm.now())).lastrowid
        self.dosed(pid, med)
        return i

    def line(self, pid, i):
        r = rows_of(pid, "med_reminders")[i]
        return json.loads(r["body"])["med"], r["paused"]

    def test_all_of_an_export_goes_and_all_else_is_as_it_was(self):
        for first_goes_last in (True, False):
            with self.subTest(first_goes_last=first_goes_last):
                pid = new_profile()
                empty = everything(pid)
                first = self.full(pid, 1)
                before, held = everything(pid), self.held(pid)
                second = self.full(pid, 2, held)
                now = everything(pid)
                self.assertGreater(sum(now[t] != before[t] for t in before if t not in ("served", "files")), 20, "tables it wrote in")
                if first_goes_last:
                    self.assertIsNone(self.undo(pid, second))
                    self.assertEqual({k: v for k, v in everything(pid).items() if v != before[k]}, {})
                    self.assertIsNone(self.undo(pid, first))
                else:
                    self.undo(pid, first)
                    self.undo(pid, second)
                self.assertEqual({k: v for k, v in everything(pid).items() if v != empty[k]}, {})
                self.assertEqual(undone(pid, second).status_code, 404, "undone once")

    def test_what_the_person_changed_since_stays_and_is_said(self):
        pid = new_profile()
        iid = self.full(pid, 1)
        with mode.database() as db, dbm.transaction(db):
            i, r = next(iter(rows_of(pid, "followups").items()))
            db.execute("UPDATE followups SET body=?, changed=? WHERE id=?", (crypto.enc(json.dumps({**json.loads(r["body"]), "note": "In my own words"})), dbm.now(), i))
        said = "You changed or used part of what this import brought, and that stays: 1 follow-up."
        self.assertEqual((self.note(pid, iid), self.undo(pid, iid), self.note(pid, iid)), (said,) * 3)
        self.assertEqual((list(rows_of(pid, "followups")), rows_of(pid, "journal"), rows_of(pid, "med_doses")), ([i], {}, {}))

    def test_what_hangs_on_a_medication_goes_with_it_and_comes_back(self):
        pid = new_profile()
        was, new = record(1, "Fictionamide 5 mg", OLD, "med"), record(2, "Fictionamide 5 mg", NEW, "med")
        self.added(pid, an_export([was]))
        i = self.lined(pid, "Fictionamide 5 mg")
        n = self.reminders(pid)
        self.assertGreater(n, 0)
        iid = self.added(pid, an_export([new], corrections={"edits": [edit("rename", x["id"], x, title="Otheramide 5 mg") for x in (was, new)]}))
        self.assertEqual((self.line(pid, i), self.hangs(pid), self.reminders(pid)), (("otheramide", 0), {"med_reminders": ["otheramide"], "med_doses": ["otheramide"]}, n))
        self.undo(pid, iid)
        self.assertEqual((self.line(pid, i), self.hangs(pid), self.reminders(pid)), (("fictionamide", 0), {"med_reminders": ["fictionamide"], "med_doses": ["fictionamide"]}, n))

    def test_a_line_of_a_medication_that_goes_is_paused_and_thats_said(self):
        """Never one that reminds for something that isn't there."""
        pid = new_profile()
        self.added(pid, an_export([record(1, "Fictinol 5 mg", OLD, "med")]))
        iid = self.added(pid, an_export([record(2, "Quixotamide 5 mg", OLD, "med")]))
        i = self.lined(pid, "Quixotamide 5 mg")
        self.assertGreater(self.reminders(pid), 0)
        then = self.note(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual(done(then), said)
        self.assertIn("“Quixotamide 5 mg”", said)
        self.assertEqual(self.reminders(pid), 0)
        self.assertIn(i, rows_of(pid, "med_reminders"), "the person's own: it stays")

    def test_a_rename_of_the_persons_and_its_taking_back(self):
        """The answer has what's said of it, and the records' new mark, but not the records."""
        pid = new_profile()
        self.added(pid, an_export([record(1, "Fictionamide 5 mg", OLD, "med")]))
        i = self.lined(pid, "Fictionamide 5 mg")
        before = self.hangs(pid)
        eid = self.rename(pid, "Fictionamide 5 mg", "Otheramide 5 mg")
        self.assertEqual((self.line(pid, i), self.hangs(pid)), (("otheramide", 0), {"med_reminders": ["otheramide"], "med_doses": ["otheramide"]}))
        r = inside("DELETE", f"/api/profiles/{pid}/edits/{eid}")
        self.assertEqual((r.status_code, set(r.json()) - {"notes"}), (200, {"ok", "n"}))
        self.assertTrue(r.headers["x-records-rev"])
        self.assertEqual((self.line(pid, i), self.hangs(pid)), (("fictionamide", 0), before))

    def test_a_note_that_cant_be_read_changes_nothing(self):
        pid = new_profile()
        iid = self.full(pid, 1)
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE imports SET note=? WHERE id=?", (SCRAP, iid))
        before = everything(pid)
        entry, = inside("GET", f"/api/profiles/{pid}/imports").json()["imports"]
        self.assertEqual((entry["state"], entry["note"]), ("active", None), "it closes no list")
        r = undone(pid, iid)
        self.assertEqual((r.status_code, r.json()["detail"], everything(pid)), (409, phone_undo.UNREADABLE, before))

    def harm(self, pid, t, i, column, value=SCRAP):
        with mode.database() as db, dbm.transaction(db):
            db.execute(f"UPDATE {t} SET {column}=? WHERE id=?", (value, i))
            records._bump(db, pid)

    def ids(self, pid, t):
        with mode.database() as db:
            return {i for (i,) in db.execute(f"SELECT id FROM {t} WHERE profile_id=?", (pid,))}

    LETTER = ([record(20, "A letter", "2026-03-02", "letter")], {"20": {"type": "file", "url": "documents/a.pdf", "ext": "pdf"}}, None, {"documents/a.pdf": PDF})

    def naming(self, pid, what, detail):
        """Something of the person's, or that came another way, that names the letter (its details as kept: detail). -> (its table, id, column)"""
        with mode.database() as db, dbm.transaction(db):
            if what == "bill":
                me = db.execute("SELECT * FROM users").fetchone()
                return "cost_bills", costplan.save_bill(db, pid, me, {"service": "2026-03-01", "provider": "Fict Clinic", "amount": 20, "file": "f:20"}), "body"
            if what == "merge":   # (as another import's correction has it: the phone's pages offer none)
                target = edits.event_key(db, pid, min(self.ids(pid, "events")))
                i = db.execute("INSERT INTO edits(profile_id, target, target_key, action, value, other, other_key, at) VALUES(?, ?, ?, 'merge', ?, ?, ?, 1)",
                               (pid, edits.target_hash(target), crypto.enc(target), records._enc({}), edits.target_hash("f:20"), crypto.enc("f:20"))).lastrowid
                records._bump(db, pid)
                return "edits", i, "other_key"
            more = {"outOfPocket": {"payments": [{"d": "2026-03-01", "payee": "Fict Clinic", "amount": 20, "key": "csv:1", "receipt": "f:20"}]}} if what == "receipt" else {}
            iid = records.store(db, pid, {"events": [record(30, "Another letter", "2026-03-03", "letter")], "details": {"30": detail} if what == "record" else {}, "labs": [], "costs": [], **more},
                                "upload", fmt="csv")
            return ("imports", iid, "meta") if what == "receipt" else ("events", db.execute("SELECT id FROM events WHERE import_id=?", (iid,)).fetchone()[0], "detail")

    def test_a_document_that_something_else_names(self):
        """It holds the undo as ever, whatever of another import can't be read; what can't be read itself, and might name it, doesn't."""
        words = {"bill": history.UNDO_BILL, "receipt": history.UNDO_RECEIPT, "record": history.UNDO_LINKED, "merge": history.UNDO_MERGED}
        for what in (*words, None):
            for damage in ("none", "a record", "its own record", "a payment's import", "itself"):
                if damage == "itself" and what in (None, "merge"):
                    continue
                with self.subTest(what=what, damage=damage):
                    pid = new_profile()
                    self.added(pid, an_export([record(1, "Mine", k="letter")]))
                    other = self.added(pid, an_export([record(2, "Another", "2026-04-01")]))
                    iid = self.added(pid, an_export(*self.LETTER))
                    with mode.database() as db:
                        own, detail = db.execute("SELECT id, detail FROM events WHERE import_id=?", (iid,)).fetchone()
                        there = db.execute("SELECT id FROM events WHERE import_id=?", (other,)).fetchone()[0]
                        detail = records._dec(detail)
                    it = self.naming(pid, what, detail) if what else None
                    if damage == "a record":
                        self.harm(pid, "events", there, "body")
                    elif damage == "its own record":
                        self.harm(pid, "events", own, "body", crypto.enc("[1"))
                    elif damage == "a payment's import":
                        self.harm(pid, "imports", other, "meta")
                    elif damage == "itself":
                        self.harm(pid, *it)
                    whole = dump()
                    r = undone(pid, iid)
                    if what is None or damage == "itself":
                        self.assertEqual(r.status_code, 200, r.body)
                        self.assertNotIn(own, self.ids(pid, "events"))
                        continue
                    self.assertEqual(r.status_code, 409, r.body)
                    said = words[what].split("{}")[1]
                    self.assertTrue(r.json()["detail"].endswith(said), r.json())
                    self.assertEqual(dump(), whole)

    AGAIN = ("same_results", "cost_marks", "look_marks", "labmaps", "csv_maps", "unit_choices")

    def test_what_a_later_import_brought_again(self):
        """Rows the person removed and a later import brought again are that one's: also where its note can't be read, and then it's said."""
        for damaged in (False, True):
            with self.subTest(damaged=damaged):
                pid = new_profile()
                self.full(pid, 1)
                held = self.held(pid)
                fix = json.loads(unzipped(full(2, held)[0])["data.json"])["corrections"]
                fix = {k: x for k, x in fix.items() if k not in ("edits", "refiled")}
                before = {t: set(rows_of(pid, t)) for t in self.AGAIN}
                at = dbm.now()
                once = mock.patch.object(dbm, "now", lambda at=at: at)   # weakened: both within one second, as a lab name match keeps when it was checked
                with once:
                    iid = self.added(pid, an_export([record(50, "One", "2026-03-20")], corrections=fix))
                with mode.database() as db, dbm.transaction(db):
                    for t in self.AGAIN:
                        self.assertTrue(set(rows_of(pid, t)) - before[t], t)
                        db.execute(f"DELETE FROM {t} WHERE profile_id=?", (pid,))
                with once:
                    later = self.added(pid, an_export([record(51, "Two", "2026-03-21")], corrections=fix))
                there = {t: rows_of(pid, t) for t in self.AGAIN}
                self.assertTrue(all(there.values()), there)
                if damaged:
                    self.harm(pid, "imports", later, "note")
                then, said = self.note(pid, iid), self.undo(pid, iid)
                self.assertEqual((then, {t: rows_of(pid, t) for t in self.AGAIN}), (said, there))
                if damaged:
                    self.assertTrue(said.startswith("You changed or used part of what this import brought, and that stays: "), said)
                    for t in self.AGAIN:
                        self.assertIn(f"1 {phone_undo.WORDS[t][0]}", said)
                else:
                    self.assertIsNone(said)

    def test_a_choice_a_later_import_was_read_with(self):
        """A review's choice stays while an import that used it does: also where that one's note can't be read. One that none used goes."""
        for used, damaged in ((True, False), (True, True), (False, False), (False, True)):
            with self.subTest(used=used, damaged=damaged):
                pid = new_profile()
                iid, later = (self.added(pid, an_export([record(i, "Visit", f"2026-03-0{i}")])) for i in (1, 2))
                with mode.database() as db, dbm.transaction(db):   # (as a review of a spreadsheet leaves them)
                    i = db.execute("INSERT INTO csv_maps(profile_id, lookup, mapping, import_id, used, created) VALUES(?, 'made up', ?, ?, ?, 1)",
                                   (pid, crypto.enc('{"headers": ["When"], "columns": {"0": "date"}}'), iid, int(used))).lastrowid
                    left = phone_undo._of("csv_maps", db.execute("SELECT * FROM csv_maps WHERE id=?", (i,)).fetchone())
                    phone_undo._note(db, iid, {**phone_undo.noted(db, iid), "made": {"csv_maps": {i: left}}})
                    if used:
                        phone_undo._note(db, later, {**phone_undo.noted(db, later), "used": {"csv_maps": {i: left}}})
                if damaged:
                    self.harm(pid, "imports", later, "note")
                said = self.undo(pid, iid)
                self.assertEqual(set(rows_of(pid, "csv_maps")), {i} if used else set())
                self.assertEqual(said, "You changed or used part of what this import brought, and that stays: 1 spreadsheet's columns." if used and damaged else None)

    def test_only_what_a_later_import_may_have_brought_stays(self):
        """Beside a later one whose note can't be read: a row under the number it had can't be that one's, where no number is given twice."""
        pid = new_profile()
        self.full(pid, 1)
        held, before = self.held(pid), everything(pid)
        iid = self.full(pid, 2, held)
        later = self.added(pid, an_export([record(51, "Two", "2026-05-21")]))
        self.harm(pid, "imports", later, "note")
        self.assertEqual(self.undo(pid, iid), "You changed or used part of what this import brought, and that stays: 1 mark on a payment.")
        after = everything(pid)
        self.assertEqual({t for t in self.AGAIN + ("edits", "doc_catalog", "doc_tags", "doc_links", "journal", "followups") if after[t] != before[t]}, {"cost_marks"})

    def test_a_tag_that_what_cant_be_read_may_hold(self):
        """It stays, and is said; not one that only an earlier import's own document could hold, unwritten since, nor its own damaged one."""
        for t in ("doc_catalog", "doc_rules"):
            for case in ("held", "damaged", "wrong", "older", "own"):
                with self.subTest(t, case=case):
                    pid = new_profile()
                    self.full(pid, 1)
                    before = {x: set(rows_of(pid, x)) for x in ("doc_tags", t)}
                    iid = self.full(pid, 2, self.held(pid))
                    (tag,), (own,) = (set(rows_of(pid, x)) - before[x] for x in ("doc_tags", t))
                    (i, r), = ((i, r) for i, r in rows_of(pid, t).items() if i in before[t])
                    if case in ("held", "damaged", "wrong"):   # the person's change
                        body = records._enc({**json.loads(r["body"]), "tags": [tag]}) if case == "held" else SCRAP if case == "damaged" else crypto.enc("[1]")
                        with mode.database() as db, dbm.transaction(db):
                            db.execute(f"UPDATE {t} SET body=?, changed_by=?, changed=? WHERE id=?", (body, mode.person_id(), dbm.now(), i))
                            records._bump(db, pid)
                    else:
                        self.harm(pid, t, i if case == "older" else own, "body")
                    stays = case not in ("older", "own")
                    then, said = self.note(pid, iid), self.undo(pid, iid)
                    self.assertEqual(done(then), said)
                    self.assertEqual((tag in self.ids(pid, "doc_tags"), own in self.ids(pid, t)), (stays, False))
                    self.assertEqual(said, {"held": "You changed or used part of what this import brought, and that stays: 1 document tag."}.get(
                        case, "Something that can't be read may use part of what this import brought, and that stays: 1 document tag." if stays else None))

    def test_a_tag_that_a_later_imports_damaged_row_may_hold(self):
        """That one's file can have named it: undoing the earlier import leaves it, and says so beforehand too. Where the row can be read, and doesn't hold it, it goes."""
        for t in ("doc_catalog", "doc_rules"):
            for damaged in (False, True):
                with self.subTest(t, damaged=damaged):
                    pid = new_profile()
                    iid = self.full(pid, 1)
                    (tag,), before = self.ids(pid, "doc_tags"), self.ids(pid, t)
                    self.full(pid, 2, self.held(pid))
                    (theirs,) = self.ids(pid, t) - before
                    if damaged:
                        self.harm(pid, t, theirs, "body")
                    said = "Something that can't be read may use part of what this import brought, and that stays: 1 document tag."
                    then, now = self.note(pid, iid) or "", self.undo(pid, iid) or ""
                    self.assertEqual((said in then, said in now, tag in self.ids(pid, "doc_tags"), theirs in self.ids(pid, t)), (damaged, damaged, damaged, True))

    def test_no_undo_on_a_damaged_database(self):
        pid = new_profile()
        iid = self.full(pid, 1)
        before = everything(pid)
        with mock.patch.object(history.phone, "faulty", lambda: True):   # weakened: a fault found in the database, which none here has
            r = undone(pid, iid)
        self.assertEqual((r.status_code, r.json()["detail"], everything(pid)), (409, history.UNSURE, before))

    def test_only_an_import_of_the_profile(self):
        pid, other = new_profile(), new_profile()
        iid = self.full(pid, 1)
        before = everything(pid)
        for path in (f"{other}/imports/{iid}", f"{pid}/imports/{iid + 1000}", f"{pid}/imports/-1", f"{pid}/imports/{'9' * 30}", f"999999/imports/{iid}"):
            self.assertEqual(inside("POST", f"/api/profiles/{path}/undo").status_code, 404, path)
        self.assertEqual(everything(pid), before)


if __name__ == "__main__":
    unittest.main()
