/* Sanguity · the Documents tab (documents 1, #1399): every document the records link to (letters, scans, reports,
   the files a record came with), once however many records link to it, as the Timeline shows them: a record hidden
   by an edit takes its document with it, a renamed one its title.

   Where each part comes from: the list, GET api/profiles/{pid}/documents (server/documents.py: each document's
   records, Kind, type, pages, text's state and size, worked out with the records so no file is read), fetched once per
   profile and again when the records change (storeOn "events"); its title, date and source are its first record's
   the page has (DATA.events, byId; importName). The search finds every word typed in a title, a Kind's name or a
   source here, and, from 3 letters, the text read from a scan or a PDF's own text on the server (POST …/documents/
   search with snippets, 300 ms after the last key, in the request's body so no word is in an address); a document
   found by its text alone says the words around the match ("in its text: “…”"). An answer for an older query or
   another profile is dropped (docSeq). The facets (Kind, Year, Source, Key documents only) are OR within one and AND
   across them; on a phone they're a sheet opened by Filters.

   No period bar here: the period is the one every tab shares (core.js), so "every year" set on Documents would move
   the Timeline's and Labs'; the Year facet says which year instead. Offline, only a sentence: documents' files are
   never kept offline, so a list of them would only lead to errors. Kept for the visit (not saved): docState.
   Owners and editors add their own from the head's Add documents (doc-add.js, documents 2, #1400).
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
const DOC_KINDS = {letter: "Letter", report: "Report", imaging: "Imaging", lab: "Lab report", referral: "Referral",
  rx: "Prescription", bill: "Bill or statement", insurance: "Insurance", form: "Form or consent", key: "Key document", other: "Other"};
const DOC_PAGE = 100;   // rows drawn at first, and each Show more (1,000 would cost the tab its element budget)
const docState = {q: "", sort: "new", facets: {kind: new Set(), year: new Set(), source: new Set()}, key: false, shown: DOC_PAGE};
let docList = null;   // {pid, docs} once loaded; {pid, loading: true} on its way; {pid, failed: true}
let docSeq = 0, docTimer = null, docFound = {pid: null, q: "", snips: new Map()};   // the text search's last answer
let docUI = null;
storeOn(["events"], () => { docList = null; });   // the records changed (an edit, an import): asked again as the tab is drawn

const docCount = n => `${n} document${n === 1 ? "" : "s"}`;
const docWords = q => q.toLowerCase().split(/\s+/).filter(Boolean);

function docLoad() {
  const pid = PROFILE && PROFILE.id;
  if (pid == null || docList && docList.pid === pid) return;
  if (!DATA || !(DATA.events || []).length) { docList = {pid, docs: []}; return; }   // no record, so no document: said at once (#199)
  const mine = docList = {pid, loading: true};   // the records changing, or another profile, while it's on its way: its answer dropped
  mine.drawn = api(`profiles/${pid}/documents`).then(r => r.ok ? r.json() : Promise.reject())   // (drawn: docFocusFirst waits for it)
    .then(j => { if (docList === mine) docList = {pid, docs: j.docs || []}; }, () => { if (docList === mine) docList = {pid, failed: true}; })
    .finally(() => {
      if (docList?.pid === pid && !docList.loading && state.tab === "documents" && docUI?.wrap.isConnected) keepFocus(docDraw);
      docDrawerAgain(pid);
    });
}
/* (documents 2, #1400) the list come after the drawer was drawn on a document of this tab: drawn again in place
   (drawerKeep: not over words typed in it), now with its Delete or the line saying why not (drawer.js docDeletePart) */
function docDrawerAgain(pid) {
  if (state.tab !== "documents" || PROFILE?.id !== pid || !docList?.docs || !drawer.classList.contains("open") || state.selEv == null) return;
  const e = byId.get(state.selEv), d = e && DATA.details[e.id];
  if (!d || d.type !== "file" || !d.url || $("#dbody").querySelector(".doc-del, .doc-nodel") || docDeletable(d.url) == null) return;
  drawerKeep(() => openEvent(e));
}
/* (documents 2, #1400) whether the drawer's document (its address, url) can be deleted, from the list's own answer:
   "ok", or why not ("import", "bill", "linked": documents.py's delete field), or null when the list hasn't it (not
   loaded, another profile's, or one no record shown links to) */
function docDeletable(url) {
  const doc = /\/documents\/([^/#?]+)/.exec(url || "")?.[1];
  if (!doc || !docList?.docs || docList.pid !== PROFILE?.id) return null;
  return docList.docs.find(d => d.doc === doc)?.delete ?? null;
}
/* after a Delete (drawer.js) or an Add (doc-add.js, doc: the first document added): once the list is read and drawn
   again, focus on doc's row, else the list's first row, or the empty state's button where none is left; not when
   another tab or profile is shown by then, nor while the drawer or a dialog is open (focus stays there) */
async function docFocusFirst(pid, doc = null) {
  if (state.tab !== "documents" || !docUI) return;
  docLoad();
  await docList?.drawn?.catch(() => {});
  if (state.tab !== "documents" || PROFILE?.id !== pid || !docUI.wrap.isConnected || docList?.loading) return;
  if (drawer.classList.contains("open") || document.querySelector("dialog:modal")) return;
  docDraw();   // (none left: the empty state, said at once by docLoad, drawn here too)
  const mine = doc && [...docUI.list.querySelectorAll(".doc-row")].find(b => b.dataset.doc === doc);
  (mine || docUI.list.querySelector(".doc-row") || docUI.empty.querySelector("a, button"))?.focus();
}
/* the list joined with the records the page has: [{doc, e (its first record shown), kind, year, source, key, words}] */
function docRows() {
  if (!docList || !docList.docs) return [];
  const out = [];
  for (const d of docList.docs) {
    const evs = d.events.map(id => byId.get(id)).filter(Boolean);
    if (!evs.length) continue;   // its records hidden since the list came
    const e = evs[0], source = importName(e.imp) || "", kind = DOC_KINDS[d.kind] ? d.kind : "other";
    out.push({doc: d.doc, e, kind, year: String(zdate(e.ts).getFullYear()), source, key: evs.some(x => x.keyDoc),
      words: [e.title, DOC_KINDS[kind], source].join(" ").toLowerCase()});
  }
  return out;
}
const docFacetsOn = () => docState.facets.kind.size + docState.facets.year.size + docState.facets.source.size + (docState.key ? 1 : 0);
function docPasses(r) {
  const f = docState.facets;
  return (!f.kind.size || f.kind.has(r.kind)) && (!f.year.size || f.year.has(r.year)) && (!f.source.size || f.source.has(r.source)) && (!docState.key || r.key);
}
/* the text search: from 3 letters, 300 ms after the last key; its answer kept only for the query and profile it was asked for */
function docTextSearch() {
  clearTimeout(docTimer);
  const q = docState.q.trim(), pid = PROFILE && PROFILE.id, seq = ++docSeq;
  if (q.length < 3 || pid == null) { docFound = {pid, q, snips: new Map()}; return; }
  docTimer = setTimeout(() => {
    api(`profiles/${pid}/documents/search`, {method: "POST", body: JSON.stringify({q, snippets: true})})
      .then(r => r.ok ? r.json() : Promise.reject())
      .then(j => {
        if (seq !== docSeq || docState.q.trim() !== q || !PROFILE || PROFILE.id !== pid) return;   // a late answer: another query or profile
        docFound = {pid, q, snips: new Map(Object.entries(j.snippets || {}))};
        if (state.tab === "documents") keepFocus(docDraw);
      }, () => {});
  }, 300);
}
function docClear() {
  docState.q = ""; docState.key = false; docState.shown = DOC_PAGE;
  for (const s of Object.values(docState.facets)) s.clear();
  docUI.q.value = "";
  docTextSearch();
  docDraw();
  announce("Filters cleared.");
  docUI.q.focus();
}
function docBuild() {
  const q = el("input", {class: "search", id: "docQ", type: "search", placeholder: "Search titles and the text found in them", autocomplete: "off"});
  q.addEventListener("input", () => { docState.q = q.value; docState.shown = DOC_PAGE; docTextSearch(); docDraw(); });
  const sort = el("select", {id: "docSort", "aria-label": "Sort documents"},
    el("option", {value: "new", text: "Newest first"}), el("option", {value: "old", text: "Oldest first"}), el("option", {value: "title", text: "Title A–Z"}));
  sort.addEventListener("change", () => { docState.sort = sort.value; docState.shown = DOC_PAGE; docDraw(); });
  const btn = el("button", {class: "btn", type: "button", id: "docFilterBtn", "aria-expanded": false, text: "Filters"});
  const facets = el("aside", {id: "docFacets", "aria-label": "Filters"});
  const sheet = phoneSheet("Filters", el("div", {class: "sheet-body doc-sheet"}),
    el("div", {class: "sheet-foot"}, el("button", {class: "btn primary", type: "button", text: "Done", onclick: () => sheet.close()})));
  btn.addEventListener("click", () => { openDialog(sheet, {as: "sheet"}); btn.setAttribute("aria-expanded", "true"); });
  sheet.addEventListener("close", () => btn.setAttribute("aria-expanded", "false"));
  const tools = el("div", {id: "docTools", class: "doc-tools"},
    el("label", {class: "vh", for: "docQ", text: "Search documents"}),
    el("span", {class: "search-box"}, icon("search"), q), sort, btn);
  const count = el("p", {id: "docCount", class: "doc-count", role: "status"});
  const list = el("ul", {id: "docList", class: "doc-list"});
  const more = el("div", {class: "doc-more"});
  const empty = el("div", {class: "doc-empty"});
  const main = el("div", {class: "doc-main"}, count, list, more, empty);
  const body = el("div", {class: "doc-body"}, facets, main);
  // the page's head (documents 2, #1400): Add documents (doc-add.js) for those who can add, with documents or none
  const add = el("button", {class: "btn primary", type: "button", id: "docAdd", text: "Add documents", onclick: () => docAddOpen()});
  const head = el("div", {id: "docHead", class: "doc-head"}, add);
  const wrap = el("div", {class: "card docs-card"}, head, tools, body);
  docUI = {wrap, head, add, tools, q, sort, btn, facets, sheet, count, list, more, empty, body};
  PHONE.addEventListener("change", () => { if (docUI.wrap.isConnected) { docPlace(); if (!PHONE.matches) sheet.close(); } });
  // files dropped while the Documents tab is shown, by someone who can add: into Add documents (doc-add.js), not an
  // upload; on any other tab, or for a viewer, drop.js goes on as before (docAddPut leaves the list alone while an Add
  // is on its way)
  if (typeof SgDrop !== "undefined")
    SgDrop.here({zone: wrap, take: items => docAddOpen(items.map(i => i.file))}, null, () => state.tab === "documents" && canEdit());
}
/* the facets: beside the list, or in the Filters sheet on a phone */
function docPlace() {
  const {facets, sheet, body, btn} = docUI;
  btn.hidden = !PHONE.matches;
  if (PHONE.matches) { if (facets.parentElement !== sheet.querySelector(".doc-sheet")) sheet.querySelector(".doc-sheet").append(facets); }
  else if (facets.parentElement !== body) body.prepend(facets);
}
function renderDocuments() {
  tabHead("Documents");
  const box = $("#view-documents");
  if (typeof OFFLINE !== "undefined" && OFFLINE.on) {   // documents' files are never kept offline
    box.replaceChildren(el("div", {class: "card empty-state"}, el("p", {text: "The list of documents needs the server: you're offline."})));
    return;
  }
  if (!docUI) docBuild();
  if (docUI.q.value !== docState.q) docUI.q.value = docState.q;
  docUI.sort.value = docState.sort;
  docUI.head.hidden = !canEdit();   // (offline it isn't drawn: above)
  if (box.firstChild !== docUI.wrap || box.childNodes.length > 1) box.replaceChildren(docUI.wrap);
  docPlace();
  if (docFound.pid !== (PROFILE && PROFILE.id)) docTextSearch();   // another profile: its own text search
  docLoad();
  docDraw();
}
/* one facet: a fieldset of labelled checkboxes, each with its count; none drawn with one value or none */
function docFacet(name, legend, values, rows, pick) {
  if (values.length < 2) return null;
  const on = docState.facets[name];
  return el("fieldset", {class: "doc-facet"}, el("legend", {text: legend}), ...values.map(([v, text], i) => {
    const id = `docF-${name}-${i}`, n = rows.filter(r => pick(r) === v).length;
    const box = el("input", {type: "checkbox", id, checked: on.has(v) || null});
    box.addEventListener("change", () => { box.checked ? on.add(v) : on.delete(v); docState.shown = DOC_PAGE; keepFocus(docDraw); });
    return el("div", {class: "doc-check"}, box, el("label", {for: id}, text, el("span", {class: "muted", text: ` (${n})`})));
  }));
}
function docDraw() {
  if (!docUI) return;
  const {count, list, more, empty, facets, tools, btn} = docUI;
  const all = docRows(), total = all.length;
  more.replaceChildren(); empty.replaceChildren();
  if (!docList || docList.loading || docList.failed) {
    list.replaceChildren(); facets.replaceChildren();
    count.textContent = docList?.failed ? "The list of documents couldn't be loaded. Try again in a moment." : "Loading documents…";
    return;
  }
  const none = !total;
  tools.hidden = none; facets.hidden = none;
  if (none) {   // (#199) what would be here, and the next step for those who can take it
    list.replaceChildren(); facets.replaceChildren(); count.textContent = "";
    empty.replaceChildren(canEdit()
      ? emptyState("No documents yet. Letters, scans and reports that come with your records show here.",
        {href: `sources.html?profile=${PROFILE.id}#upload`, text: "Upload files"}, {cls: ""})
      : emptyState("Documents added to this profile show here.", null, {cls: ""}));
    return;
  }
  // the facets, counted over every document
  const kinds = Object.keys(DOC_KINDS).filter(k => all.some(r => r.kind === k)).map(k => [k, DOC_KINDS[k]]);
  const years = [...new Set(all.map(r => r.year))].sort((a, b) => b.localeCompare(a)).map(y => [y, y]);
  const sources = [...new Set(all.map(r => r.source).filter(Boolean))].sort((a, b) => a.localeCompare(b)).map(s => [s, s]);
  const keys = all.filter(r => r.key).length;
  let keyBox = null;
  if (keys) {
    const k = el("input", {type: "checkbox", id: "docKeyOnly", checked: docState.key || null});
    k.addEventListener("change", () => { docState.key = k.checked; docState.shown = DOC_PAGE; keepFocus(docDraw); });
    keyBox = el("div", {class: "doc-check doc-key"}, k, el("label", {for: "docKeyOnly"}, "Key documents only", el("span", {class: "muted", text: ` (${keys})`})));
  }
  facets.replaceChildren(...present(docFacet("kind", "Kind", kinds, all, r => r.kind), docFacet("year", "Year", years, all, r => r.year),
    docFacet("source", "Source", sources, all, r => r.source), keyBox));
  const nOn = docFacetsOn();
  btn.textContent = nOn ? `Filters (${nOn})` : "Filters";
  // the search: every word in its title, Kind or source; or found in its text (from the server, for this query)
  const q = docState.q.trim(), words = docWords(q);
  const snips = docFound.q === q && docFound.pid === (PROFILE && PROFILE.id) ? docFound.snips : new Map();
  const rows = [];
  for (const r of all) {
    if (!docPasses(r)) continue;
    const byWords = !words.length || words.every(w => r.words.includes(w));
    if (byWords) rows.push({...r, snip: null});
    else if (snips.has(r.doc)) rows.push({...r, snip: snips.get(r.doc)});
  }
  const title = r => (r.e.title || "").toLowerCase();
  rows.sort(docState.sort === "title" ? (a, b) => title(a).localeCompare(title(b)) || b.e.ts - a.e.ts
    : docState.sort === "old" ? (a, b) => a.e.ts - b.e.ts || a.doc.localeCompare(b.doc) : (a, b) => b.e.ts - a.e.ts || a.doc.localeCompare(b.doc));
  count.textContent = rows.length === total && !q && !nOn ? docCount(total) : `${rows.length} of ${docCount(total)}`;
  if (!rows.length) {
    list.replaceChildren();
    const said = q && nOn ? `Nothing matches “${q}” with these filters.` : q ? `Nothing matches “${q}”.` : "No documents with these filters.";
    empty.replaceChildren(emptyState(said, {onclick: docClear, text: "Clear filters"}, {cls: ""}));
    return;
  }
  const shown = rows.slice(0, docState.shown);
  list.replaceChildren(...shown.map(docRow));
  const left = rows.length - shown.length;
  if (left > 0) {
    const n = Math.min(DOC_PAGE, left);
    more.append(el("button", {class: "btn", type: "button", id: "docMore", text: n === DOC_PAGE ? "Show 100 more" : `Show ${n} more`, onclick() {
      const from = docState.shown;
      docState.shown += DOC_PAGE;
      docDraw();
      list.children[from]?.querySelector("button")?.focus();   // the first of the rest
    }}));
  }
}
function docRow(r) {
  const e = r.e;
  return el("li", {}, el("button", {class: "doc-row", type: "button", "data-doc": r.doc, onclick: () => openEvent(byId.get(e.id))},
    kindIcon(e.k, "doc-ico"),
    el("span", {class: "doc-txt"},
      el("span", {class: "doc-t", text: e.title || "Document"}),
      el("span", {class: "doc-m"}, fmtD(e.ts), " · ", DOC_KINDS[r.kind], r.source ? el("span", {class: "doc-src", text: " · " + r.source}) : null),
      r.snip ? el("span", {class: "doc-snip", text: `in its text: “${r.snip}”`}) : null)));
}
/* the drawer's Open on the Timeline (drawer.js, on this tab): the Timeline over the record's year, with it open in the
   drawer, as the palette opens a record (palette.js openEv) */
function docOnTimeline(e) {
  const y = zdate(e.ts).getFullYear();
  setRange(dayTs(y + "-01-01") - DAY / 2, dayTs(y + "-12-31") + DAY / 2 - 1);   // (dayTs is a day's noon: from its first moment to its last)
  pickTab("timeline", "timeline");
  openEvent(e);
}
