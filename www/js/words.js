/* Sanguity · What does this word mean? (#1520): Help's section #words, a plain-language glossary built from the same
   explanations index the ? popovers use (GET explanations, server/explanations.py, loaded by explain-data.js). A search box
   first: a word typed shows what it means, the entry named by it first and in full, the others closed under it. Below it the same
   entries by kind (result words, groups of tests, labs, units, U.S. insurance words, kinds of record), each kind closed
   and each entry closed in it, so nothing is listed until it's asked for.

   About words in general: it reads no records and holds nothing of anyone's. Every text node is built with
   el(..., {text}); Read more links open in a new tab with rel=noopener noreferrer. Plain script, one global scope. */
"use strict";
const WORDS_ORDER = ["results", "panels", "labs", "units", "costs", "records"];
const WORDS_HEADINGS = {results: "Words beside results", panels: "Groups of tests", labs: "Lab tests", units: "Units", costs: "Insurance and bills", records: "Kinds of record"};
const WORDS_KIND = {results: "Word beside a result", panels: "Group of tests", labs: "Lab test", units: "Unit", costs: "U.S. health insurance", records: "Kind of record"};   // said by a match
const WORDS_NOTES = {costs: "These are words U.S. health insurance uses."};   // a line first in the group
const WORDS_FIRST = 8;   // the matches shown before Show all (one or two more are just shown)
const wordsState = {q: "", all: false};

const wordsCap = s => s ? s[0].toUpperCase() + s.slice(1) : "";
function wordsLabPage(n, names, codesByLab) {
  if (!TEST_PAGES) return null;
  const own = (o, k) => o && Object.hasOwn(o, k) ? o[k] : null;
  for (const c of codesByLab.get(n) || []) {
    const pi = own(TEST_PAGES.codes, c);
    if (pi != null && TEST_PAGES.pages[pi] && /^https:\/\//.test(TEST_PAGES.pages[pi].url || "")) return TEST_PAGES.pages[pi];
  }
  for (const sp of names || []) {
    const pi = own(TEST_PAGES.names, sp);
    if (pi != null && TEST_PAGES.pages[pi] && /^https:\/\//.test(TEST_PAGES.pages[pi].url || "")) return TEST_PAGES.pages[pi];
  }
  return null;
}
function wordsPanelPage(url, title) {
  if (typeof url !== "string" || !/^https:\/\//.test(url)) return null;
  let site = "MedlinePlus";
  try {
    const host = new URL(url).hostname.replace(/^www\./, "");
    site = /(^|\.)medlineplus\.gov$/i.test(host) ? "MedlinePlus" : host;
  } catch (e) {}
  return {url, title: title || site, site};
}
const wordsAlpha = (a, b) => a.title.localeCompare(b.title, "en", {sensitivity: "base"});

/* the six kinds in their order, from EXPLAIN, each {id, title, note, items}. [] when EXPLAIN is null */
function wordsSections() {
  if (!EXPLAIN) return [];
  const byGroup = {results: [], costs: [], records: []};
  for (const [id, t] of Object.entries(EXPLAIN.terms || {})) {
    if (t && Object.hasOwn(byGroup, t.group)) {
      byGroup[t.group].push({id, title: t.term, text: t.text, credit: t.credit || "", aliases: []});
    }
  }
  const panelNamesByIdx = new Map();
  for (const [k, n] of Object.entries(EXPLAIN.panelNames || {})) {
    if (!panelNamesByIdx.has(n)) panelNamesByIdx.set(n, []);
    panelNamesByIdx.get(n).push(k);
  }
  const panels = (EXPLAIN.panels || []).map((p, n) => {
    const names = panelNamesByIdx.get(n) || [];
    const title = wordsCap(names[0]);   // (the panel's own name, first in the index)
    return {id: `panel-${n}`, title, aliases: names, text: p.text, credit: p.credit || "", reviewed: p.reviewed === true,
      page: wordsPanelPage(p.page, title)};
  }).sort(wordsAlpha);

  const labNamesByIdx = new Map(), labCodesByIdx = new Map();
  for (const [k, n] of Object.entries(EXPLAIN.names || {})) {
    if (!labNamesByIdx.has(n)) labNamesByIdx.set(n, []);
    labNamesByIdx.get(n).push(k);
  }
  for (const [c, n] of Object.entries(EXPLAIN.codes || {})) {
    if (!labCodesByIdx.has(n)) labCodesByIdx.set(n, []);
    labCodesByIdx.get(n).push(c);
  }
  const labs = (EXPLAIN.labs || []).map((e, n) => {
    const names = labNamesByIdx.get(n) || [];   // (the app's name for it, first in the index)
    return {id: `lab-${n}`, title: names[0] || "", aliases: names, measures: e.measures, why: e.why, credit: e.credit || "",
      reviewed: e.reviewed === true, page: wordsLabPage(n, names, labCodesByIdx)};
  }).sort(wordsAlpha);

  const unitMap = new Map();
  for (const [k, u] of Object.entries(EXPLAIN.units || {})) {
    if (!u) continue;
    const sig = `${u.says}\u001f${u.text}`;
    if (!unitMap.has(sig)) unitMap.set(sig, {says: u.says, text: u.text, said: u.said || [], keys: []});
    unitMap.get(sig).keys.push(k);
  }
  const units = [...unitMap.values()].map((u, i) => ({
    id: `unit-${i}`, title: wordsCap(u.says), said: u.said, aliases: [...u.said, ...u.keys.sort()], text: u.text, credit: "",
  })).sort(wordsAlpha);

  const map = {results: byGroup.results, panels, labs, units, costs: byGroup.costs, records: byGroup.records};
  return WORDS_ORDER.map(id => ({id, title: WORDS_HEADINGS[id], note: WORDS_NOTES[id], items: map[id]}));
}

/* what was typed, as it's looked for: small letters, single spaces, and none of the quotes, brackets, commas or question
   mark around a word; and a word's singular ("cells" finds "cell") */
const wordsTyped = q => String(q || "").toLowerCase().split(/\s+/).map(w => w.replace(/^["'“”‘’«(\[]+|["'“”‘’»)\].,;:!?]+$/g, "")).filter(Boolean);
const wordsSingular = w => w.length < 4 ? w : /ies$/.test(w) ? w.slice(0, -3) + "y" : w.replace(/(ch|sh|x|ss)es$/, "$1").replace(/([^s])s$/, "$1");

/* case-insensitive multi-word filter across title, aliases, text, measures and why; not the credit nor the review line,
   which most entries share */
function wordsFilter(sections, q) {
  const words = wordsTyped(q), whole = words.join(" ");
  if (!words.length) return sections;
  const out = [];
  for (const sec of sections) {
    const items = sec.items.filter(it => {
      const hay = [it.title, ...(it.aliases || []), it.text, it.measures, it.why].filter(Boolean).join(" ").toLowerCase();
      // a unit by the way it's written too: "10³/µL" is the index's "k/ul" (explain-data.js explainUnitKey)
      const unit = w => { const k = sec.id === "units" && w.includes("/") ? explainUnitKey(w) : ""; return k && it.aliases.some(a => a.includes(k)); };
      return unit(whole) || words.every(w => hay.includes(w) || hay.includes(wordsSingular(w)) || unit(w));
    });
    if (items.length) out.push({...sec, items});
  }
  return out;
}

/* the entries a search finds, best first: named just so, named beginning so, a word of a name beginning so, in a name,
   then those that only mention it; [{it, sec}] */
function wordsHits(sections, q) {
  const words = wordsTyped(q), asked = [...new Set([words.join(" "), words.map(wordsSingular).join(" ")])];
  if (!words.length) return [];
  const rank = it => Math.min(...asked.map(w => rankAs(it, w)));
  const rankAs = (it, w) => {
    const names = [it.title, ...(it.aliases || [])].map(n => n.toLowerCase());
    return names.includes(w) ? 0 : names[0].startsWith(w) ? 1 : names.some(n => n.split(/[\s(]+/).some((_, k, a) => a.slice(k).join(" ").startsWith(w))) ? 2 : names.some(n => n.includes(w)) ? 3 : 4;
  };
  return wordsFilter(sections, q).flatMap(sec => sec.items.map(it => ({it, sec: sec.id, n: rank(it)}))).sort((a, b) => a.n - b.n);
}

/* what an entry says, under its name */
function wordsSays(it, secId) {
  const link = it.page && /^https:\/\//.test(it.page.url || "")
    ? el("p", {class: "words-more"}, el("a", {href: it.page.url, target: "_blank", rel: "noopener noreferrer",
      "aria-label": `${EXPLAIN_SAYS.more} ${it.page.site}: “${it.page.title}”, opens in a new tab`},
      el("span", {text: `${EXPLAIN_SAYS.more} ${it.page.site}`}), icon("external-link")))
    : null;
  const review = typeof it.reviewed === "boolean" ? (it.reviewed ? EXPLAIN_SAYS.reviewed : EXPLAIN_SAYS.notReviewed) : "";
  const meta = [it.credit ? it.credit.replace(/\.$/, "") + "." : "", review].filter(Boolean);
  return [secId === "units" && it.said.length ? el("p", {class: "words-aka", text: it.said.join(", ")}) : null,
    ...(secId === "labs"
      ? [el("p", {class: "words-k", text: EXPLAIN_SAYS.measures}), el("p", {text: it.measures}),
         el("p", {class: "words-k", text: EXPLAIN_SAYS.why}), el("p", {text: it.why})]
      : [el("p", {text: it.text})]),
    meta.length ? el("p", {class: "words-meta", text: meta.join(" ")}) : null, link].filter(Boolean);
}

/* an entry closed under its name (and its kind, where they're mixed) */
const wordsOne = (it, secId, kind) => el("details", {class: "words-one"}, el("summary", {}, el("span", {text: it.title}), ...(kind ? [" ", el("span", {class: "words-n", text: kind})] : [])),
  el("div", {class: "words-item"}, ...wordsSays(it, secId)));

/* the matches, under the search box: the best one in full, the others closed; how many is said (role=status) */
function wordsDraw() {
  const box = $("#wordsFound"), count = $("#wordsCount"), q = wordsState.q.trim();
  const hits = wordsHits(wordsSections(), q), shown = wordsState.all || hits.length < WORDS_FIRST + 3 ? hits : hits.slice(0, WORDS_FIRST), [best, ...rest] = shown;
  count.textContent = !q ? "" : hits.length ? `${hits.length} ${hits.length === 1 ? "match" : "matches"} for “${q}”` : `No match for “${q}”. Try a shorter word, or look under the kinds below.`;
  box.replaceChildren(...(best ? [el("article", {class: "words-item"}, el("h3", {text: best.it.title}), el("p", {class: "words-meta", text: WORDS_KIND[best.sec]}), ...wordsSays(best.it, best.sec))] : []),
    ...rest.map(({it, sec}) => wordsOne(it, sec, WORDS_KIND[sec])),
    ...(shown.length < hits.length ? [el("button", {type: "button", class: "btn small", id: "wordsAll", text: `Show all ${hits.length}`,
      onclick: () => { wordsState.all = true; wordsDraw(); box.children[WORDS_FIRST].querySelector("summary").focus(); }})] : []));
}

/* one kind, closed; its entries are made as it's first opened, each closed too */
function wordsKind(sec) {
  const d = el("details", {class: "words-kind"}, el("summary", {}, el("span", {text: sec.title}), " ", el("span", {class: "words-n", text: String(sec.items.length)})));
  d.addEventListener("toggle", () => {
    if (!d.open || d.childElementCount > 1) return;
    if (sec.note) d.append(el("p", {class: "hint", text: sec.note}));
    d.append(...sec.items.map(it => wordsOne(it, sec.id)));
  });
  return d;
}

/* Help's section, once the explanations are in (help.js) */
function wordsStart() {
  if (!EXPLAIN) {
    $("#wordsAsk").hidden = $("#wordsTools").hidden = true;
    $("#wordsKinds").replaceChildren(el("p", {class: "words-empty", text: "The list of words isn't available right now. Your records still work as usual."}));
    return;
  }
  const inp = $("#wordsQ");
  inp.disabled = false;
  inp.addEventListener("input", () => { wordsState.q = inp.value; wordsState.all = false; wordsDraw(); });
  $("#wordsKinds").replaceChildren(el("h3", {text: "Or look by kind"}), ...wordsSections().filter(s => s.items.length).map(wordsKind));
}
