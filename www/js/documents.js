/* Sanguity · the Documents tab (documents 1, #1399): every document the records link to (letters, scans, reports,
   the files a record came with), once however many records link to it, as the Timeline shows them: a record hidden
   by an edit takes its document with it, a renamed one its title.

   Where each part comes from: the list, GET api/profiles/{pid}/documents (server/documents.py: each document's
   records, Kind, type, pages, text's state and size, worked out with the records so no file is read), fetched once per
   profile and again when the records change (storeOn "events"); its title, date and source are its first record's
   the page has (DATA.events, byId; importName). The search finds every word typed in a title, a Kind's name or a
   source here, and what people wrote in its catalogue (documents 3, #1401: its tags' names, its From and its note), and,
   from 3 letters, the text read from a scan or a PDF's own text on the server (POST …/documents/
   search with snippets, 300 ms after the last key, in the request's body so no word is in an address), each word in any
   of them; a document found by its text says the words around the match ("in its text: “…”"). An answer for an older query or
   another profile is dropped (docSeq). The facets (Kind, Tags, From, Year, Source, Linked, Key documents only) are OR
   within one and AND across them; on a phone they're a sheet opened by Filters. A value's count is the documents that
   have it under the view, the search and the other facets' ticks. A facet with many values draws a few (docFew),
   the rest under Show all. What's ticked is said over the list too (docOnDraw), each with its own button that takes it off.

   Linked records (documents 3b, #1766; doc-links.js): each document's links come with the list; a row whose links
   are all gone (unlinked, or their records no longer here; one hidden on the Timeline still counts, #1905) says "Not linked to any record", and the Linked facet's one
   choice shows only those. Such a document stays listed.

   The catalogue (documents 3, #1401): each document's is its first record's "doc" (server/doccat.py annotate; the one
   doc-details.js edits). Above the facets, two views: All documents, and the Inbox, the documents added by hand
   (doc-add.js) and not filed yet (doc.filed false), each with "In the Inbox" and, for owners and editors, its own Mark
   filed (PUT …/documents/{doc}/details {"filed": true}). A row shows its tags' chips (util-app.js docTagChip); owners and
   editors get a checkbox on each row to choose it (docState.picked) for what's done to several at once (doc-bulk.js: the
   bar over the list, and several downloaded as one zip). A document in the Inbox whose text suggests a date, From or
   title (documents 4, #1402: server/docsuggest.py) says it under its row, for everyone who sees the row; owners and
   editors get Use these (they're sent as its details, so it's filed) and Not these (put away: neither filed nor logged).

   No period bar here: the period is the one every tab shares (core.js), so "every year" set on Documents would move
   the Timeline's and Labs'; the Year facet says which year instead. Offline, only a sentence: documents' files are
   never kept offline, so a list of them would only lead to errors. Kept for the visit: docState (saved as a view of
   one's own by doc-views.js, documents 5).
   Owners and editors add their own from the head's Add documents (doc-add.js, documents 2, #1400).
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
const DOC_KINDS = {letter: "Letter", report: "Report", imaging: "Imaging", lab: "Lab report", referral: "Referral",
  rx: "Prescription", bill: "Bill or statement", insurance: "Insurance", appeal: "Appeal", form: "Form or consent", key: "Key document", other: "Other"};
const DOC_PAGE = 25;   // rows drawn at first, and each Show more (a screen or two; 1,000 would cost the tab its element budget)
const DOC_FEW = 6;   // a facet's values drawn before its Show all, when it would hide 3 or more
const docWide = new Set();   // the facets whose every value is shown (kept for the visit)
const docState = {q: "", sort: "new", view: "all", facets: {kind: new Set(), tag: new Set(), from: new Set(), year: new Set(), source: new Set(), linked: new Set()},
  key: false, shown: DOC_PAGE, picked: new Set(), pid: null};   // pid: the profile its tags and Froms are of (documents 5)
let docList = null;   // {pid, docs} once loaded; {pid, loading: true} on its way; {pid, failed: true}
let docSeq = 0, docTimer = null, docFound = {pid: null, q: "", gen: 0, hit: () => undefined};   // the text search's last answer (gen: util-app.js DOCS_GEN)
let docUI = null;
let docNext = null;   // (docWaitAsk) the list just asked for, put in place with the records it came with
storeOn(["events"], () => { docsFoundAgain(); docList = docNext && docNext.pid === PROFILE?.id ? docNext : null; });   // the records changed (an edit, an import): asked again as the tab is drawn

const docCount = n => `${n} document${n === 1 ? "" : "s"}`;
/* lower case with accents off, however they're stored, as the server searches the texts (documents.py unaccented) */
const docFold = s => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC");
const docWords = q => docFold(q).split(/\s+/).filter(Boolean);

function docLoad() {
  const pid = PROFILE && PROFILE.id;
  if (pid == null || docList && docList.pid === pid && !docList.failed) return;   // (one that failed: asked again when next needed, #1398)
  if (!DATA || !(DATA.events || []).length) { docList = {pid, docs: []}; return; }   // no record, so no document: said at once (#199)
  const mine = docList = {pid, loading: true};   // the records changing, or another profile, while it's on its way: its answer dropped
  mine.drawn = api(`profiles/${pid}/documents`).then(r => r.ok ? r.json() : Promise.reject())   // (drawn: docFocusFirst waits for it)
    .then(j => { if (docList === mine) docList = {pid, docs: j.docs || [], rev: j.rev}; }, () => { if (docList === mine) docList = {pid, failed: true}; })
    .finally(() => {
      if (docList?.pid === pid && !docList.loading && state.tab === "documents" && docUI?.wrap.isConnected) keepFocus(docDraw);
      docDrawerAgain(pid);
      docReadAgain(pid);
      docWaitWatch();
    });
}
/* (#1401) documents still to be read (the list's "reading": the server reads a new one's text in the background, then
   runs the Document rules on it and makes its suggestion): said over the list, and the list asked again until none is,
   each wait half as long again as the last, up to 15 s, for 5 minutes of waiting at most after one is first seen (only
   time waited with this tab shown and the page not hidden counts, and coming back asks once before giving up), and not
   again once the list is refused (401, 403, 404). Asked in the background (no sign-in use, #1063). What came is put in
   place without moving focus or closing anything: the list, its counts and facets (docApply) and an open document's
   panel (docPanelFresh), never over an edit open in it */
const DOC_WAIT_FIRST = 1500, DOC_WAIT_MOST = 15000, DOC_WAIT_FOR = 5 * 60 * 1000;
let docWait = null;   // {pid, ids, spent (ms waited), from (the wait planned began), delay, timer, busy, owed (ask at once), over, gone, announced}
const docShown = () => !document.hidden && state.tab === "documents";
const docWaiting = () => docList?.docs && docList.pid === PROFILE?.id ? docList.docs.filter(d => d.reading).map(d => d.doc) : [];
function docWaitWatch() {
  if (!docList?.docs || docList.pid !== PROFILE?.id) return;   // (a list on its way: looked at once it's here, the time as it was)
  const ids = docWaiting();
  if (docWait && (!ids.length || docWait.pid !== PROFILE.id)) { clearTimeout(docWait.timer); docWait = null; docWaitSaid(); }
  if (ids.length) {
    if (!docWait || ids.some(i => !docWait.ids.has(i))) {   // one more to wait for: the time starts again
      clearTimeout(docWait?.timer);
      docWait = {pid: PROFILE.id, ids: new Set(ids), spent: 0, delay: DOC_WAIT_FIRST, timer: null};
    }
    docWaitSaid();
    docWaitPlan();
  }
}
function docWaitSaid() {
  if (!docUI) return;
  const n = docWaiting().length;
  const said = !n || !docWait || docWait.gone ? "" : docWait.over ? "Still being read. Reload the page later to see what was found."
    : n === 1 ? "Reading its text…" : `Reading the text of ${n} documents…`;
  if (docUI.reading.textContent !== said) docUI.reading.textContent = said;
}
function docWaitPlan() {
  const w = docWait;
  if (!w || w.gone || !docShown()) return;
  // (announced with Documents shown, once: a record's drawer asks for the list on other tabs too)
  if (!w.announced) { w.announced = true; announce(docUI?.reading.textContent); }
  if (w.timer || w.busy || w.over) return;
  if (!w.owed && w.spent >= DOC_WAIT_FOR) { w.over = true; docWaitSaid(); announce(docUI.reading.textContent); return; }
  w.from = Date.now();
  w.timer = setTimeout(() => docWaitAsk(w), w.owed ? 0 : w.delay);
}
/* the wait planned put off (the page hidden, another tab shown), what was waited of it counted */
function docWaitPause() {
  const w = docWait;
  if (!w?.timer) return;
  clearTimeout(w.timer);
  w.timer = null;
  w.spent += Date.now() - w.from;
}
/* shown again: asked once at once, even with the time used up */
function docWaitBack() {
  const w = docWait;
  if (!w || !docShown()) return;
  docWaitPause();
  Object.assign(w, {owed: true, over: false, delay: DOC_WAIT_FIRST});
  docWaitSaid();
  docWaitPlan();
}
document.addEventListener("visibilitychange", () => document.hidden ? docWaitPause() : docWaitBack());
async function docWaitAsk(w) {
  if (docWait !== w || !docShown() || PROFILE?.id !== w.pid) { docWaitPause(); return; }
  w.spent += Date.now() - w.from;
  w.timer = null;
  w.owed = false;
  w.busy = true;
  const pid = w.pid, list = docList, was = DATA;
  try {
    const r = list?.docs ? await api(`profiles/${pid}/documents`, background()) : null;
    // signed out, or the profile no longer this account's: not asked again, and nothing left said to be on its way
    if (r && [401, 403, 404].includes(r.status)) { w.gone = true; docWaitSaid(); }
    const j = r?.ok ? await r.json() : null;
    if (j && (j.rev !== list.rev || JSON.stringify(j.docs) !== JSON.stringify(list.docs))) {
      let data = null;
      if (j.rev !== list.rev) {
        const d = await api(`profiles/${pid}/data`, background());
        data = d.status === 200 ? await d.json() : null;
      }
      // (not over another profile or tab, records or a list that came meanwhile, or a row's change on its way)
      if ((data || j.rev === list.rev) && PROFILE?.id === pid && state.tab === "documents" && docList === list && DATA === was
          && !docUI.list.querySelector("[aria-busy=true]")) docApply({pid, docs: j.docs || [], rev: j.rev}, data, list);
    }
  } catch (e) {}   // not reached: asked again
  w.busy = false;
  w.delay = Math.min(w.delay * 1.5, DOC_WAIT_MOST);
  if (docWait === w) docWaitWatch();
}
/* where focus is in the list or the facets, by what it is rather than by its place or words, which a read changes */
function docSpot() {
  const a = document.activeElement;
  if (docUI.list.contains(a)) {
    const doc = a.closest("li")?.querySelector(".doc-row")?.dataset.doc, cls = ["doc-row", "doc-pick", "doc-file"].find(c => a.classList.contains(c)), text = a.textContent;
    return () => {
      const li = [...docUI.list.querySelectorAll(".doc-row")].find(b => b.dataset.doc === doc)?.closest("li");
      return li && ((cls ? li.querySelector("." + cls) : [...li.querySelectorAll("button")].find(b => b.textContent === text)) || li.querySelector(".doc-row"));
    };
  }
  if (docUI.facets.contains(a) && typeof a.selectionStart === "number" && a.id) {   // a name being typed (doc-views.js): its caret kept
    const {id, selectionStart: from, selectionEnd: to, selectionDirection: way} = a;
    return () => { const x = document.getElementById(id); x?.setSelectionRange(from, to, way); return x; };
  }
  if (docUI.facets.contains(a) && a.matches(".doc-facet input")) {
    const legend = a.closest("fieldset").querySelector("legend").textContent, value = a.labels[0].firstChild.textContent;
    return () => [...docUI.facets.querySelectorAll(".doc-facet input")].find(x => x.closest("fieldset").querySelector("legend").textContent === legend
      && x.labels[0].firstChild.textContent === value);
  }
  return null;
}
function docApply(next, data, was) {
  const spot = docSpot();
  docsFoundAgain();   // (a text read since may have what was searched for)
  docTextSearch();
  if (data) {
    docReadRev = `${next.pid}:${next.rev}`;
    docNext = next;
    try { storeRecords(data); } finally { docNext = null; }
  } else {
    docList = next;
    keepFocus(docDraw);
  }
  const to = spot?.();
  if (to && to !== document.activeElement) to.focus({preventScroll: true});
  docPanelFresh(next, was);
}
/* the open document's panel: its Details, and its text's part once it's read, drawn again where they are (the file
   shown beside them isn't loaded again). An edit open there is left as it is, and looked at again until it's closed */
let docPanelTimer = null;
function docPanelFresh(next, was, until = Date.now() + DOC_WAIT_FOR) {
  clearTimeout(docPanelTimer);
  const cat = drawer.classList.contains("open") && $("#docCat"), e = cat && state.selEv != null ? byId.get(state.selEv) : null;
  if (!e || PROFILE?.id !== next.pid) return;
  const {doc, url} = cat.dataset, now = next.docs.find(d => d.doc === doc), before = was.docs.find(d => d.doc === doc);
  const box = $("#dbody .doc-text");
  // (one already showing the words is left, open or not; asked by the page itself, so in the background)
  if (box && !box.querySelector("details") && now && before?.text === "waiting" && now.text !== "waiting")
    box.replaceWith(docText({url, ext: now.ext}, null, background()));
  if ($("#docCatForm")?.childElementCount || cat.querySelector("[aria-disabled=true]")) {
    if (Date.now() < until) docPanelTimer = setTimeout(() => docPanelFresh(next, {docs: next.docs}, until), 1000);
    return;
  }
  const fresh = docDetailsPart(e, {type: "file", url})?.part[0];
  if (!fresh || fresh.textContent === cat.textContent) return;
  const at = cat.contains(document.activeElement) ? document.activeElement.id : null;
  cat.replaceWith(fresh);
  if (at) (document.getElementById(at) || $("#docEdit"))?.focus({preventScroll: true});
}
/* (#1402) what the list says of a document's Kind, From and the rest (cat) is newer than what the records the page holds
   say (a Document rule run once its text was read): the records read again and drawn in place, and the drawer showing one
   of them too (drawerKeep: not over words typed in it). Not drawn once another tab is shown, or over records that came
   meanwhile; once per revision of the records, so a difference that stays isn't asked for again and again. One not
   read, or come too late, drops the list (still drawn, of no profile to docLoad), so Documents, shown again, asks */
let docReadRev = null;
async function docReadAgain(pid) {
  const list = docList, was = DATA, rev = `${pid}:${list?.rev}`;
  if (PROFILE?.id !== pid || !list?.docs || list.pid !== pid || docReadRev === rev) return;
  const old = list.docs.some(d => d.cat && d.events.some(id => byId.get(id)?.doc && JSON.stringify(byId.get(id).doc) !== JSON.stringify(d.cat)));
  if (!old) return;
  const data = await api(`profiles/${pid}/data`).then(r => r.status === 200 ? r.json() : null).catch(() => null);
  if (!data || PROFILE?.id !== pid || state.tab !== "documents" || DATA !== was) {
    if (docList === list) docList = {...list, pid: null};
    return;
  }
  docReadRev = rev;
  storeRecords(data);
  const e = drawer.classList.contains("open") && state.selEv != null ? byId.get(state.selEv) : null;
  if (e?.doc) drawerKeep(() => openEvent(e));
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
/* the list joined with the records the page has: [{doc, e (its first record shown), kind, year, source, key, cat (its
   catalogue: the first record's doc), inbox (added by hand, not filed yet), tags (the ids of the profile's tags it
   has), from, linked (its links to records still here: documents 3b, doc-links.js), suggest (documents 4, #1402: the
   date, From and title its text suggests, {date?, from?, title?}, while it's in the Inbox; else null), words, ids (its
   records shown: documents 5, a saved view's card finds it by its text with them)}] */
function docRows() {
  if (!docList || !docList.docs) return [];
  const out = [], tagOf = new Map((DATA?.docTags || []).map(t => [t.id, t]));
  for (const d of docList.docs) {
    const evs = d.events.map(id => byId.get(id)).filter(Boolean);
    if (!evs.length) continue;   // its records hidden since the list came
    const e = evs[0], source = importName(e.imp) || "", kind = DOC_KINDS[d.kind] ? d.kind : "other";
    const cat = (evs.find(x => x.doc) || e).doc || {};
    const tags = (Array.isArray(cat.tags) ? cat.tags : []).filter(t => tagOf.has(t)), from = typeof cat.from === "string" ? cat.from : "";
    const linked = (Array.isArray(d.links) ? d.links : []).filter(l => !l.gone).length;
    out.push({doc: d.doc, e, kind, year: String(zdate(e.ts).getFullYear()), source, key: evs.some(x => x.keyDoc), cat, inbox: cat.filed === false, tags, from, linked,
      suggest: docSuggested(cat), ids: evs.map(x => x.id),
      words: docFold([e.title, DOC_KINDS[kind], source, ...tags.map(t => tagOf.get(t).name), from, typeof cat.note === "string" ? cat.note : ""].join(" "))});
  }
  return out;
}
const docInboxCount = () => docRows().filter(r => r.inbox).length;
const docHit = () => docFound.q === docState.q.trim() && docFound.pid === (PROFILE && PROFILE.id) ? docFound.hit : () => undefined;   // the text search's answer, when it's for this query
const docFacetsOn = () => Object.values(docState.facets).reduce((n, s) => n + s.size, 0) + (docState.key ? 1 : 0);
function docPasses(r, st = docState) {
  const f = st.facets;
  return (st.view !== "inbox" || r.inbox) && (!f.kind.size || f.kind.has(r.kind)) && (!f.tag.size || r.tags.some(t => f.tag.has(t)))
    && (!f.from.size || f.from.has(r.from)) && (!f.year.size || f.year.has(r.year)) && (!f.source.size || f.source.has(r.source)) && (!st.key || r.key)
    && (!f.linked.has("none") || !r.linked);
}
/* (documents 5, #1402) the rows st shows, in its order: its view and facets (docPasses), then its search: every word in
   a row's words or in its text (hit(r), docTextHits': {words, those its text has, snip}, or undefined). The tab's one rule,
   and a saved view's card's (doc-views.js docViewFill) */
const docTextHits = j => r => j.words?.[r.doc] && {words: j.words[r.doc], snip: j.snippets?.[r.doc]};
function docMatch(all, st, hit) {
  const rows = docSearched(all.filter(r => docPasses(r, st)), st.q, hit), title = r => (r.e.title || "").toLowerCase();
  return rows.sort(st.sort === "title" ? (a, b) => title(a).localeCompare(title(b)) || b.e.ts - a.e.ts
    : st.sort === "old" ? (a, b) => a.e.ts - b.e.ts || a.doc.localeCompare(b.doc) : (a, b) => b.e.ts - a.e.ts || a.doc.localeCompare(b.doc));
}
/* those of rows the search q finds, each with the words around its match in its text, or none */
function docSearched(rows, q, hit) {
  const words = docWords(q.trim()), out = [];
  for (const r of rows) {
    if (!words.length || words.every(w => r.words.includes(w))) { out.push({...r, snip: null}); continue; }
    const h = hit(r);
    if (h && words.every(w => r.words.includes(w) || h.words.includes(w))) out.push({...r, snip: h.snip || null});
  }
  return out;
}
/* the rows a facet's counts are of: those found (the search's), under the view and every facet but its own (name; "key":
   Key documents only) */
const docCounted = (found, name, st = docState) => found.filter(r => docPasses(r, name === "key" ? {...st, key: false} : {...st, facets: {...st.facets, [name]: new Set()}}));
/* the text search: from 3 letters, 300 ms after the last key; its answer kept only for the query and profile it was asked for */
function docTextSearch() {
  clearTimeout(docTimer);
  const q = docState.q.trim(), pid = PROFILE && PROFILE.id, seq = ++docSeq, gen = DOCS_GEN;
  if (q.length < 3 || pid == null) { docFound = {pid, q, gen: DOCS_GEN, hit: () => undefined}; return; }
  docTimer = setTimeout(() => {
    api(`profiles/${pid}/documents/search`, {method: "POST", body: JSON.stringify({q, snippets: true})})
      .then(r => r.ok ? r.json() : Promise.reject())
      .then(j => {
        if (seq !== docSeq || docState.q.trim() !== q || !PROFILE || PROFILE.id !== pid) return;   // a late answer: another query or profile
        docFound = {pid, q, gen, hit: docTextHits(j)};
        if (state.tab === "documents") keepFocus(docDraw);
      }, () => {});
  }, 300);
}
function docClear() {
  docState.q = ""; docState.key = false; docState.shown = DOC_PAGE; docState.view = "all";
  for (const s of Object.values(docState.facets)) s.clear();
  docUI.q.value = "";
  docTextSearch();
  docDraw();
  announce("Filters cleared.");
  docUI.q.focus();
}
/* over the list, each facet value ticked as a button that takes it off, then Clear filters: those alone, the view and the
   search staying (docClear, offered when nothing matches, clears them too). on: [[its words, what takes it off]] */
function docOnDraw(on) {
  const off = (take, i) => {
    take(); docState.shown = DOC_PAGE;
    keepFocus(docDraw);
    const left = docUI.on.querySelectorAll(".doc-on");
    (left[Math.min(i, left.length - 1)] || docUI.q).focus();   // (the next one, or the last; none left, the search)
  };
  docUI.on.hidden = !on.length;
  docUI.on.replaceChildren(...on.map(([text, take], i) => el("button", {class: "doc-on", type: "button", id: `docOn${i}`,
    "aria-label": `Remove filter ${text}`, onclick: () => off(take, i)}, el("span", {text}), icon("x"))),
  ...(on.length ? [el("button", {class: "doc-on-clear", type: "button", id: "docOnClear", text: "Clear filters", onclick() {
    for (const x of Object.values(docState.facets)) x.clear();
    docState.key = false; docState.shown = DOC_PAGE;
    docDraw();
    announce("Filters cleared.");
    docUI.q.focus();
  }})] : []));
}
function docBuild() {
  const q = el("input", {class: "search", id: "docQ", type: "search", placeholder: "Search titles, text, tags, From and notes", autocomplete: "off"});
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
  const on = el("div", {id: "docOn", class: "doc-ons", role: "group", "aria-label": "Filters on", hidden: ""});
  const reading = el("p", {id: "docReading", class: "doc-reading"});   // (#1401, docWaitSaid; announced once, not each count)
  const list = el("ul", {id: "docList", class: "doc-list"});
  const more = el("div", {class: "doc-more"});
  const empty = el("div", {class: "doc-empty"});
  // for owners and editors: every row now in the list chosen (doc-bulk.js)
  const pickAll = el("button", {class: "btn small", type: "button", id: "docPickAll", hidden: "", text: "Select all shown", onclick: () => docPickShown()});
  const main = el("div", {class: "doc-main"}, el("div", {class: "doc-counts"}, count, pickAll), on, reading, list, more, empty);
  const body = el("div", {class: "doc-body"}, facets, main);
  // the page's head (documents 2, #1400): Add documents (doc-add.js) for those who can add, with documents or none
  const add = el("button", {class: "btn primary", type: "button", id: "docAdd", text: "Add documents", onclick: () => docAddOpen()});
  // (#1401) and to the profile's Document rules, for those who may change them (the head is theirs alone); its address set
  // as the tab is drawn, with the profile's id
  const rules = el("a", {id: "docRulesLink", class: "doc-rules-link", text: "Document rules"});
  const head = el("div", {id: "docHead", class: "doc-head"}, rules, add);
  const wrap = el("div", {class: "card docs-card"}, head, tools, body);
  docUI = {wrap, head, rules, add, tools, q, sort, btn, facets, sheet, count, pickAll, on, reading, list, more, empty, body};
  PHONE.addEventListener("change", () => { if (docUI.wrap.isConnected) { docPlace(); if (!PHONE.matches) sheet.close(); } });
  // the wait for a document being read: put off as another tab is shown, taken up as this one is shown again
  const view = $("#view-documents");
  new MutationObserver(() => view.hidden ? docWaitPause() : docWaitBack()).observe(view, {attributes: true, attributeFilter: ["hidden"]});
  // files dropped while the Documents tab is shown, by someone who can add: into Add documents (doc-add.js), not an
  // upload; on any other tab, or for a viewer, drop.js goes on as before (docAddPut leaves the list alone while an Add
  // is on its way)
  if (typeof SgDrop !== "undefined")
    SgDrop.here({zone: wrap, take: items => docAddOpen(items.map(i => i.file))}, null, () => state.tab === "documents" && canEdit(),
      p => `Drop to add documents to ${p.name}`);   // (#1890) the words Sources → Documents says
}
/* the facets: beside the list, or in the Filters sheet on a phone */
function docPlace() {
  const {facets, sheet, body, btn} = docUI;
  btn.hidden = !PHONE.matches;
  if (PHONE.matches) { if (facets.parentElement !== sheet.querySelector(".doc-sheet")) sheet.querySelector(".doc-sheet").append(facets); }
  else if (facets.parentElement !== body) body.prepend(facets);
}
function renderDocuments() {
  tabHead();   // the tab's name, in the bar over it, said once
  const box = $("#view-documents");
  if (typeof OFFLINE !== "undefined" && OFFLINE.on) {   // documents' files are never kept offline
    box.replaceChildren(el("div", {class: "card empty-state"}, el("p", {text: "The list of documents needs the server: you're offline."})));
    return;
  }
  if (!docUI) docBuild();
  if (docState.pid !== PROFILE.id) {   // (documents 5, #1402) another profile: its tags and Froms aren't this one's
    if (docState.pid != null) { docState.facets.tag.clear(); docState.facets.from.clear(); }
    docState.pid = PROFILE.id;
  }
  if (docUI.q.value !== docState.q) docUI.q.value = docState.q;
  docUI.sort.value = docState.sort;
  docUI.head.hidden = !canEdit();   // (offline it isn't drawn: above)
  docUI.rules.href = `sharing.html?profile=${PROFILE.id}#docrules`;
  if (box.firstChild !== docUI.wrap || box.childNodes.length > 1) box.replaceChildren(docUI.wrap);
  docPlace();
  if (docFound.pid !== (PROFILE && PROFILE.id) || docFound.gen !== DOCS_GEN) docTextSearch();   // another profile, or the records changed: its own text search
  docLoad();
  docDraw();
  docWaitWatch();
}
/* which of a facet's values to draw: all, or when there are many, DOC_FEW of them in their own order: those most
   documents have (years: the newest that any has), and every one ticked. many: a value's documents under the view and the
   search alone, so the same ones stay as filters are ticked */
function docFew(name, values, many) {
  if (docWide.has(name) || values.length < DOC_FEW + 3) return values;
  const n = name === "year" ? v => Math.min(many(v), 1) : many, top = [...values].sort((a, b) => n(b[0]) - n(a[0]));
  const few = new Set(top.slice(0, DOC_FEW).map(([v]) => v));
  return values.filter(([v]) => few.has(v) || docState.facets[name].has(v));
}
/* focus on what's left of a facet when the control that had it is no longer drawn: its Show all, or its first box */
function docFacetFocus(name, id) {
  if (!document.getElementById(id)) (document.getElementById(`docAll-${name}`) || docUI.facets.querySelector(`[id^="docF-${name}-"]`) || docUI.q).focus();
}
/* one facet: a fieldset of labelled checkboxes, each with its count; none drawn with fewer values than least (a Kind
   or a Year every document shares says nothing; a tag or a From only some have does); drawn whenever one of its
   values is ticked. found: the search's rows (docCounted). pick: a row's value, or its values (its tags);
   text: a value's words, or a node (a tag's chip) */
function docFacet(name, legend, values, found, pick, least = 2) {
  if (values.length < least && !values.some(([v]) => docState.facets[name].has(v))) return null;
  const on = docState.facets[name], tally = rows => { const n = new Map(); for (const r of rows) for (const v of [].concat(pick(r))) n.set(v, (n.get(v) || 0) + 1); return v => n.get(v) || 0; };
  const n = tally(docCounted(found, name)), few = docFew(name, values, tally(found.filter(r => docState.view !== "inbox" || r.inbox)));
  const wide = docWide.has(name) && values.length >= DOC_FEW + 3;
  return el("fieldset", {class: "doc-facet"}, el("legend", {text: legend}), ...few.map(([v, text]) => {
    const id = `docF-${name}-${values.findIndex(x => x[0] === v)}`;
    const box = el("input", {type: "checkbox", id, checked: on.has(v) || null});
    box.addEventListener("change", () => { box.checked ? on.add(v) : on.delete(v); docState.shown = DOC_PAGE; keepFocus(docDraw); docFacetFocus(name, id); });
    return el("div", {class: "doc-check"}, box, el("label", {for: id}, text, el("span", {class: "muted", text: ` (${n(v)})`})));
  }), few.length < values.length || wide ? el("button", {class: "btn small doc-all", type: "button", id: `docAll-${name}`, "aria-expanded": String(wide),
    "aria-label": wide ? `Show fewer: ${legend}` : `Show all ${values.length}: ${legend}`, text: wide ? "Show fewer" : `Show all ${values.length}`, onclick() {
      wide ? docWide.delete(name) : docWide.add(name);
      docDraw();
      document.getElementById(`docAll-${name}`)?.focus();
      docFacetFocus(name, `docAll-${name}`);   // (what it would fold is ticked, so shown: no button)
    }}) : null);
}
function docDraw() {
  if (!docUI) return;
  const {count, pickAll, list, more, empty, facets, tools, btn} = docUI;
  docUI.on.hidden = true;   // (until there are documents, below)
  pickAll.hidden = true;   // (until there are rows, below)
  const all = docRows(), total = all.length;
  more.replaceChildren(); empty.replaceChildren();
  if (!docList || docList.loading || docList.failed) {
    list.replaceChildren(); facets.replaceChildren();
    count.textContent = docList?.failed ? "The list of documents couldn't be loaded. Try again in a moment." : "Loading documents…";
    return;
  }
  // the selection (doc-bulk.js docSel) kept across draws, filters and the records changing: only a document no longer
  // listed is dropped (gone since it was chosen), and the bar drawn again with its count
  const live = new Set(all.map(r => r.doc));
  for (const d of docState.picked) if (!live.has(d)) docState.picked.delete(d);
  if (typeof docBulkDraw === "function") docBulkDraw();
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
  // the views (the Inbox, every document), counted over every document; then the facets, each counted under the other facets
  const found = docSearched(all, docState.q, docHit());
  const inboxN = all.filter(r => r.inbox).length;
  const view = (id, v, text) => el("button", {class: "doc-view", type: "button", id, "aria-pressed": String(docState.view === v), text, onclick() {
    if (docState.view === v) return;
    docState.view = v; docState.shown = DOC_PAGE;
    keepFocus(docDraw);
  }});
  const views = el("div", {class: "doc-views", role: "group", "aria-label": "Documents shown"},
    view("docViewInbox", "inbox", `Inbox (${inboxN})`), view("docViewAll", "all", `All documents (${total})`));
  const tagOf = new Map((DATA.docTags || []).map(t => [t.id, t]));
  // (documents 5, #1402) a value ticked that no document has now (a tag deleted, a From changed, or a saved view's from
  // before either) is kept, ticked with (0), so what narrows the list is always shown and a view never widens unseen
  const on = docState.facets, tagName = t => tagOf.get(t)?.name ?? "";
  const tagVals = [...new Set([...all.flatMap(r => r.tags), ...on.tag])]
    .sort((a, b) => (tagOf.has(a) ? 0 : 1) - (tagOf.has(b) ? 0 : 1) || tagName(a).localeCompare(tagName(b)))
    .map(t => [t, tagOf.has(t) ? docTagChip(tagOf.get(t)) : "Deleted tag"]);
  const froms = [...new Set([...all.map(r => r.from).filter(Boolean), ...on.from])].sort((a, b) => a.localeCompare(b)).map(f => [f, f]);
  const kinds = Object.keys(DOC_KINDS).filter(k => on.kind.has(k) || all.some(r => r.kind === k)).map(k => [k, DOC_KINDS[k]]);
  const years = [...new Set([...all.map(r => r.year), ...on.year])].sort((a, b) => b.localeCompare(a)).map(y => [y, y]);
  const sources = [...new Set([...all.map(r => r.source).filter(Boolean), ...on.source])].sort((a, b) => a.localeCompare(b)).map(s => [s, s]);
  const keys = all.some(r => r.key), keysN = docCounted(found, "key").filter(r => r.key).length;
  // (documents 3b, #1766) Linked: one choice, "Not linked to any record", drawn while any document is, or while ticked
  const unlinked = all.some(r => !r.linked), unlinkedN = docCounted(found, "linked").filter(r => !r.linked).length;
  let linkedBox = null;
  if (unlinked || on.linked.has("none")) {
    const u = el("input", {type: "checkbox", id: "docF-linked-none", checked: docState.facets.linked.has("none") || null});
    u.addEventListener("change", () => { u.checked ? docState.facets.linked.add("none") : docState.facets.linked.delete("none"); docState.shown = DOC_PAGE; keepFocus(docDraw); });
    linkedBox = el("fieldset", {class: "doc-facet"}, el("legend", {text: "Linked"}),
      el("div", {class: "doc-check"}, u, el("label", {for: "docF-linked-none"}, "Not linked to any record", el("span", {class: "muted", text: ` (${unlinkedN})`}))));
  }
  let keyBox = null;
  if (keys || docState.key) {   // (documents 5) drawn while ticked too
    const k = el("input", {type: "checkbox", id: "docKeyOnly", checked: docState.key || null});
    k.addEventListener("change", () => { docState.key = k.checked; docState.shown = DOC_PAGE; keepFocus(docDraw); });
    keyBox = el("div", {class: "doc-check doc-key"}, k, el("label", {for: "docKeyOnly"}, "Key documents only", el("span", {class: "muted", text: ` (${keysN})`})));
  }
  // (documents 5, #1402) then one's own saved views (doc-views.js), then the facets
  facets.replaceChildren(views, ...present(typeof docViewGroup === "function" ? docViewGroup() : null, docFacet("kind", "Kind", kinds, found, r => r.kind),
    docFacet("tag", "Tags", tagVals, found, r => r.tags, 1), docFacet("from", "From", froms, found, r => r.from, 1), docFacet("year", "Year", years, found, r => r.year),
    docFacet("source", "Source", sources, found, r => r.source), linkedBox, keyBox));
  const nOn = docFacetsOn();
  btn.textContent = nOn ? `Filters (${nOn})` : "Filters";
  const said = [["kind", "Kind", kinds], ["tag", "Tag", [...on.tag].map(t => [t, tagOf.has(t) ? tagName(t) : "Deleted tag"])], ["from", "From", froms], ["year", "Year", years], ["source", "Source", sources]];
  docOnDraw([...said.flatMap(([k, legend, values]) => values.filter(([v]) => on[k].has(v)).map(([v, text]) => [`${legend}: ${text}`, () => on[k].delete(v)])),
    ...(on.linked.has("none") ? [["Not linked to any record", () => on.linked.delete("none")]] : []),
    ...(docState.key ? [["Key documents only", () => { docState.key = false; }]] : [])]);
  // the search: every word in its title, Kind, source and the rest, or in its text (from the server, for this query)
  const q = docState.q.trim();
  const rows = docMatch(all, docState, docHit());
  count.textContent = rows.length === total && !q && !nOn ? docCount(total) : `${rows.length} of ${docCount(total)}`;
  if (docState.view === "inbox" && !inboxN) {   // nothing waiting: said, whatever else is set
    list.replaceChildren(); count.textContent = "";
    empty.replaceChildren(emptyState("Nothing waiting. Documents you add wait here until you file them.", null, {cls: ""}));
    return;
  }
  if (!rows.length) {
    list.replaceChildren();
    document.getElementById("docOnClear")?.remove();   // (the one below clears the search too)
    const said = q && nOn ? `Nothing matches “${q}” with these filters.` : q ? `Nothing matches “${q}”.` : "No documents with these filters.";
    empty.replaceChildren(emptyState(said, {onclick: docClear, text: "Clear filters"}, {cls: ""}));
    return;
  }
  const shown = rows.slice(0, docState.shown);
  list.replaceChildren(...shown.map(r => docRow(r, tagOf)));
  pickAll.hidden = !canEdit();
  const left = rows.length - shown.length;
  if (left > 0) {
    const n = Math.min(DOC_PAGE, left);
    more.append(el("button", {class: "btn", type: "button", id: "docMore", text: `Show ${n} more of ${left}`, onclick() {
      const from = docState.shown;
      docState.shown += DOC_PAGE;
      docDraw();
      list.children[from]?.querySelector("button")?.focus();   // the first of the rest
    }}));
  }
}
/* one row; tagOf: the profile's tags by id (docDraw's) */
function docRow(r, tagOf) {
  const e = r.e, title = e.title || "Document", edit = canEdit(), tid = `docT-${r.doc}`;
  let pick = null;
  if (edit) {   // chosen for what's done to several at once (docState.picked; doc-bulk.js, when there, hears of it)
    pick = el("input", {type: "checkbox", class: "doc-pick", "aria-label": `Select ${title}`, "data-doc": r.doc, checked: docState.picked.has(r.doc) || null});
    pick.addEventListener("change", () => {
      pick.checked ? docState.picked.add(r.doc) : docState.picked.delete(r.doc);
      if (typeof docBulkDraw === "function") docBulkDraw();
    });
  }
  // (its title read with it: one Mark filed told from the next)
  const file = edit && r.inbox ? el("button", {class: "btn small doc-file", type: "button", "data-doc": r.doc, "aria-describedby": tid, text: "Mark filed"}) : null;
  if (file) file.onclick = () => docFile(r.doc, file);
  // (documents 4, #1402) what its text suggests, said to everyone who sees the row; Use these and Not these for owners
  // and editors, each read with what's suggested and the row's title (Owner question 18)
  const sg = r.suggest && [r.suggest.date && fmtD(dayTs(r.suggest.date)), r.suggest.from, r.suggest.title && `“${r.suggest.title}”`].filter(Boolean);
  const sid = `docS-${r.doc}`, about = `${sid} ${tid}`;
  const offer = sg?.length ? el("p", {class: "doc-suggest"}, el("span", {id: sid, text: "Suggested: " + sg.join(" · ")}),
    edit ? el("button", {class: "btn small", type: "button", "aria-describedby": about, text: "Use these", onclick: ev => docSuggest(r, true, ev.currentTarget)}) : null,
    edit ? el("button", {class: "btn small", type: "button", "aria-describedby": about, text: "Not these", onclick: ev => docSuggest(r, false, ev.currentTarget)}) : null) : null;
  return el("li", {}, pick, el("button", {class: "doc-row", type: "button", "data-doc": r.doc, onclick: () => openEvent(byId.get(e.id))},
    kindIcon(e.k, "doc-ico"),
    el("span", {class: "doc-txt"},
      el("span", {class: "doc-t", id: tid, text: title}),
      el("span", {class: "doc-m"}, fmtD(e.ts), " · ", DOC_KINDS[r.kind], r.source ? el("span", {class: "doc-src", text: " · " + r.source}) : null),
      r.tags.length ? el("span", {class: "doc-tags"}, ...r.tags.map(t => docTagChip(tagOf.get(t)))) : null,
      r.inbox ? el("span", {class: "doc-inbox", text: "In the Inbox"}) : null,
      r.linked ? null : el("span", {class: "doc-unlinked", text: "Not linked to any record"}),   // (documents 3b, #1766)
      r.snip ? el("span", {class: "doc-snip", text: `in its text: “${r.snip}”`}) : null)), file, offer);
}
/* a row's Mark filed: busy while it's sent; the records the reply carries put in place (the list asked again with
   them), then focus on the next row's button (in the Inbox, the row filed is gone by then), and "Filed." said, with Undo */
async function docFile(doc, btn) {
  if (btn.getAttribute("aria-disabled") === "true") return;
  const pid = PROFILE.id, rows = [...docUI.list.querySelectorAll(".doc-row")], i = rows.findIndex(b => b.dataset.doc === doc);
  const next = (rows[i + 1] || rows[i - 1])?.dataset.doc || null;
  btn.setAttribute("aria-disabled", "true"); btn.setAttribute("aria-busy", "true");
  const undo = () => { btn.removeAttribute("aria-disabled"); btn.removeAttribute("aria-busy"); };
  let r, j;
  try { r = await api(`profiles/${pid}/documents/${encodeURIComponent(doc)}/details`, {method: "PUT", body: JSON.stringify({filed: true})}); j = await r.json().catch(() => ({})); }
  catch (err) { undo(); toast(noServer()); return; }
  if (r.status === 401) { undo(); signedOutToast(); return; }
  if (!r.ok) { undo(); toast(typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`); return; }
  if (PROFILE?.id !== pid) return;   // another profile since: its page is drawn already
  if (!j?.records) { location.reload(); return; }
  const had = btn.isConnected && document.activeElement === btn;
  storeRecords(j.records);
  docUndoToast("Filed.", j.undo, pid);
  await docFocusFirst(pid, next);
  // none left to go to (the Inbox emptied): its view's button, not nowhere
  if (had && state.tab === "documents" && (!document.activeElement || document.activeElement === document.body)) document.getElementById("docViewInbox")?.focus();
}
/* text in a toast, with Undo when the change's reply gave one (undo: the server's, signed, sent back as it is to the
   profile it was made on, pid): each document still as the change left it goes back to what it was, in the Inbox where
   it was. Refused or not reached: said, and the Undo stays to press again. One at a time: the one before goes, so filing
   one after another never piles them over the list */
let docUndoShown = null;
function docUndoToast(text, undo, pid) {
  docUndoShown?.close();
  docUndoShown = toast(text, undo ? {action: "Undo", onAction: async () => {
    let r, j;
    try { r = await api(`profiles/${pid}/documents/bulk`, {method: "POST", body: JSON.stringify({undo})}); j = await r.json().catch(() => ({})); }
    catch (err) { toast(noServer()); return false; }
    if (r.status === 401) { signedOutToast(); return false; }
    if (!r.ok) { toast(typeof j.detail === "string" ? j.detail : `Couldn't undo it (${r.status}).`); return false; }
    const n = +j.restored || 0, k = +j.kept || 0;
    const kept = k ? `${docCount(k)} changed since ${k === 1 ? "was left as it is" : "were left as they are"}.` : "";
    if (PROFILE?.id === pid && j.records) {
      storeRecords(j.records);
      docLoad();
      const e = drawer.classList.contains("open") && state.selEv != null ? byId.get(state.selEv) : null;
      if (e?.doc) drawerKeep(() => openEvent(e));   // (not over words typed in it)
    }
    toast(n ? `Undone: ${docCount(n)} back as ${n === 1 ? "it was" : "they were"}.${kept && " " + kept}` : `Nothing was undone${kept ? ": " + kept : "."}`);
  }} : {});
}
/* (documents 4, #1402) a catalogue's suggestions, as the server serves them (only while the document is in the Inbox):
   {date?, from?, title?}, each kept only when it's a string (the date a real day, YYYY-MM-DD: never one said as
   another, Feb 31 as Mar 3), else null when none is */
function docSuggested(cat) {
  const s = cat.filed === false && cat.suggest && typeof cat.suggest === "object" ? cat.suggest : null;
  if (!s) return null;
  const out = {}, t = typeof s.date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(s.date) ? Date.parse(s.date + "T00:00:00Z") : NaN;
  if (Number.isFinite(t) && new Date(t).toISOString().slice(0, 10) === s.date) out.date = s.date;
  for (const k of ["from", "title"]) if (typeof s[k] === "string" && s[k].trim()) out[k] = s[k];
  return Object.keys(out).length ? out : null;
}
/* a row's Use these (use: its suggestions sent as its details, so it's filed, as any Details save files it) or Not
   these (the suggestions put away: it stays in the Inbox, neither filed nor logged), as docFile: both busy while it's
   sent, the reply's records put in place, said; then focus on the next row (Use these: this one has left the Inbox), or
   on this row's Mark filed (Not these) */
async function docSuggest(r, use, btn) {
  if (btn.getAttribute("aria-disabled") === "true") return;
  const pid = PROFILE.id, doc = r.doc, sg = r.suggest || {}, rows = [...docUI.list.querySelectorAll(".doc-row")], i = rows.findIndex(b => b.dataset.doc === doc);
  const next = (rows[i + 1] || rows[i - 1])?.dataset.doc || null;
  const body = use ? {...(sg.title && {title: sg.title}), ...(sg.date && {date: sg.date}), ...(sg.from && {from: sg.from}), suggest: false} : {suggest: false};
  const both = [...btn.parentNode.querySelectorAll("button")];
  for (const b of both) b.setAttribute("aria-disabled", "true");
  btn.setAttribute("aria-busy", "true");
  const undo = () => { for (const b of both) b.removeAttribute("aria-disabled"); btn.removeAttribute("aria-busy"); };
  let res, j;
  try { res = await api(`profiles/${pid}/documents/${encodeURIComponent(doc)}/details`, {method: "PUT", body: JSON.stringify(body)}); j = await res.json().catch(() => ({})); }
  catch (err) { undo(); toast(noServer()); return; }
  if (res.status === 401) { undo(); signedOutToast(); return; }
  if (!res.ok) { undo(); toast(typeof j.detail === "string" ? j.detail : `Couldn't save it (${res.status}).`); return; }
  if (PROFILE?.id !== pid) return;   // another profile since: its page is drawn already
  if (!j?.records) { location.reload(); return; }
  const had = btn.isConnected && document.activeElement === btn;
  storeRecords(j.records);
  toast(use ? "Filed, with the suggestions." : "Suggestions dismissed.");
  await docFocusFirst(pid, use ? next : doc);
  if (!use && document.activeElement?.classList.contains("doc-row") && document.activeElement.dataset.doc === doc)
    [...docUI.list.querySelectorAll(".doc-file")].find(b => b.dataset.doc === doc)?.focus();
  if (had && state.tab === "documents" && (!document.activeElement || document.activeElement === document.body)) document.getElementById("docViewInbox")?.focus();
}
/* the drawer's Open on the Timeline (drawer.js, on this tab): the Timeline over the record's year, with it open in the
   drawer, as the palette opens a record (palette.js openEv) */
function docOnTimeline(e) {
  const y = zdate(e.ts).getFullYear();
  setRange(dayTs(y + "-01-01") - DAY / 2, dayTs(y + "-12-31") + DAY / 2 - 1);   // (dayTs is a day's noon: from its first moment to its last)
  pickTab("timeline", "timeline");
  openEvent(e);
}
