/* Sanguity · the medication log (#235): doses the person says were taken, taken late or skipped, beside the records.
   The records (GET api/profiles/{pid}/data) list the doses typed in as DATA.doses = [{id, med (the medication's key),
   name, t (wall-clock YYYY-MM-DDTHH:MM), status, note, slot (the scheduled time it was logged against), amount, unit,
   by, at, changed, changed_by}] (server/med_log.py); the phone's (Apple Health's Medications, sent by Health Auto Export) come with the
   watch data as WATCH.med_doses = [[time with offset, name, "taken" | "skipped", dosage, units, app]], matched to a
   medication by the same key as the records' (medKeyOf, meds.js) and read only.
   Where they show: the medication's drawer (its log, a weekly count, Log a dose), today's doses (each dose its
   schedule gives today, #1095) on the Medications tab's Today (medications.js, #275), where the log lives, and on the
   Overview, marks on the medication's span in the Timeline's and the Medications tab's lane, and a row under the Labs
   charts when "Doses logged" is ticked (#192's "Show on charts"). A dose is shown by its
   shape as well as its words (taken ●, taken late ◆, skipped ○), never by colour alone.
   It keeps what the person says happened. Nothing here says a dose was due or should be taken: counts are of the
   doses logged ("12 of 14 logged doses taken"), or with a schedule of the doses it gave so far ("9 of 14 scheduled
   doses taken", #1095), plain counts. Owners and editors log, correct and remove typed doses.
   Plain script, loaded in order by index.html after meds.js; all files share one global scope. */
"use strict";
const DOSE_ST = [["taken", "Taken"], ["late", "Taken late"], ["skipped", "Skipped"]];
const DOSE_LABEL = Object.fromEntries(DOSE_ST);
let DOSES = [];   // typed and the phone's, oldest first: {id (typed) | null, key, name, t, ts, status, note, slot, amount, unit, phone, app, dose}

function medLogLoad() {
  const typed = (Array.isArray(DATA.doses) ? DATA.doses : []).filter(d => d && DOSE_LABEL[d.status] && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(d.t || ""))
    .map(d => ({...d, key: d.med, ts: zParse(d.t), phone: false}));
  const sent = (typeof WATCH === "object" && WATCH && Array.isArray(WATCH.med_doses) ? WATCH.med_doses : [])
    .filter(r => Array.isArray(r) && (r[2] === "taken" || r[2] === "skipped") && r[1] && isFinite(zParse(String(r[0]))))
    .map(r => ({id: null, key: medKeyOf(r[1]), name: String(r[1]), t: String(r[0]), ts: zParse(String(r[0])), status: r[2], note: "",
      dose: typeof r[3] === "number" ? `${r[3]} ${r[4] || ""}`.trim() : "", phone: true, app: r[5] || "phone"}));
  DOSES = [...typed, ...sent].filter(d => isFinite(d.ts)).sort((a, b) => a.ts - b.ts);
  medLogControls();
}
const dosesOf = m => DOSES.filter(d => d.key === m.key);
const doseWhen = d => fmtDT(d.ts);
/* its amount as said: the phone's as it sent it, a typed one's "2 tablets" (meds.js mrAmt); "" with none */
const doseAmt = d => d.phone ? d.dose : mrAmt(d);
const doseSay = d => `${DOSE_LABEL[d.status]}, ${d.name}, ${doseWhen(d)}` + (doseAmt(d) ? `, ${doseAmt(d)}` : "");
/* a dose's mark: ● taken, ◆ taken late, ○ skipped (chartkit.js ckDose, #1289) */
const doseShape = (status, x, y, attrs = {}, r = 3) => ckDose(status, x, y, {r, attrs});
const doseIcon = status => el("svg:svg", {class: "doseicon", viewBox: "0 0 12 12", width: 12, height: 12, "aria-hidden": "true"}, doseShape(status, 6, 6, {}, 3.6));

/* ---- counting: weeks from Monday, in this person's zone; counts of what was logged, never of what was expected */
const doseDay = d => isoDay(d.ts);
function weekOf(day) { const ts = dayTs(day), dow = (zdate(ts).getDay() + 6) % 7; return isoDay(ts - dow * DAY); }
function doseCounts(list) {
  const n = s => list.filter(d => d.status === s).length;
  return {logged: list.length, taken: n("taken") + n("late"), late: n("late"), skipped: n("skipped")};
}
/* "12 of 14 logged doses taken (1 late), 2 skipped" (server/med_log.said) */
function doseSaid(c) {
  if (!c.logged) return "No doses logged";
  return `${c.taken} of ${c.logged} logged dose${c.logged === 1 ? "" : "s"} taken` + (c.late ? ` (${c.late} late)` : "") + (c.skipped ? `, ${c.skipped} skipped` : "");
}
function doseWeeks(list) {
  const by = new Map();
  for (const d of list) { const w = weekOf(doseDay(d)); if (!by.has(w)) by.set(w, []); by.get(w).push(d); }
  return [...by.entries()].sort((a, b) => b[0].localeCompare(a[0])).map(([w, ds]) => ({week: w, ...doseCounts(ds)}));
}
const thisWeek = list => list.filter(d => weekOf(doseDay(d)) === weekOf(zToday()));
/* ---- against a schedule (#1095, server/med_log.match and schedule_counts): each scheduled dose with the dose logged
   for it. One logged against a time takes the first of that time on its own day not yet taken (two at 8:00 are two);
   one without (the phone's, or typed in the drawer) one not yet taken within DOSE_WINDOW minutes, either side of
   midnight (#1581: a 23:30 dose taken at 00:10): the nearest of those whose time had come when it was taken (23:50 is
   the 22:30's, not the 00:30's, which would leave 22:30 open), unless one still to come is within DOSE_SOON minutes and
   nearer (with 09:00 and 11:00, 10:50 is the 11:00's: the owner's rule), or none has come; one logged As needed, and
   the rest, are others ("Also") */
const DOSE_WINDOW = 120, DOSE_SOON = 30;
const hmMin = hm => +hm.slice(0, 2) * 60 + +hm.slice(3, 5);
const doseHM = d => { const z = zdate(d.ts); return `${String(z.getHours()).padStart(2, "0")}:${String(z.getMinutes()).padStart(2, "0")}`; };
/* a wall-clock time's minutes: of a day ("YYYY-MM-DD") and its time */
const doseMin = (day, hm) => Date.parse(day + "T00:00:00Z") / 6e4 + hmMin(hm);
/* sched: [{day, at}] of one or more days, in order; ds: the doses, oldest first */
function doseMatch(sched, ds) {
  const got = sched.map(() => null), other = [], later = [];
  for (const d of ds) {   // (oldest first)
    if (!d.slot) { later.push(d); continue; }
    const k = sched.findIndex((s, i) => s.at === d.slot && s.day === doseDay(d) && !got[i]);
    if (k < 0) other.push(d); else got[k] = d;
  }
  for (const d of later) {
    let k = -1;
    if (!d.asneeded) {
      const x = doseMin(doseDay(d), doseHM(d)), to = i => doseMin(sched[i].day, sched[i].at) - x;
      let come = -1, coming = -1;   // the nearest whose time had come, and the nearest still to come
      sched.forEach((s, i) => {
        if (got[i] || Math.abs(to(i)) > DOSE_WINDOW) return;
        if (to(i) <= 0) { if (come < 0 || -to(i) < -to(come)) come = i; } else if (coming < 0 || to(i) < to(coming)) coming = i;
      });
      k = coming >= 0 && (come < 0 || to(coming) <= DOSE_SOON && to(coming) < -to(come)) ? coming : come;
    }
    if (k < 0) other.push(d); else got[k] = d;
  }
  return {got, other};
}
/* (#1581) a medication's scheduled doses on the days ("YYYY-MM-DD", one after another) matched with its doses logged,
   the day before them and the day after matched too, so a dose taken across midnight is the one it's nearest:
   {sched: those days' [{day, at, amount, unit}], got: [the dose logged for each, or null], other: the doses logged on
   those days that aren't one of them, away: [{d, s}] those logged on those days for the day before's or after's s} */
function doseMatchDays(m, days) {
  const shift = (day, n) => new Date(Date.parse(day + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10), on = new Set(days);
  const around = [shift(days[0], -1), ...days, shift(days.at(-1), 1)], near = new Set(around);
  const all = around.flatMap(day => mrDoses(m, day).map(s => ({...s, day})));
  const {got, other} = doseMatch(all, dosesOf(m).filter(d => near.has(doseDay(d))));
  const mine = all.map((s, i) => i).filter(i => on.has(all[i].day));
  return {sched: mine.map(i => all[i]), got: mine.map(i => got[i]), other: other.filter(d => on.has(doseDay(d))),
    away: all.flatMap((s, i) => !on.has(s.day) && got[i] && on.has(doseDay(got[i])) ? [{d: got[i], s}] : [])};
}
/* "for yesterday's 11:30 PM", "for 12:30 AM tomorrow": the other day's scheduled dose s a dose logged on day was for */
const doseFor = (s, day) => s.day < day ? `for yesterday's ${mrTime(s.at)}` : `for ${mrTime(s.at)} tomorrow`;
/* {scheduled, taken (late ones too), late, skipped, other} of a medication's doses on the days ("YYYY-MM-DD", one after
   another) up to today: each of its schedule's counted once its time has come or a dose is logged for it; other:
   those logged that aren't one */
function doseSched(m, days) {
  const n = {scheduled: 0, taken: 0, late: 0, skipped: 0, other: 0}, today = zToday(), now = `${today}T${doseHM({ts: Date.now()})}`;
  const {sched, got, other} = doseMatchDays(m, days);
  n.other = other.filter(d => doseDay(d) <= today).length;
  sched.forEach((s, i) => {
    const d = got[i];
    if (s.day > today || (!d && `${s.day}T${s.at}` > now)) return;
    n.scheduled++;
    if (d) { n.taken += d.status !== "skipped"; n.late += d.status === "late"; n.skipped += d.status === "skipped"; }
  });
  return n;
}
/* "9 of 14 scheduled doses taken (1 late), 2 skipped; 1 other dose logged" (server/med_log.said_scheduled); with none,
   "No scheduled doses this week" (the server's "in this period") */
function doseSchedSaid(c) {
  return (!c.scheduled ? "No scheduled doses this week" : `${c.taken} of ${c.scheduled} scheduled dose${c.scheduled === 1 ? "" : "s"} taken` + (c.late ? ` (${c.late} late)` : "")
    + (c.skipped ? `, ${c.skipped} skipped` : "")) + (c.other ? `; ${c.other} other dose${c.other === 1 ? "" : "s"} logged` : "");
}
const weekDays = () => { const w = dayTs(weekOf(zToday())); return [...Array(7)].map((_, i) => isoDay(w + i * DAY)); };
/* this week's line for medications: of those with a schedule, the doses taken of those it gave so far, and how many
   others were logged; with none, what was logged ("This week: 12 of 14 logged doses taken") */
function doseWeekSaid(meds) {
  const timed = meds.filter(m => mrOf(m).some(r => !r.asneeded)), keys = new Set(timed.map(m => m.key));
  const rest = thisWeek(DOSES.filter(d => meds.some(m => m.key === d.key) && !keys.has(d.key)));
  if (!timed.length) return "This week: " + doseSaid(doseCounts(rest));
  const days = weekDays(), n = timed.map(m => doseSched(m, days)).reduce((a, c) => { for (const k in a) a[k] += c[k]; return a; });
  n.other += rest.length;
  return (n.scheduled ? "This week: " : "") + doseSchedSaid(n);
}

/* ---------------------------------------------------------------- the medication's drawer: its log */
function medLogSection(m) {
  const ds = dosesOf(m), write = canEdit(), cur = mrCurrent(m), timed = mrOf(m).some(r => !r.asneeded);
  if (!ds.length && !(write && cur) && !timed) return [];
  const out = [el("div", {class: "sect", text: "Doses logged"})];
  const week = (ds.length || timed) && el("p", {class: "dose-week", text: doseWeekSaid([m])});
  if (ds.length) out.push(el("div", {class: "dose-cal"}, ...doseCal(ds, week)));   // the weeks' calendar beside the words (#1290)
  else if (week) out.push(week);
  if (ds.length) {
    const weeks = doseWeeks(ds).slice(0, 8);
    out.push(scrollBox({class: "tablewrap", "aria-label": "Doses logged, week by week", style: {maxHeight: "none"}},
      el("table", {class: "data doseweeks"}, el("thead", {}, el("tr", {}, ["Week of", "Logged", "Taken", "Of them late", "Skipped"].map(h => el("th", {scope: "col", text: h})))),
        el("tbody", {}, weeks.map(w => el("tr", {}, el("td", {text: fmtD(dayTs(w.week))}), el("td", {text: w.logged}), el("td", {text: w.taken}),
          el("td", {text: w.late}), el("td", {text: w.skipped})))))));
    const list = el("ul", {class: "doselist"}), more = el("button", {class: "btn small", type: "button", hidden: true, "data-whole": ""});   // shown whole: kept so when drawn again (drawer.js drawerKeep)
    const newest = [...ds].reverse(), FEW = 10;
    let all = false;
    const draw = () => {
      list.replaceChildren(...(all ? newest : newest.slice(0, FEW)).map(d => el("li", {class: "dose-item"},
        doseIcon(d.status),
        el("span", {class: "dose-says"}, el("b", {text: DOSE_LABEL[d.status]}), " · " + doseWhen(d) + (doseAmt(d) ? ` · ${doseAmt(d)}` : "")),
        el("span", {class: "dose-src", text: d.phone ? `From ${d.app}` : `Logged by ${d.by || "someone"}` + (d.slot ? ` · scheduled at ${mrTime(d.slot)}` : "")}),
        d.note ? el("span", {class: "dose-note", text: d.note}) : null,
        write && !d.phone ? el("span", {class: "mr-acts needs-server"},
          el("button", {class: "btn small", type: "button", text: "Edit", "aria-label": "Edit the dose " + doseSay(d), onclick: () => doseForm(m, d)}),
          el("button", {class: "btn small", type: "button", text: "Remove", "aria-label": "Remove the dose " + doseSay(d), onclick: async () => {
            if (!await ask({title: "Remove this dose from the log?", message: doseSay(d) + ".", action: "Remove", danger: true})) return;
            doseSend(`/${d.id}`, {method: "DELETE"}, msg, {med: m.key});
          }})) : null)));
      more.hidden = newest.length <= FEW;
      more.textContent = all ? "Show fewer" : `Show all ${newest.length}`; more.dataset.whole = all ? "1" : "";
    };
    more.onclick = () => { all = !all; draw(); };
    draw();
    out.push(list, more);
  }
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  if (write && cur) out.push(el("div", {class: "btns"}, el("button", {class: "btn needs-server", type: "button", text: "Log a dose", onclick: () => doseForm(m, null)})));
  out.push(el("p", {class: "hint", text: "What was logged, as it was said: taken, taken late or skipped. A record kept for the person, not medical advice."}), msg);
  return out;
}

/* (#1290) a medication's last 8 weeks of its log as a calendar (chartkit.js ckCalendar), beside week, this week's words
   (doseWeekSaid), with how many days have a dose logged and the calendar's key under them: a day's cell darker for more
   doses logged as taken that day (taken late too: 1, 2, 3 or more), never by what a schedule gave; a day with none, or
   only skipped, the empty cell, its tooltip saying what was logged. To today, or to its last dose where that's older.
   -> [the calendar, its words] */
const DOSE_CAL = 56;
function doseCal(ds, week) {
  const today = dayTs(zToday()), last = dayTs(doseDay(ds.at(-1))), b = last >= today - (DOSE_CAL - 1) * DAY ? today : last, a = b - (DOSE_CAL - 1) * DAY;
  const lo = isoDay(a), hi = isoDay(b), days = new Map();
  for (const d of ds) { const k = doseDay(d); if (k >= lo && k <= hi) (days.get(k) || days.set(k, []).get(k)).push(d); }
  const said = `Doses logged on ${days.size} of the ${DOSE_CAL} days from ${fmtD(a)} to ${fmtD(b)}`;
  const tip = (t, v) => { const c = doseCounts(v); return [el("b", {text: fmtD(t)}), el("br"),
    [c.taken && `${c.taken} taken` + (c.late ? ` (${c.late} late)` : ""), c.skipped && `${c.skipped} skipped`].filter(Boolean).join(", ")]; };
  return [ckCalendar(days, a, b, {level: v => Math.min(3, doseCounts(v).taken), tip, label: said + "; a day darker for more doses taken."}),
    el("div", {class: "dose-cal-says"}, ...present(week), el("p", {class: "hint", text: said + "."}),
      el("div", {class: "ov-cal-key", "aria-hidden": "true"}, el("i", {class: "l0"}), "None taken · Taken", ...[1, 2, 3].map(i => el("i", {class: "l" + i})), "1, 2, 3+"))];
}

/* the log / correct form, in the drawer. d: the dose (null: a new one); preset: {status, slot, amount, unit, asneeded} */
function doseForm(m, d, preset = {}) {
  if (drawerHeld(doseForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const body = drawerHead("med", d ? "Correct a dose" : "Log a dose", m.name);
  drawerStill = () => MEDS.some(x => x.key === m.key);   // the medication's import undone: closed (app.js, #517)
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
  const date = el("input", {type: "date", id: id("date"), required: true, max: zToday()}), time = el("input", {type: "time", id: id("time"), required: true});
  date.value = d ? d.t.slice(0, 10) : zToday(); time.value = d ? d.t.slice(11, 16) : hhmm;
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
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); openMedication(m); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  form.onsubmit = ev => {
    ev.preventDefault();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date.value) || !/^\d{2}:\d{2}/.test(time.value)) { sayIn(msg, "Give the date and time.", true); (date.value ? time : date).focus(); return; }
    const n = mrNum(amt.value);
    if (Number.isNaN(n)) { sayIn(msg, "The amount isn't a number above 0.", true); amt.setAttribute("aria-invalid", "true"); amt.addEventListener("input", () => amt.removeAttribute("aria-invalid"), {once: true}); amt.focus(); return; }
    const out = {med: m.key, t: `${date.value}T${time.value.slice(0, 5)}`, status, note: note.value, slot: d ? d.slot : preset.slot || null, amount: n, unit: unit.value.trim(), asneeded: d ? !!d.asneeded : !!preset.asneeded};
    doseSend(d ? `/${d.id}` : "", {method: d ? "PUT" : "POST", body: JSON.stringify(out)}, msg, {med: m.key});
  };
  body.append(form);
  showDrawer();
  seg.querySelector("[aria-checked=true]").focus({preventScroll: true});
}
/* every change: the reply's dose put in the records in place (store.js, #271), which draws again what shows the
   doses (today's, the lanes, the charts), and the medication's drawer drawn again (after: {med}); logged from today's
   doses (after: {row, say}, its row's data-dose-row and what was logged, said, in the tab shown: the Medications tab's or the Overview's, #275), focus
   goes to the row's medication once its buttons are gone, and what was logged is said in a toast with Undo (doseUndo,
   #1226) */
async function doseSend(path, opts, msg, after) {
  const free = drawerBusy(msg), at = drawerNow();
  if (!free) return;   // (its save on its way already: not logged twice)
  sayIn(msg, "Saving…");
  let r, j;
  const pid = PROFILE.id;
  try { r = await api(`profiles/${pid}/medications/doses${path}`, opts); j = await r.json().catch(() => ({})); }
  catch (err) { free(); sayIn(msg, "Couldn't reach the server: " + err.message, true); return; }
  free();
  if (r.status === 409 && after.row) return doseNewDay();   // (#1206) logged on a day's list after it ended
  if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`, true); return; }
  // saved from the drawer (its form, msg's, forgotten: drawer.js); drawn again only if it still shows what it was sent
  // from, not over a form opened meanwhile (review round 3: Log a dose, opened while a Remove was on its way)
  const same = after.med && drawerSaved(msg, at);
  storePut("doses", j);
  if (same) medAgain(MEDS.find(x => x.key === after.med));
  else if (!document.activeElement || document.activeElement === document.body) {
    // (#1547) on an "Any time" row now offering Log another dose, that; else the row's medication
    const r = document.querySelector(`#view-${state.tab} [data-dose-row="${CSS.escape(after.row)}"]`);
    (r?.querySelector(".dose-again") || r?.querySelector(".dose-med"))?.focus({preventScroll: true});
  }
  // the toast says what was logged: "Saving…" taken out of the line and the status line, not left there once saved
  if (after.row && opts.method === "POST" && j.id != null) { sayIn(msg, ""); return doseUndo(pid, j.id, after); }
  announce(opts.method === "DELETE" ? "Dose removed from the log." : after.say ? `Logged. ${after.say}.` : "Dose logged.");
}
/* (#1226) a dose logged with one click on today's doses, said in a toast with Undo: a mis-tapped Skipped or Taken taken
   back where it was tapped, not in the medication's drawer. Undo removes the dose it made (pid: the profile it was
   logged for) and gives focus back to its row, its buttons there again; one the server can't remove says why in the
   toast. A toast with an action stays until it's used or dismissed (util.js), so each dose's replaces the one before
   (DOSE_TOAST): only the latest dose's Undo stays, never a stack of them over the list on a phone */
let DOSE_TOAST = null;
function doseUndo(pid, id, {row, say}) {
  DOSE_TOAST?.close();
  DOSE_TOAST = toast(`Logged. ${say}.`, {action: "Undo", onAction: async () => {
    const r = await api(`profiles/${pid}/medications/doses/${id}`, {method: "DELETE"}), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `the server said ${r.status}`);
    if (PROFILE.id === pid) storePut("doses", j);
    document.querySelector(`#view-${state.tab} [data-dose-row="${CSS.escape(row)}"] .dose-med`)?.focus({preventScroll: true});
    announce("Undone: the dose is gone from the log.");
  }});
}

/* ---------------------------------------------------------------- today's doses: the Medications tab's and the Overview's
   For each current medication: a row for each dose its schedule gives today (#1095, meds.js mrDoses: every line whose
   days have today, between from and its end), two at one time two, each with its amount, logged one by one; a row
   As needed when its schedule has that line (Log a dose, with its usual amount); else one row when it has no schedule
   ("Any time"). Each logged dose of today beside the scheduled one it is (doseMatch: logged against its time, or the
   phone's within DOSE_WINDOW of it), the rest in an "Also" row after the medication's last (in its As needed row, with
   one). The rows in order of their times, those with none last. Owners and editors log with one click (Taken: the
   dose's own time, #1361; Taken late, Skipped and a dose with no time: now; the amount the schedule's); viewers see what was logged, or that nothing was. None for a profile without
   current medications. A card: id and head, its own (the Medications tab's Today, #275: medications.js), else the
   Overview's.
   few (the Overview's, #440, so Upcoming stays on a phone's first screen): each row with nothing logged one line, Taken
   its one button and Taken late and Skipped under its ⋯ (one with doses logged wraps them under its name, as the
   Medications tab's do: .logged, #468); and only that many rows, from the latest scheduled time that has come (the
   first while none has), the number left out in the card's data-more (the Overview links to the rest). Without few
   (the Medications tab's, #1291), all three buttons, and on a phone the same one line as the Overview's: Taken late
   and Skipped (.dose-wide) give way to the ⋯ (.dose-narrow) by the page's width, app.css, with no row left out */
/* (#1206) the day today's doses were drawn for: when the person's day changes (their midnight passed with the page
   open, or it's brought back the next morning) they're drawn again, for the new day; and a tap on a list drawn for a
   day that's over logs nothing (doseNewDay: drawn again, said) */
let DOSE_DAY = null;
function doseNewDay(quiet) {
  DOSE_DAY = null;
  storeChanged("medications");
  if (!quiet) toast("It's a new day: today's doses are shown again, and nothing was logged. Log a dose from the day before on its medication's page.");
}
const doseDayCheck = () => { if (DOSE_DAY && zToday() !== DOSE_DAY) doseNewDay(true); };
setInterval(doseDayCheck, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) doseDayCheck(); });
const DOSE_NTH = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"];
function todayDoses({id = "ovDoses", head = el("h3", {text: "Today's medication doses"}), few = 0} = {}) {
  const write = canEdit(), today = zToday();
  const cur = MEDS.filter(mrStarted);   // (#1359) one not started yet: not today's
  let shown = DOSES.some(d => doseDay(d) === today);   // something logged on the list (#1581: or the evening before, for today's)
  if (!cur.length) return null;
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  // offline (offline.js: the kept copy, read-only) the buttons stay, each saying why it does nothing, as Add's Log a dose does
  const away = typeof OFFLINE !== "undefined" && OFFLINE.on, off = away ? {"aria-disabled": "true", "data-tip": "Needs the server: you're offline"} : {};
  DOSE_DAY = today;
  // s: the scheduled dose ({at, amount, unit}) or null; row: its row's data-dose-row, where focus goes once it's logged.
  // (#1206) the day is the tap's, its day and its time read from one instant; a tap on a day's list after that day
  // ended (the page left open past midnight) logs nothing: the list is drawn again for the new day, and the server
  // refuses one whose day isn't the list's (day) too. (#1361) Taken on a scheduled dose is at the dose's own time (a
  // carer catching up at 4:52 PM logs the 8:00 AM dose at 8:00 AM), or the tap's where that's earlier (taken ahead of
  // it); Taken late, Skipped and a dose with no time are at the tap's
  const log = (m, status, s, row, what) => {
    if (away) return;
    const at = Date.now(), now = doseHM({ts: at}), hm = status === "taken" && s && s.at < now ? s.at : now, t = `${isoDay(at)}T${hm}`;
    if (t.slice(0, 10) !== today) return doseNewDay();
    doseSend("", {method: "POST", body: JSON.stringify({med: m.key, t, day: today, status, slot: s ? s.at : null, note: "",
      amount: s ? s.amount ?? null : null, unit: s ? s.unit || "" : ""})}, msg, {row, say: `${DOSE_LABEL[status]}: ${what}`});
  };
  const btn = (st, t, m, s, row, what, cls = "") => el("button", {class: ("btn small " + cls).trim(), type: "button", text: t, "aria-label": `${t}: ${what}`, ...off, onclick: () => log(m, st, s, row, what)});
  const quick = (m, s, row, what) => el("span", {class: "dose-quick", role: "group", "aria-label": `Log ${what}`},
    btn("taken", "Taken", m, s, row, what), ...(few ? [] : DOSE_ST.slice(1).map(([st, t]) => btn(st, t, m, s, row, what, "dose-wide"))),
    doseMore(what, off, st => log(m, st, s, row, what), few ? "" : "dose-narrow"));
  // (#1547) an "Any time" row with a dose logged today: Log another dose alone (Taken, Taken late and Skipped still
  // there read as if the tap hadn't registered, so a second tap logged a second dose; and Skipped is for one not taken),
  // Log a dose while the only ones logged were skipped
  const another = (m, row, ds) => { const t = ds.some(d => d.status !== "skipped") ? "Log another dose" : "Log a dose";
    return el("button", {class: "btn small dose-again", type: "button", text: t, "aria-label": `${t}: ${m.name}`, ...off, onclick: () => log(m, "taken", null, row, m.name)}); };
  // (#1581) one logged the evening before, for today's 00:30, says so: "Taken · yesterday 11:50 PM"
  const logged = (d, s) => el("span", {class: "dose-done"}, doseIcon(d.status), [DOSE_LABEL[d.status], (doseDay(d) < today ? "yesterday " : "") + fmtTime(d.ts),
    doseAmt(d), s && doseFor(s, today)].filter(Boolean).join(" · ") + (d.phone ? ` · from ${d.app}` : ""));
  const none = () => el("span", {class: "hint", text: "Nothing logged"});
  const rows = [];   // [its time, its row]
  for (const m of cur) {
    // (#1581) yesterday's and tomorrow's matched too: a dose logged today for one of theirs is listed under Also, saying which
    const {sched, got, other: rest, away: theirs} = doseMatchDays(m, [today]), need = mrAsNeeded(m, today);
    shown ||= got.some(Boolean);
    const other = [...rest, ...theirs.map(x => x.d)], also = () => [...rest.map(d => logged(d)), ...theirs.map(x => logged(x.d, x.s))];
    const open = () => el("button", {class: "cell-btn dose-med", type: "button", text: m.name, "data-tip": "Its details and log", onclick: () => openMedication(m)});
    const nth = {}, at = {};
    for (const s of sched) at[s.at] = (at[s.at] || 0) + 1;
    sched.forEach((s, k) => {
      const n = nth[s.at] = (nth[s.at] || 0) + 1, row = m.key + " " + s.at + (n > 1 ? " " + n : ""), amt = mrAmt(s), d = got[k];
      // two at one time say which, their buttons' names and what's said once logged not alike (#1095's check)
      const what = `${m.name}, ${amt ? amt + " at " : ""}${mrTime(s.at)}` + (at[s.at] > 1 ? `, ${DOSE_NTH[n - 1] || n} of ${at[s.at]}` : "");
      rows.push([s.at, el("li", {class: "dose-today" + (d ? " logged" : ""), "data-dose-row": row},
        el("span", {class: "dose-slot"}, mrTime(s.at), ...(amt ? [el("br"), amt] : [])), open(),
        d ? el("span", {class: "dose-got"}, logged(d)) : write ? quick(m, s, row, what) : none())]);
    });
    const last = (sched.at(-1)?.at || "") + "~";
    if (need) {   // As needed (#1095): Log a dose, its usual amount to start with; what was logged beside it
      const amt = mrAmt(need.dose);
      rows.push([last, el("li", {class: "dose-today" + (other.length ? " logged" : ""), "data-dose-row": m.key + " "},
        el("span", {class: "dose-slot"}, "As needed", ...(amt ? [el("br"), amt] : [])), open(),
        write || other.length ? el("span", {class: "dose-got"}, ...also(), write ? el("button", {class: "btn small", type: "button", text: "Log a dose",
          "aria-label": `Log a dose: ${m.name}, as needed`, ...off, onclick: () => away || doseForm(m, null, {amount: need.dose?.amount, unit: need.dose?.unit, asneeded: true})}) : null) : none())]);
    } else if (!sched.length || other.length) rows.push([last, el("li", {class: "dose-today" + (other.length ? " logged" : ""), "data-dose-row": m.key + " "},
      el("span", {class: "dose-slot", text: sched.length ? "Also" : "Any time"}), open(),
      write || other.length ? el("span", {class: "dose-got"}, ...also(), !write ? null
        : sched.length || !other.length ? quick(m, null, m.key + " ", m.name) : another(m, m.key + " ", other)) : none())]);
  }
  if (!write && !shown) rows.length = 0;   // a viewer's, with nothing logged: the hint says so
  // by time ("HH:MM"), its Also after its medication's last ("HH:MM~"), those with none last ("~"); stable, so a
  // medication's own keep their order
  rows.sort((a, b) => (a[0] > b[0]) - (a[0] < b[0]));
  let from = 0, n = rows.length;
  if (few && rows.length > few) {
    const hm = doseHM({ts: Date.now()}), came = rows.filter(r => r[0].length === 5 && r[0] <= hm).at(-1);
    from = Math.min(came ? rows.findIndex(r => r[0] === came[0]) : 0, rows.length - few); n = few;
  }
  return el("div", {class: "card", id, "data-more": rows.length - n || null}, head,
    el("p", {class: "hint", text: !write ? (shown ? "What was logged for today." : "Nothing logged today.") : away ? "Logging a dose needs the server: you're offline."
      : "For your own record: taken, late or skipped."}),
    rows.length ? el("ul", {class: "doselist today" + (few ? " few" : "")}, ...rows.slice(from, from + n).map(r => r[1])) : null,
    el("p", {class: "dose-week", text: doseWeekSaid(cur)}),
    aboutWords({name: "today's medication doses"}, `The times and amounts are those of the schedule set on each medication (its details, ${id === "ovDoses" ? "on the Medications tab" : "below"}). This keeps what is logged, nothing more. Doses logged in Apple Health's Medications come with the phone's data when Health Auto Export sends them, each beside the scheduled dose within two hours of it. This isn't medical advice.`),   // (#447: on the Medications tab, they're below it; one name on both, #460)
    msg);
}

/* the Overview's ⋯ beside Taken (#440): Taken late and Skipped in a menu (nav.js SgNav.menu, as Settings' row menus);
   offline (off), the button alone, saying why. log(status) logs it; cls: a class on what's returned (#1291: the
   Medications tab's, only on a phone) */
let doseMenus = 0;
function doseMore(what, off, log, cls = "") {
  const id = "doseMore" + (++doseMenus), live = !off["aria-disabled"];
  const btn = el("button", {class: "btn small dose-more", type: "button", "aria-label": `Taken late or skipped: ${what}`, "data-tip": "Taken late or skipped", ...off,
    ...(live ? {"aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id} : {})}, icon("ellipsis"));
  if (!live) { if (cls) btn.classList.add(cls); return btn; }
  const list = el("div", {class: "menu-list", id, role: "menu", "aria-label": `Log ${what}`}, ...DOSE_ST.slice(1).map(([s, t]) =>
    el("button", {class: "menu-item", role: "menuitem", type: "button", tabindex: "-1", text: t, onclick: () => log(s)})));
  return SgNav.menu({btn, list, wrap: el("span", {class: ("menu " + cls).trim()}, btn, list)}).wrap;
}

/* ---------------------------------------------------------------- the Timeline: marks on each medication's span */
/* its doses logged as the lane draws them (chartkit.js ckLane, #1289): each with what it opens, its place in DOSES */
const medLaneDoses = m => dosesOf(m).map(d => { const i = DOSES.indexOf(d); return {ts: d.ts, status: d.status, id: i, attrs: {"data-med": m.i, "data-dose": i}}; });
/* a dose's tooltip; is (#1289) the doses of one mark where the lane drew a run of them as one (ckDoseRuns): how many,
   from when to when, each kind counted, as the records say them */
function doseTip(m, i, ev, is = null) {
  const ds = (is || [i]).map(j => DOSES[j]).filter(Boolean), d = ds[0]; if (!d) return hideTip();
  if (ds.length > 1) {
    const c = doseCounts(ds), last = ds.at(-1);
    return showTip([el("div", {class: "v", text: `${ds.length} doses logged`}), el("div", {class: "s", text: `${m.name} · ${doseWhen(d)} – ${doseWhen(last)}`}),
      el("div", {class: "s", text: [c.taken - c.late && `${c.taken - c.late} taken`, c.late && `${c.late} taken late`, c.skipped && `${c.skipped} skipped`].filter(Boolean).join(", ")}),
      el("div", {class: "s", text: "Each in the medication's drawer"})], ev);
  }
  showTip([el("div", {class: "v", text: DOSE_LABEL[d.status]}), el("div", {class: "s", text: `${m.name} · ${doseWhen(d)}`}),
    d.note ? el("div", {class: "s", text: d.note}) : null, el("div", {class: "s", text: d.phone ? `From ${d.app}` : "Logged in Sanguity"})], ev);
}

/* ---------------------------------------------------------------- Labs: one row of doses on the event track, when ticked */
let dosesOnCharts = false;
try { dosesOnCharts = localStorage.getItem("sg-doses-charts") === "1"; } catch (e) {}
const dosesInWindow = () => dosesOnCharts && state.cats.has("med") ? DOSES.filter(d => d.ts >= state.from && d.ts <= state.to) : [];
CHART_LAYERS.push({
  name: "Doses logged", short: "Doses",
  space: () => dosesInWindow().length ? 18 * ckK() : 0,
  rows: () => dosesInWindow().map(d => { const m = MEDS.find(m => m.key === d.key); return [d.ts, "Dose logged", doseSay(d), m && (() => openMedication(m)), "med"]; }),
  draw(g, x, top, R, L) {
    const y = top + 9 * ckK();
    for (const d of dosesInWindow()) {
      const dx = x(d.ts); if (dx < L - 2 || dx > R + 3) continue;
      const m = MEDS.find(m => m.key === d.key);
      const node = doseShape(d.status, dx, y, {tabindex: 0, role: "button", "aria-label": doseSay(d)}, 3.4);
      node.addEventListener("pointermove", ev => { ev.stopPropagation(); if (m) doseTip(m, DOSES.indexOf(d), ev); });
      node.addEventListener("pointerleave", hideTip);
      node.addEventListener("click", ev => { ev.stopPropagation(); hideTip(); if (m) openMedication(m); });
      node.addEventListener("keydown", ev => { if ((ev.key === "Enter" || ev.key === " ") && m) { ev.preventDefault(); openMedication(m); } });
      g.push(node);
    }
  },
});
/* the tick beside Medications under "Show on charts", and its legend: only while there are doses */
function medLogControls() {
  const meds = $("#optMedsLabel"), legend = document.querySelector("#view-labs .legend");
  let box = $("#optDosesLabel"), key = $("#doseLegend");
  if (!DOSES.length) { box?.remove(); key?.remove(); dosesOnCharts = false; return; }
  if (!box && meds) meds.after(box = el("label", {id: "optDosesLabel", class: "toggle"}, el("input", {type: "checkbox", id: "optDoses", checked: dosesOnCharts || null, onchange: ev => {
    dosesOnCharts = ev.target.checked; try { localStorage.setItem("sg-doses-charts", dosesOnCharts ? "1" : "0"); } catch (e) {}
    $("#doseLegend").hidden = !dosesOnCharts; renderCharts(); }}), " Doses logged"));
  if (!key && legend) legend.append(key = el("span", {id: "doseLegend", class: "jlegend", hidden: !dosesOnCharts || null},
    el("svg:svg", {viewBox: "0 0 40 12", width: 40, height: 12, "aria-hidden": "true"}, doseShape("taken", 6, 6), doseShape("late", 20, 6), doseShape("skipped", 34, 6)),
    "Doses logged: ●\u00a0taken, ◆\u00a0taken\u00a0late, ○\u00a0skipped"));   // each mark kept with its words (#355)
}
