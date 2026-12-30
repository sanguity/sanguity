#!/usr/bin/env python3
"""The phone app's schedule of a medication (server/phone_schedule.py, server/routes_phone_meds.py), asked as the app asks,
against the records page's own form and list: www/js/meds.js's mrFields and medReminderSection run in node on the same
medications at the same moment. What the form is filled in with, what it refuses and in which words, what it sends, and which
buttons each line has.

Then: a line changed twice with its From moved back, its days before as they were; a line added once however often it's sent; two lines; 24 times a day; one changed since it was shown; Remind me, paused
and removed, as Today and the phone's reminders then have them; a medication stopped, not started or not listed any more;
who may; how big an answer is. Fictional data only.

  python3 tests/test_phone_schedule.py
"""
import json, os, random, re, time, unittest
from datetime import date, timedelta
from unittest import mock

import test_phone_mode as mode   # sets phone mode's environment, before the app is imported
import test_phone_meds as made
from pagejs import DOM_PAGE, page_js

from server import clock, config, db as dbm, history, med_log, med_reminders, medications, phone, phone_meds, phone_schedule, records   # noqa: E402

inside, database, now, line, bring, listed, med, meds_of = mode.inside, mode.database, made.now, made.line, made.bring, made.listed, made.med, made.meds_of
NOON, ONE, DAILY, KEY = made.NOON, made.ONE, made.DAILY, "fictionamide"
TODAY = ("day", "today", "any_time", "week_said")
FILES = ["util.js", "dates.js", "util-app.js", "doserow.js", "ranges.js", "meds.js"]
PAGE = DOM_PAGE + """
var DATA = {}, PROFILE = {id: 1, name: "Ben"}, ME = {calendar_feeds: 0}, state = {q: ""}, byId = new Map(), canEdit = () => true, drawerHeld = () => false, drawer = new N("aside");
"""
READ = r"""
function at(run) { useDates(run.zone, "mdy"); Date.now = () => run.now; }
const shown = nodes => { const box = new N("div"); box.append(...nodes); document.body.append(box); return box; };
const fields = box => { const q = s => box.querySelector(s), date = [...box.querySelectorAll("input")].filter(i => i.type === "date"), ticks = [...box.querySelectorAll("input")].filter(i => i.type === "checkbox"),
  usual = [...box.querySelectorAll("input")].filter(i => /^mr-(amt|unit)-/.test(i.id));
  return {rows: [...q(".mr-times").children].map(r => [...r.querySelectorAll("input")]), days: [...q(".mr-days").querySelectorAll("button")], from: date[0], until: date[1], need: ticks[0], remind: ticks[1], usual}; };
function read(f) { return {times: f.rows.map(r => r.map(i => i.value)), days: MR_DAYS.map(d => d[0]).filter((d, i) => f.days[i].getAttribute("aria-pressed") === "true"), from: f.from.value, until: f.until.value,
  asneeded: f.need.checked, on: f.remind.checked, usual: f.usual.map(i => i.value)}; }
/* the form of line r (null: a new one), what it's filled in with, then with what's typed: what it says at which field, or sends */
function form(run) {
  at(run);
  const msg = new N("p"), box0 = mrFields(run.r, run.start, msg, {zoneOf: !!run.r}), box = shown([...box0.nodes, msg]), before = read(fields(box)), t = run.typed;
  let f = fields(box);
  if (t.times) { while (f.rows.length < t.times.length) { [...box.querySelectorAll("button")].find(b => b.textContent === "Add another time").click(); f = fields(box); }
    t.times.forEach((x, i) => x.forEach((v, j) => { f.rows[i][j].value = v ?? ""; })); }
  if (t.days) f.days.forEach((b, i) => { if ((b.getAttribute("aria-pressed") === "true") !== t.days.includes(MR_DAYS[i][0])) b.click(); });
  for (const k of ["from", "until"]) if (k in t) f[k].value = t[k] ?? "";
  if ("asneeded" in t) f.need.checked = t.asneeded; if ("on" in t) f.remind.checked = t.on;
  if (t.usual) t.usual.forEach((v, i) => { f.usual[i].value = v ?? ""; });
  document.activeElement = null;
  const sent = box0.read(), a = document.activeElement;
  return {before, sent, said: sent ? null : msg.textContent, field: !a ? null : a === f.from ? "from" : f.days.includes(a) ? "days" : f.rows.some(r => r[0] === a) ? "times" : "amount"};
}
/* each medication's lines: what each says, its state and its buttons; and whether a line can be added */
function lists(run) {
  at(run); DATA = JSON.parse(run.data); medsLoad(); mrSend = () => {};
  return Object.fromEntries(MEDS.map(m => { const box = shown(medReminderSection(m)), names = {"Edit": "edit", "Remind me": "remind", "Pause": "pause", "Resume": "pause", "Remove": "remove"};
    return [m.key, {add: [...box.querySelectorAll("button")].some(b => /^Add /.test(b.textContent)),
      lines: [...box.querySelectorAll("li")].map(li => [li.querySelector(".mr-says").textContent, li.querySelector(".mr-state").textContent, [...li.querySelectorAll("button")].map(b => names[b.textContent])])}]; }));
}
"""


def setUpModule():
    made.setUpModule()


def tearDownModule():
    made.tearDownModule()


def on_the_page(expr, runs):
    path = os.path.join(mode.TMP, "schedule.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(READ + f"\nvar RUNS = {json.dumps(runs)};")
    return page_js(expr, [*FILES, path], PAGE)


def path(pid, key=KEY, rid=None):
    return f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(key)}/schedule" + ("" if rid is None else f"/{rid}")


def of(pid, key=KEY):
    r = inside("GET", path(pid, key))
    if r.status_code != 200:
        raise AssertionError(r.body)
    return r.json()


def ask(method, pid, body=None, rid=None, key=KEY, once=None):
    return inside(method, path(pid, key, rid), body, {"x-sanguity-once": once} if once else None)


def at(*times):
    """The form's times: "08:00", or ("08:00", 1, "tablet")."""
    return [dict(zip(("at", "amount", "unit"), (t, None, "") if isinstance(t, str) else t)) for t in times]


def due(until="2026-12-13"):
    return [r["at"] for r in inside("GET", "/api/phone/reminders").json()["reminders"] if "dose" in r["said"] and r["at"] < until]


def acts(pid):
    with database() as db:
        return [json.loads(mode.crypto.dec(r[0])) for r in db.execute("SELECT detail FROM activity WHERE profile_id=? AND action='medication' ORDER BY id", (pid,))]


def stored(pid):
    with database() as db:
        return med_reminders.listing(db, pid)


class Case(unittest.TestCase):
    maxDiff = 6000

    def setUp(self):
        self.alone()
        moment = now(NOON)
        moment.start()
        self.addCleanup(moment.stop)

    def alone(self):
        """No profile yet: the reminders are over all of them."""
        made.settle()
        with database() as db, dbm.transaction(db):
            db.execute("DELETE FROM profiles")
        made.MADE.clear()

    def refused(self, r, status, said, field=None):
        self.assertEqual((r.status_code, r.json()["detail"], r.json()["field"]), (status, said, field), r.body)


class Page(Case):
    """The form and the list, as the page has them."""
    def run_(self, typed=None, r=None, start="2026-06-01"):
        return {"zone": made.NY, "now": int(clock.time() * 1000), "r": r, "start": start, "typed": typed or {}}

    def filled(self, x, page, on=None):
        text = lambda n: "" if n is None else str(n)   # noqa: E731
        usual = x["usual"] or {"amount": None, "unit": ""}
        times = [[t["at"], text(t["amount"]), t["unit"]] for t in x["times"]] or [["08:00", "", ""]]   # (an As needed line's, hidden)
        self.assertEqual({"times": times, "days": x["days"], "from": x["from"] or "", "until": x["until"] or "", "asneeded": x["asneeded"], "on": x["on"] if on is None else on,
                          "usual": [text(usual["amount"]), usual["unit"]]}, page["before"])

    def test_a_new_line_starts_as_the_forms(self):
        """Today, or the medication's own start when that's later. Nothing from its directions. Remind me alone is on, where the page has it off."""
        for start in ("2026-06-01", "2026-12-11", "2027-01-03"):
            pid = made.profile()
            bring(pid, listed(med("Fictionamide 10 mg tablet", "2026-01-01", "Take 2 tablets three times daily")))
            with database() as db:
                b = phone_meds._Book(db, pid, mode.person_id())
            self.filled(phone_schedule._new(b, {**b.med(phone_meds.ref(KEY)), "start": start}), on_the_page("RUNS.map(form)", [self.run_(start=start)])[0], on=False)
        self.assertIsNone(phone_schedule._new(b, {"start": "2031-02-30"})["from"], "a date field takes no such day")
        self.assertEqual({phone_schedule._new(b, {"start": x})["from"] for x in ("0001-01-01", "9999-12-31", None)}, {"2026-12-11"})
        got = of(pid)
        self.assertEqual((got["lines"], got["new"]["from"], got["new"]["times"], got["new"]["on"]), ([], "2026-12-11", at("08:00"), True))
        self.assertEqual((got["units"], got["days"][0], [d["id"] for d in got["days"]]), (["tablets", "capsules", "puffs", "ml"], {"id": "mo", "said": "Mon"}, DAILY))

    def test_what_it_refuses_and_sends(self):
        """The same typed on both: the same words at the same field, or the same line."""
        for typed in ({}, {"times": [["", "", ""]]}, {"times": [["", "x", ""], ["09:00", "2", " tablets "]]}, {"times": [["08:00", "", ""], ["09:00", "x", ""]]},
                      {"times": [["", "", ""], ["08:00", "0", ""]]}, {"times": [["08:00", "-1", ""]]}, {"times": [["08:00", "1,5", "ml"], ["08:00", "0,5", "ml"]]},
                      {"times": [["08:00", "1,250", ""]]}, {"times": [["08:00", "1e999", ""]]}, {"times": [["20:00", "1", "tablet"], ["07:30", "2", "tablets"]], "on": True},
                      {"days": []}, {"days": ["su", "mo"]}, {"from": None}, {"from": "", "days": []}, {"times": [["", "", ""]], "days": [], "from": ""},
                      {"until": "2027-01-31"}, {"asneeded": True, "on": True, "times": [["", "x", ""]]}, {"asneeded": True, "usual": ["2", "puffs"]},
                      {"asneeded": True, "usual": ["two", "puffs"]}, {"asneeded": True, "usual": ["0", ""], "days": []}):
            with self.subTest(typed):
                pid = made.simple(None)
                body = {**of(pid)["new"], "on": False}   # (as the page's form begins)
                body.update({k: v for k, v in typed.items() if k not in ("times", "usual")})
                if "times" in typed:
                    body["times"] = at(*map(tuple, typed["times"]))
                if "usual" in typed:
                    body["usual"] = dict(zip(("amount", "unit"), typed["usual"]))
                page, r = on_the_page("RUNS.map(form)", [self.run_(typed)])[0], ask("POST", pid, body)
                if page["sent"] is None:
                    said = "Amount at time 1 isn't clear. It can be read two ways. Type 1250, or 1.25." if typed.get("times") == [["08:00", "1,250", ""]] else page["said"]   # (the phone's own)
                    self.refused(r, 400, said, page["field"])
                    self.assertEqual(stored(pid), [])
                    continue
                self.assertEqual(r.status_code, 201, r.body)
                sent, kept = page["sent"], stored(pid)[0]
                want = med_reminders.line(sent["times"], sent["amounts"], sent["days"], sent["start"], sent["until"], sent["asneeded"], sent["dose"])
                self.assertEqual({k: kept[k] for k in (*want, "on", "tz")}, {**want, "on": sent["on"], "tz": sent["tz"]})

    def test_each_line_of_every_rule(self):
        """Every medication of a made-up profile: what its lines say, their buttons, whether one can be added, and each line's form."""
        pid = made.made_up()
        with database() as db:
            data = records.served(db, pid).decode()
        page = on_the_page("RUNS.map(lists)", [{**self.run_(), "data": data}])[0]
        self.assertGreater(len(page), 10)
        seen, runs, mine = set(), [], []
        for key, p in page.items():
            got = of(pid, key)
            self.assertEqual((got["new"] is not None, [(x["said"], x["can"]) for x in got["lines"]]), (p["add"], [(made.own_clock(made.ends_with_it(said, state, "")), can) for said, state, can in p["lines"]]), key)
            for x, (_, state, _) in zip(got["lines"], p["lines"]):
                self.assertTrue(state.startswith(re.split(" or |, and| until", x["state_said"])[0]), (state, x["state_said"]))
                seen.add(x["state"])
            for x in got["lines"]:
                runs.append(self.run_(r=next(r for r in stored(pid) if r["id"] == x["id"])))
                mine.append(x)
        self.assertTrue(any("(Asia/Tokyo time)" in said for p in page.values() for said, _, _ in p["lines"]), "the difference own_clock allows for is there")
        self.assertEqual(seen, {"ended", "paused", "asneeded", "remind", "quiet"})
        for x, p in zip(mine, on_the_page("RUNS.map(form)", runs), strict=True):
            self.filled(x, p)
        stopped = of(pid, "stopsoon")
        self.assertEqual((stopped["new"], stopped["lines"][0]["state_said"], stopped["lines"][0]["can"]), (None, "Ended Dec 10, 2026: this medication stopped then", ["remove"]))


class Set(Case):
    def test_two_lines_and_what_follows(self):
        """Today and the phone's reminders, after each change."""
        pid = made.simple(None)
        r = ask("POST", pid, {**of(pid)["new"], "on": False, "times": at(("08:00", 1, "tablet"), ("20:00", "1.5", "tablets"))})
        got = r.json()
        self.assertEqual((r.status_code, got["done_said"], [(t["at"], t["amount_said"]) for t in got["today"]]), (201, "Schedule saved.", [("08:00", "1 tablet"), ("20:00", "1.5 tablets")]))
        self.assertEqual({k: got[k] for k in TODAY}, {k: v for k, v in meds_of(pid).items() if k in TODAY})
        self.assertEqual({k: got[k] for k in got if k not in (*TODAY, "done_said")}, of(pid))
        self.assertEqual(due(), [], "Remind me is off till it's turned on")
        first = got["lines"][0]
        self.assertEqual(first["times"], at(("08:00", 1, "tablet"), ("20:00", 1.5, "tablets")))
        got = ask("PATCH", pid, {"on": True}, first["id"]).json()
        self.assertEqual((got["done_said"], got["lines"][0]["on"], got["lines"][0]["state_said"], due()),
                         ("Remind me on.", True, "Remind me on", ["2026-12-12T01:00:00Z", "2026-12-12T13:00:00Z"]))
        got = ask("POST", pid, {**got["new"], "times": at("13:00"), "days": ["fr"], "on": True}).json()
        self.assertEqual(([x["said"].split(",")[0] for x in got["lines"]], [t["at"] for t in got["today"]]),
                         (["1 tablet at 8:00\u00a0AM and 1.5 tablets at 8:00\u00a0PM every day", "1:00\u00a0PM on Fri"], ["08:00", "13:00", "20:00"]))
        self.assertEqual(due(), ["2026-12-11T18:00:00Z", "2026-12-12T01:00:00Z", "2026-12-12T13:00:00Z"])
        got = ask("PATCH", pid, {"paused": True}, first["id"]).json()
        self.assertEqual((got["done_said"], [t["at"] for t in got["today"]], due(), got["lines"][0]["can"]),
                         ("Paused: not on Today, and no reminders, until you resume it.", ["13:00"], ["2026-12-11T18:00:00Z"], ["edit", "pause", "remove"]))
        got = ask("PATCH", pid, {"paused": False}, first["id"]).json()
        self.assertEqual((got["done_said"], len(got["today"]), len(due())), ("Resumed: its doses are on Today again, and it reminds you.", 3, 3))
        got = ask("PATCH", pid, {"on": False}, first["id"]).json()
        self.assertEqual((got["done_said"], len(got["today"]), due()), ("Remind me off.", 3, ["2026-12-11T18:00:00Z"]))
        x = got["lines"][0]
        r = ask("PUT", pid, {**x, "times": at("21:15"), "on": True}, x["id"])
        self.assertEqual((r.status_code, r.json()["done_said"], [t["at"] for t in r.json()["today"]], due()),
                         (200, "Schedule saved.", ["13:00", "21:15"], ["2026-12-11T18:00:00Z", "2026-12-12T02:15:00Z"]))
        self.assertEqual(acts(pid), [{"change": "reminder.add", "times": 2}, {"change": "reminder.on"}, {"change": "reminder.add", "times": 1}, {"change": "reminder.pause"},
                                     {"change": "reminder.resume"}, {"change": "reminder.off"}, {"change": "reminder.change", "times": 1}])

    def test_removed(self):
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        rid = of(pid)["lines"][0]["id"]
        self.assertTrue(due())
        got = ask("DELETE", pid, rid=rid).json()
        self.assertEqual((got["done_said"], got["lines"], got["today"], due()), ("Removed from the schedule.", [], [], []))
        self.assertEqual([[x["said"] for x in r["logged"]] for r in got["any_time"]], [["Taken · 8:00\u00a0AM"]], "the dose logged stays")
        r = ask("DELETE", pid, rid=rid)
        self.refused(r, 404, "No such reminder.")
        self.assertEqual({k: r.json()[k] for k in (*TODAY, "lines")}, {k: got[k] for k in (*TODAY, "lines")})
        self.assertEqual(len(acts(pid)), 1)

    def test_sent_twice(self):
        pid = made.simple(None)
        new = of(pid)["new"]
        a, b = (ask("POST", pid, new, once="a-key") for _ in range(2))
        self.assertEqual((a.status_code, b.status_code, b.headers.get("x-sanguity-repeat"), a.json(), len(stored(pid))), (201, 201, "1", b.json(), 1))
        self.refused(ask("POST", pid, {**new, "days": []}, once="another"), 400, "Pick at least one day.", "days")
        self.assertEqual((ask("POST", pid, new, once="another").status_code, len(stored(pid))), (201, 2), "a refused one is tried again")

    def test_changed_since_it_was_shown(self):
        pid = made.simple(("08:00",))
        old = of(pid)["lines"][0]
        ask("PATCH", pid, {"paused": True}, old["id"])
        for was in (old["was"], None, "", 7, [old["was"]]):
            r = ask("PUT", pid, {**old, "was": was, "times": at("10:00")}, old["id"])
            self.refused(r, 409, "This was changed meanwhile. Here it is as it's saved.")
            self.assertEqual({k: v for k, v in r.json().items() if k not in ("detail", "field", *TODAY)}, of(pid))
        there = of(pid)["lines"][0]
        self.assertEqual((there["paused"], there["times"]), (True, at(("08:00", 1, "tablet"))))
        r = ask("PUT", pid, {**there, "times": at("10:00")}, there["id"])
        self.assertEqual((r.status_code, r.json()["lines"][0]["times"], r.json()["lines"][0]["paused"]), (200, at("10:00"), True), "and it stays paused")

    def test_a_change_sent_again(self):
        """Its answer was lost: the same line again is answered as saved, once in the log; with anything else in it, or once the
        line was changed since, it's refused."""
        pid = made.simple(("08:00",))
        for change in ({"times": at(("21:00", "2,5", " ml "), "09:15"), "days": ["fr", "mo"], "on": False, "until": "2027-01-31"}, {"asneeded": True, "usual": {"amount": "2", "unit": "puffs"}}):
            old = of(pid)["lines"][0]
            sent, logs = {**old, **change}, len(acts(pid))
            a, b = ask("PUT", pid, sent, old["id"]), ask("PUT", pid, sent, old["id"])
            self.assertEqual((a.status_code, b.status_code, b.json(), len(acts(pid))), (200, 200, a.json(), logs + 1))
            for other in ({"days": ["tu"]}, {"from": "2026-12-02"}, {"until": "2027-02-01"}, {"asneeded": not sent["asneeded"], "times": at("08:00")}):
                self.refused(ask("PUT", pid, {**sent, **other}, old["id"]), 409, phone_schedule.CHANGED)
        x = of(pid)["lines"][0]
        self.refused(ask("PUT", pid, {**x, "was": old["was"], "usual": {"amount": 3, "unit": "puffs"}}, x["id"]), 409, phone_schedule.CHANGED)
        x = ask("PUT", pid, {**x, "asneeded": False, "times": at("08:00"), "on": True}, x["id"]).json()["lines"][0]
        self.refused(ask("PUT", pid, {**x, "was": old["was"], "on": False}, x["id"]), 409, phone_schedule.CHANGED)

    # one dose logged: one new time, one where Today has another open at that time, several, and several with more than one open at one of them
    ONE_NEW = "You logged the 8:00 AM dose today, and Today now also has one at 9:00 PM. If that's the same dose at its new time, mark it Skipped on Today, so that it isn't counted twice. " \
        "If it's another dose, there's nothing to change. This is about the log, not about what to take."
    ONE_BESIDE = ONE_NEW.replace("mark it Skipped", "mark only one of the 9:00 PM doses Skipped")
    SOME_NEW = "You logged the 8:00 AM dose today, and Today now also has some at 1:00 PM and 9:00 PM. If one of them is the same dose at its new time, mark only that one Skipped on Today, " \
        "so that it isn't counted twice. Leave the others as they are. This is about the log, not about what to take."
    SOME_BESIDE = SOME_NEW.replace("only that one", "only one dose at that time")
    # several logged: the same, and with more open at those times than were logged
    BOTH_ONE = "You logged the 8:00 AM and 11:00 AM doses today, and Today now also has one at 9:00 PM. If that's one of those same doses at its new time, mark it Skipped on Today, " \
        "so that it isn't counted twice. If it's another dose, there's nothing to change. This is about the log, not about what to take."
    BOTH_BESIDE = "You logged the 8:00 AM and 11:00 AM doses today, and Today now also has one at 9:00 PM. Some of the 9:00 PM doses may be doses you logged already, at their new time. " \
        "Mark only those Skipped on Today, so that they aren't counted twice. Leave the others as they are. This is about the log, not about what to take."
    BOTH_BESIDE_MORE = BOTH_BESIDE.replace("on Today, so", "on Today, no more than 2 of them, so")
    BOTH_SOME = "You logged the 8:00 AM and 11:00 AM doses today, and Today now also has some at 9:30 AM and 12:30 PM. Some of them may be doses you logged already, at their new times. " \
        "Mark only those Skipped on Today, so that they aren't counted twice. Leave the others as they are. This is about the log, not about what to take."
    BOTH_SOME_MORE = BOTH_SOME.replace("on Today, so", "on Today, no more than 2 of them, so")

    def says(self, had, *at_):
        """The whole sentence for what was logged and the new times, no more of them open than that; two of one time given twice."""
        many = "doses" in had or " and " in had
        if len(at_) == 1:
            return (self.BOTH_ONE if many else self.ONE_NEW).replace("the 8:00 AM and 11:00 AM doses" if many else "the 8:00 AM dose", had).replace("9:00 PM", at_[0])
        times = phone_meds._and(list(dict.fromkeys(at_)))
        return self.BOTH_SOME.replace("the 8:00 AM and 11:00 AM doses", had).replace("9:30 AM and 12:30 PM", times) if many \
            else self.SOME_NEW.replace("the 8:00 AM dose", had).replace("1:00 PM and 9:00 PM", times)

    def after(self, r, done="Schedule saved."):
        """What an answer says after what was done, "" for nothing more."""
        said = r.json()["done_said"].replace("\u00a0", " ")
        self.assertTrue(said == done or said.startswith(done + " You logged "), said)
        return said[len(done) + 1:]

    def move(self, pid, *times, i=0, **more):
        """What's to say of Today once line i is removed and set anew with these times, beside Today before both."""
        def there():
            with database() as db:
                return phone_schedule._Schedule(db, pid, mode.person_id(), phone_meds.ref(KEY))
        x, before = of(pid)["lines"][i], there()
        self.assertEqual(ask("DELETE", pid, rid=x["id"]).status_code, 200)
        self.assertEqual(ask("POST", pid, {**x, "times": at(*times), **more}).status_code, 201)
        return phone_schedule._asks_again(before, there()).replace("\u00a0", " ").strip()

    def changed(self, pid, *times, i=0, **more):
        """The answer once line i has these times."""
        x = of(pid)["lines"][i]
        return ask("PUT", pid, {**x, "times": at(*times), **more}, x["id"])

    def added(self, pid, *times):
        return self.after(ask("POST", pid, {**of(pid)["new"], "times": at(*times)}))

    def moved(self, times, logged, to, days=DAILY, states=None):
        """What's said once a line is set anew with other times, with those logged taken today at their own time; and the profile."""
        pid = made.simple(times)
        for hm in logged:
            made.dose(pid, KEY, f"2026-12-11T{hm}", (states or {}).get(hm, "taken"), slot=hm)
        return self.move(pid, *to, days=days), pid

    def test_the_words_hold_whether_it_was_moved_or_dropped(self):
        """8:00 logged and taken off as 20:00 moves to 21:00, or a dose logged before there was a schedule: the new one may be
        another dose, so the words tell it from the one logged, and say to leave it."""
        self.assertEqual(self.moved(["08:00", "20:00"], ["08:00"], ["21:00"])[0], self.ONE_NEW)
        self.assertEqual(self.moved(["08:00"], ["08:00"], ["13:00", "21:00"])[0], self.SOME_NEW)
        pid = made.simple(None)
        made.dose(pid, KEY, "2026-12-11T08:00")
        self.assertEqual(self.added(pid, "21:00"), "You logged a dose at 8:00 AM today, and Today now also has one at 9:00 PM. "
                         "If" + self.ONE_NEW.partition(" If")[2])

    def test_several_logged(self):
        """Two logged and both moved: each is to be marked, as one left open would be taken twice, and never more than were logged."""
        both = ["08:00", "11:00"]
        for times, to, said in ((both, ["09:30", "12:30"], self.BOTH_SOME), (both, ["21:00"], self.BOTH_ONE), (both, ["09:30", "12:30", "12:30"], self.BOTH_SOME_MORE),
                                ([*both, "12:30"], ["09:30", "12:30", "12:30"], self.BOTH_SOME_MORE), ([*both, "21:00"], ["21:00", "21:00"], self.BOTH_BESIDE),
                                ([*both, "21:00", "21:00"], ["21:00"] * 3, self.BOTH_BESIDE_MORE)):
            self.assertEqual(self.moved(times, both, to)[0], said, (times, to))
        pid = made.simple(("08:00",))   # two lines moved to one time, one after the other: both can be marked
        line(pid, KEY, ("11:00",), [ONE])
        for hm in both:
            made.dose(pid, KEY, f"2026-12-11T{hm}", slot=hm)
        self.assertEqual([self.move(pid, "21:00", i=[x["times"][0]["at"] for x in of(pid)["lines"]].index(hm)) for hm in both], [self.ONE_NEW, self.BOTH_BESIDE])

    def test_moved_beside_another_at_that_time(self):
        """One dose logged and two open at 9:00 PM: one of them is to be marked, not both."""
        self.assertEqual(self.moved(["08:00", "21:00"], ["08:00"], ["21:00", "21:00"])[0], self.ONE_BESIDE)
        self.assertEqual(self.moved(["08:00", "21:00"], ["08:00"], ["13:00", "21:00", "21:00"])[0], self.SOME_BESIDE)
        self.assertEqual(self.moved(["08:00"], ["08:00"], ["21:00", "21:00"])[0], self.SOME_BESIDE.replace("1:00 PM and 9:00 PM", "9:00 PM"))
        for status, said in ((None, self.ONE_BESIDE), ("skipped", self.ONE_NEW)):   # from a second line; and the other marked already
            pid = made.simple(("08:00",))
            line(pid, KEY, ("21:00",), [ONE])
            made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
            if status:
                made.dose(pid, KEY, "2026-12-11T11:00", status, slot="21:00")
            self.assertEqual(self.move(pid, "21:00", i=[x["times"][0]["at"] for x in of(pid)["lines"]].index("08:00")), said, status)

    def test_a_dose_logged_and_then_another_time(self):
        """8:00 logged, then a line at 9:30 in its place: Today asks again, and the answer says so."""
        ends = self.says("the 8:00 AM dose", "9:30 AM")
        said, pid = self.moved(["08:00"], ["08:00"], ["09:30"])
        self.assertEqual((said, [t["at"] for t in meds_of(pid)["today"] if not t["state"]]), (ends, ["09:30"]))
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:20", "late", slot="08:00")
        self.assertEqual(self.move(pid, "09:30"), ends, "by the time it was for")

    TOMORROW = "Schedule saved. It counts from tomorrow: today's dose is already logged."

    def test_a_time_without_an_amount(self):
        """Where one time has an amount and another none, the line says so of each; with none at all, or all, it's as the page says it."""
        for times, said in ((at(("08:00", 1, "tablet"), "20:00"), "1 tablet at 8:00 AM, and 8:00 PM without an amount, every day"),
                            (at("08:00", ("20:00", 1, "tablet")), "8:00 AM without an amount, and 1 tablet at 8:00 PM, every day"),
                            (at(("08:00", 1, "tablet"), ("14:00", None, "tablet"), ("20:00", 2, "tablets")), "1 tablet at 8:00 AM, 2:00 PM without an amount, and 2 tablets at 8:00 PM, every day"),
                            (at(("08:00", 1, "tablet"), "08:00"), "1 tablet and a dose without an amount at 8:00 AM, every day"),
                            (at(("08:00", 1, "tablet"), "20:00", "20:00"), "1 tablet at 8:00 AM, and 2 doses at 8:00 PM without an amount, every day"),
                            (at("08:00", "20:00"), "8:00 AM and 8:00 PM every day"), (at(("08:00", 1, "tablet"), ("20:00", 1, "tablet")), "1 tablet at 8:00 AM and 1 tablet at 8:00 PM every day")):
            with self.subTest(said):
                self.alone()
                pid = made.simple(None)
                got = ask("POST", pid, {**of(pid)["new"], "times": times}).json()
                self.assertEqual((got["lines"][0]["said"].replace("\u00a0", " "), [t["amount"] for t in got["lines"][0]["times"]]), (said + ", from Dec 11, 2026, no end date", [t["amount"] for t in times]))
                self.assertEqual(meds_of(pid)["now"][0]["schedule_said"].replace("\u00a0", " "), said)

    def test_until_the_medication_stops(self):
        """A line of one that has a stop day ends then, and says so: also with a later end of its own, once it's over, and where it would begin only after."""
        stop, whole = "Dec 20, 2026", "1 tablet at 8:00 AM every day, from Dec 11, 2026"
        for start, until, today, want in (("2026-12-11", None, NOON, f"{whole} until {stop}, when the medicine stops"), ("2026-12-11", "2027-03-01", NOON, f"{whole} until {stop}, when the medicine stops"),
                                          ("2026-12-11", "2026-12-20", NOON, f"{whole} until {stop}"), ("2026-12-11", "2026-12-15", NOON, f"{whole} until Dec 15, 2026"),
                                          ("2026-12-11", None, "2026-12-19T23:50", f"{whole} until {stop}, when the medicine stops"), ("2026-12-11", None, "2026-12-20T12:00", f"{whole} until {stop}, when the medicine stops"), ("2026-12-11", None, "2026-12-21T12:00", f"{whole} until {stop}, when the medicine stopped"),
                                          ("2026-12-25", None, NOON, f"1 tablet at 8:00 AM every day, from Dec 25, 2026, after the medicine stops on {stop}")):
            with self.subTest(start=start, until=until, today=today):
                self.alone()
                pid = made.profile()
                with database() as db, dbm.transaction(db):
                    medications.add_own(db, pid, phone.session(db), medications.check({"name": "Amoxifict", "start": "2026-12-01", "stop": "2026-12-20"}, True))
                with database() as db:
                    key, = med_reminders.current(db, pid)
                got = ask("POST", pid, {**of(pid, key)["new"], "times": at(("08:00", 1, "tablet")), "from": start, "until": until}, key=key).json()["lines"][0]
                self.assertEqual((got["until"], got["from"]), (until, start), "the form keeps what's typed")
                with now(today):
                    said = [of(pid, key)["lines"][0]["said"], made.page_of(pid, phone_meds.ref(key))["schedule"][0]["said"]]
                self.assertEqual([x.replace("\u00a0", " ") for x in said], [want] * 2)
                if until is None and start == "2026-12-11":
                    with now(today):
                        state = of(pid, key)["lines"][0]["state_said"]
                    self.assertEqual(state, {"2026-12-20T12:00": "Ends today: this medication stops today", "2026-12-21T12:00": f"Ended {stop}: this medication stopped then"}.get(today, state))
        for ahead, want in ((False, "Ended Dec 11, 2026: this medication stopped then"), (True, "Ends today: this medication stops today")):   # (pressed today, its doses are off Today already; or given before for today)
            self.alone()
            pid = made.simple(("08:00",))
            with database() as db:
                medications.mark_stopped(db, pid, phone.session(db), KEY, "2026-12-11", "", ahead)
            self.assertEqual((of(pid)["lines"][0]["state_said"], bool(meds_of(pid)["today"])), (want, ahead))
        for end, want in (("2027-02", "no end date"), ("2027-02-30", "until Mar 2, 2027, when the medicine stops"), ("9999-12-31", "no end date")):   # (a file's: a month alone ends nothing here, so the doses go on)
            with self.subTest(end):
                self.alone()
                pid = made.profile()
                bring(pid, listed(med("Fictionamide 10 mg tablet", "2026-06-01", end=end)))
                made.line(pid, KEY, ["08:00"])
                self.assertTrue(re.search(rf"(?:, | ){want}$", of(pid)["lines"][0]["said"]), of(pid)["lines"][0]["said"])

    def test_a_unit_with_characters_that_arent_seen(self):
        """The form has a file's unit as it's read, and sent back unchanged it's the one that's kept: nothing of the line has changed."""
        pid, odd = made.simple(None), "tab\u202e\u200blets"
        made.line(pid, KEY, ["08:00"], [{"amount": 2, "unit": odd}], start="2026-12-01")
        made.line(pid, KEY, dose={"amount": 2, "unit": odd})
        for x, change, k in zip(of(pid)["lines"], ({"until": "2027-01-31"}, {"until": "2027-01-31"}), ("times", "usual"), strict=True):
            self.assertEqual([t["unit"] for t in x["times"]] or [x["usual"]["unit"]], ["tablets"])
            self.assertNotIn("\u202e", x["said"])
            r = ask("PUT", pid, {**x, **change}, x["id"])
            self.assertEqual((r.status_code, r.json()["done_said"], len(r.json()["lines"])), (200, "Schedule saved.", 2), r.body)
        kept = stored(pid)
        self.assertEqual((kept[0]["amounts"][0]["unit"], kept[1]["dose"]["unit"]), (odd, odd))

    def test_a_change_counts_from_today(self):
        """New times, amounts or days: the days before keep the line they had, as one that ended, with what was taken of them."""
        for change, said in (({"times": at(("09:30", 1, "tablet"))}, "1 tablet at 9:30 AM every day"), ({"times": at(("08:00", 2, "tablets"))}, "2 tablets at 8:00 AM every day"),
                             ({"days": ["fr"]}, "1 tablet at 8:00 AM on Fri"), ({"asneeded": True}, None)):
            with self.subTest(change):
                pid = made.simple(("08:00",))
                made.dose(pid, KEY, "2026-12-09T08:00", slot="08:00")
                x, week = of(pid)["lines"][0], meds_of(pid)["week_said"]
                r = ask("PUT", pid, {**x, **change}, x["id"])
                got, (new, before) = r.json(), r.json()["lines"]
                self.assertEqual((r.status_code, got["done_said"]), (200, "Schedule saved."))
                self.assertEqual((new["id"], new["from"], new["until"], new["on"]), (x["id"], "2026-12-11", None, x["on"] and not change.get("asneeded", False)))
                if said:
                    self.assertEqual(new["said"].replace("\u00a0", " "), said + ", from Dec 11, 2026, no end date")
                    self.assertEqual([t["at"] for t in got["today"]], [new["times"][0]["at"]])
                    self.assertEqual(got["week_said"], week, "the days before are counted as they were")
                self.assertEqual({k: before[k] for k in ("times", "days", "from", "until", "state", "state_said", "can")},
                                 {**{k: x[k] for k in ("times", "days", "from")}, "until": "2026-12-10", "state": "ended", "state_said": "Ended Dec 10, 2026", "can": ["edit", "remove"]})
                self.assertEqual(got["lines"], of(pid)["lines"])

    def test_a_change_after_todays_dose_counts_from_tomorrow(self):
        """Today keeps the line it had, with what's logged and what's still open, so no one is asked for that dose again."""
        pid = made.simple(("08:00", "20:00"))
        made.dose(pid, KEY, "2026-12-11T08:20", "late", slot="08:00")
        x, today = of(pid)["lines"][0], meds_of(pid)["today"]
        sent = {**x, "times": at("09:30", "21:00")}
        for _ in range(2):   # and sent again, its answer lost
            got = ask("PUT", pid, sent, x["id"]).json()
            self.assertEqual((got["done_said"], [t["at"] for t in got["today"]], [(y["from"], y["until"]) for y in got["lines"]]),
                             (self.TOMORROW, ["08:00", "20:00"], [("2026-12-12", None), ("2026-12-01", "2026-12-11")]))
            self.assertEqual([{**t, "id": 0} for t in got["today"]], [{**t, "id": 0} for t in today])
        self.assertEqual(due(), ["2026-12-12T01:00:00Z", "2026-12-12T14:30:00Z"], "tonight's 8:00 PM, then the new times")
        self.assertEqual(self.after(self.changed(pid, "10:00")), "", "changed again before it began: in its place")
        self.assertEqual([y["from"] for y in of(pid)["lines"]], ["2026-12-12", "2026-12-01"])
        with now("2026-12-12T09:00"):   # another day: changed since, and what was said yesterday isn't said again
            self.refused(ask("PUT", pid, sent, x["id"]), 409, phone_schedule.CHANGED)

    def test_a_dose_of_the_line_kept_for_today_counts_as_logged(self):   # (#2137) asked as the server asks it
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.changed(pid, "09:30")   # from tomorrow: today keeps the 8:00 line
        answers, real = [], phone_schedule.mr.logged_today
        with mock.patch.object(phone_schedule.mr, "logged_today", lambda *a, **k: answers.append(real(*a, **k)) or answers[-1]):
            self.changed(pid, "10:00")
        self.assertEqual(answers, [True])
        self.assertEqual([y["from"] for y in of(pid)["lines"]], ["2026-12-12", "2026-12-01"])

    def test_the_last_day_of_a_line(self):
        """Its dose of today logged, it's given an end today with other times: today as it was, and nothing after."""
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        x = of(pid)["lines"][0]
        for _ in range(2):
            got = ask("PUT", pid, {**x, "times": at("09:30"), "until": "2026-12-11"}, x["id"]).json()
            self.assertEqual((got["done_said"], [(y["times"][0]["at"], y["from"], y["until"]) for y in got["lines"]]),
                             ("Schedule saved. Today's dose is already logged, so its times, amounts and days stay as they were.", [("08:00", "2026-12-01", "2026-12-11")]))

    def test_a_change_goes_by_the_phones_clock(self):
        """Whatever zone the line was saved in, as on Today: here a day further on in that zone."""
        pid = made.simple(("08:00",), tz="Asia/Tokyo")
        with now("2026-12-11T21:00"):
            self.assertEqual([y["from"] for y in self.changed(pid, "09:30").json()["lines"]], ["2026-12-11", "2026-12-01"])
        pid = made.simple(("08:00",), tz="Asia/Tokyo")
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.assertEqual(self.changed(pid, "09:30").json()["done_said"], self.TOMORROW)

    def test_moved_twice_on_one_day(self):
        """Said again at the second move, as Today and the reminders ask again, whatever became of the first; not once the dose
        has its row back."""
        pid = self.moved(["08:00"], ["08:00"], ["09:30"])[1]
        made.dose(pid, KEY, "2026-12-11T09:30", "skipped", slot="09:30")
        self.assertEqual((self.move(pid, "13:00"), due("2026-12-12")), (self.says("the 8:00 AM dose", "1:00 PM"), ["2026-12-11T18:00:00Z"]))
        self.assertEqual(self.move(pid, "08:00"), "")
        self.assertEqual(self.move(pid, "08:00", "21:00"), "", "it has its row")
        pid = self.moved(["08:00", "20:00"], ["08:00"], ["09:30", "20:00"])[1]
        self.assertEqual(self.move(pid, "09:30", "21:00"), self.ONE_NEW, "another dose moved, which the words leave")
        self.assertEqual(self.move(pid, "09:30", "21:00", on=False), "", "no new time")

    def test_paused_or_as_needed_between(self):
        """A line paused, moved and resumed, or As needed for a while: said when its doses come back at another time."""
        back = "Resumed: its doses are on Today again, and it reminds you."
        for slot, had in (("08:00", "the 8:00 AM dose"), (None, "a dose at 8:00 AM")):
            for to, said in (("13:00", self.says(had, "1:00 PM")), ("08:00", "")):
                pid = made.simple(("08:00",))
                made.dose(pid, KEY, "2026-12-11T08:00", slot=slot)
                rid = of(pid)["lines"][0]["id"]
                self.assertEqual(self.after(ask("PATCH", pid, {"paused": True}, rid), "Paused: not on Today, and no reminders, until you resume it."), "")
                self.assertEqual(self.after(self.changed(pid, to)), "", "nothing on Today yet")
                self.assertEqual(self.after(ask("PATCH", pid, {"paused": False}, rid), back), said)
                self.assertEqual(self.after(ask("PATCH", pid, {"paused": False}, rid), back), "", "resumed already")
        pid = made.simple(())   # As needed, taken today, and then given times
        made.dose(pid, KEY, "2026-12-11T08:00", need=True)
        r = self.changed(pid, "13:00", asneeded=False)
        self.assertEqual((self.after(r), [(y["asneeded"], y["from"], y["until"]) for y in r.json()["lines"]]),
                         (self.says("a dose at 8:00 AM", "1:00 PM"), [(False, "2026-12-11", None), (True, "2026-12-01", "2026-12-10")]))

    def test_paused_and_resumed_in_words(self):
        """Reminders are spoken of only where the line has them."""
        off, need = made.simple(("08:00",)), made.simple(())
        ask("PATCH", off, {"on": False}, of(off)["lines"][0]["id"])
        for pid, paused, resumed in ((off, "Paused: not on Today until you resume it. Remind me is off.", "Resumed: its doses are on Today again. Remind me is off."),
                                     (need, "Paused: not on Today until you resume it.", "Resumed: it's on Today again.")):
            rid = of(pid)["lines"][0]["id"]
            got = ask("PATCH", pid, {"paused": True}, rid).json()
            self.assertEqual((got["done_said"], got["lines"][0]["state_said"]), (paused, paused))
            self.assertEqual(ask("PATCH", pid, {"paused": False}, rid).json()["done_said"], resumed)

    def test_resumed_where_today_has_none_of_it(self):
        """On Today only where that has it today, and reminding only where a reminder is still to come. (Dec 11 is a Friday, and it's noon.)"""
        on, off, need = "Resumed, and it reminds you.", "Resumed. Remind me is off.", "Resumed: it's on Today again."
        for how, said, at_ in (({"start": "2026-12-20"}, on, []), ({"days": ["mo"]}, on, []), ({"days": ["mo"], "on": False}, off, []), ({"since": "2027-01-03"}, on, []),
                               ({"until": "2026-12-11"}, "Resumed: its doses are on Today again.", ["08:00"]), ({"days": ["mo"], "until": "2026-12-12"}, "Resumed.", []),
                               ({"times": ("20:00",), "until": "2026-12-11"}, "Resumed: its doses are on Today again, and it reminds you.", ["20:00"]),
                               ({"until": "2026-12-12"}, "Resumed: its doses are on Today again, and it reminds you.", ["08:00"]),
                               ({"times": (), "start": "2026-12-20"}, "Resumed.", []), ({"times": (), "since": "2027-01-03"}, "Resumed.", []), ({"times": ()}, need, [])):
            with self.subTest(**how):
                self.alone()
                pid = made.simple(**{"times": ("08:00",), **how})
                rid = of(pid)["lines"][0]["id"]
                ask("PATCH", pid, {"paused": True}, rid)
                got = ask("PATCH", pid, {"paused": False}, rid).json()
                self.assertEqual((got["done_said"], [t["at"] for t in got["today"]]), (said, at_))
                self.assertEqual("reminds you" in said, bool(due("2027-02-01")))
                self.assertEqual(said == need, any(x["do_said"] for x in got["any_time"] if how.get("times") == ()))

    def test_only_the_dose_with_no_row_and_the_new_times(self):
        eight = "the 8:00 AM dose"
        for times, logged, to, *said in (
                (["08:00", "20:00"], ["08:00"], ["09:30", "21:00"], eight, "9:30 AM", "9:00 PM"),
                (["08:00", "20:00"], ["08:00"], ["09:30", "20:00"], eight, "9:30 AM"),
                (["08:00", "13:00", "20:00"], ["13:00"], ["09:00", "14:00", "21:00"], "the 1:00 PM dose", "9:00 AM", "2:00 PM", "9:00 PM"),
                (["08:00", "11:00", "20:00"], ["08:00", "11:00"], ["11:00", "09:30", "20:00"], eight, "9:30 AM"),
                (["08:00", "11:00"], ["08:00", "11:00"], ["21:00", "21:00"], "the 8:00 AM and 11:00 AM doses", "9:00 PM", "9:00 PM"),
                (["08:00", "08:00"], ["08:00", "08:00"], ["09:30"], "the 8:00 AM doses", "9:30 AM"),
                (["08:00", "09:30"], ["08:00", "09:30"], ["09:30", "09:30"], eight, "9:30 AM")):
            self.assertEqual(self.moved(times, logged, to)[0], self.says(*said), (times, logged, to))

    def test_early_late_and_across_midnight(self):
        """A dose is named by the time it was for, whenever it was taken; one logged for none, by when it was taken."""
        for times, taken, slot, to, *said in (
                (["08:00"], "11:00", "08:00", ["09:00"], "the 8:00 AM dose", "9:00 AM"), (["13:00", "20:00"], "11:50", "13:00", ["12:30", "20:00"], "the 1:00 PM dose", "12:30 PM"),
                (["00:30"], "00:30", "00:30", ["23:30"], "the 12:30 AM dose", "11:30 PM"), (["00:30"], "00:35", None, ["23:30"], "a dose at 12:35 AM", "11:30 PM"),
                (["08:00"], "08:10", None, ["13:00"], "a dose at 8:10 AM", "1:00 PM"),
                (["13:00", "20:00"], "11:50", None, ["13:00", "21:00"]), (["13:00", "20:00"], "11:50", None, ["12:30", "20:00"]),   # (in its row still)
                (["23:30"], "00:10", None, ["22:30"]), (["23:30"], "00:10", None, ["22:00"], "a dose at 12:10 AM", "10:00 PM"), (["23:30"], "00:10", None, ["08:00"], "a dose at 12:10 AM", "8:00 AM")):   # (yesterday's, and then no row's)
            pid = made.simple(times)
            made.dose(pid, KEY, f"2026-12-11T{taken}", slot=slot)
            self.assertEqual(self.move(pid, *to), self.says(*said) if said else "", (times, taken, slot, to))
        for day, hm, said in (("2026-03-08", "02:30", "the 2:30 AM dose"), ("2026-11-01", "01:30", "the 1:30 AM dose")):   # the nights the clocks change
            with now(f"{day}T12:00"):
                pid = made.simple((hm,), since="2026-01-01", start="2026-01-02")
                made.dose(pid, KEY, f"{day}T{hm}", slot=hm)
                self.assertEqual(self.move(pid, "13:00"), self.says(said, "1:00 PM"), day)

    def test_two_lines_and_a_dose_logged(self):
        def two(first, second, **kw):
            pid = made.simple((first,), **kw)
            line(pid, KEY, (second,), [ONE])
            return pid, [x["times"][0]["at"] for x in of(pid)["lines"]]
        pid, ats = two("08:00", "20:00")
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.assertEqual(self.move(pid, "21:00", i=ats.index("20:00")), "", "8:00 has its row")
        for i in (0, 1):
            pid, _ = two("08:00", "08:00")
            made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
            self.assertEqual(self.move(pid, "21:00", i=i), "", "it has the other's row")
        for day, said in (("2026-12-10", ""), ("2026-12-11", self.ONE_NEW)):   # a line that ended yesterday, its dose logged then, or today
            pid, ats = two("08:00", "20:00", until="2026-12-10")
            made.dose(pid, KEY, f"{day}T08:00", slot="08:00")
            self.assertEqual(self.move(pid, "21:00", i=ats.index("20:00")), said, day)

    def test_when_nothing_is_asked_again(self):
        """No such words while each dose logged keeps its row, or none is asked for at another time."""
        for why, *args in (("another dose moved", ["08:00", "20:00"], ["08:00"], ["08:00", "21:00"]), ("only another order", ["08:00", "20:00"], ["08:00"], ["20:00", "08:00"]),
                           ("another amount", ["08:00", "20:00"], ["08:00"], [("08:00", 2, "tablets"), "20:00"]), ("one added", ["08:00"], ["08:00"], ["08:00", "21:00"]),
                           ("one fewer", ["08:00", "20:00"], ["08:00"], ["20:00"]), ("none today", ["08:00"], ["08:00"], ["09:30"], ["mo"]), ("none logged", ["08:00"], [], ["09:30"]),
                           ("a skipped one", ["08:00"], ["08:00"], ["09:30"], DAILY, {"08:00": "skipped"})):
            self.assertEqual(self.moved(*args)[0], "", why)
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-10T08:00", slot="08:00")
        bring(pid, listed(med("Calmora 5 mg", "2026-01-01")))
        made.dose(pid, "calmora", "2026-12-11T08:00")
        self.assertEqual(self.move(pid, "09:30"), "", "yesterday's, and another's")

    def test_one_logged_for_no_time(self):
        """As "Log a dose" on the medication's page saves it: said at each move, by when it was taken."""
        pid = made.simple(("08:00",))
        with now("2026-12-11T08:10"):
            made.tap(pid, inside("GET", f"/api/profiles/{pid}/phone/medications/{phone_meds.ref(KEY)}").json()["log"]["dose"]["id"])
        self.assertEqual(made.logged(pid), [("2026-12-11T08:10", "taken", None)])
        for to, said in (("13:00", "1:00 PM"), ("21:00", "9:00 PM")):
            self.assertEqual(self.move(pid, to), self.says("a dose at 8:10 AM", said))
        self.assertEqual(self.move(pid, "08:30"), "", "it has a row")

    def test_a_dose_logged_and_then_a_new_line(self):
        """Said of a dose in no row then, by the time it was for, or was taken where it was for none."""
        for logged, times, *said in ((["08:00"], ["21:00"], "a dose at 8:00 AM", "9:00 PM"), (["06:00", "11:30"], ["21:00", "22:00"], "doses at 6:00 AM and 11:30 AM", "9:00 PM", "10:00 PM"),
                                     (["08:00"], ["08:00", "21:00"]), ([], ["21:00"])):
            pid = made.simple(None)
            for hm in logged:
                made.dose(pid, KEY, f"2026-12-11T{hm}")
            self.assertEqual(self.added(pid, *times), self.says(*said) if said else "", (logged, times))
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.assertEqual(self.added(pid, "20:00"), "", "it has its row")
        made.dose(pid, KEY, "2026-12-11T10:00")
        self.assertEqual(self.added(pid, "21:00"), self.says("a dose at 10:00 AM", "9:00 PM"), "the extra one alone")
        x = next(x for x in of(pid)["lines"] if x["times"][0]["at"] == "08:00")
        ask("DELETE", pid, rid=x["id"])   # and with 8:00's line gone, both
        self.assertEqual(self.added(pid, "22:00"), self.says("the 8:00 AM dose and a dose at 10:00 AM", "10:00 PM"))
        pid = self.moved(["08:00"], ["08:00"], ["09:30"])[1]
        made.dose(pid, KEY, "2026-12-11T09:30", "skipped", slot="09:30")
        self.assertEqual(self.added(pid, "21:00"), self.ONE_NEW, "one moved before")
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        ask("DELETE", pid, rid=of(pid)["lines"][0]["id"])
        self.assertEqual(self.added(pid, "13:00"), self.says("the 8:00 AM dose", "1:00 PM"), "a line removed and made anew")
        pid = made.simple(("23:30",))
        made.dose(pid, KEY, "2026-12-11T00:10")   # yesterday's 23:30, which has its row
        self.assertEqual(self.added(pid, "13:00"), "")
        made.dose(pid, KEY, "2026-12-11T08:00", "skipped")
        self.assertEqual(self.added(pid, "14:00"), "", "none taken")

    def test_a_dose_the_person_didnt_log(self):
        """One a file brought, or someone else's: said without "you", and so where one of several is."""
        def filed(pid, hm, slot=None):
            made.dose(pid, KEY, f"2026-12-11T{hm}", slot=slot, by="Grandma")
            with database() as db, dbm.transaction(db):
                db.execute("UPDATE med_doses SET created_by=NULL WHERE id=(SELECT max(id) FROM med_doses)")
        pid = made.simple(None)
        filed(pid, "08:00")
        self.assertEqual(ask("POST", pid, {**of(pid)["new"], "times": at("21:00")}).json()["done_said"].replace("\u00a0", " "),
                         "Schedule saved. A dose at 8:00 AM was logged today, and Today now also has one at 9:00 PM. If" + self.ONE_NEW.partition(" If")[2])
        pid = made.simple(("08:00", "11:00"))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        filed(pid, "11:00", "11:00")
        self.assertEqual(self.move(pid, "09:30", "12:30"), self.BOTH_SOME.replace("You logged the 8:00 AM and 11:00 AM doses today", "The 8:00 AM and 11:00 AM doses were logged today")
                         .replace("doses you logged already", "doses that were logged already"))

    def test_24_times_a_day(self):
        pid = made.simple(None)
        new, hours = of(pid)["new"], [f"{h:02d}:30" for h in range(24)]
        self.refused(ask("POST", pid, {**new, "times": at(*hours, "08:00")}), 400, "At most 24 times a day.", "times")
        r = ask("POST", pid, {**new, "times": at(*reversed(hours))})
        self.assertEqual((r.status_code, [t["at"] for t in r.json()["today"]], [t["at"] for t in r.json()["lines"][0]["times"]]), (201, hours, hours))

    def test_the_phones_zone(self):
        """A line set or changed on the phone holds the phone's own; one it can't name, none."""
        pid = made.simple(("08:00",), tz="Asia/Tokyo")
        x = of(pid)["lines"][0]
        got = ask("PUT", pid, x, x["id"]).json()["lines"][0]
        self.assertEqual((stored(pid)[0]["tz"], got["said"]), (made.NY, "1 tablet at 8:00\u00a0AM every day, from Dec 1, 2026, no end date"))
        with database() as db:
            b = phone_meds._Book(db, pid, mode.person_id())
        for name in (":/etc/localtime", "Nowhere/Atall"):
            b.zone_name = name
            self.assertEqual(phone_meds._zone(b), "")

    def test_a_zone_not_known_is_none(self):
        """As the app runs it: no zone in the settings, TZ where the phone's has a name, none where it hasn't. A line with none
        goes by the phone's clock on Today, in the log and in the reminders."""
        was = os.environ.get("TZ")

        def phone_in(zone):
            os.environ.pop("TZ", None)
            if zone:
                os.environ["TZ"] = zone
            time.tzset()
        self.addCleanup(phone_in, was)
        made.settle("")
        for zone in ("Asia/Tokyo", None):
            phone_in(zone)
            pid = made.simple(None)
            r = ask("POST", pid, {**of(pid)["new"], "times": at("08:00"), "on": True})
            self.assertEqual((r.status_code, stored(pid)[0]["tz"]), (201, zone or ""))
            x = r.json()["lines"][0]
            self.assertEqual(ask("PUT", pid, x, x["id"]).status_code, 200)
            self.assertEqual(stored(pid)[0]["tz"], zone or "")
        phone_in("Europe/Berlin")   # the line with none, wherever it's carried
        with database() as db:
            db.execute("DELETE FROM profiles WHERE id<>?", (pid,))
        with now("2026-12-12T08:30", "Europe/Berlin"):
            got = meds_of(pid)
            self.assertEqual([(t["at"], t["state"]) for t in got["today"]], [("08:00", None)])
            self.assertEqual(due("2026-12-14"), ["2026-12-13T07:00:00Z"])
            r = made.tap(pid, got["today"][0]["id"], seen=[])
            self.assertEqual((r.status_code, made.logged(pid)), (201, [("2026-12-12T08:00", "taken", "08:00")]))

    def test_a_switch_that_brings_no_doses(self):
        """A line of a medication stopped, or not listed, or that has ended: what's saved is said, and that it gives none."""
        none, over = " It gives no doses while this medication isn't current.", " It gives no doses, as it has ended."
        said = ({"paused": True}, "Paused."), ({"paused": False}, "Resumed."), ({"on": True}, "Remind me on."), ({"on": False}, "Remind me off.")
        for case, end in (("stopped", none), ("unlisted", none), ("over", over)):
            pid = made.simple(("08:00",), until="2026-12-05" if case == "over" else None)
            with database() as db:
                if case == "stopped":
                    medications.mark_stopped(db, pid, phone.session(db), KEY, "2026-12-10")
                elif case == "unlisted":
                    iid, = db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchone()
                    history.undo(db, pid, iid, phone.session(db))
            for body, words in said:
                got = ask("PATCH", pid, body, stored(pid)[0]["id"]).json()
                self.assertEqual((got["done_said"], got["today"], [got["lines"][0][k] for k in body]), (words + end, [], list(body.values())), case)

    def test_one_strength_stopped_and_turned_on_again(self):
        """Its line ended with that strength, the other current still: it stays off until it's saved again, or turned on, and then
        runs from today, the days between giving nothing."""
        for how in ("saved", "turned on"):
            with self.subTest(how):
                self.setUp()
                pid = made.profile()
                bring(pid, listed(med("Fictionamide 10 mg tablet", "2026-01-01"), med("Fictionamide 20 mg tablet", "2026-03-01")))
                line(pid, KEY, ["20:00"])
                bring(pid, listed(med("Fictionamide 20 mg tablet", "2026-03-01", status="Stopped", end="2026-12-08")))
                x, = of(pid)["lines"]
                self.assertEqual((x["state"], x["can"], meds_of(pid)["today"], due("2026-12-14")), ("ended", ["edit", "remove"], [], []))
                got = ask("PUT", pid, x, x["id"]) if how == "saved" else ask("PATCH", pid, {"paused": False}, x["id"])
                self.assertEqual(got.status_code, 200, got.body)
                self.assertEqual([y["state"] for y in got.json()["lines"]], ["remind"])
                self.assertEqual(([r["at"] for r in got.json()["today"]], due("2026-12-14")), (["20:00"], ["2026-12-12T01:00:00Z", "2026-12-13T01:00:00Z"]))
                self.assertEqual(stored(pid)[0]["resumed"], [["2026-12-08", "2026-12-11"]])

    def test_a_medication_not_started(self):
        pid = made.profile()
        bring(pid, listed(med("Laterol inhaler", "2027-01-03", "2 puffs")))
        new = of(pid, "laterol")["new"]
        got = ask("POST", pid, {**new, "on": True}, key="laterol").json()
        self.assertEqual((new["from"], got["today"], due("2027-01-04")), ("2027-01-03", [], ["2027-01-03T13:00:00Z"]))

    def test_one_stopped_or_not_listed(self):
        """No new line; what's there is listed, and gives nothing."""
        only_current = "A schedule is for a medication the records list as current. Pick one from this profile's medications."
        pid = made.simple(("08:00",))
        new = of(pid)["new"]
        with database() as db:
            medications.mark_stopped(db, pid, phone.session(db), KEY, "2026-12-10")
        self.assertIsNone(of(pid)["new"])
        self.refused(ask("POST", pid, new), 400, only_current)
        pid = made.simple(("08:00",))
        ask("PATCH", pid, {"paused": True}, of(pid)["lines"][0]["id"])
        ask("PATCH", pid, {"paused": False}, of(pid)["lines"][0]["id"])
        with database() as db:   # its import undone
            iid, = db.execute("SELECT id FROM imports WHERE profile_id=?", (pid,)).fetchone()
            history.undo(db, pid, iid, phone.session(db))
        got = of(pid)
        x, = got["lines"]
        self.assertEqual((got["new"], x["state"], x["state_said"], x["can"]), (None, "unlisted", phone_schedule.GONE, ["remove"]))
        self.assertEqual((due(), meds_of(pid)["today"]), ([], []))
        self.refused(ask("POST", pid, new), 400, only_current)
        self.refused(ask("PUT", pid, x, x["id"]), 400, only_current)
        r = ask("DELETE", pid, rid=x["id"])
        self.assertEqual((r.status_code, r.json()["lines"], r.json()["done_said"]), (200, [], "Removed from the schedule."))
        self.refused(ask("DELETE", pid, rid=x["id"]), 404, "No such medication.")
        self.refused(inside("GET", path(pid)), 404, "No such medication.")


class MovedBack(Case):
    """A line whose days before a change are another's, changed again with its From moved back: those days stay as they were."""
    BEFORE = " It counts from {}: the days before stay as they were."
    FIRST = " To start earlier, first change the until date of the line that ends {}."
    BOTH = " It counts from tomorrow: today's dose is already logged, and the days before stay as they were."

    def days(self, pid):
        """{day: the times it gives} over the days from November to the day after tomorrow, of all its lines."""
        lines = stored(pid)
        days = [date(2026, 11, 1) + timedelta(n) for n in range(43)]
        return {d.isoformat(): [t for t, _ in med_log.scheduled(lines, d)] for d in days}

    def test_from_moved_back(self):
        """To today, to a month ago, to before its first day; today's dose logged or not; whatever else was changed between."""
        between = {"nothing": {}, "until": {"until": "2026-12-31"}, "days": {"days": ["fr", "sa", "su"]}, "amounts": {"times": at(("20:00", 2, "tablets"))}, "pause": None}
        for logged in (True, False):
            for what, more in between.items():
                for back in ("2026-12-11", "2026-11-11", "2026-10-01"):
                    with self.subTest(logged=logged, between=what, back=back):
                        self.alone()
                        pid = made.simple(("08:00",))
                        if logged:
                            made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
                        rid = of(pid)["lines"][0]["id"]
                        change = lambda **k: ask("PUT", pid, {**next(x for x in of(pid)["lines"] if x["id"] == rid), **k}, rid)   # noqa: E731
                        self.assertEqual(change(times=at("20:00")).status_code, 200)
                        if more is None:
                            self.assertEqual(ask("PATCH", pid, {"paused": True}, rid).status_code, 200)
                        elif more:
                            self.assertEqual(change(**more).status_code, 200)
                        before, week = self.days(pid), meds_of(pid)["week_said"]
                        got = change(**{"times": at("21:00"), "from": back}).json()
                        if more is None:
                            self.assertEqual(ask("PATCH", pid, {"paused": False}, rid).status_code, 200)
                        first = "2026-12-12" if logged else "2026-12-11"
                        self.assertEqual([x["from"] for x in got["lines"] if x["id"] == rid], [first])
                        after = self.days(pid)
                        self.assertEqual({d: t for d, t in after.items() if d < first}, {d: t for d, t in before.items() if d < first})
                        self.assertTrue(all(len(t) < 2 for t in after.values()), after)
                        self.assertEqual(due("2026-12-12T05:00"), [] if logged else ["2026-12-12T02:00:00Z"], "one for today's dose, or none")
                        if logged:
                            self.assertEqual(meds_of(pid)["week_said"], week)
                        self.assertEqual(got["done_said"].replace("\u00a0", " "), "Schedule saved." + (
                            (self.TOMORROW if back == "2026-12-11" else self.BOTH + self.FIRST.format("Dec 11, 2026")) if logged
                            else "" if back == first else self.BEFORE.format("today") + self.FIRST.format("Dec 10, 2026")))

    TOMORROW = " It counts from tomorrow: today's dose is already logged."

    def test_only_its_from(self):
        """Nothing else changed: it stays where it was; and sent again, its answer lost, it's answered as saved."""
        pid = made.simple(("08:00",))
        with now("2026-12-05T12:00"):
            self.assertEqual(ask("PUT", pid, {**of(pid)["lines"][0], "times": at("20:00")}, of(pid)["lines"][0]["id"]).status_code, 200)
        x, before = of(pid)["lines"][0], self.days(pid)
        self.assertEqual(x["from"], "2026-12-05")
        for lost in (False, True, True):
            r = ask("PUT", pid, {**x, "from": "2026-12-01"}, x["id"])
            self.assertEqual((r.status_code, r.json()["done_said"].replace("\u00a0", " ")), (200, "Schedule saved." + self.BEFORE.format("Dec 5, 2026") + self.FIRST.format("Dec 4, 2026")), lost)
            self.assertEqual(self.days(pid), before)

    def test_changed_on_another_day_too(self):
        """Each part of its days is kept once, however many changes there were."""
        pid = made.simple(("08:00",))
        rid = of(pid)["lines"][0]["id"]
        for day, hm, back in (("2026-12-04", "09:00", "2026-12-04"), ("2026-12-07", "10:00", "2026-12-01"), ("2026-12-11", "11:00", "2026-11-01")):
            with now(day + "T12:00"):
                self.assertEqual(ask("PUT", pid, {**next(x for x in of(pid)["lines"] if x["id"] == rid), "times": at(hm), "from": back}, rid).status_code, 200)
        self.assertEqual([(x["times"][0], x["from"], x["until"]) for x in sorted(stored(pid), key=lambda x: x["from"])],
                         [("08:00", "2026-12-01", "2026-12-03"), ("09:00", "2026-12-04", "2026-12-06"), ("10:00", "2026-12-07", "2026-12-10"), ("11:00", "2026-12-11", None)])

    def test_moved_on_and_then_back(self):
        """With days between that nothing is given on: back to where its days begin, not further."""
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        rid = of(pid)["lines"][0]["id"]
        for sent in ({"times": at("20:00")}, {"from": "2026-12-20"}, {"from": "2026-12-01"}):
            r = ask("PUT", pid, {**next(x for x in of(pid)["lines"] if x["id"] == rid), **sent}, rid)
            self.assertEqual(r.status_code, 200, r.body)
        self.assertEqual([x["from"] for x in stored(pid)], ["2026-12-12", "2026-12-01"])
        self.assertEqual(r.json()["done_said"], "Schedule saved." + self.BOTH + self.FIRST.format("Dec 11, 2026"))

    def test_the_line_that_stands_in_the_way(self):
        """The one named is the one that ends the day before as it's saved, where the change itself made one too; and once its until
        is earlier, the line can begin earlier."""
        pid = made.simple(("08:00",))
        rid = of(pid)["lines"][0]["id"]
        line_ = lambda: next(x for x in of(pid)["lines"] if x["id"] == rid)   # noqa: E731
        with now("2026-12-05T12:00"):
            ask("PUT", pid, {**line_(), "times": at("20:00")}, rid)
        r = ask("PUT", pid, {**line_(), "times": at("21:00"), "from": "2026-12-01"}, rid)
        self.assertEqual(r.json()["done_said"], "Schedule saved." + self.BEFORE.format("today") + self.FIRST.format("Dec 10, 2026"))
        old = next(x for x in of(pid)["lines"] if x["until"] == "2026-12-10")
        self.assertEqual(ask("PUT", pid, {**old, "until": "2026-12-08"}, old["id"]).json()["done_said"], "Schedule saved.")
        self.assertEqual(ask("PUT", pid, {**line_(), "from": "2026-12-09"}, rid).json()["done_said"], "Schedule saved.")
        self.assertEqual(line_()["from"], "2026-12-09")

    def test_two_that_now_give_doses_on_the_same_days(self):
        """The line with the days before given a later until, or none: saved, and said; not again for a change that adds no such day."""
        def two(times=("20:00",), **more):
            pid = made.simple(("08:00",))
            x = of(pid)["lines"][0]
            self.assertEqual(ask("PUT", pid, {**x, "times": at(*times), **more}, x["id"]).status_code, 200)
            return (pid, *of(pid)["lines"])
        said = lambda r: r.json()["done_said"].replace("\u00a0", " ").removeprefix("Schedule saved.")   # noqa: E731
        for until, says in ((None, " From today, this line and the one at 8:00 PM both give doses."), ("2026-12-11", " Today, this line and the one at 8:00 PM both give doses."),
                            ("2026-12-15", " From today to Dec 15, 2026, this line and the one at 8:00 PM both give doses."), ("2026-12-09", "")):
            pid, new, old = two()
            with self.subTest(until):
                self.assertEqual(said(ask("PUT", pid, {**old, "until": until}, old["id"])), says)
        pid, new, old = two()
        ask("PUT", pid, {**old, "until": "2026-12-20"}, old["id"])
        old = next(x for x in of(pid)["lines"] if x["id"] == old["id"])
        self.assertEqual(said(ask("PUT", pid, {**old, "until": "2026-12-18"}, old["id"])), "")
        old = next(x for x in of(pid)["lines"] if x["id"] == old["id"])
        self.assertEqual(said(ask("PUT", pid, {**old, "until": None}, old["id"])), " From today, this line and the one at 8:00 PM both give doses.")
        pid, new, old = two(days=["mo"])   # (Dec 11 is a Friday)
        self.assertEqual(said(ask("PUT", pid, {**old, "until": "2026-12-13"}, old["id"])), "", "none of its days")
        self.assertEqual(said(ask("PUT", pid, {**old, "was": of(pid)["lines"][1]["was"], "until": None}, old["id"])), " From Dec 14, 2026, this line and the one at 8:00 PM both give doses.")
        pid, new, old = two(asneeded=True, times=())
        self.assertEqual(said(ask("PUT", pid, {**old, "until": None}, old["id"])), "", "As needed gives none")

    def test_not_beside_one_thats_paused(self):
        pid = made.simple(("08:00",))
        x = of(pid)["lines"][0]
        ask("PUT", pid, {**x, "times": at("20:00")}, x["id"])
        ask("PATCH", pid, {"paused": True}, x["id"])
        old = of(pid)["lines"][1]
        self.assertEqual(ask("PUT", pid, {**old, "until": None}, old["id"]).json()["done_said"], "Schedule saved.")

    def test_beside_several(self):
        pid = made.simple(("08:00",))
        rid = of(pid)["lines"][0]["id"]
        for day, hm in (("2026-12-04", "09:00"), ("2026-12-07", "10:00")):
            with now(day + "T12:00"):
                ask("PUT", pid, {**next(x for x in of(pid)["lines"] if x["id"] == rid), "times": at(hm)}, rid)
        first = next(x for x in of(pid)["lines"] if x["from"] == "2026-12-01")
        self.assertEqual(ask("PUT", pid, {**first, "until": None}, first["id"]).json()["done_said"].replace("\u00a0", " "),
                         "Schedule saved. From Dec 4, 2026, this line and the ones at 9:00 AM and 10:00 AM give doses on the same days.")

    def test_two_set_apart(self):
        """Lines that always gave doses side by side aren't said to, whatever is changed of them."""
        pid = made.simple(("08:00",))
        line(pid, KEY, ["20:00"], [ONE], start="2026-11-01")
        x = of(pid)["lines"][0]
        self.assertEqual(ask("PUT", pid, {**x, "times": at("09:00")}, x["id"]).json()["done_said"], "Schedule saved.")

    def test_days_before_that_end_on_no_day(self):
        """As an imported file may have it: the line begins on the first real day after."""
        pid = made.simple(("08:00",), start="2026-01-01", until="2026-02-28")
        rid = line(pid, KEY, ["20:00"], [ONE], start="2026-03-01")
        with database() as db, dbm.transaction(db):
            old = next(x["id"] for x in med_reminders.listing(db, pid) if x["id"] != rid)
            med_reminders.change(db, pid, old, phone.session(db), {**med_reminders.body(db, pid, old), "until": "2026-02-30"})
        x = next(x for x in of(pid)["lines"] if x["id"] == rid)
        r = ask("PUT", pid, {**x, "from": "2026-01-01"}, rid)
        self.assertEqual((r.status_code, [x["from"] for x in stored(pid) if x["id"] == rid]), (200, ["2026-03-01"]))

    def test_beside_one_that_ends_on_the_last_day_there_is(self):
        """9999-12-31, some systems' way of writing "none", as an export may have it: a change beside it is saved and answered so,
        also sent again, and its until can be cleared."""
        pid = made.simple(("08:00",))
        far = line(pid, KEY, ["20:00"], [ONE])
        with database() as db, dbm.transaction(db):
            med_reminders.change(db, pid, far, phone.session(db), {**med_reminders.body(db, pid, far), "until": "9999-12-31"})
            db.execute("UPDATE med_reminders SET created=created-86400 WHERE id=?", (far,))   # set another day than the other
        x = next(x for x in of(pid)["lines"] if x["id"] != far)
        for _ in range(2):
            r = ask("PUT", pid, {**x, "times": at("09:00")}, x["id"])
            self.assertEqual((r.status_code, [t["at"] for y in r.json().get("lines", ()) if y["id"] == x["id"] for t in y["times"]]), (200, ["09:00"]), r.body)
        y = next(y for y in of(pid)["lines"] if y["id"] == far)
        self.assertEqual(ask("PUT", pid, {**y, "until": None}, far).status_code, 200)
        self.assertEqual([y["until"] for y in stored(pid) if y["id"] == far], [None])

    def test_a_start_and_an_end_that_mean_none(self):
        """A start in the year 1 and an end in 9999, as a file may have them: the form gets none, and sent back as it came, with other times too, the line is saved."""
        pid = made.simple(("08:00",))
        rid = of(pid)["lines"][0]["id"]
        with database() as db, dbm.transaction(db):
            med_reminders.change(db, pid, rid, phone.session(db), {**med_reminders.body(db, pid, rid), "from": "0001-01-01", "until": "9999-12-31"})
        x = of(pid)["lines"][0]
        self.assertEqual((x["from"], x["until"], x["said"].replace("\u00a0", " ")), (None, None, "1 tablet at 8:00 AM every day, no end date"))
        for none in (None, ""):
            r = ask("PUT", pid, {**x, "from": none, "on": False, "was": of(pid)["lines"][0]["was"]}, rid)
            self.assertEqual((r.status_code, r.json().get("done_said"), [(y["from"], y["until"]) for y in stored(pid)]), (200, "Schedule saved.", [("0001-01-01", None)]), r.body)
        r = ask("PUT", pid, {**r.json()["lines"][0], "times": at("09:30")}, rid)
        self.assertEqual((r.status_code, sorted((y["from"], y["until"]) for y in stored(pid))), (200, [("0001-01-01", "2026-12-10"), ("2026-12-11", None)]), r.body)
        now_, before = r.json()["lines"]
        self.assertEqual((now_["from"], before["from"], before["until"]), ("2026-12-11", None, "2026-12-10"))
        self.refused(ask("PUT", pid, {**now_, "from": None}, rid), 400, "Pick the date it starts from.", "from")
        self.refused(ask("POST", pid, {**now_, "from": None}), 400, "Pick the date it starts from.", "from")

    def test_one_with_no_start_sent_again(self):
        """Its answer lost, it's answered as saved, today and later; changed meanwhile, it's the lines as they are, as for any other line."""
        pid = made.simple(("08:00",))
        rid = of(pid)["lines"][0]["id"]
        with database() as db, dbm.transaction(db):
            med_reminders.change(db, pid, rid, phone.session(db), {**med_reminders.body(db, pid, rid), "from": "0001-01-01"})
        sent = {**of(pid)["lines"][0], "times": at("09:30")}
        self.assertIsNone(sent["from"])
        first = ask("PUT", pid, sent, rid)
        for none in (None, ""):
            r = ask("PUT", pid, {**sent, "from": none}, rid)
            self.assertEqual((r.status_code, r.json()["done_said"], r.json()["lines"]), (200, "Schedule saved.", first.json()["lines"]))
        with mock.patch.object(phone_schedule, "_last", None):   # weakened: the app closed and opened between
            self.assertEqual(ask("PUT", pid, sent, rid).json()["done_said"], "Schedule saved.")
        self.refused(ask("PUT", pid, {**sent, "days": ["mo"]}, rid), 409, phone_schedule.CHANGED)
        self.refused(ask("PUT", pid, {**sent, "was": of(pid)["lines"][0]["was"]}, rid), 400, "Pick the date it starts from.", "from")
        self.assertEqual(ask("PUT", pid, {**of(pid)["lines"][0], "times": at("10:00")}, rid).status_code, 200)
        r = ask("PUT", pid, sent, rid)
        self.refused(r, 409, phone_schedule.CHANGED)
        self.assertEqual(r.json()["lines"], of(pid)["lines"])
        self.assertEqual(len(stored(pid)), 2)

    def test_two_with_an_end_that_means_none(self):
        """Neither has an end: none is said."""
        pid = made.simple(("08:00",))
        x = of(pid)["lines"][0]
        ask("PUT", pid, {**x, "times": at("20:00")}, x["id"])
        new, old = of(pid)["lines"]
        with database() as db, dbm.transaction(db):
            med_reminders.change(db, pid, new["id"], phone.session(db), {**med_reminders.body(db, pid, new["id"]), "until": "9999-12-31"})
        self.assertEqual(ask("PUT", pid, {**old, "until": None}, old["id"]).json()["done_said"].replace("\u00a0", " "), "Schedule saved. From today, this line and the one at 8:00 PM both give doses.")

    def test_no_days_left(self):
        """Its until on the days before too: refused at that field, with nothing changed."""
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.assertEqual(ask("PUT", pid, {**of(pid)["lines"][0], "times": at("20:00")}, of(pid)["lines"][0]["id"]).status_code, 200)
        x, before = of(pid)["lines"][0], stored(pid)
        r = ask("PUT", pid, {**x, "from": "2026-12-01", "until": "2026-12-10"}, x["id"])
        self.assertEqual((r.status_code, r.json()["field"], r.json()["detail"].replace("\u00a0", " ")),
                         (400, "until", "The days before Dec 12, 2026 stay as they were, so it can't end before then. Pick a later until date, or remove it."))
        self.assertEqual(stored(pid), before)

    def test_the_days_before_changed_themselves(self):
        """On the line that has them; and that line gone, the days are free."""
        pid = made.simple(("08:00",))
        self.assertEqual(ask("PUT", pid, {**of(pid)["lines"][0], "times": at("20:00")}, of(pid)["lines"][0]["id"]).status_code, 200)
        new, old = of(pid)["lines"]
        self.assertIn("edit", old["can"])
        self.assertEqual(ask("PUT", pid, {**old, "times": at("07:00"), "from": "2026-11-20"}, old["id"]).status_code, 200)
        self.assertEqual([(x["times"], x["from"], x["until"]) for x in stored(pid)], [(["20:00"], "2026-12-11", None), (["07:00"], "2026-11-20", "2026-12-10")])
        self.assertEqual(ask("DELETE", pid, rid=old["id"]).status_code, 200)
        self.assertEqual(ask("PUT", pid, {**new, "from": "2026-12-01"}, new["id"]).json()["done_said"], "Schedule saved.")
        self.assertEqual([x["from"] for x in stored(pid)], ["2026-12-01"])

    def test_a_dose_on_a_line_that_ends_today(self):
        """A new line beside it asks for that dose again as far as can be told, so it's said."""
        pid = made.simple(("08:00",))
        made.dose(pid, KEY, "2026-12-11T08:00", slot="08:00")
        self.assertEqual(ask("PUT", pid, {**of(pid)["lines"][0], "times": at("20:00")}, of(pid)["lines"][0]["id"]).status_code, 200)
        r = ask("POST", pid, {**of(pid)["new"], "times": at("21:00")})
        self.assertEqual(r.status_code, 201)
        self.assertIn("You logged the 8:00 AM dose today, and Today now also has one at 9:00 PM.", r.json()["done_said"].replace("\u00a0", " "))

    def test_any_walk(self):
        """Changes with From put anywhere, doses logged, pauses, days, amounts and untils: a dose taken today is never asked for again
        unsaid, no day before today changes, and none has two of what was one line."""
        for seed in range(25):
            rnd, pid = random.Random(seed), made.simple(("08:00",))
            rid, steps = of(pid)["lines"][0]["id"], []
            for hour in range(9, 17):
                with self.subTest(seed=seed, steps=steps), now(f"2026-12-11T{hour:02}:00"):
                    x = next(x for x in of(pid)["lines"] if x["id"] == rid)
                    was, open_ = self.days(pid), [t for t in meds_of(pid)["today"] if t["state"] is None]
                    taken = any(t["state"] in ("taken", "late") for t in meds_of(pid)["today"])
                    do = rnd.choice(("change", "change", "change", "log", "pause"))
                    steps.append(do)
                    if do == "log" and open_ and not taken:
                        made.dose(pid, KEY, f"2026-12-11T{hour:02}:00", slot=open_[0]["at"])
                    elif do == "pause":
                        ask("PATCH", pid, {"paused": not x["paused"]}, rid)
                    elif do == "change":
                        sent = {"times": at((f"{rnd.randrange(24):02}:{rnd.choice(('00', '30'))}", rnd.choice((1, 2)), "tablets")),
                                "from": rnd.choice((x["from"], "2026-12-11", "2026-12-10", "2026-11-11", "2026-10-01", "2026-12-13")),
                                "until": rnd.choice((None, None, "2026-12-30")), "days": rnd.choice((DAILY, DAILY, ["fr", "sa"]))}
                        steps[-1] = sent
                        r = ask("PUT", pid, {**x, **sent}, rid)
                        self.assertEqual(r.status_code, 200, r.body)
                        if taken and not x["paused"]:
                            now_open = [t for t in r.json()["today"] if t["state"] is None]
                            self.assertTrue(len(now_open) <= len(open_) or " You logged " in r.json()["done_said"], (now_open, r.json()["done_said"]))
                        if any(len(t) > 1 for t in was.values()):
                            break
                    self.assertTrue(all(len(t) < 2 for t in self.days(pid).values()), self.days(pid))


class Amounts(Case):
    def test_kept_and_said_as_typed(self):
        """An amount with up to 6 decimals is the one the schedule, today's row and the logged dose, typed or a watch's, say."""
        for typed, n, words in (("0.00025", 0.00025, "0.00025 mg"), ("0.000025", 0.000025, "0.000025 mg"), ("1234.567891", 1234.567891, "1234.567891 mg"), ("99999.123456", 99999.123456, "99999.123456 mg"),
                                ("2", 2, "2 mg"), ("0,5", 0.5, "0.5 mg"), ("0.250000", 0.25, "0.25 mg")):
            with self.subTest(typed):
                pid = made.simple(None)
                r = ask("POST", pid, {**of(pid)["new"], "times": at(("08:00", typed, "mg"))}).json()["lines"][0]
                self.assertEqual((r["times"][0]["amount"], r["said"].split(" at ")[0]), (n, words))
                (row,) = meds_of(pid)["today"]
                self.assertIn(words, json.dumps(row))
                self.assertEqual(made.tap(pid, row["id"]).status_code, 201)
                with made.database() as db:
                    (d,) = med_log.listing(db, pid)
                    self.assertEqual((d["amount"], med_reminders.said(d)), (n, words))
                watch = {"med_doses": [["2026-12-01T08:00:00-05:00", "Fictipril", "taken", n, "mg"]]}
                self.assertEqual(med_log.phone_doses(watch)[0]["dose"], words)
        with mock.patch.object(config, "PHONE", False):   # weakened: config.PHONE is the switch under test, read at call time
            self.assertEqual((med_reminders.amount({"amount": 0.00025})["amount"], med_reminders.said({"amount": 1234.5678, "unit": "mg"})), (0.00025, "1234.5678 mg"))


class Refused(Case):
    def test_the_engines_own(self):
        """What the page's form can't send, or leaves to the server: refused in the engine's words, and nothing sent is said."""
        pid = made.simple(None)
        new = of(pid)["new"]
        whole = "Give each time as HH:MM, on a 24-hour clock."
        for body, said, field in (({"times": at("8:00")}, whole, "times"), ({"times": at("24:00")}, whole, "times"), ({"times": at("08:00\n")}, whole, "times"), ({"times": at("0\u0668:00")}, whole, "times"),
                                  ({"times": ["zebra"]}, whole, "times"), ({"times": [{"at": 800}]}, whole, "times"), ({"times": "zebra"}, "Give at least one time of day.", "times"),
                                  ({"times": at("07:00", ("08:00", 100001, ""))}, "Amount at time 2 is too big. Give an amount of 100,000 or less.", "amount"),
                                  ({"times": at(("08:00", 10 ** 400, ""))}, "Amount at time 1 is too big. Give an amount of 100,000 or less.", "amount"),
                                  ({"times": at("07:00", ("08:00", "0.0000001", ""))}, "Amount at time 2 has more decimals than are kept (6).", "amount"),
                                  ({"times": at(("08:00", "0,1234567", ""))}, "Amount at time 1 has more decimals than are kept (6).", "amount"),
                                  ({"asneeded": True, "usual": {"amount": 0.0000004}}, "The usual amount has more decimals than are kept (6).", "amount"), ({"times": at(("08:00", True, ""))}, "Amount at time 1 isn't a number above 0.", "amount"),
                                  ({"times": at(("08:00", ["zebra"], ""))}, "Amount at time 1 isn't a number above 0.", "amount"), ({"times": at(("08:00", 1, 7))}, "Give the unit as words: tablets, ml.", "amount"),
                                  ({"times": at(("08:00", 1, "zebra" * 9))}, "The unit is too long (at most 40 characters).", "amount"),
                                  ({"asneeded": True, "usual": {"amount": 100001}}, "The usual amount is too big. Give an amount of 100,000 or less.", "amount"),
                                  ({"days": ["zebra"]}, "Pick at least one day of the week.", "days"), ({"days": "mo"}, "Pick at least one day of the week.", "days"), ({"days": [["mo"]]}, "Pick at least one day of the week.", "days"),
                                  ({"from": "2026-02-30"}, "The from date doesn't exist.", "from"), ({"from": "0001-01-01"}, None, "from"), ({"from": "2026-12-1\u0661"}, "Pick the date it starts from.", "from"),
                                  ({"from": "2026-12-11\n"}, "Pick the date it starts from.", "from"), ({"until": "zebra"}, "Give the until date as YYYY-MM-DD.", "until"), ({"until": "9999-12-31"}, None, "until"),
                                  *(({"until": v}, "Give the until date as YYYY-MM-DD.", "until") for v in (0, False, [], {}, 7)),
                                  ({"until": "2026-12-10"}, "The until date is before the from date.", "until"),
                                  ({"on": "zebra"}, "Send As needed and Remind me as true or false.", None), ({"asneeded": 1}, "Send As needed and Remind me as true or false.", None)):
            r = ask("POST", pid, {**new, **body})
            self.refused(r, 400, said or r.json()["detail"], field)
            self.assertNotIn("zebra", r.body.decode())
        self.assertEqual(stored(pid), [])
        r = ask("POST", pid, {**new, "until": "", "times": at(("08:00", 100000, ""), ("09:00", "0.0001", ""))})
        self.assertEqual((r.status_code, r.json()["lines"][0]["until"], [t["amount"] for t in r.json()["lines"][0]["times"]]), (201, None, [100000, 0.0001]))
        ask("DELETE", pid, rid=r.json()["lines"][0]["id"])
        self.refused(ask("POST", pid, {}), 400, "Give at least one time of day.", "times")
        self.assertEqual(ask("POST", pid, {**new, "times": [{"at": "08:00", "unit": "\ud800"}]}).status_code, 400)
        self.assertEqual(stored(pid), [])

    def test_a_switch(self):
        pid = made.simple(("08:00",))
        x = of(pid)["lines"][0]
        for body in ({}, {"on": "zebra"}, {"paused": 1}, {"on": True, "paused": "zebra"}):
            self.refused(ask("PATCH", pid, body, x["id"]), 400, "Say on or paused.")
        self.assertEqual(of(pid)["lines"][0], x)

    def test_another_medications_line(self):
        """A line is found only by its own medication and profile."""
        pid, other = made.simple(("08:00",)), made.simple(("09:00",))
        bring(pid, listed(med("Calmora 5 mg", "2026-01-01")))
        x, theirs = of(pid)["lines"][0], of(other)["lines"][0]
        for key, rid in (("calmora", x["id"]), (KEY, theirs["id"]), (KEY, 0), (KEY, -1)):
            for method, body in (("PUT", x), ("PATCH", {"on": False}), ("DELETE", None)):
                r = ask(method, pid, body, rid, key)
                self.refused(r, 404, "No such reminder.")
                self.assertEqual(r.json()["lines"], of(pid, key)["lines"])
        self.assertEqual([ask(m, pid, b, "9" * 40).status_code for m, b in (("PUT", x), ("PATCH", {"on": False}), ("DELETE", None))], [404] * 3)
        self.refused(ask("POST", pid, x, key="nosuch"), 404, "No such medication.")
        self.assertEqual((of(pid)["lines"], of(other)["lines"], acts(pid), acts(other)), ([x], [theirs], [], []))

    def test_who_may(self):
        pid, other = made.simple(("08:00",)), made.simple(("08:00",))
        x = of(pid)["lines"][0]
        calls = lambda p: (("GET", path(p), None), ("POST", path(p), x), ("PUT", path(p, rid=x["id"]), x), ("PATCH", path(p, rid=x["id"]), {"on": False}), ("DELETE", path(p, rid=x["id"]), None))   # noqa: E731
        with database() as db:
            db.execute("DELETE FROM memberships WHERE profile_id=?", (other,))
            db.execute("UPDATE memberships SET role='viewer' WHERE profile_id=?", (pid,))
        with mock.patch.object(mode.main, "role_of", lambda db, uid, p: "viewer" if p == pid else None):   # weakened: roles no phone gives, so that what each route asks for is seen
            self.assertEqual([inside(*c).status_code for c in calls(other)], [404] * 5)
            self.assertEqual([inside(*c).status_code for c in calls(pid)], [200, 403, 403, 403, 403])
        self.assertEqual(inside(*calls(other)[0]).status_code, 200, "a phone has one person, and each profile is theirs, whatever is left of the table that says so")
        self.assertEqual([mode.client.request(m, p, json=b, headers=mode.H).status_code for m, p, b in calls(pid)], [404] * 5, "without the mark")
        self.assertEqual(len(stored(pid)), 1)

    def test_an_amount_with_a_comma(self):
        """One that can't be read for its comma says how to write it, as a typed result does; never a number made of what isn't one amount."""
        pid = made.simple(None)
        new = of(pid)["new"]
        clear, big, two = "Amount at time 2 isn't clear. Write it {}.", "Amount at time 2 is too big. Give an amount of 100,000 or less.", "Amount at time 2 isn't clear. It can be read two ways. Type {}, or {}."
        none = "Amount at time 2 isn't a number above 0."
        for typed, said in (("1,250", two.format(1250, 1.25)), ("1,000", two.format(1000, 1)), ("100,000 ", two.format(100000, 100)), ("10,500 mg", two.format(10500, 10.5)), ("125,000", big), ("1,250,000", big),
                            ("2,5 ml", clear.format("with a point, not a comma: 2.5")), (" 0,5x ", clear.format("with a point, not a comma: 0.5")),
                            *((x, none) for x in ("1,2,3", "x,5", "1, 2", "2,5 or 3", "1,5-2,5", "-2,5 ml", "0,000 ml", ",", "two, three", "1,5 " + "m" * 9000))):
            with self.subTest(typed[:20]):
                self.refused(ask("POST", pid, {**new, "times": at("07:00", ("08:00", typed, ""))}), 400, said, "amount")
        self.refused(ask("POST", pid, {**new, "asneeded": True, "usual": {"amount": "1,250"}}), 400, "The usual amount isn't clear. It can be read two ways. Type 1250, or 1.25.", "amount")
        for typed, is_ in (("1250", 1250), ("1.25", 1.25), ("1", 1), ("10.5", 10.5)):   # (what it says to type is just that)
            self.assertEqual(phone_schedule._number(typed, ""), is_)
        self.assertEqual(ask("POST", pid, {**new, "times": at(("08:00", "2,5", "ml"))}).json()["lines"][0]["times"], at(("08:00", 2.5, "ml")))

    def test_an_answer_stays_small(self):
        pid = made.simple(None)
        new = of(pid)["new"]
        for _ in range(4):
            r = ask("POST", pid, {**new, "times": at(*((f"{h:02d}:30", 99999.9999, "u" * 40) for h in range(24)))})
            self.assertEqual(r.status_code, 201)
        self.assertLess(len(r.body), 200_000)


if __name__ == "__main__":
    unittest.main()
