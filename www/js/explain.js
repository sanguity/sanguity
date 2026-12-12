/* Sanguity · a lab's explanation (#1520) and "What is this test?" (#163): beside a lab on Labs (its chart and the
   list), the heatmap, the Overview's tiles and the drawer's results. A lab with an entry in explanations.json (GET
   explanations, server/explanations.py) gets a ? button that opens a few plain sentences in the app: what the test
   measures, why it's commonly done, the entry's credit, whether a clinician has reviewed it, and Read more, the lab's
   page from lab-test-pages.json (GET lab-test-pages, server/lab_pages.py) where it has one. A lab with a page and no
   entry keeps the link to its page; a lab with neither has nothing. Both are read once; a lab is matched by its
   series' LOINC code, else its name in the records (never by a name the person gave it), and a watch's measures have
   none.

   The popover is the same for everyone and never holds a result: it is built from the explanations index, the pages'
   table and the lab's shown name alone, no value, flag, range, date, unit or count from the records. One popover for
   the page (#explainPop), filled as it opens, placed beside what opened it (placeAt, measured here: the heatmap's ? is
   an SVG mark, which can't be a CSS anchor), and moved into the opener's dialog when it's in one (outside a modal
   dialog it would be inert).

   A link (a page's, or Read more) is the page's own address and nothing else: no value, date, profile or anything
   about the person goes with it. It opens in a new tab with no referrer (rel=noopener noreferrer), and its name says
   what it is, where it goes and that it opens a tab. The server contacts nothing; the browser opens the page only
   when the link is followed. Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
let TEST_PAGES = null;   // {pages: [{url, title, site}], codes: {code: n}, names: {name: n}}, or null
let EXPLAIN = null;      // {labs: [{measures, why, credit, reviewed}], codes, names, panels, panelNames, units, terms, places}, or null
let EXPLAIN_P = null;
/* the popover's fixed words, written as JSON: tests/test_explanations.py reads them and lints them as it lints the file */
const EXPLAIN_SAYS = {"measures": "What it measures", "why": "Why it's done", "general": "This is about the test in general, not about any result in these records.", "reviewed": "Reviewed by a clinician.", "notReviewed": "Not reviewed by a clinician yet.", "more": "Read more on", "about": "About this test", "worded": "What is this test?"};
/* both read once, side by side; each that fails leaves its own null and isn't asked for again this session (a page
   opened offline keeps the links, which say they need the server, #378). Never rejects */
function explainLoad() {
  const get = path => api(path).then(r => r.ok ? r.json() : null).catch(() => null);
  return EXPLAIN_P = EXPLAIN_P || Promise.all([get("explanations").then(d => { EXPLAIN = d; }), get("lab-test-pages").then(d => { TEST_PAGES = d; })]).then(() => {});
}
/* which of an index's entries is a lab's, by its name in the records (and its series' code), or null: a watch's
   measures have none. The index's own keys alone, so a lab named "constructor" finds nothing */
function explainFind(ix, name) {
  if (!ix || !name) return null;
  const s = SERIES.find(x => x.name === name);
  if (s && s.watch) return null;
  const code = s ? String(s.loinc || (/^loinc:([\w-]+)/.exec(s.key || "") || [])[1] || "") : "";
  const low = String(name).trim().toLowerCase(), bare = low.replace(/\s*\([^()]*\)$/, "");   // "Glucose, Blood (mmol/L)"
  const own = (o, k) => o && Object.hasOwn(o, k) ? o[k] : null;
  return [own(ix.codes, code), own(ix.names, low), own(ix.names, bare)].find(i => i != null) ?? null;
}
/* the page for a lab, or null */
function testPage(name) {
  const n = explainFind(TEST_PAGES, name);
  return n == null ? null : TEST_PAGES.pages[n] || null;
}
/* the lab's entry, {measures, why, credit, reviewed}, or null */
function explainLab(name) {
  const n = explainFind(EXPLAIN, name);
  return n == null ? null : EXPLAIN.labs[n] || null;
}
const explainAny = name => !!(explainLab(name) || testPage(name));
const testPageName = (name, p) => `What is this test? ${nice(name)}: “${p.title}” on ${p.site}, opens in a new tab`;
/* a lab with a page and no entry: the link, or null. compact: a 24 px "?" in a circle (the list's rows, the tiles, the
   drawer), else the words and an arrow out of a box, the link going to another site (with the "?", shown in place of
   them in a lab chart's header on a phone, #621); icons (#257), the link named by its aria-label */
function testLink(name, compact) {
  const p = testPage(name); if (!p) return null;
  const say = testPageName(name, p);
  return el("a", {class: "test-page" + (compact ? " tq" : ""), href: p.url, target: "_blank", rel: "noopener noreferrer", "aria-label": say, "data-tip": say,   // a tip, not a title: a title beside the same name is its description too (#358)
    onclick: ev => ev.stopPropagation()},   // a drawer row's or a list row's own click stays its own
    compact ? icon("circle-question-mark") : [icon("circle-question-mark"), el("span", {text: EXPLAIN_SAYS.worded}), icon("external-link")]);
}
/* a lab's ?: with an entry, a button opening its explanation (compact: the "?" alone, named "What is Hemoglobin?";
   else the words "What is this test?" too, its name starting with them, as a name must hold the words it shows), the
   link's looks without the arrow out of a box (it stays here); with a page alone, the link; with neither, null. Its
   click is its own: no row's box ticks (a button in a label isn't the label's click), no row's chart opens */
function explainButton(name, compact = false) {
  if (!explainLab(name)) return testLink(name, compact);
  const say = compact ? `What is ${nice(name)}?` : `${EXPLAIN_SAYS.worded} ${nice(name)}`;
  const b = el("button", {type: "button", class: "test-page" + (compact ? " tq" : ""), "aria-controls": "explainPop", "aria-expanded": false, "aria-label": say, "data-tip": say,
    onclick: ev => { ev.preventDefault(); ev.stopPropagation(); explainOpen(name, b); }},
    icon("circle-question-mark"), compact ? null : el("span", {text: EXPLAIN_SAYS.worded}));
  b.popoverTargetElement = explainPop();   // Tab goes from it into the words, and a press on it isn't one "elsewhere"
  return b;
}
/* a lab's explanation, as nodes: its shown name (title), what it measures, why it's done, the general line, the credit
   and whether a clinician has reviewed it, and Read more where it has a page. Nothing from the records but that name */
function explainBody(name, {title = true} = {}) {
  const e = explainLab(name); if (!e) return [];
  const p = testPage(name), page = p && /^https:\/\//.test(p.url || "") ? p : null;
  return present(title ? el("p", {class: "ex-title", text: nice(name)}) : null,
    el("p", {class: "ex-k", text: EXPLAIN_SAYS.measures}), el("p", {text: e.measures}),
    el("p", {class: "ex-k", text: EXPLAIN_SAYS.why}), el("p", {text: e.why}),
    el("p", {class: "ex-foot", text: EXPLAIN_SAYS.general}),
    el("p", {class: "ex-credit", text: `${e.credit}. ${e.reviewed === true ? EXPLAIN_SAYS.reviewed : EXPLAIN_SAYS.notReviewed}`}),
    page ? el("p", {}, el("a", {class: "ex-more", href: page.url, target: "_blank", rel: "noopener noreferrer",
      "aria-label": `${EXPLAIN_SAYS.more} ${page.site}: “${page.title}”, opens in a new tab`},
      el("span", {text: `${EXPLAIN_SAYS.more} ${page.site}`}), icon("external-link"))) : null);
}
/* the page's one popover, made the first time it's asked for. As it closes: its opener no longer expanded, the page's
   scroll and resize no longer followed, and focus back on the opener if it was in the words or nowhere (Escape, a
   press on nothing that takes focus) */
function explainPop() {
  let p = document.getElementById("explainPop");
  if (p) return p;
  p = el("div", {id: "explainPop", class: "pop-text explain-pop", role: "group", popover: "auto"});
  const follow = ev => { if (ev.type === "resize" || ev.target !== p) explainPlace(); };   // (not its own scroll)
  p.addEventListener("beforetoggle", ev => {
    if (ev.newState === "open") {
      addEventListener("scroll", follow, {capture: true, passive: true});
      addEventListener("resize", follow);
      return;
    }
    removeEventListener("scroll", follow, {capture: true});
    removeEventListener("resize", follow);
    const from = explainOpen.from;
    if (explainOpen.moving || !from) return;
    from.setAttribute("aria-expanded", "false");
    const a = document.activeElement;
    if ((!a || a === document.body || p.contains(a)) && from.isConnected && typeof from.focus === "function") from.focus({preventScroll: true});
  });
  document.body.append(p);
  return p;
}
/* open a lab's explanation from its ?, fill it again in place from another ?, or close it from the ? holding it open */
function explainOpen(name, from) {
  const p = explainPop(), open = p.matches(":popover-open");
  if (open && explainOpen.from === from) { p.hidePopover(); return; }
  const body = explainBody(name); if (!body.length) return;
  const host = from.closest("dialog") || document.body;
  if (p.parentElement !== host) {   // (outside a modal dialog it would be inert)
    if (open) { explainOpen.moving = true; try { p.hidePopover(); } finally { explainOpen.moving = false; } }
    host.append(p);
  }
  const was = explainOpen.from;
  if (was && was !== from) was.setAttribute("aria-expanded", "false");
  explainOpen.from = from;
  p.setAttribute("aria-label", `What is ${nice(name)}?`);
  p.replaceChildren(...body);
  from.setAttribute("aria-expanded", "true");
  if (!p.matches(":popover-open")) p.showPopover(from instanceof HTMLElement ? {source: from} : undefined);
  explainPlace();
}
explainOpen.from = null;
explainOpen.moving = false;
/* where it shows: under its opener (6 px from it), or over it when there's more room there, as tall as that room at
   most (8 px from the screen's edge), scrolling inside if it must; its left edge on the opener's, 8 px inside the
   screen. Measured as it opens, and again as the page scrolls or the window changes size while it's open (as nav.js
   menuPlace does) */
function explainPlace() {
  const p = document.getElementById("explainPop"), from = explainOpen.from;
  if (!p || !from?.isConnected || !p.matches(":popover-open")) return;
  const r = from.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = document.documentElement.clientHeight;
  const below = Math.floor(vh - r.bottom - 14), above = Math.floor(r.top - 14);
  placeAt(p, {"--ex-room": Math.max(below, above, 40)});   // util.js
  const w = p.offsetWidth, h = p.offsetHeight;
  const left = Math.max(8, Math.min(r.left, vw - 8 - w));
  const top = h <= below || below >= above ? r.bottom + 6 : r.top - 6 - h;
  placeAt(p, {"--ex-top": top, "--ex-left": left});
}
