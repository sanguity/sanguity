"""A made-up person's own data, made through the server's own functions, for the tables no upload fills: everything a
list with a version holds (own medication, schedule, dose, supply, plan year, bill, insurance with a card photo,
relative, follow-up, records request, appeal, visit prep with a shared and an Only me item), a journal entry with a
photo, changes to the records and a Costs mark by a member removed afterwards, lab matches, a unit choice, a document
tag, catalogue entry, link and rule, settings, a receiver's watch file with an ECG and cycle records beside it, and an
HTML document with its picture outside the profile's folder."""
import datetime, os, struct, zlib

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it


def cases(fixtures):
    return [Case("made/person", "UTC", AT, _load(os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd")))]


def _png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def _event(n, k, t, title):
    return {"id": n, "k": k, "t": t, "title": title, "key": f"made:{n}"}


def _series(key, name, value, unit="mg/dL"):
    return {"name": name, "unit": unit, "panel": "Made panel", "key": key,
            "pts": [["2026-10-01T09:00:00", value, 70, 99, "", "", ""]]}


def _records():
    """Two imports' records, as the data.json shape: the second has one result the first has too."""
    first = {
        "events": [_event(1, "visit", "2026-10-01T09:00:00", "Made-up visit"),
                   _event(2, "visit", "2026-10-01T10:00:00", "Made-up visit, again"),
                   _event(3, "message", "2026-10-02T09:00:00", "A made-up message"),
                   _event(4, "contact", "2026-10-03T09:00:00", "A made-up call"),
                   _event(5, "claim", "2026-10-01T09:00:00", "Made-up claim"),
                   _event(6, "document", "2026-10-04T09:00:00", "A made-up letter")],
        "details": {"6": {"type": "file", "url": "made/letter.html"}},
        "labs": [_series("made:glucose", "Glucose", 90), _series("made:sugar", "Sugar", 91)],
        "costs": [{"id": 5, "d": "2026-10-01", "billed": 200, "paid": 150, "owe": 50, "ded": 50,
                   "provider": "Made Clinic"}],
        "outOfPocket": {"payments": [{"d": "2026-10-08", "amount": 50, "payee": "Made Clinic", "key": "manual:made-1"}]},
        "upcoming": [{"key": "made:next", "t": "2026-12-01T09:00:00", "title": "Made-up check-up", "who": "Dr. Made",
                      "where": "Made Clinic"}]}
    second = {"events": [], "details": {}, "labs": [_series("made:glucose", "Glucose", 90)], "costs": []}
    return first, second


def _load(folder):
    def load(run):
        job = run.upload(folder)
        if job["state"] != "done":
            raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
        db, pid = run.db, run.pid
        who = {"id": run.uid, "username": WHO}
        files = _document(db, pid)
        helper = _helper(db, pid)
        _lists(db, pid, who)
        _decisions(db, pid, who, helper)
        _documents(db, pid, who, files)
        _settings(db, pid, run.uid)
        _phone(db, pid, run.uid)
        from server import accounts, db as dbm
        with dbm.transaction(db):   # as the app's Sharing removes someone
            db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (helper["id"], pid))
            accounts.end_lost_access(db)
    return load


def _document(db, pid):
    """The two imports of _records, the first with an HTML document under records/, as the setup build keeps one; -> that
    document's id."""
    from server import config, db as dbm, profiles, records
    top = os.path.join(config.RECORDS_DIR, "made")
    os.makedirs(top, exist_ok=True)
    with open(os.path.join(top, "picture.png"), "wb") as f:
        f.write(_png())
    with open(os.path.join(top, "letter.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write('<!doctype html><p>A made-up letter.</p><img src="picture.png">\n')
    first, second = _records()
    with dbm.transaction(db):
        made, _ = profiles.index_documents(db, pid, first["details"],
                                           lambda url: os.path.join(config.RECORDS_DIR, *url.split("/")))
        profiles.link_documents(db, records.store(db, pid, first, "upload"), made)
        records.store(db, pid, second, "upload")
    return sorted(made)[0]


def _helper(db, pid):
    """Another account, a member until the end."""
    from server import accounts, db as dbm
    uid = accounts.create(db, "helper", password="quiet meadow copper finch")[0]
    with dbm.transaction(db):
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'editor')", (uid, pid))
    return {"id": uid, "username": "helper"}


def _event_id(db, pid, key):
    from server import records
    return next(e["id"] for e in records.assemble(db, pid, raw=True)["events"] if e.get("key") == key)


def _lists(db, pid, who):
    """A row in everything that is listed with a version, and the journal."""
    from server import (appeals, clock, costplan, db as dbm, family, followups, insurance, journal, journal_photos,
                        med_log, med_reminders, med_supply, medications, rec_requests, visitprep)
    today = clock.today()
    one = {"amount": 1, "unit": "tablet"}
    with dbm.transaction(db):
        eid = medications.add_own(db, pid, who, medications.check({"name": "Examplol", "start": "2026-09-01"}, True))
    med = medications.get(db, pid, eid)["key"]
    line = med_reminders.check(db, pid, med, ["08:00"], list(med_reminders.DAYS), "2026-10-01", None, "",
                               amounts=[one])
    dose = med_log.check(db, pid, med, "2026-11-14T08:00", "taken", amount=one, slot="08:00")
    count = med_supply.with_count(None, med, "Examplol", {"day": "2026-11-01", "amount": 60, "unit": "tablet"}, today)
    with dbm.transaction(db):
        med_reminders.add(db, pid, who, line)
        med_log.add(db, pid, who, dose)
        med_supply.put(db, pid, who, med_supply.clean({**count, "remind": True, "lead": 7}))
        costplan.save_plan(db, pid, who, {"start": "2026-01-01", "deductible": 500, "oop": 3000})
        bill = costplan.save_bill(db, pid, who, costplan.check_bill(
            {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50, "due": "2026-11-30"}))
        plan = insurance.add(db, pid, who, insurance.check({"name": "Made Plan", "member": "M1"}))
        insurance.set_photo(db, pid, plan, "front", _png(), who)
        family.add_own(db, pid, who, family.check({"relation": "mother", "conditions": [{"name": "Made-up condition"}]}))
        followups.add(db, pid, who, followups.check({"text": "Ask about the made-up result", "due": "2026-12-01"}, today))
        rec_requests.add(db, pid, who, rec_requests.check({"to": "Made Clinic", "sent": "2026-11-01"}, today))
        appeals.add(db, pid, who, appeals.check({"of": "bill", "bill": bill, "denied": "2026-11-02"}))
        prep = visitprep.make(db, pid, who, visitprep.ident(_records()[0]["upcoming"][0]), today)[0]
    for text, private in (("A shared question", False), ("A question for me only", True)):
        item = visitprep.check_item(db, pid, who["id"], {"kind": "question", "text": text})
        with dbm.transaction(db):
            visitprep.add_item(db, pid, who, prep, item, private, today=today)
    with dbm.transaction(db):
        photo = journal_photos.add(db, pid, who["id"], _png())
        entry = journal.check(db, pid, {"kind": "symptom", "t": "2026-11-10T09:00", "title": "Made-up rash",
                                        "severity": 3, "photos": [{"id": photo["id"], "alt": "A red square",
                                                                   "spot": "Left arm"}]})
        journal.add(db, pid, who, entry)


def _decisions(db, pid, who, helper):
    """What people decided about the records: the helper's edits, same result and Costs mark; lab matches and a unit."""
    from server import crossmatch, csvmap, db as dbm, edits, labmap, lookmarks, oop, records, unitchoices
    visit, again = _event_id(db, pid, "made:1"), _event_id(db, pid, "made:2")
    message, call = _event_id(db, pid, "made:3"), _event_id(db, pid, "made:4")
    with dbm.transaction(db):
        edits.add(db, pid, helper["id"], "merge", visit, other_id=again)
        edits.add(db, pid, helper["id"], "hide", message)
        edits.add(db, pid, helper["id"], "rename", visit, title="A renamed visit")
        edits.add_batch(db, pid, helper["id"], "kind", call, k="visit", rule=True)
    shared = [s for s in records.assemble(db, pid, raw=True)["labs"] if s.get("key") == "made:glucose"]
    (a, p), (b, q) = [(s, s["pts"][0]) for s in shared]
    keys = crossmatch.keys_for(crossmatch.point_key(a, p), a["imp"], crossmatch.point_key(b, q), b["imp"])
    with dbm.transaction(db):
        crossmatch.decide(db, pid, helper["id"], *keys, True, [crossmatch.describe(a, p), crossmatch.describe(b, q)])
        oop.set_mark(db, pid, helper["id"], "manual:made-1", claim="")
        labmap.set_matches(db, pid, labmap.charted_as(db, pid, "Sugar"), "Glucose", who)
        unitchoices.write(db, pid, who, "Glucose", None, "mg/dL", unitchoices.CHOICES[0], "mmol/L")
        lookmarks.write(db, pid, helper, "date_ok", [("event", "made:1", None)],
                        {"title": "Made-up visit", "t": "2026-10-01", "why": "ahead", "label": "Sanguity data file"})
        csvmap.remember(db, pid, who, ["Drawn", "Analyte", "Reading"], {0: "date", 1: "test", 2: "value"}, None)


def _documents(db, pid, who, doc):
    from server import db as dbm, doccat, docrules, edits
    key = edits.key_of(doccat.first_event(db, pid, doc))
    ref = doccat.ref_of(db, pid, {"type": "event", "id": _event_id(db, pid, "made:1")})
    with dbm.transaction(db):
        tag = doccat.make_tag(db, pid, "Made-up tag", 3)
        doccat.put(db, pid, key, doccat.clean({"kind": "other", "tags": [tag["id"]]}, {tag["id"]}), who["id"])
        doccat.link(db, pid, key, ref, who["id"], False)
        docrules.make(db, pid, {"words": "made-up", "tags": [tag["id"]]}, who["id"])


def _settings(db, pid, uid):
    from server import db as dbm, settings
    with dbm.transaction(db):
        settings.put(db, "overview.keyLabs", ["Glucose"], pid=pid, by=uid)   # sealed
        settings.put(db, "dates.timeZone", "Europe/London", uid=uid, by=uid)
        settings.put(db, "household.left", None, uid=uid, by=uid)   # a stored null


def _phone(db, pid, uid):
    """A phone receiver's summary with a recording, the recording's samples and cycle.json beside it, and a deletion of
    cycle records asked for."""
    import json
    from server import crypto, cycle_tracking, db as dbm, ecg, watch_keys
    with dbm.transaction(db):
        watch_keys.rotate(db, pid, uid)
        cycle_tracking.turn(db, pid, True, uid)
        cycle_tracking.delete_all(db, pid, uid)
    watch = db.execute("SELECT watch_file FROM profiles WHERE id=?", (pid,)).fetchone()[0]
    name = "0123456789abcdef"
    summary = {"updated": "2026-11-15T00:00:00+00:00", "tz": "UTC", "last_payload": None,
               "metrics": [{"key": "steps", "name": "Steps", "unit": "steps", "group": "Activity",
                            "pts": [["2026-11-14", 4000]]}],
               "exercise": [], "ecg": [{"key": f"ecg:{name}", "type": "ecg", "start": "2026-11-14T09:00:00+00:00"}]}
    wave = {"hz": 512, "unit": "µV", "samples": [0, 12, -7, 3]}
    cycle = {"on": True, "updated": "2026-11-15T00:00:00+00:00",
             "records": [{"kind": "flow", "day": "2026-11-01", "value": "light"}]}
    os.makedirs(os.path.join(os.path.dirname(watch), "ecg"), exist_ok=True)
    crypto.write_file(watch, json.dumps(summary).encode())
    crypto.write_file(os.path.join(os.path.dirname(watch), "ecg", name + ".json.gz"), ecg.pack(wave))
    crypto.write_file(cycle_tracking.path(db, pid), json.dumps(cycle).encode())
