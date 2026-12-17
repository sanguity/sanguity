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
/* an item's ⋯ (util.js rowMenu: SgNav.menu, the keyboard's arrows and Escape), named for it ("Question 2: more") */
function prepMenu(sect, u, p, items, i, msg) {
  const at = items.indexOf(i), editor = PREP.view.role !== "viewer", me = `[data-item="${i.id}"] [data-act=prep-more]`;
  const put = (body, say) => () => prepChange(sect, u, msg, "PUT", `/${p.id}/items/${i.id}`, body, {focus: me, say});
  return rowMenu(prepMoreLabel(items, i), [
    {text: "Edit", run: () => drawerGuard(() => prepEditForm(sect, u, i))},
    at > 0 && {text: "Move up", run: put({position: i.position - 1}, "Moved up.")},
    at < items.length - 1 && {text: "Move down", run: put({position: i.position + 1}, "Moved down.")},
    i.private && editor && {text: "Make it shared", run: put({private: false}, "Now shared with everyone who can see this profile.")},
    !i.private && i.mine && {text: "Make it only mine", run: put({private: true}, "Now only yours.")},
    {text: "Remove", danger: true, run: () => prepRemove(sect, u, p, items, i, msg)},
  ].filter(Boolean), "prep-more", "prep-more");   // (a null would be rowMenu's line between two)
}

/* ---- changes: one at a time; the reply put in PREP and Up next. -> the reply, {refused, said}, or null (unreachable: said in msg) */
async function prepSend(method, path, body, msg) {
  if (prepBusy) return null;
  prepBusy = true;
  sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/prep${path}`, {method, body: body ? JSON.stringify(body) : undefined}); j = await r.json().catch(() => ({})); }
  catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return null; }
  finally { prepBusy = false; }
  if (!r.ok) return {refused: r.status, said: typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`};
  PREP = {pid: PROFILE.id, view: j};
  prepMarks();
  return j;
}
/* a change from the section, drawn again where the drawer still shows it (o: prepDraw's focus and words; o.focus a
   function of the reply too). Refused: by its field (msg), or, for an item gone since this page read it (404: removed
   by someone, or on another page), the section read again and drawn with the server's words; a page older than the item
   (409, #1563) says so with Load it again (o.again). o.form: the form it's sent from; o.draw false: nothing drawn. */
async function prepChange(sect, u, msg, method, path, body, o = {}) {
  const at = drawerNow(), j = await prepSend(method, path, body, msg), here = () => at === drawerNow() && sect.isConnected;
  if (!j) return null;
  if (j.refused === 404) {
    await prepRead().catch(() => null);
    if (here()) { if (o.form) drawerForget(o.form);   // (gone: nothing left to save it to)
      prepDraw(sect, u, {say: j.said, bad: true}); }
    return null;
  }
  if (j.refused === 409 && o.again) { prepStale(msg, j.said, o.again); return null; }
  if (j.refused) { sayIn(msg, j.said, true); return null; }
  if (o.draw === false) return j;
  if (o.form ? drawerSaved(o.form, at) && sect.isConnected : here())
    prepDraw(sect, u, {...o, focus: typeof o.focus === "function" ? o.focus(j) : o.focus});
  return j;
}
/* (#1563) refused as changed since: Load it again reads the prep again and draws the form again from it */
function prepStale(msg, said, again) {
  sayIn(msg, [said + " What you typed here isn't kept when you do. ", el("button", {class: "btn", type: "button", text: "Load it again", onclick: async () => {
    try { await prepRead(); } catch (err) { sayIn(msg, err.message, true); return; }
    drawerForget(msg);   // (drawn over by its own button: not asked)
    again();
  }})], true);
}
/* a form for an item's words: its label, a textarea said with its own message line, extra (the Only me tick) */
function prepForm(label, value, submit, cancel, extra = []) {
  const uid = uidNext(), msg = el("p", {class: "hint edit-msg", id: `prep-msg-${uid}`, role: "status"});
  const text = el("textarea", {id: `prep-text-${uid}`, rows: 3, maxlength: PREP_TEXT_MAX, "aria-describedby": msg.id});
  text.value = value;
  const form = el("form", {class: "jform prep-form", novalidate: true}, el("div", {class: "jfield"}, el("label", {for: text.id, text: label}), text), ...extra,
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: submit}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); cancel(); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  return {form, text, msg};
}
function prepAddForm(sect, u, kind) {
  prepDraw(sect, u);   // (another form there given up: asked first, drawerGuard)
  const view = PREP.view, q = kind === "question", id = uidNext();
  const only = view.role === "viewer" ? null : el("input", {type: "checkbox", id: `prep-only-${id}`, "data-prep-only": "", checked: view.only_me || null,
    "aria-describedby": `prep-onlyh-${id}`});
  const {form, text, msg} = prepForm(q ? "Question" : "Note", "", q ? "Add question" : "Add note",
    () => prepDraw(sect, u, {focus: `[data-prep-add=${kind}]`}),
    only ? [el("div", {class: "btns"}, el("label", {class: "toggle"}, only, "Only me")), el("p", {class: "hint", id: `prep-onlyh-${id}`, text: PREP_ONLY})] : []);
  form.onsubmit = async ev => {
    ev.preventDefault();
    if (!text.value.trim()) { sayIn(msg, q ? "Write the question first." : "Write the note first.", true); text.focus(); return; }   // (visitprep._text's words)
    let p = prepOf(PREP.view, prepIdent(u));
    if (!p) {   // its prep made first (once: a second ask is the same one)
      const made = await prepChange(sect, u, msg, "POST", "", {appt_ident: prepIdent(u)}, {draw: false});
      if (!made) return;
      p = {id: made.id};
    }
    const j = await prepChange(sect, u, msg, "POST", `/${p.id}/items`, {kind, text: text.value, private: only ? only.checked : true},
      {form, focus: `[data-prep-add=${kind}]`, say: q ? "Question added." : "Note added."});
    if (!j && form.isConnected) text.focus();
  };
  sect.querySelector(".prep-adds").replaceWith(form);
  text.focus();
}
function prepEditForm(sect, u, i) {
  prepDraw(sect, u);   // (another form there given up: asked first, drawerGuard)
  const li = sect.querySelector(`[data-item="${i.id}"]`), p = prepOf(PREP.view, prepIdent(u));
  if (!li || !p) return;
  const me = `[data-item="${i.id}"] [data-act=prep-more]`;
  const again = () => { const x = prepOf(PREP.view, prepIdent(u))?.items.find(y => y.id === i.id); if (x) prepEditForm(sect, u, x); else prepDraw(sect, u); };
  const {form, text, msg} = prepForm(i.kind === "question" ? "Question" : i.kind === "note" ? "Note" : "Your words about it", i.text, "Save",
    () => prepDraw(sect, u, {focus: me}));
  form.onsubmit = async ev => {
    ev.preventDefault();
    await prepChange(sect, u, msg, "PUT", `/${p.id}/items/${i.id}`, {text: text.value, was: i.rev},   // (#1563) refused when someone saved it since
      {form, again, focus: me, say: "Saved."});
  };
  li.replaceChildren(form);
  text.focus();
}
async function prepRemove(sect, u, p, items, i, msg) {
  const k = items.indexOf(i), near = items[k + 1] || items[k - 1], what = (PREP_KIND[i.kind] || "item").toLowerCase();
  const j = await prepChange(sect, u, msg, "DELETE", `/${p.id}/items/${i.id}`, null,
    {focus: near ? `[data-item="${near.id}"] [data-act=prep-more]` : "[data-prep-add=question]"});
  if (!j) return;
  const t = toast(`Removed the ${what}${i.text ? ` “${i.text}”` : ""}.`, {action: "Undo", onAction: async () => {
    const line = sect.isConnected ? sect.querySelector(".prep-msg") : null;
    const back = await prepChange(sect, u, line || el("p"), "POST", `/${p.id}/items`, j.removed,
      {focus: r => `[data-item="${r.id}"] [data-act=prep-more]`, say: "It's back."});
    if (back && !sect.isConnected) announce("It's back.");
  }});
  requestAnimationFrame(() => { if (t.node?.isConnected && !sect.isConnected) t.node.querySelector(".sg-toast-acts button")?.focus(); });
}
