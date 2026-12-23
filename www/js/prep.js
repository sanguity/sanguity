/* Sanguity · visit prep, before the visit (#1668, visit-prep 4; server/visitprep.py, routes_prep.py). An upcoming
   appointment's questions and notes in its drawer, under "Prepare for this visit" (overview.js openUpcoming), and how
   many questions are left to ask on its row of Up next. Each item is shared with everyone who can see the profile or
   only its writer's ("Only me"): the server never sends another person's, so nothing here filters; a viewer's are
   always their own. Added, changed, moved up or down, made shared or only mine and removed in place (Undo in a toast);
   every change's reply is the profile's visit prep as this person sees it, drawn again where it is. Read from GET
   …/prep as Up next is drawn and as a drawer opens: never kept offline (offline.js keeps only the records), never part
   of the records. A referenced record reads as the records have it now (visitprep._resolve), a result's flag its
   report's own (#752). The same section is drawn on the visit summary page too (summary.js sets PREP_AT, its host,
   visit-prep 5): the chosen appointment's prep there, or with none chosen the general one ("not for a particular
   appointment"); and what may be pulled in since the last visit, ticked from a list (visit-prep 6: GET …/candidates,
   read only as it opens); and after the visit (visit-prep 7): Up next's after row, and the after view with each
   question ticked asked or not, its answer, a follow-up made from it, the visit matched, what wasn't asked carried,
   and done; and an appointment no longer in the records (visit-prep 7b): Up next's row while its day hasn't come, and
   its view with Move to another appointment, Keep as it is and Remove. Plain script, loaded by index.html after
   requests.js and by sharing.html before summary.js; all files share one global scope. */
"use strict";
const PREP_KIND = {question: "Question", note: "Note", journal: "Journal entry", result: "Lab result", followup: "Follow-up"};
const PREP_REF = {journal: "Journal", result: "Result", followup: "Follow-up"};
const PREP_HEAD = "Prepare for this visit";
const PREP_EMPTY = "Nothing yet: questions and notes you add here stay with this appointment.";
const PREP_ONLY = "No one else who can see this profile sees it, owners included.";
const PREP_VIEWER = "What you add here is only yours: no one else sees it.";
let PREP = null;          // {pid, view}: GET …/prep's reply ({role, only_me, general, preps}) for the profile shown
let prepAsking = null;    // that read on its way, from Up next
let prepBusy = null;      // a change from the section on its way (its promise): the next waits for it, one at a time
let prepAsked = 0, prepHeld = 0;   // each read and change numbered as it starts; the latest one answered is the view kept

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
/* the prep a host draws: the appointment's (u: an upcoming item, or {ident} as the visit summary lists it), else, u
   null, the general one, which has no row ({id: "general"}: the item routes' path) */
const prepKey = u => u.ident ?? prepIdent(u);
const prepWhich = (view, u) => u ? prepOf(view, prepKey(u)) : {id: "general", items: view?.general?.items || []};
/* the visit summary's line under the list: how many of them only this person sees, and that only their summary prints them */
function prepOnlyYours(items) {
  const n = items.filter(i => i.private).length;
  return n ? `${n} of these ${n === 1 ? "is" : "are"} only yours; ${n === 1 ? "it prints" : "they print"} on your summary, not anyone else's.` : null;
}
/* a reference's line, as the records have it now: its kind, day and what it is; the server's words when it's gone */
function prepRefLine(i) {
  const k = PREP_REF[i.kind] || "Record", t = i.target, day = d => d ? fmtD(dayTs(d)) : "";
  if (!t) return `${k} · ${i.gone || "No longer in the records"}`;
  if (i.kind === "journal") return [k, day(t.t), (t.title || "") + (t.severity != null ? ` (severity ${t.severity})` : "")].filter(Boolean).join(" · ");
  if (i.kind === "result") return [k, day(t.on || t.d), [t.name, t.value, t.unit].filter(Boolean).join(" "), t.flag, t.range && `range ${t.range}`].filter(Boolean).join(" · ");
  return [k, t.text, t.due && `by ${day(t.due)}`, t.done && "done"].filter(Boolean).join(" · ");
}
/* an item's ⋯ button's name, "Question 2: more": each kind counted on its own, as the list numbers its questions */
const prepMoreLabel = (items, i) => `${PREP_KIND[i.kind] || "Item"} ${items.filter(x => x.kind === i.kind).indexOf(i) + 1}: more`;

/* ---- what may be pulled in since the last visit (visit-prep 6): the list's words, read alone */
const PREP_PULL = "Add from since the last visit";
const PREP_JKIND = {note: "Note", symptom: "Symptom", side_effect: "Side effect", mood: "Mood"};   // (journal.js J_KINDS's words: sharing.html loads no journal.js)
const PREP_PULL_KIND = {journal: "journal", results: "result", followups: "followup"};   // a group of GET …/candidates, and the item kind it adds
const prepDay = d => d ? fmtD(dayTs(d)) : "";
/* the line over the list: where "since the last visit" starts (visitprep.since) */
const prepSinceLine = s => s.visit ? `Since the last visit in the records, on ${prepDay(s.date)}.`
  : `No earlier visit in the records: the last ${s.days} days, since ${prepDay(s.date)}.`;
const prepPullHead = (g, s) => ({journal: `Journal since ${prepDay(s.date)}`, results: `Results since ${prepDay(s.date)}`, followups: "Open follow-ups"})[g];
const prepPullNone = (g, s) => ({journal: `Nothing in the journal since ${prepDay(s.date)}.`, results: `No results since ${prepDay(s.date)}.`, followups: "No open follow-ups."})[g];
const prepPullMore = (shown, more) => `The ${shown} newest are listed; ${more} earlier ${more === 1 ? "one isn't" : "ones aren't"}.`;
const prepPullSaid = n => `${n} added.`;
/* a row of the list: a journal entry by its day and title (an untitled one by its kind); a result and a follow-up as
   prepRefLine writes them, without its kind's word (the group's legend says it) */
function prepPullLine(g, c) {
  if (g === "journal") return [prepDay(c.t), (c.title || PREP_JKIND[c.kind] || "Entry") + (c.severity != null ? ` (severity ${c.severity})` : "")].filter(Boolean).join(" · ");
  return prepRefLine({kind: PREP_PULL_KIND[g], target: c}).replace(/^[^·]+· /, "");
}
/* what POST …/items takes for a row: its kind and reference */
const prepPullRef = (g, c) => ({kind: PREP_PULL_KIND[g], ref: g === "results" ? {name: c.name, unit: c.unit, d: c.d, ...(c.words ? {words: true} : {})} : {id: c.id}});

/* ---- after the visit (visit-prep 7): its words and counts, read alone */
const PREP_AFTER_DAYS = 14;   // (§5.5, the designer's call) Up next's after row, this many days after the appointment
const PREP_STATE = {asked: "Asked", not_asked: "Not asked", open: "Not ticked yet"};
const PREP_AFTER_NOTE = "Your own words of what was asked and answered, kept with this appointment; answers to shared questions are seen by everyone who can see this profile.";   // (review M5: visitprep._item sends each answer, _visible every shared item to every member)
const PREP_AFTER_VIEWER = "You can tick and answer your own questions; the shared ones are an owner's or editor's to tick.";
const PREP_NO_NEXT = "There's no appointment coming up in the records to carry them to.";
const PREP_FU_PRIVATE = "This question is only yours, but a follow-up is seen by everyone who can see this profile.";
const PREP_GONE = "That visit prep isn't here any more.";   // (visitprep.NO_PREP's words)
/* an appointment's day as the server reads it (summary.local_day): this person's own for a time with an offset, else its
   first ten characters; a day the calendar has */
const prepApptDay = a => { const d = typeof a?.t === "string" ? a.t.slice(0, 10) : "", t = Date.parse(d + "T12:00:00Z");
  return /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(t) && new Date(t).toISOString().slice(0, 10) === d ? (/T.*(Z|[+-]\d{2}:?\d{2})$/i.test(a.t) ? isoDay(zParse(a.t)) : d) : null; };
const prepName = a => a?.who || a?.where || a?.title || "";
/* the questions this person may still tick: open ones, their own, or any for an owner or editor */
const prepToTick = (p, role) => (p?.items || []).filter(i => i.kind === "question" && i.state === "open" && (i.private || role !== "viewer")).length;
/* Up next's after rows: past appointments' preps, not done, 1 to PREP_AFTER_DAYS days ago, with questions to tick; newest first */
function prepAfterDue(view, today) {
  const t0 = Date.parse(today + "T12:00:00Z");
  return (view?.preps || []).map(p => ({p, d: prepApptDay(p.appt), n: prepToTick(p, view.role)}))
    .filter(x => x.p.status === "past" && !x.p.done && x.d && x.d < today && x.n && (t0 - Date.parse(x.d + "T12:00:00Z")) / 864e5 <= PREP_AFTER_DAYS)
    .sort((a, b) => b.d.localeCompare(a.d) || a.p.id - b.p.id);
}
const prepAfterLine = (p, n) => { const name = prepName(p.appt); return `After ${prepDay(prepApptDay(p.appt))}${name ? ", " + name : ""}: ${prepN(n, "question")} to tick off`; };
const prepAfterHead = p => `After your visit on ${prepDay(prepApptDay(p.appt))}${p.appt?.who ? ` (${p.appt.who})` : ""}`;
/* how its questions stand ("2 asked, 1 not asked, 1 to tick off"); with none, its counts */
function prepTally(items) {
  const q = items.filter(i => i.kind === "question"), n = s => q.filter(i => i.state === s).length;
  return q.length ? [n("asked") && `${n("asked")} asked`, n("not_asked") && `${n("not_asked")} not asked`, n("open") && `${n("open")} to tick off`].filter(Boolean).join(", ") : prepCounts(items);
}
const prepVisitLine = p => { const t = prepTally(p.items || []); return t ? `Visit prep: ${t}` : "Visit prep"; };
/* the preps matched to a visit (e: {id, title, day}): on its day, by its id or its title */
const prepVisitOf = (view, e) => (view?.preps || []).filter(p => p.visit && p.visit.t === e.day && (p.visit.id === e.id || p.visit.title === e.title));
/* the not-asked questions this person may carry, none carried anywhere yet as they see it */
function prepCarryable(view, p) {
  const from = new Set([...(view?.general?.items || []), ...(view?.preps || []).flatMap(x => x.items || [])].map(i => i.carried_from).filter(x => x != null));
  return (p.items || []).filter(i => i.kind === "question" && i.state === "not_asked" && (i.private || view.role !== "viewer") && !from.has(i.id));
}
const prepCarryLine = (n, u) => { const name = prepName(u); return `Carry ${n} not asked to the next appointment (${prepDay(prepApptDay(u))}${name ? ", " + name : ""})`; };
const prepCarried = (n, u) => `Carried ${n} to ${prepDay(prepApptDay(u))}.`;
const prepMatchLine = v => [`${v.title || "Visit"}, ${prepDay(v.t)}`, v.who, v.where].filter(Boolean).join(" · ");
const prepDoneLine = p => `Marked done on ${fmtD(p.done_at * 1000)}.`;

/* ---- an appointment no longer in the records (visit-prep 7b, §5.5): its words, read alone */
const PREP_MISSING = "This appointment isn't in the records any more";
const PREP_MISSING_WHY = "It may have been cancelled or moved, or the import it came from undone. Its visit prep stays as it is until you choose.";
const PREP_MISSING_VIEWER = "An owner or editor can move it to another appointment or remove it; your own items in it are kept either way.";
const PREP_NO_MOVE = "There's no appointment coming up in the records to move it to.";
const PREP_ALL_HAVE = "Every appointment coming up has a visit prep of its own already.";
const PREP_NOT_MISSING = "This appointment is back in the records, or its day has passed, so there's nothing to choose here now.";
const PREP_DROP_SAYS = "Its shared items and your own go with it. Anyone else's “Only me” items in it move to their questions not for a particular appointment.";
/* Up next's missing rows: preps whose appointment isn't in the records, its day today or later (a page left open past
   midnight drops it: the server says past from then), holding something this person sees; in the server's order (by time) */
const prepMissingDue = (view, today) => (view?.preps || []).filter(p => { const d = prepApptDay(p.appt);
  return p.status === "missing" && d && d >= today && (p.items || []).length; });
const prepMissingLine = p => { const name = prepName(p.appt); return `Visit prep for ${prepDay(prepApptDay(p.appt))}${name ? ", " + name : ""}: the appointment isn't in the records any more`; };
/* the appointments to come a prep may move to: those with none of their own (the server refuses the others, SAME_APPT) */
const prepMoveTo = (view, up) => up.filter(u => !prepOf(view, prepIdent(u)));
const prepMoveOption = u => [prepDay(prepApptDay(u)), u.title || "Appointment", u.who || u.where].filter(Boolean).join(" · ");
const prepMoved = u => { const name = prepName(u); return `Moved to ${prepDay(prepApptDay(u))}${name ? ", " + name : ""}.`; };

/* ---- where the section is drawn (a host): the appointment's drawer (this default, overview.js) or the visit
   summary's card (summary.js SUM_PREP); each a function, read as it's called. pid: the profile shown; head(line): the
   section's heading and its line; heading(sect): what takes focus as the section's heading; empty(u): the line with
   nothing in it; under(items, u): what goes under the list; now(): what the host shows (a save's answer is drawn only
   while it's the same); guard(run, after): run, asking first where words are typed in a form; drawerForget(x): the form x is
   in, no longer a change; saved(form, at): forgotten, and whether the host still shows what it was sent from; busy(msg):
   its form marked as saving (a function freeing it, or null with one on its way); changed(): the view kept changed;
   away(said, pid): a change answered after another profile was shown; quiet() (optional): a change's words shown on
   the section's line unsaid, the host saying them itself. (drawerForget by that name: tests/test_drawer_guard.py reads
   each call, its form named and its // reason on its line) */
const PREP_DRAWER = {
  pid: () => PROFILE?.id, head: line => drawerSect(PREP_HEAD, line), heading: sect => sect.querySelector("h4"),
  empty: () => PREP_EMPTY, under: items => items.some(i => i.kind === "result") ? [note(RANGE_NOTE)] : [],   // a result's flag is its report's (ranges.js)
  now: () => drawerNow(), guard: (run, after) => drawerGuard(run, after), saved: (f, at) => drawerSaved(f, at),
  drawerForget: x => drawerForget(x),   // (the host's own: drawer.js forgets the form x is in, saved or its Cancel pressed)
  busy: msg => drawerBusy(msg), changed: () => prepMarks(), away: () => {}};
let PREP_AT = PREP_DRAWER;

/* ---- read */
/* light (visit-prep 7 review, I2): its results' references left unread, so the server never reads the records (Up next's
   counts and a visit's line; every section that draws items reads it whole as it opens) */
async function prepRead(light = false) {
  const pid = PREP_AT.pid(), n = ++prepAsked, r = await api(`profiles/${pid}/prep${light ? "?results=0" : ""}`), j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `Couldn't load the visit prep (${r.status}).`);
  return prepKeep(n, j, pid);
}
/* a reply (n: its number as it started; pid: the profile it's of) kept unless one started after it was kept first:
   an older read landing last (Up next's, on its way as the drawer saved a change) never puts back the prep as it was;
   nor one of a profile no longer shown. -> the view kept (that reply, for another profile's) */
function prepKeep(n, view, pid = PREP_AT.pid()) {
  if (pid !== PREP_AT.pid()) return view;
  if (view?.light && PREP?.pid === pid && !PREP.view?.light) return PREP.view;   // (review N2) a light read (counts only) never takes a whole one's place
  if (n > prepHeld) { prepHeld = n; PREP = {pid, view}; PREP_AT.changed(); }
  return PREP.view;
}
/* Up next's counts: read once for the profile shown (each change's reply keeps it since); offline, none */
function prepLoad() {
  if (!PROFILE || (typeof OFFLINE !== "undefined" && OFFLINE.on) || PREP?.pid === PROFILE.id || prepAsking) return;
  prepAsking = prepRead(true).catch(() => null).finally(() => { prepAsking = null; });   // (counts only: light)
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
  prepAfterRows();   // (visit-prep 7) and its after rows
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
/* the section from PREP.view; o.focus: a selector in it to focus (else Add a question; "head": its heading, as after a
   refusal that leaves nothing of what was focused); o.say, o.bad: said on its line */
function prepDraw(sect, u, o = {}) {
  const view = PREP.view, p = prepWhich(view, u), items = p ? p.items : [];
  const msg = el("p", {class: "hint prep-msg", role: "status"});
  const adds = el("div", {class: "btns prep-adds"}, ...[["question", "Add a question"], ["note", "Add a note"]].map(([k, text]) =>
    el("button", {class: "btn needs-server", type: "button", "data-prep-add": k, text, onclick: () => PREP_AT.guard(() => prepAddForm(sect, u, k))})),
    el("button", {class: "btn needs-server", type: "button", "data-prep-pull": "", text: PREP_PULL, onclick: () => PREP_AT.guard(() => prepPullForm(sect, u))}));
  sect.replaceChildren(PREP_AT.head(items.length ? prepCounts(items) : PREP_AT.empty(u)),
    ...present(items.length ? el("ul", {class: "prep-list"}, ...items.map(i => prepRow(sect, u, p, items, i, msg))) : null,
      ...PREP_AT.under(items, u)),
    adds, ...present(view.role === "viewer" ? el("p", {class: "hint", text: PREP_VIEWER}) : null), msg);
  sect.dataset.state = "ready";
  if (o.focus === "head") { const h = PREP_AT.heading(sect); h.tabIndex = -1; h.focus(); }
  else if (o.focus) (sect.querySelector(o.focus) || adds.querySelector("button")).focus();
  if (o.say) sayIn(msg, o.say, !!o.bad, {say: !!o.bad || !PREP_AT.quiet?.()});   // (quiet: done, the host says it once itself, the summary bar's toast; a refusal is said here)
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
/* an item's ⋯ (util-app.js rowMenu: SgNav.menu, the keyboard's arrows and Escape), named for it ("Question 2: more") */
function prepMenu(sect, u, p, items, i, msg) {
  const at = items.indexOf(i), editor = PREP.view.role !== "viewer", me = `[data-item="${i.id}"] [data-act=prep-more]`;
  // each redraws the section: a form there with words typed in asks first (the host's guard); body: a function, read as
  // it's sent (after a change before it: its place as that left it)
  // (a moved draft's line has an id of its own once changed: the reply's id)
  const put = (body, say) => () => PREP_AT.guard(() => prepChange(sect, u, msg, "PUT", `/${p.id}/items/${i.id}`, body,
    {focus: j => `[data-item="${j.id ?? i.id}"] [data-act=prep-more]`, say}));
  const place = d => () => { const its = prepWhich(PREP.view, u)?.items || items, x = its.find(y => y.id === i.id) || i;
    return {position: Math.min(Math.max(x.position + d, 0), its.length - 1)}; };
  return rowMenu(prepMoreLabel(items, i), [
    {text: "Edit", run: () => PREP_AT.guard(() => prepEditForm(sect, u, i))},
    at > 0 && {text: "Move up", run: put(place(-1), "Moved up.")},
    at < items.length - 1 && {text: "Move down", run: put(place(1), "Moved down.")},
    i.private && editor && {text: "Make it shared", run: put({private: false}, "Now shared with everyone who can see this profile.")},
    !i.private && i.mine && {text: "Make it only mine", run: put({private: true}, "Now only yours.")},
    {text: "Remove", danger: true, run: () => PREP_AT.guard(() => prepRemove(sect, u, p, items, i, msg))},
  ].filter(Boolean), "prep-more", "prep-more");   // (a null would be rowMenu's line between two)
}

/* ---- changes: one at a time, a second (another item's menu, a toast's Undo) sent once the first is answered, never
   dropped; the reply put in PREP and Up next. body: or a function giving it as it's sent; pid: the profile it's sent
   for (the one shown as it was asked: never another picked while it waited). -> the reply, {refused, said}, or null
   (unreachable: said in msg) */
async function prepSend(method, path, body, msg, pid = PREP_AT.pid()) {
  const before = prepBusy;
  let done;
  prepBusy = new Promise(r => { done = r; });
  const mine = prepBusy;
  try {
    if (before) { sayIn(msg, "Still saving…"); await before; }
    sayIn(msg, "Saving…");
    const n = ++prepAsked, b = typeof body === "function" ? body() : body;
    let r, j;
    try { r = await api(`profiles/${pid}/prep${path}`, {method, body: b ? JSON.stringify(b) : undefined}); j = await r.json().catch(() => ({})); }
    catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return null; }
    if (!r.ok) return {refused: r.status, said: typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`};
    prepKeep(n, j, pid);
    return j;
  } finally {
    done();
    if (prepBusy === mine) prepBusy = null;
  }
}
/* a change from the section, drawn again where the drawer still shows it (o: prepDraw's focus and words; o.focus a
   function of the reply too). Refused: by its field (msg), or, for an item gone since this page read it (404: removed
   by someone, or on another page), the section read again and drawn with the server's words; a page older than the item
   (409, #1563) says so with Load it again (o.again), or is read again and drawn, focus on o.reread (a selector). o.form: the form it's sent from; o.draw false: nothing drawn;
   o.pid: the profile it's for (else the one shown now). Answered with another profile shown: said by the host (away). */
async function prepChange(sect, u, msg, method, path, body, o = {}) {
  const pid = o.pid ?? PREP_AT.pid(), at = PREP_AT.now(), here = () => at === PREP_AT.now() && sect.isConnected;
  const paint = o.paint || (x => prepDraw(sect, u, x));   // (visit-prep 7: the after view draws itself)
  const j = await prepSend(method, path, body, msg, pid);
  if (j && PREP_AT.pid() !== pid) {   // (#367) another profile shown now: said in a toast, nothing drawn
    const said = j.refused ? j.said : o.say;
    if (said) PREP_AT.away(said, pid);
    return j.refused ? null : j;
  }
  if (!j) return null;
  if (j.refused === 404) {
    await prepRead().catch(() => null);
    if (here()) { if (o.form) PREP_AT.drawerForget(o.form);   // (gone: nothing left to save it to)
      paint({say: j.said, bad: true, focus: "head", keep: o.keep}); }   // (what was focused is gone: the section's heading, its words under it)
    return null;
  }
  if (j.refused === 409 && o.reread) {   // (visit-prep 7b) taken meanwhile: read again and drawn, its choice no longer offered
    await prepRead().catch(() => null);
    if (here()) paint({say: j.said, bad: true, focus: o.reread});
    return null;
  }
  if (j.refused === 409 && o.again) { prepStale(msg, j.said, o.again); return null; }
  if (j.refused) { sayIn(msg, j.said, true); return null; }
  if (o.draw === false) return j;
  if (o.form ? PREP_AT.saved(o.form, at) && sect.isConnected : here())
    paint({...o, focus: typeof o.focus === "function" ? o.focus(j) : o.focus});
  return j;
}
/* (#1563) refused as changed since: Load it again reads the prep again and draws the form again from it */
function prepStale(msg, said, again) {
  sayIn(msg, [said + " What you typed here isn't kept when you do. ", el("button", {class: "btn", type: "button", text: "Load it again", onclick: async () => {
    try { await prepRead(); } catch (err) { sayIn(msg, err.message, true); return; }
    PREP_AT.drawerForget(msg);   // (drawn over by its own button: not asked)
    again();
  }})], true);
}
/* a form for an item's words: its label, a textarea said with its own message line, extra (the Only me tick); sgWas:
   its words as drawn (the visit summary's bar counts it changed from them); sgSent: a submit's answer (the bar's Save
   waits on it): the reply, or null */
function prepForm(label, value, submit, cancel, extra = []) {
  const uid = uidNext(), msg = el("p", {class: "hint edit-msg", id: `prep-msg-${uid}`, role: "status"});
  const text = el("textarea", {id: `prep-text-${uid}`, rows: 3, "aria-describedby": msg.id});   // (no maxlength: past 1,000 characters the server says so, by the field, not a cut unsaid)
  text.value = value;
  const form = el("form", {class: "jform prep-form", novalidate: true}, el("div", {class: "jfield"}, el("label", {for: text.id, text: label}), text), ...extra,
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: submit}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { PREP_AT.drawerForget(ev.target); cancel(); }})), msg);   // (Cancel: what's typed is given up, the host's)
  form.sgWas = value;
  return {form, text, msg};
}
function prepAddForm(sect, u, kind) {
  prepDraw(sect, u);   // (another form there given up: asked first, the host's guard)
  const view = PREP.view, q = kind === "question", id = uidNext();
  const only = view.role === "viewer" ? null : el("input", {type: "checkbox", id: `prep-only-${id}`, "data-prep-only": "", checked: view.only_me || null,
    "aria-describedby": `prep-onlyh-${id}`});
  const {form, text, msg} = prepForm(q ? "Question" : "Note", "", q ? "Add question" : "Add note",
    () => prepDraw(sect, u, {focus: `[data-prep-add=${kind}]`}),
    only ? [el("div", {class: "btns"}, el("label", {class: "toggle"}, only, "Only me")), el("p", {class: "hint", id: `prep-onlyh-${id}`, text: PREP_ONLY})] : []);
  form.onsubmit = ev => {
    ev.preventDefault();
    form.sgSent = (async () => {
      if (!text.value.trim()) { sayIn(msg, q ? "Write the question first." : "Write the note first.", true); text.focus(); return null; }   // (visitprep._text's words)
      const free = PREP_AT.busy(msg);   // (a second press while it's on its way: not added twice)
      if (!free) return null;
      const pid = PREP_AT.pid();   // (the profile shown as it's asked: both steps go to it)
      let j = null;
      try {
        let p = prepWhich(PREP.view, u);
        if (!p) {   // an appointment's prep made first (once: a second ask is the same one); the general one has no row
          const made = await prepChange(sect, u, msg, "POST", "", {appt_ident: prepKey(u)}, {draw: false, pid});
          if (!made) return null;
          p = {id: made.id};
        }
        j = await prepChange(sect, u, msg, "POST", `/${p.id}/items`, {kind, text: text.value, private: only ? only.checked : true},
          {form, focus: `[data-prep-add=${kind}]`, say: q ? "Question added." : "Note added.", pid});
      } finally { free(); }
      if (!j && form.isConnected) text.focus();
      return j;
    })();
    return form.sgSent;
  };
  sect.querySelector(".prep-adds").replaceWith(form);
  text.focus();
}
function prepEditForm(sect, u, i) {
  prepDraw(sect, u);   // (another form there given up: asked first, the host's guard)
  const li = sect.querySelector(`[data-item="${i.id}"]`), p = prepWhich(PREP.view, u);
  if (!li || !p) return;
  const me = `[data-item="${i.id}"] [data-act=prep-more]`;
  const again = () => { const x = prepWhich(PREP.view, u)?.items.find(y => y.id === i.id); if (x) prepEditForm(sect, u, x); else prepDraw(sect, u); };
  const {form, text, msg} = prepForm(i.kind === "question" ? "Question" : i.kind === "note" ? "Note" : "Your words about it", i.text, "Save",
    () => prepDraw(sect, u, {focus: me}));
  form.onsubmit = ev => {
    ev.preventDefault();
    form.sgSent = (async () => {
      const free = PREP_AT.busy(msg);   // (a second press while it's on its way: sent once)
      if (!free) return null;
      try {
        return await prepChange(sect, u, msg, "PUT", `/${p.id}/items/${i.id}`, {text: text.value, was: i.rev},   // (#1563) refused when someone saved it since
          {form, again, focus: j => `[data-item="${j.id ?? i.id}"] [data-act=prep-more]`, say: "Saved."});   // (a moved draft's line: its own id now)
      } finally { free(); }
    })();
    return form.sgSent;
  };
  li.replaceChildren(form);
  text.focus();
}
async function prepRemove(sect, u, p, items, i, msg) {
  // focus then: the next item's ⋯, else the nearest before it with one (a viewer's shared items have none), else Add a question
  const k = items.indexOf(i), what = (PREP_KIND[i.kind] || "item").toLowerCase(), more = x => x.private || PREP.view.role !== "viewer";
  const near = items.slice(k + 1).find(more) || items.slice(0, k).reverse().find(more), pid = PREP_AT.pid();   // (its Undo: this profile's, whichever is shown then)
  const j = await prepChange(sect, u, msg, "DELETE", `/${p.id}/items/${i.id}`, null,
    {focus: near ? `[data-item="${near.id}"] [data-act=prep-more]` : "[data-prep-add=question]", pid});
  if (!j) return;
  const t = toast(`Removed the ${what}${i.text ? ` “${i.text}”` : ""}.`, {action: "Undo", onAction: () => {
    const back = async () => {
      const line = sect.isConnected ? sect.querySelector(".prep-msg") : null;
      const got = await prepChange(sect, u, line || el("p"), "POST", `/${p.id}/items`, j.removed,
        {focus: r => `[data-item="${r.id}"] [data-act=prep-more]`, say: "It's back.", pid});
      if (got && !sect.isConnected) announce("It's back.");
    };
    if (sect.isConnected) PREP_AT.guard(back); else back();   // (drawn again where it is: a form there with words typed in asks first)
  }});
  requestAnimationFrame(() => { if (t.node?.isConnected && !sect.isConnected) t.node.querySelector(".sg-toast-acts button")?.focus(); });
}

/* ---- what may be pulled in since the last visit (visit-prep 6): GET …/prep/{id}/candidates, read as the list opens,
   never with the section (the records' results are read only then); an appointment's prep made first where it has
   none (POST …/prep: get-or-make, as Add a question's form does). Each ticked one added as a reference of its own,
   one after another; those in already say so, ticked and greyed */
async function prepPullForm(sect, u) {
  if (sect.dataset.pulling) return;   // (a second press while it loads: the first's list opens)
  prepDraw(sect, u, {focus: "[data-prep-pull]"});   // (another form there given up: asked first, the host's guard; focus kept on its button while it loads, and where it fails)
  const adds = sect.querySelector(".prep-adds"), line = sect.querySelector(".prep-msg"), pid = PREP_AT.pid(), at = PREP_AT.now();
  const here = () => adds.isConnected && at === PREP_AT.now() && PREP_AT.pid() === pid;
  sect.dataset.pulling = "1";
  try {
    let p = prepWhich(PREP.view, u);
    if (!p) {   // (owner OK 2026-12-17, Ruling 3: opening the list makes the appointment's prep)
      const made = await prepChange(sect, u, line, "POST", "", {appt_ident: prepKey(u)}, {draw: false, pid});
      if (!made) return;
      p = {id: made.id};
    }
    if (!here()) return;
    sayIn(line, "Loading…", false, {say: false});
    let r, c;
    try { r = await api(`profiles/${pid}/prep/${p.id}/candidates`); c = await r.json().catch(() => ({})); }
    catch (err) { if (here()) sayIn(line, "Couldn't reach the server: " + err.message, true); return; }
    if (!here()) return;
    const said = typeof c.detail === "string" ? c.detail : `Couldn't load the list (${r.status}).`;
    if (r.status === 404) { await prepRead().catch(() => null); if (adds.isConnected) prepDraw(sect, u, {say: said, bad: true, focus: "head"}); return; }
    if (!r.ok) { sayIn(line, said, true); return; }
    sayIn(line, "", false, {say: false});
    prepPullDraw(sect, u, p, c, adds);
  } finally { delete sect.dataset.pulling; }
}
function prepPullDraw(sect, u, p, c, adds) {
  const view = PREP.view, id = uidNext(), s = c.since || {}, picks = [];
  const only = view.role === "viewer" ? null : el("input", {type: "checkbox", id: `prep-only-${id}`, "data-prep-only": "", checked: view.only_me || null,
    "aria-describedby": `prep-onlyh-${id}`});
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const group = (g, rows) => el("fieldset", {class: "prep-group"}, el("legend", {text: prepPullHead(g, s)}),
    ...(rows.length ? rows.map(x => {
      const box = el("input", {type: "checkbox", "data-prep-pick": g, checked: x.in || null, disabled: x.in || null});
      if (!x.in) picks.push([box, g, x]);
      return el("label", {class: "check"}, box, el("span", {text: prepPullLine(g, x)}), ...present(x.in ? el("span", {class: "prep-in", text: "Already added"}) : null));
    }) : [el("p", {class: "hint", text: prepPullNone(g, s)})]),
    ...present(g === "journal" && c.journal_more ? el("p", {class: "hint", text: prepPullMore(rows.length, c.journal_more)}) : null,
      g === "results" && c.results_more ? el("p", {class: "hint", text: prepPullMore(rows.length, c.results_more)}) : null,   // (review: at most 50, the flagged first; the journal's words)
      g === "results" && rows.length ? el("p", {class: "hint", text: RANGE_NOTE}) : null));   // (a result's flag is its report's: ranges.js)
  const form = el("form", {class: "jform prep-form prep-pull", novalidate: true, "aria-label": PREP_PULL},
    el("p", {class: "hint prep-since", text: prepSinceLine(s)}),
    group("journal", c.journal || []), group("results", c.results || []), group("followups", c.followups || []),
    ...(only ? [el("div", {class: "btns"}, el("label", {class: "toggle"}, only, "Only me")), el("p", {class: "hint", id: `prep-onlyh-${id}`, text: PREP_ONLY})] : []),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: "Add ticked"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { PREP_AT.drawerForget(ev.target); prepDraw(sect, u, {focus: "[data-prep-pull]"}); }})), msg);   // (Cancel: what's ticked is given up, the host's)
  form.onsubmit = ev => { ev.preventDefault(); form.sgSent = prepPullSend(sect, u, p, form, msg, picks, only); return form.sgSent; };
  adds.replaceWith(form);
  (picks[0]?.[0] || form.querySelector("button[type=button]")).focus();
}
/* the ticked ones added, one after another (no batch route); refused part way: those before it kept, said with the
   server's words. -> the last reply, or null */
async function prepPullSend(sect, u, p, form, msg, picks, only) {
  const chosen = picks.filter(([box]) => box.checked);
  if (!chosen.length) { sayIn(msg, "Tick one or more first.", true); picks[0]?.[0].focus(); return null; }
  const free = PREP_AT.busy(msg);   // (a second press while they're on their way: each added once)
  if (!free) return null;
  const pid = PREP_AT.pid(), at = PREP_AT.now();
  let j = null, n = 0;
  try {
    for (const [, g, x] of chosen) {
      const got = await prepChange(sect, u, msg, "POST", `/${p.id}/items`, {...prepPullRef(g, x), text: "", private: only ? only.checked : true}, {draw: false, pid});
      if (!got) break;   // (refused: said in the form's line; unreachable: the same)
      j = got; n++;
    }
  } finally { free(); }
  if (!n) return null;
  const why = n < chosen.length && form.isConnected && msg.classList.contains("bad") ? " " + msg.textContent : "";   // (the server's words, said by the form)
  const said = prepPullSaid(n) + why;
  if (PREP_AT.pid() !== pid) { PREP_AT.away(said, pid); return j; }
  if (PREP_AT.saved(form, at) && sect.isConnected && form.isConnected) prepDraw(sect, u, {focus: "[data-prep-pull]", say: said, bad: n < chosen.length});
  return j;
}

/* ---- after the visit (visit-prep 7): Up next's after row, and the after view in the drawer. Each question ticked
   asked or not (radio buttons sent at once, outside any form: the drawer's guard counts only what's typed), its answer
   in the person's own words (a form the guard counts), the visit in the records it was, offered (GET …/match, read only
   as the view opens, for an owner or editor with none matched) and matched only when they say, and the prep marked
   done. Shown for a viewer with what they may tick: their own questions */
const prepOffers = new Map();   // prep id: its offers' read (a promise), kept until the after view opens again
/* Up next's own rows of the visit prep: a missing prep's (prepMissingDue, visit-prep 7b), then the after rows
   (prepAfterDue), after the appointments, before Prepare a visit summary; the empty card's (#ovUpEmpty) too. Drawn
   again as the prep kept changes (prepMarks), focus kept on the same row */
function prepAfterRows() {
  const card = document.querySelectorAll("#ovUpcoming, #ovUpEmpty")[0];   // (one of them: Up next with appointments to come, or its empty card)
  if (!card) return;
  const had = document.activeElement?.closest?.(".up-after, .up-missing");
  const key = had ? (had.dataset.after ? `.up-after[data-after="${had.dataset.after}"]` : `.up-missing[data-missing="${had.dataset.missing}"]`) : null;
  card.querySelectorAll(":scope > .up-after, :scope > .up-missing").forEach(r => r.remove());
  if (!PROFILE || PREP?.pid !== PROFILE.id) return;
  const before = card.querySelector(":scope > a.btn"), today = zToday();
  const row = (cls, data, d, text, open) => { const z = zdate(dayTs(d));
    card.insertBefore(el("div", {class: `ov-row up-row ${cls}`, ...data, ...pressable(ev => openFrom(ev.currentTarget, open))},
      el("span", {class: "up-date", "aria-hidden": "true"}, el("small", {text: z.toLocaleDateString(undefined, {month: "short"})}), el("b", {text: z.getDate()})),
      el("span", {class: "n", text})), before); };
  for (const p of prepMissingDue(PREP.view, today)) row("up-missing", {"data-missing": p.id}, prepApptDay(p.appt), prepMissingLine(p), () => prepMissingOpen(p.id));
  for (const {p, d, n} of prepAfterDue(PREP.view, today)) row("up-after", {"data-after": p.id}, d, prepAfterLine(p, n), () => prepAfterOpen(p.id));
  if (key) card.querySelector(`:scope > ${key}`)?.focus();
}
/* the after view of prep id, in the drawer: read anew as it opens, drawn once read if the drawer still shows it.
   o: prepAfterDraw's focus and words */
function prepAfterOpen(id, o = {}) {
  if (drawerHeld(prepAfterOpen, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  state.selEv = null;
  const was = PREP?.pid === PROFILE?.id ? PREP.view.preps?.find(x => x.id === id) : null, a = was?.appt || {};
  const body = drawerHead("visit", a.title || "Appointment", prepApptDay(a) ? `Past · ${upWhen(a)}` : "Past");
  const sect = el("section", {class: "prep prep-after", "data-state": "loading"}, drawerSect("After your visit"), drawerSkeleton()), at = drawerNow();
  body.append(...present(drawerFacts([["With", a.who], ["Where", a.where]], "facts")), sect, note(PREP_AFTER_NOTE));
  showDrawer();
  prepOffers.delete(id);   // (the visits offered read again: the records may have changed)
  prepRead().then(() => { if (at === drawerNow() && sect.isConnected) prepAfterDraw(sect, id, o); }, err => {
    if (at !== drawerNow() || !sect.isConnected) return;
    const msg = el("p", {class: "hint prep-msg", role: "status"});
    sect.replaceChildren(drawerSect("After your visit"), msg); sect.dataset.state = "failed";
    sayIn(msg, err instanceof TypeError ? "Couldn't reach the server: " + err.message : err.message, true);
  });
}
/* the after view from PREP.view; o.focus: a selector in it to focus ("head": its heading); o.say, o.bad: said on its line;
   o.keep: the item whose answer was just saved or cancelled (review I1): every other answer typed and not saved is kept
   as typed, still a change the drawer's guard asks about (those redraws pass no guard: only that one form was asked of) */
function prepAfterDraw(sect, id, o = {}) {
  const typed = o.keep == null ? [] : [...sect.querySelectorAll("form[data-prep-answer]")].filter(f => f.dataset.prepAnswer !== String(o.keep))
    .map(f => [f.dataset.prepAnswer, f.querySelector("textarea").value, f.sgWas]).filter(([, v, was]) => v !== was);
  const view = PREP.view, p = view.preps?.find(x => x.id === id), editor = view.role !== "viewer";
  const msg = el("p", {class: "hint prep-msg", role: "status"}), paint = x => prepAfterDraw(sect, id, x);
  const head = () => { const h = sect.querySelector("h4"); h.tabIndex = -1; h.focus(); };
  sect.dataset.state = "ready";
  if (!p) {   // (removed, or moved to another profile's records: the server's words)
    sect.replaceChildren(drawerSect("After your visit"), msg);
    head(); sayIn(msg, o.say || PREP_GONE, true);
    return msg;
  }
  const qs = p.items.filter(i => i.kind === "question"), rest = p.items.filter(i => i.kind !== "question");
  const carry = prepCarryable(view, p), next = upFrom(zToday())[0] || null;   // (the soonest appointment to come: the one carried to)
  const btns = el("div", {class: "btns prep-adds"}, ...present(carry.length && next ? el("button", {class: "btn needs-server", type: "button", "data-prep-carry": "",
    text: prepCarryLine(carry.length, next), onclick: () => PREP_AT.guard(() => prepCarry(sect, p, carry, next, msg))}) : null), ...prepAfterButtons(sect, p, msg, paint));
  sect.replaceChildren(drawerSect(prepAfterHead(p), prepTally(p.items) || null),
    ...present(prepMatchPart(sect, p, editor, msg, o)),
    qs.length ? el("ul", {class: "prep-list"}, ...qs.map((i, k) => prepAfterItem(sect, p, i, k + 1, msg))) : el("p", {class: "hint", text: "No questions in this visit prep."}),
    ...(rest.length ? [el("h5", {class: "sect", text: "Notes and things to mention"}), el("ul", {class: "prep-list"}, ...rest.map(i =>
      el("li", {class: "prep-item", "data-item": i.id}, el("span", {class: "prep-what", text: i.kind === "note" ? `Note: ${i.text}` : prepRefLine(i)}),
        ...present(PREP_REF[i.kind] && i.text ? el("span", {class: "prep-own", text: i.text}) : null),
        el("span", {class: "prep-who", text: i.private ? "Only me" : `Shared · ${i.by}`}))))] : []),
    ...PREP_AT.under(rest),
    ...present(carry.length && !next ? el("p", {class: "hint", text: PREP_NO_NEXT}) : null, btns.children.length ? btns : null,
      p.done && p.done_at ? el("p", {class: "hint prep-done", text: prepDoneLine(p)}) : null,
      editor ? null : el("p", {class: "hint", text: PREP_AFTER_VIEWER})),
    msg);
  for (const [iid, value] of typed) {
    const f = sect.querySelector(`form[data-prep-answer="${iid}"]`);
    if (f) { f.querySelector("textarea").value = value; drawerChangedNow(f); }   // (its words kept, a change not saved: drawer.js)
  }
  if (o.focus === "head") head();
  else if (o.focus) (sect.querySelector(o.focus) || sect.querySelector(".prep-match [tabindex]") || sect.querySelector("h4")).focus();   // (Change: the offers' line while they're read)
  if (o.say) sayIn(msg, o.say, !!o.bad);
  return msg;
}
/* for an owner or editor, Done with this prep / Not done yet */
function prepAfterButtons(sect, p, msg, paint) {
  if (PREP.view.role === "viewer") return [];
  return [el("button", {class: "btn needs-server", type: "button", "data-prep-done": "", text: p.done ? "Not done yet" : "Done with this prep",
    onclick: () => PREP_AT.guard(() => prepChange(sect, null, msg, "PUT", `/${p.id}`, {done: !p.done},
      {paint, focus: "[data-prep-done]", say: p.done ? "Marked not done." : "Marked done."}))})];
}
/* a question: its words and who sees it; Asked / Not asked where this person may tick it (else its state), and once
   asked its answer, a form of its own (else, read only, "Answer: …") */
function prepAfterItem(sect, p, i, n, msg) {
  const view = PREP.view, mayTick = i.private || view.role !== "viewer", me = `[data-item="${i.id}"]`, paint = x => prepAfterDraw(sect, p.id, x);
  const li = el("li", {class: "prep-item", "data-item": i.id}, el("span", {class: "prep-what", text: `${n}. ${i.text}`}),
    el("span", {class: "prep-who", text: i.private ? "Only me" : `Shared · ${i.by}`}));
  if (mayTick) {
    const radios = [["asked", "Asked"], ["not_asked", "Not asked"]].map(([v, text]) => {
      const r = el("input", {type: "radio", name: `prep-st-${p.id}-${i.id}`, value: v, "data-prep-state": v, checked: i.state === v || null});
      const reset = () => { for (const [x] of radios) x.checked = x.value === i.state; };
      r.onchange = () => PREP_AT.guard(async () => { if (!await prepTick(sect, p, i, v, msg) && r.isConnected) reset(); },   // (refused or unreachable: as saved, review M1)
        ran => { if (!ran) reset(); });   // (Keep editing: the tick as it was)
      return [r, text];
    });
    li.append(el("fieldset", {class: "prep-ticks"}, el("legend", {class: "vh", text: `Question ${n}`}), ...radios.map(([r, text]) => el("label", {}, r, text))));
  } else li.append(el("span", {class: "prep-own prep-state", text: PREP_STATE[i.state] || PREP_STATE.open}));
  if (i.state === "asked" && mayTick) {
    const back = `${me} [data-prep-answer] textarea`;
    const {form, text, msg: line} = prepForm("Answer (your words)", i.answer, "Save answer", () => prepAfterDraw(sect, p.id, {focus: back, keep: i.id}));
    form.dataset.prepAnswer = i.id;
    form.onsubmit = ev => {
      ev.preventDefault();
      form.sgSent = (async () => {
        const free = PREP_AT.busy(line);   // (a second press while it's on its way: sent once)
        if (!free) return null;
        try {
          return await prepChange(sect, null, line, "PUT", `/${p.id}/items/${i.id}`, {answer: text.value, was: i.rev},   // (#1563) refused when someone saved it since
            {form, again: () => prepAfterDraw(sect, p.id, {focus: back, keep: i.id}), paint, focus: back, say: "Answer saved.", keep: i.id});
        } finally { free(); }
      })();
      return form.sgSent;
    };
    li.append(form);
  } else if (i.state === "asked" && i.answer) li.append(el("span", {class: "prep-own", text: `Answer: ${i.answer}`}));
  if (i.state === "asked" && view.role !== "viewer") {   // (an owner's or editor's: a follow-up is seen by everyone on the profile)
    const f = i.followup != null ? fuById(i.followup) : null;
    li.append(f ? el("p", {class: "prep-fu", tabindex: -1, text: `Follow-up: ${f.text}${f.due ? ` by ${fmtD(dayTs(f.due))}` : ""}${f.done ? " · done" : ""}`})
      : el("div", {class: "btns"}, el("button", {class: "btn needs-server", type: "button", "data-prep-fu": "", "aria-label": `Make a follow-up from question ${n}`,
        text: "Make a follow-up", onclick: () => PREP_AT.guard(() => prepFollowup(p, i))})));
  }
  return li;
}
/* (§5.5) Make a follow-up: followups.js's form, its words the question's (yours to change), about the visit matched,
   else the appointment; sent to the item's own route (POST …/items/{iid}/followup), which keeps its id on the item;
   back to the after view, its line in place of the button */
function prepFollowup(p, i) {
  fuForm(null, null, {text: i.text, hint: i.private ? PREP_FU_PRIVATE : null,
    about: p.visit ? {id: p.visit.id, title: p.visit.title, t: p.visit.t} : {title: p.appt?.title || "Appointment", t: prepApptDay(p.appt)},
    path: `prep/${p.id}/items/${i.id}/followup`, back: () => prepAfterOpen(p.id, {focus: `[data-item="${i.id}"] [data-prep-fu]`}),
    done: j => { const {records, ...view} = j; prepKeep(++prepAsked, view, PROFILE.id);   // (its records put in place already: ownSend)
      prepAfterOpen(p.id, {focus: `[data-item="${i.id}"] .prep-fu`, say: "Follow-up made."}); }});
}
/* (§5.3) Carry: the not-asked questions this person may change copied to the next appointment's prep (made first where
   it has none, POST …/prep, as Add a question's form does); once, a second press while it's on its way none */
async function prepCarry(sect, p, carry, next, msg) {
  if (sect.dataset.carrying) return;
  const pid = PREP_AT.pid(), at = PREP_AT.now(), paint = x => prepAfterDraw(sect, p.id, x);
  sect.dataset.carrying = "1";
  try {
    let to = prepOf(PREP.view, prepIdent(next));
    if (!to) {
      const made = await prepChange(sect, null, msg, "POST", "", {appt_ident: prepIdent(next)}, {draw: false, paint, pid});
      if (!made) return;
      to = {id: made.id};
    }
    const j = await prepChange(sect, null, msg, "POST", `/${p.id}/carry`, {items: carry.map(i => i.id), to: String(to.id)}, {draw: false, paint, pid});
    if (j && PREP_AT.pid() === pid && at === PREP_AT.now() && sect.isConnected) prepAfterDraw(sect, p.id, {focus: "head", say: prepCarried(j.carried, next)});
  } finally { delete sect.dataset.carrying; }
}
const prepTick = (sect, p, i, v, msg) => prepChange(sect, null, msg, "PUT", `/${p.id}/items/${i.id}`, {state: v},
  {paint: x => prepAfterDraw(sect, p.id, x), focus: `[data-item="${i.id}"] [data-prep-state=${v}]`, say: v === "asked" ? "Marked asked." : "Marked not asked."});
/* the visit in the records it was: matched (everyone sees it; Change for an owner or editor), else for an owner or
   editor the visits offered (GET …/match, read once per opening), each with Match. Nothing is matched unasked */
function prepMatchPart(sect, p, editor, msg, o = {}) {
  const paint = x => prepAfterDraw(sect, p.id, x);
  const send = (body, focus, say) => () => PREP_AT.guard(() => prepChange(sect, null, msg, "PUT", `/${p.id}`, body, {paint, focus, say}));
  if (p.visit) return el("div", {class: "prep-match"}, el("span", {text: "Matched: " + prepMatchLine({title: p.visit.title, t: p.visit.t})}),
    ...present(editor ? el("button", {class: "btn needs-server", type: "button", "data-prep-unmatch": "", "aria-label": "Change the visit it's matched to",
      text: "Change", onclick: send({visit: null}, "[data-prep-match]", "No longer matched.")}) : null));
  if (!editor || p.status !== "past") return null;
  const line = el("p", {class: "hint", tabindex: -1, text: "Looking for the visit in the records…"}), box = el("div", {class: "prep-match"}, line);
  const pid = PREP_AT.pid();
  let ask = prepOffers.get(p.id);
  if (!ask) {
    ask = api(`profiles/${pid}/prep/${p.id}/match`).then(async r => {
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `Couldn't look for the visit (${r.status}).`);
      return Array.isArray(j.offers) ? j.offers : [];
    });
    prepOffers.set(p.id, ask);
    ask.catch(() => { if (prepOffers.get(p.id) === ask) prepOffers.delete(p.id); });   // (failed: read again when drawn again)
  }
  ask.then(list => {
    if (!box.isConnected || PREP_AT.pid() !== pid) return;
    const wait = document.activeElement === line;   // (Change pressed: focus on the line till the offers are drawn)
    line.textContent = list.length ? "Which visit in the records was it? It's matched only when you say." : "No visit in the records on that day matches it yet.";
    box.append(...list.map(v => { const t = prepMatchLine(v);
      return el("div", {class: "prep-offer"}, el("span", {text: t}), el("button", {class: "btn needs-server", type: "button", "data-prep-match": v.id,
        "aria-label": "Match: " + t, text: "Match", onclick: () => PREP_AT.guard(async () => {
          // (review M2) refused (the visit gone from the records since): the offers read again as it's drawn
          const drop = x => { if (x.bad) prepOffers.delete(p.id); prepAfterDraw(sect, p.id, x); };
          if (!await prepChange(sect, null, msg, "PUT", `/${p.id}`, {visit: {id: v.id}}, {paint: drop, focus: "[data-prep-unmatch]", say: "Matched."})) prepOffers.delete(p.id);
        })})); }));
    if (wait) (box.querySelector("[data-prep-match]") || line).focus();
  }, err => { if (box.isConnected) sayIn(line, err instanceof TypeError ? "Couldn't reach the server: " + err.message : err.message, true); });
  return box;
}
/* (§5.5) in a visit's drawer (drawer.js openEvent): the visit prep matched to it, a line that opens its after view;
   from the prep kept for the profile shown (Up next's read, each change's reply), else read light as the drawer opens
   (GET …/prep?results=0: the records never read, review I2), drawn if the drawer still shows it; offline, none */
function prepVisitPart(e) {
  const box = el("div", {class: "btns prep-visit"}), at = drawerNow(), pid = PREP_AT.pid();
  const draw = view => box.replaceChildren(...prepVisitOf(view, {id: e.id, title: e.title, day: isoDay(e.ts)}).map(p => goBtn(prepVisitLine(p), () => prepAfterOpen(p.id))));
  if (PREP?.pid === pid && pid != null) { draw(PREP.view); return box; }
  if (typeof OFFLINE !== "undefined" && OFFLINE.on) return box;
  prepRead(true).then(view => { if (at === drawerNow() && box.isConnected) draw(view); }, () => {});
  return box;
}

/* ---- an appointment no longer in the records (visit-prep 7b, §5.5): its view in the drawer, from Up next's row. What
   its prep holds, read only; Move to another appointment (PUT …/prep/{id} {appt_ident}: one to come with no prep of its
   own), Keep as it is (nothing sent: the drawer closes, the row stays till its day) and Remove (DELETE …/prep/{id},
   asked first); moving and removing an owner's or editor's, as the server has them. Read anew, whole, as it opens (GET
   …/prep: a result's reference as the kept records have it, never put together; Up next's light read has none) */
function prepMissingOpen(id, o = {}) {
  if (drawerHeld(prepMissingOpen, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  state.selEv = null;
  const was = PREP?.pid === PROFILE?.id ? PREP.view.preps?.find(x => x.id === id) : null, a = was?.appt || {};
  const body = drawerHead("visit", a.title || "Appointment", prepApptDay(a) ? `Not in the records · ${upWhen(a)}` : "Not in the records");
  const sect = el("section", {class: "prep prep-missing", "data-state": "loading"}, drawerSect(PREP_MISSING), drawerSkeleton()), at = drawerNow();
  body.append(...present(drawerFacts([["With", a.who], ["Where", a.where]], "facts")), sect);
  showDrawer();
  prepRead().then(() => { if (at === drawerNow() && sect.isConnected) prepMissingDraw(sect, id, o); }, err => {
    if (at !== drawerNow() || !sect.isConnected) return;
    const msg = el("p", {class: "hint prep-msg", role: "status"});
    sect.replaceChildren(drawerSect(PREP_MISSING), msg); sect.dataset.state = "failed";
    sayIn(msg, err instanceof TypeError ? "Couldn't reach the server: " + err.message : err.message, true);
  });
}
/* the missing view from PREP.view; o.focus: a selector in it ("head": its heading); o.say, o.bad: said on its line.
   Gone, or no longer missing (back in the records, or its day passed): its heading and why, nothing to choose */
function prepMissingDraw(sect, id, o = {}) {
  const view = PREP.view, p = view.preps?.find(x => x.id === id), editor = view.role !== "viewer";
  const msg = el("p", {class: "hint prep-msg", role: "status"}), head = () => { const h = sect.querySelector("h4"); h.tabIndex = -1; h.focus(); };
  sect.dataset.state = "ready";
  if (!p || p.status !== "missing") {
    sect.replaceChildren(drawerSect("Visit prep"), msg);
    head(); sayIn(msg, o.say || (p ? PREP_NOT_MISSING : PREP_GONE), !p || !!o.bad);
    return msg;
  }
  let n = 0;
  const items = p.items || [], rows = items.map(i => el("li", {class: "prep-item", "data-item": i.id},
    el("span", {class: "prep-what", text: i.kind === "question" ? `${++n}. ${i.text}` : i.kind === "note" ? `Note: ${i.text}` : prepRefLine(i)}),
    ...present(PREP_REF[i.kind] && i.text ? el("span", {class: "prep-own", text: i.text}) : null),
    el("span", {class: "prep-who", text: i.private ? "Only me" : `Shared · ${i.by}`})));
  const btns = el("div", {class: "btns prep-adds"},
    el("button", {class: "btn", type: "button", "data-prep-keep": "", text: "Keep as it is",
      onclick: () => { if (!sect.dataset.moving) closeDrawer({after: shut => { if (shut) announce("Kept as it is."); }}); }}),   // (held while a move or removal is on its way: its outcome said)   // (owner, 2026-12-18: nothing sent, the row stays till its day)
    ...present(editor ? el("button", {class: "btn danger needs-server", type: "button", "data-prep-drop": "", text: "Remove",
      onclick: () => PREP_AT.guard(() => prepDrop(sect, p, msg))}) : null));
  sect.replaceChildren(drawerSect(PREP_MISSING, prepCounts(items) || null), el("p", {class: "hint", text: PREP_MISSING_WHY}),
    ...present(rows.length ? el("ul", {class: "prep-list"}, ...rows) : null), ...PREP_AT.under(items),
    ...present(editor ? prepMovePart(sect, p, msg) : null), btns,
    ...present(editor ? null : el("p", {class: "hint", text: PREP_MISSING_VIEWER})), msg);
  if (o.focus === "head") head();
  else if (o.focus) { const x = sect.querySelector(o.focus); if (x) x.focus(); else head(); }
  if (o.say) sayIn(msg, o.say, !!o.bad);
  return msg;
}
/* one send at a time (as slices 4-7): Move, Keep as it is and Remove held while a move or removal is on its way
   (aria-disabled, focus kept on them; each press then does nothing), so its outcome is always drawn and said */
function prepHold(sect, on) {
  if (on) sect.dataset.moving = "1"; else delete sect.dataset.moving;
  for (const b of sect.querySelectorAll("[data-prep-move], [data-prep-keep], [data-prep-drop]")) on ? b.setAttribute("aria-disabled", "true") : b.removeAttribute("aria-disabled");
}
/* Move to another appointment: a select of those to come with no visit prep of their own (prepMoveTo; outside any
   form: choosing isn't typing, the drawer's guard counts none), its Move button; with none, why */
function prepMovePart(sect, p, msg) {
  const up = upFrom(zToday()), to = prepMoveTo(PREP.view, up), id = `prep-move-${uidNext()}`;
  if (!to.length) return el("p", {class: "hint", text: up.length ? PREP_ALL_HAVE : PREP_NO_MOVE});
  const sel = el("select", {id, "data-prep-move-to": ""}, el("option", {value: "", text: "Choose an appointment"}),
    ...to.map(u => el("option", {value: prepIdent(u), text: prepMoveOption(u)})));
  return el("div", {class: "prep-move"}, el("label", {for: id, text: "Move to another appointment"}), sel,
    el("button", {class: "btn needs-server", type: "button", "data-prep-move": "", text: "Move", onclick: () => PREP_AT.guard(() => prepMove(sect, p, sel, msg))}));
}
/* PUT …/prep/{id} {appt_ident}: once, a second press while it's on its way none; then that appointment's own drawer,
   its Prepare section holding what was moved. Refused: said on the line (SAME_APPT), or, gone (404), drawn again */
async function prepMove(sect, p, sel, msg) {
  if (!sel.value) { sayIn(msg, "Choose an appointment first.", true); sel.focus(); return; }
  if (sect.dataset.moving) return;
  const pid = PREP_AT.pid(), at = PREP_AT.now(), ident = sel.value, paint = x => prepMissingDraw(sect, p.id, x);
  prepHold(sect, true);
  try {
    const j = await prepChange(sect, null, msg, "PUT", `/${p.id}`, {appt_ident: ident}, {draw: false, paint, pid, reread: "[data-prep-move-to]"});
    if (!j || PREP_AT.pid() !== pid || at !== PREP_AT.now() || !sect.isConnected) return;
    const u = upFrom(zToday()).find(x => prepIdent(x) === ident);
    if (u) { openUpcoming(u); announce(prepMoved(u)); }
    else paint({focus: "head", say: prepMoved(j.preps?.find(x => x.id === p.id)?.appt || {})});   // (the page's records changed meanwhile)
  } finally { prepHold(sect, false); }
}
/* DELETE …/prep/{id}, asked first (no Undo: a prep can't be put back, owner 2026-12-18); the drawer closed once it's
   gone. Opened from its row, focus goes to the row now in its place in Up next (else Prepare a visit summary), scrolled
   into sight: its own row is gone, and a page laid out again as the drawer undocks would otherwise send it to whatever
   is in sight elsewhere */
async function prepDrop(sect, p, msg) {
  if (sect.dataset.moving) return;
  if (!await ask({title: "Remove this visit prep?", message: PREP_DROP_SAYS, action: "Remove", danger: true})) return;
  const pid = PREP_AT.pid(), at = PREP_AT.now(), paint = x => prepMissingDraw(sect, p.id, x);
  if (sect.dataset.moving || !sect.isConnected) return;   // (pressed twice, both asked: sent once)
  const from = drawerBack(), rows = () => [...document.querySelectorAll("#ovUpcoming > .up-row, #ovUpEmpty > .up-row")];
  const place = from?.matches?.(`.up-missing[data-missing="${p.id}"]`) ? rows().indexOf(from) : -1;
  prepHold(sect, true);
  try {
    const j = await prepChange(sect, null, msg, "DELETE", `/${p.id}`, null, {draw: false, paint, pid});
    if (!j || PREP_AT.pid() !== pid || at !== PREP_AT.now() || !sect.isConnected) return;
    closeDrawer({force: true});   // (nothing typed in it: the view has no form)
    if (place >= 0 && !document.activeElement?.closest?.("#ovUpcoming, #ovUpEmpty")) {
      const r = rows();
      const x = r[Math.min(place, r.length - 1)] || document.querySelector("#ovUpcoming > a.btn, #ovUpEmpty > a.btn");
      if (x) { x.focus({preventScroll: true}); x.scrollIntoView({block: "center"}); }   // (drawer.js's rule: focus only where it's seen, so shown)
    }
    announce("Visit prep removed.");
  } finally { prepHold(sect, false); }
}
