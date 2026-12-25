"""node's view of the page's scripts for tests: page_js evaluates an expression with www/js's files loaded as the page loads
them, ROW_PAGE and SHEET_PAGE the stubs a dose row and its log form reach (moved from test_med_log.py, household 3, #1669)."""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def page_js(expr, files, pre=""):
    """expr evaluated in node with www/js's files loaded as the page loads them (one scope), the page's other globals
    they need at load stubbed, as JSON once it settles; pre: code run before them (more of the page's globals, stubbed)."""
    import subprocess
    js = ("const vm = require('vm'), fs = require('fs');"
          "const ctx = vm.createContext({setInterval: () => 0, queueMicrotask, document: {addEventListener() {}}, CHART_LAYERS: [], TL_LANES: {},"
          " $: () => null, storeOn: () => {}, DATA: {}, URL});"
          "vm.runInContext(fs.readFileSync(0, 'utf8'), ctx);"
          "for (const f of process.argv.slice(1, -1)) vm.runInContext(fs.readFileSync(f, 'utf8'), ctx, {filename: f});"
          "Promise.resolve(vm.runInContext(process.argv.at(-1), ctx)).then(v => console.log(JSON.stringify(v)));")
    r = subprocess.run(["node", "-e", js, *(os.path.join(ROOT, "www", "js", f) for f in files), expr], capture_output=True, text=True, timeout=60,
                       input=pre)   # (pre on stdin: the whole explanations file is too long for an argument or a variable)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


def explain_js(expr, files, pre=""):
    """page_js with the explanations' own part of util-app.js (its last: the indexes, the fixed words, a unit's key)
    loaded before pre and files, for explain.js and words.js, which need nothing else of it at load"""
    with open(os.path.join(ROOT, "www", "js", "util-app.js"), encoding="utf-8") as f:
        src = f.read()
    return page_js(expr, files, src[src.index("let TEST_PAGES = null;"):] + pre)


# PAGE's stubs a row reaches, and api answering only when told (ANSWER(status, body)); no PROFILE, MEDS, DOSES, state,
# canEdit, storePut or OFFLINE
ROW_PAGE = ("var el = (tag, attrs, ...kids) => { const x = {tag, attrs: attrs || {}, kids: kids.flat(Infinity).filter(k => k != null && k !== false)};"
            " Object.defineProperty(x, 'classList', {value: {add: c => { x.attrs.class = ((x.attrs.class || '') + ' ' + c).trim(); }}}); return x; };"
            "var ckDose = () => null, icon = n => ({icon: n}), SgNav = {menu: x => x},"
            " sayIn = (m, t, bad) => SAID.push([t, !!bad]), SAID = [], announce = () => {}, CSS = {escape: s => s},"
            " noServer = () => \"Couldn't reach the server: check the connection and try again.\","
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
# a small document for scripts that draw with util.js's own el(): elements with their attributes, children, text, classes
# and listeners, found by simple selectors (a tag, .class, #id, [attr=value], :not() of one, "a b", "a > b", "a, b"). A
# page's own elements are made by a test (document.body.append(el(…))); fire(x, type, more) sends x an event, which
# bubbles; focus() sets document.activeElement. Nothing is laid out: IN_SIGHT lists what was scrolled into sight
DOM_PAGE = r"""
class Ev { constructor(type, more) { Object.assign(this, {type}, more); } preventDefault() { this.defaultPrevented = true; } stopPropagation() { this.stopped = true; } stopImmediatePropagation() { this.stopped = true; } }
const IN_SIGHT = [];
class N {
  constructor(tag, text) { this.nodeType = tag ? 1 : 3; this.tagName = tag; this.kids = []; this.attrs = {}; this.first = {}; this.on = {}; this.style = {setProperty() {}}; this.parentNode = null; this.data = text; this.own = {};
    const me = this, dash = k => "data-" + k.replace(/[A-Z]/g, c => "-" + c.toLowerCase());
    this.dataset = new Proxy({}, {get: (t, k) => typeof k === "string" ? me.attrs[dash(k)] : undefined, set: (t, k, v) => { me.attrs[dash(k)] = String(v); return true; },
      deleteProperty: (t, k) => { delete me.attrs[dash(k)]; return true; }, has: (t, k) => dash(k) in me.attrs});
    const cls = () => (me.attrs.class || "").split(" ").filter(Boolean), put = xs => { me.attrs.class = xs.join(" "); };
    this.classList = {contains: c => cls().includes(c), add: (...c) => put([...new Set([...cls(), ...c])]), remove: (...c) => put(cls().filter(x => !c.includes(x))),
      toggle: (c, on = !cls().includes(c)) => { put(on ? [...new Set([...cls(), c])] : cls().filter(x => x !== c)); return on; }}; }
  get children() { return this.kids.filter(k => k.nodeType === 1); } get childNodes() { return this.kids; }
  get firstChild() { return this.kids[0] || null; } get lastChild() { return this.kids.at(-1) || null; } get parentElement() { return this.parentNode; }
  get isConnected() { return this === document.body || !!this.parentNode && this.parentNode.isConnected; }
  sib(d) { const s = this.parentNode ? this.parentNode.children : [], i = s.indexOf(this); return i < 0 ? null : s[i + d] || null; }
  get lastElementChild() { return this.children.at(-1) || null; } get nextElementSibling() { return this.sib(1); } get previousElementSibling() { return this.sib(-1); }
  get textContent() { return this.nodeType === 3 ? this.data : this.kids.map(k => k.textContent).join(""); }
  set textContent(v) { this.kids = []; if (v !== "") this.append(String(v)); }
  take(xs) { return xs.map(x => { const n = x && x.nodeType ? x : new N(null, String(x)); if (n.parentNode) n.remove(); n.parentNode = this; return n; }); }
  append(...xs) { const n = this.take(xs); this.kids.push(...n); } prepend(...xs) { const n = this.take(xs); this.kids.unshift(...n); } appendChild(x) { this.append(x); return x; }
  replaceChildren(...xs) { for (const k of this.kids) k.parentNode = null; this.kids = []; this.append(...xs); }
  remove() { if (this.parentNode) this.parentNode.kids = this.parentNode.kids.filter(k => k !== this); this.parentNode = null; }
  replaceWith(...xs) { const p = this.parentNode, i = p.kids.indexOf(this); this.remove(); p.kids.splice(i, 0, ...p.take(xs)); }
  after(...xs) { const p = this.parentNode, n = p.take(xs); p.kids.splice(p.kids.indexOf(this) + 1, 0, ...n); }
  before(...xs) { const p = this.parentNode, n = p.take(xs); p.kids.splice(p.kids.indexOf(this), 0, ...n); }
  setAttribute(k, v) { this.attrs[k] = String(v); } getAttribute(k) { return this.attrs[k] ?? null; } hasAttribute(k) { return k in this.attrs; } removeAttribute(k) { delete this.attrs[k]; } toggleAttribute(k, on = !(k in this.attrs)) { if (on) this.attrs[k] = ""; else delete this.attrs[k]; }
  get value() { return this.own.value ?? (this.tagName === "select" ? (this.children.find(o => "selected" in o.attrs) || this.children[0])?.value ?? "" : this.tagName === "option" ? this.attrs.value ?? this.textContent : this.attrs.value ?? (this.tagName === "textarea" ? this.textContent : "")); }
  set value(v) { this.own.value = String(v); }
  get checked() { return this.own.checked ?? "checked" in this.attrs; } set checked(v) { this.own.checked = !!v; }
  get tabIndex() { return +(this.attrs.tabindex ?? -1); } set tabIndex(v) { this.attrs.tabindex = String(v); }
  get validity() { return {badInput: false}; } get labels() { return document.body.all().filter(l => l.tagName === "label" && (l.attrs.for && l.attrs.for === this.id || l.contains(this))); }
  checkVisibility() { for (let x = this; x; x = x.parentNode) if (x.hidden) return false; return this.isConnected; }
  scrollIntoView() { IN_SIGHT.push(this); } focus() { document.activeElement = this; } select() {} click() { fire(this, "click"); }
  contains(x) { for (; x; x = x.parentNode) if (x === this) return true; return false; }
  addEventListener(t, f, o) { ((o === true || o?.capture ? this.first : this.on)[t] ||= []).push(f); } removeEventListener() {}
  dispatchEvent(ev) { ev.target ||= this; const up = []; for (let x = this; x; x = x.parentNode) up.unshift(x); for (const x of up) for (const f of x.first[ev.type] || []) if (!ev.stopped) f.call(x, ev);
    for (let x = this; x && !ev.stopped; x = x.parentNode) { ev.currentTarget = x; for (const f of [...(x.on[ev.type] || []), x["on" + ev.type]]) if (f) f.call(x, ev); } return !ev.defaultPrevented; }
  all() { return this.children.flatMap(c => [c, ...c.all()]); }
  is(one) { if (one.includes(":modal")) return !!this.open && this.is(one.replace(":modal", "")); if (one === ":scope") return true; const nots = [...one.matchAll(/:not\(([^)]*)\)/g)].map(m => m[1]), s = one.replace(/:not\([^)]*\)/g, "");
    return !nots.some(n => this.is(n)) && (s.match(/\[[^\]]*\]|[.#]?[\w-]+|\*/g) || []).every(p => p === "*" || (p[0] === "." ? this.classList.contains(p.slice(1)) : p[0] === "#" ? this.id === p.slice(1)
      : p[0] === "[" ? (m => m[3] === undefined ? m[1] in this.attrs : m[2] === "^" ? (this.attrs[m[1]] || "").startsWith(m[3]) : this.attrs[m[1]] === m[3])(/^\[([\w-]+)(?:([\^])?=["']?([^"'\]]*)["']?)?\]$/.exec(p)) : this.tagName === p)); }
  matches(sel) { return sel.split(",").some(s => { const ps = s.trim().replace(/\s*>\s*/g, " >").split(/\s+(?![^[]*\])/); if (!this.is(ps.at(-1).replace(/^>/, ""))) return false;
    let x = this; for (let i = ps.length - 1; i > 0; i--) { const near = ps[i][0] === ">", want = ps[i - 1].replace(/^>/, ""); x = x.parentNode; while (!near && x && !x.is(want)) x = x.parentNode; if (!x || !x.is(want)) return false; } return true; }); }
  querySelectorAll(sel) { return this.all().filter(x => x.matches(sel)); } querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let x = this; x; x = x.parentNode) if (x.nodeType === 1 && x.matches(sel)) return x; return null; }
  cloneNode() { const n = new N(this.tagName, this.data); Object.assign(n.attrs, this.attrs); n.append(...this.kids.map(k => k.cloneNode())); return n; }
  showModal() { this.open = true; } show() { this.open = true; } close() { this.open = false; fire(this, "close"); }
}
for (const [k, a] of [["id", "id"], ["className", "class"], ["type", "type"], ["href", "href"], ["name", "name"]]) Object.defineProperty(N.prototype, k, {get() { return this.attrs[a] ?? ""; }, set(v) { this.attrs[a] = String(v); }});
for (const k of ["hidden", "disabled", "required", "open"]) Object.defineProperty(N.prototype, k, {get() { return k in this.attrs; }, set(v) { if (v) this.attrs[k] = ""; else delete this.attrs[k]; }});
const fire = (x, type, more = {}) => { const ev = new Ev(type, more); x.dispatchEvent(ev); return ev; };
const LISTENING = {}, addEventListener = (t, f) => { (LISTENING[t] ||= []).push(f); }, removeEventListener = () => {};
document = Object.assign(document, {title: "Settings · Sanguity", body: new N("body"), documentElement: new N("html"), activeElement: null, createElement: t => new N(t), createElementNS: (ns, t) => new N(t), createTextNode: t => new N(null, t),
  getElementById: id => document.body.all().find(x => x.id === id) || null, querySelector: s => document.body.querySelector(s), querySelectorAll: s => document.body.querySelectorAll(s)});
document.activeElement = document.body;
class Event_ { constructor(t) { return new Ev(t); } }
class MutationObserver { observe() {} disconnect() {} } class ResizeObserver { observe() {} disconnect() {} }
const Event = Event_, HashChangeEvent = Event_, window = globalThis, navigator = {platform: "Linux", onLine: true}, performance = {now: () => 0}, matchMedia = () => ({matches: false, addEventListener() {}}),
  requestAnimationFrame = f => { queueMicrotask(f); return 0; }, LATER = [], setTimeout = f => LATER.push(f), clearTimeout = i => { LATER[i - 1] = null; }, runTimers = () => { for (let i = 0; i < LATER.length; i++) { const f = LATER[i]; LATER[i] = null; f?.(); } }, store = () => { const m = new Map(); return {getItem: k => m.get(k) ?? null, setItem: (k, v) => { m.set(k, String(v)); }, removeItem: k => { m.delete(k); }}; },
  innerWidth = 1400, innerHeight = 900, CSS = {escape: s => s}, crypto = {getRandomValues: a => a}, localStorage = store(), sessionStorage = store(), location = {pathname: "/", search: "", hash: "", href: "http://testserver/"}, history = {state: null, replaceState() {}};
"""


def page_html(name):
    """Code for DOM_PAGE that puts a page of www's elements in its document, as its HTML has them (scripts left out)."""
    from html.parser import HTMLParser
    void = {"input", "br", "hr", "img", "meta", "link", "use", "path"}

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.at = [[None, {}, []]]

        def handle_starttag(self, tag, attrs):
            x = [tag, {k: v if v is not None else "" for k, v in attrs}, []]
            self.at[-1][2].append(x)
            if tag not in void:
                self.at.append(x)

        def handle_endtag(self, tag):
            if any(x[0] == tag for x in self.at[1:]):
                while self.at.pop()[0] != tag:
                    pass

        def handle_data(self, text):
            if self.at[-1][0] != "script":
                self.at[-1][2].append(text)
    p = P()
    with open(os.path.join(ROOT, "www", name), encoding="utf-8") as f:
        p.feed(f.read())
    body = next(x for x in next(x for x in p.at[0][2] if x[0] == "html")[2] if x[0] == "body")
    return ("{ const make = x => { if (typeof x === 'string') return new N(null, x); const n = new N(x[0]); Object.assign(n.attrs, x[1]); n.append(...x[2].map(make)); return n; };"
            f" document.body.append(...{json.dumps(body[2])}.map(make)); }}\n")


# an el() for a page's form: a node keeps its listeners (fire(type) runs them), values, ticks and children; all(test)
# finds those under it, querySelector by a tag, .class, #id, [attr=value] or tag.class:checked; FOCUS is the last one focused
NODES = """
  var FOCUS = null, HITS = (c, q) => { const [, tag, id, cls, k, v, on] = q.match(/^(\\w*)(?:#([\\w-]+))?(?:\\.([\\w-]+))?(?:\\[([\\w-]+)=([\\w-]+)\\])?(:checked)?$/);
    return (!tag || c.tag === tag) && (!id || c.id === id) && (!cls || (c.attrs.class || "").split(" ").includes(cls)) && (!k || c.attrs[k] === v) && (!on || !!c.checked); };
  var node = (tag, attrs, kids) => { const x = {tag, attrs: {}, on: {}, children: [], textContent: "", value: "", dataset: {}, hidden: false, classList: {toggle() {}, add() {}},
      get childElementCount() { return x.children.length; }, append(...a) { x.children.push(...a.flat(Infinity).filter(k => k != null)); }, replaceChildren(...a) { x.children = []; x.append(...a); },
      setAttribute(k, v) { x.attrs[k] = String(v); }, removeAttribute(k) { delete x.attrs[k]; }, getAttribute: k => x.attrs[k] ?? null, focus() { FOCUS = x; }, closest: () => null,
      addEventListener(t, f) { (x.on[t] ||= []).push(f); }, fire(t) { (x.on[t] || []).forEach(f => f({preventDefault() {}, target: x})); x["on" + t]?.({preventDefault() {}, target: x}); },
      all(f) { return x.children.flatMap(c => typeof c === "object" ? [...(f(c) ? [c] : []), ...c.all(f)] : []); }, querySelectorAll: q => x.all(c => q.split(", ").some(p => HITS(c, p))), querySelector: q => x.querySelectorAll(q)[0] || null};
    for (const [k, v] of Object.entries(attrs || {})) { if (v == null || v === false) continue;
      if (k === "text") x.textContent = v; else if (k.startsWith("on")) x.on[k.slice(2)] = [v]; else { x.attrs[k] = v; if (k.startsWith("data-")) x.dataset[k.slice(5)] = v; if (["id", "type", "value", "checked", "hidden", "max"].includes(k)) x[k] = v === "" ? true : v; } }
    x.append(...kids); return x; },
    el = (tag, attrs, ...kids) => node(tag, attrs, kids);"""
