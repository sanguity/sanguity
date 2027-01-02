"""import_rows: the rows 0.4.2's records.store, profiles.index_documents and link_documents, preview.change and
preview.update leave of made-up imports. A line is a case's kind, then a JSON list of one object, then JSON; the
server's modules are the checkout's, and the profile's rows are put in a database in memory, one a case.

  news    [{import, user}]                            the key of the notice of an import's new records
  store   [{rows, data, origin, fmt, by}]             {iid, and the tables after}
  index   [{details, files}]                          {details, documents, count}
  change  [{rows, data, dups, moved, whole}]                 {updated, changed, renames, bumped, and the tables after}"""
import copy, json, random, sqlite3

from pycompat_tables import records_review as review
from pycompat_tables._labs import line

CRATE = "actions"
UNICODE = review.UNICODE
GZIP = True
NOW = 1_794_744_000   # the tests' moment

# each table's columns as they are said, and of those the ones that hold JSON
TABLES = {"imports": ("id", "at", "origin", "format", "meta", "created_by"),
          "events": ("id", "import_id", "body", "detail", "cost", "cost_seq", "key_hash"),
          "series": ("id", "import_id", "body", "key_hash"), "results": ("id", "import_id", "series_id", "body"),
          "sync_changes": ("id", "import_id", "event_id", "meta_import", "previous"),
          "edits": ("id", "target", "target_key", "action", "value"), "documents": ("import_id", "ext")}
JSON = {"meta", "body", "detail", "cost", "previous", "value"}


class Made(review.Made):
    def __init__(self):
        super().__init__()
        from server import db as dbm, edits, medications, ocr, profiles
        self.edits, self.profiles = edits, profiles
        ocr.wake = lambda: None
        self.medications, self.renames = medications, medications.renames
        medications.renames = lambda pairs: False   # what follows a rename is not the import's rows
        dbm.now = lambda: NOW

    def fresh(self, made):
        """A database holding made's rows and no other; the rows layer of them"""
        for table in ("sync_changes", "edits", "documents", "sqlite_sequence"):
            self.db.execute(f"DELETE FROM {table}")
        layer = self.rows(made)
        layer["profiles"] = [{"id": 1, "name": "Made up", "created": 1_767_000_000}]
        return layer

    def dumped(self):
        out = {}
        for table, columns in TABLES.items():
            rows = []
            order = "rowid" if table == "documents" else "id"
            for r in self.db.execute(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order}"):
                row = {}
                for c in columns:
                    v = self.crypto.dec(r[c]) if isinstance(r[c], str) else r[c]
                    row[c] = json.loads(v) if c in JSON and v is not None else v
                rows.append(row)
            if rows:
                out[table] = rows
        return out

    def within(self, f):
        self.db.execute("BEGIN")
        try:
            return f()
        finally:
            self.db.execute("COMMIT")


def odd(r, data):
    """data with what a store must set right: costs of no event, ids twice, marks a merge works out, and an export's"""
    data = copy.deepcopy(data)
    events, details = data["events"], data["details"]
    ids = [e["id"] for e in events]
    for e in events:
        if r.random() < .1:
            e["imp"], e["folded"] = 3, [[1, DAY]]
    for d in details.values():
        if not isinstance(d, dict):
            continue
        if r.random() < .15:
            d["rowsFrom"] = [[1, DAY]]
        if d.get("type") == "labday" and r.random() < .6:
            d["ids"] = d["ids"] + d["ids"][:1] + [998]
    if events and r.random() < .3:   # a second event under one id: the details and the cost are the first's
        events.append({**copy.deepcopy(r.choice(events)), "title": "Twice"})
    for i in r.sample(ids, min(len(ids), r.randint(0, 3))):
        data["costs"].append({"id": i, "billed": r.choice([0, 20.5])})
    if r.random() < .4:
        data["costs"] += [{"id": 5000, "billed": 3}, {"billed": 4, "d": DAY}, None, "loose"]
    if r.random() < .3:
        data["built"], data["edits"], data["imports"] = "2026-01-04", [{"id": 1}], {"1": {"format": "ccda"},
                                                                                    "2": {"format": "sanguity-data"},
                                                                                    "3": {"format": "Bad Name"}}
    for s in data["labs"]:
        if r.random() < .4:
            s["imp"] = r.choice([1, 2, 3, 4, None])
        if r.random() < .2:
            s["src_fmt"] = r.choice(["csv", "x" * 81, "fhir", 7, "Not A Name", "sanguity-data"])
        if r.random() < .2:
            s["apart"], s["conv"], s["savedAs"] = 1, [1], "Madeium"
    return data


DAY = review.DAY


def stores(made):
    for seed in range(60):
        r = random.Random(1000 + seed)
        before = review.profile(r)
        data = odd(r, review.upload(r, before))
        origin = r.choice(["upload", "upload", "manual", "dataset", "build", "sync"])
        fmt = r.choice(["fhir", "sanguity", "sanguity-data", "csv"])
        by = 1 if origin == "manual" else None
        layer = made.fresh(before[:r.randint(0, 1)])
        asked = {"rows": layer, "data": copy.deepcopy(data), "origin": origin, "fmt": fmt, "by": by}
        iid = made.within(lambda: made.records.store(made.db, 1, data, origin, fmt=fmt, by=by))
        yield line("store", [asked], {"iid": iid, **made.dumped()})


def indexes(made):
    files = {"a.pdf": "/made/profiles/1/uploads/1/aaaa", "b.html#x": "/made/profiles/1/uploads/1/bb b é",
             "b.html": "/made/profiles/1/uploads/1/bb b é",
             "a.pdf#": "/made/profiles/1/uploads/1/aaaa", "b.html##x": "/made/profiles/1/uploads/1/bb b é", "c.JPEG": "/made/profiles/1/uploads/2/c.JPEG",
             "d": "/made/profiles/1/uploads/2/d"}
    # the same file described again as it first was; a link with nothing after its "#"
    again = {str(n): {"type": "file", "url": "a.pdf", **({"ext": e} if e else {})}
             for n, e in enumerate(("", "html", "pdf"), start=1)}
    empty = {"1": {"type": "file", "url": "a.pdf#"}, "2": {"type": "file", "url": "b.html##x"}}
    asked = [again, empty]
    for seed in range(12):
        r = random.Random(2000 + seed)
        details = {}
        for n in range(1, r.randint(2, 8)):
            url = r.choice(list(files) + ["gone.pdf", "a.pdf#page=2", "", None, "a.pdf"])
            d = {"type": r.choice(["file", "file", "file", "note"]), "url": url}
            if r.random() < .4:
                d["ext"] = r.choice(["PDF", "htm", "html", "averylongextension", ""])
            if r.random() < .1:
                del d["url"]
            details[str(n)] = d
        if r.random() < .3:
            details["99"] = "not a detail"
        asked.append(details)
    for details in asked:
        made.fresh([])
        said_of = {"details": copy.deepcopy(details), "files": files}
        keep, n = made.within(lambda: made.profiles.index_documents(made.db, 1, details, files.get))
        rows = [dict(x) for x in made.db.execute("SELECT id, path, ext FROM documents ORDER BY rowid")]
        said = json.dumps({"details": details, "count": n,
                           "documents": [{"path": made.crypto.dec(x["path"]), "ext": x["ext"]} for x in rows]})
        for k, x in enumerate(rows):
            said = said.replace(x["id"], f"DOC{k}")
        yield line("index", [said_of], json.loads(said))


def plain_dups(dups):
    c, out = dups.get("changed") or {}, {}
    out["events"] = sorted(c.get("events") or ())
    out["meta"] = {k: sorted(v) for k, v in (c.get("meta") or {}).items()}
    out["rows"] = {k: [list(x) for x in v] for k, v in (c.get("rows") or {}).items()}
    out["entries"] = {f"{path}|{n}": list(v) for (path, n), v in (c.get("entries") or {}).items()}
    return {"changed": out, "updates": review.plain(dups.get("updates") or {})}


def dated(made, r, data, dups):
    """A date fix of some results about to be updated: it goes with the value the source gives now"""
    from server import crossmatch
    for i, of in (dups.get("updates") or {}).items():
        for k, us in of.items():
            if r.random() < .6:
                continue
            row = made.db.execute("""SELECT r.body, s.body AS s FROM results r JOIN series s ON s.id = r.series_id
                                     WHERE r.id=?""", (us[0]["result"],)).fetchone()
            was, s = made.records._dec(row["body"]), made.records._dec(row["s"])
            key = crossmatch.point_key(s, was)
            value = {"day": DAY} if r.random() < .5 else {"day": DAY, "was": {"day": DAY, "value": "old"}}
            if made.db.execute("SELECT 1 FROM edits WHERE target=?", (made.edits.target_hash(key),)).fetchone():
                continue
            made.db.execute("INSERT INTO edits (profile_id, target, target_key, action, value, at) VALUES (1, ?, ?, 'result_day', ?, ?)",
                            (made.edits.target_hash(key), made.crypto.enc(key), made.records._enc(value), NOW))


def change_cases(made):
    """(the profile, the upload): the review's own made-up ones, then some by hand"""
    for seed in range(400):
        r = random.Random(3000 + seed)
        before = review.profile(r)
        yield r, before, review.upload(r, before)
    at = lambda day: {"server": review.ONE, "at": day + "T00:00:00Z"}
    old = review.a_med("fhir:Thing/7", ver=at("2026-01-01"), type="file")
    old[1].update(type="file", url=None)
    new = review.a_med("fhir:Thing/7", sub="Done", ver=at("2026-02-01"))
    new[1].update(type="file", url="a.pdf", ext="pdf")
    yield random.Random(1), [review.an_import(events=[old])], review.sent([new])


def by_hand(made):
    """(the profile, the upload, what the review would find, what followed a rename, the corrections): what its made-up
    uploads don't reach"""
    one, two = review.ONE, "https://two.example/fhir"
    found = lambda rows=None, entries=None, meta=None, updates=None: {
        "changed": {"events": set(rows or ()), "rows": rows or {}, "entries": entries or {}, "meta": meta or {}},
        "updates": updates or {}}
    new_import = lambda **more: {"events": [], "details": {}, "labs": [], **more}

    # a file keeps the document it points at, or is given one; a row's cost keeps its place
    held = [({"k": "doc", "title": "Made scan"}, {"type": "file", "url": "api/profiles/1/documents/x"}),
            ({"k": "doc", "title": "Made letter"}, {"type": "file", "url": None}),
            ({"k": "visit", "title": "Made visit"}, {"type": "visit"})]
    sent = lambda url: {"type": "file", "url": url, "ext": "pdf"}
    rows = {"1": [(1, {"k": "doc", "title": "Made scan"}, sent("a.pdf"), {"billed": 5}, [])],
            "2": [(2, {"k": "doc", "title": "Made letter"}, sent("b.pdf"), None, [])],
            "3": [(3, {"k": "med", "title": "Otherin"}, {"type": "med"}, None, [])]}
    yield [review.an_import(events=held)], new_import(), found(rows), [{"reminders": [[1, "a", "b"]]}], []

    # what followed a rename is kept with the medication's change, not an earlier one's
    held = [review.a_med("m", title="Madeofin"), ({"k": "visit", "title": "Made visit"}, {"type": "visit"})]
    rows = {"1": [(2, {"k": "visit", "title": "Made visit again"}, {"type": "visit"}, None, [])],
            "2": [(1, {"k": "rx", "title": "Madeofin 5"}, {"type": "med"}, None, [])]}
    twice = [{"doses": [[3, "a", "b"]], "journal": [[4, "c", "d"]]},
             {"doses": [[3, "b", "e"], [5, "f", "g"]], "supply": []}]
    for moved in (twice, [{}]):
        yield [review.an_import(events=held)], new_import(), found(rows), moved, []
    # of two medications changed, the first keeps what followed; one that becomes another kind is renamed too
    held = [review.a_med("m", title="Madeofin"), review.a_med("n", title="Madepril")]
    rows = {"1": [(1, {"k": "med", "title": "Otherin"}, {"type": "med"}, None, [])],
            "2": [(2, {"k": "med", "title": "Otherpril"}, {"type": "med"}, None, [])]}
    yield [review.an_import(events=held)], new_import(), found(rows), twice, []
    rows = {"1": [(1, {"k": "visit", "title": "Made visit"}, {"type": "visit"}, None, [])]}
    yield [review.an_import(events=held)], new_import(), found(rows), [], []
    # nothing found: nothing written, and nothing said to have changed
    yield [review.an_import(events=held)], new_import(), found(), [], []

    # a list's entry of its own server, of several under one key
    entry = lambda server, name: {"key": "k", "name": name, **({"ver": {"server": server}} if server else {})}
    for named, held in ((two, [entry("", "Made first"), entry(two, "Made second")]),
                        (one.upper() + "/ ", [entry(two, "Made first"), entry("", "Made second")]),
                        (two, [entry("", "Made only")]),
                        ("https://three.example", [entry(two, "Made other")]),
                        ("https://three.example", [entry(two, "Made first"), entry("", "Made second")])):
        imp = {**review.an_import(meta={"problems": held, "outOfPocket": {"payments": [entry("", "Made paid")]}}),
               "connection": one}
        entries = {("problems", 0): (1, "k", entry(named, "Made new"), []),
                   ("problems", 1): (1, "k", entry(named, "Made unasked"), []),
                   ("outOfPocket.payments", 0): (1, "k", entry("", "Made paid again"), []),
                   ("allergies", 0): (1, "k", entry("", "Made nowhere"), [])}
        meta = {"problems": {0}, "outOfPocket.payments": {0}, "allergies": {0}}
        yield [imp], new_import(), found(entries=entries, meta=meta), [], []

    # a key's first entry, once written, is of the server it now names: the next change finds the second
    imp = {**review.an_import(meta={"problems": [entry("", "Made first"), entry("", "Made second")]}), "connection": one}
    entries = {("problems", 0): (1, "k", entry(two, "Made new"), []),
               ("problems", 1): (1, "k", entry("", "Made newer"), [])}
    yield [imp], new_import(), found(entries=entries, meta={"problems": {0, 1}}), [], []

    # a result's new value and time: a correction of its date goes with the value alone
    report = review.a_report("r", [("Madeium", 5)], ver={"server": one, "rows": {"x": {"of": "kept"}}})
    series = review.a_series("Madeium", [review.a_point()])
    at = lambda **u: {0: {0: [{"result": 1, "event": 1, "row": 0, "at": None, **u}]}}
    old, new = review.a_point(), review.a_point(value=6)
    for point, corrected in ((new, [old]), (review.a_point(value=6, t="2026-02-02"), [old]), (new, [old, new])):
        data = new_import(labs=[{"name": "Madeium", "pts": [point]}],
                          events=[{"id": 7, "ver": {"at": "2026-02-01T00:00:00Z"}}],
                          details={"7": {"type": "result", "rows": [["Madeium", "6", "mg/dL", "", ""]],
                                         "keys": ["Observation/1"]}})
        yield ([review.an_import(events=[report], series=[series])], data, found(updates=at(at=("7", 0))), [],
               corrected)
    # another correction that finds its result the same way is no date's
    yield ([review.an_import(events=[report], series=[series])],
           new_import(labs=[{"name": "Madeium", "pts": [new]}]), found(updates=at()), [], [("hide", old)])
    # two results in a row, each now saying what the next one said: the correction goes with the value to the end
    two_points = review.a_series("Madeium", [review.a_point(), review.a_point(value=6)])
    data = new_import(labs=[{"name": "Madeium", "pts": [new, review.a_point(value=7)]}])
    chain = {0: {k: [{"result": k + 1, "event": 1, "row": 0, "at": None}] for k in (0, 1)}}
    yield ([review.an_import(events=[report], series=[two_points])], data, found(updates=chain), [], [old])
    # a row without a key of its own is named by its place in the record here
    rows = review.a_report("r", [("Madeium", 5), ("Otherium", 6)], ver={"server": one})
    data = new_import(labs=[{"name": "Otherium", "pts": [new]}], events=[{"id": 7, "ver": {"at": "2026-02-01T00:00:00Z"}}],
                      details={"7": {"type": "result", "rows": [["Otherium", "7", "mg/dL", "", ""]]}})
    yield ([review.an_import(events=[rows], series=[series])], data, found(updates=at(row=1, at=("7", 0))), [], [])
    # a pull replaces each record whole: its rows are not replaced here, and no version is said of them
    data = new_import(labs=[{"name": "Madeium", "pts": [new]}], events=[{"id": 7, "ver": {"at": "2026-02-01T00:00:00Z"}}],
                      details={"7": {"type": "result", "rows": [["Madeium", "6", "mg/dL", "", ""]]}})
    yield ([review.an_import(events=[report], series=[series])], data, found(updates=at(at=("7", 0))), [], [], False)
    # a result that is gone leaves nothing to keep
    data = new_import(labs=[{"name": "Madeium", "pts": [new]}])
    yield [review.an_import(events=[report], series=[series])], data, found(updates=at(result=999)), [], []


def changes(made):
    n = 0

    def save(data, dups, moved, whole):
        """The change and the update of one new import, as the upload's save does them"""
        iid = made.records.store(made.db, 1, {"events": []}, "upload", fmt="fhir")
        pairs = []
        for i in dups.get("changed", {}).get("events") or ():
            for rid, body, *_ in dups["changed"]["rows"].get(i) or []:
                r = made.db.execute("SELECT body FROM events WHERE id=?", (rid,)).fetchone()
                pairs.append((made.records._dec(r["body"]), body))
        renames = made.renames(pairs)
        rev = lambda: made.db.execute("SELECT records_rev FROM profiles").fetchone()[0]
        before = rev()
        stored = lambda url: "/made/profiles/1/uploads/1/aaaa" if url else None
        changed = made.preview.change(made.db, 1, iid, data, dups, stored) if made.preview.changes(dups) else 0
        updated = made.preview.update(made.db, 1, iid, data, dups, rows=whole) if made.preview.updates(dups) else 0
        from server import sync
        for rec in moved:
            sync.moved(made.db, iid, rec)
        return {"changed": changed, "updated": updated, "renames": renames, "bumped": rev() != before}

    def said(asked, data, dups, moved):
        done = made.within(lambda: save(data, dups, moved, asked["whole"]))
        text = json.dumps({**done, **made.dumped()})
        for k, x in enumerate(made.db.execute("SELECT id FROM documents ORDER BY rowid").fetchall()):
            text = text.replace(x["id"], f"DOC{k}")
        return line("change", [asked], json.loads(text))

    def asking(layer, data, dups, moved, whole=True):
        layer.update({"edits": made.dumped().get("edits", [])})
        for e in layer["edits"]:
            e["profile_id"], e["at"] = 1, NOW
        return {"rows": layer, "data": copy.deepcopy(data), "dups": plain_dups(dups), "moved": moved, "whole": whole}

    for r, before, data in change_cases(made):
        layer = made.fresh(before)
        try:
            dups = made.preview.find(made.db, 1, "fhir", data)
        except (KeyError, TypeError, AttributeError, IndexError):
            continue   # 0.4.2 stops on it: there is nothing to hold to
        if not (made.preview.updates(dups) or made.preview.changes(dups)):
            continue
        dated(made, r, data, dups)
        yield said(asking(layer, data, dups, []), data, dups, [])
        n += 1
        if n >= 90:
            break

    for before, data, dups, moved, corrected, *whole in by_hand(made):
        layer = made.fresh(before)
        if layer.get("events"):   # a row that has a place among the costs keeps it
            made.db.execute("UPDATE events SET cost_seq=3 WHERE id=1")
            layer["events"][0]["cost_seq"] = 3
        for point in corrected:
            action, point = point if isinstance(point, tuple) else ("result_day", point)
            from server import crossmatch
            body = made.db.execute("SELECT body FROM series").fetchone()["body"]
            key = crossmatch.point_key(made.records._dec(body), point)
            made.db.execute("INSERT INTO edits (profile_id, target, target_key, action, value, at) VALUES (1, ?, ?, ?, ?, ?)",
                            (made.edits.target_hash(key), made.crypto.enc(key), action, made.records._enc({"day": DAY}), NOW))
        yield said(asking(layer, data, dups, moved, *whole), data, dups, moved)


def news():
    from server import notify
    keys = []
    notify.configured = lambda: True
    notify.wanting = lambda db, pid, kind: [1, 7, 2 ** 40]
    notify._recent = lambda *a: False
    notify._make = lambda db, key, *a: keys.append(key)
    db = sqlite3.connect(":memory:")
    for iid in (1, 42, 2 ** 50):
        del keys[:]
        notify.new_results(db, 1, iid)
        for uid, key in zip((1, 7, 2 ** 40), keys):
            yield line("news", [{"import": iid, "user": uid}], key)


def lines():
    review.modules()
    from server import db as dbm, medications, notify, ocr
    patched = [(medications, "renames"), (dbm, "now"), (ocr, "wake"), (notify, "configured"), (notify, "wanting"),
               (notify, "_recent"), (notify, "_make")]
    was = [(m, name, getattr(m, name)) for m, name in patched]
    made = Made()
    undo = made.patched()
    try:
        return [*news(), *stores(made), *indexes(made), *changes(made)]
    finally:
        undo()
        for m, name, f in was:
            setattr(m, name, f)
