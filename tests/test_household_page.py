#!/usr/bin/env python3
"""Household's page script (household 3, #1669), in node: a profile's part of GET /api/household made into Today's
rows, named for whose they are; what was logged read as Today reads it; the log dialog's send holding a second submit.
Fictional data only.

  python3 tests/test_household_page.py
"""
import os, re, shutil, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from pagejs import page_js, SHEET_PAGE   # noqa: E402

HH_FILES = ("dates.js", "ranges.js", "doserow.js", "household.js")
HH_PAGE = SHEET_PAGE + "var possessive = n => n + \"'s\", PHONE = {matches: false}, OFFLINE = {on: false}, aboutWords = () => null;"
BEN = """
  useDates("America/New_York", "ymd");
  Date.now = () => zParse("2026-12-11T09:00");
  const find = (x, f) => !x || typeof x !== "object" ? null : f(x) ? x : (x.kids || []).reduce((a, k) => a || find(k, f), null);
  const named = (x, l) => find(x, y => y.attrs && y.attrs["aria-label"] === l);
  const text = x => x == null ? "" : typeof x !== "object" ? String(x) : [x.attrs && x.attrs.text, ...(x.kids || [])].map(text).filter(Boolean).join(" ");
  const tick = async () => { for (let i = 0; i < 9; i++) await null; };
  const dose = (med, name, at, logged) => ({med, name, at, amount: 1, unit: "tablet", logged});
  const P = {id: 2, name: "Ben", role: "editor", demo: false, doses_more: 0, news: null, look: null,
    doses: [dose("a", "Fictionamide 10 mg tablet", "08:00", {id: 7, status: "taken", t: "2026-12-11T08:12", amount: 1, unit: "tablet"}),
            dose("b", "Examplol 5 mg tablet", "08:00", null),
            dose("b", "Examplol 5 mg tablet", "08:00", {id: null, status: "taken", t: "2026-12-11T08:03", app: "Apple Health", dose: "5 mg"}),
            dose("a", "Fictionamide 10 mg tablet", "20:00", null)],
    asneeded: [{med: "o", name: "Ondamplex 4 mg tablet", amount: 4, unit: "mg", logged: [{id: 9, status: "taken", t: "2026-12-11T06:40", amount: 4, unit: "mg"}]}],
    appointments: [{day: "2026-12-15", at: "09:30", title: "Oncology follow-up (fictional)", where: "Maple Grove Clinic (fictional)", who: "", source: "x"}],
    followups: [{id: 3, text: "Repeat bloodwork (fictional)", due: "2026-12-08", about: null, passed: true},
                {id: 4, text: "Book the scan (fictional)", due: "2026-12-20", about: {id: 1, title: "PET/CT (fictional)"}, passed: false}]};
  const list = kw => doseList({pid: 2, role: "editor", day: "2026-12-11", open: m => el("a", {class: "cell-btn dose-med", text: m.shown}), ...kw});
"""


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # in CI, a missing node fails
class HouseholdModel(unittest.TestCase):
    def test_doses_named_for_their_profile(self):
        expr = "(() => {" + BEN + """
          return hhDoses(P).map(x => [x.med.key, x.med.name, x.med.shown, x.s.at, x.s.amount, x.n, x.of, x.d && x.d.status, x.d && x.d.phone]); })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [
            ["a", "Fictionamide 10 mg tablet for Ben", "Fictionamide 10 mg tablet", "08:00", 1, 1, 1, "taken", False],
            ["b", "Examplol 5 mg tablet for Ben", "Examplol 5 mg tablet", "08:00", 1, 1, 2, None, None],
            ["b", "Examplol 5 mg tablet for Ben", "Examplol 5 mg tablet", "08:00", 1, 2, 2, "taken", True],
            ["a", "Fictionamide 10 mg tablet for Ben", "Fictionamide 10 mg tablet", "20:00", 1, 1, 1, None, None]])

    def test_logged_reads_as_today_reads_it(self):
        expr = "(() => {" + BEN + """
          const L = list(), x = hhDoses(P);
          const li = L.scheduled(x[3].med, x[3].s, null);
          return [text(L.logged(x[0].d)), text(L.logged(x[2].d)), hhLogged(null), !!named(li, "Taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\\u00a0PM")]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), ["Taken · 8:12\u00a0AM · 1 tablet", "Taken · 8:03\u00a0AM · 5 mg · from Apple Health", None, True])

    def test_as_needed_says_what_was_logged(self):
        expr = "(() => {" + BEN + """
          const L = list(), [x] = hhAsNeeded(P), li = L.asNeeded(x.med, x.dose, x.logged.map(d => L.logged(d)));
          return [x.med.name, x.dose, text(li), !!named(li, "Log a dose: Ondamplex 4 mg tablet for Ben, as needed")]; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual(got[:2], ["Ondamplex 4 mg tablet for Ben", {"amount": 4, "unit": "mg"}])
        self.assertIn("Taken · 6:40\u00a0AM · 4 mg", got[2])
        self.assertTrue(got[3])

    def test_words(self):
        expr = "(() => {" + BEN + """
          return {roles: ["owner", "editor", "viewer"].map(hhRole),
                  appt: [hhApptWhen(P.appointments[0]), fmtD(dayTs("2026-12-15")) + " · " + mrTime("09:30"), hhApptWhen({day: "2026-12-15", at: null}) === fmtD(dayTs("2026-12-15"))],
                  fu: [hhFollowWhen(P.followups[0]), "by " + fmtD(dayTs("2026-12-08")) + " · date passed", hhFollowWhen(P.followups[1]), "by " + fmtD(dayTs("2026-12-20"))]}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual(got["roles"], ["you're an owner", "you're an editor", "you can view"])
        self.assertEqual((got["appt"][0], got["appt"][2]), (got["appt"][1], True))
        self.assertEqual((got["fu"][0], got["fu"][2]), (got["fu"][1], got["fu"][3]))

    def test_the_dialogs_send_holds_a_second_submit(self):
        expr = "(async () => {" + BEN + """
          const done = [], msg = el("p", {}), send = hhSender(2, {done: j => done.push(j)}), out = {med: "o", t: "2026-12-11T09:00", status: "taken"};
          send(out, msg); send(out, msg);
          const held = CALLS.length;
          ANSWER(201, {id: 60, doses: []}); await tick();
          send({...out, t: "2026-12-11T09:05"}, msg); ANSWER(403, {detail: "You can only view this profile."}); await tick();
          send(out, msg);
          return {held, calls: CALLS.map(c => [c[0], c[1]]), done: done.length, said: SAID}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual(got["held"], 1)
        self.assertEqual(got["calls"], [["profiles/2/medications/doses", "POST"]] * 3)
        self.assertEqual(got["done"], 1)
        self.assertEqual(got["said"][-2:], [["You can only view this profile.", True], ["Saving…", False]])

    def test_household_reads_nothing_of_one_profile(self):
        src = open(os.path.join(ROOT, "www", "js", "household.js"), encoding="utf-8").read()
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", src, flags=re.S)
        self.assertEqual(re.findall(r"\b(PROFILE|MEDS|DOSES|DATA|state|canEdit|storePut|storeChanged|openMedication|drawer\w*|innerHTML|localStorage|sessionStorage)\b", code), [])


if __name__ == "__main__":
    unittest.main()
