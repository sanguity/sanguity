#!/usr/bin/env python3
"""The Documents page (documents 1, #1399; server/documents.py, server/routes_documents.py): every document the
records link to, listed once however many records link to it, with its Kind as the records alone say it, its text's
state and its size (no file read to say so); hidden and renamed records followed at once; the list for viewers and up
(another profile's is a 404), not logged; a download named by the record's day and title, made on the server and safe
in a header whatever the title says; and the text search's snippets, only when asked and never logged.
Fictional data only.

  python3 tests/test_documents.py
"""
import contextlib, io, json, os, re, shutil, sys, tempfile, unicodedata, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="sanguity-documents-test-")
os.environ.pop("SANGUITY_SAVED_SETTINGS", None)
os.environ.update(SANGUITY_DATA=TMP, SANGUITY_RECORDS=os.path.join(TMP, "records"), SANGUITY_BUILD=os.path.join(TMP, "no-build"),
                  SANGUITY_WATCH_FILE=os.path.join(TMP, "watch", "daily.json"), SANGUITY_LEGACY_WWW=os.path.join(TMP, "www"),
                  SANGUITY_BACKUPS=os.path.join(TMP, "backups"), PASSWORD_MIN_LENGTH="12",
                  SANGUITY_KEY_FILE=os.path.join(TMP, "keys", "data_key"),
                  SANGUITY_TESSERACT=os.path.join(TMP, "bin", "no-tesseract"), SANGUITY_TESSDATA=os.path.join(TMP, "tessdata"))
for d in ("records", "keys", "bin", "tessdata", "backups"):
    os.makedirs(os.path.join(TMP, d))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient   # noqa: E402

from server import accounts, config, crypto, db as dbm, documents, main, ocr, pdfdoc, profiles as prof, records  # noqa: E402
import logging   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
H = {"X-Sanguity": "1"}
PW = {"robin": "harbour lantern pebble crow", "kim": "seventeen quiet orange kites", "lee": "maple tunnel brisk saddle"}
WORD = "zinnwaldite"


def letter_pdf():
    doc = pdfdoc.Document(title="A typed letter")
    page = doc.page()
    page.text(50, 740, "A typed letter about a crown, with text of its own", size=12)
    return doc.output()


LETTER_BYTES = letter_pdf()
with open(os.path.join(ROOT, "tests", "fixtures", "ocr", "scan.png"), "rb") as f:
    SCAN_BYTES = f.read()


def dataset(folder, files, events):
    """A records folder: files {name: bytes}; events [(id, t, k, title, the file it links to)]."""
    os.makedirs(folder)
    for name, data in files.items():
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    with open(os.path.join(folder, "data.json"), "w", encoding="utf-8") as f:
        json.dump({"events": [{"id": i, "t": t, "k": k, "title": title} for i, t, k, title, _ in events],
                   "details": {str(i): {"type": "file", "url": name} for i, _, _, _, name in events},
                   "labs": [], "costs": []}, f)


class Pure(unittest.TestCase):
    def test_default_kind(self):
        e = lambda **x: {"id": 1, "k": "document", "title": "T", **x}   # noqa: E731
        self.assertEqual(documents.default_kind(e(keyDoc={"kind": "poa", "kept": ""}), {1}), "key")
        self.assertEqual(documents.default_kind(e(), {1}), "bill")
        self.assertEqual(documents.default_kind(e(key="pdf-labs:file:0123456789abcdef"), set()), "lab")
        for k, want in (("letter", "letter"), ("message", "letter"), ("visit", "report"), ("procedure", "report"),
                        ("contact", "report"), ("imaging", "imaging"), ("study", "imaging"), ("document", "other")):
            self.assertEqual(documents.default_kind(e(k=k), set()), want, k)

    def test_listed(self):
        data = {"events": [{"id": 1, "t": "2026-10-26T09:00:00", "k": "letter", "title": "Letter from Dr. Lin"},
                           {"id": 2, "t": "2026-10-27T09:00:00", "k": "visit", "title": "Office visit"},
                           {"id": 3, "t": "2026-03-03T09:00:00", "k": "document", "title": "Receipt: Maple Grove"}],
                "details": {"1": {"type": "file", "url": "api/profiles/1/documents/AAA"},
                            "2": {"type": "file", "url": "api/profiles/1/documents/AAA#page=2"},
                            "3": {"type": "file", "url": "api/profiles/1/documents/BBB"},
                            "9": {"type": "file", "url": "api/profiles/1/documents/CCC"}},   # no such event: not listed
                "oop": {"bills": [], "payments": [{"receipt": 3}]}}
        self.assertEqual(documents.listed(data), {
            "AAA": {"events": [1, 2], "title": "Letter from Dr. Lin", "t": "2026-10-26", "kind": "letter"},
            "BBB": {"events": [3], "title": "Receipt: Maple Grove", "t": "2026-03-03", "kind": "bill"}})

    def test_listed_takes_the_first_titled_record(self):
        data = {"events": [{"id": 1, "t": "2026-01-02T09:00:00", "k": "visit", "title": "  "},
                           {"id": 2, "t": "2026-01-03T09:00:00", "k": "letter", "title": "Letter"}],
                "details": {"1": {"type": "file", "url": "api/profiles/1/documents/AAA"},
                            "2": {"type": "file", "url": "api/profiles/1/documents/AAA"}}}
        self.assertEqual(documents.listed(data)["AAA"], {"events": [1, 2], "title": "Letter", "t": "2026-01-03", "kind": "letter"})

    def test_file_name(self):
        D = "2026-10-26"
        for title, day, ext, want in (
                ("Letter from Dr. Lin", D, "pdf", "2026-10-26 Letter from Dr. Lin.pdf"),
                ('Say "hi"/bye\\now', D, "pdf", "2026-10-26 Say hi bye now.pdf"),
                ("Line\r\nbreak", D, "pdf", "2026-10-26 Line break.pdf"),
                ("\U0001F4C4 Scan", D, "png", "2026-10-26 Scan.png"),
                ("‮abc‏", D, "pdf", "2026-10-26 abc.pdf"),
                ("Café visit", D, "pdf", "2026-10-26 Café visit.pdf"),
                (".htaccess", None, "pdf", "htaccess.pdf"),
                ("", D, "pdf", "2026-10-26 Document.pdf"),
                (None, None, "jpg", "Document.jpg"),
                ("A" * 300, D, "pdf", "2026-10-26 " + "A" * 109 + ".pdf"),
                ("Ends with dots...", D, "pdf", "2026-10-26 Ends with dots.pdf"),
                ("Report", D, "p/df", "2026-10-26 Report"),
                ("Report", "2026", "pdf", "Report.pdf")):
            self.assertEqual(documents.file_name(title, day, ext), want, title)

    def test_file_name_keeps_vowel_signs(self):
        for title in ("हिन्दी रिपोर्ट", "รายงานผู้ป่วยที่นี่", "மருத்துவ அறிக்கை", "تَقْرِير طِبِّي"):
            title = unicodedata.normalize("NFC", title)
            self.assertEqual(documents.file_name(title, None, "pdf"), title + ".pdf")
        self.assertEqual(documents.file_name("\u2764\ufe0f Heart \u0301 1\ufe0f\u20e3", None, "pdf"), "Heart 1.pdf", "a mark on nothing kept goes with it")
        long = documents.file_name("हि" * 100, None, None)
        self.assertEqual(long, "हि" * (len(long) // 2), "cut between letters, never between a letter and its sign")
        self.assertLessEqual(len(long.encode("utf-8")), 240)

    def test_file_name_fits_every_file_system(self):   # (#1401) Export everything and the zips write these names
        D = "2026-10-26"
        long = documents.file_name("検査結果" * 40, D, "pdf")
        self.assertLessEqual(len(long.encode("utf-8")), 250, "within the 255 bytes Linux and an upload allow a name")
        self.assertEqual(long, D + " " + "検査結果" * 19 + ".pdf")
        for title, want in (("CON", "Document CON.pdf"), ("nul.txt", "Document nul.txt.pdf"), ("Com1 ", "Document Com1.pdf"),
                            ("lpt9.notes", "Document lpt9.notes.pdf"), ("Console", "Console.pdf"), ("AUX.", "Document AUX.pdf")):
            self.assertEqual(documents.file_name(title, None, "pdf"), want, title)
        self.assertEqual(documents.file_name("CON", D, "pdf"), "2026-10-26 CON.pdf", "a dated name is never a device's")

    def test_disposition(self):
        h = documents.disposition("2026-10-26 Café visit.pdf")
        self.assertEqual(h, "attachment; filename=\"2026-10-26 Caf_ visit.pdf\"; filename*=UTF-8''2026-10-26%20Caf%C3%A9%20visit.pdf")
        self.assertNotRegex(h, r"[\r\n]")
        self.assertNotRegex(documents.disposition('a"b\r\nc\\d'), r'[\r\n\\]|filename="a"')


# the page's globals docLoad and a drawer's document sections reach, stubbed: el() gives a node that keeps what's put in its
# place (now), api counts the list's requests (ASKED) and refuses them while DOWN
AGAIN_PAGE = """
  var el = (tag, attrs, ...kids) => { const x = {tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k != null), isConnected: true,
      append(...a) { x.kids.push(...a.flat(Infinity).filter(k => k != null)); }, replaceWith(n) { x.now = n; }, remove() { x.now = null; }}; return x; },
    docOf = url => url.split("/").pop(), icon = () => null, canEdit = () => true, keepFocus = f => f(), byId = new Map(), state = {tab: "documents"}, PROFILE = {id: 1},
    drawer = {classList: {contains: () => false}}, ASKED = 0, DRAWN = 0, DOWN = true,
    api = async () => { ASKED++; if (ASKED > 20) throw new Error("asked in a loop"); return {ok: !DOWN, json: async () => ({docs: [], rev: 1})}; };"""
AGAIN = """
  DATA = {events: [{id: 1}], details: {}}; docUI = {wrap: {isConnected: true}}; docDraw = () => { DRAWN++; };
  const settle = async () => { for (let i = 0; i < 200; i++) await null; };
  const text = x => x == null ? "" : typeof x !== "object" ? String(x) : [x.attrs.text, ...x.kids].map(k => typeof k === "object" ? text(k) : k || "").join(" ");
  const shown = x => { while (x.now) x = x.now; return text(x); };
"""



def js_function(file, name):
    """The one function name of www/js/file, as written: for a file too much of whose page is needed to load it whole"""
    with open(os.path.join(ROOT, "www", "js", file), encoding="utf-8") as f:
        return re.search(rf"^(?:async )?function {name}\(.*?^}}$", f.read(), re.M | re.S).group(0)


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class RenameOne(unittest.TestCase):
    """www/js/drawer.js similarChoice: renaming a document offers the others of its title (every scan starts as "Scanned
    pages") with none chosen; other records, a visit with its papers too, start chosen as before"""

    def test_the_others_of_a_documents_title_start_unchosen(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        pre = AGAIN_PAGE + """ api = async () => ({ok: true, json: async () => ({label: "", items: [{id: 2, t: "a", title: "Scanned pages"}, {id: 3, t: "b", title: "Scanned pages"}]})});
          var fmtDT = t => t, quoted = t => t; el = (f => (...a) => { const x = f(...a); x.replaceChildren = () => {}; x.value = x.attrs.value; return x; })(el);""" + js_function("drawer.js", "similarChoice")
        chosen = lambda e, rule: page_js(f"(async () => {{ const [, got] = similarChoice({json.dumps(e)}, {rule}); for (let i = 0; i < 50; i++) await null;"   # noqa: E731
                                         " return got.ids(); })()", [], pre)
        self.assertEqual(chosen({"id": 1, "k": "document", "title": "Scanned pages", "doc": {"kind": "other"}}, "false"), [])
        self.assertEqual(chosen({"id": 1, "k": "visit", "title": "Physical therapy", "doc": {"kind": "report"}}, "false"), [2, 3])
        self.assertEqual(chosen({"id": 1, "k": "visit", "title": "Physical therapy"}, "false"), [2, 3])


# a document's drawer, its Details' form open: ANSWERS, one a request in turn ([status, body]); SENT, what was sent; SAID, its line
DETAILS_PAGE = """
  var PROFILE = {id: 1}, ANSWERS = [], SENT = [], SAID = null, FMT = {}, DATA = {events: [], docTags: [{id: 1, name: "Clinic", colour: 0}]}, DOC_KINDS = {letter: "Letter", other: "Other"},
    KEYDOC = {poa: "Power of attorney"}, docList = null, docTagChip = t => t.name, docOf = u => u.split("/").pop(), canEdit = () => true, fmtD = t => "day " + t, dayTs = d => d,
    drawerBusy = () => () => {}, drawerNow = () => 0, afterEdit = () => { AFTER++; }, AFTER = 0, signedOutSaid = () => "signed out", sayIn = (m, t) => { SAID = t; },
    api = async (p, o) => { SENT.push([p.split("/").pop(), JSON.parse(o.body)]); const [status, body] = ANSWERS.shift() || [200, {records: {}}]; return {ok: status < 400, status, json: async () => body}; };"""
DETAILS = """
  const settle = async () => { for (let i = 0; i < 100; i++) await null; };
  const e = {id: 3, k: "document", title: "Letter", t: "2026-05-02T09:00", doc: {kind: "letter", note: "Old", tags: []}}, part = docDetailsPart(e, {type: "file", url: "documents/AAA"}).part[0];
  for (const x of [part, ...part.all(() => true)]) x.isConnected = true;
  const f = q => part.querySelector(q), press = async t => { part.all(c => c.tag === "button" && c.textContent === t).at(-1).fire("click"); await settle(); };
  await press("Edit");
"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class SearchWords(unittest.TestCase):
    """www/js/documents.js docMatch: every word searched for is in the document's title, tags, From or note, or in its
    text, in any order, some here and some there"""

    def rows(self, q, text):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        return page_js(f"""docMatch([{{doc: "A", words: "insurance letter bill", e: {{title: "Insurance letter", ts: 1}}, tags: [], ids: [1]}}],
          {{...docState, q: {json.dumps(q)}}}, docTextHits({json.dumps({"snippets": {"A": "…we deny your claim…"}, "words": {"A": text}})})).map(r => r.snip)""", ["dates.js", "documents.js"], AGAIN_PAGE)

    def test_words_apart(self):
        self.assertEqual(self.rows("claim deny", ["claim", "deny"]), ["…we deny your claim…"])
        self.assertEqual(self.rows("insurance denial", ["denial"]), ["…we deny your claim…"], "one in its title, one in its text")
        self.assertEqual(self.rows("letter insurance", []), [None])
        self.assertEqual(self.rows("insurance refund", []), [])
        self.assertEqual(self.rows("claim refund", ["claim"]), [])
        self.assertEqual(self.rows("L\u00e9tter insura\u0301nce", []), [None], "accents, however they're typed, or none")
        self.assertEqual(self.rows("d\u00e9nial", ["denial"]), ["…we deny your claim…"], "as the server answers its words")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class FacetCounts(unittest.TestCase):
    """www/js/documents.js docCounted and docFew: a value is counted under the view, the search and the other facets; a long facet draws the
    values most documents have, and every one ticked"""

    def js(self, expr):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        return page_js(expr, ["dates.js", "documents.js"], AGAIN_PAGE + """
          var row = (kind, year, more) => ({kind, year, tags: [], from: "", source: "", linked: 1, key: false, inbox: false, ...more}),
            R = [row("letter", "2025"), row("letter", "2024"), row("lab", "2025", {key: true}), row("bill", "2024", {inbox: true, linked: 0})];""")

    def test_a_count_leaves_out_its_own_facet_only(self):
        self.assertEqual(self.js("""(() => { docState.facets.kind.add("letter"); docState.facets.year.add("2025");
            return ["kind", "year", "from"].map(n => docCounted(R, n).map(r => r.kind + r.year)); })()"""),
                         [["letter2025", "lab2025"], ["letter2025", "letter2024"], ["letter2025"]])
        self.assertEqual(self.js("""(() => { docState.key = true; docState.facets.year.add("2025");
            return ["key", "kind"].map(n => docCounted(R, n).length); })()"""), [2, 1])
        self.assertEqual(self.js("""(() => { docState.view = "inbox"; return docCounted(R, "linked").length; })()"""), 1)

    def test_a_long_facet_draws_the_most_used_and_the_ticked(self):
        few = """(() => { const v = [..."abcdefghijkl"].map(x => [x, x]); docState.facets.from.add("b");
            const some = docFew("from", v, x => x.charCodeAt(0)).map(([x]) => x).join(""); docWide.add("from");
            return [some, docFew("from", v, () => 1).length, docFew("year", v, x => x.charCodeAt(0)).map(([x]) => x).join(""), docFew("tag", v.slice(0, 8), () => 1).length]; })()"""
        self.assertEqual(self.js(few), ["bghijkl", 12, "abcdef", 8])
        self.assertEqual(self.js("""docFew("year", [..."abcdefghijkl"].map(x => [x, x]), x => +"dijk".includes(x)).map(([x]) => x).join("")"""), "abdijk",
                         "the years the search leaves first")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class FoundAgain(unittest.TestCase):
    """www/js/util-app.js docsFound, with core.js's and palette.js's copies: a search of the documents' text is asked again
    once the records changed, a text was read, or, while one is still being read, a few seconds later"""

    def test_asked_again(self):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        src = lambda f: open(os.path.join(ROOT, "www", "js", f), encoding="utf-8").read()   # noqa: E731, SIM115
        util = re.search(r"^const DOCS_FOUND = .*?^}$(?:\n^function docsFoundAgain.*?$)?", src("util-app.js"), re.M | re.S).group(0)
        core = re.search(r"^const DOC_HITS = .*?^}$", src("core.js"), re.M | re.S).group(0)
        pal = re.search(r"^  const TEXT = .*?^  }$", src("palette.js"), re.M | re.S).group(0)
        docs = re.search(r"^storeOn\(\[\"events\"\].*?$", src("documents.js"), re.M).group(0)
        got = page_js("""(async () => {
          const settle = async () => { for (let i = 0; i < 50; i++) await null; }, look = async () => { docHits("denial"); textHits("denial"); await settle(); return [ASKED, [...docHits("denial")], [...textHits("denial")]]; };
          const out = [await look(), await look()];
          ANSWER = {events: [4], reading: true}; CHANGED(); out.push(await look(), await look()); TIMERS.splice(0).forEach(f => f()); ANSWER = {events: [4, 5]}; out.push(await look()); return [out, TIMERS.length]; })()""", [],
                      """var PROFILE = {id: 1}, ASKED = 0, ANSWER = {events: []}, TIMERS = [], state = {q: ""}, renderAll = () => {}, docList = null, docNext = null, CHANGED = null, storeOn = (p, f) => { CHANGED = f; },
                      setTimeout = f => TIMERS.push(f), pid = () => 1, dlg = {}, input = {value: ""}, api = async () => { ASKED++; const j = ANSWER; return {ok: true, json: async () => j}; };\n""" + "\n".join((util, core, pal, docs)))
        self.assertEqual(got, [[[1, [], []], [1, [], []], [2, [4], [4]], [2, [4], [4]], [3, [4, 5], [4, 5]]], 0])


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class DetailsForm(unittest.TestCase):
    """www/js/doc-details.js: what a document's Details form sends, and what it says when it's refused"""

    def page(self, body):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import NODES, page_js
        return page_js("(async () => {" + DETAILS + body + "})()", ["doc-details.js"], NODES + DETAILS_PAGE)

    def test_mark_filed_offers_its_undo(self):
        got = self.page("""const waits = docDetailsPart({...e, doc: {kind: "letter", tags: [], filed: false}}, {type: "file", url: "documents/AAA"}).part[0], out = [];
          docUndoToast = (...a) => out.push(a); ANSWERS = [[200, {records: {}, undo: "u.1"}]]; waits.querySelector("#docFile").fire("click"); await settle(); return [out, SENT];""")
        self.assertEqual(got, [[["Filed.", "u.1", 1]], [["details", {"filed": True}]]])

    def test_a_note_changed_since_is_shown_and_saved_over_only_when_asked_again(self):
        got = self.page("""ANSWERS = [[409, {detail: "Changed.", now: {note: "Ask Dr Lee"}}]]; f("#docNote").value = "Copy sent";
          await press("Save"); const said = SAID, there = f("#docNote").value; await press("Save"); return [said, there, SENT, AFTER];""")
        self.assertEqual(got, ["Someone else changed this since you opened it. Note now says “Ask Dr Lee”. What you typed is still here: press Save again to save yours instead.",
                               "Copy sent", [["details", {"note": "Copy sent", "was": {"note": "Old"}}], ["details", {"note": "Copy sent", "was": {"note": "Ask Dr Lee"}}]], 1])

    def test_a_legal_kind_that_goes_with_its_kind_is_asked_about_when_changed_since(self):
        got = self.page("""DOC_KINDS.key = "Key document"; KEYDOC.polst = "POLST";
          const key = docDetailsPart({...e, doc: {kind: "key", keyKind: "polst", tags: []}}, {type: "file", url: "documents/AAA"}).part[0];
          for (const x of [key, ...key.all(() => true)]) x.isConnected = true;
          const go = async t => { key.all(c => c.tag === "button" && c.textContent === t).at(-1).fire("click"); await settle(); };
          await go("Edit"); key.querySelector("#docKind").value = "letter"; ANSWERS = [[409, {detail: "Changed.", now: {keyKind: "poa"}}]];
          await go("Save"); const said = SAID; await go("Save"); return [said.split(". What")[0], SENT];""")
        self.assertEqual(got, ["Someone else changed this since you opened it. Legal kind now says “Power of attorney”",
                               [["details", {"kind": "letter", "keyKind": "", "was": {"kind": "key", "keyKind": k}}] for k in ("polst", "poa")]])

    def test_a_tag_typed_but_not_added_is_added_by_save(self):
        got = self.page("""ANSWERS = [[201, {tag: {id: 7, name: "School", colour: 1}}]]; await press("+ Tag"); f("#docNewTag").value = "School"; await press("Save"); return SENT;""")
        self.assertEqual(got, [["doc-tags", {"name": "School", "colour": 1}], ["details", {"add_tags": [7]}]])
        got = self.page("""ANSWERS = [[409, {detail: "There's a tag of that name already."}]]; await press("+ Tag"); f("#docNewTag").value = "Clinic"; f("#docNote").value = "New";
          await press("Save"); return [SENT.length, SAID, f("#docNewTag").value, AFTER];""")
        self.assertEqual(got, [1, "There's a tag of that name already.", "Clinic", 0], "refused: nothing saved, said, the words still there")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class SeveralAtOnce(unittest.TestCase):
    """www/js/doc-bulk.js and documents.js: a change's Undo in its toast (docUndoToast)"""

    PRE = AGAIN_PAGE + """ var TOASTS = [], SENT = [], ANSWERS = [], STORED = 0, announce = t => { TOASTS.push(["said", t]); }, noServer = () => "no server", signedOutToast = () => TOASTS.push(["signed out"]),
      toast = (t, o = {}) => { TOASTS.push([t, o.action || null]); LAST = o.onAction; return {close: () => { CLOSED.push(t); }}; }, CLOSED = [], LAST = null, storeRecords = () => { STORED++; }, sayIn = () => {};
      api = async (p, o) => { if (o?.method) SENT.push([p, JSON.parse(o.body)]); const [status, body] = o?.method ? ANSWERS.shift() : [200, {docs: []}]; if (!status) throw new Error("down");
        return {ok: status < 400, status, json: async () => body}; };"""

    def page(self, body):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        return page_js("(async () => { DATA = {events: [{id: 1}], details: {}}; const settle = async () => { for (let i = 0; i < 100; i++) await null; }; " + body + "})()",
                       ["dates.js", "documents.js", "doc-bulk.js"], self.PRE)

    def test_a_bulk_change_offers_its_undo(self):
        got = self.page("""docUI = {wrap: {isConnected: false}}; docBulkUI = {bar: {setAttribute() {}, removeAttribute() {}}}; docSel.add("A"); docSel.add("B");
          ANSWERS = [[200, {changed: 2, missing: [], undo: "u.1", records: {}}], [0], [400, {detail: "Not this one."}], [401, {}], [200, {restored: 1, kept: 1, records: {}}]];
          await docBulkSend({kind: "letter"}); const undo = LAST, out = []; for (let i = 0; i < 4; i++) { PROFILE = {id: i < 3 ? 1 : 2}; out.push(await undo() === false); }
          return [SENT, TOASTS, out, STORED];""")
        self.assertEqual(got[0], [["profiles/1/documents/bulk", {"docs": ["A", "B"], "kind": "letter"}]] + [["profiles/1/documents/bulk", {"undo": "u.1"}]] * 4)
        self.assertEqual(got[1], [["Changed 2 documents.", "Undo"], ["no server", None], ["Not this one.", None], ["signed out"],
                                  ["Undone: 1 document back as it was. 1 document changed since was left as it is.", None]])
        self.assertEqual(got[2:], [[True, True, True, False], 1], "it stays to press again until done; another profile shown by then isn't given these records")

    def test_a_new_undo_takes_the_place_of_the_one_before(self):
        self.assertEqual(self.page("""docUndoToast("One.", "u.1", 1); docUndoToast("Two.", "u.2", 1); return [TOASTS, CLOSED];"""),
                         [[["One.", "Undo"], ["Two.", "Undo"]], ["One."]])

    def test_the_tab_says_its_name_once(self):
        got = self.page("""let head; tabHead = (...a) => { head = a; }; OFFLINE = {on: true}; $ = () => ({replaceChildren() {}}); renderDocuments(); return head;""")
        self.assertEqual(got, [], "the bar over it has the name already")

    def test_select_all_shown(self):
        got = self.page("""const box = d => ({checked: false, dataset: {doc: d}}), boxes = [box("A"), box("B")]; docUI = {list: {querySelectorAll: () => boxes}};
          docBulkDraw = () => {}; docSel.add("Z"); docPickShown(); const with_ = [[...docSel], boxes.map(b => b.checked), TOASTS.length];
          docSel.clear(); docPickShown(); return [with_, [...docSel], TOASTS];""")
        self.assertEqual(got, [[["Z", "A", "B"], [True, True], 0], ["A", "B"], [["said", "2 selected"]]], "those in the list, with one chosen before")


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails   # weakened: skips only outside CI where node is absent; CI fails without it
class AskedAgain(unittest.TestCase):
    """www/js/documents.js docLoad: a list that couldn't be read is asked for again the next time the tab is drawn or a
    drawer needs it, once each time, never by itself while the server stays down"""

    def page(self, body):
        sys.path.insert(0, os.path.join(ROOT, "tests"))
        from pagejs import page_js
        return page_js("(async () => {" + AGAIN + body + "})()", ["dates.js", "documents.js", "doc-links.js"], AGAIN_PAGE)

    def test_a_failed_list_is_asked_again_by_the_next_draw(self):
        got = self.page("""
          docLoad(); await settle(); const first = [ASKED, DRAWN, !!docList.failed];
          docLoad(); docLoad(); await settle(); const second = [ASKED, DRAWN, !!docList.failed];
          DOWN = false; docLoad(); await settle(); const back = [ASKED, DRAWN, Array.isArray(docList.docs)];
          docLoad(); await settle();
          return {first, second, back, kept: ASKED};""")
        self.assertEqual(got, {"first": [1, 1, True], "second": [2, 2, True], "back": [3, 3, True], "kept": 3})

    def test_from_the_import_is_said_of_an_imports_records_alone(self):
        from pagejs import page_js
        got = page_js("""(async () => {""" + AGAIN + """
          DATA.imports = {1: {origin: "upload", format: "fhir"}, 2: {origin: "manual", format: "documents"}, 3: {origin: "manual", format: "manual"}};
          [1, 2, 3].forEach(n => byId.set(n, {id: n, imp: n, title: "R" + n, ts: 0, k: "document"}));
          DATA.oop = {bills: [{id: 4, provider: "Clinic", service: "2026-05-01"}]};
          const marked = links => { docList = {pid: 1, docs: [{doc: "AAA", events: [1], links}]};
            return [docLinksPart({id: 9}, {type: "file", url: "documents/AAA"}), recDocsPart(links[0])].map(p => shown(p.part[0]).includes("From the import")); };
          return [[{type: "event", id: 1, from: "import"}], [{type: "event", id: 2, from: "import"}], [{type: "event", id: 3, from: "import"}], [{type: "event", id: 1}],
            [{type: "bill", id: 4, from: "import"}]].map((ls, i) => marked(ls.map(x => ({h: "h" + i, ...x}))));
        })()""", ["dates.js", "sources.js", "documents.js", "doc-links.js"], AGAIN_PAGE + " var kindIcon = () => null, KIND_LABEL = {};")
        self.assertEqual(got, [[True, True], [False, False], [False, False], [False, False], [False, False]],
                         "an import's record; one added on Documents; results typed in from it; a person's own link; a typed bill")

    def test_a_drawer_asks_again_once_and_says_what_came(self):
        for part, failed, there in (
                ("docLinksPart({id: 1}, {type: 'file', url: 'api/profiles/1/documents/AAA'})", "The linked records couldn't be read just now.", "Not linked to any record"),
                ("recDocsPart({type: 'journal', id: 5})", "The documents couldn't be read just now.", "Attach a document")):
            with self.subTest(part=part):
                got = self.page(f"""
                  docLoad(); await settle();
                  const a = {part}.part[0]; await settle(); const down = [ASKED, shown(a)];
                  DOWN = false; const b = {part}.part[0]; await settle();
                  return {{down, back: [ASKED, shown(b)]}};""")
                self.assertEqual((got["down"][0], got["back"][0]), (2, 3))
                self.assertIn(failed, got["down"][1])
                self.assertIn(there, got["back"][1])
                self.assertNotIn(failed, got["back"][1])


class Listing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # weakened: the text-recognition worker isn't started; these tests read stored text, never the worker
        with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(ocr, "start"):   # the tests read, not the thread
            cls.ctx = TestClient(main.app).__enter__()
        db = dbm.connect()
        uid = {n: accounts.create(db, n, password=PW[n])[0] for n in PW}
        cls.pid = prof.create_profile(db, "Robin (fictional)", owner_id=uid["robin"])
        cls.other = prof.create_profile(db, "Sam (fictional)", owner_id=uid["lee"])
        db.execute("INSERT INTO memberships(user_id, profile_id, role) VALUES(?, ?, 'viewer')", (uid["kim"], cls.pid))
        dataset(os.path.join(TMP, "set"),
                {"letter.pdf": LETTER_BYTES, "scan.png": SCAN_BYTES, "notes.txt": b"plain text, never read",
                 "gone.pdf": LETTER_BYTES},
                [(1, "2026-10-26T09:00:00", "letter", "Letter from Dr. Lin", "letter.pdf"),
                 (2, "2026-10-26T10:00:00", "visit", "Office visit", "letter.pdf"),
                 (3, "2026-03-03T09:00:00", "document", "Discharge instructions", "scan.png"),
                 (4, "2026-02-01T09:00:00", "document", "A text file", "notes.txt"),
                 (5, "2025-05-05T09:00:00", "document", "Old report", "gone.pdf")])
        prof.import_dataset(db, cls.pid, os.path.join(TMP, "set"))
        cls.docs, cls.paths = {}, {}
        for r in db.execute("SELECT id, path FROM documents WHERE profile_id=?", (cls.pid,)):
            name = os.path.basename(crypto.dec(r["path"]))
            cls.docs[name], cls.paths[name] = r["id"], crypto.dec(r["path"])
        db.execute("""INSERT INTO document_text(doc_id, state, source, pages, read, tries, at, body)
                      VALUES(?, 'found', 'ocr', 1, 1, 1, 0, ?)""",
                   (cls.docs["scan.png"], crypto.enc("FICTIONAL CLINIC crown appointment " + WORD)))
        cls.ids = {e["title"]: e["id"] for e in json.loads(records.page(db, cls.pid)[0])["events"]}
        db.close()
        cls.c = {}
        for n in PW:
            cls.c[n] = TestClient(main.app)
            assert cls.c[n].post("/api/login", json={"username": n, "password": PW[n]}, headers=H).status_code == 200

    @classmethod
    def tearDownClass(cls):
        cls.ctx.__exit__(None, None, None)

    def setUp(self):
        self.db = dbm.connect()

    def tearDown(self):
        self.db.close()

    def edit(self, **body):
        r = self.c["robin"].post(f"/api/profiles/{self.pid}/edits", json=body, headers=H)
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()["id"]

    def unedit(self, edit_id):
        self.assertEqual(self.c["robin"].delete(f"/api/profiles/{self.pid}/edits/{edit_id}", headers=H).status_code, 200)

    def test_one_file_two_records_is_one_row(self):
        got = {d["doc"]: d for d in documents.listing(self.db, self.pid)["docs"]}
        letter = got[self.docs["letter.pdf"]]
        self.assertEqual((len(letter["events"]), letter["kind"], letter["ext"]), (2, "letter", "pdf"))
        self.assertEqual(letter["size"], len(LETTER_BYTES))
        self.assertEqual((got[self.docs["scan.png"]]["text"], got[self.docs["scan.png"]]["pages"]), ("found", 1))
        self.assertEqual(got[self.docs["notes.txt"]]["text"], "not_read")
        self.assertEqual(records.document_title(self.db, self.pid, self.docs["letter.pdf"]), "Letter from Dr. Lin")   # as before
        self.assertEqual([d["doc"] for d in documents.listing(self.db, self.pid)["docs"]][:2],
                         [self.docs["letter.pdf"], self.docs["scan.png"]], "newest first")

    def test_hidden_and_renamed_follow_the_edits(self):
        scan = self.docs["scan.png"]
        hid = self.edit(event=self.ids["Discharge instructions"], action="hide")
        try:
            self.assertNotIn(scan, [d["doc"] for d in documents.listing(self.db, self.pid)["docs"]])
        finally:
            self.unedit(hid)
        self.assertIn(scan, [d["doc"] for d in documents.listing(self.db, self.pid)["docs"]])
        rev = documents.listing(self.db, self.pid)["rev"]
        ren = self.edit(event=self.ids["Letter from Dr. Lin"], action="rename", title="Crown letter")
        try:
            self.assertNotEqual(documents.listing(self.db, self.pid)["rev"], rev)
            self.assertEqual(records.document_title(self.db, self.pid, self.docs["letter.pdf"]), "Crown letter")
        finally:
            self.unedit(ren)

    def test_listing_reads_no_file(self):
        # weakened: the file readers are made to fail, which proves the listing never calls them
        with mock.patch.object(crypto, "read_file", side_effect=AssertionError("read a file")), \
                mock.patch.object(crypto, "iter_file", side_effect=AssertionError("read a file")):   # weakened: as above, a tripwire
            self.assertTrue(documents.listing(self.db, self.pid)["docs"])

    def test_a_missing_file_is_listed_without_a_size(self):
        os.remove(self.paths["gone.pdf"])
        got = {d["doc"]: d for d in documents.listing(self.db, self.pid)["docs"]}
        self.assertIsNone(got[self.docs["gone.pdf"]]["size"])

    def test_a_listing_asks_where_a_folder_is_once(self):
        documents.listing(self.db, self.pid)   # (the install's own places are worked out once for all listings)
        asked, real = [], os.path.realpath
        # weakened: a spy on the disk's own question, which answers as it always does
        with mock.patch.object(os.path, "realpath", side_effect=lambda p, **how: asked.append(p) or real(p, **how)):
            self.assertGreater(len(documents.listing(self.db, self.pid)["docs"]), 2)
        self.assertIn(config.DATA_DIR, asked)
        self.assertEqual(sorted(asked), sorted(set(asked)))

    def test_each_listing_asks_anew_where_a_file_is(self):
        doc, path = self.docs["scan.png"], self.paths["scan.png"]
        size = lambda: {d["doc"]: d for d in documents.listing(self.db, self.pid)["docs"]}[doc]["size"]   # noqa: E731
        self.assertEqual(size(), len(SCAN_BYTES))
        os.rename(path, path + ".kept")
        try:
            os.symlink(config.KEY_FILE, path)
            self.assertIsNone(size(), "the install's own file is no document")
        finally:
            os.remove(path)
            os.rename(path + ".kept", path)
        self.assertEqual(size(), len(SCAN_BYTES))

    def opened(self):
        return self.db.execute("SELECT COUNT(*) FROM activity WHERE action='document' AND profile_id=?", (self.pid,)).fetchone()[0]

    def test_roles(self):
        url = f"/api/profiles/{self.pid}/documents"
        self.assertEqual(self.c["robin"].get(url).status_code, 200)
        r = self.c["kim"].get(url)
        self.assertEqual(r.status_code, 200)        # a viewer browses
        self.assertEqual(set(r.json()), {"rev", "docs"})
        self.assertIn(self.docs["letter.pdf"], [d["doc"] for d in r.json()["docs"]])
        self.assertEqual(self.c["lee"].get(url).status_code, 404)        # another profile's: not told it exists
        self.assertEqual(TestClient(main.app).get(url).status_code, 401)

    def test_not_logged(self):
        before = self.opened()
        self.assertEqual(self.c["kim"].get(f"/api/profiles/{self.pid}/documents").status_code, 200)
        self.assertEqual(self.opened(), before, "listing documents opens none")

    def download(self, who, doc, pid=None):
        return self.c[who].get(f"/api/profiles/{pid or self.pid}/documents/{doc}?download=1")

    def test_download_is_named(self):
        r = self.download("kim", self.docs["letter.pdf"])
        self.assertEqual(r.headers["content-disposition"],
                         "attachment; filename=\"2026-10-26 Letter from Dr. Lin.pdf\"; filename*=UTF-8''2026-10-26%20Letter%20from%20Dr.%20Lin.pdf")
        self.assertEqual(r.content, LETTER_BYTES)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        inline = self.c["kim"].get(f"/api/profiles/{self.pid}/documents/{self.docs['letter.pdf']}")
        self.assertTrue(inline.headers["content-disposition"].startswith("inline;"))        # unchanged

    def test_hostile_titles_make_a_safe_header(self):
        titles = ['Q "x"\r\nSet-Cookie: a=b', "../../etc/passwd", ".htaccess", "x" * 2000, "\u202egpj.exe"]
        db = self.db
        uid = db.execute("SELECT id FROM users WHERE username='robin'").fetchone()[0]
        pid = prof.create_profile(db, "Hostile titles (fictional)", owner_id=uid)
        folder = os.path.join(TMP, "hostile")
        dataset(folder, {f"h{i}.pdf": LETTER_BYTES + bytes([i]) for i in range(len(titles))},
                [(i + 1, "2026-01-02T09:00:00", "document", t, f"h{i}.pdf") for i, t in enumerate(titles)])
        prof.import_dataset(db, pid, folder)
        got = {os.path.basename(crypto.dec(r["path"])): r["id"] for r in db.execute("SELECT id, path FROM documents WHERE profile_id=?", (pid,))}
        for i, t in enumerate(titles):
            r = self.download("robin", got[f"h{i}.pdf"], pid)
            self.assertEqual(r.status_code, 200, t)
            h = r.headers["content-disposition"]
            want = documents.file_name(t, "2026-01-02", "pdf")
            self.assertEqual(h, documents.disposition(want), t)
            self.assertNotRegex(h, r"[\r\n]")
            self.assertEqual(h.count("filename="), 1)
            self.assertNotRegex(want, r"[/\\]")
            self.assertNotIn("set-cookie", {k.lower() for k in r.headers})

    def test_a_rename_renames_the_download(self):
        ren = self.edit(event=self.ids["Letter from Dr. Lin"], action="rename", title="Crown letter")
        try:
            self.assertIn('filename="2026-10-26 Crown letter.pdf"', self.download("kim", self.docs["letter.pdf"]).headers["content-disposition"])
        finally:
            self.unedit(ren)

    def test_download_of_another_profile_is_404(self):
        self.assertEqual(self.download("lee", self.docs["letter.pdf"]).status_code, 404)
        self.assertEqual(TestClient(main.app).get(f"/api/profiles/{self.pid}/documents/{self.docs['letter.pdf']}?download=1").status_code, 401)

    def test_snippet(self):
        text = ("word " * 200) + "your crown will be ready on Friday " + ("tail " * 200)
        s = ocr.snippet(text, "CROWN")
        self.assertIn("crown", s.lower())
        self.assertTrue(s.startswith("…") and s.endswith("…"))
        self.assertLessEqual(len(s), 122)
        self.assertEqual(ocr.snippet("Crown\n\n  appointment", "crown appointment"), "Crown appointment")
        self.assertLessEqual(len(ocr.snippet("x" * 10_000 + " zinnwaldite", "zinnwaldite")), 122)
        self.assertTrue(ocr.snippet("x" * 10_000 + " zinnwaldite", "zinnwaldite").endswith("zinnwaldite"))
        self.assertEqual(ocr.snippet("zinnwaldite and more", "zinn"), "zinnwaldite and more")
        for q in ("resume", "R\u00e9sum\u00e9", "re\u0301sume\u0301"):   # accents, however they're stored, or none: shown as they're written
            self.assertEqual(ocr.snippet("b " * 200 + "Re\u0301sume\u0301 clinique", q), "…" + ("b " * 200 + "R\u00e9sum\u00e9 clinique")[-120:])
            self.assertIn(ocr._flat(q), ocr._flat("Un RE\u0301SUME\u0301 clinique"))
        long_q = "y" * 150
        self.assertTrue(ocr.snippet("a " * 100 + long_q, long_q).startswith("…" + "y" * 120))

    def test_search_snippets(self):
        url = f"/api/profiles/{self.pid}/documents/search"
        before = self.opened()
        plain = self.c["kim"].post(url, json={"q": WORD}, headers=H).json()
        self.assertEqual(set(plain), {"events"})                                   # as the palette and Timeline ask
        self.assertEqual(plain["events"], [self.ids["Discharge instructions"]])
        got = self.c["kim"].post(url, json={"q": WORD, "snippets": True}, headers=H).json()
        self.assertEqual(list(got["snippets"]), [self.docs["scan.png"]])
        self.assertIn(WORD, got["snippets"][self.docs["scan.png"]].lower())
        self.assertEqual(self.opened(), before, "a search, and its snippets, open no document")
        self.assertEqual(self.c["lee"].post(url, json={"q": WORD, "snippets": True}, headers=H).status_code, 404)
        # one still to be read: the page asks again later
        dbx = dbm.connect()
        try:
            state = lambda st: dbx.execute("UPDATE document_text SET state=?, tries=1 WHERE doc_id=?", (st, self.docs["scan.png"]))   # noqa: E731
            state("reading")
            try:
                with mock.patch.object(ocr, "available", return_value=True):   # weakened: that text recognition is installed; nothing is read here
                    self.assertEqual(self.c["kim"].post(url, json={"q": WORD}, headers=H).json(), {"events": [], "reading": True})
            finally:
                state("found")
        finally:
            dbx.close()
        # the words anywhere in it, in any order; one it hasn't is left to the title, tags, From and notes (the page's)
        got = self.c["kim"].post(url, json={"q": f"nowhereword {WORD}", "snippets": True}, headers=H).json()
        self.assertEqual((got["events"], got["words"]), ([], {self.docs["scan.png"]: [WORD]}))
        self.assertIn(WORD, got["snippets"][self.docs["scan.png"]].lower())
        self.assertEqual(self.c["kim"].post(url, json={"q": "nowhereword elsewhere", "snippets": True}, headers=H).json(), {"events": [], "snippets": {}, "words": {}})
        hid = self.edit(event=self.ids["Discharge instructions"], action="hide")
        try:   # a hidden record's document gives no snippet
            self.assertEqual(self.c["kim"].post(url, json={"q": WORD, "snippets": True}, headers=H).json()["snippets"], {})
        finally:
            self.unedit(hid)

    def test_plain_size(self):
        for n in (0, 1, 999, 1000, 1001, 5000):
            p = os.path.join(TMP, f"s{n}")
            crypto.write_file(p, b"x" * n)
            self.assertEqual(crypto.plain_size(p), n)
            with crypto.StreamWriter(p + "s", chunk=1000) as w:
                w.write(b"y" * n)
            self.assertEqual(crypto.plain_size(p + "s"), n)
        with open(os.path.join(TMP, "plain"), "wb") as f:
            f.write(b"z" * 7)
        self.assertEqual(crypto.plain_size(os.path.join(TMP, "plain")), 7)
        self.assertIsNone(crypto.plain_size(os.path.join(TMP, "nothing")))

    def test_text_state(self):
        self.assertEqual(ocr.text_state("txt", None, None), "not_read")
        self.assertEqual(ocr.text_state("pdf", "reading", 1), "waiting" if ocr.available() else "off")
        self.assertEqual(ocr.text_state("pdf", None, None), "waiting" if ocr.available() else "off")
        self.assertEqual(ocr.text_state("pdf", "failed", 2), "failed")
        self.assertEqual(ocr.text_state("pdf", "reading", ocr.TRIES), "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
