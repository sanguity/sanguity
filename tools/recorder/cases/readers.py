"""made/readers: something for every reader of the records, made through the server's own functions. Two accounts, the
owner with their own lab units and an editor in another time zone; three imports (a C-CDA; a made-up summary with
appointments, two upcoming and one past with its visit, a result in two units, costs, problems, documents; a FHIR
bundle after the editor joined); a journal entry with a photo, a follow-up, a medication, an insurance card, About this
person; a visit prep for an upcoming appointment and one for the past one, with an Only me item of each account's;
a share link, document rules (one gives a From to one of two documents), and scanned text with accents (kept as ocr
reads it, with what recognition would have said in place of running it). And something for each way the readers can go: more flagged results, imports, results
since the last visit and journal entries than a list holds, results in words, one judged by a range from Settings and
one dated ahead, a renamed lab, a typed strength, schedules with doses logged for today, a second profile with Start on
Household on, and prep references whose record is gone, moved or in words, a carried item and an appointment whose
import was undone."""
import datetime, os, struct, types, zlib

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it
REQUEST = types.SimpleNamespace(client=types.SimpleNamespace(host="192.0.2.7"))
SCANNED = ("Made-up Eye Clinic\nVisit note\nDate: 2026-10-05\nSeen at Maple Grove Clinic\nR\u00e9sum\u00e9 of the visit, "
           "na\u00efve fa\u00e7ade, Zo\u00eb \u0141\u00f3d\u017a. Made-up pharmacy receipt and a made-up page.")
ONE = {"amount": 1, "unit": "tablet"}
TESTS = 60   # flagged results: more than What's new or a prep's candidates list
NOTES = 55   # journal entries since the last visit: more than a prep's candidates list
IMPORTS = 20   # small imports: with the others, more than What's new lists


def cases(fixtures):
    folders = [os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd"),
               os.path.join(fixtures, "importers", "fhir", "bundle")]
    return [Case("made/readers", "UTC", AT, _load(*folders))]


def _png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x80\x00")) + chunk(b"IEND", b""))


def _records():
    """One import's records, as the data.json shape."""
    def event(n, k, t, title):
        return {"id": n, "k": k, "t": t, "title": title, "key": f"readers:{n}"}

    def series(n, unit, values, low, high):
        return {"name": "Glucose", "unit": unit, "panel": "Made panel", "key": f"readers:glucose-{n}",
                "pts": [[t, v, low, high, "", "", ""] for t, v in values]}

    def upcoming(n, t, title):
        return {"key": f"readers:appt-{n}", "t": t, "title": title, "who": "Dr. Made", "where": "Made Eye Clinic"}
    return {
        "events": [event(1, "visit", "2026-11-10T09:00:00", "Made-up eye visit"),
                   event(2, "procedure", "2026-09-02T10:00:00", "Made-up procedure"),
                   event(3, "claim", "2026-10-01T09:00:00", "Made-up claim"),
                   event(4, "document", "2026-10-06T09:00:00", "Made-up scan"),
                   event(5, "document", "2026-10-07T09:00:00", "Made-up letter")],
        "details": {"1": {"who": "Dr. Made", "where": "Made Eye Clinic"}, "4": {"type": "file", "url": "readers/scan.png"},
                    "5": {"type": "file", "url": "readers/letter.png"}},
        "labs": [series(1, "mg/dL", [("2026-09-01T03:00:00Z", 90), ("2026-10-20T09:00:00", 130), ("2026-11-12T09:00:00", 101)], 70, 99),
                 series(2, "mmol/L", [("2026-11-01T09:00:00", 5.2)], 3.9, 5.5)],
        "costs": [{"id": 3, "d": "2026-10-01", "title": "Made-up claim", "prov": "Made Clinic", "billed": 200,
                   "paid": 150, "owe": 50}],
        "problems": [{"name": "Type 2 diabetes mellitus", "status": "active"}],
        "upcoming": [upcoming(1, "2026-11-10T09:00:00", "Made-up eye visit"),
                     upcoming(2, "2026-12-01T09:30:00", "Made-up check-up"),
                     upcoming(3, "2027-01-12T15:00:00", "Made-up eye exam")]}


def _series(name, unit, key, points=(), low=None, high=None, **more):
    return {"name": name, "unit": unit, "panel": "Made panel", "key": key,
            "pts": [[t, v, low, high, "", "", ""] for t, v in points], **more}


def _many():
    """One import: flagged numbers (one late enough in the day to be another day in Auckland, one dated ahead), one
    flagged by the range Settings gives it, a result in words its report flags and one whose report expects other
    words."""
    labs = [_series(f"Made-up test {n}", "mg/L", f"readers:test-{n}",
                    [("2026-11-12T20:00:00Z" if n == 1 else "2026-11-12T09:00:00", 9)], 1, 2) for n in range(1, TESTS + 1)]
    labs[2]["pts"].append(["2027-05-01T09:00:00", 9, 1, 2, "", "", ""])
    labs += [_series("Made-up settings test", "mg/L", "readers:settings", [("2026-11-14T09:00:00", 9)]),
             _series("Made-up culture", "", "readers:culture", txt=[["2026-11-14T09:00:00", "Growth"]]),
             _series("Made-up screen", "", "readers:screen", txt=[["2026-11-14T09:00:00", "Detected"]])]
    return {"events": [{"id": 1, "k": "procedure", "t": "2026-11-14T09:00:00", "title": "Made-up lab report",
                        "key": "readers:report"}],
            "details": {"1": {"rows": [["Made-up culture", "Growth", "", "No growth", "A"],
                                       ["Made-up screen", "Detected", "", "Not detected", ""]]}},
            "labs": labs, "costs": []}


def _passing():
    """An import that is undone once a prep points at what it brought."""
    return {"events": [], "details": {}, "costs": [],
            "labs": [_series("Made-up passing test", "mg/L", "readers:passing", [("2026-11-13T09:00:00", 3)])],
            "upcoming": [{"key": "readers:appt-4", "t": "2026-12-20T10:00:00", "title": "Made-up cancelled visit",
                          "who": "Dr. Made", "where": "Made Eye Clinic"}]}


def _import(db, pid, data):
    from server import db as dbm, records
    with dbm.transaction(db):
        return records.store(db, pid, data, "upload")


def _store(db, pid, data):
    from server import config, db as dbm, profiles, records
    top = os.path.join(config.RECORDS_DIR, "readers")
    os.makedirs(top, exist_ok=True)
    for name in ("scan.png", "letter.png"):
        with open(os.path.join(top, name), "wb") as f:
            f.write(_png())
    with dbm.transaction(db):
        made, _ = profiles.index_documents(db, pid, data["details"],
                                           lambda url: os.path.join(config.RECORDS_DIR, *url.split("/")))
        profiles.link_documents(db, records.store(db, pid, data, "upload"), made)
    return sorted(made)


def _read_text(db, documents):
    """Each document's text as ocr.read_one keeps it, what recognition would have said in place of running it."""
    from server import crypto, ocr
    read = ocr.read
    ocr.read = lambda path, ext, codes: {"state": "found", "source": "ocr", "text": SCANNED, "pages": 1, "read": 1,
                                         "capped": None}
    try:
        for doc in documents:
            d = db.execute("SELECT id, path, ext FROM documents WHERE id=?", (doc,)).fetchone()
            ocr.read_one(db, d["id"], crypto.dec(d["path"]), d["ext"])
    finally:
        ocr.read = read


def _people(db, pid, uid):
    """The owner with their own units; -> the owner and an editor in another time zone, added as Sharing adds one."""
    from server import accounts, db as dbm, main, settings
    owner = {"id": uid, "username": WHO}
    editor = {"id": accounts.create(db, "editor", password="quiet meadow copper finch")[0], "username": "editor"}
    main.share(pid, main.MemberIn(username="editor", role="editor"), REQUEST, owner, db)
    with dbm.transaction(db):
        settings.put(db, "units", settings.unit_prefs({"lab": "si"}), uid=uid, by=uid)
        settings.put(db, "dates.timeZone", "Pacific/Auckland", uid=editor["id"], by=editor["id"])
    return owner, editor


def _own_lists(db, pid, owner):
    """Journal entries (one with a photo), a follow-up, medications, an insurance card, About this person, and Settings'
    own name for a lab and range for another."""
    from server import (clock, db as dbm, followups, insurance, journal, journal_photos, medications, routes_person,
                        settings)
    with dbm.transaction(db):
        photo = journal_photos.add(db, pid, owner["id"], _png())
        entry = journal.add(db, pid, owner, journal.check(db, pid, {
            "kind": "symptom", "t": "2026-11-12T09:00", "title": "Made-up headache", "severity": 2,
            "photos": [{"id": photo["id"], "alt": "A green square", "spot": "Left arm"}]}))
        for n in range(NOTES):
            journal.add(db, pid, owner, journal.check(db, pid, {
                "kind": "note", "t": f"2026-11-{11 + n % 4}T08:{n:02d}", "title": f"Made-up note {n}", "note": "Made up"}))
        passing = journal.add(db, pid, owner, journal.check(db, pid, {
            "kind": "note", "t": "2026-11-13T12:00", "title": "Made-up passing note", "note": "Made up"}))
        followup = followups.add(db, pid, owner, followups.check(
            {"text": "Ask about the made-up result", "due": "2026-11-20"}, clock.today()))
        meds = [medications.add_own(db, pid, owner, medications.check(
            {"name": name, "start": "2026-09-01", **more}, True))
                for name, more in (("Examplol", {"strength": "10 mg"}), ("Sampletin", {}))]
        plan = insurance.add(db, pid, owner, insurance.check({"name": "Made Plan", "member": "M1"}))
        insurance.set_photo(db, pid, plan, "front", _png(), owner)
        routes_person.apply(db, owner, pid, lambda have: {
            "birthDate": "1980-02-29", "sex": "female", "heights": [{"date": "2026-01-05", "cm": 168}]}, REQUEST)
        settings.put(db, "labNicknames", {"Glucose": "Made sugar"}, pid=pid, by=owner["id"])
        settings.put(db, "ranges.overrides", [{"lab": "Made-up settings test", "unit": "mg/L", "high": 5}], pid=pid,
                     by=owner["id"])
    _doses(db, pid, owner, *(medications.get(db, pid, m)["key"] for m in meds))
    return tuple(x if isinstance(x, int) else x["id"] for x in (entry, passing, followup))


def _doses(db, pid, owner, scheduled, needed):
    """A medication at a time of day and one As needed, with today's doses: at the time, well after it, and of the
    other."""
    from server import clock, db as dbm, med_log, med_reminders
    lines = [med_reminders.check(db, pid, scheduled, ["08:00"], list(med_reminders.DAYS), "2026-10-01", None, "",
                                 amounts=[ONE]),
             med_reminders.check(db, pid, needed, [], list(med_reminders.DAYS), "2026-10-01", None, "",
                                 asneeded=True, dose=ONE)]
    doses = [med_log.check(db, pid, scheduled, "2026-11-15T08:05", "taken", amount=ONE, slot="08:00",
                           today=clock.today()),
             med_log.check(db, pid, scheduled, "2026-11-15T11:45", "taken", amount=ONE, today=clock.today()),
             med_log.check(db, pid, needed, "2026-11-15T09:00", "taken", amount=ONE, asneeded=True, today=clock.today())]
    with dbm.transaction(db):
        for line in lines:
            med_reminders.add(db, pid, owner, line)
        for dose in doses:
            med_log.add(db, pid, owner, dose)


def _household(db, uid):
    """A second profile of the owner's, and Start on Household on."""
    from server import db as dbm, profiles, settings
    profiles.create_profile(db, "Second Fictional", uid)
    with dbm.transaction(db):
        settings.put(db, "household.start", True, uid=uid, by=uid)


def _preps(db, pid, owner, editor, entry, passing, followup):
    """A prep for the next appointment, with a shared item, each account's Only me item and references of every kind
    and state; one for the past appointment, made the week before it, with an item carried on; and one for an
    appointment the records then no longer have."""
    from server import db as dbm, journal, records, summary, visitprep
    today = summary.today(db, owner["id"])
    data = records.assemble(db, pid)
    ahead = {u["title"]: visitprep.ident(u) for u in data["upcoming"]}
    with dbm.transaction(db):
        past = visitprep.make(db, pid, owner, ahead["Made-up eye visit"], datetime.date(2026, 11, 1))[0]
        prep = visitprep.make(db, pid, owner, ahead["Made-up check-up"], today)[0]
        visitprep.make(db, pid, owner, ahead["Made-up cancelled visit"], today)

    def add(who, where, fields, private=False, stored=None):
        item = visitprep.check_item(db, pid, who["id"], fields)
        if stored:   # as it is kept once the result's date was fixed and the fix taken back
            item["ref"] = stored
        with dbm.transaction(db):
            return visitprep.add_item(db, pid, who, where, item, private, today=today)

    def result(name, unit, d, **more):
        return {"kind": "result", "ref": {"name": name, "unit": unit, "d": d, **more}}
    add(owner, prep, {"kind": "question", "text": "A made-up question for both"})
    add(owner, prep, {"kind": "question", "text": "A made-up question for the owner alone"}, True)
    add(editor, prep, {"kind": "question", "text": "A made-up question for the editor alone"}, True)
    add(owner, prep, {"kind": "note", "text": "A made-up note"})
    add(owner, prep, {"kind": "journal", "ref": {"id": entry}})
    add(owner, prep, {"kind": "journal", "ref": {"id": passing}})
    add(owner, prep, {"kind": "followup", "ref": {"id": followup}})
    add(owner, prep, result("Made-up culture", "", "2026-11-14", words=True))
    add(owner, prep, result("Made-up test 1", "mg/L", "2026-11-12"))
    add(owner, prep, result("Made-up passing test", "mg/L", "2026-11-13"))
    add(owner, prep, result("Made-up test 2", "mg/L", "2026-11-12"),
        stored={"name": "Made-up test 2", "unit": "mg/L", "d": "2026-11-01", "was": "2026-11-12"})
    add(owner, past, {"kind": "question", "text": "A made-up question for the past visit", "state": "not_asked"})
    add(owner, None, {"kind": "note", "text": "A made-up general note"})
    mine = [(r, b) for r, b in visitprep._items(db, pid, owner["id"]) if r["prep_id"] == past]
    with dbm.transaction(db):
        visitprep.carry(db, pid, owner, mine, prep, today)
        journal.remove(db, pid, passing)


def _load(first, last):
    def load(run):
        from server import db as dbm, docrules, history, latest_seen, share_links
        db, pid, uid = run.db, run.pid, run.uid

        def saved(job):
            if job["state"] != "done":
                raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
        saved(run.upload(first))
        latest_seen.leave(db, uid, pid, db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0])
        documents = _store(db, pid, _records())
        _read_text(db, documents)
        owner, editor = _people(db, pid, uid)
        saved(run.upload(last))
        _import(db, pid, _many())
        for n in range(IMPORTS):
            _import(db, pid, {"events": [{"id": 1, "k": "visit", "t": f"2026-06-{n + 1:02d}T09:00:00",
                                          "title": f"Made-up visit {n}", "key": f"readers:small-{n}"}],
                              "details": {}, "labs": [], "costs": []})
        listed = _own_lists(db, pid, owner)
        _household(db, uid)
        passing = _import(db, pid, _passing())
        _preps(db, pid, owner, editor, *listed)
        history.undo(db, pid, passing, owner, REQUEST.client.host)
        name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
        label, scope = share_links.clean("For a made-up doctor", ["visits", "results", "medications", "insurance"], [],
                                         None, None, 48, None, name)
        with dbm.transaction(db):
            share_links.create(db, pid, owner, label, scope, 48, True)
            docrules.make(db, pid, {"words": "made-up", "kind": "other"}, uid)
            docrules.make(db, pid, {"words": "letter", "field": "name", "from": "Maple Grove Clinic"}, uid)
    return load
