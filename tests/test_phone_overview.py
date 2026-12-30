#!/usr/bin/env python3
"""The phone app's Overview (server/phone_overview.py, server/routes_phone_overview.py), against the web page's own code:
www/js/overview.js run whole in node on the same records at the same moment. Its headline (ovHeadline, drawFinding), the
draw that's about (ovLastDraw), the labs outside their range with their values and words (ovKeyLabs, ovLeftOut), the next
appointment, and an import's records counted (news.js newsCountsLine). For every made-up sample, ten years of records and
made-up records with a case for each rule, in three choices of units, zones and date formats.

Then: random records with corrections by hand, links, several imports, zones and midnights, held to two rules, the headline
against the list and Labs: that nothing is outside is said only where nothing speaks against it, and what's counted is named
(Walk); what can't be judged is said so; a draw today late in the evening, dated ahead, of one result, of words alone, partly hidden; today's doses are
Medications' own and logged from here; what's new till it's seen; the backup; two profiles; no records; who may ask; how big
an answer is and how long it takes. Fictional data only.

  python3 tests/test_phone_overview.py                         # the walk over WALK profiles, the same ones each time
  OVERVIEW_WALK=20000 python3 tests/test_phone_overview.py     # over more
"""
import collections, datetime, json, logging, os, random, re, shutil, time, unittest
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

ENV = dict(os.environ)
import test_series as made   # noqa: E402  (its records and its way into the page's code; the app is phone mode's)
os.environ.clear()
os.environ.update(ENV)

import make_samples   # noqa: E402
from pagejs import page_js   # noqa: E402
from test_phone_labs import loose, phoned, unmarked   # noqa: E402
from server import clock, crossmatch, crypto, db as dbm, edits, importers, med_reminders, medications, phone, phone_backup, phone_labs, phone_meds, phone_more, phone_overview, records, series, settings, units   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, lab, profile, bring, put = mode.inside, made.lab, made.profile, made.bring, made.put
WALK = int(os.environ.get("OVERVIEW_WALK") or 60)   # profiles in the walk
NOW = "2026-11-20T17:00:00+00:00"   # noon in New York, a few days after the ten years end
WAYS = [("reported", "America/New_York", "mdy"), ("conventional", "", "dmy"), ("si", "Asia/Tokyo", "ymd")]
DEFAULT_KEYS = settings.get_def("overview.keyLabs").default
WILLOW = "epic-mychart/willowbrook-export"   # two potassium results at one time in it, the flagged one first
MARK = {"high": "▲ High", "low": "▼ Low", "flagged": "◆ Flagged"}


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


def at(iso):
    """The app's clock stopped then."""
    t = datetime.datetime.fromisoformat(iso).timestamp()
    return mock.patch.object(clock, "time", lambda: t)   # weakened: the clock stopped at one moment


def TODAY():
    return settings.local_now(made.DB, made.UID).date()


def seen_as(units="reported", zone="America/New_York", fmt="mdy"):
    made.seen_as(units, zone)
    put(dates__format=fmt)


# ---------------------------------------------------------------- the page

PRE = made.AROUND + f"""
el = (tag, attrs, ...kids) => {{ const x = {{tag, attrs: attrs || {{}}, kids: kids.flat(Infinity).filter(k => k != null && k !== false), dataset: {{}}}};
  x.append = (...k) => x.kids.push(...k.flat(Infinity).filter(y => y != null && y !== false)); return x; }};
var MILESTONES = [], DEFAULT_SETTINGS = {{overview: {{keyLabs: {json.dumps(DEFAULT_KEYS)}}}}}, MEDS = [], HEAD = null, icon = () => null, primaryMs = () => null,
  explainTermsButton = () => null, explainButton = () => null, aboutWords = () => null, shownTabs = () => ["labs", "medications"], tabHead = (head, ...lead) => {{ HEAD = [head, lead]; }},
  matchMedia = () => ({{matches: false, addEventListener() {{}}}}), todayDoses = () => null, supplyLoad = () => {{}};
"""
READ = r"""applyUnitsToRows = () => {}; labTile = () => null;
const said = x => x == null ? "" : typeof x !== "object" ? String(x) : (x.attrs.text ?? "") + x.kids.map(said).join(""), under = x => typeof x === "object" && x ? [x, ...x.kids.flatMap(under)] : [];
const has = (x, c) => (x.attrs.class || "").split(" ").includes(c);
function shown(run) {
  Date.now = () => run.now; useDates(run.zone, run.fmt); CFG = run.cfg; MILESTONES = [];
  const data = JSON.parse(PAGES[run.page]);
  for (const s of data.labs) s.n ??= s.pts.length;   // (every importer counts them; made-up labs may not)
  storeRecords(data);
  for (const s of SERIES) s.pts = s.pts.filter(p => isFinite(p.ts)).sort((a, b) => a.ts - b.ts);   // (oldest first, as there; a time it can't read is in no view)
  for (const s of SERIES) s.txt = (s.txt || []).filter(x => String(x[1] ?? "").trim());   // (a result of no words is no lab's latest, as on Labs: latest.js)
  const draw = ovLastDraw(), end = ovTodayEnd(); HEAD = null; ovHeadline(draw);
  const box = under(ovKeyLabs(draw)[0]).find(x => x.attrs.id === "ovOut");
  return {head: HEAD[0], next: said({attrs: {}, kids: HEAD[1]}), draw: draw && fmtD(draw),
    rows: under(box).filter(x => has(x, "ov-row")).map(x => ["n", "v", "r", "s"].map(c => { const y = x.kids.find(k => has(k, c)); return y ? said(y).trim() : ""; })),
    said: box.kids.filter(x => !has(x, "ov-row")).map(said)};
}
"""


def page_code():
    taken, path = made.taken, os.path.join(made.TMP, "overview-page.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(taken("store.js", r"^function storeRecords\(data\) \{.*?^\}") + taken("core.js", r"^const nice = [^\n]*")
                + "".join(taken("chartkit.js", rf"^const {n} = [^\n]*") for n in ("ckFirst", "ckAt", "ckEach", "ckOne", "ckLast"))
                + "".join(taken("meds.js", rf"^const {n} = [^\n]*") for n in ("medRuns", "mrCurrent", "mrStarted")) + taken("medications.js", r"^function medSince\(.*?^\}") + READ)
    return [*made.FILES, "lab-ledger.js", "overview.js", "news.js", path]


def on_the_page(pages, runs):
    path = os.path.join(made.TMP, "overview-given.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"var PAGES = {json.dumps(pages)}, RUNS = {json.dumps(runs)};")
    return page_js("RUNS.map(shown)", [*page_code(), path], PRE)


def overview(pid):
    return phone_overview.overview(made.DB, pid, made.UID)


def ask(pid):
    r = inside("GET", f"/api/profiles/{pid}/phone/overview")
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def plain(text):
    return text and text.replace("\u00a0", " ")


WORDS = r"(?:^|; )((?:[^;:]|: (?!given|latest))*): given in words, not judged here"


def named(text):
    """The labs a sentence of the page's names as in words: (the names, how many more)."""
    m = re.search(WORDS, text)
    names = re.split(", | and (?=[\\d,]+ more$)", m[1]) if m else []
    more = int(names.pop().split()[0].replace(",", "")) if names and re.fullmatch(r"[\d,]+ more", names[-1]) else 0
    return names, more


def head_as(text, card):
    """The page's headline in the phone's words: a draw is its day, and the labs in words are counted, or left to the card where that has all of them."""
    days = lambda m: re.sub(r"^((?:\w+ )?[^,;]+?)(?:, [^,;]+?){2,} and ([^,;]+)$", r"\1 to \2", m[1])   # noqa: E731
    text = re.sub(r"\bfrom the ([^;]*?) draws?(?= is| are|,|;|$)", lambda m: "from " + days(m), text)
    text = re.sub("^No result given in numbers from", "No number from", text).replace("given in numbers from", "in numbers from").replace("results given in numbers came", "results in numbers came")
    (names, more), (there, others) = named(text), next((x for x in map(named, card) if x[0]), ([], 0))
    if set(names) <= set(there) and (not more or more <= others):
        text = re.sub(WORDS, "", text)
    return phoned(text)


def notes_as(card):
    """What the page's card says, in the phone's words: the labs in words have a note of their own, after those of one flagged before."""
    out, worded = [], None
    for i, x in enumerate(card):
        x = re.sub(r"^Outside its reference range( or flagged)?.*?( \([\d,]+\):)$", r"Outside range\1\2", x)
        x = unmarked(x)
        names, more = named(x.removesuffix("."))
        if not names:
            if worded and "latest given in words" not in x:
                worded = out.append(worded)
            out.append(x)
            continue
        n, x = len(names) + more, re.sub(WORDS, "", x)
        worded = f"{n} result{' is' if n == 1 else 's are'} in words, so Sanguity can't compare {'it' if n == 1 else 'them'} with a range: {', '.join(names)}{f' and {more} more' if more else ''}"
        x = x.replace("No result given in numbers is", "No number is")
        if x not in (".", "", f"{phone_overview.NONE_IN_NUMBERS}."):
            out.append(x)
    return out + ([worded] if worded else [])


class Same(unittest.TestCase):
    maxDiff = 3000

    def agrees(self, pids, ways=WAYS):
        """Each profile's Overview as the page has it, in each way; how many labs that listed."""
        pages, runs, mine = [], [], []
        for name, pid in pids.items():
            pages.append(records.page(made.DB, pid)[0].decode())
            for way in ways:
                seen_as(*way)
                runs.append({"page": len(pages) - 1, "zone": way[1], "fmt": way[2], "cfg": settings.merged(made.DB, pid, made.UID), "now": int(clock.time() * 1000)})
                mine.append(((name, way), overview(pid)))
        for (where, got), page in zip(mine, on_the_page(pages, runs), strict=True):
            self.same(got, page, where)
        return sum(len(got["outside"]) for _, got in mine)

    def same(self, got, page, where):
        self.assertEqual(got["under"] if page["draw"] else None, page["draw"] and f"Latest results {page['draw']}", where)
        if page["head"]:   # (of more than three days the first and the last are named here)
            self.assertEqual(loose(plain(got["headline"])), loose(head_as(plain(page["head"]), page["said"])), where)
        rows = []
        for r in got["outside"]:
            v = r["value"]
            word = " ".join(x for x in (v["said"], v["unit"], MARK[v["flag"]], (v["reported_said"] or "").replace("Reported", "reported").replace(", range ", ", ref ")) if x)
            rng = v["range_said"] or ""
            rows.append([r["name"], word, rng and "ref " + re.sub("^Range:? ", "", rng), r["said"]])
        self.assertEqual([[re.sub(" +", " ", x) for x in r] for r in rows], [[re.sub(" +", " ", x) for x in r] for r in page["rows"]], where)
        # (with none in the list and nothing more to say of that, it's the empty list that says so)
        # weakened: its number is the page's list's there, and Labs' own here; the list's, with those a note counts, is held to the page's
        listed = len({r["key"] for r in got["outside"]}) + sum(int(m[1]) for n in got["outside_notes"] if (m := re.fullmatch(r"(\d+) more in Labs\.", n)))
        said = [re.sub(r"\d+\)$", f"{listed})", got["outside_said"]) + ":"] if got["outside_said"] else [] if got["outside_notes"] and not got["outside_notes"][0].endswith("in Labs.") and "other lab" not in got["outside_notes"][0] else [f"{phone_overview.NOTHING}."]
        card = notes_as(page["said"])
        if said and any("other lab" in n and "or flagged by" in n for n in got["outside_notes"]):   # (nor does the page's heading say it of those)
            said, card = ([x[0].replace(" or flagged (", " ("), *x[1:]] for x in (said, card))
        self.assertEqual(said + got["outside_notes"], card, where)
        self.assertEqual(got["next"]["said"] if got["next"] else "", page["next"], where)


    def as_labs(self, pid):
        """What must stay true above all: where Labs shows a flagged latest result from the latest draw, the headline never
        says nothing is outside, and the lab is listed. Read from Labs' own rows. Returns how many such labs."""
        seen_as()
        got, (draw, ss) = ask(pid), self.draw_of(pid)
        head = plain(got["headline"])
        if draw is None:
            return 0
        rows = [r for r in phone_labs._rows(ss, series.zone(made.DB, made.UID), TODAY()) if phone_labs._flagged(r)]
        day = series.zone(made.DB, made.UID).day(draw)
        # from that draw: of its day, or within two days of it where the lab has none of its day
        near = lambda r, p: p.day == day or not p.hidden and not p.moved and abs(p.t - draw) <= 2 * series.DAY_MS \
            and all(q.day != day for q in [*r.s.points, *r.s.texts])   # noqa: E731
        out = [r for r in rows if not r.before and any(near(r, p) and p.flag in ("low", "high") for p in r.last)]
        odd = [r for r in rows if r not in out and any(near(r, p) and p.flag for p in [*([] if r.before else r.last), *filter(None, [r.words])])]
        if out:
            said = re.match(r"(\d+) of \d+ (results (in numbers )?from |labs)|The one (lab is|result (in numbers )?from) ", head)
            self.assertTrue(said, head)
            self.assertGreaterEqual(int(said[1] or 1), len(out), head)
        if odd:
            self.assertRegex(head, "flagged (on|by) (its|their) report")
        if len(got["outside"]) < 14:
            self.assertLessEqual({r.s.key for r in out + odd}, {r["key"] for r in got["outside"]}, head)
        return len(out + odd)

    def draw_of(self, pid):
        """(when the latest draw up to today was, its labs)"""
        zone, today = series.zone(made.DB, made.UID), TODAY().isoformat()
        got = records.page(made.DB, pid)
        times = [zone.instant(e["t"]) for e in json.loads(got[0])["events"] if e["k"] == "lab"] if got else []
        return max((t for t in times if t is not None and zone.day(t) <= today), default=None), series.ready(made.DB, pid, TODAY(), made.UID)

    def edited(self, pid, day, action, **kw):
        ev = next(e for e in json.loads(records.page(made.DB, pid)[0])["events"] if e["k"] == "lab" and e["t"] == day)
        with dbm.transaction(made.DB):
            edits.add(made.DB, pid, made.UID, action, ev["id"], **kw)


class Agrees(Same):
    def test_agrees_with_the_page_on_every_sample(self):
        pids = {}
        for imp, case, _ in make_samples.CASES:
            data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
            pid = pids[f"{imp}/{case}"] = profile(case)
            bring(pid, data, fmt=imp)
            if data.get("labs"):
                bare = pids[f"{imp}/{case}, its reports' ranges alone"] = profile(case)
                bring(bare, data, fmt=imp)
                made.own_ranges(pid)
        self.assertGreater(len(pids), 30)
        self.assertGreater(self.agrees(pids), 60)
        for pid in pids.values():
            self.as_labs(pid)
        # and as if each was opened on the day of its latest draw, so "today" has results
        for name, pid in pids.items():
            days = [e["t"][:10] for e in json.loads(records.page(made.DB, pid)[0])["events"] if e["k"] == "lab" and re.match(r"\d{4}-\d\d-\d\d", e["t"])]
            if days and "alone" not in name:
                with at(f"{max(days)}T17:00:00+00:00"):
                    self.agrees({name: pid}, WAYS[:1])
                    self.as_labs(pid)

    def test_agrees_with_the_page_on_ten_years(self):
        pid = made.ten_years()
        self.assertGreater(self.agrees({"ten years": pid}), 5)
        self.as_labs(pid)
        with at("2024-03-01T17:00:00+00:00"):   # (most of its records dated ahead)
            self.as_labs(pid)
        put(pid, overview__keyLabs=["Ferritin", "Hemoglobin", "Not here"])
        self.assertGreater(self.agrees({"ten years": pid}), 5)

    def test_agrees_with_the_page_on_every_rule(self):
        pid = made.made_up()
        draws = [{"id": n, "t": t, "k": "lab", "title": "Labs"} for n, t in enumerate(("2026-04-10T08:00:00", "2026-07-10T08:00:00"), 1)]
        many = [lab(f"Marker {i:02d} (fictional)", "mg/L", [[f"2026-{day}T08:00:00", i, 20, 30, "", str(i)] for day in ("05-01", "06-30", "07-09")[i % 3:]]) for i in range(17)]
        bring(pid, {"events": draws, "details": {}, "labs": [
            *many, lab("No range (fictional)", "mg/L", [["2026-07-10T08:00:00", 5, None, None, "", "5"]]),
            lab("Old and low (fictional)", "mg/L", [["2020-01-10T08:00:00", 5, 6, 9, "", "5"], ["2021-01-10T08:00:00", 5, 6, 9, "", "5"]]),
            lab("Toxin (fictional)", "", [], txt=[["2026-07-10T08:00:00", "Detected"]])]})
        got = {}
        for keys in (DEFAULT_KEYS, ["Old and low (fictional)", "HIV 1/2 Antibody", "Hemoglobin", "Hemoglobin (mmol/L)"], ["Hemoglobin", "Glucose"], []):
            put(pid, overview__keyLabs=keys)
            self.agrees({"made up": pid})
            seen_as()
            got[len(keys)] = overview(pid)
        old = next(r for r in got[4]["outside"] if r["name"] == "Old and low (fictional)")
        self.assertEqual(old["said"], "Low on the last 2 results, since Jan 10, 2020, not repeated since")
        self.assertNotIn(old["name"], [r["name"] for r in got[2]["outside"]])
        self.assertTrue(any("more in Labs." in n for n in got[4]["outside_notes"]))
        self.assertTrue(any("other lab" in n for n in got[0]["outside_notes"]))
        self.assertEqual(len(got[4]["outside"]), 14)
        self.assertIn(" 1 of 19 results in numbers came with no reference range", got[4]["headline"])
        self.assertTrue([r for r in got[4]["outside"] if r["id"].endswith("-words")], "one flagged in words")


def drawn(day, *labs, **more):
    """An import of a lab draw's event at each of day's times and its labs."""
    days = [day] if isinstance(day, str) else day
    return {"events": [{"id": n, "t": t, "k": "lab", "title": "Labs"} for n, t in enumerate(days, 1)], "details": {}, "labs": list(labs), **more}


def one(name, t, v=5, lo=1, hi=9, flag="", **kw):
    return lab(name, "mg/L", [[t, v, lo, hi, flag, str(v)]], **kw)


def decide_same(pid, same=True):
    """Every possible match the records list decided to be the same result, or not. Returns how many."""
    data, n = json.loads(records.page(made.DB, pid)[0]), 0
    for x in data.get("possible") or []:
        found = [next((s, n) for s in data["labs"] if (s["imp"], units.test_of(s)) == (side["imp"], side["name"])
                      for n, p in enumerate(s["pts"]) if p[0] == side["t"] and crossmatch._shown(p) == side["value"]) for side in (x["a"], x["b"])]
        with dbm.transaction(made.DB):
            crossmatch.decide(made.DB, pid, made.UID, *crossmatch.pair_keys(*found[0], *found[1]), same, [{k: v for k, v in x[y].items() if k != "row"} for y in "ab"])
        n += 1
    return n


class Headline(Same):
    def says(self, *imports, ways=WAYS, page=True):
        """(the headline, the answer) of a profile of these imports; page: whether the page says the same."""
        pid = profile("Says", *imports)
        if page:
            self.agrees({"says": pid}, ways)
        self.as_labs(pid)
        got = ask(pid)
        self.assertNotIn("in range", got["headline"])
        return plain(got["headline"]), got

    def test_a_draw_tonight(self):
        """At 23:40 in New York, one drawn at 23:30: today's, though it's tomorrow in UTC."""
        t = "2026-11-19T23:30:00-05:00"
        with at("2026-11-19T23:40:00-05:00"):
            head, got = self.says(drawn(["2026-11-01T08:00:00", t], one("Zinc", "2026-11-01T08:00:00"), one("Zinc", t, 12), one("Iron", t)))
            self.assertEqual((got["day"], head, got["under"]), ("2026-11-19", "1 of 2 results from Nov 19 is outside its reference range", "Latest results Nov 19, 2026"))
            self.assertEqual([(r["name"], r["value"]["said"], r["value"]["day"], r["said"]) for r in got["outside"]], [("Zinc", "12", "2026-11-19", "High on Nov 19, 2026")])

    def test_one_result(self):
        t = "2026-11-19T08:00:00"
        self.assertEqual(self.says(drawn(t, one("Zinc", t)))[0], "Nothing from Nov 19 is outside its reference range")
        self.assertEqual(self.says(drawn(t, one("Zinc", t, 12)))[0], "The one result from Nov 19 is outside its reference range")

    def test_what_has_no_range_is_named(self):
        t = "2026-11-19T08:00:00"
        a, b, c = one("Zinc", t), one("Iron", t, lo=None, hi=None), one("Lead", t, lo=None, hi=None)
        self.assertEqual(self.says(drawn(t, b))[0], "1 result from Nov 19, none with a reference range")
        self.assertEqual(self.says(drawn(t, a, b))[0], "Nothing from Nov 19 is outside its reference range; 1 of 2 results came with no reference range")
        bound = lab("Marker (fictional)", "mg/L", [[t, 60, 15, 60, "", "<60"]])
        self.assertEqual(self.says(drawn(t, a, bound))[0],
                         "Nothing from Nov 19 is outside its reference range; 1 given only as above or below a number may be in or out of its range")
        self.assertEqual(self.says(drawn(t, one("Zinc", t, 12), b, c))[0], "1 of 3 results from Nov 19 is outside its reference range; 2 of 3 results came with no reference range")
        self.assertEqual(self.says(drawn(t, one("Zinc", t, lo=None, hi=None, flag="A"), b))[0],
                         "Nothing from Nov 19 is outside its reference range; 1 is flagged on its report; 1 of 2 results came with no reference range")

    def test_words_alone(self):
        """A draw of results in words has no number to speak of: the labs are said as Labs says them, and what can't be judged is."""
        t, words = "2026-11-19T08:00:00", lab("Culture (fictional)", "", [], txt=[["2026-11-19T08:00:00", "Growth seen"]])
        head, got = self.says(drawn(t, words))
        self.assertEqual(head, "No number is outside its reference range")
        self.assertEqual((got["under"], got["outside"]), ("Latest results Nov 19, 2026", []))
        head, got = self.says(drawn(t, words, one("Zinc", "2024-01-01T08:00:00", 12), one("Iron", "2024-01-01T08:00:00", lo=None, hi=None)))
        self.assertEqual(head, "1 of 3 labs is outside its reference range at its latest result; 1 of 3 came with no reference range")
        self.assertEqual(self.says(drawn(t, words, one("Zinc", t)))[0],
                         "No number from Nov 19 is outside its reference range")
        self.assertEqual(self.says(drawn(t, words, one("Zinc", t, lo=None, hi=None)))[0],
                         "1 result in numbers from Nov 19, none with a reference range")
        self.assertEqual(self.says(drawn([], one("Zinc", t, lo=None, hi=None)))[0], "The one lab has no reference range at its latest result")

    def test_dated_ahead(self):
        """Never the latest, however far ahead its day was typed."""
        t, ahead = "2026-11-19T08:00:00", "2028-02-29T08:00:00"
        head, got = self.says(drawn([t, ahead], one("Zinc", t), one("Zinc", ahead, 12), one("Iron", ahead, 12)))
        self.assertEqual((head, got["under"], got["outside"]), ("Nothing from Nov 19 is outside its reference range", "Latest results Nov 19, 2026", []))
        head, got = self.says(drawn(ahead, one("Zinc", ahead, 12), one("Iron", ahead, 12)))
        self.assertEqual((head, got["under"], got["outside"], got["outside_notes"]), ("2 labs have only results dated after today", None, [], ["Every lab result is dated ahead of today."]))
        # tonight's in New York is today's there; with the phone in Tokyo's tomorrow it's still not ahead
        head, _ = self.says(drawn("2026-11-20T23:30:00", one("Zinc", "2026-11-20T23:30:00", 12)))
        self.assertIn("from Nov 20 ", head)
        head, _ = self.says(drawn("2026-11-21T00:30:00", one("Zinc", "2026-11-21T00:30:00", 12)))
        self.assertEqual(head, "The one lab has only results dated after today")

    def test_two_draws_a_day(self):
        a, b = "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        head, got = self.says(drawn([a, b], one("Zinc", a, 12), one("Zinc", b), one("Iron", a, 12), one("Lead", b, lo=6)))
        self.assertEqual(head, "3 of 4 results from Nov 19 are outside their reference range")
        self.assertEqual([r["name"] for r in got["outside"]], ["Iron", "Lead"], "zinc was back in its range that evening")
        # two at one time: the flagged one is the lab's latest
        self.assertIn("1 of 2 results", self.says(drawn(a, one("Zinc", a, 12)), drawn(a, one("Zinc", a, 5)))[0])

    def test_a_draw_partly_hidden(self):
        """One of a draw's results hidden by hand, then the whole draw."""
        t = "2026-11-19T08:00:00"
        events = [{"id": 1, "t": t, "k": "lab", "title": "Labs"}, *({"id": n, "t": t, "k": "labitem", "title": x} for n, x in ((2, "Zinc"), (3, "Iron"))),
                  {"id": 4, "t": "2026-01-10T08:00:00", "k": "lab", "title": "Labs"}]
        rows = {str(n): {"type": "result", "rows": [[x, v, "mg/L", "1-9", ""]]} for n, x, v in ((2, "Zinc", "12"), (3, "Iron", "5"))}
        pid = profile("Hidden", {"events": events, "details": {"1": {"type": "labday", "ids": [2, 3]}, **rows}, "labs": [one("Zinc", t, 12), one("Iron", t)]})
        seen_as()
        was = ask(pid)
        for title, k in (("Zinc", "labitem"), ("Labs", "lab")):
            ev = next(e for e in json.loads(records.page(made.DB, pid)[0])["events"] if e["title"] == title and e["t"] == t)
            self.assertEqual(ev["k"], k)
            with dbm.transaction(made.DB):
                edits.add(made.DB, pid, made.UID, "hide", ev["id"])
            self.as_labs(pid)
            seen_as()
            got = ask(pid)
            self.assertEqual(got["outside"], was["outside"], "its result stays in Labs, on no lab day")
            # (the page counts zinc as the latest draw's still: here it's no draw's, and as it's high no draw is said to have nothing outside)
            self.assertEqual(plain(got["headline"]), "1 of 2 labs is outside its reference range at its latest result")
            self.assertEqual(got["under"], "Latest results Nov 19, 2026" if k == "labitem" else "Latest results Jan 10, 2026, with no results here")
        self.assertNotIn("hidden", json.dumps(got) + json.dumps(phone_labs.labs(made.DB, pid, made.UID)))

    def draw_events(self, t, rows, first=1):
        """(the events of a draw at t, its details), rows: {a lab: its value}"""
        n = {x: first + i for i, x in enumerate(rows, 1)}
        return [{"id": first, "t": t, "k": "lab", "title": "Labs"}, *({"id": i, "t": t, "k": "labitem", "title": x} for x, i in n.items())], \
            {str(first): {"type": "labday", "ids": [*n.values()]}, **{str(i): {"type": "result", "rows": [[x, rows[x], "mg/L", "1-9", ""]]} for x, i in n.items()}}

    def test_a_hidden_draws_results_are_from_no_other(self):
        """The draw before it had zinc high: said so, not that nothing was, by the hidden one's zinc and iron."""
        a, b = "2026-01-10T08:00:00", "2026-11-19T08:00:00"
        (e1, d1), (e2, d2) = self.draw_events(a, {"Zinc": "12"}), self.draw_events(b, {"Zinc": "5", "Iron": "5"}, 10)
        data = {"events": e1 + e2, "details": {**d1, **d2}, "labs": [lab("Zinc", "mg/L", [[a, 12, 1, 9, "", "12"], [b, 5, 1, 9, "", "5"]]), one("Iron", b)]}
        pid = profile("Hidden", data)
        self.edited(pid, b, "hide")
        seen_as()
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), got["under"]), ("The one result from Jan 10 is outside its reference range", "Latest results Jan 10, 2026"))

    def test_a_draw_hidden_the_day_before(self):
        """No draw, so its high zinc isn't said to be the next day's; it's in the list, on its own day, as on Labs, and said to be of a
        draw that was hidden. Nor is it said that nothing is outside, over a list with zinc in it."""
        a, b = "2026-11-18T08:00:00", "2026-11-19T08:00:00"
        (e1, d1), (e2, d2) = self.draw_events(a, {"Zinc": "12"}), self.draw_events(b, {"Iron": "5"}, 10)
        pid = profile("Before", {"events": e1 + e2, "details": {**d1, **d2}, "labs": [one("Zinc", a, 12), one("Iron", b)]})
        seen_as()
        self.assertEqual(plain(ask(pid)["headline"]), "1 of 2 results from Nov 18 and Nov 19 is outside its reference range")
        self.edited(pid, a, "hide")
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), [(r["name"], r["value"]["day"], r["said"]) for r in got["outside"]]),
                         ("1 of 2 labs is outside its reference range at its latest result", [("Zinc", a[:10], "High on Nov 18, 2026, from lab results you hid")]))
        self.as_labs(pid)

    def test_what_leads_a_day_as_on_labs(self):
        """Within a day Labs' own rule says which result is a lab's: a later one hides no flagged one unless it's known to be
        later and within its range. The headline counts each. (The page goes by the time alone.)"""
        day, am, pm = "2026-11-19", "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        out = "1 of 2 results from Nov 19 is outside its reference range"
        one_draw = lambda *pts, **kw: drawn(am, lab("Zinc", "mg/L", [[t, v, lo, hi, flag, said] for t, v, lo, hi, flag, said in pts], **kw))   # noqa: E731
        high, fine = lambda t: (t, 12, 1, 9, "", "12"), lambda t: (t, 5, 1, 9, "", "5")   # noqa: E731
        for what, records_, head, shown in (
                ("12 by its day alone, 5 at 17:00", [one_draw(high(day)), one_draw(fine(pm))], out, ["12"]),
                ("12 at 08:00, 5 at 17:00", [one_draw(high(am)), one_draw(fine(pm))], out, []),
                ("12 at 08:00, <5 at 17:00", [one_draw(high(am), (pm, 5, 1, 9, "", "<5"))], out + "; 1 given only as above or below a number may be in or out of its range", ["12"]),
                ("12 at 08:00, 5 with no range at 17:00", [one_draw(high(am), (pm, 5, None, None, "", "5"))], out + "; 1 of 2 results came with no reference range", ["12"]),
                ("5 its report flags and 12, at one time", [one_draw((am, 5, 1, 9, "A", "5"), high(am))], out + "; 1 is flagged on its report", ["12"]),
                ("12 at 08:00, words at 17:00", [one_draw(high(am), txt=[[pm, "See note"]])],
                 "The one result in numbers from Nov 19 is outside its reference range", [])):
            with self.subTest(what):
                said, got = self.says(*records_, page=False)
                self.assertEqual((said, [r["value"]["said"] for r in got["outside"]]), (head, shown))

    def test_a_flagged_number_and_flagged_words_are_one_lab(self):
        t = "2026-11-19T08:00:00"
        said, got = self.says({"events": [{"id": 1, "t": t, "k": "lab", "title": "Labs"}, {"id": 2, "t": t, "k": "labitem", "title": "Zinc"}],
                               "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "rows": [["Zinc", "Seen", "mg/L", "None", "A"]]}},
                               "labs": [one("Zinc", t, 12, txt=[[t, "Seen"]]), one("Iron", t)]}, page=False)
        self.assertEqual(said, "1 of 2 results in numbers from Nov 19 is outside its reference range; 1 is flagged on its report")
        self.assertEqual(({r["name"] for r in got["outside"]}, got["outside_said"][-3:]), ({"Zinc"}, "(1)"))

    def test_flagged_words_before_a_number_nobody_can_judge(self):
        """The words lead, though "<5" is known to be later: they're in the list, as on Labs."""
        am, pm = "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        said, got = self.says({"events": [{"id": 1, "t": am, "k": "lab", "title": "Labs"}, {"id": 2, "t": am, "k": "labitem", "title": "Zinc"}],
                               "details": {"1": {"type": "labday", "ids": [2]}, "2": {"type": "result", "rows": [["Zinc", "Seen", "", "None", "A"]]}},
                               "labs": [lab("Zinc", "mg/L", [[pm, 5, 1, 9, "", "<5"]], txt=[[am, "Seen"]])]}, page=False)
        self.assertEqual(said, "Nothing from Nov 19 is outside its reference range; 1 is flagged on its report; "
                               "1 given only as above or below a number may be in or out of its range")
        self.assertEqual([r["value"]["said"] for r in got["outside"]], ["Seen"])

    def test_a_run_ends_at_what_leads(self):
        """"The last 3 results" only where they are: here another of the last day may be later."""
        pts = [[f"2026-{d}", 12, 1, 9, "", "12"] for d in ("09-01T08:00:00", "10-01T08:00:00", "11-19")]
        for more, said in (([], "High on the last 3 results, since Sep 1, 2026"), ([["2026-11-19T17:00:00", 5, 1, 9, "", "5"]], "High on Nov 19, 2026")):
            _, got = self.says(drawn("2026-11-19T08:00:00", lab("Zinc", "mg/L", pts + more)), page=not more)
            self.assertEqual([r["said"] for r in got["outside"]], [said])

    def test_what_the_list_leaves_out_by_what_leads(self):
        """A lab last taken long before the latest draw, high by its day alone and in range at 17:00: counted, as on Labs."""
        old = lab("Zinc", "mg/L", [["2026-01-10", 12, 1, 9, "", "12"], ["2026-01-10T17:00:00", 5, 1, 9, "", "5"]])
        many = [one(f"Marker {i} (fictional)", "2026-11-19T08:00:00") for i in range(2)]
        pid = profile("Left out", drawn("2026-11-19T08:00:00", old, *many))
        put(pid, overview__keyLabs=["Marker 1 (fictional)"])
        seen_as()
        self.assertEqual(ask(pid)["outside_notes"], ["1 other lab is outside its reference range at its latest result."])

    def test_words_beside_a_hidden_number(self):
        """The draw's words are named in Labs' sentence, though a number leads that day there: the line under it doesn't say
        they aren't."""
        t = "2026-11-19T08:00:00"
        (events, details), words = self.draw_events(t, {"Zinc": "5"}), {"id": 3, "t": t, "k": "labitem", "title": "Note"}
        details["1"]["ids"].append(3)
        details["3"] = {"type": "result", "rows": [["Other (fictional)", "None", "", "", ""]]}
        pid = profile("Beside", {"events": [*events, words], "details": details, "labs": [one("Zinc", t, txt=[[t, "See note"]])]})
        ev = next(e for e in json.loads(records.page(made.DB, pid)[0])["events"] if e["k"] == "labitem" and e["title"] == "Zinc")
        with dbm.transaction(made.DB):
            edits.add(made.DB, pid, made.UID, "hide", ev["id"])
        seen_as()
        got, labs = ask(pid), phone_labs.labs(made.DB, pid, made.UID)["said"]
        self.assertEqual((got["headline"] + "; 1 result is in words.", got["outside_notes"][-1]), (labs, "1 result is in words, so Sanguity can't compare it with a range: Zinc"))
        self.assertEqual((got["headline"], got["under"]), ("No number is outside its reference range", "Latest results Nov 19, 2026"))

    def drawn_at(self, *draws, split=False, iron=6):
        """A profile with a draw at each time, of zinc (1 to 9) and iron (1 to 20): zinc a number, or "Seen", words its report flags;
        iron the same in each, or None for draws of zinc alone. split: each its own import."""
        parts = []
        for i, (t, zinc) in enumerate(draws):
            rows = {"Zinc": str(zinc)} if iron is None else {"Zinc": str(zinc), "Iron": str(iron)}
            events, details = self.draw_events(t, rows, 10 * i + 1)
            if zinc == "Seen":
                details[str(10 * i + 2)]["rows"] = [["Zinc", "Seen", "", "None", "A"]]
            parts.append((events, details, t, zinc))

        def data(xs):
            labs = [lab("Zinc", "mg/L", [[t, v, 1, 9, "", str(v)] for *_, t, v in xs if v != "Seen"], txt=[[t, v] for *_, t, v in xs if v == "Seen"])]
            return {"events": [e for x in xs for e in x[0]], "details": {k: v for x in xs for k, v in x[1].items()},
                    "labs": labs + ([] if iron is None else [lab("Iron", "mg/L", [[t, iron, 1, 20, "", str(iron)] for *_, t, _ in xs])])}
        return profile("Draws", *map(data, [[x] for x in parts] if split else [parts]))

    def test_no_other_result_in_place_of_the_draws_own(self):
        """One of a draw hidden or put on another day, or of none, a little later than the draw that stands: 12 is high, 5 isn't.
        Where the high one isn't the draw's, Labs' own sentence says it, not that nothing from the draw is outside; put on another
        day it's a result of that day, passed over by the later one that stands."""
        eve, am, pm, after = "2026-11-18T08:00:00", "2026-11-19T08:00:00", "2026-11-19T17:00:00", "2026-11-20T08:00:00"
        out, labs, four = "1 of 2 results from Nov {} is outside its reference range", "1 of 2 labs is outside its reference range at its latest result", \
            "1 of 4 results from Nov {} is outside its reference range"
        away, by_hide, gone = {"action": "date", "t": "2026-10-01"}, ", from lab results you hid", "Nothing from Nov {} is outside its reference range"
        for first, then, edit, day, said, listed in (
                ((am, 12), (pm, 5), {"action": "hide"}, 19, out, "High on Nov 19, 2026"), ((eve, 12), (am, 5), away, 18, out, "High on Nov 18, 2026"),
                ((am, 12), (pm, 5), away, 19, out, "High on Nov 19, 2026"),
                ((eve, 5), (am, 12), {"action": "hide"}, 18, labs, "High on Nov 19, 2026" + by_hide), ((eve, 5), (am, 12), away, 18, gone, None),
                ((am, 5), (pm, 12), {"action": "hide"}, 19, labs, "High on Nov 19, 2026" + by_hide), ((am, 5), (pm, 12), away, 19, gone, None),
                # put on the day of the other: both are that day's, its results with it
                ((eve, 5), (am, 12), {**away, "t": eve[:10]}, 18, four, "High on Nov 18, 2026"),
                ((eve, 12), (am, 5), {**away, "t": eve[:10]}, 18, four, "High on Nov 18, 2026")):
            for split in (False, True):
                with self.subTest(first=first, then=then, edit=edit, split=split):
                    pid = self.drawn_at(first, then, split=split)
                    self.edited(pid, then[0], **edit)
                    seen_as()
                    got = ask(pid)
                    self.assertEqual((plain(got["headline"]), got["under"]), (said.format(day), f"Latest results Nov {day}, 2026"))
                    self.assertEqual([(r["name"], r["said"]) for r in got["outside"]], [("Zinc", listed)] if listed else [])
                    self.assertNotIn("moved", json.dumps(got) + json.dumps(phone_labs.labs(made.DB, pid, made.UID)))
        for zinc, stray in ((12, 5), (5, 12)):   # the later one of no draw at all: counted with the draw's, as on the page
            events, details = self.draw_events(am, {"Zinc": str(zinc), "Iron": "5"})
            pid = profile("Stray", {"events": events, "details": details, "labs": [
                lab("Zinc", "mg/L", [[am, zinc, 1, 9, "", str(zinc)], [after, stray, 1, 9, "", str(stray)]]), one("Iron", am)]})
            seen_as()
            got = ask(pid)
            self.assertEqual((plain(got["headline"]), [r["name"] for r in got["outside"]]),
                             ("1 of 3 results from Nov 19 and Nov 20 is outside its reference range", ["Zinc"] if stray == 12 else []))
            self.agrees({"stray": pid}, WAYS[:1])

    def correct(self, pid, when, edit):
        """One correction by hand of the draw at when: (what, its place): "draw" hides it, "item" its zinc alone, "join" puts it into
        the draw at the time given third, and a date puts it there. Returns the edit's id."""
        what, i, *into = edit
        events = json.loads(records.page(made.DB, pid)[0])["events"]
        find = lambda t, k: next(e["id"] for e in events if e["t"] == t and (e["k"], e["title"]) == k)   # noqa: E731
        ev = find(when[i], ("labitem", "Zinc") if what == "item" else ("lab", "Labs"))
        with dbm.transaction(made.DB):
            if what == "join":
                return edits.add(made.DB, pid, made.UID, "merge", find(when[into[0]], ("lab", "Labs")), other_id=ev)[0]
            return edits.add(made.DB, pid, made.UID, "hide" if what in ("draw", "item") else "date", ev, **({"t": what} if what[0] == "2" else {}))[0]

    def test_a_flagged_result_on_a_corrected_day_counts(self):
        """Each way found so far that a correction by hand left the headline saying nothing is outside while a flagged result
        stood there: counted, and named in the list with its day, the one its draw was put on where that was."""
        far, eve, am, noon, pm, after = "2026-11-10T08:00:00", "2026-11-18T08:00:00", "2026-11-19T08:00:00", "2026-11-19T12:30:00", "2026-11-19T17:00:00", "2026-11-20T08:00:00"
        out, words = "1 of {} results from Nov 19 is outside its reference range", "1 result from Nov 19 is flagged on its report"
        for what, draws, iron, edit, n, listed in (
                ("a High put on the day of a later 5", [(eve, 12), (am, 5)], 6, ("2026-11-19", 0), 4, ("12", am)),
                ("put there later than the 5, so it's the latest draw itself", [(eve, 12), (am, 5)], 6, ("2026-11-19T17:00:00", 0), 4, ("12", am)),
                ("from further away than two days", [(far, 12), (am, 5)], 6, ("2026-11-19T17:00:00", 0), 4, ("12", am)),
                ("from far away, alone there", [(far, 12), ("2026-11-16T08:00:00", 5)], 6, ("2026-11-19", 0), 2, ("12", am)),
                ("flagged words, a later draw hidden", [(am, "Seen"), (after, 4.3)], None, ("draw", 1), 0, ("Seen", am)),
                ("flagged words, a later draw put on Oct 1", [(am, "Seen"), (after, 4.3)], None, ("2026-10-01", 1), 0, ("Seen", am)),
                ("the later zinc hidden", [(am, 12), (pm, 5)], 6, ("item", 1), 3, ("12", am)),
                ("the later zinc hidden, iron of its number beside it", [(am, 12), (pm, 5)], 5, ("item", 1), 3, ("12", am)),
                ("the later draw hidden, iron of its number standing", [(am, 12), (pm, 5)], 5, ("draw", 1), 2, ("12", am)),
                ("the last of 5, 12 and 5 hidden", [(am, 5), (noon, 12), (pm, 5)], None, ("draw", 2), 2, ("12", noon)),
                ("two draws joined", [(eve, 12), (am, 5)], 6, ("join", 0, 1), 4, ("12", eve))):
            for split in (False, True):
                with self.subTest(what, split=split):
                    pid = self.drawn_at(*draws, split=split, iron=iron)
                    self.correct(pid, [t for t, _ in draws], edit)
                    seen_as()
                    got = ask(pid)
                    self.assertEqual((plain(got["headline"]), got["under"]), ((out.format(n) if n > 1 else "The one result" + out[len("1 of {} results"):]) if n else words, "Latest results Nov 19, 2026"))
                    said, t = listed
                    self.assertEqual([(r["name"], r["value"]["said"], r["value"]["day"]) for r in got["outside"]], [("Zinc", said, t[:10])])
                    self.assertTrue(got["outside"][0]["said"].startswith(f"{'Flagged' if said == 'Seen' else 'High'} on Nov {int(t[8:10])}, 2026"))
                    self.assertRegex(got["outside_said"], r"\(1\)$")
        # a High beside a draw of other labs, put there from far away with lead, in range: both counted
        (e1, d1), (e2, d2) = self.draw_events(far, {"Zinc": "12", "Lead": "4"}), self.draw_events("2026-11-19T07:00:00", {"Iron": "6"}, 10)
        pid = profile("Far", {"events": e1 + e2, "details": {**d1, **d2}, "labs": [one("Zinc", far, 12), one("Lead", far, 4), one("Iron", "2026-11-19T07:00:00", 6)]})
        self.edited(pid, far, "date", t="2026-11-19T17:00")
        seen_as()
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), [r["name"] for r in got["outside"]]), (out.format(3), ["Zinc"]))
        self.assertEqual(got["outside"][0]["said"], "High on Nov 19, 2026")

    def test_what_the_headline_counts_is_named_under_a_hidden_later_draw(self):
        """The later draw hidden is more than two days off; Labs' latest is still its 5."""
        eve, after = "2026-11-10T08:00:00", "2026-11-18T08:00:00"
        pid = self.drawn_at((eve, 12), (after, 5))
        self.correct(pid, [eve, after], ("draw", 1))
        seen_as()
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), got["outside_said"], [(r["name"], r["said"]) for r in got["outside"]]),
                         ("1 of 2 results from Nov 10 is outside its reference range", "Outside range (1)", [("Zinc", "High on Nov 10, 2026")]))

    def test_one_report_or_result_put_on_another_day(self):
        """Zinc's report alone, or its result alone (as a server's page does, and an import of its export brings), put on the latest
        draw's day: counted with that draw. Labs takes its later 5 as the latest all the same, so the list doesn't have it."""
        far, am, pm = "2026-11-10T08:00:00", "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        said = "1 of 3 results from Nov 19 is outside its reference range"
        pid = self.drawn_at((far, 12), (pm, 5))
        ev = next(e for e in json.loads(records.page(made.DB, pid)[0])["events"] if (e["k"], e["title"], e["t"]) == ("labitem", "Zinc", far))
        with dbm.transaction(made.DB):
            edits.add(made.DB, pid, made.UID, "date", ev["id"], t="2026-11-19T09:00")
        seen_as()
        self.assertEqual((plain(ask(pid)["headline"]), ask(pid)["outside"]), (said, []))
        pid = self.drawn_at((far, 12), (pm, 5))
        series_ = next(s for s in json.loads(records.page(made.DB, pid)[0])["labs"] if s["name"] == "Zinc")
        with dbm.transaction(made.DB):
            edits.add_result_day(made.DB, pid, made.UID, crossmatch.point_key(series_, series_["pts"][0]), am[:10], {"name": "Zinc", "t": far, "value": "12"})
        self.assertEqual((plain(ask(pid)["headline"]), ask(pid)["outside"]), (said, []))

    def test_a_result_hidden_with_its_draw_is_no_other_draws(self):
        """Someone else's draw, say: its High isn't counted as another draw's of that day, but nor is that said to have nothing."""
        am, pm = "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        for split in (False, True):
            for iron, zinc in ((6, 12), (12, 12), (6, "Seen")):   # (iron with zinc's own number: what's hidden is told by its name)
                with self.subTest(iron=iron, zinc=zinc, split=split):
                    pid = self.drawn_at((am, zinc), (pm, 5), split=split, iron=iron)
                    self.correct(pid, [am, pm], ("draw", 0))
                    seen_as()
                    got = ask(pid)
                    self.assertEqual((plain(got["headline"]), got["outside"]), ("None of the 2 labs is outside its reference range at its latest result", []))

    def test_a_result_decided_the_same_as_a_hidden_one(self):
        """Zinc of two imports, six minutes apart, decided to be one result, then one's draw hidden, or before that: the other's draw
        stands with it, so it's counted and named, and isn't said to be hidden."""
        am, late = "2026-11-19T08:00:00", "2026-11-19T08:06:00"
        for hidden, what in ((am, "Labs"), (late, "Labs"), (am, "Zinc")):   # (a draw, or zinc's report alone)
            for steps in (("link", "hide"), ("hide", "link")):
                with self.subTest(hidden=hidden, what=what, steps=steps):
                    parts = [(*self.draw_events(t, {"Zinc": "12", other: v}), one("Zinc", t, 12), one(other, t, int(v))) for t, other, v in ((am, "Iron", "6"), (late, "Lead", "4"))]
                    pid = profile("Same", *({"events": e, "details": d, "labs": labs} for e, d, *labs in parts))
                    for step in steps:
                        if step == "link":
                            self.assertEqual(decide_same(pid), 1)
                            continue
                        ev = next(e for e in json.loads(records.page(made.DB, pid)[0])["events"] if (e["t"], e["title"]) == (hidden, what))
                        with dbm.transaction(made.DB):
                            edits.add(made.DB, pid, made.UID, "hide", ev["id"])
                    seen_as()
                    got = ask(pid)
                    self.assertEqual(plain(got["headline"]), f"1 of {2 if what == 'Labs' else 3} results from Nov 19 is outside its reference range")
                    self.assertEqual([(r["name"], r["said"]) for r in got["outside"]], [("Zinc", "High on Nov 19, 2026")])

    def test_a_lab_day_that_crosses_midnight(self):
        """One draw's results of one day as written, on two days for the person: 5 at 08:00 and 12 at 22:00 in New York, read in Tokyo;
        00:00 and 22:00 UTC, read in New York. Both are counted, each day named; the later one is in the list where it's high. Nobody
        corrected anything."""
        for zone, a, b, day in (("Asia/Tokyo", "2026-11-18T08:00:00-05:00", "2026-11-18T22:00:00-05:00", 18), ("America/New_York", "2026-11-17T00:00:00Z", "2026-11-17T22:00:00Z", 16)):
            for x, y in ((5, 12), (12, 5)):
                with self.subTest(zone=zone, values=(x, y)):
                    events = [{"id": n, "t": t, "k": k, "title": title} for n, t, k, title in ((1, a, "lab", "Labs"), (2, a, "labitem", "Zinc"), (3, b, "labitem", "Zinc"))]
                    details = {"1": {"type": "labday", "ids": [2, 3]}, **{n: {"type": "result", "rows": [["Zinc", str(v), "mg/L", "1-9", ""]]} for n, v in (("2", x), ("3", y))}}
                    pid = profile("Night", {"events": events, "details": details, "labs": [lab("Zinc", "mg/L", [[t, v, 1, 9, "", str(v)] for t, v in ((a, x), (b, y))])]})
                    seen_as(zone=zone)
                    got = ask(pid)
                    self.assertEqual((plain(got["headline"]), got["under"]), (f"1 of 2 results from Nov {day} and Nov {day + 1} is outside its reference range", f"Latest results Nov {day}, 2026"))
                    self.assertEqual([(r["name"], r["said"]) for r in got["outside"]], [("Zinc", f"High on Nov {day + 1}, 2026")] if y == 12 else [])
        seen_as()

    def test_every_result_of_the_draws_days_is_counted(self):
        """A High passed over by a later result in range is counted with the draw, though no lab's latest is outside, as on the page."""
        eve, am, pm = "2026-11-18T08:00:00", "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        for high, then, days in ((am, pm, "Nov 19"), (eve, am, "Nov 18 and Nov 19")):
            zinc = lab("Zinc", "mg/L", [[high, 12, 1, 9, "", "12"], [then, 5, 1, 9, "", "5"]])
            head, got = self.says(drawn(am, zinc, one("Iron", am)))
            self.assertEqual((head, got["under"], got["outside"]), (f"1 of 3 results from {days} is outside its reference range", "Latest results Nov 19, 2026", []))
            self.assertIn("2 of 3 results from ", self.says(drawn(am, zinc, one("Iron", am, 12)))[0])

    def test_many_days(self):
        """Up to three are named, more said as the first to the last."""
        days = [f"2026-11-{d:02d}T08:00:00" for d in (10, 12, 14, 16)]
        for n, said in ((3, "Nov 10, Nov 12 and Nov 14"), (4, "Nov 10 to Nov 16")):
            head, _ = self.says(drawn(days[0], lab("Zinc", "mg/L", [[t, 5, 1, 9, "", "5"] for t in days[:n]])))
            self.assertEqual(head, f"Nothing from {said} is outside its reference range")

    def test_a_flagged_number_before_words(self):
        """The words are the lab's latest: not in the list, but the number is said under it, and in the headline where it's of an earlier day
        than the draw's. All as on the page."""
        old, t = "2026-11-10T08:00:00", "2026-11-19T08:00:00"
        zinc = lambda at_: lab("Zinc", "mg/L", [[at_, 12, 1, 9, "", "12"]], txt=[[t, "Hemolyzed"]])   # noqa: E731
        said, unjudged = "Zinc: latest given in words, before it 12 mg/L, high, on Nov {}, 2026", "1 result is in words, so Sanguity can't compare it with a range: Zinc"
        head, got = self.says(drawn(t, zinc(old), one("Iron", t)))
        self.assertEqual(head, f"No number from Nov 19 is outside its reference range; {said.format(10)}")
        self.assertEqual((got["outside"], got["outside_said"]), ([], None))
        self.assertEqual(got["outside_notes"], [f"{phone_overview.NONE_IN_NUMBERS}; flagged before a latest result in words:", said.format(10) + ".", unjudged])
        head, got = self.says(drawn(t, zinc("2026-11-18T08:00:00"), one("Iron", t, 12), one("Lead", t, lo=None, hi=None)))
        self.assertEqual(head, "2 of 3 results in numbers from Nov 18 and Nov 19 are outside their reference range; 1 of 3 results in numbers came with no reference range")
        self.assertEqual([r["name"] for r in got["outside"]], ["Iron"])
        self.assertEqual(got["outside_notes"], [said.format(18) + ".", unjudged, "1 of 2 came with no reference range."])
        # one the list leaves out: counted under it
        pid = profile("Left", drawn(t, one("Iron", t)), [lab("Zinc", "mg/L", [["2026-01-10T08:00:00", 12, 1, 9, "", "12"]], txt=[["2026-02-10T08:00:00", "Hemolyzed"]])])
        put(pid, overview__keyLabs=["Iron"])
        self.agrees({"left": pid})
        seen_as()
        self.assertEqual(ask(pid)["outside_notes"], ["1 other lab was flagged before a latest result in words."])

    def test_one_of_equal_results_hidden(self):
        """5 in the morning and at 17:00, 12 between them, one import: that the 5 left is the first can't be told, so the 12 counts."""
        times = ["2026-11-19T08:00:00", "2026-11-19T12:30:00", "2026-11-19T17:00:00"]
        for i in (0, 2):
            pid = self.drawn_at(*zip(times, (5, 12, 5)), iron=None)
            self.correct(pid, times, ("draw", i))
            seen_as()
            got = ask(pid)
            self.assertEqual((plain(got["headline"]), [r["said"] for r in got["outside"]]), ("1 of 2 results from Nov 19 is outside its reference range", ["High on Nov 19, 2026"]))

    def day_of(self, *draws):
        """A profile of these draws, one import: [(when, [(a lab, its value, its report's flag, its range or None, when it was taken where
        that's not the draw's time)])]; a value that isn't a number is words."""
        events, details, labs = [], {}, {}
        for t, rows in draws:
            first = len(events) + 1
            events.append({"id": first, "t": t, "k": "lab", "title": "Labs"})
            details[str(first)] = {"type": "labday", "ids": [*range(first + 1, first + 1 + len(rows))]}
            for i, (name, v, flag, rng, *when) in enumerate(rows, first + 1):
                at_, number = when[0] if when else t, re.fullmatch(r"<?([\d.]+)", v)
                events.append({"id": i, "t": at_, "k": "labitem", "title": name})
                details[str(i)] = {"type": "result", "rows": [[name, v, "mg/L" if number else "", "1-9" if rng else "", flag]]}
                pts, txt = labs.setdefault(name, ([], []))
                pts.append([at_, float(number[1]), *(rng or (None, None)), flag, v]) if number else txt.append([at_, v])
        return profile("Day", {"events": events, "details": details, "labs": [lab(name, "mg/L", sorted(p, key=lambda x: x[0]), txt=sorted(x)) for name, (p, x) in labs.items()]})

    def test_words_flagged_high_are_named(self):
        """"Positive" its report flags H, passed over on Labs by a number of a draw that was hidden: counted as flagged, and in the list."""
        am, pm, rng = "2026-11-19T08:00:00", "2026-11-19T17:00:00", (1, 9)
        for flag, said in (("H", "High"), ("L", "Low"), ("A", "Flagged")):
            for iron, head, listed in (("6", "Nothing from Nov 19 is outside its reference range; 1 is flagged on its report", []),
                                       ("12", "The one result in numbers from Nov 19 is outside its reference range; 1 is flagged on its report", [("Iron", "12", "High on Nov 19, 2026")])):
                with self.subTest(flag=flag, iron=iron):
                    pid = self.day_of((am, [("Zinc", "Positive", flag, None), ("Iron", iron, "", rng)]), (pm, [("Zinc", "4", "", rng)]))
                    self.edited(pid, pm, "hide")
                    seen_as()
                    got = ask(pid)
                    self.assertEqual(plain(got["headline"]), head)
                    self.assertEqual(sorted((x["name"], x["value"]["said"], x["said"]) for x in got["outside"]), sorted([*listed, ("Zinc", "Positive", f"{said} on Nov 19, 2026")]))

    def test_a_like_result_hidden_that_day(self):
        """What stands isn't taken for the hidden one: "<0.5" isn't 0.5; of two of one value the flagged one stands; "5.0" is 5, as the
        report's rows are told, so it can't be told which of the two was hidden, and the 12 between them counts."""
        am, noon, pm, rng = "2026-11-19T08:00:00", "2026-11-19T12:30:00", "2026-11-19T17:00:00", (1, 9)
        seen_as()
        pid = self.day_of((am, [("Zinc", "0.5", "L", rng), ("Iron", "12", "", rng)]), (pm, [("Zinc", "<0.5", "", rng)]))
        self.edited(pid, pm, "hide")
        # (the list has the hidden "<0.5", as Labs does, and not the 0.5 the draw's sentence would count, so it's Labs' sentence)
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), sorted(x["value"]["said"] for x in got["outside"])), ("2 of 2 labs are outside their reference range at their latest results", ["12", "<0.5"]))
        for flagged, other in ((am, pm), (pm, am)):
            pid = self.day_of(*sorted([(flagged, [("Zinc", "12", "", rng), ("Iron", "12", "", rng)]), (other, [("Zinc", "12", "", None)])]))
            self.edited(pid, other, "hide")
            self.assertEqual(plain(ask(pid)["headline"]), "2 of 2 results from Nov 19 are outside their reference range", (flagged, other))
        pid = self.day_of((am, [("Zinc", "5", "", rng)]), (noon, [("Zinc", "12", "", rng)]), (pm, [("Zinc", "5.0", "", rng)]))
        self.edited(pid, pm, "hide")
        self.assertEqual(plain(ask(pid)["headline"]), "1 of 2 results from Nov 19 is outside its reference range")

    def test_a_report_dated_far_from_its_draw(self):
        """The draw lists a High of Nov 16, 23:59: more than two days off, but its own, so it isn't said that it has nothing outside."""
        far, am, rng = "2026-11-16T23:59:00", "2026-11-19T08:00:00", (1, 9)
        for later, head, listed in (([], "1 of 2 labs is outside its reference range at its latest result", ["Zinc"]),
                                    ([("Zinc", "5", "", rng)], "None of the 2 labs is outside its reference range at its latest result", [])):
            pid = self.day_of((am, [("Zinc", "12", "H", rng, far), ("Iron", "6", "", rng), *later]))
            seen_as()
            got = ask(pid)
            self.assertEqual((plain(got["headline"]), [x["name"] for x in got["outside"]]), (head, listed))

    def test_a_hidden_report_of_no_draw(self):
        """Zinc's report is listed by no draw: hidden, it's still Labs', so its sentence says it."""
        t = "2026-11-19T08:00:00"
        events, details = self.draw_events(t, {"Iron": "5", "Zinc": "12"})
        details["1"]["ids"] = [2]
        pid = profile("Loose", {"events": events, "details": details, "labs": [one("Zinc", t, 12), one("Iron", t)]})
        self.correct(pid, [t], ("item", 0))
        seen_as()
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), [r["said"] for r in got["outside"]]), ("1 of 2 labs is outside its reference range at its latest result", ["High on Nov 19, 2026"]))

    def test_the_latest_draw_as_a_later_one_was_hidden(self):
        """However long before: its flagged result is said, not Labs' sentence by the hidden one's 5."""
        then, later = "2026-11-10T08:00:00", "2026-11-20T08:00:00"
        for edit in (("draw", 1), ("2026-10-01", 1)):
            pid = self.drawn_at((then, "Seen"), (later, 5), iron=None)
            self.correct(pid, [then, later], edit)
            seen_as()
            got = ask(pid)
            self.assertEqual((plain(got["headline"]), got["under"], [(r["name"], r["value"]["said"]) for r in got["outside"]]),
                             ("1 result from Nov 10 is flagged on its report", "Latest results Nov 10, 2026", [("Zinc", "Seen")]))

    def test_a_correction_elsewhere_changes_nothing(self):
        """On a day nobody corrected the answer is as it was, whatever was corrected elsewhere or otherwise."""
        may, am, pm = "2026-05-05T08:00:00", "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        pid = self.drawn_at((may, 5), (am, 12), (pm, 5))
        seen_as()
        was = ask(pid)
        self.assertEqual((plain(was["headline"]), was["outside"]), ("1 of 4 results from Nov 19 is outside its reference range", []))
        for edit in (("item", 0), ("2026-05-06", 0), ("draw", 0)):
            done = self.correct(pid, [may, am, pm], edit)
            self.assertEqual({**ask(pid), "backup": None}, {**was, "backup": None}, edit)
            with dbm.transaction(made.DB):
                edits.remove(made.DB, pid, done)
        self.edited(pid, am, "rename", title="Morning labs")
        self.assertEqual({**ask(pid), "backup": None}, {**was, "backup": None})

    def test_the_heading_counts_labs(self):
        """Not rows: 16 labs, each with a flagged number and flagged words of one day, 14 rows of them here, so 7 labs."""
        t = "2026-11-19T08:00:00"
        names = [f"Marker {i:02d} (fictional)" for i in range(16)]
        events = [{"id": 1, "t": t, "k": "lab", "title": "Labs"}, *({"id": n, "t": t, "k": "labitem", "title": x} for n, x in enumerate(names, 2))]
        details = {"1": {"type": "labday", "ids": [*range(2, 18)]}, **{str(n): {"type": "result", "rows": [[x, "Seen", "", "None", "A"]]} for n, x in enumerate(names, 2)}}
        pid = profile("Many", {"events": events, "details": details, "labs": [one(x, t, 12, txt=[[t, "Seen"]]) for x in names]})
        seen_as()
        got = ask(pid)
        self.assertEqual((plain(got["headline"]), len(got["outside"])), ("16 of 16 results in numbers from Nov 19 are outside their reference range; 16 are flagged on their report", 14))
        self.assertTrue(got["outside_said"].endswith("(16)"), got["outside_said"])
        self.assertEqual(got["outside_notes"], [f"{16 - len({r['key'] for r in got['outside']})} more in Labs."])

    def test_the_heading_has_labs_own_number(self):
        """Two outside since long ago, on no list here: Labs counts them, so the heading does, and the sentence under the list says what they are."""
        t = "2026-11-19T08:00:00"
        pid = profile("Walter (fictional)", drawn(t, one("Zinc", t, 12), one("Iron", t)), drawn("2020-01-02T08:00:00", one("Lead", "2020-01-02T08:00:00", 12), one("Copper", "2020-01-02T08:00:00", 0.5)))
        put(pid, overview__keyLabs=["Zinc"])
        seen_as()
        got = ask(pid)
        self.assertEqual(([r["name"] for r in got["outside"]], got["outside_said"], got["outside_notes"]),
                         (["Zinc"], "Outside range (3)", ["2 other labs are outside their reference range at their latest results."]))
        self.assertEqual(phone_labs.labs(made.DB, pid, made.UID)["counts"]["outside"], 3)

    def test_one_test_in_two_units(self):
        """High in mg/L in the morning, in range in another unit nothing converts at 17:00: two labs on Labs, one of them outside,
        which the headline counts and the list names. The one place the list differs from the page's on a day nobody corrected."""
        am, pm = "2026-11-19T08:00:00", "2026-11-19T17:00:00"
        pid = profile("Units", drawn([am, pm], lab("Zinc", "mg/L", [[am, 12, 1, 9, "", "12"]]), lab("Zinc", "U", [[pm, 5, 1, 9, "", "5"]]), one("Iron", am)))
        seen_as()
        got = ask(pid)
        self.assertEqual(plain(got["headline"]), "1 of 3 results from Nov 19 is outside its reference range")
        self.assertEqual([(r["name"], r["value"]["said"], r["value"]["unit"], r["said"]) for r in got["outside"]], [("Zinc", "12", "mg/L", "High on Nov 19, 2026")])
        self.assertEqual((got["outside_said"], got["outside_notes"]), ("Outside range (1)", []))
        self.assertEqual(phone_labs.labs(made.DB, pid, made.UID)["counts"]["outside"], 1)
        with self.assertRaises(AssertionError, msg="the page names it too now: drop this exception"):
            self.agrees({"units": pid})

    def test_hidden_only_where_every_copy_is(self):
        t = "2026-11-19T08:00:00"
        words = lab("Culture (fictional)", "", [], txt=[[t, "Seen"]])
        for mine, theirs, hidden in ((True, True, True), (True, False, False), (False, True, False)):
            labs = [{**s, "imp": i, "unlisted": {"0": 1, "t0": 1} if mark else {}} for i, mark in ((1, mine), (2, theirs)) for s in (one("Zinc", t), words)]
            ss = series._make({"labs": labs}, settings.merged(made.DB, profile("Copies"), made.UID), frozenset(), series.zone(made.DB, made.UID),
                              [[[s["name"], "", s["unit"], "x"]] for s in labs])
            self.assertEqual([len(s.points) + len(s.texts) for s in ss], [1, 2])
            self.assertEqual({p.hidden for s in ss for p in [*s.points, *s.texts]}, {hidden}, (mine, theirs))

    def test_a_draw_whose_day_was_corrected(self):
        """Its results are on the day it was put on, in Labs and in the list."""
        a, b = "2026-11-19T08:00:00", "2026-05-05T08:00:00"
        for v, said, listed in ((5, "Nothing from May 5 is outside its reference range", []),
                                (12, "The one result from May 5 is outside its reference range", ["High on May 5, 2026"])):
            pid = profile("Corrected", {**dict(zip(("events", "details"), self.draw_events(a, {"Zinc": str(v)}))), "labs": [one("Zinc", a, v)]})
            self.edited(pid, a, "date", t=b)
            seen_as()
            got = ask(pid)
            self.assertEqual((plain(got["headline"]), got["under"], [r["said"] for r in got["outside"]]), (said, "Latest results May 5, 2026", listed))

    def test_a_draw_with_no_results_here(self):
        old = "2026-01-10T08:00:00"
        _, got = self.says(drawn(["2026-11-19T08:00:00"], one("Zinc", old), one("Iron", old)), page=False)
        self.assertEqual((got["headline"], got["under"]), ("None of the 2 labs is outside its reference range at its latest result", "Latest results Nov 19, 2026, with no results here"))
        # words beside a lab's later or earlier numbers, that no sentence speaks of
        _, got = self.says(drawn(["2026-11-19T08:00:00"], one("Zinc", old, txt=[["2026-11-19T08:00:00", "See note"]]), one("Iron", old)), page=False)
        self.assertIn(got["under"], ("Latest results Nov 19, 2026", "Latest results Nov 19, 2026, all in words"))

    def test_two_at_one_time_in_one_import(self):
        """The flagged one is the lab's latest, first or last, as Labs and the page have it."""
        t = "2026-11-19T08:00:00"
        for values in ((12, 5), (5, 12)):
            head, got = self.says(drawn(t, lab("Zinc", "mg/L", [[t, v, 1, 9, "", str(v)] for v in values])))
            self.assertEqual((head, [r["value"]["said"] for r in got["outside"]]), ("1 of 2 results from Nov 19 is outside its reference range", ["12"]))
        # outside its range, beside one its report flags without saying which way: each counted as it is
        head, _ = self.says(drawn(t, lab("Zinc", "mg/L", [[t, 5, 1, 9, "A", "5"], [t, 12, 1, 9, "", "12"]])), page=False)
        self.assertEqual(head, "1 of 2 results from Nov 19 is outside its reference range; 1 is flagged on its report")

    def test_willowbrooks_two_potassiums(self):
        """A bundled sample with such a tie: sodium and potassium both low on Mar 9, as Labs has them."""
        imp, case = WILLOW.split("/")
        data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
        pid = profile(case)
        bring(pid, data, fmt=imp)
        self.assertEqual(self.as_labs(pid), 2)
        got = ask(pid)
        self.assertIn("2 of 3 results in numbers from Mar 9 and Mar 10 are outside", plain(got["headline"]))
        self.assertLessEqual({("Sodium", "132"), ("Potassium", "3.4")}, {(r["name"], r["value"]["said"]) for r in got["outside"]})
        self.agrees({WILLOW: pid})

    def test_midnight_is_tomorrows(self):
        """One dated tomorrow at 00:00 is dated ahead, so it's no lab's latest. (The page takes it as today's: drawFinding's upTo, itself
        let in.) A High then isn't counted, but as a draw's day can end past midnight it's not said that the draw has nothing."""
        a, b = "2026-11-20T08:00:00", "2026-11-21T00:00:00"
        for today, tomorrow, head, listed in ((12, 5, "The one result from Nov 20 is outside its reference range", ["12"]),
                                              (5, 12, "The one lab isn't outside its reference range at its latest result", [])):
            zinc = lab("Zinc", "mg/L", [[a, today, 1, 9, "", str(today)], [b, tomorrow, 1, 9, "", str(tomorrow)]], txt=[[b, "Unclear"]])
            said, got = self.says(drawn(a, zinc), page=False)
            self.assertEqual((said, [r["value"]["said"] for r in got["outside"]]), (head, listed))

    def test_numbers_nobody_could_judge(self):
        """None with a range: the note says so, not that none is outside it."""
        t = "2026-11-19T08:00:00"
        words, culture = lab("Culture (fictional)", "", [], txt=[[t, "Growth seen"]]), "1 result is in words, so Sanguity can't compare it with a range: Culture (fictional)"
        _, got = self.says(drawn(t, words, one("Zinc", t, lo=None, hi=None)))
        self.assertEqual(got["outside_notes"], ["No latest result here has a reference range to be outside of.", culture])
        _, got = self.says(drawn(t, words, one("Zinc", t)))
        self.assertEqual(got["outside_notes"], [culture], "nothing else to add")
        two = lab("Culture (fictional)", "", [], txt=[[t, "Growth seen"], [t.replace("T08", "T09"), "No growth yet"]])
        _, got = self.says(drawn(t, two, one("Zinc", t)), page=False)
        self.assertEqual(got["outside_notes"], ["2 results are in words, so Sanguity can't compare them with a range: Culture (fictional)"], "each result, not each lab")
        more = [lab(f"Culture {n} (fictional)", "", [], txt=[[t, "Growth seen"]]) for n in "ABCDE"]
        head, got = self.says(drawn(t, *more, one("Zinc", t)))
        self.assertEqual((head, got["outside_notes"]), ("No number from Nov 19 is outside its reference range", ["5 results are in words, so Sanguity can't compare them with a range: "
                         "Culture A (fictional), Culture B (fictional), Culture C (fictional) and 2 more"]))
        # taken long before, so the card hasn't got it: the headline counts it, as Labs does
        old = lab("Culture (fictional)", "", [], txt=[["2024-01-01T08:00:00", "Growth seen"]])
        head, got = self.says(drawn(t, old), page=False)
        self.assertEqual((head, got["outside_notes"]), ("No number is outside its reference range; 1 result is in words", []))

    def test_records_the_overview_has_nothing_of(self):
        pid = profile("Nothing")
        got = ask(pid)
        self.assertEqual((got["headline"], got["under"]), ("There are no records here yet", phone_overview.EMPTY_UNDER))
        self.assertEqual([got[k] for k in ("notices", "outside", "outside_said", "outside_notes", "new", "next")], [[], [], None, [], None, None])
        self.assertEqual({k: got["doses"][k] for k in ("today", "any_time", "week_said", "more", "none_said")}, {"today": [], "any_time": [], "week_said": None, "more": 0, "none_said": None})
        kinds = ["visit"] * 2 + ["claim", "journal", "exercise", "contact", "labitem", "lab"]
        bring(pid, {"events": [{"id": n, "t": "2026-01-10", "k": k, "title": k} for n, k in enumerate(kinds, 1)], "details": {}, "labs": []})
        got = ask(pid)
        self.assertEqual(got["headline"], "2 visits, 2 reports, 1 claim, 1 other record and 1 set of lab results so far", "a kind no file brings is a report")
        self.assertEqual(got["new"]["under"], "2 visits, 2 reports, 1 other record", "of the kinds with a screen")
        bring(pid, {"events": [], "details": {}, "labs": [], "upcoming": [{"t": "2026-12-01T09:00:00", "title": "Checkup"}]})
        self.assertEqual(ask(pid)["headline"], "No lab results yet")

    def test_empty_only_where_there_is_nothing(self):
        """By which the app offers to add records: true for a new profile alone, whatever the sentence in the others is."""
        seen_as()
        pids = {what: profile(what) for what in ("new", "a visit", "a file", "a medication", "an import of nothing")}
        bring(pids["a visit"], {"events": [{"id": 1, "t": "2026-01-10", "k": "visit", "title": "Visit"}], "details": {}, "labs": []})
        bring(pids["an import of nothing"], {"events": [], "details": {}, "labs": []})
        with dbm.transaction(made.DB):
            made.DB.execute("INSERT INTO documents(id, profile_id, path, ext) VALUES('made-up', ?, ?, 'pdf')", (pids["a file"], crypto.enc(os.path.join(made.TMP, "none.pdf"))))
            medications.add_own(made.DB, pids["a medication"], phone.session(made.DB), medications.check({"name": "Vitamin D", "start": "2026-01-10"}, True))
        self.assertEqual({what: (got["empty"], got["headline"]) for what, got in ((what, ask(pid)) for what, pid in pids.items())}, {
            "new": (True, "There are no records here yet"), "a visit": (False, "1 visit so far"), "a file": (False, "1 attached file so far"),
            "a medication": (False, "No lab results yet"), "an import of nothing": (False, "No lab results yet")})

    def test_two_profiles(self):
        t = "2026-11-19T08:00:00"
        a, b = profile("Ben", drawn(t, one("Zinc", t, 12))), profile("Ada", drawn(t, one("Zinc", t)))
        for _ in range(2):
            self.assertEqual([r["name"] for r in ask(a)["outside"]], ["Zinc"])
            self.assertEqual(ask(b)["outside"], [])
            self.assertIn("Nothing from", ask(b)["headline"])


class Walk(Same):
    """The two rules of phone_overview's own words, over random records: whatever was corrected, linked, brought by several imports or
    crosses midnight."""
    VALUES = [("5", ""), ("4", ""), ("6", ""), ("5", ""), ("12", ""), ("12", "H"), ("0.5", "L"), ("5", "A"), ("<5", ""), ("Seen", "A"), ("Seen", "H"), ("Seen", "L"), ("See note", ""), ("None", "")]

    def records(self, r):
        """A profile of one to four draws, each a lab event that lists a report for each result, in one import or one each."""
        off, draws = r.choice(["", "", "-05:00", "Z", "+09:00"]), []
        for _ in range(r.choice((1, 2, 2, 3))):
            day, hour, rows = r.choice(["2026-10-30", "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-19", "2026-11-20"]), r.choice([0, 2, 8, 8, 12, 14]), []
            for name in r.sample(["Zinc", "Lead", "Iron"], r.choice((1, 2, 3))):
                for _ in range(r.choice((1, 1, 1, 2))):
                    h = hour if r.random() < .7 else r.choice([3, 9, 17, 22])
                    rows.append((name, *r.choice(self.VALUES), f"{day}T{h:02d}:{r.choice(('00', '00', '07'))}:00{off}", "U" if r.random() < .05 else "mg/L"))
            draws.append(sorted(rows, key=lambda x: x[3]))
        if twice := r.random() < .3:   # one of them again from another source, some minutes apart
            draws.append([(name, v, flag, t[:14] + r.choice(("00", "06")) + t[16:], unit) for name, v, flag, t, unit in r.choice(draws)] + [("Copper", "4", "", draws[0][0][3], "mg/L")])
            draws[-1].sort(key=lambda x: x[3])
        imports = []
        for of in [[d] for d in draws] if twice or r.random() < .5 else [draws]:
            events, details, labs = [], {}, {}
            for rows in of:
                first = len(events) + 1
                events.append({"id": first, "t": rows[0][3], "k": "lab", "title": "Labs"})
                details[str(first)] = {"type": "labday", "ids": [*range(first + 1, first + 1 + len(rows))]}
                for i, (name, v, flag, t, unit) in enumerate(rows, first + 1):
                    words, bare = v[0] in "SN", name == "Iron" and not flag
                    events.append({"id": i, "t": t, "k": "labitem", "title": name})
                    details[str(i)] = {"type": "result", "rows": [[name, v, "" if words else unit, "None" if words else "" if bare else "1-9", flag]]}
                    pts, txt = labs.setdefault((name, unit), ([], []))
                    txt.append([t, v]) if words else pts.append([t, float(v.lstrip("<")), *((None, None) if bare else (1, 9)), flag, v])
            imports.append({"events": events, "details": details, "labs": [lab(name, unit, sorted(p, key=lambda x: x[0]), txt=sorted(x)) for (name, unit), (p, x) in labs.items()]})
        return profile("Walk", *imports)

    def corrected(self, r, pid):
        """One correction by hand, at random, or none where there's nothing it can be made to. Returns it, in short."""
        data, what = json.loads(records.page(made.DB, pid)[0]), r.choice(("hide", "hide", "hide one", "date", "date one", "merge", "same", "not same", "result day"))
        if what in ("same", "not same"):
            return what, decide_same(pid, what == "same")
        of = [e for e in data["events"] if e["k"] == ("labitem" if what.endswith("one") else "lab")]
        e, to = r.choice(of or [None]), r.choice(("2026-11-17", "2026-11-18", "2026-11-19", "2026-11-19T12:30", "2026-11-20T09:00", "2026-10-01", "2026-12-20"))
        if not e:
            return None
        try:
            with dbm.transaction(made.DB):
                if what.startswith("hide"):
                    edits.add(made.DB, pid, made.UID, "hide", e["id"])
                    return what, e["title"], e["t"]
                if what.startswith("date"):
                    edits.add(made.DB, pid, made.UID, "date", e["id"], t=to)
                    return what, e["title"], e["t"], to
                if what == "merge":
                    other = r.choice(of)
                    edits.add(made.DB, pid, made.UID, "merge", e["id"], other_id=other["id"])
                    return what, other["t"], e["t"]
                s = r.choice([s for s in data["labs"] if s["pts"]] or [None])
                if s:
                    p = r.choice(s["pts"])
                    edits.add_result_day(made.DB, pid, made.UID, crossmatch.point_key(s, p), to[:10], {"name": s["name"], "t": p[0], "value": p[5]})
                    return what, s["name"], p[0], to[:10]
        except edits.EditError:   # (one draw with itself, a day it has already)
            return None

    def drawn_flagged(self, pid, data):
        """The flagged results of the reports the latest draw lists, as it was brought and as it stands: {(lab, value)}. A result is
        flagged as Labs judges it, whichever import's copy of it is there."""
        zone, today = series.zone(made.DB, made.UID), TODAY().isoformat()
        times = [(zone.instant(e["t"]), e["id"]) for e in data["events"] if e["k"] == "lab" and zone.day(zone.instant(e["t"])) <= today]
        brought = records.assemble(made.DB, pid, raw=True)
        out = set()
        flagged = {(s.recorded, p.said, zone.day(p.t)) for s in series.ready(made.DB, pid, TODAY(), made.UID) for p in (*s.points, *s.texts) if p.flag}
        for of in (data, brought):
            events = {e["id"]: e for e in of["events"]}
            for t, i in times:
                if t == max(times)[0] and i in events:
                    for x in (events[x] for x in (of["details"].get(str(i)) or {}).get("ids") or [] if x in events):
                        d = of["details"].get(str(x["id"])) or {}
                        out |= {(row[0], row[1]) for row, (_, t2) in zip(d.get("rows") or [], edits.rows_from(x, d)) if row and (row[0], row[1], zone.day(zone.instant(t2))) in flagged}
        return out

    def holds(self, pid, where):
        """The two rules, on one profile's answer. Returns what kind of headline it has."""
        got, labs = ask(pid), inside("GET", f"/api/profiles/{pid}/phone/labs").json()
        head, data = plain(got["headline"]), json.loads(records.served(made.DB, pid))
        rows, n = len({x["key"] for x in got["outside"]}), labs["counts"]["outside"]
        self.assertEqual(got["outside_said"] and int(re.search(r"\((\d+)\)$", got["outside_said"])[1]), max(n, rows) if rows else None, where)
        others = sum(int(k) for x in got["outside_notes"] for k in re.findall(r"(\d+) (?:more in Labs|other lab)", x)) + sum("latest given in words, before it" in x for x in got["outside_notes"])
        self.assertGreaterEqual(rows + others, n, where)   # (each of them is in the list or in a sentence)
        where = (head, got["under"], [(x["name"], x["value"]["said"], x["said"]) for x in got["outside"]], labs["said"], *where)
        if not re.search(r"from \w{3} \d", head):
            theirs = (labs["said"] or phone_labs.NO_LABS).removesuffix(".")
            if any(" in words, so " in x for x in got["outside_notes"]):   # (said there)
                theirs = theirs if theirs == head.removesuffix(".") else re.sub(r"; \d+ results? (is|are) in words", "", theirs)
            self.assertEqual(head.removesuffix("."), theirs, where)
            if head.startswith(("None", "No ", "The one lab isn't")):
                self.assertEqual(got["outside"], [], where)
            return "Labs' own"
        read = lambda said: datetime.datetime.strptime(said, "%b %d, %Y").date()   # noqa: E731
        since = (read(got["under"].removeprefix("Latest results ")) - datetime.timedelta(2)).isoformat()
        flagged = [x for g in labs["groups"] for x in g["labs"] if x["value"]["flag"] and not x["value"]["ahead_said"] and x["value"]["day"] >= since]
        put = lambda x: (m := re.search(r"results now on (\w+ \d+, \d+)", x["said"])) and read(m[1]).isoformat() or ""   # noqa: E731
        listed = [x for x in got["outside"] if x["value"]["day"] >= since or since <= put(x) <= got["day"]]   # (one put on a day ahead is no draw's yet)
        out, odd = re.match(r"(\d+) of (\d+) results from", head.replace(" in numbers from", " from").replace("The one result from", "1 of 1 results from")), re.search(r"(\d+) (?:results? from [^;]*? )?(?:is|are) flagged on", head)
        out, odd = int(out[1]) if out else 0, int(odd[1]) if odd else 0
        # 1. nothing is outside: nothing in Labs, the list or the draw's own reports says otherwise, but what it says is flagged by its report
        if re.match("Nothing|No number|.*none with a reference range", head):
            for of in (flagged, listed):
                self.assertFalse([x["name"] for x in of if x["value"]["flag"] != "flagged" and not x["id"].endswith("-words")], where)
                self.assertLessEqual(len({x["key"] for x in of}), odd, where)
            befores = [m for g in labs["groups"] for x in g["labs"] if (m := re.search(r"(High|Low).*, (\w+ \d+, \d+)$", x["before_said"] or ""))]
            self.assertFalse([m[0] for m in befores if since <= read(m[2]).isoformat()], where)
            self.assertLessEqual(len({name for name, _ in self.drawn_flagged(pid, data)}), odd, where)
            return "nothing outside"
        # 2. what's counted is there: no more numbers outside, nor labs flagged by their report, than Labs has of the draw's days, or put on them
        zone = series.zone(made.DB, made.UID)
        there = [(s.key, isinstance(p, series.Text), p.flag) for s in series.ready(made.DB, pid, TODAY(), made.UID) for p in (*s.points, *s.texts)
                 if p.flag and (since <= zone.day(p.t) <= got["day"] or p.moved and since <= p.moved <= got["day"])]
        self.assertGreater(out + odd, 0, where)
        self.assertLessEqual(out, sum(not words and flag != "flagged" for _, words, flag in there), where)
        self.assertLessEqual(odd, sum(not words and flag == "flagged" for _, words, flag in there) + len({key for key, words, _ in there if words}), where)
        # and with nothing corrected, a lab the list has of those days is one it counts (the first of them may be more than two days before)
        if not where[-1]:
            self.assertGreaterEqual(out + odd, len({x["key"] for x in listed if x["value"]["day"] > since}), where)
        return "counted"

    def test_what_holds_whatever_was_corrected(self):
        r, kinds, edited, start = random.Random(2022), collections.Counter(), collections.Counter(), time.perf_counter()
        for n in range(WALK):
            zone = r.choice(("America/New_York", "America/New_York", "Asia/Tokyo", "UTC"))
            pid = self.records(r)
            done = [x for _ in range(r.choice((0, 1, 1, 2, 2, 3))) if (x := self.corrected(r, pid))]
            seen_as(zone=zone)
            kinds[self.holds(pid, (n, zone, done))] += 1
            edited.update({x[0] for x in done} or {"nothing"})
        seen_as()
        print(f"\n{WALK:,} profiles in {time.perf_counter() - start:.0f} s: {dict(kinds)}; corrected: {dict(edited)}")
        self.assertGreater(min(kinds[k] for k in ("nothing outside", "counted", "Labs' own")), WALK // 10)

    def test_the_walk_can_fail(self):
        """A headline that says nothing is outside over a High, and one that counts more than the list names, are both found."""
        t = "2026-11-19T08:00:00"
        high, both = profile("High", drawn(t, one("Zinc", t, 12))), profile("Both", drawn(t, one("Zinc", t, 12), one("Iron", t)))
        seen_as()
        self.assertEqual([self.holds(pid, ()) for pid in (high, both)], ["counted"] * 2)
        said = ask(both)
        for headline in ("Nothing from Nov 19 is outside its reference range", "2 of 2 results from Nov 19 are outside their reference range"):
            with mock.patch.dict(globals(), ask=lambda pid, said={**said, "headline": headline}: said), self.assertRaises(AssertionError):   # weakened: a wrong headline put in, to see that the walk finds it
                self.holds(both, ())


class Beside(Same):
    def test_the_values_are_labs_own(self):
        seen_as("si")
        pid = made.made_up()
        got = ask(pid)
        rows = [r for g in inside("GET", f"/api/profiles/{pid}/phone/labs").json()["groups"] for r in g["labs"]]
        labs = {r["id"]: r for r in rows}
        self.assertGreater(len(got["outside"]), 3)
        for r in got["outside"]:
            self.assertEqual([r[k] for k in ("key", "name", "value")], [labs[r["id"]][k] for k in ("key", "name", "value")])
        seen_as()

    def test_the_next_appointment(self):
        seen_as()
        up = [{"t": "2026-11-19T09:00:00", "title": "Yesterday's"}, {"t": "2026-12-20T09:00:00", "title": "Scan", "who": "Dr. Example"},
              {"t": "2026-12-20", "title": "Clinic"}, {"t": "2026-12-20T15:00:00"}, {"t": "soon", "title": "x"}, {"t": "2026-13-45", "title": "x"}, {"t": 5}, {"title": "x"}]
        pid = profile("Next", drawn("2026-11-01T08:00:00", one("Zinc", "2026-11-01T08:00:00"), upcoming=up))
        self.agrees({"next": pid})
        seen_as()
        self.assertEqual(ask(pid)["next"], {"said": "Next up: Scan, Clinic and Appointment with Dr. Example, Dec 20 (in 4 weeks).", "day": "2026-12-20", "record": None})
        # one alone has no record to open either: the Timeline lists no appointment that's still to come, so it opens none
        pid = profile("One", {"events": [], "details": {}, "labs": [], "upcoming": up[1:2]})
        self.assertEqual(ask(pid)["next"], {"said": "Next up: Scan with Dr. Example, Dec 20 (in 4 weeks).", "day": "2026-12-20", "record": None})
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/timeline").json()["groups"], [], "it lists one now: next's record can be its id")
        days = [0, 1, 2, 13, 14, 60, 61, 300, 730, 760, 1000, 20000]
        pids = {n: profile("Day", drawn([], upcoming=[{"t": (datetime.date(2026, 11, 20) + datetime.timedelta(n)).isoformat() + "T23:30:00", "title": "Visit"}])) for n in days}
        self.agrees(pids)

    def test_todays_doses_are_medications_own(self):
        seen_as()
        when = {"type": "med", "instructions": "", "status": "Active"}
        pid = profile("Doses", {"events": [{"id": 1, "t": "2026-01-10", "k": "med", "title": "Lisinopril 10 mg"}, {"id": 2, "t": "2026-01-10", "k": "med", "title": "Vitamin D"}],
                                "details": {"1": when, "2": when}, "labs": []})
        key = next(m["key"] for m in json.loads(records.page(made.DB, pid)[0])["medications"] if m["name"].startswith("Lisinopril"))
        with dbm.transaction(made.DB):
            r = med_reminders.check(made.DB, pid, key, ["08:00", "20:00"], list(med_reminders.DAYS), "2026-11-01", None, "America/New_York", None, None, False, None)
            med_reminders.add(made.DB, pid, phone.session(made.DB), r, True)
        got, meds = ask(pid), inside("GET", f"/api/profiles/{pid}/phone/medications").json()
        self.assertEqual(got["headline"], "No lab results yet")
        own = ("day", "today", "any_time", "week_said")
        self.assertEqual({k: got["doses"][k] for k in own}, {k: meds[k] for k in own})
        row = got["doses"]["today"][0]
        self.assertEqual((row["at"], row["state"], len(got["doses"]["any_time"])), ("08:00", None, 1))
        r = inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": row["id"], "state": "taken", "seen": row["seen"]})
        self.assertEqual(r.status_code, 201, r.body)
        got = ask(pid)["doses"]
        self.assertEqual((got["today"], got["today"][0]["state"]), (r.json()["today"], "taken"))
        # one whose schedule gives nothing today: as Medications says it, and never among the open ones
        with dbm.transaction(made.DB):
            key = next(m["key"] for m in json.loads(records.page(made.DB, pid)[0])["medications"] if m["name"] == "Vitamin D")
            r = med_reminders.check(made.DB, pid, key, ["08:00"], list(med_reminders.DAYS), "2026-11-01", None, "America/New_York", None, None, False, None)
            rid = med_reminders.add(made.DB, pid, phone.session(made.DB), r, True)
            med_reminders.change(made.DB, pid, rid, phone.session(made.DB), paused=True)
        idle, meds = ask(pid)["doses"], inside("GET", f"/api/profiles/{pid}/phone/medications").json()
        self.assertEqual(([(x["at_said"], x["do_said"]) for x in idle["any_time"]], {k: idle[k] for k in own}), ([("Paused", None)], {k: meds[k] for k in own}))
        with mock.patch.object(phone_overview, "ROOM", len(records._dumps(idle)) - 1):   # weakened: the room there is, made small so that a few rows are too many
            cut = ask(pid)["doses"]
        self.assertEqual(([r["at"] for r in cut["today"]], cut["any_time"], cut["more"]), (["20:00"], [], 2))
        with dbm.transaction(made.DB):
            med_reminders.remove(made.DB, pid, rid)
        # too many for one answer: the open ones, and how many more there are
        with mock.patch.object(phone_overview, "ROOM", 100):   # weakened: the room there is, made small so that a few rows are too many
            self.assertEqual([ask(pid)["doses"][k] for k in ("today", "any_time", "more", "more_said")], [[], [], 3, "3 more on Medications"])
        with mock.patch.object(phone_overview, "ROOM", len(records._dumps(got)) - 1):   # weakened: the room there is, made small so that a few rows are too many
            cut = ask(pid)["doses"]
        self.assertEqual(([r["at"] for r in cut["today"]], [r["name"] for r in cut["any_time"]], cut["more"], cut["more_said"]), (["20:00"], ["Vitamin D"], 1, "1 more on Medications"))

    def test_no_doses_said_as_the_page_says_it(self):
        seen_as()
        span = lambda name, a, b=None: (name, a, b)   # noqa: E731
        for meds in ([span("Oldol", "2020-01-10", "2020-03-10")], [span("Newol", "2026-12-05")], [span("Newol", "2026-12-05"), span("Laterol", "2027-01-05")]):
            pid = profile("None")
            for name, start, stop in meds:
                self.own(pid, name, start, stop)
            listed = json.loads(records.page(made.DB, pid)[0])["medications"]
            page = page_js(f"(useDates('America/New_York', 'mdy'), Date.now = () => {int(clock.time() * 1000)}, MEDS = {json.dumps(listed)}, MEDS.forEach(m => m.spans.forEach(s => {{ s.ts = zParse(s.from); s.te = s.to ? zParse(s.to) : null; }})),"
                           " under(ovToday()).find(x => has(x, 'hint')).attrs.text)", page_code(), PRE)
            # (the page's "the records give each an end" isn't true of one known from a pharmacy fill)
            self.assertEqual(ask(pid)["doses"]["none_said"], page.replace("current: the records give each an end.", "current."))

    def schedule(self, pid, body, name="Lisinopril"):
        """A line at 08:00 of the medication, kept as it is or, with body, as that: one that can't be read."""
        with dbm.transaction(made.DB):
            rid = med_reminders.add(made.DB, pid, phone.session(made.DB), {"med": medications.med_key(name), "text": name, "from": "2026-01-01", "times": ["08:00"]})
            if body:
                made.DB.execute("UPDATE med_reminders SET body=? WHERE id=?", (body, rid))
            records._bump(made.DB, pid)
        return rid

    def test_a_schedule_line_that_cant_be_read_is_said(self):
        """In Medications' words and shape, beside the doses there are; and never that there are none."""
        seen_as()
        key = phone_meds.ref(medications.med_key("Lisinopril"))
        spoiled = crypto.enc(json.dumps({"med": medications.med_key("Lisinopril"), "times": 5}))
        pid = profile("One of two")
        self.own(pid, "Lisinopril", "2026-01-10", None)
        self.schedule(pid, None)
        self.assertIsNone(ask(pid)["doses"]["damaged"], "the control")
        bad = [self.schedule(pid, b) for b in (spoiled, "enc:made up")]
        got = ask(pid)
        self.assertEqual(got["doses"]["damaged"], {"said": phone_meds.DAMAGED[1].format(n=2), "lines": [{"id": bad[0], "key": key}, {"id": bad[1], "key": None}]})
        self.assertEqual(got["doses"]["damaged"], inside("GET", f"/api/profiles/{pid}/phone/medications").json()["damaged"])
        self.assertEqual([(r["at"], r["state"]) for r in got["doses"]["today"]], [("08:00", None)])
        with mock.patch.multiple(phone_overview, ROOM=100, LINES=1):   # weakened: the room there is, made small so that a row and a line are too many
            got = ask(pid)["doses"]
        self.assertEqual((got["today"], got["more"], got["damaged"]), ([], 1, {"said": phone_meds.DAMAGED[1].format(n=2), "lines": [{"id": bad[0], "key": key}]}))
        for what, stop in (("Now", None), ("Over", "2026-03-10"), ("Nothing", None)):
            with self.subTest(what):   # it's the only line there is: of a medication taken now, of one that's over, of none that's known
                pid = profile(what)
                if what != "Nothing":
                    self.own(pid, "Lisinopril", "2026-01-10", stop)
                bad = self.schedule(pid, spoiled)
                got = ask(pid)
                self.assertEqual(got["doses"]["damaged"], {"said": phone_meds.DAMAGED[0], "lines": [{"id": bad, "key": key if what != "Nothing" else None}]})
                self.assertEqual((got["doses"]["today"], got["doses"]["none_said"]), ([], None))
                self.assertEqual((got["headline"], got["empty"]), ("No lab results yet", False))

    def own(self, pid, name, start, stop):
        """A medication listed by an import."""
        d = {"type": "med", "instructions": "", "status": "Stopped" if stop else "Active", **({"end": stop} if stop else {})}
        bring(pid, {"events": [{"id": 1, "t": start, "k": "med", "title": name, **({"end": stop} if stop else {})}], "details": {"1": d}, "labs": []})

    def test_whats_new_till_its_seen(self):
        seen_as()
        t = "2026-11-19T08:00:00"
        pid = profile("New")
        self.assertIsNone(ask(pid)["new"])
        data = drawn(t, one("Zinc", t), lab("Iron", "", [], txt=[[t, "Seen"]]))
        data["events"] += [{"id": 5, "t": t, "k": k, "title": k} for k in ("visit", "claim")]
        first = bring(pid, data, "ccda")
        bring(pid, [one("Typed", t)], by=made.UID)   # what they typed in isn't news
        got = ask(pid)["new"]
        self.assertEqual(got, {"said": "New: Health summary", "under": "2 lab results, 1 visit", "import": first})
        self.assertEqual(ask(pid)["new"], got, "looking marks nothing")
        more = [bring(pid, [one(f"Lab {i}", t)], "ccda") for i in range(4)]
        self.assertEqual((ask(pid)["new"]["said"], ask(pid)["new"]["import"]), ("New: Health summary, Health summary, Health summary, and 2 more", more[-1]))
        r = inside("PUT", f"/api/profiles/{pid}/news/seen", {"import": more[-1]})
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(ask(pid)["new"])
        bring(pid, {"events": [{"id": 1, "t": t, "k": "claim", "title": "Claim"}], "details": {}, "labs": []})
        self.assertIsNone(ask(pid)["new"], "of a kind with no screen alone")
        said = bring(pid, [one("Lead", t)], "ccda")
        bring(pid, {"events": [{"id": 1, "t": t, "k": "claim", "title": "Claim"}], "details": {}, "labs": []})
        self.assertEqual(ask(pid)["new"]["import"], said, "the newest that was said")

    def test_a_letter_and_its_file_are_one(self):
        """What came, and what there is: a file is counted only where no record that's counted is it."""
        seen_as()
        pid, t = profile("Letters"), "2026-11-19T08:00:00"
        files = {i: f"/api/profiles/{pid}/documents/{i:032x}" for i in (1, 2, 3)}
        kinds = {1: ("letter", {}), 2: ("claim", {}), 3: ("letter", {"hidden": 1})}
        iid = bring(pid, {"events": [{"id": i, "t": t, "k": k, "title": k, **more} for i, (k, more) in kinds.items()],
                          "details": {str(i): {"type": "file", "url": url} for i, url in files.items()}, "labs": []})
        with dbm.transaction(made.DB):
            for i in (1, 2, 3, 4):
                made.DB.execute("INSERT INTO documents(id, profile_id, import_id, path, ext) VALUES(?, ?, ?, ?, 'pdf')", (f"{i:032x}", pid, iid, crypto.enc(os.path.join(made.TMP, "none.pdf"))))
        self.assertEqual(len(records.document_list(made.DB, pid)[1]), 3)
        got = ask(pid)
        self.assertEqual((got["headline"], got["new"]["under"]), ("1 letter, 1 claim and 2 attached files so far", "1 letter, 3 attached files"), "a claim has no screen: its file is told of")

    def test_records_counted_in_the_pages_words(self):
        cases = [{"results": 1, "kinds": {"visit": 1, "zzz": 2, "exercise": 3}, "documents": 1, "watch_days": 2, "workouts": 1, "readings": 1},
                 {"results": 27, "kinds": {k: 2 for k in phone_overview.KINDS}}, *({"results": 0, "kinds": {k: 1}} for k in (*phone_overview.KINDS, "contact"))]
        page = page_js(f"[{json.dumps(cases)}.map(c => newsCountsLine({{counts: c}}, d => d)), NEWS_KIND]", page_code(), PRE)
        self.assertEqual([", ".join(phone_overview._counted(**c)) for c in cases], page[0])
        self.assertEqual({k: list(v) for k, v in phone_overview.KINDS.items()}, page[1])

    def test_the_backup(self):
        seen_as(zone="")   # (the day one was saved is the machine's, which on a phone is the person's)
        pid = profile("Backup", [one("Zinc", "2026-11-19T08:00:00")])
        self.assertEqual(ask(pid)["backup"], {"said": "No backup yet. If you lose this phone, the records on it are gone.", "asks": True})
        try:
            for days, said, asks in ((0, "Last backup today", False), (1, "Last backup yesterday", False), (35, "New records aren't in your backup yet. Last backup 5 weeks ago.", True), (800, "New records aren't in your backup yet. Last backup 2 years ago.", True)):
                with dbm.transaction(made.DB):
                    dbm.meta_set(made.DB, phone_backup.SAVED_META, json.dumps({"at": clock.time() - days * 86400, "revs": {}}))
                self.assertEqual(ask(pid)["backup"], {"said": said, "asks": asks})
        finally:
            with dbm.transaction(made.DB):
                dbm.meta_set(made.DB, phone_backup.SAVED_META, None)

    def test_what_the_app_has_to_tell(self):
        seen_as()
        pid = profile("Told", drawn("2026-11-19T08:00:00", one("Zinc", "2026-11-19T08:00:00")))
        self.assertEqual(ask(pid)["notices"], [], "the control")
        with mock.patch.multiple(phone, _sound=False, _asked=time.monotonic()):   # weakened: what the start's check found
            self.assertEqual(ask(pid)["notices"], [{"id": "damaged", "said": phone.TOLD_SAID}])
            self.assertEqual(inside("GET", "/api/me").json()["damaged"], phone.TOLD_SAID, "the same words")
        self.assertEqual(ask(pid)["notices"], [])

    def test_another_time_zone_is_told_and_noted(self):
        """Noted as it's told, so it's asked outside what holds the records still."""
        def opened(zone):
            os.environ["TZ"] = zone
            time.tzset()
            phone_more.begins()

        def forgotten():   # for the tests after it: no zone noted, as at the first opening
            os.environ.pop("TZ", None) if was is None else os.environ.__setitem__("TZ", was)
            time.tzset()
            made.DB.execute("DELETE FROM meta WHERE k=?", (phone_more.ZONE_META,))
            phone_more.begins()
        was = os.environ.get("TZ")
        self.addCleanup(forgotten)
        seen_as()
        pid = profile("Moved", {"events": [{"id": 1, "t": "2026-01-10", "k": "med", "title": "Vitamin D"}],
                                "details": {"1": {"type": "med", "instructions": "", "status": "Active"}}, "labs": []})
        with dbm.transaction(made.DB):
            med_reminders.add(made.DB, pid, phone.session(made.DB), {"text": "Iron", "med": medications.med_key("Vitamin D"), "from": "2026-01-01", "times": ["08:00"]})
        opened("America/New_York")
        ask(pid)
        opened("Asia/Tokyo")
        for _ in range(2):   # asked twice in one opening
            self.assertEqual(ask(pid)["notices"], [{"id": "zone", "said": phone_more.ZONE_SAID}])
        opened("Asia/Tokyo")
        self.assertEqual(ask(pid)["notices"], [], "once")

    def test_who_may_ask(self):
        pid = profile("Asked")
        for path in (f"/api/profiles/{pid}/phone/overview", "/api/profiles/999999/phone/overview"):
            self.assertEqual(mode.client.get(path).status_code, 404, "only the app itself is answered")
        self.assertEqual(inside("GET", "/api/profiles/999999/phone/overview").status_code, 404)
        other = made.prof.create_profile(made.DB, "With nobody named (fictional)")
        with mock.patch.object(mode.main, "role_of", return_value=None):   # weakened: no role, which no phone gives, so that what each route asks for is seen
            self.assertEqual(inside("GET", f"/api/profiles/{other}/phone/overview").status_code, 404)
            self.assertEqual(inside("PUT", f"/api/profiles/{other}/news/seen", {"import": 1}).status_code, 404)
        self.assertEqual(inside("GET", f"/api/profiles/{other}/phone/overview").status_code, 200, "each profile on a phone is its one person's")


class Size(Same):
    def test_ten_years_in_a_second(self):
        seen_as()
        pid = made.ten_years()
        records.forget()   # as at the app's start
        start = time.perf_counter()
        r = inside("GET", f"/api/profiles/{pid}/phone/overview")
        took = time.perf_counter() - start
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(r.body), 200_000)
        start = time.perf_counter()
        inside("GET", f"/api/profiles/{pid}/phone/overview")
        again = time.perf_counter() - start
        print(f"\nten years: {took:.2f} s with nothing kept, {again:.2f} s after, {len(r.body):,} bytes")
        self.assertLess(again, 1)
        self.assertLess(took, 5)   # (the records put together from the database; docs/performance.md has that)

    def test_a_crafted_file(self):
        """Names, units and words as long as a file may have, and fields of another kind than they should be."""
        seen_as()
        long, t = "検査" * 3000, "2026-11-19T08:00:00"
        labs = [lab(f"{i} {long}", long, [[t, 50, 1, 9, "", "50"]], long, txt=[[t, long]]) for i in range(60)]
        events = [{"id": 1, "t": t, "k": "lab", "title": long}, {"id": 2, "t": None, "k": "lab", "title": 5}, {"id": 3, "t": "x", "k": long, "title": ""},
                  *({"id": 10 + i, "t": "2026-01-10", "k": "med", "title": f"{i} {long}"} for i in range(100))]
        details = {str(10 + i): {"type": "med", "instructions": long, "status": "Active"} for i in range(100)}
        up = [{"t": "2026-12-20", "title": f"{i} {long}", "who": [long]} for i in range(500)] + [{"t": "2026-12-20", "title": {"a": 1}, "who": long}, 7, None]
        pid = profile("Long", {"events": events, "details": details, "labs": labs, "upcoming": up})
        r = inside("GET", f"/api/profiles/{pid}/phone/overview")
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(r.body), 200_000)
        got = r.json()
        self.assertEqual((len(got["outside"]), got["doses"]["more"] + len(got["doses"]["any_time"])), (14, 100))
        self.assertGreater(got["doses"]["more"], 0)
        # its draw's day corrected, with a report's rows and a result's marks of another kind than they should be
        rows = {"1": {"type": "labday", "ids": [4, 9, "x", None]}, "4": {"type": "result", "rows": [5, [], [None], [None, None, 7], ["0", "50", long, long, long]]}}
        pid = profile("Odd", {"events": [events[0], {"id": 4, "t": t, "k": "labitem", "title": long}, {**events[0], "id": 5, "t": "2026-11-19T17:00:00"}, *events[1:3]], "details": rows,
                              "labs": [{**x, "editedDay": odd} for x, odd in zip(labs, ([5], {"0": 5}, {"0": {"t": 5}}, "x"))]})
        self.edited(pid, t, "hide")
        self.assertIn("4 of 4 labs", ask(pid)["headline"])   # (the draw that stands has none)
        # a draw before there are dates, and lists that aren't
        early = "0001-01-01T00:00:00+14:00"
        for zone in ("America/New_York", "Asia/Tokyo"):
            seen_as(zone=zone)
            pid = profile("Early", drawn(early, one("Zinc", early, 12), upcoming=5, problems={"a": 1}))
            self.assertEqual(plain(ask(pid)["headline"]), "The one result from Jan 1, 1 is outside its reference range")


if __name__ == "__main__":
    unittest.main(verbosity=2)
