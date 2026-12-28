#!/usr/bin/env python3
"""Access is asked again where it is written (docs/security-review.md, "Access while a write waits").

What need() and the admin check let a request in by is asked again inside dbm.transaction, right after the write lock is
taken: the session is still there and its account enabled (else 401), the role on the profile still what the route
asked (else 404 or 403), an admin still an enabled admin (else 403). Nothing is written when it has ended.

- The mechanism: each answer, with the access ended in the moment before the lock; a request that asked about several
  profiles or for a role lower after a higher; a write no request made (nothing asked); the checks go with their
  connection; a refusal leaves the request free to take back what it wrote already.
- Every write route, found from the app's own route list: the access ended in the moment before its first write lock,
  once removed, once lowered to viewer, once with the account disabled; an admin's once demoted and once disabled.
  Expected: the refusal and nothing written. A route that the sweep can't ask (it needs a record made first) is listed
  in NOT_ASKED with why; one that answers differently, answering otherwise: none.
- The writes that are made a piece at a time (an upload's file, a photo): nothing is kept once access has ended.

Fictional data only.

  python3 tests/test_access_at_the_write.py
"""
import contextlib, stat, io, json, logging, os, re, shutil, struct, sys, tempfile, threading, time, unittest, zlib
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-access-write-test-")
os.environ["CONNECTED_SOURCES"] = "1"
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), SANGUITY_WATCH_KEYS=os.path.join(TMP, "watch-keys", "keys.json"),
                  PASSWORD_MIN_LENGTH="12", SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"))
for d in ("records", "keys", "backups", "watch-keys"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi import HTTPException   # noqa: E402
from fastapi.routing import APIRoute   # noqa: E402
from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, crypto, db as dbm, jobs, main, ocr, profiles as prof, records, server_settings, uploads   # noqa: E402
from datetime import date, timedelta   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"olive": "harbour lantern pebble crow", "eddie": "seventeen quiet orange kites", "rex": "maple tunnel brisk saddle",
      "ada": "a stranger to every record"}
WRITES = {"POST", "PUT", "PATCH", "DELETE"}

# Routes the sweep can't reach a write of, by pattern, each with why: they answer before any write (a POST that only
# reads, a record or a service the sweep doesn't set up, nothing to change). The mechanism is the same for them (the
# tests above); the suites of their own areas (test_doc_rules, test_documents_add, test_uploads, test_connections,
# test_backup...) ask them with what they need. A route not matching one of these, and not reached, fails the sweep.
UNGUARDED = []
NOT_ASKED = [
    (r"/(documents/search|emergency/preview|insurance/read|summary/(pdf|preview|lab-day)|shl/inspect)$",
     "a POST that reads and answers; it writes nothing"),
    (r"/edits/result-day$", "saves a change to a lab result, which needs one imported first; its write is in dbm.transaction, which the edits suite asks"),
    (r"^(POST|PUT|DELETE|PATCH) /api/(offsite|backups)", "needs the off-site storage or a backup made; the backup and off-site suites ask them"),
    (r"/connect|/connections|^POST /api/profiles/\{pid\}/shl/import", "needs a connected source or a SMART Health Link to read, both over the network (SmartLink asks the link's)"),
    (r"^(POST|PUT|DELETE|PATCH) /api/(outside|provider-directory|users/\{uid\}/oidc)|install/(oidc/test|notify|updates|ocr/(languages/\{name\}|download)|taken)",
     "needs a service on the network (a sign-in provider, a notification server, the update check, a language file)"),
    (r"/jobs/\{jid\}/(reread|scan)$", "needs an import read as a spreadsheet or a scan; Waiting asks each way it saves"),
    (r"/uploads/\{upload_id\}/finish|read-results", "needs an upload with a file in it, or text recognition"),
    (r"/keydocs|/links/|/supply|/appeals$|/labmaps/undo|/install/\{key\}/effects|/costs/mark", "needs a record of a kind the sweep's profile lacks (a key document, a claim, a medication in use, a lab name)"),
    (r"install/(reset|defaults)", "answers 200 and writes nothing when the section is already as it was"),
    (r"/api/connect/sources", "a connected source's setup, which needs one made"),
    (r"/settings/install/demo", "the demo profile, which this install lacks"),
]
# What a viewer may do on a profile, for themself: these alone may ask no more than a viewer's role. Any other write
# route that asks for only that fails the sweep: a change to the profile asks for the role that may make it.
VIEWERS_OWN = [
    (r"/calendar(/rotate|/\{feed_id\})?$", "their own calendar feed"),
    (r"/emergency/(pdf|image)$", "the emergency card, to print"),
    (r"/doc-views$", "their own saved views of Documents"),
    (r"/appeals/\{aid\}/show$", "whether an appeal shows in their own lists"),
    (r"/(latest|news)/seen$", "their own marker of what they've seen"),
    (r"/prep(/|$)", "their own things to bring up at a visit"),
]


def routes():
    def walk(rs):
        for r in rs:
            if hasattr(r, "original_router"):
                yield from walk(r.original_router.routes)
            else:
                yield r
    return [r for r in walk(main.app.routes) if isinstance(r, APIRoute) and r.path.startswith("/api/")]


def gate_of(route):
    names, todo = set(), list(route.dependant.dependencies)
    while todo:
        d = todo.pop()
        names.add(getattr(d.call, "__name__", ""))
        todo.extend(d.dependencies)
    return "admin" if "admin" in names else "user" if names & {"user", "settled", "any_user"} else "none"


def sample(schema, defs, depth=0):
    """A value that fits a JSON schema, as plainly as it can be made (the sweep only needs a request that reaches its write)."""
    if "$ref" in schema:
        return sample(defs[schema["$ref"].split("/")[-1]], defs, depth)
    for k in ("anyOf", "oneOf"):
        if k in schema:
            opts = [o for o in schema[k] if o.get("type") != "null"]
            return sample(opts[0], defs, depth) if opts else None
    if "allOf" in schema:
        return sample(schema["allOf"][0], defs, depth)
    if "enum" in schema:
        return schema["enum"][0]
    t = schema.get("type")
    if t == "object" or "properties" in schema:
        if depth > 3:
            return {}
        req = schema.get("required", [])
        return {k: sample(v, defs, depth + 1) for k, v in schema.get("properties", {}).items() if k in req}
    if t == "array":
        return [sample(schema["items"], defs, depth + 1)] if schema.get("minItems") and "items" in schema else []
    if t == "integer":
        return max(schema.get("minimum", 1), 1)
    if t == "number":
        return 1
    if t == "boolean":
        return False
    return "x" * max(schema.get("minLength", 1), 1)


def body_for(route):
    f = route.body_field
    if f is None:
        return None
    model = f.field_info.annotation
    if not hasattr(model, "model_json_schema"):
        return {}
    schema = model.model_json_schema()
    return sample(schema, schema.get("$defs", {}))


def png(c=0):
    raw = b"".join(b"\0" + bytes([c, 0, 0]) * 8 for _ in range(8))
    ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")


D = lambda n: (date.today() + timedelta(days=n)).isoformat()
DATA = {"built": "2026-11-01T00:00:00+00:00", "source": "fictional",
        "events": [{"id": 1, "t": D(-30) + "T09:00:00", "k": "visit", "title": "Annual physical", "sub": "Dr. Fictional Example"}],
        "labs": [{"name": "Hemoglobin", "unit": "g/dL", "panel": "CBC", "n": 1, "txt": [], "pts": [[D(-30) + "T08:00:00", 13.1, 12, 16, ""]]}],
        "upcoming": [{"t": D(12) + "T10:30:00", "title": "Follow-up visit", "who": "Dr. Fictional Example", "where": "Riverside Clinic"}]}

BUNDLE = {"resourceType": "Bundle", "type": "collection", "entry": [
    {"resource": {"resourceType": "Patient", "id": "p1", "name": [{"family": "Example", "given": ["Olive"]}], "birthDate": "1980-01-01"}},
    {"resource": {"resourceType": "Observation", "id": "o1", "status": "final",
                  "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "laboratory"}]}],
                  "code": {"coding": [{"system": "http://loinc.org", "code": "718-7", "display": "Hemoglobin"}], "text": "Hemoglobin"},
                  "subject": {"reference": "Patient/p1"}, "effectiveDateTime": "2026-11-20T08:00:00Z",
                  "valueQuantity": {"value": 13.1, "unit": "g/dL", "system": "http://unitsofmeasure.org", "code": "g/dL"}}}]}

CTX = None


def setUpModule():
    global CTX
    CTX = TestClient(main.app, base_url="http://testserver").__enter__()


def tearDownModule():
    CTX.__exit__(None, None, None)
    shutil.rmtree(TMP, True)


def client():
    return TestClient(main.app, base_url="http://testserver")


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db = dbm.connect()
        cls.db = db
        cls.uid = {n: (db.execute("SELECT id FROM users WHERE username=?", (n,)).fetchone() or
                       (accounts.create(db, n, password=pw, is_admin=n in ("ada", "rex"))[0],))[0] for n, pw in PW.items()}
        for n in ("ada", "rex"):   # an admin's own second factor
            db.execute("UPDATE users SET totp_secret=? WHERE id=?", (crypto.enc("JBSWY3DPEHPK3PXP"), cls.uid[n]))
        cls.c = {n: cls.session(n)[0] for n in PW}

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    @classmethod
    def session(cls, who):
        """A new session for who, the account enabled, as a sign-in makes it: (client, session id)."""
        from server import security as sec
        cls.db.execute("UPDATE users SET disabled=0 WHERE id=?", (cls.uid[who],))
        token, now = sec.new_token(), dbm.now()
        sid = cls.db.execute("INSERT INTO sessions(token_hash, user_id, created, last_seen, expires, ip, agent, verified_at, idp_mfa)"
                             " VALUES(?,?,?,?,?,?,?,?,0)", (sec.token_hash(token), cls.uid[who], now, now, now + 3600, "testclient", "", now)).lastrowid
        c = client()
        c.cookies.set("sg_session", token)
        return c, sid

    def profile(self, role="owner", name="Olive Example (fictional)"):
        pid = prof.create_profile(self.db, name, owner_id=self.uid["olive"])
        self.db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, ?)", (self.uid["eddie"], pid, role))
        return pid

    def signed_in(self, who):
        return self.session(who)


def ended(db, how, uid, pid):
    """The access gone, as an admin or an owner would end it, by another connection."""
    if how == "removed":
        db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (uid, pid))
    elif how == "viewer":
        db.execute("UPDATE memberships SET role='viewer' WHERE user_id=? AND profile_id=?", (uid, pid))
    elif how == "disabled":
        db.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    elif how == "demoted":
        db.execute("UPDATE users SET is_admin=0 WHERE id=?", (uid,))
    elif how == "signed out":
        db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


class Made:
    """What a profile of the sweep holds, made the first time a route asks for it: ids of an upload, a document, a plan,
    a medication... (as a person makes them, through the routes)."""
    def __init__(self, test, pid):
        self.t, self.pid, self.c, self._ids = test, pid, test.c["olive"], {}
        self.base = f"/api/profiles/{pid}"

    def do(self, method, path, want=(200, 201, 202), **kw):
        r = self.c.request(method, self.base + path, headers=H, **kw)
        assert r.status_code in want, (method, path, r.status_code, r.text[:200])
        try:
            return r.json()
        except ValueError:
            return {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in self._ids:
            self._ids[name] = getattr(self, "make_" + name)()
        return self._ids[name]

    def make_data(self):
        db = dbm.connect()
        with dbm.transaction(db):
            records.store(db, self.pid, DATA, "dataset")
        db.close()
        return True

    def make_upload(self):   # ready, holding a picture
        self.data
        up = self.do("POST", "/uploads")["id"]
        self.do("PUT", f"/uploads/{up}/files?path=a.png", content=png(5))
        self.do("POST", f"/uploads/{up}/finish")
        return up

    def make_receiving(self):   # still receiving
        return self.do("POST", "/uploads")["id"]

    def make_doc(self):
        up = self.upload
        self.do("POST", "/documents/add", json={"upload": up, "files": ["a.png"], "title": "Letter"})
        db = dbm.connect()
        d = db.execute("SELECT id FROM documents WHERE profile_id=?", (self.pid,)).fetchone()[0]
        db.close()
        return d

    def make_entry(self):
        return self.do("POST", "/journal", json={"kind": "note", "t": D(-1), "note": "x"})["id"]

    def make_plan(self):
        return self.do("POST", "/insurance", json={"name": "Plan", "member": "M-1"})["id"]

    def make_medkey(self):
        self.do("POST", "/medications/own", json={"name": "Fictionol", "start": D(-50)})
        return json.loads(records.served(dbm.connect(), self.pid))["medications"][-1]["key"]

    def make_own(self):
        return self.do("POST", "/medications/own", json={"name": "Fictionol", "start": D(-50)})["id"]

    def make_reminder(self):
        self.do("POST", "/medications/reminders", json={"med": self.medkey, "times": ["08:00"], "days": ["mo"], "start": D(-3)})
        db = dbm.connect()
        r = db.execute("SELECT id FROM med_reminders WHERE profile_id=?", (self.pid,)).fetchone()[0]
        db.close()
        return r

    def make_dose(self):
        self.do("POST", "/medications/doses", json={"med": self.medkey, "t": D(-1) + "T08:00", "status": "taken"})
        db = dbm.connect()
        r = db.execute("SELECT id FROM med_doses WHERE profile_id=?", (self.pid,)).fetchone()[0]
        db.close()
        return r

    def make_family(self):
        return self.do("POST", "/family/own", json={"relation": "mother", "conditions": [{"name": "Hay fever"}]})["id"]

    def make_event(self):
        self.data
        return json.loads(records.served(dbm.connect(), self.pid))["events"][0]["id"]

    def make_tag(self):
        return self.do("POST", "/doc-tags", json={"name": "Tag", "colour": 1})["tag"]["id"]

    def make_rule(self):
        self.do("POST", "/doc-rules", json={"match": "any", "field": "either", "words": "letter", "tags": [self.tag], "on": True})
        db = dbm.connect()
        r = db.execute("SELECT id FROM doc_rules WHERE profile_id=?", (self.pid,)).fetchone()[0]
        db.close()
        return r

    def make_job(self):   # an import read from a small bundle and waiting in its review
        up = self.do("POST", "/uploads")["id"]
        self.do("PUT", f"/uploads/{up}/files?path=bundle.json", content=json.dumps(BUNDLE).encode())
        self.do("POST", f"/uploads/{up}/finish")
        jid = self.do("POST", f"/uploads/{up}/import")["id"]
        for _ in range(300):
            if self.do("GET", f"/jobs/{jid}")["state"] == "preview":
                return jid
            time.sleep(0.1)
        raise AssertionError("the import never reached its review")

    def make_import_(self):
        self.data
        db = dbm.connect()
        r = db.execute("SELECT MAX(id) FROM imports WHERE profile_id=?", (self.pid,)).fetchone()[0]
        db.close()
        return r


def added_language():   # weakened: a file named as a language's, which is all removing one needs
    os.makedirs(ocr.LANG_DIR, exist_ok=True)
    with open(os.path.join(ocr.LANG_DIR, "deu.traineddata"), "wb") as f:
        f.write(b"fictional language file")
    return "deu"


def overrides():
    """(url parts, body, query) for the routes that need more than a plain body: what a real request names. Anything
    else is asked with the plainest body its model takes."""
    def own(m):
        return {"relation": "mother", "conditions": [{"name": "Hay fever"}]}
    return {
        "PATCH /api/settings": lambda m, u: ({}, {"require_2fa": True}, {}),
        "DELETE /api/profiles/{pid}": lambda m, u: ({}, {"confirm_name": m.name}, {}),
        "DELETE /api/profiles/{pid}/documents/{doc}": lambda m, u: ({"doc": m.doc}, None, {}),
        "DELETE /api/profiles/{pid}/uploads/{upload_id}": lambda m, u: ({"upload_id": m.receiving}, None, {}),
        "DELETE /api/profiles/{pid}/insurance/{iid}/{side}": lambda m, u: ({"iid": m.plan, "side": "front"}, None, {}),
        "PUT /api/profiles/{pid}/insurance/{iid}/{side}": lambda m, u: ({"iid": m.plan, "side": "front"}, "png", {}),
        "PUT /api/profiles/{pid}/insurance/{iid}": lambda m, u: ({"iid": m.plan}, {"name": "Plan 2", "member": "M-2"}, {}),
        "POST /api/profiles/{pid}/insurance": lambda m, u: ({}, {"name": "Plan 3", "member": "M-3"}, {}),
        "DELETE /api/profiles/{pid}/settings/{key}": lambda m, u: ({"key": "journal.groups"}, None, {}),
        "PUT /api/profiles/{pid}/settings/{key}": lambda m, u: ({"key": "journal.groups"}, {"value": []}, {}),
        "PUT /api/profiles/{pid}/settings/{key}/name": lambda m, u: ({"key": "labNicknames"}, {"name": "Fictional lab", "to": "x"}, {}),
        "POST /api/profiles/{pid}/uploads/{upload_id}/finish": lambda m, u: ({"upload_id": m.receiving}, None, {}),
        "POST /api/profiles/{pid}/uploads/{upload_id}/import": lambda m, u: ({"upload_id": m.upload}, None, {}),
        "PUT /api/profiles/{pid}/uploads/{upload_id}/files": lambda m, u: ({"upload_id": m.receiving}, b"hello", {"path": "b.txt"}),
        "POST /api/profiles/{pid}/documents/add": lambda m, u: ({}, {"upload": m.upload, "files": ["a.png"], "title": "Letter"}, {}),
        "POST /api/profiles/{pid}/documents/{doc}/read-results": lambda m, u: ({"doc": m.doc}, None, {}),
        "PUT /api/profiles/{pid}/documents/{doc}/details": lambda m, u: ({"doc": m.doc}, {"note": "late"}, {}),
        "POST /api/profiles/{pid}/doc-rules/{rid}/apply": lambda m, u: ({"rid": m.rule}, {"dry": False}, {}),
        "POST /api/profiles/{pid}/jobs/{jid}/confirm": lambda m, u: ({"jid": m.job}, {}, {}),
        "POST /api/profiles/{pid}/jobs/{jid}/discard": lambda m, u: ({"jid": m.job}, None, {}),
        "POST /api/profiles/{pid}/manual": lambda m, u: ({}, {"items": [{"kind": "visit", "date": "2026-04-01", "title": "Visit typed in"}], "save": True}, {}),
        "POST /api/profiles/{pid}/imports/{iid}/undo": lambda m, u: ({"iid": m.import_}, None, {}),
        "POST /api/profiles/{pid}/family/own": lambda m, u: ({}, own(m), {}),
        "PUT /api/profiles/{pid}/family/own/{eid}": lambda m, u: ({"eid": m.family}, own(m), {}),
        "POST /api/profiles/{pid}/medications/own": lambda m, u: ({}, {"name": "Other", "start": D(-2)}, {}),
        "PUT /api/profiles/{pid}/medications/own/{eid}": lambda m, u: ({"eid": m.own}, {"name": "Renamed", "start": D(-2)}, {}),
        "POST /api/profiles/{pid}/medications/reminders": lambda m, u: ({}, {"med": m.medkey, "times": ["09:00"], "days": ["tu"], "start": D(-3)}, {}),
        "PUT /api/profiles/{pid}/medications/reminders/{rid}": lambda m, u: ({"rid": m.reminder}, {"med": m.medkey, "times": ["10:00"], "days": ["we"], "start": D(-3)}, {}),
        "PATCH /api/profiles/{pid}/medications/reminders/{rid}": lambda m, u: ({"rid": m.reminder}, {"state": "paused"}, {}),
        "POST /api/profiles/{pid}/medications/doses": lambda m, u: ({}, {"med": m.medkey, "t": D(-1) + "T09:00", "status": "taken"}, {}),
        "POST /api/profiles/{pid}/links": lambda m, u: ({}, {"sections": ["visits"], "hours": 2}, {}),
        "PUT /api/profiles/{pid}/members": lambda m, u: ({}, {"username": "rex", "role": "viewer"}, {}),
        "POST /api/profiles/{pid}/settings/reset": lambda m, u: ({}, {"section": "journal"}, {}),
        "POST /api/users": lambda m, u: ({}, {"username": "newcomer", "is_admin": False}, {}),
        "PATCH /api/users/{uid}": lambda m, u: ({"uid": u["other"]}, {"disabled": True}, {}),
        "DELETE /api/users/{uid}": lambda m, u: ({"uid": u["other"]}, {"confirm_name": "other", "force": True}, {}),
        "PATCH /api/profiles/{pid}/medications/reminders/{rid}": lambda m, u: ({"rid": m.reminder}, {"paused": True}, {}),
        "POST /api/profiles/{pid}/journal/group": lambda m, u: ({}, {"group": "skin", "t": D(-1), "items": [{"title": "Itch", "severity": 3}]}, {}),
        "POST /api/profiles/{pid}/person/heights": lambda m, u: ({}, {"date": D(-1), "cm": 170}, {}),
        "PUT /api/profiles/{pid}/medications/doses/{did}": lambda m, u: ({"did": m.dose}, {"med": m.medkey, "t": D(-1) + "T09:00", "status": "skipped"}, {}),
        "PUT /api/profiles/{pid}/costs/mark": lambda m, u: ({}, {"event": m.event, "hsa": "HSA"}, {}),
        "PUT /api/settings/install/{key}": lambda m, u: ({"key": "security.profiles"}, {"value": "admins"}, {}),
        "PUT /api/settings/install/defaults/{key}": lambda m, u: ({"key": "dates.format"}, {"value": None}, {}),
        "POST /api/settings/install/reset": lambda m, u: ({}, {"section": "sync", "confirm": None}, {}),
        "PUT /api/settings/install/oidc": lambda m, u: ({}, {"issuer": "https://id.example.org", "client_id": "app"}, {}),
        "PUT /api/settings/install/restart/values": lambda m, u: ({}, {"values": {"UPLOAD_MAX_FILE_MB": 1234}, "confirm": True}, {}),
        "DELETE /api/settings/install/ocr/languages/{code}": lambda m, u: ({"code": added_language()}, None, {}),
        "POST /api/ownerless/{pid}/owner": lambda m, u: ({"pid": u["ownerless"]}, {"username": "olive"}, {}),
    }


class Mechanism(Fixture):
    def asked(self, db, user, *calls):
        for pid, role in calls:
            main.need(db, user, pid, role)

    def user(self, who, sid):
        return self.db.execute("SELECT s.id AS sid, u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.id=?", (sid,)).fetchone()

    def test_each_way_access_ends_is_refused_under_the_lock(self):
        for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401), ("signed out", 401)):
            pid = self.profile("editor")
            c, sid = self.signed_in("eddie")
            db = dbm.connect()
            self.asked(db, self.user("eddie", sid), (pid, "editor"))
            ended(self.db, how, self.uid["eddie"], pid)
            with self.assertRaises(HTTPException) as e:
                with dbm.transaction(db):
                    db.execute("UPDATE profiles SET name='Late (fictional)' WHERE id=?", (pid,))
            self.assertEqual(e.exception.status_code, want, how)
            self.assertFalse(db.in_transaction, "rolled back")
            self.assertNotEqual(self.db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Late (fictional)")
            db.close()

    def test_access_that_holds_is_not_in_the_way(self):
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (pid, "editor"))
        with dbm.transaction(db):
            db.execute("UPDATE profiles SET name='Kept (fictional)' WHERE id=?", (pid,))
        self.assertEqual(self.db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Kept (fictional)")
        db.close()

    def test_every_profile_asked_about_is_asked_again(self):
        first, second = self.profile("editor"), self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (first, "viewer"), (second, "editor"))
        ended(self.db, "removed", self.uid["eddie"], second)
        with self.assertRaises(HTTPException) as e, dbm.transaction(db):
            pass
        self.assertEqual(e.exception.status_code, 404)
        db.close()

    def test_a_lower_role_asked_after_a_higher_keeps_the_higher(self):
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (pid, "editor"), (pid, "viewer"))
        ended(self.db, "viewer", self.uid["eddie"], pid)
        with self.assertRaises(HTTPException) as e, dbm.transaction(db):
            pass
        self.assertEqual(e.exception.status_code, 403)
        db.close()

    def test_a_write_no_request_made_asks_nothing(self):
        pid = self.profile("editor")
        db = dbm.connect()   # a job, the schedule, start-up, manage: nothing asked on its connection
        ended(self.db, "removed", self.uid["eddie"], pid)
        with dbm.transaction(db):
            db.execute("UPDATE profiles SET name='Job (fictional)' WHERE id=?", (pid,))
        self.assertEqual(self.db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0], "Job (fictional)")
        db.close()

    def test_what_was_asked_in_a_transaction_is_not_kept(self):   # it was read under the lock just then
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        with dbm.transaction(db):
            self.asked(db, self.user("eddie", sid), (pid, "editor"))
        self.assertIsNone(db.asked)
        db.close()

    def test_the_checks_go_with_their_connection(self):   # no table keyed by an id a later connection could be given
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (pid, "editor"))
        self.assertTrue(db.asked)
        db.close()
        self.assertFalse(dbm.connect().asked, "a connection starts with nothing asked")

    def test_after_a_refusal_the_request_may_take_back_what_it_wrote(self):
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (pid, "editor"))
        ended(self.db, "removed", self.uid["eddie"], pid)
        with self.assertRaises(HTTPException), dbm.transaction(db):
            pass
        with dbm.transaction(db):   # the clean-up of what the request made before the lock (an upload's file)
            db.execute("UPDATE profiles SET name='Cleaned (fictional)' WHERE id=?", (pid,))
        db.close()

    def test_a_request_that_ends_its_own_access_may_write_again(self):   # leaving a profile, then its log
        pid = self.profile("editor")
        c, sid = self.signed_in("eddie")
        db = dbm.connect()
        self.asked(db, self.user("eddie", sid), (pid, "editor"))
        with dbm.transaction(db):
            db.execute("DELETE FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["eddie"], pid))
            dbm.forget_access(db)
        with dbm.transaction(db):
            db.execute("UPDATE profiles SET name='Logged (fictional)' WHERE id=?", (pid,))
        db.close()

    def test_an_admin_demoted_or_disabled_is_refused_in_the_admin_words(self):
        for how in ("demoted", "disabled"):
            c, sid = self.signed_in("rex")
            self.db.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.uid["rex"],))
            db = dbm.connect()
            u = self.user("rex", sid)
            db.asked_admin, db.recheck = (u["id"], sid), main._recheck_access
            ended(self.db, how, self.uid["rex"], None)
            with self.assertRaises(HTTPException) as e, dbm.transaction(db):
                pass
            self.assertEqual(e.exception.status_code, 403, how)
            db.close()

    def test_the_admin_check_keeps_what_it_let_in(self):
        c, sid = self.signed_in("ada")
        db = dbm.connect()
        u = self.user("ada", sid)
        main.admin(mock.Mock(url=mock.Mock(path="/x")), u, db)
        self.assertEqual(db.asked_admin, (u["id"], sid))
        db.close()


class Routes(Fixture):
    """Every write route, found from the app's own route list."""
    OVERRIDES = None

    def sweep(self, route, method, who, how, role):
        pid = self.profile(role)
        made, extra = Made(self, pid), {}
        made.name = self.db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]

        class Others:   # an account and an ownerless profile, made when a route names them
            def __getitem__(_, k):
                if k == "other":
                    return accounts.create(self.db, "other", password="another long fictional phrase")[0] if not self.db.execute(
                        "SELECT 1 FROM users WHERE username='other'").fetchone() else self.db.execute("SELECT id FROM users WHERE username='other'").fetchone()[0]
                return prof.create_profile(self.db, "Nobody's (fictional)")
        key = f"{method} {route.path}"
        parts, body, query = ({}, body_for(route), {})
        if (o := (self.OVERRIDES or overrides()).get(key)):
            parts, body, query = o(made, Others())
        params = {k: str(parts.get(k, pid if k == "pid" else 1)) for k in route.param_convertors}
        url = route.path.format(**params)
        c, sid = self.signed_in(who)
        db_ = dbm.connect()
        real, state = dbm.transaction, {}

        @contextlib.contextmanager
        def late(conn):   # weakened: the access ends in the moment before the write lock is taken
            if "asked" not in state and (conn.asked or conn.asked_admin):   # a request's: no job's or schedule's has any
                state["asked"] = dict(conn.asked or {}), conn.asked_admin
                if how != "control":
                    ended(self.db, how, self.uid[who], pid)
            with real(conn) as x:
                yield x
        # what the sweep's profile holds, and the tables that belong to no profile: whole (the import worker, running
        # for earlier sweeps, writes only a profile's own rows)
        own = {r[0] for r in self.db.execute("SELECT m.name FROM sqlite_master m, pragma_table_info(m.name) p "
                                             "WHERE m.type='table' AND p.name='profile_id'")}
        tables = [r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                  if r[0] not in ("sessions", "users", "memberships", "upload_files") and (how == "control" or r[0] != "meta")]   # (upload_files: its uploads rows are counted)
        count = lambda: {t: self.db.execute(f"SELECT COUNT(*), TOTAL(LENGTH(CAST(rowid AS TEXT))), TOTAL(LENGTH(v)) FROM {t}" if t == "meta" else f"SELECT COUNT(*), TOTAL(LENGTH(CAST(rowid AS TEXT))) FROM {t}" + (f" WHERE profile_id={pid}" + (" AND state<>'discarded'" if t == "uploads" else "") if t in own else "")).fetchone()[:]
                         for t in tables}
        count_, waiting = count, {}

        def states():   # where each import waiting in its review is: one saved or cancelled is written (the others' change on their own)
            if "ids" not in waiting:
                waiting["ids"] = [r[0] for r in self.db.execute("SELECT id FROM jobs WHERE profile_id=? AND state='preview'", (pid,))]
            return self.db.execute(f"SELECT GROUP_CONCAT(state) FROM jobs WHERE id IN ({','.join('?' * len(waiting['ids']))})", waiting["ids"]).fetchone()[0]
        count = lambda: {**count_(), "waiting imports": states(), "server-settings.json": (open(server_settings.path(), "rb").read() if os.path.exists(server_settings.path()) else None),
                                  "languages": sorted(os.listdir(ocr.LANG_DIR)) if os.path.isdir(ocr.LANG_DIR) else []}
        before = count()
        with mock.patch.object(dbm, "transaction", late):   # weakened: access ends just before the lock is taken; the real transaction runs
            kw = {"content": png(1)} if body == "png" else {"content": body} if isinstance(body, bytes) else {"json": body}
            r = c.request(method, url, headers=H, params=query, **kw)
        db_.close()
        return r, state, before, count()

    def test_every_write_route_asks_again_under_the_lock(self):
        asked, reached = [], []
        for route in routes():
            gate = gate_of(route)
            if gate == "none" or not (route.methods & WRITES):
                continue
            if not ("{pid}" in route.path or gate == "admin"):
                continue
            for method in sorted(route.methods & WRITES):
                key = f"{method} {route.path}"
                if os.environ.get("SWEEP_ONLY") and os.environ["SWEEP_ONLY"] not in key:
                    continue
                scenarios = [("rex", "demoted", "owner"), ("rex", "disabled", "owner")] if gate == "admin" else \
                    [("eddie", "removed", "owner"), ("eddie", "viewer", "owner"), ("eddie", "disabled", "owner")]
                kept = {t: self.db.execute(f"SELECT * FROM {t}").fetchall() for t in ("meta", "settings")}
                # (not the route that restarts the server: with access intact it does)
                control = self.sweep(route, method, scenarios[0][0], "control", "owner") if key != "POST /api/settings/install/restart" else None
                if os.path.exists(server_settings.path()):   # (the file of settings for the next start)
                    os.remove(server_settings.path())
                with dbm.transaction(self.db):   # (in one step: an import saving in the background writes meta too)
                    for t, rows in kept.items():   # what a route that succeeds changes for everyone is put back
                        self.db.execute(f"DELETE FROM {t}")
                        for row in rows:
                            self.db.execute(f"INSERT INTO {t} VALUES({','.join('?' * len(row))})", tuple(row))
                if control and control[0].status_code < 300 and "asked" not in control[1] and control[2] != control[3]:
                    UNGUARDED.append(key)   # wrote with no transaction on its connection
                for who, how, role in scenarios:
                    if who == "rex":
                        self.db.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.uid["rex"],))
                    r, state, before, after = self.sweep(route, method, who, how, role)
                    if "asked" not in state:
                        asked.append(key)   # answered before any write lock
                        continue
                    reached.append(key)
                    said, admin_ = state["asked"]
                    expect = {"removed": (404,), "viewer": (403, 404), "disabled": (403,) if who == "rex" else (401,), "demoted": (403,)}[how]   # an admin's refusal is in the admin's words
                    if how == "viewer" and said and all(v == "viewer" for v in said.values()):
                        self.assertTrue(any(re.search(pat, key) for pat, _ in VIEWERS_OWN),
                                        f"{key} asks no more than a viewer's role: the role its change needs, or list it in VIEWERS_OWN with why")
                        continue
                    self.assertIn(r.status_code, expect, f"{how} {key}: {r.status_code} {r.text[:150]}")
                    self.assertEqual({t: v for t, v in after.items() if v != before[t]}, {}, f"{how} {key}: written")
        unreached = sorted(set(asked) - set(reached))
        why = {k: next((w for pat, w in NOT_ASKED if re.search(pat, k)), None) for k in unreached}
        self.assertEqual([k for k, w in why.items() if not w], [], "a route whose write the sweep can't reach: make its request "
                         "in overrides(), or list why in NOT_ASKED")
        self.assertEqual(UNGUARDED, [], "routes that write with no transaction, so no access asked again under the lock")
        self.assertGreater(len(set(reached)), 130, "the sweep reached too few routes")


class Waiting(Fixture):
    """Each way an import waiting in its review is changed (save, read again, decide, cancel): access asked again where
    the change is written, and a job whose access has ended is left waiting as it was."""
    sweep = Routes.sweep
    OVERRIDES = None
    JOBS = "/api/profiles/{pid}/jobs/{jid}/"

    def craft(self, m, importer=None, summary=None, preview=None):
        jid = m.job
        if preview is not None:
            crypto.write_file(jobs.preview_path(m.pid, jid), crypto.utf8(json.dumps(preview)))
        if importer:
            self.db.execute("UPDATE jobs SET importer=? WHERE id=?", (importer, jid))
        if summary is not None:
            self.db.execute("UPDATE jobs SET summary=? WHERE id=?", (crypto.enc(json.dumps(summary)), jid))
        return jid

    def cases(self):
        """(label, route, how the waiting job is made, the body sent)"""
        csv = {"importer": "payments-csv"}
        cols = {"a.csv": {"lookup_headers": ["Date", "Test", "Value", "Unit"], "files": ["a.csv"]}}
        offered = {"lists": [{"key": "categories", "items": [{"name": "Food"}]}], "flags": []}
        return [
            ("save", "confirm", {}, {}),
            ("cancel", "discard", {}, None),
            ("read the other way", "reread", {**csv, "summary": {"signs": {"a.csv": {"out": "negative"}}}}, {"money_out": {"a.csv": "positive"}}),
            ("match again", "reread", {**csv, "summary": {"csv_columns": {"a.csv": {}}}}, {"match_again": True}),
            ("matched columns", "reread", {**csv, "summary": {"columns": cols}},
             {"columns": {"a.csv": {"0": "date", "1": "test", "2": "value", "3": "unit"}}}),
            ("chosen from", "reread", {"importer": "payments-firefly", "summary": {"choices": offered}}, {"choose": {"categories": ["Food"]}}),
            ("decided", "scan", {"importer": "scan-labs", "preview": {"scan": {"report": {}}}}, {"confirm": ["h1"]}),
        ]

    def ask(self, label, route, made, body, who, how):
        key = f"POST {self.JOBS}{route}"
        self.OVERRIDES = {key: lambda m, u: ({"jid": self.craft(m, **made)}, body, {})}
        found = next(r for r in routes() if f"POST {r.path}" == key)
        with contextlib.ExitStack() as stack:
            if route == "scan":   # weakened: what a scanned read's decision is made of; the write it ends in is the real one
                stack.enter_context(mock.patch.object(jobs, "_decided", lambda scan, body, who: {"rows": [], "unread": [], "report": {}}))   # weakened: as above
                stack.enter_context(mock.patch.object(jobs, "_rebuilt", lambda mod, scan, reported: ({}, [])))   # weakened: no picture is read
                stack.enter_context(mock.patch.object(jobs.registry, "check", lambda x: None))   # weakened: nothing to check in what isn't there
                stack.enter_context(mock.patch.object(jobs, "_plans", lambda *a, **k: ({}, {})))   # weakened: no lab names to plan
                stack.enter_context(mock.patch.object(jobs, "_report", lambda *a, **k: {}))   # weakened: no review to write
            return self.sweep(found, "POST", who, how, "editor")

    def test_each_change_asks_again_where_it_is_saved(self):
        for label, route, made, body in self.cases():
            r, state, before, after = self.ask(label, route, made, body, "eddie", "control")
            self.assertLess(r.status_code, 300, f"{label}: {r.status_code} {r.text[:150]}")
            self.assertIn("asked", state, f"{label}: the change is written with no transaction, so access isn't asked again")
            for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401), ("signed out", 401)):
                r, state, before, after = self.ask(label, route, made, body, "eddie", how)
                self.assertIn("asked", state, f"{how}, {label}: the change is written with no transaction")
                self.assertEqual(r.status_code, want, f"{how}, {label}: {r.text[:150]}")
                self.assertEqual({t: v for t, v in after.items() if v != before[t]}, {}, f"{how}, {label}: written")


class Pieces(Fixture):
    """What is taken in pieces (an upload's file, a photo) is read before the write lock: once access has ended there,
    nothing is kept for the profile and nothing is left on disk."""
    def ended_before_lock(self, how, send, prepare=None):
        pid = self.profile("editor")
        made = Made(self, pid)
        c, sid = self.signed_in("eddie")
        upload = made.receiving
        ready = prepare(made) if prepare else None   # (made before the access ends: what the request writes to is already there)
        real, fired = dbm.transaction, []

        @contextlib.contextmanager
        def late(conn):   # weakened: the access ends in the moment before the write lock is taken
            if not fired and conn.asked:
                fired.append(1)
                ended(self.db, how, self.uid["eddie"], pid)
            with real(conn) as x:
                yield x
        files = lambda: sorted(os.path.join(d, f) for d, _, fs in os.walk(prof.profile_dir(pid)) for f in fs)
        before = files()
        with mock.patch.object(dbm, "transaction", late):   # weakened: access ends just before the lock is taken; the real transaction runs
            r = send(c, pid, upload) if prepare is None else send(c, pid, ready)
        self.assertTrue(fired, "its write was reached")
        return r, before, files(), pid, upload

    def test_an_upload_file_is_kept_for_no_one_once_access_has_ended(self):
        for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401)):
            r, before, after, pid, upload = self.ended_before_lock(
                how, lambda c, pid, up: c.put(f"/api/profiles/{pid}/uploads/{up}/files?path=late.txt", headers=H, content=b"fictional late file"))
            self.assertEqual(r.status_code, want, how)
            self.assertEqual(after, before, "nothing written is left on disk")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM upload_files WHERE upload_id=?", (upload,)).fetchone()[0], 0, how)
            self.assertEqual(self.db.execute("SELECT files FROM uploads WHERE id=?", (upload,)).fetchone()[0], 0, how)

    def test_a_journal_photo_is_kept_for_no_one_once_access_has_ended(self):
        for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401)):
            r, before, after, pid, _ = self.ended_before_lock(
                how, lambda c, pid, up: c.put(f"/api/profiles/{pid}/journal/photos", headers=H, content=png(7)))
            self.assertEqual(r.status_code, want, how)
            self.assertEqual(after, before, "nothing written is left on disk")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM journal_photos WHERE profile_id=?", (pid,)).fetchone()[0], 0, how)

    def test_an_insurance_photo_is_kept_for_no_one_once_access_has_ended(self):
        for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401)):
            r, before, after, pid, _ = self.ended_before_lock(
                how, lambda c, pid, plan: c.put(f"/api/profiles/{pid}/insurance/{plan}/front", headers=H, content=png(8)),
                prepare=lambda made: made.plan)
            self.assertEqual(r.status_code, want, how)
            self.assertEqual(after, before, "nothing written is left on disk")


class SignInAlone(Fixture):
    """A request let in by the sign-in alone (no profile asked) is asked again where it writes: a session that ended while
    it waited for the write lock makes nothing and is given nothing."""
    def waiting(self, who, send, how):
        """send(client) run while another connection holds the write lock; the access ends in that transaction."""
        c, sid = self.signed_in(who)
        hold, out = dbm.connect(), {}
        hold.execute("BEGIN IMMEDIATE")
        t = threading.Thread(target=lambda: out.update(r=send(c)))
        t.start()
        time.sleep(1.0)   # weakened: the request is let in and then waits for the lock; if it is slower, it is refused sooner
        try:
            ended(hold, how, self.uid[who], None)
        finally:
            hold.execute("COMMIT")
            hold.close()
        t.join(30)
        return out["r"]

    def test_a_new_notification_address_is_not_given_to_a_session_that_has_ended(self):
        from server import notify
        topic = lambda: (self.db.execute("SELECT topic FROM notify_topics WHERE user_id=?", (self.uid["eddie"],)).fetchone() or [None])[0]
        with mock.patch.object(notify, "url", lambda: "http://127.0.0.1:9"):   # weakened: a notification server is set; nothing is sent to it
            self.waiting("eddie", lambda c: c.post("/api/me/notify/topic", headers=H), "control")
            for how in ("signed out", "disabled"):
                before = topic()
                r = self.waiting("eddie", lambda c: c.post("/api/me/notify/topic", headers=H), how)
                self.assertEqual(r.status_code, 401, f"{how}: {r.text[:150]}")
                self.assertNotIn("topic", r.text, how)
                self.assertEqual(topic(), before, f"{how}: an address was made")

    def test_a_profile_is_not_made_by_a_session_that_has_ended(self):
        for how in ("signed out", "disabled"):
            before = self.db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
            r = self.waiting("eddie", lambda c: c.post("/api/profiles", headers=H, json={"name": f"Late {how} (fictional)"}), how)
            self.assertEqual(r.status_code, 401, f"{how}: {r.text[:150]}")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM profiles").fetchone()[0], before, f"{how}: a profile was made")

    def test_signing_out_the_others_is_not_done_by_a_session_that_has_ended(self):
        mine, _ = self.signed_in("eddie")
        r = self.waiting("eddie", lambda c: c.post("/api/sessions/revoke-others", headers=H), "signed out")
        self.assertEqual(r.status_code, 401, r.text)
        self.assertNotIn("revoked", r.text)

    def test_the_settings_for_the_next_start_are_as_they_were_when_their_log_fails(self):
        from server import routes_settings
        c, _ = self.signed_in("rex")
        self.db.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.uid["rex"],))
        path = server_settings.path()
        if os.path.exists(path):
            os.remove(path)
        with mock.patch.object(routes_settings, "_log", side_effect=RuntimeError("fictional")), self.assertRaises(RuntimeError):   # weakened: the log can't be written
            c.put("/api/settings/install/restart/values", headers=H, json={"values": {"UPLOAD_MAX_FILE_MB": 1234}, "confirm": True})
        self.assertFalse(os.path.exists(path), "no file of settings is left that nothing logged")
        r = c.put("/api/settings/install/restart/values", headers=H, json={"values": {"UPLOAD_MAX_FILE_MB": 1235}, "confirm": True})
        self.assertEqual(r.status_code, 200, r.text)
        first = open(path, "rb").read()
        with mock.patch.object(routes_settings, "_log", side_effect=RuntimeError("fictional")), self.assertRaises(RuntimeError):   # weakened: the log can't be written
            c.put("/api/settings/install/restart/values", headers=H, json={"values": {"UPLOAD_MAX_FILE_MB": 1236}, "confirm": True})
        self.assertEqual(open(path, "rb").read(), first, "the earlier file is back")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        os.remove(path)

    def test_a_refused_change_leaves_the_settings_file_alone(self):
        """One that can't be read is kept as it is, and so is what another admin saved while this request waited."""
        c, _ = self.signed_in("rex")
        self.db.execute("UPDATE users SET is_admin=1 WHERE id=?", (self.uid["rex"],))
        path = server_settings.path()
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        put = lambda n: c.put("/api/settings/install/restart/values", headers=H, json={"values": {"UPLOAD_MAX_FILE_MB": n}, "confirm": True})
        with open(path, "wb") as f:
            f.write(b"{ not a settings file")
        self.assertEqual(put(1234).status_code, 400)
        self.assertEqual(open(path, "rb").read(), b"{ not a settings file")
        os.remove(path)
        real, saved = dbm.transaction, []

        @contextlib.contextmanager
        def late(conn):
            if not saved:
                server_settings.change({"UPLOAD_MAX_FILE_MB": 1500}, by="another admin (fictional)")
                saved.append(open(path, "rb").read())
                ended(self.db, "demoted", self.uid["rex"], None)
            with real(conn) as c:
                yield c
        with mock.patch.object(dbm, "transaction", late):   # weakened: another admin saves, and this one's access ends, just before the lock; the real one runs
            self.assertEqual(put(1600).status_code, 403)
        self.assertEqual(open(path, "rb").read(), saved[0], "the other admin's change stays")

    def test_a_profile_is_made_for_a_session_that_holds(self):
        r = self.waiting("eddie", lambda c: c.post("/api/profiles", headers=H, json={"name": "Held (fictional)"}), "control")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.db.execute("SELECT role FROM memberships WHERE profile_id=? AND user_id=?",
                                         (r.json()["id"], self.uid["eddie"])).fetchone()[0], "owner")


class SmartLink(Fixture):
    """A SMART Health Link's import is read from the network first, and the job that reads what it brought is saved last:
    access that ended in between leaves no job."""
    def test_the_job_is_not_saved_once_access_has_ended(self):
        from server import outside, shl
        from types import SimpleNamespace
        for how, want in (("removed", 404), ("viewer", 403), ("disabled", 401)):
            pid = self.profile("editor")
            c, _ = self.signed_in("eddie")
            real = uploads.finish

            def finish(*a, **k):   # weakened: the access ends after the files are in and before the job is saved
                done = real(*a, **k)
                ended(self.db, how, self.uid["eddie"], pid)
                return done
            made = {"files": {"bundle.json": json.dumps(BUNDLE).encode()}, "cards": [], "notes": []}
            with contextlib.ExitStack() as stack:
                for where, name, answer in ((shl, "parse", SimpleNamespace(kind="card")), (shl, "describe", {"host": "issuer.example.org"}),
                                            (outside, "for_link", None), (shl, "card_items", []), (shl, "prepare", made)):
                    stack.enter_context(mock.patch.object(where, name, lambda *a, answer=answer, **k: answer))   # weakened: nothing is fetched; the link's answer is made here
                stack.enter_context(mock.patch.object(uploads, "finish", finish))   # weakened: the real one runs first (finish)
                r = c.post(f"/api/profiles/{pid}/shl/import", headers=H, json={"link": "shlink:/fictional", "confirm": True})
            self.assertEqual(r.status_code, want, f"{how}: {r.text[:150]}")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM jobs WHERE profile_id=?", (pid,)).fetchone()[0], 0, f"{how}: a job was saved")


class Ending(Fixture):
    """A request whose own write ends the access it was let in by is not refused for it, in the write or in what it logs."""
    def owned(self):
        pid = self.profile("owner")
        c, _ = self.signed_in("eddie")
        return pid, c

    def test_leaving_a_profile(self):
        pid, c = self.owned()
        self.assertEqual(c.delete(f"/api/profiles/{pid}/members/{self.uid['eddie']}", headers=H).status_code, 200)
        self.assertIsNone(self.db.execute("SELECT 1 FROM memberships WHERE user_id=? AND profile_id=?", (self.uid["eddie"], pid)).fetchone())

    def test_making_oneself_a_viewer(self):
        pid, c = self.owned()
        r = c.put(f"/api/profiles/{pid}/members", headers=H, json={"username": "eddie", "role": "viewer"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_deleting_a_profile(self):
        pid, c = self.owned()
        name = self.db.execute("SELECT name FROM profiles WHERE id=?", (pid,)).fetchone()[0]
        self.assertEqual(c.request("DELETE", f"/api/profiles/{pid}", headers=H, json={"confirm_name": name}).status_code, 200)
        self.assertIsNone(self.db.execute("SELECT 1 FROM profiles WHERE id=?", (pid,)).fetchone())


if __name__ == "__main__":
    unittest.main(verbosity=2)
