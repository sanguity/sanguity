/* Sanguity · a lab's explanation (#1520) and "What is this test?" (#163): beside a lab on Labs (its chart and the
   list), the heatmap, the Overview's tiles and the drawer's results. A lab with an entry in explanations.json (GET
   explanations, server/explanations.py) gets a ? button that opens a few plain sentences in the app: what the test
   measures, why it's commonly done, the entry's credit, whether a clinician has reviewed it, and Read more, the lab's
   page from lab-test-pages.json (GET lab-test-pages, server/lab_pages.py) where it has one. A lab with a page and no
   entry keeps the link to its page; a lab with neither has nothing. Both are read once; a lab is matched by its
   series' LOINC code alone when it has one, else its name in the records (never by a name the person gave it, nor a
   urine test's name read as the blood test's, #1951), and a watch's measures have none.

   The popover is the same for everyone and never holds a result: it is built from the explanations index, the pages'
   table and the lab's shown name, and the one thing it reads from the records is the unit its series is shown in (and
   was reported in, where it's converted), said in words from the units table; no value, flag, range, date or count. One popover for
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
const EXPLAIN_SAYS = {"measures": "What it measures", "why": "Why it's done", "general": "This is about the test in general, not about any result in these records.", "panelGeneral": "This is about this group of tests in general, not about any result in these records.", "reviewed": "Reviewed by a clinician.", "notReviewed": "Not reviewed by a clinician yet.", "more": "Read more on", "about": "About this test", "worded": "What is this test?", "unit": "Unit:", "shown": "Shown in", "reported": "reported in", "resultsTitle": "About these results", "resultsFoot": "Each range is the report's own, or the range set in Profile, Labs and ranges. A mark is the report's, or comes from comparing the value with that range. Sanguity doesn't judge results."};
/* both read once, side by side; each that fails leaves its own null and isn't asked for again this session (a page
   opened offline keeps the links, which say they need the server, #378). Never rejects */
function explainLoad() {
  const get = path => api(path).then(r => r.ok ? r.json() : null).catch(() => null);
  return EXPLAIN_P = EXPLAIN_P || Promise.all([get("explanations").then(d => { EXPLAIN = d; }), get("lab-test-pages").then(d => { TEST_PAGES = d; })]).then(() => {});
}
/* (#1951) the words that make a name's last "(…)" name a specimen that isn't blood ("Glucose (UA)", "Potassium
   (urine)"): the name without them would be the blood test's. Urine (and urinalysis's UA, Ur), spinal fluid, stool,
   the other body fluids (BF), a spot sample, a 24-hour or timed collection, and urine and spinal fluid in other
   languages' words (Urin, Harn, orina, urina, Liquor); "U", "UA" and "Ur" as the whole of it with its stops and
   slashes taken out too ("Sodium (U)", "Glucose (U/A)") */
const EXPLAIN_SPECIMENS = new Set(["urine", "urinary", "urinalysis", "ua", "ur", "csf", "cerebrospinal", "spinal",
  "stool", "stools", "feces", "faeces", "fecal", "faecal", "fluid", "fluids", "bf", "pleural", "peritoneal", "ascitic",
  "ascites", "synovial", "pericardial", "amniotic", "dialysate", "drain", "lavage", "bal", "vitreous", "gastric", "bile",
  "saliva", "salivary", "sweat", "sputum", "semen", "seminal", "breath", "tissue", "swab", "spot", "timed", "24h", "24hr",
  "24hrs", "24hour", "24hours", "urin", "harn", "orina", "urina", "liquor"]);
const explainSpecimen = q => {
  const w = q.split(/[^a-z0-9]+/).filter(Boolean), all = w.join("");
  return all === "u" || all === "ua" || all === "ur" || w.some((x, i) => EXPLAIN_SPECIMENS.has(x) || x === "24" && EXPLAIN_SPECIMENS.has("24" + w[i + 1]));
};
/* which of an index's entries is a lab's, or null: by its series' LOINC code alone when it has one (a code with no
   entry may be another test's, as urine glucose's 2350-7 is, #1951; a test coded otherwise than its entry lists finds
   nothing, never the wrong text), else by its name in the records, then that name without its last "(…)" ("Glucose,
   Blood (mmol/L)") unless the "(…)" names a specimen and the name without it doesn't ("Urine Protein (24 hr)" is
   still urine protein). A watch's measures have none. The index's own keys alone, so a lab named "constructor" finds
   nothing */
function explainFind(ix, name) {
  if (!ix || !name) return null;
  const s = SERIES.find(x => x.name === name);
  if (s && s.watch) return null;
  const own = (o, k) => o && Object.hasOwn(o, k) ? o[k] : null;
  const code = s ? String(s.loinc || (/^loinc:([\w-]+)/.exec(s.key || "") || [])[1] || "").trim() : "";
  if (/^\d{1,7}-\d$/.test(code)) return own(ix.codes, code);
  const low = String(name).trim().toLowerCase(), cut = low.endsWith(")") ? low.lastIndexOf("(") : -1;
  const q = cut < 0 ? null : low.slice(cut + 1, -1), bare = cut < 0 ? "" : low.slice(0, cut).trimEnd();
  const read = q != null && !q.includes(")") && (!explainSpecimen(q) || explainSpecimen(bare));
  return own(ix.names, low) ?? (read ? own(ix.names, bare) : null);
}
/* (#1520 slice 7) a unit's key in the units table: server/importers/common.py unit_for("", u) step for step (_counts,
   _NORM, the seconds rule), for a unit as the page shows it (util-app.js unitSaid; server/explanations.py unit_key says
   a unit the same way before keying it). tests/test_explanations.py PageUnits holds the two alike */
const EXPLAIN_UNIT_COUNTS = [[/(?:x?10(?:[*^e]|\*\*)?3|x?10³|tho(?:u(?:s(?:and)?)?)?)\//g, "k/"], [/(?:x?10(?:[*^e]|\*\*)?6|x?10⁶|mil(?:lion)?)\//g, "m/"],
  [/\/(?:c(?:u\.?)?mm|mm(?:\^?3|³))$/, "/ul"], [/^mm\[hg\]$/, "mmhg"]];
const EXPLAIN_UNIT_SPELT = [["gm/dl", "g/dl"], ["x10e3/ul", "k/ul"], ["10*3/ul", "k/ul"], ["x10e6/ul", "m/ul"], ["10*6/ul", "m/ul"],
  ["iu/l", "u/l"], ["ml/min/1.73m2", "ml/min"], ["/100wbc", ""], ["seconds", "sec"], ["secs", "sec"]];
function explainUnitKey(u) {
  let k = String(u ?? "").trim().toLowerCase().replaceAll(" ", "").replace(/[µμ]/g, "u");
  for (const [rx, to] of EXPLAIN_UNIT_COUNTS) k = k.replace(rx, to);
  for (const [a, b] of EXPLAIN_UNIT_SPELT) k = k.replaceAll(a, b);
  return k;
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
/* (#1520 slice 8) a panel's entry, {text, credit, reviewed, page}, matched after panelName and lower-cased, or null */
function explainPanel(name) {
  const ix = EXPLAIN && EXPLAIN.panelNames, k = typeof name === "string" ? panelName(name.trim()).toLowerCase() : "";
  const n = ix && k && Object.hasOwn(ix, k) ? ix[k] : null;
  return n == null ? null : EXPLAIN.panels[n] || null;
}
const explainPanelName = name => `About ${String(name).trim()}`;
/* (#1520 slice 8) a panel heading's ⓘ button, opening the panel's explanation in #explainPop (bottom sheet on phones),
   or null when the panel has no entry or EXPLAIN isn't loaded */
function explainPanelButton(name) {
  if (!explainPanel(name)) return null;
  const label = String(name).trim(), say = explainPanelName(label);
  const b = el("button", {type: "button", class: "panel-info", "aria-controls": "explainPop", "aria-expanded": false, "aria-label": say, "data-tip": say,
    onclick: ev => { ev.preventDefault(); ev.stopPropagation(); explainOpen(label, b, {kind: "panel"}); }},
    icon("info"));
  b.popoverTargetElement = explainPop();
  return b;
}
/* (#1520 slice 8) a panel's explanation nodes: its title, text, general line, credit and review status, and Read more
   on MedlinePlus when page is a valid https:// URL */
function explainPanelBody(name, {title = true} = {}) {
  const e = explainPanel(name); if (!e) return [];
  const label = String(name).trim();
  const page = typeof e.page === "string" && /^https:\/\//.test(e.page) ? e.page : null;
  return present(title ? el("p", {class: "ex-title", text: label}) : null,
    el("p", {text: e.text}),
    el("p", {class: "ex-foot", text: EXPLAIN_SAYS.panelGeneral}),
    el("p", {class: "ex-credit", text: `${e.credit}. ${e.reviewed === true ? EXPLAIN_SAYS.reviewed : EXPLAIN_SAYS.notReviewed}`}),
    page ? el("p", {}, el("a", {class: "ex-more", href: page, target: "_blank", rel: "noopener noreferrer",
      "aria-label": `${EXPLAIN_SAYS.more} MedlinePlus: “${label}”, opens in a new tab`},
      el("span", {text: `${EXPLAIN_SAYS.more} MedlinePlus`}), icon("external-link"))) : null);
}
/* (#1520 slice 7) a unit's words in the units table, {says, text}, by the unit as the page shows it, or null.
   Capital G/L is left unsaid: European labs use it for giga per litre (cells), while all-capitals reports use it for grams */
function explainUnit(u) {
  if (typeof u !== "string") return null;
  const s = unitSaid(u);
  if (/^\s*G\s*\/\s*[Ll]\s*$/.test(s)) return null;
  const ix = EXPLAIN && EXPLAIN.units, k = explainUnitKey(s);
  return ix && k && Object.hasOwn(ix, k) ? ix[k] : null;
}
/* (#1520 slice 7) a lab's unit line: the unit its series is shown in, in words ("Unit: g/dL, grams per decilitre."),
   and where the person's unit choice or a join (#1540) shows it in another unit than reported, both ("Shown in µmol/L,
   micromoles per litre; reported in mg/dL, milligrams per decilitre."). null where it has no series but a watch's, its
   series are shown in more than one unit, or the table doesn't know a unit the line would name. Its units, never a value */
function explainUnitLine(name) {
  const all = SERIES.filter(x => x.name === name && !x.watch);
  const form = x => `${explainUnitKey(unitSaid(x.unit ?? ""))}\u001f${x.uc ? explainUnitKey(unitSaid(x.uc.from ?? "")) : ""}`;
  if (!all.length || new Set(all.map(form)).size > 1) return null;
  const s = all[0], say = u => { const e = explainUnit(u); return e ? `${unitSaid(u)}, ${e.says}` : null; };
  const shown = say(s.unit);
  if (!s.uc) return shown && `${EXPLAIN_SAYS.unit} ${shown}.`;
  const was = say(s.uc.from);
  return shown && was ? `${EXPLAIN_SAYS.shown} ${shown}; ${EXPLAIN_SAYS.reported} ${was}.` : null;
}
const explainAny = name => !!(explainLab(name) || testPage(name));
/* a lab's ? and its explanation, named as one: "What is Hemoglobin?" (its shown name) */
const explainName = name => `What is ${nice(name)}?`;
const testPageName = (name, p) => `What is this test? ${nice(name)}: “${p.title}” on ${p.site}, opens in a new tab`;
/* a lab's ?: with an entry, a button opening its explanation (compact: the "?" alone, named "What is Hemoglobin?";
   else the words "What is this test?" too, its name starting with them, as a name must hold the words it shows), the
   link's looks without the arrow out of a box (it stays here); with a page alone, the link; with neither, null. Its
   click is its own: no row's box ticks (a button in a label isn't the label's click), no row's chart opens */
function explainButton(name, compact = false) {
  if (!explainLab(name)) {
    // a lab with a page and no entry: the link. compact: a 24 px "?" in a circle (the list's rows, the tiles, the drawer),
    // else the words and an arrow out of a box, the link going to another site (with the "?", shown in place of them in a
    // lab chart's header on a phone, #621); icons (#257), the link named by its aria-label
    const p = testPage(name); if (!p) return null;
    const say = testPageName(name, p);
    return el("a", {class: "test-page" + (compact ? " tq" : ""), href: p.url, target: "_blank", rel: "noopener noreferrer", "aria-label": say, "data-tip": say,   // a tip, not a title: a title beside the same name is its description too (#358)
      onclick: ev => ev.stopPropagation()},   // a drawer row's or a list row's own click stays its own
      compact ? icon("circle-question-mark") : [icon("circle-question-mark"), el("span", {text: EXPLAIN_SAYS.worded}), icon("external-link")]);
  }
  const say = compact ? explainName(name) : `${EXPLAIN_SAYS.worded} ${nice(name)}`;
  const b = el("button", {type: "button", class: "test-page" + (compact ? " tq" : ""), "aria-controls": "explainPop", "aria-expanded": false, "aria-label": say, "data-tip": say,
    onclick: ev => { ev.preventDefault(); ev.stopPropagation(); explainOpen(name, b); }},
    icon("circle-question-mark"), compact ? null : el("span", {text: EXPLAIN_SAYS.worded}));
  b.popoverTargetElement = explainPop();   // Tab goes from it into the words, and a press on it isn't one "elsewhere"
  return b;
}
/* a lab's explanation, as nodes: its shown name (title), what it measures, why it's done, the general line, the credit
   and whether a clinician has reviewed it, and Read more where it has a page. Nothing from the records but that name and its series' units (explainUnitLine) */
function explainBody(name, {title = true} = {}) {
  const e = explainLab(name); if (!e) return [];
  const p = testPage(name), page = p && /^https:\/\//.test(p.url || "") ? p : null;
  const unit = explainUnitLine(name);
  return present(title ? el("p", {class: "ex-title", text: nice(name)}) : null,
    el("p", {class: "ex-k", text: EXPLAIN_SAYS.measures}), el("p", {text: e.measures}),
    el("p", {class: "ex-k", text: EXPLAIN_SAYS.why}), el("p", {text: e.why}),
    unit ? el("p", {class: "ex-unit", text: unit}) : null,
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
  const redrawn = new MutationObserver(explainRetie);   // its ? drawn again while it's open (a list, a chart, the heatmap, the drawer)
  p.addEventListener("beforetoggle", ev => {
    if (ev.newState === "open") {
      addEventListener("scroll", follow, {capture: true, passive: true});
      addEventListener("resize", follow);
      redrawn.observe(document.body, {childList: true, subtree: true, attributes: true, attributeFilter: ["hidden", "class"]});   // (and hidden: another tab)
      return;
    }
    removeEventListener("scroll", follow, {capture: true});
    removeEventListener("resize", follow);
    redrawn.disconnect();
    const from = explainOpen.from;
    if (explainOpen.moving || !from) return;
    explainExpanded(from, false);
    const a = document.activeElement;
    if ((!a || a === document.body || p.contains(a)) && from.isConnected && typeof from.focus === "function") from.focus({preventScroll: true});
  });
  document.body.append(p);
  return p;
}
/* open a lab's or panel's explanation from its ? / ⓘ, fill it again in place from another, or close it from the button
   holding it open. On a phone (700 px or narrower, as at the press: util.js ABOUT_PHONE) in the bottom sheet the ⓘs share
   (aboutSheet), headed "What is <lab>?" or "About <panel>", its words without the title, the ✕ closing it and focus going back */
function explainOpen(name, from, {kind = "lab"} = {}) {
  const isPanel = kind === "panel", label = isPanel ? String(name).trim() : name;
  const heading = isPanel ? explainPanelName(label) : explainName(label);
  const p = explainPop(), open = p.matches(":popover-open");
  if (ABOUT_PHONE.matches) {
    const body = isPanel ? explainPanelBody(label, {title: false}) : explainBody(label, {title: false}); if (!body.length) return;
    if (open) p.hidePopover();   // (opened wider, the window since narrowed)
    if (explainOpen.from) explainExpanded(explainOpen.from, false);   // (closing did it already; said here too, whatever closed it)
    explainOpen.from = null;
    p.setAttribute("aria-label", heading);
    p.replaceChildren(...body);
    aboutSheet(from, p);   // util.js: the words move into the sheet, and back as it closes
    if (!(from instanceof HTMLElement)) {   // the heatmap grid's ?, part of a picture: no aria-expanded on it, now or as it closes
      from.removeAttribute("aria-expanded");
      aboutSheet.d.addEventListener("close", () => from.removeAttribute("aria-expanded"), {once: true});
    }
    return;
  }
  if (open && explainOpen.from === from) { p.hidePopover(); return; }
  const body = isPanel ? explainPanelBody(label) : explainBody(label); if (!body.length) return;
  const host = from.closest("dialog") || document.body;
  if (p.parentElement !== host) {   // (outside a modal dialog it would be inert)
    if (open) { explainOpen.moving = true; try { p.hidePopover(); } finally { explainOpen.moving = false; } }
    host.append(p);
  }
  const was = explainOpen.from;
  if (was && was !== from) explainExpanded(was, false);
  explainOpen.from = from;
  explainOpen.at = {kind, name: label, label: from.getAttribute("aria-label"), near: from.parentElement?.closest("[id]") || null};
  p.setAttribute("aria-label", heading);
  p.replaceChildren(...body);
  p.scrollTop = 0;   // (scrolled down in the words it held before)
  explainTabindex(p);
  explainExpanded(from, true);
  if (!p.matches(":popover-open")) p.showPopover(from instanceof HTMLElement ? {source: from} : undefined);
  explainPlace();
}
explainOpen.from = null;
explainOpen.at = null;   // what opened it, to find it again once drawn again: {name, label, near}
explainOpen.moving = false;
/* aria-expanded on a ? button (the heatmap's grid ? is part of a picture: none) */
const explainExpanded = (x, on) => { if (x.hasAttribute("aria-controls")) x.setAttribute("aria-expanded", on ? "true" : "false"); };
/* the ? that opened it was drawn again while it's open (renderLabs, the heatmap, the drawer), or hidden with its part of
   the page (another tab, picked by keyboard or Back: no press elsewhere to close it): it follows the one drawn in its place, the same lab's ? in the same part of the page, focus on to it where it was on the old one; with none
   (or more than one) in its place, it closes; where focus was in its words or is lost, it goes to the part of the page
   the ? was in (that part, where it takes focus, else the first thing in it that does), else the dialog it's in */
function explainRetie() {
  const p = document.getElementById("explainPop"), from = explainOpen.from, at = explainOpen.at;
  if (!p || !from || !at || !p.matches(":popover-open") || from.isConnected && from.getClientRects().length) return;
  const near = at.near?.isConnected ? at.near : document, svg = !(from instanceof HTMLElement);
  const now = [...near.querySelectorAll(svg ? "g.hm-tq circle[data-ex]" : "[aria-controls=explainPop]")]
    .filter(x => svg ? x.dataset.ex === at.name : x.getAttribute("aria-label") === at.label)
    .map(x => svg ? x.closest("g") : x).filter(x => x && x.getClientRects().length);
  const a = document.activeElement, lost = !a || a === document.body || !a.isConnected || p.contains(a);
  if (now.length === 1) {
    explainOpen.from = now[0];
    explainExpanded(now[0], true);
    if (lost && !svg) now[0].focus({preventScroll: true});
    explainPlace();
    return;
  }
  const box = p.parentElement?.closest("dialog");
  explainOpen.from = null;
  p.hidePopover();
  if (!lost) return;
  const takes = "button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";
  const to = [near !== document && near.matches?.("dialog, [tabindex]") ? near : null,
    near !== document ? [...near.querySelectorAll(takes)].find(x => x.getClientRects().length) : null, box].find(x => x && x.isConnected);
  to?.focus({preventScroll: true});
}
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
/* (#1520 slice 10) one term entry by id (EXPLAIN.terms[id]), own keys only, or null */
function explainTerm(id) {
  const ts = EXPLAIN && EXPLAIN.terms;
  return ts && typeof id === "string" && Object.hasOwn(ts, id) ? ts[id] : null;
}
/* (#1520 slice 9) the terms listed for a place on the page (EXPLAIN.places[place] -> EXPLAIN.terms[id]), own keys only */
function explainTerms(place) {
  const ps = EXPLAIN && EXPLAIN.places, ts = EXPLAIN && EXPLAIN.terms;
  if (!ps || !ts || typeof place !== "string" || !Object.hasOwn(ps, place)) return [];
  const ids = ps[place];
  return Array.isArray(ids) ? ids.filter(id => typeof id === "string" && Object.hasOwn(ts, id)).map(id => ts[id]) : [];
}
/* (#1520 slice 9) keep #explainPop keyboard-focusable when its body has no interactive descendant (scrollable-region-focusable) */
const explainTabindex = p => {
  if (p.querySelector("a, button, input, select, textarea, [tabindex]")) p.removeAttribute("tabindex");
  else p.setAttribute("tabindex", "0");
};
/* (#1520 slice 9/10) a place's terms as nodes: heading (title), a <dl> of each term and text, and the fixed foot line
   (results) or credit line (costs / records) */
function explainTermsBody(place, {title = EXPLAIN_SAYS.resultsTitle} = {}) {
  const terms = explainTerms(place); if (!terms.length) return [];
  const foot = terms.some(t => t.group === "results") ? EXPLAIN_SAYS.resultsFoot
    : (() => { const c = [...new Set(terms.map(t => t.credit).filter(Boolean).map(x => x.replace(/\.$/, "")))]; return c.length ? `${c.join(". ")}.` : null; })();
  return present(title ? el("p", {class: "ex-title", text: title}) : null,
    el("dl", {class: "ex-terms"}, ...terms.flatMap(t => [el("dt", {text: t.term}), el("dd", {text: t.text})])),
    foot ? el("p", {class: "ex-foot", text: foot}) : null);
}
/* (#1520 slice 9) an ⓘ button opening a place's terms in #explainPop (or aboutSheet on phones); null when EXPLAIN is null or the place has no terms */
function explainTermsButton(place, label = EXPLAIN_SAYS.resultsTitle) {
  if (!explainTerms(place).length) return null;
  const b = el("button", {type: "button", class: "btn quiet small ex-info", "data-place": place, "aria-controls": "explainPop", "aria-expanded": false,
    "aria-label": label, "data-tip": label,
    onclick: ev => { ev.preventDefault(); ev.stopPropagation(); explainTermsOpen(place, b, label); }},
    icon("info"));
  b.popoverTargetElement = explainPop();
  return b;
}
/* (#1520 slice 9) open a place's terms popover (or phone sheet), sharing #explainPop with lab explanations */
function explainTermsOpen(place, from, label = EXPLAIN_SAYS.resultsTitle) {
  const p = explainPop(), open = p.matches(":popover-open");
  if (ABOUT_PHONE.matches) {
    const body = explainTermsBody(place, {title: false}); if (!body.length) return;
    if (open) p.hidePopover();
    if (explainOpen.from) explainExpanded(explainOpen.from, false);
    explainOpen.from = null;
    explainOpen.at = null;
    p.setAttribute("aria-label", label);
    p.replaceChildren(...body);
    aboutSheet(from, p);
    return;
  }
  if (open && explainOpen.from === from) { p.hidePopover(); return; }
  const body = explainTermsBody(place, {title: label}); if (!body.length) return;
  const host = from.closest("dialog") || document.body;
  if (p.parentElement !== host) {
    if (open) { explainOpen.moving = true; try { p.hidePopover(); } finally { explainOpen.moving = false; } }
    host.append(p);
  }
  const was = explainOpen.from;
  if (was && was !== from) explainExpanded(was, false);
  explainOpen.from = from;
  explainOpen.at = {name: place, label: from.getAttribute("aria-label"), near: from.parentElement?.closest("[id]") || null};
  p.setAttribute("aria-label", label);
  p.replaceChildren(...body);
  p.scrollTop = 0;   // (scrolled down in the words it held before)
  explainTabindex(p);
  explainExpanded(from, true);
  if (!p.matches(":popover-open")) p.showPopover(from instanceof HTMLElement ? {source: from} : undefined);
  explainPlace();
}
