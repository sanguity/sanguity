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

The corrections and choices of several imports undone in any order are tests/test_phone_add.py's.

Fictional data only.

  python3 tests/test_phone_undo.py
"""
import atexit, contextlib, errno, hashlib, json, logging, os, random, re, shutil, sqlite3, struct, sys, unittest, zlib
from datetime import date, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

import test_phone_add as adding   # noqa: E402  (first: it points the app at a data folder of its own, in phone mode)
from test_phone_add import CSV, PDF, TMP, inside, job, mode, new_profile, sealed_files, undone, zipped   # noqa: E402,F401

from server import activity, atrest, crossmatch, crypto, db as dbm, doccat, edits, export, family, history, jobs, journal_photos, med_reminders, medications   # noqa: E402
from server import med_log, phone_add, phone_backup, phone_damage, phone_lines, phone_meds, phone_undo, preview, records, sandbox, settings, uploads, visitprep, watch_store   # noqa: E402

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


TENSES = {"will then be": "is now", "will be paused": "is paused", "Check then that": "Check that", "you already have:": "you already had:", "you already have.": "you already had.", "won't start again by itself": "isn't started again by itself", "will run again": "runs again",
        "will stay paused": "stays paused", "” goes too. ": "” isn't among your medications any more. ", "and its reminders stop": "and its reminders have stopped", "” stops": "” has stopped"}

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
                self.assertEqual(self.undone_so(pid, iid), "The schedule of “Fictipril 5 mg” runs again: 1 tablet at 11:58 PM every day.")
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
                         + " ".join(f"“{name} 10 mg”'s schedule came from the file and is gone, so it no longer reminds." for name in keys.values()))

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
                said = f"“{more}” isn't among your medications any more. The schedule you made for it and its logged doses stay."
                self.assertEqual(self.told(pid, iid), (said.replace("isn't among your medications any more", "goes too"),) * 2)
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
        self.assertIn("What was set for “Fictionamide 5 mg” will then be under “Otheramide 5 mg”: 1 tablet at 11:58 PM every day; 1 logged dose; 1 medication you added or changed; "
                      "1 medication's supply settings; 1 journal entry.", [x["said"] for x in r["notes"] if x["open"]])
        self.assertEqual((everything(pid)["med_reminders"], self.hangs(pid)), (before["med_reminders"], self.THEN), "nothing yet")
        iid = adding.saved(pid, jid)["import_id"]
        self.assertEqual([m["name"] for m in self.medications(pid)], ["Otheramide 5 mg"])
        self.assertEqual((self.hangs(pid), self.reminders(pid)), (self.NOW, n))
        self.assertEqual(self.told(pid, iid), (None, None))
        self.assertIsNone(self.undo(pid, iid))
        after = everything(pid)
        self.assertEqual((after, self.reminders(pid)), (before, n))

    def test_what_an_export_keeps_by_the_new_name_is_beside_it(self):
        """The rename undone by hand takes back what was the person's, first in the log and alone in the schedule."""
        pid, by = new_profile(), {"at": 1770000000, "by": "rosalind"}
        self.added(pid, an_export([self.WAS]))
        self.scheduled(pid, self.medications(pid)[0]["key"])
        self.dosed(pid, "Fictionamide")
        self.added(pid, an_export(corrections=self.NAMED, doses=[{"med": "otheramide", "name": "Otheramide 5 mg", "t": f"{NEW}T08:00", "status": "taken", **by}]))
        self.assertEqual([m["name"] for m in self.medications(pid)], ["Otheramide 5 mg"])
        self.assertEqual((self.hangs(pid)["med_reminders"], self.hangs(pid)["med_doses"]), (["otheramide"], ["otheramide"] * 2))
        (eid,) = rows_of(pid, "edits")
        self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/edits/{eid}").status_code, 200)
        self.assertEqual(self.hangs(pid)["med_reminders"], ["fictionamide"])
        self.assertEqual([json.loads(r["body"])["med"] for _, r in sorted(rows_of(pid, "med_doses").items())][0], "fictionamide")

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
                    self.undone_so(pid, iid, *([("Mine 57", name)] if first == "import" and name != "Mine 57" else ()))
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
                self.undone_so(pid, iid, *([] if first == "own" else [("Otheramide 5 mg", "Mine 57")]))
                self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide" if first == "own" else "mine"], n))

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
        self.undone_so(pid, iid, ("Otheramide 5 mg", "Fictinol 5 mg"), ("Otheramide 5 mg", "Fictionamide 5 mg"))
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
        self.assertEqual(self.told(pid, iid), ("What was set for “Fictionamide 5 mg” will then be under it again, and no longer under “Thirdol 5 mg”: 1 tablet at 11:58 PM every day.",) * 2, "nothing set since")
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
        self.assertTrue(then.startswith("The schedule “3 tablets at 11:57 PM every day” will be paused. It was set when “Fictionamide 5 mg” and “Fictinol 5 mg” were one medication, and it will then be under “Fictinol 5 mg”. If it belongs there, open that medication and resume it. What else was set while they were one will then be under “Fictinol 5 mg”: 2 logged doses. Check then that it belongs there."), then)
        self.assertTrue(said.startswith("The schedule “3 tablets at 11:57 PM every day” is paused. It was set when “Fictionamide 5 mg” and “Fictinol 5 mg” were one medication, and it's under “Fictinol 5 mg” now. If it belongs there, open that medication and resume it. What else was set while they were one is now under “Fictinol 5 mg”: 2 logged doses. Check that it belongs there."), said)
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
                    names = ("Fictinol 5 mg", "Fictionamide 5 mg")
                    for iid, moves in zip(iids if older_first else reversed(iids), ((names,), (names[::-1],)) if older_first else ((names[::-1],), (names,))):   # (the first makes them one, the other parts them)
                        self.undone_so(pid, iid, *moves)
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
                    self.assertEqual((then, done(then)), (note, said[-1]))
                self.assertIn("What else was set while they were one is now under “Thirdol 5 mg”: ", said[0], "set on both: the name is still there, and it's paused")
                for x in ("“Thirdol 5 mg”", "“Fictionamide 5 mg”" if older_first else "“Fictinol 5 mg”", "1 logged dose", "is paused. It was set when “"):
                    self.assertIn(x, " ".join(filter(None, said)))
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
                    went = {first: [("Fictinol 5 mg", "Fictionamide 5 mg")], last: [("Thirdol 5 mg", "Fictinol 5 mg")] if then and not older_first else []}
                    if then and older_first:   # (it alone goes back, as a whole)
                        went[first] = []
                    for iid in (first, last) if older_first else (last, first):
                        self.undone_so(pid, iid, *went[iid])
                        if iid == first:
                            self.assertEqual([m for m, _ in self.lines(pid).values()], ["fictionamide", "thirdol" if then and older_first else "fictinol"])
                    self.assertEqual((self.lines(pid), self.hangs(pid)["med_doses"]), (want, ["fictionamide"]))

    def reviewed_notes(self, pid, files):
        """(what the review of the files says of medications, the import once it's added). What becomes of a schedule is open, and no loss of the file's."""
        jid = self.reviewed(pid, files)["id"]
        r = inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()
        self.assertEqual((r["left"], [x for x in r["notes"] if not x["open"] and ("chedule" in x["said"] or "was set" in x["said"])]), (None, []))
        return [x["said"] for x in r["notes"]], adding.saved(pid, jid)["import_id"]

    def test_an_end_in_the_year_1_stops_nothing(self):
        """A newer listing that's Active and has a day of the year 1 as its end, or its start too: the schedule goes on, and nothing is said of an end."""
        for again in (NEW, "0001-01-01"):
            pid = new_profile()
            self.added(pid, an_export([self.ONE]))
            self.line(pid, "Fictionamide 5 mg")
            n, it = self.reminders(pid), record(7, "Fictionamide 5 mg", again, "med")
            notes, _ = self.reviewed_notes(pid, an_export([it], {"7": {"status": "Active", "end": "0001-01-01"}}))
            self.assertEqual([x for x in notes if re.search("chedule|stop|end", x)], [], again)
            self.assertEqual((n > 0, self.reminders(pid)), (True, n))

    def test_a_hidden_one_gets_the_name_of_one_thats_shown(self):
        """Its schedule doesn't go along till the record is shown again: then it's said, and paused, as it reminded nobody; and it comes back at Undo, still paused."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE, self.TWO]))
        self.line(pid, "Fictionamide 5 mg")
        n, (hidden,) = self.reminders(pid), self.hide(pid, "Fictionamide 5 mg")
        notes, iid = self.reviewed_notes(pid, self.named((self.ONE, "Fictinol 5 mg")))
        self.assertFalse([x for x in notes if "What was set" in x or "schedule" in x], notes)   # weakened: nothing changes for it, so nothing is said till then
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide"], 0))
        self.assertEqual(self.back(pid, hidden), "The schedule “1 tablet at 11:58 PM every day” is paused until you resume it. What was set for “Fictionamide 5 mg” is now under “Fictinol 5 mg”, which you already had.")
        self.assertGreater(n, 0)
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictinol"], 0))
        self.undone_so(pid, iid, ("Fictinol 5 mg", "Fictionamide 5 mg"))
        self.assertEqual((self.hangs(pid)["med_reminders"], self.reminders(pid)), (["fictionamide"], 0))

    def test_a_hidden_name_thats_shown_again(self):
        """By a new record of that name, in any file, or by another one renamed to it: a schedule that would remind again is paused, and the review says so."""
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
                    said = [x for x in notes if "will be paused until you resume it" in x]
                    self.assertEqual((len(said), self.reminders(pid)), (int(what != "neither" and state == "on" or what == "a rename" and state == "paused"), before if state == "shown" else 0))
                    if said:
                        self.assertTrue(said[0].startswith("The schedule “1 tablet"), said)
                        self.assertIn("What was set for “Fictionamide 5 mg” will then be under another medication of that name." if what == "a rename" else
                                      "The schedule of “Fictionamide 5 mg” had stopped, and won't start again by itself.", said[0])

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
                self.assertTrue([x for x in notes if x.startswith("What was set for “Fictinol 5 mg” will then be under “Thirdol 5 mg”: 1 tablet")], notes)
                self.assertTrue([x for x in notes if re.fullmatch("The schedule “1 tablet [^”]*” will be paused. It was set when “[^”]*” and “[^”]*” were one medication, and it will then be under “Fictinol 5 mg”. If it belongs there, open that medication and resume it.", x)], notes)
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
                        self.assertIn("What else was set while they were one is now under “Fictinol 5 mg”: ", note)
                        self.assertIn(f"What was set for “{(one if first else two)['title']}” is now under “Mine 7 mg”: ", note)
                        self.assertRegex(note, "is paused. It was set when “[^”]*” and “[^”]*” were one medication, and it's under “Fictinol 5 mg” now. If it belongs there, open that medication and resume it. What else was set while they were one is now under “Fictinol 5 mg”: ")
                        self.assertEqual(note.count("1 logged dose; 1 journal entry. Check that it belongs there."), 1, note)
                        if order == "import":
                            self.undo(pid, iid)
                            self.assertEqual((self.under(pid, a), self.under(pid, b)), (mine if first else (["fictionamide"], 0), stays if first else mine))
                            self.back(pid, eid)
                        else:
                            since = self.hung(pid, "Mine 7 mg") if "since" in order else None
                            said = self.back(pid, eid)   # (the record that the import had renamed is by itself then: what was set on both is paused as it was)
                            self.assertEqual((" were one medication, and it's under “Fictinol 5 mg” now. If it belongs there, " in said, "The schedule of “Fictinol 5 mg” runs again: " in said), (first, not first), said)
                            alone = (["fictionamide"], 0)
                            self.assertEqual([self.under(pid, x) for x in (a, b, both)], [alone, stays, (["fictinol"], 1)] if first else [stays] * 3)
                            if since:
                                self.assertEqual(self.under(pid, since), alone if first else stays)
                            self.undo(pid, iid)
                            if since:
                                self.assertEqual(self.under(pid, since), (["fictionamide" if first else "fictinol"], 0))
                        self.assertEqual((self.under(pid, a), self.under(pid, b)), ((["fictionamide"], 0), (["fictinol"], 0)))
                        self.assertEqual(self.under(pid, both)[1], 1, "of the two that it was set on")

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
                    self.assertEqual(moved(self.back(pid, eid)), [("Mine 7 mg", "Fictinol 5 mg")] if first else [])
                    self.assertEqual((self.under(pid, a), self.under(pid, b)), before if first else ((["fictionamide"], 0), before[1]))
                    said = self.back(pid, hidden) or ""   # (hidden before it was of the other's name, it reminded nobody of that one)
                    self.assertEqual(("runs again" in said, "paused until you resume it" in said), {(True, True): (True, False), (False, False): (False, False)}.get((first, since), (False, True)))
                    self.undo(pid, iid)
                    self.assertEqual((self.under(pid, a), self.under(pid, b)), ((["fictionamide"], int(first and not since)), (["fictinol"], int(since and not first))))

    def test_the_persons_own_rename_made_two_one(self):
        """Undone, it parts them as an import's undo does; a line resumed since stays as the person left it, and one medication renamed says nothing."""
        pid = new_profile()
        self.added(pid, an_export([self.ONE, self.TWO]))
        a, b = self.hung(pid, "Fictionamide 5 mg"), self.hung(pid, "Fictinol 5 mg")
        eid, note = self.called(pid, self.ONE, "Fictinol 5 mg")
        self.assertEqual(note, "What was set for “Fictionamide 5 mg” is now under “Fictinol 5 mg”, which you already had: 1 tablet at 11:58 PM every day; 1 logged dose; 1 journal entry.")
        both = self.hung(pid, "Fictinol 5 mg")
        self.assertIn("What else was set while they were one is now under “Fictinol 5 mg”: ", self.back(pid, eid))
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
                    self.assertIn(" were one medication, and it will then be under “Fictionamide 5 mg”.", then[0])
                    self.assertIn(" were one medication, and it's under “Fictionamide 5 mg” now.", said)
                    self.assertEqual(self.reminders(pid), 0)
                else:
                    self.assertEqual((then[0], done(then[0]), moved(said), self.reminders(pid)), (then[1], said, [("Otheramide 5 mg", "Fictionamide 5 mg")], n))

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
                self.undone_so(pid, iid)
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
            self.assertEqual(("is paused. It was set when “" in str(sound["said"]), sound["said"] is None), (case == "after", case == "renamed"))
            self.assertEqual(sound["reminds"], case == "named")
            for t in self.HOLDS:
                with self.subTest(case, damaged=t):
                    got = self.beside(case, t)
                    if t == "edits":   # (its own row, of the third import)
                        self.assertIn("1 correction can't be read, and goes with it", got["listed"].pop(0))
                        got["listed"][0] = None
                    if t == "events" and case == "named":   # (nothing tells that the record was no medication: what was set since goes on, said)
                        self.assertRegex(got["said"], "^The schedule “[^”]*” is paused until you resume it. " + DOUBT.format("Otheramide 5 mg", "Fictionamide 5 mg"))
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
                            self.assertIn("“Thirdol 5 mg” isn't among your medications any more. The schedule you made for it and its logged doses stay.", said)
                            continue
                        (key,) = at
                        name = next(x["title"] for x in (self.ONE, self.TWO) if medications.med_key(x["title"]) == key)
                        for words in (then, said):
                            self.assertIn(DOUBT.format("Thirdol 5 mg", name) + ": 1 logged dose; 1 journal entry.", words)
                            self.assertTrue(words.startswith("The schedule “1 tablet"), words)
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
        self.assertIn("What was set for “Newinol 5 mg” is now under another medication of that name: 1 logged dose; 1 journal entry. Check that it belongs there.", said)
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
        self.undone_so(pid, iid, ("Otheramide 5 mg", "Fictionamide 5 mg"))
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
        said = "“Otheramide 5 mg” isn't among your medications any more. The schedule you made for it and its logged doses stay."
        self.assertEqual(self.told(pid, iid), (said.replace("isn't among your medications any more", "goes too"),) * 2)
        self.assertEqual(self.undo(pid, iid), said)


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
        self.assertEqual(self.undo(pid, iid), "“Fictionamide 5 mg” isn't among your medications any more. The schedule you made for it stays.")
        self.assertEqual((self.reminders(pid), self.lines(pid)[i]), (0, ("fictionamide", 0)))
        return pid, i

    def test_another_gets_the_name_of_one_thats_gone(self):
        """By the person's own rename, and that taken back; by a hidden record shown again; by a file."""
        pid, i = self.left_behind()
        eid, said = self.called(pid, self.O, "Fictionamide 5 mg")
        self.assertIn("The schedule “1 tablet at 11:58 PM every day” is paused until you resume it. What was set for “Fictionamide 5 mg” is now under another medication of that name. Check that it belongs there.", said)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid), said.count(self.ONCE)), (("fictionamide", 1), 0, 1))
        self.back(pid, eid)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 1), 0), "it stays by its name, and paused")

        pid = new_profile()
        self.added(pid, an_export([self.O]))
        self.called(pid, self.O, "Fictionamide 5 mg")
        (hidden,) = self.hide(pid, "Fictionamide 5 mg")
        iid = self.added(pid, an_export([self.NEWER]))
        i = self.line(pid, "Fictionamide 5 mg")
        self.assertIn("Its schedule and its reminders", self.undo(pid, iid).replace("The schedule of “Fictionamide 5 mg” and its reminders have stopped", "Its schedule and its reminders"))
        self.assertEqual(self.reminders(pid), 0)
        self.assertIn(self.ONCE, self.back(pid, hidden))
        self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (1, 0))

        pid, i = self.left_behind()
        notes, _ = self.reviewed_notes(pid, self.named((self.O, "Fictionamide 5 mg")))
        self.assertEqual(len([x for x in notes if "will be paused until you resume it" in x]), 1, notes)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 1), 0))

    def test_when_it_was_paused(self):
        """A line paused under its own medication was paused then, as by the person's hand, which says what a dose logged in another time zone stood on. One that another
        medication comes to was none of that one's before: nothing says it was."""
        when = lambda pid, i: rows_of(pid, "med_reminders")[i]["changed"]   # noqa: E731
        pid, i = self.left_behind()
        self.called(pid, self.O, "Fictionamide 5 mg")
        self.assertEqual((self.lines(pid)[i][1], when(pid, i)), (1, None))
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G]))
        self.called(pid, self.G, "Fictionamide 5 mg")
        i = self.line(pid, "Fictionamide 5 mg")
        self.assertIsNone(when(pid, i))
        self.called(pid, self.F, "Otheramide 5 mg")
        self.assertEqual((self.lines(pid)[i][1], when(pid, i) is None), (1, False))

    def test_a_listing_that_ends_it_is_hidden(self):
        """A schedule has ended where the records shown say so, whatever a hidden one says: the listing that stops the medication is hidden, and it's
        paused; or the one that has it taken still is, and it stops, till that's shown again."""
        for ended, day in ((self.NEWER, NEW), (self.F, OLD)):
            with self.subTest(ended["id"]):
                pid, detail = new_profile(), {str(ended["id"]): {"type": "med", "end": day}}
                if ended is self.F:
                    self.added(pid, an_export([self.F, self.NEWER], detail))
                    i = self.line(pid, "Fictionamide 5 mg")
                else:
                    self.added(pid, an_export([self.F]))
                    i = self.line(pid, "Fictionamide 5 mg")
                    self.added(pid, an_export([self.NEWER], detail))
                self.assertEqual((self.lines(pid)[i][1], bool(self.reminders(pid))), (0, ended is self.F))
                with mode.database() as db:
                    event = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == self.NEWER["key"])
                r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": event}).json()
                said = " ".join(x["said"] for x in r.get("notes", ()))
                self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (int(ended is self.NEWER), 0), said)
                self.assertIn(self.ONCE if ended is self.NEWER else "The schedule of “Fictionamide 5 mg” and its reminders have stopped.", said)
                said = self.back(pid, r["id"])
                self.assertEqual(bool(self.reminders(pid)), ended is self.F, said)
                self.assertEqual("runs again" in (said or ""), ended is self.F)

    def test_the_same_file_again(self):
        """What was left behind is on the very same medication again: paused, and said, as it gave no reminders before the file."""
        pid, i = self.left_behind()
        notes, _ = self.reviewed_notes(pid, an_export([self.F]))
        self.assertIn("The schedule “1 tablet at 11:58 PM every day” will be paused until you resume it. The schedule of “Fictionamide 5 mg” had stopped, and won't start again by itself.", notes)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 1), 0))

    def test_paused_until_resumed_holds_at_an_undo(self):
        """A second import parts two and pauses what was set on both. Undone, it runs again where they're one again, and never where the person
        has named one of them since."""
        for who in (None, self.F, self.G):
            with self.subTest(who and who["title"]):
                pid = new_profile()
                self.added(pid, an_export([self.F, self.G]))
                self.added(pid, self.named((self.G, "Fictionamide 5 mg")))
                i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
                iid = self.added(pid, self.named((self.F, "Otheramide 5 mg")))
                self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (1, 0))
                if who:
                    self.called(pid, who, "Newinol 5 mg")
                then, _ = self.told(pid, iid)
                said = self.undo(pid, iid)
                if who:
                    self.assertEqual((self.lines(pid)[i][1], self.reminders(pid), then.count("will be paused. It was set when “"), said.count("is paused. It was set when “")), (1, 0, 1, 1))
                else:
                    self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))
                    self.assertIn("The schedule of “Fictionamide 5 mg” will run again: 1 tablet", then)
                    self.assertIn("The schedule of “Fictionamide 5 mg” runs again: 1 tablet", said)

    def test_its_only_record_goes_and_it_moves(self):
        """To what the person had renamed from that name: said before and after, and paused."""
        pid = new_profile()
        self.added(pid, an_export([self.F]))
        self.called(pid, self.F, "Fictinol 5 mg")
        iid = self.added(pid, an_export([self.NEWER]))
        i = self.line(pid, "Fictionamide 5 mg")
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual(then, note)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictinol", 1), 0))
        self.assertIn("What was set for “Fictionamide 5 mg” will then be under “Fictinol 5 mg”, which you already have. Check that it belongs there.", then)
        self.assertIn("What was set for “Fictionamide 5 mg” is now under “Fictinol 5 mg”, which you already had. Check that it belongs there.", said)
        self.assertEqual([x.count("paused until") for x in (then, said)], [1, 1])

    def test_its_only_record_had_another_name(self):
        """A later import gave the record its name: it never goes to one by that name alone, where its own is there."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.O]))
        iid = self.added(pid, an_export([record(7, "Otheramide 5 mg", NEW, "med")]))
        self.added(pid, self.named((record(7, "Otheramide 5 mg", NEW, "med"), "Fictionamide 5 mg"), (self.F, "Newinol 5 mg")))
        i = self.line(pid, "Fictionamide 5 mg")
        then, _ = self.told(pid, iid)
        said = self.undo(pid, iid)
        at, paused = self.lines(pid)[i]
        self.assertNotEqual(at, "newinol")
        self.assertEqual((paused, self.reminders(pid)), (1, 0))
        self.assertEqual([x.count("paused until") for x in (then, said)], [1, 1])

    def test_the_record_that_goes_was_made_one_with_another(self):
        """By the person, not by a file: what was set on it stays with that one, runs on, and that's said."""
        for before in (True, False):
            with self.subTest(before=before):
                pid = new_profile()
                self.added(pid, an_export([self.G]))
                iid = self.added(pid, an_export([self.F]))
                i = self.line(pid, "Fictionamide 5 mg") if before else None
                self.called(pid, self.F, "Fictinol 5 mg")
                i = i or self.line(pid, "Fictinol 5 mg")
                n, (then, _), said = self.reminders(pid), self.told(pid, iid), self.undo(pid, iid)
                self.assertEqual((self.lines(pid)[i], self.reminders(pid), done(then)), (("fictinol", 0), n, said))
                self.assertEqual(said, "What was set for “Fictionamide 5 mg” is now under “Fictinol 5 mg”: 1 tablet at 11:58 PM every day." if before else None)

    def test_a_rename_taken_back_moves_only_its_own(self):
        pid = new_profile()
        one, four, two, three = record(1, "Fictionamide 5 mg", OLD, "med"), record(4, "Fictionamide 5 mg", NEW, "med"), record(2, "Fictinol 5 mg", NEW, "med"), record(3, "Fictinol 5 mg", OLD, "med")
        self.added(pid, an_export([one, two, three, four]))
        i = self.line(pid, "Fictionamide 5 mg")
        first = self.added(pid, self.named((one, "Fictinol 5 mg")))
        second = self.added(pid, self.named((two, "Newinol 5 mg"), (three, "Newinol 5 mg")))
        eid, _ = self.called(pid, two, "Mine 7 mg")
        for iid in (first, second):
            self.undo(pid, iid)
        before = self.lines(pid)[i]
        self.assertEqual(before[0], "fictionamide")
        self.back(pid, eid)
        self.assertEqual(self.lines(pid)[i], before)

    def test_the_newest_listing_renamed(self):
        """One came in before the schedule was set, or since: it goes along, runs on, and that's said, with another that has the name too."""
        for since in (True, False):
            for title in ("Newinol 5 mg", "Fictinol 5 mg"):
                with self.subTest(since=since, title=title):
                    pid = new_profile()
                    self.added(pid, an_export([self.F, self.G]))
                    if not since:
                        self.added(pid, an_export([self.NEWER]))
                    i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
                    if since:
                        self.added(pid, an_export([self.NEWER]))
                    eid, said = self.called(pid, self.NEWER, title)
                    had = ", which you already had" if title == "Fictinol 5 mg" else ""
                    self.assertEqual(said, f"What was set for “Fictionamide 5 mg” is now under “{title}”{had}: 1 tablet at 11:58 PM every day.")
                    self.assertEqual((self.lines(pid)[i], self.reminders(pid)), ((medications.med_key(title), 0), n))
                    self.back(pid, eid)
                    self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))

    def test_the_listing_it_was_set_on_renamed(self):
        """It stays with a newer one of the same name, and that's said."""
        pid = new_profile()
        self.added(pid, an_export([self.F]))
        i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
        self.added(pid, an_export([self.NEWER]))
        _, said = self.called(pid, self.F, "Newinol 5 mg")
        self.assertEqual(said, "What was set for “Fictionamide 5 mg” stays under it, though the record it was set on is now called “Newinol 5 mg”: 1 tablet at 11:58 PM every day.")
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))

    def test_a_whole_medication_renamed_says_nothing(self):
        """Nor does taking that back, with whatever hangs on it, but where it's one with another by that."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G]))
        self.line(pid, "Fictionamide 5 mg")
        eid, said = self.called(pid, self.F, "Newinol 5 mg")
        self.assertEqual((said, self.back(pid, eid)), (None, None))
        _, said = self.called(pid, self.F, "Fictinol 5 mg")
        self.assertEqual(said, "What was set for “Fictionamide 5 mg” is now under “Fictinol 5 mg”, which you already had: 1 tablet at 11:58 PM every day.")

    def test_only_what_changed_place_is_named(self):
        pid, recs = new_profile(), [record(n + 1, f"{x}amide 5 mg", (date.today() - timedelta(days=40 - n)).isoformat(), "med") for n, x in enumerate(("Ab", "Bac", "Cad", "Daf", "Eg", "Fag"))]
        self.added(pid, an_export(recs))
        for x in recs:
            self.line(pid, x["title"])
        self.added(pid, self.named(*((x, recs[-1]["title"]) for x in recs[:-1])))
        _, said = self.called(pid, recs[0], "Mine 7 mg")
        self.assertEqual(said, "What was set for “Abamide 5 mg” is now under “Mine 7 mg”: 1 tablet at 11:58 PM every day.")

    def test_hidden_and_shown_again(self):
        """Its schedule stops and runs again, each said, in whatever order its records are shown; not where another has joined it by then."""
        for order in (1, -1):
            for joined in (False, True):
                with self.subTest(order=order, joined=joined):
                    pid = new_profile()
                    self.added(pid, an_export([self.F, self.NEWER, self.G]))
                    i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
                    with mode.database() as db:
                        ids = [x["id"] for x in medications.raw(db, pid)["events"] if x["key"] in ("f:1", "f:2")]
                    got = [inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": x}).json() for x in ids]
                    self.assertEqual([[x["said"] for x in r.get("notes", [])] for r in got], [[], ["The schedule of “Fictionamide 5 mg” and its reminders have stopped."]])
                    if joined:
                        self.added(pid, self.named((self.G, "Fictionamide 5 mg")))
                    self.assertEqual(self.lines(pid)[i][1], int(joined))
                    said = [self.back(pid, r["id"]) for r in got[::order]]
                    if joined:
                        self.assertEqual((self.lines(pid)[i][1], self.reminders(pid), said), (1, 0, [None, None]))
                    else:
                        self.assertEqual(said, ["The schedule of “Fictionamide 5 mg” runs again: 1 tablet at 11:58 PM every day.", None])
                        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))

    def test_a_schedule_whose_end_is_the_last_day_there_is(self):
        """An end of 9999 is none: what becomes of the schedule says no end; a real one is said."""
        for until, says in (("9999-12-31", ""), ("2999-12-31", " until Dec 31, 2999")):
            pid = new_profile()
            iid = self.added(pid, an_export([self.F]))
            i = self.line(pid, "Fictionamide 5 mg")
            with mode.database() as db, dbm.transaction(db):   # (as an export brings it)
                body = records._dec(db.execute("SELECT body FROM med_reminders WHERE id=?", (i,)).fetchone()[0])
                db.execute("UPDATE med_reminders SET body=? WHERE id=?", (records._enc({**body, "until": until}), i))
                records._bump(db, pid)
            notes, _ = self.reviewed_notes(pid, self.named((self.F, "Newinol 5 mg")))
            self.assertEqual([x for x in notes if "was set" in x], [f"What was set for “Fictionamide 5 mg” will then be under “Newinol 5 mg”: 1 tablet at 11:58 PM every day{says}."], iid)

    def test_a_stop_of_ones_own_put_right(self):
        """Named as its page names it: with the strength that was typed in."""
        pid, name = new_profile(), "Fictizole 1000 IU"
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictizole", "strength": "1000 IU", "start": OLD}).status_code, 201)
        i, n, said = self.line(pid, name), self.reminders(pid), []
        page = self.medications(pid)[0]["key"]
        for stop in ((date.today() - timedelta(days=5)).isoformat(), ""):
            own = inside("GET", f"/api/profiles/{pid}/phone/medications/{page}").json()["own"]
            r = inside("PUT", f"/api/profiles/{pid}/medications/own/{own['id']}", {**own["fields"], "stop": stop, "was": own["was"]})
            self.assertEqual(r.status_code, 200, r.body)
            said.append([x["said"] for x in r.json()["notes"]])
            self.assertEqual(self.reminders(pid), 0 if stop else n)
        self.assertEqual(said, [[f"The schedule of “{name}” and its reminders have stopped."], [f"The schedule of “{name}” runs again: 1 tablet at 11:58 PM every day."]])
        self.assertEqual(list(self.lines(pid)[i])[1], 0)

    def test_a_whole_profile_brought_over(self):
        """Beside a schedule left here of a medication that went (its settings don't come then: the profile has something): it's paused under the one of
        that name, and said once; the file's own schedule reminds. Undone, that goes, and what was here is as it was."""
        pid = new_profile()
        iid = self.added(pid, an_export([self.F]))
        i = self.line(pid, "Fictionamide 5 mg")
        self.undo(pid, iid)
        files = an_export([self.NEWER, self.O], files={"settings.json": json.dumps({"person": {"birthDate": "1986-03-14"}}).encode()},
                          reminders=[{"med": "otheramide", "name": "Otheramide 5 mg", "times": ["09:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "on": True}])
        jid = self.reviewed(pid, files)["id"]
        r = inside("GET", f"/api/profiles/{pid}/jobs/{jid}/review").json()
        said = [x["said"] for x in r["notes"] if "Fictionamide" in x["said"]]
        self.assertEqual(said, ["The schedule “1 tablet at 11:58 PM every day” will be paused until you resume it. "
                                "What was set for “Fictionamide 5 mg” will then be under another medication of that name. Check that it belongs there."])
        iid = adding.saved(pid, jid)["import_id"]
        self.assertEqual(self.lines(pid)[i], ("fictionamide", 1))
        self.assertGreater(self.reminders(pid), 0, "the file's own line")
        self.undo(pid, iid)
        self.assertEqual((self.lines(pid), self.reminders(pid)), ({i: ("fictionamide", 0)}, 0))   # (as that import had found it: of a medication that isn't there)

    def test_reminders_turned_on_set_it_anew(self):
        """As resuming it does: what's undone later goes by that."""
        pid = new_profile()
        self.added(pid, an_export([self.F]))
        i = self.line(pid, "Fictionamide 5 mg")
        iid = self.added(pid, self.named((self.F, "Fictinol 5 mg")))
        at = f"/api/profiles/{pid}/phone/medications/{next(m['key'] for m in self.medications(pid) if m['name'] == 'Fictinol 5 mg')}/schedule/{i}"
        with mode.database() as db:
            of = phone_undo.noted(db, iid)["of"]["med_reminders"]
            for on in (False, True):
                self.assertEqual(inside("PATCH", at, {"on": on}).status_code, 200)
            self.assertEqual((of[i][0], phone_undo.noted(db, iid)["of"]["med_reminders"][i][0]), ("fictionamide", "fictinol"))

    def test_a_strength_that_stopped_is_hidden(self):
        """A schedule ends with a later strength that stopped, though the earlier one goes on: a file says so, and undoing that starts it again; the
        listing that says it hidden, it's paused, as it reminded nobody, and said."""
        later, active = record(2, "Fictionamide 10 mg", NEW, "med"), {"1": {"type": "med", "status": "Active"}}
        for undone_ in (True, False):
            with self.subTest(undone=undone_):
                pid = new_profile()
                self.added(pid, an_export([self.F], active))
                i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
                notes, iid = self.reviewed_notes(pid, an_export([later], {"2": {"type": "med", "status": "Stopped", "end": NEW}}))
                self.assertEqual((self.reminders(pid), self.lines(pid)[i][1], bool(n)), (0, 0, True))
                self.assertEqual(sum("and its reminders stop" in x for x in notes), 1, notes)
                if undone_:
                    self.assertIn("runs again", self.undo(pid, iid))
                    self.assertEqual(self.reminders(pid), n)
                    continue
                (event,) = self.event(pid, later)
                r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": event})
                self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (1, 0), r.body)
                self.assertIn(self.ONCE, self.noted(r) or "")

    def test_the_same_tried_first_or_not(self):
        """What's said of the lines, and what's done with them, as a save is tried in a copy and an undo's records are put together before its write
        lock, is what it is with neither: a line that stops and runs again, and one that's paused."""
        def all_of(files, first):
            pid = new_profile()
            iid = self.added(pid, an_export([self.F, self.O], {"1": {"type": "med", "status": "Active"}}))
            ids = [self.line(pid, "Fictionamide 5 mg"), self.line(pid, "Otheramide 5 mg")]
            if first:
                self.undo(pid, iid)
            lines = lambda: [self.lines(pid).get(i) for i in ids]   # noqa: E731
            notes, iid = self.reviewed_notes(pid, files)
            after = lines()
            stays = next(x for x in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"] if x["id"] == iid).get("notes")
            return notes, after, stays, self.undo(pid, iid), lines(), self.reminders(pid)
        stopped = an_export([record(2, "Fictionamide 10 mg", NEW, "med")], {"2": {"type": "med", "status": "Stopped", "end": NEW}})
        real = medications._asked
        for what, files, first in (("a strength that stopped", stopped, False), ("one of that name again", an_export([self.NEWER]), True), ("a rename", self.named((self.F, "Fictinol 5 mg")), False)):
            with self.subTest(what):
                kept = []
                with mock.patch.object(medications, "_asked", lambda *a: kept.append(real(*a) is not None) or real(*a)):   # weakened: the real one, only heard
                    got = all_of(files, first)
                self.assertIn(True, kept)
                with (mock.patch.object(medications, "_asked", return_value=None),   # weakened: nothing kept, as before
                      mock.patch.object(dbm, "copied", side_effect=sqlite3.OperationalError("unable to open database file"))):   # weakened: no room for the copy
                    self.assertEqual(all_of(files, first), got)
                self.assertTrue(any("Fictionamide" in x for x in got[0]), got[0])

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

    def test_what_a_file_says_the_person_takes(self):
        """A file's own change of a medication, on hold or stopped, by a day that's today, yesterday or long gone: its schedule stops, and that's said."""
        for change in ({"status": "On hold", "stop": TODAY}, {"status": "On hold"}, {"stop": YESTERDAY}, {"stop": NEW}):
            with self.subTest(change):
                pid = new_profile()
                self.added(pid, an_export([self.F]))
                i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
                notes, iid = self.reviewed_notes(pid, an_export(medEntries=[{"key": "fictionamide", **change}]))
                self.assertEqual((self.reminders(pid), self.lines(pid)[i][1], bool(n)), (0, 0, True))
                self.assertEqual([x for x in notes if "schedule" in x], ["The schedule of “Fictionamide 5 mg” and its reminders stop."], notes)
                self.assertIn("runs again", self.undo(pid, iid))
                self.assertEqual(self.reminders(pid), n)

    def test_a_stop_of_yesterday(self):
        pid = new_profile()
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictizole", "start": OLD}).status_code, 201)
        self.line(pid, "Fictizole")
        own = inside("GET", f"/api/profiles/{pid}/phone/medications/{self.medications(pid)[0]['key']}").json()["own"]
        r = inside("PUT", f"/api/profiles/{pid}/medications/own/{own['id']}", {**own["fields"], "stop": YESTERDAY, "was": own["was"]})
        self.assertEqual((self.noted(r), self.reminders(pid)), ("The schedule of “Fictizole” and its reminders have stopped.", 0))

    def changed(self, pid, name, i, **more):
        """Line i changed as the app does it. -> the answer"""
        at = f"/api/profiles/{pid}/phone/medications/{next(m['key'] for m in self.medications(pid) if m['name'] == name)}/schedule"
        x = next(x for x in inside("GET", at).json()["lines"] if x["id"] == i)
        r = inside("PUT", f"{at}/{i}", {**x, **more})
        self.assertEqual(r.status_code, 200, r.body)
        return r.json()

    def test_a_changed_line_and_the_days_before(self):
        """The days before a change have a line of their own that has ended: it goes along, with its last day said, and is never what's paused or
        stops. An import undone goes by the change, not by what the line was before it."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.O]))
        i = self.line(pid, "Fictionamide 5 mg")
        self.changed(pid, "Fictionamide 5 mg", i, times=[{"at": "23:57", "amount": 1, "unit": "tablet"}])
        (before,) = set(self.lines(pid)) - {i}
        n = self.reminders(pid)
        notes, iid = self.reviewed_notes(pid, self.named((self.F, "Fictinol 5 mg")))
        self.assertEqual({k for k, _ in self.lines(pid).values()}, {"fictinol"})
        said, = [x for x in notes if "What was set" in x]
        self.assertIn("1 tablet at 11:57 PM every day", said)
        self.assertRegex(said, r"1 tablet at 11:58 PM every day until \w{3} \d+, \d{4}")
        self.assertEqual((self.reminders(pid), bool(n)), (n, True))
        self.undo(pid, iid)
        self.assertEqual((self.lines(pid)[i], self.lines(pid)[before], self.reminders(pid)), (("fictionamide", 0), ("fictionamide", 0), n))
        (hidden,) = self.hide(pid, "Fictionamide 5 mg")
        iid = self.added(pid, an_export([self.NEWER]))   # (it's shown again by that, and reminded nobody before it)
        self.assertEqual((self.lines(pid)[i][1], self.lines(pid)[before][1], self.reminders(pid)), (1, 0, 0), "the one that has ended isn't paused")

    def test_resumed_it_is_set_anew(self):
        """The person's word that it belongs there: no later change of anything pauses it again for what it was set on before."""
        for how in ("resumed", "changed"):
            with self.subTest(how):
                pid = new_profile()
                self.added(pid, an_export([self.F, self.G]))
                self.added(pid, self.named((self.F, "Fictinol 5 mg")))
                i = self.line(pid, "Fictinol 5 mg")
                self.added(pid, self.named((self.G, "Newinol 5 mg")))
                self.assertEqual(self.lines(pid)[i][1], 1)
                at = next(f"/api/profiles/{pid}/phone/medications/{m['key']}/schedule" for m in self.medications(pid) if medications.med_key(m["name"]) == self.lines(pid)[i][0])
                if how == "changed":
                    (was,) = inside("GET", at).json()["lines"]
                    r = inside("PUT", f"{at}/{i}", {"times": [{"at": "23:57", "amount": 1, "unit": "tablets"}], "days": was["days"], "from": was["from"], "on": True, "was": was["was"]})
                    self.assertEqual(r.status_code, 200, r.body)
                self.assertEqual(inside("PATCH", f"{at}/{i}", {"paused": False}).status_code, 200)
                n = self.reminders(pid)
                self.assertGreater(n, 0)
                notes, _ = self.reviewed_notes(pid, an_export([record(9, "Fictinol 5 mg", NEW, "med"), record(8, "Newinol 5 mg", NEW, "med"), record(7, "Office visit")]))
                self.assertEqual(([x for x in notes if "schedule" in x or "What was set" in x], self.lines(pid)[i][1], self.reminders(pid)), ([], 0, n))

    def test_beside_a_record_that_cant_be_read(self):
        """Of one of its two: the person hides the other, or gives it another name, and it's paused and said, what's set on another medication not.
        Resumed it isn't paused again. Beside a visit's damage that says nothing of it, it runs again as its record is shown again."""
        for what in ("hide", "rename", "visit"):
            with self.subTest(what):
                pid, two, visit = new_profile(), record(2, "Fictin 5 mg", NEW, "med"), record(9, "Office visit")
                self.added(pid, an_export([self.F, two, self.O, visit]))
                self.added(pid, self.named((two, "Fictionamide 5 mg")))
                i, other = self.line(pid, "Fictionamide 5 mg"), self.line(pid, "Otheramide 5 mg")
                self.added(pid, an_export([record(8, "Check-up")]))   # (it's noted here what each was set on)
                ids = {b["key"]: i_ for i_, x in rows_of(pid, "events").items() if (b := json.loads(x["body"]))}
                body = {"action": "rename", "event": ids["f:1"], "title": "Newinol 5 mg"} if what == "rename" else {"action": "hide", "event": ids["f:1"]}
                mend = self.damaged(pid, "events", ids["f:9" if what == "visit" else "f:2"])
                r = inside("POST", f"/api/profiles/{pid}/edits", body).json()
                said, doubt = " ".join(x["said"] for x in r.get("notes", ())), DOUBT.split("“")[0]
                if what == "visit":
                    self.assertEqual((said, self.lines(pid)[i], self.back(pid, r["id"])), ("", ("fictionamide", 0), None))
                    continue
                self.assertEqual((self.lines(pid)[other][1], "Otheramide" in said), (0, False))
                if what == "hide":   # (none is there that can be read)
                    self.assertEqual((said, self.lines(pid)[i][1]), ("The schedule of “Fictionamide 5 mg” and its reminders have stopped.", 0))
                    continue
                self.assertRegex(said, "^The schedule “[^”]*” is paused until you resume it. " + doubt + "“Fictionamide 5 mg” belongs under “Newinol 5 mg”. Check it.$")
                self.assertEqual((self.lines(pid)[i], said.count(self.ONCE)), (("newinol", 1), 1))
                at = f"/api/profiles/{pid}/phone/medications/{phone_meds.ref('newinol')}/schedule/{i}"
                self.assertEqual(inside("PATCH", at, {"paused": False}).status_code, 409, "its page is shut while that's there")
                mend()
                self.assertEqual(inside("PATCH", at, {"paused": False}).status_code, 200)
                self.damaged(pid, "events", ids["f:2"])
                self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": ids["f:4"], "title": "Mine 57"}).json().get("notes"), None)
                self.assertEqual({k: paused for k, (_, paused) in self.lines(pid).items()}, {i: 0, other: 0})

    def test_what_a_files_correction_says_it_stopped(self):
        """Is of another phone's rows, or made up: it isn't kept, and as it's taken back nothing here goes by it."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G]))
        i = self.line(pid, "Fictinol 5 mg")
        with mode.database() as db, dbm.transaction(db):
            db.execute("UPDATE med_reminders SET paused=1 WHERE id=?", (i,))
            left = phone_undo._of("med_reminders", db.execute("SELECT * FROM med_reminders WHERE id=?", (i,)).fetchone())
        for said in ({"paused": [[i, [], left]]}, {"paused": 7}, 7):
            self.added(pid, an_export(corrections={"edits": [edit("hide", 1, self.F, moved=said)]}))
            ((eid, r),) = rows_of(pid, "edits").items()
            self.assertNotIn("moved", json.loads(r["value"]))
            self.assertEqual(self.back(pid, eid), None)
        self.assertEqual(self.lines(pid)[i][1], 1)

    VISIT = record(9, "Office visit")

    def joined(self, *of):
        """An export that joins records: (the one that stays, the one that goes into it)."""
        return an_export(corrections={"edits": [edit("merge", x["id"], x, other=y["key"]) for x, y in of]})

    def edit_of(self, pid, action):
        """The id of the profile's only correction of that kind."""
        (i,) = (i for i, r in rows_of(pid, "edits").items() if r["action"] == action)
        return i

    def test_records_joined_by_a_file_are_taken_apart(self):
        """Taken back by itself among the corrections: what hung on the one that's there again doesn't start unsaid, whether it was joined with another
        medication's record or with a visit's. What an import says beforehand of its undo has nothing of that."""
        for first in (self.F, self.VISIT):
            for since in (False, True):
                with self.subTest(first=first["title"], since=since):
                    pid = new_profile()
                    self.added(pid, an_export([self.F, self.G, self.VISIT]))
                    i, n = self.line(pid, "Fictinol 5 mg"), self.reminders(pid)
                    notes, _ = self.reviewed_notes(pid, self.joined((first, self.G)))
                    self.assertEqual((len([x for x in notes if "“Fictinol 5 mg” and its reminders stop" in x]), self.reminders(pid), bool(n)), (1, 0, True), notes)
                    if since:
                        iid = self.added(pid, an_export([self.O]))
                        self.assertIsNone(self.undone_so(pid, iid))
                    said = self.back(pid, self.edit_of(pid, "merge")) or ""
                    self.assertEqual((said.count(self.ONCE), self.lines(pid)[i], self.reminders(pid)), (1, ("fictinol", 1), 0), said)
                    self.assertIn("“Fictinol 5 mg”", said)

    def test_one_joined_is_there_again_beside_what_was_left(self):
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G], corrections={"edits": [edit("merge", 1, self.F, other=self.G["key"])]}))
        iid = self.added(pid, an_export([record(5, "Fictinol 5 mg", NEW, "med")]))
        i = self.line(pid, "Fictinol 5 mg")
        self.undone_so(pid, iid)
        self.assertEqual(self.reminders(pid), 0)
        said = self.back(pid, self.edit_of(pid, "merge")) or ""
        self.assertEqual((said.count(self.ONCE), self.lines(pid)[i], self.reminders(pid)), (1, ("fictinol", 1), 0), said)

    def test_a_correction_that_says_its_of_a_visit(self):
        """Its own word for what it's of counts for nothing: a medication's record hidden or renamed by it is taken back as any other's."""
        visit = {**self.F, "k": "visit"}
        pid = new_profile()
        self.added(pid, an_export([self.F]))
        i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
        self.added(pid, an_export(corrections={"edits": [edit("hide", 1, visit)]}))
        self.assertEqual(self.reminders(pid), 0)
        said = self.back(pid, self.edit_of(pid, "hide")) or ""
        self.assertEqual((said.count(self.ONCE), self.lines(pid)[i], self.reminders(pid)), (1, ("fictionamide", 1), 0), said)

        pid = new_profile()
        self.added(pid, an_export([self.F]))
        self.added(pid, an_export(corrections={"edits": [edit("rename", 1, visit, title="Newinol 5 mg")]}))
        i = self.line(pid, "Newinol 5 mg")
        self.assertIsNone(self.back(pid, self.edit_of(pid, "rename")))
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))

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

    def test_the_name_of_one_that_goes_was_given_to_it_alone(self):
        """The person named the import's record as another was called before that import: they were never one, so what was set on it isn't that one's. Nor
        where the correction that gave that one its other name can't be read: it's then shown by the old one."""
        for title in ("Fictinol 10 mg", "Fictinol 5 mg"):
            for hurt in (None, "value", "target_key"):
                with self.subTest(title, hurt=hurt):
                    pid, new = new_profile(), record(7, "Newinol 5 mg", NEW, "med")
                    self.added(pid, an_export([self.G]))
                    iid = self.added(pid, an_export([new], corrections={"edits": [edit("rename", 3, self.G, title="Otheramide 5 mg")]}))
                    self.called(pid, new, title)
                    i = self.line(pid, title)
                    if hurt:   # (an import since has noted what the line was set on)
                        self.added(pid, an_export([record(8, "Check-up")]))
                        self.damaged(pid, "edits", min(rows_of(pid, "edits")), hurt)
                    then, note = self.told(pid, iid)
                    said = self.undo(pid, iid)
                    self.assertEqual((then, done(then)), (note, said))
                    self.assertEqual(((said or "").count(self.ONCE), self.lines(pid)[i], self.reminders(pid)), (1, ("fictinol", 1), 0), said)

    ACTIVE, ENDED = {"type": "med", "status": "Active"}, {"type": "med", "status": "Completed", "end": NEW}

    def sent_again(self, *of, more=()):
        """An export with records here again, as it has them by now: (record, its details)."""
        return an_export([*(x for x, _ in of), *more], {str(x["id"]): d for x, d in of})

    def kept_line(self, pid):
        """A schedule line of Fictionamide as one that's kept: on one that has ended the app sets none."""
        body = {"med": "fictionamide", "name": "Fictionamide 5 mg", "times": ["23:58"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [], "asneeded": False}
        with mode.database() as db, dbm.transaction(db):
            return db.execute("INSERT INTO med_reminders(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(body))).lastrowid

    def test_an_import_that_changed_records_here(self):
        """A newer export has another status, strength, day or name for a record here: what its undo does with what's set on it is what's said beforehand."""
        F, G, renamed = self.F, self.G, {**self.F, "title": "Newinol 5 mg"}
        fresh, line, back = record(7, "Fictionamide 5 mg", NEW, "med"), "The schedule of “Fictionamide 5 mg”", ("fictionamide", 0)
        for name, sent, more, before, since, want in (
                ("ended", (F, self.ENDED), (), True, False, (back, True, line + " runs again: 1 tablet at 11:58 PM every day.")),
                ("ended, set since", (F, self.ENDED), (), False, True, (("fictionamide", 1), False, self.ONCE)),
                ("strength", ({**F, "title": "Fictionamide 10 mg"}, self.ACTIVE), (), True, False, (back, True, None)),
                ("strength, set since", ({**F, "title": "Fictionamide 10 mg"}, self.ACTIVE), (), False, True, (back, True, None)),
                ("day", ({**F, "t": NEW + "T10:00:00"}, self.ACTIVE), (), True, False, (back, True, None)),
                ("renamed", (renamed, self.ACTIVE), (), True, False, (back, True, None)),
                ("renamed, set since", (renamed, self.ACTIVE), (), False, True, (back, True, None)),
                ("one with another", ({**F, "title": G["title"]}, self.ACTIVE), (), True, False, (back, True, "What was set for “Fictionamide 5 mg” is now under it again, and no longer under “Fictinol 5 mg”: ")),
                ("one with another, set since", ({**F, "title": G["title"]}, self.ACTIVE), (), False, True, (("fictinol", 1), False, " were one medication, and it's under “Fictinol 5 mg” now.")),
                ("another has its name", (renamed, self.ACTIVE), (fresh,), False, True, (back, True, None))):
            with self.subTest(name):
                pid = new_profile()
                self.added(pid, self.sent_again((F, self.ACTIVE), (G, self.ACTIVE)))
                i = self.line(pid, F["title"]) if before else None
                iid = self.added(pid, self.sent_again(sent, (G, self.ACTIVE), more=more))
                if since:
                    i = self.line(pid, (fresh if more else sent[0])["title"]) if sent[1] is self.ACTIVE else self.kept_line(pid)
                then, note = self.told(pid, iid)
                said = self.undo(pid, iid)
                self.assertEqual((then, done(then)), (note, said))
                self.assertEqual((self.lines(pid)[i], bool(self.reminders(pid))), want[:2], said)
                self.assertIn(want[2] or "", said or "")
                self.assertTrue(want[2] or said is None, said)

    def test_a_file_renames_only_a_newer_listing(self):
        """By a correction or in place: what was set on one that's still listed under the old name stays with it and goes on, and nothing's said, nor at
        its undo. What was set on the newer one alone goes along, and that's said. (The person's own: test_the_newest_listing_renamed.)"""
        for how in ("correction", "in place"):
            for title in ("Newinol 5 mg", "Fictinol 5 mg"):
                for on in ("older", "both", "newer"):
                    with self.subTest(how=how, title=title, on=on):
                        pid = new_profile()
                        self.added(pid, self.sent_again((self.F, self.ACTIVE), (self.G, self.ACTIVE)))
                        i = self.line(pid, "Fictionamide 5 mg") if on == "older" else None
                        hidden = self.hide(pid, "Fictionamide 5 mg") if on == "newer" else ()
                        self.added(pid, self.sent_again((self.NEWER, self.ACTIVE)))
                        i = i or self.line(pid, "Fictionamide 5 mg")
                        for x in hidden:
                            self.back(pid, x)
                        n = self.reminders(pid)
                        notes, iid = self.reviewed_notes(pid, self.named((self.NEWER, title)) if how == "correction" else self.sent_again(({**self.NEWER, "title": title}, self.ACTIVE)))
                        said = [x for x in notes if "What was set" in x or "chedule" in x]
                        if on == "newer":
                            self.assertEqual((self.lines(pid)[i][0], len(said)), (medications.med_key(title), 1), notes)
                        else:
                            self.assertEqual((self.lines(pid)[i], self.reminders(pid), said), (("fictionamide", 0), n, []))
                        self.undone_so(pid, iid, *([(title, "Fictionamide 5 mg")] if on == "newer" else []))
                        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 0), n))

    def test_a_file_renames_a_newer_listing_and_the_older_has_ended(self):
        """What stays there stops with it, and that's said."""
        pid = new_profile()
        self.added(pid, self.sent_again((self.F, self.ENDED), (self.NEWER, self.ACTIVE)))
        i, n = self.line(pid, "Fictionamide 5 mg"), self.reminders(pid)
        notes, _ = self.reviewed_notes(pid, self.named((self.NEWER, "Newinol 5 mg")))
        self.assertEqual((self.lines(pid)[i][0], self.reminders(pid), bool(n)), ("fictionamide", 0, True))
        self.assertIn("The schedule of “Fictionamide 5 mg” and its reminders stop.", notes)

    def test_a_medication_that_goes_while_it_cant_be_read(self):
        """Its record is damaged, or the correction that names it, and it has its old name again as that's undone: that what was set under the other name
        stays, where nothing reminds of it any more, is said, before an undo too."""
        renamed, name = {**self.F, "title": "Newinol 5 mg"}, "Newinol 5 mg"
        gone = f"“{name}” isn't among your medications any more. The schedule you made for it stays."
        for how, hurt in (("in place", ("events", "body")), ("a file's", ("events", "body")), ("a file's", ("edits", "value")), ("a file's", ("edits", "target_key"))):
            for since in (False, True):
                if since and hurt[0] == "edits":   # (then it's known what it was set on, and it goes along)
                    continue
                with self.subTest(how=how, hurt=hurt, since=since):
                    pid = new_profile()
                    self.added(pid, self.sent_again((self.F, self.ACTIVE), (self.G, self.ACTIVE)))
                    e = min(rows_of(pid, "events"))
                    iid = self.added(pid, self.sent_again((renamed, self.ACTIVE), (self.G, self.ACTIVE)) if how == "in place" else self.named((self.F, name)))
                    i = self.line(pid, name)
                    if since:
                        self.added(pid, an_export([record(8, "Check-up")]))
                    self.damaged(pid, hurt[0], e if hurt[0] == "events" else min(rows_of(pid, "edits")), hurt[1])
                    then, note = self.told(pid, iid)
                    said = self.undo(pid, iid)
                    self.assertEqual((then.endswith(gone.replace("isn't among your medications any more", "goes too")), note), (True, then))
                    self.assertEqual((said, self.lines(pid)[i], self.reminders(pid)), (gone, ("newinol", 0), 0))
        for mine in (True, False):
            for hurt in (("events", "body"), ("edits", "target_key")):
                for since in (False, True):
                    with self.subTest("a rename taken back", mine=mine, hurt=hurt, since=since):
                        pid = new_profile()
                        self.added(pid, an_export([self.F, self.G]))
                        if mine:
                            self.rename(pid, "Fictionamide 5 mg", name)
                        else:
                            self.added(pid, self.named((self.F, name)))
                        i, e = self.line(pid, name), self.edit_of(pid, "rename")
                        other = self.hide(pid, "Fictinol 5 mg")
                        if since:
                            self.added(pid, an_export([record(8, "Check-up")]))
                        self.damaged(pid, hurt[0], e if hurt[0] == "edits" else min(rows_of(pid, "events")), hurt[1])
                        self.assertEqual([self.back(pid, x) for x in other], [None])   # (it isn't of this one)
                        self.assertEqual((self.back(pid, e), self.lines(pid)[i], self.reminders(pid)), (gone, ("newinol", 0), 0))

    def test_a_record_joined_into_a_visit_whose_hiding_cant_be_read(self):
        """While the visit is hidden the record is a medication's by itself again: where that correction can't be read, which one it's of is in doubt."""
        for hurt in ("value", "target_key"):
            with self.subTest(hurt):
                pid = new_profile()
                self.added(pid, an_export([self.F, self.G, self.VISIT]))
                self.added(pid, self.joined((self.VISIT, self.F)))
                self.added(pid, self.named((self.F, "Fictinol 5 mg")))
                hide = inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": self.event(pid, self.VISIT)[0]}).json()["id"]
                i = self.line(pid, "Fictinol 5 mg")
                self.damaged(pid, "edits", hide, hurt)
                r = inside("POST", f"/api/profiles/{pid}/edits", {"action": "rename", "event": self.event(pid, self.G)[0], "title": "Newinol 5 mg"})
                self.assertEqual(r.status_code, 201, r.body)
                said = " ".join(x["said"] for x in r.json().get("notes", ()))
                self.assertIn(DOUBT.split(",")[0], said)
                self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (1, 0), said)

    def test_a_record_joined_into_one_that_cant_be_read(self):
        """It's by itself again while that one can't be: what was set on it may remind only once it's looked at, whatever import is undone meanwhile."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G]))
        i = self.line(pid, "Fictionamide 5 mg")
        self.added(pid, self.joined((self.G, self.F)))
        self.assertEqual(self.reminders(pid), 0)
        iid = self.added(pid, an_export([record(5, "Otheramide 5 mg", NEW, "med")]))
        self.damaged(pid, "events", self.event(pid, self.G)[0])
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual((then, done(then)), (note, said))
        self.assertIn(DOUBT.split(",")[0], said or "")
        self.assertEqual((self.lines(pid)[i][1], self.reminders(pid)), (1, 0), said)

    def test_a_record_joined_into_one_that_goes_beside_what_cant_be_read(self):
        """What it's joined into goes with the import: nothing tells by then whether that's what can't be read, so it's said to be in doubt, before the undo too."""
        pid = new_profile()
        self.added(pid, an_export([self.F, record(5, "Otheramide 5 mg", NEW, "med")]))
        i = self.line(pid, "Fictionamide 5 mg")
        iid = self.added(pid, an_export([self.G]))
        self.added(pid, self.joined((self.G, self.F)))
        self.damaged(pid, "events", self.event(pid, record(5, "Otheramide 5 mg", NEW, "med"))[0])
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual((then, done(then)), (note, said))
        self.assertIn(DOUBT.split(",")[0], said or "")
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 1), 0), said)

    def test_a_record_joined_again_while_its_name_cant_be_read(self):
        """The person had named it, and it's joined into one that's shown again: that nothing is called so any more is said, though that name can't be read."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G]))
        self.added(pid, self.joined((self.G, self.F)))
        (hide,) = self.hide(pid, "Fictinol 5 mg")
        self.rename(pid, "Fictionamide 5 mg", "Newinol 5 mg")
        i = self.line(pid, "Newinol 5 mg")
        self.damaged(pid, "edits", self.edit_of(pid, "rename"), "value")
        self.assertEqual(self.back(pid, hide), "“Newinol 5 mg” isn't among your medications any more. The schedule you made for it stays.")
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("newinol", 0), 0))

    def test_a_visit_shown_again_that_what_cant_be_read_is_joined_into(self):
        """So the medication is the visit's again, and its schedule reminds of nothing: that's said, though the record can't be read."""
        pid = new_profile()
        self.added(pid, an_export([self.F, self.G, self.VISIT]))
        self.added(pid, self.joined((self.VISIT, self.F)))
        hide = inside("POST", f"/api/profiles/{pid}/edits", {"action": "hide", "event": self.event(pid, self.VISIT)[0]}).json()["id"]
        self.rename(pid, "Fictionamide 5 mg", "Newinol 5 mg")
        i = self.line(pid, "Newinol 5 mg")
        self.damaged(pid, "events", self.event(pid, self.F)[0])
        self.assertEqual(self.back(pid, hide), "“Newinol 5 mg” isn't among your medications any more. The schedule you made for it stays.")
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("newinol", 0), 0))

    def test_a_line_that_moves_while_its_name_cant_be_read(self):
        """A file had named its record, a later one sent it by another name, and the person's own name for it is damaged: undone, the first leaves the line
        under the name it was set by, where nothing is: that's said, though it was under none that could be seen before either."""
        pid = new_profile()
        self.added(pid, self.sent_again((self.O, self.ACTIVE), (self.G, self.ACTIVE)))
        i = self.line(pid, self.O["title"])
        iid = self.added(pid, self.named((self.O, "Fictinol 5 mg")))
        sent = {**self.O, "title": "Newinol 5 mg"}
        self.added(pid, self.sent_again((sent, self.ACTIVE), (self.G, self.ACTIVE)))
        eid, _ = self.called(pid, sent, "Mine 57")
        self.damaged(pid, "edits", eid, "value")
        then, note = self.told(pid, iid)
        said = self.undo(pid, iid)
        self.assertEqual((then, done(then)), (note, said))
        self.assertIn("“Otheramide 5 mg” ", said or "")
        self.assertIn("schedule", said)
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("otheramide", 0), 0))

    def test_what_the_person_called_a_joined_record(self):
        """A file takes the record that a line was set on to another medication: what's left under the name are records it was never set on, one of them by
        the person's word alone. That one says nothing of the line, whether it's joined into another or not; one that came in under that name does."""
        other, its = self.O, record(7, "Fictinol 5 mg", NEW, "med")
        for title, joined in (("Newinol 5 mg", False), ("Newinol 5 mg", True), ("Fictinol 5 mg", True)):
            with self.subTest(title, joined=joined):
                mine, same = record(6, title, OLD, "med"), title == its["title"]
                pid = new_profile()
                self.added(pid, an_export([self.F, mine, other]))
                if joined and not same:
                    self.called(pid, mine, "Fictinol 10 mg")
                if joined:
                    self.added(pid, self.joined((other, mine)))
                self.added(pid, an_export([its]))
                i = self.line(pid, "Fictinol 5 mg")
                if not joined:
                    self.called(pid, mine, "Fictinol 10 mg")
                self.added(pid, self.named((other, "Fictinol 5 mg")))
                self.assertEqual((self.lines(pid)[i], self.reminders(pid) > 0), (("fictinol", 0), True))
                notes, _ = self.reviewed_notes(pid, self.joined((self.F, its)))
                self.assertEqual((self.lines(pid)[i], self.reminders(pid) > 0), (("fictinol", 0 if same else 1), same), notes)
                self.assertEqual("another medication of that name" in str(notes), not same)

    def test_set_on_two_of_one_name_and_one_is_joined_elsewhere(self):
        """The one that's joined into another medication's is said by that one's name."""
        pid, its = new_profile(), record(7, "Fictinol 5 mg", NEW, "med")
        self.added(pid, an_export([self.F, self.O, its]))
        self.added(pid, self.named((self.O, "Fictinol 5 mg")))
        i = self.line(pid, "Fictinol 5 mg")
        notes, _ = self.reviewed_notes(pid, self.joined((self.F, its)))
        self.assertEqual(self.lines(pid)[i], ("fictinol", 1))
        (said,) = (x for x in notes if "paused" in x)
        self.assertRegex(said, "^The schedule “1 tablet [^”]*” will be paused. It was set when “Fictinol 5 mg” and “Fictionamide 5 mg” were one medication, and it will then be under “Fictinol 5 mg”. If it belongs there, open that medication and resume it.$")

    def test_set_on_two_that_the_person_made_one_and_both_are_gone(self):
        """Each is said by the name it came in under, not both by the one the person gave: another has that by a file."""
        pid, its = new_profile(), record(7, "Fictinol 5 mg", NEW, "med")
        self.added(pid, an_export([self.G]))
        one, two = (self.added(pid, an_export([x])) for x in (record(6, "Fictionamide 5 mg", OLD, "med"), its))
        self.called(pid, its, "Fictionamide 10 mg")
        i = self.line(pid, "Fictionamide 10 mg")
        self.added(pid, self.named((self.G, "Fictionamide 5 mg")))
        self.undo(pid, one)
        then, note = self.told(pid, two)
        said = self.undo(pid, two)
        self.assertEqual((then, done(then)), (note, said))
        self.assertIn("The schedule “1 tablet at 11:58 PM every day” is paused. It was set when “Fictionamide 5 mg” and “Fictinol 5 mg” were one medication, and it's under “Fictionamide 5 mg” now. If it belongs there, open that medication and resume it.", said or "")
        self.assertEqual((self.lines(pid)[i], self.reminders(pid)), (("fictionamide", 1), 0))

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

    def test_two_imports_undone_while_a_medication_cant_be_read(self):
        """Each gave it another name in place: what's put back under the first's, which has gone already, is said to stay there."""
        one, two = {**self.F, "title": "Newinol 5 mg"}, {**self.F, "title": "Otheramide 5 mg"}
        for title in (one["title"], two["title"]):
            with self.subTest(title):
                pid = new_profile()
                self.added(pid, self.sent_again((self.F, self.ACTIVE), (self.G, self.ACTIVE)))
                e, imports = min(rows_of(pid, "events")), []
                for x in (one, two):
                    imports.append(self.added(pid, self.sent_again((x, self.ACTIVE), (self.G, self.ACTIVE))))
                    if x["title"] == title:
                        i = self.line(pid, title)
                self.damaged(pid, "events", e)
                for iid, want in zip(imports, (None, f"“{title}” isn't among your medications any more. The schedule you made for it stays.")):
                    then, note = self.told(pid, iid)
                    said = self.undo(pid, iid)
                    self.assertEqual((then, done(then), said), (note, want, want))
                self.assertEqual(self.lines(pid)[i], (medications.med_key(title), 0))

    def test_the_list(self):
        """Its form, the paused ones first, at most so many and the rest counted, each whole however long the names are."""
        long = lambda n: f"{chr(65 + n)}{chr(97 + n) * 150}ol"   # noqa: E731
        pid, recs = new_profile(), [record(n + 1, long(n), (date.today() - timedelta(days=60 - n)).isoformat(), "med") for n in range(24)]
        self.added(pid, an_export(recs))
        for x in recs[:-1]:
            self.dosed(pid, x["title"])
        self.line(pid, long(22))
        iid = self.added(pid, self.named(*((x, long(23)) for x in recs[:-1])))
        self.line(pid, long(23))
        then = next(x for x in inside("GET", f"/api/profiles/{pid}/imports").json()["imports"] if x["id"] == iid)
        r = undone(pid, iid).json()
        for x in (then, r):
            self.assertEqual({tuple(sorted(n)) for n in x["notes"]}, {("open", "read", "said")})
            said = [n["said"] for n in x["notes"]]
            self.assertEqual((len(said), x["note"]), (phone_lines.NOTES + 1, " ".join(said)))
            self.assertRegex(said[0], "^The schedule “[^”]*” (is|will be) paused. .* open that medication and resume it.$")
            self.assertFalse(any("paused" in y for y in said[1:]), said)
            self.assertRegex(said[-1], "^And [0-9]+ more")
            self.assertTrue(all(len(y) <= 400 for y in said), [len(y) for y in said])


class Walk(unittest.TestCase):
    """Made-up histories by seed: medications of the records and one of the person's own, two or three imports that rename some, some to one name,
    records hidden, shown and renamed by the person, schedule lines, doses and side effects set in between, paused lines resumed, and the imports
    undone in any order. The rules are asked of each step by the walk's own books (lines), never by phone_undo's:
    - A line reminds only under a medication with a record it was set on, or one that came in under the name of one, and never where those are two
      medications of two names by now.
    - One that reminds and didn't has been resumed, or what's undone had stopped or paused it and its medication is of the same records again.
    - One that reminded and doesn't was stopped with its medication, or paused for a reason above; and it's said.
    - What's under another name is said, but where a whole medication went along with the person's rename, or with an undo to its name before.
    - A sentence names nothing that's as it was. What's said beforehand is what's said, and done.
    hurt: with a damaged row at most steps, that's whole again after it: a line that isn't due while it's damaged is asked about no more till then.
    SEEDS=0-400 python3 tests/test_phone_undo.py Walk walks more of them."""   # weakened: written anew, by the rules of phone_lines; an earlier build's imports have tests of their own
    WENT_WRONG = (54, 61, 62, 64, 74, 80, 91, 121, 128, 218, 220, 225, 517, 6142)   # as this was written, and with a damaged row
    HURT = (44, 106, 121, 148, 161, 217, 292, 420, 489, 498, 657, 700, 930, 966, 1120)
    AGAIN = (95, 109, 129, 147, 197, 388, 1028, 1039, 1166, 1563, 1963)   # a name that one that's gone had alone, or beside a damaged correction
    NAMES = ["Fictionamide 5 mg", "Fictinol 5 mg", "Otheramide 5 mg", "Newinol 5 mg"]
    ALL = {medications.med_key(n): n for n in (*NAMES, "Mine 57")}

    def store(self, pid, events, edits_=(), tell=False, details=None, again=False, **more):
        """An export saved as jobs._save does; again: with records here, as it has them by now. -> (the import, what its review says of what's set on
        medications)"""
        data = {"events": events, "details": details or {}, "labs": [], "costs": [], "corrections": {"edits": list(edits_)}, **more}

        def save(db):
            export.restore(db, pid, data, lambda n: None, [])
            if not again:
                return records.store(db, pid, data, "upload", fmt="sanguity")
            iid = records.store(db, pid, preview.trim(data, dups := preview.find(db, pid, "sanguity", data)), "upload", fmt="sanguity")
            preview.change(db, pid, iid, data, dups, lambda url: None)
            return iid
        said = []
        with mode.database() as db:
            if tell:
                was = phone_undo.hanging(db, pid, note=False)
                with export.undone(db):
                    save(db)
                    said = [x["said"] for x in phone_lines.listed(phone_lines.told(db, pid, was, "import", will=True)[0])]
            with dbm.transaction(db):
                was = phone_undo.before(db, pid)
                iid = save(db)
                phone_undo.keep(db, pid, iid, was)
        return iid, said

    def spoiled(self, pid, R, but=None):
        """A record, a correction or something set that no key opens, by R; none of import but's records. -> (what it is, what puts it back while the row is there)"""
        t = R.choice(("edits", "edits", "events", "events", "med_reminders", "med_doses", "journal"))
        if not (got := {i: r for i, r in rows_of(pid, t).items() if t != "events" or r["import_id"] != but}):
            return None, lambda: None
        i, column = R.choice(sorted(got)), R.choice(("value", "target_key")) if t == "edits" else "body"

        def put(value, was):
            with mode.database() as db, dbm.transaction(db):
                db.execute(f"UPDATE {t} SET {column}=? WHERE id=? AND {column}=?", (value, i, was))
                records._bump(db, pid)
        with mode.database() as db:
            was = db.execute(f"SELECT {column} FROM {t} WHERE id=?", (i,)).fetchone()[0]
        put(SCRAP, was)
        return (t, i, column), lambda: put(was, SCRAP)

    @staticmethod
    def rings(db, pid, meds):
        """The ids of the lines that give a dose today or in the week after under one of these medications, as the phone's reminders go by them."""
        by = {m["key"]: m for m in meds if not m.get("held")}
        days = [date.today() + timedelta(days=n) for n in range(8)]
        return {r["id"] for r in med_reminders.listing(db, pid) if not r["paused"] and (m := by.get(r["med"])) and any(
            med_log.scheduled([r], day, m.get("stop"), medications.gaps(m), m.get("start"), m.get("ended"), m.get("ended_by")) for day in days)}

    def state(self, pid):
        """({a medication's key: (its name, its records' source keys, those of them shown, whether it's taken, those joined into one)}, {what's set: (that key, whether it reminds, whether it's paused)})"""
        with mode.database() as db:
            of = {e["id"]: e["key"] for e in medications.raw(db, pid)["events"]}
            seen = json.loads(records.served(db, pid) or b"{}").get("medications") or []   # (as the phone has them)
            shown, rings = {i for m in seen for i in phone_undo._where([m])}, self.rings(db, pid, seen)
            self.assertEqual({m["key"]: {i for i in phone_undo._where([m]) if i in shown} for m in phone_undo.medicines(db, pid) if not m.get("hidden")},
                             {m["key"]: {*phone_undo._where([m])} for m in seen}, "the medications that lines are asked of are those the phone shows")
            meds = {m["key"]: (m["name"], frozenset(of[i] for i in phone_undo._where([m])), frozenset(of[i] for i in phone_undo._where([m]) if i in shown), (m.get("hidden"), m.get("held"), m.get("stop"), m.get("ended")), frozenset(of.get(i) for i in m.get("within", ()))) for m in phone_undo.medicines(db, pid)}
        named, out = {medications.med_key(m[0]): k for k, m in meds.items() if k.startswith("own:")}, {}
        for t in ("med_reminders", "med_doses", "journal"):
            for i, r in rows_of(pid, t).items():
                key = phone_undo._key(t, json.loads(r["body"])["med"])
                key = named.get(key, key) if t == "journal" else key
                m = meds.get(key)
                out[t, i] = key, t == "med_reminders" and i in rings, bool(r["paused"]) if t == "med_reminders" else False
        return meds, out

    def due(self, pid):
        """The schedule lines that can remind as it is, whatever can't be read."""
        with mode.database() as db:
            return {("med_reminders", i) for i in self.rings(db, pid, [m for m in phone_undo.medicines(db, pid) if not m.get("hidden")])}

    def walk(self, seed, hurt=False, wide=False, again=False):
        R, H, W, A, pid = random.Random(seed), random.Random(f"hurt {seed}"), random.Random(f"wide {seed}"), random.Random(f"again {seed}"), new_profile()
        quoted = lambda y: {medications.med_key(n) for n in re.findall("“([^”]*)”", y)}   # noqa: E731
        base = [record(i + 1, self.NAMES[i % 3], day, "med") for i, day in enumerate(R.sample([(date.today() - timedelta(days=n)).isoformat() for n in range(20, 60)], R.choice((2, 3, 3, 4))))]
        self.store(pid, base, details={str(x["id"]): {"type": "med", "status": "Active", "instructions": f"{x['id']} a day"} for x in base} if wide else None)
        if again:
            self.store(pid, [record(90, "Office visit")])
        plain = lambda name: self.ALL.get(medications.med_key(name), name)   # noqa: E731  (one medication, whatever the strength)
        title = {x["key"]: x["title"] for x in base}   # the name each record came in under, or a file has given it in place
        mine_ = {}   # {a record the person has given a name: it}
        gone_as = {}   # {a record that's gone, and that the person had made one with another by its name: that name}
        lines, under, stopped, dim, trace = {}, {}, {}, set(), []   # what's set: {it: the records it was set on}; {it: the names they had then}; {a line: [(the change that stopped or paused it, its medication's records then)]}
        imports, hidden, own, named, mine = [], {}, {}, {}, None   # named: {an import: {a record: the medication's key before it}}

        def step(what, change, act):
            """act() does the change, and gives what's said of it before and after ([sentences] each); then the rules are asked."""
            meds, was = self.state(pid)
            bad, mend = self.spoiled(pid, H, change[1] if change[0] == "undo" else None) if hurt and change[0] not in ("import", "resumed", "changed") and H.random() < .7 else (None, lambda: None)
            trace.append([what, bad])
            sound = was
            if bad:   # (as it is by then: the damage has stopped a line, or shown it another name)
                due = self.due(pid)
                was = {x: (at, x in due, paused) if x[0] == "med_reminders" else (at, rang, paused) for x, (at, rang, paused) in was.items()}
            try:
                then, said = act()
            except Refusal:   # (what's damaged is in the way: it's as it was, and goes on without)
                bad, was = None, sound
                mend()
                then, said = act()
            trace[-1] += [then, said]
            if bad:   # (one that isn't due while it's there is asked about again once it's saved anew: a file's import is what mends it)
                due = self.due(pid)
            mend()
            after, now = self.state(pid)
            for x, (at, rang, _) in sound.items() if bad else ():   # (what its medication was called can't be seen any more, as that comes back by another name)
                if x[0] == "med_reminders" and x != bad[:2] and rang and x in now and now[x][0] not in after:
                    self.assertTrue(any({at, now[x][0]} & quoted(y) for y in said), ("silent for good, unsaid", x, at, now[x], (seed, trace)))
            for x in [x for x in lines if bad and x[0] == "med_reminders" and x in now and now[x][1] != (x in due)]:   # (or is due only while it's there: what it was joined with can't be read)
                lines.pop(x)
            with mode.database() as db:
                raw = medications.raw(db, pid)["events"]
            ids, names_ = {e["id"]: e["key"] for e in raw}, {e["key"]: plain(e["title"]) for e in raw if e["k"] in medications.MED_KINDS}
            why = (seed, trace)
            whole_ = dict(lines)
            for x in lines if change[0] == "import" else ():   # (one that gets another name in place isn't of what stays with those set on with it)
                if x in now and (here := lines[x] & after.get(now[x][0], ((), frozenset()))[1]) and now[x][0] == was.get(x, now[x])[0]:
                    lines[x] = frozenset(k for k in lines[x] if k in here or names_.get(k, title[k]) == title[k])
            title.update({**names_, **title} if change[0] == "import" else names_)   # (the import's own word for one here counts from the next change on)
            there = {k for m in after.values() for k in m[1]}
            for key, m in meds.items():
                for k in m[1] - there:   # (or it's joined into another's)
                    if medications.med_key(mine_.get(k)) == key and (key not in after or m[1] & after[key][1]):
                        gone_as[k] = plain(mine_[k])
            for k in there:
                gone_as.pop(k, None)
            if bad and bad[0] in phone_undo.BY_MED:   # (one that can't be read itself stays where it is, unsaid)
                lines.pop(bad[:2], None)
            self.assertEqual([done(x) for x in then] if then is not None else said, said, why)
            for x, (at, rings, paused) in now.items():
                if x not in was or x not in lines :
                    continue
                at0, rang, held = was[x]
                of, m, m0 = lines[x], after.get(at), meds.get(at0)
                unseen = bad and (bad[0] == "edits" or bad[0] == "events" and ids.get(bad[1]) in {*of, *(m[1] if m else ()), *(m0[1] if m0 else ())})   # (nor say what becomes of it: whether it may remind counts)
                called = {k: gone_as[k] if k in gone_as and (medications.med_key(gone_as[k]) == at or gone_as[k] in {title[y] for y in of - {k}}) else title[k] for k in of}
                names = {*called.values()}
                records_, shown = (m[1], m[2] or m[1]) if m else (frozenset(), frozenset())
                its = at.startswith("own:") or bool(m and of & m[4] or {title.get(k) for k in (shown | m[4] if m else shown)} & {*names, *(title[k] for k in of)})
                at_ = lambda k: next((key for key, y in after.items() if k in y[1] | y[4]), medications.med_key(title[k]))   # noqa: E731
                here = {k: next((key for key, y in after.items() if k in y[1] | y[4]), medications.med_key(called[k])) for k in of}
                two = len(set(here.values())) > 1 and len(names) > 1 and len({title[k] for k in of}) > 1
                sure = its and (at.startswith("own:") or not m or bool(of & m[4] or {title.get(k) for k in shown | m[4]} & names)) and len({gone_as.get(k, title[k]) for k in of}) < 2   # (of the one name it has, whichever is asked)
                mine_said = {medications.med_key(n) for n in (*(y[0] for y in (m, m0) if y), *names, *under[x], *(title[k] for k in of))}
                came = [y for y in said if quoted(y) & mine_said]   # what's said that names it, in whichever strength
                if change[0] == "import" and not hurt and m0 and m0[2] and at0 in after and of & after[at0][2]:
                    self.assertEqual(at, at0, ("a file took it from a record that's still listed there", x, why))
                if rings and not (rang and at == at0 and m0 and m[1:3] == m0[1:3]):   # (what goes on as it was is none of the change's)
                    self.assertTrue(its and (not two or at.startswith("own:")), ("it reminds under another", x, at, sorted(of), why))
                again = False
                if rings and not rang:
                    again = change[0] in ("resumed", "changed") and x == change[1] or change[0] == "own stop" and at == change[1] or \
                        any(c == change or c[0] == change[0] == "hide" for c, had in stopped.get(x, ()) if had == records_ or bad or x in dim)
                    self.assertTrue(again, ("it woke", x, at, stopped.get(x), sorted(records_), why))
                    self.assertTrue(change[0] in ("resumed", "changed") or unseen or any("again" in y for y in came), ("it runs again, unsaid", x, why))
                if rang and not rings and not (unseen and not paused):
                    self.assertTrue(any(re.search(PAUSED, y) if paused else "stop" in y or "isn't among" in y for y in came), ("it stopped, unsaid", x, was[x], now[x], after.get(at), why))
                if paused and not held and rang and m and not bad:
                    lost = at != at0 and not any(k in y[1] for y in after.values() for k in of)   # (nothing's left of what it was set on, and it's under another name)
                    self.assertTrue(not sure or two or len({at_(k) for k in whole_[x]}) > 1 and len({title[k] for k in whole_[x]}) > 1 or lost or any(DOUBT.split(",")[0] in y for y in came), ("paused for nothing", x, at, why))
                left = {k for k in (m0[1] if m0 else ()) if any(k in y[1] for y in after.values())}
                whole = change[0] != "import" and left and left == records_ and all(named.get(change, {}).get(k, at) == at for k in left)
                if at != at0 and m and not whole and not unseen and not (not m[2] and records_ and (not m0 or not m0[2])):
                    self.assertTrue(any(medications.med_key(m[0]) in quoted(y) or "another medication of that name" in y for y in came), ("it changed place, unsaid", x, at0, at, why))
                if x[0] == "med_reminders" and held is False and (paused or rang and not rings):
                    stopped.setdefault(x, []).append((change, m0[1] if m0 else frozenset()))
                    if bad:   # (what its medication was of couldn't all be seen)
                        dim.add(x)
            title.update(names_)
            kept = {n for n in self.ALL.values() if (k := medications.med_key(n)) in meds and meds[k] == after.get(k) and not any(k in (was[x][0], now[x][0]) and (was[x] != now[x] or any(c == change for c, _ in stopped.get(x, ()))) for x in now if x in was)
                    and not any(k == at0 and rang for x, (at0, rang, _) in was.items() if x not in now)}   # (a line of its own went)
            for y in (y for y in said if not bad and not (hurt and "paused" in y)):   # (a name that's in none of what changed; one noted or stopped beside damage before is still in doubt)
                of = set(re.findall("“([^”]*)”", re.sub(f"^The schedules? “.*?(?={PAUSED})", "", y)))   # (without the paused lines' own words)
                self.assertFalse(DOUBT.split(",")[0] not in y and of and of <= kept, ("nothing of it changed", y, why))
            self.assertTrue(not re.search(PAUSED, " ".join(said)) or any(paused for *_, paused in now.values()), why)

        def asked(method, at, body=None):
            r = inside(method, at, body) if body is not None else inside(method, at)
            if r.status_code == 409:
                raise Refusal
            self.assertIn(r.status_code, (200, 201), (r.body, trace))
            return r.json()

        def edits_at(path=""):
            return f"/api/profiles/{pid}/edits{path}"

        def undo():
            iid = imports.pop(R.randrange(len(imports)))

            def act():
                with mode.database() as db:
                    then = [x["said"] for x in phone_undo.left(db, pid, iid)[0]]
                    r = history.undo(db, pid, iid, db.execute("SELECT * FROM users").fetchone())
                self.assertEqual(r["note"], phone_lines.joined(r.get("notes", ())))
                return [x for x in then if done(x)], [x["said"] for x in r.get("notes", ())]
            step(f"undo {iid}", ("undo", iid), act)

        def edited(k, action, **body):
            """The person's correction of record k."""
            with mode.database() as db:
                i = next(e["id"] for e in medications.raw(db, pid)["events"] if e["key"] == k)
            got = []

            def act():
                got[:] = [asked("POST", edits_at(), {"event": i, "action": action, **body})]
                return None, [x["said"] for x in got[0].get("notes", ())]
            step(f"{action} {k}", (action, k), act)
            return got[0]["id"]

        def back(action, k, eid):
            step(f"{action} {k} back", (action, k), lambda: (None, [x["said"] for x in asked("DELETE", edits_at(f"/{eid}")).get("notes", ())]))

        def shown():
            return sorted(k for m in self.state(pid)[0].values() for k in m[2])
        todo = ["import"] * R.choice((2, 3)) + ["line"] * 4 + [x for x in ("hide", "hide", "show", "own", "own", "mine", "stop", "resume", "resume") if R.random() < .5]
        R.shuffle(todo)
        for x in ("strength", "strength", "entry", "entry", "change", "change", "twice", "lines") if wide else ():
            if W.random() < .6:
                todo.insert(W.randrange(1, len(todo) + 1), x)
        for x in ("amend", "amend", "amend", "join", "join", "apart", "apart", "loose", "taken", "taken", "resume", "visit", "show") if again else ():
            if A.random() < .6:
                todo.insert(A.randrange(1, len(todo) + 1), x)
        steps, aim = [*todo, *(["resume"] if R.random() < .5 else [])], None
        for n, what in enumerate(steps):
            if what == "import":
                new = [record(10 + n, R.choice(self.NAMES), (date.today() - timedelta(days=R.randrange(1, 60))).isoformat(), "med")] if R.random() < .3 else []
                title.update({x["key"]: x["title"] for x in new})
                fixes = [edit("rename", x["id"], x, title=to) for x in R.sample([*base, *new], R.choice((1, 1, 2))) if (to := R.choice(self.NAMES)) != x["title"]]
                was, got = self.state(pid)[0], []

                def act():
                    iid, then = self.store(pid, new, fixes, True)
                    got.append(iid)
                    return None, [done(x) for x in then]
                step("import " + str([(x["key"], x["title"]) for x in new] + [(f["key"], f["value"]["title"]) for f in fixes]), ("import", n), act)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
                if len(imports) > 1 and R.random() < .2:
                    undo()
            elif what in ("amend", "join"):   # (again: records here that a file has otherwise by now, or has as one)
                with mode.database() as db:
                    raw = medications.raw(db, pid)
                here, changed, details = [e for e in raw["events"] if e["k"] in medications.MED_KINDS], [], {}
                new = [record(10 + n, A.choice(self.NAMES), (date.today() - timedelta(days=A.randrange(1, 60))).isoformat(), "med")] if A.random() < .3 else []
                if what == "join":
                    pairs = [*here, record(90, "Office visit")]
                    x, y = A.sample(pairs, 2) if len(pairs) > 1 else (None, None)
                    fixes = [{**edit("merge", 0, x, other=y["key"]), "key": x["key"]}] if x else []
                else:
                    fixes = [edit("rename", x["id"], x, title=to) for x in A.sample(base, 1) if (to := A.choice(self.NAMES)) != x["title"]] if A.random() < .3 else []
                    for e in A.sample(here, min(len(here), A.choice((1, 1, 2)))):
                        x = {**{k: e[k] for k in ("t", "k", "title", "sub", "key")}, "id": 1000 + e["id"]}
                        d = {**(raw["details"].get(str(e["id"])) or {"type": "med"}), "status": "Active"}
                        how = A.choice(("name", "name", "strength", "ended", "active", "day"))
                        x.update({"title": A.choice(self.NAMES)} if how == "name" else {"title": x["title"].replace("5 mg", "10 mg")} if how == "strength" else
                                 {"t": (date.today() - timedelta(days=A.randrange(1, 60))).isoformat() + "T10:00:00"} if how == "day" else {})
                        d.update({"status": "Completed", "end": (date.today() - timedelta(days=A.randrange(0, 9))).isoformat()} if how == "ended" else {})
                        changed.append(x)
                        details[str(x["id"])] = d
                    changed.append(record(200 + n, "Check-up", TODAY))   # (so it's the newer file)
                title.update({x["key"]: x["title"] for x in new})
                got = []

                def send():
                    iid, then = self.store(pid, [*new, *changed], fixes, True, details, again=bool(changed))
                    got.append(iid)
                    return None, [done(x) for x in then]
                was = self.state(pid)[0]
                step(f"{what} " + str([(x["key"], x["title"], x["t"][:10], (details.get(str(x["id"])) or {}).get("status")) for x in (*new, *changed)] + [(f["key"], f["value"].get("title") or f["other"]) for f in fixes]), ("import", n), send)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
            elif what in ("apart", "loose"):   # (a file's correction taken back by itself)
                mine_too = {*own.values(), *hidden.values()}
                if eids := [i for i, r in rows_of(pid, "edits").items() if i not in mine_too and r["action"] in (("merge",) if what == "apart" else ("rename",))]:
                    back(what, "", A.choice(eids))
            elif what == "visit":   # (hidden, it isn't joined with a medication's record any more, till it's shown)
                with mode.database() as db:
                    here = any(e["key"] == "f:90" for e in medications.raw(db, pid)["events"])
                if here and "f:90" not in hidden:
                    hidden["f:90"] = edited("f:90", "hide")
            elif what == "taken":   # (the person gives a record a name that another has, had or gets, and sets a line on it)
                called = {k: m[0] for m in self.state(pid)[0].values() for k in m[1]}
                brought, away = [k for k in shown() if k not in {x["key"] for x in base}], [x["title"] for x in base if x["key"] in called and called[x["key"]] != x["title"]]
                often = brought and away and A.random() < .7   # (an import's record, and what one that has another name by now came in as)
                if (k := A.choice(brought if often else shown() or [None])) and k not in own:
                    mine_[k] = A.choice(away if often else self.NAMES).replace("5 mg", A.choice(("5 mg", "10 mg")))
                    own[k] = edited(k, "rename", title=mine_[k])
                    aim = medications.med_key(mine_[k])
                    steps.insert(n + 1, "line")
            elif what in ("strength", "entry", "twice", "lines"):   # (wide: what else a file can bring that ends a schedule, or starts it)
                meds = self.state(pid)[0]
                if not (at := W.choice(sorted(k for k, m in meds.items() if m[2] and not k.startswith("own:")) or [None])):
                    continue
                new, details, more, day = [], {}, {}, lambda: (date.today() - timedelta(days=W.randrange(0, 20))).isoformat()
                if what in ("strength", "twice"):
                    name = W.choice(self.NAMES)
                    for i in range(1 + (what == "twice")):   # (listed on one day with two sets of directions)
                        new.append(record(100 + 2 * n + i, name.replace("5 mg", "10 mg"), day() if not i else new[0]["t"][:10], "med"))
                        title[new[-1]["key"]] = name   # (one medication, whatever the strength)
                        details[str(new[-1]["id"])] = {"type": "med", "instructions": f"{i + 1} a day", **({"status": "Active"} if what == "twice" else W.choice(({"status": "Active"}, {"status": "Stopped"}, {"status": "Stopped", "end": day()})))}
                elif what == "entry":
                    more["medEntries"] = [{"key": at, **W.choice(({"status": "On hold"}, {"status": "On hold", "stop": TODAY}, {"stop": day()}, {"hidden": True}, {"dose": "2 a day"}))}]
                else:   # (one of its own, turned off and on again there)
                    more["reminders"] = [{"med": at, "name": meds[at][0], "times": ["09:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "resumed": [[NEW, YESTERDAY]], "on": True}]
                got = []

                def bring():
                    iid, then = self.store(pid, new, (), True, details, **more)
                    got.append(iid)
                    return None, [done(x) for x in then]
                was = self.state(pid)[0]
                step(f"{what} {new or more}", ("import", n), bring)
                imports.append(got[0])
                stopped = {x: [(("undo", got[0]) if c == ("import", n) else c, had) for c, had in cs] for x, cs in stopped.items()}
                before, since = ({k: key for key, m in y.items() for k in m[1]} for y in (was, self.state(pid)[0]))
                named["undo", got[0]] = {k: key for k, key in before.items() if since.get(k) != key}
            elif what == "change" and (held := sorted(x for x, (key, *_) in self.state(pid)[1].items() if x in lines and x[0] == "med_reminders" and key in self.state(pid)[0] and self.state(pid)[0][key][2] and not any(self.state(pid)[0][key][3]))):
                x, (meds, _) = W.choice(held), self.state(pid)
                key = self.state(pid)[1][x][0]
                there = f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(key)}/schedule"
                ids = set(rows_of(pid, "med_reminders"))
                lines[x] = meds[key][2]
                under[x].add(meds[key][0])
                stopped.pop(x, None)

                def put():
                    line = next(y for y in asked("GET", there)["lines"] if y["id"] == x[1])
                    asked("PUT", f"{there}/{x[1]}", {**line, "times": [{"at": f"{W.randrange(24):02}:15", "amount": 1, "unit": "tablet"}]})
                    return None, []
                step(f"change {x[1]}", ("changed", x), put)
                for i in set(rows_of(pid, "med_reminders")) - ids:   # (the days before it, that have ended)
                    lines["med_reminders", i], under["med_reminders", i] = lines[x], {*under[x]}
            elif what == "mine" and not mine:
                asked("POST", f"/api/profiles/{pid}/medications/own", {"name": "Fictizole", "start": OLD})
                mine = next(k for k in self.state(pid)[0] if k.startswith("own:"))
            elif what == "stop" and mine:
                at = next(e["id"] for e in (dict(r) for r in rows_of(pid, "med_entries").values()) if json.loads(e["body"]).get("own"))
                for stop in (NEW, ""):
                    was = asked("GET", f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(mine)}")["own"]
                    step(f"stop {stop}", ("own stop", mine), lambda: (None, [x["said"] for x in asked("PUT", f"/api/profiles/{pid}/medications/own/{at}", {**was["fields"], "stop": stop, "was": was["was"]}).get("notes", ())]))
            elif what == "line" and (meds := {k: m for k, m in self.state(pid)[0].items() if m[2] or k == mine}):
                key = R.choice(sorted(meds, key=lambda k: (medications.is_own(k), meds[k][0], k))) if aim not in meds else aim   # (one's own has another key each time)
                aim, name = None, meds[key][0]
                body = {"med": key, "name": name, "times": ["08:00"], "days": list(med_reminders.DAYS), "from": OLD, "tz": "UTC", "amounts": [], "asneeded": False}
                with mode.database() as db, dbm.transaction(db):
                    ids = [db.execute(f"INSERT INTO {t}(profile_id, body, created_name, created) VALUES(?, ?, 'me', 1)", (pid, records._enc(b))).lastrowid for t, b in (
                        ("med_reminders", body), ("med_doses", {"med": key, "name": name, "t": f"{OLD}T08:00", "status": "taken"}),
                        ("journal", {"kind": "side_effect", "t": f"{OLD}T09:00", "title": "x", "med": name}))]
                lines.update({x: meds[key][2] for x in zip(("med_reminders", "med_doses", "journal"), ids)})
                under.update({x: {name} for x in zip(("med_reminders", "med_doses", "journal"), ids)})
                trace.append(["line", ids[0], key, sorted(meds[key][2])])
            elif what == "resume" and (held := sorted(x for x, (key, _, paused) in self.state(pid)[1].items() if paused and x in lines and key in self.state(pid)[0] and self.state(pid)[0][key][2])):
                x = R.choice(held)
                key = self.state(pid)[1][x][0]
                lines[x] = self.state(pid)[0][key][2]
                under[x].add(self.state(pid)[0][key][0])   # (the person's word that it belongs there)
                stopped.pop(x, None)
                step(f"resume {x[1]}", ("resumed", x), lambda: (asked("PATCH", f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(key)}/schedule/{x[1]}", {"paused": False}), (None, []))[1])
            elif what == "hide" and (k := R.choice(shown() or [None])):
                hidden[k] = edited(k, "hide")
            elif what == "show" and hidden:
                back("hide", k := R.choice(sorted(hidden)), hidden.pop(k))
            elif what == "own" and (k := R.choice(shown() or [None])) and k not in own:
                mine_[k] = R.choice(("Mine 57", "Mine 57", *self.NAMES))
                own[k] = edited(k, "rename", title=mine_[k])
                if R.random() < .4:
                    mine_.pop(k)
                    back("rename", k, own.pop(k))
        for k in sorted(hidden) if R.random() < .5 else ():
            back("hide", k, hidden.pop(k))
        while imports:
            undo()
        for k in sorted(hidden):
            back("hide", k, hidden.pop(k))

    def seeds(self, *more):
        first, _, last = os.environ.get("SEEDS", "").partition("-")
        return range(int(first), int(last)) if last else [*range(30), *more]

    def test_no_line_reminds_for_another_or_goes_unsaid(self):
        for seed in self.seeds(*self.WENT_WRONG):
            with self.subTest(seed=seed):
                self.walk(seed)

    def test_nor_by_what_else_a_file_brings(self):
        """Another strength that stopped, two sets of directions, a change of the person's own (on hold, stopped, hidden) and lines of its own; and the
        lines here changed, the days before kept. Without damage and beside a damaged row."""
        for seed in self.seeds(58):
            with self.subTest(seed=seed):
                self.walk(seed, wide=True)
                self.walk(seed, wide=True, hurt=True)

    def test_nor_by_records_that_a_file_changes_or_joins(self):
        """Records here that a newer file has under another name, day or strength, or as ended, or joined with another's or a visit's; a file's correction
        taken back by itself; a name of another's that the person gives. Without damage and beside a damaged row."""
        for seed in self.seeds(*self.AGAIN):
            with self.subTest(seed=seed):
                self.walk(seed, again=True)
                self.walk(seed, again=True, hurt=True)

    def test_nor_beside_a_damaged_row(self):
        for seed in self.seeds(*self.HURT):
            with self.subTest(seed=seed):
                self.walk(seed, hurt=True)


class Refusal(Exception):
    """The app says that what's damaged is in the way."""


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
                    db.execute("UPDATE events SET body=? WHERE import_id=?", (crypto.enc("[1"), iid))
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
        """No room for the watch data left, a file: before the undo is saved it's refused in words, with all as before; once it's
        saved it's answered as done, and the next start tidies up what it couldn't."""
        def health(day):
            return {"export.xml": f'<?xml version="1.0"?>\n<!DOCTYPE HealthData>\n<HealthData locale="en_US">\n <Record type="HKQuantityTypeIdentifierStepCount" unit="count" '
                                  f'value="900" sourceName="Test Phone" startDate="{day} 08:00:00 -0500" endDate="{day} 08:10:00 -0500"/>\n</HealthData>\n'.encode()}
        real = crypto.write_file
        for fails in (1, 2):
            with self.subTest(fails):
                pid, writes = new_profile(), []
                self.added(pid, health("2026-05-01"))
                iid, before = self.added(pid, health("2026-05-02")), everything(pid)

                def full(path, data):
                    writes.append(path)
                    if len(writes) == fails:
                        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), path)
                    return real(path, data)
                with mock.patch.object(crypto, "write_file", full):   # weakened: the real one, but for one write on a full phone
                    r = undone(pid, iid)
                self.assertEqual(len(writes), fails)
                if fails == 1:
                    self.assertEqual((r.status_code, r.json()), (507, {"detail": phone_backup.FULL_SAID}))
                    self.assertEqual(everything(pid), before)
                    self.undo(pid, iid)
                else:
                    self.assertEqual((r.status_code, r.json()["state"]), (200, "undone"), r.body)
                with mode.database() as db:
                    days = lambda: [d for m in watch_store.load(db, pid)["metrics"] for d, _ in m["pts"]]   # noqa: E731
                    aside = lambda: [n for n in os.listdir(watch_store.imports_dir(pid)) if n.startswith(watch_store.UNDOING)]   # noqa: E731
                    self.assertEqual((days(), len(aside())), (["2026-05-01"], fails - 1))
                    waves = watch_store.waves_dir(pid)   # a recording only the undone import had
                    os.makedirs(waves, exist_ok=True)
                    with open(os.path.join(waves, "0" * 16 + ".json.gz"), "wb"):
                        pass
                    watch_store.migrate(db)
                    self.assertEqual((days(), aside(), len(os.listdir(waves))), (["2026-05-01"], [], 2 - fails), "made again at a start")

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
                "files": [], "file_count": 0, "counts": {}, "removal": False, "watch": False, "lab_matches": 0, "file": None}
        for t, column, one, what in (("imports", "name", own, {"name": None}), ("jobs", "summary", own, {"range": None, "file": None}), ("uploads", "manifest", own, {"files": [], "file_count": 0}),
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
                    self.assertRegex(said, "^The schedule “[^”]*” is paused until you resume it. Some of your records can't be read, so .* belongs under “Quillapril 5 mg”. Check it.")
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
