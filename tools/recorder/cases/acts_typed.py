"""Acts (acts.py): records typed in. A day of results with a unit to answer, every other kind of record, a file
attached, a height for About this person, what is here already, and each way a row or record is refused."""
import datetime

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()

MODULES = ("manual_items", "routes_manual")
ROUTES = ("manual",)
UNREACHED = {
    "passes on the failure of a write of an upload: no request makes one fail": (
        "routes_manual.manual: raise HTTPException(e.status, str(e)) from None",
    ),
    "a guard against a record Sanguity itself would make wrong": (
        "routes_manual.save: raise HTTPException(500, \"The typed records came out in a shape Sanguity can't load. Nothing was saved.\")",
    ),
    "asked again under the write lock: only another request in between changes the units": (
        "routes_manual.save: raise HTTPException(409, \"This profile's units or unit choices changed just now, from another tab or \"",
    ),
}
# a save refused once it has copied an attached file keeps that copy's upload row, marked discarded
MEANWHILE = "the membership another connection changes as the save begins (a step before it)"
REFUSED_WRITES = ((400, r"/manual$", "the save's own copies, marked discarded"), (403, r"/manual$", MEANWHILE),
                  (404, r"/manual$", MEANWHILE),
                  (409, r"/manual$", "the record another connection saves as the save begins (a step before it)"))
# requests whose answer stays whole where the case keeps only a part: each route's answer whole once
WHOLE = {
    "acts/typed-records": (
        ("PUT", r"/person$"),
    ),
    "acts/typed-replaced": (
        ("POST", r"/api/me/notify/topic$"),
        ("PUT", r"/api/me/notify$"),
        ("PUT", r"/members$"),
    ),
    "acts/typed-today": (
        ("PUT", r"/settings/[^/]+$"),
    ),
}


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    late = datetime.datetime(2026, 11, 15, 3, tzinfo=datetime.timezone.utc).timestamp()   # the 14th in New York
    return [(f"acts/{name}", "UTC", AT, play) for name, play in (("typed-results", results), ("typed-records", kinds), ("typed-files", files), ("typed-replaced", replaced))] + [
        ("acts/typed-today", "America/New_York", late, today)]


def today(s):
    """The latest day taken is tomorrow where the server is, whatever the person's own time zone."""
    s.ask("editor", "PUT", "settings/dates.timeZone", {"value": "Asia/Tokyo"})
    s.brief({})
    read(s, {"rows": [row("ALT", "30", date="2026-11-16")], "save": True}, want=400)
    read(s, {"rows": [row("ALT", "30", date="2026-11-15")], "save": True})
    for date in ("2026-11-15", "2026-11-16"):
        read(s, {"items": [{"kind": "home", "date": date, "weight": "70"}, {"kind": "visit", "date": date, "title": "Made"},
                           {"kind": "upcoming", "date": date, "title": "Made"}]})


def row(test, value, unit="", date="2026-11-14", **more):
    return {"date": date, "test": test, "value": value, "unit": unit, **more}


def read(s, body, want=200, by="editor", keep=False):
    """The request, its answer kept short: what was said of the units, the problems and what was saved."""
    got = s.ask(by, "POST", "manual", body, want=want)
    if not keep and want in (200, 400):
        s.brief({k: got[k] for k in ("problems", "duplicates", "units", "detail", "counts", "skipped",
                                                              "import_id", "unit_choices", "series") if k in got})
    return got


def results(s):
    for by, want in (("viewer", 403), ("none", 404), (None, 401)):
        s.ask(by, "POST", "manual", {"rows": [row("ALT", "30", "U/L")]}, want=want)
    day = [row("ALT", "30", "U/L", time="08:30", range="5-40", lab="Made Lab"), row("Glucose", "90", "mg/dL", low="70", high="99"),
           row("Made Test", "Negative", flag="N"), row("Potassium", "<3", "mmol/L", range="x", flag="odd")]
    read(s, {"rows": day}, keep=True)
    read(s, {"rows": day, "save": True}, by="owner")
    read(s, {"rows": day, "save": True}, want=400)                  # all of it here already
    read(s, {"rows": day[:2] + [row("AST", "20", "U/L")], "save": True})
    read(s, {"rows": day[:1], "save": True, "keep_duplicates": True})
    # the same test in another unit: asked, then answered
    other = [row("Glucose", "5.5", "mmol/L", date="2026-11-13"), row("ALT", "0.5", "ukat/L", date="2026-11-13")]
    asked = read(s, {"rows": other})["units"]
    read(s, {"rows": other, "save": True}, want=400)
    picks = {u["ref"]: {"choice": "together" if u.get("exact") else "apart", "key": u["key"]} for u in asked}
    read(s, {"rows": other, "save": True, "units": {r: {**p, "key": "other"} for r, p in picks.items()}}, want=409)
    read(s, {"rows": other, "save": True, "units": {r: {**p, "choice": "together"} for r, p in picks.items()}}, want=400)
    read(s, {"rows": other, "save": True, "units": {"u:" + "9" * 30: {"choice": "apart"}}}, want=400)
    read(s, {"rows": other, "save": True, "units": picks})
    for bad in ([row("ALT", "30", date="11/12/2026"), row("ALT", "31", date="25/12/2026")], [row("ALT", "30", date="soon")],
                [row("", "30")], [row("ALT", "")], [row("ALT", "30", date="2027-01-01")], [row("ALT", "30")] * 2):
        read(s, {"rows": bad}, keep=False)
        read(s, {"rows": bad, "save": True}, want=400)
    read(s, {"rows": [], "save": True}, want=400)
    read(s, {"rows": [{"date": ""}]})
    s.ask("editor", "POST", "manual", {"rows": [row("ALT", "3")] * 201}, want=422)
    s.ask("editor", "POST", "manual", {"rows": [row("\ud800", "3")]}, want=400)


# one of each kind, as typed
ITEMS = [
    {"kind": "visit", "date": "2026-11-01", "time": "10:00", "title": "Made visit", "who": "Dr Made", "note": "Made\nup"},
    {"kind": "stay", "admit": "2026-10-01", "discharge": "2026-10-03", "where": "Made Hospital", "how": "Planned", "note": "x"},
    {"kind": "procedure", "date": "2026-10-02", "title": "Made procedure", "text": "Made text"},
    {"kind": "imaging", "date": "2026-10-03", "title": "Made X-ray", "where": "Made Clinic"},
    {"kind": "study", "date": "2026-10-04", "title": "Made study", "who": "Dr Made"},
    {"kind": "med", "name": "Examplol", "instructions": "One a day", "start": "2026-10-01", "stop": "2026-10-30", "status": "done"},
    {"kind": "rx", "date": "2026-10-05", "drug": "Examplol", "pharmacy": "Made Pharmacy", "supply": "30", "billed": "$12.50",
     "paid": "10", "owe": "2.50", "insurer": "Made Insurer"},
    {"kind": "problem", "name": "Made problem", "since": "2026-01-01"},
    {"kind": "immunization", "date": "2026-10-06", "vaccine": "Made vaccine", "dose": "1", "lot": "L1"},
    {"kind": "claim", "date": "2026-10-07", "provider": "Made Clinic", "billed": "100", "paid": "60", "owe": "40", "ded": "5",
     "claim": "C-1"},
    {"kind": "payment", "date": "2026-10-08", "payee": "Made Clinic", "amount": "40", "memo": "Made", "hsa": "HSA"},
    {"kind": "payment", "date": "2026-10-09", "payee": "Made Clinic", "amount": "-5"},
    {"kind": "upcoming", "date": "2026-12-01", "time": "09:00", "title": "Made appointment", "where": "Made Clinic"},
    {"kind": "vitals", "date": "2026-11-02", "bp": "120/80", "hr": "60", "temp": "98.6", "height": "170", "height_unit": "cm",
     "spo2": "98", "resp": "14", "weight": "150"},
    {"kind": "home", "date": "2026-11-03", "weight": "70", "weight_unit": "kg", "steps": "4000"},
    {"kind": "home_bp", "date": "2026-11-04", "time": "08:00", "sys": "118", "dia": "76", "pulse": "64"},
    {"kind": "home_glucose", "date": "2026-11-05", "time": "08:00", "glucose": "5.5", "glucose_unit": "mmol/L", "meal": "before a meal"},
    {"kind": "home_temp", "date": "2026-11-06", "time": "08:00", "temp": "37", "temp_unit": "C"},
    {"kind": "home_spo2", "date": "2026-11-07", "time": "08:00", "spo2": "97"},
    {"kind": "height", "date": "2026-11-08", "height": "5' 7\"", "height_unit": "in"},
    {"kind": "workout", "date": "2026-11-09", "time": "07:00", "minutes": "30", "activity": "walking"},
]


def files(s):
    """A file attached to a typed record: kept as sent, kept as a copy with what it carried taken out, refused, still
    arriving, and a document typed in, deleted."""
    photo = (b"\xff\xd8\xff\xfe\x00\x0aMade up\x00\xff\xc0\x00\x0b\x08\x00\x08\x00\x08\x01\x01\x11\x00"
             b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x2a\xff\xd9")
    pdf = b"%PDF-1.4\ncut short"

    def upload(sent, finish=True):
        up = s.ask("editor", "POST", "uploads")["id"]
        s.brief({"id": up})
        for name, data in sent.items():
            s.ask("editor", "PUT", f"uploads/{up}/files?path={name}", data)
            s.brief({})
        if finish:
            s.ask("editor", "POST", f"uploads/{up}/finish")
            s.brief({})
        return str(up)

    def doc(up, name, **more):
        return {"kind": "document", "date": "2026-11-10", "title": f"Made {name}", "upload": up, "file": name, **more}
    one = upload({"photo.jpg": photo, "two.jpg": photo.replace(b"Made up", b"Made on"), "kept.pdf": pdf, "broken.jpg": b"\xff\xd8\xff",
                  "empty.pdf": b""})
    coming = upload({"late.jpg": photo}, finish=False)
    read(s, {"items": [doc(one, "broken.jpg"), doc(one, "empty.pdf"), doc(coming, "late.jpg"), doc(one, "kept.pdf")]})
    read(s, {"items": [doc(one, "photo.jpg"), {"kind": "payment", "date": "2026-10-08", "payee": "Made Clinic", "amount": "4",
                                              "upload": one, "file": "two.jpg"}], "save": True})
    three = upload({"again.jpg": photo.replace(b"Made up", b"Made so")})
    read(s, {"items": [doc(three, "again.jpg"), {"kind": "visit", "date": "soon"}], "save": True}, want=400)   # nothing of it is kept
    alone = upload({"alone.jpg": photo.replace(b"Made up", b"Made by")})
    read(s, {"items": [doc(alone, "alone.jpg")], "save": True})
    got = s.ask("editor", "GET", "documents")
    s.steps[-1]["answer"] = got
    for d in got["docs"]:
        s.ask("editor", "DELETE", f"documents/{d['doc']}", want=200 if d["delete"] == "ok" else 409)
    # a choice of unit left out: one row, two and three
    read(s, {"rows": [row("Glucose", "90", "mg/dL"), row("ALT", "30", "U/L")], "save": True})
    for n in (1, 2, 3):
        rows = [row("ALT", f"0.{5 + i}", "ukat/L", date=f"2026-11-{10 - i:02d}") for i in range(n)]
        read(s, {"rows": rows, "save": True}, want=400)
    for body, want in ((({"rows": {}}), 422), ({"rows": [], "save": "maybe"}, 422), ({"items": [1]}, 422)):
        s.ask("editor", "POST", "manual", body, want=want)
    read(s, {"rows": [row("ALT", "30", date="11/12/2026")]})
    read(s, {"rows": [row("ALT", "31", date="2026-11-12")], "save": "true", "keep_duplicates": 1})
    s.ask(None, "POST", "manual", {"rows": []}, want=401)


def kinds(s):
    up = s.ask("editor", "POST", "uploads")["id"]
    data = (b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x08\x00\x08\x01\x01\x11\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
            b"\x2a\xff\xd9")
    s.ask("editor", "PUT", f"uploads/{up}/files?path=made.jpg", data)
    s.ask("editor", "PUT", f"uploads/{up}/files?path=notes.txt", b"made up")
    s.ask("editor", "POST", f"uploads/{up}/finish")
    doc = {"kind": "document", "date": "2026-11-10", "title": "Made letter", "doctype": "letter", "upload": str(up),
           "file": "made.jpg"}
    every = [*ITEMS, doc]
    read(s, {"items": every}, keep=True)
    read(s, {"items": every, "save": True})
    read(s, {"items": every, "save": True}, want=400)          # here already (its file has gone from the upload too)
    read(s, {"items": [ITEMS[1], {**ITEMS[0], "title": "Another"}, {**ITEMS[13], "bp": "121/80"}, ITEMS[19]], "save": True})
    read(s, {"items": [{**ITEMS[14], "weight": "71"}, ITEMS[15]]})
    read(s, {"items": [ITEMS[10]], "save": True, "keep_duplicates": True})
    read(s, {"items": [{**ITEMS[19], "height": "180", "height_unit": "cm"}]})
    s.ask("owner", "PUT", "person", {"birthDate": "2000-01-01"})
    s.brief({})
    read(s, {"items": [{**ITEMS[19], "date": "1999-01-01"}], "save": True}, want=400)
    refused = [
        {"kind": "dream"}, {"kind": "visit", "date": "2026-11-01", "title": ["x"]}, {"kind": "visit", "title": "x" * 501},
        {"kind": "visit", "date": "soon"}, {"kind": "visit", "time": "10:00"}, {"kind": "visit", "date": "1899-01-01"},
        {"kind": "visit", "date": "2026-11-01", "time": "late"}, {"kind": "stay", "admit": "2026-10-02", "discharge": "2026-10-01"},
        {"kind": "procedure", "date": "2026-10-02"}, {"kind": "med", "start": "2026-10-01"},
        {"kind": "med", "name": "x", "start": "2026-10-02", "stop": "2026-10-01"}, {"kind": "problem", "since": "2026-01-01"},
        {"kind": "rx", "date": "2026-10-05", "drug": "x", "billed": "much"}, {"kind": "rx", "date": "2026-10-05", "drug": "x", "supply": "x"},
        {"kind": "rx", "date": "2026-10-05", "drug": "x", "supply": "0"}, {"kind": "claim", "date": "2026-10-07", "billed": "1"},
        {"kind": "claim", "date": "2026-10-07", "provider": "x", "billed": "-1"},
        {"kind": "claim", "date": "2026-10-07", "provider": "x", "billed": "1,0000"},
        {"kind": "claim", "date": "2026-10-07", "provider": "x", "billed": "100000000000000"},
        {"kind": "payment", "date": "2026-10-08", "payee": "x", "amount": "0"}, {"kind": "payment", "date": "2026-10-08"},
        {"kind": "vitals", "date": "2026-11-02"}, {"kind": "vitals", "date": "2026-11-02", "bp": "high", "hr": "x", "temp": "5000"},
        {"kind": "vitals", "date": "2026-11-02", "bp": "80/120", "weight": "0"}, {"kind": "home", "date": "2026-11-03"},
        {"kind": "home", "date": "2027-01-01", "weight": "70"}, {"kind": "home", "date": "2026-11-03", "steps": "-1"},
        {"kind": "home_bp", "date": "2026-11-04", "sys": "70", "dia": "90"}, {"kind": "home_bp", "date": "2026-11-04", "sys": "120"},
        {"kind": "home_glucose", "date": "2026-11-05", "glucose": "1000000"}, {"kind": "home_temp", "date": "2026-11-06"},
        {"kind": "home_spo2", "date": "2026-11-07", "spo2": "20"}, {"kind": "height", "date": "2026-11-08", "height": "tall"},
        {"kind": "height", "date": "2026-11-08", "height": "500", "height_unit": "in"},
        {"kind": "workout", "date": "2026-11-09", "minutes": "0", "activity": "x"},
        {"kind": "immunization", "date": "2026-10-06"}, {"kind": "upcoming", "date": "2026-11-01", "title": "x"},
        {"kind": "document", "date": "2026-11-10", "title": "x", "upload": str(up), "file": "notes.txt"},
        {"kind": "document", "date": "2026-11-10", "title": "x", "upload": "999", "file": "made.jpg"},
        {"kind": "document", "date": "2026-11-10", "title": "x", "upload": str(up), "file": "none.jpg"},
    ]
    refused += [
        {"kind": "visit", "date": "11/12/2026", "title": "x"}, {"kind": "claim", "date": "2026-10-07", "provider": "x", "owe": "5", "ded": "6"},
        {"kind": "claim", "date": "2026-10-07", "provider": "x", "billed": "1", "category": "made"},
        {"kind": "payment", "date": "2026-10-08", "payee": "x", "amount": "1", "hsa": "ira"},
        {"kind": "payment", "date": "2026-10-08", "payee": "x", "amount": "1", "upload": str(up), "file": "none.jpg"},
        {"kind": "vitals", "date": "2026-11-02", "spo2": "20"}, {"kind": "home", "date": "2026-11-03", "steps": "1.5"},
        {"kind": "home", "date": "2026-11-03", "weight": "150", "weight_unit": "kg", "temp": "x"},
        {"kind": "home_temp", "date": "2026-11-06", "temp": "98", "temp_unit": "C"},
        {"kind": "home_temp", "date": "2026-11-06", "temp": "37", "temp_unit": "K"},
        {"kind": "home_glucose", "date": "2026-11-05", "glucose": "100", "glucose_unit": "mmol/L"},
        {"kind": "home_glucose", "date": "2026-11-05", "glucose": "100", "glucose_unit": "g/L", "meal": "midnight"},
        {"kind": "home_bp", "date": "2027-01-01", "sys": "120", "dia": "80"},
        {"kind": "height", "date": "2026-11-08", "height": "170", "height_unit": "m"},
        {"kind": "height", "date": "2027-01-01", "height": "170", "height_unit": "cm"},
        {"kind": "document", "date": "2026-11-10", "title": "x", "doctype": "made", "upload": str(up), "file": "made.jpg"},
    ]
    read(s, {"items": refused})
    read(s, {"items": [{"kind": "vitals", "date": "2026-11-12", "temp": "37.55", "temp_unit": "C", "weight": "70.5", "weight_unit": "kg"},
                       {"kind": "home", "date": "2026-11-12", "weight": "70.5", "weight_unit": "kg"},
                       {"kind": "home_temp", "date": "2026-11-12", "temp": "37.55", "temp_unit": "C"}], "save": True})
    read(s, {"items": refused[:7], "save": True}, want=400)
    read(s, {"items": [ITEMS[0]] * 2}, keep=False)
    read(s, {"items": [{"kind": "visit"}]})
    s.ask("editor", "POST", "manual", {"items": [{"kind": "visit"}] * 101}, want=422)
    s.ask("editor", "POST", "manual", {"rows": [], "units": {"u" * 21: {"choice": "apart"}}}, want=400)


def replaced(s):
    """What typed records say of themselves, a reading or a height typed again, an upload an import has read, who is
    told of new records, the same records saved by someone else as the save begins, and access that ends then."""
    def url(db):
        from server import db as dbm, settings
        with dbm.transaction(db):
            settings.put(db, "notify.url", "https://ntfy.example.com", scope="install")
    s.step("put notify.url", url)
    s.ask("owner", "POST", "/api/me/notify/topic")
    s.brief({})
    s.ask("owner", "PUT", "/api/me/notify", {"profile": s.pid, "kind": "results", "on": True})
    s.brief({})
    items = [{"kind": "med", "name": "Examplol", "start": "2026-10-01", "stop": "2026-10-30", "prescriber": "Dr Made"},
             {"kind": "claim", "date": "2026-10-07", "provider": "Made Clinic", "billed": "100", "owe": "100", "status": "Denied"},
             {"kind": "payment", "date": "2026-10-08", "payee": "Made Clinic", "amount": "(15)"},
             {"kind": "home_temp", "date": "2026-11-06", "time": "08:00", "temp": "98.6", "temp_unit": "F"},
             {"kind": "home_bp", "date": "2026-11-04", "time": "08:00", "sys": "118", "dia": "76"},
             {"kind": "height", "date": "2026-11-08", "height": "170", "height_unit": "cm"}]
    read(s, {"items": items}, keep=True)
    read(s, {"items": items, "save": True})
    again = [{**items[4], "sys": "130"}, {**items[5], "height": "171"}]
    read(s, {"items": again}, keep=True)
    read(s, {"items": again, "save": True})

    def upload(name, data):
        up = s.ask("editor", "POST", "uploads")["id"]
        s.brief({"id": up})
        s.ask("editor", "PUT", f"uploads/{up}/files?path={name}", data)
        s.brief({})
        s.ask("editor", "POST", f"uploads/{up}/finish")
        s.brief({})
        return up
    up = upload("held.jpg", b"\xff\xd8\xff\xfe\x00\x0aMade up\x00\xff\xc0\x00\x0b\x08\x00\x08\x00\x08\x01\x01\x11\x00\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00\x2a\xff\xd9")

    def taken(db):
        from server import db as dbm
        with dbm.transaction(db):
            db.execute("INSERT INTO jobs(profile_id, upload_id, state, created) VALUES(?, ?, 'done', ?)", (s.pid, up, dbm.now()))
    s.step("an import reads the upload", taken)
    read(s, {"items": [{"kind": "document", "date": "2026-11-10", "title": "Held", "upload": str(up), "file": "held.jpg"}],
             "save": True})
    s.ask("editor", "GET", f"uploads/{up}")   # the file is there still: the import's

    def saved_first(db):
        from server import db as dbm, manual_items, records
        real = dbm.transaction

        def changed(db):
            if not getattr(db, "asked", None):
                return real(db)
            dbm.transaction = real
            other = dbm.connect()
            with real(other):
                records.store(other, s.pid, {"events": [], "details": {}, "costs": [], "labs": [], "problems": [
                    {"name": "Made problem", "type": "Diagnosis", "date": "2026-01-01", "status": "Active", "src": "Typed in",
                     "key": manual_items._hkey("problem", "Made problem", "2026-01-01")}]}, "upload")
            other.close()
            records.forget()
            return real(db)
        dbm.transaction = changed
    s.step("the same problem is saved by someone else as the next change begins", saved_first)
    read(s, {"items": [{"kind": "problem", "name": "Made problem", "since": "2026-01-01"}], "save": True}, want=409)
    s.meanwhile("editor", "viewer")
    read(s, {"rows": [row("AST", "20", "U/L")], "save": True}, want=403)
    s.ask("owner", "PUT", "members", {"username": "editor", "role": "editor"})
    s.brief({})
    s.meanwhile("editor")
    read(s, {"rows": [row("AST", "20", "U/L")], "save": True}, want=404)
