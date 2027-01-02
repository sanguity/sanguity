"""What the tables of what a person says and types about costs share: a profile made up of claims, payments, documents
and what is typed beside them, and 0.4.2's own routes and its loading of an export asked about it. Random words are
counted, and no version is written down: a step says it as "now"."""
import base64, contextlib, hashlib, json, os, sqlite3, sys, tempfile, time, types
from datetime import datetime, timezone

from ._meds import ROOT

NOON = 1794744000   # 2026-11-15T12:00:00Z
MADE = 1794700000
DAYS = ["2025-01-01", "2025-07-01", "2026-01-01", "2026-01-02", "2026-06-30", "2026-07-01", "2026-10-01", "2026-10-02", "2026-10-20", "2026-11-01",
        "2026-11-15", "2026-12-31", "2027-01-01", "2024-02-29", "2023-03-01", "2200-12-31", "1900-01-01"]
ODD_DAYS = ["", "soon", "2026-02-30", "2026-1-01", "2201-01-01", "1899-12-31", "2026-W01-1", "20260101", "2026-01-01\n", " 2026-01-01",
            "\uff12026-01-01", "9999-06-01", "0001-01-01"]
AMOUNTS = [0, 1, 50, 12.5, 30, 80, 100, 2.675, 1.005, 0.005, 10000000, 1999.99, "0", "50", "12.50", "12,50", "1,250", "1,250.00", "$30", " 80 ", "1 250", "12,5",
           "10,000,000"]
ODD_AMOUNTS = [None, "", -1, -0.001, 10000000.01, "1,2,3", "12,5000", "lots", "-5", "1.234,50", "\u0661\u0662", "1e5", ".", "1, 250", "9" * 60, " ", "-0",
               "$", "0,500", "x" * 50 + ","]
TABLES = ("cost_marks", "cost_plans", "cost_bills", "claim_appeals", "insurance_plans", "doc_links", "doc_catalog")
ENTRIES = TABLES[1:5]
PEOPLE = {1: ("owner", "owner", 0), 2: ("editor", "editor", 0), 3: ("viewer", "viewer", 0), 4: ("elsewhere", None, 0), 5: ("asleep", "viewer", 1)}
PARTS = ("corrections", "photos", "costPlans", "costBills", "insurance", "appeals", "costPlansLeft", "here", "photos_missing")

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
JPEG = base64.b64decode("/9j/4AATSkZJRgABAQAAAQABAQF/f3//4QA6RXhpZgAASUkqAAgAAAADAA8BAgAEAAAAQ2FtABIBAwABAAAABgAAACWIBAABAAAAAAAAAAAAAAD/4QAiaHR0cDovL25zLmFkb2JlLm"
                        "NvbS94YXAvMS4wLwBHUFP/4gASSUNDX1BST0ZJTEUAbWFkZf/+AAltYWRlIHVw/9sAQwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
                        "AAAAAAAAAAAAAAAAAAAA/9oACAEBAAA/ACr/ACr/2WFmdGVy")
WEBP = base64.b64decode("UklGRmoAAABXRUJQVlA4WAoAAAAMAAAAAAAAAAAAVlA4TAUAAAAvAAAAAABFWElGMgAAAElJKgAIAAAAAwAPAQIABAAAAENhbQASAQMAAQAAAAYAAAAliAQAAQAAAAAAAAAAAAAAWE1QIAMAAABHUFMA")
GIF, HEIC = b"GIF89a" + b"\0" * 20, b"\0\0\0\x18ftypheic" + b"\0" * 20
PICTURES = {"png": PNG, "jpeg": JPEG, "webp": WEBP}
ODD_PICTURES = {"gif": GIF, "heic": HEIC, "cut": PNG[:40], "words": b"not a picture", "none": b""}


def doc(n):
    return str(n) * 22


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import main   # noqa: F401 - first: the routes are read by it
    from server import (appeals, atrest, clock, config, costplan, crypto, db as dbm, doccat, export, insurance, oop, records, routes_appeals, routes_costs,
                        routes_insurance, stale)
    return types.SimpleNamespace(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- what is there

def entry(i, body, **more):
    return {"id": i, "profile_id": 1, "body": body, "created_by": 2, "created_name": "editor", "created": MADE + i, "changed_by": None, "changed_name": None,
            "changed": None, **more}


def claim(n, day, owe, prov="Made Clinic", key=True, **more):
    body = {"t": day + "T09:00:00", "k": "claim", "title": f"Made-up claim {n}", **({"key": f"made:{n}"} if key else {})}
    return {"id": n, "profile_id": 1, "import_id": 1, "body": body, "detail": {"type": "claim", "provider": prov, **more.pop("detail", {})},
            "cost": {"id": n, "d": day, "billed": 200, "paid": 10, "owe": owe, "prov": prov, **more}, "cost_seq": n, "key_hash": ""}


def document(n, imp, kind="document", key=True):
    body = {"t": "2026-10-04T09:00:00", "k": kind, "title": "A made-up letter", **({"key": f"made:letter{n}"} if key else {})}
    return {"id": n, "profile_id": 1, "import_id": imp, "body": body, "detail": {"type": "file", "url": f"/api/profiles/1/documents/{doc(n)}"}, "cost": None,
            "cost_seq": None, "key_hash": ""}


def payment(key, day, amount, payee="Made Clinic", **more):
    return {"d": day, "amount": amount, "payee": payee, **({"key": key} if key else {}), **more}


def a_profile(events=None, payments=(), **more):
    """The rows of a profile of three imports; more: whole rows by their table"""
    events = [claim(1, "2026-10-01", 50), claim(2, "2026-10-05", 30.0), document(9, 3)] if events is None else events
    imports = [{"id": i, "profile_id": 1, "at": MADE + i, "origin": "upload", "format": f, "meta": {}, "synced": None, "connection_id": None, "note": None,
                "name": None, "created_by": None} for i, f in ((1, "manual"), (2, "payments-csv"), (3, "manual"))]
    for i, pays in enumerate((payments[0::2], payments[1::2])):
        if pays:
            imports[i]["meta"] = {"outOfPocket": {"payments": list(pays)}}
    documents = [{"id": doc(e["id"]), "profile_id": 1, "path": f"/made/up/{e['id']}.pdf", "ext": "pdf", "import_id": e["import_id"], "sha": None, "rules_run": 0}
                 for e in events if e["detail"].get("url")]
    return {"imports": imports, "events": events, "documents": documents, **more}


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self):
        s = self.s = server()
        s.crypto.keyring.hand_over([bytes(range(32, 64))])
        db = self.db = sqlite3.connect(":memory:", isolation_level=None, factory=s.dbm.Connection)
        db.row_factory = sqlite3.Row
        s.dbm.upgrade(db)
        db.execute("PRAGMA foreign_keys=OFF")
        s.dbm.meta_set(db, "pepper", s.crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
        s.atrest.load_pepper(db)
        for uid, (name, _, off) in PEOPLE.items():
            db.execute("INSERT INTO users(id, username, pw_hash, created, disabled) VALUES (?, ?, 'made-up', ?, ?)", (uid, name, MADE, off))

    @contextlib.contextmanager
    def held(self, at, phone):
        """The clock, the random words, the edition, a data folder of its own, and the answers without the records"""
        s, self.at, self.n = self.s, at, 0
        import secrets
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

        def counted(nbytes=None):
            self.n += 1
            return f"{self.n:0{2 * nbytes}x}"
        plain = lambda db, pid, reply, status=200: reply   # noqa: E731
        with tempfile.TemporaryDirectory() as data:
            new = ((s.clock, "today", lambda: datetime.fromtimestamp(self.at, timezone.utc).date()), (s.dbm, "now", lambda: self.at),
                   (s.clock, "shown", lambda t: t), (secrets, "token_hex", counted), (s.config, "PHONE", phone), (s.config, "DATA_DIR", data),
                   (s.routes_appeals, "_reply", plain), (s.routes_costs, "_oop", lambda *_: {}), (s.routes_costs, "_bill_reply", lambda *_: {}),
                   (s.main, "_audit", lambda *_, **__: None))
            old = [(m, k, getattr(m, k)) for m, k, _ in new]
            for m, k, v in new:
                setattr(m, k, v)
            try:
                yield
            finally:
                for m, k, v in old:
                    setattr(m, k, v)
                os.environ.pop("TZ")
                if zone is not None:
                    os.environ["TZ"] = zone
                time.tzset()

    def put(self, rows):
        s, db = self.s, self.db
        s.records.forget()
        for t in ("profiles", "memberships", "activity", "imports", "events", "documents", *TABLES):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("INSERT INTO profiles(id, name, created, records_rev) VALUES (1, 'Made up', ?, 1)", (MADE,))
        for uid, (_, role, _) in PEOPLE.items():
            if role:
                db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES (?, 1, ?)", (uid, role))
        for table, all_of in rows.items():
            for row in all_of:
                row = {k: s.crypto.enc(v) if k in ("path", "target_key", "key") else
                       s.records._enc(v) if k in ("body", "detail", "meta", "cost", "value") and v is not None else v for k, v in row.items()}
                db.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))

    def link(self, i, key, **ref):
        """A row that links the document of a key to a record typed here"""
        s, db = self.s, self.db
        return {"id": i, "profile_id": 1, "doc_hash": s.doccat.key_hash(db, key), "rec_hash": s.doccat.rec_hash(db, ref), "body": {"doc": key, "rec": ref},
                "state": "linked", "created_by": 2, "created": MADE}

    def tables(self):
        """{table: [[id, what it holds, who made it and when, who changed it and when, and of a card its photos]]}"""
        s, out = self.s, {}
        opened = lambda text: json.loads(s.crypto.dec(text))   # noqa: E731
        for t in TABLES:
            rows = self.db.execute(f"SELECT * FROM {t} ORDER BY id").fetchall()
            if t == "cost_marks":
                out[t] = [[r["id"], s.crypto.dec(r["target_key"]), opened(r["value"]), r["created_by"], r["at"]] for r in rows]
            elif t == "doc_catalog":
                out[t] = [[r["id"], s.crypto.dec(r["key"]), opened(r["body"]), *(r[k] for k in ("created_by", "created", "changed_by", "changed"))] for r in rows]
            elif t == "doc_links":
                out[t] = [[r["id"], opened(r["body"])["rec"], r["state"]] for r in rows]
            else:
                out[t] = [[r["id"], opened(r["body"]), *(r[k] for k in ("created_by", "created_name", "created", "changed_by", "changed_name", "changed")),
                           *([self.photo(r, side) for side in ("front", "back")] if t == "insurance_plans" else [])] for r in rows]
        return out

    def photo(self, row, side):
        """A side's photo as its kind and its bytes' hash"""
        if row[side] is None:
            return None
        data = self.s.crypto.read_file(self.s.insurance._path(1, row[side]))
        return [row[side + "_type"], hashlib.sha256(data).hexdigest()[:16]]

    def files(self):
        folder = self.s.insurance.folder(1)
        return len(os.listdir(folder)) if os.path.isdir(folder) else 0

    def version(self, table, was, eid):
        if was != "now":
            return "0" * 20 if was == "old" else was
        row = self.db.execute(f"SELECT body, changed FROM {table} WHERE id=?", (eid,)).fetchone()
        return self.s.stale.rev(row) if row else ""

    def step(self, x):
        s, db = self.s, self.db
        x = dict(x)
        do, uid, eid = x.pop("do"), x.pop("by", 2), x.pop("id", None)
        c, a, i = s.routes_costs, s.routes_appeals, s.routes_insurance
        who = {"id": uid, "username": PEOPLE[uid][0], "is_admin": 0}
        request, response = types.SimpleNamespace(client=types.SimpleNamespace(host="127.0.0.1")), types.SimpleNamespace(headers={})
        table = {"plan": "cost_plans", "bill": "cost_bills", "appeal": "claim_appeals", "card": "insurance_plans"}.get(do.split(".")[0])
        if "was" in x:
            x["was"] = self.version(table, x["was"], eid)
        if do == "mark":
            return c.mark(1, c.Mark(**x), request, response, who, db)["mark"]
        if do == "plan.add":
            return c.add_plan(1, c.Plan(**x), request, response, who, db)
        if do == "plan.change":
            return c.change_plan(1, eid, c.Plan(**x), request, response, who, db)
        if do == "plan.remove":
            return c.remove_plan(1, eid, request, response, who, db)
        if do == "bill.add":
            return c.add_bill(1, c.Bill(**x), request, response, who, db)
        if do == "bill.change":
            return c.change_bill(1, eid, c.Bill(**x), request, response, who, db)
        if do == "bill.remove":
            return c.remove_bill(1, eid, request, response, who, db)
        if do == "appeal.add":
            return a.add(1, a.NewAppeal(**x), request, who, db)
        if do == "appeal.change":
            return a.change(1, eid, a.Appeal(**x), request, who, db)
        if do == "appeal.remove":
            return a.remove(1, eid, request, who, db)
        if do == "appeal.show":
            return a.show(1, eid, a.Show(**x), request, who, db)
        listed = lambda got: {**got, "plans": [{k: v for k, v in p.items() if k != "rev"} for p in got["plans"]]} if "plans" in got else got   # noqa: E731
        if do == "card.add":
            return listed(i.add(1, i.Plan(**x), request, who, db))
        if do == "card.change":
            return listed(i.change(1, eid, i.Plan(**x), request, who, db))
        if do == "card.remove":
            return listed(i.remove(1, eid, request, who, db))
        if do == "card.photo":
            i.need(db, who, 1, "editor")
            try:
                return i._store(db, 1, eid, x["side"], base64.b64decode(x["data"]), who, "127.0.0.1")
            except ValueError as error:
                raise i.HTTPException(getattr(error, "status", 400), str(error)) from None
        return listed(i.drop_photo(1, eid, x["side"], request, who, db))

    def case(self, rows, steps, phone=False):
        """A line: the rows, the steps, and for each step what it was answered, the tables it changed, how many activity lines there are and
        what the last says, the records' revision and how many photos' files"""
        from fastapi import HTTPException
        given, said = {"phone": phone, "rows": rows, "steps": steps}, []
        with self.held(NOON, phone):
            self.put(rows)
            before = self.tables()
            for x in steps:
                self.at += 60
                try:
                    answer = self.step(x)
                except HTTPException as error:
                    field = getattr(error, "field", None)
                    answer = [error.status_code, error.detail, *([field] if field else [])]
                now = self.tables()
                line = self.db.execute("SELECT COUNT(*), MAX(id) FROM activity WHERE action != 'access.denied'").fetchone()
                detail = self.db.execute("SELECT detail FROM activity WHERE id=?", (line[1],)).fetchone()
                rev = self.db.execute("SELECT records_rev FROM profiles").fetchone()[0]
                changed = {t: v for t, v in now.items() if json.dumps(v) != json.dumps(before[t])}
                said.append([answer, changed, line[0], detail and json.loads(self.s.crypto.dec(detail[0])), rev, self.files()])
                before = now
        return json.dumps([given, said], separators=(",", ":"))

    def load(self, rows, data, photos):
        """A line: the rows, an export's data and its photos by name, and its loading's refusal, or what it counted and the tables then"""
        given = {"rows": rows, "data": data, "photos": {k: base64.b64encode(v).decode("ascii") for k, v in photos.items()}}
        with self.held(NOON, False):
            self.put(rows)
            written = []
            try:
                with self.s.dbm.transaction(self.db):
                    counted = self.s.export.restore(self.db, 1, data, photos.get, written)
            except ValueError as error:
                return json.dumps([given, str(error)], separators=(",", ":"))
            counted = {k: counted[k] for k in PARTS}
            return json.dumps([given, [counted, self.tables(), self.files()]], separators=(",", ":"))
