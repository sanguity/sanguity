/* Sanguity · linked records (documents 3b, #1766): a document linked to any number of records, a record to any number
   of documents. A link names a record: an event (a Timeline record, by its served id), or one Sanguity keeps itself (a
   bill, a plan year, a follow-up, a records request, a medication of the person's own, a journal entry, by its row's
   id). The links Sanguity made (the records holding the file, the results read from it, a typed bill whose file it is)
   come with from: "import", said as "From the import" where an import brought the record (linkImported); a person's own come without; one whose record is no longer here is
   "gone"; one whose record is hidden on the Timeline is "hidden" (#1905), still a link. Each carries its record's keyed hash (h), which Unlink's address names, never a title.

   Where the page reads them: the documents listing (GET …/documents, documents.js docLoad), each document's `links`,
   never the records' own `doc`; docLinksOf(doc) gives a document's, docsOfRecord(ref) turns the list round for a
   record's. A change (docLinkSend: POST …/documents/{doc}/links {rec: {type, id}}, DELETE …/links/{h}) answers with the
   records and the document's links after: the records are put in place and the list set again from that answer, so
   nothing is fetched twice. Each change's Undo is the other route: Link's is DELETE of its h, Unlink's is POST of the
   same {type, id} (a hidden link from the import shown again).

   recPicker: "Link a record", a search over every record the page has, the same day's first, then the same
   provider's, then everything else; docPicker: "Attach a document", one already here or a new one. Both are dialogs
   (openDialog), a labelled search and the results as a radio group (one tab stop, arrow keys, Enter does the
   action), Escape or Cancel answering null, and focus
   back on what opened them. Links are filing only: nothing here says what a document means for care.
   Plain script, loaded by index.html after documents.js; all files share one global scope. */
"use strict";
const LINK_PAGE = 50;   // the picker's results drawn at first, and each Show more
let docLinksNext = null;   // (docLinkSend) the list as the answer leaves it, put back as the records change (below)
let docLinkBusy = false;   // one change at a time
// the records put in place by a change of links: documents.js forgets its list on any records change (registered
// before this), so the list the answer gave is set again here, before the tab is drawn (app.js, registered after)
storeOn(["events"], () => {
  if (!docLinksNext || docLinksNext.pid !== PROFILE?.id) return;
  // (#1673) the document changed with its Kind as the records now say it: a link to an appeal makes one of no Kind, or
  // Other, an Appeal (doccat.link), which the list kept from before the change doesn't know
  const kindNow = d => { const k = byId.get(d.events?.[0])?.doc?.kind; return k && k !== d.kind ? {...d, kind: k} : d; };
  docList = {...docLinksNext, docs: docLinksNext.docs.map(d => d.doc === docLinksNext.doc ? kindNow(d) : d)};
});

const LINK_KINDS = {followup: "Follow-up", request: "Records request", journal: "Journal entry", med: "Medication", bill: "Bill", plan: "Plan year",
  appeal: "Appeal"};
const linkSame = (a, b) => !!a && !!b && a.type === b.type && a.id === b.id;

/* whether a link is one an import brought: made by Sanguity (from: "import"), and its record neither added on Documents
   nor typed in, both of origin "manual" (a typed bill has no import at all) */
const linkImported = x => x.from === "import" && x.type === "event" && sourceOf(byId.get(x.id)?.imp)?.origin !== "manual";

/* a link, or a record reference {type, id}, as the page shows it: {type, id, title, ts, who, k, kind, open()}, or
   null when the page hasn't the record (gone, hidden, or not loaded) */
function linkRec(x) {
  if (!x || x.id == null || !DATA) return null;
  const {type, id} = x, rec = (title, ts, k, kind, open, who = "") => ({type, id, title, ts, who, k, kind, open});
  if (type === "event") {
    const e = byId.get(id);
    if (!e || e.id <= 0) return null;
    return rec(e.title, e.ts, e.k, KIND_LABEL[e.k] || "Record", () => openEvent(e), (typeof e.doc?.from === "string" && e.doc.from) || e.sub || "");
  }
  if (type === "followup") {
    const f = fuById(id);
    return f ? rec(f.text, dayTs(f.due || f.from || zToday()), "visit", LINK_KINDS.followup, () => openFollowup(id), f.about?.title || "") : null;
  }
  if (type === "request") {
    const r = rqById(id);
    return r ? rec(`Records request to ${r.to}`, dayTs(r.sent), "letter", LINK_KINDS.request, () => openRequest(id), r.to) : null;
  }
  if (type === "journal") {
    const e = byId.get(-id);
    return e?.j ? rec(jTitle(e.j), e.ts, e.k, LINK_KINDS.journal, () => openJournal(e)) : null;
  }
  if (type === "med") {
    const m = MEDS.find(m => m.own && m.own.id === id);
    if (!m) return null;
    const ts = m.spans.length ? Math.min(...m.spans.map(s => s.ts)) : NaN;
    return rec(m.name, ts, "med", LINK_KINDS.med, () => openMedication(m), m.own.prescriber || "");
  }
  if (type === "appeal") {   // (#1673) an appeal of a claim: its own drawer (appeals.js), dated by its claim; (claim appeals 3) a dispute by its bill
    const a = typeof aplById === "function" ? aplById(id) : null, c = a && a.claim != null ? byId.get(a.claim) : null;
    // (claim appeals 3) a dispute's title, "Dispute of the bill from …", says what it is: no "Appeal: " before it
    return a ? rec(`${aplIsBill(a) ? "" : "Appeal: "}${aplTitle(a)} · ${APL_STATUS[a.status]}`, c ? c.ts : (b => b ? dayTs(b.service) : dayTs(a.filed || a.denied || zToday()))(aplBill(a)),
      "claim", LINK_KINDS.appeal, () => openAppeal(id), aplWho(a)) : null;
  }
  const oop = DATA.oop || {};
  if (type === "bill") {
    const b = (oop.bills || []).find(b => b.id === id);
    return b ? rec(`Bill: ${b.provider}`, dayTs(b.service), "claim", LINK_KINDS.bill, () => linkCosts("bill", b), b.provider) : null;
  }
  if (type === "plan") {
    const p = (oop.plans || []).find(p => p.id === id);
    return p ? rec(`Plan year ${fmtD(dayTs(p.start))}–${fmtD(dayTs(p.end))}`, dayTs(p.start), "claim", LINK_KINDS.plan, () => linkCosts("plan", p)) : null;
  }
  return null;
}
/* a bill or plan year has no drawer: Costs, on the view that shows it (Payments and bills; the Summary of its year), the
   period moved to its day where a bill is outside it, and focus on its row once drawn (asked first, words typed in the
   drawer: drawerGuard) */
function linkCosts(type, x) {
  drawerGuard(() => {
    if (type === "bill") {
      costState.view = "paid";
      const t = dayTs(x.service);
      if (state.preset !== "all" && (t < state.from || t > state.to)) setRange(t - 45 * DAY, t + 45 * DAY);
    } else {
      costState.view = "summary";
      const y = ((DATA.oop || {}).years || []).find(y => y.plan === x.id);
      if (y) summaryState.year = y.start;
    }
    closeDrawer();
    pickTab("costs");
    requestAnimationFrame(() => {
      const row = document.getElementById(`${type}-${x.id}`), to = row?.querySelector("h4") || row;
      if (!to) return;
      if (!to.hasAttribute("tabindex")) to.tabIndex = -1;
      to.focus();
    });
  });
}

/* the documents listing, loaded for the profile shown (documents.js docLoad): its docs, or null when it failed */
async function docListNow() {
  docLoad();
  await docList?.drawn?.catch(() => {});
  return docList?.docs && docList.pid === PROFILE?.id ? docList.docs : null;
}
/* a document's links ([] when the list hasn't it), or null when the list couldn't be read */
async function docLinksOf(doc) {
  const docs = await docListNow();
  return docs ? (docs.find(d => d.doc === doc)?.links || []) : null;
}
/* the documents linked to a record ({type, id}): [{doc, title, kind, ts, link}], the newest first, or null when the
   list couldn't be read. A document is shown by its first record the page has, as the Documents list shows it */
async function docsOfRecord(ref) {
  const docs = await docListNow();
  return docs ? recDocsNow(Array.isArray(ref) ? ref : [ref], docs) : null;
}
/* docsOfRecord from a list the page has (docs): the documents linked to any of refs ({type, id}s: a lab day's and its
   results'), each [{doc, title, kind, ts, link (the first of them), links (all of them), event (its first record)}] */
function recDocsNow(refs, docs) {
  const out = [];
  for (const d of docs || []) {
    const links = (d.links || []).filter(l => refs.some(r => linkSame(l, r)));
    const e = links.length && (d.events || []).map(id => byId.get(id)).find(Boolean);
    if (e) out.push({doc: d.doc, title: e.title, kind: DOC_KINDS[d.kind] ? d.kind : "other", ts: e.ts, link: links[0], links, event: e});
  }
  return out.sort((a, b) => b.ts - a.ts || a.doc.localeCompare(b.doc));
}

/* a change of a document's links: POST {rec: {type, id}} or DELETE of h. One at a time; the records put in place and
   the list set again from the answer's links (no second fetch). pid: the profile it's sent to (a toast's Undo gives
   the one it was made on; another shown since, its records aren't put in place). reopen ({event | again, focus, msg}): the drawer it
   was sent from (an event's by its id; any other record's, again() drawing it), drawn again in place if it still shows
   that record (drawerKeep), focus then on focus()'s, what was refused said in msg (else in a toast). The
   answer, or null (refused, not reached, or one already on its way) */
async function docLinkSend(doc, method, {rec, h, pid = PROFILE?.id} = {}, reopen = null) {
  const at = drawerNow(), was = docList, say = t => reopen?.msg?.isConnected ? sayIn(reopen.msg, t, true) : toast(t);
  if (pid == null) return null;
  if (docLinkBusy) { say("One moment — the last change is still being saved."); return null; }
  const path = `profiles/${pid}/documents/${encodeURIComponent(doc)}/links` + (method === "DELETE" ? "/" + encodeURIComponent(h || "") : "");
  docLinkBusy = true;
  const box = reopen?.msg?.closest(".doc-links");
  box?.setAttribute("aria-busy", "true");
  try {
    let r, j;
    try { r = await api(path, {method, body: method === "POST" ? JSON.stringify({rec}) : undefined}); j = await r.json().catch(() => ({})); }
    catch (err) { say(noServer()); return null; }
    if (r.status === 401) {   // (#1400) the drawer and what was picked stay
      if (reopen?.msg?.isConnected) sayIn(reopen.msg, signedOutSaid("try again."), true); else signedOutToast();
      return null;
    }
    if (!r.ok) { say(typeof j.detail === "string" ? j.detail : `Couldn't change the link (${r.status}).`); return null; }
    if (PROFILE?.id !== pid) return j;   // another profile shown since: its records aren't these
    if (!j.records) { location.reload(); return null; }
    docLinksNext = was?.pid === pid && was.docs ? {pid, doc, docs: was.docs.map(d => d.doc === doc ? {...d, links: Array.isArray(j.links) ? j.links : []} : d)} : null;
    const on = () => drawer.classList.contains("open") && (reopen.again || state.selEv === reopen.event);
    const here = reopen && on() && at === drawerNow();
    try { storeRecords(j.records); } finally { docLinksNext = null; }
    // the drawer it was sent from, still on that record: drawn again in place (its scroll kept), focus where reopen says
    // (the toast says what was done, so nothing else is announced). A record's drawer of its own (a follow-up's, a
    // journal entry's: recDocsPart) gives again(), which draws it; an event's, its id
    const e = here && on() && !reopen.again ? byId.get(reopen.event) : null;
    const draw = here && on() ? reopen.again || (e ? () => openEvent(e) : null) : null;
    if (draw) {
      const place = () => { const to = reopen.focus?.(); if (to && drawer.contains(to)) to.focus({preventScroll: true}); };
      const drawn = drawerKeep(draw);
      if (drawn?.then) drawn.then(place, () => {}); else place();
    }
    return j;
  } finally {
    docLinkBusy = false;
    box?.removeAttribute("aria-busy");
  }
}

/* ---------------------------------------------------------------- the pickers */
const linkWords = q => q.toLowerCase().split(/\s+/).filter(Boolean);
const linkDateWords = ts => isFinite(ts) ? [fmtD(ts), isoDay(ts), zdate(ts).toLocaleDateString(undefined, {month: "long"})].join(" ") : "";
const linkWho = s => String(s || "").split(" · ")[0].trim().toLowerCase();

/* every record the page has that a document can be linked to, as linkRec shows them (the watch's summaries and cycle
   records aren't records here; a medication only where it's the person's own) */
function linkCandidates() {
  const out = [], add = (type, id) => { const r = linkRec({type, id}); if (r) out.push(r); };
  for (const e of DATA?.events || []) if (!WATCH_KINDS.has(e.k) && e.id > 0) add("event", e.id);
  for (const f of fuAll()) add("followup", f.id);
  for (const r of rqAll()) add("request", r.id);
  for (const j of DATA?.journal || []) if (j && Number.isInteger(j.id)) add("journal", j.id);
  for (const m of MEDS) if (m.own && Number.isInteger(m.own.id)) add("med", m.own.id);
  for (const b of DATA?.oop?.bills || []) add("bill", b.id);
  for (const p of DATA?.oop?.plans || []) add("plan", p.id);
  for (const a of DATA?.appeals || []) add("appeal", a.id);   // (#1673)
  return out;
}

/* a picker's dialog: its heading, a labelled search, the results under it (a radio group in a fieldset whose legend is
   the dialog's title: one tab stop, the arrow keys moving between them), Cancel and the action. draw(q, name, picked)
   gives the result nodes for what's typed, each result a labelled radio of that name with its value as sgValue.
   ArrowDown in the search goes to the first result and chooses it; Enter in the search or on a result does the
   action; a result chosen by a pointer (a click, a tap) moves focus to the action. Resolves the value chosen and acted
   on, or null (Cancel, Escape) */
function linkDialog({id, title, label, action, extra = null, draw, first = null}) {
  return new Promise(resolve => {
    const opener = document.activeElement, name = id + "Pick";
    let picked = null, done = false, byPointer = false;
    const d = el("dialog", {class: "rec-pick-dlg", "aria-labelledby": id + "T"});
    const q = el("input", {type: "search", id: id + "Q", autocomplete: "off", spellcheck: "false"});
    const results = el("fieldset", {class: "rec-pick", id: id + "R"});
    const msg = el("p", {class: "hint edit-msg", role: "status"});
    const go = el("button", {class: "btn primary", type: "button", id: id + "Go", text: action});
    const cancel = el("button", {class: "btn", type: "button", text: "Cancel", onclick: () => d.close()});
    const redraw = () => { results.replaceChildren(el("legend", {class: "vh", text: title}), ...draw(q.value, name, () => picked)); };
    const confirm = () => {
      const v = picked ?? first?.();
      if (v == null) { sayIn(msg, "Choose one first.", true); q.focus(); return; }
      done = true; d.close(); resolve(v);
    };
    go.onclick = confirm;
    q.oninput = () => { picked = null; redraw(); };
    q.onkeydown = ev => {
      if (ev.key === "Enter") { ev.preventDefault(); confirm(); }
      else if (ev.key === "ArrowDown") {
        const r = results.querySelector(`input[name="${name}"]`);
        if (r) { ev.preventDefault(); r.focus(); if (!r.checked) r.click(); }
      }
    };
    results.addEventListener("pointerdown", () => { byPointer = true; });
    results.addEventListener("keydown", ev => {
      byPointer = false;
      if (ev.key !== "Enter" || !ev.target.matches?.(`input[name="${name}"]`)) return;
      ev.preventDefault();
      if (!ev.target.checked) ev.target.click();
      confirm();
    });
    results.addEventListener("change", ev => {
      const r = ev.target;
      if (!r.matches?.(`input[name="${name}"]`) || !r.checked) return;
      picked = r.sgValue;
      sayIn(msg, "");
      if (byPointer) go.focus();
      byPointer = false;
    });
    d.append(...present(el("h2", {id: id + "T", text: title}), extra?.node,
      el("div", {class: "rec-pick-find", id: id + "F"}, el("label", {for: q.id, text: label}), q, results), msg,
      el("div", {class: "row rec-pick-acts"}, go, cancel)));
    d.addEventListener("close", () => {
      d.remove();
      if (!done) resolve(null);
      if (opener?.isConnected && opener !== document.body) opener.focus({preventScroll: true});
    });
    d.sgRedraw = redraw;
    document.body.append(d);
    redraw();
    openDialog(d);
    (extra?.focus?.() || q).focus();
  });
}
/* a result: a radio of the group's name, value v (sgValue), checked when it's the one chosen, labelled by its icon,
   title and kind and date */
function linkChoice(name, v, on, k, title, meta) {
  const r = el("input", {type: "radio", name, checked: on ? "" : null});
  r.sgValue = v;
  return el("label", {class: "rec-pick-row"}, r, kindIcon(k), el("span", {class: "rec-pick-t", text: title}), el("span", {class: "rec-pick-m", text: meta}));
}
/* the results as groups ([heading, items]), at most shown of them, then Show more; empty: words instead */
function linkGroups(groups, row, empty, more) {
  const all = groups.filter(([, xs]) => xs.length);
  if (!all.length) return [el("p", {class: "hint", text: empty})];
  const out = [];
  let left = more.shown;
  for (const [head, xs] of all) {
    if (left <= 0) break;
    const hid = "rp" + (linkGroups.n = (linkGroups.n || 0) + 1);
    out.push(el("h3", {class: "sub", id: hid, text: head}), el("ul", {"aria-labelledby": hid}, ...xs.slice(0, left).map(x => el("li", {}, row(x)))));
    left -= xs.length;
  }
  const total = all.reduce((n, [, xs]) => n + xs.length, 0);
  if (total > more.shown) out.push(el("button", {class: "btn small", type: "button", text: "Show more", onclick: ev => {
    more.shown += LINK_PAGE;
    const box = ev.currentTarget.closest(".rec-pick"), at = box.querySelectorAll("li").length;
    more.again();
    box.querySelectorAll("li input")[at]?.focus();
  }}));
  return out;
}

/* "Link a record": a search over every record (title, provider, date words, kind's name), grouped Same day (day, an
   ISO date), Same provider (who) and Everything else, each the newest first; those in exclude ({type, id}s) left out.
   Resolves {type, id}, or null */
function recPicker({doc = null, day = "", who = "", exclude = []} = {}) {
  const all = linkCandidates().filter(r => !exclude.some(x => linkSame(x, r)));
  for (const r of all) r._w = [r.title, r.who, linkDateWords(r.ts), r.kind].join(" ").toLowerCase();
  const mine = linkWho(who), more = {shown: LINK_PAGE};
  const sameWho = r => mine.length >= 3 && String(r.who || "").toLowerCase().includes(mine);
  return linkDialog({id: "recPick", title: "Link a record", label: "Search records", action: "Link",
    draw(qv, name, picked) {
      more.again = () => document.querySelector("dialog.rec-pick-dlg")?.sgRedraw?.();
      const ws = linkWords(qv), hits = all.filter(r => ws.every(w => r._w.includes(w))).sort((a, b) => (b.ts || 0) - (a.ts || 0));
      const g = [["Same day", []], ["Same provider", []], ["Everything else", []]];
      for (const r of hits) g[day && isFinite(r.ts) && isoDay(r.ts) === day ? 0 : sameWho(r) ? 1 : 2][1].push(r);
      const now = picked();
      return linkGroups(g, r => linkChoice(name, {type: r.type, id: r.id}, linkSame(now, r), r.k, r.title,
        [r.kind, isFinite(r.ts) ? fmtD(r.ts) : ""].filter(Boolean).join(" · ")), "No records match.", more);
    }});
}

/* "Attach a document": One already here (a search over the documents listing by title, Kind and date, the record's
   day first; those in exclude, document ids, left out) or Add a new one. Resolves {doc}, "new", or null */
async function docPicker({day = "", exclude = []} = {}) {
  const docs = await docListNow() || [];
  const all = [];
  for (const d of docs) {
    if (exclude.includes(d.doc)) continue;
    const e = (d.events || []).map(id => byId.get(id)).find(Boolean);
    if (!e) continue;
    const kind = DOC_KINDS[d.kind] || DOC_KINDS.other;
    all.push({doc: d.doc, title: e.title, ts: e.ts, kind, k: e.k, _w: [e.title, kind, linkDateWords(e.ts)].join(" ").toLowerCase()});
  }
  const more = {shown: LINK_PAGE};
  const here = el("input", {type: "radio", name: "docPickHow", id: "docPickHere", value: "here", checked: all.length ? "" : null});
  const fresh = el("input", {type: "radio", name: "docPickHow", id: "docPickNew", value: "new", checked: all.length ? null : ""});
  const node = el("fieldset", {class: "rec-pick-how"}, el("legend", {class: "vh", text: "Which document"}),
    el("label", {class: "check"}, here, "One already here"), el("label", {class: "check"}, fresh, "Add a new one"));
  const show = () => { const f = document.getElementById("docPickF"); if (f) f.hidden = fresh.checked; };
  here.onchange = fresh.onchange = show;
  const got = linkDialog({id: "docPick", title: "Attach a document", label: "Search documents", action: "Attach",
    extra: {node, focus: () => all.length ? here : fresh},
    first: () => fresh.checked ? "new" : null,
    draw(qv, name, picked) {
      more.again = () => document.querySelector("dialog.rec-pick-dlg")?.sgRedraw?.();
      const ws = linkWords(qv), hits = all.filter(x => ws.every(w => x._w.includes(w)))
        .sort((a, b) => ((day && isoDay(b.ts) === day) - (day && isoDay(a.ts) === day)) || b.ts - a.ts);
      const now = picked();
      return linkGroups([["Documents", hits]], x => linkChoice(name, {doc: x.doc}, now?.doc === x.doc, x.k, x.title, `${x.kind} · ${fmtD(x.ts)}`),
        "No documents match.", more);
    }});
  show();
  const v = await got;
  return v === "new" || v == null ? v : fresh.checked ? "new" : v;
}

/* ---------------------------------------------------------------- a document's drawer: Linked records
   (documents 3b) under its Details: each linked record a row, its kind's icon, its title and date as a button opening
   its own drawer (asked first, words typed in this one: drawerGuard), "From the import" on the links an import brought,
   "This record" on the one the drawer is open on (its title not a button), "A record hidden on the Timeline" for one
   hidden there (#1905), "A record that's no longer here" where the page hasn't it otherwise (neither a button). Owners and editors: Unlink on each (named by its record's title, aria-describedby),
   with Undo in a toast (none for a gone one), and + Link a record (recPicker, the document's day and From or source
   first), with Undo (each Undo sent to the profile it was made on; none for a record the page can't show). None left:
   "Not linked to any record". While the list loads, "Loading linked records…", this section drawn again in its place
   once it's in; a list that couldn't be read is asked for again (#1398), but not by that second draw (asked).
   -> {part}, or null (not a document's file) */
function docLinksPart(e, d, asked = false) {
  if (d?.type !== "file" || !d.url) return null;
  const doc = docOf(d.url);
  if (!doc) return null;
  const sect = el("section", {class: "doc-links", id: "docLinks", "aria-labelledby": "docLinksHead"}, el("h4", {id: "docLinksHead", text: "Linked records"}));
  const pid = PROFILE?.id;
  if (!docList || docList.pid !== pid || docList.loading || docList.failed && !asked) {
    sect.append(el("p", {class: "hint", text: "Loading linked records…"}));
    // once the list is in: this section alone drawn again in its place (the rest of the drawer, forms and all, untouched)
    const fill = () => docListNow().then(() => {
      if (!sect.isConnected || PROFILE?.id !== pid) return;
      if (docList?.loading) return fill();
      const again = docLinksPart(e, d, true);
      if (again) sect.replaceWith(...again.part);
    });
    fill();
    return {part: [sect]};
  }
  const listed = docList.docs?.find(x => x.doc === doc);
  if (!listed) {
    sect.append(el("p", {class: "hint", text: docList.failed ? "The linked records couldn't be read just now." : "Not linked to any record"}));
    return {part: [sect]};
  }
  const links = Array.isArray(listed.links) ? listed.links : [], edit = canEdit();
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const reopen = focus => ({event: e.id, msg, focus});
  const add = edit ? el("button", {class: "btn small needs-server", type: "button", id: "docLinkAdd", "aria-haspopup": "dialog"}, icon("plus"), "Link a record") : null;
  // after a change, focus on the row's own place: the Unlink now at, or + Link a record
  const focusAt = i => () => document.querySelectorAll("#docLinks .link-un")[i] || document.getElementById("docLinkAdd");
  // after an Undo of Unlink: the row back, by its record's hash, else + Link a record
  const focusH = h => () => document.querySelector(`#docLinks li[data-h="${CSS.escape(h)}"] .link-un`) || document.getElementById("docLinkAdd");
  const rows = links.map((x, i) => {
    const r = x.gone ? null : linkRec(x), own = x.type === "event" && x.id === e.id, tid = "docLink" + i;
    const when = r && isFinite(r.ts) ? " · " + fmtD(r.ts) : "";
    // (#1905) a record hidden on the Timeline: said so, never a button, as a gone one; shown again, it's back
    const name = !r ? el("span", {class: "link-t", id: tid}, el("span", {class: "link-gone", text: x.hidden ? "A record hidden on the Timeline" : "A record that's no longer here"}))
      : own ? el("span", {class: "link-t", id: tid, text: r.title + when})
      : el("button", {class: "link-open", type: "button", id: tid, text: r.title + when, onclick: () => drawerGuard(() => r.open())});
    const un = edit ? el("button", {class: "btn small link-un needs-server", type: "button", text: "Unlink", "aria-describedby": tid}) : null;
    if (un) un.onclick = async () => {
      if (un.getAttribute("aria-disabled") === "true") return;
      un.setAttribute("aria-disabled", "true");
      const pidNow = PROFILE.id;   // (taken before the send: the Undo goes to this profile, whichever is shown by then)
      const got = await docLinkSend(doc, "DELETE", {h: x.h}, reopen(focusAt(i)));
      if (un.isConnected) un.removeAttribute("aria-disabled");
      if (!got) return;
      const back = r ? {type: x.type, id: x.id} : null;   // (gone, or a record the page can't show: nothing to link again)
      if (!back) { toast("Unlinked."); return; }
      toast("Unlinked.", {action: "Undo", onAction: () => docLinkSend(doc, "POST", {rec: back, pid: pidNow}, reopen(focusH(x.h)))});
    };
    return el("li", {class: "link-row", "data-h": x.h}, kindIcon(r ? r.k : "document"), name,
      linkImported(x) ? el("span", {class: "link-from", text: "From the import"}) : null,
      own ? el("span", {class: "link-here", text: "This record"}) : null, un);
  });
  sect.append(rows.length ? el("ul", {"aria-labelledby": "docLinksHead"}, ...rows) : el("p", {class: "hint", text: "Not linked to any record"}));
  if (e.doc?.kind === "appeal" && !links.some(x => x.type === "appeal" && !x.gone)) {   // (#1673) an Appeal with no appeal yet: said, and Link to an appeal…
    sect.append(el("p", {class: "hint", text: "Not linked to an appeal yet"}));
    if (edit) sect.append(el("div", {class: "btns"}, el("button", {class: "btn small needs-server", type: "button", id: "docAplAdd",
      "aria-haspopup": "dialog", text: "Link to an appeal…", onclick: async ev => {
        const b = ev.currentTarget;
        if (b.getAttribute("aria-disabled") === "true") return;
        const at = drawerNow(), got = await aplPicker({doc});
        if (!got || at !== drawerNow() || !b.isConnected) return;
        if (got.claim != null) return aplForm(null, {claim: got.claim, doc, back: e.id});   // a new appeal of that claim, linked as it's saved
        b.setAttribute("aria-disabled", "true");
        const pidNow = PROFILE.id;   // (taken before the send: the Undo goes to this profile, whichever is shown by then)
        const r = await docLinkSend(doc, "POST", {rec: got}, reopen(() => document.getElementById("docLinkAdd")));
        if (b.isConnected) b.removeAttribute("aria-disabled");
        if (!r) return;
        const h = (r.links || []).find(x => linkSame(x, got))?.h;
        toast("Linked.", h ? {action: "Undo", onAction: () => docLinkSend(doc, "DELETE", {h, pid: pidNow}, reopen(() => document.getElementById("docAplAdd")))} : undefined);
      }})));
  }
  if (add) {
    add.onclick = async () => {
      if (add.getAttribute("aria-disabled") === "true") return;
      const at = drawerNow();
      const rec = await recPicker({doc, day: isoDay(e.ts), who: (typeof e.doc?.from === "string" && e.doc.from) || e.sub || "",
        exclude: links.filter(x => x.id != null).map(x => ({type: x.type, id: x.id}))});
      if (!rec || at !== drawerNow() || !add.isConnected) return;
      add.setAttribute("aria-disabled", "true");
      const pidNow = PROFILE.id;   // (taken before the send: the Undo goes to this profile, whichever is shown by then)
      const got = await docLinkSend(doc, "POST", {rec}, reopen(() => document.getElementById("docLinkAdd")));
      if (add.isConnected) add.removeAttribute("aria-disabled");
      if (!got) return;
      const h = (got.links || []).find(x => linkSame(x, rec))?.h;
      if (!h) { toast("Linked."); return; }
      toast("Linked.", {action: "Undo", onAction: () => docLinkSend(doc, "DELETE", {h, pid: pidNow}, reopen(() => document.getElementById("docLinkAdd")))});
    };
    sect.append(el("div", {class: "btns"}, add));
  }
  sect.append(msg);
  return {part: [sect]};
}

/* ---------------------------------------------------------------- a record's drawer: Documents
   (documents 3b) every record's drawer but a document's own (an event's, a follow-up's, a records request's, a journal
   entry's, a medication of the person's own): the documents linked to it (ref, {type, id}; a lab day's also its
   results', opts.also), the newest first, each a row of its first record's icon and its title · Kind · date, a button
   opening the document's drawer (asked first, words typed in this one: drawerGuard), "From the import" where an
   import brought it. Owners and editors: Unlink on each (named by its title, aria-describedby; every link of the document
   to the record or its results), with Undo in a toast, and + Attach a document (docPicker, the record's day first):
   one already here linked (POST …/documents/{doc}/links, Undo its DELETE), or Add a new one (doc-add.js docAddOpen,
   the Add linking it: recDocsAdded). None: nothing drawn for a viewer, only + Attach a document for an editor. While
   the list loads, "Loading documents…" (an editor's), this section drawn again in its place once it's in.
   opts: {also: [refs], attach (the ref attached to: ref), day (ISO, the picker's first), again() (the drawer drawn
   again, as recDocsPart's caller draws it), listed(eventIds) (told the documents' records once listed: a visit's
   Documents from that day leaves them out)}; asked: as docLinksPart's -> {part}, or null */
let recDocsNext = null;   // {pid, doc, say}: once the section is drawn with the list, focus on doc's row, say in its line
function recDocsPart(ref, opts = {}, asked = false) {
  const {also = [], attach = ref, day = "", again = null, listed = null} = opts;
  const refs = [ref, ...also], edit = canEdit(), pid = PROFILE?.id;
  if (!ref || pid == null) return null;
  const sect = el("section", {class: "doc-links rec-docs", id: "recDocs", "aria-labelledby": "recDocsHead"}, el("h4", {id: "recDocsHead", text: "Documents"}));
  if (!docList || docList.pid !== pid || docList.loading || docList.failed && !asked) {
    if (edit) sect.append(el("p", {class: "hint", text: "Loading documents…"})); else sect.hidden = true;
    // once the list is in: this section alone drawn again in its place (the rest of the drawer, forms and all, untouched)
    const fill = () => docListNow().then(() => {
      if (!sect.isConnected || PROFILE?.id !== pid) return;
      if (docList?.loading) return fill();
      const now = recDocsPart(ref, opts, true);
      if (now) sect.replaceWith(...now.part); else sect.remove();
    });
    fill();
    return {part: [sect]};
  }
  const docs = docList.failed ? [] : recDocsNow(refs, docList.docs);
  if (listed && docs.length) listed(new Set(docs.flatMap(x => (docList.docs.find(d => d.doc === x.doc)?.events) || [])));
  if (!edit && !docs.length) return null;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const add = edit ? el("button", {class: "btn small rec-attach needs-server", type: "button", id: "recDocAttach", "aria-haspopup": "dialog"}, icon("plus"), "Attach a document") : null;
  const reopen = focus => ({again, msg, focus});
  const attachBtn = () => document.getElementById("recDocAttach");
  // after a change, focus on the row's own place: the Unlink now at, or + Attach a document; a document's row by its id
  const focusAt = i => () => document.querySelectorAll("#recDocs .link-un")[i] || attachBtn();
  const focusDoc = doc => () => document.querySelector(`#recDocs li[data-doc="${CSS.escape(doc)}"] .link-open`) || attachBtn();
  if (docList.failed) sect.append(el("p", {class: "hint", text: "The documents couldn't be read just now."}));
  const rows = docs.map((x, i) => {
    const tid = "recDoc" + i, kind = DOC_KINDS[x.kind] || DOC_KINDS.other;
    const name = el("button", {class: "link-open", type: "button", id: tid, text: [x.title || "Document", kind, isFinite(x.ts) ? fmtD(x.ts) : ""].filter(Boolean).join(" · "),
      onclick: () => drawerGuard(() => { const e = byId.get(x.event.id); if (e) openEvent(e); })});
    const un = edit ? el("button", {class: "btn small link-un needs-server", type: "button", text: "Unlink", "aria-describedby": tid}) : null;
    if (un) un.onclick = async () => {
      if (un.getAttribute("aria-disabled") === "true") return;
      un.setAttribute("aria-disabled", "true");
      const pidNow = PROFILE.id, backs = [];   // (taken before the sends: each, and the Undo, go to this profile, whichever is shown by then)
      // every link of the document to this record (a lab day: to its results too), one after another; one refused (said
      // in the section's line): the rest left linked, the toast saying how many went, its Undo for those only
      let done = 0;
      for (const l of x.links) {
        const got = await docLinkSend(x.doc, "DELETE", {h: l.h, pid: pidNow}, reopen(focusAt(i)));
        if (!got) break;
        done++;
        if (l.id != null) backs.push({type: l.type, id: l.id});
      }
      if (un.isConnected) un.removeAttribute("aria-disabled");
      if (!done) return;
      const said = done < x.links.length ? `Unlinked ${done} of ${x.links.length}; the others are still linked.` : "Unlinked.";
      if (!backs.length) { toast(said); return; }
      toast(said, {action: "Undo", onAction: async () => {
        for (const b of backs) if (!await docLinkSend(x.doc, "POST", {rec: b, pid: pidNow}, reopen(focusDoc(x.doc)))) break;
      }});
    };
    return el("li", {class: "link-row", "data-doc": x.doc}, kindIcon(x.event.k), name,
      x.links.some(linkImported) ? el("span", {class: "link-from", text: "From the import"}) : null, un);
  });
  if (rows.length) sect.append(el("ul", {"aria-labelledby": "recDocsHead"}, ...rows));
  if (add) {
    add.onclick = async () => {
      if (add.getAttribute("aria-disabled") === "true") return;
      const at = drawerNow();
      const got = await docPicker({day, exclude: docs.map(x => x.doc)});
      if (got == null || at !== drawerNow() || !add.isConnected) return;
      if (got === "new") { docAddOpen([], {link: {rec: attach, again, at}}); return; }
      add.setAttribute("aria-disabled", "true");
      const pidNow = PROFILE.id;   // (taken before the send: the Undo goes to this profile, whichever is shown by then)
      const done = await docLinkSend(got.doc, "POST", {rec: attach}, reopen(focusDoc(got.doc)));
      if (add.isConnected) add.removeAttribute("aria-disabled");
      if (!done) return;
      const h = (done.links || []).find(l => linkSame(l, attach))?.h;
      if (!h) { toast("Linked."); return; }
      toast("Linked.", {action: "Undo", onAction: () => docLinkSend(got.doc, "DELETE", {h, pid: pidNow}, reopen(attachBtn))});
    };
    sect.append(el("div", {class: "btns"}, add));
  }
  sect.append(msg);
  // after an Add from here (recDocsAdded): focus on the document's row, and what's to be said in the section's line
  const next = recDocsNext;
  if (next && next.pid === pid) {
    recDocsNext = null;
    queueMicrotask(() => {
      if (!sect.isConnected) return;
      const to = next.doc && sect.querySelector(`li[data-doc="${CSS.escape(next.doc)}"] .link-open`) || attachBtn();
      to?.focus({preventScroll: true});
      if (next.say) sayIn(msg, next.say);
    });
  }
  return {part: [sect]};
}
/* an Add from a record's drawer (Add a new one: doc-add.js docAddDone, link {rec, again, at}), done: the records read
   again, the drawer drawn again where it still shows the record, focus on the row of the first document added or
   linked, and said under it: each file already here linked ("Already here, so that one was linked: {title}, {date}")
   or, one only on records that are hidden, not linked, and why. A toast says what was added */
async function recDocsAdded(pid, {added = [], skipped = [], linked = []}, link) {
  const n = added.length, ids = new Set(linked);
  const day = t => typeof t === "string" && /^\d{4}-\d{2}-\d{2}/.test(t) ? fmtD(dayTs(t.slice(0, 10))) : "";
  const lines = skipped.map(s => ids.has(s.doc)
    ? `Already here, so that one was linked: ${s.title || s.file}${day(s.t) ? ", " + day(s.t) : ""}`
    : `${s.file} is already here, only on a record that's hidden on the Timeline, so it wasn't linked.`);
  toast(n === 1 ? `Added ${added[0].title}.` : n ? `Added ${n} documents.` : linked.length ? "Linked." : "Nothing added: every file is already here.");
  if (!PROFILE || PROFILE.id !== pid) return;
  const first = added[0]?.doc || skipped.find(s => ids.has(s.doc))?.doc || null;
  const r = await api(`profiles/${pid}/data`).catch(() => null);
  if (!r || r.status !== 200 || !PROFILE || PROFILE.id !== pid) return;
  const still = () => drawer.classList.contains("open") && link.at === drawerNow();
  const here = still();
  await (DATA ? recordsAgain : recordsFirst)(await r.json());
  // (not drawn over words typed in it since: drawerKeep leaves such a drawer as it is, so it's said in a toast)
  if (!here || !still() || !link.again || drawerHolds()) { if (lines.length) toast(lines.join(" ")); return; }
  recDocsNext = {pid, doc: first, say: lines.join(" ")};
  drawerKeep(link.again);
}
