"""What the tables of corrections made by a person share (edits_made, edits_undone, edits_days, edits_back): made-up
records, and what 0.4.2's own routes (routes_edits.py) and its loading of an export (export.restore) do to their
corrections, one step after another.

A line is [given, said]: given {"phone", "rows", "steps"}, said one [answer, changed] a step, changed [table, id, the row
after, or null where it is gone], with the records' revision as the table "rev". A refusal is [status, words]; 500 is
what fails on a value that isn't one. What is drawn at random is counted instead."""
import base64, contextlib, copy, json, os, random, secrets, sqlite3, sys, time, types
from datetime import date, datetime, timezone

from . import _edits

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
AT = int(datetime(2026, 11, 15, 12, tzinfo=timezone.utc).timestamp())
MADE = 1794000000
TABLES = ("edits", "documents", "activity")
SEALED = {"target_key", "other_key", "value", "detail", "body", "meta", "path", "cost"}
TEXTS = {"target_key", "other_key", "path"}
SENT = ["2026-03-10", "2026-03-10T08:30", "2026-02-28T23:59:30", " 2026-03-08T02:30 ", "2026-03-09T00:00", "2026-11-16", "2026-11-17", "1899-12-31",
        "1900-01-01", "1900-01-02", "1970-01-01", "1980-06-14", "1980-06-13", "9999-12-31T23:59", "0001-01-01"]
ODD = ["", " ", "2026-02-30", "2026-3-1", "March", "2026-03-10T25:00", "2026-03-10T08", "2026-03-10 08:30", "2026-03-10T08:30Z", "2026-03-10T08:30:00.5",
       "2026-03-1\u0661", "2026-03-10T08:30:00+01:00", None]


def server():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import main   # noqa: F401 - first: the routes are read by it
    from server import atrest, clock, config, crossmatch, crypto, db as dbm, edits, export, look, records, routes_edits, units
    return types.SimpleNamespace(**{k: v for k, v in locals().items()})


# ---------------------------------------------------------------- what is there

def an_import(n, origin="upload", fmt="csv", name=None):
    return {"id": n, "profile_id": 1, "at": MADE + n, "origin": origin or "upload", "format": fmt or "csv", "meta": {}, "synced": None,
            "connection_id": None, "note": None, "name": name, "created_by": None}


def an_event(n, k, t, title, detail=None, imp=1, **more):
    return {"id": n, "profile_id": 1, "import_id": imp, "body": {"k": k, "t": t, "title": title, **more}, "detail": detail, "cost": None, "cost_seq": None,
            "key_hash": ""}


def labs_of(r, events, details):
    """The series and results of the lab events' rows, now and then one that is on no lab event"""
    series, results = {}, []
    for e in events:
        for row in (details.get(str(e["id"])) or {}).get("rows", ()) if e["k"] == "labitem" else ():
            if len(row) > 2 and r.random() < .95:
                series.setdefault((e["imp"], row[0], row[2]), []).append([e["t"], row[1]])
    if r.random() < .5:
        series.setdefault((1, "Glucose", "mg/dL"), []).append(["2026-03-07T09:00:00Z", "90"])
    out = []
    for n, ((imp, name, unit), points) in enumerate(series.items(), 1):
        s = {"name": name, "unit": unit, **({"key": f"made:{name}"} if r.random() < .4 else {}), "pts": [], "txt": []}
        for t, v in points:
            try:
                s["pts"].append([t, float(v), None, None, "", r.choice([v, v, ""]), "Made Lab"])
            except ValueError:
                s["txt"].append([t, v, "", ""])
        pts = s.pop("pts")
        if not s["txt"]:
            del s["txt"]
        out.append({"id": n, "profile_id": 1, "import_id": imp, "body": s, "key_hash": ""})
        results += [{"id": len(results) + k, "profile_id": 1, "import_id": imp, "series_id": n, "body": p} for k, p in enumerate(pts, 1)]
    return out, results


def rows_of(s, r, actions, share=.4, phone=False):
    data = _edits.records_of(r, share)
    while phone and any(e["k"] in ("med", "rx") for e in data["events"]):
        data = _edits.records_of(r, share)
    imports = [an_import(i, o, f, r.choice([None, "Made Up"])) for i, (o, f) in enumerate(_edits.ORIGINS, 1)]
    events = []
    for e in data["events"]:
        e.setdefault("imp", 1)
        body = {k: v for k, v in e.items() if k not in ("id", "imp")}
        events.append({**an_event(e["id"], "", "", ""), "import_id": e["imp"], "body": body, "detail": data["details"].get(str(e["id"]))})
    series, results = labs_of(r, data["events"], data["details"])
    made = []
    for n in range(1, 1 + (r.choice([0, 0, 1, 3, 5]) if actions else 0)):
        key, action, other, value = _edits.correction(r, s.edits, data, actions)
        if phone:   # (each says what its record was: 0.4.2 looks at them all where one doesn't)
            value.setdefault("was", {"k": "visit", "t": "2026-03-08T09:00:00", "title": "Office visit"})
        made.append(a_correction(s, n * 2, key, action, other, None if r.random() < .03 and not phone else value, by=r.choice([2, None])))
    documents = [{"id": i, "profile_id": 1, "path": "made up", "ext": "pdf", "import_id": None, "sha": sha, "rules_run": 0} for i, sha in _edits.DOCUMENTS]
    return {"imports": imports, "events": events, "series": series, "results": results, "documents": documents, "edits": made, "settings": settings_of(r)}


def settings_of(r):
    out = []
    if r.random() < .4:
        out.append({"id": 1, "key": "person.birthDate", "profile_id": 1, "user_id": None, "sealed": "1980-06-15"})
    if r.random() < .5:
        out.append({"id": 2, "key": "dates.timeZone", "profile_id": None, "user_id": 2, "value": r.choice(["America/New_York", "Pacific/Auckland", ""])})
    return [{"value": None, "sealed": None, "changed": MADE, "changed_by": None, **x} for x in out]


def a_correction(s, n, key, action, other, value, by=2, at=MADE):
    hashed = lambda k: None if k is None else s.edits.target_hash(k)   # noqa: E731
    return {"id": n, "profile_id": 1, "target": hashed(key), "target_key": key, "action": action, "other": hashed(other), "other_key": other, "value": value,
            "created_by": by, "at": at}


# ---------------------------------------------------------------- what is done

def an_edit(r, made, actions, phone):
    """The body of POST edits"""
    db, s = made.db, made.s
    ids = [x[0] for x in db.execute("SELECT id FROM events")]
    event = r.choice(ids * 8 + [99])
    action = r.choice(actions)
    out = {"event": event, "action": action}
    if action == "rename":
        out["title"] = r.choice([*_edits.TITLES, " Made anew ", "t" * 300, r.choice(["", " ", "t" * 301, None])])
    if action == "date":
        out["t"] = r.choice(SENT) if r.random() < .85 else r.choice(ODD)
    if action == "kind":
        out["k"] = r.choice(["contact", "procedure", "letter", "document", "visit", r.choice(["stay", "claim", "", None])])
    if action == "merge":
        out["other"] = r.choice(ids * 4 + [99, event, None])
    if action in ("rename", "kind") and r.random() < (.06 if phone else .5):
        try:
            alike = [x["id"] for x in s.edits.similar(db, 1, event)["items"]]
        except s.edits.EditError:
            alike = []
        out["also"] = r.choice([alike, alike, alike, alike[:1], alike + alike[:1] + [event], [event], [], alike + [r.choice(ids)]])
        if r.random() < (.5 if action == "kind" else .05):
            out["rule"] = True
    elif r.random() < .03:
        out.update(also=[ids[0]], rule=True)
    return {"do": "edit", "body": out}


def a_day(r, made):
    """The body of POST edits/result-day"""
    db, s = made.db, made.s
    moved = [x[0] for x in db.execute("SELECT id FROM edits WHERE action='result_day'")]
    day = r.choice(["2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09", "2026-03-09", "2026-03-10", r.choice([*SENT, *(x for x in ODD if x is not None)])])
    more = r.choice([{}, {}, {"days": r.choice([0, 1, 2, -1, 400, 4_000_001])}, {"days": 1, "mins": r.choice([-60, 60, 0, 1440, 1441])}])
    if moved and r.random() < .35:
        every = [x[0] for x in db.execute("SELECT id FROM edits")]
        return {"do": "day", "body": {"day": day, "edit": r.choice(moved * 6 + every + [99]), **more}}
    points = [(x, p) for x in (s.records.assemble(db, 1) or {}).get("labs") or [] for f in ("pts", "txt") for p in x.get(f) or []]
    if not points:
        return {"do": "day", "body": {"day": day, "imp": 1, "test": "ALT", "t": "2026-03-07", "value": "5"}}
    x, p = r.choice(points)
    shown = s.crossmatch._shown(p)
    out = {"day": r.choice([day, day, day, p[0][:10]]), "imp": x.get("imp"), "test": r.choice([x["name"], s.units.test_of(x)]), "unit": r.choice([x.get("unit") or "", None]), "t": p[0],
           "value": r.choice([shown, shown, f" {shown} ", shown + "0" if "." in shown else shown]), **more}
    if r.random() < .12:
        out[r.choice(["imp", "test", "t", "value", "unit"])] = None
    elif r.random() < .08:
        out.update(r.choice([{"test": "No such"}, {"imp": 9}, {"value": "77"}, {"unit": "kg"}, {"t": "2026-03-07"}, {"test": ""}]))
    return {"do": "day", "body": out}


def an_arrival(r, made):
    """Another import, mostly of the same source as one there and with entries like its own"""
    db, s = made.db, made.s
    of = r.choice([dict(x) for x in db.execute("SELECT id, origin, format FROM imports")])
    n = db.execute("SELECT MAX(id) FROM imports").fetchone()[0] + 1
    top = db.execute("SELECT MAX(id) FROM events").fetchone()[0]
    like = [json.loads(s.crypto.dec(x[0])) for x in db.execute("SELECT body FROM events WHERE import_id=?", (of["id"],))]
    like = [x for x in like if x.get("k") not in ("lab", "labitem")]
    events = []
    for k, x in enumerate(r.sample(like, min(len(like), 2)), 1):
        x = {k: v for k, v in x.items() if k in ("k", "title")}
        if made.titles and r.random() < .5:
            x["title"] = r.choice(made.titles)
        events.append({**an_event(top + k, "", "", ""), "import_id": n, "body": {**x, "t": f"2026-04-0{k}T09:00:00"}})
    return {"do": "arrive", "rows": {"imports": [an_import(n, of["origin"], of["format"])], "events": events}}


def an_export(r, made, odd=.02):
    """An export's data.json, its corrections of records there are and of others, now and then with one that can't be loaded"""
    s, db = made.s, made.db
    off = lambda good, *bad: r.choice(bad) if r.random() < odd else good   # noqa: E731
    events = [{"id": x["id"], "imp": x["import_id"], **json.loads(s.crypto.dec(x["body"]))} for x in db.execute("SELECT * FROM events")]
    details = {str(x[0]): json.loads(s.crypto.dec(x[1])) for x in db.execute("SELECT id, detail FROM events WHERE detail IS NOT NULL")}
    imports = {str(x[0]): {"origin": x[1], "format": x[2]} for x in db.execute("SELECT id, origin, format FROM imports")}
    data = {"events": events, "details": details, "imports": imports}
    out = []
    for _ in range(r.choice([0, 1, 2, 3, 5, 8])):
        action = r.choice(["hide", "rename", "date", "not_stay", "merge", "kind", "kind_rule", "kind_rule", "result_day", "result_day"])
        if action == "result_day":
            was = {"name": "ALT", "t": r.choice(["2026-03-07T09:00:00", "2026-03-07"]), "value": "5", "unit": "", "imp": 1}
            key, other = "\x1f".join(("pt", r.choice(["n:alt", "made:ALT"]), "", was["t"], "5")), None
            value = {"day": off("2026-03-08", "2026-02-30", None), "days": off(1, 4_000_001, "1", None, True), **r.choice([{}, {"mins": off(60, 1441, None, 1.5)}]), "was": off(was, None, {}, {"t": None}, 5)}
            if r.random() < .6:
                value["first"] = off(r.choice([0, 1, 2, len(out) + 1]), -1, 99, None, "1", True)
        else:
            key, action, other, value = _edits.correction(r, s.edits, data, [action])
            value = value or {}
            if "t" in value:
                value["t"] = off(r.choice(["2026-03-10T00:00:00", "2026-03-10", "2026-03-10T08:30"]), "", "2026-02-30", 5, "2026-03-10T08:30:00\n")
            if action in ("kind", "kind_rule"):
                value["k"] = off(r.choice(["contact", "letter"]), "stay", None, [])
                if action == "kind_rule":
                    value["from"] = off(r.choice(["visit", "letter"]), "lab", None)
                    value["title"] = off(str(value["title"]), "t" * 301, None)
                    value["source"] = off(value["source"] or "upload|csv", "", None, 5)
            if action == "rename":
                value["title"] = off(value["title"] or "Anew", "", " ", "t" * 301, None)
            if "was" in value:
                value["was"] = off(value["was"], 5, "x", None)
            if r.random() < .1:
                value["moved"] = {"doses": [[1, "a", "b"]]}
        x = {"action": off(action, "undo", None, []), "key": off(key, " ", None, "k" * 4001), "value": off(value, None, [], "x"),
             "at": r.choice([MADE, 0, -1, None, True, 253370764800]), "by": r.choice(["someone", "", None, " ", "x" * 201, 5])}
        if other is not None:
            x["other"] = off(other, None, key, " ", "k" * 4001)
        if action == "kind_rule" and r.random() < .8:
            keys = [s.edits.key_of(e) for e in events]
            x["moved"] = off([off(r.choice(keys), "made:gone", 5, "") for _ in range(r.randint(0, 3))], None, {}, "ab")
        out.append(off(x, None, 5))
    return {"events": [*events, *r.choice([[], [None, 5], [{"id": 50, "k": "visit", "t": "2026-01-01", "title": "Another"}]])], "details": details, "imports": imports, "labs": [],
            "corrections": {"edits": out if r.random() > odd else r.choice([None, {}, {"a": 1}, "ab", ""])}}


def drawn_step(r, made, weights, actions, phone):
    what = r.choices(list(weights), list(weights.values()))[0]
    db = made.db
    one = lambda sql: r.choice([x[0] for x in db.execute(sql)] * 8 + [99])   # noqa: E731
    if what == "edit":
        return an_edit(r, made, actions, phone)
    if what == "day":
        return a_day(r, made)
    if what == "undo":
        return {"do": what, "id": one("SELECT id FROM edits")}
    if what == "similar":
        return {"do": what, "event": one("SELECT id FROM events")}
    if what == "arrive":
        return an_arrival(r, made)
    if what == "load":
        return {"do": what, "data": an_export(r, made)}
    return {"do": what}


# ---------------------------------------------------------------- what 0.4.2 makes of it

class Made:
    def __init__(self):
        s = self.s = server()
        s.crypto.keyring.hand_over([bytes(range(32, 64))])
        db = self.db = sqlite3.connect(":memory:", isolation_level=None, factory=s.dbm.Connection)
        db.row_factory = sqlite3.Row
        s.dbm.upgrade(db)
        db.execute("PRAGMA foreign_keys=ON")
        s.dbm.meta_set(db, "pepper", s.crypto.enc(base64.b64encode(bytes(range(32, 64))).decode()))
        s.atrest.load_pepper(db)
        for uid, name, admin in ((2, "editor", 0), (3, "admin", 1)):
            db.execute("INSERT INTO users(id, username, pw_hash, is_admin, created) VALUES (?, ?, 'made-up', ?, ?)", (uid, name, admin, MADE))

    @contextlib.contextmanager
    def held(self, phone):
        """The clock, the random words, the edition, and the answers without the records, which take long to write"""
        s, self.at, self.n = self.s, AT, 0
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC"
        time.tzset()

        class Today(date):
            @classmethod
            def today(cls):
                return date.fromtimestamp(self.at)

        def counted(nbytes=None):
            self.n += 1
            return f"{self.n:0{2 * nbytes}x}"
        plain = lambda db, pid, reply, status=200: reply   # noqa: E731
        new = ((s.dbm, "now", lambda: self.at), (s.clock, "time", lambda: float(self.at)), (s.config, "PHONE", phone), (s.look, "date", Today),
               (s.routes_edits, "with_records", plain), (secrets, "token_hex", counted))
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

    def insert(self, rows):
        for table, all_of in rows.items():
            for row in all_of:
                kept = {}
                for k, v in row.items():
                    if table == "settings" and k in ("value", "sealed"):
                        v = v if v is None else json.dumps(v)
                        kept[k] = self.s.crypto.enc(v) if k == "sealed" and v else v
                    elif v is None or k not in SEALED:
                        kept[k] = v
                    else:
                        kept[k] = self.s.crypto.enc(v if k in TEXTS else json.dumps(v, ensure_ascii=False, separators=(",", ":")))
                self.db.execute(f"INSERT INTO {table}({', '.join(kept)}) VALUES ({', '.join('?' * len(kept))})", tuple(kept.values()))

    def put(self, rows):
        s, db = self.s, self.db
        s.records.forget()
        s.look._cache.clear()
        for t in ("edits", "activity", "results", "series", "events", "documents", "imports", "settings", "memberships", "profiles"):
            db.execute(f"DELETE FROM {t}")
        db.execute("DELETE FROM sqlite_sequence")
        db.execute("DELETE FROM meta WHERE k='activity_pruned'")
        db.execute("INSERT INTO profiles(id, name, created, records_rev) VALUES (1, 'Made up', ?, 1)", (MADE,))
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES (2, 1, 'editor'), (3, 1, 'viewer')")
        self.insert(rows)

    def tables(self):
        out = {("rev", 1): self.db.execute("SELECT records_rev FROM profiles WHERE id=1").fetchone()[0]}
        for t in TABLES:
            for row in self.db.execute(f"SELECT * FROM {t} ORDER BY id"):
                row = {k: self.s.crypto.dec(v) if k in SEALED and v else v for k, v in dict(row).items()}
                out[t, row["id"]] = {k: json.loads(v) if k in SEALED - TEXTS and v else v for k, v in row.items()}
        return out

    def step(self, x):
        s, db, m, do = self.s, self.db, self.s.routes_edits, x["do"]
        who = {"id": 2, "username": "editor", "is_admin": 0}
        request = types.SimpleNamespace(client=types.SimpleNamespace(host="127.0.0.1"))
        if do == "edit":
            return m.add_edit(1, m.NewEdit(**x["body"]), request, who, db)
        if do == "day":
            return m.add_result_day(1, m.NewResultDay(**x["body"]), request, who, db)
        if do == "undo":
            return m.remove_edit(1, x["id"], request, who, db)
        if do == "list":
            # (a date's are in the order of a set)
            return {"edits": [{**e, "ids": sorted(e["ids"])} for e in m.list_edits(1, who, db)["edits"]]}
        if do == "similar":
            return m.similar_entries(1, x["event"], who, db)
        if do == "arrive":
            with s.dbm.transaction(db):
                self.insert(x["rows"])
                s.records._bump(db, 1)
            return None
        with s.dbm.transaction(db):   # the revision a load moves is the load's
            rev = db.execute("SELECT records_rev FROM profiles WHERE id=1").fetchone()[0]
            n = s.export.restore(db, 1, copy.deepcopy(x["data"]), lambda file: None, [])
            db.execute("UPDATE profiles SET records_rev=? WHERE id=1", (rev,))
        s.records.forget()
        return [n["corrections"], n["here"]]

    def case(self, rows, steps, phone=False):
        from fastapi import HTTPException
        said, done = [], []
        with self.held(phone):
            self.put(rows)
            self.titles = [e["body"]["title"] for e in rows["events"] if e["body"]["k"] not in ("lab", "labitem")]
            before = self.tables()
            for x in steps:
                done.append(x)
                self.at += 60
                try:
                    answer = self.step(x)
                except HTTPException as error:
                    answer = [error.status_code, error.detail]
                except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
                    answer = [400, str(error)] if type(error) is ValueError and str(error).startswith("The export's") else [500, "unreadable"]
                now = self.tables()
                changed = [[t, n, now.get((t, n))] for t, n in sorted({*before, *now}) if now.get((t, n)) != before.get((t, n))]
                said.append([answer, changed])
                before = now
        return json.dumps([{"phone": phone, "rows": rows, "steps": done}, said], separators=(",", ":"))


def drawn(made, seed, cases, weights, actions, before=(), steps=6, share=.4, phones=None):
    """phones: the actions drawn for every sixth case, a phone's"""
    r = random.Random(seed)
    for n in range(cases):
        phone = bool(phones) and n % 6 == 5
        rows = rows_of(made.s, r, [a for a in before if not phone or a != "merge"], share, phone)
        said = {k: w for k, w in weights.items() if not phone or k in ("edit", "undo", "arrive", "load")}
        yield made.case(rows, (drawn_step(r, made, said, phones if phone else actions, phone) for _ in range(steps)), phone)
