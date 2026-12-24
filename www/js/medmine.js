/* Sanguity · your own medications, and your changes to those from the records (#1092, #1093; server/medications.py,
   #1091). A medication of DATA.medications may carry "own" (an entry of your own: {id, key, its fields, by, at}) or
   "change" (your changes over one from the records: {id, the fields changed, by, at, changed_by}) with "listed" (what
   the records say: the fields, and their spans as they were). DATA.hiddenMeds lists those of the records hidden by
   hand. Owners and editors add one on the Medications tab (Add a medication), and in a medication's drawer Edit it,
   put one from the records back as listed, or Remove it: one of their own is deleted, one from the records hidden (its
   records kept, a later pull doesn't bring it back), each with an Undo; Hidden on the tab shows each one again.
   Stopped taking (#1161) marks a current one stopped, on a day (today unless changed) with a reason in the person's
   words or none: it moves to Past, its history kept, its schedule ended (Today, the calendar feed, notifications);
   Started again takes a stopped one up again from a day, the time before kept; each with an Undo. Every
   change's reply carries the records whole, put in place (store.js storeRecords), the tab drawn again with them.
   Plain script, loaded in order by index.html after medlog.js; all files share one global scope. */
"use strict";
const MM_FIELDS = [["name", "Name"], ["strength", "Strength"], ["dose", "Dose and instructions"], ["route", "Route"],
  ["start", "Started"], ["stop", "Stopped"], ["reason", "Why it stopped"], ["status", "Status"], ["prescriber", "Prescribed by"], ["note", "Note"]];
const MM_MAX = {name: 200, strength: 100, dose: 500, route: 100, prescriber: 200, note: 2000, reason: 500};
const MM_STATUS = ["Active", "On hold", "Stopped"];
/* what the records say of one, as its fields (server/medications.listed): what Edit starts from */
function mmListed(m) {
  const s = medLead(m) || {}, all = m.spans.length ? medDoses(m, s) : "", x = m.listed || {name: m.name, dose: all.length <= MM_MAX.dose ? all : s.dose, start: m.spans[0]?.from || m.start, stop: m.stop, status: s.status, prescriber: s.prescriber};
  return Object.fromEntries(MM_FIELDS.map(([k]) => [k, x[k] || ""]));
}
/* its fields as they are now: your own entry's, or the records' with your changes over them */
const mmChanged = m => m.change ? MM_FIELDS.filter(([k]) => k in m.change) : [];
const mmFields = m => m.own ? Object.fromEntries(MM_FIELDS.map(([k]) => [k, m.own[k] || ""]))
  : {...mmListed(m), ...Object.fromEntries(mmChanged(m).map(([k]) => [k, m.change[k]]))};
const mmSays = (k, v) => !v ? "None" : k === "start" || k === "stop" ? fmtD(dayTs(v)) : v;
/* a change sent; its reply's records put in place -> the reply, or null (said in msg; with none, in a toast, #1563: a
   refusal only announced was seen by no one; a success is announced by its caller). base: the API's
   part (family history's too, family.js); again: a form's, to draw it again once refused as changed since (#1563,
   followups.js staleSaid); first (#1683): what's to be done with the reply before a reply without records loads the
   page again (Add a medication's How often, sent) */
async function mmSend(method, path, body, msg, base = "medications", again = null, first = null) {
  const say = (t, bad) => msg ? sayIn(msg, t, bad) : toast(t);
  const free = drawerBusy(msg);
  if (!free) return null;   // (its form's save on its way already: not sent twice, drawer.js)
  if (msg) sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/${base}/${path}`, {method, body: JSON.stringify(body)}); j = await r.json().catch(() => ({})); }
  catch (err) { free(); say(noServer(msg), true); return null; }
  if (!r.ok) {
    free();
    const said = typeof j.detail === "string" ? j.detail : `Couldn't save it (${r.status}).`;
    if (r.status === 409 && msg && again) staleSaid(msg, said, again); else say(said, true);
    return null;
  }
  if (!j.records) { if (first) await first(j); location.reload(); return j; }   // (its form left busy: the page again)
  try {
    if (!DATA) await recordsFirst(j.records);   // a profile with nothing imported: its first records, its tabs drawn (#1091)
    else storeRecords(j.records);
  } finally { free(); }   // (#1584) its form busy till they're drawn: a second press while they were saved a second
  return j;
}
/* Add → Add a medication (nav.js #add-medication), on this page or arriving from another: the form, the address the
   tab's again (a reload doesn't open it twice); for owners and editors */
function medAddResume() {
  if (location.hash !== "#add-medication") return;
  // on the Medications tab, where it's listed once saved (#1092's check: from another page it was the Overview)
  history.replaceState(history.state, "", location.pathname + location.search + (DATA ? tabHash() : ""));
  if (canEdit()) medAddGo();
}
// (asked once, words typed in the drawer: the tab and the form together, on Discard)
function medAddGo() {
  if (drawerHeld(medAddGo, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  if (DATA && state.tab !== "medications" && shownTabs().includes("medications")) switchTab("medications");
  medEditForm(null);
}
const mmOpen = key => { const m = MEDS.find(x => x.key === key); if (m) openMedication(m); return m; };

/* the Medications tab's Add a medication, for owners and editors */
const medAddBtn = () => canEdit() ? el("button", {class: "btn small needs-server", type: "button", text: "Add a medication", onclick: () => medEditForm(null)}) : null;
/* the medications of the records hidden by hand (#1093), on the tab: closed until opened, each with Show again */
let medHiddenOpen = false;
function medHiddenCard() {
  const hid = Array.isArray(DATA.hiddenMeds) ? DATA.hiddenMeds : [];
  if (!hid.length) return null;
  // its one line of hint in its summary, seen while it's closed too (#1287, the cards' heading and hint)
  return el("details", {class: "card ov-card med-past", open: medHiddenOpen || null, ontoggle: e => { medHiddenOpen = e.target.open; }},
    el("summary", {}, el("h2", {text: `Hidden (${hid.length})`}),
      el("span", {class: "hint", text: "Taken off this list by hand: their records are kept, and a later pull doesn't bring them back."})),
    el("ul", {class: "mr-list", "aria-label": "Hidden medications"}, ...hid.map(h => el("li", {class: "mr-item"},
      el("span", {class: "mr-says", text: h.name + (h.start ? ` · from ${fmtD(dayTs(h.start))}` : "") + (h.stop ? ` to ${fmtD(dayTs(h.stop))}` : "")}),
      canEdit() ? el("button", {class: "btn small needs-server", type: "button", text: "Show again", "aria-label": `Show ${h.name} again`, onclick: async () => {
        if (!await mmSend("PUT", "hidden", {key: h.key, hidden: false})) return;
        const row = document.querySelector(`#view-medications [data-med-key="${CSS.escape(h.key)}"] .cell-btn`);
        row?.focus();
        announce(`${h.name} is shown again.`);
      }}) : null))));
}

/* in a medication's drawer (meds.js openMedication): your entry, or your change beside what the records list, and
   Edit, Put back as listed and Remove for owners and editors */
function medMineSection(m) {
  // (its status is of the time before, once it's started again: "Stopped" isn't said of one taken now)
  const out = [], changed = mmChanged(m), past = k => k === "status" && mrStarted(m) && m.spans.some(s => s.again), shown = changed.filter(([k]) => !past(k));
  if (m.own) {
    out.push(el("div", {class: "sect", text: "Your own entry"}),
      drawerFacts([...MM_FIELDS.filter(([k]) => !["name", "start", "stop", "reason"].includes(k) && !past(k)).map(([k, l]) => [l, m.own[k] || ""]), ["Added by", m.own.by || ""]]));
  } else if (shown.length) {
    const was = mmListed(m);
    out.push(el("div", {class: "sect", text: "Your change"}),
      scrollBox({class: "tablewrap", "aria-label": "Your change and what the records list"}, el("table", {class: "data"},
        el("thead", {}, el("tr", {}, ["", "Your change", "As listed"].map(h => el("th", {text: h})))),
        el("tbody", {}, shown.map(([k, l]) => el("tr", {}, el("th", {scope: "row", text: l}), el("td", {text: mmSays(k, m.change[k])}), el("td", {text: mmSays(k, was[k])})))))),
      el("p", {class: "hint", text: `By ${m.change.changed_by || m.change.by}. The records stay as they are, and a later pull doesn't undo it.`}));
  }
  const again = m.spans.filter(s => s.again);   // (#1161) the times it was started again, each after the time before
  if (again.length) out.push(el("div", {class: "sect", text: "Started again"}), el("ul", {class: "medchanges"},
    ...again.map(s => el("li", {}, el("b", {text: fmtD(s.ts)}), ` – ${s.open ? "no end date" : fmtD(s.te)}` + (s.reason ? ` · Why it stopped: ${s.reason}` : "")))));
  if (!canEdit()) return out;
  const btn = (text, onclick, more = {}) => el("button", {class: "btn needs-server", type: "button", text, onclick, ...more});
  const cur = mrCurrent(m);
  out.push(el("div", {class: "btns"}, btn("Edit", () => medEditForm(m), {"aria-label": `Edit ${m.name}`}),
    cur ? btn("Stopped taking", () => mmTakingForm(m, true), {"aria-label": `Stopped taking ${m.name}`, "data-tip": "Mark it stopped: its history is kept, its schedule ends"})
      : m.spans.length ? btn("Started again", () => mmTakingForm(m, false), {"aria-label": `Started ${m.name} again`, "data-tip": "Taken again from a day: the time before is kept"}) : null,
    changed.length ? btn("Put back as listed", () => mmPutBack(m), {"data-tip": "Undo your changes: as the records list it"}) : null,
    btn("Remove", () => mmRemove(m), {"aria-label": `Remove ${m.name}`, "data-tip": m.own ? "Delete your entry" : "Hide it here; its records are kept"})));
  return out;
}
/* focus once the drawer has closed on what's gone: the toast's Undo (as Import history's removals; it went to the next
   row, the Undo a long way off), back to that row once the toast goes */
function mmAfterGone(t) {
  closeDrawer();
  requestAnimationFrame(() => { if (t.node?.isConnected) t.node.querySelector(".sg-toast-acts button")?.focus(); });
}
async function mmRemove(m) {
  const name = m.name;
  if (m.own) {
    const j = await mmSend("DELETE", `own/${m.own.id}`);
    if (!j) return;
    const logged = DOSES.filter(d => d.key === m.key).length;
    // (its doses are kept, but the tab and its drawers list them nowhere without it: said where they are)
    mmAfterGone(toast(`Removed ${name}` + (logged ? `. Its ${logged} logged dose${logged > 1 ? "s are" : " is"} kept, in Export everything, and come${logged > 1 ? "" : "s"} back with Undo.` : "."), {action: "Undo", onAction: async () => {
      if (await mmSend("POST", "own", {...j.removed, links: j.links || []})) { mmOpen(j.removed.key); announce(`${name} is back.`); }   // (#1897) its documents linked again
    }}));
    return;
  }
  if (!await mmSend("PUT", "hidden", {key: m.key, hidden: true})) return;
  mmAfterGone(toast(`Hid ${name}: its records are kept. Hidden on the Medications tab shows it again.`, {action: "Undo", onAction: async () => {
    if (await mmSend("PUT", "hidden", {key: m.key, hidden: false})) { mmOpen(m.key); announce(`${name} is shown again.`); }
  }}));
}
/* the version of what Edit changes (#1563): your own entry's, your change's, or "" for one of the records not changed */
const mmRev = m => (m.own || m.change)?.rev || "";
async function mmPutBack(m) {
  const was = mmFields(m), j = await mmSend("PUT", "listed", {key: m.key, ...mmListed(m), was: mmRev(m)});
  if (!j) return;
  const now = MEDS.find(x => x.key === m.key), rev = now ? mmRev(now) : "";   // (#1563) Undo: refused if someone changed it since
  medAgain(now);
  // (#1531) the times it was started again go with the change (the reply's "was" has them): Undo puts both back
  toast(`${was.name}: as the records list it again.`, {action: "Undo", onAction: async () => {
    if (await mmSend("PUT", "listed", {key: m.key, ...was, again: j.was?.again || [], was: rev})) { mmOpen(m.key); announce("Your change is back."); }
  }});
}

/* (#1161) Stopped taking (stop) or Started again, in the drawer: the day (today unless changed) and, stopping, why
   in the person's own words (optional); sent, the drawer shows the medication again and a toast offers Undo */
function mmTakingForm(m, stop) {
  if (drawerHeld(mmTakingForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const body = drawerHead("med", stop ? `Stopped taking ${m.name}` : `Started ${m.name} again`, stop ? "Its history is kept, and its schedule ends that day" : "The time before is kept");
  drawerStill = () => MEDS.some(x => x.key === m.key);   // (app.js, #517)
  const uid = uidNext(), msg = el("p", {class: "hint edit-msg", role: "status"});
  const min = stop ? medStopFrom(m) : m.stop || medLead(m).to || medLead(m).from;   // (no stop: the day it was last listed)
  const day = el("input", {type: "date", id: `mt-day-${uid}`, required: true, min, value: zToday() < min ? min : zToday()});
  const why = stop ? el("textarea", {id: `mt-why-${uid}`, rows: 3, maxlength: MM_MAX.reason}) : null;
  const back = () => openMedication(MEDS.find(x => x.key === m.key) || m);
  const form = el("form", {class: "jform", novalidate: true},
    el("div", {class: "jfield"}, el("label", {for: day.id, text: stop ? "The day it stopped" : "The day it started again"}), day),
    stop ? el("div", {class: "jfield"}, el("label", {for: why.id, text: "Why it stopped (optional)"}), why) : null,
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: stop ? "Mark as stopped" : "Mark as started again"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); back(); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  const refused = fieldBad(msg);
  form.onsubmit = async ev => {
    ev.preventDefault();
    refused.clear();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day.value)) return refused.at("Give the day.", day);
    if (day.value < min) return refused.at(`${stop ? "It was taken from" : m.stop ? "It stopped on" : "It was last listed on"} ${fmtD(dayTs(min))}: give that day or a later one.`, day);
    const at = drawerNow(), j = await mmSend("POST", stop ? "stopped" : "again", {key: m.key, day: day.value, ...(stop ? {reason: why.value.trim(), ahead: day.value > zToday()} : {})}, msg);
    if (!j) return;
    const name = m.name, said = stop ? `Marked ${name} as stopped on ${fmtD(dayTs(day.value))}.` : `Marked ${name} as started again on ${fmtD(dayTs(day.value))}.`;
    if (drawerSaved(form, at)) mmOpen(m.key);   // saved: drawn again only if the drawer still shows it (drawer.js drawerSaved)
    toast(said, {action: "Undo", onAction: async () => {
      if (await mmSend("PUT", "taking", {key: m.key, was: j.was})) { mmOpen(m.key); announce(stop ? `${name} is current again.` : `${name} is stopped again.`); }
    }});
  };
  body.append(form);
  showDrawer();
  day.focus({preventScroll: true});
}

/* (#1683) Add a medication's How often, once the medication is saved: its schedule line sent as Add a schedule sends it
   (meds.js mrSend, the same route and checks), from the form's message line. Saved: the medication's drawer shows it,
   said. Refused: the medication stays added, and its New schedule opens with what was typed, saying so, to try again (or
   a toast says so, the drawer showing something else by then) */
async function mmOftenSend(key, name, sched, form, msg, at) {
  const m = MEDS.find(x => x.key === key);
  if (!m) return;
  // (at: before the medication was sent: a drawer opened or closed meanwhile isn't drawn over, the outcome only said)
  const said = await mrSend("", {method: "POST", body: JSON.stringify({med: key, ...sched})}, msg, m, null, {at, quiet: true});
  if (said === true) { announce(`${name} added, with its schedule.`); return; }   // (its drawer drawn by mrSend, if it's still this form's)
  if (said === undefined) return;   // (a save from it on its way already)
  const words = `${name} is added, but its schedule isn't saved: ${said} Check it and add it again.`;
  const now = MEDS.find(x => x.key === key);
  if (!now || !form.isConnected || at !== drawerNow()) { drawerForget(form); toast(words); return; }   // (saved: the medication is added; its form isn't drawn now)
  drawerForget(form);   // (saved: the medication is added, its schedule form drawn in its place to try again)
  medReminderForm(now, null, {...sched, from: sched.start}, words);
}
/* (#1683) the same, when the medication's reply has no records and the page loads again (mmSend): the line sent before
   it does, a refusal kept for the page that comes (medOftenLost) to say */
const MM_OFTEN_LOST = "sanguity-med-often-lost";
async function mmOftenFirst(key, name, sched) {
  let said = "";
  try {
    const r = await api(`profiles/${PROFILE.id}/medications/reminders`, {method: "POST", body: JSON.stringify({med: key, ...sched})});
    if (!r.ok) { const j = await r.json().catch(() => ({})); said = typeof j.detail === "string" ? j.detail : `Couldn't save the schedule (${r.status}).`; }
  } catch (err) { said = noServer(); }
  if (said) try { sessionStorage.setItem(MM_OFTEN_LOST, `${name} is added, but its schedule isn't saved: ${said} Add a schedule in its drawer sets it.`); } catch (e) {}
}
function medOftenLost() {
  let words = null;
  try { words = sessionStorage.getItem(MM_OFTEN_LOST); sessionStorage.removeItem(MM_OFTEN_LOST); } catch (e) {}
  if (words) toast(words);
}
/* the add / edit form, in the drawer. m: the medication (null: a new one of your own) */
function medEditForm(m) {
  if (drawerHeld(medEditForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const own = !m || !!m.own, f = m ? mmFields(m) : {start: zToday(), status: "Active"};
  const body = drawerHead("med", m ? `Edit ${m.name}` : "Add a medication", m ? (own ? "Your own entry" : "From the records: your changes are kept over them") : "Your own entry");
  if (m) drawerStill = () => MEDS.some(x => x.key === m.key);   // (app.js, #517)
  const uid = uidNext(), msg = el("p", {class: "hint edit-msg", role: "status"}), inp = {};
  const field = (k, label, input) => {
    input.id = `mm-${k}-${uid}`; input.value = plainText(f[k] || ""); inp[k] = input;   // (#1747) without direction controls, as shown
    return el("div", {class: "jfield"}, el("label", {for: input.id, text: label}), input);
  };
  const text = k => el("input", {type: "text", maxlength: MM_MAX[k], autocomplete: "off"});
  const statuses = [...new Set(["", ...MM_STATUS, f.status || ""])];
  const status = el("select", {}, ...statuses.map(s => el("option", {value: s, text: s || "Not given"})));
  const today = el("button", {class: "btn small", type: "button", text: "Stopped today", onclick: () => {
    inp.stop.value = zToday(); if (!/stop/i.test(status.value)) status.value = "Stopped"; sayIn(msg, `Stopped ${fmtD(dayTs(zToday()))}.`); }});
  // (#1683) a new one: its stop fields behind "It has stopped" (one taken in the past), shown after it as it's ticked, and
  // How often, the schedule's own fields (meds.js mrFields), optional: filled in, its line is added with it. Status
  // starts Active (taken now: the records' word for it; anything else ends its schedule, server/medications.STOPPED),
  // Stopped once it's ticked; How often shows only for one taken now, as only a current one has a schedule
  const stopFields = [field("stop", "Stopped (optional)", el("input", {type: "date"})), el("div", {}, today)];
  const reason = field("reason", "Why it stopped (optional)", el("textarea", {rows: 2, maxlength: MM_MAX.reason}));
  let stopped = null, often = null, line = null, statusHand = false, statusByBox = false;
  if (!m) {
    line = mrFields(null, f.start, msg, {blank: true});
    often = el("fieldset", {class: "mm-often"}, el("legend", {text: "How often (optional)"}),
      el("p", {class: "hint", text: "When it's taken, for Today's doses. Left empty, Add a schedule in its drawer sets it later."}), ...line.nodes);
    // Status follows the box only while it's the box's to change: Stopped when ticked if still as it started (Active),
    // Active again when unticked only if the box set it; one picked by hand is kept
    const box = el("input", {type: "checkbox", id: `mm-stopped-${uid}`, onchange: () => {
      stopped.hidden = !box.checked;
      if (box.checked && !statusHand && status.value === f.status) { status.value = "Stopped"; statusByBox = true; }
      else if (!box.checked && statusByBox && status.value === "Stopped") { status.value = f.status; statusByBox = false; }
      oftenShown();
    }});
    stopped = el("div", {class: "mm-stopped", hidden: ""}, ...stopFields, reason);
    stopped.box = box;
  }
  // a new one's Started has today's date in it: said under it, and to a screen reader, till the date is changed
  const startToday = m ? null : el("p", {class: "hint", id: `mm-today-${uid}`, text: "Today's date is filled in: change it if it was started earlier."});
  const oftenShown = () => { if (often) often.hidden = stopped.box.checked || !!status.value && status.value !== "Active"; };
  status.addEventListener("change", () => { statusHand = true; statusByBox = false; oftenShown(); });
  const form = el("form", {class: "jform", novalidate: true},
    own ? null : el("p", {class: "hint", text: "The records stay as they are; what you change here is kept over them, and a later pull doesn't undo it. Put back as listed takes it away."}),
    field("name", "Name", Object.assign(text("name"), {required: true})), field("strength", "Strength (optional)", text("strength")),
    field("dose", "Dose and instructions (optional)", text("dose")), m ? field("route", "Route (optional)", text("route")) : null,
    m ? el("div", {class: "jwhen"}, field("start", own ? "Started" : "Started (optional)", el("input", {type: "date", required: own})), stopFields[0]) : field("start", "Started", el("input", {type: "date", required: true, "aria-describedby": startToday.id})), startToday,
    m ? stopFields[1] : el("div", {class: "btns"}, el("label", {class: "toggle"}, stopped.box, "It has stopped")), stopped,
    m?.spans.some(s => s.again) ? el("p", {class: "hint", text: `These dates are the first time it was taken; it was started again on ${fmtD(m.spans.find(s => s.again).ts)}.`}) : null,
    m ? reason : null, often,
    field("status", "Status", status), field("prescriber", "Prescribed by (optional)", text("prescriber")),
    m ? null : field("route", "Route (optional)", text("route")), field("note", "Note (optional)", el("textarea", {rows: 3, maxlength: MM_MAX.note})),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: m ? "Save" : "Add medication"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); m ? openMedication(MEDS.find(x => x.key === m.key) || m) : closeDrawer(); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  const refused = fieldBad(msg);   // (util-app.js: said under the field, which is marked)
  form.onsubmit = async ev => {
    ev.preventDefault();
    const out = Object.fromEntries(MM_FIELDS.map(([k]) => [k, inp[k].value.trim()]));
    if (stopped && !stopped.box.checked) out.stop = out.reason = "";   // (#1683) not stopped: what was typed there, then unticked, isn't kept
    refused.clear();
    const bad = refused.at;
    if (!out.name) return bad("Give the medication's name.", inp.name);
    if (own && !out.start) return bad("Give the date it started.", inp.start);
    if (out.start && out.stop && out.stop < out.start) return bad("The stop date is before the start date.", inp.stop);
    // (#1683) It has stopped ticked, with Status set to Active by hand: asked which, never one of them dropped unsaid
    if (stopped?.box.checked && out.status === "Active") {
      if (!await ask({title: "Stopped, or taken now?", message: "It has stopped is ticked, but Status says Active. Add it as stopped?",
          action: "Add as stopped", cancel: "Change it", cls: "sg-ask-start"})) { if (form.isConnected) inp.status.focus(); return; }
      out.status = inp.status.value = "Stopped";
    }
    // (#1683) How often, filled in: checked here first, as Add a schedule checks it, so neither is sent with it wrong
    const sched = often && !often.hidden && line.given() ? line.read() : null;
    if (often && !often.hidden && line.given() && !sched) {   // its words, at the field it gave focus: under a time's row, or the days
      const f = document.activeElement;
      return bad(msg.textContent, f, f.closest(".mr-days") || f.closest(".mr-time")?.lastElementChild);
    }
    // (#1359) a date before 1900 typed or changed here (never one the entry has already) is asked about, as it's most
    // likely a slip of the year (1899 for 1999), and kept if it's right; a start after today is asked about, as it isn't
    // on Today's doses until that day
    const early = ["start", "stop"].filter(k => out[k] && out[k] < "1900-01-01" && out[k] !== (f[k] || ""));
    if (early.length && !await ask({title: "A date before 1900?",
        message: `${early.map(k => `The ${k} date is ${fmtD(dayTs(out[k]))}`).join(" and ")}: before 1900. Is the year right?`,
        action: m ? "Save" : "Add medication", cancel: "Change the date", cls: "sg-ask-start"})) { if (form.isConnected) inp[early[0]].focus(); return; }
    if (out.start > zToday() && out.start !== (f.start || "") && !await ask({title: "Start after today?",
        message: `It starts on ${fmtD(dayTs(out.start))}, after today. It isn't listed in today's doses until then.`,
        action: m ? "Save" : "Add medication", cancel: "Change the date", cls: "sg-ask-start"})) { if (form.isConnected) inp.start.focus(); return; }
    if (!form.isConnected || !drawer.classList.contains("open")) return;   // the drawer was closed meanwhile (Back, Discard): nothing is saved from it
    if (m) out.was = mmRev(m);   // (#1563) refused when someone saved it since
    const at = drawerNow(), j = await mmSend(m ? "PUT" : "POST", !m ? "own" : own ? `own/${m.own.id}` : "listed", own ? out : {key: m.key, ...out}, msg, "medications",
      m && (() => { const now = MEDS.find(x => x.key === m.key); if (now) medEditForm(now); else closeDrawer(); }),
      sched && (r => mmOftenFirst(r.key, out.name, sched)));
    if (!j || sched && !j.records) return;   // (none: the page loads again, its How often sent first, mmOftenFirst)
    if (sched) return mmOftenSend(j.key, out.name, sched, form, msg, at);
    if (drawerSaved(form, at)) mmOpen(j.key);   // saved: drawn again only if the drawer still shows it (drawer.js drawerSaved)
    announce(m ? "Saved." : `${out.name} added.`);
  };
  if (startToday) inp.start.addEventListener("input", () => {
    if (!startToday.isConnected) return;
    startToday.remove();
    const ids = (inp.start.getAttribute("aria-describedby") || "").split(" ").filter(x => x && x !== startToday.id);
    if (ids.length) inp.start.setAttribute("aria-describedby", ids.join(" ")); else inp.start.removeAttribute("aria-describedby");
  });
  // (#1683) a new one's How often From follows its start (a later start: from then; as Add a schedule's), till it's changed
  if (line) inp.start.addEventListener("input", () => { if (!line.fromSet() && /^\d{4}-\d{2}-\d{2}$/.test(inp.start.value)) line.from.value = inp.start.value > zToday() ? inp.start.value : zToday(); });
  body.append(form);
  showDrawer();
  inp.name.focus({preventScroll: true});
}
