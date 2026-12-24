#!/usr/bin/env python3
"""The phone app's Documents (server/phone_documents.py): the list, one document in words, its pages and its copy.

- Agrees: the rows, their order, titles, icons, days and Kinds, and what's said with none, against the Documents
  page's own code (www/js/documents.js docDraw), run in node, with and without a search and a Kind: every importer sample
  with files, ten years of records and made-up ones, in three time zones.
- One document: only by its own profile and list; each way it's shown; a damaged or missing file said so.
- Pages: drawn through the reader (a thread, and a process that has the drawing code while the app has none); whatever comes
  back that isn't a PNG of a size that's shown is refused; a file being read meanwhile is neither stopped nor waited for long,
  goes first when both wait, and a stop never ends a page. How many pages there are: counted when asked, once, never as a document is opened.
- The copy: plain, one at a time, gone when it's done with, at a start, and after a failure or on a full phone.
- Nothing logs a title, a file's name or a search.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_documents.py
"""
import contextlib, errno, json, logging, os, re, shutil, sqlite3, struct, subprocess, sys, tempfile, threading, time, tracemalloc, types, unittest, urllib.parse, zlib
from unittest import mock

import test_phone_mode as pm   # (first: it points the app at a folder of its own, in phone mode)
import test_phone_timeline as tl
from test_phone_mode import ROOT, TMP, inside
from test_phone_timeline import ev, seen_as

import make_samples   # noqa: E402  (test_phone_timeline has its folder on the path)
from pagejs import page_js   # noqa: E402
from server import accounts, crypto, db as dbm, doccat, documents, handed, importers, ocr, pdfdoc, phone_add, phone_backup, phone_documents as pd, profiles as prof, reader, records, route_policy as rp, sandbox   # noqa: E402

PLAIN = os.path.join(TMP, "temporary")   # the app's temporary folder: only what a request leaves is ever in it
WAYS = ("America/New_York", "Europe/London", "Asia/Tokyo")
WORD = "zinnwaldite"
SCRAP = crypto.FIELD + "A" * 56   # looks sealed, and opens with no key


def setUpModule():
    tl.setUpModule()
    os.makedirs(PLAIN)
    tempfile.tempdir = PLAIN
    seen_as()
    dbm.connect().close()


def tearDownModule():
    tempfile.tempdir = None
    tl.tearDownModule()


# ---------------------------------------------------------------- made-up documents

def pdf(pages=1):
    doc = pdfdoc.Document(title="Made up")
    for n in range(pages):
        doc.page().text(50, 740, f"Page {n + 1}", size=12)
    return doc.output()


def png(w=200, h=260, head=None, more=b""):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head or struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + more + chunk(b"IDAT", b"made up") + chunk(b"IEND", b"")


def bring(pid, files, *made, labs=()):
    """Records (ev) whose files' url names one of files {name: bytes}, each sealed as an import seals them; labs: as in labs."""
    folder = tempfile.mkdtemp(dir=TMP)
    at = {}
    for n, (name, raw) in enumerate(files.items()):
        at[name] = os.path.join(folder, f"stored-{n}-{name.replace('/', '-')}")
        crypto.write_file(at[name], raw)
    data = json.loads(json.dumps(tl.of(*made, labs=list(labs))))
    with dbm.transaction(tl.DB):
        keep, _ = prof.index_documents(tl.DB, pid, data["details"], lambda url: at.get((url or "").split("#")[0]))
        prof.link_documents(tl.DB, records.store(tl.DB, pid, data, "upload", "fhir"), keep)
    return at


def file_of(i, t, title, name, k="document", **kw):
    return ev(i, k, t, title, "", {"type": "file", "url": name}, **kw)


def read_as(pid, doc, text=None, state="found", pages=1):
    """What the text recognition found in it, as its thread keeps it."""
    tl.DB.execute("INSERT OR REPLACE INTO document_text(doc_id, state, source, body, pages, read, tries, at) VALUES(?, ?, 'ocr', ?, ?, ?, 1, ?)",
                  (doc, state, crypto.enc(text) if text else None, pages, pages, dbm.now()))


def ask(pid, **query):
    r = inside("GET", f"/api/profiles/{pid}/phone/documents?{urllib.parse.urlencode(query)}")
    assert r.status_code == 200, r.body
    assert len(r.body) <= 200_000, len(r.body)
    return r.json()


def every(pid, **query):
    out, after = [], ""
    while after is not None:
        got = ask(pid, after=after, **query)
        out, after = out + got["rows"], got["next"]
    return out


def titles(pid, **query):
    return [r["title"] for r in every(pid, **query)]


def id_of(pid, title):
    return next(r["id"] for r in every(pid) if r["title"] == title)


def at(pid, doc, end=""):
    return f"/api/profiles/{pid}/phone/documents/{doc}{end}"


def opened(pid, title):
    r = inside("GET", at(pid, id_of(pid, title)))
    assert r.status_code == 200, r.body
    return r.json()


def path_of(doc):
    return crypto.dec(tl.DB.execute("SELECT path FROM documents WHERE id=?", (doc,)).fetchone()["path"])


@contextlib.contextmanager
def drawing(picture_of=None, start=reader.in_thread):
    """The app's reader, with this as its drawing code."""
    pd.forget()
    ocr.picture_of, sandbox.reader = picture_of, start
    try:
        yield
    finally:
        ocr.picture_of = sandbox.reader = None
        pd.forget()


# ---------------------------------------------------------------- the page's own code

AROUND = """
  var el = (tag, attrs, ...kids) => ({tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k != null), addEventListener() {},
      append(...a) { this.kids.push(...a); }, replaceChildren(...a) { this.kids = a.flat(Infinity); }}),
    icon = n => ({icon: n, classList: {add() {}}}), canEdit = () => EDITS, EDITS = true, keepFocus = f => f(), byId, CFG = {}, FMT = {}, state = {tab: "documents"},
    PROFILE = {id: 1}, PHONE = {matches: true};
  document.querySelector = () => null; document.body = document.documentElement = {};
"""
SHOWN = """
const all = (x, pred, out = []) => { if (x && typeof x === "object") { if (x.tag && pred(x)) out.push(x); for (const k of x.kids || []) all(k, pred, out); } return out; };
const classed = (x, c) => all(x, y => y.attrs.class === c), words = x => x.attrs.text ?? x.kids.filter(k => typeof k === "string").join("");
function shown(run) {
  useDates(run.zone, "mdy"); DATA = JSON.parse(PAGES[run.page]); byId = new Map(); EDITS = run.edits;
  for (const e of DATA.events) { e.ts = zParse(e.t); byId.set(e.id, e); }
  docList = {pid: 1, docs: run.docs};
  const at = new Map(docRows().map(r => [r.doc, r.e.ts]));
  return run.asks.map(([q, kind, found]) => {
    Object.assign(docState, {q, shown: 1e9}); docState.facets.kind = new Set(kind ? [kind] : []);
    docFound = {pid: 1, q: q.trim(), gen: 0, hit: docTextHits(found)};
    docUI = Object.fromEntries(["count", "list", "more", "empty", "facets", "tools", "btn", "pickAll"].map(k => [k, el("div")]));
    docDraw();
    const rows = classed(docUI.list, "doc-row").map(b => ({id: b.attrs["data-doc"], title: words(classed(b, "doc-t")[0]), icon: b.kids[0].icon,
      kind: classed(b, "doc-m")[0].kids[2], day: isoDay(at.get(b.attrs["data-doc"])), ts: at.get(b.attrs["data-doc"])}));
    return {rows,
      none: all(docUI.empty, x => x.tag === "p").map(words)[0] ?? null};
  });
}
"""


def on_the_page(pages, runs):
    code, given = os.path.join(TMP, "documents-page.js"), os.path.join(TMP, "documents-given.js")
    with open(code, "w", encoding="utf-8") as f:
        f.write(SHOWN)
    with open(given, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)};")
    return page_js("RUNS.map(shown)", ["dates.js", "util-app.js", "sources.js", "documents.js", code, given], AROUND)


def in_order(rows):
    """Rows of one moment by their id: the page puts those by its browser's order of the ids, which are random letters."""
    return [{k: v for k, v in r.items() if k != "ts"} for r in sorted(rows, key=lambda r: (-r["ts"], r["id"]))]


def made_up(name="Made up"):
    pid = tl.profile(name)
    bring(pid, {"letter.pdf": pdf(3), "scan.png": png(), "notes.txt": b"Bring your records.", "page.html": b"<p>Hello</p>", "report.pdf": pdf(), "x.docx": b"PK"},
          file_of(1, "2026-03-02T23:30:00-05:00", "Letter from Dr. Ana Pérez", "letter.pdf", "letter"),
          file_of(2, "2026-03-02T09:00:00", "Office visit", "letter.pdf#page=2", "visit"),
          file_of(3, "2026-04-01", "Consent form", "scan.png"), file_of(4, "2026-03-31", "", "notes.txt"),
          file_of(5, "2025-12-31T23:59:00", "After-visit page", "page.html", "contact"), file_of(6, "2026-01-05", "MRI of the knee", "report.pdf", "imaging"),
          file_of(7, "soon", "Never", "report.pdf"), file_of(8, "2024-02-29", "A form to fill in", "x.docx"), ev(9, "visit", "2026-01-01", "With no file"))
    read_as(pid, id_of(pid, "Consent form"), f"The word {WORD} and a café, read from the scan", pages=3)
    with dbm.transaction(tl.DB):
        t = doccat.make_tag(tl.DB, pid, "Knee clinic", 2)
    said = {"kind": "referral", "from": "Riverbend Clinic", "note": "Ask about the brace", "tags": [t["id"]], "filed": True}
    doccat.change(tl.DB, pid, records.document_key(tl.DB, pid, id_of(pid, "MRI of the knee")), lambda was: {**was, **said}, tl.UID)
    return pid


ASKS = [("", ""), ("", "letter"), ("", "other"), ("", "appeal"), ("perez", ""), ("Pérez letter", ""), ("letter", "letter"), ("letter", "imaging"), ("cafe", ""),
        (f"scan {WORD}", ""), (f"consent {WORD}", ""), ("riverbend brace", ""), ("KNEE clinic", ""), ("referral", ""), ("clinic", ""), ("fhir", ""), ("nothing has this", ""),
        ("  of  ", ""), ("a", "")]


class Agrees(unittest.TestCase):
    maxDiff = 3000

    def agrees(self, pids, asks=ASKS, ways=WAYS):
        """Each profile's list as the page has it, for each search and Kind; -> how many rows were held to it. The page doesn't
        say how many documents nobody has read, and its counts are of all of them (List.test_counts)."""
        self.addCleanup(seen_as)
        pages, runs, mine, n = [], [], [], 0
        for name, pid in pids.items():
            pages.append((records.served(tl.DB, pid) or b'{"events": []}').decode())
            docs = documents.listing(tl.DB, pid)["docs"]
            held = {d["doc"]: d["pages"] for d in docs}
            for zone in ways:
                seen_as(zone=zone)
                for edits in (True, False):
                    runs.append({"page": len(pages) - 1, "zone": zone, "edits": edits, "docs": docs,
                                 "asks": [[q, kind, ocr.words_found(tl.DB, pid, q)] for q, kind in asks]})
                    mine.append(((name, zone), held, [self.all(pid, q, kind, edits) for q, kind in asks]))
        for (of, held, lists), page in zip(mine, on_the_page(pages, runs), strict=True):
            for ask_, (rows, none), want in zip(asks, lists, page, strict=True):
                for r in want["rows"]:
                    pages_said = f", {held[r['id']]} page" + "s" * (held[r["id"]] != 1) if held[r["id"]] else ""
                    r["under"] = r.pop("kind") + pages_said
                self.assertEqual(rows, in_order(want["rows"]), (of, ask_))
                self.assertEqual(none and re.sub(r" The words in [\d,]+ documents? haven't been read yet\.$", "", none), want["none"], (of, ask_))
                n += len(rows)
        return n

    def all(self, pid, q, kind, edits):
        out, after = [], ""
        while after is not None:
            got = pd.listing(tl.DB, pid, tl.UID, kind, q, after, edits)
            out, after = out + got["rows"], got["next"]
        return out, got["none"]

    def test_on_made_up_ones(self):
        pid = made_up()
        self.assertGreater(self.agrees({"made up": pid, "none": tl.profile("No records"), "no files": tl.profile("No files", tl.CLINIC)}), 100)
        self.assertEqual({q: titles(pid, q=q) for q in ("cafe", "Perez", f"consent {WORD}", "riverbend brace", "knee CLINIC")}, {
            "cafe": ["Consent form"], "Perez": ["Letter from Dr. Ana Pérez"], f"consent {WORD}": ["Consent form"], "riverbend brace": ["MRI of the knee"],
            "knee CLINIC": ["MRI of the knee"]})
        self.assertEqual([(r["title"], r["under"], r["icon"]) for r in every(pid)], [
            ("Consent form", "Other, 3 pages", "file-text"), ("Document", "Other", "file-text"), ("Letter from Dr. Ana Pérez", "Letter", "mail"),
            ("MRI of the knee", "Referral", "scan-line"), ("After-visit page", "Report", "clipboard"), ("A form to fill in", "Other", "file-text")])

    def test_on_every_sample(self):
        pids = {}
        for imp, case, _ in make_samples.CASES:
            files = importers.files_in(os.path.join(make_samples.FIXTURES, imp, case))
            data = importers.run(files, name=imp)["data"]
            if not any(isinstance(d, dict) and d.get("type") == "file" for d in data["details"].values()):
                continue
            pids[f"{imp}/{case}"] = pid = tl.profile(case)
            with dbm.transaction(tl.DB):
                keep, _ = prof.index_documents(tl.DB, pid, data["details"], lambda url: files.get((url or "").split("#")[0]))
                prof.link_documents(tl.DB, records.store(tl.DB, pid, data, "upload", imp), keep)
        self.assertGreater(len(pids), 1)
        self.assertGreater(self.agrees(pids, [("", ""), ("report", ""), ("", "letter"), ("clinic", "")], WAYS[:1]), 20)

    def test_on_ten_years(self):
        pid = tl.ten_years()
        self.assertGreater(self.agrees({"ten years": pid}, [("", ""), ("visit", ""), ("", "other")], WAYS[:1]), 1000)
        first = ask(pid)
        self.assertEqual(len(first["rows"]), pd.PAGE)
        self.assertTrue(first["next"])

    def test_the_catalogues_lines(self):
        cats = [{}, {"kind": "key", "keyKind": "poa", "kept": "The safe", "from": "Riverbend Clinic", "tags": [2, 1, 9], "note": "Two\nlines", "filed": True},
                {"kind": "letter", "keyKind": "poa", "filed": False, "tags": []}, {"kind": "bill", "from": "Clinic", "tags": [1], "ruled": {"kind": 5, "from": 9, "tags": {"1": 6, "9": 5}}}]
        data = {"docTags": [{"id": 1, "name": "Knee", "colour": 0}, {"id": 2, "name": "Taxes", "colour": 1}], "docRules": [{"id": 5, "label": "Has “knee”"}, {"id": 6, "label": "Bills"}]}
        got = pd._Ready(data, {}, None)
        mine = [pd._catalogue(types.SimpleNamespace(listed={"cat": c}, got=got, shown={"kind": c.get("kind", "other")})) for c in cats]
        page = page_js(f"""(DATA = {json.dumps(data)}, {json.dumps(cats)}.map(doc => {{
          const dl = docDetailsPart({{id: 1, doc}}, {{type: "file", url: "/documents/A"}}).part[0].kids.find(x => x.tag === "dl").kids, said = (x, tag) => x.attrs?.text
            ?? (x.kids || [x]).map(k => typeof k === "string" ? k : said(k)).filter(Boolean).join(x.attrs?.class === "doc-ruled" ? "\\n" : ", ");
          return dl.flatMap((x, i) => x.tag === "dt" ? [{{label: x.attrs.text, said: said(dl[i + 1])}}] : []); }}))""", ["util-app.js", "documents.js", "doc-details.js"],
                       AROUND + "canEdit = () => false; var docOf = u => u.split('/').pop();")
        # the page says Filed or In the Inbox; the phone only that it isn't filed yet
        self.assertEqual(mine, [[{**x, "said": "Not yet"} if x["label"] == "Filed" else x for x in lines if x != {"label": "Filed", "said": "Filed"}] for lines in page])
        self.assertEqual([[x["said"] for x in lines if x["label"] == "Filed"] for lines in mine], [[], [], ["Not yet"], []])
        self.assertEqual(mine[1][1], {"label": "Legal kind", "said": "Healthcare power of attorney"})
        self.assertEqual(mine[3][-1]["said"], "Kind, by the rule “Has “knee””\nTag Knee, by the rule “Bills”")

    def test_the_icons_are_the_pages(self):
        self.assertEqual(page_js("KIND_ICON", ["util-app.js"], AROUND), pd.ICONS)


class List(unittest.TestCase):
    def test_hidden_there_is_hidden_here(self):
        with drawing(lambda *_: png()):
            self.hidden()

    def hidden(self):
        pid = made_up()
        doc = id_of(pid, "Consent form")
        self.assertEqual(inside("GET", at(pid, doc, "/pages/1")).status_code, 200)
        self.assertTrue(pd._pictures)   # (kept, and still not given below)
        event = next(e["id"] for e in json.loads(records.page(tl.DB, pid)[0])["events"] if e["title"] == "Consent form")
        r = inside("POST", f"/api/profiles/{pid}/edits", {"event": event, "action": "hide"})
        self.assertEqual(r.status_code, 201, r.body)
        self.assertNotIn("Consent form", titles(pid))
        self.assertEqual(titles(pid, q=WORD), [])
        for method, end in Whose.ENDS:
            self.assertEqual(inside(method, at(pid, doc, end)).status_code, 404, end)

    def test_counts(self):
        """How many the search finds of each Kind there is, whichever is chosen."""
        pid = made_up()

        def counts(**query):
            got = ask(pid, **query)["counts"]
            self.assertEqual([c["said"] for c in got], [documents.KINDS[c["kind"]] for c in got])
            return {c["kind"]: c["n"] for c in got}
        self.assertEqual(list(counts()), [k for k in documents.KINDS if k in ("letter", "referral", "report", "other")])
        for query, want in (({}, (1, 1, 1, 3)), ({"kind": "letter"}, (1, 1, 1, 3)), ({"q": "form"}, (0, 0, 0, 2)), ({"q": "form", "kind": "letter"}, (0, 0, 0, 2)),
                            ({"q": WORD}, (0, 0, 0, 1)), ({"q": "nothing has this"}, (0, 0, 0, 0))):
            self.assertEqual(counts(**query), dict(zip(("letter", "referral", "report", "other"), want)), query)

    def test_words_nobody_has_read(self):
        """An empty search says how many documents it couldn't look into, of the Kind chosen."""
        pid = made_up()   # two PDFs unread; the scan was; the other types never are
        none = lambda **query: ask(pid, **query)["none"]   # noqa: E731
        self.assertEqual(none(q="brac"), None)
        self.assertEqual(none(q="gravel"), "Nothing matches “gravel”. The words in 2 documents haven't been read yet.")
        self.assertEqual(none(q="gravel", kind="letter"), "Nothing matches “gravel” with these filters. The words in 1 document haven't been read yet.")
        self.assertEqual(none(q="gravel", kind="other"), "Nothing matches “gravel” with these filters.")
        self.assertEqual(none(kind="appeal"), "No documents with these filters.")
        read_as(pid, id_of(pid, "MRI of the knee"), state="none")
        read_as(pid, id_of(pid, "Letter from Dr. Ana Pérez"), "Some gravel")
        self.assertEqual((none(q="gravel"), none(q="sand")), (None, "Nothing matches “sand”."))

    def test_one_file_on_two_records(self):
        pid = made_up()
        self.assertEqual(titles(pid).count("Letter from Dr. Ana Pérez"), 1)
        self.assertNotIn("Office visit", titles(pid))
        self.assertEqual([(r["title"], r["day"]) for r in opened(pid, "Letter from Dr. Ana Pérez")["records"]],
                         [("Letter from Dr. Ana Pérez", "2026-03-02"), ("Office visit", "2026-03-02")])

    def test_pages_of_rows(self):
        pid = tl.profile("Many")
        bring(pid, {f"{n}.txt": b"x" for n in range(230)}, *(file_of(n + 1, f"2026-01-{n % 28 + 1:02d}", "T" * 5000 if n < 120 else f"Note {n}", f"{n}.txt") for n in range(230)))
        got = every(pid)
        self.assertEqual((len(got), len({r["id"] for r in got})), (230, 230))
        self.assertEqual([r["day"] for r in got], sorted((r["day"] for r in got), reverse=True))
        self.assertLessEqual(max(len(r["title"]) for r in got), pd.TITLE_MOST)

    def test_what_isnt_there(self):
        pid = made_up()
        for query in ("kind=nonsense", "after=nonsense", "after=" + "A" * 5000, "after=%F0%9F%98%80"):
            r = inside("GET", f"/api/profiles/{pid}/phone/documents?{query}")
            self.assertEqual(r.status_code, 400, query)
            self.assertNotIn(b"nonsense", r.body)

    def test_nothing_of_a_search_is_logged(self):
        pid = made_up()
        with self.assertLogs(level=logging.DEBUG) as said:
            logging.getLogger("sanguity").error("one line")
            ask(pid, q=WORD)
        self.assertNotIn(WORD, " ".join(said.output))
        self.assertEqual(tl.DB.execute("SELECT COUNT(*) FROM activity WHERE profile_id=? AND action='document'", (pid,)).fetchone()[0], 0)


class One(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pid = made_up()

    def test_in_words(self):
        got = opened(self.pid, "MRI of the knee")
        self.assertEqual(got["lines"], [{"label": "Kind", "said": "Referral"}, {"label": "From", "said": "Riverbend Clinic"}, {"label": "Tags", "said": "Knee clinic"},
                                        {"label": "Note", "said": "Ask about the brace"}])
        self.assertEqual((got["title"], got["day"]), ("MRI of the knee", "2026-01-05"))
        self.assertEqual(got["file"]["name"], "2026-01-05 MRI of the knee.pdf")
        self.assertRegex(got["file"]["size_said"], r"^[\d.]+ (bytes|KB)$")
        self.assertEqual(got["file"]["said"], "Anyone with this file can read it.")
        self.assertEqual(got["words_said"], "The words in this document haven't been read yet, so search finds it by its title and details only.")
        self.assertEqual([opened(self.pid, t)["words_said"] for t in ("Consent form", "Document", "After-visit page")], [None] * 3)   # read; never read

    def test_each_way_its_shown(self):
        with drawing():
            for title, want in (("Letter from Dr. Ana Pérez", ("pages", None, None, None)), ("Consent form", ("pages", 3, None, None)), ("MRI of the knee", ("pages", None, None, None)),
                                ("Document", ("text", None, "Bring your records.", None)), ("After-visit page", ("no", None, None, pd.NO_SHOW_SAID)),
                                ("A form to fill in", ("no", None, None, pd.NO_SHOW_SAID))):
                got = opened(self.pid, title)
                self.assertEqual((got["show"], got["pages"], got["text"], got["said"]), want, title)
                self.assertIs(got["saves"], True, title)   # one that can't be shown too

    def test_opening_one_is_logged_once(self):
        def logged():
            return [json.loads(crypto.dec(r["detail"])) for r in tl.DB.execute("SELECT detail FROM activity WHERE profile_id=? AND action='document'", (pid,))]
        with drawing(lambda *_: png()):
            for method, end in (*Whose.ENDS, ("GET", "/pages")):   # each on a profile of its own: any of them is an opening
                pid = made_up()
                doc = id_of(pid, "Consent form")
                self.assertEqual(logged(), [], end)
                for _ in range(2):
                    self.assertEqual(inside(method, at(pid, doc, end)).status_code, 200, end)
                self.assertEqual(logged(), [{"title": "Consent form"}], end)
        pd.clear()

    def test_a_scan_with_no_words(self):
        pid = tl.profile("Scans")
        bring(pid, {"a.png": png(), "b.png": png()}, file_of(1, "2026-01-01", "A photo", "a.png"), file_of(2, "2026-01-02", "Another", "b.png"))
        read_as(pid, id_of(pid, "A photo"), state="none")
        self.assertEqual(opened(pid, "A photo")["words_said"], "No words could be read in this scan, so search finds it by its title and details only.")
        read_as(pid, id_of(pid, "A photo"), state="failed")
        self.assertEqual(opened(pid, "A photo")["words_said"], pd.NO_WORDS_SAID)
        self.assertEqual(opened(pid, "Another")["words_said"], pd.UNREAD_SAID)

    def test_words_that_cant_be_opened(self):
        """One document's damaged words: both searches answer with the others, and its own page says it."""
        pid = tl.profile("Damaged words")
        bring(pid, {"a.png": png(), "b.png": png(), "c.png": png()}, file_of(1, "2026-01-01", "Broken", "a.png"), file_of(2, "2026-01-02", "Whole", "b.png"),
              file_of(3, "2026-01-03", "In plain", "c.png"))
        for title in ("Broken", "Whole", "In plain"):
            read_as(pid, id_of(pid, title), f"The word {WORD}", pages=3)
        for title, body in (("Broken", SCRAP), ("In plain", WORD)):   # (a field that isn't sealed is damage too)
            tl.DB.execute("UPDATE document_text SET body=?, read=1 WHERE doc_id=?", (body, id_of(pid, title)))
        self.assertEqual(titles(pid, q=WORD), ["Whole"])
        self.assertEqual([x["title"] for x in tl.every(pid, q=WORD)], ["Whole"])
        said = "The words read in this document are damaged, so search finds it by its title and details only."
        self.assertEqual([opened(pid, t)["words_said"] for t in ("Broken", "In plain", "Whole")], [said, said, None])
        self.assertEqual(titles(pid, q="broken"), ["Broken"])
        with mock.patch.object(ocr.config, "PHONE", False):   # weakened: a server, where such a text is an error as it was
            for search in (ocr.found_texts, ocr.words_found):
                with self.assertRaises((crypto.KeyError_, ValueError)):
                    search(tl.DB, pid, WORD)

    def test_texts(self):
        pid = tl.profile("Texts")
        long = ("Ten years of notes, “quoted”.\n" * 200_000).encode()
        self.assertGreater(len(long), 5_000_000)
        bring(pid, {"long.txt": long, "win.txt": "Café\r\nnaïve".encode("cp1252"), "wide.txt": "Größe 5".encode("utf-16"), "odd.txt": b"a\x00b\x1b[2J \xe2\x80\xaec\x07", "none.txt": b"",
                    "quotes.txt": b'"\\' * 200_000},
              *(file_of(n + 1, "2026-01-01", t, f"{t}.txt") for n, t in enumerate(("long", "win", "wide", "odd", "none", "quotes"))))
        got = opened(pid, "long")
        self.assertEqual(got["said"], pd.CUT_SAID)
        self.assertTrue(long.decode().startswith(got["text"][:-1]) and got["text"].endswith("…"))
        self.assertGreater(len(got["text"]), 100_000)
        for title in ("long", "quotes"):
            self.assertLessEqual(len(inside("GET", at(pid, id_of(pid, title))).body), 200_000)
        self.assertEqual([opened(pid, t)["text"] for t in ("win", "wide", "odd", "none")], ["Café\nnaïve", "Größe 5", "ab[2J c", ""])

    def test_a_password_or_no_page(self):
        with drawing():
            for said, want in (("encrypted", ("no", None)), (0, ("no", None)), ("unreadable", ("pages", None)), (-1, ("pages", None)), ({"a": 1}, ("pages", None)), (True, ("pages", None))):
                pd.forget()
                doc = id_of(self.pid, "Letter from Dr. Ana Pérez")
                counted = (409, {"detail": pd.NO_SHOW_SAID}) if want[0] == "no" else (200, {"pages": None})
                with mock.patch.object(sandbox, "run", return_value=said) as run:   # weakened: what a reader may say of a file, whatever is in it
                    for _ in range(2):   # what was found is kept, and one that couldn't be counted isn't tried again
                        r = inside("GET", at(self.pid, doc, "/pages"))
                        self.assertEqual((r.status_code, r.json()), counted, said)
                    self.assertEqual(run.call_count, 1)
                    got = opened(self.pid, "Letter from Dr. Ana Pérez")
                self.assertEqual((got["show"], got["pages"]), want, said)
                r = inside("GET", at(self.pid, doc, "/pages/1"))   # (there's no drawing code)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": pd.NO_SHOW_SAID}))

    def test_one_too_big_to_be_read(self):
        doc = id_of(self.pid, "Consent form")
        with drawing(lambda *_: png()), mock.patch.object(ocr, "MAX_BYTES", len(png()) - 1):   # weakened: a small file stands for a very big one
            got = opened(self.pid, "Consent form")
            self.assertEqual((got["show"], got["pages"], got["said"]), ("no", None, pd.NO_SHOW_SAID))
            self.assertEqual(inside("GET", at(self.pid, doc, "/pages")).json(), {"pages": None})
            r = inside("GET", at(self.pid, doc, "/pages/1"))
            self.assertEqual((r.status_code, r.json()), (409, {"detail": pd.NO_SHOW_SAID}))

    def test_a_damaged_or_missing_file(self):
        pid = made_up()
        broken, gone, text = (id_of(pid, t) for t in ("MRI of the knee", "Consent form", "Document"))
        before = every(pid)
        for doc in (broken, text):
            with open(path_of(doc), "r+b") as f:
                f.seek(-3, os.SEEK_END)
                f.write(b"xyz")
        os.remove(path_of(gone))
        self.assertEqual(every(pid), before)   # the list stands
        with drawing(lambda *_: png()):
            for doc in (broken, gone, text):
                got = inside("GET", at(pid, doc)).json()
                self.assertEqual((got["show"], got["pages"], got["text"], got["said"]), ("no", None, None, pd.DAMAGED_SAID))
                self.assertIs(got["saves"], False)
                self.assertEqual((r := inside("POST", at(pid, doc, "/copy"))).status_code, 409)
                self.assertEqual(r.json(), {"detail": pd.DAMAGED_SAID})
            letter = id_of(pid, "Letter from Dr. Ana Pérez")
            with open(path_of(letter), "r+b") as f:
                f.truncate(20)
            for path in (at(pid, broken, "/pages/1"), at(pid, gone, "/pages/1"), at(pid, letter, "/pages")):
                self.assertEqual(inside("GET", path).json(), {"detail": pd.DAMAGED_SAID})
        self.assertEqual(os.listdir(PLAIN), [])


class Whose(unittest.TestCase):
    ENDS = (("GET", ""), ("GET", "/pages/1"), ("POST", "/copy"))

    def test_another_profiles(self):
        mine, other = made_up(), made_up("Other")
        for doc in (id_of(other, "Consent form"), "none", "..", "%2e%2e", "x" * 5000):
            for method, end in (*self.ENDS, ("GET", "/pages")):
                self.assertEqual(inside(method, at(mine, doc, end)).status_code, 404, (doc[:20], end))

    def test_access_ended_and_a_viewers(self):
        pid = made_up()
        doc = id_of(pid, "Consent form")
        someone = accounts.create(tl.DB, "kim", password="seventeen quiet orange kites")[0]   # fictional
        self.addCleanup(tl.DB.execute, "DELETE FROM users WHERE id=?", (someone,))
        tl.DB.execute("INSERT INTO memberships(profile_id, user_id, role) VALUES(?, ?, 'owner')", (pid, someone))
        tl.DB.execute("UPDATE memberships SET role='viewer' WHERE profile_id=? AND user_id=?", (pid, tl.UID))
        with drawing(lambda *_: png()):
            for method, end in (*self.ENDS, ("POST", "/copy/done")):
                self.assertEqual(inside(method, at(pid, doc, end)).status_code, 200, end)
            inside("POST", at(pid, doc, "/copy"))
            tl.DB.execute("DELETE FROM memberships WHERE profile_id=?", (pid,))
            self.assertEqual(inside("GET", at(pid, doc)).status_code, 200, "each profile on a phone is its one person's")
            self.assertEqual(os.listdir(PLAIN), [pd.FOLDER])
            with mock.patch.object(pm.main, "role_of", return_value=None):   # weakened: no role, which no phone gives, so that what each route asks for is seen
                for method, end in (("POST", "/copy/done"), *self.ENDS, ("GET", "/pages")):   # a page that was kept too
                    self.assertEqual(inside(method, at(pid, doc, end)).status_code, 404, end)
                    self.assertEqual(os.listdir(PLAIN), [])   # and the copy goes, whoever says it's done with
                self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/documents").status_code, 404)

    def test_no_document_is_deleted_or_served_whole(self):
        pid = made_up()
        doc = id_of(pid, "Consent form")
        for method in ("GET", "HEAD", "DELETE"):
            self.assertEqual(inside(method, f"/api/profiles/{pid}/documents/{doc}").status_code, 404)


class Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pid = made_up()
        cls.letter, cls.scan, cls.page = (id_of(cls.pid, t) for t in ("Letter from Dr. Ana Pérez", "Consent form", "After-visit page"))

    def setUp(self):
        self.addCleanup(lambda: self.assertEqual((os.listdir(PLAIN), sandbox._answers), ([], set())))

    def drawn(self, doc, n=1, width=None):
        return inside("GET", at(self.pid, doc, f"/pages/{n}") + (f"?width={width}" if width is not None else ""))

    def refused(self, doc, said, status=409, busy=False, **kw):
        r = self.drawn(doc, **kw)
        self.assertEqual((r.status_code, r.json()), (status, {"detail": said, **({"busy": True} if busy else {})}))

    def test_a_page(self):
        asked = []

        def draw(file, n, width):
            with file.open() as f:
                asked.append((file.name, f.read()[:5], n, width))
            return png(width)
        with drawing(draw):
            r = self.drawn(self.letter, 2, 390)
            self.assertEqual((r.status_code, r.headers["content-type"], r.headers["cache-control"], r.body), (200, "image/png", "no-store", png(400)))
            self.assertEqual(asked, [("document.pdf", b"%PDF-", 1, 400)])
            self.drawn(self.letter, 2, 201)   # the same size: kept
            self.assertEqual(len(asked), 1)
            for width, want in ((1, 200), (200, 200), (10**9, 2000), (-5, 200), (None, 1000), (2000, 2000), (1999, 2000)):
                self.assertEqual(self.drawn(self.scan, 1, width).body, png(want), width)
            self.assertEqual(asked[-1][:2], ("document.png", b"\x89PNG\r"))

    def test_no_such_page(self):
        pid = tl.profile("Long")
        bring(pid, {"long.pdf": pdf(400)}, file_of(1, "2026-01-01", "Long", "long.pdf"))

        def draw(file, n, width):
            if n >= 400:
                raise ValueError("no such page in Long")
            return png()
        with drawing(draw):
            path = at(pid, id_of(pid, "Long"))
            for n, status in ((400, 200), (401, 409), (0, 404), (-1, 404), (10**30, 404)):   # not counted yet: the drawing says
                self.assertEqual(inside("GET", f"{path}/pages/{n}").status_code, status, n)
            self.assertEqual(inside("GET", f"{path}/pages").json(), {"pages": 400})
            self.assertEqual(inside("GET", path).json()["pages"], 400)
            bring(pid, {"photo.jpg": b"made up"}, file_of(2, "2026-01-02", "Photo", "photo.jpg"))
            self.assertEqual([inside("GET", at(pid, id_of(pid, "Photo"), f"/pages/{n}")).status_code for n in (1, 2)], [200, 404])
            r = inside("GET", f"{path}/pages/401")
            self.assertEqual((r.status_code, r.json()), (404, {"detail": pd.NO_PAGE_SAID}))

    def test_what_isnt_a_picture_of_a_page(self):
        def dies(*_):
            raise RuntimeError(WORD)

        def refuses(*_):
            raise ValueError(WORD)
        jpeg = b"\xff\xd8\xff\xe0" + b"x" * 100
        wide = struct.pack(">IIBBBBB", 40_000, 200, 8, 0, 0, 0, 0)
        crc = bytearray(png())
        crc[30] ^= 1
        for draw, said in ((lambda *_: png(head=wide), pd.PAGE_SAID), (lambda *_: jpeg, pd.PAGE_SAID), (lambda *_: png(more=b"\0" * 50 * 2**20), pd.PAGE_SAID), (lambda *_: b"", pd.PAGE_SAID),
                           (lambda *_: None, pd.PAGE_SAID), (lambda *_: 5, pd.PAGE_SAID), (lambda *_: png(0), pd.PAGE_SAID), (lambda *_: bytes(crc), pd.PAGE_SAID), (lambda *_: png()[:20], pd.PAGE_SAID),
                           (lambda *_: png(head=struct.pack(">IIBBBBB", 9, 9, 8, 0, 1, 0, 0)), pd.PAGE_SAID), (dies, pd.PAGE_SAID), (refuses, pd.NO_SHOW_SAID), (None, pd.NO_SHOW_SAID)):
            with drawing(draw):
                self.refused(self.scan, said)
                self.assertFalse(pd._pictures)
        with drawing(lambda *_: png(more=b"\0" * 11 * 2**20)):   # (as big as one may be, in many pieces)
            self.assertEqual(self.drawn(self.scan).status_code, 200)

    def test_a_reader_that_says_something_else(self):
        up, frame = reader.HEAD.pack(1, b"u"), lambda kind, body: reader.HEAD.pack(1 + len(body), kind) + body   # noqa: E731

        def saying(*frames):
            def start(job_fd, files_fd):
                r, w = os.pipe()
                os.write(w, b"".join(frames))
                os.close(w)
                return r, lambda: None
            return start
        long = frame(b"o", b'"' + b"x" * sandbox.ASIDE_RESULT + b'"')
        for frames in ((), (up,), (up, frame(b"p", png())), (up, frame(b"m", b'"text"'), frame(b"o", b"null")), (up, frame(b"p", png()), long),
                       (up, frame(b"m", b"[1]"), frame(b"p", png()), frame(b"o", b"null")), (up, frame(b"o", reader.encode(png()))), (up, frame(b"r", b""))):
            with drawing(start=saying(*frames)):
                self.refused(self.scan, pd.PAGE_SAID, busy=not frames)   # (one that never started may the next time)
        self.refused(self.scan, pd.PAGE_SAID, busy=True)   # none at all

    def flooding(self, frame, times):
        """A reader that's up and then says this frame so often; -> (what starts it, how many bytes of it were taken)."""
        taken, threads = [0], []

        def start(job_fd, files_fd):
            r, w = os.pipe()

            def say():
                with contextlib.suppress(BrokenPipeError):
                    os.write(w, reader.HEAD.pack(1, b"u"))
                    for _ in range(times):
                        at = 0
                        while at < len(frame):
                            at += (n := os.write(w, memoryview(frame)[at:]))
                            taken[0] += n
                os.close(w)
            threads.append(threading.Thread(target=say, daemon=True))
            threads[0].start()
            return r, lambda: threads[0].join(20)
        return start, taken

    def test_no_more_is_taken_than_a_page_may_be(self):
        start, taken = self.flooding(reader.HEAD.pack(1 + 2**20, b"p") + b"\0" * 2**20, 50)
        with drawing(start=start):
            self.refused(self.scan, pd.PAGE_SAID)
        self.assertLess(taken[0], pd.PICTURE_BYTES + 2 * 2**20)

    def test_small_pieces_take_no_more_memory(self):
        few = (reader.HEAD.pack(3, b"p") + b"ab") * 1000
        start, taken = self.flooding(few, 100)   # 200 KB of a picture in 100,000 pieces
        doc = pd._Doc(tl.DB, self.pid, tl.UID, self.scan)
        with drawing(start=start):
            tracemalloc.start()
            try:
                self.assertRaises(pd.Refused, pd._draw, doc, 1, 200)
                most = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertEqual(taken[0], 100 * len(few))
        self.assertLess(most, 2 * 2**20)

    def test_one_that_takes_too_long(self):
        def stalls(*_):   # (far longer than it may, but not for ever: then this fails instead of hanging)
            for _ in range(2000):
                time.sleep(.01)
            return png()
        with drawing(stalls), mock.patch.object(pd, "SECONDS", .5):   # weakened: only how long a page may take
            self.refused(self.scan, pd.PAGE_SAID, busy=True)
        r, w = os.pipe()
        self.addCleanup(os.close, w)
        with drawing(start=lambda *_: (r, lambda: None)), mock.patch.object(sandbox, "START_SECONDS", .2):   # weakened: only how long one may take to start
            self.refused(self.scan, pd.PAGE_SAID, busy=True)
        with drawing(), mock.patch.object(ocr, "counted", stalls), mock.patch.object(pd, "COUNT_SECONDS", .5):   # weakened: the same of a count, by a file that takes for ever
            self.assertEqual(self.count(), {"pages": None})
            with mock.patch.object(sandbox, "run") as run:   # weakened: to see it isn't asked
                self.assertEqual(self.count(), {"pages": None})   # not tried again
                run.assert_not_called()

    def count(self):
        return inside("GET", at(self.pid, self.letter, "/pages")).json()

    def test_the_count(self):
        self.assertEqual(self.count(), {"pages": None})   # with no reader
        with drawing():
            with mock.patch.object(sandbox, "run") as run:   # weakened: to see that opening one never asks the reader
                self.assertIsNone(opened(self.pid, "Letter from Dr. Ana Pérez")["pages"])
                run.assert_not_called()
            self.assertEqual(self.count(), {"pages": 3})
            self.assertEqual(opened(self.pid, "Letter from Dr. Ana Pérez")["pages"], 3)
            self.assertEqual([inside("GET", at(self.pid, doc, "/pages")).json()["pages"] for doc in (self.scan, self.page)], [3, None])
            pd.forget()
            self.assertIsNone(opened(self.pid, "Letter from Dr. Ana Pérez")["pages"])

    def test_a_type_that_has_no_pages(self):
        with drawing(lambda *_: png()):
            self.refused(self.page, pd.NO_SHOW_SAID)

    def test_drawn_in_a_process_of_its_own(self):   # as on Android: the app's own process has no drawing code
        code = ("import sys; sys.path[:0] = [sys.argv[1], sys.argv[1] + '/tests']\nfrom server import ocr, reader\n"
                "ocr.picture_of = lambda file, page, width: bytes.fromhex(sys.argv[5])\nreader.serve(*map(int, sys.argv[2:5]), True)")

        def start(job_fd, files_fd):
            r, w = os.pipe()
            p = subprocess.Popen([sys.executable, "-I", "-B", "-c", code, ROOT, str(job_fd), str(files_fd), str(w), png().hex()], env={}, pass_fds=(job_fd, files_fd, w),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.close(w)
            return r, lambda: (p.kill(), p.wait())
        with drawing(start=start):
            self.assertEqual(self.drawn(self.letter).body, png())
            self.assertEqual(self.count(), {"pages": 3})

    @contextlib.contextmanager
    def busy(self):
        """A reader that draws page 98 and up only once let go: gives (one has begun, let go)."""
        began, go = threading.Semaphore(0), threading.Event()

        def draw(file, n, width):
            if n >= 97:
                began.release()
                while not go.wait(.01):
                    pass
            return png()
        with drawing(draw):
            try:
                yield began, go
            finally:
                go.set()

    def meanwhile(self, fn):
        """fn in a thread: (the thread, what it gave, or the error it raised)."""
        out = []

        def work():
            try:
                out.append(fn())
            except ValueError as e:
                out.append(e)
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t, out

    def an_import(self):
        """A file read as an import's is: waiting its turn however long, and stopped by a stop."""
        with sandbox.named("made up"), sandbox.nameless() as (f, fd):
            f.write(b"made up")
            f.close()
            return sandbox.run("server.ocr:drawn", handed.Handed(fd, 0, 7, "document.png"), 98, 200)

    def until(self, true):
        end = time.monotonic() + 20
        while not true():
            self.assertLess(time.monotonic(), end)
            time.sleep(.01)

    def test_while_a_file_is_being_read(self):
        with self.busy() as (began, go):
            reading, out = self.meanwhile(self.an_import)
            self.assertTrue(began.acquire(timeout=20))
            with mock.patch.object(pd, "WAIT", .05), mock.patch.object(pd, "COUNT_WAIT", .05):   # weakened: only how long a page waits
                said = {"detail": "A file is being read. Try again when it's done.", "busy": True}   # (busy: not so of one that's damaged)
                self.assertEqual((self.drawn(self.scan).json(), self.count()), (said, said))
            got = opened(self.pid, "Letter from Dr. Ana Pérez")   # opened all the same
            self.assertEqual((got["show"], got["pages"], got["said"]), ("pages", None, None))
            waits, answers = self.meanwhile(lambda: self.drawn(self.scan))
            waits.join(.2)
            self.assertTrue(waits.is_alive())
            go.set()
            waits.join(20)
            reading.join(20)
            self.assertEqual((answers[0].body, out), (png(), [None]))   # and the import lost nothing
            self.assertEqual(self.count(), {"pages": 3})   # that it was busy then isn't kept

    def test_while_another_page_is_drawn(self):
        with self.busy() as (began, go):
            page, answers = self.meanwhile(lambda: self.drawn(self.letter, 98))
            self.assertTrue(began.acquire(timeout=20))
            with mock.patch.object(pd, "WAIT", .05):   # weakened: only how long a page waits
                r = self.drawn(self.scan)
                self.assertEqual((r.status_code, r.json()), (409, {"detail": "Another page is being drawn. Try again.", "busy": True}))
            go.set()
            page.join(20)
            self.assertEqual(answers[0].status_code, 200)

    def test_a_stop_never_ends_a_page(self):
        with self.busy() as (began, go):
            page, answers = self.meanwhile(lambda: self.drawn(self.letter, 98))
            self.assertTrue(began.acquire(timeout=20))
            self.assertFalse(sandbox.stop())
            waits, out = self.meanwhile(self.an_import)
            self.until(lambda: len(sandbox._answers) == 2)
            self.assertFalse(sandbox.stop("another"))
            self.assertTrue(sandbox.stop("made up"))   # it waits its turn, behind the page
            waits.join(20)
            self.assertIsInstance(out[0], sandbox.Stopped)
            self.assertTrue(page.is_alive())
            go.set()
            page.join(20)
            self.assertEqual(answers[0].body, png())

    def test_an_import_goes_before_the_pages_that_wait(self):
        for threads in (2, 3):
            with self.subTest(threads=threads):
                drawn, over, first = [], threading.Event(), threading.Event()

                def draw(file, n, width):
                    drawn.append(n)
                    first.set()
                    time.sleep(.05)
                    return png()

                def turning(own):
                    n = own
                    while not over.is_set():
                        n += threads
                        self.drawn(self.letter, n)   # (never one that's kept)
                with drawing(draw):
                    pages = [threading.Thread(target=turning, args=(n,), daemon=True) for n in range(threads)]
                    for t in pages:
                        t.start()
                    try:
                        self.assertTrue(first.wait(20))
                        for _ in range(5):
                            self.until(lambda: len(sandbox._answers) == threads)   # one drawn, the others waiting
                            had = len(drawn)
                            self.assertIsNone(self.an_import())
                            self.assertLessEqual(drawn.index(98) - had, 1)   # (one more may have begun as this asked)
                            drawn[drawn.index(98)] = 0
                    finally:
                        over.set()
                        for t in pages:
                            t.join(20)

    def test_first_come_first_served(self):
        order, held = [], self.busy()
        with held as (began, go):
            _, _ = self.meanwhile(lambda: self.drawn(self.letter, 98))
            self.assertTrue(began.acquire(timeout=20))
            with mock.patch.object(ocr, "picture_of", lambda file, n, width: (order.append(n), png())[1]):   # weakened: only to note whose turn it is
                asked = []
                for n, ask_ in ((1, lambda: self.drawn(self.scan, 1)), (2, lambda: self.drawn(self.letter, 3)), (3, self.an_import), (4, lambda: self.drawn(self.letter, 5))):
                    asked.append(self.meanwhile(ask_)[0])
                    self.until(lambda n=n: len(sandbox._waiting) == n)
                go.set()
                for t in asked:
                    t.join(20)
        self.assertEqual(order, [98, 0, 2, 4])   # the import, then the pages as they were asked for

    def test_a_count_has_its_whole_time_once_its_turn_comes(self):
        with self.busy() as (began, go), mock.patch.object(pd, "COUNT_SECONDS", 1.5):   # weakened: only how long a count may take
            self.meanwhile(self.an_import)
            self.assertTrue(began.acquire(timeout=20))
            t, out = self.meanwhile(self.count)
            t.join(2)   # longer than it may count
            self.assertTrue(t.is_alive())
            go.set()
            t.join(20)
            self.assertEqual(out, [{"pages": 3}])

    def test_the_turn_is_given_back_whatever_ending_a_reader_does(self):
        def start(job_fd, files_fd):
            r, stop = reader.in_thread(job_fd, files_fd)

            def fails():
                stop()
                raise RuntimeError("made up")
            return r, fails
        with drawing(lambda *_: png(), start=start):
            self.assertRaises(RuntimeError, self.an_import)
            self.assertIsNone(sandbox._reading)
        with drawing(lambda *_: png()):
            self.assertEqual(self.drawn(self.scan).status_code, 200)

    def test_a_full_phone(self):
        with drawing(lambda *_: png()), mock.patch.object(sandbox, "nameless", side_effect=OSError(errno.ENOSPC, "x")):   # weakened: a phone with no room, which can't be made here
            self.refused(self.scan, phone_backup.FULL_SAID, 507)

    def test_kept_only_so_many_and_until_a_lock(self):
        with drawing(lambda file, n, width: png(width, more=b"\0" * 11 * 2**20)):
            for width in (200, 400, 600, 400, 800):
                self.assertEqual(self.drawn(self.scan, 1, width).status_code, 200)
            self.assertEqual([k[-1] for k in pd._pictures], [400, 800])   # the last two asked for, under 30 MB
            other = (0, "x", "x", 1, 200)
            pd._keep(other, png(), pd._asked)
            pd.forget(self.pid)
            self.assertEqual(list(pd._pictures), [other])
            pd.forget()
            self.assertFalse(pd._pictures or pd._counts)
        with drawing(lambda *_: (pd.forget(), png())[1]):   # locked as it was drawn
            self.assertEqual(self.drawn(self.scan).status_code, 200)
            self.assertFalse(pd._pictures)

    def test_gone_when_the_app_stops(self):
        tmp = pm.in_folder("sanguity-phone-pages-")
        self.addCleanup(shutil.rmtree, tmp, True)
        script = (f"import asyncio, sys; sys.path.insert(0, {ROOT!r})\nfrom server import crypto, main, phone_documents as pd\ncrypto.keyring.hand_over([{pm.KEY!r}])\n"
                  "async def go():\n    async with main.lifespan(main.app):\n        pd._keep((1, 'x', 'x', 1, 200), b'x', pd._asked)\n        print(len(pd._pictures))\n"
                  "    print(len(pd._pictures))\nasyncio.run(go())\n")
        r = subprocess.run([sys.executable, "-c", script], env={**os.environ, **pm.data_env(tmp), "TMPDIR": tmp}, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.stdout.split(), ["1", "0"], r.stderr)

    def test_nothing_is_logged(self):
        with self.assertLogs(level=logging.DEBUG) as said, drawing(lambda *_: 1 // 0):
            logging.getLogger("sanguity").error("one line")
            self.drawn(self.scan)
            inside("POST", at(self.pid, self.scan, "/copy"))
            inside("POST", at(self.pid, self.scan, "/copy/done"))
        for word in ("Consent", os.path.basename(path_of(self.scan)), PLAIN):
            self.assertNotIn(word, " ".join(said.output))


class Copies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pid = made_up()
        cls.letter, cls.scan = (id_of(cls.pid, t) for t in ("Letter from Dr. Ana Pérez", "Consent form"))

    def setUp(self):
        self.folder = os.path.join(PLAIN, pd.FOLDER)
        self.addCleanup(pd.clear)

    def test_made_and_done_with(self):
        r = inside("POST", at(self.pid, self.scan, "/copy"))
        self.assertEqual((r.status_code, r.json()), (200, {"name": "2026-04-01 Consent form.png"}))
        path = os.path.join(self.folder, r.json()["name"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), png())
        self.assertEqual([os.stat(p).st_mode & 0o777 for p in (self.folder, path)], [0o700, 0o600])
        self.assertEqual(inside("POST", at(self.pid, self.letter, "/copy/done")).status_code, 200)   # another's: it stays
        self.assertTrue(os.path.exists(path))
        inside("POST", at(self.pid, self.letter, "/copy"))
        self.assertEqual(os.listdir(self.folder), ["2026-03-02 Letter from Dr. Ana Pérez.pdf"])   # the one before went
        self.assertEqual(inside("POST", at(self.pid, self.letter, "/copy/done")).json(), {})
        self.assertEqual(os.listdir(PLAIN), [])

    def test_its_profile_removed(self):
        for pid in (tl.profile("Another"), self.pid):
            inside("POST", at(self.pid, self.scan, "/copy"))
            pd.forget(pid)
            self.assertEqual(os.path.exists(self.folder), pid != self.pid)
        pid = made_up("Removed")
        doc = id_of(pid, "Consent form")
        inside("POST", at(pid, doc, "/copy"))
        with mock.patch.dict(rp.PHONE, {("DELETE", "/api/profiles/{pid}"): rp.ALLOW}), mock.patch.object(pm.main, "fresh"):   # weakened: its route isn't open yet, and a phone has no sign-in to ask for again
            self.assertEqual(inside("DELETE", f"/api/profiles/{pid}", {"confirm_name": "Removed"}).status_code, 200)
        self.assertEqual(os.listdir(PLAIN), [])

    def test_one_at_a_time(self):
        with pd._copying:
            r = inside("POST", at(self.pid, self.scan, "/copy"))
        self.assertEqual((r.status_code, r.json()), (409, {"detail": pd.COPYING_SAID}))

    def test_a_full_phone_or_a_failure(self):
        with mock.patch.object(phone_backup, "_free", return_value=3):   # weakened: a phone with 3 bytes left
            r = inside("POST", at(self.pid, self.scan, "/copy"))
        self.assertEqual(r.status_code, 507)
        self.assertIn("there's 3 bytes", r.json()["detail"])
        for e, want in ((OSError(errno.ENOSPC, "x"), (507, phone_backup.FULL_SAID)), (OSError(errno.EIO, "x"), (500, pd.NOT_COPIED_SAID)), (MemoryError(), (500, pd.NOT_COPIED_SAID)),
                        (sqlite3.OperationalError("x"), (500, pd.NOT_COPIED_SAID))):
            with mock.patch.object(crypto, "replace_synced", side_effect=e), self.assertLogs("sanguity", logging.ERROR) if want[0] == 500 else contextlib.nullcontext():
                r = inside("POST", at(self.pid, self.scan, "/copy"))
            self.assertEqual((r.status_code, r.json()["detail"]), want)
            self.assertEqual(os.listdir(PLAIN), [])
        self.assertEqual(inside("POST", at(self.pid, self.scan, "/copy")).status_code, 200)   # and the next is made

    def test_no_temporary_folder(self):   # as on a full phone: a folder of that name where the app runs isn't its own
        here = tempfile.mkdtemp(dir=TMP)
        os.makedirs(os.path.join(here, pd.FOLDER, "mine"))
        was = os.getcwd()
        self.addCleanup(os.chdir, was)
        os.chdir(here)
        with mock.patch.object(phone_add, "_temporary", return_value=None), self.assertLogs("sanguity", logging.ERROR):   # weakened: a phone with none, which can't be made here
            pd.clear()
            self.assertEqual(inside("POST", at(self.pid, self.scan, "/copy")).json(), {"detail": pd.NOT_COPIED_SAID})
            self.assertEqual(inside("POST", at(self.pid, self.scan, "/copy/done")).status_code, 200)
        self.assertEqual(os.listdir(os.path.join(here, pd.FOLDER)), ["mine"])

    def test_left_by_a_stop(self):
        tmp, temporary = pm.in_folder("sanguity-phone-copy-"), tempfile.mkdtemp(dir=TMP)
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(temporary, pd.FOLDER))
        for name in (pd.PART, "2026-04-01 Consent form.png"):
            with open(os.path.join(temporary, pd.FOLDER, name), "wb") as f:
                f.write(png())
        r = pm.start_app(tmp, {"TMPDIR": temporary})
        self.assertIn("STARTED", r.stdout, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(temporary, pd.FOLDER)))


if __name__ == "__main__":
    unittest.main()
