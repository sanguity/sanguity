#!/usr/bin/env python3
"""The phone app's Labs and a lab's page (server/phone_labs.py, server/routes_phone_labs.py), against the web page's own
code run in node on the same records at the same moment: renderLatest with its rows' changes, ages and words, grouped and
ordered as Labs' Latest has them; a lab's chart (its period, bands, value axis and time ticks), its words and results, and
which explanation is its. For every made-up sample, ten years of records and test_series' records with a case for each
rule, in their units and zones.

Then: what's new and looked at; results dated ahead, in words alone or later than the numbers, with no range; two rows
with one key; a chart thinned to what it can show, its bands and flags saying the same; names in the page's order; what's
refused; how big an answer is. Fictional data only.

  python3 tests/test_phone_labs.py
"""
import datetime, itertools, json, logging, os, random, re, shutil, unittest, zoneinfo
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its records and its way into the page's code; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

import make_samples   # noqa: E402
from pagejs import page_js   # noqa: E402
from server import clock, db as dbm, explanations, importers, lab_pages, latest_seen, phone, phone_labs, records, series, settings   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, lab, profile, bring, put = mode.inside, made.lab, made.profile, made.bring, made.put
NOW = "2026-11-20T17:00:00+00:00"   # a few days after the ten years end
FLAG = {"▲": "high", "▼": "low", "◆": "flagged"}


def setUpModule():
    mode.setUpModule()
    made.DB = dbm.connect()
    made.UID = phone.person_id(made.DB)
    clock.start(NOW)


def tearDownModule():
    clock.start(None)
    made.DB.close()
    shutil.rmtree(made.TMP, True)
    mode.tearDownModule()


# ---------------------------------------------------------------- the page

READ = r"""applyUnitsToRows = () => {};
var NODES = {}, FLAGGED = false, SHOW = "all", PROFILE = null, ltAway = false, ltLooked = false, ltSaid = "", ltN = 0, MILESTONES = [], EV = [];
var node = () => ({kids: [], textContent: "", hidden: false, parentElement: null, replaceChildren(...k) { this.kids = k; }, querySelectorAll: () => []});
$ = q => NODES[q] ||= node();
var ltShowing = () => false, ltShow = () => SHOW, ltFilters = () => ({q: "", flagged: FLAGGED}), ltPeriod = () => "on file", filterLine = () => {}, ltReset = null,
  explainPanelButton = () => null, ltDay = () => [], fmtDT = fmtD, msSay = () => "";
var ltRow = ({s, pts, last}, id, newIn) => { const c = ltChange(pts, last), a = ltAge(last[0].ts);
  return {id, name: nice(s.name), last: last.map(p => value(s, p)), chg: c.prev ? [c.words, isoDay(c.prev.ts)] : [null, null], age: (a.old ? "last taken " : "") + a.words, old: a.old, isNew: newIn === null || newIn.some(ltIsNew)}; };
const value = (s, p) => ({said: p[5] || fmtNum(p[1]), unit: s.unit ?? "", flag: FLAG_OF(p[4])?.word ?? null, range: refWords(p) ? "Range " + refWords(p) : null, day: isoDay(p.ts), orig: ucOrig(s, p) ? "Reported " + ucOrig(s, p) : null});
const flat = x => Array.isArray(x) ? x.flatMap(flat) : x == null ? [] : [x], deep = x => flat(x).flatMap(y => y.tag ? [y, ...deep(y.kids)] : [y]);
function listed(show, flagged) {
  SHOW = show; FLAGGED = flagged; NODES = {}; renderLatest();
  const groups = [];
  for (const x of deep($("#ltRows").kids)) if (x.tag === "h3") groups.push({name: x.attrs.text, rows: []}); else if (x.name && x.last) { if (!groups.length) groups.push({name: null, rows: []}); groups.at(-1).rows.push(x); }
  const words = deep($("#ltWordsBox").kids).filter(x => x.tag === "li").map(x => { const by = c => deep(x.kids).find(y => y.attrs?.class?.split(" ")[0] === c)?.attrs.text;
    const [day, ...before] = by("s").split(" (");
    return [by("n"), by("v"), by("st")?.[0] ?? null, day, before.length ? before.join(" (").slice(0, -1) : null]; });
  return {groups, words, find: $("#ltFind").textContent || null, n: +(/(\d+) labs?/.exec($("#ltQn").textContent)?.[1] ?? 0)};
}
function chart(s, span, own) {
  // (the phone's one lab: All is its own results' time; a span of years ends as the web page's, after the latest lab of all)
  [state.min, state.max] = span === "all" ? [own[0].ts, own.at(-1).ts] : ALL; state.last = state.max; setPeriod(span);
  const pts = own.filter(p => p.ts >= state.from && p.ts <= state.to), out = {from: state.from, to: state.to, n: pts.length};
  if (!pts.length) return out;
  const steps = rangeSteps(pts, state.from, state.to), [lo, hi] = axis(s, pts, steps);
  const ticks = CK_STEPS.map(([n, u]) => (state.to - state.from) / DAY / (n * CK_DAYS[u]) > 40 ? null : ckStepTicks(state.from, state.to, n, u)).find(t => t && t.length <= 5);
  return {...out, steps: steps.map(st => [st.a, st.b, st.lo, st.hi, "Range " + st.key + (st.rs === "settings" ? " (range from settings)" : "")]), lo, hi, levels: niceTicks(lo, hi, 5).map(v => [v, ckNum(v)]),
    ticks: ticks.map(k => [k.t, isoDay(k.t)]), marks: MILESTONES.map(m => [dayTs(m.date), m.date, m.label]).filter(([t]) => t >= state.from && t <= state.to), says: labSays(s, pts), ahead: pts.some(p => isoDay(p.ts) > zToday())};
}
var ALL;
function shown(run) {
  Date.now = () => run.now; useDates(run.zone, "ymd"); CFG = run.cfg; ltSeen = run.seen && {seen: run.seen.seen, new: new Set(run.seen.new)};
  MILESTONES = CFG.milestones || [];
  const data = JSON.parse(PAGES[run.page]);
  for (const s of data.labs) s.n ??= s.pts.length;   // (every importer counts them; made-up labs may not)
  storeRecords(data);
  for (const s of SERIES) s.pts = s.pts.filter(p => isFinite(p.ts)).sort((a, b) => a.ts - b.ts);   // (oldest first, as here; a time it can't read is in no view)
  const today = dayTs(zToday()) + DAY - 1, labs = SERIES.filter(s => !s.watch && (s.pts.some(p => isFinite(p.ts)) || (s.txt || []).some(x => isFinite(zParse(x[0])) && String(x[1] ?? "").trim())));
  ALL = [0, Math.max(...labs.flatMap(s => s.pts.map(p => Math.min(p.ts, today))))];
  // (up to the end of today: what's dated after it is never a latest here, as in the page's default period)
  state.from = -Infinity; state.to = zFromWall(Date.parse(zToday() + "T23:59:59.999Z"));
  const out = {};
  for (const [k, show, flagged] of [["all", "all", false], ["outside", "all", true], ["since", "new", false]]) out[k] = listed(show, flagged);
  out.labs = labs.map(s => { const own = s.pts.filter(p => isFinite(p.ts) && typeof p[1] === "number");
    return {name: nice(s.name), charts: own.length ? run.spans.map(x => chart(s, x, own)) : null, about: explainLab(s.name), page: testPage(s.name),
      results: [...s.pts].reverse().slice(0, 50).map(p => value(s, p)), rec: labBeside(s)}; });
  return out;
}
const labBeside = s => !looseSame(nice(s.name), s.name) ? "In the records: " + s.name : null;   // (lab-panel.js)
"""



def seen_as(units="reported", zone="America/New_York"):
    """In these units and this zone, days as the runs of the page's code write them."""
    made.seen_as(units, zone)
    put(dates__format="ymd")


def page_code():
    taken, path = made.taken, os.path.join(made.TMP, "labs-page.js")
    axis = re.search(r"^  const vals = .*?(?=^  const y = ckScale)", made.js("trends.js"), re.S | re.M).group(0)
    one = lambda f, *names: "".join(taken(f, rf"^const {n} = [^\n]*") for n in names)   # noqa: E731
    whole = lambda f, *names: "".join(taken(f, rf"^function {n}\(.*?^\}}") for n in names)   # noqa: E731
    with open(path, "w", encoding="utf-8") as f:
        f.write(whole("store.js", "storeRecords") + one("core.js", "nice", "msKey", "PRESET_DAYS", "isYearKey", "allSpan", "isMsKey", "msOf", "primaryMs") + "let lastPeriod;\n"
                + whole("core.js", "setPeriod")
                + one("chartkit.js", "ckFirst", "ckAt", "ckEach", "ckOne", "ckLast", "ckNum", "CK_STEPS", "CK_DAYS") + whole("chartkit.js", "ckStepTicks")
                + taken("chartkit.js", r"^function niceTicks[^\n]*") + whole("trends.js", "readText", "labSays") + one("trends.js", "byFrequency")
                + whole("latest.js", "ltAge", "ltChange", "renderLatest") + one("latest.js", "ltIsNew", "ltMatch", "ltFlagged") + one("overview.js", "ovTodayEnd", "ovUpToday", "ovAheadSaid")
                + one("lab-ledger.js", "labDec", "labChgAmt", "labChgWords", "labSure", "labHasRange", "flaggedBeforeSaid") + whole("lab-ledger.js", "labsOutWords", "flaggedBeforeWords")
                + "function axis(s, pts, steps0) {\n" + axis + "  return [lo, hi];\n}\n" + READ)
    return [*made.FILES, "explain.js", path]


def on_the_page(pages, runs):
    path = os.path.join(made.TMP, "labs-given.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)}; EXPLAIN = {json.dumps(explanations.index())}; TEST_PAGES = {json.dumps(lab_pages.index())};")
    return page_js("RUNS.map(shown)", [*page_code(), path], made.AROUND)


def as_page(v):
    return {"said": v["said"], "unit": v["unit"], "flag": v["flag_said"], "range": v["range_said"], "day": v["day"], "orig": v["reported_said"] and v["reported_said"].replace(", range ", ", ref ")}


def labs(pid, show="all", after=0):
    return phone_labs.labs(made.DB, pid, made.UID, show, after)


def one(pid, key, span="", **kw):
    return phone_labs.lab(made.DB, pid, made.UID, key, span, **kw)


def ready(pid):
    return series.ready(made.DB, pid, settings.local_now(made.DB, made.UID).date(), made.UID)


def today():
    return settings.local_now(made.DB, made.UID).date()


def reported(name, labs_, flagged=(), judged=()):
    """A profile whose reports printed the first words of each of its labs: flagged for those named so, with no report's row for those in
    judged, so it can't be told, and with no flag for the rest."""
    events, details = [], {}
    for x in labs_:
        for at, said in [] if x["name"] in judged else (x.get("txt") or [])[:1]:
            n = len(events) + 1
            events.append({"id": n, "t": at, "k": "labitem", "title": x["name"]})
            mark = x["name"] in flagged
            details[str(n)] = {"type": "result", "rows": [[x["name"], said, "", "Not detected" if mark else "", "A" if mark else None]]}
    return profile(name, {"events": events, "details": details, "labs": labs_})


# Labs' sentences over one lab
HIGH, FINE = "The one lab is outside its reference range at its latest result", "The one lab isn't outside its reference range at its latest result"
MARKED, NONE = "The one lab is outside its reference range or flagged by its report at its latest result", "No number is outside its reference range"
BARE = "The one lab has no reference range at its latest result"
LATEST, UNJUDGED = f"{NONE} at its latest result", "1 result is in words."   # (LATEST: where another of its numbers is outside)
NOT_LATEST = "No lab's latest number is outside its reference range"


def unmarked(text):
    """What the web page says of a flagged number, as the phone has it: "12 mg/L ▲ High on Nov 10" is "12 mg/L, high, on Nov 10"."""
    text = re.sub(r" [▲▼◆] (High|Low|Flagged)( on )?", lambda m: f", {m[1].lower()}{',' + m[2] if m[2] else ''}", text)
    return re.sub("^before it", "Before it", text)


def phoned(text):
    """A sentence of the web page's as the phone has it: the labs whose results are in words are counted, not named; changes are in words."""
    def count(m):
        n = sum(int(x[1].replace(",", "")) if (x := re.fullmatch(r"([\d,]+) more", name)) else 1 for name in re.split(", | and (?=[\\d,]+ more$)", m[2]))
        return f"{m[1]}{n} result{' is' if n == 1 else 's are'} in words"
    text = re.sub(r"(^|; )([^;]*?): given in words, not judged here", count, text)
    text = re.sub("^No result given in numbers is", "No number is", text).replace("latest result given in numbers is flagged", "latest result in numbers is flagged")
    return unmarked(text).replace("dated ahead of today", "dated after today").replace("results dated ahead", "results dated after today")


def arrows(chg):
    said = chg[0] and chg[0].replace("↑", "Up").replace("↓", "Down")
    return [said and said[0].upper() + said[1:], chg[1]]


def loose(text):
    """Without whether it's said that a number is a lab's latest, which the phone leaves out where no other of its numbers is outside."""
    return text and re.sub(r"^No (new )?number is outside its reference range( at its latest( new)? result)?", "No number is outside its reference range", text)


def before(value, day, name="Virus (fictional)"):
    """A High number before a latest result in words."""
    return f"; {name}: latest given in words, before it {value} mg/L, high, on 2026-05-{day:02d}"


# a day's results of every kind, each lab's written "high 08, flagged": a High at 08:00 and words their report flagged, dated by the
# day alone; "bare 18 -1": a number with no range, the day before
NUMBERS = {"in": 5, "high": 15, "low": 1, "bare": 6}   # (of a range of 3 to 10)
WORDS = {"flagged": "Detected", "unjudged": "Hemolyzed", "plain": "Negative"}


def parsed(one_):
    """(its kind, its hour or None, how many days from 10 May 2026)"""
    kind, *at = one_.split()
    return kind, next((int(x) for x in at if x[0] != "-"), None), next((int(x) for x in at if x[0] == "-"), 0)


def said_of(one_):
    """Its value, no other's of its lab."""
    kind, hour, off = parsed(one_)
    return f"{NUMBERS[kind]}.{hour or 0:02d}{-off or ''}" if kind in NUMBERS else f"{WORDS[kind]} {'that day' if hour is None else hour}{'' if not off else ' before'}"


def days(name, labs_):
    """A profile of one day's results: {a lab's name: its results}."""
    events, details, out = [], {}, []
    for lab_, results in labs_.items():
        pts, txt = [], []
        for x in results.split(", "):
            kind, hour, off = parsed(x)
            at, said = f"2026-05-{10 + off:02d}" + (f"T{hour:02d}:00:00" if hour is not None else ""), said_of(x)
            if kind in NUMBERS:
                pts.append([at, float(said), *((None, None) if kind == "bare" else (3, 10)), "", said])
                continue
            txt.append([at, said])
            if kind != "unjudged":   # (else no report's row for it, so it can't be told)
                n = len(events) + 1
                events.append({"id": n, "t": at, "k": "labitem", "title": lab_})
                details[str(n)] = {"type": "result", "rows": [[lab_, said, "", "Not detected" if kind == "flagged" else "", "A" if kind == "flagged" else None]]}
        out.append(lab(lab_, "mg/L", pts, txt=txt))
    return profile(name, {"events": events, "details": details, "labs": out})


def rows(got):
    return [r for g in got["groups"] for r in g["labs"]]


def whole(pid, show="all"):
    """Every page of the list as one."""
    got = labs(pid, show)
    while got["next"]:
        more = labs(pid, show, got["next"])
        for g in more["groups"]:
            if got["groups"][-1]["name"] == g["name"]:
                got["groups"][-1]["labs"] += g["labs"]
            else:
                got["groups"].append(g)
        got["next"] = more["next"]
    return got


class Same(unittest.TestCase):
    maxDiff = 3000

    def agrees(self, pids, ways=made.WAYS, spans=("1y", "2y", "all")):
        pages, runs, mine = [], [], []
        for name, pid in pids.items():
            pages.append(records.page(made.DB, pid)[0].decode())
            for way in ways:
                seen_as(*way)
                runs.append({"page": len(pages) - 1, "zone": way[1], "cfg": settings.merged(made.DB, pid, made.UID), "now": int(clock.time() * 1000),
                             "seen": latest_seen.state(made.DB, made.UID, pid), "spans": spans})
                ss = ready(pid)
                charts = [[phone_labs._chart(ss, s, x, settings.local_now(made.DB, made.UID).date(), series.zone(made.DB, made.UID),
                                             runs[-1]["cfg"].get("milestones"))[1] for x in spans] for s in ss]
                mine.append(((name, way), {k: whole(pid, k) for k in phone_labs.SHOWS}, ss, charts, [phone_labs._about(ss, s) for s in ss]))
        n = 0
        for (at, lists, ss, charts, abouts), page in zip(mine, on_the_page(pages, runs), strict=True):
            for k in phone_labs.SHOWS:
                self.same_list(lists[k], page[k], (at, k), self.ahead(ss, k == "since"))
                seen_as(*at[1])
                self.assertEqual(phone_labs.labs_said(ss, series.zone(made.DB, made.UID), today(), phone_labs._on(made.DB, made.UID), k == "since"), lists[k]["said"], (at, k))
                n += len(rows(lists[k]))
            self.assertEqual(lists["all"]["counts"]["all"] - len(self.ahead(ss)), page["all"]["n"], at)
            self.assertEqual(lists["all"]["counts"]["since"] - len(self.ahead(ss, True)), page["since"]["n"], at)
            self.assertEqual([s.name for s in ss], [x["name"] for x in page["labs"]], at)
            for s, own, about, x in zip(ss, charts, abouts, page["labs"], strict=True):
                self.assertEqual(about[0] and [about[0]["said"], about[0]["why"], about[0]["source"].startswith(x["about"]["credit"] + ". ")],
                                 x["about"] and [x["about"]["measures"], x["about"]["why"], True], (at, s.name))
                self.assertEqual(about[1], x["page"], (at, s.name))
                self.assertEqual([as_page(phone_labs._value(s, p, today())) for p in s.points[::-1][:50]], x["results"], (at, s.name))
                for span, a, b in zip(spans, own, x["charts"] or [None] * len(spans), strict=True):
                    self.same_chart(a, b, (at, s.name, span))
        return n

    def agrees_but(self, pids, unlike, zone="America/New_York", word_for_word=()):
        """Each profile of one lab as the page has it, but for the cases named in unlike, where ours leads with, lists or names something else on
        purpose: {case: (what the page lists, its rows' values and then its words, its sentence)}, each the page's own answer over every lab, in
        the phone's words (phoned). word_for_word: those whose list and sentence are that very answer, but not agrees()'s of it, which leaves out a lab whose latest by time
        is words not flagged, or whose chart's words claim an order here that isn't known."""
        self.assertLessEqual({*unlike, *word_for_word}, set(pids))
        self.agrees({str(k): pid for k, pid in pids.items() if k not in unlike and k not in word_for_word}, [("reported", zone)], ("2y",))
        seen_as(zone=zone)
        named = [*unlike, *word_for_word]
        page = on_the_page([records.page(made.DB, pids[k])[0].decode() for k in named], [
            {"page": n, "zone": zone, "cfg": settings.merged(made.DB, pids[k], made.UID), "now": int(clock.time() * 1000),
             "seen": latest_seen.state(made.DB, made.UID, pids[k]), "spans": []} for n, k in enumerate(named)])
        for k, x in zip(named, page, strict=True):
            x, got = x["all"], labs(pids[k])
            theirs = [v["said"] for g in x["groups"] for r in g["rows"] for v in r["last"]] + [w[1] for w in x["words"]], loose(phoned(x["find"]))
            ours = [v["said"] for r in rows(got) for v in (r["value"], *r["also"])], loose(got["said"])
            if k in unlike:
                self.assertEqual(theirs, (unlike[k][0], loose(unlike[k][1])), k)
                self.assertNotEqual(ours, theirs, k)
            else:
                self.assertEqual(ours, theirs, k)

    def ahead(self, ss, since=False):
        """The keys of the labs whose (new) results are all dated after today, which the page's period leaves out."""
        days = {s.key: [p.day for p in (*s.points, *s.texts) if p.new or not since] for s in ss}
        return {k for k, ds in days.items() if ds and min(ds) > today().isoformat()}

    def same_list(self, got, page, at, ahead):
        got = {**got, "groups": [{**g, "labs": [r for r in g["labs"] if r["key"] not in ahead]} for g in got["groups"]]}
        got["groups"] = [g for g in got["groups"] if g["labs"]]
        groups = [g for g in got["groups"] if g["name"] != phone_labs.IN_WORDS]
        self.assertEqual([g["name"] for g in groups], [g["name"] for g in page["groups"]], at)
        for g, h in zip(groups, page["groups"], strict=True):
            for a, b in zip(g["labs"], h["rows"], strict=True):
                self.assertEqual({"name": a["name"], "last": [as_page(v) for v in (a["value"], *a["also"])], "chg": [a["change_said"], a["change_since"]],
                                  "age": a["age_said"], "old": a["old"], "isNew": a["new"]}, {k: arrows(v) if k == "chg" else phoned(v) if k == "age" else v for k, v in b.items() if k != "id"}, at)
        words = [r for g in got["groups"] if g["name"] == phone_labs.IN_WORDS for r in g["labs"]]
        self.assertEqual([[r["name"], r["value"]["said"], r["value"]["flag"], r["value"]["day"], r["before_said"]] for r in words],
                         [[n, v, FLAG.get(f), d, before and unmarked(before)] for n, v, f, d, before in page["words"]], at)
        said = page["find"] and phoned(page["find"])
        if ahead:   # (the page's period ends today: it says nothing of those)
            said = said and said.replace("The one lab", "One lab")
            who = f"{len(ahead)} more" if said else f"{len(ahead)} labs" if len(ahead) > 1 else "The one lab"
            said = f"{said + ' ' if said else ''}{who} {'has' if len(ahead) == 1 else 'have'} only {'new ' if at[1] == 'since' else ''}results dated after today."
        self.assertEqual(loose(got["said"]), loose(said), at)
        ids = [r["id"] for r in rows(got)]
        self.assertEqual(len(set(ids)), len(ids), at)

    def same_chart(self, a, b, at):
        if a is None or b is None:
            return self.assertEqual(a, b, at)
        self.assertEqual((a["from"], a["to"]), (b["from"], b["to"]), at)
        if not b["n"]:
            return self.assertEqual((a["points"], a["said"]), ([], phone_labs.NONE_IN_SPAN), at)
        self.assertEqual(len(a["points"]), min(b["n"], len(a["points"]) if b["n"] > 200 else b["n"]), at)
        if len(b["steps"]) <= 200:
            self.assertEqual([[x[k] for k in ("from", "to", "low", "high", "said")] for x in a["bands"]], b["steps"], at)
        self.assertEqual((a["low"], a["high"]), (b["lo"], b["hi"]), at)
        self.assertEqual([[x["y"], x["said"]] for x in a["levels"]], b["levels"], at)
        self.assertEqual([[x["t"], x["day"]] for x in a["ticks"]], b["ticks"], at)
        self.assertEqual([[x["t"], x["day"], x["label"]] for x in a["marks"]], b["marks"], at)
        if b["ahead"]:   # (the page's words name one dated ahead as the latest: test_dated_ahead has ours)
            return
        says = re.sub(r" from \d{4}-\d\d-\d\d to \d{4}-\d\d-\d\d,", ",", b["says"]).replace(" Left and right arrow keys step through them.", "")
        says = re.sub(r"(?<=\S) (High|Low|Flagged)(?= \(|;|,)", lambda m: f", {m[1].lower()}", says)   # (a flag in the phone's form)
        self.assertEqual(re.sub(" +", " ", a["said"]), re.sub(" +(?=[ .,;])", "", says), at)


class Agrees(Same):
    def test_agrees_with_the_page_on_every_sample(self):
        pids = {}
        for imp, case, _ in make_samples.CASES:
            data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
            if data.get("labs"):
                pid = pids[f"{imp}/{case}"] = profile(case)
                bring(pid, data, fmt=imp)
                made.own_ranges(pid)
        self.assertGreater(len(pids), 12)
        self.assertGreater(self.agrees(pids), 300)

    def test_agrees_with_the_page_on_ten_years(self):
        pid = made.ten_years()
        put(pid, milestones=[{"date": "2025-06-01", "label": "Surgery (fictional)"}, {"date": "2019-02-03", "label": "Diagnosis (fictional)", "primary": True}])
        self.assertGreater(self.agrees({"ten years": pid}), 100)

    def test_agrees_with_the_page_on_every_rule(self):
        pid = made.made_up()
        latest_seen.leave(made.DB, made.UID, pid, 10**9)
        ahead = [lab("Copper", "ug/dL", [["2026-10-10T08:00:00", 80, 60, 120, "", "80"], ["2027-03-01T08:00:00", 130, 60, 120, "", "130"]], txt=[["2027-03-02T08:00:00", "Hemolyzed"]]),
                 # two results at one time, "<5", printed to other places, a text later than its numbers and flagged, one of each
                 lab("Ferritin", "ng/mL", [["2026-05-01T08:00:00", 30.25, 20, 200, "", "30.25"], ["2026-05-01T08:00:00", 12, 20, 200, "", "12"]]),
                 lab("Troponin (fictional)", "ng/mL", [["2026-05-01T08:00:00", .018, None, None, "", "0.018"], ["2026-05-02T08:00:00", .021, None, None, "", "0.021"]]),
                 lab("Urine marker (fictional)", "mg/L", [["2026-05-01T08:00:00", 5, None, None, "", "<5"], ["2026-05-02T08:00:00", 6, None, None, "", "6"]]),
                 lab("alpha (fictional)", "mg/L", [["2024-05-01T08:00:00", 5, None, None, "", "5"], ["2025-11-19T08:00:00", 5, None, None, "A", "5.0"]])]
        bring(pid, ahead)
        self.agrees({"made up": pid})
        seen_as()
        got = labs(pid)
        by = {r["name"]: r for r in rows(got)}
        self.assertEqual((by["Troponin (fictional)"]["change_said"], by["Urine marker (fictional)"]["change_said"]), ("Up 0.003", "Change not worked out"))
        self.assertEqual((by["alpha (fictional)"]["change_said"], by["alpha (fictional)"]["old"]), ("No change", True))
        self.assertEqual([v["said"] for v in (by["Ferritin"]["value"], *by["Ferritin"]["also"])], ["12", "30.25"], "both at that time, the flagged one first")
        copper = by["Copper"]
        self.assertEqual((copper["value"]["said"], copper["value"]["flag"], copper["value"]["ahead_said"], copper["change_said"]), ("80", None, None, None))
        self.assertEqual([p["day"] for p in one(pid, copper["key"], "1y")["chart"]["points"]], ["2026-10-10"], "a year ends today at the latest")
        self.assertEqual(len(one(pid, copper["key"], "all")["chart"]["points"]), 2)
        self.assertIn("; 3 of 18 came with no reference range.", got["said"])
        self.assertEqual([g["name"] for g in got["groups"]][-2:], ["Other", phone_labs.IN_WORDS])


class Labs(Same):
    def test_new_till_they_leave(self):
        """New since they last left Labs, through the web page's own marker and route."""
        seen_as()
        pid = profile("New", [lab("Zinc", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        ask = lambda show="all": inside("GET", f"/api/profiles/{pid}/phone/labs?show={show}").json()   # noqa: E731
        got = ask("since")
        self.assertEqual((got["counts"]["since"], got["groups"], got["none_said"], got["looked"]), (0, [], phone_labs.FIRST_LOOK, None))
        r = inside("PUT", f"/api/profiles/{pid}/latest/seen", {"import": got["newest"]})
        self.assertEqual(r.status_code, 200)
        got = ask("since")
        self.assertEqual((got["none_said"], got["looked"]), (phone_labs.NOTHING_NEW, NOW[:10]))
        bring(pid, [lab("Copper", "ug/dL", [["2025-01-10T08:00:00", 70, 60, 120, "", "70"]])])
        bring(pid, [lab("Zinc", "ug/dL", [["2025-01-10T08:00:00", 70, 60, 120, "", "70"]])])
        for _ in range(2):   # looking at them marks nothing
            got = ask("since")
            self.assertEqual([(x["name"], x["value"]["said"], x["new"]) for x in rows(got)], [("Zinc", "70", True), ("Copper", "70", True)])
        self.assertEqual([(x["name"], x["value"]["said"], x["new"]) for x in rows(ask())], [("Zinc", "80", True), ("Copper", "70", True)])
        self.agrees({"new": pid}, made.WAYS[:1])
        # one that comes while they look stays new: the marker goes to what the list had
        bring(pid, [lab("Iron", "ug/dL", [["2025-01-10T08:00:00", 70, 60, 120, "", "70"]])])
        inside("PUT", f"/api/profiles/{pid}/latest/seen", {"import": got["newest"]})
        self.assertEqual([x["name"] for x in rows(ask("since"))], ["Iron"])

    def test_results_in_words_are_counted_not_labs(self):
        seen_as()
        day = [["2026-01-10T08:00:00", "Growth seen"], ["2026-01-10T09:00:00", "No growth yet"]]
        pid = profile("Cultures", [lab("Culture (fictional)", "", [], txt=[["2025-01-10T08:00:00", "Earlier"], *day]), lab("Smear (fictional)", "", [], txt=day[:1])])
        self.assertEqual(labs(pid)["said"], "No number is outside its reference range; 3 results are in words.")

    def test_words_alone(self):
        seen_as()
        pid = profile("Words", [lab("HIV 1/2 Antibody", "", [], txt=[["2026-01-10T08:00:00", "Non-reactive"], ["2025-01-10T08:00:00", "Not detected. " * 400]])])
        got = labs(pid)
        r, = rows(got)
        self.assertEqual((r["value"]["said"], r["value"]["unit"], r["value"]["place"], r["value"]["note"], r["change_said"]),
                         ("Non-reactive", "", None, "Given in words, not judged here", None))
        self.assertEqual(got["said"], "No number is outside its reference range; 1 result is in words.")
        self.assertEqual(labs(pid, "outside")["none_said"], "No lab's latest result in numbers is flagged; 1 result is in words.")
        x = one(pid, r["key"])
        self.assertEqual((x["chart"], x["results"], x["value"]["said"], x["next"]), (None, [], "Non-reactive", None))
        self.assertEqual([t["value"]["day"] for t in x["texts"]], ["2026-01-10", "2025-01-10"])
        self.assertEqual(len(x["texts"][1]["value"]["said"]), 2000)
        self.assertTrue(x["texts"][1]["value"]["said"].endswith("…"))
        self.agrees({"words": pid})

    def test_no_records_and_no_labs(self):
        for pid in (profile("Empty"), profile("No labs", {"events": [{"id": 1, "t": "2026-01-10", "k": "visit", "title": "Visit"}], "details": {}, "labs": []})):
            got = labs(pid)
            self.assertEqual((got["groups"], got["said"], got["none_said"], got["next"]), ([], None, phone_labs.NO_LABS, None))
            self.assertIsNone(one(pid, "x"))

    def test_a_bound_its_range_cant_place(self):
        """"<60" against 15 to 60 may be in it or not: said, never counted as outside nor passed over; the page says the same."""
        seen_as()
        bound = lambda name, v, said, lo, hi, flag="": lab(name, "mg/L", [["2026-05-01T08:00:00", v, lo, hi, flag, said]])   # noqa: E731
        may = lambda n: f"; {n} given only as above or below a number may be in or out of {'its' if n == 1 else 'their'} range"   # noqa: E731
        first, second, fine, high = (bound("Marker A (fictional)", 60, "<60", 15, 60), bound("Marker B (fictional)", 60, ">60", 90, None),
                                     bound("Marker C (fictional)", 5, "<5", 0, 14), bound("Marker D (fictional)", 20, ">20", 0, 14, "H"))
        pids = {}
        for n, (labs_, said) in enumerate((([first], f"{FINE}{may(1)}."), ([first, second, fine], f"None of the 3 labs is outside its reference range at its latest result{may(2)}."),
                                           ([fine], f"{FINE}."), ([first, high], f"1 of 2 labs is outside its reference range at its latest result{may(1)}."))):
            with self.subTest(n):
                pids[str(n)] = pid = profile(f"Bounds {n}", labs_)
                self.assertEqual(labs(pid)["said"], said)
        self.agrees(pids)

    def test_no_reference_range(self):
        """Never said as if judged, in any mix with labs that have one, in words, flagged or dated ahead."""
        seen_as()
        day = "2026-05-10T08:00:00"
        bare = lambda n: lab(f"Bare {n} (fictional)", "mg/L", [[day, 5, None, None, "", "5"]])   # noqa: E731
        fine, high = lab("Fine (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]]), lab("High (fictional)", "mg/L", [[day, 15, 0, 10, "", "15"]])
        fine2, words = lab("Fine too (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]]), lab("Words", "", [], txt=[[day, "Seen"]])
        ahead = lab("Ahead (fictional)", "mg/L", [["2062-05-10T08:00:00", 15, 0, 10, "", "15"]])
        both = lab("Both (fictional)", "mg/L", [[day, 5, None, None, "", "5"]], txt=[["2026-06-10T08:00:00", "Seen"]])
        marked = lab("Marked (fictional)", "mg/L", [[day, 5, None, None, "H", "5"]])
        pids = {}
        at, not_judged = "at its latest result", UNJUDGED
        for labs_, said in (
                ([bare(1)], f"{BARE}."), ([bare(1), bare(2)], f"None of the 2 labs has a reference range {at}."),
                ([fine, bare(1), bare(2)], f"None of the 3 labs is outside its reference range {at}; 2 of 3 came with no reference range."),
                ([fine, fine2, bare(1)], f"None of the 3 labs is outside its reference range {at}; 1 of 3 came with no reference range."),
                ([high, bare(1), bare(2)], f"1 of 3 labs is outside its reference range {at}; 2 of 3 came with no reference range."),
                ([fine, bare(1), words], f"{NONE}; 1 of 3 came with no reference range; {not_judged}"),
                ([bare(1), words], f"{NONE}; 1 of 2 came with no reference range; {not_judged}"), ([both], f"{NONE}; {UNJUDGED}"),
                ([marked], f"The one lab is outside its reference range {at}."),
                ([ahead], "The one lab has only results dated after today."),
                ([fine, bare(1), ahead], f"None of the 2 labs is outside its reference range {at}; 1 of 2 came with no reference range. 1 more has only results dated after today.")):
            pid = profile("Bare", labs_)
            self.assertEqual(labs(pid)["said"], said)
            if ahead not in labs_:   # (alone, the page has no lab in its period)
                pids[str(len(pids))] = pid
        self.agrees(pids)
        got = labs(profile("Bare", [bare(1), bare(2)]), "outside")
        self.assertEqual((got["none_said"], got["counts"]["outside"]), ("No lab's latest result is flagged.", 0))
        pid = profile("Bare", [bare(1), fine, marked])
        notes = {s.name: one(pid, s.key)["value"]["note"] for s in ready(pid)}
        self.assertEqual(notes, {"Bare 1 (fictional)": "No reference range", "Fine (fictional)": None, "Marked (fictional)": None})

    def test_words_their_report_did_not_flag(self):
        """Counted among the labs, as on the page, and said so beside each; flagged ones stay counted as flagged."""
        seen_as()
        day, at = "2026-05-10T08:00:00", "at its latest result"
        fine, high = lab("Fine (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]]), lab("High (fictional)", "mg/L", [[day, 15, 0, 10, "", "15"]])
        bare = lab("Bare (fictional)", "mg/L", [[day, 5, None, None, "", "5"]])
        seen = lab("Seen (fictional)", "", [], txt=[[day, "Seen"]])
        both = lab("Both (fictional)", "mg/L", [[day, 5, None, None, "", "5"]], txt=[["2026-06-10T08:00:00", "Seen"]])
        later = lab("Number first (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]], txt=[["2026-06-10T08:00:00", "Negative"]])
        plain = lambda n: lab(f"Plain {n} (fictional)", "", [], txt=[[day, "Negative"]])   # noqa: E731
        none, not_judged = "None of the {} labs is outside its reference range at its latest result", UNJUDGED
        pids = {}
        for labs_, flagged, said in (
                ([plain(1)], (), f"{FINE}."), ([plain(1), plain(2)], (), f"{none.format(2)}."),
                ([fine, plain(1)], (), f"{none.format(2)}."),
                ([fine, plain(1), plain(2)], (), f"{none.format(3)}."),
                ([high, plain(1), bare], (), f"1 of 3 labs is outside its reference range {at}; 1 of 3 came with no reference range."),
                ([plain(1), bare], (), f"{none.format(2)}; 1 of 2 came with no reference range."),
                ([plain(1), seen], (), f"{NONE}; {not_judged}"),
                ([fine, later], (), f"{none.format(2)}."),
                ([fine, plain(1), plain(2)], ("Plain 1 (fictional)",),
                 f"1 of 3 labs is outside its reference range or flagged by its report {at}."),
                ([fine, both], (), f"{NONE}; {not_judged}"),
                ([fine, seen], (), f"{NONE}; {not_judged}")):
            pid = pids[str(len(pids))] = reported("Plain", labs_, flagged, judged=("Seen (fictional)", "Both (fictional)"))
            got = labs(pid)
            self.assertEqual((got["said"], got["counts"]["outside"]), (said, sum(x is high for x in labs_) + len(flagged)))
            notes = {r["name"]: r["value"]["note"] for r in rows(got) if r["id"].endswith("-words")}
            for x in labs_:
                if x["name"].startswith(("Plain", "Number")):
                    self.assertEqual(notes[x["name"]], None if x["name"] in flagged else "Given in words, not flagged by its report")
                    key = next(s.key for s in ready(pid) if s.name == x["name"])
                    self.assertEqual(one(pid, key)["value"]["note"], notes[x["name"]])
        self.agrees(pids)
        self.assertEqual(labs(reported("Plain", [plain(1)]), "outside")["none_said"], "No lab's latest result is flagged.")

    def test_which_of_a_days_number_and_words_leads(self):
        """For Labs' rows, its counts and the lab's page alike, the other always beside it there. Words later than the number have the
        lab's one row, the number said with them."""
        in_, high, name = 5, 15, "Virus (fictional)"
        flagged, plain, unjudged = "flagged", "plain", "unjudged"
        words, number = True, False
        for zone in ("America/New_York", "Asia/Tokyo"):
            seen_as(zone=zone)
            pids = {}
            for value, at, kind, said_at, lead, beside in (
                    (high, "T08:00:00", flagged, "T08:00:00", number, 1), (in_, "T08:00:00", flagged, "T08:00:00", words, 1),
                    (in_, "T08:00:00", unjudged, "T08:00:00", number, 1), (high, "T08:00:00", unjudged, "T08:00:00", number, 1),
                    (in_, "T08:00:00", plain, "T08:00:00", number, 1), (high, "T08:00:00", plain, "T08:00:00", number, 1),
                    (high, "T08:00:00", unjudged, "T08:05:00", words, 1), (high, "T08:00:00", unjudged, "", number, 1),
                    (high, "T08:00:00", plain, "T08:05:00", words, 1), (high, "T08:00:00", flagged, "T08:05:00", words, 1),
                    (in_, "T08:00:00", unjudged, "T08:05:00", words, 1), (in_, "T08:00:00", plain, "T08:05:00", words, 1),
                    (in_, "T08:00:00", unjudged, "", number, 1), (in_, "T08:00:00", flagged, "", words, 1), (high, "T08:00:00", flagged, "", words, 1),
                    (in_, "", flagged, "T08:00:00", words, 1), (in_, "", unjudged, "T18:00:00", number, 1), (high, "", flagged, "T18:00:00", words, 1),
                    (in_, "", flagged, "", words, 1), (in_, "", unjudged, "", number, 1), (high, "", unjudged, "", number, 1),
                    *((v, "T18:00:00", k, "T08:00:00", number, 1) for v in (in_, high) for k in (flagged, unjudged, plain)),
                    # of two days, the later leads, and an earlier number is beside it
                    (high, "T08:00:00", unjudged, "2026-05-11", words, 1), (in_, "T08:00:00", flagged, "2026-05-09T09:00:00", number, 0)):
                case = (zone, value, at, kind, said_at)
                texts = [[said_at if len(said_at) > 9 else "2026-05-10" + said_at, "Detected"]]
                x = lab(name, "mg/L", [["2026-05-10" + at, value, 0, 10, "", str(value)]], txt=texts)
                pid = pids[case[1:]] = reported("One day", [x], (name,) if kind == flagged else (), (name,) if kind == unjudged else ())
                got = labs(pid)
                shown = rows(got)
                listed = lead or value == high and kind == flagged   # (the words have a row)
                alone = lead and texts[0][0].ljust(11, "T").ljust(19, "z").replace("zzzzzzzz", "12:00:00") > "2026-05-10" + (at or "T12:00:00")   # (a day alone is its noon)
                self.assertEqual([r["id"].endswith("-words") for r in shown], [True] if alone else [False, True] if listed else [False], case)
                self.assertEqual([r["before_said"] for r in shown], [f"Before it: {value} mg/L{', high' * (value == high)}, 2026-05-10"] if alone else [None] * len(shown), case)
                self.assertEqual(got["counts"]["outside"], int(value == high or lead and kind == flagged), case)
                self.assertEqual([r["name"] for r in rows(labs(pid, "outside"))], [name] * len(shown) if got["counts"]["outside"] else [], case)
                page = one(pid, shown[0]["key"])
                self.assertEqual(page["value"], shown[-1 if lead else 0]["value"], case)
                self.assertEqual(page["value"]["said"], "Detected" if lead else str(value), case)
                self.assertEqual(page["beside"] and page["beside"]["value"]["said"], (str(value) if lead else "Detected") if beside else None, case)
                if lead and not alone:
                    self.assertEqual(page["beside"]["value"], shown[0]["value"], case)
            self.agrees_but(pids, {
                # flagged words not after a High number of their day: a row for them, and the sentence says it (the page's goes by the number)
                (high, "T08:00:00", flagged, "T08:00:00"): (["15", "Detected"], f"{HIGH}."),
                (high, "T18:00:00", flagged, "T08:00:00"): (["15"], f"{HIGH}."),
                # a day alone is noon there, so the number is the later
                (in_, "", flagged, "T08:00:00"): (["5"], f"{FINE}."),
                # words nobody judged before the number, which the page doesn't name
                (in_, "T18:00:00", unjudged, "T08:00:00"): (["5"], f"{FINE}."), (high, "T18:00:00", unjudged, "T08:00:00"): (["15"], f"{HIGH}."),
                # words that aren't known to be later than the number, as one has its day alone
                (high, "T08:00:00", unjudged, ""): (["Detected"], f"{LATEST}{before(15, 10)}; {UNJUDGED}"),
                **{(in_, *x): (["Detected"], f"{NONE}; {UNJUDGED}") for x in (("T08:00:00", unjudged, ""), ("", unjudged, "T18:00:00"))}}, zone)
        # its report's flagged words, and later that day others nobody judged: the flagged ones aren't lost behind a day's number
        x = lab(name, "mg/L", [["2026-05-10", 5, 0, 10, "", "5"]], txt=[["2026-05-10T08:00:00", "Detected"], ["2026-05-10T08:05:00", "Hemolyzed"]])
        pid = reported("One day", [x], (name,))
        self.assertEqual((labs(pid)["counts"]["outside"], one(pid, ready(pid)[0].key)["value"]["said"]), (1, "Detected"))

    def test_which_of_a_days_words_leads(self):
        """The same between words as between a number and words: flagged ones, else the later, the other beside."""
        name, pids = "Virus (fictional)", {}
        seen_as()
        for number, first, flagged, second, lead, beside in (   # (the first words flagged by their report or not, the second not judged)
                (None, "2026-05-10T08:00:00", True, "2026-05-10T08:05:00", "Detected", "Hemolyzed"),
                (None, "2026-05-10", True, "2026-05-10T18:00:00", "Detected", "Hemolyzed"),
                (None, "2026-05-10T08:00:00", True, "2026-05-10", "Detected", "Hemolyzed"),
                (None, "2026-05-10T08:05:00", True, "2026-05-10T08:00:00", "Detected", "Hemolyzed"),
                (None, "2026-05-10T08:00:00", False, "2026-05-10T08:05:00", "Hemolyzed", "Detected"),
                (None, "2026-05-10T08:05:00", False, "2026-05-10T08:00:00", "Detected", "Hemolyzed"),
                (None, "2026-05-10T08:00:00", True, "2026-05-11T08:00:00", "Hemolyzed", None),
                # after an earlier day's number
                ("2026-05-09T08:00:00", "2026-05-10T08:00:00", True, "2026-05-10T08:05:00", "Detected", "Hemolyzed")):
            case = (number, first, flagged, second)
            x = lab(name, "mg/L", [[number, 5, 0, 10, "", "5"]] if number else [], txt=[[first, "Detected"], [second, "Hemolyzed"]])
            pid = pids[case] = reported("Words of a day", [x], (name,) if flagged else ())
            got, page = labs(pid), one(pid, ready(pid)[0].key)
            self.assertEqual((page["value"]["said"], page["beside"] and page["beside"]["value"]["said"]), (lead, beside), case)
            self.assertEqual(rows(got)[-1]["value"], page["value"], case)
            self.assertEqual(got["counts"]["outside"], int(flagged and lead == "Detected"), case)
        day, first, second = "2026-05-10", "2026-05-10T08:00:00", "2026-05-10T08:05:00"
        self.agrees_but(pids, {
            # the page has the later words alone, a day alone at its noon
            (None, first, True, second): (["Hemolyzed"], f"{NONE}; {UNJUDGED}"), (None, day, True, "2026-05-10T18:00:00"): (["Hemolyzed"], f"{NONE}; {UNJUDGED}"),
            (None, first, True, day): (["Hemolyzed"], f"{NONE}; {UNJUDGED}"), ("2026-05-09T08:00:00", first, True, second): (["Hemolyzed"], f"{NONE}; {UNJUDGED}"),
            # and doesn't name those nobody judged before them
            (None, second, True, first): (["Detected"], f"{MARKED}."), (None, second, False, first): (["Detected"], f"{FINE}.")})

    def test_a_flagged_result_of_the_day_is_never_hidden(self):
        """Of three results of a day, or two numbers: which leads, which is beside it, and what Labs' sentence says of it."""
        seen_as()
        name, pids = "Virus (fictional)", {}
        for results, lead, beside, said in (
                # flagged words, then a number in range, then words nobody judged
                ("flagged 08, in 10, unjudged 18", "in 10", "flagged 08", f"{NONE}; {UNJUDGED}"),
                ("flagged 08, unjudged 10, in 18", "in 18", "flagged 08", f"{NONE}; {UNJUDGED}"),
                ("high 08, in 10, unjudged 18", "unjudged 18", "high 08", f"{LATEST}; {UNJUDGED}"),
                ("high 08, flagged 10, in 18, unjudged 08", "in 18", "flagged 10", f"{NOT_LATEST}; {UNJUDGED}"),
                ("high 08, in 10, plain 18", "plain 18", "high 08", f"{FINE}."),
                ("high 08, in 10, bare 18", "in 10", "high 08", f"{FINE} with a range."),
                ("high 08, in 10, bare 18, unjudged 18", "in 10", "high 08", f"{NOT_LATEST.replace('number', 'number with a range')}; {UNJUDGED}"),
                # what's beside a flagged one is what would lead without it: a flagged number or flagged words, though others are later by time
                ("high 08, in, flagged 10", "flagged 10", "high 08", f"{MARKED}{before('15.08', 10)}."), ("high 08, bare 09, flagged 10", "flagged 10", "high 08", f"{MARKED}{before('15.08', 10)}."),
                ("high 08, in 09, flagged 10", "flagged 10", "in 09", f"{MARKED}."), ("flagged 08, unjudged 10, high 18", "high 18", "flagged 08", f"{MARKED}; {UNJUDGED}"),
                ("high 08, flagged 08, unjudged 18", "high 08", "flagged 08", f"{MARKED} with a range; {UNJUDGED}"),
                ("high 08, flagged 08, plain 18", "high 08", "flagged 08", f"{MARKED} with a range."),
                ("flagged 08, unjudged 10, unjudged 18", "flagged 08", "unjudged 18", f"{MARKED} that can be judged; 2 results are in words."),
                # two numbers: one with its day alone, or no range, isn't known to be later or within it
                ("high 08, in", "high 08", "in", f"{HIGH}."), ("high, in 18", "high", "in 18", f"{HIGH}."), ("high 08, in 18", "in 18", "high 08", f"{FINE}."),
                ("low 08, bare 18", "low 08", "bare 18", f"{HIGH} with a range."), ("high 08, low 10, in", "low 10", "high 08", f"{HIGH}."),
                # midnight is a day alone too, as some sources write it
                ("high 00, in 08", "high 00", "in 08", f"{HIGH}."), ("flagged 00, in 08", "flagged 00", "in 08", f"{MARKED}."), ("in 00, plain 08", "in 00", "plain 08", f"{FINE}."),
                ("high 00, unjudged 08", "high 00", "unjudged 08", f"{HIGH}; {UNJUDGED}"), ("high 08, in 00", "high 08", "in 00", f"{HIGH}."),
                # flagged words beside a flagged number have a row too, and the sentence says so
                ("high 08, flagged 08", "high 08", "flagged 08", f"{MARKED}."), ("flagged 08, high 18", "high 18", "flagged 08", f"{MARKED}."),
                # words known to be later than the day's numbers lead, a flagged number before them said
                ("high 08, unjudged 18", "unjudged 18", "high 08", f"{LATEST}{before('15.08', 10)}; {UNJUDGED}"), ("high 08, plain 18", "plain 18", "high 08", f"{FINE}{before('15.08', 10)}."),
                ("flagged 08, bare 18", "flagged 08", "bare 18", f"{MARKED} that can be judged."),
                # a number's own day has words nobody judged: they're named, whether they lead or not
                ("in, unjudged", "in", "unjudged", f"{NONE}; {UNJUDGED}"), ("in 18, unjudged 08", "in 18", "unjudged 08", f"{NONE}; {UNJUDGED}"),
                ("high 18, unjudged 08", "high 18", "unjudged 08", f"{HIGH}; {UNJUDGED}"), ("bare 18, unjudged 08", "bare 18", "unjudged 08", f"{BARE}; {UNJUDGED}"),
                ("plain 18, unjudged 08", "plain 18", "unjudged 08", f"{NONE}; {UNJUDGED}"),
                # what's known to be later leads, whatever else has its day alone
                ("in 08, plain 10, unjudged", "plain 10", "in 08", f"{NONE}; {UNJUDGED}"),
                # an earlier day's flagged number isn't counted, but said
                ("high 08 -1, plain 08", "plain 08", "high 08 -1", f"{FINE}{before('15.081', 9)}."),
                ("high 08 -1, unjudged 08", "unjudged 08", "high 08 -1", f"{LATEST}{before('15.081', 9)}; {UNJUDGED}"),
                ("high 08 -1, in -1, plain 08", "plain 08", "high 08 -1", f"{FINE}{before('15.081', 9)}."),
                ("in 08 -1, flagged 08, unjudged 10", "flagged 08", "unjudged 10", f"{MARKED} that can be judged; {UNJUDGED}"),
                ("high 08 -1, bare 08", "bare 08", None, f"{BARE}.")):
            with self.subTest(results):
                pid = pids[results] = days("One day", {name: results})
                got, page = labs(pid), one(pid, ready(pid)[0].key)
                self.assertEqual((page["value"]["said"], page["beside"] and page["beside"]["value"]["said"]), (said_of(lead), beside and said_of(beside)))
                self.assertEqual(rows(got)[-1 if parsed(lead)[0] in WORDS else 0]["value"], page["value"])
                self.assertEqual(got["said"], said)
                self.assertEqual(got["counts"]["outside"], int(" is outside" in said and said.startswith("The one") or "before it" in said))
                self.assertEqual(len(rows(labs(pid, "outside"))), len(rows(got)) if got["counts"]["outside"] else 0)
        self.agrees_but(pids, {
            # the page goes by the time alone, a day alone at its noon
            "high 08, in": (["5.00"], f"{FINE}."), "high, in 18": (["5.18"], f"{FINE}."), "high 08, low 10, in": (["5.00"], f"{FINE}."), "low 08, bare 18": (["6.18"], f"{BARE}."),
            "high 00, in 08": (["5.08"], f"{FINE}."), "flagged 00, in 08": (["5.08"], f"{FINE}."), "flagged 08, bare 18": (["6.18"], f"{BARE}."),
            "high 08, in, flagged 10": (["5.00"], f"{FINE}."), "high 08, bare 09, flagged 10": (["Detected 10"], f"{MARKED}."),
            "high 08, in 10, bare 18": (["6.18"], f"{BARE}."), "high 08, in 10, bare 18, unjudged 18": (["6.18"], f"{BARE}; {UNJUDGED}"),
            "in 00, plain 08": (["Negative 8"], f"{FINE}."), "high 00, unjudged 08": (["Hemolyzed 8"], f"{LATEST}{before('15.00', 10)}; {UNJUDGED}"),
            "in 08, plain 10, unjudged": (["Hemolyzed that day"], f"{NONE}; {UNJUDGED}"), "high 08 -1, in -1, plain 08": (["Negative 8"], f"{FINE}."),
            # so flagged words don't stand before others or a number of their day
            "flagged 08, unjudged 10, unjudged 18": (["Hemolyzed 18"], f"{NONE}; {UNJUDGED}"), "in 08 -1, flagged 08, unjudged 10": (["Hemolyzed 10"], f"{NONE}; {UNJUDGED}"),
            "flagged 08, in 10, unjudged 18": (["Hemolyzed 18"], f"{NONE}; {UNJUDGED}"), "high 08, flagged 08, plain 18": (["Negative 18"], f"{FINE}{before('15.08', 10)}."),
            "high 08, flagged 08, unjudged 18": (["Hemolyzed 18"], f"{LATEST}{before('15.08', 10)}; {UNJUDGED}"),
            # it says nothing of the words where they're before the number, or before others
            "flagged 08, unjudged 10, in 18": (["5.18"], f"{FINE}."), "in 18, unjudged 08": (["5.18"], f"{FINE}."), "high 18, unjudged 08": (["15.18"], f"{HIGH}."),
            "bare 18, unjudged 08": (["6.18"], f"{BARE}."), "plain 18, unjudged 08": (["Negative 18"], f"{FINE}."), "flagged 08, high 18": (["15.18"], f"{HIGH}."),
            "flagged 08, unjudged 10, high 18": (["15.18"], f"{HIGH}."), "high 08, flagged 10, in 18, unjudged 08": (["5.18"], f"{FINE}."),
            # nor that words beside a High number are flagged
            "high 08, flagged 08": (["15.08", "Detected 8"], f"{HIGH}.")},
            word_for_word=("high 08, in 00",))
        # flagged words beside a flagged number have a row, beside one in range none, as that lab isn't counted
        self.assertEqual([[r["value"]["said"] for r in rows(labs(pids[x], show))] for x in ("high 08, flagged 08", "flagged 08, high 18", "flagged 08, in 10, unjudged 18")
                          for show in ("all", "outside")], [["15.08", "Detected 8"]] * 2 + [["15.18", "Detected 8"]] * 2 + [["5.10"], []])
        # among other labs: one flagged at its latest result, one before it, one at its latest that can be judged
        both = {"A": "high 08", "B": "high 08 -1, plain 08", "C": "in 08"}
        self.assertEqual(labs(days("Mixed", both))["said"], f"1 of 3 labs is outside its reference range at its latest result{before('15.081', 9, 'B')}.")
        both = {"A": "high 08", "B": "high 08, flagged 08, plain 18", "C": "in 08"}
        self.assertEqual(labs(days("Mixed", both))["said"], "2 of 3 labs are outside their reference range or flagged by their report at their latest results or their latest with a range.")
        # three named, the rest counted, as on the page
        pid = days("Many before", {x: "high 08 -1, plain 08" for x in "ABCDE"})
        self.agrees({"many": pid}, [("reported", "America/New_York")], ("2y",))
        self.assertTrue(labs(pid)["said"].endswith(f"{before('15.081', 9, 'C')}; 2 more flagged before a result in words."))
        both = {"A": "high 08, in 10, unjudged 18", "B": "bare 08"}
        self.assertEqual(labs(days("Mixed", both))["said"], f"{LATEST}; 1 of 2 came with no reference range; {UNJUDGED}")
        pid = profile("No range", [lab(name, "mg/L", [["2026-05-09T08:00:00", 5, None, None, "H", "5"]], txt=[["2026-05-10T08:00:00", "Hemolyzed"]])])
        self.assertEqual(labs(pid)["said"], f"{LATEST}{before(5, 9)}; {UNJUDGED}")
        # the number before the words is what led its own day: not another nobody could judge, or a bound with a range
        for first, later in ((["2026-05-09T08:00:00", 5, None, None, "H", "5"], ["2026-05-09T18:00:00", 6, None, None, "", "6"]),
                             (["2026-05-09T08:00:00", 15, 3, 10, "", "15"], ["2026-05-09T18:00:00", 8, 3, 10, "", "<8"])):
            pid = profile("Its own day", [lab(name, "mg/L", [first, later], txt=[["2026-05-10T08:00:00", "Hemolyzed"]])])
            self.assertEqual(labs(pid)["said"], f"{LATEST}{before(first[5], 9)}; {UNJUDGED}")
        # of several labs, those in range at a result that isn't their latest
        self.assertEqual(labs(days("Mixed", {"A": "in 08", "B": "high 08, in 10, bare 18"}))["said"],
                         "None of the 2 labs is outside its reference range at its latest result or its latest with a range.")
        # a bound that may lie past the range isn't known to be within it
        for said, value, leads in (("<8", 8, False), ("<=8", 8, False), (">4", 4, False), ("less than 8", 8, False), ("⩽8", 8, False), ("8", 8, True), ("8,0", 8, True), ("0,008E3", 8, True)):
            pid = profile("Bound", [lab(name, "mg/L", [["2026-05-10T08:00:00", 15, 3, 10, "", "15"], ["2026-05-10T18:00:00", value, 3, 10, "", said]])])
            self.assertEqual(one(pid, ready(pid)[0].key)["value"]["said"], said if leads else "15")
            # (a later one there that has a range, though it can't be said whether it's in it)
            self.assertEqual(labs(pid)["said"], f"{FINE}." if leads else f"{HIGH} that can be judged.")

    def test_a_flagged_number_before_words(self):
        """In whichever of its test's units each was given, and whichever of them is new: said with the words, in the sentence and
        under Flagged, but not counted as outside. All as on the page."""
        seen_as()
        old, new = "2026-05-09T08:00:00", "2026-05-10T08:00:00"
        high, fine = [[old, 12, 1, 9, "", "12"]], lambda t: [[t, 5, 1, 9, "", "5"]]   # noqa: E731
        words = lab("Zinc", "", [], txt=[[new, "Hemolyzed"]])
        pids, rest = {}, UNJUDGED
        for what, first, then, outside, said in (
                ("one unit", [lab("Zinc", "mg/L", high)], [lab("Zinc", "mg/L", [], txt=[[new, "Hemolyzed"]])], 1, f"{LATEST}{before(12, 9, 'Zinc')}; {rest}"),
                # (a series of its own there: it's listed by its number, which counts)
                ("words with no unit", [lab("Zinc", "mg/L", high)], [words], 1, f"1 of 3 labs is outside its reference range at its latest result; {rest}"),
                ("a later one in another unit", [lab("Zinc", "mg/L", high, txt=[[new, "Hemolyzed"]])], [lab("Zinc", "U", fine("2026-05-09T18:00:00"))], 0, f"{LATEST}; {rest}")):
            with self.subTest(what):
                pid = pids[what] = profile("Before", first)
                latest_seen.leave(made.DB, made.UID, pid, 10**9)
                bring(pid, [*then, lab("Iron", "mg/L", fine(new))])   # (an import of words alone brings nothing new, as on the page)
                got = labs(pid)
                self.assertEqual((got["said"], got["counts"]["outside"]), (said, outside))
        self.agrees(pids)
        seen_as()
        # the words alone new: the number before them is said there too, though it was seen
        for what in ("one unit", "words with no unit"):
            got = labs(pids[what], "since")
            self.assertEqual([r["before_said"] for r in rows(got)], [None, "Before it: 12 mg/L, high, 2026-05-09"], what)
            self.assertEqual(got["said"], f"{LATEST.replace('latest', 'latest new')}{before(12, 9, 'Zinc')}; {rest}", what)

    def test_the_order_of_a_day_is_said_only_where_known(self):
        """The chart's words, and the change since the result before."""
        seen_as()
        for results, said, change in (
                ("high 08, in", "2 results, on the latest day 15.08 mg/L, high; 5.00 mg/L, 1 outside reference range", None),
                ("high 00, in 08", "2 results, on the latest day 15.00 mg/L, high; 5.08 mg/L, 1 outside reference range", None),
                ("high 08, bare 18", "2 results, on the latest day 15.08 mg/L, high; 6.18 mg/L, 1 outside reference range", None),
                ("in 08, low 10, in", "3 results, on the latest day 1.10 mg/L, low; 5.00 mg/L; 5.08 mg/L, 1 outside reference range", ("Down 3.98", "2026-05-10")),
                ("in 08, low 10, in, high 18, bare", "5 results, on the latest day 15.18 mg/L, high; 1.10 mg/L, low; 5.00 mg/L; 2 more, 2 outside reference range", None),
                ("high 08, in 10", "2 results, latest 5.10 mg/L, 1 outside reference range", ("Down 9.98", "2026-05-10")),
                ("high 08, in 08", "2 results, latest 2 results: 15.08 mg/L, high (3–10); 5.08 mg/L (3–10), 1 outside reference range", None),
                ("high, in", "2 results, latest 2 results: 15.00 mg/L, high (3–10); 5.00 mg/L (3–10), 1 outside reference range", None),
                # the latest of the day before, where the one before may not be so
                ("in 08 -1, high 08, in", None, ("Up 9.999", "2026-05-09")), ("in 08 -1, high, in 08", None, ("Up 9.919", "2026-05-09")),
                ("in 08 -1, high 00, in 08", None, ("Up 9.919", "2026-05-09")), ("in 08 -1, in 10, high 18", None, ("Up 10.08", "2026-05-10")),
                ("in 08 -1, high 08", None, ("Up 9.999", "2026-05-09")),
                # and of an earlier day, what led it
                ("high 08 -1, in -1, in 08", None, ("Down 10.001", "2026-05-09")), ("high 08 -1, in 10 -1, in 08", None, ("Down 0.021", "2026-05-09"))):
            with self.subTest(results):
                pid = days("Order", {"Virus": results})
                page = one(pid, ready(pid)[0].key)
                if said:
                    self.assertEqual(page["chart"]["said"], f"Virus: {said}.")
                self.assertEqual((page["change_said"], page["change_since"]), change or (None, None))
                self.assertEqual((rows(labs(pid))[0]["change_said"]), page["change_said"])
        # beside it, the same: no change from a result it may be before
        pid = days("Order", {"Virus": "high 08, in"})
        self.assertEqual([one(pid, ready(pid)[0].key)["beside"][k] for k in ("change_said", "change_since")], [None, None])

    def test_high_and_low_go_before_a_bare_flag_at_one_time(self):
        """Whichever came first in the file, in Labs, on the lab's page, in its chart's words and in _latest, which the Overview asks."""
        seen_as()
        at = "2026-05-10T08:00:00"
        flagged, high, low = [at, 5, None, None, "A", "5"], [at, 12, 3, 10, "", "12"], [at, 1, 3, 10, "", "1"]
        for pts, order in (([flagged, high], ["12", "5"]), ([high, flagged], ["12", "5"]), ([flagged, low], ["1", "5"]), ([flagged, low, high], ["1", "12", "5"])):
            pid = profile("At once", [lab("Virus (fictional)", "mg/L", pts)])
            s, = ready(pid)
            page, r = one(pid, s.key), rows(labs(pid))[0]
            for x in (page, r):
                self.assertEqual([v["said"] for v in (x["value"], *x["also"])], order)
            self.assertEqual([p.said for p in phone_labs._latest(s.points)], order)
            self.assertIn(f"results: {order[0]} mg/L", page["chart"]["said"])
            self.assertEqual(labs(pid)["said"], f"{HIGH}.")

    def test_the_sentence_alone(self):
        """labs_said: Labs' own sentence for a day the caller gives, whatever the clock says; agrees() holds it to labs() for all records."""
        seen_as()
        pid = days("Sentence", {"Virus (fictional)": "high 08 -1, in 08"})
        said = lambda day: phone_labs.labs_said(ready(pid), series.zone(made.DB, made.UID), day, str)   # noqa: E731
        self.assertEqual((said(datetime.date(2026, 5, 9)), said(datetime.date(2026, 5, 10)), said(datetime.date(2026, 5, 8))),
                         (f"{HIGH}.", f"{FINE}.", "The one lab has only results dated after today."))
        self.assertIsNone(phone_labs.labs_said([], series.zone(made.DB, made.UID), today(), str))

    def test_every_day_of_up_to_three_results(self):
        """Each set of one to three of seven kinds at four times: the rule written again, and Labs, its counts and the lab's page."""
        seen_as()
        every = [f"{kind} {at}".strip() for kind in (*NUMBERS, *WORDS) for at in ("08", "10", "18", "")]
        sets = {f"Lab {i:04d}": x for i, x in enumerate(x for n in (1, 2, 3) for x in itertools.combinations(every, n))}
        self.assertEqual(len(sets), 28 + 378 + 3276)
        flagged = lambda x: parsed(x)[0] in ("high", "low", "flagged")   # noqa: E731
        words = lambda x: parsed(x)[0] in WORDS   # noqa: E731
        hour = lambda x: parsed(x)[1] or 12   # noqa: E731
        later = lambda x, xs: parsed(x)[1] and all(parsed(y)[1] and hour(x) > hour(y) for y in xs)   # noqa: E731
        latest = lambda xs: {said_of(x) for x in xs if hour(x) == max(map(hour, xs))}   # (of two at one time, either)   # noqa: E731

        def leads(day):
            red, numbers = [x for x in day if flagged(x)], [x for x in day if not words(x)]
            after = [x for x in day if numbers and words(x) and later(x, numbers)]
            if after and not any(map(words, red)):
                return latest(after)
            if red:
                return latest([x for x in day if x.startswith("in") and later(x, red)] or red)
            return latest(numbers or day)

        def besides(day, lead):
            red, rest = [x for x in day if flagged(x)], [x for x in day if x != lead]
            others = [x for x in rest if words(x) != words(lead)] or rest
            return {None} if not rest else leads(others) if flagged(lead) else latest(red or others)
        zone = mock.patch.object(series, "_machine", return_value=series._machine())   # weakened: its own answer, asked once and not for each of the labs
        zone.start()
        self.addCleanup(zone.stop)
        for i in range(0, len(sets), 400):   # (a list's every page, and each lab's among them all: several short lists are quicker)
            some = dict(itertools.islice(sets.items(), i, i + 400))
            pid = days("Every day", {name: ", ".join(x) for name, x in some.items()})
            got, listed, outside = whole(pid), {}, whole(pid, "outside")
            for r in rows(got):
                listed.setdefault(r["name"], []).append(r)
            red = {r["name"] for r in rows(outside)}
            self.assertEqual((got["counts"]["all"], got["counts"]["outside"]), (len(some), len(red)))
            self.assertEqual(outside["counts"], got["counts"])
            self.assertEqual(set(listed), set(some))
            for s in ready(pid):
                day, page = sets[s.name], one(pid, s.key)
                value, beside = page["value"], page["beside"] and page["beside"]["value"]["said"]
                self.assertIn(value["said"], leads(day), day)
                lead = next(x for x in day if said_of(x) == value["said"])
                also = {v["said"] for v in page["also"]}
                self.assertTrue(also & besides(day, lead) if beside is None and len(day) > 1 else beside in besides(day, lead), (day, beside, also))
                if any(map(flagged, day)):
                    self.assertTrue(value["flag"] or page["beside"]["value"]["flag"], day)
                shown = [r["value"] for r in listed[s.name]]
                self.assertEqual(shown[-1 if words(lead) else 0], value, day)
                self.assertEqual(any(v["flag"] and not v["unit"] for v in shown), flagged(lead) and (words(lead) or beside in map(said_of, filter(words, filter(flagged, day)))), day)
                numbers = [x for x in day if not words(x)]   # (Flagged has a lab whose number before its words is flagged too)
                self.assertEqual(s.name in red, flagged(lead) or words(lead) and any(flagged(x) and said_of(x) in leads(numbers) for x in numbers), day)
                # whatever the rule: no flagged number and no flagged words are missing from both Labs and the page's top, but for a number in range known to be
                # later than them there. Of several flagged numbers, or several flagged words, one may stand for the rest, the lab counted as outside
                there = {v["said"] for x in (page, page["beside"], *listed[s.name]) if x for v in (x["value"], *x["also"])}
                stands = [x for x in day if said_of(x) in there]
                for x in filter(flagged, day):
                    self.assertTrue(x in stands or any(y.startswith("in") and later(y, [x]) for y in stands)
                                    or s.name in red and any(flagged(y) and words(y) == words(x) for y in stands), (day, x, there))

    def test_dated_ahead(self):
        """After today in the person's zone: never the latest nor what a change is from, but kept, and marked."""
        seen_as()
        pid = profile("Ahead", [lab("Sugar (fictional)", "mg/dL", [["2026-09-10T08:00:00", 140, 70, 99, "", "140"], ["2026-10-10T08:00:00", 150, 70, 99, "", "150"],
                                                                   ["2062-10-12T08:00:00", 80, 70, 99, "", "80"]]),
                                lab("Only (fictional)", "mg/dL", [["2062-10-12T08:00:00", 150, 70, 99, "", "150"], ["2061-10-12T08:00:00", 80, 70, 99, "", "80"]])])
        got = labs(pid)
        by = {r["name"]: r for r in rows(got)}
        sugar, only = by["Sugar (fictional)"], by["Only (fictional)"]
        self.assertEqual((got["counts"]["outside"], got["said"]),
                         (1, "One lab is outside its reference range at its latest result. 1 more has only results dated after today."))
        self.assertEqual((sugar["value"]["said"], sugar["value"]["ahead_said"], sugar["change_said"], sugar["change_since"]), ("150", None, "Up 10", "2026-09-10"))
        self.assertEqual((only["value"]["said"], only["value"]["ahead_said"], only["change_said"], only["age_said"]), ("150", "Dated after today", None, "dated after today"))
        self.assertEqual([r["name"] for r in rows(labs(pid, "outside"))], ["Sugar (fictional)"])
        page = one(pid, sugar["key"])
        self.assertEqual((page["value"], page["span"], len(page["chart"]["points"])), (sugar["value"], "2y", 2))
        self.assertEqual([(r["value"]["said"], r["value"]["ahead_said"]) for r in page["results"]], [("80", "Dated after today"), ("150", None), ("140", None)])
        page = one(pid, sugar["key"], "all")
        self.assertEqual([p["ahead_said"] for p in page["chart"]["points"]], [None, None, "Dated after today"])
        self.assertEqual(page["chart"]["said"], "Sugar (fictional): 3 results, latest 150 mg/dL, 1 dated after today, 2 outside reference range.")
        page = one(pid, only["key"])
        self.assertEqual((page["value"], page["span"], page["chart"]["said"]),
                         (only["value"], "all", "Only (fictional): 2 results, 2 dated after today, 1 outside reference range."))
        # today, by the person's own zone: 21 November at 01:00 in Tokyo is still ahead in New York
        pid = profile("Zones", [lab("Sugar (fictional)", "mg/dL", [["2026-11-21T01:00:00+09:00", 80, 70, 99, "", "80"], ["2026-11-20T23:30:00", 81, 70, 99, "", "81"]])])
        self.assertEqual(rows(labs(pid))[0]["value"]["said"], "81")
        # words dated ahead of a number don't lead its page
        pid = profile("Words ahead", [lab("Virus (fictional)", "mg/L", [["2026-01-10T08:00:00", 5, 0, 10, "", "5"]], txt=[["2062-05-10T08:00:00", "Detected"]])])
        page = one(pid, ready(pid)[0].key)
        self.assertEqual((page["value"]["said"], page["beside"], page["texts"][0]["value"]["ahead_said"]), ("5", None, "Dated after today"))
        # the one new result dated ahead: its lab is listed as having something new, with what it had
        pid = profile("New ahead", [lab("Sugar (fictional)", "mg/dL", [["2026-10-10T08:00:00", 150, 70, 99, "", "150"]])])
        latest_seen.leave(made.DB, made.UID, pid, 10**9)
        bring(pid, [lab("Sugar (fictional)", "mg/dL", [["2062-10-12T08:00:00", 80, 70, 99, "", "80"]])])
        got = labs(pid, "since")
        self.assertEqual((got["counts"]["since"], rows(got)[0]["value"]["said"], got["said"]), (1, "150", "The one lab has only new results dated after today."))

    def test_two_rows_with_one_key(self):
        """Rare (series.find): each row still has an id of its own, the same whatever the list shows."""
        p = series.Point(0, "1970-01-01", 1.0, "1", None, 0.5, "≤ 0.5", "high", None, "", False, 0, None)
        ss = [series.Series("k", n, "Other", "", (p,), (series.Text(0, "1970-01-01", "Seen", "flagged", None, False, False, "", False),), ("k",), n, "", (), n) for n in ("A", "B", "C")]
        ids = phone_labs._ids(ss)
        self.assertEqual([ids[id(s)] for s in ss], ["k", "k-2", "k-3"])
        day = datetime.date(2026, 1, 1)
        got = [phone_labs._said_row(r, last, ids[id(r.s)], series.zone(made.DB, made.UID), day, False, {}, str)["id"] for _, rs in phone_labs._grouped(phone_labs._rows(ss, series.zone(made.DB, made.UID), day)) for r, last in rs]
        self.assertEqual(got, ["k", "k-2", "k-3", "k-words", "k-2-words", "k-3-words"])

    def test_a_list_in_pages(self):
        seen_as()
        many = [lab(f"Marker {i:04d} (fictional)", "mg/L", [["2026-01-10T08:00:00", i, 0, 100, "", str(i)]], f"Panel {i // 40}") for i in range(450)]
        pid = profile("Many", many)
        got = labs(pid)
        self.assertEqual((len(rows(got)), got["next"], got["counts"]["all"]), (200, 200, 450))
        self.assertEqual([r["name"] for r in rows(whole(pid))], [f"Marker {i:04d} (fictional)" for i in range(450)])
        self.agrees({"many": pid}, made.WAYS[:1], ["all"])
        self.assertEqual(labs(pid, after=10**30)["groups"], [])

    def test_names_in_the_pages_order(self):
        names = {n for s in explanations.index()["names"] for n in (s, s.title(), s.upper())} | {
            "Émile", "emile", "E mile", "µ marker", "β-hCG", "beta", "a-b", "ab", "a b", "a/b", "a(b)", "a%", "a#", "A", "a", "aB", "Ab", "a1", "a10", "a2", "a_b", "a.b", "a,b", "a+b", "a'b"}
        names = sorted(names)
        random.Random(4).shuffle(names)
        self.assertEqual(sorted(names, key=phone_labs._order), page_js(f"{json.dumps(names)}.sort((a, b) => a.localeCompare(b))", []))


class OneLab(Same):
    def test_a_labs_page(self):
        seen_as()
        pid = made.made_up()
        for r in rows(labs(pid)):
            got = inside("GET", f"/api/profiles/{pid}/phone/labs/{r['key']}")
            self.assertEqual(got.status_code, 200)
            got = got.json()
            self.assertEqual(got["key"], r["key"])
            head = lambda x: [x[k] for k in ("value", "also", "change_said", "change_since", "age_said", "old")]   # noqa: E731
            self.assertEqual(got["name"], r["name"])
            self.assertIn(head(r), [head(got), got["beside"] and head(got["beside"])], r["name"])
            if r["id"].endswith("-words"):
                self.assertEqual(head(got), head(r), "the latest leads")
        hb = next(s for s in ready(pid) if s.name == "Hb" and s.unit == "g/dL")
        got = one(pid, hb.key)
        self.assertEqual((got["recorded_said"], got["span"], got["from_said"]), ("In the records: Hemoglobin", "2y", hb.points[-1].source))
        self.assertEqual(got["results"][0]["value"]["reported_said"], "Reported 131 g/L, range 120–155")
        self.assertIn("hemoglobin", got["about"]["said"].lower())
        # the last span asked for with nothing in it is drawn empty; with none asked for, all of them are drawn
        old = profile("Old", [lab("Zinc", "ug/dL", [["2015-01-10T08:00:00", 80, 60, 120, "", "80"]]), lab("Iron", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        key = next(s.key for s in ready(old) if s.name == "Zinc")
        self.assertEqual((one(old, key)["span"], len(one(old, key)["chart"]["points"])), ("all", 1))
        # and where two years hold only one that isn't the value shown
        old = profile("Old", [lab("Zinc", "ug/dL", [["2022-01-10T08:00:00", 80, 60, 120, "", "80"], ["2026-11-21T08:00:00", 90, 60, 120, "", "90"]])])
        key = ready(old)[0].key
        self.assertEqual([p["said"] for p in one(old, key, "2y")["chart"]["points"]], ["90"])
        self.assertEqual((one(old, key)["value"]["said"], one(old, key)["span"]), ("80", "all"))
        old = profile("Old", [lab("Zinc", "ug/dL", [["2015-01-10T08:00:00", 80, 60, 120, "", "80"]]), lab("Iron", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        key = next(s.key for s in ready(old) if s.name == "Zinc")
        self.assertEqual((one(old, key, "1y")["chart"]["said"], one(old, key, "1y")["chart"]["points"]), (phone_labs.NONE_IN_SPAN, []))

    def test_later_words_lead(self):
        """A number in range, then words: flagged by their report, or not to be judged. The words lead, the number beside."""
        seen_as()
        number = [["2026-01-10T08:00:00", 5, 0, 10, "", "5"], ["2025-12-10T08:00:00", 4, 0, 10, "", "4"]]
        texts = [["2026-05-10T08:00:00", "Detected"]]
        event = lambda flag: {"events": [{"id": 1, "t": texts[0][0], "k": "labitem", "title": "Virus"}],   # noqa: E731
                              "details": {"1": {"type": "result", "rows": [["Virus (fictional)", "Detected", "", "Not detected" if flag else "", flag]]}},
                              "labs": [lab("Virus (fictional)", "mg/L", number, txt=texts)]}
        for flag, said, note in (("A", "flagged", None), (None, None, "Given in words, not judged here")):
            pid = profile("Later words", event(flag) if flag else [lab("Virus (fictional)", "mg/L", number, txt=texts)])
            all_ = rows(labs(pid))
            self.assertEqual([(r["id"].endswith("-words"), r["before_said"]) for r in all_], [(True, "Before it: 5 mg/L, 2026-01-10")])
            got = one(pid, all_[-1]["key"])
            self.assertEqual([got["value"][k] for k in ("said", "flag", "note", "day")], ["Detected", said, note, "2026-05-10"])
            self.assertEqual((got["change_said"], got["age_said"]), (None, "6 months ago"))
            self.assertEqual(got["value"], all_[-1]["value"])
            self.assertEqual((got["beside"]["value"]["said"], got["beside"]["change_said"], got["beside"]["age_said"]), ("5", "Up 1", "10 months ago"))
            self.agrees({"words": pid})
        # words before the number, or an ordinary lab: nothing beside
        self.assertIsNone(one(made.made_up(), next(s.key for s in ready(made.made_up()) if s.name == "Hb"))["beside"])

    def test_what_is_refused(self):
        pid = profile("Refused", [lab("Zinc", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        at = f"/api/profiles/{pid}/phone/labs"
        key = ready(pid)[0].key
        for path, status in ((f"{at}/nothing-so-named", 404), (f"{at}?show=nothing-so-named", 400), (f"{at}/{key}?span=nothing-so-named", 400),
                             ("/api/profiles/999999/phone/labs", 404), (f"/api/profiles/999999/phone/labs/{key}", 404), (f"{at}?after=-1", 422)):
            r = inside("GET", path)
            self.assertEqual(r.status_code, status, path)
            self.assertNotIn(b"nothing-so-named", r.body)
        self.assertEqual(inside("GET", f"{at}/nothing-so-named").json()["detail"], phone_labs.GONE)
        for path in (at, f"{at}/{key}"):
            self.assertEqual(mode.client.get(path).status_code, 404, "only the app itself is answered")
        other = made.prof.create_profile(made.DB, "Olive (fictional)")   # no membership names it: a phone has one person, and each profile is theirs
        self.assertEqual(inside("GET", f"/api/profiles/{other}/phone/labs").status_code, 200)

    def test_the_fixed_words_are_the_pages(self):
        says = json.loads(re.search(r"^const EXPLAIN_SAYS = (\{.*\});", made.js("util-app.js"), re.M).group(1))
        self.assertEqual((phone_labs.GENERAL, phone_labs.REVIEWED, phone_labs.NOT_REVIEWED), (says["general"], says["reviewed"], says["notReviewed"]))
        self.assertEqual(phone_labs.SPECIMENS, set(page_js("[...EXPLAIN_SPECIMENS]", ["explain.js"])))

    def test_which_explanation_is_a_labs(self):
        """By its code alone where it has one, else its name, never a urine test's by the blood test's."""
        base = ["Glucose", "Sodium", "Hemoglobin", "Potassium", "constructor", "A lab"]
        names = [f"{b}{x}" for b in base for x in ("", " (UA)", " (U)", " (U/A)", " (24 hr urine)", " (24 hr)", " (mg/dL)", " (fasting)", " (CSF)", " (a) b)", " (urine) (mg/dL)", " ( Ur )", " (", ")", ", Blood (mmol/L)")]
        labs_ = [(n, c) for n in names + ["Urine Protein (24 hr)"] for c in ("", "2345-7", "2350-7", "HGB", "718-7", "2345-7 ")]
        ix = explanations.index()
        page = page_js(f"{json.dumps(labs_)}.map(([name, loinc]) => (SERIES = [{{name, loinc}}], explainFind(IX, name)))", ["explain.js"], f"var SERIES = [], IX = {json.dumps(ix)};")
        self.assertEqual([phone_labs._found(ix, c.strip(), n) for n, c in labs_], page)
        self.assertGreater(len({x for x in page if x is not None}), 3)


def points(values, flag=lambda i, v: None, step=made.series.DAY_MS, rng=lambda i: (None, None, None)):
    return [series.Point(i * step, "2020-01-01", float(v), str(v), *rng(i), flag(i, v), None, "", False, 0, None) for i, v in enumerate(values)]


class Chart(unittest.TestCase):
    def test_thinned_by_the_picture(self):
        rnd = random.Random(2)
        for n, share in ((201, 0), (4000, .01), (4000, .036), (4000, .5), (4000, 1), (900, .2)):
            values = [rnd.gauss(10, 2) for _ in range(n)]
            ps = points(values, lambda i, v: rnd.choice(("low", "high", "flagged")) if rnd.random() < share else None)
            got = phone_labs._thinned(ps, ps[0].t - 1, ps[-1].t + 1)
            self.assertLessEqual(len(got), 200, (n, share))
            self.assertGreater(len(got), 100, (n, share))
            self.assertEqual(got, sorted(got, key=lambda p: p.t))
            self.assertEqual((got[0], got[-1]), (ps[0], ps[-1]))
            kept, flagged = set(got), [p for p in ps if p.flag]
            if len(flagged) <= 150:
                self.assertLessEqual(set(flagged), kept, "every flagged one")
            else:   # one of each kind in each stretch that has it
                kinds = lambda xs: {(int((p.t - ps[0].t + 1) * 49 / (ps[-1].t - ps[0].t + 2)), p.flag) for p in xs if p.flag}   # noqa: E731
                self.assertEqual(kinds(got), kinds(ps))
            self.assertLessEqual({min(ps, key=lambda p: p.value), max(ps, key=lambda p: p.value)}, kept, "the lowest and the highest")
        same = points([5] * 150)
        self.assertEqual(phone_labs._thinned(same, 0, 1), same)
        # a spike among level results is in it, wherever it is; the first 200 would miss it
        for at in (250, 1234, 2999):
            ps = points([50 if i == at else 5 for i in range(3000)])
            self.assertIn(ps[at], phone_labs._thinned(ps, 0, ps[-1].t))

    def test_a_drawn_point_and_its_band_say_the_same(self):
        """A range that changes every few results: a drawn one flagged low or high lies outside its band, another inside."""
        seen_as()
        day = lambda i: (datetime.date(2024, 12, 20) + datetime.timedelta(i)).isoformat()   # noqa: E731
        pid = profile("Two ranges", [lab("Glucose", "mg/dL", [
            [day(i), 120 if i * 7 % 5 < 2 else 85, *((100, 140) if i % 3 == 2 else (70, 99)), "", ""] for i in range(700)])])
        for span in ("1y", "2y", "all"):
            chart = one(pid, ready(pid)[0].key, span)["chart"]
            self.assertLessEqual(len(chart["bands"]), 200)
            self.assertGreater(len({p["flag"] for p in chart["points"]}), 2)
            for p in chart["points"]:
                band, = [b for b in chart["bands"] if b["from"] <= p["t"] <= b["to"]]
                self.assertEqual(p["flag"], "low" if p["y"] < band["low"] else "high" if p["y"] > band["high"] else None)
            self.assertEqual((chart["count"], chart["drawn_said"]), (700, f"Shows {len(chart['points'])} of its 700 results.") if span != "1y"
                             else (chart["count"], f"Shows {len(chart['points'])} of its {chart['count']} results."))
        # none is drawn beside one with no range
        ps = points([1] * 3650, rng=lambda i: (None, None, None) if i >= 2000 else (1.0, 2.0, "1–2") if i % 3 else (3.0, 4.0, "3–4"))
        got = phone_labs._bands(ps, ps[0].t, ps[-1].t)
        self.assertLessEqual(len(got), 200)
        self.assertLess(got[-1]["to"], 2050 * series.DAY_MS)
        pid = profile("Few", [lab("Zinc", "ug/dL", [["2026-01-10T08:00:00", 80, 60, 120, "", "80"]])])
        chart = one(pid, ready(pid)[0].key)["chart"]
        self.assertEqual((chart["count"], chart["drawn_said"]), (1, None))

    def test_time_ticks_as_the_pages(self):
        """For windows of any length, in zones east and west and over a clock change."""
        rnd, windows = random.Random(9), []
        for days in (1, 2, 3, 9, 20, 40, 70, 100, 200, 365, 730, 1500, 4000, 9000):
            for _ in range(12):
                a = rnd.randrange(-20 * 365, 55 * 365) * series.DAY_MS + rnd.randrange(series.DAY_MS)
                windows.append((a, a + days * series.DAY_MS))
        path = os.path.join(made.TMP, "ticks.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write("var DAY = 864e5;" + "".join(made.taken("chartkit.js", rf"^const {n} = [^\n]*") for n in ("CK_STEPS", "CK_DAYS")) + made.taken("chartkit.js", r"^function ckStepTicks\(.*?^\}"))
        for zone in ("America/New_York", "Asia/Tokyo", "Europe/London"):
            page = page_js(f"(useDates('{zone}', 'mdy'), {json.dumps(windows)}.map(([a, b]) => CK_STEPS.filter(([n, u]) => (b - a) / DAY / (n * CK_DAYS[u]) < 40).map(([n, u]) => ckStepTicks(a, b, n, u))"
                           ".find(t => t.length <= 5).map(k => [k.t, isoDay(k.t)])))", ["dates.js", path])
            clock_ = series._Zone(zoneinfo.ZoneInfo(zone))
            self.assertEqual([[[t["t"], t["day"]] for t in phone_labs._ticks(clock_, a, b)] for a, b in windows], page, zone)

    def test_any_numbers(self):
        """Values as a crafted file may bring them, and times to the ends of the calendar: a chart, and numbers JSON can hold."""
        rnd = random.Random(6)
        z = series._Zone(None)
        for _ in range(400):
            vs = [rnd.choice((0, -0.0, 1e308, -1e308, 5e-324, 1e-13, 1e16, 1e16 + 2, 7, 1e-7)) for _ in range(rnd.randint(1, 4))]
            ends = [z.instant(t) for t in ("0001-01-01", "1970-01-01", "2026-01-01", "9999-12-30")]
            ts = sorted(rnd.choice(ends) for _ in vs)
            ps = tuple(p._replace(t=t, low=rnd.choice((None, 1.0, -1e308)), range_said="≥ 1") for p, t in zip(points(vs), ts))
            s = series.Series("k", "A", "Other", "", ps, (), ("k",), "A", "")
            for span in ("1y", "2y", "all", ""):
                name, got = phone_labs._chart([s], s, span, datetime.date(2026, 11, 20), z, [])
                json.dumps(got, allow_nan=False)
                self.assertLessEqual(len(got["ticks"]), 5)
                self.assertLessEqual(len(got["levels"]), 8)


class Size(unittest.TestCase):
    MOST = 200_000

    def sizes(self, pid):
        for show in phone_labs.SHOWS:
            after = 0
            while after is not None:
                got = inside("GET", f"/api/profiles/{pid}/phone/labs?show={show}&after={after}")
                self.assertLess(len(got.body), self.MOST)
                after = got.json()["next"]
        for key in {s.key for s in ready(pid)}:
            for span in phone_labs.SPANS:
                self.assertLess(len(inside("GET", f"/api/profiles/{pid}/phone/labs/{key}?span={span}").body), self.MOST)

    def test_ten_years(self):
        self.sizes(made.ten_years())

    def test_long_words_and_many(self):
        """Names, units and words as long as a file may have, each result flagged, a range that changes with each."""
        long = "検査" * 3000
        big = lab(long, long, [[(datetime.date(2016, 1, 1) + datetime.timedelta(i)).isoformat(), i, i, i + 1 + i % 7, "A", f"{i}"] for i in range(3600)], long,
                  txt=[[(datetime.date(2016, 1, 1) + datetime.timedelta(i)).isoformat(), f"{i} {long}"] for i in range(300)])
        once = lab("At once (fictional)", "mg/L", [["2026-01-10T08:00:00", i, None, None, "", f"{i}"] for i in range(3000)])
        pid = profile("Long", [big, once, *(lab(f"{i} {long}", long, [["2026-01-10T08:00:00", 5, None, None, "", "5"]], long) for i in range(300))])
        self.sizes(pid)
        s = max(ready(pid), key=lambda s: len(s.texts))
        days, after = [], 0
        while after is not None:
            got = one(pid, s.key, texts_after=after)
            days += [t["value"]["day"] for t in got["texts"]]
            after = got["texts_next"]
        self.assertEqual((len(days), len(set(days))), (300, 300))
        days, after = [], 0
        while after is not None:
            got = one(pid, s.key, after=after)
            days += [t["value"]["day"] for t in got["results"]]
            after = got["next"]
        self.assertEqual(days, [p.day for p in s.points[::-1]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
