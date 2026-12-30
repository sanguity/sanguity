/* Sanguity · follow-ups from a visit (#1138; server/followups.py): the person's own list of things to do ("book the
   MRI", "repeat bloodwork in 3 months"), each with an optional date, the record it's about and done or not. DATA.followups
   lists them ({id, text, due, said, from, about: {id, title, t}, show, done, by...}). Its words say what was noted, never
   what's due: "You noted: repeat bloodwork by Jun 3", and a date that's gone by "date passed". Open ones are a card on
   the Overview (fuCard), done ones under its Done (n), and in the drawer of the record each is about (fuDrawerPart) and
   the palette (palette.js, #1201); owners and editors add one there
   or from Add → Follow-up (#add-followup), and in its own drawer mark it done, change or remove it. Every change's reply
   carries the records whole, put in place (ownSend). Plain script, loaded by index.html after overview.js; all files
   share one global scope. */
"use strict";
const FU_MAX = 300;
const fuAll = () => DATA && Array.isArray(DATA.followups) ? DATA.followups : [];
const fuDue = f => f.due ? (f.due < zToday() ? "date passed" : inDays(f.due)) : "";
const lowFirst = t => /^\p{Lu}\p{Ll}/u.test(t) ? t[0].toLowerCase() + t.slice(1) : t;
/* "You noted: repeat bloodwork by Jun 3" */
const fuSaid = f => `You noted: ${lowFirst(f.text)}${f.due ? " by " + fmtD(dayTs(f.due)) : ""}`;
/* the record it's about, if it's still here: by its id where that's the same day's, else by its title and day */
function fuEvent(f) {
  const a = f.about; if (!a) return null;
  const e = a.id != null && byId.get(a.id);
  if (e && (!a.t || isoDay(e.ts) === a.t)) return e;
  return EV.find(x => x.title === a.title && a.t && isoDay(x.ts) === a.t) || null;
}
/* a change sent to profiles/<id>/<path>; its reply's records put in place -> the reply, or null (said in msg, or
   announced). For follow-ups, records requests (requests.js) and appeals of claims (appeals.js). again: a form's, to draw
   it again once refused as changed since (staleSaid, #1563); fail: what's said where the server says nothing, before its
   status (#1673: "Couldn't save the appeal"); refused(j): handed a refusal's answer, for its code and field */
async function ownSend(method, path, body, msg, again = null, fail = "Couldn't save it", refused = null) {
  const say = (t, bad) => msg ? sayIn(msg, t, bad) : announce(t);
  const free = drawerBusy(msg);
  if (!free) return null;   // (its form's save on its way already: not sent twice, drawer.js)
  if (msg) sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/${path}`, {method, body: body ? JSON.stringify(body) : undefined}); j = await r.json().catch(() => ({})); }
  catch (err) { free(); say(noServer(msg), true); return null; }
  if (!r.ok) {
    free();
    const said = typeof j.detail === "string" ? j.detail : `${fail} (${r.status}).`;
    if (r.status === 409 && msg && again) staleSaid(msg, said, again); else say(said, true);
    refused?.(j);
    return null;
  }
  if (!j.records) { location.reload(); return j; }   // (its form left busy: the page again)
  try {
    if (!DATA) await recordsFirst(j.records);   // a profile with nothing imported: its first records
    else storeRecords(j.records);
  } finally { free(); }   // (#1584) its form busy till they're drawn: a second press while they were saved a second
  return j;
}
/* (#1563) a form's save refused because someone saved the item since this page read it (409, said in msg): Load it
   again reads the records again and draws the form again from them (again()), what was typed given up, as it says */
function staleSaid(msg, said, again) {
  sayIn(msg, [said + " What you typed here isn't kept when you do. ", el("button", {class: "btn", type: "button", text: "Load it again", onclick: async () => {
    let r;
    try { r = await api(`profiles/${PROFILE.id}/data`); } catch (err) { sayIn(msg, noServer(msg), true); return; }
    if (!r.ok) { sayIn(msg, `Couldn't load it again (${r.status}).`, true); return; }
    await recordsAgain(r.status === 204 ? noRecords() : await r.json());
    drawerForget(msg);   // (drawn over by its own button: not asked)
    again();
  }})], true);
}
const fuById = id => fuAll().find(f => f.id === id);
const fuOrder = (a, b) => (a.due || "9999").localeCompare(b.due || "9999") || a.id - b.id;
/* a follow-up as a row: its words, its date and how far off ("in 3 weeks", "date passed"), or the day it was marked
   done, and what it's about */
function fuRow(f) {
  const when = f.done ? (f.done_at ? `done ${fmtD(f.done_at * 1000)}` : "done") : f.due ? `by ${fmtD(dayTs(f.due))} · ${fuDue(f)}` : "";
  return el("div", {class: "ov-row", "data-fu": f.id, ...pressable(ev => openFrom(ev.currentTarget, () => openFollowup(f.id)))},
    el("span", {class: "n", text: f.text}), when ? el("span", {class: "r"}, ...keepDates(when)) : null,
    f.about ? el("span", {class: "s", text: `From ${f.about.title}${f.about.t ? " · " + fmtD(dayTs(f.about.t)) : ""}`}) : null);
}

/* the Overview's card (in Today): the open follow-ups, the soonest first, and the open records requests (requests.js)
   one line each; then under Done (n) the follow-ups marked done, the latest first, and the requests received or
   closed (#1201: once done, one with no record, or a request received, could never be opened again: read, changed,
   reopened or removed); nothing when there are none at all */
let fuDoneOpen = false;   // Done (n) open, kept as the card's drawn again
function fuCard() {
  const open = fuAll().filter(f => !f.done).sort(fuOrder), reqs = typeof rqCardRows === "function" ? rqCardRows() : [];
  const done = fuAll().filter(f => f.done).sort((a, b) => (b.done_at || 0) - (a.done_at || 0) || b.id - a.id), past = typeof rqDoneRows === "function" ? rqDoneRows() : [];
  if (!open.length && !reqs.length && !done.length && !past.length) return null;
  const FEW = 4, card = el("div", {class: "card", id: "ovFollowups"}, el("h2", {text: "Follow-ups"}),
    el("p", {class: "hint", text: reqs.length || past.length ? "What you noted to do, and records you asked for" : "What you noted to do"}));
  card.append(...open.slice(0, FEW).map(fuRow), ...reqs);
  // the rest, reachable too (#1201: "2 more noted" was words only)
  if (open.length > FEW) card.append(el("details", {class: "mt-2"}, el("summary", {text: `${open.length - FEW} more noted`}), ...open.slice(FEW).map(fuRow)));
  if (done.length || past.length) card.append(el("details", {class: "mt-2 fu-done", open: fuDoneOpen || null, ontoggle: ev => { fuDoneOpen = ev.target.open; }},
    el("summary", {text: `Done (${done.length + past.length})`}), ...done.map(fuRow), ...past));
  if (canEdit()) card.append(el("button", {class: "btn mt-3 needs-server", type: "button", text: "Add a follow-up", onclick: () => fuForm(null)}));
  return card;
}

/* in a record's drawer (drawer.js openEvent): the follow-ups noted about it under their heading, and Add a follow-up
   for owners and editors, on the drawer's row of actions when it's given (acts, #1296), else on a row of its own */
function fuDrawerPart(e, acts = null) {
  const mine = fuAll().filter(f => fuEvent(f) === e).sort(fuOrder);
  const out = mine.length ? [el("h4", {class: "sect", text: "Follow-ups"}), el("div", {}, ...mine.map(fuRow))] : [];
  const add = canEdit() ? el("button", {class: "btn needs-server", type: "button", "data-tip": "Something you were told to do, with a date if you like",
    onclick: () => fuForm(null, e)}, "Add a follow-up", acts ? icon("arrow-right") : null) : null;
  if (add && acts) acts.append(add);
  else if (add) out.push(el("div", {class: "btns"}, add));
  return out;
}

/* (#1194) Show its words / who it went to: in the calendar feeds of the people who ticked it alone (show_for, one each),
   never another member's. Each person's box is their own; a save sends only the saver's own choice (none: kept as it
   was), and an owner may end the others'. For follow-ups and records requests (requests.js) */
const wordsMine = x => !!x?.show_for?.some(p => p.id === ME?.user?.id);
const wordsOthers = x => (x?.show_for || []).filter(p => p.id !== ME?.user?.id).map(p => p.name);
const wordsNames = ns => ns.length < 2 ? ns.join("") : `${ns.slice(0, -1).join(", ")} and ${ns.at(-1)}`;
const wordsFeed = (x, words, generic) => {
  const mine = wordsMine(x), others = wordsOthers(x);
  return (mine ? `As “${words}” in your feed if it's set to Full` : `As “${generic}”${others.length ? " in yours" : ""}`) +
    (others.length ? `; its words in ${wordsNames(others)}'s, who chose them` : mine ? `; “${generic}” in other people's` : "");
};
function wordsBox(x, id, label, generic) {   // -> [what a save sends of it, its row, its hint, the owner's box for the others'?]
  const others = wordsOthers(x);
  const box = el("input", {type: "checkbox", id, checked: wordsMine(x) || null});
  const keep = others.length && PROFILE?.role === "owner" ? el("input", {type: "checkbox", id: id + "-others", checked: true}) : null;
  return [() => ({show: box.checked, ...(keep ? {show_others: keep.checked} : {})}),
    el("div", {class: "btns"}, el("label", {class: "toggle"}, box, label)),
    el("p", {class: "hint", text: `Calendar apps keep the feed on their servers, so unless you tick this, it says only “${generic}” there. Ticked, it shows in your own feed alone, and only while that's set to Full; never in other people's.` +
      (others.length ? ` ${wordsNames(others)} chose to show it in their own feed${keep ? "" : "; only they or an owner can change that"}.` : "")}),
    keep && el("div", {class: "btns"}, el("label", {class: "toggle"}, keep, `Keep showing it in ${wordsNames(others)}'s feed, as they chose`))];
}

/* a follow-up's own drawer */
function openFollowup(id) {
  if (drawerHeld(openFollowup, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const f = fuById(id);
  if (!f) return closeDrawer();
  state.selEv = null;
  const body = drawerHead("visit", f.text, f.done ? "Follow-up · done" : "Follow-up");
  drawerStill = () => !!fuById(id);   // removed (or its import undone): closed (app.js, #517)
  const e = fuEvent(f);
  body.append(el("p", {text: fuSaid(f) + (f.said ? ` (${f.said} from ${fmtD(dayTs(f.from))})` : "") + "."}),
    ...present(drawerFacts([["Date", f.due ? `${fmtD(dayTs(f.due))} · ${fuDue(f)}` : "None given"],
      ["About", f.about ? `${f.about.title}${f.about.t ? " · " + fmtD(dayTs(f.about.t)) : ""}` : ""],
      ["Done", f.done ? (f.done_at ? fmtD(f.done_at * 1000) : "Yes") : "Not yet"],
      ["In the calendar feed", !f.due ? "Not listed: it has no date" : f.done ? "Not listed: it's done" : wordsFeed(f, f.text, "Sanguity follow-up")],
      ["Added by", f.by || ""]], "facts")),
    el("div", {class: "btns"}, e ? goBtn("Open the record", () => openEvent(e)) : null,
      canEdit() ? el("button", {class: "btn needs-server", type: "button", text: f.done ? "Mark not done" : "Mark done", onclick: async () => {
        const at = drawerNow();
        const j = await ownSend("PATCH", `followups/${f.id}`, {done: !f.done});   // (#1563) done alone: no one's words put back; (#1194) no show
        if (j) { if (drawerSaved(null, at)) openFollowup(f.id); announce(f.done ? "Marked not done." : "Marked done."); }   // (drawn again only if the drawer still shows it: drawer.js drawerSaved)
      }}) : null,
      canEdit() ? el("button", {class: "btn needs-server", type: "button", text: "Edit", onclick: () => fuForm(f)}) : null,
      canEdit() ? el("button", {class: "btn needs-server", type: "button", text: "Remove", onclick: () => fuRemove(f)}) : null),
    // (documents 3b, #1766) the documents linked to it, with Attach a document (doc-links.js)
    ...(recDocsPart({type: "followup", id: f.id}, {day: f.due || f.about?.t || "", again: () => fuById(id) && openFollowup(id)})?.part || []),
    el("p", {class: "hint", text: "Your own note of what you were told, kept with the records. Sanguity doesn't decide what's due."}));
  showDrawer();
}
async function fuRemove(f) {
  const j = await ownSend("DELETE", `followups/${f.id}`);
  if (!j) return;
  closeDrawer();
  const t = toast(`Removed the follow-up “${f.text}”.`, {action: "Undo", onAction: async () => {
    const back = await ownSend("POST", "followups", {...j.removed, show: wordsMine(j.removed), links: j.links || []});   // (#1194) only one's own choice; (#1897) its documents linked again
    if (back) { openFollowup(back.id); announce("The follow-up is back."); }
  }});
  requestAnimationFrame(() => { if (t.node?.isConnected) t.node.querySelector(".sg-toast-acts button")?.focus(); });
}

/* the add / change form, in the drawer. f: the follow-up (null: a new one); e: the record it's about (a new one's);
   (#1668, visit-prep 7) or o, from a visit prep's question: {text: its words, about, path: its own route, hint: said
   under the words (or null), back(): Cancel's, done(reply): once saved}, sent to its route, back to the after view */
function fuForm(f, e = null, o = null) {
  if (drawerHeld(fuForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const about = f ? f.about : e ? {id: e.id, title: e.title, t: isoDay(e.ts)} : o?.about || null, from = about?.t || zToday();
  const body = drawerHead("visit", f ? "Change the follow-up" : "Add a follow-up", about ? `About ${about.title} · ${fmtD(dayTs(about.t || from))}` : "Your own note");
  if (f) drawerStill = () => !!fuById(f.id);
  const uid = uidNext(), id = k => `fu-${k}-${uid}`, msg = el("p", {class: "hint edit-msg", role: "status"});
  const row = (label, input) => el("div", {class: "jfield"}, el("label", {for: input.id, text: label}), input);
  const text = el("input", {type: "text", id: id("text"), maxlength: FU_MAX, autocomplete: "off", required: true, placeholder: "Book the MRI"});
  text.value = f ? f.text : o?.text || "";
  const when = el("select", {id: id("when")}, el("option", {value: "", text: "No date"}), el("option", {value: "on", text: "On a date"}),
    el("option", {value: "in", text: about ? "A time after the visit" : "A time from today"}));
  const due = el("input", {type: "date", id: id("due")}), n = el("input", {type: "number", id: id("n"), min: 1, max: 600, step: 1, inputmode: "numeric"});
  const unit = el("select", {id: id("unit")}, ...[["weeks", "Weeks"], ["months", "Months"], ["days", "Days"]].map(([v, t]) => el("option", {value: v, text: t})));
  const m = f?.said && /^in (\d+) (day|week|month)/.exec(f.said);
  when.value = m ? "in" : f?.due ? "on" : "";
  due.value = f?.due || ""; n.value = m ? m[1] : "3"; unit.value = m ? m[2] + "s" : "months";
  const onBox = row("Date", due), inBox = el("div", {class: "jwhen"}, row("How many", n), row("Of", unit));
  const shown = () => { onBox.hidden = when.value !== "on"; inBox.hidden = when.value !== "in"; };
  when.onchange = shown; shown();
  const [shows, ...showRows] = wordsBox(f, id("show"), "Show its words in my own calendar feed, if set to Full", "Sanguity follow-up");
  const hint = o?.hint ? el("p", {class: "hint", id: id("hint"), text: o.hint}) : null;   // (review M6: said with the field)
  if (hint) text.setAttribute("aria-describedby", hint.id);
  const form = el("form", {class: "jform", novalidate: true}, row("What to do", text), ...present(hint),
    row("When", when), onBox, inBox, ...showRows,
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: f ? "Save" : "Add follow-up"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); f ? openFollowup(f.id) : e ? openEvent(e) : o ? o.back() : closeDrawer(); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  const refused = fieldBad(msg);   // (util-app.js: said under the field, which is marked)
  form.onsubmit = async ev => {
    ev.preventDefault();
    refused.clear();
    const bad = refused.at;
    if (!text.value.trim()) return bad("Say what the follow-up is.", text);
    const out = {text: text.value.trim(), about, ...shows(), done: f ? f.done : false};
    if (when.value === "on") { if (!due.value) return bad("Give the date.", due); out.due = due.value; }
    if (when.value === "in") {
      const k = +n.value;
      if (!Number.isInteger(k) || k < 1 || k > 600) return bad("Give a whole number from 1 to 600.", n);
      if (m && k === +m[1] && unit.value === m[2] + "s") Object.assign(out, {due: f.due, said: f.said, from: f.from});   // as it was
      else Object.assign(out, {in_n: k, in_unit: unit.value, from});
    }
    if (f) out.was = f.rev;   // (#1563) refused when someone saved it since
    const at = drawerNow(), j = await ownSend(f ? "PUT" : "POST", f ? `followups/${f.id}` : o ? o.path : "followups", out, msg,
      f && (() => fuById(f.id) ? fuForm(fuById(f.id)) : closeDrawer()));
    if (!j) return;
    if (o) { if (drawerSaved(form, at)) o.done(j); return; }   // (a visit prep's: back to its after view, which says so)
    if (drawerSaved(form, at)) openFollowup(j.id);   // saved: drawn again only if the drawer still shows it (drawer.js drawerSaved)
    announce(f ? "Saved." : "Follow-up added.");
  };
  body.append(form);
  showDrawer();
  text.focus({preventScroll: true});
}
/* Add → Follow-up (nav.js #add-followup), on this page or arriving from another: the form, the address the tab's again */
function fuAddResume() {
  if (location.hash !== "#add-followup") return;
  history.replaceState(history.state, "", location.pathname + location.search + (DATA ? tabHash() : ""));
  if (canEdit()) fuForm(null);
}
