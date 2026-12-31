"""startup/<name>: a data folder to start the server on, for the startup layer (layers/startup.py), which builds it in
a folder and a process of its own; the case's own profile stays empty. Made-up data only.

repair-<name>    for each repair server/ready.py knows (its name, spaces as "-"): an install started once, then put
                 back into the state that repair mends, as the server's own tests of the repairs make it
old-<version>    each packed old install (tests/fixtures/old-installs/), never yet started on this version, a row in
                 each table its demo left empty, its files readable by all as an older version left them
records-file-range-limits   results in a data.json from before the tables, which have to be loaded before their edges
damaged-rows, lost-key-one-value   what nobody can open among what can: left as it is, and counted
owed             a corrections.json waiting for a profile: the repairs still owe it
cycle-owed       a deletion of cycle records not finished, on a folder whose row says it is ready
row-<how>        a ready row that doesn't say ready, on a folder with nothing to repair
housekeeping     what every start tidies: uploads, photos, runs a stop interrupted, lost access
interrupted-job  imports a stop left running
deleting-profile a profile's deletion stopped before it was saved
refused-<why>    folders the server may not start on

A builder, b(c), runs in the data folder of an install that was started once (an old install's unpacks its own): c.db,
c.pid, c.uid. It leaves the folder in its state. The ready row is taken out afterwards, as a version from before would
have left the folder, unless it sets c.keeps_row. It may set c.env, what the environment of the two starts has besides,
c.damaged, where it plants what can't be opened (anywhere else that fails the case), c.older, a key the folder's key file
has lost, and remove_key, wrong_key, damage_database or move_database, done once the folder is closed."""
import importlib.util, io, json, os, re, tarfile, tempfile
from datetime import datetime, timezone

from record import Case

AT = datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp()
OLD = ("0.2.0", "0.2.1", "0.3.0", "0.3.7", "0.4.0")
DAY = "2025-03-04T09:00:00"
OLDER = bytes(range(64, 96))   # a key the key file no longer has
ASIDE = "before-restore-20260101-000000"


def cases(fixtures):
    def case(name):
        def load(run):
            run.startup = {"name": name, "fixtures": fixtures}
        return Case(f"startup/{name}", "UTC", AT, load)
    return [case(name) for name in BUILDERS]


# ---------------------------------------------------------------- what the builders share

def _visit(n, title="A made-up visit"):
    return {"id": n, "t": DAY, "k": "visit", "title": title, "key": f"fhir:Encounter/made-{n}"}


def _store(c, data, origin="upload", fmt="fhir", connection=None):
    from server import db as dbm, records
    data = {"events": [], "details": {}, "labs": [], "costs": [], **data}
    with dbm.transaction(c.db):
        iid = records.store(c.db, c.pid, data, origin, fmt=fmt)
        if connection:
            c.db.execute("UPDATE imports SET connection_id=? WHERE id=?", (connection, iid))
    return iid


def _connection(c):
    """A connected source's row, as cases/tables.py makes it."""
    from cases import tables
    return tables._connect(c.db, c.pid, c.uid)


def _meta(c, name, value):
    from server import db as dbm
    dbm.meta_set(c.db, name, value)


def _file(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _own(c, *rel):
    from server import profiles
    return os.path.join(profiles.profile_dir(c.pid), *rel)


def _upload(c, files):
    """An upload kept as it came, as a version before the start's rewriting kept it."""
    from server import uploads
    up = uploads.create(c.db, c.pid, c.uid)
    for rel, data in files:
        uploads.add_file(c.db, c.pid, up, rel, io.BytesIO(data))
    uploads.finish(c.db, c.pid, up, unzip=False)
    return up


def _damaged(text):
    """text sealed, then changed: it fails its check."""
    from server import crypto
    v = crypto.enc(text)
    return v[:-8] + ("A" * 8 if v[-8:] != "A" * 8 else "B" * 8)


def _corrections(c, value):
    from server import config
    _file(os.path.join(config.BUILD_DIR, "corrections.json"), json.dumps(value).encode("ascii"))


def _insert(db, table, **given):
    """A row of table: given, and a made-up value for each other column that must have one."""
    from server import atrest, crypto
    spec = importlib.util.spec_from_file_location("builder_rows", os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "layers", "rows.py"))
    rows = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rows)
    sealed = {(t, column) for t, _, column in atrest.FIELDS}
    sql = db.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone()[0]
    links = {r[3]: (r[2], r[4] or "id") for r in db.execute(f'PRAGMA foreign_key_list("{table}")')}
    info = db.execute(f'PRAGMA table_info("{table}")').fetchall()
    values = {}
    for _, name, kind, notnull, default, pk in info:
        if name in given:
            values[name] = given[name]
        elif pk and kind == "INTEGER" and sum(1 for c in info if c[5]) == 1:
            continue
        elif (notnull or pk) and default is None:
            if name in links:
                parent, column = links[name]
                found = db.execute(f'SELECT "{column}" FROM "{parent}" LIMIT 1').fetchone()
                if not found:
                    raise LookupError(f"{table}.{name}: {parent} has no row to point at")
                values[name] = found[0]
            elif (table, name) in sealed:
                values[name] = crypto.enc("{}" if (table, name) in rows.JSON else "made-up")
            elif one := re.search(rf"\b{name}\s+IN\s*\(\s*'?([^',)]*)", sql, re.I):
                values[name] = one[1]
            elif (table, name) in rows.JSON:
                values[name] = "{}"
            else:
                values[name] = {"INTEGER": 1, "REAL": 1, "BLOB": b"made-up"}.get(kind, f"made-up-{name}")
    return db.execute(f'INSERT INTO "{table}"({", ".join(values)}) VALUES({", ".join("?" * len(values))})',
                      list(values.values())).lastrowid


MARKS = {"med_reminders": {"med": "made-up", "times": ["08:00"], "days": ["mo"], "start": "2026-11-01", "tz": "UTC"},
         "med_doses": {"med": "made-up", "t": "2026-11-02T08:00", "status": "taken"},
         "med_entries": {"key": "made-up", "stopped": "2026-11-10"},
         "cost_plans": {"start": "2026-01-01", "deductible": 1000, "oop": 3000},
         "cost_bills": {"service": "2026-02-01", "provider": "Made-up Clinic", "amount": 40},
         "records_requests": {"provider": "Made-up Clinic", "sent": "2026-03-01", "rule": "hipaa", "extended": False}}


def _fill(db):
    """A row in every table that has none, its parents first."""
    empty = [t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                                      "ORDER BY name").fetchall()
             if not db.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone()]
    while empty:
        waiting = []
        for table in empty:
            try:
                given = {}
                if table == "sync_changes":   # its CHECK asks for one of an event's and an import's
                    found = db.execute("SELECT id FROM imports LIMIT 1").fetchone()
                    if not found:
                        raise LookupError(table)
                    given["meta_import"] = found[0]
                if table in MARKS:   # in the form its readers take, or the repair of the marks fails on the filler
                    from server import crypto
                    given["body"] = crypto.enc(json.dumps(MARKS[table]))
                _insert(db, table, **given)
            except LookupError:
                waiting.append(table)
        if waiting == empty:
            raise LookupError(f"no row could be made for: {', '.join(empty)}")
        empty = waiting


def _account(c, name):
    from record import PASSWORD
    from server import accounts
    uid = accounts.create(c.db, name, password=PASSWORD)[0]
    c.db.execute("UPDATE users SET pw_hash=? WHERE id=?", (password_hash(), uid))
    return uid


def password_hash():
    """A password's hash with a salt of our own: the server draws one from the system, which nothing holds, and the
    folders a case starts on have to be the same every time."""
    from argon2.low_level import Type, hash_secret
    from record import PASSWORD
    return hash_secret(PASSWORD.encode("ascii"), b"recorder-salt-16", time_cost=3, memory_cost=65536, parallelism=4,
                       hash_len=32, type=Type.ID).decode("ascii")


def _under(c, key, text):
    """text sealed with another key."""
    from server import config, crypto
    import base64
    path = os.path.join(config.DATA_DIR, "other-key")
    _file(path, base64.b64encode(key) + b"\n")
    ring, crypto.keyring = crypto.keyring, crypto.Keyring(path)
    try:
        return crypto.enc(text)
    finally:
        crypto.keyring = ring
        os.remove(path)


def _health_export(c):
    held = "".join(f' <Record type="{kind}" startDate="2025-03-04 09:00:00 +0000" value="1"/>\n' for kind in
                   ("HKCategoryTypeIdentifierSexualActivity", "HKCategoryTypeIdentifierMenstrualFlow",
                    "HKQuantityTypeIdentifierStepCount"))
    return _upload(c, [("apple_health_export/export.xml",
                        f'<?xml version="1.0"?>\n<HealthData>\n{held}</HealthData>\n'.encode("ascii"))])


# ---------------------------------------------------------------- a repair each

def profile_numbers(c):
    """A database from before ids were counted, with a folder of a profile it no longer has."""
    from server import profiles
    _file(os.path.join(profiles.profile_dir(c.pid + 6), "made-up.txt"), b"left behind\n")
    _meta(c, profiles.UNCOUNTED, "1")


def environment_settings(c):
    from server import settings_import
    _meta(c, settings_import.MARK, None)
    c.env["SESSION_DAYS"] = "7"


def encryption(c):
    """A field and a file stored plain."""
    _store(c, {"events": [_visit(1)]})
    c.db.execute("UPDATE events SET body=?", (json.dumps(_visit(1)),))
    up = _upload(c, [("made-up.txt", b"made-up\n")])
    for folder, _, names in os.walk(_own(c, "uploads", str(up))):
        for name in names:
            _file(os.path.join(folder, name), b"made-up, kept plain\n")


def record_keys(c):
    """Events without their keys' hashes, and a source's record keyed by a stamp, each pull's a copy."""
    from server import records
    cid = _connection(c)
    for n, title in ((1, "Checkup"), (2, "Checkup (changed)")):
        _store(c, {"events": [{**_visit(1, title), "key": f"fhir:#req-made-{n}|Encounter/made-1"}]}, "sync",
               connection=cid)
    _store(c, {"events": [_visit(9, "An upload's")]})
    c.db.execute("UPDATE events SET key_hash=NULL")
    _meta(c, records.STAMPED_KEYS, "1")
    _meta(c, records.COPIES, "1")


def medication_keys(c):
    """A reminder, a dose and a change kept by the key a medication had before B12 and B6 were told apart."""
    from server import db as dbm, med_log, med_reminders, medications
    listed = (("2026-01-10T08:00:00", "Vitamin B12 1000 mcg tablet"), ("2026-02-01T08:00:00", "Vitamin B6 50 mg tablet"))
    _store(c, {"events": [{"id": n, "t": t, "k": "med", "title": title} for n, (t, title) in enumerate(listed, 1)],
               "details": {str(n): {"type": "med", "status": "Active"} for n in (1, 2)}})
    now = dbm.now()
    given = {"profile_id": c.pid, "created": now, "changed": now, "at": now, "created_by": c.uid, "by": c.uid,
             "created_name": "recorder", "by_name": "recorder"}
    for table, body in (("med_reminders", med_reminders._enc({"med": "vitamin b", "times": ["08:00"], "days": ["mo"],
                                                             "start": "2026-11-01", "tz": "UTC"})),
                        ("med_doses", med_log._enc({"med": "vitamin b", "t": "2026-11-02T08:00", "status": "taken"})),
                        ("med_entries", medications._enc({"key": "vitamin b", "stopped": "2026-11-10"}))):
        columns = [r["name"] for r in c.db.execute(f"PRAGMA table_info({table})")
                   if not r["pk"] and (r["notnull"] and r["dflt_value"] is None or r["name"] == "body")]
        values = {**given, "body": body}
        c.db.execute(f"INSERT INTO {table}({', '.join(columns)}) VALUES({', '.join('?' * len(columns))})",
                     [values[name] for name in columns])
    _meta(c, medications.OLD_KEYS, None)


def lab_name_matches(c):
    """A match a review made, not yet keyed by its profile."""
    from server import crypto, labmap
    iid = _store(c, {}, fmt="csv")
    c.db.execute("""INSERT INTO labmaps(lookup, importer, source, target, created_name, created, checked, import_id,
                    profile_id) VALUES('made-before', 'csv_labs', ?, ?, 'recorder', 1, 1, ?, ?)""",
                 (crypto.enc(json.dumps({"name": "Made-up Hb", "unit": "g/dL", "loinc": ""})), crypto.enc("Hemoglobin"),
                  iid, c.pid))
    _meta(c, labmap.SCOPE_OLD, "1")


def lab_result_keys(c):
    """A lab event a pull saved before its rows had their own records, and the connection's set that names them."""
    from server import sync
    cid = _connection(c)
    patient = {"reference": "Patient/made-patient"}
    lab = [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}]
    store = {"resources": {
        "Patient/made-patient": {"resourceType": "Patient", "id": "made-patient",
                                 "name": [{"family": "Fictional", "given": ["Robin"]}]},
        "DiagnosticReport/made-report": {"resourceType": "DiagnosticReport", "id": "made-report", "status": "final",
                                         "subject": patient, "code": {"text": "Made-up blood count"},
                                         "effectiveDateTime": "2025-03-04T08:00:00Z",
                                         "result": [{"reference": "Observation/made-hb"}]},
        "Observation/made-hb": {"resourceType": "Observation", "id": "made-hb", "status": "final", "subject": patient,
                                "category": lab, "effectiveDateTime": "2025-03-04T08:00:00Z",
                                "code": {"text": "Made-up hemoglobin",
                                         "coding": [{"system": "http://loinc.org", "code": "718-7"}]},
                                "valueQuantity": {"value": 13, "unit": "g/dL"}}}}
    sync._save_store(c.pid, cid, store)
    data = sync._whole(c.db.execute("SELECT * FROM connections WHERE id=?", (cid,)).fetchone(), store)
    for detail in data["details"].values():
        if isinstance(detail, dict):
            detail.pop("keys", None)
    _store(c, data, "sync", connection=cid)
    _meta(c, sync.KEYS_TO_GIVE, "1")


def _second(c):
    """One more profile: a start has to do each profile's, not the first one's."""
    from record import UID
    from server import profiles
    pid = profiles.create_profile(c.db, "Fictional Two", c.uid)
    c.db.execute("UPDATE profiles SET uid=? WHERE id=?", (UID[::-1], pid))   # (drawn by SQLite, which nothing holds)
    return pid


def records_files(c):
    """The records as they were kept before the tables: data.json in each profile's folder."""
    from server import profiles
    for n, pid in enumerate((c.pid, _second(c)), 1):
        _file(profiles.data_path(pid), json.dumps({"events": [_visit(n)], "details": {}, "labs": [], "costs": [],
                                                   "milestones": []}).encode("ascii"))


def _limit_results():
    """A result at the limit of a one-sided range, as it was saved before its edge was kept."""
    t = "2024-05-01T08:00:00"
    rows = [["Serum Amyloid A", "5", "mg/L", "<5", ""], ["Ferritin", "40", "ng/mL", "", ""]]
    return {"events": [{"id": 1, "t": t, "k": "lab", "title": "2 lab results", "key": "x:labday:1"},
                       {"id": 2, "t": t, "k": "labitem", "title": "Lab results", "hidden": True, "key": "x:report:1"}],
            "details": {"1": {"type": "labday", "ids": [2]},
                        "2": {"type": "result", "order": "Lab results", "rows": rows}},
            "labs": [{"name": "Serum Amyloid A", "unit": "mg/L", "pts": [[t, 5, None, 5, "", "5"]]},
                     {"name": "Ferritin", "unit": "ng/mL", "pts": [[t, 40, None, None, "", "40"]]}]}


def lab_range_limits(c):
    from server import records
    _store(c, _limit_results(), fmt="csv")
    _meta(c, records.EDGES, None)


def settings_files(c):
    from server import profiles
    for pid, word in ((c.pid, "Made-up"), (_second(c), "Made-up too")):
        _file(os.path.join(profiles.profile_dir(pid), "settings.json"), json.dumps(
            {"_format": "sanguity-settings/3", "labNicknames": {"Made-up test": word}}).encode("ascii"))


def watch_data(c):
    """Watch data imported before imports were kept apart."""
    from server import crypto, watch_store
    own = watch_store.own_path(c.pid)
    os.makedirs(os.path.dirname(own), exist_ok=True)
    crypto.write_file(own, json.dumps({"version": 1, "tz": "UTC", "updated": "2026-11-01T00:00:00Z",
                                       "metrics": [{"key": "steps", "name": "Steps", "unit": "count",
                                                    "pts": {"2023-12-01": 999}}]}).encode("ascii"))
    c.db.execute("UPDATE profiles SET watch_file=? WHERE id=?", (own, c.pid))
    _meta(c, watch_store.TYPED_MARKED, None)


def connected_sources(c):
    from server import settings
    _connection(c)
    _meta(c, settings.SOURCES_KEPT, None)


def lab_names(c):
    """A stored map of lab names that lacks the default ones an older version added as it read it."""
    from server import db as dbm, settings
    with dbm.transaction(c.db):
        settings.put(c.db, "labNicknames", {"Made-up test": "Made-up"}, "profile", c.pid)
    _meta(c, settings.NAMES_KEPT, None)


def key_documents(c):
    """Key documents' marks, still the profile's setting."""
    from server import crypto, doccat
    marks = {"build:h:0123456789abcdef": {"kind": "advance_directive", "kept": "hall desk"}}
    c.db.execute("INSERT INTO settings(key, profile_id, sealed, changed) VALUES('keyDocs', ?, ?, 0)",
                 (c.pid, crypto.enc(json.dumps(marks))))
    _meta(c, doccat.MOVE, "1")


def corrections(c):
    from server import edits
    _corrections(c, {"not_hospital_stays": [{"date": "2026-05-01", "org": "Made-up Clinic", "why": "made up"},
                                            {"date": "2026-06-02", "org": "Made-up Clinic", "title": "Made-up visit"}]})
    _meta(c, edits.MIGRATED, None)


def milestones(c):
    from server import milestones as ms
    _corrections(c, {"milestones": [{"date": "2025-06-01", "label": "Made-up diagnosis"}]})
    _meta(c, ms.MIGRATED, None)


def uploaded_exports(c):
    """An export of Sanguity's kept whole, its activity log with it."""
    _upload(c, [("README.txt", b"Sanguity export: a made-up profile\n"), ("data.json", b'{"events": []}'),
                ("activity.json", b'[{"made": "up"}]'), ("cycle/cycle.json", b"{}")])


def uploaded_health_data(c):
    """An Apple Health export kept as it came."""
    from server import cycle_tracking
    _health_export(c)
    _meta(c, cycle_tracking.STRIPPED, None)


# ---------------------------------------------------------------- left, owed, refused

def damaged_rows(c):
    from server import crypto, profiles
    c.damaged = True
    _store(c, {"events": [_visit(1), _visit(2)]})
    first = c.db.execute("SELECT MIN(id) FROM events").fetchone()[0]
    c.db.execute("UPDATE events SET body=?, key_hash=NULL WHERE id=?", (_damaged("{}"), first))
    for path in (profiles.data_path(c.pid), _own(c, "settings.json")):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, b"{cut")
    up = _upload(c, [("made-up.txt", b"made-up\n")])
    c.db.execute("UPDATE uploads SET manifest=? WHERE id=?", (_damaged("[]"), up))


def owed(c):
    """No profile, and a corrections.json that waits for one."""
    from server import edits, milestones as ms
    c.db.execute("DELETE FROM profiles")
    _corrections(c, {"not_hospital_stays": [{"date": "2026-05-01", "org": "Made-up Clinic"}]})
    _meta(c, edits.MIGRATED, None)
    _meta(c, ms.MIGRATED, None)


def records_file_range_limits(c):
    from server import profiles, records
    _file(profiles.data_path(c.pid), json.dumps({**_limit_results(), "costs": [], "milestones": []}).encode("ascii"))
    _meta(c, records.EDGES, None)


def lost_key_one_value(c):
    _store(c, {"events": [_visit(1), _visit(2)]})
    c.db.execute("UPDATE events SET body=? WHERE id=(SELECT MIN(id) FROM events)",
                 (_under(c, OLDER, json.dumps(_visit(1))),))
    c.older = OLDER


def cycle_owed(c):
    """Cycle tracking turned off, the app's part of the deletion not done yet."""
    from server import cycle_tracking, db as dbm
    with dbm.transaction(c.db):
        cycle_tracking.turn(c.db, c.pid, True, None)
    _health_export(c)
    with dbm.transaction(c.db):
        cycle_tracking.turn(c.db, c.pid, False, None)
    c.keeps_row = True


def _row(c, value):
    from server import ready
    _store(c, {"events": [_visit(1)]})
    _meta(c, ready.ROW, value)
    c.keeps_row = True


def _ready(**differs):
    from server import db as dbm
    return json.dumps({"schema": len(dbm.SCHEMA), "owed": [], "left": {}, "background": {"documents": 0}, "by": "0.4.2",
                       **differs})


def row_wrong_schema(c):
    _row(c, _ready(schema=77))


def row_older_by(c):
    _row(c, _ready(by="0.4.1"))


def row_owed(c):
    _row(c, _ready(owed=["milestones"]))


def row_junk(c):
    _row(c, "junk{")


def row_not_an_object(c):
    _row(c, "[]")


def linked_build(c):
    """A profile linked to a setup build that was made since the last start."""
    from server import config
    path = os.path.join(config.BUILD_DIR, "data.json")
    _file(path, json.dumps({"events": [_visit(1)], "details": {}, "labs": [], "costs": [],
                            "milestones": []}).encode("ascii"))
    os.utime(path, (0, 0))   # the build is known by its time: the one the packed folder has
    c.db.execute("UPDATE profiles SET linked_build=1 WHERE id=?", (c.pid,))


def housekeeping(c):
    """Something for each thing every start tidies."""
    from server import crypto, db as dbm, insurance, journal_photos, updater, uploads
    old = dbm.now() - 30 * 86400

    def sealed(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        crypto.write_file(path, b"made-up, left behind\n")
    # an upload abandoned half-way, a folder no upload owns, a half-made import's
    up = uploads.create(c.db, c.pid, c.uid)
    uploads.add_file(c.db, c.pid, up, "made-up.txt", io.BytesIO(b"made-up, half sent\n"))
    c.db.execute("UPDATE uploads SET created=? WHERE id=?", (old, up))
    sealed(_own(c, "uploads", "99", "made-up"))
    sealed(_own(c, "imported", ".new-made-up", "data.json"))
    sealed(_own(c, "previews", "999"))
    # a journal photo of an entry never saved, and photos nothing names
    _insert(c.db, "journal_photos", profile_id=c.pid, file="made-up-pending.img", created=old)
    sealed(os.path.join(journal_photos.folder(c.pid), "made-up-pending.img"))
    sealed(os.path.join(journal_photos.folder(c.pid), "made-up-unnamed.img"))
    sealed(os.path.join(insurance.folder(c.pid), "made-up-unnamed.img"))
    # a decrypted copy a hard stop left
    _file(os.path.join(tempfile.gettempdir(), "sanguity-upload-made-up", "export.txt"), b"made-up record text\n")
    # runs, an update and a reading a stop interrupted
    _insert(c.db, "backup_runs", kind="backup", state="running")
    _insert(c.db, "offsite_runs", state="running")
    dbm.meta_set(c.db, updater.META, json.dumps({"run": "made-up", "at": old}))
    path = _own(c, "files", "made-up.pdf")
    sealed(path)
    _insert(c.db, "documents", id="made-up-document", profile_id=c.pid, path=crypto.enc(path), ext="pdf")
    _insert(c.db, "document_text", doc_id="made-up-document", state="reading", tries=9)
    # a payments file left waiting in review
    waiting = _upload(c, [("made-up.ofx", b"made-up\n")])
    _insert(c.db, "jobs", profile_id=c.pid, upload_id=waiting, state="preview", importer="payments-ofx", created=old,
            confirmed_by=None)
    # what has only just come, which has to stay: a photo, an upload half sent, a payments file in review
    _insert(c.db, "journal_photos", profile_id=c.pid, file="made-up-fresh.img", created=dbm.now() - 60)
    sealed(os.path.join(journal_photos.folder(c.pid), "made-up-fresh.img"))
    up = uploads.create(c.db, c.pid, c.uid)
    uploads.add_file(c.db, c.pid, up, "made-up.txt", io.BytesIO(b"made-up, still being sent\n"))
    fresh = _upload(c, [("made-up-fresh.ofx", b"made-up, just sent\n")])
    _insert(c.db, "jobs", profile_id=c.pid, upload_id=fresh, state="preview", importer="payments-ofx",
            created=dbm.now() - 60, confirmed_by=None)
    # someone who has lost their access, with a link and a feed of the profile
    gone = _account(c, "made-up-former")
    _insert(c.db, "share_links", profile_id=c.pid, created_by=gone, expires=dbm.now() + 86400, revoked=None)
    _insert(c.db, "calendar_feeds", profile_id=c.pid, user_id=gone)
    c.keeps_row = True


def interrupted_job(c):
    """One import stopped while it was read, one while its confirmed review was saved."""
    from server import crypto, jobs
    first, second = (_upload(c, [(f"made-up-{n}.txt", f"made-up {n}\n".encode("ascii"))]) for n in (1, 2))
    read = jobs.submit(c.db, c.pid, first, c.uid)
    saving = jobs.submit(c.db, c.pid, second, c.uid)
    c.db.execute("UPDATE jobs SET state='running' WHERE id=?", (read,))
    c.db.execute("UPDATE jobs SET state='running', stage='saving' WHERE id=?", (saving,))
    path = jobs.preview_path(c.pid, saving)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    crypto.write_file(path, b'{"data": {"events": []}}')
    c.keeps_row = True


def deleting_profile(c):
    from server import profiles
    _store(c, {"events": [_visit(1)]})
    _upload(c, [("made-up.txt", b"made-up, still the profile's\n")])
    folder = profiles.profile_dir(c.pid)
    os.replace(folder, os.path.join(os.path.dirname(folder), f"{profiles.DELETING}{c.pid}"))
    c.keeps_row = True


def _unsettled(c):
    _store(c, {"events": [_visit(1)]})


def missing_key(c):
    _unsettled(c)
    c.remove_key = True


def missing_key_settled(c):
    _store(c, {"events": [_visit(1)]})
    c.remove_key = c.keeps_row = True


def wrong_key(c):
    _unsettled(c)
    c.wrong_key = True


def newer_schema(c):
    _unsettled(c)
    c.db.execute("PRAGMA user_version=999")


def damaged_pepper(c):
    """Nothing sealed but the pepper to tell the key by, and it is damaged."""
    c.damaged = True
    _meta(c, "pepper", _damaged("made up"))


def damaged_database(c):
    _unsettled(c)
    c.damaged = c.damage_database = True


def _restore_stopped(c, moved):
    """A restore stopped part-way, on a folder whose row says ready."""
    from server import backup, config
    _store(c, {"events": [_visit(1)]})
    os.makedirs(os.path.join(config.DATA_DIR, ASIDE))
    _file(os.path.join(config.DATA_DIR, backup.UNDER_WAY), json.dumps(
        {"backup": "made-up.tar.gz", "aside": ASIDE, "existed": ["sanguity.db", "profiles"],
         "moved": moved}).encode("ascii"))
    c.keeps_row = True


def unfinished_restore(c):
    _restore_stopped(c, [])


def unfinished_restore_moved(c):
    """...with the database moved aside already: a start mustn't make a new one in its place."""
    _restore_stopped(c, ["sanguity.db"])
    c.move_database = True


def unknown_folder(c):
    """A profile's folder this database never gave out."""
    from server import profiles
    _unsettled(c)
    _file(os.path.join(profiles.profile_dir(c.pid + 6), "made-up.txt"), b"not this database's\n")


def lost_older_key(c):
    """Two records sealed with a key whose line has gone from the key file."""
    _store(c, {"events": [_visit(1), _visit(2)]})
    for (n,) in c.db.execute("SELECT id FROM events ORDER BY id").fetchall():
        c.db.execute("UPDATE events SET body=? WHERE id=?", (_under(c, OLDER, json.dumps(_visit(n))), n))
    c.older = OLDER


def old_missing_key(c):
    _old("0.2.0")(c)
    c.remove_key = True


def old_wrong_key(c):
    _old("0.2.0")(c)
    c.wrong_key = True


old_missing_key.unpacks = old_wrong_key.unpacks = True


def _old(version):
    def build(c):
        """The archive unpacked into the data folder, its stored paths (old_installs._move_paths' work) turned back."""
        import old_installs
        from server import config, crypto, db as dbm
        with tarfile.open(os.path.join(c.fixtures, "old-installs", version + ".tar.gz"), "r:gz") as tar:
            for member in tar.getmembers():
                top, _, rest = member.name.partition("/")
                if ".." in rest.split("/"):   # never outside the data folder
                    raise ValueError(f"{version}: a member's name leaves its folder")
                if top == "data" and member.isreg():
                    _file(os.path.join(config.DATA_DIR, *rest.split("/")), tar.extractfile(member).read())
                elif member.name == "key":
                    _file(config.KEY_FILE, tar.extractfile(member).read())
        crypto.keyring.reset()
        crypto.keyring.load()
        db = dbm.connect()
        stored, old_installs.DATA_AS = old_installs.DATA_AS, config.DATA_DIR
        try:
            old_installs._move_paths(db, crypto, stored)
            _fill(db)
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            old_installs.DATA_AS = stored
            db.close()
        for folder, _, names in os.walk(config.DATA_DIR):   # as an older version left them (keep_private tightens)
            os.chmod(folder, 0o755)
            for name in names:
                os.chmod(os.path.join(folder, name), 0o644)
    build.unpacks = True
    return build


REPAIRS = (profile_numbers, environment_settings, encryption, record_keys, medication_keys, lab_name_matches,
           lab_result_keys, records_files, lab_range_limits, settings_files, watch_data, connected_sources, lab_names,
           key_documents, corrections, milestones, uploaded_exports, uploaded_health_data)
REFUSED = (missing_key, missing_key_settled, wrong_key, newer_schema, damaged_pepper, damaged_database,
           unfinished_restore, unfinished_restore_moved, unknown_folder, lost_older_key, old_missing_key, old_wrong_key)
OTHERS = (records_file_range_limits, damaged_rows, lost_key_one_value, owed, cycle_owed, row_wrong_schema,
          row_older_by, row_owed, row_junk, row_not_an_object, linked_build, housekeeping, interrupted_job, deleting_profile)
BUILDERS = {**{"repair-" + f.__name__.replace("_", "-"): f for f in REPAIRS},
            **{"old-" + v: _old(v) for v in OLD},
            **{f.__name__.replace("_", "-"): f for f in OTHERS},
            **{"refused-" + f.__name__.replace("_", "-"): f for f in REFUSED}}
