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
import datetime, json, logging, os, random, re, shutil, unittest, zoneinfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its records and its way into the page's code; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

import make_samples   # noqa: E402
from pagejs import page_js   # noqa: E402
from server import clock, db as dbm, explanations, importers, lab_pages, latest_seen, phone, phone_labs, records, series, settings   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, lab, profile, bring, put, seen_as = mode.inside, made.lab, made.profile, made.bring, made.put, made.seen_as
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
    return [by("n"), by("v"), by("st")?.[0] ?? null, by("s")]; });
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
  const every = SERIES, out = {};
  // where ours leaves the page's rule: of a lab's number and words, those words that lead (of one day: the later, where both have
  // a time and unjudged ones aren't over a flagged number; else the flagged one, else the number)
  const leads = (s, show) => {
    const own = x => (show !== "new" || ltIsNew(x)), last = ckLast(s.pts.filter(p => p.ts <= state.to && own(p))), red = last.some(p => FLAG_OF(p[4]));
    const said = (s.txt || []).filter(x => own(x) && String(x[1] ?? "").trim() && zParse(x[0]) <= state.to).sort((a, b) => zParse(a[0]) - zParse(b[0]));
    // (of one day's words, unflagged ones never lead over flagged; else the later)
    const first = xs => xs.reduce((a, w) => { const f = +!!FLAG_OF(w.flag) - +!!FLAG_OF(a.flag); return f > 0 || !f && zParse(w[0]) > zParse(a[0]) ? w : a; });
    const ofDay = said.length ? first(said.filter(x => isoDay(zParse(x[0])) === isoDay(zParse(said.at(-1)[0])))) : undefined;
    if (!last.length) return {last, words: ofDay};
    const day = isoDay(last[0].ts), timed = x => String(x[0]).length > 10 && !/T12:00(:00)?$/.test(x[0]), over = x => { const d = isoDay(zParse(x[0]));
      return d !== day ? d > day : red && !FLAG_OF(x.flag) ? false : timed(x) && timed(last[0]) ? zParse(x[0]) > last[0].ts || zParse(x[0]) === last[0].ts && !red && !!FLAG_OF(x.flag) : !red && !!FLAG_OF(x.flag); };
    const latest = said.at(-1), sameDay = latest && isoDay(zParse(latest[0])) === day ? said.filter(x => isoDay(zParse(x[0])) === day && FLAG_OF(x.flag) && over(x)) : [];
    const words = sameDay.at(-1) ?? (latest && isoDay(zParse(latest[0])) === day ? latest : ofDay);
    return {last, words: words && over(words) ? words : null};
  };
  for (const [k, show, flagged] of [["all", "all", false], ["outside", "all", true], ["since", "new", false]]) {
    const of = new Map(every.filter(s => !s.watch).map(s => [s, leads(s, show)])), kept = every.map(s => s.txt);
    for (const [s, {last, words}] of of) if (last.length) s.txt = words ? [Object.assign([...words], words, zParse(words[0]) < last[0].ts ? {0: last[0][0]} : {})] : [];
      else if (words) s.txt = [words];
    out[k] = listed(show, flagged);
    out[k].extra = [...of].filter(([s, {last, words}]) => last.length && words && !FLAG_OF(words.flag) && (!flagged || last.some(p => FLAG_OF(p[4])))).map(([s]) => nice(s.name)).sort();
    // the page's sentence over the labs with something to judge by: not those whose latest has no range and no flag, or is words their report didn't flag
    const red = l => l.some(p => FLAG_OF(p[4])), ranged = l => l.some(p => refWords(p));
    const plain = [...of].filter(([s, {last, words}]) => words && !words.unknown && !FLAG_OF(words.flag) && !red(last)).map(([s]) => s);
    const bare = [...of].filter(([s, {last, words}]) => last.length && !words && !red(last) && !ranged(last)).map(([s]) => s);
    SERIES = every.filter(s => !plain.includes(s) && !bare.includes(s));
    const rest = [...of].filter(([s, x]) => SERIES.includes(s) && (x.last.length || x.words)).map(([, x]) => x);
    Object.assign(out[k], {find: listed(show, false).find, bare: bare.length, plain: plain.length, unranged: rest.some(x => x.last.some(p => !refWords(p))),
      // numbers, but none with a range or a flag, and else only words not judged: nothing's said of a range
      unrated: (bare.length || plain.length || rest.some(x => x.last.length)) && rest.length && rest.every(x => !red(x.last) && !ranged(x.last) && x.words?.unknown && !FLAG_OF(x.words.flag))});
    SERIES = every; every.forEach((s, i) => { s.txt = kept[i]; });
  }
  out.labs = labs.map(s => { const own = s.pts.filter(p => isFinite(p.ts) && typeof p[1] === "number");
    return {name: nice(s.name), charts: own.length ? run.spans.map(x => chart(s, x, own)) : null, about: explainLab(s.name), page: testPage(s.name),
      results: [...s.pts].reverse().slice(0, 50).map(p => value(s, p)), rec: labBeside(s)}; });
  return out;
}
const labBeside = s => !looseSame(nice(s.name), s.name) ? "In the records: " + s.name : null;   // (lab-panel.js)
"""


def page_code():
    taken = made.taken
    path = os.path.join(made.TMP, "labs-page.js")
    axis = re.search(r"^  const vals = .*?(?=^  const y = ckScale)", made.js("trends.js"), re.S | re.M).group(0)
    one = lambda f, *names: "".join(taken(f, rf"^const {n} = [^\n]*") for n in names)   # noqa: E731
    whole = lambda f, *names: "".join(taken(f, rf"^function {n}\(.*?^\}}") for n in names)   # noqa: E731
    with open(path, "w", encoding="utf-8") as f:
        f.write(whole("store.js", "storeRecords") + one("core.js", "nice", "msKey", "PRESET_DAYS", "isYearKey", "allSpan", "isMsKey", "msOf", "primaryMs") + "let lastPeriod;\n"
                + whole("core.js", "setPeriod")
                + one("chartkit.js", "ckFirst", "ckAt", "ckEach", "ckOne", "ckLast", "ckNum", "CK_STEPS", "CK_DAYS") + whole("chartkit.js", "ckStepTicks")
                + taken("chartkit.js", r"^function niceTicks[^\n]*") + whole("trends.js", "readText", "labSays") + one("trends.js", "byFrequency")
                + whole("latest.js", "ltAge", "ltChange", "renderLatest") + one("latest.js", "ltIsNew", "ltMatch", "ltFlagged")
                + one("lab-ledger.js", "labDec", "labChgAmt", "labChgWords", "labSure") + whole("lab-ledger.js", "labsOutWords")
                + "function axis(s, pts, steps0) {\n" + axis + "  return [lo, hi];\n}\n" + READ)
    return [*made.FILES, "explain.js", path]


def on_the_page(pages, runs):
    path = os.path.join(made.TMP, "labs-given.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)}; EXPLAIN = {json.dumps(explanations.index())}; TEST_PAGES = {json.dumps(lab_pages.index())};")
    return page_js("RUNS.map(shown)", [*page_code(), path], made.AROUND)


def as_page(v):
    return {"said": v["said"], "unit": v["unit"], "flag": v["flag_said"], "range": v["range_said"], "day": v["day"], "orig": v["reported_said"]}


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
                                  "age": a["age_said"], "old": a["old"], "isNew": a["new"]}, {k: v for k, v in b.items() if k != "id"}, at)
        # (unflagged words that lead over a lab's number: the page lists its number alone)
        words, numbers = [r for g in got["groups"] if g["name"] == phone_labs.IN_WORDS for r in g["labs"]], {r["id"] for g in groups for r in g["labs"]}
        extra = [r for r in words if not r["value"]["flag"] and r["id"].removesuffix("-words") in numbers]
        self.assertEqual(sorted(r["name"] for r in extra), sorted(page["extra"]), at)
        self.assertEqual([[r["name"], r["value"]["said"], r["value"]["flag"], r["value"]["day"]] for r in words if r not in extra],
                         [[n, v, FLAG.get(f), d] for n, v, f, d in page["words"]], at)
        said, others = page["find"], page["bare"] + page["plain"] + len(ahead)
        if said and others:
            said = said.replace("The one lab", "One lab")
        if said and (others or page["unranged"]):
            said = said.replace("No result given in numbers is", "No result with a range is")
        if said and page["unrated"]:
            said = said.split("; ", 1)[1]
        for n, has, have in ((page["bare"], "has no reference range", "have no reference range"),
                             (page["plain"], "is given in words, not flagged by its report", "are given in words, not flagged by their reports"),
                             (len(ahead), *(f"{x} only {'new ' if at[1] == 'since' else ''}results dated ahead" for x in ("has", "have")))):
            if n:
                who = f"{n} more" if said else f"{n} labs" if n > 1 else "The one lab" if others == 1 else "One lab"
                said = f"{said + ' ' if said else ''}{who} {has if n == 1 else have}."
        self.assertEqual(got["said"], said, at)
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
        self.assertEqual((by["Troponin (fictional)"]["change_said"], by["Urine marker (fictional)"]["change_said"]), ("↑ 0.003", "change not worked out"))
        self.assertEqual((by["alpha (fictional)"]["change_said"], by["alpha (fictional)"]["old"]), ("no change", True))
        self.assertEqual([v["said"] for v in (by["Ferritin"]["value"], *by["Ferritin"]["also"])], ["12", "30.25"], "both at that time, the flagged one first")
        copper = by["Copper"]
        self.assertEqual((copper["value"]["said"], copper["value"]["flag"], copper["value"]["ahead_said"], copper["change_said"]), ("80", None, None, None))
        self.assertEqual([p["day"] for p in one(pid, copper["key"], "1y")["chart"]["points"]], ["2026-10-10"], "a year ends today at the latest")
        self.assertEqual(len(one(pid, copper["key"], "all")["chart"]["points"]), 2)
        self.assertIn(" 3 more have no reference range.", got["said"])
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

    def test_words_alone(self):
        seen_as()
        pid = profile("Words", [lab("HIV 1/2 Antibody", "", [], txt=[["2026-01-10T08:00:00", "Non-reactive"], ["2025-01-10T08:00:00", "Not detected. " * 400]])])
        got = labs(pid)
        r, = rows(got)
        self.assertEqual((r["value"]["said"], r["value"]["unit"], r["value"]["place"], r["value"]["note"], r["change_said"]),
                         ("Non-reactive", "", None, "given in words, not judged here", None))
        self.assertEqual(got["said"], "No result given in numbers is outside its reference range at its latest result; HIV 1/2 Antibody: given in words, not judged here.")
        self.assertEqual(labs(pid, "outside")["none_said"], "No lab's latest result given in numbers is flagged; HIV 1/2 Antibody: given in words, not judged here.")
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
        at, not_judged = "at its latest result", "Words: given in words, not judged here."
        for labs_, said in (
                ([bare(1)], "The one lab has no reference range."), ([bare(1), bare(2)], "2 labs have no reference range."),
                ([fine, bare(1), bare(2)], f"One lab isn't outside its reference range {at}. 2 more have no reference range."),
                ([fine, fine2, bare(1)], f"None of the 2 labs is outside its reference range {at}. 1 more has no reference range."),
                ([high, bare(1), bare(2)], f"One lab is outside its reference range {at}. 2 more have no reference range."),
                ([fine, bare(1), words], f"No result with a range is outside its reference range {at}; {not_judged} 1 more has no reference range."),
                ([bare(1), words], f"{not_judged} 1 more has no reference range."), ([both], "Both (fictional): given in words, not judged here."),
                ([marked], f"The one lab is outside its reference range {at}."),
                ([ahead], "The one lab has only results dated ahead."),
                ([fine, bare(1), ahead], f"One lab isn't outside its reference range {at}. 1 more has no reference range. 1 more has only results dated ahead.")):
            pid = profile("Bare", labs_)
            self.assertEqual(labs(pid)["said"], said)
            if ahead not in labs_:   # (alone, the page has no lab in its period)
                pids[str(len(pids))] = pid
        self.agrees(pids)
        got = labs(profile("Bare", [bare(1), bare(2)]), "outside")
        self.assertEqual((got["none_said"], got["counts"]["outside"]), ("No lab's latest result is flagged. 2 have no reference range.", 0))
        pid = profile("Bare", [bare(1), fine, marked])
        notes = {s.name: one(pid, s.key)["value"]["note"] for s in ready(pid)}
        self.assertEqual(notes, {"Bare 1 (fictional)": "no reference range", "Fine (fictional)": None, "Marked (fictional)": None})

    def test_words_their_report_did_not_flag(self):
        """Not judged by anyone, so never among those not outside; flagged ones stay counted."""
        seen_as()
        day, at = "2026-05-10T08:00:00", "at its latest result"
        fine, high = lab("Fine (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]]), lab("High (fictional)", "mg/L", [[day, 15, 0, 10, "", "15"]])
        bare = lab("Bare (fictional)", "mg/L", [[day, 5, None, None, "", "5"]])
        seen = lab("Seen (fictional)", "", [], txt=[[day, "Seen"]])
        both = lab("Both (fictional)", "mg/L", [[day, 5, None, None, "", "5"]], txt=[["2026-06-10T08:00:00", "Seen"]])
        later = lab("Number first (fictional)", "mg/L", [[day, 5, 0, 10, "", "5"]], txt=[["2026-06-10T08:00:00", "Negative"]])
        plain = lambda n: lab(f"Plain {n} (fictional)", "", [], txt=[[day, "Negative"]])   # noqa: E731
        one_, not_judged = "given in words, not flagged by its report.", "given in words, not judged here."
        pids = {}
        for labs_, flagged, said in (
                ([plain(1)], (), f"The one lab is {one_}"), ([plain(1), plain(2)], (), "2 labs are given in words, not flagged by their reports."),
                ([fine, plain(1)], (), f"One lab isn't outside its reference range {at}. 1 more is {one_}"),
                ([fine, plain(1), plain(2)], (), f"One lab isn't outside its reference range {at}. 2 more are given in words, not flagged by their reports."),
                ([high, plain(1), bare], (), f"One lab is outside its reference range {at}. 1 more has no reference range. 1 more is {one_}"),
                ([plain(1), bare], (), f"One lab has no reference range. 1 more is {one_}"),
                ([plain(1), seen], (), f"Seen (fictional): {not_judged} 1 more is {one_}"),
                ([fine, later], (), f"One lab isn't outside its reference range {at}. 1 more is {one_}"),
                ([fine, plain(1), plain(2)], ("Plain 1 (fictional)",),
                 f"1 of 2 labs is outside its reference range or flagged by its report {at}. 1 more is {one_}"),
                # a number with no range under a sentence about all of them
                ([fine, both], (), f"No result with a range is outside its reference range {at}; Both (fictional): {not_judged}"),
                ([fine, seen], (), f"No result given in numbers is outside its reference range {at}; Seen (fictional): {not_judged}")):
            pid = pids[str(len(pids))] = reported("Plain", labs_, flagged, judged=("Seen (fictional)", "Both (fictional)"))
            got = labs(pid)
            self.assertEqual((got["said"], got["counts"]["outside"]), (said, sum(x is high for x in labs_) + len(flagged)))
            notes = {r["name"]: r["value"]["note"] for r in rows(got) if r["id"].endswith("-words")}
            for x in labs_:
                if x["name"].startswith(("Plain", "Number")):
                    self.assertEqual(notes[x["name"]], None if x["name"] in flagged else phone_labs.NOT_FLAGGED)
                    key = next(s.key for s in ready(pid) if s.name == x["name"])
                    self.assertEqual(one(pid, key)["value"]["note"], notes[x["name"]])
        self.agrees(pids)
        self.assertEqual(labs(reported("Plain", [plain(1)]), "outside")["none_said"], f"No lab's latest result is flagged. 1 is {one_}")

    def test_which_of_a_days_number_and_words_leads(self):
        """One rule for Labs' rows, its counts and the lab's page, the other always beside it there."""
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
                    (high, "T08:00:00", unjudged, "T08:05:00", number, 1), (high, "T08:00:00", unjudged, "", number, 1),
                    (high, "T08:00:00", plain, "T08:05:00", number, 1), (high, "T08:00:00", flagged, "T08:05:00", words, 1),
                    (in_, "T08:00:00", unjudged, "T08:05:00", words, 1), (in_, "T08:00:00", plain, "T08:05:00", words, 1),
                    (in_, "T08:00:00", unjudged, "", number, 1), (in_, "T08:00:00", flagged, "", words, 1), (high, "T08:00:00", flagged, "", number, 1),
                    (in_, "", flagged, "T08:00:00", words, 1), (in_, "", unjudged, "T18:00:00", number, 1), (high, "", flagged, "T18:00:00", number, 1),
                    (in_, "", flagged, "", words, 1), (in_, "", unjudged, "", number, 1), (high, "", unjudged, "", number, 1),
                    *((v, "T18:00:00", k, "T08:00:00", number, 1) for v in (in_, high) for k in (flagged, unjudged, plain)),
                    # of two days, the later leads, and an earlier number is beside it
                    (high, "T08:00:00", unjudged, "2026-05-11", words, 1), (in_, "T08:00:00", flagged, "2026-05-09T09:00:00", number, 0)):
                case = (zone, value, at, kind, said_at)
                texts = [[said_at if len(said_at) > 9 else "2026-05-10" + said_at, "Detected"]]
                x = lab(name, "mg/L", [["2026-05-10" + at, value, 0, 10, "", str(value)]], txt=texts)
                pid = pids[str(case)] = reported("One day", [x], (name,) if kind == flagged else (), (name,) if kind == unjudged else ())
                got = labs(pid)
                shown = rows(got)
                self.assertEqual([r["id"].endswith("-words") for r in shown], [False, True] if lead else [False], case)
                self.assertEqual(got["counts"]["outside"], int(value == high or lead and kind == flagged), case)
                self.assertEqual([r["name"] for r in rows(labs(pid, "outside"))], [name] * len(shown) if got["counts"]["outside"] else [], case)
                page = one(pid, shown[0]["key"])
                self.assertEqual(page["value"], shown[-1]["value"], case)
                self.assertEqual(page["value"]["said"], "Detected" if lead else str(value), case)
                self.assertEqual(page["beside"] and page["beside"]["value"]["said"], (str(value) if lead else "Detected") if beside else None, case)
                if lead:
                    self.assertEqual(page["beside"]["value"], shown[0]["value"], case)
            self.agrees(pids, [("reported", zone)], ("2y",))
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
                # after an earlier day's number, which is what's beside
                ("2026-05-09T08:00:00", "2026-05-10T08:00:00", True, "2026-05-10T08:05:00", "Detected", "5")):
            case = (number, first, flagged, second)
            x = lab(name, "mg/L", [[number, 5, 0, 10, "", "5"]] if number else [], txt=[[first, "Detected"], [second, "Hemolyzed"]])
            pid = pids[str(case)] = reported("Words of a day", [x], (name,) if flagged else ())
            got, page = labs(pid), one(pid, ready(pid)[0].key)
            self.assertEqual((page["value"]["said"], page["beside"] and page["beside"]["value"]["said"]), (lead, beside), case)
            self.assertEqual(rows(got)[-1]["value"], page["value"], case)
            self.assertEqual(got["counts"]["outside"], int(flagged and lead == "Detected"), case)
        self.agrees(pids)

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
                         (1, "One lab is outside its reference range at its latest result. 1 more has only results dated ahead."))
        self.assertEqual((sugar["value"]["said"], sugar["value"]["ahead_said"], sugar["change_said"], sugar["change_since"]), ("150", None, "↑ 10", "2026-09-10"))
        self.assertEqual((only["value"]["said"], only["value"]["ahead_said"], only["change_said"], only["age_said"]), ("150", "Dated ahead", None, "dated ahead of today"))
        self.assertEqual([r["name"] for r in rows(labs(pid, "outside"))], ["Sugar (fictional)"])
        page = one(pid, sugar["key"])
        self.assertEqual((page["value"], page["span"], len(page["chart"]["points"])), (sugar["value"], "2y", 2))
        self.assertEqual([(r["value"]["said"], r["value"]["ahead_said"]) for r in page["results"]], [("80", "Dated ahead"), ("150", None), ("140", None)])
        page = one(pid, sugar["key"], "all")
        self.assertEqual([p["ahead_said"] for p in page["chart"]["points"]], [None, None, "Dated ahead"])
        self.assertEqual(page["chart"]["said"], "Sugar (fictional): 3 results, latest 150 mg/dL, 1 dated ahead, 2 outside reference range.")
        page = one(pid, only["key"])
        self.assertEqual((page["value"], page["span"], page["chart"]["said"]),
                         (only["value"], "all", "Only (fictional): 2 results, 2 dated ahead, 1 outside reference range."))
        # today, by the person's own zone: 21 November at 01:00 in Tokyo is still ahead in New York
        pid = profile("Zones", [lab("Sugar (fictional)", "mg/dL", [["2026-11-21T01:00:00+09:00", 80, 70, 99, "", "80"], ["2026-11-20T23:30:00", 81, 70, 99, "", "81"]])])
        self.assertEqual(rows(labs(pid))[0]["value"]["said"], "81")
        # words dated ahead of a number don't lead its page
        pid = profile("Words ahead", [lab("Virus (fictional)", "mg/L", [["2026-01-10T08:00:00", 5, 0, 10, "", "5"]], txt=[["2062-05-10T08:00:00", "Detected"]])])
        page = one(pid, ready(pid)[0].key)
        self.assertEqual((page["value"]["said"], page["beside"], page["texts"][0]["value"]["ahead_said"]), ("5", None, "Dated ahead"))
        # the one new result dated ahead: its lab is listed as having something new, with what it had
        pid = profile("New ahead", [lab("Sugar (fictional)", "mg/dL", [["2026-10-10T08:00:00", 150, 70, 99, "", "150"]])])
        latest_seen.leave(made.DB, made.UID, pid, 10**9)
        bring(pid, [lab("Sugar (fictional)", "mg/dL", [["2062-10-12T08:00:00", 80, 70, 99, "", "80"]])])
        got = labs(pid, "since")
        self.assertEqual((got["counts"]["since"], rows(got)[0]["value"]["said"], got["said"]), (1, "150", "The one lab has only new results dated ahead."))

    def test_two_rows_with_one_key(self):
        """Rare (series.find): each row still has an id of its own, the same whatever the list shows."""
        p = series.Point(0, "1970-01-01", 1.0, "1", None, 0.5, "≤ 0.5", "high", None, "", False, 0, None)
        ss = [series.Series("k", n, "Other", "", (p,), (series.Text(1, "1970-01-01", "Seen", "flagged", None, False, False, "", False),), ("k",), n, "") for n in ("A", "B", "C")]
        ids = phone_labs._ids(ss)
        self.assertEqual([ids[id(s)] for s in ss], ["k", "k-2", "k-3"])
        day = datetime.date(2026, 1, 1)
        got = [phone_labs._said_row(r, last, ids[id(r.s)], day, False)["id"] for _, rs in phone_labs._grouped(phone_labs._rows(ss, series.zone(made.DB, made.UID), day)) for r, last in rs]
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
        self.assertEqual(got["results"][0]["value"]["reported_said"], "Reported 131 g/L, ref 120–155")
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
        for flag, said, note in (("A", "flagged", None), (None, None, phone_labs.NOT_JUDGED)):
            pid = profile("Later words", event(flag) if flag else [lab("Virus (fictional)", "mg/L", number, txt=texts)])
            all_ = rows(labs(pid))
            self.assertEqual([r["id"].endswith("-words") for r in all_], [False, True])
            got = one(pid, all_[-1]["key"])
            self.assertEqual([got["value"][k] for k in ("said", "flag", "note", "day")], ["Detected", said, note, "2026-05-10"])
            self.assertEqual((got["change_said"], got["age_said"]), (None, "6 months ago"))
            self.assertEqual(got["value"], all_[-1]["value"])
            self.assertEqual((got["beside"]["value"]["said"], got["beside"]["change_said"], got["beside"]["age_said"]), ("5", "↑ 1", "10 months ago"))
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
        other = made.prof.create_profile(made.DB, "Someone else's (fictional)")
        self.assertEqual(inside("GET", f"/api/profiles/{other}/phone/labs").status_code, 404)

    def test_the_fixed_words_are_the_pages(self):
        says = json.loads(re.search(r"^const EXPLAIN_SAYS = (\{.*\});", made.js("explain.js"), re.M).group(1))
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
