#!/usr/bin/env python3
"""The phone app's Timeline (server/phone_timeline.py), one record in words, and the corrections made there.

- Agrees: the rows, their order, titles, lines and days, with and without a search, against the records page's own code
  (www/js core.js visible, timeline.js tlListed and tlAbn, store.js storeRecords), run in node: every importer sample, ten
  years of records and made-up ones, in three time zones and choices of units, with ranges of the person's own; and a
  draw's results and each of its reports' facts against the drawer's (rowPoint, rowFlag, resultBody).
- Pages: 100 rows, none twice or lost when records come, go or move between two pages; months; counts.
- Search: records' and documents' words in one list, accents or not, two words; logged nowhere.
- Records in words: no HTML, no way out, whatever a file brings.
- Corrections: rename, date, hide, the same result or not, each undone; small replies; nothing else of those routes.

Phone mode, asked as the app does. Fictional data only.

  python3 tests/test_phone_timeline.py
"""
import json, logging, os, random, re, subprocess, sys, time, unittest, unittest.mock, urllib.parse, zoneinfo

import test_phone_mode as pm   # (first: it points the app at a folder of its own, in phone mode)
from test_phone_mode import ROOT, TMP, database, inside, person_id

sys.path[:0] = [os.path.join(ROOT, "tools")]
import make_samples   # noqa: E402
from pagejs import page_js   # noqa: E402
from server.importers import common   # noqa: E402
from server import crypto, db as dbm, edits, importers, journal, labmap, medications, ocr, phone, phone_timeline as pt, plainwords, profiles as prof, records, route_policy as rp, series, settings   # noqa: E402

END = "2026-11-15"   # the ten-year fixture's last day, as tests/test_performance.py has it
WAYS = [("reported", "America/New_York"), ("conventional", "Europe/London"), ("si", "Asia/Tokyo")]
KINDS = [k for k, _, _ in pt.SHOWN]
NOTHING = pt.NOT_FOUND.format("Nothing")
NOT_FOUND = {"detail": rp.NOT_FOUND_SAID}


def setUpModule():
    global DB, UID
    pm.setUpModule()
    UID, DB = person_id(), dbm.connect()


def tearDownModule():
    DB.close()
    pm.tearDownModule()


def profile(name="Robin (fictional)", *imports):
    pid = prof.create_profile(DB, name, owner_id=UID)
    for data in imports:
        bring(pid, data)
    return pid


def bring(pid, data, fmt="fhir"):
    data = {"events": [], "details": {}, "labs": [], **data}
    with dbm.transaction(DB):
        return records.store(DB, pid, json.loads(json.dumps(data)), "upload", fmt)


def ev(i, k, t, title="Office visit", sub="", detail=None, **kw):
    return {"id": i, "k": k, "t": t, "title": title, "sub": sub, **kw}, detail


def of(*made, **more):
    """Records of these events (ev), and more parts."""
    return {"events": [e for e, _ in made], "details": {str(e["id"]): d for e, d in made if d is not None}, **more}


def put(pid=None, **values):
    with dbm.transaction(DB):
        for k, v in values.items():
            k = k.replace("__", ".")
            settings.put(DB, k, v, pid=pid if settings.get_def(k).scope == "profile" else None, uid=UID)


def seen_as(units="reported", zone="America/New_York"):
    put(units={"lab": units}, dates__timeZone=zone)


def ask(pid, **query):
    r = inside("GET", f"/api/profiles/{pid}/phone/timeline?{urllib.parse.urlencode(query)}")
    assert r.status_code == 200, r.body
    return r.json()


def rows(answer):
    return [r for g in answer["groups"] for r in g["rows"]]


def every(pid, between=None, **query):
    """Every row, page by page; between(page's number): what happens after a page."""
    out, after, n = [], "", 0
    while True:
        got = ask(pid, after=after, **query)
        out += rows(got)
        after, n = got["next"], n + 1
        if not after:
            return out
        if between:
            between(n)


def one(pid, title):
    return next(r for r in every(pid) if r["title"] == title)


def opened(pid, title):
    r = inside("GET", f"/api/profiles/{pid}/phone/records/{one(pid, title)['id']}")
    assert r.status_code == 200, r.body
    return r.json()


def said(rec, label):
    return [x["said"] for x in rec["lines"] if x["label"] == label]


# ---------------------------------------------------------------- the page's own code

def js(name):
    with open(os.path.join(ROOT, "www", "js", name), encoding="utf-8") as f:
        return f.read()


def taken(name, *starts):
    """Pieces of a page's script whose whole file draws the page as it loads, word for word."""
    out = ""
    for s in starts:
        end = r"^\}" if s.startswith("function") else r";(?: *//[^\n]*)?$(?=\n\S)"
        m = re.search(rf"^{re.escape(s)}.*?{end}", js(name), re.S | re.M)
        out += m.group(0) + "\n"
    return out


AROUND = """var DAY = 864e5, CFG = {}, EV, STAYS, SERIES = [], byId, DATA, WATCH = null, STEPS, CYCLE = [], YEARS, H, G, booted = false, DOCS = {},
  state = {cats: new Set(), tags: new Set(), from: -Infinity, to: Infinity, q: "", asc: false}, STORE_PARTS = [], DETAILS_GOT = new Map(),
  DETAILS_MISSED = new Map(), storeChanged = () => {}, journalLoad = () => {}, medsLoad = () => {}, medLogLoad = () => {}, storeSpan = () => {},
  docHits = q => new Set(DOCS[q] || []), el = (tag, attrs, ...kids) => ({tag, attrs, kids}), plainText = s => String(s);
document.querySelector = () => null; document.body = document.documentElement = {};
"""
READ = """applyUnitsToRows = () => {};   // the drawer's rows are read here as they came
var FACTS, drawerSect = () => null, resultTable = () => null, sameNotes = () => null;
function drawerFacts(rows) { FACTS.push(...rows.filter(r => r[1] != null && r[1] !== "")); }
/* what a draw's panel says of each of its reports: [the report, a fact, its words] (openEvent, resultBody) */
const reportFacts = e => DATA.details[e.id].ids.flatMap(id => { const r = DATA.details[id], ev = byId.get(id); if (!r) return [];
  FACTS = []; resultBody({...r, order: null, report: [], comments: []}, id);
  return FACTS.map(([k, v]) => [panelName(r.order || ev.title), k, String(v).trim()]); });
function shown(run) {
  useDates(run.zone, "mdy"); CFG = run.cfg; DOCS = run.docs; state.cats = new Set(run.kinds);
  storeRecords(JSON.parse(PAGES[run.page]));
  const lists = run.qs.map(q => {
    state.q = q.trim().toLowerCase(); tlAbnDays();
    return tlListed(EV.filter(visible), true).map(e => ({id: e.id, ts: e.ts, t: e.t, kind: CAT_OF[e.k].k, title: e.title, day: isoDay(e.ts),
      under: e.sub || (e.title === KIND_LABEL[e.k] ? "" : KIND_LABEL[e.k]), abn: tlAbn(e) ? tlAbnSaid(e) : null}));
  });
  const draws = !run.results ? [] : EV.filter(e => e.k === "lab").map(e => [e.id, DATA.details[e.id].ids.flatMap(i => { const d = DATA.details[i], ev = byId.get(i);
    return (d?.rows || []).map((row, n) => { const at = rowPoint(d, n, ev), sn = at?.s.name ?? d.series?.[n] ?? row[0];
      return [labRowShown(sn, row[0], CFG.labNicknames, DATA.labNames, x => SERIES.some(y => y.name === x)),
        at ? readText(at.s, at.p)[0].trim() : `${row[1] ?? ""} ${unitSaid(row[2]) || ""}`.trim(), FLAG_OF(rowFlag(d, n, ev))?.word ?? null,
        (at && refWords(at.p)) || rangeDash(row[3]) || null, (at && ckPosStrip(at.p).kids.at(-1)?.attrs.cx) ?? null]; }); })]);
  const facts = !run.results ? [] : EV.filter(e => e.k === "lab" && run.facts[e.id]).map(e => [e.id, reportFacts(e),
    run.facts[e.id].map(([group, k, v, day]) => [group, k, day ? recordDate(v) : v])]);
  return {lists, draws, facts};
}
"""


def on_the_page(pages, runs):
    code, given = os.path.join(TMP, "page.js"), os.path.join(TMP, "given.js")
    with open(code, "w", encoding="utf-8") as f:
        f.write(taken("store.js", "function storeRecords(data)", "function labDayWords()")
                + taken("core.js", "const nice =", "const docTagsOf =", "const matchTags =", "const inRange =", "const matchQ =", "const visible =")
                + taken("timeline.js", "const isWork =", "const tlListed =", "const tlTestsHit =", "let tlAbnDay =", "function tlAbnDays()", "const tlAbnFlags =",
                        "const tlAbn =", "const tlAbnSaid =").replace("listed = tlWorkListed()", "listed")
                + taken("trends.js", "function readText(s, p)") + taken("chartkit.js", "const ckPos =", "function ckPosStrip(p")
                + taken("drawer.js", "const rowSaid =", "function rowPoint(d, i, ev)", "const rowFlag =", "function rangePrinted(t)", "const rangeDash =", "function resultBody(d, eid, top)") + READ)
    with open(given, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)};")
    return page_js("RUNS.map(shown)", ["dates.js", "util-app.js", "person.js", "ranges.js", "sources.js", "same.js", "units.js", code, given], AROUND)


# ---------------------------------------------------------------- made-up records

def report(i, t, title, rows, facts=None, **kw):
    return ev(i, "labitem", t, title, "Dr. Avery Lin · Final", {"type": "result", "order": title, "provider": "Dr. Avery Lin", "status": "Final", "rows": rows, **(facts or {})}, hidden=1, **kw)


def xr(i, t, title, **facts):
    return ev(i, "imaging", t, title, "Dr. Avery Lin", {"type": "result", "rows": [], **facts})


def lab(name, unit, pts, panel="", txt=(), **kw):
    return {"name": name, "unit": unit, "panel": panel, "pts": [[*p, *[""] * (7 - len(p))] for p in pts], "txt": [list(t) for t in txt], **kw}


CLINIC = of(
    report(1, "2026-03-02T08:30:00", "CBC W/O DIFF", [["Hemoglobin", "11.4", "g/dL", "12.0 - 15.5", "L"], ["Platelet Count", "250", "10*3/uL", "150-400", ""]]),
    report(2, "2026-03-02T08:30:00", "VITAMIN D, 25-HYDROXY", [["Vitamin D", "20", "ng/mL", "30 - 100", "A"], ["Color of Urine", "Yellow", "", "Yellow", ""]],
           {"status": "Preliminary", "specimen": "Blood", "lab": "Riverbend Lab", "collected": "2026-03-02", "resulted": "2026-03-03 07:15", "dx": ["Anemia", "Fatigue"]}),
    ev(3, "lab", "2026-03-02T08:30:00", "4 lab results", "CBC W/O DIFF, VITAMIN D, 25-HYDROXY", {"type": "labday", "ids": [1, 2]}, abn=2),
    report(4, "2026-05-01T23:30:00-05:00", "GLUCOSE", [["Glucose", "112", "mg/dL", "70-99", "H"]]),
    ev(5, "lab", "2026-05-01T23:30:00-05:00", "1 lab result", "GLUCOSE", {"type": "labday", "ids": [4]}),
    ev(6, "visit", "2026-03-02T09:00:00", "Office visit", "Dr. Ana Pérez · Riverbend Clinic",
       {"type": "visit", "who": "Dr. Ana Pérez", "where": "Riverbend Clinic", "dx": "Anemia", "procs": ["Blood draw"],
        "note": 'See <a href="https://example.org/x">the plan</a>.<br>TSH <a lot below 5'}),
    ev(7, "claim", "2026-03-02T12:00:00", "Office visit", "Example Health Plan", {"type": "claim", "insurer": "Example Health Plan"}),
    ev(8, "claim", "2026-03-03T12:00:00", "Replaced claim", hidden=1),
    ev(9, "letter", "2026-04-22", "After-visit letter", "Riverbend Clinic",
       {"type": "letter", "html": "<style>p{color:red}</style><h3>Plan</h3><p>Iron,&nbsp;daily. <a href='https://example.org'>More</a><img src='https://example.org/p.png'></p>"
                                  "<script>alert(1)</script><p>&lt;b&gt; as typed</p>"}),
    ev(10, "message", "2026-04-23T19:05:00Z", "Iron", "2 messages", {"type": "conversation", "messages": [
        {"from": "You", "t": "2026-04-23T19:05:00Z", "body": "With food?", "att": []},
        {"from": "Dr. Ana Pérez", "t": "2026-04-24T02:05:00Z", "body": "<div>Yes.</div><div>A <b>small</b> meal</div>", "att": ["Leaflet.pdf"]}]}),
    ev(11, "immunization", "2026-02-01", "Influenza vaccine", "", {"type": "immunization", "vaccine": "Influenza vaccine", "dose": "1", "code": "140", "system": "CVX"}),
    ev(12, "stay", "2026-01-28T21:40:00", "Hospital stay · Northfield General", "Fever", {"type": "stay", "discharge": True, "where": "Northfield General"}, end="2026-02-01T14:10:00"),
    ev(13, "med", "2026-03-05", "Iron 65 mg", "", {"type": "med", "instructions": "1 daily", "end": "2026-06-01", "src": "Typed in"}),
    ev(14, "rx", "2026-03-06", "Iron 65 mg", "", {"type": "med", "pharmacy": "Corner Pharmacy", "daysSupply": 30}),
    ev(15, "visit", "soon", "Never"), ev(16, "mystery", "2026-03-01", "Of no kind"),
    ev(17, "visit", "2026-03-02T09:00:00", "Visit", ""),
    labs=[lab("Hemoglobin", "g/dL", [["2026-03-02T08:30:00", 11.4, 12.0, 15.5, "L", "11.4"]], "CBC W/O DIFF"),
          lab("Platelet Count", "10*3/uL", [["2026-03-02T08:30:00", 250, 150, 400, "", "250"]], "CBC W/O DIFF"),
          lab("Vitamin D", "ng/mL", [["2026-03-02T08:30:00", 20, None, None, "A", "20"]], "VITAMIN D, 25-HYDROXY"),
          lab("Color of Urine", "", [], txt=[["2026-03-02T08:30:00", "Yellow"]]),
          lab("Glucose", "mg/dL", [["2026-05-01T23:30:00-05:00", 112, 70, 99, "H", "112"]], "CMP"),
          lab("Pulse", "/min", [["2026-03-02T09:00:00", 130, 60, 100, "H", "130"]], "Vitals")])
# the same day from elsewhere: one result again in another unit, one of its own out of range, none on a report of its own
OUTSIDE = of(
    report(1, "2026-03-02T08:30:00", "Outside panel", [["Hemoglobin", "114", "g/L", "120-155", "L"], ["Magnesium", "2.6", "mg/dL", "", ""]]),
    ev(2, "lab", "2026-03-02T08:30:00", "2 lab results", "Outside panel", {"type": "labday", "ids": [1]}),
    labs=[lab("Hemoglobin", "g/L", [["2026-03-02T08:30:00", 114, 120, 155, "L", "114"]], "Outside panel"),
          lab("Magnesium", "mg/dL", [["2026-03-02T08:30:00", 2.6, None, None, "", "2.6"]], "Outside panel")])
# a value no text came with, a tie as it's rounded; and one with a unit of its own in a chart in another, with its bound
TIE = of(report(1, "2026-06-10T08:00:00", "METABOLIC", [["Glucose", "112.5", "mg/dL", "70-99", "H"], ["Temperature", "<37 Cel", "", "", ""]]),
         ev(2, "lab", "2026-06-10T08:00:00", "A tie", "METABOLIC", {"type": "labday", "ids": [1]}),
         labs=[lab("Glucose", "mg/dL", [["2026-06-10T08:00:00", 112.5, 70, 99, "H", ""]], "CMP"),
               lab("Temperature", "°F", [["2026-06-10T08:00:00", 98.6, None, None, "", "<37 Cel"]])])
QUERIES = ["", "visit", "office visit", "Vaccines", "lab draw", "hemoglobin", "Hb", "cbc", "vitamin d, 25", "color of urine", "riverbend", "nothing has this", "·", "2"]


def made_up():
    pid = profile("Made up", CLINIC, OUTSIDE)
    put(pid, ranges__overrides=[{"lab": "Magnesium", "unit": "mg/dL", "sex": "any", "ageFrom": None, "ageTo": None, "low": 1.6, "high": 2.4}],
        labNicknames={"Hemoglobin": "Hb"})
    return pid


MADE = []


def ten_years():
    if not MADE:
        out = os.path.join(TMP, "ten-years")
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "demo", "generate.py"), out, "--end", END, "--big"], check=True, stdout=subprocess.DEVNULL)
        MADE.append(prof.create_profile(DB, "Ten years (fictional)", owner_id=UID))
        prof.import_dataset(DB, MADE[0], out)
    return MADE[0]


FACTS = ("Collected", "Resulted", "Ordered by", "Status", "Lab", "Specimen", "Diagnosis")   # of a report in a draw


def in_order(page):
    """The page's rows in the order it gives them. Records of one instant are there as the records are served, by id too,
    but where several imports write that instant in different ways ("2026-03-02" and "2026-03-02T12:00:00"): those are
    served by how it's written, which says nothing of which was first, and only there they're put by id here."""
    out = []
    for r in page:
        if not out or out[-1][0]["ts"] != r["ts"]:
            out.append([])
        out[-1].append(r)
    return [{k: v for k, v in r.items() if k not in ("ts", "t")} for run in out
            for r in (sorted(run, key=lambda r: r["id"]) if len({r["t"] for r in run}) > 1 else run)]


CALLED = {"Lab draw": "Lab results", "Conversation": "Messages"}   # what the page calls a kind: how the phone does


def as_there(r):
    """A row's flag_said in the page's words, which call one that's only flagged "out of range or flagged" too."""
    if r["flag"] is None:
        return r["flag_said"]
    return re.sub(r"^(\d+) flagged$", r"\1 out of range or flagged", r["flag_said"].replace("outside range", "out of range"))


class Agrees(unittest.TestCase):
    maxDiff = 3000

    def agrees(self, pids, ways=WAYS, queries=QUERIES, results=True, spelled=()):
        """Each profile's list as the page has it, for each search; -> (rows, results) held to it. spelled: the results whose
        unit is written another way than there, the one difference there may be: the page's draw keeps each report's own
        spelling ("260 K/µL"), where this says it as Labs does, and as the page's Labs does ("260 10³/µL")."""
        pages, runs, mine, said_there, n, m, other = [], [], [], [], 0, 0, set()
        for name, pid in pids.items():
            pages.append((records.served(DB, pid) or b'{"events":[],"details":{},"labs":[],"imports":{}}').decode())
            for units, zone in ways:
                seen_as(units, zone)
                runs.append({"page": len(pages) - 1, "zone": zone, "cfg": settings.merged(DB, pid, UID), "qs": queries, "kinds": KINDS, "results": results,
                             "docs": {q.strip().lower(): ocr.search(DB, pid, q) for q in queries}})
                lists = [[dict(r) for r in self.all(pid, q)] for q in queries]
                wrote = got.texts(DB, pid) if (got := pt._ready(DB, pid, UID)) else {}
                said_there.append([{r["id"] for r in a if len(q) >= ocr.MIN_QUERY and ocr._flat(q) in wrote.get(r["id"], "")} for q, a in zip(queries, lists)])
                panels = {r["id"]: pt.record(DB, pid, UID, r["id"])["lines"] for r in lists[0] if r["kind"] == "lab"} if results else {}
                draws = {i: [x for x in lines if "flag" in x] for i, lines in panels.items()}
                runs[-1]["facts"] = {i: [[x["group"], x["label"], x["said"], x.get("date", False)] for x in lines if x.get("group") and x["label"] in FACTS]
                                     for i, lines in panels.items()}
                mine.append(((name, units, zone), lists, draws))
        for (at, lists, draws), wrote, page in zip(mine, said_there, on_the_page(pages, runs), strict=True):
            whole = {r["id"]: r["abn"] for r in page["lists"][queries.index("")]}   # (a search there counts the tests it names alone, beside the day's title)
            for q, a, words, b in zip(queries, lists, wrote, page["lists"], strict=True):
                a = [r for r in a if r["id"] not in words or r["id"] in {x["id"] for x in b}]   # weakened: what's found by a message, a comment or a report alone, the page doesn't find
                b = [{**r, **{k: CALLED.get(r[k], r[k]) for k in ("title", "under")}, "abn": whole[r["id"]]} for r in in_order(b)]
                self.assertEqual([{**{k: v for k, v in r.items() if k not in ("docs", "flag", "flag_said")}, "abn": as_there(r)} for r in a], b, (at, q))
                n += len(a)
            for i, want in page["draws"]:
                for x, w in zip(draws[i], want):
                    (v, _, u), (pv, _, pu) = x["said"].partition(" "), w[1].partition(" ")
                    if u != pu and v == pv and common.unit_key(u) == common.unit_key(pu):
                        other.add((x["said"], w[1]))
                        w[1] = x["said"]
                self.assertEqual([[x["label"], x["said"], x["flag_said"], x["range_said"] and re.sub("^Range:? ", "", x["range_said"])] for x in draws[i]], [w[:4] for w in want], (at, i))
                for x, (*_, place) in zip(draws[i], want, strict=True):   # (the page's in tenths of a percent)
                    self.assertEqual(x["place"] is None, place is None, (at, i, x))
                    self.assertAlmostEqual((x["place"] or 0) * 100, float((place or "0").rstrip("%")), delta=.0501, msg=(at, i, x))
                m += len(want)
            for i, want, got in page["facts"]:
                self.assertEqual(got, want, (at, i))
        self.assertEqual(other, set(spelled))
        return n, m

    def all(self, pid, q):
        out, after = [], ""
        while after is not None:
            got = pt.timeline(DB, pid, UID, q=q, after=after)
            out, after = out + rows(got), got["next"]
        self.assertEqual(got["counts"]["all"], len(out))
        return out

    def test_on_every_sample(self):
        pids = {}
        for imp, case, _ in make_samples.CASES:
            data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
            pids[f"{imp}/{case}"] = pid = profile(case)
            bring(pid, data, imp)
        n, m = self.agrees(pids)
        self.assertGreater(n, 500)
        self.assertGreater(m, 100)

    def test_on_ten_years(self):
        n, m = self.agrees({"ten years": ten_years()}, WAYS[:1], ["", "hemoglobin", "lin", "cbc"])
        self.assertGreater(n, 1000)
        self.assertGreater(m, 4000)

    def test_on_made_up_records(self):
        pid = made_up()
        bring(pid, TIE)
        self.agrees({"made up": pid})
        seen_as()
        under, flags = ({r["title"]: x(r) for r in every(pid)} for x in (lambda r: r["under"], lambda r: (r["flag"], r["flag_said"])))
        self.assertEqual((under["4 lab results"], flags["4 lab results"]), ("CBC w/o diff, Vitamin D, 25-hydroxy", ("flagged", "2 outside range or flagged")))
        self.assertEqual((under["2 lab results"], flags["2 lab results"]), ("Outside panel", ("flagged", "2 outside range")), "her own range judges the magnesium")
        found, = (r for r in every(pid, q="hemoglobin") if r["title"] == "4 lab results")
        self.assertEqual((found["under"], found["flag"], found["flag_said"]), ("CBC w/o diff, Vitamin D, 25-hydroxy", "flagged", "2 outside range or flagged"), "the day's own, as in the list")
        page = pt.record(DB, pid, UID, found["id"])
        self.assertEqual((page["under"], page["flag"], page["flag_said"]), ("CBC w/o diff, Vitamin D, 25-hydroxy", "flagged", "2 outside range or flagged"))
        self.assertEqual({r["id"] for r in every(pid, q="lab draw")}, {r["id"] for r in every(pid) if r["kind"] == "lab"}, "found by what the page calls it too")
        self.assertEqual(flags["Visit"], (None, None))
        self.assertEqual(under["Influenza vaccine"], "Immunization", "its kind where nothing else is said")
        self.assertEqual(under["Visit"], "")

    def test_outside_or_only_flagged(self):
        """Outside its range only where that's known: a record that came with a number alone may mean either."""
        made = of(report(1, "2026-03-02T08:30:00", "PANEL", [["Zinc", "20", "ng/mL", "", "A"], ["Copper", "3", "ng/mL", "5-9", "L"]]),
                  ev(2, "lab", "2026-03-02T08:30:00", "2 lab results", "PANEL", {"type": "labday", "ids": [1]}),
                  ev(3, "imaging", "2026-03-04T08:30:00", "Chest X-ray", abn=2), ev(4, "procedure", "2026-03-05T08:30:00", "Pap smear", abn=1),
                  ev(5, "lab", "2026-03-06T08:30:00", "1 lab result", "OTHER", abn=1),
                  labs=[lab("Zinc", "ng/mL", [["2026-03-02T08:30:00", 20, None, None, "A", "20"]]), lab("Copper", "ng/mL", [["2026-03-02T08:30:00", 3, 5, 9, "L", "3"]])])
        pid = profile("Either", made)
        seen_as()
        said = {r["title"]: r["flag_said"] for r in every(pid)}
        self.assertEqual(said, {"2 lab results": "2 outside range or flagged", "Chest X-ray": "2 outside range or flagged", "Pap smear": "1 outside range or flagged",
                                "1 lab result": "1 outside range or flagged"})
        for q, want in (("zinc", "2 outside range or flagged"), ("copper", "2 outside range or flagged")):
            self.assertEqual([r["flag_said"] for r in every(pid, q=q)], [want], q)

    def test_a_unit_written_two_ways(self):
        made = [of(report(1, f"2026-06-1{n}T08:00:00", "CBC", [["Platelet Count", v, u, "150-400", ""]]),
                   ev(2, "lab", f"2026-06-1{n}T08:00:00", "1 lab result", "CBC", {"type": "labday", "ids": [1]}),
                   labs=[lab("Platelet Count", u, [[f"2026-06-1{n}T08:00:00", float(v), 150, 400, "", v]], "CBC")])
                for n, (v, u) in enumerate((("250", "10*3/uL"), ("260", "K/uL")))]
        self.agrees({"two ways": profile("Two ways", *made)}, spelled=[("260 10³/µL", "260 K/µL")])

    def test_with_corrections_and_a_result_said_the_same(self):
        pid = made_up()
        data = json.loads(records.page(DB, pid)[0])
        ref = next(x["ref"] for x in data["possible"] if x["a"]["name"] == "Hemoglobin")
        self.assertEqual(inside("POST", f"/api/profiles/{pid}/same", {"ref": ref, "same": True}).status_code, 201)
        by = {(e["k"], e["title"]): e["id"] for e in data["events"]}
        with dbm.transaction(DB):   # what a file from the self-hosted app may hold, corrections with no screen here too
            edits.add(DB, pid, UID, "hide", by["labitem", "GLUCOSE"])
            edits.add(DB, pid, UID, "merge", by["visit", "Office visit"], other_id=by["visit", "Visit"])
            edits.add(DB, pid, UID, "not_stay", by["stay", "Hospital stay · Northfield General"])
            edits.add(DB, pid, UID, "date", by["letter", "After-visit letter"], t="2025-12-31T23:59")
        self.agrees({"corrected": pid})
        self.assertNotIn("2026-05", [r["day"][:7] for r in every(pid)], "a draw with nothing left in it")


class LookedUp(unittest.TestCase):
    """What stands beside a record is looked up, not gone through for each: the same as going through it all finds."""
    @staticmethod
    def gone_through(got, d, i, came):
        """The result a report's row shows, found among all of the test's."""
        of = pt._list(d.get("series"))
        name = of[i] if i < len(of) and isinstance(of[i], str) else d["rows"][i][0]
        (imp, t), value = came, pt._value_key(d["rows"][i][1])
        at = got.times.instant(t)
        if at is None:
            return None
        for test, its, results, _ in got.labs:
            if test == name and (imp is None or its is None or its == imp):
                on = [p for p in results if p.day == got.times.day(at)]
                if p := next((p for p in on if p.raw == value), on[0] if len(on) == 1 else None):
                    return (test, p) if p.shown else None
        return None

    def holds(self, pid):
        """Every row of the profile's reports, and what stands beside every record: -> how many rows have a result."""
        got, listed, n = pt._ready(DB, pid, UID), pt._doc_list(DB, pid), 0
        details = json.loads(records.served(DB, pid))["details"]
        for i, e in got.events.items():
            d = pt._dict(details.get(str(i)))
            came = edits.rows_from(e, d)
            for k, row in enumerate(pt._list(d.get("rows"))):
                if isinstance(row, list) and len(row) > 1 and isinstance(row[0], str):
                    a, b = pt._row_result(got, d, k, came[k]), self.gone_through(got, d, k, came[k])
                    self.assertEqual((a and a[0], id(a and a[1])), (b and b[0], id(b and b[1])), (i, k))
                    n += bool(a)
        for i, r in got.by_id.items():
            ids = [i, *(x["id"] for x, _ in got.listed.get(i, ()))]
            made = pt._record(DB, pid, got, r, listed)
            docs = [pt._doc(doc, x) for doc, x in listed.items()
                    if i in x["events"] or any(y.get("type") == "event" and y.get("id") in ids for y in x.get("links") or ())]
            self.assertEqual(made["docs"], pt._some(docs), i)
            self.assertEqual(made["edits"], pt._some([pt._edit(got, x) for x in got.edits if i in x["ids"]]), i)
            self.assertEqual([x["ref"] for x in made["possible"]],
                             [x["ref"] for x in got.possible if any(y.get("row") and y["row"][0] in ids for y in (x["a"], x["b"]))], i)
        return n

    def test_as_gone_through(self):
        seen_as()
        self.assertGreater(self.holds(ten_years()), 4000)
        pid = made_up()
        bring(pid, TIE)
        by = {(e["k"], e["title"]): e["id"] for e in json.loads(records.page(DB, pid)[0])["events"]}
        with dbm.transaction(DB):
            edits.add(DB, pid, UID, "merge", by["visit", "Office visit"], other_id=by["visit", "Visit"])
            edits.add(DB, pid, UID, "date", by["letter", "After-visit letter"], t="2025-12-31T23:59")
        self.assertGreater(self.holds(pid), 5)
        # several on one day: of one value, of others, by two imports, one of them with a value no point has
        day = "2026-06-10T08:00:00"
        several = [of(report(1, day, "CBC", [["Platelet Count", v, "K/uL", "150-400", ""] for v in (*values, "7")]),
                      labs=[lab("Platelet Count", "K/uL", [[day, float(v), 150, 400, "", v] for v in values], "CBC")])
                   for values in (("250", "260", "250"), ("260",), ("270", "271"))]
        self.assertGreater(self.holds(profile("Several", *several)), 5)

    def test_each_result_is_looked_at_once(self):
        """However many results a test has, building every record's page looks at each of them once or twice, not once for each."""
        seen_as()
        made = [report(n + 1, f"20{10 + n // 336}-{1 + n // 28 % 12:02d}-{1 + n % 28:02d}T08:00:00", "CBC", [["Platelet Count", str(150 + n), "K/uL", "150-400", ""]])
                for n in range(400)]
        days = [ev(1000 + e["id"], "lab", e["t"], "1 lab result", "CBC", {"type": "labday", "ids": [e["id"]]}) for e, _ in made]
        pid = profile("Many", of(*made, *days, labs=[lab("Platelet Count", "K/uL", [[e["t"], 150. + n, 150, 400, "", str(150 + n)] for n, (e, _) in enumerate(made)], "CBC")]))
        got, looks = pt._ready(DB, pid, UID), [0]

        class Looked(pt._Result):
            def __getattribute__(self, name):
                looks[0] += name == "day"
                return super().__getattribute__(name)
        got.labs = [(test, imp, [Looked(*p) for p in results], at) for test, imp, results, at in got.labs]
        pt.sound(DB, pid, UID)
        self.assertGreaterEqual(looks[0], 400)
        self.assertLessEqual(looks[0], 1000)


class Pages(unittest.TestCase):
    def many(self, n=250):
        return profile("Many", of(*(ev(i, "visit", f"2026-{1 + i % 9:02d}-{1 + i % 28:02d}T09:00:00", f"Visit {i}") for i in range(1, n + 1))))

    def test_a_hundred_rows_under_their_months(self):
        pid = self.many()
        got = ask(pid)
        self.assertEqual(len(rows(got)), 100)
        months = [g["month"] for g in got["groups"]]
        self.assertEqual(months, sorted(set(months), reverse=True))
        for g in got["groups"]:
            self.assertEqual({r["day"][:7] for r in g["rows"]}, {g["month"]})
        more = ask(pid, after=got["next"])
        self.assertEqual(more["groups"][0]["month"], months[-1], "a month goes on on the next page")
        all_ = every(pid)
        self.assertEqual((len(all_), len({r["id"] for r in all_})), (250, 250))
        self.assertEqual([r["day"] for r in all_], sorted((r["day"] for r in all_), reverse=True))
        self.assertIsNone(ask(self.many(100))["next"], "a last page that's full")

    def test_records_that_come_go_and_move_between_two_pages(self):
        pid = self.many()
        was = [r["id"] for r in every(pid)]
        anchor, later = was[99], was[180]

        def change(n):
            if n == 1:   # one more at the top and one of the very time the page ended at; the last one shown hidden, one moved
                t = next(r["day"] for r in every(pid) if r["id"] == anchor)
                bring(pid, of(ev(1, "visit", "2026-12-20T09:00:00", "New"), ev(2, "visit", f"{t}T09:00:00", "At the seam")))
                for body in ({"event": anchor, "action": "hide"}, {"event": later, "action": "date", "t": "2026-12-21"}):
                    self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", body).status_code, 201)
        got = every(pid, change)
        ids = [r["id"] for r in got]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual([i for i in ids if i in was], [i for i in was if i != later], "each that stayed, once, in its place")
        self.assertIn("At the seam", [r["title"] for r in got])
        self.assertEqual([r["id"] for r in rows(ask(pid))][0], later, "the one moved is at its new day")
        self.assertNotIn(anchor, [r["id"] for r in every(pid)])

    def test_a_cursor_that_is_none(self):
        pid = self.many(3)
        for after in ("x", "é", "MTIz", "a" * 5000, "LTEuMQ==="):
            r = inside("GET", f"/api/profiles/{pid}/phone/timeline?after={urllib.parse.quote(after)}")
            self.assertEqual((r.status_code, r.json()), (400, {"detail": "Start the list again from the top."}), after)

    def test_kinds_and_counts(self):
        pid = made_up()
        with dbm.transaction(DB):
            journal.add(DB, pid, {"id": UID, "username": "phone"}, {"kind": "note", "t": "2026-03-03T10:00", "note": "Slept well"})
        got = ask(pid)
        n = {x["kind"]: (x["label"], x["n"]) for x in got["counts"]["kinds"]}
        self.assertEqual(n, {"stay": ("Hospital stays", 1), "visit": ("Visits", 2), "lab": ("Labs", 3), "immunization": ("Immunizations", 1),
                             "study": ("Reports & studies", 1), "message": ("Messages", 1), "letter": ("Letters & docs", 1), "med": ("Medications", 2)})
        self.assertEqual((got["counts"]["all"], got["counts"]["later"]), (12, 2), "a claim and a journal entry, no hidden claim; one of no kind is a report")
        self.assertEqual({r["kind"] for r in rows(got)}, set(n))
        visits = ask(pid, kind="visit")
        self.assertEqual([r["title"] for r in rows(visits)], ["Office visit", "Visit"])
        self.assertEqual(visits["counts"], got["counts"], "whatever kind is chosen")
        found = ask(pid, q="iron")["counts"]
        self.assertEqual((found["all"], found["later"], {x["kind"]: x["n"] for x in found["kinds"]}["visit"]), (4, 2, 0), "a letter's words too")
        for kind in ("claim", "journal", "none"):
            self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/timeline?kind={kind}").status_code, 400)

    def test_no_records(self):
        self.assertEqual(ask(profile("Empty")), {"groups": [], "next": None, "counts": {"all": 0, "kinds": [], "later": 0}, "tests": [], "none": None, "added": None})

    def test_the_day_near_midnight(self):
        """Drawn at 23:30 five hours behind UTC: May 1 there, May 2 further east; without an offset, the day written."""
        pid = made_up()
        for zone, day in (("America/New_York", "2026-05-02"), ("America/Los_Angeles", "2026-05-01"), ("Asia/Tokyo", "2026-05-02")):
            seen_as(zone=zone)
            self.assertEqual((one(pid, "1 lab result")["day"], one(pid, "Office visit")["day"]), (day, "2026-03-02"), zone)
        seen_as()

    def test_times_as_the_page_reads_them(self):
        times = ["2026-03-08T02:30:00", "2026-11-01T01:30:00", "2026-11-01T01:30:00-05:00", "2011-12-30T10:00:00", "2026-02-30T12:00:00", "2026-13-01T00:00:00",
                 "2026-03-14 08:10", "2026-03-14T08:10Z", "2026-03-14T25:00:00", "2026-03", "2026", "2026-03-14T08:10:00.123+05:30", "2026-03-14T08:10:00+0530",
                 "1880-05-01T12:00:00", "soon", "", "2026-02-30", "2026-07-01", "2026-03-14T08:10:00z"]
        rnd = random.Random(7)
        times += [f"{rnd.randint(1950, 2030)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}T{rnd.randint(0, 23):02d}:{rnd.randint(0, 59):02d}:00{o}"
                  for o in ("", "Z", "-08:00", "+13:45") for _ in range(100)]
        for zone in ("America/New_York", "Asia/Tokyo", "Pacific/Apia", "Europe/London"):
            z = pt._Times(zoneinfo.ZoneInfo(zone))
            page = page_js(f"(useDates('{zone}', 'mdy'), {json.dumps(times)}.map(t => zParse(t)).map(t => isFinite(t) ? [t, isoDay(t)] : [null, null]))", ["dates.js"])
            for t, b in zip(times, page, strict=True):
                a = z.instant(t)
                self.assertEqual([a, None if a is None else z.day(a)], b, (zone, t))

    def test_an_answer_is_never_too_big(self):
        long = "Ω" * 4000
        pid = profile("Long", of(*(ev(i, "visit", "2026-03-02", long, long) for i in range(1, 160)),
                                 ev(160, "letter", "2026-03-03", "Long letter", "", {"type": "letter", "html": f"<p>{'word ' * 200000}</p>"})))
        got = inside("GET", f"/api/profiles/{pid}/phone/timeline")
        self.assertLess(len(got.body), 200_000)
        self.assertEqual(len(every(pid)), 160)
        r = inside("GET", f"/api/profiles/{pid}/phone/records/{one(pid, 'Long letter')['id']}")
        self.assertLess(len(r.body), 200_000)
        self.assertEqual(r.json()["lines"][-1]["said"], pt.CUT_SAID)

    def test_one_record_is_never_too_big(self):
        """A long text in each place a record's answer has one, and more of everything beside it than fits."""
        long, n = "\u0001Ω" * 150_000, 400
        rows_ = [[f"Test {i} {long[:900]}", str(i), long[:900], "", ""] for i in range(n)]
        pid = profile("Long", of(ev(1, "letter", "2026-03-03", long, long, {"type": "letter", "html": "<p>x</p>"}),
                                 ev(2, "message", "2026-03-04", "Talk", "", {"type": "conversation", "messages": [{"from": long, "body": long, "att": [long] * 3}] * 5}),
                                 report(3, "2026-03-05T08:00:00", long, rows_, {"status": long, "dx": [long]}),
                                 ev(4, "lab", "2026-03-05T08:00:00", "Draw", long, {"type": "labday", "ids": [3]})))
        got = every(pid)
        self.assertEqual(len(got), 3)
        beside = {"edits": [{"id": i, "ids": [r["id"] for r in got], "action": "result_day", "was": {"name": long}, "value": {"day": long}} for i in range(n)],
                  "possible": [{"ref": f"r{i}", "a": {"row": [got[0]["id"], 0], "name": long, "value": long, "unit": long}, "b": {"name": long, "value": "2"}} for i in range(n)]}
        with unittest.mock.patch.object(pt, "_doc_list", lambda db, pid: {f"{i:032x}": {"events": [r["id"] for r in got], "title": long} for i in range(n)}):   # weakened: 400 documents of one record, without 400 uploads
            ready = pt._ready(DB, pid, UID)
            ready.edits, ready.possible = beside["edits"], beside["possible"]
            for r in got:
                x = pt.record(DB, pid, UID, r["id"])
                self.assertLess(len(records._dumps(x)), 200_000, r["kind"])
                self.assertEqual(x["lines"][-1]["said"], pt.CUT_SAID)
                self.assertEqual((x["edits"][-1]["id"], bool(x["docs"])), (n - 1, True), "the last correction made is there")


class Search(unittest.TestCase):
    def with_text(self, text):
        """The made-up records and a scan whose text has been read."""
        pid = made_up()
        doc = f"{pid:032x}"
        bring(pid, of(ev(1, "document", "2026-04-01", "Scan 12", "", {"type": "file", "ext": "pdf", "url": f"/api/profiles/{pid}/documents/{doc}"}),
                      ev(2, "document", "2026-04-02", "Office visit summary", "", {"type": "file", "ext": "pdf", "url": f"/api/profiles/{pid}/documents/{doc}"})))
        with dbm.transaction(DB):
            DB.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES(?, ?, ?, 'pdf')", (doc, pid, crypto.enc(os.path.join(TMP, "records", "none.pdf"))))
            DB.execute("INSERT INTO document_text(doc_id, state, body, at) VALUES(?, 'found', ?, 1)", (doc, crypto.enc(text)))
        return pid, doc

    def test_records_and_documents_in_one_list(self):
        pid, doc = self.with_text("Résumé of the office\nvisit with Dr. Pérez")
        titles = lambda q: [r["title"] for r in every(pid, q=q)]   # noqa: E731
        both = ["Office visit summary", "Scan 12", "Office visit"]
        self.assertEqual(titles("office visit"), both, "two words; a row found both ways once; newest first")
        for q in ("OFFICE   visit", " office visit "):
            self.assertEqual(titles(q), both, q)
        for q in ("perez", "Pérez", "PÉREZ", "pe\u0301rez"):
            self.assertEqual(titles(q), ["Iron", *both], q)   # (who wrote the message, too)
        self.assertEqual(titles("resume"), both[:2])
        self.assertEqual(titles("visit office"), [], "all of it in one piece, as on the page")
        self.assertEqual(titles("%"), [])
        self.assertEqual(one(pid, "Scan 12")["docs"], [{"id": doc, "title": "Scan 12"}], "its document by id and title alone")

    def test_pages_of_a_search(self):
        pid = profile("Many", of(*(ev(i, "visit" if i % 2 else "contact", "2026-03-02T09:00:00", f"Follow-up {i}", "Riverbend") for i in range(1, 251))))
        self.assertEqual(len({r["id"] for r in every(pid, q="riverbend", kind="visit")}), 125)
        self.assertEqual(ask(pid, q="riverbend", kind="visit")["counts"]["all"], 250)

    def test_documents_are_read_once_a_search(self):
        """The next page of a search opens no document's text again, until the records or a text change."""
        pid, doc = self.with_text("zebrafish")
        titles = lambda q="zebrafish": sorted(r["title"] for r in every(pid, q=q))   # noqa: E731
        both = ["Office visit summary", "Scan 12"]
        with unittest.mock.patch.object(ocr, "found_texts", wraps=ocr.found_texts) as read:   # weakened: the real one, its calls counted
            self.assertEqual((titles(), titles(), read.call_count), (both, both, 1))
            self.assertEqual((titles("walrus"), read.call_count), ([], 2))
            DB.execute("UPDATE document_text SET body=?, tries=tries+1 WHERE doc_id=?", (crypto.enc("walrus"), doc))
            self.assertEqual((titles("walrus"), titles(), read.call_count), (both, [], 4), "a text read again")
            i = one(pid, "Scan 12")["id"]
            self.assertEqual(titles("walrus"), both)
            self.assertEqual(inside("POST", f"/api/profiles/{pid}/edits", {"event": i, "action": "hide"}).status_code, 201)
            self.assertEqual(titles("walrus"), both[:1], "the records changed")
            DB.execute("DELETE FROM documents WHERE id=?", (doc,))
            self.assertEqual(titles("walrus"), [], "its document gone")

    def test_what_somebody_wrote_is_found(self):
        """Rosa's "recheck" is in a message and in a laboratory's comment; it's in no title."""
        pid = profile("Rosa (fictional)", of(
            ev(1, "message", "2026-02-15T10:00:00", "Your potassium", "2 messages", {"type": "conversation", "messages": [
                {"from": "Dr. Rowan Ellis", "t": "2026-02-15T10:00:00", "body": "<div>Mildly high; we'll <b>recheck</b>.</div>", "att": ["Plan.pdf"]}]}),
            report(2, "2026-02-14T08:30:00", "BMP", [["Potassium", "5.4", "mmol/L", "3.5-5.1", "H"]], {"comments": ["Hemolyzed: recheck advised."]}),
            ev(3, "lab", "2026-02-14T08:30:00", "1 lab result", "BMP", {"type": "labday", "ids": [2]}),
            xr(4, "2026-02-14T11:20:00", "XR Chest", report=[["narrative", "<p>Lungs are clear.</p>", 1], ["addendum", '{\n "text": "Compared with no prior study."\n}', 0]]),
            ev(5, "letter", "2026-02-13", "Letter", "", {"type": "letter", "html": "<style>p{}</style><p>Drink&nbsp;more <b>water</b></p>"}),
            ev(6, "visit", "2026-02-12", "Visit", "", {"type": "visit", "note": "Bring the diary"}),
            labs=[lab("Potassium", "mmol/L", [["2026-02-14T08:30:00", 5.4, 3.5, 5.1, "H", "5.4"]], "BMP")]))
        for q, found in (("recheck", ["Your potassium", "1 lab result"]), ("RÉCHECK", ["Your potassium", "1 lab result"]), ("hemolyzed: recheck", ["1 lab result"]), ("rowan", ["Your potassium"]),
                         ("plan.pdf", ["Your potassium"]), ("lungs are", ["XR Chest"]), ("compared with", ["XR Chest"]), ("drink more water", ["Letter"]), ("diary", ["Visit"])):
            got = ask(pid, q=q)
            self.assertEqual(([r["title"] for r in rows(got)], got["none"]), (found, None), q)
        for q in ("<b>", "style", "text\"", "ellis mildly", "nbsp"):
            got = ask(pid, q=q)
            self.assertEqual((rows(got), got["none"]), ([], NOTHING), q)
        self.assertEqual(ask(pid, q="zz")["none"], pt.TOO_SHORT)
        self.assertEqual(ask(pid, q="recheck", kind="letter")["none"], "Nothing of this kind has it. 2 other records do.")
        self.assertIsNone(ask(pid)["none"])
        self.assertEqual(ask(profile("Empty"), q="recheck")["none"], NOTHING)

    def test_whats_kept_beside_the_records_is_named_where_it_is(self):
        """An allergy, a condition, a medication typed in or an appointment is no record of the Timeline's: where nothing there has the words, what does is said."""
        problems = [{"type": "Allergy", "name": f"Allergy: {x}", "substance": x, "status": s} for x, s in (("Penicillin G", "Active"), ("Latex", "Resolved"), ("Sulfa", "Refuted"))]
        pid = profile("Beside (fictional)", {**of(ev(1, "visit", "2026-02-12", "Office visit")), "problems": [*problems, {"type": "Diagnosis", "name": "Asthma", "status": "Active"}, {"type": "Diagnosis", "name": "Latex eczema", "status": "Resolved"}],
                                             "upcoming": [{"t": "2027-02-01T10:00", "title": "Eye exam"}]})
        with dbm.transaction(DB):
            medications.add_own(DB, pid, phone.session(DB), medications.check({"name": "Mineol", "start": "2026-01-01"}, True))
        none = "No record or document has it."
        more = "under More, Also saved"
        for q, said in (("penicillin", f"Penicillin G is among the allergies, {more}. {none}"), ("ASTHMA", f"Asthma is among the conditions, {more}. {none}"),
                        ("latex", f"Latex is among the allergies, {more}. Latex eczema is among the conditions, {more}. {none}"),
                        ("mineol", f"Mineol is among your medications, under Medications. {none}"), ("eye exam", f"Eye exam is among the appointments, which this version can't list. {none}"),
                        ("sulfa", NOTHING), ("walrus", NOTHING), ("gl", pt.TOO_SHORT), ("eye", f"Eye exam is among the appointments, which this version can't list. {none}"), ("ey", f"Eye exam is among the appointments, which this version can't list. {pt.TOO_SHORT}")):
            got = ask(pid, q=q)
            self.assertEqual((rows(got), got["none"]), ([], said), q)
        self.assertIsNone(ask(pid, q="visit")["none"])
        imp = DB.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchone()[0]
        self.assertEqual(ask(pid, q="mineol", added=imp)["none"], "Mineol is among your medications, under Medications. No record or document from this import has it.")
        many = profile("Many (fictional)", {"events": [], "problems": [{"type": "Allergy", "name": f"Allergy: Pollen {i}", "substance": f"Pollen {i}", "status": "Active"} for i in range(5)]})
        self.assertEqual(ask(many, q="pollen")["none"], f"Pollen 0, Pollen 1, Pollen 2 and 2 more are among the allergies, {more}. {none}")
        self.assertIn("allergies, conditions, medications and appointments", NOTHING)

    def test_a_kind_without_it_where_a_test_has_it(self):
        pid = profile("Kinds (fictional)", {**of(ev(1, "visit", "2026-02-12", "Office visit")), "labs": [lab("Glucose", "mg/dL", [["2024-03-30T08:00:00", 99, 70, 99, "", "99"]])]})
        self.assertEqual(ask(pid, q="sugar", kind="visit")["none"], "Nothing of this kind has it. 1 test does.")

    def test_the_tests_themselves(self):
        """Walter's "sugar": his A1c and his glucose, by what Sanguity's own texts say they are; "a1c": the test, not only the days it's in."""
        pid = profile("Walter (fictional)", {"events": [], "labs": [
            lab("Hemoglobin A1c", "%", [["2023-03-30T08:00:00", 5.6, 4, 5.6, "", "5.6"], ["2024-03-30T08:00:00", 5.4, 4, 5.6, "", "5.4"]]),
            lab("Glucose", "mg/dL", [["2024-03-30T08:00:00", 99, 70, 99, "", "99"]]), lab("Magnesium", "mg/dL", [["2024-03-30T08:00:00", 2, None, None, "", "2"]]),
            lab("Hemoglobin", "g/dL", [["2024-03-30T08:00:00", 14, None, None, "", "14"]]), lab("Culture", "", [], txt=[["2024-03-30T08:00:00", "No growth"]])]})
        found = lambda q, **more: [(x["name"], x["under"]) for x in ask(pid, q=q, **more)["tests"]]   # noqa: E731
        a1c, glucose = ("Hemoglobin A1c", "5.4 %, Mar 30, 2024"), ("Glucose", "99 mg/dL, Mar 30, 2024")
        self.assertEqual(found("sugar"), [a1c, glucose], "not magnesium, which helps control it")
        self.assertIsNone(ask(pid, q="sugar")["none"])
        for q in ("a1c", "A1C", "hba1c", "glycated", "sugar in the blood"):
            self.assertEqual(found(q), [a1c], q)
        self.assertEqual(found("hemoglobin"), [("Hemoglobin", "14 g/dL, Mar 30, 2024"), a1c], "the one of just that name first")
        self.assertEqual(found("cult"), [("Culture", "No growth, Mar 30, 2024")])
        for q in ("blood", "test", "which", "the", "cholesterol", "helps"):
            self.assertEqual(found(q), [], q)
        self.assertEqual((found("sugar", kind="lab"), found("sugar", kind="visit"), found("sugar", after=pt._cursor({"at": 0, "id": 1})), found("")), ([a1c, glucose], [], [], []))
        key = ask(pid, q="a1c")["tests"][0]["key"]
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/labs/{urllib.parse.quote(key)}").json()["name"], "Hemoglobin A1c")
        many = profile("Many", {"events": [], "labs": [lab(f"Marker {i}", "", [["2024-03-30T08:00:00", i, None, None, "", str(i)]]) for i in range(12)]})
        self.assertEqual(len(ask(many, q="marker")["tests"]), 10)
        self.assertEqual(ask(many, q="sugar")["tests"], [], "only labs that are here")

    def test_a_search_is_logged_nowhere(self):
        pid, _ = self.with_text("zebrafish")
        n = DB.execute("SELECT COUNT(*) FROM activity").fetchone()[0]
        with self.assertLogs(level=logging.DEBUG) as heard:
            logging.getLogger("sanguity").debug("something to hear")
            self.assertEqual(len(every(pid, q="zebrafish")), 2)
            inside("GET", f"/api/profiles/{pid}/phone/timeline?q=zebrafish&kind=zebrafish")
            inside("GET", f"/api/profiles/{pid}/phone/timeline?q=zebrafish&after=zebrafish")
        self.assertNotIn("zebrafish", "\n".join(heard.output))
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM activity").fetchone()[0], n)


class Added(unittest.TestCase):
    """See what's new: one import's records and documents alone."""
    def setUp(self):
        seen_as()   # (the day an import is of, at any hour this runs)
        self.pid = profile("Rosa (fictional)")
        self.first = bring(self.pid, of(*(ev(i, "visit", f"2025-01-{i:02d}", f"Older {i}") for i in range(1, 6)), report(8, "2026-02-14T08:30:00", "BMP", [["Potassium", "5.4", "mmol/L", "", ""]]),
                                        ev(9, "lab", "2026-02-14T08:30:00", "1 lab result", "BMP", {"type": "labday", "ids": [8]}), ev(10, "claim", "2025-01-01", "Claim")))
        self.new = bring(self.pid, of(*(ev(i, "visit", "2024-05-03T09:30:00", f"New {i}", detail={"type": "visit", "note": "A new diary"}) for i in range(1, 131)), ev(140, "letter", "2026-03-01", "Letter")))
        self.path = f"/api/profiles/{self.pid}/phone/timeline?added="

    def test_only_what_it_brought(self):
        got = ask(self.pid, added=self.new)
        day = pt._Times(zoneinfo.ZoneInfo("America/New_York")).day(int(DB.execute("SELECT at FROM imports WHERE id=?", (self.new,)).fetchone()[0] * 1000))
        self.assertEqual(got["added"], {"title": records.source_label("upload", "fhir"), "day": day, "said": "131 records"})
        self.assertEqual((len(rows(got)), got["counts"]["all"], [k["kind"] for k in got["counts"]["kinds"]], got["counts"]["later"]), (100, 131, ["visit", "letter"], 0))
        all_ = every(self.pid, added=self.new)
        self.assertEqual((len(all_), {r["title"][:3] for r in all_}), (131, {"New", "Let"}), "over its pages")
        self.assertEqual(len(every(self.pid, added=self.new, kind="visit", q="diary")), 130)
        self.assertEqual(ask(self.pid, added=self.new, q="older")["none"], pt.NOT_FOUND.format("Nothing from this import"))
        self.assertEqual((ask(self.pid)["added"], ask(self.pid)["counts"]["all"]), (None, 137))
        self.assertEqual(ask(self.pid, added=self.first)["counts"]["later"], 1)
        with dbm.transaction(DB):
            records.rename_import(DB, self.pid, self.new, "Rosa's\u202e clinic")
        self.assertEqual(ask(self.pid, added=self.new)["added"]["title"], "Rosa's clinic")

    def test_a_document_on_a_record_that_was_here(self):
        doc = f"{self.pid:032x}"
        bring(self.pid, of(ev(1, "document", "2025-03-01", "With a scan", "", {"type": "file", "ext": "pdf", "url": f"/api/profiles/{self.pid}/documents/{doc}"})))
        with dbm.transaction(DB):
            DB.execute("INSERT INTO documents(id, profile_id, import_id, path, ext) VALUES(?, ?, ?, ?, 'pdf')", (doc, self.pid, self.new, crypto.enc(os.path.join(TMP, "records", "none.pdf"))))
        self.assertIn("With a scan", [r["title"] for r in every(self.pid, added=self.new)])
        self.assertEqual(ask(self.pid, added=self.new)["counts"]["all"], 132)

    def test_one_that_isnt_there(self):
        other = bring(profile("Olive (fictional)"), of(ev(1, "visit", "2026-01-01", "Hers")))
        for i in (other, 10 ** 12, 10 ** 30, "0", "-1", "x", "1.0", "١"):
            r = inside("GET", self.path + urllib.parse.quote(str(i)))
            self.assertEqual((r.status_code, r.json()), (404, {"detail": "What was added isn't here any more. It may have been undone."}), i)
        self.assertEqual(inside("GET", self.path).status_code, 200, "none asked for")

    def test_one_with_nothing_on_the_timeline(self):
        i = bring(self.pid, {"problems": [{"name": "Asthma", "type": "Problem"}]})
        got = ask(self.pid, added=i)
        self.assertEqual((got["groups"], got["added"]["said"], got["counts"]["kinds"]), ([], "0 records", []))


class Record(unittest.TestCase):
    def setUp(self):
        seen_as()
        self.pid = made_up()

    def test_a_lab_draw(self):
        r = opened(self.pid, "4 lab results")
        got = [(x["group"], x["label"], x["said"], x["flag"], x["flag_said"], x["range_said"]) for x in r["lines"] if "flag" in x]
        self.assertEqual(got, [("CBC w/o diff", "Hb", "11.4 g/dL", "low", "Low", "Range 12–15.5"), ("CBC w/o diff", "Platelets", "250 10³/µL", None, None, "Range 150–400"),
                               ("Vitamin D, 25-hydroxy", "Vitamin D", "20 ng/mL", "flagged", "Flagged", "Range 30–100"),
                               ("Vitamin D, 25-hydroxy", "Color of Urine", "Yellow", None, None, "Range: Yellow")])
        self.assertEqual((said(r, "Results"), said(r, "Ordered by"), r["at"], r["kind_said"]), (["4"], ["Dr. Avery Lin"] * 3, "2026-03-02T08:30", "Lab results"), "the draw's, and each report's")
        facts = [(x["group"], x["label"], x["said"], x.get("date")) for x in r["lines"] if x.get("group") and "flag" not in x]
        self.assertEqual(facts, [("CBC w/o diff", "Ordered by", "Dr. Avery Lin", None), ("CBC w/o diff", "Status", "Final", None)] + [
            ("Vitamin D, 25-hydroxy", *x) for x in (("Collected", "2026-03-02", True), ("Resulted", "2026-03-03T07:15", True), ("Ordered by", "Dr. Avery Lin", None),
                                                    ("Status", "Preliminary", None), ("Lab", "Riverbend Lab", None), ("Specimen", "Blood", None), ("Diagnosis", "Anemia; Fatigue", None))])
        tie = [(x["label"], x["said"], x["flag"], x["place"]) for x in opened(profile("Tie", TIE), "A tie")["lines"] if "flag" in x]
        self.assertEqual(tie, [("Glucose", "113 mg/dL", "high", .75 + 13.5 / 58), ("Temperature", "<98.6 °F", None, None)])
        mag = next(x for x in opened(self.pid, "2 lab results")["lines"] if x["label"] == "Magnesium")
        self.assertEqual((mag["said"], mag["flag"], mag["range_said"]), ("2.6 mg/dL", "high", "Range 1.6–2.4 (range from settings)"))

    def test_a_result_on_no_point_costs_its_own_row_alone(self):
        def all_():
            records.forget(self.pid)
            return ask(self.pid), {r["id"]: inside("GET", f"/api/profiles/{self.pid}/phone/records/{r['id']}").json() for r in every(self.pid)}

        def lost(*of):
            """The series with no result on the platelets' point, and points for results that aren't there."""
            return [s._replace(points=tuple(p._replace(copies=()) for p in s.points) + tuple(s.points[0]._replace(copies=c) for c in (((0, 99),), ((99, 0), (-1, -1)))))
                    if s.recorded == "Platelet Count" else s for s in series_ready(*of)]
        series_ready, (was, opened_) = series.ready, all_()
        with unittest.mock.patch.object(series, "ready", lost):   # weakened: a fault no records give, on the real answer
            now, got = all_()
        self.assertEqual(now, was)
        changed = [(i, a, b) for i, r in opened_.items() for a, b in zip(r["lines"], got[i]["lines"], strict=True) if a != b]
        self.assertEqual([(a["said"], a["place"], b["said"], b["place"], b["range_said"]) for _, a, b in changed],
                         [("250 10³/µL", .45, "250 10³/µL", None, "Range 150–400")], "as its report has it")
        with unittest.mock.patch.object(series, "ready", lambda *a: [s._replace(points=s.points[::-1]) for s in series_ready(*a)][::-1]):   # weakened: the real answer, in another order
            self.assertEqual(all_()[1], opened_, "whatever order they're in")

    def test_words_with_no_way_out(self):
        letter = opened(self.pid, "After-visit letter")
        self.assertEqual(said(letter, "Letter"), ["Plan\nIron, daily. More\n<b> as typed"])
        self.assertIsNone(letter["at"], "a day alone")
        visit = opened(self.pid, "Office visit")
        self.assertEqual(said(visit, "Note"), ["See the plan.\nTSH <a lot below 5"])
        self.assertEqual((said(visit, "Provider"), said(visit, "Diagnosis"), said(visit, "Recorded that day")), (["Dr. Ana Pérez"], ["Anemia"], ["Blood draw"]))
        talk = opened(self.pid, "Iron")
        self.assertEqual([(x["label"], x["said"], x.get("at")) for x in talk["lines"]][:3],
                         [("You", "With food?", "2026-04-23T15:05"), ("Dr. Ana Pérez", "Yes.\nA small meal", "2026-04-23T22:05"), ("Attachments", "Leaflet.pdf", None)])
        for t in ("After-visit letter", "Office visit", "Iron"):
            self.assertNotIn("example.org", json.dumps(opened(self.pid, t)))

    def test_nothing_that_cant_be_seen_in_a_name_or_a_value(self):
        """Characters with no width and line breaks a file has in a name, a value or a unit are on none of these screens; what's stored has them still."""
        odd = lambda x: f"{x[0]}\u200b\u2060{x[1:]}\ufeff\u202e"   # noqa: E731
        name, unit = odd("Zinc") + "\nLow", odd("mg/L")
        pid = profile("Odd", of(report(1, "2026-03-02T08:30:00", odd("Panel"), [[name, odd("12"), unit, "1-9", "H"], [odd("Culture"), odd("Seen"), "", "", ""]], {"provider": odd("Dr. Lin")}),
                                ev(2, "lab", "2026-03-02T08:30:00", odd("Draw"), odd("Panel"), {"type": "labday", "ids": [1]}),
                                ev(3, "visit", "2026-03-01", odd("Visit"), odd("Clinic"), {"type": "visit", "dx": odd("Anemia") + "\n" + odd("Fever")}),
                                labs=[lab(name, unit, [["2026-03-02T08:30:00", 12, 1, 9, "H", odd("12")]], odd("Panel")), lab(odd("Culture"), "", [], odd("Panel"), [["2026-03-02T08:30:00", odd("Seen")]])]))
        path = f"/api/profiles/{pid}/phone/"
        labs = inside("GET", path + "labs").json()
        keys = [x["key"] for g in labs["groups"] for x in g["labs"]]
        self.assertEqual(sorted(x["name"] for g in labs["groups"] for x in g["labs"]), ["Culture", "Zinc Low"])
        answers = [labs, *(inside("GET", f"{path}labs/{urllib.parse.quote(k)}").json() for k in keys), ask(pid), ask(pid, q="zinc"), ask(pid, q="culture"),
                   *(inside("GET", f"{path}records/{r['id']}").json() for r in rows(ask(pid))), *(inside("GET", path + x).json() for x in ("overview", "type"))]

        def texts(x):
            return [x] if isinstance(x, str) else [t for y in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else ()) for t in texts(y)]
        every_ = [t for a in answers for t in texts(a)]
        self.assertEqual([t for t in every_ if re.search("[\u200b\u2060\ufeff\u202e]", t)], [])
        self.assertEqual([t for t in every_ if "\n" in t], ["Anemia\nFever"], "a diagnosis keeps its lines")
        self.assertLessEqual({"Zinc Low", "12 mg/L", "Seen", "Dr. Lin", "Visit", "Clinic"}, set(every_))
        self.assertIn(odd("Visit"), [e["title"] for e in json.loads(records.page(DB, pid)[0])["events"]])
        typed = inside("POST", path + "type", {"kind": "labs", "day": "2026-03-04", "rows": [{"test": "Zinc Low", "value": "11"}]}).json()
        self.assertEqual((typed["asks"][0]["said"], typed["asks"][0]["options"][0]["said"]), ("Last time Zinc Low was in mg/L. Is this one too?", "Yes, in mg/L"))
        said_ = inside("POST", path + "type", {"kind": "labs", "day": "2026-03-04", "rows": [{"test": "Zinc Low", "value": "11", "unit": "mg/L"}]}).json()["said"][1]
        self.assertEqual(said_, "Zinc Low 11 mg/L, no reference range")

    def test_no_words_of_a_letter_lost_unsaid(self):
        read = lambda html: said(opened(profile("Letters", of(ev(1, "letter", "2026-04-22", "Letter", "", {"type": "letter", "html": html}))), "Letter"), "Letter")   # noqa: E731
        self.assertEqual(read("<html><head><meta charset='utf-8'><title>x</title><body><p>Take iron daily</p>"), ["Take iron daily"], "a head left open")
        self.assertEqual(read("<p>One</p><svg><path d='M0'><p>Two</p><object data='x'>Three<noscript>Four"), ["One\nTwo\nThreeFour"])
        big = "<p>Hello</p><img src='data:image/png;base64," + "A" * 1_200_000 + "'><p>Take iron daily</p>"
        self.assertEqual(read(big), ["Hello\nTake iron daily"], "after a picture kept in it")
        text, = read("<p>Hello</p>" + "<b></b>" * 200_000 + "<p>Take iron daily</p>")
        self.assertTrue(text.startswith("Hello\n") and text.endswith(plainwords.CUT_SAID), text)

    def test_attachments_of_one_name(self):
        pid = profile("Talk", of(ev(1, "message", "2026-04-23", "Forms", "", {"type": "conversation", "messages": [
            {"from": "You", "t": "2026-04-23", "body": "One", "att": ["Form.pdf", "Form.pdf"]}, {"from": "You", "t": "2026-04-24", "body": "Two", "att": ["Form.pdf"]}]})))
        self.assertEqual([(x["label"], x["said"]) for x in opened(pid, "Forms")["lines"]][:4],
                         [("You", "One"), ("Attachments", "Form.pdf, Form.pdf"), ("You", "Two"), ("Attachments", "Form.pdf")])

    def test_a_crafted_text_is_read_in_no_time(self):
        """200,000 characters of whatever a pattern could go over again and again."""
        for start, part in (("<a href=", " "), ("<a", " "), ("<a ", "b"), ("<a b", " "), ("", "<a href= "), ("", "<a "), ("", "<!--"), ("", "<"), ("<a href='", "x "), ("", "\"data:a/"),
                            ("\"data:a/b;", "x"), ("", "1-"), ("", ", "), ("", "a, ")):
            text = start + part * (200_000 // len(part))
            began = time.monotonic()
            for html in (False, True):
                plainwords.plain(text, html)
            pt._panels(text, ["CBC"])
            pt._dash(text)
            pt._Times(None).instant(text)
            self.assertLess(time.monotonic() - began, 3, (start, part))
        self.assertEqual(plainwords.plain('<a href="x" >TSH</a > <b>2</b> <br /><p  >3 <a lot'), "TSH 2\n3 <a lot")

    def test_the_other_kinds(self):
        stay = opened(self.pid, "Hospital stay · Northfield General")
        self.assertEqual([(x["label"], x["said"], x.get("date")) for x in stay["lines"]][:3],
                         [("Where", "Northfield General", None), ("Admitted", "2026-01-28T21:40", True), ("Discharged", "2026-02-01T14:10", True)])
        self.assertEqual((stay["day"], stay["end"]), ("2026-01-28", "2026-02-01"))
        self.assertEqual(said(opened(self.pid, "Influenza vaccine"), "Code"), ["CVX 140"])
        fill, med = [inside("GET", f"/api/profiles/{self.pid}/phone/records/{r['id']}").json() for r in every(self.pid, kind="med")]
        self.assertEqual((said(fill, "Pharmacy"), said(fill, "Days' supply"), said(fill, "Filled")), (["Corner Pharmacy"], ["30"], ["2026-03-06"]))
        self.assertEqual((said(med, "Started"), said(med, "Stopped"), said(med, "Note")), (["2026-03-05"], ["2026-06-01"], []))

    def test_no_hours_that_nobody_recorded(self):
        """Rosa's stay: her file has its days alone, kept from the first's midnight to the last's 23:59; and a day alone is kept at noon."""
        days = common.stay("2026-03-08", "2026-03-11", "Willowbrook Medical Center", "Willowbrook", "Visit list")
        hours = common.stay("2026-04-08", "2026-04-11", "Willowbrook Medical Center", "", "Visit list", exact=("2026-04-08T21:15:00", "2026-04-11T23:59:00"))
        late = {"t": "2026-05-08T12:00:00", "title": "Late", "sub": "", "end": "2026-05-11T23:59:00", "detail": {"type": "stay", "admit": "2026-05-08T12:00:00", "discharge": "2026-05-11T23:59:00"}}
        of_ = [ev(i, "stay", s["t"], s["title"], s["sub"], s["detail"], end=s["end"]) for i, s in enumerate((days, hours, late), 1)]
        of_ += [ev(4, "visit", "2026-06-01T12:00:00", "Noon", "", {"type": "visit"}), ev(5, "visit", "2026-06-02T00:00:00", "Midnight", "", {"type": "visit"}),
                ev(6, "visit", "2026-06-03T12:00:00-04:00", "Noon there", "", {"type": "visit"}), ev(7, "visit", "2026-06-04T12:01:00", "After noon", "", {"type": "visit"}),
                xr(8, "2026-06-05T12:00:00", "XR", collected="2026-06-05T12:00:00")]
        pid = profile("Rosa (fictional)", of(*of_))
        when = lambda title: [said(r := opened(pid, title), "Admitted"), said(r, "Discharged"), r["at"], r["day"], r["end"]]   # noqa: E731
        self.assertEqual(when("Hospital stay · Willowbrook"), [["2026-03-08"], ["2026-03-11"], None, "2026-03-08", "2026-03-11"])
        self.assertEqual(when("Hospital stay"), [["2026-04-08T21:15"], ["2026-04-11"], "2026-04-08T21:15", "2026-04-08", "2026-04-11"])
        self.assertEqual(when("Late"), [["2026-05-08"], ["2026-05-11T23:59"], None, "2026-05-08", "2026-05-11"])
        self.assertEqual([opened(pid, t)["at"] for t in ("Noon", "Midnight", "Noon there", "After noon", "XR")], [None, None, "2026-06-03T12:00", "2026-06-04T12:01", None])
        self.assertEqual(said(opened(pid, "XR"), "Collected"), ["2026-06-05"])

    def test_an_addendum_as_text(self):
        for kept, wanted in (('{\n "text": "Compared with no prior study."\n}', "Compared with no prior study."), ('"Compared."', "Compared."), ("Compared {twice}.", "Compared {twice}."), ("12", "12"),
                             ('{"date": "Feb 15", "body": {"contentAsString": "One.", "contentAsHtml": "<p>One.</p>"}, "n": 1}', "Feb 15\nOne."), ('{"contentAsHtml": "<p>Two.</p>"}', "Two."),
                             ('[{"text": "One."}, {"text": "Two."}]', "One.\nTwo."), ("[" * 100_000, "[" * 100_000), ("{}", None), ('{"text": "{"}', "{")):
            rec = opened(profile("Rosa (fictional)", of(xr(1, "2026-02-14T11:20:00", "XR", report=[["addendum", kept, 0]]))), "XR")
            self.assertEqual(said(rec, "Addendum"), [wanted] if wanted else [], kept[:40])

    def test_no_start_and_no_end_written_as_a_day(self):
        """The first and the last day there is, where a record has none: neither is said."""
        pid = profile("Undated", {"events": [{"id": 1, "t": "2026-03-05", "k": "med", "title": "Endnone", "sub": ""}, {"id": 2, "t": "2026-03-06", "end": "9999-12-31", "k": "stay", "title": "A stay", "sub": ""},
                                             {"id": 3, "t": "0001-01-01", "k": "med", "title": "Startnone", "sub": ""}],
                                  "details": {"1": {"type": "med", "end": "9999-12-31"}, "2": {"type": "stay", "discharge": True}, "3": {"type": "med", "end": "2026-01-02"}}})
        end, stay, start = (opened(pid, t) for t in ("Endnone", "A stay", "Startnone"))
        self.assertEqual((said(end, "Listed since"), said(end, "Stopped"), said(start, "Listed since"), said(start, "Stopped")), (["2026-03-05"], [], [], ["2026-01-02"]))
        self.assertEqual((said(stay, "Admitted"), said(stay, "Discharged"), stay["end"]), (["2026-03-06"], [], None))

    def test_only_what_is_listed(self):
        other = made_up()
        by = {(e["k"], e["title"]): e["id"] for e in json.loads(records.page(DB, self.pid)[0])["events"]}
        for i in (by["claim", "Office visit"], by["labitem", "GLUCOSE"], 0, -1, 10 ** 30, one(other, "Office visit")["id"]):
            self.assertEqual(inside("GET", f"/api/profiles/{self.pid}/phone/records/{i}").status_code, 404, i)
        with self.assertLogs(pm.main.audit):   # a profile that isn't theirs is an event, as on a server
            self.assertEqual(inside("GET", "/api/profiles/99999/phone/timeline").status_code, 404)

    def test_every_record_of_ten_years_opens(self):
        pid, labels = ten_years(), set()
        for r in every(pid)[::5]:
            got = pt.record(DB, pid, UID, r["id"])
            self.assertEqual((got["title"], got["day"], got["kind"]), (r["title"], r["day"], r["kind"]))
            labels |= {x["label"] for x in got["lines"]}
        self.assertLessEqual({"Provider", "Collected", "Impression", "Letter", "Results"}, labels)

    def test_a_crafted_file_stops_nothing(self):
        """Records as an export may bring them, with anything in any place: every other record is still there."""
        odd = [None, True, -1, 10 ** 400, 1e308, "", " ", "x", "<", "<!", "<a href=", "9" * 400, [], {}, [1], [[]], {"a": 1}, "\ud800", "0000-01-01", "9999-12-31T23:59:59-12:00"]
        rnd = random.Random(5)
        cfg = {"units": {"lab": "si"}, "labNicknames": {}, "ranges": {"overrides": []}}
        base = json.dumps({**CLINIC, "imports": {}})
        for _ in range(1500):
            data = json.loads(base)
            for e in data["events"]:
                e["imp"] = 1
            for _ in range(rnd.randint(1, 4)):
                where = rnd.choice([*data["events"][:-2], *[d for d in data["details"].values() if isinstance(d, dict)], *data["labs"]])
                key = rnd.choice([k for k in where if k not in ("id", "type", "imp")])   # (an import's id is the engine's own)
                where[key] = rnd.choice(odd)
            for s in data["labs"]:
                if rnd.random() < .2 and isinstance(s.get("pts"), list) and s["pts"] and isinstance(s["pts"][0], list) and s["pts"][0]:
                    s["pts"][0][rnd.randrange(len(s["pts"][0]))] = rnd.choice(odd)
            data["labs"] = [{**labmap.series_body(s), "pts": pt._list(s.get("pts"))} for s in data["labs"]]   # (as they're stored and read)
            times = pt._Times(zoneinfo.ZoneInfo("Asia/Tokyo"))
            ids = [[[s["name"], "", "", ""]] for s in data["labs"]]
            got = pt._Ready(data, cfg, times, series._make(data, cfg, frozenset(), times, ids))
            self.assertIn("Visit", [r["title"] for r in got.rows])
            for r in got.rows:
                got.under(r)
                records._dumps(pt._fitted(pt._said(got, got.events[r["id"]], pt._dict(data["details"].get(str(r["id"]))), data["details"])))


class Corrections(unittest.TestCase):
    def setUp(self):
        seen_as()
        self.pid = made_up()
        self.path = f"/api/profiles/{self.pid}"

    def edit(self, record, **body):
        r = inside("POST", f"{self.path}/edits", {"event": one(self.pid, record)["id"], **body})
        self.assertEqual((r.status_code, set(r.json())), (201, {"id"}), "the reply alone, not the records")
        self.assertTrue(r.headers["x-records-rev"])
        return r.json()["id"]

    def undo(self, eid):
        r = inside("DELETE", f"{self.path}/edits/{eid}")
        self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "n": 1}))
        self.assertEqual(inside("DELETE", f"{self.path}/edits/{eid}").status_code, 404, "undone once")

    def test_rename_date_and_hide_each_undone(self):
        was = every(self.pid)
        a = self.edit("Office visit", action="rename", title="Yearly check-up")
        r = opened(self.pid, "Yearly check-up")
        self.assertEqual((r["edits"], r["can"]), ([{"id": a, "said": "Renamed “Office visit” to “Yearly check-up”", "n": 1}], ["rename", "date", "hide"]))
        self.assertEqual([x["title"] for x in every(self.pid, q="yearly")], ["Yearly check-up"])
        self.undo(a)
        b = self.edit("Office visit", action="date", t="2026-06-05")
        r = opened(self.pid, "Office visit")
        self.assertEqual((r["day"], r["edits"]), ("2026-06-05", [{"id": b, "said": "Date of “Office visit” changed", "n": 1, "from": "2026-03-02T09:00", "to": "2026-06-05T09:00"}]),
                         "a day alone keeps the record's time")
        self.assertEqual(every(self.pid)[0]["title"], "Office visit")
        self.undo(b)
        c = self.edit("4 lab results", action="hide")
        self.assertNotIn("4 lab results", [x["title"] for x in every(self.pid)])
        self.undo(c)
        self.assertEqual(every(self.pid), was)

    def test_a_day_alone_keeps_the_records_own_time(self):
        for title, t, at, day in (("1 lab result", "2026-05-20", "2026-05-20T00:30", "2026-05-20"),   # 23:30 five hours behind UTC: 00:30 on their clock
                                  ("1 lab result", "2026-05-21", "2026-05-21T00:30", "2026-05-21"),
                                  ("Office visit", "2026-05-20T07:05", "2026-05-20T07:05", "2026-05-20"), ("Office visit", " 2026-05-21 ", "2026-05-21T07:05", "2026-05-21"),
                                  ("After-visit letter", "2026-05-20", None, "2026-05-20"), ("After-visit letter", "2026-05-21", None, "2026-05-21")):
            self.edit(title, action="date", t=t)
            r = opened(self.pid, title)
            self.assertEqual((r["at"], r["day"], r["edits"][-1]["to"]), (at, day, at or day), (title, t))
        fill = next(r for r in every(self.pid, kind="med") if r["day"] == "2026-03-06")
        self.assertEqual(inside("POST", f"{self.path}/edits", {"event": fill["id"], "action": "date", "t": "2026-03-09"}).status_code, 201)
        self.assertEqual(said(inside("GET", f"{self.path}/phone/records/{fill['id']}").json(), "Filled"), ["2026-03-09"], "no time made up")
        for t in ("2026-02-30", "2026-13-01", "soon", ""):
            r = inside("POST", f"{self.path}/edits", {"event": one(self.pid, "Visit")["id"], "action": "date", "t": t})
            self.assertEqual(r.status_code, 400, t)

    def test_an_undo_says_how_many_it_takes_back(self):
        """Corrections made at once on a server, as a file from there brings them: undone together."""
        pid = profile("Batch", of(*(ev(i, "visit", f"2026-03-0{i}", "Office visit") for i in range(1, 4)), ev(4, "visit", "2026-03-09", "Other")))
        ids = [r["id"] for r in every(pid) if r["title"] == "Office visit"]
        with dbm.transaction(DB):
            edits.add_batch(DB, pid, UID, "rename", ids[0], also=ids[1:], title="Check-up")
            edits.add_batch(DB, pid, UID, "kind", one(pid, "Other")["id"], k="contact", rule=True)
        for title, n in (("Check-up", 3), ("Other", 2)):
            x = opened(pid, title)["edits"][0]
            self.assertEqual(x["n"], n, title)
            r = inside("DELETE", f"/api/profiles/{pid}/edits/{x['id']}")
            self.assertEqual((r.status_code, r.json()), (200, {"ok": True, "n": n}))
        self.assertEqual([r["title"] for r in every(pid)], ["Other", *["Office visit"] * 3])

    def test_the_same_result_or_not_each_undone(self):
        r = opened(self.pid, "4 lab results")
        self.assertIn("same", r["can"])
        x, = [x for x in r["possible"] if x["said"].startswith("Hemoglobin")]
        got_label, = said(r, "Source")
        self.assertEqual((x["said"], x["day"]), ("Hemoglobin 11.4 g/dL. Possibly the same result as Hemoglobin 114 g/L, in: " + got_label, "2026-03-02"))
        for same in (True, False):
            got = inside("POST", f"{self.path}/same", {"ref": x["ref"], "same": same})
            self.assertEqual((got.status_code, set(got.json())), (201, {"id"}))
            now = opened(self.pid, "4 lab results")
            self.assertNotIn(x["ref"], [y["ref"] for y in now["possible"]])
            self.assertEqual([(y["id"], y["said"]) for y in now["same"]], [(got.json()["id"], "Hemoglobin. Also in: " + got_label)] if same else [])
            self.assertEqual(inside("POST", f"{self.path}/same", {"ref": x["ref"], "same": same}).status_code, 409, "said once")
            r = inside("DELETE", f"{self.path}/same/{got.json()['id']}")
            self.assertEqual((r.status_code, r.json()), (200, {"ok": True}))
            self.assertIn(x["ref"], [y["ref"] for y in opened(self.pid, "4 lab results")["possible"]])

    def test_whatever_a_record_offers_is_answered(self):
        """Each word of "can", of every record, by its address, and its taking back."""
        met = set()
        for row in every(self.pid):
            r = inside("GET", f"{self.path}/phone/records/{row['id']}").json()
            for word in r["can"]:
                asks = {"rename": ("edits", {"title": "Another name"}), "date": ("edits", {"t": "2026-05-20"}), "hide": ("edits", {}), "same": ("same", None)}
                with self.subTest(row["title"], can=word):
                    path, more = asks[word]
                    sent = {"ref": r["possible"][0]["ref"], "same": True} if word == "same" else {"event": row["id"], "action": word, **more}
                    got = inside("POST", f"{self.path}/{path}", sent)
                    self.assertEqual(got.status_code, 201, got.body)
                    self.assertEqual(inside("DELETE", f"{self.path}/{path}/{got.json()['id']}").status_code, 200)
                    met.add(word)
        self.assertEqual(met, {"rename", "date", "hide", "same"})

    def test_nothing_else_of_those_routes(self):
        i, other = one(self.pid, "Office visit")["id"], one(self.pid, "Visit")["id"]
        n = DB.execute("SELECT COUNT(*) FROM edits").fetchone()[0]
        for body in ({"action": "merge", "other": other}, {"action": "kind", "k": "letter"}, {"action": "kind", "k": "letter", "rule": True}, {"action": "not_stay"},
                     {"action": "rename", "title": "X", "also": [other]}):
            r = inside("POST", f"{self.path}/edits", {"event": i, **body})
            self.assertEqual((r.status_code, r.json()), (404, NOT_FOUND), body)
        for method, path in (("GET", "/edits"), ("GET", f"/edits/similar?event={i}"), ("POST", "/edits/result-day")):
            r = inside(method, self.path + path, {"day": "2026-01-01"} if method == "POST" else None)
            self.assertEqual((r.status_code, r.json()), (404, NOT_FOUND), path)
        self.assertEqual(DB.execute("SELECT COUNT(*) FROM edits").fetchone()[0], n)

    def test_another_profiles_record_or_edit(self):
        eid = self.edit("Office visit", action="rename", title="Mine")
        other = made_up()
        self.assertEqual(inside("DELETE", f"/api/profiles/{other}/edits/{eid}").status_code, 404)
        r = inside("POST", f"/api/profiles/{other}/edits", {"event": one(self.pid, "Mine")["id"], "action": "hide"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(one(self.pid, "Mine")["title"], "Mine")


if __name__ == "__main__":
    unittest.main(verbosity=2)
