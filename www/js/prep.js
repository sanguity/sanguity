/* Sanguity · visit prep, before the visit (#1668, visit-prep 4; server/visitprep.py, routes_prep.py). An upcoming
   appointment's questions and notes in its drawer, under "Prepare for this visit" (overview.js openUpcoming), and how
   many questions are left to ask on its row of Up next. Each item is shared with everyone who can see the profile or
   only its writer's ("Only me"): the server never sends another person's, so nothing here filters; a viewer's are
   always their own. Added, changed, moved up or down, made shared or only mine and removed in place (Undo in a toast);
   every change's reply is the profile's visit prep as this person sees it, drawn again where it is. Read from GET
   …/prep as Up next is drawn and as a drawer opens: never kept offline (offline.js keeps only the records), never part
   of the records. A referenced record reads as the records have it now (visitprep._resolve), a result's flag its
   report's own (#752). Plain script, loaded by index.html after requests.js; all files share one global scope. */
"use strict";
const PREP_TEXT_MAX = 1000;   // visitprep.TEXT_MAX: past it the server says so, by the field
const PREP_KIND = {question: "Question", note: "Note", journal: "Journal entry", result: "Lab result", followup: "Follow-up"};
const PREP_REF = {journal: "Journal", result: "Result", followup: "Follow-up"};
const PREP_HEAD = "Prepare for this visit";
const PREP_EMPTY = "Nothing yet: questions and notes you add here stay with this appointment.";
const PREP_ONLY = "No one else who can see this profile sees it, owners included.";
const PREP_VIEWER = "What you add here is only yours: no one else sees it.";
let PREP = null;          // {pid, view}: GET …/prep's reply ({role, only_me, general, preps}) for the profile shown
let prepAsking = null;    // that read on its way, from Up next
let prepBusy = false;     // a change from the drawer on its way: one at a time

/* ---- read alone (tests/test_visitprep.py PageReads runs these in node) */
const prepPy = v => v == null ? "None" : String(v);   // a part as Python's f-string writes it (None for one missing)
/* an appointment's identity, as visitprep.ident makes it (and the calendar feed's UIDs): its key, else its time, title and place */
const prepIdent = u => "upcoming|" + (u.key || `${prepPy(u.t)}|${prepPy(u.title)}|${prepPy(u.where)}`);
const prepOf = (view, ident) => view?.preps?.find(p => p.appt?.ident === ident) || null;
/* the questions left to ask: open ones this person sees (shared, and their own) */
const prepToAsk = p => (p?.items || []).filter(i => i.kind === "question" && i.state === "open").length;
const prepN = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
/* "3 questions · 1 note · 2 to mention" */
function prepCounts(items) {
  const q = items.filter(i => i.kind === "question").length, n = items.filter(i => i.kind === "note").length, r = items.length - q - n;
  return [q && prepN(q, "question"), n && prepN(n, "note"), r && `${r} to mention`].filter(Boolean).join(" · ");
}
/* a reference's line, as the records have it now: its kind, day and what it is; the server's words when it's gone */
function prepRefLine(i) {
  const k = PREP_REF[i.kind] || "Record", t = i.target, day = d => d ? fmtD(dayTs(d)) : "";
  if (!t) return `${k} · ${i.gone || "No longer in the records"}`;
  if (i.kind === "journal") return [k, day(t.t), (t.title || "") + (t.severity != null ? ` (severity ${t.severity})` : "")].filter(Boolean).join(" · ");
  if (i.kind === "result") return [k, day(t.d), [t.name, t.value, t.unit].filter(Boolean).join(" "), t.flag, t.range && `range ${t.range}`].filter(Boolean).join(" · ");
  return [k, t.text, t.due && `by ${day(t.due)}`, t.done && "done"].filter(Boolean).join(" · ");
}
/* an item's ⋯ button's name, "Question 2: more": each kind counted on its own, as the list numbers its questions */
const prepMoreLabel = (items, i) => `${PREP_KIND[i.kind] || "Item"} ${items.filter(x => x.kind === i.kind).indexOf(i) + 1}: more`;

/* ---- read */
async function prepRead() {
  const r = await api(`profiles/${PROFILE.id}/prep`), j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `Couldn't load it (${r.status}).`);
  PREP = {pid: PROFILE.id, view: j};
  prepMarks();
  return j;
}
/* Up next's counts: read once for the profile shown (each change's reply keeps it since); offline, none */
function prepLoad() {
  if (!PROFILE || (typeof OFFLINE !== "undefined" && OFFLINE.on) || PREP?.pid === PROFILE.id || prepAsking) return;
  prepAsking = prepRead().catch(() => null).finally(() => { prepAsking = null; });
}
const prepAskTag = u => { const n = PREP?.pid === PROFILE?.id ? prepToAsk(prepOf(PREP.view, prepIdent(u))) : 0;
  return n ? el("span", {class: "up-prep", text: `${n} to ask`}) : null; };
/* each of Up next's rows (data-up: its place in upFrom's list) with its count as the prep is now */
function prepMarks() {
  const up = upFrom(zToday());
  for (const row of document.querySelectorAll("#ovUpcoming > .up-row[data-up]")) {
    row.querySelector(":scope > .up-prep")?.remove();
    const u = up[+row.dataset.up], tag = u ? prepAskTag(u) : null;
    if (tag) row.append(tag);
  }
}

/* ---- the drawer's section: read anew as it opens, drawn once read, if the drawer still shows this appointment */
function prepPart(u) {
  const sect = el("section", {class: "prep", "data-state": "loading"}, drawerSect(PREP_HEAD), drawerSkeleton()), at = drawerNow();
  prepRead().then(() => { if (at === drawerNow() && sect.isConnected) prepDraw(sect, u); }, err => {
    if (at !== drawerNow() || !sect.isConnected) return;
    const msg = el("p", {class: "hint prep-msg", role: "status"});
    sect.replaceChildren(drawerSect(PREP_HEAD), msg); sect.dataset.state = "failed";
    sayIn(msg, err instanceof TypeError ? "Couldn't reach the server: " + err.message : err.message, true);
  });
  return sect;
}
/* the section from PREP.view; o.focus: a selector in it to focus (else Add a question); o.say, o.bad: said on its line */
function prepDraw(sect, u, o = {}) {
  const view = PREP.view, p = prepOf(view, prepIdent(u)), items = p ? p.items : [];
  const msg = el("p", {class: "hint prep-msg", role: "status"});
  const adds = el("div", {class: "btns prep-adds"}, ...[["question", "Add a question"], ["note", "Add a note"]].map(([k, text]) =>
    el("button", {class: "btn needs-server", type: "button", "data-prep-add": k, text, onclick: () => drawerGuard(() => prepAddForm(sect, u, k))})));
  sect.replaceChildren(drawerSect(PREP_HEAD, items.length ? prepCounts(items) : PREP_EMPTY),
    ...present(items.length ? el("ul", {class: "prep-list"}, ...items.map(i => prepRow(sect, u, p, items, i, msg))) : null,
      items.some(i => i.kind === "result") ? note(RANGE_NOTE) : null),   // a result's flag is its report's (overview.js)
    adds, ...present(view.role === "viewer" ? el("p", {class: "hint", text: PREP_VIEWER}) : null), msg);
  sect.dataset.state = "ready";
  if (o.focus) (sect.querySelector(o.focus) || adds.querySelector("button")).focus();
  if (o.say) sayIn(msg, o.say, !!o.bad);
  return msg;
}
function prepRow(sect, u, p, items, i, msg) {
  const n = items.filter(x => x.kind === "question").indexOf(i) + 1;
  const what = i.kind === "question" ? `${n}. ${i.text}` : i.kind === "note" ? `Note: ${i.text}` : prepRefLine(i);
  return el("li", {class: "prep-item", "data-item": i.id}, el("span", {class: "prep-what", text: what}),
    ...present(PREP_REF[i.kind] && i.text ? el("span", {class: "prep-own", text: i.text}) : null),
    el("span", {class: "prep-who", text: i.private ? "Only me" : `Shared · ${i.by}`}),
    ...present(i.private || PREP.view.role !== "viewer" ? prepMenu(sect, u, p, items, i, msg) : null));
}
function prepMenu() { return null; }   // (Task 5)
