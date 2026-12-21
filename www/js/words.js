/* Sanguity · Words in your records (#1520 slice 11): one searchable, plain-language page (#words) built from the same
   explanations index the popovers use (GET explanations, server/explanations.py, loaded by explain.js). Sections sit in
   spec order: Results, Panels, Labs (A–Z by the name the person sees; only labs this profile has by default, with a
   Show all labs toggle), Units, Costs, Record kinds.

   Never shows a value, date, flag, range or count from any record: the only thing read from SERIES is which labs this
   profile has (non-watch series, matched by explainFind) and each lab's shown name (nice(s.name)). Every text node is
   built with el(..., {text}); external Read more links open in a new tab with rel=noopener noreferrer. Plain script,
   loaded on demand with its tab (app.js TAB_FILES); all files share one global scope. */
"use strict";
const WORDS_ORDER = ["results", "panels", "labs", "units", "costs", "records"];
const WORDS_HEADINGS = {results: "Results", panels: "Panels", labs: "Labs", units: "Units", costs: "Costs", records: "Record kinds"};
const WORDS_ACRONYMS = new Set([
  "acth", "alt", "ana", "anc", "ast", "bnp", "bun", "cbc", "cmp", "crp", "cmv", "dhea", "ebv", "egfr", "esr", "fsh",
  "ggt", "hdl", "hct", "hgb", "hiv", "ig", "iga", "ige", "igg", "igm", "inr", "ldh", "ldl", "lh", "mch", "mchc", "mcv",
  "mpv", "pcr", "psa", "pt", "pth", "ptt", "rbc", "rdw", "shbg", "tsh", "vldl", "wbc",
]);
const WORDS_SPECIAL = {
  "hba1c": "HbA1c", "a1c": "A1c", "b12": "B12", "b2m": "B2M", "co2": "CO2", "ft3": "FT3", "ft4": "FT4",
  "hs-crp": "hs-CRP", "nt-probnp": "NT-proBNP", "t3": "T3", "t4": "T4", "c3": "C3", "c4": "C4", "cd4": "CD4", "cd8": "CD8",
  "d-dimer": "D-dimer",
};
const wordsState = {q: "", allLabs: false};

const wordsCap = s => s ? s[0].toUpperCase() + s.slice(1) : "";
function wordsTitle(raw) {
  const s = String(raw || "").trim(), low = s.toLowerCase();
  if (!s) return "";
  if (Object.hasOwn(WORDS_SPECIAL, low)) return WORDS_SPECIAL[low];
  if (WORDS_ACRONYMS.has(low)) return low.toUpperCase();
  return wordsCap(s);
}
function wordsPickName(list) {
  if (!list || !list.length) return "";
  const clean = list.filter(x => !/\(external\)|,\s*auto$|#/i.test(x));
  const pool = clean.length ? clean : list;
  return pool.slice().sort((a, b) => b.length - a.length || a.localeCompare(b, "en", {sensitivity: "base"}))[0];
}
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

/* build the six sections in spec order from EXPLAIN (and SERIES names only, for profile labs). Returns [] when EXPLAIN is null */
function wordsSections({allLabs = false} = {}) {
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
    const title = wordsTitle(names[0] || "");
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
  // group non-watch series by their matched explanation entry, keeping only the shown name (never pts, dates, flags or ranges)
  const profileLabs = new Map();
  for (const s of (typeof SERIES !== "undefined" && Array.isArray(SERIES) ? SERIES : [])) {
    if (!s || s.watch) continue;
    const n = explainFind(EXPLAIN, s.name);
    if (n == null || !EXPLAIN.labs || !EXPLAIN.labs[n]) continue;
    const shown = nice(s.name);
    if (!profileLabs.has(n)) profileLabs.set(n, {shown: [], raw: []});
    const rec = profileLabs.get(n);
    if (!rec.shown.includes(shown)) rec.shown.push(shown);
    if (!rec.raw.includes(s.name)) rec.raw.push(s.name);
  }
  const labEntries = EXPLAIN.labs || [];
  const labIndices = allLabs ? labEntries.map((_, n) => n) : [...profileLabs.keys()];
  const labs = labIndices.map(n => {
    const e = labEntries[n], names = labNamesByIdx.get(n) || [], mine = profileLabs.get(n);
    const title = mine ? mine.shown[0] : wordsTitle(wordsPickName(names));
    const aliases = [...new Set([...(mine ? mine.shown.slice(1) : []), ...names])];
    const page = mine && typeof testPage === "function"
      ? (mine.raw.map(r => testPage(r)).find(p => p && /^https:\/\//.test(p.url || "")) || wordsLabPage(n, names, labCodesByIdx))
      : wordsLabPage(n, names, labCodesByIdx);
    return {id: `lab-${n}`, title, aliases, measures: e.measures, why: e.why, credit: e.credit || "",
      reviewed: e.reviewed === true, page: page || null, inProfile: !!mine};
  }).sort(wordsAlpha);

  const unitMap = new Map();
  for (const [k, u] of Object.entries(EXPLAIN.units || {})) {
    if (!u) continue;
    const sig = `${u.says}\u001f${u.text}`;
    if (!unitMap.has(sig)) unitMap.set(sig, {says: u.says, text: u.text, keys: []});
    unitMap.get(sig).keys.push(k);
  }
  const units = [...unitMap.values()].map((u, i) => ({
    id: `unit-${i}`, title: wordsCap(u.says), aliases: u.keys.sort(), text: u.text, credit: "",
  })).sort(wordsAlpha);

  const map = {results: byGroup.results, panels, labs, units, costs: byGroup.costs, records: byGroup.records};
  return WORDS_ORDER.map(id => ({id, title: WORDS_HEADINGS[id], items: map[id]}));
}

/* case-insensitive multi-word filter across title, aliases, text, measures, why, credit and review line */
function wordsFilter(sections, q) {
  const words = String(q || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return sections;
  const out = [];
  for (const sec of sections) {
    const items = sec.items.filter(it => {
      const review = typeof it.reviewed === "boolean" ? (it.reviewed ? EXPLAIN_SAYS.reviewed : EXPLAIN_SAYS.notReviewed) : "";
      const hay = [it.title, ...(it.aliases || []), it.text, it.measures, it.why, it.credit, review].filter(Boolean).join(" ").toLowerCase();
      return words.every(w => hay.includes(w));
    });
    if (items.length) out.push({...sec, items});
  }
  return out;
}

function wordsItemNode(it, secId) {
  const link = it.page && /^https:\/\//.test(it.page.url || "")
    ? el("p", {class: "words-more"}, el("a", {class: "ex-more", href: it.page.url, target: "_blank", rel: "noopener noreferrer",
      "aria-label": `${EXPLAIN_SAYS.more} ${it.page.site}: “${it.page.title}”, opens in a new tab`},
      el("span", {text: `${EXPLAIN_SAYS.more} ${it.page.site}`}), icon("external-link")))
    : null;
  const review = typeof it.reviewed === "boolean" ? (it.reviewed ? EXPLAIN_SAYS.reviewed : EXPLAIN_SAYS.notReviewed) : "";
  const metaParts = [it.credit ? it.credit.replace(/\.$/, "") + "." : "", review].filter(Boolean);
  const body = secId === "labs"
    ? [el("p", {class: "words-k", text: EXPLAIN_SAYS.measures}), el("p", {text: it.measures}),
       el("p", {class: "words-k", text: EXPLAIN_SAYS.why}), el("p", {text: it.why})]
    : [el("p", {text: it.text})];
  return el("article", {class: "words-item"},
    el("h3", {text: it.title}),
    secId === "units" && it.aliases.length ? el("p", {class: "words-aka", text: it.aliases.join(", ")}) : null,
    ...body,
    metaParts.length ? el("p", {class: "words-meta", text: metaParts.join(" ")}) : null,
    link);
}

function wordsClearSearch() {
  wordsState.q = "";
  const inp = $("#wordsQ");
  if (inp) { inp.value = ""; inp.focus(); }
  wordsDraw();
}

function wordsDraw() {
  const body = $("#wordsBody"), count = $("#wordsCount"), clear = $("#wordsClear");
  if (!body || !count) return;
  if (clear) clear.hidden = !wordsState.q.trim();
  const full = wordsSections({allLabs: wordsState.allLabs});
  const totalAllLabs = EXPLAIN && Array.isArray(EXPLAIN.labs) ? EXPLAIN.labs.length : 0;
  const mineCount = full.find(s => s.id === "labs")?.items.filter(x => x.inProfile).length ?? 0;
  const totalAll = full.reduce((n, s) => n + s.items.length, 0);
  const q = wordsState.q.trim();
  const shown = wordsFilter(full, q);
  const shownCount = shown.reduce((n, s) => n + s.items.length, 0);
  const word = n => `${n} ${n === 1 ? "entry" : "entries"}`;

  if (q) {
    count.textContent = shownCount ? `${shownCount} of ${word(totalAll)}` : `No matches for “${q}”.`;
  } else {
    count.textContent = word(totalAll);
  }

  if (q && !shown.length) {
    body.replaceChildren(el("div", {class: "card words-empty"},
      el("p", {text: `No words match “${q}”.`}),
      el("button", {type: "button", class: "btn small", text: "Clear search", onclick: wordsClearSearch})));
    return;
  }

  const nodes = shown.map(sec => {
    const hd = el("div", {class: "words-sec-hd"},
      el("h2", {id: `words-h-${sec.id}`, text: sec.title}),
      sec.id === "labs" ? el("div", {class: "words-sec-acts"},
        el("span", {class: "words-sec-n", text: wordsState.allLabs
          ? `${totalAllLabs} total`
          : `${mineCount} in this profile`}),
        el("button", {type: "button", class: "btn small", id: "wordsAllLabs", "aria-pressed": wordsState.allLabs ? "true" : "false",
          text: wordsState.allLabs ? "Show profile labs only" : "Show all labs",
          onclick: () => {
            wordsState.allLabs = !wordsState.allLabs;
            wordsDraw();
            $("#wordsAllLabs")?.focus();
          }})) : null);
    let inner;
    if (!sec.items.length) {
      const msg = sec.id === "panels"
        ? "No panel explanations are included yet."
        : sec.id === "labs"
          ? "No labs in this profile have an explanation yet. Use Show all labs to browse every lab."
          : "No entries yet.";
      inner = el("p", {class: "hint", text: msg});
    } else {
      inner = el("div", {class: "words-grid"}, ...sec.items.map(it => wordsItemNode(it, sec.id)));
    }
    return el("section", {class: "card words-sec", "aria-labelledby": `words-h-${sec.id}`}, hd, inner);
  });
  body.replaceChildren(...nodes);
}

function renderWords() {
  const root = $("#view-words");
  if (!root) return;
  tabHead(null, "Plain-language notes on what the tests, units and words in Sanguity mean. They describe each word in general, not about any result in these records.");
  if (!EXPLAIN) {
    root.replaceChildren(el("div", {class: "card words-empty"},
      el("p", {text: "Explanations aren't available right now. Your records still work as usual."})));
    return;
  }
  if (!root.querySelector("#wordsQ")) {
    const inp = el("input", {
      id: "wordsQ", class: "search", type: "search", value: wordsState.q,
      placeholder: "Search words, labs, units…", "aria-label": "Search words in your records",
      autocomplete: "off", spellcheck: "false",
      oninput: ev => { wordsState.q = ev.target.value; wordsDraw(); },
    });
    const clear = el("button", {type: "button", class: "btn small", id: "wordsClear", text: "Clear", hidden: !wordsState.q.trim(), onclick: wordsClearSearch});
    const tools = el("div", {class: "words-tools", role: "search"},
      el("span", {class: "search-box words-search"}, icon("search"), inp),
      clear,
      el("p", {class: "words-count", id: "wordsCount", role: "status"}));
    const body = el("div", {id: "wordsBody", class: "words-body"});
    root.replaceChildren(tools, body);
  }
  wordsDraw();
}
