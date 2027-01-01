"""What the tables of corrections share: made-up records, made-up corrections of them, and 0.4.2's own edits.py run
over both, from a database of the rows it reads."""
import copy, json, os, sqlite3, sys, time, zoneinfo

from pycompat_tables._labs import ROOT

PEPPER = bytes(range(32, 64))


def server():
    """(edits, config, summary, export, records, security) of the server"""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from server import config, edits, export, labmap, csvmap, lookmarks, records, security, summary, unitchoices
    labmap.for_export = lambda db, pid: {}
    lookmarks.for_export = csvmap.for_export = unitchoices.for_export = lambda db, pid: []
    return edits, config, summary, export, records, security


USERS = [[1, "made-up"], [2, ""], [3, "another"]]
# each account's time zone setting; 9 is no account
ZONES = {1: "America/New_York", 2: "", 3: "Pacific/Auckland"}
SERVER_ZONES = ["UTC", "America/New_York"]
# [id, sha]: the documents
DOCUMENTS = [["1", "aa"], ["2", "aa"], ["3", "bb"], ["4", None], ["5", ""], ["6", "cc"]]


def database(scene):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE edits (id INTEGER PRIMARY KEY, profile_id INTEGER, target_key TEXT, action TEXT, other_key TEXT,
                            value TEXT, created_by INTEGER, at INTEGER);
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);
        CREATE TABLE documents (id TEXT, profile_id INTEGER, path TEXT, sha TEXT);
        CREATE TABLE same_results (id INTEGER PRIMARY KEY, profile_id INTEGER, pair TEXT, a_key TEXT, b_key TEXT,
                                   same INTEGER, value TEXT, created_by INTEGER, at INTEGER);
        CREATE TABLE cost_marks (profile_id INTEGER, target_key TEXT, value TEXT, created_by INTEGER, at INTEGER,
                                 id INTEGER PRIMARY KEY);""")
    db.executemany("INSERT INTO users VALUES (?,?)", USERS)
    db.executemany("INSERT INTO documents VALUES (?,1,'made up',?)", DOCUMENTS)
    for r in scene["edits"]:
        db.execute("INSERT INTO edits VALUES (?,1,?,?,?,?,?,?)",
                   (r[0], r[1], r[2], r[3], None if r[4] is None else json.dumps(r[4]), r[5], r[6]))
    for n, r in enumerate(scene.get("same", [])):
        db.execute("INSERT INTO same_results VALUES (?,1,?,?,?,?,NULL,NULL,0)", (n + 1, r[0], r[1], r[2], r[3]))
    return db


def run(scene):
    """What 0.4.2 makes of a scene: the records after edits.apply, what it leaves besides them, and the export's list"""
    edits, config, summary, export, records, security = server()
    security._pepper = PEPPER
    held = os.environ.get("TZ"), config.PHONE, summary.time_zone
    os.environ["TZ"] = scene["zone"]
    time.tzset()
    config.PHONE = scene["phone"]
    summary.time_zone = lambda db, uid: zoneinfo.ZoneInfo(ZONES[uid]) if ZONES.get(uid) else None
    try:
        db = database(scene)
        data = edits.apply(db, 1, copy.deepcopy(scene["data"]))
        hidden = data.pop(edits.HIDDEN, None)
        unlisted = data.pop(edits.UNLISTED, None)
        files = data.pop(edits.FILES, None)
        records.served = lambda db, pid: json.dumps(data).encode()
        said = export.corrections(db, 1, scene["data"]["events"]) or {}
        return {"data": data, "hidden": sorted(hidden or ()), "unlisted": unlisted,
                "files": [[e["id"], url] for e, url in files or []], "export": said.get("edits", [])}
    finally:
        zone, config.PHONE, summary.time_zone = held
        if zone is None:
            os.environ.pop("TZ")
        else:
            os.environ["TZ"] = zone
        time.tzset()


# ---------------------------------------------------------------- made-up records

DAYS = ["2026-03-07", "2026-03-08", "2026-03-09"]
TIMES = ["", "T00:00:00", "T03:00:00Z", "T09:00:00", "T09:00:00", "T09:00:00-05:00", "T23:30:00+00:00", "T12:00"]
TITLES = ["Office visit", "office VISIT ", "Lab draw", "3 lab results", "Made Up Letter", "Straße", "STRASSE", "Scan"]
ORIGINS = [("upload", "epic-mychart"), ("connection:3", "fhir"), ("upload", "ccda"), (None, None)]
OTHER_KINDS = ["visit", "visit", "contact", "procedure", "imaging", "stay", "stay", "document", "message", "allergy"]
NAMES = ["ALT", "Potassium", "Glucose", "AST  (SGOT)"]


def when(chance):
    day = chance.choice(DAYS)
    return day + chance.choice(TIMES)


def row(chance, name=None):
    """A row of a lab event's table: test, value, unit, range, flag"""
    flag = chance.choice(["", "", "H", "L"])
    return [name or chance.choice(NAMES), chance.choice(["4.1", "4.1", "5.5", "Negative", "<0.5"]),
            chance.choice(["mg/dL", "mg/dL", "U/L", ""]), chance.choice(["", "3-5"]), flag][:chance.choice([5, 5, 5, 3, 2])]


def lab_item(chance, eid, imp, t):
    rows = [row(chance) for _ in range(chance.choice([1, 1, 2, 3]))]
    e = {"id": eid, "k": "labitem", "imp": imp, "t": t, "title": chance.choice(["Metabolic panel", "Liver panel"])}
    if chance.random() < 0.6:
        e["key"] = chance.choice(["fhir:labitem:" + t[:10], "fhir:labitem:" + t[:10], f"made:{eid}"])
    if chance.random() < 0.7:
        e["sub"] = chance.choice([f"{len(rows)} results", "1 result", "Dr. Made Up"])
    abn = sum(1 for r in rows if len(r) > 4 and r[4])
    if abn:
        e["abn"] = abn
    d = {"type": "lab", "rows": rows}
    if chance.random() < 0.3:
        d["keys"] = [chance.choice([f"obs:{eid}:{j}", ""]) for j in range(len(rows) + chance.choice([0, 0, -1]))]
    if chance.random() < 0.5:
        d["order"] = chance.choice(["ALT", "Potassium", ""])
    if chance.random() < 0.1:
        d["fixed"] = {rows[0][0]: "4.0", "Gone": "1"}
    return e, d


def other_event(chance, eid, imp, t):
    kind = chance.choice(OTHER_KINDS)
    e = {"id": eid, "k": kind, "t": t, "title": chance.choice(TITLES)}
    if imp:
        e["imp"] = imp
    if chance.random() < 0.3:
        e["key"] = chance.choice([f"made:{eid}", "made:shared", "   "])
    if chance.random() < 0.35 and kind in ("stay", "visit"):
        e["end"] = chance.choice([t[:10] + "T23:59:00", "2026-03-10", "2026-03-10T10:00:00Z", "not a time", ""])
    if chance.random() < 0.3:
        e["sub"] = chance.choice(["Dr. Made Up · Northfield Clinic", "Clinic"])
        if chance.random() < 0.3:
            e["sub_t"] = when(chance)
    if chance.random() < 0.15:
        e["abn"] = chance.choice([1, 2])
    if chance.random() < 0.1:
        e["orig"] = {"k": "visit", "title": "PR OFFICE VISIT"}
    if chance.random() < 0.05:
        e["_keys"] = [chance.choice(["made:before", "made:shared"])]
    d = None
    way = chance.random()
    if kind == "document" or way < 0.2:
        d = {"type": "file", "url": f"/documents/{chance.choice(['1', '2', '3', '4', '5', '6', '9'])}{chance.choice(['', '/a.pdf'])}"}
        if chance.random() < 0.1:
            del d["type"]
    elif way < 0.6:
        d = {"type": "visit", "where": chance.choice(["", "Northfield"])}
        if chance.random() < 0.4:
            d["note"] = chance.choice(["Recorded by the portal as an encounter in the chart; it wasn't a visit.", "Mine"])
        if chance.random() < 0.1:
            d["merged"] = [{"k": "visit", "t": t, "title": "Before", "imp": 1}]
    return e, d


def records_of(chance, lab_share=0.4):
    events, details, costs = [], {}, []
    n = chance.choice([2, 3, 4, 6, 9, 12])
    for eid in range(1, n + 1):
        imp, t = chance.choice([1, 1, 2, 3, 4]), when(chance)
        if chance.random() < lab_share:
            e, d = lab_item(chance, eid, imp, t)
        else:
            e, d = other_event(chance, eid, imp, t)
        events.append(e)
        if d is not None:
            details[str(eid)] = d
    # lab days, listing lab events of their import and day, now and then another's
    items = [e for e in events if e["k"] == "labitem"]
    groups = {}
    for e in items:
        groups.setdefault((e.get("imp"), e["t"][:10]), []).append(e)
    next_id = n + 1
    for (imp, day), held in groups.items():
        for _ in range(chance.choice([0, 1, 1, 1, 1, 2])):
            ids = [e["id"] for e in held if chance.random() < 0.9]
            if items and chance.random() < 0.1:
                ids.append(chance.choice(items)["id"])
            if chance.random() < 0.05:
                ids.append(99)
            rows = sum(len(details[str(e["id"])]["rows"]) for e in held)
            lab = {"id": next_id, "k": "lab", "imp": imp, "t": chance.choice([held[0]["t"], day, day + "T00:00:00"]),
                   "title": chance.choice([f"{rows} lab results", f"{rows} lab results · Northfield Lab", "Lab draw"]),
                   "sub": "ALT"}
            events.append(lab)
            details[str(next_id)] = {"type": "labday", "ids": ids}
            next_id += 1
    for e in events:
        if chance.random() < 0.3:
            cost = {"id": e["id"], "d": e["t"][:10], "billed": chance.choice([100, 0, None]), "paid": chance.choice([5, None, ""])}
            if chance.random() < 0.3:
                cost["who"] = "Made Up"
            costs.append(cost)
    events.sort(key=lambda e: e["t"])
    imports = {str(i): {"origin": o, "format": f, "name": "Made Up"} for i, (o, f) in enumerate(ORIGINS, 1)}
    return {"events": events, "details": details, "labs": [], "costs": costs, "imports": imports}


# ---------------------------------------------------------------- made-up corrections

def holds_of(edits, data, e):
    return sorted(edits.holds(e.get("k"), data["details"].get(str(e["id"])), lambda i: data["details"].get(str(i))))


def value_of(chance, edits, data, e):
    value = {}
    if chance.random() < 0.7:
        value["was"] = {"k": e.get("k"), "t": e.get("t"), "title": e.get("title")}
    held = holds_of(edits, data, e)
    if held and chance.random() < 0.8:
        value["holds"] = held if chance.random() < 0.8 else chance.choice([held[:1], ["test:gone"], [], [5]])
    if chance.random() < 0.1:
        value["by"] = "from a file"
    if chance.random() < 0.1:
        value["batch"] = "made"
    return value


def key(chance, edits, e):
    if chance.random() < 0.05:
        return "made:gone"
    return chance.choice(edits.keys_of(e)) if chance.random() < 0.3 else edits.key_of(e)


def correction(chance, edits, data, actions):
    """[target key, action, other key, value] of one of these actions, on one of the records' events"""
    events = data["events"]
    action = chance.choice(actions)
    e = chance.choice(events)
    value, other = value_of(chance, edits, data, e), None
    if action == "merge":
        # mostly of kinds that can be one
        like = [x for x in events if x is not e and edits.mergeable(e["k"], x["k"])]
        o = chance.choice(like if like and chance.random() < 0.9 else events)
        other = key(chance, edits, o)
        value["other"] = {"k": o.get("k"), "t": o.get("t"), "title": o.get("title")}
        held = holds_of(edits, data, o)
        if held and chance.random() < 0.8:
            value["other_holds"] = held
    elif action == "hide":
        if e["k"] == "lab" and chance.random() < 0.6:
            value["only"] = True
    elif action == "rename":
        value["title"] = chance.choice(TITLES + ["", "New name"])
    elif action == "kind":
        value["k"] = chance.choice(["visit", "contact", "procedure", "letter", "stay", "lab", None])
    elif action == "not_stay":
        if chance.random() < 0.3:
            value["title"] = "Office visit"
    elif action == "date":
        value["t"] = chance.choice(["2026-03-10T00:00:00", "2026-03-01T08:15:00", "2026-03-08T09:00:00", "2026-03-08T02:30:00",
                                    "2026-03-09T23:00:00", "2026-03-07T00:00:00", "9999-12-31T23:00:00", "nope", ""])
        if chance.random() < 0.3:
            value["tz"] = chance.choice(["America/New_York", "Pacific/Auckland", "UTC", "No/Such"])
    elif action == "kind_rule":
        imp = data["imports"].get(str(e.get("imp")))
        source = f"{imp.get('origin') or ''}|{imp.get('format') or ''}" if imp else None
        value = {"k": chance.choice(["contact", "letter", "lab"]), "from": e.get("k"), "title": e.get("title"),
                 "source": chance.choice([source, source, source, "upload|ccda"]), "label": "Made Up"}
        return ["rule:made", action, None, value]
    return [key(chance, edits, e), action, other, value]


def numbered(chance, made):
    """The corrections as rows: [id, target key, action, other key, value, created by, at]"""
    out = []
    for n, (target, action, other, value) in enumerate(made, 1):
        if chance.random() < 0.02:
            value = None
        out.append([n * 2, target, action, other, value, chance.choice([1, 1, 2, 3, 9, None]), 1794744000 + n])
    return out
