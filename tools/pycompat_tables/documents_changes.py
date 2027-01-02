"""documents_changes: what 0.4.2's doccat.py makes of a document's catalogue entry, on a made-up profile in memory.

  "change"  [body, change, tags]: what a Details save makes of the row, or ["no", the words it is refused in]
  "bulk"    [body, change, tags]: what a change of many makes of one, [body after, the undo's rows]
  "undone"  [body now, the undo's fields, tags]: the body the undo leaves, or null where it is left as it is
  "names"   [[title, day, ext], ...]: each one's name in a zip
  "parts"   [HTML, the files beside it]: which of them go into the zip with it
  "back"    [the profile's tags, entries and links, the export's data, its own records' numbers here, its rules']: the
            same after an export's documents are loaded, with what is counted, or ["no", the words]
"""
import contextlib, json, os, random, sqlite3, tempfile, types

from pycompat_tables import _docs

CRATE = "actions"
SEED, TIMES = 1401, 1

TAGS = {1: "Made tag", 2: "Second", 3: "ÉTÉ", 7: "x" * 60}
KINDS = ["letter", "report", "other", "bill", "appeal", "key"]
KEY_KINDS = ["poa", "dnr", "organ"]
FROM = ["Made Lab", "Made Clinic", " Made   Clinic ", "Zoë's", "", None, "x" * 200, "x" * 201, 5, "a\u200bb", "\u3000"]
NOTES = ["A made-up note", "  one\n  two  \n\n", "a\r\nb\x0bc", "", None, "x" * 2000, "x" * 2001, 7, "👩\u200d🔥"]

TABLES = """
CREATE TABLE doc_catalog(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER, key_hash TEXT, key TEXT, body TEXT,
    created_by INTEGER, created INTEGER, changed_by INTEGER, changed INTEGER, UNIQUE(profile_id, key_hash));
CREATE TABLE doc_tags(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER, name TEXT, colour INTEGER, created INTEGER);
CREATE TABLE doc_links(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER, doc_hash TEXT, rec_hash TEXT, body TEXT,
    state TEXT, created_by INTEGER, created INTEGER, UNIQUE(profile_id, doc_hash, rec_hash));
CREATE TABLE doc_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER, position INTEGER, body TEXT);
"""


@contextlib.contextmanager
def server():
    """doccat and export with nothing sealed, and the time and the records' revision left out"""
    doccat, export, records, db = _docs.server("doccat", "export", "records", "db")
    security, = _docs.server("security")
    plain = types.SimpleNamespace(enc=lambda s: s, dec=lambda s: s)
    was = doccat.crypto, records._enc, records._bump, db.now, security._pepper
    doccat.crypto, records._enc, records._bump, db.now = plain, lambda x: json.dumps(x), lambda *_: None, lambda: 0
    security.set_pepper(bytes(range(32, 64)))
    try:
        yield doccat, export, records
    finally:
        doccat.crypto, records._enc, records._bump, db.now = was[:4]
        security.set_pepper(was[4])


def memory():
    db = sqlite3.connect(":memory:", isolation_level=None)
    db.row_factory = sqlite3.Row
    db.executescript(TABLES)
    return db


def profile(tags, bodies=()):
    """A profile with these tags ({id: name}) and a row of each body, keyed "made:0", "made:1", ..."""
    from server import doccat
    db = memory()
    for tid, name in tags.items():
        db.execute("INSERT INTO doc_tags(id, profile_id, name, colour, created) VALUES(?, 1, ?, 0, 0)", (tid, name))
    for n, body in enumerate(bodies):
        if body:
            doccat.put(db, 1, f"made:{n}", body, None)
    return db


def body(r):
    """A row's body as the app leaves one"""
    out = {}
    if r.random() < 0.6:
        out["kind"] = r.choice(KINDS)
        if out["kind"] == "key":
            out["keyKind"] = r.choice(KEY_KINDS)
    if r.random() < 0.5:
        out["from"] = r.choice(["Made Lab", "Made Clinic"])
    if r.random() < 0.6:
        out["tags"] = r.sample([1, 2, 3, 7, 9], r.randrange(1, 4))
    if r.random() < 0.3:
        out["note"] = "Made up"
    if r.random() < 0.3:
        out["kept"] = "Drawer"
    if r.random() < 0.8:
        out["filed"] = r.random() < 0.6
    if r.random() < 0.4:
        ruled = {}
        if r.random() < 0.6:
            ruled["kind"] = [r.randrange(1, 4), r.choice(KINDS[:4])]
        if r.random() < 0.6:
            ruled["from"] = [r.randrange(1, 4), r.choice(["Made Lab", "Made Clinic"])]
        if r.random() < 0.6:
            ruled["tags"] = {str(t): r.choice([2, [2, 1794744000]]) for t in r.sample([1, 2, 3, 9], 2)}
        if ruled:
            out["ruled"] = ruled
    if r.random() < 0.2:
        out["suggest"] = r.choice([False, {"title": "Suggested"}])
    return out


def said(r, bulk=False):
    """A change as it is sent"""
    out = {}
    if r.random() < 0.4:
        out["kind"] = r.choice(KINDS[:5] + ["letter", "report"] if bulk else KINDS + [None, "", "folder"])
    if r.random() < 0.4:
        out["from"] = r.choice(["Made Lab", "Made Clinic", "", None] if bulk else FROM)
    pick = [1, 2, 3, 7]
    if r.random() < 0.5:
        out["add_tags"] = r.choices(pick if bulk or r.random() < 0.9 else pick + [99], k=r.randrange(4))
    if r.random() < 0.4:
        out["remove_tags"] = r.choices(pick if bulk else pick + [9, 99], k=r.randrange(4))
    if not bulk:
        if r.random() < 0.15:
            out["tags"] = r.choice([None, [], [1, 2, 1], [1, 9], [3]])
        if r.random() < 0.2 or out.get("kind") == "key":
            out["keyKind"] = r.choice(KEY_KINDS + ["", "will"])
        if r.random() < 0.3:
            out["note"] = r.choice(NOTES)
        if r.random() < 0.3:
            out["kept"] = r.choice(FROM)
        if r.random() < 0.15:
            out["suggest"] = False
    if bulk or r.random() < 0.8:
        out["filed"] = True
    return out


def refused(doccat, do):
    try:
        return do()
    except doccat.CatalogError as x:
        return ["no", str(x)]


def one(db):
    row = db.execute("SELECT body FROM doc_catalog WHERE key='made:0'").fetchone()
    return json.loads(row["body"]) if row else {}


def undo_rows(token):
    import base64, zlib
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(token.split(".")[0]))) if token else []


def changes(r, doccat, records):
    for _ in range(260 * TIMES):
        was, change = body(r), said(r)
        db = profile(TAGS, [was])
        got = refused(doccat, lambda: doccat.change(db, 1, "made:0", lambda _: dict(change), None))
        yield _docs.line("change", [was, change, list(TAGS)], got)
    held = records.document_list, records.document_key
    records.document_list = lambda db, pid: ("", {"d0": {}})
    records.document_key = lambda db, pid, doc: "made:0"
    try:
        for _ in range(260 * TIMES):
            was, change = body(r), said(r, bulk=True)
            db = profile(TAGS, [was])
            got = doccat.bulk(db, 1, ["d0"], dict(change), None)
            after, rows = one(db), undo_rows(got["undo"])
            yield _docs.line("bulk", [was, change, list(TAGS)], [after, rows])
            if not rows:
                continue
            # undone at once, once a tag is gone, and once something is changed since
            now, tags = after, dict(TAGS)
            if r.random() < 0.4:
                tags.pop(r.choice(list(tags)))
            if r.random() < 0.5:
                now = body(r) if r.random() < 0.5 else {**after, "note": "Changed since"}
            if not now:
                continue
            db = profile(tags, [now])
            fields = json.dumps([[1, rows[0][1]]]).encode()
            import base64, zlib
            packed = zlib.compress(fields)
            sent = base64.urlsafe_b64encode(packed).decode() + "." + doccat._change_mac(db, 1, packed)
            done = doccat.undo_change(db, 1, sent)
            yield _docs.line("undone", [now, rows[0][1], list(tags)], one(db) if done["restored"] else None)
    finally:
        records.document_list, records.document_key = held


TITLES = ["Same", "same", "SAME ", "Made-up letter", "CON", "", None, "Straße", "STRASSE", "a/b\\c..", "Zoë's “visit” 👩\u200d🔥",
          "x" * 130, "Same (2)", "कि", "é" * 130]


def names(r, doccat):
    for _ in range(80 * TIMES):
        docs = [[r.choice(TITLES), r.choice(["2026-10-01", "2026-10-02", None]), r.choice(["pdf", "jpg", "html", "P", ""])]
                for _ in range(r.randrange(1, 9))]
        listed = {str(n): {"title": t, "t": day} for n, (t, day, _) in enumerate(docs)}
        got = doccat.zip_names(listed, list(listed), {str(n): ext for n, (_, _, ext) in enumerate(docs)})
        yield _docs.line("names", docs, [name for _, name in got])


FILES = ["a.png", "img/a.png", "img/b c.JPG", "style.css", "img/deep/é.gif", ".hidden.png", "img/con.png", "note.txt", "s.webp",
         "img/a?.png", "x..bmp"]
LINKS = FILES + ["./a.png", "img/../a.png", "../records/a.png", "../a.png", "/a.png", "http://made.example/a.png", "img//a.png",
                 "img/b%20c.JPG", "img/deep/%C3%A9.gif", "a.png#top", "a.png?v=1", " a.png ", "%2e/a.png", "missing.png", "a%.png",
                 "img\\a.png", "AB.PNG", "img/", "%E9.png", "", "style%2Ecss"]


def parts(r, doccat, export):
    for _ in range(120 * TIMES):
        html = ""
        for _ in range(r.randrange(8)):
            quote = r.choice("\"'")
            html += r.choice(["<img ", "<LINK ", "data-", "x", "<a ", "ſ"]) + r.choice(["src", "SRC", "href", "Href", "rc", "srcset"]) \
                + r.choice(["=", " = ", "\n=\u00a0", " "]) + r.choice([quote, quote, ""]) + r.choice(LINKS) + quote + r.choice([">", " ", "\n"])
        here = r.sample(FILES, r.randrange(4, len(FILES) + 1))
        with tempfile.TemporaryDirectory() as top:
            folder = os.path.join(top, "records")
            for name in here:
                path = os.path.join(folder, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(b"made up")
            page = os.path.join(folder, "page.html")
            with open(page, "w", encoding="utf-8", newline="") as f:
                f.write(html)
            got = [p for p in export._parts(page) if doccat._safe_part(p)]
        yield _docs.line("parts", [html, here], got)


def entry(r, n):
    """An entry of an export's docCatalog"""
    out = {"key": f"made:{n}", **{k: v for k, v in body(r).items() if k not in ("tags", "ruled", "suggest")}}
    if r.random() < 0.5:
        out["tags"] = r.sample(["Made tag", "MADE TAG", "New  one", "new one", "été", "Third"], r.randrange(1, 4))
    if r.random() < 0.3:
        out["ruled"] = r.choice([{"kind": [1, "report"]}, {"from": [2, " Made   Lab "], "tags": [["Made tag", 1], ["Gone", 2]]},
                                 {"tags": []}, {"tags": [["été", 0]]}])
    if r.random() < 0.2:
        out["suggest"] = r.choice([False, {"title": "Suggested"}])
    return out


RECORDS = ["bill", "plan", "followup", "request", "med", "journal", "appeal"]


def link(r, most=5):
    rec = {"type": "event", "key": f"made:{r.randrange(most)}"} if r.random() < 0.4 else {"type": r.choice(RECORDS), "id": r.randrange(1, 4)}
    return {"doc": f"made:{r.randrange(most)}", "rec": rec, "state": r.choice(["linked", "linked", "unlinked"])}


def wrong(r, data):
    """The export with one thing in it that can't be loaded"""
    part, what = r.choice([("docCatalog", 5), ("docCatalog", {"key": " "}), ("docCatalog", {"key": "a", "kind": "key"}),
                           ("docCatalog", {"key": "a", "tags": "x"}), ("docCatalog", {"key": "a", "note": "x" * 2001}),
                           ("docCatalog", {"key": "a", "ruled": {"on": 1}}), ("docCatalog", {"key": "a" * 4001}),
                           ("docTags", {"name": "", "colour": 1}), ("docTags", {"name": "x", "colour": 12}), ("docTags", []),
                           ("docLinks", {"doc": "a", "rec": {"type": "pill", "id": 1}, "state": "linked"}),
                           ("docLinks", {"doc": "", "rec": {}, "state": "linked"}),
                           ("docLinks", {"doc": "a", "rec": {"type": "bill", "id": 1}, "state": "gone"}), (None, None)])
    if part is None:
        return {**data, r.choice(["docCatalog", "docTags", "docLinks"]): {"a": 1}}
    items = list(data.get(part) or [])
    items.insert(r.randrange(len(items) + 1), what)
    return {**data, part: items}


def state(db):
    names = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM doc_tags")}
    tags = [[r["id"], r["name"], r["colour"]] for r in db.execute("SELECT id, name, colour FROM doc_tags ORDER BY id")]
    rows = [[r["key"], json.loads(r["body"])] for r in db.execute("SELECT key, body FROM doc_catalog ORDER BY id")]
    links = [[*(json.loads(r["body"])[k] for k in ("doc", "rec")), r["state"]]
             for r in db.execute("SELECT body, state FROM doc_links ORDER BY id")]
    assert len(names) == len(tags)
    return [tags, rows, links]


def load(doccat, export, db, data, ids, places):
    """export.restore's documents, after check_parts"""
    got = export.check_parts(data)
    n = {}
    if got["docCatalog"] or got["docTags"]:
        before = len(doccat.tags(db, 1))
        n["docCatalog"], here = doccat.restore(db, 1, [c for _, c in got["docCatalog"]], [t for _, t in got["docTags"]], places)
        n["docTags"], n["here"] = len(doccat.tags(db, 1)) - before, here
    if got["docLinks"]:
        n["docLinks"], here, n["docLinks_dropped"] = doccat.restore_links(db, 1, [x for _, x in got["docLinks"]], ids)
        n["here"] = n.get("here", 0) + here
    return {k: n.get(k, 0) for k in ("docCatalog", "docTags", "docLinks", "docLinks_dropped", "here")}


def back(r, doccat, export):
    def line(tags, bodies, links, data, ids, places):
        db = profile(tags, bodies)
        doccat.restore_links(db, 1, links, {(x["rec"]["type"], x["rec"]["id"]): x["rec"]["id"] for x in links if "id" in x["rec"]})
        before = state(db)
        db.execute("BEGIN")
        try:
            got = [load(doccat, export, db, data, {(kind, old): new for kind, old, new in ids}, places), *state(db)]
        except ValueError as x:
            got = ["no", str(x)]
        return _docs.line("back", [before, data, ids, sorted(places.items())], got)
    for _ in range(140 * TIMES):
        tags = {t: TAGS[t] for t in TAGS if r.random() < 0.5}
        bodies = [{k: v for k, v in body(r).items() if k != "ruled"} if r.random() < 0.3 else {} for _ in range(5)]
        data = {"docCatalog": [entry(r, r.randrange(8)) for _ in range(r.randrange(6))],
                "docTags": [{"name": n, "colour": r.randrange(12)} for n in r.sample(["Made tag", " new ONE", "Third", "fourth"], r.randrange(4))],
                "docLinks": [link(r) for _ in range(r.randrange(8))]}
        data = {k: v for k, v in data.items() if v or r.random() < 0.3}
        if r.random() < 0.25:
            data = wrong(r, data)
        ids = sorted({(r.choice(RECORDS), r.randrange(1, 4)): r.randrange(10, 99) for _ in range(12)}.items())
        yield line(tags, bodies, [link(r) for _ in range(r.randrange(4))], data, [[kind, old, new] for (kind, old), new in ids],
                   r.choice([{}, {1: 11}, {1: 11, 2: 12}]))
    # as many as a profile keeps, and one past it
    mark = {"kind": "key", "keyKind": "poa"}
    for n in (99, 100):
        yield line({}, [mark], [], {"docCatalog": [{"key": f"new:{i}", **mark} for i in range(n)]}, [], {})
    for n in (199, 200, 201):
        yield line({1: "Made tag"}, [], [], {"docTags": [{"name": f"t{i}", "colour": 0} for i in range(n)]}, [], {})
    for n in (199, 200):
        one_has = [{"doc": "made:0", "rec": {"type": "event", "key": "first"}, "state": "linked"}]
        yield line({}, [], one_has, {"docLinks": [{"doc": "made:0", "rec": {"type": "event", "key": f"k{i}"}, "state": "linked"}
                                                  for i in range(n)]}, [], {})


def lines():
    r = random.Random(SEED)
    with server() as (doccat, export, records):
        yield from changes(r, doccat, records)
        yield from names(r, doccat)
        yield from parts(r, doccat, export)
        yield from back(r, doccat, export)
