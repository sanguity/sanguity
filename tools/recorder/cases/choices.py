"""Made-up profiles for what can be chosen at an export, made through the server's own functions:

made/choices: something for every part a FHIR export can leave out (uploads of records, claims, ECGs and home readings,
  a relative typed in, About this person), a made-up FHIR file (conditions, a day of results), an export of Sanguity's
  uploaded and not imported (with its maker's Only me items), a payments file still waiting for its choice, documents (an HTML page with
  its picture and one with a picture no zip may name, two named alike but for a letter's case), two upcoming
  appointments, payments in two tax years that start in April, one twice over and one a premium, a result hidden by
  hand, a unit said to be another's, the reader's own units, an editor added as Sharing adds one, in another time zone,
  with a question only they see beside the owner's, and a saved emergency card with a QR code.
made/cycle: cycle tracking on, nothing owed to be deleted, an Apple Health export with cycle records and what else is
  private, and an export of Sanguity's with its cycle records.
made/cycle-off: the same health export, with tracking turned off and nothing deleted yet.

What a route does is done by the route's own function, with a request that says only where it came from."""
import datetime, json, os, struct, types, zlib

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it
UPLOADS = (("importers", "carespace", "full"), ("importers", "fhir", "bundle"),
           ("importers", "epic-mychart", "willowbrook-export"), ("importers", "bcbs", "member-export"),
           ("importers", "apple-health", "ecg"), ("apple_health",))
REQUEST = types.SimpleNamespace(client=types.SimpleNamespace(host="192.0.2.7"))


def cases(fixtures):
    folders = [os.path.join(fixtures, *parts) for parts in UPLOADS]
    waiting = os.path.join(fixtures, "payments-choose", "actual-budget.csv")
    return [Case("made/choices", "UTC", AT, _choices(folders, waiting)), Case("made/cycle", "UTC", AT, _cycle(off=False)),
            Case("made/cycle-off", "UTC", AT, _cycle(off=True))]


def _saved(job):
    if job["state"] != "done":
        raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")


def _write(folder, files):
    """A folder of made-up files, {path: text, bytes or JSON}, under the case's own scratch folder."""
    top = os.path.join(os.environ["TMPDIR"], folder)
    for rel, data in files.items():
        path = os.path.join(top, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not isinstance(data, (bytes, str)):
            data = json.dumps(data)
        with open(path, "wb") as f:
            f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return top


def _upload(run, source):
    """An upload saved, and then kept as routes_uploads keeps one that's finished: an Apple Health export without what
    isn't to be kept, an export of Sanguity's without its activity log (and its cycle records while tracking is off)."""
    from server import cycle_tracking, export
    _saved(run.upload(source))
    last = run.db.execute("SELECT MAX(id) FROM uploads WHERE profile_id=?", (run.pid,)).fetchone()[0]
    cycle_tracking.strip_uploads(run.db, run.pid, last, on=cycle_tracking.is_on(run.db, run.pid))
    export.strip_uploads(run.db, run.pid, last)


def _keep(run, folder):
    """A folder uploaded and kept as routes_uploads keeps it, not imported: its files are the profile's uploads."""
    from server import cycle_tracking, export, uploads
    db, pid = run.db, run.pid
    upload = uploads.create(db, pid, run.uid)
    for path in sorted(os.path.join(at, name) for at, _, names in os.walk(folder) for name in names):
        with open(path, "rb") as f:
            uploads.add_file(db, pid, upload, os.path.relpath(path, folder).replace(os.sep, "/"), f)
    uploads.finish(db, pid, upload)
    cycle_tracking.strip_uploads(db, pid, upload, on=cycle_tracking.is_on(db, pid))
    export.strip_uploads(db, pid, upload)


def _sanguity():
    """An export of Sanguity's as someone might upload one: a visit, its maker's Only me items, cycle records and an
    activity log."""
    item = {"id": 1, "kind": "question", "text": "An uploaded Only me question", "ref": None, "state": "open",
            "answer": "", "followup": None, "carried_from": None, "by": "someone", "at": 1790000000, "changed": 1790000000,
            "changed_by": "someone"}
    return _write("sanguity", {
        "README.txt": "Sanguity export: a made-up one\n",
        "data.json": {"built": "2026-11-14T09:00:00+00:00", "source": "Made-up", "details": {}, "labs": [],
                      "events": [{"id": 1, "t": "2026-02-01T10:00:00", "k": "visit", "title": "A made-up loaded visit",
                                  "sub": ""}]},
        "prep/only-me.json": [{"appt_ident": None, "items": [item]}],
        "cycle/cycle.json": {"note": "Made-up", "spans": [], "marks": [{"day": "2026-01-02", "kind": "spotting"}]},
        "activity.json": [{"at": 1790000000, "actor": "someone", "action": "open", "detail": {}, "ip": "192.0.2.9"}]})


def _clinic(part=0):
    """Made-up FHIR files. The first: conditions (one resolved, one whose name is part of another's), a day with more
    results than any other, a glucose that can be shown in mmol/L and a unit to be written two ways. The second: that
    unit written the other way, another day. The third: one result of the first's day, in a lab event of its own that
    can be hidden."""
    patient = {"reference": "Patient/made-patient"}

    def condition(n, name, status):
        return {"resourceType": "Condition", "id": f"made-c{n}", "subject": patient, "code": {"text": name},
                "clinicalStatus": {"coding": [{"code": status}]}, "recordedDate": f"2025-0{n}-01"}

    def lab(n, name, value, unit, day="2026-08-20", loinc=None):
        code = {"text": name, **({"coding": [{"system": "http://loinc.org", "code": loinc}]} if loinc else {})}
        return {"resourceType": "Observation", "id": f"made-o{n}", "status": "final", "subject": patient, "code": code,
                "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                          "code": "laboratory"}]}],
                "effectiveDateTime": f"{day}T08:00:00Z", "valueQuantity": {"value": value, "unit": unit}}
    person = {"resourceType": "Patient", "id": "made-patient", "name": [{"family": "Fictional", "given": ["Robin"]}]}
    if part == 1:
        resources = [person, lab(4, "Made-up enzyme", 31, "Units/L", day="2026-09-20")]
    elif part == 2:
        resources = [person, lab(2, "Made-up hidden test", 7, "mg/L")]
    else:
        resources = [person, condition(1, "Made-up asthma", "active"),
                     condition(2, "Made-up asthma, exercise-induced", "active"), condition(3, "Made-up rash", "resolved"),
                     lab(1, "Glucose", 99, "mg/dL", loinc="2345-7"), lab(3, "Made-up enzyme", 30, "U/L")]
        resources += [lab(10 + n, f"Made-up test {n}", n, "mg/L") for n in range(1, 41)]
    return _write(f"clinic-{part}", {"bundle.json": {"resourceType": "Bundle", "type": "collection",
                                                     "entry": [{"resource": r} for r in resources]}})


def _png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x80\x00")) + chunk(b"IEND", b""))


def _made_records(db, pid):
    """A second upcoming appointment, an HTML letter, and two payments, one with its receipt."""
    from server import config, db as dbm, profiles, records
    top = os.path.join(config.RECORDS_DIR, "made")
    os.makedirs(top, exist_ok=True)
    for name, data in (("picture.png", _png()), ("receipt.txt", b"Made-up receipt: 40.00\n"),
                       ("letter.html", b'<!doctype html><p>A made-up letter.</p><img src="picture.png">\n'),
                       ("con.png", _png()), ("again.txt", b"Made-up receipt, another\n"),
                       ("notice.html", b'<!doctype html><p>A made-up notice.</p><img src="con.png">\n')):
        with open(os.path.join(top, name), "wb") as f:
            f.write(data)

    def event(n, title, key):
        return {"id": n, "k": "document", "t": f"2026-10-0{n}T09:00:00", "title": title, "key": key}
    alike = {**event(3, "made-up RECEIPT", "made:alike"), "t": "2026-10-01T10:00:00"}   # the receipt's name and day
    data = {"events": [event(1, "Made-up receipt", "made:receipt"), event(2, "A made-up letter", "made:letter"), alike,
                       event(4, "A made-up notice", "made:notice")],
            "details": {str(n): {"type": "file", "url": f"made/{name}"}
                        for n, name in enumerate(("receipt.txt", "letter.html", "again.txt", "notice.html"), 1)},
            "labs": [], "costs": [],
            "upcoming": [{"key": "made:later", "t": "2027-01-12T15:30:00", "title": "Made-up eye exam",
                          "who": "Dr. Made", "where": "Made Eye Clinic"}],
            "outOfPocket": {"payments": [
                {"d": "2026-02-10", "amount": 40, "payee": "Made Dental", "key": "manual:made-2", "receipt": "made:receipt"},
                {"d": "2026-10-08", "amount": 62.5, "payee": "=Made Pharmacy", "key": "manual:made-3"},
                {"d": "2026-05-01", "amount": 210, "payee": "Made Health Plan", "group": "Insurance premium",
                 "key": "manual:made-4"}]}}
    with dbm.transaction(db):
        made, _ = profiles.index_documents(db, pid, data["details"],
                                           lambda url: os.path.join(config.RECORDS_DIR, *url.split("/")))
        profiles.link_documents(db, records.store(db, pid, data, "upload"), made)
    again = {"events": [], "details": {}, "labs": [], "costs": [], "outOfPocket": {"payments": [   # the pharmacy's, again
        {"d": "2026-10-08", "amount": 62.5, "payee": "=Made Pharmacy", "key": "payments-csv:made-3"}]}}
    with dbm.transaction(db):
        records.store(db, pid, again, "upload")


def _choices(folders, waiting):
    def load(run):
        for folder in (*folders, _clinic(), _clinic(1), _clinic(2)):
            _upload(run, folder)
        _keep(run, _sanguity())
        from server import (accounts, db as dbm, jobs, look, main, oop, routes_edits, routes_family, routes_look,
                            routes_person, routes_prep, settings, summary, uploads)
        db, pid = run.db, run.pid
        _made_records(db, pid)
        owner = {"id": run.uid, "username": WHO}
        upload = uploads.create(db, pid, run.uid)   # a payments file, read and waiting for its accounts to be chosen
        with open(waiting, "rb") as f:
            uploads.add_file(db, pid, upload, "actual-budget.csv", f)
        uploads.finish(db, pid, upload)
        jid = jobs.submit(db, pid, upload, run.uid)
        jobs.run(jid)
        if jobs.get(db, pid, jid, run.uid)["state"] != "preview":
            raise RuntimeError("the payments file isn't waiting")

        uid = accounts.create(db, "editor", password="quiet meadow copper finch")[0]
        editor = {"id": uid, "username": "editor"}
        main.share(pid, main.MemberIn(username="editor", role="editor"), REQUEST, owner, db)
        with dbm.transaction(db):
            settings.put(db, "dates.timeZone", "Pacific/Auckland", uid=uid, by=uid)   # already the next day there
            settings.put(db, "costs.taxStart", 4, pid=pid, by=run.uid)
            settings.put(db, "units", settings.unit_prefs({"lab": "si"}), uid=run.uid, by=run.uid)
            oop.set_mark(db, pid, run.uid, "manual:made-2", hsa="HSA")
            routes_person.apply(db, owner, pid, lambda have: {
                "birthDate": "1980-02-29", "sex": "female", "heights": [{"date": "2026-01-05", "cm": 168}]}, REQUEST)
        routes_family.add_own(pid, routes_family.FamilyFields(
            relation="Mother", conditions=[{"name": "Made-up migraine"}], status="living"), REQUEST, owner, db)

        routes_edits.add_edit(pid, routes_edits.NewEdit(action="hide", event=_lab_event(db, pid, "Made-up hidden test")),
                              REQUEST, owner, db)
        item = next(x for x in look.records_part(db, pid, run.uid)["units"] if x["test"] == "Made-up enzyme")
        routes_look.choose_unit(pid, routes_look.UnitChoice(ref=item["ref"], choice="alias"), REQUEST, owner, db)

        upcoming = summary.options(db, pid, run.uid)["upcoming"]
        routes_prep.make(pid, routes_prep.Appt(appt_ident=upcoming[0]["ident"]), REQUEST, types.SimpleNamespace(),
                         owner, db)
        prep = db.execute("SELECT id FROM visit_preps WHERE profile_id=?", (pid,)).fetchone()["id"]
        for by, text, private in ((owner, "A shared question", False), (owner, "The owner's own question", True),
                                  (editor, "The editor's own question", True)):
            routes_prep.add_item(pid, str(prep), routes_prep.NewItem(kind="question", text=text, private=private),
                                 REQUEST, by, db)
        _card(db, pid, run.uid)
    return load


def _lab_event(db, pid, test):
    """The id of the lab event whose one labitem holds the test's result: what hiding it by hand names."""
    from server import records
    data = records.assemble(db, pid)
    item = next(i for i, d in data["details"].items() if [r[0] for r in d.get("rows") or []] == [test])
    return next(e["id"] for e in data["events"]
                if e["k"] == "lab" and int(item) in (data["details"].get(str(e["id"])) or {}).get("ids", ()))


def _card(db, pid, uid):
    """The emergency card saved, as PUT /api/profiles/{pid}/emergency saves it."""
    from server import db as dbm, ecard, emergency, settings, summary
    long = "A made-up line that is long enough to be wrapped onto a second line of the printed card, and then some more"
    card = ecard.check({
        "name": "Robin Fictional", "details": {"dob": "1980-02-29", "language": "Portuguese", "donor": "Yes"},
        "order": ["alerts", "contacts", "allergies", "custom-1"],
        "sections": {"alerts": {"lines": ["Made-up alert: ask before giving contrast"]},
                     "allergies": {"lock": True, "lines": ["Examplol - rash", "Made-up adhesive"]},
                     "blood": {"print": False, "lines": ["O negative"]},
                     "contacts": {"lines": ["Sam Fictional, partner, 555-0100"]},
                     "conditions": {"lines": [f"{long} ({n})" for n in range(1, 13)]},
                     "custom-1": {"heading": "Made-up notes", "lines": ["Zoë Łukasz \u03a9"]}},
        "qr": {"on": True, "lock": True}})
    card["seen"] = [x["key"] for x in emergency.suggestions(db, pid, uid)][:3]
    card["saved"] = summary.today(db, uid).isoformat()
    with dbm.transaction(db):
        settings.put(db, "emergency.card", card, "profile", pid, by=uid)


def _health():
    """A made-up Apple Health export: steps, a period, an ovulation test, cervical mucus, spotting, basal temperature,
    sexual activity (never kept) and a pregnancy."""
    def record(type_, day, value, unit="", more=""):
        at = f"2026-{day} 08:00:00 +0000"
        unit = f' unit="{unit}"' if unit else ""
        return (f' <Record type="HK{type_}" sourceName="Made Phone"{unit} startDate="{at}" endDate="{at}" '
                f'value="{value}">{more}</Record>\n')
    flow = "CategoryTypeIdentifierMenstrualFlow"
    started = '<MetadataEntry key="HKMenstrualCycleStart" value="1"/>'
    records = [record("QuantityTypeIdentifierStepCount", "11-10", 4200, "count")]
    for start, days in (("09", (3, 4, 5)), ("10", (1, 2, 3, 4)), ("10", (29, 30, 31))):
        records += [record(flow, f"{start}-{day:02d}", "HKCategoryValueMenstrualFlowMedium", more=started if i == 0 else "")
                    for i, day in enumerate(days)]
    records += [record("CategoryTypeIdentifierOvulationTestResult", "11-11",
                       "HKCategoryValueOvulationTestResultLuteinizingHormoneSurge"),
                record("CategoryTypeIdentifierCervicalMucusQuality", "11-12", "HKCategoryValueCervicalMucusQualityEggWhite"),
                record("CategoryTypeIdentifierIntermenstrualBleeding", "11-13", "HKCategoryValueNotApplicable"),
                record("QuantityTypeIdentifierBasalBodyTemperature", "11-12", 36.6, "degC"),
                record("CategoryTypeIdentifierSexualActivity", "11-11", "HKCategoryValueNotApplicable"),
                record("CategoryTypeIdentifierPregnancy", "01-10", "HKCategoryValueNotApplicable")]
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n'
            ' <ExportDate value="2026-11-14 09:00:00 +0000"/>\n' + "".join(records) + "</HealthData>\n")


def _cycle(off):
    def load(run):
        from server import cycle_tracking, db as dbm, watch_keys
        db, pid = run.db, run.pid
        with dbm.transaction(db):   # as Settings turns it on
            watch_keys.rotate(db, pid, run.uid)
            cycle_tracking.turn(db, pid, True, run.uid)
        _upload(run, _write("health", {"export.xml": _health()}))
        if not (cycle_tracking.for_export(db, pid) or {}).get("spans"):
            raise RuntimeError("the upload brought no cycle records")
        if off:   # turned off, what it brought not deleted yet (routes_cycle deletes once this has committed)
            with dbm.transaction(db):
                cycle_tracking.turn(db, pid, False, run.uid)
        else:
            _keep(run, _sanguity())
    return load
