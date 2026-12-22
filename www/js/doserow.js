/* Sanguity · today's dose rows and the log form (#235, #1095), for a profile given by its id and its role (household 2,
   #1669): Mark taken, Mark taken late, Mark skipped, the ⋯ menu, what was logged and Undo, logging to that profile's
   profiles/{pid}/medications/doses. Loaded by index.html before meds.js (medlog.js todayDoses draws the Overview's and
   the Medications tab's Today through it) and by household.html (household 3). It reads no profile's records: a row
   takes a dose already matched to its scheduled time (medlog.js doseMatchDays, or the server's household.today_doses),
   and what changes is handed back (saved). It logs what the person says happened, never says a dose should be taken.
   Plain script; all files share one global scope. */
"use strict";
const DOSE_ST = [["taken", "Taken"], ["late", "Taken late"], ["skipped", "Skipped"]];
const DOSE_LABEL = Object.fromEntries(DOSE_ST);
/* (#1676) what a dose's buttons and menu items say: what they do, never the word a logged dose says ("Taken" on a button
   and "Taken · 4:15 AM" once logged read alike at a glance) */
const DOSE_DO = {taken: "Mark taken", late: "Mark taken late", skipped: "Mark skipped"};
/* "8:00 AM" in this person's language, for a wall-clock "HH:MM" (no zone: it is the line's own) */
const mrTime = t => { const [h, n] = t.split(":").map(Number); return _fmt(Date.UTC(2000, 0, 1, h, n), {hour: "numeric", minute: "2-digit", timeZone: "UTC"}); };
/* an amount as said: "2 tablets", "0.5 ml"; "" with none (server/med_reminders.said) */
const mrAmt = a => a && a.amount != null ? `${String(+a.amount)} ${a.unit || ""}`.trim() : "";
/* a typed amount: a number above 0 (a comma as the point too), null for none, or NaN */
const mrNum = v => (v = v.trim()) ? ((n => n && n.x > 0 ? n.x : NaN)(numberRead(v))) : null;   // (read as every number is, ranges.js, #874: "1,5" one and a half)
/* its amount as said: the phone's as it sent it, a typed one's "2 tablets" (mrAmt); "" with none */
const doseAmt = d => d.phone ? d.dose : mrAmt(d);
/* a dose's mark: ● taken, ◆ taken late, ○ skipped (chartkit.js ckDose, #1289) */
const doseShape = (status, x, y, attrs = {}, r = 3) => ckDose(status, x, y, {r, attrs});
const doseIcon = status => el("svg:svg", {class: "doseicon", viewBox: "0 0 12 12", width: 12, height: 12, "aria-hidden": "true"}, doseShape(status, 6, 6, {}, 3.6));
const doseDay = d => isoDay(d.ts);
const doseHM = d => { const z = zdate(d.ts); return `${String(z.getHours()).padStart(2, "0")}:${String(z.getMinutes()).padStart(2, "0")}`; };
/* "for yesterday's 11:30 PM", "for 12:30 AM tomorrow": the other day's scheduled dose s a dose logged on day was for */
const doseFor = (s, day) => s.day < day ? `for yesterday's ${mrTime(s.at)}` : `for ${mrTime(s.at)} tomorrow`;
const DOSE_NTH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];

/* the Overview's ⋯ beside Mark taken (#440): Mark taken late and Mark skipped in a menu (nav.js SgNav.menu, as Settings' row menus);
   offline (off), the button alone, saying why. log(status) logs it; cls: a class on what's returned (#1291: the
   Medications tab's, only on a phone) */
let doseMenus = 0;
function doseMore(what, off, log, cls = "") {
  const id = "doseMore" + (++doseMenus), live = !off["aria-disabled"];
  const btn = el("button", {class: "btn small dose-more", type: "button", "aria-label": `Mark taken late or skipped: ${what}`, "data-tip": "Mark taken late or skipped", ...off,
    ...(live ? {"aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id} : {})}, icon("ellipsis"));
  if (!live) { if (cls) btn.classList.add(cls); return btn; }
  const list = el("div", {class: "menu-list", id, role: "menu", "aria-label": `Log ${what}`}, ...DOSE_ST.slice(1).map(([s]) =>
    el("button", {class: "menu-item", role: "menuitem", type: "button", tabindex: "-1", text: DOSE_DO[s], onclick: () => log(s)})));
  return SgNav.menu({btn, list, wrap: el("span", {class: ("menu " + cls).trim()}, btn, list)}).wrap;
}

/* (#1226) a dose logged with one click on today's doses, said in a toast with Undo: a mis-tapped Skipped or Taken taken
   back where it was tapped, not in the medication's drawer. Undo removes the dose it made (pid: the profile it was
   logged for), hands the reply to saved, and gives focus back to its row in scope() (the place its rows live), its
   buttons there again; one the server can't remove says why in the toast. A toast with an action stays until it's
   used or dismissed (util.js), so each dose's replaces the one before (DOSE_TOAST): only the latest dose's Undo stays,
   never a stack of them over the list on a phone */
let DOSE_TOAST = null;
function doseUndo(pid, id, {row, say, scope = () => null, saved = () => {}}) {
  DOSE_TOAST?.close();
  DOSE_TOAST = toast(`Logged. ${say}.`, {action: "Undo", onAction: async () => {
    const r = await api(`profiles/${pid}/medications/doses/${id}`, {method: "DELETE"}), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `the server said ${r.status}`);
    saved(j);
    scope()?.querySelector(`[data-dose-row="${CSS.escape(row)}"] .dose-med`)?.focus({preventScroll: true});
    announce("Undone: the dose is gone from the log.");
  }});
}

/* one list of a profile's doses for a day: its rows and its one status line (msg, last in its card).
   pid: the profile; role: the account's there ("owner" and "editor" log, a "viewer" sees what was logged); day: the
   day ("YYYY-MM-DD") the list is drawn for; away: offline (offline.js: the kept copy, read-only), the buttons staying,
   each saying why it does nothing, as Add's Log a dose does; scope(): the element the rows live in, where focus goes
   back to; open(med): the medication's name cell; sheet(med, preset): the log form, As needed's Log a dose; saved(reply):
   the server's reply to a log or an Undo ({doses}); newDay(): the list's day is over (#1206); seen(key): the ids of the
   medication's typed doses of the day the page has now, sent with a log, and unseen(words, row): the server refused it,
   as one was logged since (#1669): nothing was added, words say which (without the two, not asked).
   -> {write, msg, log, quick, another, logged, none, scheduled, asNeeded} */
function doseList({pid, role, day, away = false, scope = () => null, open, sheet, saved = () => {}, newDay = () => {},
                   seen = () => undefined, unseen = words => sayIn(msg, words, true)}) {
  const write = role === "owner" || role === "editor";
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const off = away ? {"aria-disabled": "true", "data-tip": "Needs the server: you're offline"} : {};
  /* logged from the list ({row, say}: its row's data-dose-row and what was logged): the reply handed to saved, focus to
     the row's medication once its buttons are gone (#275: in scope, the tab shown), and what was logged said in a toast
     with Undo (doseUndo, #1226). The status line says "Saving…" and any refusal; the rows' buttons are held while on
     their way by util.js (sendingFrom) */
  const send = async (opts, {row, say}) => {
    sayIn(msg, "Saving…");
    let r, j;
    try { r = await api(`profiles/${pid}/medications/doses`, opts); j = await r.json().catch(() => ({})); }
    catch (err) { sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
    if (r.status === 409 && j.unseen) return unseen(j.detail, row);   // (#1669) never sent again by itself
    if (r.status === 409) return newDay();   // (#1206) logged on a day's list after it ended
    if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`, true); return; }
    saved(j);
    if (!document.activeElement || document.activeElement === document.body) {
      // (#1547) on an "Any time" row now offering Log another dose, that; else the row's medication
      const r = scope()?.querySelector(`[data-dose-row="${CSS.escape(row)}"]`);
      (r?.querySelector(".dose-again") || r?.querySelector(".dose-med"))?.focus({preventScroll: true});
    }
    // the toast says what was logged: "Saving…" taken out of the line and the status line, not left there once saved
    if (j.id != null) { sayIn(msg, ""); return doseUndo(pid, j.id, {row, say, scope, saved}); }
    announce(`Logged. ${say}.`);
  };
  // s: the scheduled dose ({at, amount, unit}) or null; row: its row's data-dose-row, where focus goes once it's logged.
  // (#1206) the day is the tap's, its day and its time read from one instant; a tap on a day's list after that day
  // ended (the page left open past midnight) logs nothing: the list is drawn again for the new day, and the server
  // refuses one whose day isn't the list's (day) too. (#1361) Taken on a scheduled dose is at the dose's own time (a
  // carer catching up at 4:52 PM logs the 8:00 AM dose at 8:00 AM), or the tap's where that's earlier (taken ahead of
  // it); Taken late, Skipped and a dose with no time are at the tap's
  const log = (m, status, s, row, what) => {
    if (away) return;
    const at = Date.now(), now = doseHM({ts: at}), hm = status === "taken" && s && s.at < now ? s.at : now, t = `${isoDay(at)}T${hm}`;
    if (t.slice(0, 10) !== day) return newDay();
    send({method: "POST", body: JSON.stringify({med: m.key, t, day, status, slot: s ? s.at : null, note: "",
      amount: s ? s.amount ?? null : null, unit: s ? s.unit || "" : "", seen: seen(m.key)})}, {row, say: `${DOSE_LABEL[status]}: ${what}`});
  };
  const btn = (st, t, m, s, row, what, cls = "") => el("button", {class: ("btn small " + cls).trim(), type: "button", text: t, "aria-label": `${t}: ${what}`, ...off, onclick: () => log(m, st, s, row, what)});
  // few (the Overview's, #440): Mark taken its one button, Mark taken late and Mark skipped under its ⋯; else all three,
  // the last two (.dose-wide) giving way to the ⋯ (.dose-narrow) on a phone (#1291, app.css). Each says what it does (#1676)
  const quick = (m, s, row, what, few = 0) => el("span", {class: "dose-quick", role: "group", "aria-label": `Log ${what}`},
    btn("taken", DOSE_DO.taken, m, s, row, what), ...(few ? [] : DOSE_ST.slice(1).map(([st]) => btn(st, DOSE_DO[st], m, s, row, what, "dose-wide"))),
    doseMore(what, off, st => log(m, st, s, row, what), few ? "" : "dose-narrow"));
  // (#1547) an "Any time" row with a dose logged today: Log another dose alone (Taken, Taken late and Skipped still
  // there read as if the tap hadn't registered, so a second tap logged a second dose; and Skipped is for one not taken),
  // Log a dose while the only ones logged were skipped
  const another = (m, row, ds) => { const t = ds.some(d => d.status !== "skipped") ? "Log another dose" : "Log a dose";
    return el("button", {class: "btn small dose-again", type: "button", text: t, "aria-label": `${t}: ${m.name}`, ...off, onclick: () => log(m, "taken", null, row, m.name)}); };
  // (#1581) one logged the evening before, for today's 00:30, says so: "✓ Taken · yesterday 11:50 PM". (#1676) A state,
  // not a button: its mark (● ◆ ○, as the charts draw it), and taken or taken late a check mark before the word
  // ("✓ Taken · 4:15 AM"; none beside Skipped, where it could read as taken; the ✓ hidden from screen readers, which
  // say "Taken · 4:15 AM"); app.css .dose-done
  const logged = (d, s = null) => el("span", {class: "dose-done"}, doseIcon(d.status),
    d.status === "skipped" ? null : el("span", {class: "dose-check", "aria-hidden": "true", text: "✓"}),
    [DOSE_LABEL[d.status], (doseDay(d) < day ? "yesterday " : "") + fmtTime(d.ts),
    doseAmt(d), s && doseFor(s, day)].filter(Boolean).join(" · ") + (d.phone ? ` · from ${d.app}` : ""));
  const none = () => el("span", {class: "hint", text: "Nothing logged"});
  /* a scheduled dose s ({at, amount, unit}) of med, d the dose logged for it or null; n: which of of at its time (two
     at one time say which, their buttons' names and what's said once logged not alike, #1095's check) */
  const scheduled = (med, s, d, {n = 1, of = 1, few = 0} = {}) => {
    const row = med.key + " " + s.at + (n > 1 ? " " + n : ""), amt = mrAmt(s);
    const what = `${med.name}, ${amt ? amt + " at " : ""}${mrTime(s.at)}` + (of > 1 ? `, ${DOSE_NTH[n - 1] || n} of ${of}` : "");
    return el("li", {class: "dose-today" + (d ? " logged" : ""), "data-dose-row": row},
      el("span", {class: "dose-slot"}, mrTime(s.at), ...(amt ? [el("br"), amt] : [])), open(med),
      d ? el("span", {class: "dose-got"}, logged(d)) : write ? quick(med, s, row, what, few) : none());
  };
  /* As needed (#1095): Log a dose, its usual amount (dose: {amount, unit} or null) to start with; also: what was logged
     beside it (the elements) */
  const asNeeded = (med, dose, also = []) => {
    const amt = mrAmt(dose);
    return el("li", {class: "dose-today" + (also.length ? " logged" : ""), "data-dose-row": med.key + " "},
      el("span", {class: "dose-slot"}, "As needed", ...(amt ? [el("br"), amt] : [])), open(med),
      write || also.length ? el("span", {class: "dose-got"}, ...also, write ? el("button", {class: "btn small", type: "button", text: "Log a dose",
        "aria-label": `Log a dose: ${med.name}, as needed`, ...off, onclick: () => away || sheet(med, {amount: dose?.amount, unit: dose?.unit, asneeded: true})}) : null) : none());
  };
  return {write, msg, log, quick, another, logged, none, scheduled, asNeeded};
}

/* the log / correct form (#235): what happened (taken, taken late, skipped: radios, arrow keys moving among them), the
   date and time, the amount and unit, a note. med: the medication; d: the dose (null: a new one); preset: {status, slot,
   amount, unit, asneeded}; today: the day ("YYYY-MM-DD"), the latest date and a new one's; send(out, msg): a valid
   submit, out the dose as the server takes it; cancel(ev): Cancel. Drawn where the caller puts it (medlog.js doseForm:
   the medication's drawer; Household: a dialog). -> {form, msg, first: the chosen radio, to focus} */
function doseSheet({med, d = null, preset = {}, today = zToday(), send, cancel}) {
  const uid = uidNext(), id = n => `dose-${n}-${uid}`;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  let status = d ? d.status : preset.status || "taken";
  const seg = el("div", {class: "seg wrap dose-st", role: "radiogroup", "aria-label": "What happened"});
  const set = s => { status = s; for (const b of seg.children) { b.setAttribute("aria-checked", b.dataset.st === s); b.tabIndex = b.dataset.st === s ? 0 : -1; } };
  seg.append(...DOSE_ST.map(([s, t]) => el("button", {type: "button", role: "radio", "data-st": s, text: t, onclick: () => set(s),
    onkeydown: ev => { const i = DOSE_ST.findIndex(([x]) => x === status), k = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
      if (k) { ev.preventDefault(); const n = DOSE_ST[(i + k + DOSE_ST.length) % DOSE_ST.length][0]; set(n); seg.querySelector(`[data-st="${n}"]`).focus(); } }})));
  set(status);
  const now = zdate(Date.now()), hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  const date = el("input", {type: "date", id: id("date"), required: true, max: today}), time = el("input", {type: "time", id: id("time"), required: true});
  date.value = d ? d.t.slice(0, 10) : today; time.value = d ? d.t.slice(11, 16) : hhmm;
  const note = el("textarea", {id: id("note"), rows: 3, maxlength: 1000}); note.value = d ? d.note || "" : "";
  // how much (#1095): the scheduled time's or the usual As needed amount to start with, or the dose's own
  const amt = el("input", {type: "text", id: id("amt"), inputmode: "decimal", size: 5, maxlength: 12, autocomplete: "off"}), unit = el("input", {type: "text", id: id("unit"), size: 9, maxlength: 40, autocomplete: "off"});
  const was = d || preset;
  amt.value = was.amount != null ? String(was.amount) : ""; unit.value = was.unit || "";
  const row = (lbl, input) => el("div", {class: "jfield"}, el("label", {for: input.id, text: lbl}), input);
  const form = el("form", {class: "jform", novalidate: true},
    el("div", {class: "jfield"}, el("span", {class: "jlabel", text: "What happened"}), seg),
    el("div", {class: "jwhen"}, row("Date", date), row("Time", time)), el("div", {class: "jwhen"}, row("Amount (optional)", amt), row("Unit", unit)),
    row("Note (optional)", note),
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: d ? "Save" : "Log dose"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => cancel(ev)})), msg);
  form.onsubmit = ev => {
    ev.preventDefault();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date.value) || !/^\d{2}:\d{2}/.test(time.value)) { sayIn(msg, "Give the date and time.", true); (date.value ? time : date).focus(); return; }
    const n = mrNum(amt.value);
    if (Number.isNaN(n)) { sayIn(msg, "The amount isn't a number above 0.", true); amt.setAttribute("aria-invalid", "true"); amt.addEventListener("input", () => amt.removeAttribute("aria-invalid"), {once: true}); amt.focus(); return; }
    const out = {med: med.key, t: `${date.value}T${time.value.slice(0, 5)}`, status, note: note.value, slot: d ? d.slot : preset.slot || null, amount: n, unit: unit.value.trim(), asneeded: d ? !!d.asneeded : !!preset.asneeded};
    send(out, msg);
  };
  return {form, msg, first: seg.querySelector("[aria-checked=true]")};
}
