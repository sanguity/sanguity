"""Acts (acts.py): what is done to documents. The catalogue's Details, changes to many at once and their undo, tags,
links to records, saved views, key documents, rules (applied, run in the background, undone), documents added from an
upload and deleted, each by an editor and the owner, tried by the others, and refused in each way it can be.

Documents put in before the first step are an import's; their ids are the recording's random values. Steps beside the
requests (a second writer does them its own way): "documents N" (N documents as an import brings them), "key documents
N" and "links N of <doc>" (so many rows of a person's), "rules" (the background's rules run until nothing is left),
"limit NAME=value" (an upload's limit), "words" (a document's text as reading it leaves it), "link ..." (a row of
doc_links as it stands after changes made elsewhere), "... as the next change begins" (acts.py, meanwhile). After "documents N" a
list longer than 60, in a step's rows too, is written by its ends."""
import base64, datetime, json, os, struct

from acts import Parts

AT = datetime.datetime(2026, 11, 15, 12, tzinfo=datetime.timezone.utc).timestamp()

MODULES = ("doccat", "docrules", "docviews", "keydocs", "doc_add", "routes_doccat", "routes_docrules",
           "routes_keydocs", "routes_documents")
ROUTES = ("doccat", "docrules", "keydocs", "documents")
UNREACHED = {
    "the route's shape refuses it first, with 422": (
        "doccat.clean: raise CatalogError(\"There's nothing to change.\")",
        "doccat.clean: raise CatalogError(\"There's nothing to change.\") (2)",
        "doccat.clean: raise CatalogError(\"That tag isn't one of this profile's.\")",
        "doccat.clean: raise CatalogError(\"Filed is yes or no.\")",
        "doccat.restore_tag: raise CatalogError(\"There's nothing to change.\")",
        "doccat.bulk: raise CatalogError(\"There's nothing to change.\")",
        "doccat.bulk: raise CatalogError(\"There's nothing to change.\") (2)",
        "doccat.bulk: raise CatalogError(\"Filed is yes or no.\")",
        "docrules.check: raise RuleError(NOTHING)",
        "docrules.check: raise RuleError(doccat.NO_TAG)",
        "docrules.check: raise RuleError(\"On is yes or no.\")",
        "docrules.change: raise RuleError(NOTHING)",
        "doc_add.add: raise Refused(\"Choose at least one file to add.\")",
    ),
    "a re-key or a rebuild moving what is kept under a record's key: for the imports' cases": (
        "doccat.move_keys: raise",
        "doccat.move_keys: raise (2)",
        "doccat.move_keys: raise (3)",
        "doccat.move_keys: raise ValueError(\"not a link\")",
    ),
    "only loading an export reaches it: for the imports' cases": (
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS)",
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS) (2)",
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS) (3)",
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS) (4)",
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS) (5)",
        "doccat._ruled_from_export: raise ValueError(RULED_WORDS) from None",
        "doccat.from_export: raise ValueError(\"it isn't an object\")",
        "doccat.from_export: raise ValueError(f\"its key isn't text of at most {KEY_MAX} characters\")",
        "doccat.from_export: raise CatalogError(f\"A tag's name is 1 to {NAME_MOST} characters.\")",
        "doccat.from_export: raise CatalogError(f\"A document has at most {TAGS_MOST} tags.\")",
        "doccat.tag_from_export: raise ValueError(\"it isn't an object\")",
        "doccat.restore: raise NotFound(NO_SUCH)",
        "doccat.restore: raise CatalogError(f\"At most {keydocs.MOST} key documents.\")",
        "doccat.link_from_export: raise ValueError(\"it isn't an object\")",
        "doccat.link_from_export: raise ValueError(f\"its document's key isn't text of at most {KEY_MAX} characters\")",
        "doccat.link_from_export: raise CatalogError(REC_WORDS)",
        "doccat.link_from_export: raise CatalogError(REC_WORDS) (2)",
        "doccat.link_from_export: raise ValueError(\"its state isn't linked or unlinked\")",
        "doccat.restore_links: raise CatalogError(f\"A document links to at most {LINKS_MOST:,} records.\")",
        "doccat.restore_links: raise CatalogError(f\"A profile keeps at most {PROFILE_LINKS_MOST:,} links between documents and records.\")",
        "docrules.from_export: raise ValueError(\"it isn't an object\")",
        "docrules.from_export: raise RuleError(f\"A tag's name is 1 to {doccat.NAME_MOST} characters.\")",
        "docrules.from_export: raise RuleError(f\"A rule adds at most {TAGS_MOST} tags.\")",
        "docrules.restore: raise RuleError(f\"A profile has at most {MOST} document rules.\")",
        "doccat.move_profile: raise CatalogError(f\"At most {keydocs.MOST} key documents.\")   # (the setting's own cap, now that it's emptied each time)",
    ),
    "no request finds no record here: the document's key was just found from its records": (
        "doccat.key_hash: raise NotFound(NO_SUCH)",
        "doccat.first_event: raise NotFound(NO_SUCH) from None",
    ),
    "the route asks first whether it's linked, and says so": (
        "doccat.link: raise LinkConflict(LINKED_ALREADY)",
    ),
    "one account's views of more than 500 profiles": (
        "docviews.check_map: raise ViewError(MAP)",
    ),
    "the file read holds what the upload's list says of it": (
        "doc_add._check: raise Refused(uploads.empty(name)) (2)",
        "doc_add._check: raise Refused(f\"{name} is too big: a document can be at most {max_bytes() // config.MB} MB.\", 413) (2)",
    ),
    "only the phone app's own reader, or a server without its PDF reader, reaches it": (
        "doc_add._counted: raise Refused(str(e), 503) from None",
        "doc_add.of_count: raise Refused(\"This server can't check PDFs: its PDF reader is missing.\", 503)",
    ),
    "pages each checked as a page are joined": (
        "doc_add.add: raise Refused(f\"{shown(bad.name)} is a kind of JPEG that can't be a page: add it as a document of its \"",
    ),
    "a guard against a record Sanguity itself would make wrong": (
        "doc_add._written: raise Refused(\"The document came out in a shape Sanguity can't load. Nothing was added.\", 500)",
    ),
    "asked again under the write lock: only another request in between changes the answer": (
        "doc_add.add: raise Refused(IN_USE_WORDS, 409) (2)",
        "doc_add.still: raise now",
        "doc_add.still: raise Refused(\"No such document.\", 404)",
        "doc_add.delete: raise Refused(\"No such document.\" if e.status == 404 else str(e), e.status) from None",
    ),
    "more than 2,000 files beside the records of one download: not made here": (
        "routes_doccat.doc_zip: raise HTTPException(400, f\"These documents hold more than {doccat.ZIP_FILES_MOST} files with their pictures and \"",
    ),
}
# an Add refused once it has written a document's upload keeps that upload's row, marked discarded
MEANWHILE = "the membership another connection changes as the change begins (a step before it)"
REFUSED_WRITES = (*((status, r"/documents/add$", "the Add's own uploads, marked discarded") for status in (400, 409)),
                  (403, r"/documents/[^/]+/details$", MEANWHILE), (404, r"/documents/[^/]+$", MEANWHILE))
# requests whose answer stays whole where the case keeps only a part: each route's answer whole once
WHOLE = {
    "acts/docs-add": (
        ("DELETE", r"/documents/[^/]+/links/[^/]+$"),
        ("POST", r"/edits$"),
    ),
    "acts/docs-applied": (
        ("POST", r"/doc-tags$"),
        ("POST", r"/doc-tags/[^/]+/restore$"),
    ),
    "acts/docs-delete": (
        ("DELETE", r"/documents/[^/]+$"),
        ("POST", r"/documents/[^/]+/links$"),
    ),
    "acts/docs-inbox": (
        ("POST", r"/appeals$"),
        ("POST", r"/costs/bills$"),
    ),
    "acts/docs-kept": (
        ("POST", r"/api/me/notify/topic$"),
        ("POST", r"/followups$"),
        ("POST", r"/imports/[^/]+/undo$"),
        ("POST", r"/manual$"),
        ("PUT", r"/api/me/notify$"),
        ("PUT", r"/members$"),
    ),
    "acts/docs-keys": (
        ("DELETE", r"/keydocs/[^/]+$"),
        ("GET", r"/emergency$"),
    ),
    "acts/docs-links": (
        ("DELETE", r"/followups/[^/]+$"),
        ("POST", r"/journal$"),
    ),
    "acts/docs-tags": (
        ("PUT", r"/doc-tags/[^/]+$"),
    ),
}


def cases(fixtures):
    return []   # record.py's cases: none of these is one


def acts_cases():
    return [(f"acts/{name}", "UTC", AT, play) for name, play in (
        ("docs-details", details), ("docs-tags", tags), ("docs-links", links), ("docs-views", views),
        ("docs-emptied", emptied), ("docs-keys", key_documents), ("docs-bulk", bulk), ("docs-rules", rules), ("docs-add", add),
        ("docs-delete", delete), ("docs-second", second_profile), ("docs-applied", applied), ("docs-inbox", inbox),
        ("docs-kept", kept))]


# ---------------------------------------------------------------- made-up things

def pdf(words="Made up"):
    """A small PDF of one empty page, words in a comment of it."""
    objects = (b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 9 9]>>")
    out, at = bytearray(b"%PDF-1.4\n%" + words.encode() + b"\n"), []
    for n, body in enumerate(objects, 1):
        at.append(len(out))
        out += b"%d 0 obj%sendobj\n" % (n, body)
    table = len(out)
    out += b"xref\n0 4\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % x for x in at)
    return bytes(out + b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n" % table)


def segment(marker, body):
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def jpeg(width=8, height=8, components=1, frame=0xC0, mark=0):
    """A small JPEG's markers: a frame header and a picture's data, no real picture."""
    head = struct.pack(">BHHB", 8, height, width, components) + b"".join(bytes((n, 0x11, 0)) for n in range(1, components + 1))
    return (b"\xff\xd8" + segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00") + segment(frame, head)
            + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + bytes((0x2a, mark)) + b"\xff\xd9")


def png_chunk(kind, data):
    import zlib
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(width=8, height=8):
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + png_chunk(b"IDAT", b"made up") + png_chunk(b"IEND", b""))


def put(s, documents, origin="upload", fmt="fhir", costs=(), pays=(), own=True):
    """Before the first step: one import of records, each with its file. documents: [(file name, bytes, kind of record,
    title)]; a name already put keeps its document. Returns {file name: document id}."""
    from server import config, crypto, db as dbm, profiles as prof, records
    folder = os.path.join(config.DATA_DIR, "profiles", str(s.pid), "records")
    os.makedirs(folder, exist_ok=True)
    data = {"events": [], "details": {}, "labs": [], "costs": list(costs)}
    for n, (name, raw, kind, title) in enumerate(documents, 1):
        if raw is not None:
            crypto.write_file(os.path.join(folder, name), raw)
        data["events"].append({"id": n, "k": kind, "t": f"2026-10-{n:02d}T09:00:00", "title": title,
                               "key": f"made:{fmt}:{name}"})
        data["details"][str(n)] = {"type": "file", "url": name, "ext": name.rpartition(".")[2]}
    if pays:
        data["outOfPocket"] = {"payments": list(pays)}
    known = {}
    for r in s.db.execute("SELECT id, path, ext FROM documents WHERE profile_id=?", (s.pid,)):
        known[crypto.dec(r["path"])] = (r["id"], r["ext"])
    with dbm.transaction(s.db):
        keep, _ = prof.index_documents(s.db, s.pid, data["details"], lambda url: os.path.join(folder, url), known)
        iid = records.store(s.db, s.pid, data, origin, fmt)
        if own:   # (False: a second import's records of a document that stays the first's)
            prof.link_documents(s.db, iid, keep)
    records.forget()
    return {os.path.basename(crypto.dec(r["path"])): r["id"]
            for r in s.db.execute("SELECT id, path FROM documents WHERE profile_id=?", (s.pid,))}


def brief(s, answer, *keep):
    """The last step's answer, which carries the records whole, kept as only what's named of it."""
    s.brief({k: answer[k] for k in keep if k in answer})


def shapes(s, bodies, by="owner"):
    """Bodies the route's own shape refuses, and values it converts, each with the status it gets."""
    for method, path, body, want in bodies:
        s.ask(by, method, path, body, want=want)
        if want != 422:
            s.brief({})


def denied(s, method, path, body=None):
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, method, path, body, want=want)


def upload(s, files, finish=True, base=""):
    """An upload of {name: bytes} by the editor, -> its id. base: another profile's address."""
    up = s.ask("editor", "POST", f"{base}uploads")["id"]
    for name, data in files.items():
        s.ask("editor", "PUT", f"{base}uploads/{up}/files?path={name}", data)
    if finish:
        s.ask("editor", "POST", f"{base}uploads/{up}/finish")
    return up


def few(s):
    return put(s, [("letter.pdf", pdf("Letter"), "letter", "Made-up letter"),
                   ("scan.jpg", jpeg(), "document", "Made-up scan"),
                   ("report.pdf", pdf("Report"), "report", "Made-up report")])


def made_tag(s, name, colour=1):
    got = s.ask("editor", "POST", "doc-tags", {"name": name, "colour": colour}, want=201)
    brief(s, got, "tag")
    return got["tag"]["id"]


# ---------------------------------------------------------------- Details

def emptied(s):
    docs = put(s, [("letter.pdf", pdf("Letter"), "letter", "Made-up letter")], "upload", "fhir")
    path = f"documents/{docs['letter.pdf']}/details"

    def sent(body, want=200, by="editor"):
        got = s.ask(by, "PUT", path, body, want=want)
        brief(s, got, "doc", "detail")
    sent({"from": "Made Lab", "note": "Made up", "kept": "Drawer"})
    sent({"from": "   ", "note": "\n\n", "kept": " "})
    sent({"note": "x"})
    sent({"note": ""})
    sent({"title": "\u3164"})
    sent({"title": "x" * 300})
    sent({"title": "x" * 301}, 422)
    sent({"filed": False}, 422)
    sent({"suggest": True}, 422)
    sent({"add_tags": ["1"]}, 422)
    sent({"date": "2026-1-2"}, 422)
    sent({"from": "x"}, 401, None)
    got = s.ask("viewer", "GET", "documents")
    s.steps[-1]["answer"] = got


def details(s):
    docs = few(s)
    letter = f"documents/{docs['letter.pdf']}/details"
    denied(s, "PUT", letter, {"note": "x"})
    s.ask("admin", "PUT", letter, {"note": "x"}, want=404)
    s.ask(None, "PUT", letter, {"note": "x"}, want=401)
    first, second = made_tag(s, "Made tag"), made_tag(s, "Second tag", 2)

    def changed(body, by="editor", path=letter):
        got = s.ask(by, "PUT", path, body)
        brief(s, got, "doc", "undo")
        return got
    changed({"title": "  Renamed letter  ", "date": "2026-09-30", "kind": "letter", "from": " Made   Clinic ",
             "add_tags": [first, second], "note": "  A made-up note\n  its second line", "kept": "Blue folder"})
    changed({"title": "Renamed again", "was": {"title": "Renamed letter"}})
    changed({"date": "2026-09-29"}, "owner")
    s.ask("editor", "PUT", letter, {"note": "Mine", "was": {"note": "Nothing"}}, want=409)
    s.ask("editor", "PUT", letter, {"title": "Mine", "date": "2026-01-01", "was": {"title": "Older", "date": "2026-01-02"}}, want=409)
    changed({"note": "  A made-up note\n  its second line", "was": {"note": "Nothing"}})   # what's sent is held already
    changed({"kind": "key", "keyKind": "poa"})
    s.ask("editor", "PUT", letter, {"keyKind": "dnr", "was": {"keyKind": "polst"}}, want=409)
    s.ask("editor", "PUT", letter, {"keyKind": "dnr", "was": {"keyKind": ""}}, want=409)
    changed({"kind": "letter"})
    s.ask("editor", "PUT", letter, {"keyKind": "dnr", "was": {"keyKind": "poa"}}, want=409)   # no key document any more
    changed({"remove_tags": [second, 999], "tags": None})
    changed({"tags": [first, second]})
    changed({"from": "", "note": None, "kept": ""})
    changed({"suggest": False})
    changed({"suggest": False, "note": "Used"})
    # Mark filed, and its undo
    got = changed({"filed": True}, path=f"documents/{docs['scan.jpg']}/details")
    changed({"filed": True}, path=f"documents/{docs['report.pdf']}/details")
    s.ask("editor", "PUT", letter, {}, want=400)
    s.ask("editor", "PUT", letter, {"was": {}}, want=400)
    s.ask("editor", "PUT", "documents/nothing/details", {"note": "x"}, want=404)
    for bad in ({"kind": "folder"}, {"kind": "key"}, {"kind": "key", "keyKind": "will"}, {"from": "x" * 201},
                {"kept": "x" * 201}, {"note": "x" * 2001}, {"tags": [999]}, {"add_tags": [999]}, {"title": "  "}):
        s.ask("editor", "PUT", letter, bad, want=400)
    changed({"from": "x" * 200, "kept": "x" * 200, "note": "x" * 2000})
    s.fill("doc_tags", first, 50)
    many = [r[0] for r in s.db.execute("SELECT id FROM doc_tags ORDER BY id")]
    changed({"tags": many[:50]})
    s.ask("editor", "PUT", letter, {"tags": many[:51]}, want=400)
    s.ask("editor", "PUT", letter, {"add_tags": [many[51]]}, want=400)


# ---------------------------------------------------------------- tags

def tags(s):
    docs = few(s)
    for by, want in (("viewer", 403), ("none", 404), (None, 401)):
        s.ask(by, "POST", "doc-tags", {"name": "x", "colour": 0}, want=want)
    tid = made_tag(s, "  Made   tag ", 0)
    other = made_tag(s, "x" * 60, 11)
    for body in ({"name": "", "colour": 0}, {"name": "x" * 61, "colour": 0}, {"name": "made TAG", "colour": 0},
                 {"name": "New", "colour": 12}, {"name": "New", "colour": -1}):
        s.ask("editor", "POST", "doc-tags", body, want=400)
    for by, want in (("viewer", 403), ("none", 404)):
        s.ask(by, "PUT", f"doc-tags/{tid}", {"name": "y"}, want=want)
        s.ask(by, "DELETE", f"doc-tags/{tid}", want=want)
        s.ask(by, "POST", f"doc-tags/{tid}/restore", {"undo": {"id": tid, "name": "y", "colour": 1, "docs": []}}, want=want)
    for by, body in (("editor", {"name": "Renamed"}), ("owner", {"colour": 5}), ("editor", {"name": "renamed"})):
        brief(s, s.ask(by, "PUT", f"doc-tags/{tid}", body), "tag")
    for body in ({}, {"name": "X" * 60}, {"name": ""}, {"colour": 99}):
        s.ask("editor", "PUT", f"doc-tags/{tid}", body, want=400)
    for missing in (999, 2 ** 63):
        s.ask("editor", "PUT", f"doc-tags/{missing}", {"name": "y"}, want=404)
    s.ask("editor", "DELETE", "doc-tags/999", want=404)
    # on two documents, deleted, and back
    got = s.ask("editor", "POST", "documents/bulk", {"docs": [docs["letter.pdf"], docs["scan.jpg"]], "add_tags": [tid, other]})
    brief(s, got, "changed", "missing")
    s.ask("viewer", "GET", "doc-tags")
    shapes(s, (("POST", "doc-tags", {"name": "Shape", "colour": "2"}, 422), ("POST", "doc-tags", {"name": "Shape", "colour": True}, 422),
               ("PUT", f"doc-tags/{tid}", {"colour": 2.0}, 422), ("POST", f"doc-tags/{tid}/restore", {"undo": 1}, 422)))
    s.ask(None, "POST", "doc-tags", {"name": "x", "colour": 0}, want=401)
    got = s.ask("editor", "DELETE", f"doc-tags/{tid}")
    brief(s, got, "undo", "tag", "count")
    undo = got["undo"]
    s.ask("editor", "POST", f"doc-tags/{other}/restore", {"undo": undo}, want=400)   # another tag's address
    for bad in ({**undo, "sig": None}, {**undo, "sig": "a.b.c"}, {**undo, "sig": "é." + undo["sig"].partition(".")[2]},
                {**undo, "sig": undo["sig"][:-1] + ("0" if undo["sig"][-1] != "0" else "1")}, {**undo, "colour": 3},
                {**undo, "docs": [*undo["docs"], 3]}):
        if bad["docs"] != undo["docs"]:
            s.ask("editor", "PUT", f"documents/{docs['report.pdf']}/details", {"note": "Made up"})
            brief(s, {})
        s.ask("editor", "POST", f"doc-tags/{tid}/restore", {"undo": bad}, want=400)
    for never in (999, 2 ** 63):
        s.ask("editor", "POST", f"doc-tags/{never}/restore", {"undo": {**undo, "id": never}}, want=404)
    taken = made_tag(s, "Renamed", 2)
    s.ask("editor", "POST", f"doc-tags/{tid}/restore", {"undo": undo}, want=409)
    got = s.ask("editor", "DELETE", f"doc-tags/{taken}")
    brief(s, got, "count")
    got = s.ask("editor", "POST", f"doc-tags/{tid}/restore", {"undo": undo}, want=201)
    brief(s, got, "tag")
    theirs = s.ask("owner", "POST", "doc-tags", {"name": "The owner's", "colour": 4}, want=201)["tag"]["id"]
    brief(s, {})
    s.ask("owner", "PUT", f"documents/{docs['report.pdf']}/details", {"add_tags": [theirs]})   # its only tag
    brief(s, {})
    got = s.ask("owner", "DELETE", f"doc-tags/{theirs}")
    brief(s, got, "count")
    brief(s, s.ask("owner", "POST", f"doc-tags/{theirs}/restore", {"undo": got["undo"]}, want=201), "tag")
    brief(s, s.ask("owner", "DELETE", f"doc-tags/{theirs}"), "count")
    s.ask("editor", "POST", f"doc-tags/{tid}/restore", {"undo": undo}, want=409)
    for doc in ("letter.pdf", "report.pdf"):   # two of one title in a zip
        brief(s, s.ask("editor", "PUT", f"documents/{docs[doc]}/details", {"title": "Same"}), "doc")
    s.ask("viewer", "GET", f"doc-zip?docs={docs['letter.pdf']},{docs['report.pdf']}")
    # the most a profile has
    s.fill("doc_tags", other, 197)
    made_tag(s, "The two hundredth")
    s.ask("editor", "POST", "doc-tags", {"name": "One more", "colour": 0}, want=400)
    s.ask("viewer", "GET", f"doc-zip?docs={docs['letter.pdf']},{docs['scan.jpg']}")
    s.ask("viewer", "GET", "doc-zip?docs=" + ",".join(f"d{n}" for n in range(201)), want=400)
    s.ask("viewer", "GET", "doc-zip?docs=nothing", want=404)
    s.ask("viewer", "GET", "doc-zip", want=404)
    s.step("a document's file is gone from the folder", lambda db: os.remove(os.path.join(
        s.work_dir, "profiles", str(s.pid), "records", "report.pdf")))
    s.ask("viewer", "GET", f"doc-zip?docs={docs['report.pdf']}", want=404)


# ---------------------------------------------------------------- links

def links(s):
    docs = put(s, [("letter.pdf", pdf("Letter"), "letter", "Made-up letter"),
                   ("scan.jpg", jpeg(), "visit", "Made-up visit")])
    from server import appeals as ap
    letter = f"documents/{docs['letter.pdf']}/links"
    denied(s, "POST", letter, {"rec": {"type": "event", "id": 2}})
    denied(s, "DELETE", f"{letter}/{'0' * 32}")
    follow = s.ask("editor", "POST", "followups", {"text": "Made-up follow-up", "due": "2026-12-01"}, want=201)["id"]
    brief(s, {})
    unlinked = s.ask("editor", "POST", "followups", {"text": "Another made-up one", "due": "2026-12-02"}, want=201)["id"]
    brief(s, {})
    journal = s.ask("editor", "POST", "journal", {"kind": "note", "t": "2026-11-10", "note": "Made up"}, want=201)["id"]
    brief(s, {})

    def linked(kind, rid, by="editor", want=201):
        got = s.ask(by, "POST", letter, {"rec": {"type": kind, "id": rid}}, want=want)
        if want == 201:
            brief(s, got, "links")
            return got["links"]
        return None
    made = linked("event", 2)
    linked("followup", follow, "owner")
    linked("journal", journal)
    linked("event", 2, want=409)
    linked("event", 1, want=409)   # the import's own
    linked("event", 999, want=404)
    linked("followup", 999, want=404)
    linked("med", 1, want=404)
    linked("pill", 1, want=400)
    linked("followup", 0, want=400)
    s.ask("editor", "POST", "documents/nothing/links", {"rec": {"type": "event", "id": 2}}, want=404)
    # the import's link hidden, and shown again
    own = next(x for x in made if x.get("from") == "import")
    got = s.ask("editor", "DELETE", f"{letter}/{own['h']}")
    brief(s, got, "links")
    s.ask("editor", "DELETE", f"{letter}/{own['h']}", want=404)
    linked("event", 1)
    mine = next(x for x in made if x.get("from") != "import")
    got = s.ask("owner", "DELETE", f"{letter}/{mine['h']}")
    brief(s, got, "links")
    for bad in ("0" * 32, "nothex", "A" * 32):
        s.ask("editor", "DELETE", f"{letter}/{bad}", want=404)
    s.ask("editor", "DELETE", f"documents/nothing/links/{mine['h']}", want=404)
    # an appeal linked makes a document of no Kind an Appeal
    bill = s.ask("editor", "POST", "costs/bills", {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50},
                 want=201)["oop"]["bills"][0]["id"]
    brief(s, {})
    appeal = s.ask("editor", "POST", "appeals", {"of": "bill", "bill": bill, "rule": "other",
                                                 "days": {"file": 30, "decide": 20}, "denied": "2026-11-02"}, want=201)
    brief(s, {})
    got = s.ask("editor", "POST", f"documents/{docs['scan.jpg']}/links", {"rec": {"type": "appeal", "id": appeal["id"]}}, want=201)
    brief(s, got, "links")
    back = {"text": "Put back", "due": "2026-12-03", "links": [{"doc": docs["scan.jpg"]}]}
    s.ask("editor", "POST", "followups", back, want=201)
    brief(s, {})
    gone = s.ask("editor", "DELETE", f"followups/{follow}")
    brief(s, gone, "links")
    relinked = s.ask("editor", "POST", "followups", {"text": "Made-up follow-up", "due": "2026-12-01",
                                                     "links": [*(gone.get("links") or []), {"doc": "nothing"}]}, want=201)
    brief(s, relinked)
    follow = relinked["id"]
    shapes(s, (("POST", letter, {"rec": {"type": "event", "id": "2"}}, 422), ("POST", letter, {}, 422)), "editor")
    s.ask(None, "POST", letter, {"rec": {"type": "event", "id": 2}}, want=401)
    up = upload(s, {"linked.pdf": pdf("Linked")})
    # the most a document and a profile have
    s.short()

    def more(n, doc):
        def do(db):
            from server import db as dbm, doccat, records
            with dbm.transaction(db):
                key = doccat.row_key(db, s.pid, doc)
                dh = doccat.key_hash(db, key)
                for i in range(n):
                    ref = {"type": "followup", "id": 1000 + i}
                    db.execute("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created_by, created) "
                               "VALUES(?, ?, ?, ?, 'linked', NULL, ?)", (s.pid, dh, doccat.rec_hash(db, ref),
                                                                        records._enc({"doc": key, "rec": ref}), dbm.now()))
        s.step(f"links {n} of {doc}", do)
    held = s.db.execute("SELECT COUNT(*) FROM doc_links").fetchone()[0] - 2   # (two are the scan's)
    more(200 - held - 1, docs["letter.pdf"])
    brief(s, s.ask("editor", "POST", letter, {"rec": {"type": "event", "id": 2}}, want=201))   # the two hundredth
    s.ask("editor", "POST", letter, {"rec": {"type": "followup", "id": unlinked}}, want=400)

    def whole(db):   # the profile's most, on documents that are gone: their hashes are made up
        from server import db as dbm, doccat, records
        with dbm.transaction(db):
            have = db.execute("SELECT COUNT(*) FROM doc_links").fetchone()[0]
            body = records._enc({"doc": "made:gone", "rec": {"type": "bill", "id": 10_000}})
            db.executemany("INSERT INTO doc_links(profile_id, doc_hash, rec_hash, body, state, created_by, created) "
                           "VALUES(?, ?, ?, ?, 'linked', NULL, ?)",
                           [(s.pid, f"{i // 100:032x}", f"{i:032x}", body, dbm.now()) for i in range(20000 - have)])
    s.step("links to 20000 in the profile", whole)
    s.ask("editor", "POST", f"documents/{docs['scan.jpg']}/links", {"rec": {"type": "followup", "id": follow}}, want=400)
    s.ask("editor", "POST", "followups", back, want=400)
    s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["linked.pdf"], "link": {"type": "event", "id": 2}}, want=400)
    brief(s, {})


# ---------------------------------------------------------------- saved views

def views(s):
    few(s)
    view = {"name": " Made   view ", "filters": {"view": "inbox", "kind": ["letter", "letter"], "tag": [1],
            "year": ["2026", "-5"], "from": ["Made Clinic"], "source": ["Made"], "linked": ["none"], "key": True},
            "q": "  scan ", "sort": "title", "pin": True}
    for by in ("owner", "editor", "viewer"):
        s.ask(by, "PUT", "doc-views", {"value": [view], "was": []})
    s.ask("none", "PUT", "doc-views", {"value": []}, want=404)
    s.ask("admin", "PUT", "doc-views", {"value": []}, want=404)
    s.ask(None, "PUT", "doc-views", {"value": []}, want=401)
    s.ask("viewer", "PUT", "doc-views", {"value": [], "was": []}, want=409)
    s.ask("viewer", "PUT", "doc-views", {"value": [{"name": "Plain", "filters": {"view": "all", "key": False, "kind": []}}]})
    s.ask("viewer", "PUT", "doc-views", {"value": [{"name": "Plain", "filters": {"view": "all", "key": False, "kind": []}}]})
    named = {"name": "x"}
    for bad in ("x", [named] * 21, ["x"], [{"name": "x", "other": 1}], [{"name": " "}], [{"name": 3}],
                [{"name": "x" * 61}], [named, {"name": "X"}], [{**named, "q": "x" * 201}], [{**named, "q": 1}],
                [{**named, "sort": "big"}], [{**named, "pin": "yes"}], [{"name": str(n), "pin": True} for n in range(4)],
                [{**named, "filters": []}], [{**named, "filters": {"size": []}}], [{**named, "filters": {"view": "x"}}],
                [{**named, "filters": {"kind": "letter"}}], [{**named, "filters": {"kind": ["x"]}}],
                [{**named, "filters": {"tag": [0]}}], [{**named, "filters": {"year": ["x"]}}],
                [{**named, "filters": {"linked": ["all"]}}], [{**named, "filters": {"from": [""]}}],
                [{**named, "filters": {"from": ["x"] * 51}}], [{**named, "filters": {"key": 1}}]):
        s.ask("viewer", "PUT", "doc-views", {"value": bad}, want=400)
    pieces = [(b'{"value":[', 1)]   # 20 views of 9 long values each: past a profile's views in all
    for n in range(20):
        pieces.append((b'%s{"name":"%d","filters":{"from":[' % (b"," if n else b"", n), 1))
        for i in range(9):
            pieces += [(b'%s"%d' % (b"," if i else b"", i), 1), (b"x" * 10, 19), (b'"', 1)]
        pieces.append((b"]}}", 1))
    pieces.append((b"]}", 1))
    s.ask("viewer", "PUT", "doc-views", Parts(*pieces), want=400, headers={"content-type": "application/json"})
    s.ask("viewer", "PUT", "doc-views", {"value": []})
    s.ask("editor", "PUT", "doc-views", {"value": []})
    s.ask("owner", "PUT", "doc-views", {"value": []})


# ---------------------------------------------------------------- key documents

def key_documents(s):
    docs = put(s, [("letter.pdf", pdf("Letter"), "letter", "Made-up letter"),
                   ("scan.jpg", jpeg(), "visit", "Made-up visit")])
    s.records({"events": [{"id": 1, "k": "document", "t": "2026-10-03", "title": "No file", "key": "made:nofile"},
                          {"id": 2, "k": "med", "t": "2026-10-04", "title": "Made-up medication", "key": "made:med"}],
               "details": {}, "labs": [], "costs": []})
    denied(s, "PUT", "keydocs", {"event": 1, "kind": "poa"})
    denied(s, "DELETE", "keydocs/1")

    def marked(body, by="editor"):
        brief(s, s.ask(by, "PUT", "keydocs", body), "event")
    marked({"event": 1, "kind": "advance_directive", "kept": " In  the drawer "})
    marked({"event": 1, "kind": "organ", "kept": None}, "owner")
    marked({"event": 3, "kind": "polst", "kept": "x" * 200})
    s.ask("editor", "PUT", "keydocs", {"event": 4, "kind": "poa"}, want=400)
    s.ask("editor", "PUT", "keydocs", {"event": 999, "kind": "poa"}, want=404)
    s.ask("editor", "PUT", "keydocs", {"event": 1, "kind": "dnr", "kept": "x" * 201}, want=400)
    brief(s, s.ask("editor", "DELETE", "keydocs/1"), "event")
    s.ask("editor", "DELETE", "keydocs/1", want=404)
    s.ask("editor", "DELETE", "keydocs/999", want=404)
    marked({"event": 1, "kind": "poa"})
    marked({"event": 3, "kind": "poa", "kept": "In the safe"})
    got = s.ask("owner", "GET", "emergency")   # two of one kind marked: what is suggested for the card
    s.brief({k: v for k, v in got.items() if k not in ("card", "view", "sections")})
    shapes(s, (("PUT", "keydocs", {"event": "1", "kind": "poa"}, 200), ("PUT", "keydocs", {"event": 1.5, "kind": "poa"}, 422),
               ("PUT", "keydocs", {"event": 1, "kind": "will"}, 422)))
    s.ask(None, "DELETE", "keydocs/1", want=401)
    brief(s, s.ask("editor", "DELETE", "keydocs/1"), "event")
    brief(s, s.ask("owner", "DELETE", "keydocs/3"), "event")
    mark = {"kind": "poa", "kept": "x"}
    for bad in ("x", {f"made:{n}": mark for n in range(101)}, {"": mark}, {"made:a": {"kind": "will"}},
                {"made:a": {"kind": "poa", "kept": 1}}, {"made:a": {"kind": "poa", "kept": "x" * 201}}):
        s.ask("editor", "PUT", "settings/keyDocs", {"value": bad}, want=400)
    s.short()
    marked({"event": 1, "kind": "poa"})

    def more(db):
        from server import db as dbm, doccat
        with dbm.transaction(db):
            for n in range(99):
                doccat.put(db, s.pid, f"made:key:{n}", {"kind": "key", "keyKind": "other"}, None, bump=False)
    s.step("key documents 98", more)
    s.ask("editor", "PUT", "keydocs", {"event": 2, "kind": "poa"}, want=400)
    s.ask("editor", "PUT", f"documents/{docs['scan.jpg']}/details", {"kind": "key", "keyKind": "poa"}, want=400)
    s.ask("editor", "PUT", "keydocs", {"event": 1, "kind": "dnr"}, want=200)   # one already: its mark changed
    brief(s, {})


# ---------------------------------------------------------------- many at once

def bulk(s):
    few(s)
    s.short()
    ids = []

    def many(db):
        from server import db as dbm, records
        events = [{"id": n, "k": "document", "t": "2026-08-01", "title": f"Made {n}", "key": f"made:many:{n}"} for n in range(1, 501)]
        details = {str(n): {"type": "file", "url": f"/api/profiles/{s.pid}/documents/many{n:03d}", "ext": "pdf"} for n in range(1, 501)}
        with dbm.transaction(db):
            iid = records.store(db, s.pid, {"events": events, "details": details, "labs": [], "costs": []}, "upload", "fhir")
            from server import crypto
            db.executemany("INSERT INTO documents(id, profile_id, path, ext, import_id) VALUES(?, ?, ?, 'pdf', ?)",
                           [(f"many{n:03d}", s.pid, crypto.enc(f"many{n:03d}"), iid) for n in range(1, 501)])
        ids.extend(f"many{n:03d}" for n in range(1, 501))
    s.step("documents 500", many)
    tid = made_tag(s, "Made tag")
    denied(s, "POST", "documents/bulk", {"docs": ids[:1], "filed": True})

    def sent(body, by="editor"):
        got = s.ask(by, "POST", "documents/bulk", body)
        brief(s, got, "changed", "missing", "undo", "restored", "kept")
        return got
    got = sent({"docs": ids, "add_tags": [tid], "kind": "letter", "from": "Made Clinic", "filed": True})
    sent({"undo": got["undo"]})
    got = sent({"docs": [*ids[:3], ids[0], "gone"], "add_tags": [tid], "from": "Made Lab"}, "owner")
    s.ask("editor", "PUT", f"documents/{ids[0]}/details", {"from": "Changed since"})
    brief(s, {})
    sent({"undo": got["undo"]})
    got = sent({"docs": ids[:2], "kind": "report"})
    sent({"docs": ids[:2], "remove_tags": [tid], "from": ""})
    s.ask("editor", "PUT", f"documents/{ids[3]}/details", {"kind": "key", "keyKind": "poa"})
    brief(s, {})
    sent({"docs": ids[3:5], "kind": "bill"})
    got = sent({"docs": ids[5:6], "filed": True})
    undo = got["undo"]
    for body in ({}, {"docs": []}, {"docs": ids[:1]}, {"kind": "letter"}, {"docs": ids[:1], "kind": "key"},
                 {"docs": ids[:1], "add_tags": [999]}, {"docs": ids[:1], "remove_tags": [999]},
                 {"docs": ids[:1], "kind": "folder"}, {"docs": ids[:1], "from": "x" * 201},
                 {"docs": [*ids, "one-more"], "filed": True}, {"undo": undo, "docs": ids[:1]}, {"undo": undo, "filed": True},
                 {"undo": "x"}, {"undo": "é.x"}, {"undo": undo[:-1] + ("0" if undo[-1] != "0" else "1")}, {"undo": None}):
        s.ask("editor", "POST", "documents/bulk", body, want=400)
    sent({"undo": undo})
    sent({"undo": undo})   # nothing left as it was: all kept
    sent({"docs": ids[6:8], "from": "First Lab", "kind": "letter", "filed": True})
    got = sent({"docs": ids[6:8], "from": "Second Lab", "kind": "report"})
    sent({"undo": got["undo"]})   # back to the first, not to nothing
    shapes(s, (("POST", "documents/bulk", {"docs": ids[:1], "filed": False}, 422),
               ("POST", "documents/bulk", {"docs": ids[:1], "add_tags": ["1"]}, 422),
               ("POST", "documents/bulk", {"docs": "x", "filed": True}, 422)))
    got = s.ask("viewer", "GET", "documents")
    s.brief({"docs": got["docs"][:3], "count": len(got["docs"])})
    s.ask("viewer", "GET", "doc-rules")


# ---------------------------------------------------------------- rules

def rules(s):
    docs = put(s, [("labs.pdf", pdf("Made"), "document", "Made labs report"),
                   ("scan.jpg", jpeg(), "document", "Made-up scan")])

    def words(db):
        from server import crypto, db as dbm
        with dbm.transaction(db):
            db.execute("INSERT OR REPLACE INTO document_text(doc_id, body, state, at) VALUES(?, ?, 'found', ?)",
                       (docs["scan.jpg"], crypto.enc("A made-up invoice from the Made Clinic"), int(s.instant)))
    tid = made_tag(s, "Made tag")
    s.step("words", words)
    rule = {"words": "labs", "tags": [tid], "kind": "report", "from": "Made Lab"}
    denied(s, "POST", "doc-rules", rule)

    def ruled(method, path, body=None, by="editor"):
        got = s.ask(by, method, path, body, want=201 if method == "POST" else 200)
        return got["rules"]
    first = ruled("POST", "doc-rules", rule)[0]["id"]
    second = ruled("POST", "doc-rules", {"match": "phrase", "field": "text", "words": "  Made   Clinic ", "from": "Clinic",
                                          "on": True}, "owner")[1]["id"]
    for by, want in (("viewer", 403), ("none", 404), (None, 401)):
        s.ask(by, "PUT", f"doc-rules/{first}", {"on": False}, want=want)
        s.ask(by, "DELETE", f"doc-rules/{first}", want=want)
        s.ask(by, "POST", f"doc-rules/{first}/apply", {"dry": True}, want=want)
        s.ask(by, "POST", f"doc-rules/{first}/undo", {"undo": {}}, want=want)
    for body in ({"move": "up"}, {"move": "down"}, {"move": "up"}, {"match": "all", "field": "name"},
                 {"from": None, "kind": "", "on": False}, {"kind": "report", "on": True, "match": "any", "field": "either"}):
        ruled("PUT", f"doc-rules/{second if 'move' in body else first}", body)
    bad = ({"match": "some"}, {"field": "date"}, {"words": "x" * 201}, {"tags": [999]}, {"tags": list(range(1, 22))},
           {"kind": "key"}, {"kind": "folder"}, {"from": "x" * 201}, {"words": " . "}, {"words": " ".join(map(str, range(21)))},
           {"words": "x", "tags": []})
    for body in bad:
        s.ask("editor", "POST", "doc-rules", {"words": "x", "from": "y", **body} if "tags" not in body or body["tags"] else body, want=400)
    for body in ({}, {"move": None}, {"words": ""}, {"tags": None, "kind": None, "from": None}):
        s.ask("editor", "PUT", f"doc-rules/{first}", body, want=400)
    s.ask("editor", "PUT", "doc-rules/999", {"on": False}, want=404)
    s.ask("editor", "DELETE", "doc-rules/999", want=404)
    s.ask("editor", "POST", "doc-rules/999/apply", {"dry": True}, want=404)
    s.ask("editor", "POST", "doc-rules/999/apply", {}, want=404)
    s.ask("editor", "POST", "doc-rules/999/undo", {"undo": {}}, want=404)
    # applied: what it would, then done, then undone
    s.ask("editor", "POST", f"doc-rules/{first}/apply", {"dry": True})
    s.ask("editor", "POST", f"doc-rules/{first}/apply", {"dry": True, "titles": True})
    got = s.ask("editor", "POST", f"doc-rules/{first}/apply", {})
    s.ask("editor", "POST", f"doc-rules/{first}/apply", {})   # nothing more to change: nothing logged
    other = s.ask("owner", "POST", f"doc-rules/{second}/apply", {})
    undo = got["undo"]
    for bad in ({}, {**undo, "rule": second}, {**undo, "apply": "x"}, {**undo, "apply": "0" * 16}, {**undo, "sig": "0" * 64},
                {**undo, "sig": "é"}):
        s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": bad}, want=400)
    s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": undo})
    s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": undo})   # nothing of it left
    # what a person changed since is left
    got = s.ask("editor", "POST", f"doc-rules/{first}/apply", {})
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"from": "Mine"}), "doc")
    s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": got["undo"]})
    s.ask("editor", "POST", f"doc-rules/{second}/undo", {"undo": other["undo"]})
    # a person choosing what a rule set, then its undo; another rule over a rule's Kind; all words, then any
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"kind": "", "from": ""}), "doc")
    got = s.ask("editor", "POST", f"doc-rules/{first}/apply", {})
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"kind": "report", "add_tags": [tid]}), "doc")
    s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": got["undo"]})
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"kind": "", "from": "", "tags": []}), "doc")
    got = s.ask("editor", "POST", f"doc-rules/{first}/apply", {})
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"remove_tags": [tid]}), "doc")
    s.ask("editor", "POST", f"doc-rules/{first}/undo", {"undo": got["undo"]})
    brief(s, s.ask("editor", "PUT", f"documents/{docs['labs.pdf']}/details", {"kind": "", "from": "", "tags": []}), "doc")
    s.ask("editor", "POST", f"doc-rules/{first}/apply", {})
    third = ruled("POST", "doc-rules", {"words": "made labs absent", "match": "all", "field": "name", "kind": "letter",
                                        "from": "Third"})[-1]["id"]
    for change in ({}, {"match": "any"}, {"match": "phrase"}, {"words": "made labs", "match": "phrase"}):
        if change:
            ruled("PUT", f"doc-rules/{third}", change)
        s.ask("editor", "POST", f"doc-rules/{third}/apply", {"dry": True, "titles": True})
    got = s.ask("editor", "POST", f"doc-rules/{third}/apply", {})
    s.ask("editor", "POST", f"doc-rules/{third}/undo", {"undo": got["undo"]})
    ruled("DELETE", f"doc-rules/{third}")
    shapes(s, (("POST", "doc-rules", {"words": "x", "tags": ["1"]}, 422), ("POST", "doc-rules", {"words": "x", "on": "true"}, 422),
               ("PUT", f"doc-rules/{first}", {"move": "left"}, 422), ("POST", f"doc-rules/{first}/apply", {"dry": 1}, 422),
               ("POST", f"doc-rules/{first}/undo", {"undo": []}, 422)))
    s.ask(None, "POST", "doc-rules", rule, want=401)
    # a document added waits, the background runs the rules on it
    up = upload(s, {"more-labs.pdf": pdf("More")})
    more = s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["more-labs.pdf"]}, want=201)
    brief(s, more, "added")

    def read_text(db):
        from server import crypto, db as dbm
        with dbm.transaction(db):
            db.execute("INSERT OR REPLACE INTO document_text(doc_id, body, state, at) VALUES(?, ?, 'found', ?)",
                       (more["added"][0]["doc"], crypto.enc("Made Clinic\nBlood test results\nDate of service: 11/02/2026\n"
                                                            "Dr Made Person"), int(s.instant)))
    s.step("the added document's text is read", read_text)

    def background(db):
        from server import docrules
        for _ in range(20):
            if not docrules.step(db):
                return
        raise AssertionError("rules left")
    s.step("rules", background)
    ruled("PUT", f"doc-rules/{first}", {"on": True}, "owner")
    got = s.ask("owner", "POST", f"doc-rules/{first}/apply", {})
    s.ask("owner", "POST", f"doc-rules/{first}/undo", {"undo": got["undo"]})
    ruled("DELETE", f"doc-rules/{second}", by="owner")
    s.fill("doc_rules", first, 98)
    ruled("POST", "doc-rules", rule)
    s.ask("editor", "POST", "doc-rules", rule, want=400)


# ---------------------------------------------------------------- added

def add(s):
    docs = put(s, [("letter.pdf", pdf("Letter"), "letter", "Made-up letter")])
    denied(s, "POST", "documents/add", {"upload": 1, "files": ["a.pdf"]})

    def added(body, want=201, by="editor"):
        got = s.ask(by, "POST", "documents/add", body, want=want)
        brief(s, got, "added", "skipped", "linked", "detail", "known")
        return got
    up = upload(s, {"Made visit 12.2024.pdf": pdf("One"), "photo.jpg": jpeg(mark=1), "picture.png": png()})
    added({"upload": up, "files": ["Made visit 12.2024.pdf", "photo.jpg", "picture.png"], "at": "2026-11-14T08:30:00"})
    added({"upload": up, "files": ["photo.jpg"]}, 409)   # added from another tab
    # the same file again: refused, or skipped, and linked to the record the Add came from
    up = upload(s, {"again.pdf": pdf("One"), "new.pdf": pdf("Two"), "picture.png": png()})
    added({"upload": up, "files": ["new.pdf", "again.pdf"]}, 409)
    added({"upload": up, "files": ["picture.png"]}, 409)
    added({"upload": up, "files": ["new.pdf", "new.pdf"]}, 400)
    added({"upload": up, "files": ["other.pdf"]}, 400)
    added({"upload": up, "files": ["new.pdf"], "link": {"type": "event", "id": 999}}, 404)
    added({"upload": up, "files": ["new.pdf"], "link": {"type": "pill", "id": 1}}, 400)
    added({"upload": up, "files": ["new.pdf", "again.pdf", "picture.png"], "skip_known": True,
           "link": {"type": "event", "id": 1}, "at": "2020-01-01T00:00"}, by="owner")
    shapes(s, (("POST", "documents/add", {"upload": "1", "files": ["a.pdf"]}, 409),
               ("POST", "documents/add", {"upload": 1, "files": []}, 422),
               ("POST", "documents/add", {"upload": 1, "files": ["a.pdf"], "one": "yes", "title": 3}, 422)), "editor")
    s.ask(None, "POST", "documents/add", {"upload": 1, "files": ["a.pdf"]}, want=401)
    up = upload(s, {"page.jpg": jpeg(mark=9), "when.pdf": pdf("When")})
    added({"upload": up, "files": ["page.jpg"], "one": True, "title": "\u00e9" * 150, "at": "2026-13-40T00:00:00"})
    added({"upload": up, "files": ["when.pdf"]}, 409)
    def known(db):   # as the background's reading of the file's fingerprint leaves it
        from server import db as dbm, doc_sha
        with dbm.transaction(db):
            db.execute("UPDATE documents SET sha=? WHERE id=?", (doc_sha.of_bytes(db, pdf("Letter")), docs["letter.pdf"]))
    s.step("the imported letter's fingerprint is read", known)
    up = upload(s, {"dated.pdf": pdf("Dated"), "slash.jpg": jpeg(mark=11)})
    added({"upload": up, "files": ["dated.pdf"], "at": "2026-11-17T09:00:00"})
    up = upload(s, {"slash.jpg": jpeg(mark=11)})
    added({"upload": up, "files": ["slash.jpg"], "one": True, "title": "Made a/b"})
    up = upload(s, {"letter.pdf": pdf("Letter")})
    own = s.ask("editor", "GET", "documents")
    s.brief({})
    first_doc = docs["letter.pdf"]
    linked = next(x for x in own["docs"] if x["doc"] == first_doc)
    brief(s, s.ask("editor", "DELETE", f"documents/{first_doc}/links/{linked['links'][0]['h']}"), "links")
    added({"upload": up, "files": ["letter.pdf"], "skip_known": True, "link": {"type": "event", "id": 1}})
    brief(s, s.ask("editor", "POST", "edits", {"event": 1, "action": "hide"}, want=201))
    up = upload(s, {"letter.pdf": pdf("Letter")})
    added({"upload": up, "files": ["letter.pdf"]}, 409)
    up = upload(s, {"x.pdf": pdf("Five"), "y.pdf": pdf("Five")})
    added({"upload": up, "files": ["x.pdf", "y.pdf"]}, 400)

    def checks(seconds):
        def do(db):
            from server import doc_add
            doc_add.CHECK_SECONDS = seconds
        s.step(f"limit CHECK_SECONDS={seconds}", do)
    checks(0)
    added({"upload": up, "files": ["x.pdf"]}, 400)
    checks(120)

    def cut_off(db):   # a count still running when the time runs out reads as unreadable
        from server import doc_add
        times = iter((0.0, 0.0, 1000.0))
        real = doc_add._monotonic
        def clock():
            got = next(times, None)
            if got is None:
                doc_add._monotonic = real
                return real()
            return got
        doc_add._monotonic = clock
    s.step("clock past the Add's time while a PDF is counted", cut_off)
    up = upload(s, {"cut.pdf": b"%PDF-1.4\ncut short"})
    added({"upload": up, "files": ["cut.pdf"]}, 400)
    up = upload(s, {"once.pdf": pdf("Two")})
    added({"upload": up, "files": ["once.pdf"], "skip_known": True, "link": {"type": "event", "id": 1}})
    added({"upload": up + 100, "files": ["once.pdf"]}, 404)
    up = upload(s, {"once.pdf": pdf("Three")}, finish=False)
    added({"upload": up, "files": ["once.pdf"]}, 400)
    # photos as the pages of one document
    up = upload(s, {"a.jpg": jpeg(mark=2), "b.jpg": jpeg(mark=3), "c.jpg": jpeg(mark=2), "c.png": png(9, 9), "c.pdf": pdf("Four"),
                    "cmyk.jpg": jpeg(components=4, mark=4), "long.jpg": jpeg(width=60000, height=10, mark=5)})
    added({"upload": up, "files": ["a.jpg", "c.jpg"], "one": True}, 400)
    for name in ("c.png", "c.pdf", "cmyk.jpg", "long.jpg"):
        added({"upload": up, "files": ["a.jpg", name], "one": True}, 400)
    added({"upload": up, "files": ["a.jpg", "b.jpg"], "one": True, "title": "Two pages"})
    # what can't be a document
    bad = {"empty.pdf": b"", "notes.txt": b"made-up text", "photo.heic": b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00heic",
           "nothing.jpg": b"\xff\xd8\xff\xd9", "short.png": b"\x89PNG\r\n\x1a\nshort",
           "zero.png": png(0, 5), "huge.png": png(100000, 100000), "broken.pdf": b"%PDF-1.4 broken",
           "locked.pdf": base64.b64decode(LOCKED), "odd.jpg": b"\xff\xd8" + segment(0xC0, struct.pack(">BHHB", 8, 8, 8, 1)) + b"\xff\xe1\x00"}
    up = upload(s, bad)
    for name in bad:
        added({"upload": up, "files": [name]}, 400)
    for body in ({"files": ["a.pdf"] * 101}, {"files": [f"{n}.jpg" for n in range(101)], "one": True}):
        added({"upload": up, **body}, 413 if not body.get("one") else 400)
    up = upload(s, {f"{n}.pdf": pdf(f"Many {n}") for n in (1, 2)})

    def limit(name, value):
        def do(db):
            from server import config
            real = setting[0]
            config.setting = lambda n: value if n == name else real(n)
        s.step(f"limit {name}={value}", do)
    from server import config
    setting = [config.setting]
    limit("UPLOAD_MAX_FILE_MB", 0)
    added({"upload": up, "files": ["1.pdf"]}, 413)
    added({"upload": up, "files": ["1.pdf", "2.pdf"], "one": True}, 413)
    limit("UPLOAD_MAX_FILES", 1)
    s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["1.pdf", "2.pdf"]}, want=422)
    s.step("limits as they were", lambda db: setattr(config, "setting", setting[0]))
    # an upload an import has read
    s.step("an import reads the upload", lambda db: taken(db, s.pid, up))
    added({"upload": up, "files": ["1.pdf"]}, 409)


LOCKED = (
    "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgPGIxODNiZmYxMjk+Cj4+CmVuZG9iagoyIDAgb2JqCjw8Ci9UeXBlIC9QYWdlcwov"
    "Q291bnQgMQovS2lkcyBbIDQgMCBSIF0KPj4KZW5kb2JqCjMgMCBvYmoKPDwKL1R5cGUgL0NhdGFsb2cKL1BhZ2VzIDIgMCBSCj4+CmVuZG9iago0"
    "IDAgb2JqCjw8Ci9UeXBlIC9QYWdlCi9SZXNvdXJjZXMgPDwKPj4KL01lZGlhQm94IFsgMC4wIDAuMCA3MiA3MiBdCi9QYXJlbnQgMiAwIFIKPj4K"
    "ZW5kb2JqCjUgMCBvYmoKPDwKL1YgMQovUiAyCi9MZW5ndGggNDAKL1AgNDI5NDk2NzI5MgovRmlsdGVyIC9TdGFuZGFyZAovTyA8NGZkZDhhMjY2"
    "NDBiMDgyMGQyNjQyNTcxMzI2YWM3NmJkY2YwMWU2MDBhNDBhZDkzODJiM2FhZGU1NDkwYmViZj4KL1UgPDZiZDYyMmY3NThmZjcyYzA2MTkyYzE3"
    "MmI2NmI2ODI0ODc0NTMxYjM1NTQyODM2MWI5OTBmZDk0NWUzZDZhMDk+Cj4+CmVuZG9iagp4cmVmCjAgNgowMDAwMDAwMDAwIDY1NTM1IGYgCjAw"
    "MDAwMDAwMTUgMDAwMDAgbiAKMDAwMDAwMDA1OSAwMDAwMCBuIAowMDAwMDAwMTE4IDAwMDAwIG4gCjAwMDAwMDAxNjcgMDAwMDAgbiAKMDAwMDAw"
    "MDI1OSAwMDAwMCBuIAp0cmFpbGVyCjw8Ci9TaXplIDYKL1Jvb3QgMyAwIFIKL0luZm8gMSAwIFIKL0lEIFsgPDkyYjYyM2YzMDlkYTI3ZDdjYjEw"
    "ZDdkNjMyYmU5ZDA3PiA8OTJiNjIzZjMwOWRhMjdkN2NiMTBkN2Q2MzJiZTlkMDc+IF0KL0VuY3J5cHQgNSAwIFIKPj4Kc3RhcnR4cmVmCjQ3Mwol"
    "JUVPRgo=")


def taken(db, pid, up):
    """The upload as one an import has read: a job holding it."""
    from server import db as dbm
    with dbm.transaction(db):
        db.execute("INSERT INTO jobs(profile_id, upload_id, state, created) VALUES(?, ?, 'done', ?)", (pid, up, dbm.now()))


# ---------------------------------------------------------------- deleted

def delete(s):
    docs = put(s, [("shared.pdf", pdf("Shared"), "document", "Made-up shared")], "manual", "documents")
    put(s, [("bill.pdf", pdf("Bill"), "claim", "Made-up bill")], "manual", "documents",
        pays=[{"d": "2026-10-08", "amount": 5, "payee": "Made Clinic", "key": "manual:made", "receipt": "made:documents:bill.pdf"}])
    ids = put(s, [("shared.pdf", None, "document", "Made-up shared again")], "upload", "fhir", own=False)
    docs = put(s, [("import.pdf", pdf("Import"), "document", "Made-up imported")])
    up_labs = None
    up = upload(s, {"own.pdf": pdf("Own"), "typed.pdf": pdf("Typed"), "labs.pdf": pdf("Labs")})
    got = s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["own.pdf", "labs.pdf"]}, want=201)
    brief(s, got, "added")
    own, labs = (a["doc"] for a in got["added"])
    denied(s, "DELETE", f"documents/{own}")
    denied(s, "POST", f"documents/{own}/read-results")
    brief(s, s.ask("editor", "PUT", f"documents/{own}/details", {"title": "Renamed", "date": "2026-01-02", "note": "Made up",
                                                                "kind": "letter"}), "doc")
    brief(s, s.ask("editor", "POST", f"documents/{own}/links", {"rec": {"type": "event", "id": 1}}, want=201), "links")
    brief(s, s.ask("editor", "DELETE", f"documents/{own}"), "deleted")
    s.ask("editor", "DELETE", f"documents/{own}", want=404)
    s.ask("editor", "DELETE", "documents/nothing", want=404)
    s.ask("editor", "DELETE", f"documents/{docs['shared.pdf']}", want=409)
    s.ask("editor", "DELETE", f"documents/{docs['bill.pdf']}", want=409)
    s.ask("editor", "DELETE", f"documents/{docs['import.pdf']}", want=409)
    # a document whose lab results are being read
    s.ask("editor", "POST", f"documents/{labs}/read-results", want=202)
    s.ask("editor", "POST", "documents/nothing/read-results", want=404)
    s.ask("editor", "DELETE", f"documents/{labs}", want=409)
    s.ask("owner", "POST", f"documents/{labs}/read-results", want=409)
    up = upload(s, {"last.pdf": pdf("Last")})
    got = s.ask("owner", "POST", "documents/add", {"upload": up, "files": ["last.pdf"]}, want=201)
    brief(s, got, "added")
    brief(s, s.ask("owner", "DELETE", f"documents/{got['added'][0]['doc']}"), "deleted")


# ---------------------------------------------------------------- a second profile

def rule_made(s, words, **more):
    got = s.ask("editor", "POST", "doc-rules", {"words": words, **more}, want=201)
    s.brief({})
    return got["rules"][-1]["id"]


def run_rules(s):
    def do(db):
        from server import docrules
        for _ in range(20):
            if not docrules.step(db):
                return
        raise AssertionError("rules left")
    s.step("rules", do)


def text_read(s, doc, words):
    def do(db):
        from server import crypto, db as dbm
        with dbm.transaction(db):
            db.execute("INSERT OR REPLACE INTO document_text(doc_id, body, state, at) VALUES(?, ?, 'found', ?)",
                       (doc, crypto.enc(words), int(s.instant)))
    s.step("a document's text is read", do)


def second_profile(s):
    """A second profile of the editor's, asked with the ids of the first's tags, rules, records and documents."""
    docs = put(s, [("labs.pdf", pdf("Made"), "document", "Made labs report")])
    mine = docs["labs.pdf"]
    tid = made_tag(s, "Made tag")
    rid = rule_made(s, "labs", tags=[tid], **{"from": "Made Lab"})
    follow = s.ask("editor", "POST", "followups", {"text": "Made-up follow-up", "due": "2026-12-01"}, want=201)["id"]
    s.brief({})
    second = s.ask("editor", "POST", "/api/profiles", {"name": "Second"})["id"]
    base = f"/api/profiles/{second}/"
    up = upload(s, {"labs.pdf": pdf("Other")}, base=base)
    theirs = s.ask("editor", "POST", f"{base}documents/add", {"upload": up, "files": ["labs.pdf"]}, want=201)["added"][0]["doc"]
    run_rules(s)
    got = s.ask("editor", "GET", f"{base}doc-rules")
    assert not got["rules"]
    for method, path, body, want in (
            ("POST", "doc-rules", {"words": "labs", "tags": [tid]}, 400), ("PUT", f"doc-tags/{tid}", {"name": "Theirs"}, 404),
            ("DELETE", f"doc-tags/{tid}", None, 404), ("POST", "documents/bulk", {"docs": [theirs], "add_tags": [tid]}, 400),
            ("POST", "documents/bulk", {"docs": [theirs], "remove_tags": [tid]}, 400),
            ("PUT", f"documents/{theirs}/details", {"add_tags": [tid]}, 400), ("PUT", f"documents/{theirs}/details", {"tags": [tid]}, 400),
            ("PUT", f"documents/{mine}/details", {"note": "Theirs"}, 404), ("DELETE", f"documents/{mine}", None, 404),
            ("PUT", f"doc-rules/{rid}", {"on": False}, 404), ("DELETE", f"doc-rules/{rid}", None, 404),
            ("POST", f"doc-rules/{rid}/apply", {"dry": True}, 404), ("POST", f"doc-rules/{rid}/undo", {"undo": {}}, 404),
            ("POST", f"documents/{theirs}/links", {"rec": {"type": "followup", "id": follow}}, 404),
            ("POST", f"documents/{theirs}/links", {"rec": {"type": "event", "id": 1}}, 404),
            ("POST", f"documents/{mine}/links", {"rec": {"type": "event", "id": 1}}, 404),
            ("PUT", "keydocs", {"event": 1, "kind": "poa"}, 404), ("DELETE", "keydocs/1", None, 404)):
        s.ask("editor", method, base + path, body, want=want)
    got = s.ask("editor", "GET", f"{base}documents")
    s.steps[-1]["answer"] = got

    def change(db):   # a row of med_entries that changes a record's medication: not one of the person's own
        from server import db as dbm, records
        with dbm.transaction(db):
            db.execute("INSERT INTO med_entries(profile_id, body, created_name, created) VALUES(?, ?, 'recorder', ?)",
                       (s.pid, records._enc({"key": "made:med", "own": False}), dbm.now()))
    s.step("a change to a medication of the records", change)
    entry = s.db.execute("SELECT id FROM med_entries").fetchone()[0]
    s.ask("editor", "POST", f"documents/{mine}/links", {"rec": {"type": "med", "id": entry}}, want=404)


# ---------------------------------------------------------------- rules: which one holds, and undone

def applied(s):
    docs = put(s, [("labs.pdf", pdf("Made"), "document", "Made labs report"),
                   ("accent.pdf", pdf("Accent"), "document", "Made r\u00e9port")])
    labs = docs["labs.pdf"]
    tid = made_tag(s, "Made tag")
    one = rule_made(s, "labs", kind="report", **{"from": "First Lab"})
    two = rule_made(s, "labs", kind="letter", **{"from": "Second Lab"})

    def apply(rid, **more):
        return s.ask("editor", "POST", f"doc-rules/{rid}/apply", more)

    def undo(rid, got):
        s.ask("editor", "POST", f"doc-rules/{rid}/undo", {"undo": got["undo"]})
    apply(two)
    got = apply(one)
    undo(one, got)
    apply(one)
    apply(two)   # the earlier one's stays
    apply(rule_made(s, "report", tags=[tid]), dry=True, titles=True)
    apply(rule_made(s, "ade lab", match="phrase", tags=[tid]), dry=True, titles=True)
    # fifty tags on a document: none more, from a rule or from a deleted tag put back
    spare = made_tag(s, "Spare tag", 2)
    s.fill("doc_tags", tid, 51)
    many = [r[0] for r in s.db.execute("SELECT id FROM doc_tags WHERE id<>? ORDER BY id", (spare,))]
    got = s.ask("editor", "PUT", f"documents/{labs}/details", {"tags": [spare, *many[:48]]})
    brief(s, got, "undo")
    apply(rule_made(s, "labs", tags=many[48:51]))
    got = s.ask("editor", "DELETE", f"doc-tags/{spare}")
    back = got["undo"]
    brief(s, s.ask("editor", "PUT", f"documents/{labs}/details", {"add_tags": [many[51]]}), "undo")
    s.ask("editor", "POST", f"doc-tags/{spare}/restore", {"undo": back}, want=201)
    s.brief({})
    # what is typed, cleaned; a tag added that is held, or added and taken off at once
    got = s.ask("editor", "PUT", f"documents/{labs}/details", {"from": "Made\u202e\u0007Lab", "title": "Made\u202e\u0007title",
                                                               "note": "Made\u0007 note\u202e\n\u200bsecond", "kept": "a\u0000b"})
    brief(s, got, "doc")
    brief(s, s.ask("editor", "POST", "documents/bulk", {"docs": [labs], "add_tags": [many[1]]}), "changed", "undo")
    brief(s, s.ask("editor", "POST", "documents/bulk", {"docs": [labs], "add_tags": [many[51]], "remove_tags": [many[51]]}), "changed")
    # a change undone after one of its tags was deleted
    got = s.ask("editor", "PUT", f"documents/{docs['accent.pdf']}/details", {"tags": [many[2], many[3]]})
    brief(s, got, "undo")
    got = s.ask("editor", "POST", "documents/bulk", {"docs": [docs["accent.pdf"]], "remove_tags": [many[2], many[3]]})
    s.brief({})
    s.ask("editor", "DELETE", f"doc-tags/{many[2]}")
    s.brief({})
    s.ask("editor", "POST", "documents/bulk", {"undo": got["undo"]})


def inbox(s):
    """Documents waiting in the Inbox, with rules: an appeal's letter, a rule switched off, filing, and the text read
    after the name."""
    docs = put(s, [("bill.pdf", pdf("Bill"), "document", "Made-up bill")])
    bill = s.ask("editor", "POST", "costs/bills", {"service": "2026-10-01", "provider": "Made Clinic", "amount": 50},
                 want=201)["oop"]["bills"][0]["id"]
    s.brief({})
    appeal = s.ask("editor", "POST", "appeals", {"of": "bill", "bill": bill, "rule": "other",
                                                 "days": {"file": 30, "decide": 20}, "denied": "2026-11-02"}, want=201)["id"]
    s.brief({})
    link = {"rec": {"type": "appeal", "id": appeal}}
    brief(s, s.ask("editor", "PUT", f"documents/{docs['bill.pdf']}/details", {"kind": "report"}), "doc")
    brief(s, s.ask("editor", "POST", f"documents/{docs['bill.pdf']}/links", link, want=201), "links")

    def available(db):
        from server import ocr
        ocr.available = lambda: True   # weakened: the reader of text isn't run here: its text is put by the steps
    s.step("text can be read", available)

    def add(name, words):
        up = upload(s, {name: pdf(words)})
        got = s.ask("editor", "POST", "documents/add", {"upload": up, "files": [name]}, want=201)
        s.brief({})
        return got["added"][0]["doc"]
    letter, other = add("appeal-letter.pdf", "One"), add("other-letter.pdf", "Two")
    brief(s, s.ask("editor", "POST", f"documents/{letter}/links", link, want=201), "links")
    rid = rule_made(s, "letter", kind="letter")
    off = rule_made(s, "letter", **{"from": "Off Lab"}, on=False)
    plain = rule_made(s, "plain", kind="other")
    byword = rule_made(s, "invoice", field="text", **{"from": "Read Lab"})
    run_rules(s)
    text_read(s, other, "A made-up invoice")
    run_rules(s)
    got = s.ask("viewer", "GET", "documents")
    s.steps[-1]["answer"] = got
    plain_doc = add("plain.pdf", "Three")
    run_rules(s)
    s.ask("editor", "POST", f"doc-rules/{plain}/apply", {})
    # filed with no Kind chosen: the Inbox's own goes, a rule's stays
    unread = add("unread.pdf", "Four")
    for doc in (unread, other, plain_doc):
        got = s.ask("editor", "PUT", f"documents/{doc}/details", {"filed": True})
        s.ask("editor", "POST", "documents/bulk", {"undo": got["undo"]})
        brief(s, s.ask("editor", "POST", "documents/bulk", {"docs": [doc], "filed": True}), "changed", "undo")
    # a Kind a rule set, chosen again by a person: theirs from then on
    chosen = add("chosen-letter.pdf", "Five")
    s.ask("editor", "POST", f"doc-rules/{rid}/apply", {})
    brief(s, s.ask("editor", "POST", "documents/bulk", {"docs": [chosen], "kind": "letter"}), "changed", "undo")
    # a rule's Kind Other, over a later rule's in the Inbox, stays when filed
    after = add("after.pdf", "Six")
    first = rule_made(s, "after", kind="other")
    second = rule_made(s, "after", kind="report")
    for rule in (second, first):
        s.ask("editor", "POST", f"doc-rules/{rule}/apply", {})
    brief(s, s.ask("editor", "PUT", f"documents/{after}/details", {"filed": True}), "doc")
    assert rid and off and byword


# ---------------------------------------------------------------- what stays when a document goes

def kept(s):
    put(s, [("shared.pdf", pdf("Shared"), "document", "Made-up shared")], "manual", "documents")
    docs = put(s, [("linked.pdf", pdf("Linked"), "document", "Made-up linked")], "manual", "documents")
    s.records({"events": [{"id": 1, "k": "document", "t": "2026-10-09", "title": "The same record",
                           "key": "made:documents:shared.pdf"}], "details": {}, "labs": [], "costs": []})
    both = put(s, [("two.pdf", pdf("Two records"), "letter", "Made-up first record")], "upload", "fhir")
    put(s, [("two.pdf", None, "letter", "Made-up second record")], "upload", "documents", own=False)
    events = [r[0] for r in s.db.execute("SELECT id FROM events WHERE profile_id=? ORDER BY id", (s.pid,))]
    # a key document's mark, asked of a document's second record
    s.ask("editor", "PUT", "keydocs", {"event": events[-1], "kind": "poa", "kept": "Made\u202e\u0007drawer"})
    brief(s, s.ask("editor", "GET", "documents"), "docs")
    # a link Sanguity makes, beside a person's row of it: taken off, then linked again
    shared = docs["shared.pdf"]
    own = s.ask("viewer", "GET", "documents")["docs"]
    s.brief({})
    made = next(x for x in own if x["doc"] == shared)["links"][0]

    def row(state, doc, rec):
        def do(db):
            from server import db as dbm, doccat, records
            with dbm.transaction(db):
                key = doccat.row_key(db, s.pid, doc)
                ref = doccat.ref_of(db, s.pid, rec)
                doccat._add_link(db, s.pid, doccat.key_hash(db, key), doccat.rec_hash(db, ref), key, ref, state, None)
                records._bump(db, s.pid)
        s.step(f"link {state} of {doc} to {rec['type']} {rec['id']}", do)
    row("linked", shared, {"type": made["type"], "id": made["id"]})
    brief(s, s.ask("editor", "DELETE", f"documents/{shared}/links/{made['h']}"), "links")
    follow = s.ask("editor", "POST", "followups", {"text": "Made-up follow-up", "due": "2026-12-01"}, want=201)["id"]
    s.brief({})
    row("unlinked", shared, {"type": "followup", "id": follow})
    brief(s, s.ask("editor", "POST", f"documents/{shared}/links", {"rec": {"type": "followup", "id": follow}}, want=201), "links")
    # who wants to be told of new records is told when someone else adds some
    def url(db):
        from server import db as dbm, settings
        with dbm.transaction(db):
            settings.put(db, "notify.url", "https://ntfy.example.com", scope="install")
    s.step("put notify.url", url)
    s.ask("owner", "POST", "/api/me/notify/topic")
    s.brief({})
    s.ask("owner", "PUT", "/api/me/notify", {"profile": s.pid, "kind": "results", "on": True})
    s.brief({})
    # added: a photo turned by its EXIF as a page, a picture's text kept, control characters in a name, an old time
    turned = jpeg()[:2] + segment(0xE1, b"Exif\x00\x00MM\x00*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, 6, 0, 0)) + jpeg()[2:]
    noted = png()[:-12] + png_chunk(b"tEXt", b"Location\x00Made Town") + png()[-12:]
    up = upload(s, {"turned.jpg": turned})
    got = s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["turned.jpg"], "one": True,
                                                    "title": "Made\u202e\u0007Lab", "at": "2020-01-01T10:00:00"}, want=201)
    s.brief({})
    up = upload(s, {"noted.png": noted, "named.pdf": pdf("Named")})
    got = s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["noted.png", "named.pdf"]}, want=201)
    noted_doc, named = (a["doc"] for a in got["added"])
    # its import undone and the same file added again: what was written of it stays
    brief(s, s.ask("editor", "PUT", f"documents/{noted_doc}/details", {"note": "Made up", "filed": True}), "doc")
    iid = s.db.execute("SELECT import_id FROM documents WHERE id=?", (noted_doc,)).fetchone()[0]
    s.ask("editor", "POST", f"imports/{iid}/undo")
    s.brief({})
    up = upload(s, {"noted.png": noted})
    s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["noted.png"]}, want=201)
    s.brief({})
    # deleted: another import holds the same record, and another document links to the one going
    brief(s, s.ask("editor", "PUT", f"documents/{shared}/details", {"note": "Shared"}), "doc")
    brief(s, s.ask("editor", "DELETE", f"documents/{shared}"), "deleted")
    event = s.db.execute("SELECT e.id FROM events e JOIN documents d ON d.import_id=e.import_id WHERE d.id=?", (named,)).fetchone()[0]
    brief(s, s.ask("editor", "POST", f"documents/{docs['linked.pdf']}/links", {"rec": {"type": "event", "id": event}}, want=201), "links")
    brief(s, s.ask("editor", "DELETE", f"documents/{named}"), "deleted")
    # typed in with another record: the import isn't the document's alone
    up = upload(s, {"typed.jpg": jpeg(mark=21)})
    s.ask("editor", "POST", "manual", {"save": True, "items": [
        {"kind": "document", "date": "2026-11-10", "title": "Typed", "upload": str(up), "file": "typed.jpg"},
        {"kind": "problem", "name": "Made problem"}]})
    s.brief({})
    typed = s.db.execute("SELECT id FROM documents ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    s.ask("editor", "DELETE", f"documents/{typed}", want=409)
    # access that ends while a change waits to be written
    s.meanwhile("editor", "viewer")
    s.ask("editor", "PUT", f"documents/{docs['linked.pdf']}/details", {"note": "Late"}, want=403)
    s.ask("owner", "PUT", "members", {"username": "editor", "role": "editor"})
    s.brief({})
    up = upload(s, {"late.pdf": pdf("Late")})
    late = s.ask("editor", "POST", "documents/add", {"upload": up, "files": ["late.pdf"]}, want=201)["added"][0]["doc"]
    s.brief({})
    s.meanwhile("editor")
    s.ask("editor", "DELETE", f"documents/{late}", want=404)
    s.ask("editor", "GET", "documents", want=404)
    assert both
