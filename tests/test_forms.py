#!/usr/bin/env python3
"""The app's forms: rows of a setting named, and the drawer's own forms refusing what's missing (www/js: medmine.js, requests.js, followups.js, family.js), run in node
over a small document (tests/pagejs.py DOM_PAGE): the reason is under the field it's about, which is marked and has focus,
both scrolled into sight; it goes as the field is typed in, and the next send's words are by the button again.

  python3 tests/test_forms.py
"""
import json, os, re, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tests.pagejs import DOM_PAGE, page_html, page_js   # noqa: E402

FILES = ["util.js", "dates.js", "util-app.js", "medmine.js", "requests.js", "followups.js", "family.js"]
PAGE = DOM_PAGE + r"""
var DATA = {familyHistory: [], medications: []}, PROFILE = {id: 1, name: "Sam"}, MEDS = [], ME = {}, state = {}, SENT = [];
var drawerHeld = () => false, drawerForget = () => {}, drawerNow = () => 1, drawerSaved = () => false, closeDrawer = () => {}, showDrawer = () => {}, drawerStill = null, canEdit = () => true;
var BODY = new N("div"), drawer = new N("aside"); drawer.setAttribute("class", "open"); document.body.append(BODY, drawer);
{ const k = new N("span"); k.id = "dkey"; document.body.append(k); }
var drawerHead = () => { BODY.replaceChildren(); return BODY; };
var mrFields = () => ({nodes: [], from: {}, given: () => false, read: () => null, fromSet: () => true}), wordsBox = () => [() => ({})];
var fetch = async (path, o) => { SENT.push(JSON.parse(o.body)); return {ok: false, status: 422, clone() { return this; }, json: async () => ({detail: "The server's reason."})}; };
var drawerBusy = () => () => {}, staleSaid = () => {};
"""
SHOWN = r"""(() => { const m = BODY.querySelector(".edit-msg"), f = document.activeElement, was = m.previousElementSibling;
  return {said: m.textContent, under: was === f, field: f.labels[0]?.textContent, invalid: f.getAttribute("aria-invalid"), described: (f.getAttribute("aria-describedby") || "").split(" ").includes(m.id) && !!m.id,
    sight: IN_SIGHT.includes(m) && IN_SIGHT.includes(f.labels[0]), last: m.parentNode.tagName === "form" && !m.nextElementSibling}; })()"""


def run(form, steps):
    """The form opened, then each step (code), what's shown after each."""
    body = "".join(f"{s}; for (let i = 0; i < 40; i++) await null; out.push({SHOWN});" for s in steps)
    return page_js(f"(async () => {{ const out = [], field = t => BODY.querySelectorAll('label').find(l => l.textContent === t), input = t => document.getElementById(field(t).getAttribute('for')),"
                   f" send = () => fire(BODY.querySelector('form'), 'submit'), type = (t, v) => {{ input(t).value = v; fire(input(t), 'input'); }}; {form}; {body} return [out, SENT]; }})()", FILES, PAGE)


class StartedAgain(unittest.TestCase):
    def test_a_medication_taken_again_isnt_said_to_be_stopped(self):
        """Its entry's or change's status is of the time before: said while it's stopped, not once it's started again."""
        got = page_js("""(() => { mrCurrent = m => m.spans.at(-1).open; const was = {from: "2026-11-01", to: "2026-11-20", stopped: true}, now = {from: "2026-12-15", open: true, again: true, ts: 1};
          const ch = {name: "Fictarin", dose: "1 daily", status: "Stopped", stop: "2026-11-20"};
          return [{own: ch}, {change: ch, listed: {spans: [was]}}].map(x => [[was], [was, now], [was, now, {...now, from: "2026-12-20", again: false}], [was, {...now, from: "2999-01-01"}]].map(spans => { const b = new N("div"); b.append(...medMineSection({key: "k", name: "Fictarin", spans, ...x}));
            return [b.textContent.includes("Status"), b.textContent.includes("1 daily")]; })); })()""", FILES, PAGE + "var drawerFacts = kv => el('p', {text: kv.map(x => x.join(' ')).join('; ')}), mrCurrent, mrStarted = m => m.spans.at(-1).open && !m.spans.at(-1).from.startsWith('2999'), medLead = m => m.spans.at(-1), medDoses = m => [];")
        self.assertEqual(got, [[[True, True], [False, True], [False, True], [True, True]]] * 2, "stopped; again; listed since; to start again")


class Refused(unittest.TestCase):
    def said_at(self, got, field, words):
        self.assertEqual(got, {"said": words, "under": True, "field": field, "invalid": "true", "described": True, "sight": True, "last": False})

    def test_add_a_medication(self):
        (none, typed, day, sent), out = run("medEditForm(null)", ["send()", "type('Name', 'Fictizol')", "type('Started', ''); send()", "type('Started', '2026-01-05'); send()"])
        self.said_at(none, "Name", "Give the medication's name.")
        self.assertEqual([typed["said"], typed["invalid"], typed["described"], typed["last"]], ["", None, False, True], "gone once the field is typed in")
        self.said_at(day, "Started", "Give the date it started.")
        self.assertEqual([sent["said"], sent["last"], sent["invalid"]], ["The server's reason.", True, None], "the server's words by the button")
        self.assertEqual([x["name"] for x in out], ["Fictizol"])

    def test_todays_date_filled_in_as_started_is_said(self):
        look = """(() => { const i = input('Started'), h = BODY.querySelectorAll('p').find(p => p.textContent.startsWith("Today's date is filled in"));
            return [h ? h.textContent : null, !!h && (i.getAttribute('aria-describedby') || '').split(' ').includes(h.id), i.getAttribute('aria-describedby')]; })()"""
        got = page_js(f"""(() => {{ const input = t => document.getElementById(BODY.querySelectorAll('label').find(l => l.textContent === t).getAttribute('for')), out = [];
            medEditForm(null); out.push({look}); input('Started').value = '2020-01-05'; fire(input('Started'), 'input'); out.push({look});
            medEditForm({{key: 'k', own: {{id: 1}}, name: 'Fictizol', spans: [{{from: '2026-01-05', to: null}}]}}); out.push({look}); return out; }})()""", FILES, PAGE)
        self.assertEqual(got[0][:2], ["Today's date is filled in: change it if it was started earlier.", True])
        self.assertEqual(got[1:], [[None, False, None]] * 2, "gone once the date is changed; none on one being edited")

    def test_how_often(self):
        # its fields as they are (meds.js)
        pre = PAGE.replace("var mrFields = () => ({nodes: [], from: {}, given: () => false, read: () => null, fromSet: () => true}), wordsBox", "var wordsBox").replace(", MEDS = []", "")
        self.assertNotEqual(pre, PAGE)
        press, amount = "[...BODY.querySelectorAll('button')].find(b => b.textContent === '%s').click()", "BODY.querySelectorAll('.mr-times input')[1]"
        for steps, words, after in ((press % "Sat", "Give at least one time of day.", ".mr-time"),
                                    ("BODY.querySelector('.mr-times input').value = '08:00'; " + amount + ".value = 'x'", "Amount at time 1 isn't a number above 0.", ".mr-time"),
                                    ("BODY.querySelector('.mr-times input').value = '08:00'; " + "; ".join(press % d for d in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")), "Pick at least one day.", ".mr-days")):
            got = page_js(f"""(async () => {{ medEditForm(null); const n = BODY.querySelectorAll('label').find(l => l.textContent === 'Name'); document.getElementById(n.getAttribute('for')).value = 'Fictizol';
                {steps}; fire(BODY.querySelector('form'), 'submit'); for (let i = 0; i < 40; i++) await null;
                const m = BODY.querySelector('.edit-msg'), f = document.activeElement, box = f.closest('{after}'), at = m.parentNode === box ? !m.nextElementSibling : m.previousElementSibling === box;
                const said = [m.textContent, at, f.getAttribute('aria-invalid'), (f.getAttribute('aria-describedby') || '').split(' ').includes(m.id), IN_SIGHT.includes(m)];
                {press % "Add another time"}; return [said, m.textContent, !m.nextElementSibling && m.parentNode.tagName === 'form', f.getAttribute('aria-invalid'), SENT]; }})()""", FILES + ["meds.js", "doserow.js", "ranges.js"], pre)
            self.assertEqual(got, [[words, True, "true", True, True], "Time 2 added.", True, None, []], words)

    def test_other_words_arent_left_under_a_field(self):
        got, _ = run("medEditForm({key: 'k', own: {id: 1}, name: 'Fictizol', spans: [{from: '2026-01-05', to: null}]})",
                     ["type('Name', ''); send()", "[...BODY.querySelectorAll('button')].find(b => b.textContent === 'Stopped today').click()"])
        self.said_at(got[0], "Name", "Give the medication's name.")
        self.assertTrue(got[1]["said"].startswith("Stopped "))
        self.assertEqual([got[1]["last"], got[1]["invalid"]], [True, None])

    def test_the_other_forms(self):
        for form, field, words in (("rqForm(null)", "Sent to", "Say who the request went to."), ("fuForm(null)", "What to do", "Say what the follow-up is."),
                                   ("famEditForm(null)", "Relative", "Say who the relative is (mother, brother…).")):
            (got,), out = run(form, ["send()"])
            self.said_at(got, field, words)
            self.assertEqual(out, [], form)

    def test_the_day_it_stopped(self):
        (got,), _ = run("globalThis.medStopFrom = m => m.spans[0].from; mmTakingForm({key: 'k', name: 'Fictizol', spans: [{from: '2026-01-05', to: null}]}, true)", ["type('The day it stopped', ''); send()"])
        self.said_at(got, "The day it stopped", "Give the day.")

    def test_stopped_taking_says_whether_the_day_is_still_to_come(self):
        _, out = run("globalThis.medStopFrom = m => m.spans[0].from; mmTakingForm({key: 'k', name: 'Fictizol', spans: [{from: '2026-01-05', to: null}]}, true)",
                     ["send()", "type('The day it stopped', isoDay(Date.now() + 3 * 864e5)); send()", "type('The day it stopped', '2026-02-05'); send()"])
        self.assertEqual([x["ahead"] for x in out], [False, True, False])


class Rows(unittest.TestCase):
    """A setting's rows (settings.js rowsEditor: lab names, workouts, milestones)."""
    def test_each_row_is_named(self):
        named = "[...document.querySelectorAll('[role=group]')].map(r => r.getAttribute('aria-label'))"
        got = page_js(f"""(() => {{ const out = [], r = milestonesEditor([{{date: '2026-01-05', label: 'Surgery'}}, {{date: '2026-02-05', label: ''}}], () => {{}}, false);
            document.body.append(r.node); out.push({named});
            const name = document.querySelectorAll('[data-k=label]')[1]; name.value = 'Therapy'; fire(name, 'input'); out.push({named});
            document.querySelector('[aria-label="Remove this row"]').click(); out.push({named});
            document.querySelector('.set-add button').click(); out.push({named}); return out; }})()""",
                      ["util.js", "dates.js", "util-app.js", "groups.js", "settings.js"], DOM_PAGE)
        self.assertEqual(got, [["Row 1: Surgery", "Row 2"], ["Row 1: Surgery", "Row 2: Therapy"], ["Row 1: Therapy"], ["Row 1: Therapy", "Row 2"]])


class Deleting(unittest.TestCase):
    def test_a_documents_delete_says_its_for_good(self):
        said = page_js("""(async () => { let asked; ask = async o => { asked = o; return false; }; state.tab = "documents";
            const p = docDeletePart({title: "Letter"}, {url: "api/profiles/1/documents/7"}); document.body.append(...p.part.filter(x => x.nodeType));
            document.querySelector(".btn.danger").click(); for (let i = 0; i < 20; i++) await null; return [asked.title, asked.message]; })()""",
                       ["util.js", "dates.js", "util-app.js", "drawer.js"], DOM_PAGE + """
for (const id of ["drawer", "dclose", "dwide", "dbody"]) { const x = new N("div"); x.id = id; document.body.append(x); }
var SgNav = {menu: () => ({})}, state = {}, DATA = {}, PROFILE = {id: 1, role: "owner"}, docDeletable = () => "ok";""")
        self.assertEqual(said, ["Delete Letter?", "Its file and the text found in it go too. This can't be undone."])

    def test_deleting_a_profile_says_what_goes_and_what_stays(self):
        said = page_js("""(() => { let box; dangerZone = o => { box = o; return {node: null}; }; profileDelete({id: 1, name: "Sam"}); return box.says("Sam").textContent; })()""",
                       ["util.js", "dates.js", "util-app.js", "profile-card.js"], DOM_PAGE + "var ME = {offsite_kept: null};")
        self.assertIn("The files uploaded here go too. Your original exports stay where you keep them: on your own computer, or in the server's records folder. "
                      "Backups made before now stay as well.", said)

    def test_once_deleted_it_says_the_page_shows_another(self):
        got = page_js("""(async () => { let box; dangerZone = o => { box = o; return {node: null}; }; profileGone = async () => {}; fresh = f => f();
              profileDelete({id: 2, name: "Sam"}); const say = async () => { await box.run("Sam"); runTimers(); return document.getElementById("sgStatus").textContent; };
              const more = await say(); ME.profiles = [{id: 2}]; return [more, await say()]; })()""",
                      ["util.js", "dates.js", "util-app.js", "profile-card.js"],
                      DOM_PAGE + "var ME = {offsite_kept: null, profiles: [{id: 1}, {id: 2}]}, call = async () => null, forgetProfiles = () => {};")
        self.assertEqual(got, ["Deleted “Sam”. This page now shows another of your profiles.", "Deleted “Sam”."])


class Guide(unittest.TestCase):
    def test_the_last_steps_words_on_supply_are_folded(self):
        got = page_js("(p => [p.parentNode.tagName, p.parentNode.hasAttribute('open'), p.parentNode.firstChild.textContent])(document.getElementById('doneSupply'))",
                      [], DOM_PAGE + page_html("guide.html"))
        self.assertEqual(got, ["details", False, "Keeping count of a medication's supply"])

    def test_typing_records_in_after_a_refused_file_keeps_the_way_back(self):
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            link = re.search(r"function typeInLink\(pid, label\) \{.*?\n  \}", f.read(), re.S).group(0)
        href = "(() => { const node = el; " + link + " return typeInLink(3, 'Type records in').getAttribute('href'); })()"
        self.assertEqual(page_js(href, ["util.js"], DOM_PAGE + page_html("guide.html")), "sources.html?profile=3&guide=records#manual")
        self.assertEqual(page_js(href, ["util.js"], DOM_PAGE), "sources.html?profile=3#manual")


class Password(unittest.TestCase):
    """Settings' Password (account.js), a one-time password's replacing too."""
    def refused(self, press, status=400, words="Use at least 12 characters."):
        return page_js(f"""(async () => {{ acctLock(); const v = id => document.getElementById(id), type = (id, t) => {{ v(id).value = t; fire(v(id), "input"); }}, wait = async () => {{ for (let i = 0; i < 20; i++) await null; }};
            const hint = () => v("pwHint").textContent, before = hint(); type("pwNew", "teapot12"); type("pwNew2", "teapot12"); const typed = hint(); v("{press}").focus();
            fire(v("pwForm"), "submit"); await wait(); const n = v("pwNew"), e = v("pwErr");
            const out = [before, typed, e.textContent, e.previousElementSibling === n.closest("label"), n.getAttribute("aria-invalid"), (n.getAttribute("aria-describedby") || "").split(" ").sort(), document.activeElement.id, v("pwMsg").textContent];
            type("pwNew", "a much longer one"); out.push(hint()); return out; }})()""",
                       ["util.js", "dates.js", "util-app.js", "groups.js", "account.js"], DOM_PAGE + page_html("settings.html") + f"""
document.querySelector("#pwForm [type=submit]").id = "go"; document.getElementById("password").hidden = false;
var ME = {{user: {{must_change_pw: true}}, password_min: 12}}, SgNav = {{lock() {{}}}}, say = (s, t, bad) => sayIn(document.querySelector(s), t, bad), sideFound = () => {{}};
var call = async (path, how) => {{ if (how !== "POST") return {{}}; throw Object.assign(new Error({json.dumps(words)}), {{status: {status}}}); }};""")

    def test_a_new_password_refused_says_so_at_its_field(self):
        got = self.refused("go")
        self.assertEqual(got, ["At least 12 characters. A few unrelated words make a strong password you can remember.0 of 12",
                               "At least 12 characters. A few unrelated words make a strong password you can remember.8 of 12",
                               "Use at least 12 characters.", True, "true", ["pwErr", "pwHint"], "pwNew", "",
                               "At least 12 characters. A few unrelated words make a strong password you can remember. Long enough"])
        self.assertEqual(self.refused("pwNew2")[2:7], got[2:6] + ["pwNew2"], "sent by Enter: focus stays where it was")
        self.assertEqual(self.refused("go", 429, "Too many wrong passwords.")[2:8:5], ["", "Too many wrong passwords."], "what isn't about it, by the button")


class ShareLinks(unittest.TestCase):
    def test_a_local_address_is_said_before_the_link_is_made(self):
        def form(at, base=None, sharing=None, then=""):
            got = {"links": [], "labs": [], "sections": [{"id": "visits", "label": "Visits", "what": "each one"}], "sharing": sharing and {"address": sharing}, **({"base": base} if base else {})}
            return page_js(f"""(async () => {{ const p = shareLinksPanel({{id: 1, name: "Sam"}}, {{open: true}}); document.body.append(p); for (let i = 0; i < 20; i++) await null;
                [...document.querySelectorAll("button")].find(b => b.textContent === "New share link").click(); for (let i = 0; i < 20; i++) await null; {then};
                const n = document.querySelector(".share-form .local-note"); return n && [n.parentNode.textContent, n.parentNode.querySelectorAll("a").map(a => a.getAttribute("href"))]; }})()""",
                           ["util.js", "dates.js", "util-app.js", "share-links.js"], DOM_PAGE + f"location.href = {json.dumps(at)}; var ME = {{user: {{is_admin: true}}}}, call = async () => ({json.dumps(got)}), when = () => 'Jan 5';")
        said, to = form("http://192.168.1.20:8740/sharing.html")
        self.assertIn("Someone outside, like a doctor's office, can't open it.", said)
        self.assertIn("Or print or download a visit summary to hand over instead.", said)
        self.assertEqual(to[-1], "#summary")
        self.assertIsNone(form("https://records.example.com/sharing.html"))
        self.assertIsNone(form("http://192.168.1.20:8740/sharing.html", base="https://records.example.com/"), "made at the public address, whatever this page's is")
        self.assertIsNone(form("http://192.168.1.20:8740/sharing.html", sharing="https://share.example.org"), "ticked to open from the internet")
        said, _ = form("http://192.168.1.20:8740/sharing.html", sharing="https://share.example.org",
                       then="const i = document.querySelectorAll('.share-form input[type=checkbox]').at(-1); i.checked = false; fire(i, 'change')")
        self.assertIn("tick “Can be opened from the internet” in this form.", said)

    def test_the_profiles_name_is_shown_only_when_typed_in(self):
        got = {"links": [], "labs": [], "sections": [{"id": "visits", "label": "Visits", "what": "each one"}], "sharing": None}
        said = page_js(f"""(async () => {{ const p = shareLinksPanel({{id: 1, name: "Sam Rivers (fictional)"}}, {{open: true}}); document.body.append(p); for (let i = 0; i < 20; i++) await null;
            [...document.querySelectorAll("button")].find(b => b.textContent === "New share link").click(); for (let i = 0; i < 20; i++) await null;
            const f = document.querySelector('.share-form'), seen = f.querySelectorAll('input')[1], hint = document.getElementById('sl-seen-1'), sees = f.querySelector('.share-sees');
            const now = () => [seen.value, hint.hidden, sees.textContent.match(/the name “(.*?)”/)[1]], first = now();
            seen.value = 'Sam'; fire(seen, 'input'); const typed = now(); f.dispatchEvent(new Ev('submit')); for (let i = 0; i < 20; i++) await null; return [first, typed, SENT.seen_as]; }})()""",
            ["util.js", "dates.js", "util-app.js", "share-links.js"], DOM_PAGE + f"var SENT = null, ME = {{user: {{is_admin: true}}}}, call = async (p, m, b) => {{ if (b) SENT = b; return {json.dumps(got)}; }}, when = () => 'Jan 5';")
        self.assertEqual(said, [["Patient", False, "Patient"], ["Sam", True, "Sam"], "Sam"])

    def test_the_note_is_the_buttons_too(self):
        got = {"links": [], "labs": [], "sections": [{"id": "visits", "label": "Visits", "what": "each one"}], "sharing": {"address": "https://share.example.org"}}
        side = "(() => { const s = document.querySelector('.share-side'), n = s.querySelector('.share-reach'), b = s.querySelector('button[type=submit]'); return [[...s.children].map(c => c.getAttribute('class')), n.hidden, b.getAttribute('aria-describedby') === n.id && !!n.id]; })()"
        ticked, off, said = page_js(f"""(async () => {{ const p = shareLinksPanel({{id: 1, name: "Sam"}}, {{open: true}}); document.body.append(p); for (let i = 0; i < 20; i++) await null;
            [...document.querySelectorAll("button")].find(b => b.textContent === "New share link").click(); for (let i = 0; i < 20; i++) await null; const was = {side};
            const i = document.querySelectorAll('.share-form input[type=checkbox]').at(-1); i.checked = false; runTimers(); fire(i, 'change'); runTimers();
            return [was, {side}, document.getElementById('sgStatus').textContent]; }})()""", ["util.js", "dates.js", "util-app.js", "share-links.js"],
            DOM_PAGE + f"location.href = 'http://192.168.1.20:8740/sharing.html'; var ME = {{user: {{is_admin: true}}}}, call = async () => ({json.dumps(got)}), when = () => 'Jan 5';")
        self.assertEqual(ticked, [["share-reach", "share-sees", "row"], True, True], "what a holder sees stays right over the button")
        self.assertEqual(off[1:], [False, True])
        self.assertTrue(said.startswith("This link uses a local address"), said)


class Taps(unittest.TestCase):
    """What a phone shows after a tap (util.js's tooltips), and a form's choices to tick (app.css)."""
    def test_no_tooltip_on_focus_a_tap_moved(self):
        got = page_js("""(() => { const out = [], b = el("button", {"data-tip": "Close (Esc)"}), a = el("a", {}); document.body.append(a, b);
            const fire = (target, type, more) => (ON[type] || []).forEach(f => f({type, target, stopPropagation() {}, ...more}));
            const tip = () => { fire(b, "focusin"); const t = document.getElementById("sgTip"), on = !!t && t.shown === true; fire(b, "focusout"); return on; };
            fire(a, "keydown", {key: "Tab"}); out.push(tip()); fire(a, "pointerdown", {pointerType: "touch"}); out.push(tip());
            fire(a, "keydown", {key: "Tab"}); out.push(tip()); fire(a, "pointerdown", {pointerType: "mouse"}); out.push(tip()); return out; })()""", ["util.js"], DOM_PAGE + """
var ON = {}; document.addEventListener = (t, f) => { (ON[t] ||= []).push(f); }; CSS.supports = () => true; N.prototype.showPopover = function () { this.shown = true; }; N.prototype.hidePopover = function () { this.shown = false; };
{ const is = N.prototype.is; N.prototype.is = function (q) { return q === ":popover-open" ? !!this.shown : is.call(this, q.replace(":focus-visible", "")); }; }""")
        self.assertEqual(got, [True, False, True, True])

    def test_a_choice_not_ticked_shows_its_box(self):
        with open(os.path.join(ROOT, "www", "css", "app.css"), encoding="utf-8") as f:
            css = f.read()
        rule = css[css.index(".jform .toggle:has(>input:not(:checked))::before{"):].split("}")[0]
        self.assertIn("border:1px solid currentColor", rule)
        self.assertIn('content:""', rule)


class PeriodBar(unittest.TestCase):
    def test_none_over_a_profile_with_no_records(self):
        with open(os.path.join(ROOT, "www", "js", "app.js"), encoding="utf-8") as f:
            src = f.read()
        code = "\n".join(re.search(p, src, re.S).group(0) for p in (r"function periodBar\(.*?\n}", r"const recordless = .*?;", r"const periodless = .*?;") if re.search(p, src, re.S))
        got = page_js("""[["labs", 0], ["costs", 0], ["medications", 0], ["health", 0], ["labs", 1], ["overview", 1]].map(([t, n]) => {
            state.tab = t; DATA.events = Array(n).fill({}); periodBar(); return bar.style.display; })""", [],
                      "var bar = {style: {}}, state = {}, booted = false, MEDS = [], WATCH = null, CYCLE = [], DOSES = [], $ = () => bar; DATA = {imports: {}, events: [], labs: []};" + code)
        self.assertEqual(got, ["none"] * 4 + ["", "none"])
        for what, more in (("bills only", "DATA.oop = {bills: [{id: 1, service: '2023-03-01'}]}"), ("payments only", "DATA.outOfPocket = {payments: [{d: '2023-03-01', amount: 5}]}"),
                           ("cycle records only", "CYCLE = [{k: 'cycle', t: '2023-03-01'}]"), ("doses only", "DOSES = [{t: '2023-03-01T08:00'}]")):
            with self.subTest(what):
                self.assertEqual(page_js("state.tab = 'costs', periodBar(), bar.style.display", [], "var bar = {style: {}}, state = {}, booted = false, MEDS = [], WATCH = null, CYCLE = [], DOSES = [], $ = () => bar;"
                                         f" DATA = {{imports: {{}}, events: [], labs: []}}; {more};" + code), "", "older ones are reached by its All")


class UndoAsks(unittest.TestCase):
    def test_a_records_request_that_stays_received_is_said(self):
        with open(os.path.join(ROOT, "www", "js", "import-jobs.js"), encoding="utf-8") as f:
            fn = re.search(r"  function undoAsks\(e\) \{.*?\n  }\n", f.read(), re.S).group(0)
        none, one, two = page_js("[0, 1, 2].map(requests => undoAsks({origin: 'upload', label: 'FHIR', counts: {}, requests}))", [],
                                 "var importCounts = () => 'No records', plural = (n, w) => n + ' ' + w[n === 1 ? 0 : 1];" + fn)
        self.assertNotIn("request", none)
        self.assertIn("The records request linked to it stays marked received: change its status if you're still waiting for records.", one)
        self.assertIn("The 2 records requests linked to it stay marked received", two)

    def test_import_history_asks_with_the_request_as_it_is_now(self):
        with open(os.path.join(ROOT, "www", "js", "import-history.js"), encoding="utf-8") as f:
            fn = re.search(r"  async function confirmUndo\(e, opener\) \{.*?\n  }\n", f.read(), re.S).group(0)
        got = page_js("""(async () => { const out = []; for (const [was, now] of [[undefined, 1], [1, undefined]]) { NOW = {id: 1, at: 5, state: "active", requests: now};
            await confirmUndo({id: 1, at: 5, state: "active", requests: was}, null); out.push(ASKED.requests ?? 0); } return out; })()""", [],
                      "var NOW, ASKED, PID = 1, call = async () => ({imports: [NOW]}), ask = async () => false, sanguityImport = {undoAsks: e => { ASKED = e; return ''; }};" + fn)
        self.assertEqual(got, [1, 0], "linked, or set back to waiting, since the list was read")


class Install(unittest.TestCase):
    """Settings' Install for an admin without a second factor (admin.js)."""
    FILES = ["util.js", "dates.js", "util-app.js", "groups.js", "admin.js"]

    def run_js(self, expr, me):
        pre = (DOM_PAGE + page_html("settings.html") + f"var ME = {json.dumps(me)}, SET_NAV = {{again() {{}}}}, call = async () => LISTED, LISTED = [], say = () => {{}}, cancelReauth = () => {{}}, plural = (n, w) => n + w;"
               "for (const s of document.querySelectorAll('.card')) s.hidden = false;")
        return page_js(f"(async () => {{ {expr} }})()", self.FILES, pre)

    def test_whats_missing_is_said_once_a_group(self):
        got = self.run_js("""adminGate(); return SG_PAGES.settings.groups.filter(g => g.admin).map(g => { const on = g.has.map(id => document.getElementById(id)).filter(c => !c.hidden);
            return [g.id, on.map(c => c.id), on.filter(c => c.checkVisibility() && c.textContent.includes("two-factor sign-in (the authenticator app)")).length,
              on.flatMap(c => c.querySelectorAll("a").filter(a => a.checkVisibility() && a.getAttribute("href") === "#security")).length]; })""",
                          {"user": {"id": 1, "is_admin": True, "admin_needs_two_factor": True}, "connected_sources": True})
        self.assertEqual(got, [["general", ["gen-instance"], 1, 1], ["accounts", ["users"], 1, 1], ["backups", ["backups"], 1, 1], ["logs", ["logging"], 1, 1],
                               ["connected", ["cs-switch"], 1, 1], ["outside", ["outside"], 0, 0], ["install-about", ["install-about"], 1, 1]])

    def test_a_server_name_typed_and_not_saved_counts_as_a_change(self):
        got = page_js("""(async () => { const out = [], card = document.getElementById("gen-instance"), wait = async () => { for (let i = 0; i < 20; i++) await null; };
            const now = () => [document.getElementById("giName").value, card.getAttribute("data-dirty"), document.getElementById("giName").closest(".set-row").classList.contains("set-changed")];
            const type = v => { const n = document.getElementById("giName"); n.value = v; fire(n, "input"); };
            await loadGenInstance(); out.push(now()); type("Home"); out.push(now()); giDraw("Checked."); out.push(now());
            giNameDiscard(); out.push(now()); type("Home"); const m = document.createElement("span"); await giNameSave(m, false); await wait(); out.push(now(), m.textContent, SENT);
            type("Home lab"); type("Home"); out.push(now()); return out; })()""",
                      ["util.js", "dates.js", "util-app.js", "groups.js", "gen-instance.js"], DOM_PAGE + page_html("settings.html") + """
var ME = {}, SENT = [], NAME = "", bkLastSay = () => {}, guRow = () => null, fresh = f => f();
var call = async (path, how, body) => { if (how === "PUT") { NAME = body.value.trim(); SENT.push([path, body.value]); return {}; }
  return {name: NAME, updates: {on: false}, defaults: {}, date_formats: {}, units: {}}; };""")
        self.assertEqual(got[:5], [["", None, False], ["Home", "1", True], ["Home", "1", True], ["", None, False], ["Home", None, False]],
                         "typed: a change of the group's bar, which asks before leaving; kept while the card is drawn again; discarded, saved")
        self.assertEqual(got[5:], ["This server is called “Home”.", [["settings/install/instance.name", "Home"]], ["Home", None, False]])

    def test_the_first_second_account_is_warned_of(self):
        one, two = {"id": 1, "username": "sam", "is_admin": True, "oidc": [], "sessions": 1}, {"id": 2, "username": "alex", "oidc": [], "sessions": 0}
        for users, two_factor, shown in (([one], False, True), ([one], True, False), ([one, two], True, False)):
            got = self.run_js(f"""LISTED = {json.dumps(users)}; loadOwnerless = async () => {{}}; accountsZone = () => {{}}; userMenu = () => ""; await loadUsers();
                const n = document.getElementById("userSolo"); return [n.checkVisibility(), n.textContent.replace(/\\s+/g, " ").trim(), document.querySelector("#userNew [type=submit]").getAttribute("aria-describedby")];""",
                              {"user": {"id": 1, "is_admin": True, "two_factor": two_factor}})
            self.assertEqual(got[0], shown, (len(users), two_factor))
            self.assertIn("Once there's a second account, you need two-factor sign-in", got[1])
            self.assertEqual(got[2], "userSolo")


if __name__ == "__main__":
    unittest.main(verbosity=1)
