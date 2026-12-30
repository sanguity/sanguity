#!/usr/bin/env python3
"""The phone app's Medications (server/phone_meds.py, server/routes_phone_meds.py), asked as the app asks, against the
records page's own code: www/js's renderMedications, todayDoses and openMedication run in node on the same records, at the
same moment, in the same zone and date format. For every made-up sample (the importers' fixtures), the demo's ten years
and made-up medications with a case for each rule: today's rows with their words, what's current and since when, what
ended, and each medication's page.

Then: today in the person's own zone; the nights the clocks change; a dose logged once, however it's sent again; one that
came in between; taken back; what's refused; who may ask; how big an answer is. Fictional data only.

  python3 tests/test_phone_meds.py
"""
import datetime, itertools, json, logging, os, re, shutil, subprocess, sys, threading, unittest
from unittest import mock
from zoneinfo import ZoneInfo

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported

sys.path.insert(0, os.path.join(mode.ROOT, "tools"))
import make_samples   # noqa: E402
from pagejs import page_js, ROW_PAGE, SHEET_PAGE   # noqa: E402

from server import calendar, clock, config, importers, med_log, med_reminders, med_supply, medications, once, phone, phone_meds, plainwords, profiles as prof   # noqa: E402
from server import db as dbm, records, routes_meds, settings, supply, watch_store   # noqa: E402

logging.getLogger("sanguity.security").setLevel(logging.ERROR)
inside, database = mode.inside, mode.database
NY, DAILY = "America/New_York", list(med_reminders.DAYS)
NOON = "2026-12-11T12:00"   # a Friday
ONE = {"amount": 1, "unit": "tablet"}
WAYS = [(NY, "mdy"), ("Asia/Tokyo", "dmy"), ("Europe/Berlin", "ymd")]


def setUpModule():
    mode.setUpModule()


def tearDownModule():
    mode.tearDownModule()
    shutil.rmtree(mode.TMP, ignore_errors=True)


# ---------------------------------------------------------------- the page

FILES = ["dates.js", "doserow.js", "meds.js", "medlog.js", "medications.js", "supply.js", "medmine.js"]
PRE = ROW_PAGE + """
var DAY = 864e5, WATCH = null, JOURNAL = [], EV = [], byId = new Map(), PROFILE = {id: 1, role: "owner"}, ME = {calendar_feeds: 0}, state = {preset: "all", tab: "medications"};
var canEdit = () => true, DRAWER_FORMS = "form", shownTabs = () => [], drawerHeld = () => false, drawerBusy = () => null, showDrawer = () => {}, renderTimeline = () => {}, ckMonth = () => "", ckCalendar = () => null;
var present = (...kids) => kids.flat().filter(k => k != null), keepDates = s => [s], plainText = s => s, aboutWords = () => null, tabHead = () => {}, keepFocus = f => f(), requestAnimationFrame = () => {};
var drawerSect = text => el("h4", {class: "sect", text}), scrollBox = (a, ...kids) => el("div", a, ...kids), uidNext = () => "u", MILESTONES = [], PRESET_DAYS = {}, isYearKey = () => false;
var drawerFacts = rows => el("dl", {}, rows.filter(([k, v]) => v != null && v !== "").map(([k, v]) => el("fact", {k, v})));
var emptyState = () => null, recDocsPart = () => null, importName = imp => { const s = imp == null ? null : (DATA.imports || {})[imp]; return s ? s.name || s.label : ""; };
var BOX = null, VIEW = {addEventListener() {}, replaceChildren(...k) { BOX = {tag: "box", attrs: {}, kids: k}; }, closest: () => null}, drawer = {dataset: {}, classList: {contains: () => false}};
var $ = q => q === "#view-medications" ? VIEW : /^#opt/.test(q) ? {closest: () => null, after() {}, remove() {}} : null;
var el0 = el; el = (...a) => { const x = el0(...a); x.dataset ||= {}; x.append = (...k) => x.kids.push(...k.flat(Infinity).filter(y => y != null && y !== false)); x.replaceChildren = (...k) => { x.kids.length = 0; x.append(...k); }; x.querySelectorAll = () => []; x.querySelector = q => q === "h2" ? {} : null; return x; };
document.querySelector = () => null; document.getElementById = () => null;
"""
READ = r"""
drawMedLane = () => {}; medChart = () => null; medStrip = () => null; drawerHead = (k, t, u) => { BODY = el("body", {t, u}); return BODY; }; supplyRemindPart = () => []; supplyUsualForm = () => null; supplyCountForm = () => null;
supplyLoad = () => {}; var BODY = null;
const kids = x => x && typeof x === "object" ? x.kids || [] : [], walk = x => [x, ...kids(x).flatMap(walk)].filter(y => y && typeof y === "object");
const has = (x, c) => String(x.attrs?.class || "").split(" ").includes(c), all = (x, c) => walk(x).filter(y => has(y, c)), first = (x, c) => all(x, c)[0];
const text = x => x == null ? null : typeof x !== "object" ? String(x) : has(x, "dose-check") || has(x, "vh") || has(x, "med-k") ? "" : (x.attrs?.text ?? "") + kids(x).map(text).join("");
const seen = x => x ? text(x) || null : null;
function row(li) {
  const key = li.attrs["data-dose-row"], slot = first(li, "dose-slot"), buttons = walk(li).filter(x => x.tag === "button" && !has(x, "dose-med") && x.attrs.text);
  return {at: key.slice(key.lastIndexOf(" ") - 6).match(/ (\d\d:\d\d)/)?.[1] || null, name: first(li, "dose-med").attrs.text, slot: slot.attrs.text || kids(slot)[0], amount: kids(slot)[slot.attrs.text ? 0 : 2] || null,
    logged: all(li, "dose-done").map(seen), button: buttons[0]?.attrs.text || null, what: buttons[0]?.attrs["aria-label"]?.replace("Mark taken: ", "") || null};
}
const hints = b => walk(b).filter(x => x.tag === "p" && has(x, "hint")).map(text).filter(t => /^The records list /.test(t));
function show(run) {
  useDates(run.zone, run.fmt); Date.now = () => run.now;
  DATA = JSON.parse(run.data); WATCH = {med_doses: run.sent}; byId = new Map((DATA.events || []).map(e => [e.id, {...e, ts: zParse(e.t)}]));
  PROFILE = {id: 1, role: "owner"}; SUPPLY = {pid: 1, day: zToday(), lead: 7, words: run.words, est: run.est};
  medsLoad(); medLogLoad(); BOX = null; renderMedications();
  const today = walk(BOX).find(x => x.attrs?.id === "medToday"), li = c => { const b = walk(BOX).find(x => x.attrs?.id === c || has(x, c)); return b ? walk(b).filter(x => has(x, "med-row")) : []; };
  const rows = today ? walk(today).filter(x => x.attrs?.["data-dose-row"]).map(row) : [];
  const words = {}; for (const m of MEDS) { openMedication(m); words[m.key] = page(BODY, m); }
  return {today: rows.filter(r => r.at), rest: rows.filter(r => !r.at), notes: hints(BOX), week: today ? seen(first(today, "dose-week")) : null,
    now: li("medCurrent").map(x => ({key: x.attrs["data-med-key"], name: first(x, "n").attrs.text, listed: seen(first(x, "s")), when: text(first(x, "r")), sched: seen(first(x, "med-sched"))})),
    ended: li("med-past").map(x => ({key: x.attrs["data-med-key"], name: first(x, "n").attrs.text, under: seen(first(x, "s"))})), pages: words};
}
function page(b, m) {
  const [again, ...rest] = [all(b, "medchanges").find(u => !u.attrs["aria-label"]), all(b, "medchanges").find(u => u.attrs["aria-label"])];
  const r = x => kids(x).filter(y => y != null).map(y => (has(y, "vh") ? y.attrs.text : text(y)).trim()).join(" · ") || seen(x);   // (a fill's or a change's day: seen in its badge, said beside it)
  const list = c => { const u = c === "medchanges" ? rest[0] : first(b, c); return u ? kids(u).map(x => [text(walk(x).find(y => has(y, "n"))), r(first(x, "r")), seen(first(x, "s"))]) : []; };
  const sup = first(b, "sup"), counts = sup && first(sup, "sup-counts");
  return {kind: b.attrs.u, notes: hints(b), found: seen(first(b, "med-find")), facts: walk(b).filter(x => x.tag === "fact").map(x => [x.attrs.k, x.attrs.v]), listings: list("medspans"), changes: list("medchanges"), again: again ? kids(again).map(text) : [], fills: list("medfills"),
    lines: all(b, "mr-item").map(x => [seen(first(x, "mr-says")), seen(first(x, "mr-state"))]), low: !!(sup && first(sup, "sup-low")), change: walk(b).filter(x => x.tag === "tr" && kids(x)[0]?.attrs.scope === "row").map(x => kids(x).map(text)),
    supply: sup ? kids(sup).filter(x => x.tag === "p" && !String(text(x)).startsWith("A count from the records")).map(x => text(kids(x)[0])).filter(Boolean) : null, counts: counts ? kids(counts).map(x => text(kids(x)[0])) : [],
    week: seen(first(b, "dose-week")), log: all(b, "dose-item").slice(0, 10).map(x => [seen(first(x, "dose-says")), seen(first(x, "dose-src")), seen(first(x, "dose-note"))])};
}
"""


def on_the_page(runs):
    path = os.path.join(mode.TMP, "read.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(READ + f"\nvar RUNS = {json.dumps(runs)};")
    return page_js("RUNS.map(show)", [*FILES, path], PRE)


def at(wall, zone=NY, fold=0):
    """The instant a wall-clock time names in the zone."""
    return datetime.datetime.fromisoformat(wall).replace(tzinfo=ZoneInfo(zone), fold=fold).timestamp()


def now(wall, zone=NY, fold=0):
    """The app's clock stopped then."""
    t = at(wall, zone, fold)
    return mock.patch.object(clock, "time", lambda: t)   # weakened: the clock stopped at one moment


def settle(zone=NY, fmt="mdy"):
    with database() as db, dbm.transaction(db):
        for k, v in (("dates.timeZone", zone), ("dates.format", fmt)):
            settings.put(db, k, v, uid=mode.person_id())


def profile(name="Ben"):
    return inside("POST", "/api/profiles", {"name": name}).json()["id"]


def bring(pid, data, fmt="csv-labs"):
    with database() as db, dbm.transaction(db):
        records.store(db, pid, json.loads(json.dumps(data)), "upload", fmt)


def med(name, day, dose="", status="Active", **d):
    return "med", name, day, {"type": "med", "instructions": dose, "status": status, **d}


def rx(name, day, kind="med", **d):
    return "rx", name, day, {"type": kind, **d}


def listed(*rows):
    return {"labs": [], "events": [{"id": i, "t": t, "k": k, "title": name, "sub": ""} for i, (k, name, t, _) in enumerate(rows, 1)],
            "details": {str(i): d for i, (_, _, _, d) in enumerate(rows, 1)}}


def line(pid, key, times=(), amounts=None, days=DAILY, start="2026-12-01", until=None, on=True, paused=False, dose=None, tz=NY):
    with database() as db, dbm.transaction(db):
        s = phone.session(db)
        r = med_reminders.check(db, pid, key, list(times), days, start, until, tz, None, amounts and list(amounts), not times, dose)
        rid = med_reminders.add(db, pid, s, r, on)
        if paused:
            med_reminders.change(db, pid, rid, s, paused=True)
    return rid


def dose(pid, key, t, status="taken", slot=None, amount=None, note=None, need=False, by=None):
    with database() as db, dbm.transaction(db):
        s = {**phone.session(db), **({"username": by} if by else {})}
        return med_log.add(db, pid, s, med_log.check(db, pid, key, t, status, note, slot, None, None, amount, need))


def logged(pid):
    with database() as db:
        return [(d["t"], d["status"], d["slot"]) for d in med_log.listing(db, pid)]


def own_clock(said):
    """What the page says of a schedule line, but for the zone it names at the end of one saved in another, "(Asia/Tokyo time)":
    the one difference to the phone, where a line's times are the phone's own clock's whatever zone it was saved in."""
    return re.sub(r" \([^()]+ time\)$", "", said)


def own_clocks(page):
    """What the page shows, but for the zone it names after a time of a line saved in another ("8:00 AM Tokyo time"), as own_clock."""
    return json.loads(re.sub(r"(\d:\d\d(?:\u00a0|\\u00a0)[AP]M) (?:[A-Z]\w* )+time", r"\1", json.dumps(page, ensure_ascii=False)))


def meds_of(pid):
    r = inside("GET", f"/api/profiles/{pid}/phone/medications")
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def page_of(pid, key, **after):
    r = inside("GET", f"/api/profiles/{pid}/phone/medications/{key}" + ("?" + "&".join(f"{k}={v}" for k, v in after.items()) if after else ""))
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def whole(pid):
    """The medications, and each one's page, every list to its end."""
    got = meds_of(pid)
    for k in ("now", "ended"):
        while got[k + "_next"] is not None:
            more = inside("GET", f"/api/profiles/{pid}/phone/medications?{k}={got[k + '_next']}").json()
            got[k], got[k + "_next"] = got[k] + more[k], more[k + "_next"]
    pages = {}
    for m in got["now"] + got["ended"]:
        page = pages[m["key"]] = page_of(pid, m["key"])
        for k in ("listings", "changes", "fills"):
            while page[k]["next"] is not None:
                more = page_of(pid, m["key"], **{k: page[k]["next"]})[k]
                page[k] = {"rows": page[k]["rows"] + more["rows"], "next": more["next"]}
    return got, pages


def tap(pid, dose_id, state="taken", once_key=None, **more):
    return inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": dose_id, "state": state, **more}, {"x-sanguity-once": once_key} if once_key else None)


def simple(times=("08:00", "20:00"), since="2026-06-01", **kw):
    """A profile with one medication, taken at these times."""
    pid = profile()
    bring(pid, listed(med("Fictionamide 10 mg tablet", since, "Take 1 tablet twice daily")))
    if times is not None:
        line(pid, "fictionamide", times, [ONE] * len(times), **kw)
    return pid


def made_up():
    """Medications with a case for each rule; the profile and the dose that came from Apple Health."""
    pid = profile()
    name = "Fictionamide 10 mg tablet"
    bring(pid, listed(
        med(name, "2024-03-04", "Take 1 tablet twice daily"), med(name, "2025-06-01", "Take 2 tablets twice daily", prescriber="Dr. Avery Lin"),
        rx(name, "2026-11-02T23:30:00-05:00", daysSupply="30", pharmacy="Corner Pharmacy"), rx("FICTIONAMIDE 10 MG TAB", "2026-10-01", quantity="60 TAB"),
        rx(name, "2026-12-05", kind="claim", status="Denied"),
        med("Calmora 5 mg", "2023-01-01", "One at night", "Stopped"), med("Calmora 5 mg", "2026-02-01", "One at night"),          # stopped, then listed again
        med("Oldazole 20 mg capsule", "2020-01-01", end="2020-03-01"), med("Shortacin 250 mg", "2021-05-05", "For 1 day", "Completed"),
        med("Laterol inhaler", "2027-01-03", "2 puffs"), med("Aheadine 1 mg", "2026-05-01", "One"), med("Aheadine 1 mg", "2026-12-20", "Two"),
        rx("Fillonly cream", "2025-02-01", daysSupply="10"), rx("Fillonly cream", "2025-03-01"), rx("Voidol 5 mg", "2025-03-01", kind="claim", status="Denied"),
        med("Needalin 100 mcg inhaler", "2026-01-01", "2 puffs as needed"), med("Bothamine 5 mg tablet", "2026-01-01"), med("Anytimol 5 mg", "2026-01-01"),
        med("Pausatine 5 mg", "2026-01-01"), med("Nightolol 5 mg", "2026-01-01"), med("Stopsoon 5 mg", "2026-01-01"), med("Twicetab 5 mg", "2026-01-01"),
        med("Hidden 1 mg", "2026-01-01"), med("Gapidine 5 mg", "2026-10-31", end="2026-11-30")))
    puffs = {"amount": 2, "unit": "puffs"}
    line(pid, "fictionamide", ["08:00", "20:00"], [{"amount": 2, "unit": "tablets"}, {"amount": 1.5, "unit": "tablets"}])
    line(pid, "fictionamide", ["13:00"], None, ["mo", "fr"], until="2027-01-31", on=False)
    line(pid, "fictionamide", ["09:00"], [ONE], until="2026-12-03", start="2026-12-01")
    line(pid, "needalin", dose=puffs, on=False)
    line(pid, "bothamine", ["07:00"], [ONE], ["mo", "tu", "we", "th", "fr"], tz="Asia/Tokyo")
    line(pid, "bothamine", days=["sa", "su", "fr"], dose=None, on=False)
    line(pid, "pausatine", ["08:00"], [ONE], paused=True)
    line(pid, "nightolol", ["23:30", "00:50"], [ONE, ONE], ["sa", "su", "fr", "th"])
    line(pid, "twicetab", ["08:00", "08:00", "10:15", "10:15"], [ONE, ONE, ONE, {"amount": 5, "unit": "ml"}])
    line(pid, "laterol", ["08:00"], [ONE], start="2027-01-03")
    line(pid, "stopsoon", ["08:00"], [ONE])
    dose(pid, "fictionamide", "2026-12-11T08:05", slot="08:00", amount={"amount": 2, "unit": "tablets"})
    dose(pid, "fictionamide", "2026-12-10T21:30", "late", slot="20:00", note="Forgot")
    dose(pid, "fictionamide", "2026-12-10T08:00", "skipped", slot="08:00")
    dose(pid, "needalin", "2026-12-11T09:00", amount=puffs, need=True, by="olive")
    dose(pid, "bothamine", "2026-12-11T03:00")
    dose(pid, "nightolol", "2026-12-11T00:05")             # yesterday's 23:30
    dose(pid, "nightolol", "2026-12-11T11:00", "skipped")  # none of the schedule's
    dose(pid, "anytimol", "2026-12-11T10:00", "skipped")
    dose(pid, "twicetab", "2026-12-11T08:00", slot="08:00")
    with database() as db:
        s = phone.session(db)
        own = {"name": "Magnesium", "strength": "200 mg", "dose": "1 a day", "start": "2026-05-01", "note": "From the pharmacy", "route": "Oral"}
        medications.add_own(db, pid, s, medications.check(own, True))
        medications.mark_stopped(db, pid, s, "stopsoon", "2026-12-10", "Made her dizzy")
        medications.mark_stopped(db, pid, s, "twicetab", "2026-12-01", "Ran out")
        medications.started_again(db, pid, s, "twicetab", "2026-12-04")
        medications.set_change(db, pid, s, "hidden", medications.record_listed(db, pid, "hidden"), hidden=True)
        medications.set_change(db, pid, s, "anytimol", medications.record_listed(db, pid, "anytimol"), fields=medications.check({"name": "Anytimol", "dose": "Half", "start": "2025-12-30"}, False))
        numbers = med_supply.with_settings(None, "bothamine", "Bothamine", {"usual_days": 30, "remind": False, "off": False})
        with dbm.transaction(db):
            med_supply.put(db, pid, s, med_supply.with_count(numbers, "bothamine", "Bothamine", {"day": "2026-12-08", "amount": 6, "unit": "tablets"}, datetime.date(2026, 12, 11)))
            med_supply.put(db, pid, s, med_supply.with_settings(None, "pausatine", "Pausatine", {"off": True}))
    return pid


SENT = [["2026-12-11T10:10:00-05:00", "Twicetab 5 mg", "taken", 2.5, "count", "Apple Health"], ["2026-12-09T10:10:00-05:00", "Anytimol", "skipped", None, "", "Apple Health"],
        ["2026-12-11T06:00:00-05:00", "Unlisted 5 mg", "taken"]]
MADE = {}


def once_made(name, make):
    if name not in MADE:
        settle()
        MADE[name] = make()
    return MADE[name]


def ten_years():
    out = os.path.join(mode.TMP, "ten-years")
    subprocess.run([sys.executable, "-I", os.path.join(mode.ROOT, "demo", "generate.py"), out, "--end", "2026-11-15", "--big"], check=True, stdout=subprocess.DEVNULL)
    pid = profile("Ten years")
    with database() as db:
        prof.import_dataset(db, pid, out)
    with open(os.path.join(out, "data.json"), encoding="utf-8") as f:
        data = json.load(f)
    for r in data["reminders"]:
        line(pid, r["med"], r["times"], r["amounts"] or None, r["days"], r["from"], r["until"], r["on"], dose=r.get("dose"))
    with database() as db, dbm.transaction(db):
        for d in data["doses"]:
            med_log.add(db, pid, phone.session(db), {k: d.get(k) for k in ("med", "name", "t", "status", "note", "slot", "amount", "unit", "asneeded")})
    return pid


STRONG = {"Magnesium": "Magnesium 200 mg"}   # the entries typed in with a strength of its own: the page has it in the line under the name


def ends_with_it(said, state, found, today=""):
    """A line as the page says it, in the phone's words where its medication's stop ends it: the page says "no end date", or the line's own later end.
    today: the day (ISO), through which it stops, and "stopped" is said from the next."""
    over, ahead = re.match(r"Ended (.+): this medication stopped then$", state), re.search(r"; stops (.+?)(?:; |\.$)", found)
    if not over and (not ahead or state.startswith(("Ended", "Not on Today while"))):
        return said
    ways = [f"{d:%b} {d.day}, {d.year}", f"{d.day} {d:%b %Y}", today] if today and (d := datetime.date.fromisoformat(today)) else []
    day, stops = (over[1], "stops" if over[1] in ways else "stopped") if over else (ahead[1], "stops")
    return re.sub(r"(?:, no end date| until [^(]+?)?( \([^()]+ time\))?$", lambda m: f" until {day}, when the medicine {stops}{m[1] or ''}", said, count=1)


def ends_today(state, today):
    """What's under a line on the day its medication stops, where its doses are on Today still: the page says already that it has."""
    d = datetime.date.fromisoformat(today)
    return "Ends today: this medication stops today" if state in [f"Ended {x}: this medication stopped then" for x in (f"{d:%b} {d.day}, {d.year}", f"{d.day} {d:%b %Y}", today)] else state


def as_phone(page, today):
    """The page's answer in the phone's words, where those differ on purpose."""
    named = lambda r: {**r, "name": STRONG.get(r["name"], r["name"])}   # noqa: E731
    what = lambda r: {**named(r), "what": r["what"] and re.sub(r"^[^,]+", lambda m: STRONG.get(m[0], m[0]), r["what"])}   # noqa: E731

    ran_out = lambda t: t.startswith("By this count it ran out about ")   # noqa: E731

    def now_(m):
        paused = m["sched"] and all(" (paused)" in x for x in m["sched"].removesuffix(" · no reminders").split("; "))
        sched = m["sched"] and (m["sched"].removesuffix(" · no reminders") if paused else m["sched"]).replace(" (paused)", "")
        when = m["when"].replace(" · counted to ", " · by this count, ran out about ") if any(ran_out(supply_(t)) for t in page["pages"][m["key"]]["supply"] or ()) else m["when"]
        return {**named(m), "when": when, "sched": sched, "listed": m["listed"].removeprefix(STRONG.get(m["name"], "\0") + " · ")}

    def supply_(t):
        t = re.sub(r"^Counted to (.*), (\d+ days? ago)\.$", r"By this count it ran out about \1, \2.", t)
        t = re.sub(r"^Counted to (.*), (?:about )?(\d+ days?|today)( from today)?\.$", lambda m: f"By this count, enough until about {m[1]}, {m[2]}{(m[3] or '').replace('from today', 'from now')}.", t)
        return t.replace("Not counted: no fill in the records.", phone_meds.NO_FILL)

    def page_(key, p):
        only = p["kind"] == "Your own entry" and not p["again"] and re.fullmatch(r"From [^;]* with no end date\.", p["found"])
        supply_said = p["supply"] and [supply_(t) for t in p["supply"]]
        if p["kind"] == "Your own entry" and not p["fills"] and supply_said == [phone_meds.NO_FILL]:   # (the phone has nothing to say of it)
            supply_said = None
        facts = [x for x in p["facts"] if x[0] != "Why it stopped" or [x[0], x[1]] not in [c[:2] for c in p["change"]]]   # (said once, among what was changed)
        return {**p, "facts": facts, "lines": [[ends_with_it(a, b, p["found"], today), b if key == "pressedol" else ends_today(b, today)] for a, b in p["lines"]], "found": None if only else p["found"],
                "supply": supply_said, "low": p["low"] and not any(map(ran_out, supply_said or ()))}
    return {**page, "today": [what(r) for r in page["today"]], "rest": [named(r) for r in page["rest"]], "now": [now_(m) for m in page["now"]],
            "ended": [named(m) for m in page["ended"]], "pages": {k: page_(k, p) for k, p in page["pages"].items()}}


class Same(unittest.TestCase):
    """What the phone is told, and what the page shows of the same records at the same moment."""
    maxDiff = 6000

    def setUp(self):
        settle()

    def agrees(self, pids, moments=(NOON,), ways=WAYS, sent=()):
        runs, mine = [], []
        with mock.patch.object(watch_store, "load", lambda db, pid: {"med_doses": list(sent)}):   # weakened: only what a watch file would hold of doses, given as they'd be read back, with no export to bring for each
            for zone, fmt in ways:
                settle(zone, fmt)
                for wall in moments:
                    with now(wall, zone):
                        for name, pid in pids.items():
                            with database() as db:
                                body = records.served(db, pid)
                                est = supply.estimate(db, pid, settings.local_now(db, mode.person_id()).date())
                            runs.append({"zone": zone, "fmt": fmt, "now": int(clock.time() * 1000), "data": body.decode() if isinstance(body, bytes) else body or "{}", "sent": list(sent), "words": supply.WORDS, "est": est})
                            mine.append(((name, zone, wall), *whole(pid)))
        for (case, got, pages), page in zip(mine, own_clocks(on_the_page(runs)), strict=True):
            with self.subTest(case):
                self.same(got, pages, page, case[2][:10])
        settle()
        return mine

    def same(self, got, pages, page, today):
        page = as_phone(page, today)
        label = {"taken": "Taken", "late": "Taken late", "skipped": "Skipped"}
        self.assertEqual([(r["at"], r["name"], r["at_said"], r["amount_said"], [r["said"]] if r["said"] else [], None if r["state"] else r["what"]) for r in got["today"]],
                         [(r["at"], r["name"], r["slot"], r["amount"], r["logged"], r["what"]) for r in page["today"]])
        for r in [*got["today"], *(x for r in got["any_time"] for x in r["logged"])]:
            self.assertTrue(not r["state"] or r["said"].startswith(label[r["state"]] + " · "), r)
        self.assertEqual([(r["name"], r["at_said"], r["amount_said"], [x["said"] for x in r["logged"]], r["do_said"]) for r in got["any_time"]],
                         [(r["name"], r["slot"], r["amount"], r["logged"], r["button"]) for r in page["rest"]])
        self.assertEqual((got["week_said"], [re.sub("^For .*?, the records", "The records", x) for x in got["unsure_said"]]), (page["week"], page["notes"]))   # (of which: the phone's own)
        self.assertEqual([(m["key"], m["name"], m["under"], m["schedule_said"]) for m in got["now"]],
                         [(phone_meds.ref(m["key"]), m["name"], ("" if m["listed"] == "Not given" else m["listed"] + " · ") + m["when"].split(" · ")[0], m["sched"]) for m in page["now"]])
        self.assertEqual([m["supply_said"] for m in got["now"]], [next((x for x in m["when"].split(" · ")[2:]), None) for m in page["now"]])
        self.assertEqual([(m["key"], m["name"], m["under"]) for m in got["ended"]], [(phone_meds.ref(m["key"]), m["name"], m["under"]) for m in page["ended"]])
        self.assertEqual(len(pages), len(page["pages"]))
        for key, p in page["pages"].items():
            m = pages[phone_meds.ref(key)]
            rows = lambda xs: [[x["said"], x["when"], x.get("under")] for x in xs]   # noqa: E731
            self.assertEqual((m["kind_said"], m["found"]), (p["kind"], p["found"]), key)
            self.assertEqual([m["unsure_said"]] if m["unsure_said"] else [], p["notes"], key)
            self.assertEqual(tuple(rows(m[k]["rows"]) for k in ("listings", "changes", "fills")), (p["listings"], p["changes"], p["fills"]), key)
            self.assertEqual([x["said"] for x in m["again"]], p["again"], key)
            facts = [[x["label"], x["said"]] for x in m["facts"]]
            self.assertEqual(facts, [x for x in p["facts"] if x[0] != "Added by"], key)
            self.assertEqual([[x["label"], x["said"], x["listed"]] for x in m["change"] or []], p["change"], key)
            phones = lambda t: re.sub(r"^(Remind me o\w+):.*", r"\1", t).replace("not on Today, in the counts or the calendar feed until", "not on Today or in the counts until").replace("on Today or in the calendar feed while", "on Today while")   # noqa: E731
            paused = {x["said"]: x["state_said"] for x in m["schedule"] if x["state"] == "paused"}   # (test_paused has the words)
            self.assertEqual([[x["said"], "Paused: not on Today or in the counts until resumed" if x["said"] in paused and x["state"] == "paused" else x["state_said"]] for x in m["schedule"]], [[own_clock(a), phones(b)] for a, b in p["lines"]], key)
            sup = m["supply"] or {"lines": None, "counts": [], "low_said": None}
            self.assertEqual((sup["lines"], sup["counts"], bool(sup["low_said"])), (p["supply"], p["counts"], p["low"]), key)
            self.assertEqual(m["log"]["week_said"], p["week"], key)
            by = lambda t: (lambda x: x[:1].upper() + x[1:] or None)(re.sub(r"^Logged by phone(?: · )?", "", t))   # noqa: E731
            self.assertEqual([[x["said"], x["from_said"], x["note"]] for x in m["log"]["rows"][:10]], [[a, by(b), c] for a, b, c in p["log"]], key)


class Page(Same):
    def test_every_rule(self):
        mine = self.agrees({"made up": once_made("made up", made_up)}, (NOON, "2026-12-11T00:10", "2026-12-13T23:50"), sent=SENT)
        got = mine[0][1]   # and each rule was there to be held to
        by = {(r["name"], r["at"]): r for r in got["today"]}
        self.assertEqual(by["Fictionamide 10 mg tablet", "08:00"]["said"], "Taken · 8:05\u00a0AM · 2 tablets")
        self.assertEqual(by["Fictionamide 10 mg tablet", "20:00"]["what"], "Fictionamide 10 mg tablet, 1.5 tablets at 8:00\u00a0PM")
        self.assertEqual([r["state"] for r in got["today"] if r["name"].startswith("Twicetab")], ["taken", None, "taken", None])
        self.assertIn("Taken · 10:10\u00a0AM · 2.5 count · from Apple Health", [r["said"] for r in got["today"]])
        rest = {r["name"]: (r["at_said"], r["do_said"]) for r in got["any_time"]}
        self.assertEqual({k: rest[k] for k in ("Needalin 100 mcg inhaler", "Bothamine 5 mg tablet", "Nightolol 5 mg", "Anytimol", "Pausatine 5 mg", "Magnesium 200 mg")},
                         {"Needalin 100 mcg inhaler": ("As needed", "Log a dose"), "Bothamine 5 mg tablet": ("As needed", "Log a dose"), "Nightolol 5 mg": ("Also", "Mark taken"),
                          "Anytimol": ("Any time", "Log a dose"), "Pausatine 5 mg": ("Paused", None), "Magnesium 200 mg": ("Any time", "Mark taken")})
        self.assertIn("for yesterday's 11:30\u00a0PM", json.dumps(got["any_time"], ensure_ascii=False))
        now_ = {m["name"]: m for m in got["now"]}
        self.assertEqual(now_["Fictionamide 10 mg tablet"]["under"], "Take 2 tablets twice daily · Since Mar 4, 2024", "back through a dose change")
        self.assertEqual(now_["Calmora 5 mg"]["under"], "One at night · Since Feb 1, 2026", "not back across the years it was stopped")
        self.assertEqual(now_["Laterol inhaler"]["under"], "2 puffs · Starts Jan 3, 2027")
        self.assertEqual(now_["Aheadine 1 mg"]["under"], "Two · Since May 1, 2026", "a change dated ahead")
        self.assertNotIn("Hidden 1 mg", now_)
        self.assertNotIn("Tokyo", json.dumps(mine[0][2]), "a line saved in Tokyo goes by the phone's clock, and names no zone")
        self.assertEqual({m["name"]: m["under"] for m in got["ended"]},
                         {"Stopsoon 5 mg": "Jan 1, 2026 – Dec 10, 2026 · Why it stopped: Made her dizzy", "Gapidine 5 mg": "Oct 31, 2026 – Nov 30, 2026",
                          "Fillonly cream": "pharmacy fills, Feb 1, 2025 – Mar 1, 2025", "Voidol 5 mg": "no pharmacy fill in the records",
                          "Shortacin 250 mg": "May 5, 2021 – listed as completed", "Oldazole 20 mg capsule": "Jan 1, 2020 – Mar 1, 2020"})
        self.assertTrue(any(m["low_said"] for m in got["now"]))
        pages = {m["name"]: m for m in mine[0][2].values()}
        self.assertIn("Claim denied", [f["said"] for f in pages["Fictionamide 10 mg tablet"]["fills"]["rows"]])
        self.assertEqual([x["said"] for x in pages["Twicetab 5 mg"]["again"]], ["Dec 4, 2026 – no end date"])

    def test_strengths_and_ends(self):
        """More than one strength listed as current, one of them stopped or with its end planned, one no longer listed, one on hold
        and one stopped today: what's current and its words, its schedule, and which of its doses are today's."""
        def make():
            pid = profile()
            bring(pid, listed(
                med("Twostrengthol 10 mg tablet", "2026-01-01", "One"), med("Twostrengthol 20 mg tablet", "2026-03-01", "Two"),
                med("Stoppedstrengthol 10 mg tablet", "2026-01-01", "One"), med("Stoppedstrengthol 20 mg tablet", "2026-03-01", "Two", "Stopped", end="2026-12-05"),
                med("Plannedol 5 mg tablet", "2026-01-01", "One", end="2027-02-01"), med("Endingol 5 mg tablet", "2026-01-01", "One", end="2026-12-11"),
                med("Onholdol 5 mg tablet", "2026-01-01", "One"), med("Unlistedol 5 mg tablet", "2026-01-01", "One", "Last on a visit's list 2026-12-01"),
                med("Pressedol 5 mg tablet", "2026-01-01", "One")))
            for key in ("twostrengthol", "stoppedstrengthol", "plannedol", "endingol", "onholdol", "unlistedol", "pressedol"):
                for times, dose_ in ((["08:00", "20:00"], None), ([], ONE)):   # (set while it was current)
                    with database() as db, dbm.transaction(db):
                        r = med_reminders.check(db, pid, key, times, DAILY, "2026-12-01", None, NY, key, [ONE] * len(times), not times, dose_)
                        med_reminders.add(db, pid, phone.session(db), r, bool(times))
            with database() as db, now("2026-12-11T09:00"):
                s = phone.session(db)
                medications.set_change(db, pid, s, "onholdol", medications.record_listed(db, pid, "onholdol"), fields=medications.check({"name": "Onholdol", "status": "On hold", "stop": "2026-12-11"}, False))
                medications.mark_stopped(db, pid, s, "pressedol", "2026-12-11", "", False)
            return pid
        mine = self.agrees({"strengths": once_made("strengths", make)}, (NOON, "2026-12-12T00:10"))
        got, pages = mine[0][1], {m["name"]: m for m in mine[0][2].values()}
        with self.subTest("each was there to be held to"):
            now_ = {m["name"]: m["under"] for m in got["now"]}
            self.assertTrue(any("; also listed: " in x for x in now_.values()), now_)
            said = {name: m["schedule"][0]["state_said"] for name, m in pages.items() if m["schedule"]}
            self.assertTrue(any("one listing of this medication stopped then" in x for x in said.values()), said)
            self.assertTrue(any(x.startswith("Not on Today while its status is On hold") for x in said.values()), said)
            today = {r["name"].split()[0] for r in got["today"]}
            self.assertLessEqual({"Twostrengthol", "Plannedol", "Endingol", "Unlistedol"}, today)
            self.assertFalse(today & {"Onholdol", "Pressedol", "Stoppedstrengthol"}, today)

    def test_no_dose_today(self):
        """One whose schedule gives nothing today says so, after those that can be taken, with nothing to press; and the list says
        from when and until when a line counts. One with no schedule, or an ended one, is still Any time."""
        def make():
            pid = profile()   # (its lines of no zone: one of another is told apart below, test_a_line_of_another_zone_with_no_dose_today)
            names = ("Aweekly", "Bahead", "Cneedahead", "Dpaused", "Eonepaused", "Fended", "Gnone", "Hdaily", "Ichanged", "Jlogged")
            bring(pid, listed(*(med(f"{n} 5 mg", "2026-01-01", "One") for n in names)))
            line(pid, "aweekly", ["08:00"], [ONE], ["mo"], tz="")
            line(pid, "bahead", ["08:00"], [ONE], start="2026-12-12", tz="")
            line(pid, "cneedahead", start="2026-12-13", dose=ONE, tz="")
            line(pid, "dpaused", ["08:00"], [ONE], paused=True, tz="")
            line(pid, "eonepaused", ["08:00"], [ONE], paused=True, tz="")
            line(pid, "eonepaused", ["09:00"], [ONE], ["mo"], on=False, tz="")
            line(pid, "fended", ["08:00"], [ONE], until="2026-12-10", tz="")
            line(pid, "hdaily", ["08:00"], [ONE], tz="")
            line(pid, "ichanged", ["08:00"], [ONE], until="2026-12-11", tz="")
            line(pid, "ichanged", ["09:30"], [ONE], start="2026-12-12", until="2027-03-01", tz="")
            line(pid, "jlogged", ["08:00"], [ONE], ["mo"], tz="")
            dose(pid, "jlogged", "2026-12-11T10:00")
            return pid
        pid = once_made("no dose today", make)
        mine = self.agrees({"no dose today": pid}, (NOON, "2026-12-12T00:10", "2026-12-14T09:00"))
        got = mine[0][1]
        no, yes = ("Not today", None), ("Any time", "Mark taken")
        self.assertEqual([(r["name"][0], r["at_said"], r["do_said"]) for r in got["any_time"]],
                         [("F", *yes), ("G", *yes), ("A", *no), ("B", *no), ("C", *no), ("D", "Paused", None), ("E", *no), ("J", *no)])
        self.assertEqual([x["said"] for x in got["any_time"][-1]["logged"]], ["Taken · 10:00\u00a0AM"])
        said = {m["name"][0]: m["schedule_said"] for m in got["now"]}
        self.assertEqual(said["I"], "1 tablet at 8:00\u00a0AM every day until Dec 11, 2026; 1 tablet at 9:30\u00a0AM every day from Dec 12, 2026 until Mar 1, 2027")
        self.assertEqual({r["name"][0]: r["at"] for r in mine[2][1]["today"]}, {"A": "08:00", "B": "08:00", "E": "09:00", "H": "08:00", "I": "09:30", "J": "08:00"}, "and on Monday")

    def test_two_sets_of_directions(self):
        """Listed together from one day by one source, each is said with its day, never one instruction made of two, and what the
        records don't say with them; a newer listing's words are never hidden behind an older two's; an older course of another
        strength that was taken to its end leaves the strength before it."""
        def make():
            pid = profile()
            here = {"src": "Maple Grove Clinic"}
            name, five = "Insulin fictargine 100 unit/mL", "Fictarin 5 mg tablet"
            bring(pid, listed(
                med(name, "2026-06-01", "10 units every morning", **here), med(name, "2026-06-01", "22 units at bedtime", **here),
                med("Newerol 5 mg", "2026-05-01", "One in the morning", **here), med("Newerol 5 mg", "2026-05-01", "Two at bedtime", **here), med("Newerol 5 mg", "2026-08-01", "Three at noon", **here),
                med(five, "2026-06-01", "1 on Mon and Fri", **here), med(five, "2026-06-01", "2 on other days", **here), med("Fictarin 1 mg tablet", "2026-07-01", "1 with the 5 mg", **here),
                med("Coursol 5 mg", "2026-01-01", "One daily", **here), med("Coursol 40 mg", "2026-03-01", "One daily", "Completed", end="2026-03-08", **here),
                med("Endedol 5 mg", "2026-06-01", "One in the morning", end="2026-12-05", **here), med("Endedol 5 mg", "2026-06-01", "Two at bedtime", **here),
                med("Changedol 5 mg", "2026-06-01", "One in the morning", **here), med("Changedol 5 mg", "2026-06-01", "Two at bedtime", **here)))
            with database() as db, now(NOON):
                medications.set_change(db, pid, phone.session(db), "changedol", medications.record_listed(db, pid, "changedol"), fields=medications.check({"name": "Changedol", "dose": "Three a day"}, False))
            return pid
        mine = self.agrees({"directions": once_made("directions", make)})
        got, pages = mine[0][1], {m["name"].split()[0]: m for m in mine[0][2].values()}
        self.assertEqual({n: (m["dose_said"], m["unsure_said"]) for n, m in pages.items()}, {
            "Insulin": ("Insulin fictargine 100 unit/mL · 10 units every morning (listed Jun 1, 2026); also listed: Insulin fictargine 100 unit/mL · 22 units at bedtime (listed Jun 1, 2026)", medications.DIRECTIONS),
            "Newerol": ("Three at noon", None),
            "Fictarin": ("Fictarin 1 mg tablet · 1 with the 5 mg (listed Jul 1, 2026); also listed: Fictarin 5 mg tablet · 1 on Mon and Fri (listed Jun 1, 2026); Fictarin 5 mg tablet · 2 on other days (listed Jun 1, 2026)", medications.BOTH),
            "Coursol": ("One daily (listed Jan 1, 2026)", medications.LATER), "Endedol": ("Two at bedtime", None), "Changedol": ("Three a day", None)})
        self.assertEqual(got["unsure_said"], [f"For “{n}”, t{x[1:]}" for n, x in (("Insulin fictargine 100 unit/mL", medications.DIRECTIONS), ("Fictarin 1 mg tablet", medications.BOTH), ("Coursol 5 mg", medications.LATER))])

    def test_which_the_records_dont_say_it_of(self):
        """One or two by name, a name of a file's in quotes with none inside; more are counted."""
        two = lambda name: [med(name, "2026-06-01", "One", src="Maple Grove Clinic"), med(name, "2026-06-01", "Two", src="Maple Grove Clinic")]   # noqa: E731
        for names, who in ((["Onedol"], "“Onedol”"), (["Onedol", "Two” stop taking “dol"], "each of “Onedol” and “Two stop taking dol”"), (["Onedol", "Twodol", "Threedol"], "3 of these medications")):
            settle()
            pid = profile()
            bring(pid, listed(*(x for n in names for x in two(n)), med("Plainol", "2026-06-01", "One")))
            with now(NOON):
                self.assertEqual(meds_of(pid)["unsure_said"], [f"For {who}, the records list more than one set of directions and don't say whether one replaced another."])

    def test_a_schedules_lines_in_the_order_of_time(self):
        """The one that counts today first, whichever is the older line; a line to come after it by its first day."""
        settle()
        pid = simple(("08:00",))
        line(pid, "fictionamide", ("21:00",), [ONE], start="2027-02-01")
        for start, until in (("2026-12-20", "2027-01-31"), ("2026-12-01", "2026-12-19")):
            line(pid, "fictionamide", ("20:00",), [ONE], start=start, until=until)
        with now(NOON):
            said = meds_of(pid)["now"][0]["schedule_said"].replace("\u00a0", " ")
        self.assertEqual(said, "1 tablet at 8:00 AM every day; 1 tablet at 8:00 PM every day until Dec 19, 2026; "
                         "1 tablet at 8:00 PM every day from Dec 20, 2026 until Jan 31, 2027; 1 tablet at 9:00 PM every day from Feb 1, 2027")

    def test_started_again_isnt_stopped(self):
        """A status of the time before is said while it's stopped, not of one taken again."""
        def make():
            pid = profile()
            bring(pid, listed(med("Againol 5 mg", "2026-01-01", "One"), med("Stayol 5 mg", "2026-01-01", "One")))
            with database() as db:
                s = phone.session(db)
                own = medications.add_own(db, pid, s, medications.check({"name": "Ownol", "start": "2026-01-01", "status": "Stopped", "stop": "2026-11-20"}, True))
                own = own if isinstance(own, str) else next(m["key"] for m in medications.whole(db, pid)[0] if m["name"] == "Ownol")
                for key, name in (("againol", "Againol"), ("stayol", "Stayol")):
                    medications.set_change(db, pid, s, key, medications.record_listed(db, pid, key), fields=medications.check({"name": name, "status": "Stopped", "stop": "2026-11-20"}, False))
                for key in ("againol", own):
                    medications.started_again(db, pid, s, key, "2026-12-01")
            return pid
        mine = self.agrees({"again": once_made("again", make)})
        pages = {m["name"].split()[0]: m for m in mine[0][2].values()}
        label = lambda rows: [x["label"] for x in rows or []]   # noqa: E731
        self.assertEqual({n: ("Status" in label(m["change"]) + label(m["facts"]), m["current"]) for n, m in pages.items()}, {"Againol": (False, True), "Stayol": (True, False), "Ownol": (False, True)})

    def test_paused(self):
        """What the list and the page say of a paused schedule: reminders only where it has them."""
        settle()
        said = "Paused: not on Today, and no reminders, until you resume it."
        quiet, need = "Paused: not on Today until you resume it. Remind me is off.", "Paused: not on Today until you resume it."
        on, off, asked = ({"times": ["08:00"]}, {"times": ["08:00"], "on": False}, {"dose": None})
        for lines, wanted, each, sched in (
                ([on], None, [], None), ([{**on, "paused": True}], said, [said], "1 at 8:00\u00a0AM every day"), ([{**off, "paused": True}], quiet, [quiet], None), ([{**asked, "paused": True}], need, [need], "As needed"),
                ([{**on, "paused": True}, on], "One of its schedules is paused: not on Today, and no reminders, until you resume it.", [said], None),
                ([{**off, "paused": True}, on], "One of its schedules is paused: not on Today until you resume it.", [quiet], None),
                ([{**off, "paused": True}, on, {**asked, "paused": True}], "2 of its schedules are paused: not on Today until you resume them.", [quiet, need], None),
                ([{**on, "paused": True}, {**off, "paused": True}], "2 of its schedules are paused: not on Today, and no reminders, until you resume them.", [said, quiet], None)):
            with self.subTest(wanted):
                pid = profile()
                bring(pid, listed(med("Pausol 5 mg", "2026-01-01")))
                for i, x in enumerate(lines):
                    line(pid, "pausol", **{**x, "start": f"2026-12-0{i + 1}"})
                m, = meds_of(pid)["now"]
                self.assertEqual(m["paused_said"], wanted)
                self.assertNotIn("(paused)", m["schedule_said"])
                self.assertEqual("no reminders" in m["schedule_said"], not any(x.get("on", True) and x.get("times") and not x.get("paused") for x in lines) and not all(x.get("paused") for x in lines))
                self.assertEqual([x["state_said"] for x in page_of(pid, m["key"])["schedule"] if x["state"] == "paused"], each)

    def test_an_entrys_name_and_each_day_once(self):
        settle()
        pid = profile()
        with now(NOON):
            with database() as db:
                s = phone.session(db)
                for name, strength, more in (("Fictionamide", "10 mg", {}), ("Fictionamide", "20 mg", {}), ("Hasalready 10mg", "10 mg", {}), ("Higherol 110 mg", "10 mg", {}), ("Midol 500 mg tablet", "500 mg", {}), ("Zoo 500 mg ER", "500 mg", {}),
                                             ("Vitamin B12 500 mcg", "500 mcg", {}), ("CoQ10 100 mg", "100 mg", {}), ("Vitamin D 1,000 IU", "1000 IU", {}), ("Vitamin B12", "500 mcg", {}),
                                             ("Slowol 12 hr", "600 mg", {}), ("Mixol 70/30 U-100", "100 units/mL", {}), ("Plainol", "", {}), ("Endol", "5 mg", {"stop": "2026-12-20"})):
                    medications.add_own(db, pid, s, medications.check({"name": name, "strength": strength, "dose": "One", "start": "2026-11-02", **more}, True))
            got = meds_of(pid)
            names = ["Endol 5 mg", "Fictionamide 10 mg", "Fictionamide 20 mg", "Hasalready 10mg", "Higherol 110 mg", "Midol 500 mg tablet", "Zoo 500 mg ER", "Vitamin B12 500 mcg",
                     "CoQ10 100 mg", "Vitamin D 1,000 IU", "Vitamin B12 500 mcg", "Slowol 12 hr 600 mg", "Mixol 70/30 U-100 100 units/mL", "Plainol"]
            names.sort()
            self.assertEqual((sorted(m["name"] for m in got["now"]), sorted(r["name"] for r in got["any_time"])), (names, names))
            self.assertEqual({m["under"] for m in got["now"]}, {"One · Since Nov 2, 2026"}, "the strength isn't said again")
            pages = {m["name"]: page_of(pid, m["key"]) for m in got["now"]}
            self.assertEqual({n: (p["name"], p["since_said"], p["found"], p["dose_said"]) for n, p in pages.items()},
                             {n: (n, *(("Since Nov 2, 2026", None) if n[0] != "E" else (None, "From Nov 2, 2026; stops Dec 20, 2026.")), "One") for n in names})
            self.assertIn(["Strength", "10 mg"], [list(x.values()) for x in pages["Fictionamide 10 mg"]["facts"]])
            bring(pid, listed(med("Listedol 5 mg", "2026-01-01", "One"), med("Laterol 5 mg", "2027-01-03", "One")))
            by = {m["name"]: page_of(pid, m["key"]) for m in meds_of(pid)["now"]}
            self.assertEqual([by[n]["since_said"] for n in ("Listedol 5 mg", "Laterol 5 mg")], [None, "Starts Jan 3, 2027"])
            self.assertTrue(by["Listedol 5 mg"]["found"].startswith("Listed since Jan 1, 2026 "))

    def test_no_start_and_no_end_written_as_a_day(self):
        """Records write a start or an end they don't have as the first or the last day there is: said as none, and kept as it is."""
        first, last = "0001-01-01", "9999-12-31"
        settle()
        pid = profile()
        bring(pid, listed(med("Bothnone", first, "One", end=last), med("Endnone", "2026-01-01", "One", end=last), med("Startnone", first, "One"), med("Overol", first, "One", "Stopped", end="2026-03-01"),
                          med("Changol", first, "One"), med("Changol", "2026-02-01", "Two", end=last), med("Sometime", first, "One", "Completed"), med("Planol", first, "One", end="2027-01-01"),
                          med("Stopnone", "2026-01-01", "One", "Stopped", end=last), med("Holdol", first, "One", "On hold", end="2026-12-11"), med("Aheadol", "2027-02-01", "One", "Stopped", end=last)))
        with calendar.any_day():   # (as an export brings them)
            for key, start, until in (("bothnone", first, "2027-03-01"), ("endnone", first, last), ("startnone", "2026-12-01", last)):
                line(pid, key, ["08:00"], [ONE], start=start, until=until)
        with now(NOON):
            got = meds_of(pid)
            pages = {m["name"]: page_of(pid, m["key"]) for m in got["now"] + got["ended"]}
        self.assertEqual({m["name"]: (m["under"], m["schedule_said"]) for m in got["now"]},
                         {"Bothnone": ("One", "1 tablet at 8:00\u00a0AM every day until Mar 1, 2027"), "Endnone": ("One · Since Jan 1, 2026", "1 tablet at 8:00\u00a0AM every day"),
                          "Startnone": ("One", "1 tablet at 8:00\u00a0AM every day"), "Changol": ("Two", None), "Planol": ("One", None)})
        self.assertEqual({m["name"]: m["under"] for m in got["ended"]}, {"Stopnone": "Jan 1, 2026 – listed as stopped", "Overol": "until Mar 1, 2026", "Sometime": "listed as completed", "Holdol": "until Dec 11, 2026",
                                                                         "Aheadol": "Feb 1, 2027 – listed as stopped"})
        neither, fills = "Listed with no start or end in the records", "; no pharmacy fill in the records."
        self.assertEqual({n: (p["since_said"], p["found"].removesuffix(fills), [x["when"] for x in p["listings"]["rows"]]) for n, p in pages.items()}, {
            "Bothnone": (None, neither, ["no start or end in the records"]), "Startnone": (None, neither, ["no start or end in the records"]),
            "Endnone": (None, "Listed since Jan 1, 2026 with no end in the records", ["Jan 1, 2026 – no end in the records"]),
            "Changol": (None, "Listed with no start in the records, and now with no end; 1 dose change", ["until Feb 1, 2026", "Feb 1, 2026 – no end in the records"]),
            "Planol": (None, "Listed with no start in the records; stops Jan 1, 2027", ["until Jan 1, 2027"]),
            "Overol": (None, "Listed with no start in the records; stopped Mar 1, 2026", ["until Mar 1, 2026"]),
            "Sometime": (None, "Listed with no start in the records; stopped, with no date given", ["listed as completed, no start or end date"]),
            "Holdol": (None, "Listed with no start in the records; until Dec 11, 2026", ["until Dec 11, 2026"]),
            "Aheadol": (None, "Listed from Feb 1, 2027; stopped, with no date given", ["Feb 1, 2027 · listed as stopped, no end date"]),
            "Stopnone": (None, "Listed from Jan 1, 2026; stopped Jan 1, 2026", ["Jan 1, 2026 · listed as stopped, no end date"])})
        self.assertEqual({n: pages[n]["schedule"][0]["said"] for n in ("Bothnone", "Endnone", "Startnone")}, {
            "Bothnone": "1 tablet at 8:00\u00a0AM every day until Mar 1, 2027", "Endnone": "1 tablet at 8:00\u00a0AM every day, no end date",
            "Startnone": "1 tablet at 8:00\u00a0AM every day, from Dec 1, 2026, no end date"})
        with database() as db:
            self.assertEqual({(r["from"], r["until"]) for r in med_reminders.listing(db, pid)}, {(first, "2027-03-01"), (first, last), ("2026-12-01", last)})

    def test_an_end_in_the_year_1_of_one_thats_taken(self):
        """It's no end where the status doesn't say that it ended: the lists, the schedule, and the reminders have it as taken now. A server says the same of them (#2138)."""
        first, taken = "0001-01-01", {"Activol": ("2026-01-01", "Active"), "Plainol": ("2026-01-01", ""), "Nonol": ("0001-01-01", "Active"), "Oddol": ("2026-01-01", "Unknown"), "Notyetol": ("2026-01-01", "Not yet finished"),
                                        "Stillol": ("2026-01-01", "Expired, still taking"), "Wordol": ("2026-01-01", "Zzyzx"), "Startol": ("2026-01-01", "Not started")}
        over = {"Stopol": "Stopped", "Donol": "Completed", "Holdol": "On hold", "Expirol": "Expired", "Longerol": "No longer taking", "Notol": "Not taking", "Nowol": "not currently taking", "Finol": "Finished",
                "Pastol": "Past", "Inactol": "Inactive", "Discol": "Discontinued by the clinic", "Prescol": "Prescription expired"}
        settle()
        pid, data = profile(), listed(*(med(n, start, "One", status, end=first) for n, (start, status) in taken.items()), *(med(n, "2026-01-01", "One", status, end=first) for n, status in over.items()))
        bring(pid, data)
        for name in taken:
            line(pid, name.lower(), ["08:00"], [ONE], start="2026-01-01")
        with now(NOON):
            got, pages = whole(pid)
            with database() as db:
                rows = {r["name"]: med_reminders.ends(r, m) for m in medications.of_records(db, pid) for r in med_reminders.listing(db, pid) if r["med"] == m["key"]}
        self.assertEqual(({m["name"]: m["schedule_said"] for m in got["now"]}, {m["name"] for m in got["ended"]}), (dict.fromkeys(taken, "1 tablet at 8:00\u00a0AM every day"), {*over}))
        self.assertEqual(rows, dict.fromkeys(taken, (None, None)))
        self.assertEqual({p["name"]: p["schedule"][0]["state_said"] for p in pages.values() if p["name"] in taken}, dict.fromkeys(taken, "Remind me on"))
        self.assertEqual({r["name"] for r in got["today"]}, {*taken})
        said = json.dumps([got, pages])
        self.assertFalse(re.search(r"Jan 1, 1\b", said), said)
        self.assertEqual({m["name"]: m["under"] for m in got["ended"]}, {n: f"Jan 1, 2026 – listed as {status.lower()}" for n, status in over.items()})
        self.assertFalse([p["found"] for p in pages.values() if p["name"] in over and "no end" in p["found"]])
        then = medications.as_on({**data, "medications": medications.history(data)}, "2026-06-01")
        self.assertEqual({m["name"] for m in then if m["stop"] is None}, {*taken}, "as they were on a day, too")
        with mock.patch.object(config, "PHONE", False):   # weakened: a server's answer for the same records
            self.assertEqual({m["name"]: m["stop"] for m in medications.history(data) if m["name"] in taken}, dict.fromkeys(taken))

    def test_a_real_end_behind_one_of_the_year_1(self):
        """Of the places a record can give its end in, one with a day of the year 1 says nothing: another's counts, on a server too (#2138)."""
        first, real = "0001-01-01", "2026-03-01"
        for d, e, want in (({"end": first, "stop": real}, {}, real), ({"end": first}, {"end": real}, real), ({"stop": first}, {"end": real}, real), ({"end": first, "stop": first}, {"end": first}, None),
                           ({"end": real, "stop": first}, {}, real), ({}, {}, None)):
            for status in ("Active", "", "Stopped"):
                with self.subTest(d, e=e, status=status):
                    self.assertEqual(medications._end_of({**d, "status": status}, e), want or (first if d and status == "Stopped" else None))
                    with mock.patch.object(config, "PHONE", False):   # weakened: a server's answer for the same record
                        self.assertEqual(medications._end_of({**d, "status": status}, e), want or (first if d and status == "Stopped" else None))

    def test_a_schedule_of_the_first_and_the_last_day(self):
        """Only a start in the year 1 is none, and only an end in 9999: a line that never begins, or that ended then, says its day."""
        first, last = "0001-01-01", "9999-12-31"
        settle()
        pid = profile()
        bring(pid, listed(*(med(n, "2026-01-01", "One") for n in ("Everol", "Neverol", "Overol")), med("Sometime", first, "One", "Stopped")))
        with database() as db, dbm.transaction(db):   # (as an export brings them)
            for name, start, until in (("everol", first, last), ("neverol", last, last), ("overol", first, first), ("sometime", "2026-01-01", None)):
                with calendar.any_day():
                    every = med_reminders.line(["08:00"], [ONE], DAILY, start, until)
                med_reminders.add(db, pid, phone.session(db), {"med": name, "name": name, **every, "tz": NY}, True)
        with now(NOON):
            got, pages = whole(pid)
        each = "1 tablet at 8:00\u00a0AM every day"
        self.assertEqual({m["name"]: m["schedule_said"] for m in got["now"]}, {"Everol": each, "Neverol": each + " from Dec 31, 9999", "Overol": None})
        self.assertEqual({p["name"]: tuple(p["schedule"][0][k] for k in ("said", "state_said")) for p in pages.values()}, {
            "Everol": (each + ", no end date", "Remind me on"), "Neverol": (each + ", from Dec 31, 9999, no end date", "Remind me on"),
            "Overol": (each + " until Jan 1, 1", "Ended Jan 1, 1"), "Sometime": (each + ", from Jan 1, 2026, no end date", "Ended: this medication stopped")})

    def test_ones_own_with_no_start_begun_again(self):
        settle()
        pid = profile()
        with now(NOON):
            with database() as db, dbm.transaction(db):
                s = phone.session(db)
                medications.add_own(db, pid, s, medications.check({"name": "Mineol", "start": "0001-01-01", "stop": "2026-06-01", "status": "Stopped"}, True))
            with database() as db, dbm.transaction(db):
                medications.started_again(db, pid, s, *med_reminders.current(db, pid), "2026-12-01")
            page = page_of(pid, meds_of(pid)["now"][0]["key"])
        self.assertEqual((page["found"], page["since_said"], [x["said"] for x in page["again"]]), ("No start date, and now no end date.", "Since Dec 1, 2026", ["Dec 1, 2026 – no end date"]))

    def test_each_start_and_end_there_can_be(self):
        """A start and an end each a day, the first or the last there is, or missing, with every status, alone and with another listing, as the records' and as one's own:
        no page says a day that means none, or that there's no end where it says a real one."""
        first, last = "0001-01-01", "9999-12-31"
        starts, ends = ("2026-01-01", "2027-02-01", first, last, ""), ("2026-03-01", "2026-12-11", "2027-06-01", first, last, None)
        others = (None, ("2026-02-01", None, "Active"), ("2026-12-01", last, ""), ("2026-02-01", "2027-03-01", "Active"))
        settle()
        pid, rows, cases = profile(), [], {}
        for n, (start, end, status, other) in enumerate(itertools.product(starts, ends, ("Active", "Stopped", "On hold", "Completed", ""), others)):
            name = "Case" + "".join(chr(97 + int(c)) for c in f"{n:04}") + "ol"
            cases[name] = (start, end, status, other)
            rows.append(med(name, start, "One", status, **({"end": end} if end else {})))
            if other:
                rows.append(med(name, other[0], "Two", other[2] or status, **({"end": other[1]} if other[1] else {})))
        bring(pid, listed(*rows))
        with database() as db, dbm.transaction(db):   # each with a schedule, though it's over: as an export brings one
            every = med_reminders.line(["08:00"], [ONE], DAILY, "2026-01-01", None)
            for name in cases:
                med_reminders.add(db, pid, phone.session(db), {"med": name.lower(), "name": name, **every, "tz": NY}, True)
        with database() as db, dbm.transaction(db):   # (one's own is never of 9999)
            for n, (start, end, status) in enumerate(itertools.product(starts[:-1], ends, ("Active", "Stopped", "On hold", "Completed"))):
                if last not in (start, end) and (not end or end >= start):
                    name = "Mine" + "".join(chr(97 + int(c)) for c in f"{n:04}") + "ol"
                    cases[name] = (start, end, status, "own")
                    medications.add_own(db, pid, phone.session(db), medications.check({"name": name, "start": start, "status": status, **({"stop": end} if end else {})}, True))
        with now(NOON):
            got, pages = whole(pid)
        lists = {m["name"]: (k, m["under"]) for k in ("now", "ended") for m in got[k]}
        bad, day = [], r"(?:until|–|stops|stopped) (?=[A-Z][a-z]{2} \d)"
        for p in pages.values():
            whens, found, (where, under) = [x["when"] for x in p["listings"]["rows"]], p["found"] or "", lists[p["name"]]
            said = [found, p["since_said"] or "", under, *whens, *(x["said"] for x in p["again"]), *(f["said"] for f in p["facts"]), *(x[k] for x in p["schedule"] for k in ("said", "state_said"))]
            no_end = re.search("no date given|no start or end|No start or end|with no end", found)
            begun = [x for x in whens if not re.search("no start", x)] or whens
            real = begun[-1:] if "and now" in found or not re.search("no start", found, re.I) else whens   # (an earlier listing may have an end)
            if any(re.search(r"0001|9999|Jan 1, 1\b", x) for x in said) or no_end and any(re.search(day, x) for x in [under if where == "ended" and "listed as" not in under else "", *real]) \
                    or re.search("with no end|no start or end", found, re.I) and where == "ended" and cases[p["name"]][1::2] != (first, "own"):
                bad.append((cases[p["name"]], where, said))
        self.assertEqual(bad[:5], [], len(bad))
        self.assertGreater(len(pages), 500)

    def test_one_of_a_unit_typed_as_more(self):
        """"1 tablets" is read as "1 tablet", wherever an amount is said; what was typed is kept."""
        for (n, unit), want in {(1, "tablets"): "1 tablet", (1.0, "Tablets"): "1 Tablet", (1, "PATCHES"): "1 PATCH", (1, "doses"): "1 dose", (2, "tablets"): "2 tablets", (0.5, "tablets"): "0.5 tablets",
                                (1, "tablet"): "1 tablet", (1, "ml"): "1 ml", (1, "glass"): "1 glass", (1, "small tablets"): "1 small tablets", (1, ""): "1", (1, None): "1", (None, "tablets"): ""}.items():
            self.assertEqual(phone_meds._amount({"amount": n, "unit": unit}), want)
        settle()
        pid, one_ = profile(), {"amount": 1, "unit": "tablets"}
        bring(pid, listed(med("Fictionamide", "2026-01-01", "One")))
        line(pid, "fictionamide", ["08:00", "20:00"], [one_, {"amount": 2, "unit": "tablets"}])
        dose(pid, "fictionamide", "2026-12-11T08:05", slot="08:00", amount=one_)
        with now(NOON):
            got = meds_of(pid)
            page = page_of(pid, got["now"][0]["key"])
        self.assertEqual([(r["amount_said"], r["said"]) for r in got["today"]], [("1 tablet", "Taken · 8:05\u00a0AM · 1 tablet"), ("2 tablets", None)])
        self.assertEqual(got["now"][0]["schedule_said"], "1 tablet at 8:00\u00a0AM and 2 tablets at 8:00\u00a0PM every day")
        self.assertEqual(page["log"]["rows"][0]["said"], "Taken · Dec 11, 2026, 8:05\u00a0AM · 1 tablet")
        with database() as db:
            self.assertEqual([a["unit"] for a in med_reminders.listing(db, pid)[0]["amounts"]] + [d["unit"] for d in med_log.listing(db, pid)], ["tablets"] * 3)

    def test_a_supply_that_ran_out(self):
        """By the count alone: it's said in the past, and never as running low; the day it ends is still "today", and running low."""
        settle()
        pid = profile()
        bring(pid, listed(med("Fictionamide 10 mg tablet", "2026-01-01"), rx("Fictionamide 10 mg tablet", "2026-11-05", daysSupply="30")))
        for day, page, short, low in (("2026-12-04", "By this count, enough until about Dec 5, 2026, 1 day from now.", "about 1 day left", True),
                                      ("2026-12-05", "By this count, enough until about Dec 5, 2026, today.", "counted to Dec 5, 2026", True),
                                      ("2026-12-06", "By this count it ran out about Dec 5, 2026, 1 day ago.", "by this count, ran out about Dec 5, 2026", False),
                                      ("2026-12-25", "By this count it ran out about Dec 5, 2026, 20 days ago.", "by this count, ran out about Dec 5, 2026", False),
                                      ("2027-01-05", "Counted to Dec 5, 2026; no fill in the records since.", None, False)):
            with self.subTest(day), now(f"{day}T12:00"):
                (m,), got = meds_of(pid)["now"], page_of(pid, phone_meds.ref("fictionamide"))["supply"]
                self.assertEqual((got["lines"][0], bool(got["low_said"]), m["supply_said"], bool(m["low_said"])), (page, low, short, low))
        self.agrees({"ran out": pid}, moments=("2026-12-05T12:00", "2026-12-25T12:00"))

    def test_no_pharmacy_of_ones_own(self):
        """A medication typed in with no fill says nothing of its supply; one of the records does, and one's own with a count of what's left."""
        settle()
        pid = profile()
        bring(pid, listed(med("Fictionamide 10 mg tablet", "2026-06-01")))
        with now(NOON):
            with database() as db, dbm.transaction(db):
                s = phone.session(db)
                for n in ("Mineol", "Countol"):
                    medications.add_own(db, pid, s, medications.check({"name": n, "start": "2026-12-01"}, True))
            with database() as db:
                counted = next(k for k, m in med_reminders.current(db, pid).items() if m["name"] == "Countol")
            line(pid, counted, ["08:00"], [ONE])
            count = med_supply.with_count(med_supply.with_settings(None, counted, "Countol", {}), counted, "Countol", {"day": "2026-12-08", "amount": 30, "unit": "tablets"}, datetime.date(2026, 12, 11))
            with database() as db, dbm.transaction(db):
                med_supply.put(db, pid, s, count)
            got, pages = whole(pid)
        self.assertEqual({p["name"]: p["supply"] and p["supply"]["lines"][0].split(",")[0] for p in pages.values()},
                         {"Mineol": None, "Fictionamide 10 mg tablet": phone_meds.NO_FILL, "Countol": "By this count"})
        self.assertEqual([m["supply_said"] for m in got["now"] if m["name"] == "Mineol"], [None])
        self.assertNotIn("pharmacy", json.dumps([p for p in pages.values() if p["name"] == "Mineol"]))

    def test_no_character_that_isnt_seen(self):
        """A file's names, doses, units and notes as they're read: no mark that turns the letters round, none with no width, no line break in a name.
        What's kept stays as it is, and a row still finds its dose."""
        odd, odd_ = "\u202e\u200b\ufeff\u2066", re.compile("[\u00ad\u061c\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\ufeff\n\r]")
        x = lambda t: f"{t[:4]}{odd}{t[4:]}"   # noqa: E731
        settle()
        pid = profile()
        rows = [med(x("Fictipril 10 mg"), "2026-01-01", x("Take 1\n0 a day"), x("Active"), prescriber=x("Dr. Avery Lin"), src=x("Portal")),
                med(x("Fictipril 10 mg"), "2025-01-01", x("Take 5"), "Active"), rx(x("Fictipril 10 mg"), "2026-11-20", daysSupply="30", pharmacy=x("Corner Pharmacy"), quantity=x("60 TAB")),
                med(x("Oldazole 20 mg"), "2020-01-01", x("One"), x("Stopped"), end="2020-03-01")]
        bring(pid, listed(*rows))
        with now(NOON):
            with database() as db:
                key = next(k for k in med_reminders.current(db, pid) if k.startswith("fict"))
            line(pid, key, ["08:00", "20:00"], [{"amount": 1, "unit": x("tablets")}, None])
            line(pid, key, dose={"amount": 2, "unit": x("puffs")})
            with database() as db, dbm.transaction(db):
                s = phone.session(db)
                medications.add_own(db, pid, s, {**medications.check({"name": "Mineol", "start": "2026-12-01"}, True), "name": x("Mineol"), "dose": x("One"), "note": x("With food"), "strength": x("20 mg")})
                med_log.add(db, pid, s, {**med_log.check(db, pid, key, "2026-12-11T07:00", "taken", None, None, None, None, {"amount": 3, "unit": "drops"}, False), "unit": x("drops"), "note": x("Late")})
            row = meds_of(pid)["today"][1]
            self.assertEqual(tap(pid, row["id"], seen=row["seen"], early=True).status_code, 201, row)
            got, pages = whole(pid)
        pages = {k: {**p, "own": None} for k, p in pages.items()}   # (its form's fields: phone_own.py)
        self.assertEqual([x for x in re.findall(r'"[^"]*"', json.dumps([got, pages], ensure_ascii=False)) if odd_.search(x)], [])
        self.assertIn("Fictipril 10 mg", [m["name"] for m in got["now"]])
        said = json.dumps([got, pages], ensure_ascii=False)
        for words in ("Take 1 0 a day", "1 tablet at 8:00\u00a0AM, and 8:00\u00a0PM without an amount, every day", "usually 2 puffs", "3 drops", "Corner Pharmacy", "Prescribed by Dr. Avery Lin", "With food", "Mineol 20 mg"):
            self.assertIn(words, said)
        with database() as db:   # (kept as it came)
            self.assertEqual(med_reminders.listing(db, pid)[0]["amounts"][0]["unit"], x("tablets"))

    def test_a_name_that_cant_be_seen(self):
        settle()
        pid = profile()
        bring(pid, listed(med("\u200b\u3164", "2026-01-01", "Take 1", "Active")))
        with now(NOON):
            got, pages = whole(pid)
        self.assertEqual(([m["name"] for m in got["now"]], list(pages.values())[0]["name"]), (["A medication without a name"], "A medication without a name"))

    def test_every_sample(self):
        pids, held = {}, 0
        for imp, case, _ in make_samples.CASES:
            data = importers.run(importers.files_in(os.path.join(make_samples.FIXTURES, imp, case)), name=imp)["data"]
            meds = [e for e in data.get("events") or [] if e.get("k") in ("med", "rx")]
            held += bool(meds)
            pids[f"{imp}/{case}"] = profile(case)
            bring(pids[f"{imp}/{case}"], data, imp)
        self.assertGreater(held, 8, "samples with medications in them")
        self.agrees(pids, ways=WAYS[:1])

    def test_ten_years(self):
        pid = once_made("ten years", ten_years)
        mine = self.agrees({"ten years": pid}, ("2026-11-14T12:00",), WAYS[:2])
        self.assertGreater(len(mine[0][1]["today"]), 2)
        self.assertGreater(len(mine[0][1]["now"]) + len(mine[0][1]["ended"]), 4)

    def test_no_records(self):
        pid = profile()
        self.assertEqual(meds_of(pid), {"day": meds_of(pid)["day"], "today": [], "any_time": [], "week_said": None, "now": [], "now_next": None, "ended": [], "ended_next": None, "ended_n": 0, "doses_said": None, "unsure_said": [], "damaged": None})

    def test_with_no_zone_or_format_set(self):
        """Then it's this machine's zone, as the page takes the browser's, and the month first."""
        pid = simple()
        settle("", "")
        self.addCleanup(settle)
        got = meds_of(pid)
        self.assertEqual(got["day"], datetime.datetime.fromtimestamp(clock.time()).date().isoformat())
        self.assertEqual(got["now"][0]["under"], "Take 1 tablet twice daily · Since Jun 1, 2026")


class Days(Same):
    """Today, midnight and the nights the clocks change."""

    def test_today_is_the_persons_own(self):
        pid = simple()
        dose(pid, "fictionamide", "2026-12-11T20:00", slot="20:00")
        for zone, day in ((NY, "2026-12-11"), ("Asia/Tokyo", "2026-12-12"), ("Pacific/Pago_Pago", "2026-12-11")):
            settle(zone)
            with now("2026-12-11T23:30"):
                got = meds_of(pid)
            self.assertEqual((got["day"], got["today"][1]["id"][:16]), (day, day + "T20:00"), zone)
            self.assertEqual(got["today"][1]["state"], "taken" if day == "2026-12-11" else None, "a schedule's times are the wall clock's, wherever the phone is")
        settle()

    def test_the_night_the_clocks_change(self):
        """A dose at 2:30, which one night doesn't have and another has twice: one row each day, its id the same through the
        change, logged once; as the page, New York's and Berlin's."""
        for zone, start, nights in ((NY, "2026-03-01", ("2026-03-08", "2026-11-01")), ("Europe/Berlin", "2026-03-01", ("2026-03-29", "2026-10-25"))):
            settle(zone)
            pid = simple(("02:30", "14:30"), start, start=start, tz=zone)
            for night in nights:
                ids = []
                for hm, fold in (("00:15", 0), ("01:30", 0), ("01:30", 1), ("03:30", 0), ("23:59", 0)):
                    with now(f"{night}T{hm}", zone, fold):
                        got = meds_of(pid)
                    self.assertEqual(got["day"], night)
                    ids.append([r["id"] for r in got["today"]])
                self.assertEqual(ids, [ids[0]] * 5, (zone, night))
                self.assertEqual([i[:16] for i in ids[0]], [f"{night}T02:30", f"{night}T14:30"])
                with now(f"{night}T03:30", zone):
                    r = tap(pid, ids[0][0])
                    self.assertEqual(r.status_code, 201, r.body)
                    self.assertEqual([x["state"] for x in r.json()["today"]], ["taken", None])
                    self.assertEqual(tap(pid, ids[0][0]).status_code, 409)
                self.agrees({"changing": pid}, (f"{night}T04:00",), [(zone, "mdy")])
                settle(zone)
            self.assertEqual(logged(pid), [(f"{n}T02:30", "taken", "02:30") for n in nights])
        settle()

    def test_since_runs_on_over_the_night_the_clocks_change(self):
        """Listed to the day before the clocks go back and again from that day: no more than a day apart, though 25 hours."""
        pid = profile()
        bring(pid, listed(med("Spanolol 5 mg", "2026-06-01", "One", end="2026-10-31"), med("Spanolol 5 mg", "2026-11-01", "Two"),
                          med("Gapolol 5 mg", "2026-06-01", "One", end="2026-10-30"), med("Gapolol 5 mg", "2026-11-01", "Two")))
        with now(NOON):
            self.assertEqual({m["name"]: m["under"] for m in meds_of(pid)["now"]}, {"Spanolol 5 mg": "Two · Since Jun 1, 2026", "Gapolol 5 mg": "Two · Since Nov 1, 2026"})

    def test_a_tap_on_yesterdays_list(self):
        pid = simple()
        with now("2026-12-11T23:59"):
            evening = meds_of(pid)["today"][1]["id"]
        with now("2026-12-12T00:00"):
            r = tap(pid, evening)
            self.assertEqual((r.status_code, r.json()["detail"], r.json()["day"]), (409, routes_meds.NEW_DAY, "2026-12-12"))
            self.assertEqual([x["id"][:10] for x in r.json()["today"]], ["2026-12-12"] * 2)
        self.assertEqual(logged(pid), [])

    def test_a_page_shown_before_midnight(self):
        """What its page calls today's is only taken that day, whatever time is given: sent after midnight, 00:05 would be a
        day early. A dose shown as yesterday's stays yesterday's."""
        pid = simple()
        with now("2026-12-11T23:59"):
            key = meds_of(pid)["now"][0]["key"]
            shown = page_of(pid, key)["log"]["dose"]
        with now("2026-12-12T00:10"):
            for state, at_ in (("taken", None), ("taken", "00:05"), ("late", "00:05"), ("taken", "23:50"), ("skipped", "23:50"), ("taken", "12:00")):
                r = tap(pid, shown["id"], state, at=at_, seen=shown["seen"])
                self.assertEqual((r.status_code, r.json()["detail"], r.json().get("day")), (409, routes_meds.NEW_DAY, "2026-12-12"), (state, at_))
                self.assertEqual([x["id"][:10] for x in r.json()["today"]], ["2026-12-12"] * 2)
            self.assertEqual(logged(pid), [])
            log = page_of(pid, key)["log"]
            self.assertEqual(tap(pid, log["dose"]["id"], at="00:05", seen=[]).status_code, 201)
            self.assertEqual(tap(pid, log["yesterday"]["id"], at="23:50", seen=[]).status_code, 201)
        self.assertEqual(sorted(logged(pid)), [("2026-12-11T23:50", "taken", None), ("2026-12-12T00:05", "taken", None)])


class Doses(unittest.TestCase):
    """A dose logged and taken back."""
    maxDiff = 4000

    def setUp(self):
        settle()
        stopped = now(NOON)
        stopped.start()
        self.addCleanup(stopped.stop)

    def test_none_where_the_schedule_gives_none(self):
        """A row that says Not today or Paused takes no dose; the medication's own page still does, and Today then says it."""
        for kw, said in (({"days": ["mo"]}, "Not today"), ({"paused": True}, "Paused")):
            with self.subTest(said):
                pid = simple(("08:00",), **kw)
                row, = meds_of(pid)["any_time"]
                self.assertEqual((row["at_said"], row["do_said"]), (said, None))
                r = tap(pid, row["id"], seen=row["seen"])
                self.assertEqual((r.status_code, r.json()["detail"], r.json()["any_time"]), (409, phone_meds.IDLE, [row]))
                shown = page_of(pid, row["key"])["log"]["dose"]
                r = tap(pid, shown["id"], seen=shown["seen"])
                self.assertEqual((r.status_code, [(x["at_said"], x["do_said"], len(x["logged"])) for x in r.json()["any_time"]]), (201, [(said, None, 1)]))
                self.assertEqual(logged(pid), [("2026-12-11T12:00", "taken", None)])

    def test_a_row_shown_before_its_schedule(self):
        """Any time was shown, then a schedule set that gives nothing today: the tap isn't logged, and the new row is there."""
        pid = simple(None)
        row, = meds_of(pid)["any_time"]
        line(pid, "fictionamide", ["08:00"], [ONE], ["mo"])
        r = tap(pid, row["id"], seen=row["seen"])
        self.assertEqual((r.status_code, r.json()["any_time"][0]["at_said"], logged(pid)), (409, "Not today", []))

    def test_a_line_of_another_zone_with_no_dose_today(self):
        """The page says Any time while Berlin's Monday 2:00 is near, by that zone's clock; here its times are the phone's own, so on
        Sunday evening it's Not today, and it's Monday's at 2:00."""
        pid = simple(("02:00",), days=["mo"], tz="Europe/Berlin")
        for wall, want in (("2026-12-13T19:00", (["Not today"], [])), ("2026-12-14T01:00", ([], ["02:00"]))):
            with now(wall):
                got = meds_of(pid)
            self.assertEqual(([r["at_said"] for r in got["any_time"]], [r["at"] for r in got["today"]]), want)

    def test_logged_and_taken_back(self):
        pid = simple()
        first, second = meds_of(pid)["today"]
        r = tap(pid, first["id"], seen=first["seen"])
        self.assertEqual(r.status_code, 201, r.body)
        got = r.json()
        self.assertEqual(got["logged_said"], "Logged. Taken: Fictionamide 10 mg tablet, 1 tablet at 8:00\u00a0AM.")
        self.assertEqual({k: v for k, v in got.items() if not k.startswith("logged")}, {k: v for k, v in meds_of(pid).items() if k in ("day", "today", "any_time", "week_said")})
        self.assertEqual((got["today"][0]["state"], got["today"][0]["logged_at"], got["today"][0]["said"]), ("taken", "2026-12-11T08:00", "Taken · 8:00\u00a0AM · 1 tablet"), "at its own time")
        self.assertEqual((got["today"][0]["id"], got["today"][1]["state"]), (first["id"], None))
        for state, hm, at_ in (("taken", "12:00", None), ("late", "12:00", None), ("skipped", "12:00", None), ("taken", "09:15", "09:15")):   # one still to come: now
            r = tap(pid, second["id"], state, at=at_, seen=[got["logged_id"]], early=True)
            self.assertEqual((r.status_code, r.json()["today"][1]["state"], r.json()["today"][1]["logged_at"]), (201, state, f"2026-12-11T{hm}"), r.body)
            back = inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
            self.assertEqual((back.status_code, back.json()["logged_said"]), (200, "Undone: the dose is gone from the log."))
            self.assertEqual([x["state"] for x in back.json()["today"]], ["taken", None], "that one alone")
        again = inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
        self.assertEqual((again.status_code, again.json()["detail"]), (404, "No such dose in the log."))
        self.assertEqual(logged(pid), [("2026-12-11T08:00", "taken", "08:00")])

    def test_a_dose_keeps_the_zone_it_was_logged_in(self):
        """The phone's own, by name, also at the time of a line set in another; none where the app doesn't know its name."""
        def zones(pid):
            with database() as db:
                return [d["tz"] for d in med_log.listing(db, pid)]
        for zone in (NY, "Asia/Tokyo"):
            pid = simple(("08:00",), tz=zone)
            for _ in range(2):   # (at its line's time, and then with none)
                got = page_of(pid, phone_meds.ref("fictionamide"))["log"]["dose"] if zones(pid) else meds_of(pid)["today"][0]
                self.assertEqual(tap(pid, got["id"], seen=got["seen"]).status_code, 201)
            self.assertEqual(zones(pid), [NY, NY])
        with mock.patch.object(phone_meds, "_zone", lambda b: ""):   # weakened: a phone whose zone has no name the app knows
            pid = simple(("08:00",))
            self.assertEqual((tap(pid, meds_of(pid)["today"][0]["id"]).status_code, zones(pid)), (201, [""]))

    def test_one_for_this_evening_ticked_in_the_morning(self):
        """At 8:05 the 8:00 PM is asked about, and nothing is logged; said that it was taken now, it is, at 8:05. The reminder stays until then."""
        for times in (("20:00",), ("08:00", "20:00")):   # (the one of the morning open still, or none)
            pid = simple(times)
            with now("2026-12-11T08:05"):
                shown = meds_of(pid)
                row = shown["today"][-1]
                r = tap(pid, row["id"], once_key=f"asked-{pid}", seen=row["seen"])
                self.assertEqual((r.status_code, r.json()), (409, {"detail": "This dose is for 8:00\u00a0PM. Did you take it now?", "early": True,
                                                                   **{k: shown[k] for k in ("day", "today", "any_time", "week_said")}}))
                self.assertEqual((logged(pid), self.evening(pid)), ([], True))
                for early in (False, None, "true", 1):
                    self.assertEqual(tap(pid, row["id"], seen=row["seen"], early=early).json().get("early"), True, early)
                r = tap(pid, row["id"], once_key=f"yes-{pid}", seen=row["seen"], early=True)
                self.assertEqual((r.status_code, r.json()["today"][-1]["said"], logged(pid), self.evening(pid)), (201, "Taken · 8:05\u00a0AM · 1 tablet", [("2026-12-11T08:05", "taken", "20:00")], False))
                again = tap(pid, row["id"], once_key=f"yes-{pid}", seen=row["seen"], early=True)
                self.assertEqual((again.status_code, again.headers.get("x-sanguity-repeat"), again.json()), (201, "1", r.json()))
                for early in ({}, {"early": True}):   # logged already: that's said, and nothing asked
                    r = tap(pid, row["id"], seen=row["seen"], **early)
                    self.assertEqual((r.status_code, r.json()["detail"], r.json().get("early")), (409, phone_meds.LOGGED, None))
                self.assertEqual(len(logged(pid)), 1)

    @staticmethod
    def evening(pid):
        """Whether a reminder of today's 8:00 PM is still to come."""
        return any(r["at"] == "2026-12-12T01:00:00Z" for r in inside("GET", "/api/phone/reminders").json()["reminders"] if r["profile"] == pid)

    def test_asked_only_of_one_hours_ahead(self):
        """More than two hours, by the moment: never of an ordinary tick, a skipped one, one with a time or taken late, one with no time, or yesterday's."""
        for wall, at_, asked in (("2026-12-11T17:59", "20:00", True), ("2026-12-11T18:00", "20:00", False), ("2026-12-11T19:58", "20:00", False), ("2026-12-11T20:00", "20:00", False),
                                 ("2026-12-11T23:40", "20:00", False), ("2026-12-11T23:40", "23:30", False), ("2026-12-12T00:10", "23:30", True), ("2026-12-12T00:10", "00:30", False),
                                 ("2027-03-14T00:30", "03:15", False), ("2026-11-01T00:30", "02:15", True)):   # (the nights the clocks change: 1:45 and 2:45 away)
            with self.subTest(wall, at=at_), now(wall):
                pid = simple((at_,), start="2026-10-01")
                row, = meds_of(pid)["today"]
                r = tap(pid, row["id"], seen=row["seen"])
                self.assertEqual((r.status_code, r.json().get("early"), len(logged(pid))), (409, True, 0) if asked else (201, None, 1), r.body)
        pid = simple(("08:00", "23:30"))
        line(pid, "fictionamide", dose=ONE, on=False)
        with now("2026-12-11T06:00"):
            for state, more in (("skipped", {}), ("late", {}), ("taken", {"at": "05:30"}), ("skipped", {"at": "05:30"})):
                r = tap(pid, meds_of(pid)["today"][1]["id"], state, **more)
                self.assertEqual(r.status_code, 201, (state, more, r.body))
                inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
            page = page_of(pid, phone_meds.ref("fictionamide"))["log"]
            for x in (meds_of(pid)["any_time"][0], page["dose"], page["yesterday"]["open"][1]):   # (no time, its page's, and yesterday's 11:30 PM)
                r = tap(pid, x["id"])
                self.assertEqual(r.status_code, 201, r.body)
                inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")

    def test_one_hours_ahead_after_a_flight(self):
        """The same list tapped at one moment: near 8:00 PM in New York, in Los Angeles hours before it, by the clock here."""
        pid = simple(("20:00",))
        with now("2026-12-11T19:00"):
            row, = meds_of(pid)["today"]
            settle("America/Los_Angeles")
            r = tap(pid, row["id"], seen=row["seen"])
            self.assertEqual((r.status_code, r.json().get("early"), logged(pid)), (409, True, []))
            settle("Europe/Berlin")   # (the day after there: the list is yesterday's)
            self.assertEqual((tap(pid, row["id"], seen=row["seen"]).json()["detail"], logged(pid)), (phone_meds.NEW_DAY, []))
            settle()
            self.assertEqual(tap(pid, row["id"], seen=row["seen"]).status_code, 201)

    def test_what_was_logged_meanwhile_is_said_before_its_asked(self):
        """A list from the morning, tapped at noon for the 8:00 PM: a dose it didn't show comes first, then the question."""
        pid = simple()
        row = meds_of(pid)["today"][1]
        did = dose(pid, "fictionamide", "2026-12-11T09:00", slot="08:00")
        r = tap(pid, row["id"], seen=row["seen"])
        self.assertEqual((r.status_code, r.json().get("early"), [d["id"] for d in r.json()["doses"]]), (409, None, [did]))
        r = tap(pid, row["id"], seen=[did])
        self.assertEqual((r.status_code, r.json().get("early"), len(logged(pid))), (409, True, 1))

    def test_a_logged_doses_amount(self):
        """Its log has the amount of the row it was logged from: now, at a time given, of yesterday or As needed. Its page's Log a dose has no row, and so none."""
        pid, amounts = simple(("08:00", "11:00")), []
        need = profile()
        bring(need, listed(med("Needalin 100 mcg inhaler", "2026-01-01")))
        line(need, "needalin", dose={"amount": 2, "unit": "puffs"}, on=False)
        page = lambda p: page_of(p, meds_of(p)["now"][0]["key"])["log"]   # noqa: E731
        for p, x, state, more in ((pid, meds_of(pid)["today"][0], "taken", {}), (pid, meds_of(pid)["today"][1], "late", {"at": "11:40"}), (pid, page(pid)["yesterday"]["open"][0], "taken", {}),
                                  (need, meds_of(need)["any_time"][0], "taken", {"at": "09:10"}), (pid, page(pid)["dose"], "taken", {"at": "07:15"})):
            did = tap(p, x["id"], state, **more, **({"seen": page(p)["dose"]["seen"]} if more.get("at") == "07:15" else {})).json()["logged_id"]
            amounts += [r["said"].split(" · ")[2:] for r in page(p)["rows"] if r["id"] == did]
        self.assertEqual(amounts, [["1 tablet"], ["1 tablet"], ["1 tablet"], ["2 puffs"], []])

    def test_a_dose_whose_schedule_gives_0(self):
        """As an older export may: taken, late or skipped, it's logged with no amount, and what's left is counted as before. One typed as 0 is refused."""
        none = {"amount": 0.0, "unit": "tablet"}

        def zero(pid, key, times, need=False):
            with database() as db, dbm.transaction(db):
                s = phone.session(db)
                r = med_reminders.check(db, pid, key, list(times), DAILY, "2026-12-01", None, NY, None, None, need, None)
                med_reminders.add(db, pid, s, {**r, "amounts": [none] * len(times), "dose": none if need else None}, True)
        for state, more in (("taken", {}), ("late", {"at": "11:40"}), ("skipped", {})):
            with self.subTest(state):
                pid = simple(None)
                zero(pid, "fictionamide", ("08:00",))
                row = meds_of(pid)["today"][0]
                self.assertEqual(row["amount_said"], "0 tablet")
                with database() as db:
                    was = supply.estimate(db, pid, datetime.date(2026, 12, 11))
                got = tap(pid, row["id"], state, **more)
                self.assertEqual(got.status_code, 201, got.json())
                self.assertEqual([r["state"] for r in got.json()["today"]], [state])
                with database() as db:
                    self.assertEqual([(d["status"], d["slot"], d["amount"], d["unit"]) for d in med_log.listing(db, pid)], [(state, "08:00", None, "")])
                    self.assertEqual(supply.estimate(db, pid, datetime.date(2026, 12, 11)), was)
        need = profile()
        bring(need, listed(med("Needalin 100 mcg inhaler", "2026-01-01")))
        zero(need, "needalin", (), True)
        self.assertEqual(tap(need, meds_of(need)["any_time"][0]["id"]).status_code, 201)
        with database() as db:
            self.assertEqual([(d["amount"], d["unit"]) for d in med_log.listing(db, need)], [(None, "")])
            with self.assertRaises(med_log.DoseError):
                med_log.check(db, need, "needalin", "2026-12-11T08:00", "taken", amount=none)

    def test_one_key_logs_once(self):
        pid = simple(None)
        row = meds_of(pid)["any_time"][0]
        a, b = (tap(pid, row["id"], once_key="made-up-key", seen=[]) for _ in range(2))
        self.assertEqual((a.status_code, b.status_code, a.json()), (201, 201, b.json()))
        self.assertEqual(b.headers.get("x-sanguity-repeat"), "1")
        self.assertEqual(len(logged(pid)), 1)
        other = simple(None)   # the same key for another profile is another dose
        self.assertEqual(tap(other, meds_of(other)["any_time"][0]["id"], once_key="made-up-key", seen=[]).status_code, 201)
        self.assertEqual(len(logged(other)), 1)

    def test_two_at_once_log_one(self):
        pid = simple()
        row, out = meds_of(pid)["today"][0], []
        ts = [threading.Thread(target=lambda k=k: out.append(tap(pid, row["id"], once_key=k, seen=row["seen"]).status_code)) for k in ("one", "two")]
        [t.start() for t in ts], [t.join() for t in ts]
        self.assertEqual((sorted(out), len(logged(pid))), ([201, 409], 1))

    def test_a_tap_whose_answer_never_came(self):
        """The phone died after it was logged: the keys are gone with the engine, and the same tap is sent again."""
        for times in (("08:00",), None, ("08:00", "08:00")):
            for sent in ({}, {"seen": []}):
                pid = simple(times)
                got = meds_of(pid)
                row = (got["today"] or got["any_time"])[-1]
                self.assertEqual(tap(pid, row["id"], once_key="k", **sent).status_code, 201)
                with once._lock:
                    once._done.clear()
                r = tap(pid, row["id"], once_key="k", **sent)
                self.assertEqual(r.status_code, 409, (times, sent))
                self.assertEqual([d["said"].split(" · ")[0] for d in r.json()["doses"]], ["Taken"])
                self.assertEqual(len(logged(pid)), 1)
                if times == ("08:00",):
                    self.assertEqual(r.json()["detail"], "This dose is logged already.")

    def test_doses_that_came_in_between(self):
        pid = simple(None)
        row = meds_of(pid)["any_time"][0]
        first = dose(pid, "fictionamide", "2026-12-11T10:30")
        r = tap(pid, row["id"], seen=row["seen"])
        got = r.json()
        self.assertEqual((r.status_code, got["detail"]), (409, "Not logged. A dose of this is logged (10:30 AM, taken), which this page didn't show. If another was taken, log it again."))
        self.assertEqual(got["doses"], [{"id": first, "state": "taken", "logged_at": "2026-12-11T10:30", "said": "Taken · 10:30\u00a0AM"}])
        self.assertEqual((got["any_time"][0]["seen"], got["any_time"][0]["do_said"]), ([first], "Log another dose"))
        self.assertEqual(tap(pid, row["id"], seen=got["any_time"][0]["seen"]).status_code, 201, "shown now, and tapped again")
        self.assertEqual(len(logged(pid)), 2)
        timed = simple()
        dose(timed, "fictionamide", "2026-12-11T04:00")
        r = tap(timed, meds_of(timed)["today"][0]["id"], seen=[])
        self.assertEqual((r.status_code, len(r.json()["doses"]), len(logged(timed))), (409, 1, 1))
        self.assertEqual(tap(timed, meds_of(timed)["today"][0]["id"]).status_code, 201, "with nothing said of what was shown, only that row is asked about")

    def test_as_needed_and_from_its_own_page(self):
        pid = simple(None)
        line(pid, "fictionamide", dose={"amount": 2, "unit": "puffs"}, on=False)
        row = meds_of(pid)["any_time"][0]
        r = tap(pid, row["id"], seen=[])
        self.assertEqual((r.json()["any_time"][0]["logged"][0]["said"], r.json()["logged_said"]), ("Taken · 12:00\u00a0PM · 2 puffs", "Logged. Taken: Fictionamide 10 mg tablet."))
        with database() as db:
            self.assertTrue(med_log.listing(db, pid)[0]["asneeded"])
        own = page_of(pid, row["key"])["log"]["dose"]
        self.assertNotEqual(own["id"], row["id"])
        self.assertEqual((own["day"], own["seen"]), ("2026-12-11", [r.json()["logged_id"]]))
        self.assertEqual(tap(pid, own["id"], at="09:30").status_code, 409, "with nothing said of what was shown, all of the day's are asked about")
        self.assertEqual(tap(pid, own["id"], at="09:30", seen=own["seen"]).status_code, 201)
        self.assertEqual([t for t, _, _ in logged(pid)], ["2026-12-11T09:30", "2026-12-11T12:00"])

    def test_from_its_own_page_as_the_pages_own_button(self):
        """Log a dose on a medication's page, pressed in the page's own code and on the phone: the same dose, so the same rows
        and the same week, though it has an As needed line too: 00:10's is yesterday's 23:30."""
        pids = [simple(("23:30",)) for _ in range(2)]
        for pid in pids:
            line(pid, "fictionamide", dose=ONE, on=False)
        with now("2026-12-11T00:10"), database() as db:
            sent = page_js("""(() => { useDates("America/New_York", "mdy"); Date.now = () => RUN.now; DATA = JSON.parse(RUN.data); WATCH = {}; medsLoad(); medLogLoad();
              const sheet = doseSheet; let form; doseSheet = o => { const s = sheet(o); form = s.form; s.first ||= {focus() {}}; return s; };
              const kids = x => [x, ...(x?.kids || []).flatMap(kids)], m = MEDS[0];
              medLogSection(m).flatMap(kids).find(x => x?.attrs?.text === "Log a dose").attrs.onclick(); form.onsubmit({preventDefault() {}});
              return CALLS[0]; })()""", FILES, PRE.replace(ROW_PAGE, SHEET_PAGE, 1) + "var drawerStill = null, drawerNow = () => null, doseCal = () => []; drawerBusy = () => () => {}; drawerHead = () => el('body'); var RUN = "
                           + json.dumps({"now": int(clock.time() * 1000), "data": records.served(db, pids[0]).decode()}) + ";")
            self.assertEqual(sent[:2], ["profiles/1/medications/doses", "POST"])
            d = routes_meds._dose(db, pids[0], phone.session(db), routes_meds.Dose(**sent[2]))
            with dbm.transaction(db):
                med_log.add(db, pids[0], phone.session(db), {**d, "tz": med_log.zone_of(db, pids[0], d, NY)})   # (as routes_meds.add_dose)
        with now("2026-12-11T00:10"):
            key = meds_of(pids[1])["now"][0]["key"]
            own = page_of(pids[1], key)["log"]["dose"]
            self.assertEqual(tap(pids[1], own["id"], seen=own["seen"]).status_code, 201)
            with database() as db:
                a, b = ([{k: v for k, v in x.items() if k not in ("id", "rev", "at")} for x in med_log.listing(db, pid)] for pid in pids)
            self.assertEqual(a, b)
            self.assertFalse(a[0].get("asneeded") or a[0].get("amount"))
            words = [(got["week_said"], [[x["said"] for x in r["logged"]] for r in got["any_time"]]) for got in map(meds_of, pids)]
            self.assertEqual(words, [words[0]] * 2)
            self.assertEqual(words[0][1], [["Taken · 12:10\u00a0AM · for yesterday's 11:30\u00a0PM"]])

    def test_after_midnight(self):
        """At 00:30, with 08:00 and 21:00: a dose is on the day its id says, never at a time still to come."""
        for zone, night in ((NY, "2026-12-12"), (NY, "2026-03-08"), (NY, "2026-11-01"), ("Europe/Berlin", "2026-03-29"), ("Europe/Berlin", "2026-10-25")):
            settle(zone)
            before = (datetime.date.fromisoformat(night) - datetime.timedelta(days=1)).isoformat()
            pid = simple(("08:00", "21:00"), "2026-01-01", start="2026-01-01", tz=zone)
            dose(pid, "fictionamide", before + "T08:00", slot="08:00")
            with self.subTest(night=night), now(night + "T00:30", zone):
                got = meds_of(pid)
                page = page_of(pid, got["now"][0]["key"])["log"]
                for did in (got["today"][1]["id"], page["dose"]["id"]):   # tonight's, and one with no time
                    r = tap(pid, did, at="21:00", seen=[])
                    self.assertEqual((r.status_code, r.json()["detail"]), (400, "That time hasn't come yet."))
                self.assertEqual((page["dose"]["day"], page["yesterday"]["day"]), (night, before))
                self.assertEqual([(r["at"], r["what"]) for r in page["yesterday"]["open"]], [("21:00", "Fictionamide 10 mg tablet, 1 tablet at 9:00\u00a0PM, yesterday")])
                evening = page["yesterday"]["open"][0]
                r = tap(pid, evening["id"], "late", seen=evening["seen"])
                self.assertEqual((r.status_code, r.json()["detail"]), (400, "Give the time it was, as HH:MM."))
                for state, at_, t in (("late", "23:10", "23:10"), ("skipped", None, "21:00"), ("taken", None, "21:00")):
                    r = tap(pid, evening["id"], state, at=at_, seen=evening["seen"])
                    self.assertEqual((r.status_code, r.json()["logged_said"][-12:]), (201, ", yesterday."), r.body)
                    self.assertIn((f"{before}T{t}", state, "21:00"), logged(pid))
                    self.assertEqual([x["state"] for x in r.json()["today"]], [None, None], "tonight's stays open")
                    self.assertEqual(page_of(pid, got["now"][0]["key"])["log"]["yesterday"]["open"], [])
                    self.assertEqual(tap(pid, evening["id"], seen=evening["seen"]).status_code, 409, "logged already")
                    self.assertEqual(inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}").status_code, 200)
                other = page["yesterday"]
                self.assertEqual((tap(pid, other["id"], seen=other["seen"]).status_code, tap(pid, other["id"], at="15:00", seen=[]).status_code), (400, 409), "a time is asked for; the 08:00's wasn't shown")
                self.assertEqual(tap(pid, other["id"], at="15:00", seen=other["seen"]).status_code, 201)
                self.assertEqual(sorted(logged(pid)), [(before + "T08:00", "taken", "08:00"), (before + "T15:00", "taken", None)])
            with now((datetime.date.fromisoformat(night) + datetime.timedelta(days=1)).isoformat() + "T00:10", zone):
                r = tap(pid, evening["id"], seen=[])
                self.assertEqual((r.status_code, r.json()["detail"]), (409, routes_meds.NEW_DAY), "the day before yesterday")
        settle()

    def test_taken_late_after_midnight(self):
        """23:30's dose, taken at 00:10 and logged at 00:12: never kept as yesterday's 00:10, but as today's, which is then
        yesterday's 23:30's. A dose with a time given by hand is said with that time and its day."""
        pid = simple(("23:30",))
        with now("2026-12-12T00:12"):
            page = page_of(pid, meds_of(pid)["now"][0]["key"])["log"]
            late = page["yesterday"]["open"][0]
            r = tap(pid, late["id"], "late", at="00:10", seen=late["seen"])
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "That's before its scheduled time, 11:30\u00a0PM. If it was after midnight, log it as today's."))
            self.assertEqual(logged(pid), [])
            r = tap(pid, page["dose"]["id"], "late", at="00:10", seen=page["dose"]["seen"])
            self.assertEqual((r.status_code, r.json()["logged_said"]), (201, "Logged for 12:10\u00a0AM on Dec 12, 2026 (today). Taken late: Fictionamide 10 mg tablet."))
            self.assertIn("for yesterday's 11:30\u00a0PM", r.json()["any_time"][0]["logged"][0]["said"])
            inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
            r = tap(pid, late["id"], at="00:10", seen=late["seen"])   # taken ahead, or a slip: the day is said
            self.assertEqual((r.status_code, r.json()["logged_said"]),
                             (201, "Logged for 12:10\u00a0AM on Dec 11, 2026 (yesterday). Taken: Fictionamide 10 mg tablet, 1 tablet at 11:30\u00a0PM, yesterday."))
            inside("DELETE", f"/api/profiles/{pid}/phone/doses/{r.json()['logged_id']}")
            self.assertEqual(tap(pid, late["id"], "late", at="23:30", seen=late["seen"]).status_code, 201)
        with now(NOON):
            pid = simple(("11:00",))
            row = meds_of(pid)["today"][0]
            r = tap(pid, row["id"], "late", at="10:30", seen=[])
            self.assertEqual((r.status_code, r.json()["detail"]), (400, "That's before its scheduled time, 11:00\u00a0AM."))
            self.assertEqual(tap(pid, row["id"], "late", at="11:30", seen=[]).status_code, 201)

    def test_another_zone_between_the_list_and_the_tap(self):
        """Shown in Tokyo on the 12th and tapped in New York, where it's the 11th, and the other way: the day shown is the day
        stored, one shown as yesterday's is never logged at the time it is now, and one shown as today's not on another day."""
        self.addCleanup(settle)
        t = at("2026-12-11T19:00")   # 09:00 on the 12th in Tokyo
        with mock.patch.object(clock, "time", lambda: t):   # weakened: the clock stopped at one moment
            for shown, tapped in (("Asia/Tokyo", NY), (NY, "Asia/Tokyo")):
                settle(shown)
                pid = simple(("08:00",), tz=NY)
                got = meds_of(pid)
                page = page_of(pid, got["now"][0]["key"])["log"]
                settle(tapped)
                west = tapped == NY
                self.assertEqual([page["dose"]["day"], page["yesterday"]["day"]], ["2026-12-12", "2026-12-11"] if west else ["2026-12-11", "2026-12-10"])
                gone = [got["today"][0]["id"], page["yesterday"]["open"][0]["id"], page["dose"]["id"], *([] if west else [page["yesterday"]["id"]])]
                for did in gone:
                    self.assertEqual((tap(pid, did, at="07:00", seen=[]).status_code, logged(pid)), (409, []), (tapped, did))
                if not west:   # the 11th's was shown as today's
                    continue
                still = page["yesterday"]   # the 11th's, which is today by now
                r = tap(pid, still["id"], seen=[])
                self.assertEqual((r.status_code, r.json()["detail"]), (400, "Give the time it was, as HH:MM."), tapped)
                self.assertEqual(tap(pid, still["id"], at="15:00", seen=[]).status_code, 201)
                self.assertEqual(logged(pid), [("2026-12-11T15:00", "taken", None)])

    def test_a_time_to_come_the_nights_the_clocks_change(self):
        for wall, fold, at_, status in (("2026-11-01T01:30", 0, "01:45", 400), ("2026-11-01T01:30", 1, "01:45", 201), ("2026-11-01T01:30", 1, "02:00", 400),
                                        ("2026-03-08T01:45", 0, "02:30", 400), ("2026-03-08T03:10", 0, "02:30", 201), ("2026-03-08T03:10", 0, "03:15", 400)):
            pid = simple(None, "2026-01-01")
            with self.subTest(wall=wall, fold=fold, at=at_), now(wall, fold=fold):
                r = tap(pid, meds_of(pid)["any_time"][0]["id"], at=at_, seen=[])
                self.assertEqual(r.status_code, status, r.body)

    def test_a_schedule_changed_since_it_was_shown(self):
        """What the row said is what's logged: another amount, or another of two at one time, is refused, with today as it is."""
        def changed(pid, rid, **k):
            with database() as db, dbm.transaction(db):
                med_reminders.change(db, pid, rid, phone.session(db), **k)
        ml = {"amount": 5, "unit": "ml"}
        for case in ("one of two paused", "another amount", "as needed", "as needed no more"):
            pid = simple(None)
            need = case.startswith("as")
            rid = line(pid, "fictionamide", *([] if need else [["08:00"], [ONE]]), dose=ONE if need else None, on=not need)
            if case == "one of two paused":
                line(pid, "fictionamide", ["08:00"], [ml])
            row = (meds_of(pid)["any_time"] if need else meds_of(pid)["today"])[0]
            self.assertIn("1 tablet", row["amount_said"])
            if case.endswith(("paused", "more")):
                changed(pid, rid, paused=True)
            else:
                with database() as db, dbm.transaction(db):
                    med_reminders.remove(db, pid, rid)
                line(pid, "fictionamide", *([] if need else [["08:00"], [ml]]), dose=ml if need else None, on=not need)
            r = tap(pid, row["id"], seen=[])
            self.assertEqual((r.status_code, r.json().get("detail")), (409, phone_meds.CHANGED), case)
            self.assertEqual({k: v for k, v in r.json().items() if k != "detail"}, {k: v for k, v in meds_of(pid).items() if k in ("day", "today", "any_time", "week_said")})
            self.assertEqual(logged(pid), [], case)
            fresh = (r.json()["any_time"] if need else r.json()["today"])[0]
            idle = case == "as needed no more"   # (all of it paused: Paused, with nothing to press)
            self.assertEqual((fresh["at_said"] == "Paused", tap(pid, fresh["id"], seen=[]).status_code), (idle, 409 if idle else 201), "as it's shown now")

    def test_two_at_one_minute_the_second_tapped_marks_the_first(self):
        """The records page's own rule (medlog.js doseMatch, med_log.match): a dose logged for a time is the first still open
        of that time, whichever row was tapped. Held here so a change of it is seen on the phone too."""
        pid = simple(None)
        line(pid, "fictionamide", ["08:00", "08:00"], [ONE, {"amount": 5, "unit": "ml"}])
        second = meds_of(pid)["today"][1]
        self.assertEqual(second["amount_said"], "5 ml")
        got = tap(pid, second["id"], seen=[]).json()["today"]
        self.assertEqual([(r["amount_said"], r["said"]) for r in got], [("1 tablet", "Taken · 8:00\u00a0AM · 5 ml"), ("5 ml", None)])

    def test_a_key_is_for_one_request(self):
        """A key sent again with another dose gets the first answer, and logs nothing: the app makes a new one each time."""
        pid = simple(("08:00", "11:00"))
        a, b = meds_of(pid)["today"]
        self.assertEqual(tap(pid, a["id"], once_key="one-key", seen=[]).status_code, 201)
        r = tap(pid, b["id"], "skipped", once_key="one-key", seen=[])
        self.assertEqual((r.status_code, r.headers.get("x-sanguity-repeat"), len(logged(pid))), (201, "1", 1))

    def test_what_is_refused(self):
        pid = simple()
        row = meds_of(pid)["today"][0]
        name = row["id"][:-16]
        for body, status in (({"dose": None}, 404), ({"dose": 7}, 404), ({"dose": "2026-12-11"}, 404), ({"dose": name + "f" * 16}, 404), ({"at": "12:01"}, 400), ({"dose": row["id"] + "\n"}, 404),
                             ({"state": "eaten"}, 400), ({"state": ["taken"]}, 400), ({"state": None}, 400), ({"at": "25:00"}, 400), ({"at": "9:00"}, 400), ({"at": 900}, 400), ({"at": "08:0\u0663"}, 400), ({"at": "12:0\u0663"}, 400), ({"at": "\u0661\u0662:00"}, 400),
                             ({"dose": row["id"].replace("2026", "202\u0666")}, 404),
                             ({"seen": "all"}, 400), ({"seen": [True]}, 400), ({"seen": [1] * 1001}, 400), ({"dose": row["id"].replace("T08:00", "T09:00")}, 409),
                             ({"dose": row["id"].replace(".1.", ".2.")}, 409), ({"dose": row["id"].replace(".1.", ".0.")}, 409)):
            r = inside("POST", f"/api/profiles/{pid}/phone/doses", {"dose": row["id"], "state": "taken", **body})
            self.assertEqual(r.status_code, status, (body, r.body))
            self.assertNotIn("eaten", r.body.decode())
        for did in ("0", "-1", "9" * 40):
            self.assertIn(inside("DELETE", f"/api/profiles/{pid}/phone/doses/{did}").status_code, (404, 422), did)
        self.assertEqual(logged(pid), [])
        with database() as db:   # it stopped since the list was shown
            medications.mark_stopped(db, pid, phone.session(db), "fictionamide", "2026-12-10")
        r = tap(pid, row["id"])
        self.assertEqual((r.status_code, r.json()["detail"], r.json()["today"], r.json()["any_time"]), (404, "No such medication.", [], []), "the list as it is now")

    def test_who_may(self):
        pid = simple()
        row, did = meds_of(pid)["today"][0], dose(pid, "fictionamide", "2026-12-11T08:00", slot="08:00")
        other = profile("Olive")
        paths = lambda p: (("GET", f"/api/profiles/{p}/phone/medications", None), ("GET", f"/api/profiles/{p}/phone/medications/{row['key']}", None),   # noqa: E731
                           ("POST", f"/api/profiles/{p}/phone/doses", {"dose": row["id"], "state": "taken"}), ("DELETE", f"/api/profiles/{p}/phone/doses/{did}", None))
        self.assertEqual([inside(*x).status_code for x in paths(10 ** 6)], [404] * 4)
        self.assertEqual([inside(*x).status_code for x in paths(other)][1:], [404] * 3, "another profile's medication and dose")
        with database() as db:   # a phone has one person, and each profile is theirs, whatever is left of the table that says so
            db.execute("DELETE FROM memberships WHERE profile_id=?", (other,))
            db.execute("UPDATE memberships SET role='viewer' WHERE profile_id=?", (pid,))
        self.assertEqual([inside(*x).status_code for x in paths(other)], [200] + [404] * 3)
        with mock.patch.object(mode.main, "role_of", lambda db, uid, p: "viewer" if p == pid else None):   # weakened: roles no phone gives, so that what each route asks for is seen
            self.assertEqual([inside(*x).status_code for x in paths(other)], [404] * 4)
            self.assertEqual([inside(*x).status_code for x in paths(pid)], [200, 200, 403, 403])
        self.assertEqual([mode.client.request(m, p, json=b, headers=mode.H).status_code for m, p, b in paths(pid)], [404] * 4, "without the mark")
        self.assertEqual(len(logged(pid)), 1)

    def test_what_the_activity_log_keeps(self):
        pid = simple()
        did = tap(pid, meds_of(pid)["today"][0]["id"]).json()["logged_id"]
        inside("DELETE", f"/api/profiles/{pid}/phone/doses/{did}")
        with database() as db:
            rows = [json.loads(mode.crypto.dec(r[0])) for r in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='medication' ORDER BY id", (pid,))]
        self.assertEqual(rows, [{"change": "dose.add", "status": "taken"}, {"change": "dose.delete", "status": "taken"}])


class Long(unittest.TestCase):
    def test_a_long_log_in_pages(self):
        settle()
        pid = simple()
        with database() as db, dbm.transaction(db):
            s = phone.session(db)
            for i in range(130):
                t = datetime.datetime(2026, 12, 10, 8) - datetime.timedelta(hours=12 * (i // 3 * 3))   # three at a time
                med_log.add(db, pid, s, {"med": "fictionamide", "name": "Fictionamide", "t": f"{t:%Y-%m-%dT%H:%M}", "status": "taken", "note": str(i), "slot": None, "amount": None, "unit": ""})
        with now(NOON):
            key, after, notes, pages = meds_of(pid)["now"][0]["key"], None, [], 0
            while after is not None or not pages:
                log = page_of(pid, key, **({"after": after} if after else {}))["log"]
                notes += [r["note"] for r in log["rows"]]
                after, pages = log["next"], pages + 1
        self.assertEqual((pages, len(notes), len(set(notes))), (3, 130, 130), "none lost or twice")

    def test_answers_stay_small(self):
        pid = once_made("ten years", ten_years)
        with now("2026-11-14T12:00"):
            r = inside("GET", f"/api/profiles/{pid}/phone/medications")
            sizes = [len(r.body)] + [len(inside("GET", f"/api/profiles/{pid}/phone/medications/{m['key']}").body) for m in r.json()["now"] + r.json()["ended"]]
        self.assertLess(max(sizes), 200_000)

    def test_long_lists_in_pages(self):
        """Fills, listings and dose changes 50 at a time, medications 100: each whole and in the page's order."""
        settle()
        pid = profile()
        day = lambda i: (datetime.date(2016, 1, 1) + datetime.timedelta(days=7 * i)).isoformat()   # noqa: E731
        bring(pid, listed(*[rx("Refillol 5 mg", day(i), daysSupply=str(i + 1), pharmacy="Corner Pharmacy") for i in range(500)],
                          *[med("Refillol 5 mg", day(i), f"Dose {i}") for i in range(101)]))
        with now(NOON):
            key = meds_of(pid)["now"][0]["key"]
            first = page_of(pid, key)
            self.assertEqual({k: (len(first[k]["rows"]), first[k]["next"]) for k in ("listings", "changes", "fills")}, dict.fromkeys(("listings", "changes", "fills"), (50, 50)))
            page = whole(pid)[1][key]
            self.assertEqual([f["said"] for f in page["fills"]["rows"]], [f"{i} days’ supply" for i in range(500, 0, -1)])
            self.assertEqual((len(page["listings"]["rows"]), len(page["changes"]["rows"])), (101, 100))
            self.assertEqual(page_of(pid, key, fills=500)["fills"], {"rows": [], "next": None})
            for bad in ("fills=-1", "fills=x", "listings=-50"):
                self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/medications/{key}?{bad}").status_code, 422)

    def test_500_medications(self):
        """Current ones and ended ones, 20 of them taken at two times a day: every answer under 200 KB, and all of them there."""
        settle()
        names = [f"Made{chr(97 + i // 26)}{chr(97 + i % 26)}ol hydrochloride 10 mg tablet" for i in range(500)]
        for over in (0, 250, 500):
            pid = profile()
            bring(pid, listed(*[med(n, "2026-01-01", "Take 1 tablet by mouth twice daily with food", **({"end": "2026-05-01"} if i < over else {})) for i, n in enumerate(names)]))
            with now(NOON):
                with database() as db:
                    keys = [m["key"] for m in phone_meds._Book(db, pid, mode.person_id()).meds if m["spans"][-1]["open"]][:20]
                for k in keys:
                    line(pid, k, ["08:00", "20:00"], [ONE, ONE])
                got = {"now": [], "ended": []}
                for part in got:
                    start = 0
                    while start is not None:
                        r = inside("GET", f"/api/profiles/{pid}/phone/medications?{part}={start}")
                        self.assertLess(len(r.body), 200_000, (over, part, start))
                        self.assertEqual(r.json()["ended_n"], over, (part, start))   # all of them, whichever part it is
                        got[part] += [m["name"] for m in r.json()[part]]
                        start = r.json()[part + "_next"]
            self.assertEqual((len(got["now"]), len(got["ended"]), sorted(got["now"] + got["ended"])), (500 - over, over, sorted(names)))

    def test_a_medication_of_any_name(self):
        """A name with no letter or with a slash in it still has a page of its own."""
        pid = profile()
        names = ["A/B 5 mg", "123/456", "../me", "Ñandúcida “x” " + "long " * 60]
        bring(pid, listed(*[med(n, "2026-01-01") for n in names]))
        rows = meds_of(pid)["now"]
        self.assertEqual(len(rows), len(names))
        for m in rows:
            self.assertRegex(m["key"], r"^[0-9a-f]{16}$")
            self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/medications/{m['key']}").json()["name"], m["name"])
        self.assertEqual(inside("GET", f"/api/profiles/{pid}/phone/medications/none").status_code, 404)


class Words(unittest.TestCase):
    def test_a_line_of_what_can_be_seen(self):
        """Direction marks, characters with no width and line breaks go; a joiner that another script's words or an emoji need stays, and so does all else."""
        for v, want in (("Ficti\u202epril\u200b 10\ufeff mg", "Fictipril 10 mg"), ("Take 1 \r\n\n  0 a\u2028day\n", "Take 1 0 a day"), ("a\u200db\u200c", "ab"), ("\u200c5 mg\u200d", "5 mg"),
                        ("\u0645\u06cc\u200c\u062e\u0648\u0631\u0645", "\u0645\u06cc\u200c\u062e\u0648\u0631\u0645"), ("\U0001f469\u200d\u2695\ufe0f x", "\U0001f469\u200d\u2695\ufe0f x"),
                        ("8:00\u00a0AM  two", "8:00\u00a0AM  two"), ("\u200b", ""), (None, ""), (7, ""),
                        ("a\u034fb\u115fc\u1160d\u3164e\uffa0f\U000e0001", "abcdef"), ("\u3164", ""), ("\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f", "\U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f")):   # (Scotland's flag)
            self.assertEqual(plainwords.line(v), want, ascii(v))

    def test_nothing_reads_as_advice(self):
        """As tests/test_supply.py's PageWords: of the words that are the engine's own."""
        settle()
        pid = simple()
        with now(NOON):
            key = meds_of(pid)["now"][0]["key"]
            said = json.dumps([meds_of(pid), {k: v for k, v in page_of(pid, key).items()}]).replace("Take 1 tablet twice daily", "")
        said += " ".join(v for v in vars(phone_meds).values() if isinstance(v, str) and v not in (phone_meds.__doc__, phone_meds.AHEAD_SAID))   # (that one asks what was done)
        self.assertNotRegex(said, re.compile(r"\btake\b|should|must|need to|overdue|missed|refill now|\bdue\b", re.I))


if __name__ == "__main__":
    unittest.main()
