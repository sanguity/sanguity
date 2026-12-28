#!/usr/bin/env python3
"""The search box on every page (www/js/palette.js), run in node over a small document (tests/pagejs.py DOM_PAGE): what it
finds for what's typed, on the records page and on another, and where each one found goes. And what Body and activity and
the Timeline say (www/js/health.js, timeline.js). Fictional records only.

  python3 tests/test_search.py
"""
import json, os, sys, unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tests.pagejs import DOM_PAGE, page_html, page_js   # noqa: E402

FILES = ["util.js", "dates.js", "util-app.js", "groups.js", "palette.js"]
RECORDS = {
    "problems": [
        {"name": "Allergy: Penicillin", "type": "Allergy", "substance": "Penicillin", "reactions": ["Rash"], "severity": "Mild", "status": "Active"},
        {"name": "Allergy: Penicillin", "type": "Allergy", "substance": "Penicillin", "status": "Active", "src": "Another clinic"},
        {"name": "Allergy: Latex", "type": "Allergy", "substance": "Latex", "status": "Refuted"},
        {"name": "Hodgkin lymphoma", "type": "Problem", "status": "Active"},
        {"name": "Anemia", "type": "Problem", "status": "Resolved"},
        {"name": "Gout", "type": "Problem", "status": "Entered in error"}],
    "familyHistory": [{"key": "f1", "relation": "Mother", "name": "Ann", "conditions": [{"name": "Breast cancer"}, {"name": "Glaucoma"}]}],
    "events": [{"id": 7, "t": "2025-03-04T09:45:00", "k": "immunization", "title": "Influenza, seasonal"}],
    "labs": [], "medications": [], "details": {}}
ME = {"user": {"is_admin": True}, "profiles": [{"id": 1, "name": "Sam", "role": "owner"}]}
# a page with the top bar, its Search button and menus, the signed-in person and the profile's records behind the API
PAGE = DOM_PAGE + r"""
{ const mk = (t, a) => { const x = new N(t); for (const [k, v] of Object.entries(a)) x.setAttribute(k, v); document.body.append(x); return x; };
  mk("button", {id: "barSearch"}); mk("select", {id: "profile"}).value = "1"; mk("main", {});
  mk("button", {id: "theme"}).textContent = "Dark mode"; mk("button", {id: "logout"}).textContent = "Log out"; }
document.getElementById("logout").addEventListener("click", () => CALLED.push("log out"));
var CALLED = [], SgNav = {TABS: []}, ME_ = %s, RECORDS = %s;
var fetch = async path => ({ok: true, status: 200, clone() { return this; }, json: async () => path === "api/me" ? ME_ : path.endsWith("/data") ? RECORDS : {}});
location.pathname = "/%s";
""".replace("%", "%%").replace("%%s", "%s")
# the records page's own: its records in place, and what it does with one found
RECORDS_PAGE = r"""
{ const v = new N("div"); v.id = "view-overview"; document.body.append(v); }
var DATA = RECORDS, booted = true, EV = [], SERIES = [], MEDS = [], CFG = {}, state = {tab: "labs", sel: new Set(), q: ""};
var pickTab = t => { state.tab = t; CALLED.push("tab " + t); }, keepFocus = f => f(), openFamily = k => CALLED.push("relative " + k);
"""
ASK = ("(async () => { const out = {}; for (const q of %s) { SgPalette.open(q); for (let i = 0; i < 30; i++) await null; "
       " out[q] = [...document.querySelectorAll('.pal-opt')].map(o => [o.closest('[role=group]').firstChild.textContent, o.querySelector('.pal-t').textContent, (o.querySelector('.pal-c')?.textContent || '').replace(/^, /, '')]);"
       " document.querySelector('dialog').close(); } return out; })()")


def page(records=True, me=ME, name="index.html"):
    return (PAGE % (json.dumps(me), json.dumps(RECORDS), name)) + (RECORDS_PAGE if records else "")


def search(typed, records=True, me=ME, name="index.html"):
    """What each of typed finds: {typed: [[group, title, where it is], …]}, in the order shown."""
    return page_js(ASK % json.dumps(typed), FILES, page(records, me, name))


def pick(typed, title, then, before=""):
    """The one titled title, found for typed on the records page, chosen; then: an expression for what it did."""
    return page_js(f"(async () => {{ {before}; SgPalette.open({json.dumps(typed)}); for (let i = 0; i < 30; i++) await null;"
                   f" [...document.querySelectorAll('.pal-opt')].find(o => o.querySelector('.pal-t').textContent === {json.dumps(title)}).click(); return {then}; }})()",
                   FILES, page())


class HealthRecord(unittest.TestCase):
    def test_allergies_and_problems_are_found_by_name(self):
        for records in (True, False):   # on the records page, and on another (from the API)
            got = search(["penicillin", "lymphoma", "anemia", "latex", "gout"], records, name="index.html" if records else "sources.html")
            mine = {q: [x for x in xs if x[0] == "Health record"] for q, xs in got.items()}
            self.assertEqual(mine, {"penicillin": [["Health record", "Penicillin", "Allergy"]], "lymphoma": [["Health record", "Hodgkin lymphoma", "Condition"]],
                                    "anemia": [["Health record", "Anemia", "Condition · Resolved"]], "latex": [], "gout": []},
                             "each the Overview lists, once, with the status the record gives")

    def test_an_allergy_recorded_as_ended_is_said_to_be_on_file(self):
        was, line = RECORDS["problems"], "On file, not on the Overview: "
        allergy = lambda name, status: {"name": "Allergy: " + name, "type": "Allergy", "substance": name, "status": status}
        ended = [allergy("Latex", "Resolved"), allergy("Sulfa", "Inactive"), allergy("Morphine", "Refuted"), allergy("Codeine", "Entered in error")]
        RECORDS["problems"] = [allergy("Penicillin", "Active"), allergy("Penicillin", "Resolved"), *ended]
        try:
            for records in (True, False):   # on the records page, and on another
                at = page(records, name="index.html" if records else "sources.html")
                got = page_js("(async () => { const out = {}; for (const q of %s) { runTimers(); SgPalette.open(q); for (let i = 0; i < 30; i++) await null; const n = document.querySelector('.pal-note');"
                              " runTimers(); out[q] = [n.hidden ? '' : n.textContent, document.getElementById('sgStatus').textContent, document.querySelectorAll('.pal-opt').length];"
                              " document.querySelector('dialog').close(); } return out; })()" % json.dumps(["latex", "sulfa", "morphine", "penicillin", "allergy", "codeine", "zzz"]), FILES, at)
                for q, says in (("latex", "Latex (Allergy · Resolved)."), ("sulfa", "Sulfa (Allergy · Inactive)."), ("morphine", "Morphine (Allergy · Refuted).")):
                    self.assertEqual(got[q], [line + says, line + says, 0], "said in place of “Nothing matches”, and announced")
                self.assertEqual(got["penicillin"][0], line + "Penicillin (Allergy · Resolved).", "beside the current one")
                self.assertEqual(got["penicillin"][1], f"{got['penicillin'][2]} found. {got['penicillin'][0]}")
                for name in ("Latex", "Sulfa", "Morphine", "Penicillin"):
                    self.assertIn(name + " (", got["allergy"][0])
                for q in ("codeine", "zzz"):   # (the record took back what was entered in error)
                    self.assertEqual(got[q][0], f"Nothing matches “{q}”.")
        finally:
            RECORDS["problems"] = was

    def test_a_problem_recorded_twice_opens_the_one_picked(self):
        was, row = RECORDS["problems"], "el('div', {class: 'ov-row', id: '%s'}, el('span', {class: 'n', text: 'Asthma'}), el('span', {class: 'pill', text: '%s'}))"
        RECORDS["problems"] = [{"name": "Asthma", "type": "Problem", "status": s} for s in ("active", "resolved")]
        try:
            for i in (0, 1):
                got = page_js(f"(async () => {{ document.body.append(el('div', {{id: 'ovProblems'}}, {row % ('first', 'Active')}, {row % ('second', 'Resolved')})); SgPalette.open('asthma'); for (let i = 0; i < 30; i++) await null;"
                              f" document.querySelectorAll('.pal-opt').filter(o => o.querySelector('.pal-t').textContent === 'Asthma')[{i}].click(); return document.activeElement.id; }})()", FILES, page())
                self.assertEqual(got, ("first", "second")[i])
        finally:
            RECORDS["problems"] = was

    def test_and_by_what_they_are(self):
        got = search(["allergy", "allergies", "problem list", "problems", "conditions", "diagnosis"])
        for q in ("allergy", "allergies"):
            self.assertIn(["Health record", "Penicillin", "Allergy"], got[q])
        for q in ("problem list", "problems", "conditions", "diagnosis"):
            self.assertIn(["Health record", "Hodgkin lymphoma", "Condition"], got[q])

    def test_a_relatives_condition_is_said_to_be_theirs(self):
        for records in (True, False):
            got = search(["breast cancer", "mother"], records, name="index.html" if records else "sources.html")
            self.assertIn(["Health record", "Mother (Ann)", "Family history · Breast cancer"], got["breast cancer"])
            self.assertIn(["Health record", "Mother (Ann)", "Family history"], got["mother"])

    def test_vaccines_are_found_by_the_everyday_words(self):
        got = search(["vaccine", "vaccines", "immunizations", "shot"], records=False, name="sources.html")
        for q, xs in got.items():
            self.assertIn("Influenza, seasonal", [t for g, t, _ in xs if g == "Events"], q)

    def test_a_document_is_found_by_its_details(self):
        doc = {"id": 8, "t": "2025-03-05T09:00:00", "k": "document", "title": "Scanned pages",
               "doc": {"kind": "other", "from": "Harbour Clinic (fictional)", "note": "Ask about the splint", "tags": [3]}}
        with mock.patch.dict(RECORDS, {"events": [*RECORDS["events"], doc], "docTags": [{"id": 3, "name": "Physio", "colour": 1}]}):
            for records in (True, False):
                pre = page(records, name="index.html" if records else "sources.html") + (
                    "EV = RECORDS.events.map(e => ({...e, ts: Date.parse(e.t), _q: e.title.toLowerCase()}));" if records else "")
                got = page_js(ASK % json.dumps(["splint", "harbour", "physio", "splinter"]), FILES, pre)
                for q in ("splint", "harbour", "physio"):
                    self.assertEqual([(t, c.split(" · ")[0]) for g, t, c in got[q] if g == "Events"], [("Scanned pages", "Found in its details")], (q, records))
                self.assertEqual([x for x in got["splinter"] if x[0] == "Events"], [])

    def test_one_found_opens_where_it_is(self):
        rows = ("const c = el('div', {id: 'ovAllergies'}, el('div', {class: 'ov-row'}, el('span', {class: 'n', text: 'Penicillin'}))); document.body.append(c);"
                "const p = el('div', {id: 'ovProblems'}, el('div', {class: 'ov-row', hidden: ''}, el('span', {class: 'n', text: 'Anemia'})),"
                " el('button', {'aria-expanded': 'false', onclick: () => { p.querySelector('.ov-row').hidden = false; }})); document.body.append(p)")
        focus = "[state.tab, document.activeElement.textContent, document.activeElement.checkVisibility(), IN_SIGHT.includes(document.activeElement)]"
        self.assertEqual(pick("penicillin", "Penicillin", focus, rows), ["overview", "Penicillin", True, True])
        self.assertEqual(pick("anemia", "Anemia", focus, rows), ["overview", "Anemia", True, True], "one behind the card's “more” is shown")
        self.assertEqual(pick("glaucoma", "Mother (Ann)", "CALLED"), ["tab overview", "relative mother|ann"])

    def test_an_allergy_with_a_note_reads_as_its_row_and_opens_it(self):   # (#2140)
        title = "No known allergies (noted: Hives with penicillin)"
        noted = {"name": "Allergy: No known allergies", "type": "Allergy", "substance": "No known allergies", "noted": "Hives with penicillin", "status": "Active"}
        rows = ("const c = el('div', {id: 'ovAllergies'}, el('div', {class: 'ov-row'}, el('span', {class: 'n', text: %s}))); document.body.append(c)" % json.dumps(title))
        with mock.patch.dict(RECORDS, {"problems": [noted]}):
            for records in (True, False):
                got = search(["hives", "no known"], records, name="index.html" if records else "sources.html")
                for q in got:
                    self.assertEqual([x for x in got[q] if x[0] == "Health record"], [["Health record", title, "Allergy"]], (q, records))
            self.assertEqual(pick("hives", title, "[state.tab, document.activeElement.className, document.activeElement.textContent]", rows), ["overview", "ov-row", title])


class Places(unittest.TestCase):
    def test_measurements_are_found_where_theyre_charted(self):
        tabs = "{ const n = document.createElement('a'); n.id = 'tab-health'; n.textContent = 'Body and activity'; document.body.append(n); SgNav.TABS.push('health'); }"
        words = ["blood pressure", "bp", "heart rate", "pulse", "oxygen", "temperature", "glucose", "ecg", "growth chart", "body mass index", "workouts"]
        got = page_js(ASK % json.dumps(words), FILES, page() + tabs)
        for q in words:
            self.assertIn(["Records tabs", "Body and activity", "Records tab"], got[q], q)

    def test_everyday_words(self):
        tabs = ("for (const [t, w] of [['overview', 'Overview'], ['timeline', 'Timeline'], ['costs', 'Costs']]) { const n = document.createElement('a'); n.id = 'tab-' + t;"
                " n.textContent = w; document.body.append(n); SgNav.TABS.push(t); }")
        want = {"what i owe": "Bills", "undo upload": "Import history", "caregiver": "People", "family access": "People", "how i feel": "Journal",
                "next appointment": "Overview", "upcoming": "Overview", "download my records": "Export everything"}
        got = page_js(ASK % json.dumps([*want]), FILES, page() + tabs)
        for q, title in want.items():
            self.assertIn(title, [t for _, t, _ in got[q]], q)

    def test_log_out(self):
        for typed in ("log out", "logout", "sign out"):
            self.assertIn(["Actions", "Log out", "Your account"], search([typed])[typed])
        first = search(["log out", "logout", "sign out"])
        self.assertEqual(first["log out"][0][1], "Log out")
        for typed in ("logout", "sign out"):   # the other devices' first, as before
            self.assertEqual(first[typed][0][1], "Where you're signed in")
        self.assertEqual(pick("log out", "Log out", "CALLED"), ["log out"], "the menu's own, which asks about what isn't saved")


class Body(unittest.TestCase):
    FILES = ["util.js", "dates.js", "util-app.js", "health.js"]

    def test_a_sleep_stage_the_watch_didnt_send_isnt_said_as_none(self):
        says = lambda *nights: page_js(f"hStages({json.dumps([[0, 7, *n] for n in nights])}).replace(/\\s/g, ' ')", self.FILES, DOM_PAGE)
        self.assertEqual(says([1, 1.5, 4], [0, 0, 0]), "60 min deep · 90 min REM", "over the nights with stages")
        self.assertEqual(says([1, 0, 4], [.5, 0, 5]), "45 min deep")
        self.assertEqual(says([0, 0, 4]), "240 min light")
        self.assertEqual(says([0, 0, 0]), "")

    def test_an_average_a_day_leaves_out_today(self):
        got = page_js("(() => { const now = dayTs(zToday()), pts = [[now - 2 * 864e5, 8000], [now - 864e5, 6000], [now, 100]];"
                      " return [hDaysDone(pts), hDaysDone(pts.slice(2)), hDaysDone([])].map(xs => xs.map(p => p[1])); })()", self.FILES, DOM_PAGE)
        self.assertEqual(got, [[8000, 6000], [100], []], "today's alone is all there is to say")

    def test_a_reading_typed_in_says_how_its_put_right(self):
        says = lambda role, r: page_js(f"(x => x && [x.textContent, x.querySelectorAll('a').map(a => a.getAttribute('href'))])(hTypedFix([{json.dumps(r)}]))", self.FILES,
                                       DOM_PAGE + f"var PROFILE = {{id: 3, role: '{role}'}}, canEdit = () => PROFILE.role !== 'viewer';")
        text, links = says("editor", {"typed": True})
        self.assertIn("Type it again for the same date and time", text)
        self.assertEqual(links, ["sources.html?profile=3#manual", "sources.html?profile=3#history"])
        self.assertEqual([says("viewer", {"typed": True}), says("owner", {"home": True})], ["", ""])


class Dates(unittest.TestCase):
    def test_a_days_badge_follows_the_date_format(self):
        got = page_js("['mdy', 'dmy', 'ymd'].map(f => { useDates('UTC', f); return [dayBadge(dayTs('2026-01-03')), dayBadge(zdate(dayTs('2025-01-03')), 'Jan ’25')].map(b => b.map(x => x.textContent)); })",
                      ["util.js", "dates.js"], DOM_PAGE)
        month = [["Jan", "3"], ["Jan ’25", "3"]]
        self.assertEqual(got, [month, [b[::-1] for b in month], month])


class ClaimDrawer(unittest.TestCase):
    FILES = ["util.js", "dates.js", "util-app.js", "drawer.js"]
    PAGE = DOM_PAGE + """for (const id of ['drawer', 'dclose', 'dwide', 'dbody']) { const x = new N('div'); x.id = id; document.body.append(x); }
        var SgNav = {menu: () => ({})}, state = {}, DATA = {}, PROFILE = {id: 1, role: 'owner'}, DAY = 864e5, TERMS = null, explainTerm = id => TERMS && TERMS[id];"""

    def test_a_claims_day_has_no_time(self):
        got = page_js("[['claim', '2026-05-01T12:00:00'], ['rx', '2026-05-01T12:00:00'], ['rx', '2026-05-01T09:30:00'], ['visit', '2026-05-01T12:00:00']]"
                      ".map(([k, t]) => (useDates('UTC', 'mdy'), drawerWhen({k, t, ts: zParse(t), te: zParse(t)}).replace(/\\s/g, ' ')))", self.FILES, self.PAGE)
        self.assertEqual(got[:2], ["May 1, 2026"] * 2)
        self.assertIn("9:30 AM", got[2])
        self.assertIn("12:00 PM", got[3], "a visit at noon")

    def test_a_denied_claim_is_explained_by_its_own_word(self):
        says = lambda st, terms="null": page_js(f"(TERMS = {terms}, claimDeniedNote({json.dumps(st)}))", self.FILES, self.PAGE)
        terms = "{denied: {term: 'Denied', text: 'A claim declined.'}, 'provider-denied': {term: 'Provider denied', text: 'On a claim.'}}"
        self.assertEqual([says(st, terms) for st in ("denied", "provider denied")], ["Denied: a claim declined.", "Provider denied: on a claim."])
        self.assertEqual([says(st).split(" ", 2)[:2] for st in ("denied", "rejected", "provider denied")], [["The", "insurer"], ["The", "insurer"], ["Provider", "denied:"]])


class TypedIn(unittest.TestCase):
    def test_a_home_reading_saved_leaves_its_form_for_the_next(self):
        files = ["util.js", "dates.js", "util-app.js", "import-records.js", "import-manual.js"]
        saved = lambda *kinds, also="": page_js(f"""(async () => {{
            for (const k of {json.dumps(kinds)}) document.getElementById('manKind-' + k).click();
            for (const c of document.querySelectorAll('.man-item')) for (const i of c.querySelectorAll('input')) if (i.type === 'text') i.value = '7';
            for (let i = 0; i < 30; i++) {{ runTimers(); await null; }}
            document.getElementById('manSave').click(); for (let i = 0; i < 60; i++) {{ runTimers(); await null; }}
            return [document.getElementById('manMsg').textContent.slice(0, 5), document.querySelectorAll('.man-item').map(c => [c.dataset.kind, c.querySelectorAll('input').filter(i => i.value === '7').length]),
                    document.getElementById('manLabs').hidden{also}]; }})()""", files, DOM_PAGE + page_html("sources.html") + """
            var SgSources = {show() {}, ready: Promise.resolve(null)}, sanguityImport = {importCounts: () => "1 reading", undoable() {}, told() {}}, SgNav = {menu: x => x};
            { const x = new N('select'); x.id = 'profile'; document.body.append(x); x.value = '1'; }
            var fetch = async (path, o) => ({ok: true, status: 200, clone() { return this; }, json: async () => /manual$/.test(path) ? (JSON.parse(o.body).save
              ? {import_id: 5, counts: {typed: {home_bp: 1}}, series: [], rows: []} : {rows: [], units: [], items: JSON.parse(o.body).items.map((x, i) => ({n: i + 1, ok: true, says: "read", notes: [], fields: {}}))}) : {}});""")
        self.assertEqual(saved("home_bp"), ["Saved", [["home_bp", 0]], True])
        self.assertEqual(saved("home_bp", "payment"), ["Saved", [], False], "more than one kind: as the page opens")
        # the line says how many were saved, the toast what, not "Saved 1 record" again
        self.assertEqual(saved("home_bp", also=", document.getElementById('manMsg').textContent.split('.')[0], document.getElementById('sgStatus').textContent")[3:],
                         ["Saved 1 record", "Added: 1 reading."], "(the toast is announced where there's no list of them)")


class Timeline(unittest.TestCase):
    FILES = ["util.js", "dates.js", "util-app.js", "timeline.js"]

    def test_each_month_is_a_heading(self):
        got = page_js("""(() => { const day = k => ({key: k, ts: dayTs(k), rows: [{id: k, k: 'visit', title: 'Visit ' + k, ts: dayTs(k)}], n: 1});
            tlList = {days: ['2026-12-05', '2026-12-01', '2026-11-20'].map(day), at: 0, n: 0, mon: '', sec: null}; tlMore(9);
            return document.querySelectorAll('#list [role=heading]').map(h => [h.textContent, h.getAttribute('aria-level')]); })()""", self.FILES,
                      DOM_PAGE + "for (const id of ['list', 'tl', 'tlView', 'sortSeg', 'tlWork']) { const l = new N('div'); l.id = id; document.body.append(l); }"
                      "var state = {}, DATA = {}, SERIES = [], openFrom = () => {}, hideTip = () => {}; document.createDocumentFragment = () => new N('div');")
        self.assertEqual(got, [["December 2026", "4"], ["November 2026", "4"]], "under the list's own heading, an h3")


class Names(unittest.TestCase):
    def test_names_read_in_their_own_direction(self):
        import re
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            rule = re.search(r"^(.*)\{unicode-bidi:plaintext\}$", f.read(), re.M).group(1)
        for name in (">.n", ".tl-row>.t", ".jrow .t>b", ".pal-t", ".doc-t", ".dose-med", ".cell-btn", ".ec-p-part>p", "#dtitle"):
            self.assertIn(name, rule)


if __name__ == "__main__":
    unittest.main(verbosity=1)
