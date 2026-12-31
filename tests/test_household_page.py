#!/usr/bin/env python3
"""Household's page script (household 3, #1669), in node: a profile's part of GET /api/household made into Today's
rows, named for whose they are; what was logged read as Today reads it; the log dialog's send holding a second submit.
Fictional data only.

  python3 tests/test_household_page.py
"""
import os, re, shutil, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from pagejs import DOM_PAGE, page_html, page_js, SHEET_PAGE   # noqa: E402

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


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_cardcrop)
class HouseholdModel(unittest.TestCase):
    def test_doses_named_for_their_profile(self):
        expr = "(() => {" + BEN + """
          return hhDoses(P).map(x => [x.med.key, x.med.name, x.med.shown, x.s.at, x.s.amount, x.n, x.of, x.d && x.d.status, x.d && x.d.phone]); })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [
            ["a", "Fictionamide 10 mg tablet for Ben", "Fictionamide 10 mg tablet", "08:00", 1, 1, 1, "taken", False],
            ["b", "Examplol 5 mg tablet for Ben", "Examplol 5 mg tablet", "08:00", 1, 1, 2, None, None],
            ["b", "Examplol 5 mg tablet for Ben", "Examplol 5 mg tablet", "08:00", 1, 2, 2, "taken", True],
            ["a", "Fictionamide 10 mg tablet for Ben", "Fictionamide 10 mg tablet", "20:00", 1, 1, 1, None, None]])

    def test_choose_profiles_shown_with_two_profiles_or_some_left_off(self):
        expr = "(() => { const P = n => Array.from({length: n}, (_, i) => ({id: i + 1}));" + """
          return [hhChooseShown(P(1), {left: []}), hhChooseShown(P(2), {left: []}), hhChooseShown(P(1), {left: [{id: 2, name: "Ben"}]}),
                  hhChooseShown(P(0), {left: [{id: 2}]}), hhChooseShown(P(1), {})]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [False, True, True, True, False])

    def test_logged_reads_as_today_reads_it(self):
        expr = "(() => {" + BEN + """
          const L = list(), x = hhDoses(P);
          const li = L.scheduled(x[3].med, x[3].s, null);
          return [text(L.logged(x[0].d)), text(L.logged(x[2].d)), hhLogged(null), !!named(li, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\\u00a0PM")]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), ["✓ Taken · 8:12\u00a0AM · 1 tablet", "✓ Taken · 8:03\u00a0AM · 5 mg · from Apple Health", None, True])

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

    def test_the_dialog_knows_what_was_drawn_when_it_opened(self):   # #1669
        """As needed's dialog says what its section had drawn as it opened, not what a reading behind it brought; for another
        day, which Household doesn't show, nothing; refused, it stays, and pressed again it knows what the refusal named"""
        expr = "(async () => {" + BEN + """
          let read = 0, sheet = null; HH.answer = {day: "2026-12-11", profiles: [P]}; hhLoad = async () => { read++; };
          doseSheet = o => { sheet = o; return {form: el("form", {}), first: null}; }; openDialog = () => {}; document.body = {append() {}}; const closed = [];
          const make = el; el = (...a) => { const x = make(...a); x.close = () => closed.push(1); x.remove = () => {}; return x; };
          hhSheet(P, {key: "o", name: "O for Ben", shown: "O"}, {asneeded: true});
          HH.answer = {day: "2026-12-11", profiles: [{...P, asneeded: [{...P.asneeded[0], logged: [...P.asneeded[0].logged, {id: 12, status: "taken", t: "2026-12-11T08:55"}]}]}]};
          const msg = el("p", {}), out = {med: "o", t: "2026-12-11T09:00", status: "taken"}, no = unseen => ({detail: "Not logged. (fictional)", said: "Not logged.", unseen});
          sheet.send(out, msg); ANSWER(409, no([12])); await tick(); const said = SAID.at(-1), kept = closed.length;
          Date.now = () => zParse("2026-12-11T09:01");
          sheet.send({...out, t: "2026-12-10T09:00"}, msg); ANSWER(409, no([5])); await tick(); Date.now = () => zParse("2026-12-11T09:02");
          sheet.send({...out, t: "2026-12-10T09:00"}, msg); ANSWER(201, {id: 13, doses: [{id: 13, med: "o"}]}); await tick();
          sheet.send(out, msg);
          return {seen: CALLS.map(c => c[2].seen), said, kept, closed: closed.length, read}; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), {"seen": [[9], [12], [12, 5], [9, 12, 5]], "said": ["Not logged. (fictional)", True],
                                                            "kept": 0, "closed": 1, "read": 3})

    def test_a_row_says_only_what_household_draws(self):   # #1669
        expr = "(async () => {" + BEN + """
          document.getElementById = () => null;
          const p = {...P, also: {a: [{id: 15, status: "taken", t: "2026-12-11T03:00", by: "robin"}, {id: null, status: "taken", t: "2026-12-11T14:00", app: "Apple Health", dose: "1 tablet"}]}};
          const s = hhSection(p, {day: "2026-12-11"}), row = k => text(find(s, x => x.attrs && x.attrs["data-dose-row"] === k));
          named(s, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\u00a0PM").attrs.onclick();
          named(s, "Mark taken: Examplol 5 mg tablet for Ben, 1 tablet at 8:00\u00a0AM, first of 2").attrs.onclick();
          return {seen: CALLS.map(c => c[2].seen), open: row("a 20:00"), done: row("a 08:00"), rows: hhSeen(P, "o")}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual((got["seen"], got["rows"]), ([[7, 15], []], [9]))
        self.assertIn("Also logged today: 3:00\u00a0AM, taken, by robin; 2:00\u00a0PM, taken, 1 tablet, from Apple Health", got["open"])
        self.assertNotIn("Also", got["done"])

    def test_a_row_says_which_of_the_phones_doses_it_draws(self):
        expr = "(async () => {" + BEN + """
          document.getElementById = () => null;
          const s = hhSection(P, {day: "2026-12-11"}), at = Date.parse("2026-12-11T13:03:00Z") / 6e4;
          named(s, "Mark taken: Examplol 5 mg tablet for Ben, 1 tablet at 8:00\u00a0AM, first of 2").attrs.onclick();
          named(s, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\u00a0PM").attrs.onclick();
          return [CALLS[0][2].seen_phone[0] - at, "seen_phone" in CALLS[1][2]]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [0, False])

    def test_household_reads_nothing_of_one_profile(self):
        src = open(os.path.join(ROOT, "www", "js", "household.js"), encoding="utf-8").read()
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", src, flags=re.S)
        self.assertEqual(re.findall(r"\b(PROFILE|MEDS|DOSES|DATA|state|canEdit|storePut|storeChanged|openMedication|drawer\w*|innerHTML|localStorage|sessionStorage)\b", code), [])


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails (as test_cardcrop)
class HouseholdSection(unittest.TestCase):
    def test_an_editors_section(self):
        expr = "(() => {" + BEN + """
          const s = hhSection(P, {day: "2026-12-11"}), h2 = find(s, x => x.tag === "h2");
          return {id: s.attrs.id, head: text(h2), rows: (() => { const r = []; const go = x => { if (x && typeof x === "object") { if (x.attrs && x.attrs["data-dose-row"]) r.push(x.attrs["data-dose-row"]); (x.kids || []).forEach(go); } }; go(s); return r; })(),
                  taken: !!named(s, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\\u00a0PM"),
                  mark: !!named(s, "Mark done: Repeat bloodwork (fictional), for Ben"),
                  open: text(find(s, x => x.attrs && x.attrs.href === "./?profile=2")),
                  med: (find(s, x => x.attrs && x.attrs.class === "cell-btn dose-med") || {}).attrs?.href,
                  words: text(s)}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual((got["id"], got["head"]), ("hh-2", "Ben (you're an editor)"))
        self.assertEqual(got["rows"], ["a 08:00", "b 08:00", "b 08:00 2", "a 20:00", "o "])
        self.assertTrue(got["taken"] and got["mark"])
        self.assertEqual((got["open"], got["med"]), ("Open Ben's profile", "./?profile=2#medications"))
        for w in ("Today's medication doses", "Next appointments", "Oncology follow-up (fictional)", "Follow-ups you noted", "date passed", "From PET/CT (fictional)"):
            self.assertIn(w, got["words"])
        self.assertNotRegex(got["words"], r"(?i)\b(due|should|overdue|missed)\b")

    def test_each_doses_buttons_are_shown_once(self):
        """Mark taken late and Mark skipped are drawn as buttons and under the \u22ef, a stylesheet showing one or the other by
        the page's width: one that household.html loads"""
        html = open(os.path.join(ROOT, "www", "household.html"), encoding="utf-8").read()
        css = "".join(open(os.path.join(ROOT, "www", f), encoding="utf-8").read() for f in re.findall(r'<link rel="stylesheet" href="([^"]+)"', html))
        self.assertRegex(css, r"@media not \(max-width:700px\)\{ \.dose-narrow\{display:none\} \}")
        self.assertRegex(css, r"@media \(max-width:700px\)\{\s*\.dose-wide\{display:none\}")

    def test_whats_running_low_in_supplys_own_words(self):
        expr = "(() => {" + BEN + """
          const e = (name, days_left, end) => ({med: name, name, days_left, end}), all = [e("Fictionamide 10 mg", 1, "2026-12-12"), e("Examplol 5 mg", 0, "2026-12-11"), e("Calmora", 4, "2026-12-15"), e("Ondamplex", 6, "2026-12-17")];
          const bare = {...P, doses: [], asneeded: [], appointments: [], followups: []}, s = hhSection({...bare, role: "viewer", supply: all.slice(2, 3)}, {day: "2026-12-11"});
          return {same: [1, 2, 3, 4].map(n => [hhLowSays(all.slice(0, n)), supplyLineSays(all.slice(0, n).map(x => [{name: x.name}, x]))]),
                  link: find(s, x => x.attrs && x.attrs.href === "./?profile=2#medications").attrs.text, none: text(hhSection(P, {day: "2026-12-11"}))}; })()"""
        got = page_js(expr, HH_FILES + ("supply.js",), HH_PAGE)
        for ours, supplys in got["same"]:
            self.assertEqual(ours, supplys)
        self.assertEqual(got["link"], "Running low by the count: Calmora (about 4 days)")
        self.assertNotIn("Running low", got["none"])

    def test_a_logged_dose_is_taken_back_on_its_row(self):
        expr = "(async () => {" + BEN + """
          const sent = [], asked = [];
          document.getElementById = () => null;   // (not in the page: a refusal is said in the list's line)
          let yes = false, reply = {ok: true, status: 200, json: async () => ({ok: true, removed: 7})};
          ask = async o => { asked.push(o.message); return yes; };
          api = async (path, o) => { sent.push([o.method, path]); return reply; };
          let read = 0;
          hhLoad = () => { read++; };
          const s = hhSection(P, {day: "2026-12-11"}), all = [];
          (function go(x) { if (x && typeof x === "object") { if (x.attrs && x.attrs.class === "btn small dose-undo") all.push(x.attrs["aria-label"]); (x.kids || []).forEach(go); } })(s);
          const press = async () => { named(s, all[0]).attrs.onclick(); await tick(); };
          await press();                    // Cancel: nothing sent
          const none = sent.length;
          yes = true;
          await press();
          const after = read;
          reply = {ok: false, status: 404, json: async () => ({detail: "No such dose."})};
          await press();
          const has = x => !!find(hhSection(x, {day: "2026-12-11"}), y => y.attrs && y.attrs.class === "btn small dose-undo");
          return {all, none, asked: asked[0], sent, after, read, viewer: has({...P, role: "viewer"})}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual(got["all"], ["Undo: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\u00a0AM, taken 8:12\u00a0AM",
                                      "Undo: Ondamplex 4 mg tablet for Ben, taken 6:40\u00a0AM"])   # the phone's has none
        self.assertEqual((got["none"], got["asked"]), (0, "Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\u00a0AM, taken 8:12\u00a0AM."))
        self.assertEqual(got["sent"], [["DELETE", "profiles/2/medications/doses/7"]] * 2)
        self.assertEqual((got["after"], got["read"], got["viewer"]), (1, 1, False))

    def test_a_viewers_section_says_why_and_changes_nothing(self):
        expr = "(() => {" + BEN + """
          const s = hhSection({...P, role: "viewer"}, {day: "2026-12-11"});
          return [text(s), !!named(s, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\\u00a0PM"), !!named(s, "Mark done: Repeat bloodwork (fictional), for Ben"),
                  !!named(s, "Log a dose: Ondamplex 4 mg tablet for Ben, as needed")]; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertIn("You can view Ben's profile only, so its owners and editors log its doses and mark its follow-ups done.", got[0])
        self.assertIn("Ben (you can view)", got[0])
        self.assertEqual(got[1:], [False, False, False])

    def test_another_day_draws_no_buttons(self):   # the browser's day isn't the answer's: nothing logged on the wrong day
        expr = "(() => {" + BEN + """
          const s = hhSection(P, {day: "2026-12-10", write: false});
          return [!!named(s, "Mark taken: Fictionamide 10 mg tablet for Ben, 1 tablet at 8:00\\u00a0PM"), !!named(s, "Mark done: Repeat bloodwork (fictional), for Ben")]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [False, True])

    def test_a_section_opened_on_a_phone_stays_open(self):   # (fix round 1) only the first draw closes the 4th and later
        expr = "(() => {" + BEN + """
          PHONE.matches = true;
          const ps = [1, 2, 3, 4, 5].map(id => ({id}));
          hhSeed(ps);
          const first = [...HH.closed];
          HH.closed.delete(4);      // opened by the person
          hhSeed(ps);               // the next redraw
          return [first, [...HH.closed]]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [[4, 5], [5]])

    def test_a_second_mark_done_click_sends_nothing(self):
        expr = "(() => {" + BEN + """
          const msg = el("p", {});
          hhMark(P, P.followups[0], msg); hhMark(P, P.followups[0], msg);
          return CALLS.map(c => [c[0], c[1], c[2] || c[3]]); })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertEqual([c[:2] for c in got], [["profiles/2/followups/3", "PATCH"]])

    def test_mark_done_can_be_undone(self):
        expr = "(async () => {" + BEN + """
          let read = 0, status = 200; hhLoad = async () => { read++; };
          const sent = []; api = async (p, o) => { sent.push([p, o.method, JSON.parse(o.body)]); return {ok: status < 400, status, json: async () => status < 400 ? {} : {detail: "No such follow-up."}}; };
          await hhMark(P, P.followups[0], el("p", {}));
          const said = [TOAST.t, TOAST.o.action], before = read;
          await TOAST.o.onAction();
          status = 404; let no = null; try { await TOAST.o.onAction(); } catch (e) { no = e.message; }
          return {said, before, read, sent: sent.slice(0, 2), no}; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), {"said": ["Marked done: Repeat bloodwork (fictional), for Ben.", "Undo"], "before": 1, "read": 2,
            "sent": [["profiles/2/followups/3", "PATCH", {"done": True}], ["profiles/2/followups/3", "PATCH", {"done": False}]], "no": "No such follow-up."})

    def test_an_older_load_answering_last_draws_nothing(self):   # two Taken taps on different profiles start two loads
        expr = "(async () => {" + BEN + """
          const PEND = [], DRAWN = [];
          document.getElementById = () => el("p", {});
          api = () => new Promise(r => PEND.push(r));
          hhDraw = a => DRAWN.push(a.tag);
          const reply = tag => ({ok: true, status: 200, json: async () => ({tag})});
          const one = hhLoad(), two = hhLoad();
          PEND[1](reply("newer")); await two; await tick();
          PEND[0](reply("older")); await one; await tick();
          return [DRAWN, HH.answer.tag]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [["newer"], "newer"])

    def test_read_again_by_itself_its_drawn_only_when_something_is_new(self):
        expr = "(async () => {" + BEN + """
          document.getElementById = () => null; background = () => ({});
          let drawn = 0, who = "Ben"; hhDraw = () => { drawn++; };
          api = async () => ({ok: true, status: 200, json: async () => ({day: "2026-12-11", profiles: [{...P, name: who}]})});
          const got = []; for (const own of [false, true, true, false]) { await hhLoad(own); got.push(drawn); }
          who = "Bea"; await hhLoad(true); got.push(drawn);
          return got; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [1, 1, 1, 2, 3])

    def test_a_stale_failure_draws_nothing_over_a_good_answer(self):
        expr = "(async () => {" + BEN + """
          const PEND = [], DRAWN = [], msg = el("p", {});
          document.getElementById = () => msg;
          api = () => new Promise(r => PEND.push(r));
          hhDraw = a => DRAWN.push(a.tag);
          const one = hhLoad(), two = hhLoad(), three = hhLoad(), four = hhLoad();
          PEND[3]({ok: true, status: 200, json: async () => ({tag: "fresh"})}); await four; await tick();
          const said = SAID.length;
          PEND[0]({ok: false, status: 500, json: async () => ({})}); await one;                    // a refusal
          PEND[1]({ok: true, status: 200, json: async () => { throw new Error("cut off"); }}); await two;   // a body that fails
          PEND[2](Promise.reject(new Error("down"))); await three.catch(() => null); await tick();   // a request that fails
          return [DRAWN, SAID.length - said, SAID.slice(said)]; })()"""
        self.assertEqual(page_js(expr, HH_FILES, HH_PAGE), [["fresh"], 0, []])

    def test_no_profiles_says_so(self):
        expr = "(() => {" + BEN + """
          const box = el("div", {}), day = el("p", {});
          box.replaceChildren = (...k) => { box.kids = k; };
          document.getElementById = id => id === "hhList" ? box : day;
          hhDraw({day: "2026-12-11", profiles: [], more: 0});
          return text(box); })()"""
        self.assertIn("there are none to show", page_js(expr, HH_FILES, HH_PAGE))

    def test_unreadable_empty_closed_and_more(self):
        expr = "(() => {" + BEN + """
          const empty = {...P, id: 6, name: "Sam", role: "owner", doses: [], asneeded: [], appointments: [], followups: []};
          const shut = hhSection(P, {day: "2026-12-11", open: false}), btn = find(shut, x => x.attrs && x.attrs.class === "hh-toggle");
          return {broken: text(hhSection({id: 5, name: "Mum", role: "viewer", demo: false, error: true}, {day: "2026-12-11"})),
                  empty: text(hhSection(empty, {day: "2026-12-11"})),
                  shut: [btn.attrs["aria-expanded"], find(shut, x => x.attrs && x.attrs.id === btn.attrs["aria-controls"]).attrs.hidden],
                  more: text(hhSection({...P, doses_more: 3}, {day: "2026-12-11"}))}; })()"""
        got = page_js(expr, HH_FILES, HH_PAGE)
        self.assertIn("Couldn't be read just now.", got["broken"])
        self.assertNotIn("Today's medication doses", got["broken"])
        self.assertIn("Nothing scheduled today, no appointments ahead and no follow-ups with a date.", got["empty"])
        self.assertEqual(got["shut"], ["false", ""])
        self.assertIn("and 3 more on Medications", got["more"])


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails
class HouseholdLeft(unittest.TestCase):
    ME = ("var ME = {profiles: [{id: 1, name: 'My records', role: 'owner', demo: false}, {id: 2, name: 'Mum (fictional)', role: 'viewer', demo: false},"
          " {id: 9, name: 'Demo (fictional)', role: 'owner', demo: true}]};")

    def test_null_means_the_demo_left_off(self):
        expr = "[sgHouseholdLeft(null, ME), sgHouseholdLeft(null, {...ME, demo: true}), sgHouseholdLeft([2, 77], ME), sgHouseholdLeft([], ME), sgHouseholdLeft(undefined, null)]"
        self.assertEqual(page_js(expr, ("groups.js",), self.ME), [[9], [], [2, 77], [], []])


CHOOSE_PAGE = HH_PAGE + "var saveWhole = (p, value, read) => api(p, {method: 'PUT', body: JSON.stringify({value, was: read})}), location = {replace() {}};"


@unittest.skipUnless(shutil.which("node") or os.environ.get("CI"), "needs node")   # weakened: skipped only where node is missing outside CI; in CI a missing node fails
class HouseholdChoose(unittest.TestCase):
    def test_choices_and_value(self):
        expr = "(() => {" + BEN + """
          const me = [{id: 1, name: "My records", demo: false}, {id: 2, name: "Mum (fictional)", demo: false}, {id: 9, name: "Demo (fictional)", demo: true}];
          return [hhChoices(me, sgHouseholdLeft(null, {profiles: me})), hhChoices(me, [2, 77]).map(x => x.on),
                  hhChooseValue(me, new Set([1, 9])), hhChooseValue(me, new Set([1])), hhChooseValue(me, new Set([1, 2, 9]))]; })()"""
        self.assertEqual(page_js(expr, ("groups.js",) + HH_FILES, CHOOSE_PAGE), [
            [{"id": 1, "label": "My records", "on": True}, {"id": 2, "label": "Mum (fictional)", "on": True}, {"id": 9, "label": "Demo (fictional)", "on": False}],
            [True, False, True], [2], [2, 9], []])

    def test_the_left_sender_holds_a_second_submit(self):
        expr = "(async () => {" + BEN + """
          const done = [], again = [], msg = el("p", {}), send = hhLeftSender({done: v => done.push(v), again: () => again.push(1)});
          send([2], null, msg); send([2], null, msg);
          const held = CALLS.length;
          ANSWER(200, {"household.left": [2]}); await tick();
          send([], [2], msg); ANSWER(409, {detail: "\u201cProfiles on Household\u201d was changed since this page read it."}); await tick();
          return {held, calls: CALLS.map(c => c.slice(0, 3)), done, again: again.length, said: SAID.at(-1)}; })()"""
        got = page_js(expr, ("groups.js",) + HH_FILES, CHOOSE_PAGE)
        self.assertEqual(got["held"], 1)
        self.assertEqual(got["calls"], [["settings/user/household.left", "PUT", {"value": [2], "was": None}],
                                        ["settings/user/household.left", "PUT", {"value": [], "was": [2]}]])
        self.assertEqual((got["done"], got["again"]), ([[2]], 1))
        self.assertEqual(got["said"], ["\u201cProfiles on Household\u201d was changed since this page read it.", True])

    def test_a_second_activation_while_opening_opens_one_dialog(self):
        expr = "(async () => {" + BEN + """
          const dialogs = [];
          el = (tag, attrs, ...k) => { const x = {tag, attrs: attrs || {}, kids: k.flat(Infinity), classList: {add() {}}, addEventListener() {}, append() {}, querySelector: () => null, querySelectorAll: () => [], replaceChildren() {}, focus() {}, remove() {}};
                                       if (tag === "dialog") dialogs.push(x); return x; };
          document.getElementById = () => el("p", {});
          document.body = {append() {}};
          openDialog = () => {};
          api = async () => ({ok: true, status: 200, json: async () => ({})});
          HH.me = {profiles: [{id: 1, name: "A", demo: false}, {id: 2, name: "B", demo: false}]};
          const n0 = dialogs.length;
          hhChoose(); hhChoose();
          await tick();
          return dialogs.length - n0; })()"""
        self.assertEqual(page_js(expr, ("groups.js",) + HH_FILES, CHOOSE_PAGE), 1)

    def test_what_is_left_off_is_said(self):
        expr = "(() => {" + BEN + """
          const box = el("div", {}), day = el("p", {});
          box.replaceChildren = (...k) => { box.kids = k; };
          document.getElementById = id => id === "hhList" ? box : day;
          const said = a => { hhDraw({day: "2026-12-11", more: 0, left: [], ...a}); return text(box); };
          return [said({profiles: [P], left: [{id: 5, name: "Mum (fictional)"}, {id: 9, name: "Demo (fictional)"}]}),
                  said({profiles: [], left: [{id: 5, name: "Mum (fictional)"}]}), said({profiles: [P], more: 3})]; })()"""
        got = page_js(expr, ("groups.js",) + HH_FILES, CHOOSE_PAGE)
        self.assertIn("Left off Household: Mum (fictional) and Demo (fictional).", got[0])
        self.assertIn("Every profile you look after is left off Household: choose profiles to add one back.", got[1])
        self.assertNotIn("there are none to show", got[1])
        self.assertIn("3 more profiles aren't shown: Household lists 30 at most. Choose profiles to pick which.", got[2])
        self.assertNotIn("Left off", got[2])

    def test_the_sidebar_leads_here_with_two_profiles(self):
        expr = """(() => { const at = () => document.querySelectorAll('a').filter(a => /^household\\.html/.test(a.getAttribute('href') || '')).map(a => [a.closest('.side-manage') !== null, a.hidden]),
            me = n => Array.from({length: n}, (_, i) => ({id: i + 1, name: "P" + i, role: "owner", demo: i > 1, empty: []})), out = [];
          for (const list of [me(1), me(2), [me(1)[0], me(3)[2]]]) { SgNav.profiles(list); out.push(at()); }
          return out; })()"""
        got = page_js(expr, ("util.js", "dates.js", "util-app.js", "groups.js", "nav.js"), DOM_PAGE + page_html("household.html") + "var URLSearchParams = new URL(\"http://x/\").searchParams.constructor, fetch = () => new Promise(() => {}), getComputedStyle = () => ({fontSize: \"16px\"});")
        self.assertEqual(got, [[[False, h], [False, h], [True, h]] for h in (True, False, True)], "the menus' and the one in Manage, shown for two that aren't the demo")


if __name__ == "__main__":
    unittest.main()
