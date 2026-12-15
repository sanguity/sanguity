"""node's view of the page's scripts for tests: page_js evaluates an expression with www/js's files loaded as the page loads
them, ROW_PAGE and SHEET_PAGE the stubs a dose row and its log form reach (moved from test_med_log.py, household 3, #1669)."""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def page_js(expr, files, pre=""):
    """expr evaluated in node with www/js's files loaded as the page loads them (one scope), the page's other globals
    they need at load stubbed, as JSON once it settles; pre: code run before them (more of the page's globals, stubbed)."""
    import subprocess
    js = ("const vm = require('vm'), fs = require('fs');"
          "const ctx = vm.createContext({setInterval: () => 0, document: {addEventListener() {}}, CHART_LAYERS: [], TL_LANES: {},"
          " $: () => null, storeOn: () => {}, DATA: {}, URL});"
          "vm.runInContext(process.env.PAGE_PRE || '', ctx);"
          "for (const f of process.argv.slice(1, -1)) vm.runInContext(fs.readFileSync(f, 'utf8'), ctx, {filename: f});"
          "Promise.resolve(vm.runInContext(process.argv.at(-1), ctx)).then(v => console.log(JSON.stringify(v)));")
    r = subprocess.run(["node", "-e", js, *(os.path.join(ROOT, "www", "js", f) for f in files), expr], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "PAGE_PRE": pre})
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


# PAGE's stubs a row reaches, and api answering only when told (ANSWER(status, body)); no PROFILE, MEDS, DOSES, state,
# canEdit, storePut or OFFLINE
ROW_PAGE = ("var el = (tag, attrs, ...kids) => { const x = {tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k != null && k !== false)};"
            " Object.defineProperty(x, 'classList', {value: {add: c => { x.attrs.class = ((x.attrs.class || '') + ' ' + c).trim(); }}}); return x; };"
            "var ckDose = () => null, icon = n => ({icon: n}), SgNav = {menu: x => x},"
            " sayIn = (m, t, bad) => SAID.push([t, !!bad]), SAID = [], announce = () => {}, CSS = {escape: s => s},"
            " toast = (t, o) => (TOAST = {t, o}, {close() {}}), TOAST = null, CALLS = [];"
            "var api = (p, o) => (CALLS.push([p, o.method, o.body ? JSON.parse(o.body) : null]), new Promise(r => {"
            " ANSWER = (status, body) => r({ok: status < 400, status, json: async () => body}); })), ANSWER = null, SAVED = [], SHEETS = [], NEWDAY = [];"
            " document.activeElement = null; document.querySelector = () => null;")
# ROW_PAGE with an el() a form needs: each node's id, value, dataset (its data-* attrs), children (its elements), append,
# setAttribute (as a string), removeAttribute, addEventListener, focus (FOCUS: the last focused) and querySelector for
# the chosen radio; uidNext's ids "u1"
SHEET_PAGE = ROW_PAGE + (
    "el = (tag, attrs, ...kids) => { attrs = attrs || {}; const k = kids.flat(Infinity).filter(c => c != null && c !== false);"
    " const x = {tag, attrs, kids: k, id: attrs.id, value: '', children: k.filter(c => typeof c === 'object'),"
    "  dataset: Object.fromEntries(Object.entries(attrs).filter(([n]) => n.startsWith('data-')).map(([n, v]) => [n.slice(5), v])),"
    "  append(...a) { for (const c of a.flat(Infinity)) { x.kids.push(c); if (typeof c === 'object') x.children.push(c); } },"
    "  setAttribute(n, v) { x.attrs[n] = String(v); }, removeAttribute(n) { delete x.attrs[n]; }, addEventListener() {}, focus() { FOCUS = x; },"
    "  querySelector(q) { if (q !== '[aria-checked=true]') return null;"
    "   const go = y => !y || typeof y !== 'object' ? null : y.attrs && y.attrs['aria-checked'] === 'true' ? y : (y.kids || []).reduce((a, c) => a || go(c), null);"
    "   return x.kids.reduce((a, c) => a || go(c), null); }};"
    " Object.defineProperty(x, 'classList', {value: {add: c => { x.attrs.class = ((x.attrs.class || '') + ' ' + c).trim(); }}}); return x; };"
    "var uidNext = () => 'u1', FOCUS = null, SENT = [];")
