"""made/tables: rows for the tables a person doesn't fill by hand and no upload does, each made by the server's own
function, on an uploaded C-CDA: a connected source with two pulls (a changed record, a new one, an attachment left
out), then a kind of record turned off and removed; text read from documents; an undone import; where Latest was left;
contacts made outside; a calendar feed, two share links and an upload still waiting.

The connection's row is written as connections.finish writes it (signing in asks the source). The pulls go through
sync._fetch with a made-up reader in place of the vendor, and then as sync.pull goes on: nothing is asked of anyone."""
import datetime, io, json, os, struct, zlib

from record import Case

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()
WHO = "recorder"   # the account's name, as record.py makes it
IP = "192.0.2.7"
BASE = "https://fhir.example.test/r4"


def cases(fixtures):
    return [Case("made/tables", "UTC", AT, _load(os.path.join(fixtures, "importers", "ccda", "maple-grove-ccd")))]


def _resources(second):
    """What the made-up source holds at the first pull, or at the second: a result and a vaccine sent again amended, and
    a vaccine that's new."""
    patient = {"reference": "Patient/made-patient"}

    def vaccine(n, name, day):
        return {"resourceType": "Immunization", "id": f"imm-{n}", "status": "completed", "patient": patient,
                "vaccineCode": {"text": name}, "occurrenceDateTime": day}

    def document(n, title):
        kind, data = ATTACHED[f"bin-{n}"]
        return {"resourceType": "DocumentReference", "id": f"doc-{n}", "status": "current", "subject": patient,
                "date": f"2026-09-0{n}T10:00:00Z", "description": title,
                "content": [{"attachment": {"contentType": kind, "url": f"Binary/bin-{n}", "size": len(data)}}]}
    out = [{"resourceType": "Patient", "id": "made-patient", "name": [{"family": "Fictional", "given": ["Robin"]}]},
           {"resourceType": "Observation", "id": "obs-1", "status": "amended" if second else "final", "subject": patient,
            "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category",
                                      "code": "laboratory"}]}],
            "code": {"text": "Made-up ferritin", "coding": [{"system": "http://loinc.org", "code": "2276-4"}]},
            "effectiveDateTime": "2026-09-03T08:00:00Z",
            "valueQuantity": {"value": 55 if second else 40, "unit": "ng/mL"}},
           vaccine(1, "Made-up vaccine, second dose" if second else "Made-up vaccine", "2026-09-04"),
           document(1, "Made-up visit note"), document(2, "Made-up scan archive"), document(3, "Made-up care plan"),
           document(4, "Made-up broken picture")]
    return out + ([vaccine(2, "Made-up booster", "2026-10-02")] if second else [])


def _png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x80\x00")) + chunk(b"IEND", b""))


ATTACHED = {"bin-1": ("application/pdf", b"%PDF-1.4\n% a made-up visit note\n%%EOF\n"),
            "bin-2": ("application/zip", b"PK made-up archive"), "bin-3": ("image/png", _png()),
            "bin-4": ("image/png", b"a made-up picture that is none")}


class _Source:
    """What sync._fetch reads from: smart.Reader's get and search, answered from _resources."""
    base = BASE

    def __init__(self, resources):
        self.resources = resources

    def get(self, url, accept="application/fhir+json", max_bytes=None):
        from server import smart
        if url.startswith("Patient/"):
            return smart.Response(200, {}, json.dumps(self.resources[0]).encode("ascii"))
        kind, data = ATTACHED[url.rsplit("/", 1)[1]]
        return smart.Response(200, {"content-type": kind}, data)

    def search(self, rtype, params, limit):
        return [r for r in self.resources if r["resourceType"] == rtype], "2026-11-14T00:00:00Z", False


def _connect(db, pid, uid):
    """The connection as connections.finish leaves it: the admin's source it signed in to, the row and the log entry."""
    from server import activity, connections as conns, crypto, db as dbm
    now = dbm.now()
    cred = {"access": "made-up-access", "refresh": "made-up-refresh", "token_url": "https://fhir.example.test/token"}
    with dbm.transaction(db):
        client = db.execute("""INSERT INTO smart_clients(name, vendor, issuer, client_id, auth, scopes, created, created_by)
                               VALUES('Made-up Clinic', 'other', ?, 'made-up-app', 'public', 'patient/*.read', ?, ?)""",
                            (BASE, now, uid)).lastrowid
        cid = db.execute("""INSERT INTO connections(profile_id, client_id, source, issuer, fhir_base, patient, credential,
                            secret, scopes, expires, state, next_sync, created, created_by, kinds, since)
                            VALUES(?, ?, ?, ?, ?, ?, 'refresh', ?, ?, ?, 'active', ?, ?, ?, NULL, NULL)""",
                         (pid, client, "Made-up Clinic", BASE, BASE, crypto.enc("made-patient"), conns._jenc(cred),
                          "patient/*.read", now + 300, now, now, uid)).lastrowid
        activity.log(db, "connect", {"id": uid, "username": WHO}, pid,
                     {"source": "Made-up Clinic", "host": "fhir.example.test", "kinds": None, "since": None}, IP)
    return cid


def _pull(db, pid, uid, cid, second):
    """One pull, as sync.pull runs it once the vendor is signed in to: the first saved as the person confirms it."""
    from server import connections as conns, jobs, sync
    c = db.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone()
    cursor = None if c["cursor"] is None else json.loads(c["cursor"])
    got = sync._fetch(_Source(_resources(second)), "made-patient", cursor, sync.plan(c), conns.attach_rules(db, c),
                      c["attach_bytes"], c["scopes"])
    who = {"id": uid, "username": WHO}
    if cursor is None:
        jid = sync._first(db, c, got, who, IP)["job"]
        jobs.run(jid)
        if jobs.get(db, pid, jid, uid)["state"] == "preview":
            jobs.confirm(db, pid, jid, uid)
            jobs.run(jid)
        job = jobs.get(db, pid, jid, uid)
        if job["state"] != "done":
            raise RuntimeError(f"the first pull ended {job['state']}, not saved: {job.get('message')}")
    elif not sync._later(db, c, got, who, IP).get("import"):
        raise RuntimeError("the second pull saved nothing")


def _read_text(db, pid):
    """The text of the pulled documents as ocr.read_one keeps it: a PDF's and a picture's, with what recognition would
    have said in place of running it (which text it makes is the machine's), and a picture it can't read."""
    from server import crypto, ocr
    docs = db.execute("""SELECT id, path, ext FROM documents WHERE profile_id=? AND ext IN ('pdf', 'png')
                         ORDER BY rowid""", (pid,)).fetchall()
    broken = next(d for d in docs if d["ext"] == "png" and not ocr.dimensions(crypto.read_file(crypto.dec(d["path"]))))
    ocr.read_one(db, broken["id"], crypto.dec(broken["path"]), "png")
    read = ocr.read
    said = {"pdf": "layer", "png": "ocr"}
    ocr.read = lambda path, ext, codes: {"state": "found", "source": said[ext], "text": f"A made-up {ext} page.",
                                         "pages": 1, "read": 1, "capped": None}
    try:
        for d in docs:
            if d["id"] != broken["id"]:
                ocr.read_one(db, d["id"], crypto.dec(d["path"]), d["ext"])
    finally:
        ocr.read = read


def _load(folder):
    def load(run):
        job = run.upload(folder)
        if job["state"] != "done":
            raise RuntimeError(f"the upload ended {job['state']}, not saved: {job.get('message')}")
        from server import (calendar, connections as conns, db as dbm, history, latest_seen, outside, records,
                            share_links, sync, uploads)
        db, pid, uid = run.db, run.pid, run.uid
        who = {"id": uid, "username": WHO}
        cid = _connect(db, pid, uid)
        _pull(db, pid, uid, cid, False)
        _pull(db, pid, uid, cid, True)
        conns.set_options(db, who, pid, cid, {"kinds": [k for k in conns.KINDS if k != "immunizations"]}, IP)
        sync.remove_kind(db, who, pid, cid, "immunizations", IP)
        _read_text(db, pid)
        with dbm.transaction(db):
            gone = records.store(db, pid, {"events": [{"id": 1, "k": "visit", "t": "2026-05-01",
                                                       "title": "A made-up visit, undone"}], "details": {},
                                           "labs": [], "costs": []}, "upload")
        history.undo(db, pid, gone, who, IP)
        newest = db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
        latest_seen.leave(db, uid, pid, newest + 100)   # past the profile's own newest: kept at that
        for host, purpose in (("fhir.example.test", "Connected source: sync"), ("shl.example.test", "SMART Health Link"),
                              ("fhir.example.test", "Connected source: sync")):
            outside.record(db, pid, host, purpose, who, IP)
        calendar.create(db, pid, uid, details="full", labs=False, tz="Europe/Lisbon", internet=True)
        name = db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()["name"]
        for label, sections, hours, internet in (("For a made-up doctor", ["results", "medications"], 48, True),
                                                 ("", ["results"], 1, False)):
            label, scope = share_links.clean(label, sections, [], None, None, hours, "Robin F.", name)
            with dbm.transaction(db):
                share_links.create(db, pid, who, label, scope, hours, internet)
        waiting = uploads.create(db, pid, uid)
        for rel, data in (("Made-up B.txt", b"made-up\n"), ("made-up a.txt", b"made-up, too\n")):
            uploads.add_file(db, pid, waiting, rel, io.BytesIO(data))
    return load
