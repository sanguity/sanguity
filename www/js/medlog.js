/* Sanguity · the medication log (#235): doses the person says were taken, taken late or skipped, beside the records.
   The records (GET api/profiles/{pid}/data) list the doses typed in as DATA.doses = [{id, med (the medication's key),
   name, t (wall-clock YYYY-MM-DDTHH:MM), status, note, slot (the scheduled time it was logged against), amount, unit,
   by, at, changed, changed_by}] (server/med_log.py); the phone's (Apple Health's Medications, sent by Health Auto Export) come with the
   watch data as WATCH.med_doses = [[time with offset, name, "taken" | "skipped", dosage, units, app]], matched to a
   medication, the records' or your own, by its name (phoneMed) and read only.
   Where they show: the medication's drawer (its log, a weekly count, Log a dose), today's doses (each dose its
   schedule gives today, #1095) on the Medications tab's Today (medications.js, #275), where the log lives, and on the
   Overview, marks on the medication's span in the Timeline's and the Medications tab's lane, and a row under the Labs
   charts when "Doses logged" is ticked (#192's "Show on charts"). A dose is shown by its
   shape as well as its words (taken ●, taken late ◆, skipped ○), never by colour alone.
   It keeps what the person says happened. Nothing here says a dose was due or should be taken: counts are of the
   doses logged ("12 of 14 logged doses taken"), or with a schedule of the doses it gave so far ("9 of 14 scheduled
   doses taken", #1095), plain counts. Owners and editors log, correct and remove typed doses.
   Plain script, loaded in order by index.html after doserow.js and meds.js (its rows and form: doserow.js, household 2);
   all files share one global scope. */
"use strict";
let DOSES = [];   // typed and the phone's, oldest first: {id (typed) | null, key, name, t, ts, status, note, slot, amount, unit, phone, app, dose}

/* the strengths a medication's name or title says, one written two ways alike ("1 mg", "1000 mcg") (server/med_log.strengths),
   each number read by the page's one reader (ranges.js valueRead): "2,5" is 2.5, and of "5/325" and "5-325" the last */
const DOSE_MCG = {g: 1e6, mg: 1e3, mcg: 1, "µg": 1, "μg": 1, ug: 1};
function doseStrengths(text) {
  return new Set([...String(text || "").replace(/(?<=\d),(?=\d{3}(?!\d))/g, "").matchAll(/(\d+(?:(?![%'])\p{Po}\d+)?)\s*(mcg|µg|μg|ug|mg|g|ml|meq|iu|units?|%)(?![a-z])/giu)].map(([, t, u]) => {
    const n = (valueRead(t) || valueRead(t.split(/\D/).at(-1))).x; u = u.toLowerCase();
    return DOSE_MCG[u] ? +(n * DOSE_MCG[u]).toFixed(6) + " mcg" : n + " " + u.replace(/s$/, "");
  }));
}
/* (name, day "YYYY-MM-DD") -> the key of the medication a phone's dose of that name, that day, is of (server/med_log.phone_med):
   the records' by its name's key, your own, whose key is its own, by its name; one taken that day before one that wasn't,
   one only no longer listed since (meds.js medUnlisted: its schedule goes on) taken too; then the one of the strength said
   where the others taken are of another; then one listed that day, then the records' own, then by the strength said, then a
   current one (medRuns), then the one named exactly so; two it fits alike, neither, as which it was isn't known */
function phoneMed(meds) {
  const fits = new Map(), plain = t => String(t || "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  for (const m of meds) for (const k of new Set([m.key, medKeyOf(m.name)])) fits.set(k, [...(fits.get(k) || []), m]);
  const told = (m, name) => { const mine = new Set([m.name, m.spans?.at(-1)?.title, ...(m.spans || []).filter(s => s.open || s.still || s.until).map(s => s.title)].flatMap(t => [...doseStrengths(t)])), said = doseStrengths(name), both = [...mine].filter(x => said.has(x)).length;
    return !mine.size || !said.size ? 1 : both === mine.size && both === said.size ? 2 : both ? 1 : 0; };
  /* 2 taken that day, 1 only no longer listed by then, 0 neither */
  const when = (m, day) => m.spans?.some(s => (s.from || "") <= day && (medRuns(s, day) || day <= (s.to || ""))) ? 2 : m.spans?.length && medUnlisted(m) && m.spans.some(s => (s.from || "") <= day) ? 1 : 0;
  return (name, day) => {
    const k = medKeyOf(name), taken = (fits.get(k) || []).filter(m => when(m, day));
    const only = m => taken.includes(m) && told(m, name) === 2 && !taken.some(o => o !== m && told(o, name));
    const rank = m => 128 * !!when(m, day) + 64 * only(m) + 32 * (when(m, day) === 2) + 16 * (m.key === k) + 4 * told(m, name)
      + 2 * !!m.spans?.some(s => medRuns(s)) + (plain(m.name) === plain(name));
    const best = [...(fits.get(k) || [])].sort((a, b) => rank(b) - rank(a));
    return !best.length || best.length > 1 && rank(best[0]) === rank(best[1]) ? k : best[0].key;
  };
}
/* a phone's amount written out in full, no more than 12 digits of it, as the server says it (med_log.phone_doses) */
const phoneNumber = n => (s => s.includes("e") ? n.toLocaleString("en-US", {useGrouping: false, maximumSignificantDigits: 12}) : s)(String(+n.toPrecision(12)));
function medLogLoad() {
  const of = phoneMed(MEDS);
  const typed = (Array.isArray(DATA.doses) ? DATA.doses : []).filter(d => d && DOSE_LABEL[d.status] && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(d.t || ""))
    .map(d => ({...d, key: d.med, ts: zParse(d.t), phone: false}));
  const sent = (typeof WATCH === "object" && WATCH && Array.isArray(WATCH.med_doses) ? WATCH.med_doses : [])
    .filter(r => Array.isArray(r) && (r[2] === "taken" || r[2] === "skipped") && r[1] && isFinite(zParse(String(r[0]))))
    .map(r => ({id: null, key: of(r[1], isoDay(zParse(String(r[0])))), name: String(r[1]), t: String(r[0]), ts: zParse(String(r[0])), status: r[2], note: "",
      dose: typeof r[3] === "number" ? `${phoneNumber(r[3])} ${r[4] || ""}`.trim() : "", phone: true, app: r[5] || "phone"}));
  DOSES = [...typed, ...sent].filter(d => isFinite(d.ts)).sort((a, b) => a.ts - b.ts);
  medLogControls();
}
const dosesOf = m => DOSES.filter(d => d.key === m.key);
const doseWhen = d => fmtDT(d.ts) + zoneElse(d.tz);
const doseSay = d => `${DOSE_LABEL[d.status]}, ${d.name}, ${doseWhen(d)}` + (doseAmt(d) ? `, ${doseAmt(d)}` : "");

/* ---- counting: weeks from Monday, in this person's zone; counts of what was logged, never of what was expected */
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
function doseMatchDays(m, days, lines = mrOf(m), ds = dosesOf(m)) {
  const shift = (day, n) => new Date(Date.parse(day + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10), on = new Set(days);
  const around = [shift(days[0], -1), ...days, shift(days.at(-1), 1)], near = new Set(around);
  const all = around.flatMap(day => mrDoses(m, day, lines).map(s => ({...s, day})));
  const {got, other} = doseMatch(all, ds.filter(d => near.has(doseDay(d))));
  const mine = all.map((s, i) => i).filter(i => on.has(all[i].day));
  return {sched: mine.map(i => all[i]), got: mine.map(i => got[i]), other: other.filter(d => on.has(doseDay(d))),
    away: all.flatMap((s, i) => !on.has(s.day) && got[i] && on.has(doseDay(got[i])) ? [{d: got[i], s}] : [])};
}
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

/* the log / correct form, in the drawer (doserow.js doseSheet). d: the dose (null: a new one); preset: {status, slot,
   amount, unit, asneeded} */
function doseForm(m, d, preset = {}) {
  if (drawerHeld(doseForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const body = drawerHead("med", d ? "Correct a dose" : "Log a dose", m.name);
  drawerStill = () => MEDS.some(x => x.key === m.key);   // the medication's import undone: closed (app.js, #517)
  const held = DOSES, knew = doseKnew(day => doseSeen(held, m.key, day), day => dosePhoneSeen(held, m.key, day));   // (#1669) what the page held as the form opened
  const {form, first} = doseSheet({med: m, d, preset, zones: mrOf(m).filter(r => !r.asneeded).map(r => r.tz), send: (out, msg) => doseSend(d ? `/${d.id}` : "",
      {method: d ? "PUT" : "POST", body: JSON.stringify(d ? {...out, was: d.rev} : {...out, seen: knew.seen(out.t.slice(0, 10)), ...doseSentSeen(knew.phone(out.t.slice(0, 10)))})}, msg, {med: m.key, named: knew.named, again: d && (() => {   // refused: someone corrected it since (stale.py), or removed it
        const now = MEDS.find(x => x.key === m.key), dose = DOSES.find(x => x.id === d.id);
        if (now && dose) doseForm(now, dose); else if (now) openMedication(now); else closeDrawer(); })}),
    cancel: ev => { drawerForget(ev.target); openMedication(m); }});   // (Cancel: what's typed is given up, drawer.js)
  body.append(form);
  showDrawer();
  first.focus({preventScroll: true});
}
/* (#1669) a medication's doses among ds that a dose logged on a day says the person was shown: the day's, and (#2060) of
   the day before's and after's those that count across midnight (server/med_log.unseen). doseDrawn: what Today's rows
   draw, one given for a time of the day's. doseHeld: what the drawer lists, for its form, where they're near enough to
   matter: within DOSE_NEAR of the day, or given for a time within DOSE_WINDOW of it (the 12:00 AM's, taken late at 9) */
const DOSE_NEAR = 360, doseOn = d => d.phone ? doseDay(d) : d.t.slice(0, 10);
function doseDrawn(ds, key, day) {
  const m = MEDS.find(x => x.key === key), mine = ds.filter(d => d.key === key), got = new Set(m ? doseMatchDays(m, [day], mrToday(m), mine).got : []);
  return mine.filter(d => doseOn(d) === day || got.has(d));
}
function doseHeld(ds, key, day) {
  const m = MEDS.find(x => x.key === key), mine = ds.filter(d => d.key === key), from = doseMin(day, "00:00"), beside = (x, by) => x >= from - by && x <= from + 1440 + by;
  const days = [-1, 0, 1].map(n => new Date(Date.parse(day + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10)), {sched, got} = m ? doseMatchDays(m, days, mrOf(m), mine) : {sched: [], got: []};
  const given = new Set(got.filter((d, i) => d && beside(doseMin(sched[i].day, sched[i].at), DOSE_WINDOW)));
  return mine.filter(d => doseOn(d) === day || given.has(d) || beside(doseMin(doseDay(d), doseHM(d)), DOSE_NEAR));
}
/* the ids of the typed ones, and the phone's, which have none, by their minute (doserow.js) */
const doseSeen = (ds, key, day, of = doseHeld) => of(ds, key, day).filter(d => d.id != null).map(d => d.id);
const dosePhoneSeen = (ds, key, day, of = doseHeld) => of(ds, key, day).filter(d => d.phone).map(doseSentAt);
/* (#1669) the profile's typed doses read again and, if they changed, put in the records in place; not over a change that
   came meanwhile, or another profile. One that fails leaves the page as it is */
async function doseRead() {
  const pid = PROFILE.id, was = DATA.doses;
  const j = await api(`profiles/${pid}/medications/doses`, background()).then(r => r.ok ? r.json() : null).catch(() => null);
  if (!Array.isArray(j?.doses) || PROFILE?.id !== pid || DATA.doses !== was || JSON.stringify(j.doses) === JSON.stringify(was || [])) return;
  const now = new Set(j.doses.map(d => d.id));
  storePut("doses", {doses: j.doses, removed: (was || []).map(d => d.id).filter(id => !now.has(id))});
}
/* every change from the drawer: the reply's dose put in the records in place (store.js, #271), which draws again what
   shows the doses (today's, the lanes, the charts), and the medication's drawer drawn again (after: {med}). Today's
   rows log through their own list (doserow.js doseList, household 2) */
async function doseSend(path, opts, msg, after) {
  const free = drawerBusy(msg), at = drawerNow();
  if (!free) return;   // (its save on its way already: not logged twice)
  sayIn(msg, "Saving…");
  let r, j;
  const pid = PROFILE.id;
  try { r = await api(`profiles/${pid}/medications/doses${path}`, opts); j = await r.json().catch(() => ({})); }
  catch (err) { free(); sayIn(msg, noServer(msg), true); return; }
  free();
  if (r.status === 409 && Array.isArray(j.unseen)) {   // (#1669) said in the form, kept as typed; pressed again, it's logged
    sayIn(msg, j.detail, true);
    after.named?.(j.unseen);
    return doseRead();
  }
  if (!r.ok) {
    const said = typeof j.detail === "string" ? j.detail : `Couldn't save the dose (${r.status}).`;
    if (r.status === 409 && after.again) staleSaid(msg, said, after.again); else sayIn(msg, said, true);
    return;
  }
  // saved from the drawer (its form, msg's, forgotten: drawer.js); drawn again only if it still shows what it was sent
  // from, not over a form opened meanwhile (review round 3: Log a dose, opened while a Remove was on its way)
  const same = after.med && drawerSaved(msg, at);
  if (opts.method === "POST") doseSaved(pid, j);
  storePut("doses", j);
  if (same) medAgain(MEDS.find(x => x.key === after.med));
  announce(opts.method === "DELETE" ? "Dose removed from the log." : "Dose logged.");
}
/* ---------------------------------------------------------------- today's doses: the Medications tab's and the Overview's
   For each current medication, and one no longer listed, or on its last day, with a dose to remind of (meds.js mrToday): a row for each dose its schedule gives today (#1095, meds.js mrDoses: every line whose
   days have today, between from and its end), two at one time two, each with its amount, logged one by one; a row
   As needed when its schedule has that line (Log a dose, with its usual amount); else one row: "Any time" when it has no
   schedule, "Not today" or "Paused" when the one it has gives nothing today (meds.js mrIdle: a weekly one on its other
   days, one that starts later), with nothing to press but its name, so that it never reads as one to take today. Each logged dose of today beside the scheduled one it is (doseMatch: logged against its time, or the
   phone's within DOSE_WINDOW of it), the rest in an "Also" row after the medication's last (in its As needed row, with
   one). The rows in order of their times, those with none last. Owners and editors log with one click (Taken: the
   dose's own time, #1361; Taken late, Skipped and a dose with no time: now; the amount the schedule's); viewers see what was logged, or that nothing was. None for a profile without
   current medications. A card: id and head, its own (the Medications tab's Today, #275: medications.js), else the
   Overview's.
   few (the Overview's, #440, so Upcoming stays on a phone's first screen): each row with nothing logged one line, Taken
   its one button and Taken late and Skipped under its ⋯ (one with doses logged wraps them under its name, as the
   Medications tab's do: .logged, #468); and only that many rows, from the latest scheduled time that has come (the
   first while none has; a viewer's, those with something logged first), the number left out in the card's data-more (the Overview links to the rest). Without few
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
onShownAgain(() => DOSE_DAY && PROFILE && DATA && !document.querySelector("dialog:modal"), () => doseRead());   // (#1669) not under a dialog
function todayDoses({id = "ovDoses", head = el("h3", {text: "Today's medication doses"}), few = 0} = {}) {
  const today = zToday();
  const cur = MEDS.filter(mrOnToday);   // (#1359) one not started yet: not today's
  let shown = DOSES.some(d => doseDay(d) === today);   // something logged on the list (#1581: or the evening before, for today's)
  if (!cur.length) return null;
  // offline (offline.js: the kept copy, read-only) the buttons stay, each saying why it does nothing, as Add's Log a dose does
  const away = typeof OFFLINE !== "undefined" && OFFLINE.on;
  DOSE_DAY = today;
  // the rows (doserow.js): logged for this profile; a reply put in the records only while it's still the one shown
  // (a profile switched while a dose was on its way: never another's doses in its page); focus back in the tab shown
  const open = m => el("button", {class: "cell-btn dose-med", type: "button", text: m.name, "data-tip": "Its details and log", onclick: () => openMedication(m)});
  const pid = PROFILE?.id, L = doseList({pid, role: PROFILE?.role, day: today, away, scope: () => document.querySelector(`#view-${state.tab}`), open,
    sheet: (m, preset) => doseForm(m, null, preset), saved: j => { if (PROFILE && PROFILE.id === pid) storePut("doses", j); }, newDay: doseNewDay,
    seen: key => doseSeen(held, key, today, doseDrawn), seenPhone: key => dosePhoneSeen(held, key, today, doseDrawn), again: doseRead});   // (#1669) which of the day's the person was shown, as Household's
  const write = L.write, rows = [], held = DOSES;   // [its time, its row, {key, li, button, ds: the doses it draws}]
  const add = (time, m, li, button, ds) => rows.push([time, li, {key: m.key, li, button, ds}]);
  for (const m of cur) {
    // (#1581) yesterday's and tomorrow's matched too: a dose logged today for one of theirs is listed under Also, saying which
    const {sched, got, other: rest, away: theirs} = doseMatchDays(m, [today], mrToday(m)), need = mrStarted(m) && mrAsNeeded(m, today);
    shown ||= got.some(Boolean);
    const other = [...rest, ...theirs.map(x => x.d)], also = () => [...rest.map(d => L.logged(d)), ...theirs.map(x => L.logged(x.d, x.s))];
    const nth = {}, at = {};
    for (const s of sched) at[s.at] = (at[s.at] || 0) + 1;
    sched.forEach((s, k) => {
      const n = nth[s.at] = (nth[s.at] || 0) + 1;
      add(s.at, m, L.scheduled(m, s, got[k], {n, of: at[s.at], few}), !got[k], [got[k]]);
    });
    const last = (sched.at(-1)?.at || "") + "~";
    if (need) add(last, m, L.asNeeded(m, need.dose, also()), true, other);   // As needed (#1095): Log a dose, its usual amount to start with; what was logged beside it
    else if (!sched.length && mrIdle(m, today)) add("~~", m, el("li", {class: "dose-today" + (other.length ? " logged" : ""), "data-dose-row": m.key + " "},
      el("span", {class: "dose-slot", text: mrIdle(m, today)}), open(m), other.length ? el("span", {class: "dose-got"}, ...also()) : null, ...L.at(m.key + " ", false)), false, other);
    else if (!sched.length || other.length) add(last, m, el("li", {class: "dose-today" + (other.length ? " logged" : ""), "data-dose-row": m.key + " "},
      el("span", {class: "dose-slot", text: sched.length ? "Also" : "Any time"}), open(m),
      write || other.length ? el("span", {class: "dose-got"}, ...also(), !write ? null
        : sched.length || !other.length ? L.quick(m, null, m.key + " ", m.name, few) : L.another(m, m.key + " ", other)) : L.none(), ...L.at(m.key + " ", write && !sched.length)), !sched.length, other);
  }
  if (!write && !shown) rows.length = 0;   // a viewer's, with nothing logged: the hint says so
  // by time ("HH:MM"), its Also after its medication's last ("HH:MM~"), those with none last ("~"), and after them those with no dose today ("~~"); stable, so a
  // medication's own keep their order
  rows.sort((a, b) => (a[0] > b[0]) - (a[0] < b[0]));
  let pick = rows;
  if (few && rows.length > few) {
    const hm = doseHM({ts: Date.now()}), came = rows.filter(r => r[0].length === 5 && r[0] <= hm).at(-1);
    const from = Math.min(came ? rows.findIndex(r => r[0] === came[0]) : 0, rows.length - few);
    pick = rows.slice(from, from + few);
    if (!write) {   // a viewer's: those with something logged first (the latest), so each is on its own row; then the rest
      const got = rows.filter(r => r[2].ds.some(Boolean)).slice(-few), on = new Set([...got, ...pick.filter(r => !got.includes(r))].slice(0, few));
      pick = rows.filter(r => on.has(r));
    }
  }
  // (#1669) those of rows the Overview leaves out, named on the medication's own
  const made = pick.map(r => r[2]), drawn = new Set(made.flatMap(r => r.ds));
  doseAlso(made, Object.fromEntries([...new Set(made.map(r => r.key))].map(k => [k, held.filter(d => d.key === k && doseDay(d) === today && !drawn.has(d)).sort((a, b) => a.ts - b.ts)])));
  return el("div", {class: "card", id, "data-more": rows.length - pick.length || null}, head,
    el("p", {class: "hint", text: !write ? (shown ? "What was logged for today." : "Nothing logged today.") : away ? "Logging a dose needs the server: you're offline."
      : "For your own record: taken, late or skipped."}),
    rows.length ? el("ul", {class: "doselist today" + (few ? " few" : "")}, ...pick.map(r => r[1])) : null,
    el("p", {class: "dose-week", text: doseWeekSaid(cur)}),
    aboutWords({name: "today's medication doses"}, `The times and amounts are those of the schedule set on each medication (its details, ${id === "ovDoses" ? "on the Medications tab" : "below"}). This keeps what is logged, nothing more. Doses logged in Apple Health's Medications come with the phone's data when Health Auto Export sends them, each beside the scheduled dose within two hours of it. This isn't medical advice.`),   // (#447: on the Medications tab, they're below it; one name on both, #460)
    L.msg);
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
