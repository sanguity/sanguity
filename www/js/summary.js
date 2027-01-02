/* Sanguity · the visit summary (#48), on the profile's page (#168, #1166): pick the visit and the "since" point, tick
   sections, add labs to trend, work on the visit's questions and notes (#1668, visit-prep 5: the chosen appointment's
   visit prep, or with none chosen the general one, drawn by prep.js with this page as its host, SUM_PREP: added,
   changed, moved and removed in place as in the appointment's drawer; words typed in its form count with the group's
   bar, #272, whose Save sends them), download the PDF; and the measures the profile ticks at first (#402). The preview beside the choices (#288; under them on a narrower screen) is drawn again as each one
   changes.
   The server builds both the preview and the PDF from the same records (server/summary.py); nothing here is put
   into innerHTML. Follows the page's profile picker (#profile, filled by sharing.js); call() is settings.js's (#1166: its own names SUM_PID and summaryLoad, beside that page's PID and load). */
"use strict";   // $, el and api come from util.js
let SUM_PID = null, OPTS = null, PICKED = [];
let SUM_N = 0, TICK_N = 0;   // the last summaryLoad's and ticked()'s number: only its answer is drawn (a profile away and back too)
const DAY = 864e5;   // (core.js's, which this page doesn't load: the kit's time axis counts in it, #302)

const fmtDay = d => d ? fmtD(dayTs(d)) : "";   // a day, in this person's date format (dates.js, #42)

/* ---------------------------------------------------------------- the choices */
function chosen() {
  const a = $("#appt").value, s = $("#since").value;
  return {appointment: a === "" ? null : +a, since: s || null, labs: PICKED,
    sections: [...document.querySelectorAll("#sumSections input:checked")].map(i => i.value),
    leave_out: [...document.querySelectorAll("#sumConds input:not(:checked)")].map(i => i.value)};   // (#1373) by name, never kept
}

/* (#1373) each condition the records list, ticked, under What to include while Conditions is ticked: one unticked is
   left out of this summary only (sent as leave_out; never kept, so loading again ticks it again). More than 6 fold
   away under "Choose which (N)". Its own fieldset, so a name never reads as a section's id */
function drawConds() {
  const cs = OPTS.conditions || [];
  const set = el("fieldset", {class: "sum-conds"}, el("legend", {text: "Conditions to include"}),
    ...cs.map(c => el("label", {class: "check"}, el("input", {type: "checkbox", value: c.name, checked: true}),
      c.status ? `${c.name} · ${c.status}` : c.name)),
    el("p", {class: "hint", text: "Untick any you'd rather leave out of this summary. Not saved."}));
  $("#sumConds").replaceChildren(...(!cs.length ? [] : cs.length > 6
    ? [el("details", {class: "sum-conds-more"}, el("summary", {text: `Choose which (${cs.length})`}), set)] : [set]));
  syncConds();
}
function syncConds() {
  $("#sumConds").hidden = !(OPTS.conditions || []).length || !document.querySelector("#sumSections input[value=conditions]")?.checked;
}

function drawPicked() {
  $("#picked").replaceChildren(...PICKED.map((n, i) => el("li", {},   // an action chip each (#353), as presets.js's chosen conditions
    el("button", {class: "chip", type: "button", "aria-label": `Don't trend ${labelOf(n)}`, onclick: () => {
      PICKED.splice(i, 1); drawPicked();
      ($("#picked").querySelectorAll("button")[Math.min(i, PICKED.length - 1)] || $("#labIn")).focus(); }}, labelOf(n), icon("x")))));
  previewSoon();
}
const labelOf = n => (OPTS.labs.find(l => l.name === n) || {label: n}).label;
function addLab() {
  const v = $("#labIn").value.trim();
  const hit = OPTS.labs.find(l => l.label.toLowerCase() === v.toLowerCase() || l.name.toLowerCase() === v.toLowerCase());
  if (!hit) { sayIn($("#buildMsg"), v ? `There's no lab called “${v}” in these records.` : "", true); return; }
  $("#labIn").value = ""; $("#labIn").focus();
  if (OPTS.keyLabs.includes(hit.name)) { sayIn($("#buildMsg"), `${hit.label} is a key lab, so it's trended already.`); return; }
  if (!PICKED.includes(hit.name)) { PICKED.push(hit.name); drawPicked(); }
  sayIn($("#buildMsg"), "");
}
$("#labAdd").onclick = addLab;
$("#labIn").addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); addLab(); } });

/* ---------------------------------------------------------------- the visit's questions and notes (#1668, visit-prep 5)
   prep.js draws them in #sumPrepBody with this page as its host (SUM_PREP): the chosen appointment's prep (its identity,
   the server's: OPTS.upcoming[n].ident), or with No particular appointment the general one. Read with the summary's
   options (OPTS.prep), kept as each change's reply comes back. Words typed, or boxes ticked in Add from since the last
   visit (visit-prep 6), in its form and not sent are a change: marked so on the card, and #build's data-dirty puts it
   in the group's bar (sidebar.js), whose Save sends the form (summarySave) and Discard draws the section again as saved
   (summaryDiscard); leaving the page, picking another profile or another appointment (For) asks first. */
const PREP_GENERAL_EMPTY = "Nothing yet: questions and notes you add here aren't for a particular appointment.";
let sumPrepAt = 0;   // the choice drawn (summaryLoad, For): a change answered after another is drawn isn't drawn over it
let sumPrepQuiet = false;   // (the bar's Save on its way: the section's line shows its words, the toast alone says them)
const sumPrepU = () => { const a = $("#appt").value; return a === "" || !OPTS?.upcoming[+a] ? null : {ident: OPTS.upcoming[+a].ident}; };
const sumPrepForm = () => $("#sumPrepBody form");
const sumPrepTyped = () => { const f = sumPrepForm(); if (!f) return false; const t = f.querySelector("textarea");
  return t ? t.value !== f.sgWas : !!f.querySelector("[data-prep-pick]:checked:not(:disabled)"); };   // (visit-prep 6: a box ticked in Add from since the last visit)
function sumPrepMark() {
  const dirty = sumPrepTyped();
  $("#sumPrep").classList.toggle("set-changed", dirty);
  if (dirty) $("#build").setAttribute("data-dirty", 1); else $("#build").removeAttribute("data-dirty");
}
/* run, or with words typed in its form, once Discard is chosen (drawer.js's question); after(ran) once answered */
async function sumPrepGuard(run, after) {
  if (sumPrepTyped() && !(await ask({title: "Discard your changes?", message: "What you typed or changed here isn't saved.",
    action: "Discard", cancel: "Keep editing", danger: true}))) { after?.(false); return false; }
  run(); after?.(true); return true;
}
/* one send at a time from a form (drawer.js drawerBusy's way): its form marked as saving until answered -> a function
   freeing it, or null with one on its way */
function sumPrepBusy(msg) {
  const f = msg?.closest?.("form");
  if (!f) return () => {};
  if (f.dataset.saving) return null;
  f.dataset.saving = "1";
  return () => { delete f.dataset.saving; };
}
const sumName = pid => $("#profile").querySelector(`option[value="${pid}"]`)?.textContent.replace(/ \([^)]*\)$/, "") || "";
const SUM_PREP = {
  pid: () => SUM_PID, head: line => el("p", {class: "hint prep-line", text: line}), heading: () => $("#sumPrepHd"),
  empty: u => u ? PREP_EMPTY : PREP_GENERAL_EMPTY,
  under: (items, u) => {
    const g = u ? (PREP.view.general?.items || []).length : 0, mine = prepOnlyYours(items);
    return [items.some(i => i.kind === "result") && el("p", {class: "hint", text: RANGE_NOTE}),   // a result's flag is its report's, as in the drawer
      mine && el("p", {class: "hint", text: mine}),
      g && el("p", {class: "hint", text: `You also have ${prepN(g, "question or note", "questions and notes")} not for a particular appointment: choose “No particular appointment” to see them.`})].filter(Boolean);
  },
  now: () => sumPrepAt, guard: sumPrepGuard, saved: (f, at) => at === sumPrepAt,
  drawerForget: () => sumPrepMark(),   // (the summary's own: the form is drawn over next, its mark taken off now)
  busy: sumPrepBusy, changed: () => { sumPrepMark(); previewSoon(); }, quiet: () => sumPrepQuiet,
  away: (said, pid) => toast(`${sumName(pid)}: ${said}`)};   // (#367) answered after another profile was picked
function sumPrepDraw(o) {
  PREP_AT = SUM_PREP;
  if (!PREP || PREP.pid !== SUM_PID) return;
  prepDraw($("#sumPrepBody"), sumPrepU(), o);
  sumPrepMark();
}
$("#sumPrepBody").addEventListener("input", () => sumPrepMark());
new MutationObserver(() => sumPrepMark()).observe($("#sumPrepBody"), {childList: true, subtree: true});   // (a form drawn or gone)
/* For: with words typed in a form, asked first (Keep editing puts the choice back); then drawn for the new choice */
let apptWas = "";
$("#appt").addEventListener("change", () => {
  const to = $("#appt").value;
  $("#appt").value = apptWas;   // (until it's answered: what's drawn is still for this one)
  sumPrepGuard(() => { $("#appt").value = apptWas = to; sumPrepAt++; sumPrepDraw(); previewSoon(); });
});
/* the bar's Save: the form sent (its add or edit), said in a toast once answered for the profile shown (another's: the
   host's toast, away), the section's line showing it unsaid (said once, the toast's way); refused, said in the bar as
   by its field */
async function summarySave(msg, had) {
  const f = sumPrepForm(), pid = SUM_PID;
  if (!f) return;
  let j;
  sumPrepQuiet = true;
  try { f.requestSubmit(); j = await f.sgSent; } finally { sumPrepQuiet = false; }
  if (SUM_PID !== pid) { sayIn(msg, ""); return; }
  if (j) { const line = $("#sumPrepBody .prep-msg");
    if (!line?.classList.contains("bad")) toast(line?.textContent || "Saved.");   // (visit-prep 6: some ticked refused, "1 added." and the server's words, said and marked on the section's line, never a success's toast)
    return; }
  sayIn(msg, f.querySelector(".edit-msg")?.textContent || $("#sumPrepBody .prep-msg")?.textContent || "", true, {say: false});   // (said by its field already)
  if (had && f.isConnected) (f.querySelector("textarea") || f.querySelector("[data-prep-pick]:checked:not(:disabled)"))?.focus({preventScroll: true});
}
function summaryDiscard() {
  sumPrepDraw({say: "Changes discarded: back as saved.", focus: "[data-prep-add=question]"});
}

async function summaryLoad() {
  $("#build").hidden = true; $("#preview").hidden = true; pvSeq++; sayIn($("#loadMsg"), "Loading…");
  $("#prevBody").replaceChildren(); $("#preview").removeAttribute("data-stale"); sayIn($("#prevMsg"), "", false, {say: false});   // not another profile's
  const n = ++SUM_N, pid = SUM_PID;
  let got;
  try { got = await call(`profiles/${pid}/summary`); } catch (e) { if (n === SUM_N) sayIn($("#loadMsg"), e.message, true); return; }
  if (n !== SUM_N) return;   // loaded again since (another profile picked, or this one away and back): that one's drawn
  OPTS = got;
  PREP_AT = SUM_PREP; sumPrepAt++;
  prepKeep(++prepAsked, OPTS.prep, pid);   // (#1668) the visit prep as this person sees it, read with the options
  sayIn($("#loadMsg"), OPTS.has_records ? "" : `${OPTS.profile.name} has no records yet, so the summary will be mostly empty.`);
  $("#appt").replaceChildren(...OPTS.upcoming.map((u, i) => el("option", {value: i, text: `${u.title}, ${fmtDay(u.date)}`})),   // with whom: in the preview's For line (#492: cut in the pane)
    el("option", {value: "", text: "No particular appointment"}));
  $("#appt").value = apptWas = OPTS.upcoming.length ? "0" : "";
  const visits = OPTS.visits;
  $("#since").replaceChildren(...(visits.length
    ? [el("option", {value: "", text: `The last visit (${visits[0].title}, ${fmtDay(visits[0].date)})`}),
       ...visits.slice(1).map(v => el("option", {value: v.date, text: `${v.title}, ${fmtDay(v.date)}`}))]
    : [el("option", {value: "", text: "The last 90 days (no past visits)"})]));
  $("#whenHint").textContent = OPTS.upcoming.length ? "Upcoming appointments come from the records; the next one is chosen."
    : "There are no upcoming appointments in the records.";
  $("#sumSections").replaceChildren(...OPTS.sections.map(s => el("label", {class: "check"},
    el("input", {type: "checkbox", value: s.id, checked: !(s.ask || s.off) || null}), s.label,   // off: a measure, unticked (#225)
    s.ask ? el("span", {class: "muted", text: " (only if you tick it, each time)"}) : null)));   // cycle records (#183)
  drawConds();
  $("#keyHint").textContent = OPTS.keyLabs.length
    ? "Your key labs are trended; add others here."   // (one line in the pane, #280, #288)
    : "No key labs have results; add labs here.";
  // each lab by its name as shown, its name in the records the suggestion's hint where that reads otherwise (#1335:
  // typing it finds the lab too, addLab)
  $("#sumLabs").replaceChildren(...OPTS.labs.map(l => el("option", {value: l.label, label: looseSame(l.label, l.name) ? null : l.name})));
  PICKED = []; drawPicked();
  sumPrepDraw();
  $("#notice").textContent = OPTS.notice;
  $("#build").hidden = false;
  previewSoon(0);
}

/* ---------------------------------------------------------------- preview */
const cell = (text, cls, ...more) => el("td", {class: cls}, ...keepDates(text ?? ""), ...more);   // each date kept whole as the cells wrap in the pane (#288); more: after it
/* a trend's value and its day, "14.3 · Aug 18, 2026"; in the narrow pane the day goes under the value, without the dot
   (#492: "14.3 ·" was left over its date) */
const atCell = (value, day, cls) => el("td", {class: cls}, value,
  el("span", {class: "sum-at"}, el("span", {class: "sum-dot", text: " · "}), el("span", {class: "nw", text: fmtDay(day)})));
/* a trend's Then or Now, with its flag in words when it's out of range, not red alone (#60), and the range it's judged
   against where that isn't the row's (the server's own: #717, "4 ▼ Low" sat beside the row's only range, the report's
   3–17; #752, "1.6 ▼ Low" beside 1.5–2.5 from settings, its report's 1.7–2.4 said nowhere), under it in the pane as its
   day is, its numbers kept whole: "(report range 1.7–2.4)", "(settings range 5–20)", "(no range given)" */
const flagCell = x => atCell([x.flag ? `${x.value} ${flagWord(x.flag)}` : x.value, sumReported(x),
  x.own ? el("span", {class: "sum-at"}, ` (${x.own[0]}`, x.own[1] ? [" ", el("span", {class: "nw", text: x.own[1]})] : null, ")") : null],
  x.date, x.flag ? "flag" : null);
/* (#1540) what was reported, beside a result shown in its test's first series' unit: " (reported 131 g/L)" */
const sumReported = x => x.reported ? el("span", {class: "sum-at muted"}, " (reported ", el("span", {class: "nw", text: x.reported}), ")") : null;
/* an out-of-range row's range (server/summary.py range_said): "not known" where whose it is can't be told (#1236) */
const sumRange = r => r.range || (r.range_unknown ? "not known" : "not given");
/* a range kept whole, never broken at its dash (#514: "13.5– / 17.5" in the pane; summary.css makes room for it) */
const rangeCell = t => el("td", {}, el("span", {class: "nw", text: t || ""}));
function table(heads, rows, cls = "") {   // a region that can be scrolled from the keyboard on a narrow screen (#225's wider tables)
  return scrollBox({class: "scroll", "aria-label": heads.filter(Boolean).join(", ")}, el("table", {class: ("tbl " + cls).trim()},
    el("thead", {}, el("tr", {}, ...heads.map(h => h ? el("th", {text: h}) : thHidden("Chart")))), el("tbody", {}, ...rows)));   // (a trend's sparkline, #1075)
}
/* a trend's sparkline (chartkit.js ckSpark, #299): the server's [day, value, flag, low, high, …, edge], oldest first */
const spark = pts => ckSpark(pts.map(([d, v, f, lo, hi, , , e]) => ckPt(zParse(d), v, lo, hi, f, e)), {r: 2});
/* a trend's chart (chartkit.js ckSolo, #302), as the PDF draws it under the trends' table, its name over it: of its
   spark's points (the last result on or before the "since" day and each after, or with none after the last few), two
   or more. A result's range from settings (its report gave none, #44) is said so (#649): the band's end "from
   settings", a mark flagged against it and the chart's name, as the table says "(settings)". Each mark's title says
   its value as given, as the table does ("<5", not 5: #718) */
/* a trend's name in its table, its unit after it kept whole: not "(K/" over "µL)" (#1313); once, where the name ends
   with it already ("Band neutrophils (%)", util-app.js unitAfter, #1695) */
const sumLabCell = r => el("td", {}, r.label, unitAfter(r.label, r.unit) ? [" ", el("span", {class: "nw", text: `(${r.unit})`})] : null);
function sumChart(r) {
  const pts = r.spark.map(([d, v, f, lo, hi, rs, t, e]) => Object.assign(ckPt(zParse(d), v, lo, hi, f, e), {d, rs: rs || undefined, t})), name = r.label + unitAfter(r.label, r.unit);   // (#1695: once)
  const out = pts.filter(p => p[4]), set = out.filter(p => p.rs).length;
  return el("figure", {class: "sum-chart"}, el("figcaption", {text: name}), ckSolo(pts, {h: 64,
    label: `${name}: a chart of ${pts.length} results, ${fmtDay(pts[0].d)} to ${fmtDay(pts.at(-1).d)}${out.length ? `, ${out.length} ${flaggedWords(out.map(p => p[4]))}` +
      (set ? ` (${set === out.length ? "" : set + " of them "}against a ${RANGE_FROM_SETTINGS})` : "") : ""}. ${sumChartTold(r)}`,
    say: p => `${fmtDay(p.d)}: ${p.t ?? p[1]}${r.unit ? " " + r.unit : ""}${p[4] ? " " + flagWord(p[4]) + (p.rs ? ` (${RANGE_FROM_SETTINGS})` : "") : ""}`}));
}
/* what the table above a trend's chart lists of it (#701: "the first and the latest" was said of one with no new result,
   its chart the last few before the "since" day) */
const sumChartTold = r => r.then && r.now ? "The table above lists the first and the latest."
  : r.now ? "The table above lists the latest; there's none from before then."
  : "The table above lists the last one before then; there's no new result.";
/* a trend's sparkline and its latest's place in its range (chartkit.js ckPosStrip, #1313), as a lab's ledger row shows
   them (lab-ledger.js): the spark's last point, in red where it's flagged; an empty strip, its room kept, with no low
   and high. One cell: one over the other in the pane, side by side in a phone's card (summary.css) */
function trendCell(r) {
  const last = r.spark.at(-1);
  return el("td", {class: "sum-tr-chart"}, spark(r.spark),
    last ? ckPosStrip(ckPt(zParse(last[0]), last[1], last[3], last[4], last[2]), {out: !!last[2]}) : null);
}
/* the preview's headline (#1313), in the page header's way (app.js tabHead, the Overview's draw): what's outside its
   range since the chosen day in one sentence, its count in red only when there's one (none, no colour), and under it
   what's included, each with its count. Words from the records only: what's flagged against the reports' own ranges,
   in the words of the section's heading and the PDF's note (ranges.js flaggedWords: "or flagged on their report" where
   one is a ◆, #819); none outside, in both its words, since the list holds the ◆ too. Where some of the records couldn't
   be read (s.unread, server/summary.py), nothing here says there's none of anything. A section's label is said
   mid-sentence in lower case, an acronym's ("BMI and growth", "ECGs and ...") kept as it is */
const nOf = (n, one, many = one + "s") => `${n ? n.toLocaleString("en-US") : "no"} ${n === 1 ? one : many}`;
const andList = xs => xs.length < 2 ? (xs[0] || "") : xs.slice(0, -1).join(", ") + " and " + xs.at(-1);
const midLabel = t => /^[A-Z][a-z]/.test(t) ? t.charAt(0).toLowerCase() + t.slice(1) : t;
/* the out-of-range rows' flags for the words over them (server/summary.py flags_said): a result given in words is flagged on
   its report, a High one too, as it has no range to be outside of (#1236) */
const sumFlags = rows => rows.map(r => r.words ? "Flagged" : r.flag);
/* (#1567) with no lab results since the "since" day, and a results section ticked, the summary says so first, as the
   PDF does (server/summary.py no_results): not "nothing is outside its range", which reads like a clean result */
const sumNone = (s, since) => !s.unread && s.results && !s.results.since && s.sections.some(id => id === "out_of_range" || id === "trends")
  ? (s.results.all ? `No results since ${since}` : "No results in the records yet") : "";
/* its current medications, one in two strengths counted once */
const sumMeds = s => s.medications.filter(r => !r.more).length;
function sumFind(s, since, labels) {
  const oor = s.out_of_range, none = sumNone(s, since);
  let find;
  if (none) find = [none];
  else if (!oor || (s.unread && !oor.length)) find = [`A summary since ${since}`];
  else if (!oor.length && s.no_range && s.no_range[0] === s.no_range[1])   // (as the PDF: server/summary.py none_out)
    find = [`${nOf(s.no_range[1], "result")}${s.not_judged ? " given in numbers" : ""} since ${since}, ${s.no_range[1] === 1 ? "with no" : "none with a"} reference range`
      + (s.not_judged ? `; ${wordsNotJudged(s.not_judged)}` : "")];
  else if (!oor.length) find = [(s.not_judged ? `${NONE_IN_NUMBERS} since ${since} is ${FLAGGED_FORMS.its.join("")}; ${wordsNotJudged(s.not_judged)}`
    : `Nothing since ${since} is ${FLAGGED_FORMS.its.join("")}`)
    + (s.no_range ? `; ${s.no_range[0].toLocaleString("en-US")} of ${nOf(s.no_range[1], "result")}${s.not_judged ? " given in numbers" : ""} came with no reference range` : "")];
  else {
    const res = oor.reduce((n, r) => n + (r.out || 1), 0), flags = sumFlags(oor);
    find = [el("span", {class: "sum-n-out", text: nOf(res, "result")}),
      res === oor.length ? ` since ${since} ${res === 1 ? "is" : "are"} ${flaggedWords(flags, res === 1 ? "its" : "count")}`
        : ` since ${since}, in ${nOf(oor.length, "test")}, are ${flaggedWords(flags)}`];
  }
  const has = [];
  for (const id of s.sections) {
    if (id === "out_of_range" || (id === "trends" && none && !s.trends.length)) continue;   // (#1567) not shown then
    const n = id === "allergies" ? nOf(s.allergies.rows.length, "allergy listed", "allergies listed")   // (#1373)
      : id === "conditions" ? nOf(s.conditions.current.length + s.conditions.other.length + s.conditions.more, "condition")
      : id === "trends" ? nOf(s.trends.length, "trend") : id === "medications" ? nOf(sumMeds(s), "current medication")
      : id === "family" ? (s.family.length ? `family history of ${nOf(s.family.length, "relative")}` : "no family history") : id === "appointments" ? nOf(s.appointments.length, "upcoming appointment")
      : id === "prep" ? nOf(s.prep.questions.length + s.prep.notes.length + s.prep.mention.length, "question or note", "questions and notes") : s.measures?.[id] ? `${midLabel(labels[id] || id)} (${s.measures[id].total.toLocaleString("en-US")})`
      : (ex => ex ? `${midLabel(labels[id] || id)} (${ex.rows.length})` : null)(s.extra?.find(x => x.id === id));
    if (n && !(s.unread && /^no |\(0\)$/.test(n))) has.push(n);
  }
  return [el("p", {class: "sum-find"}, ...find, "."),
    ...(none && s.lead_ahead ? [el("p", {class: "sum-next", text: s.lead_ahead})] : []),   // (with none up to today, what's dated ahead)
    has.length || !s.unread ? el("p", {class: "sum-next", text: has.length ? `With ${andList(has)}.` : `Nothing else is ticked.`}) : null].filter(Boolean);
}
/* a measures block's cell (#225): a day, or a local wall time, in this person's format; else its text */
/* (#1373) a condition's since as recorded: a whole day in this person's format, "2018" or "2019-06" as written */
const sinceDay = d => /^\d{4}-\d{2}-\d{2}/.test(d || "") ? fmtDay(d) : (d || "");
const measureCell = (kind, v) => !v ? v : kind === "day" ? fmtDay(v) : kind === "time" ? fmtDT(zParse(v)) : v;
function renderPreview(s) {
  unitsSaid(s);   // every unit as people write it (util-app.js, #1103)
  const box = $("#preview"), since = fmtDay(s.since.date);
  const labels = Object.fromEntries(OPTS.sections.map(x => [x.id, x.label]));
  // its length beside its heading, said only when it changes (not as it's first drawn)
  sayIn($("#prevMsg"), `${s.pages} page${s.pages === 1 ? "" : "s"}${s.fits ? "" : ", not everything fits"}`, false, {repeat: false, say: !box.hidden});
  const parts = [...(s.unread ? [el("p", {class: "fitwarn", text: s.unread.top})] : []), ...sumFind(s, since, labels), el("div", {class: "sum-head"},
    el("p", {}, el("b", {text: s.profile}), ` · prepared ${fmtDay(s.prepared)}`),
    el("p", {text: s.for ? [`For: ${s.for.title} on ${fmtDay(s.for.date)}`, s.for.who, s.for.where].filter(Boolean).join(" · ") : "For: no particular appointment"}),   // its place too, as the PDF's (#540)
    el("p", {text: `Since: ${since}${s.since.label ? ` (${s.since.label})` : ""}`}),
    s.fits ? null : el("p", {class: "fitwarn", text: "Not everything fits on two pages; left out: " +
      Object.entries(s.left_out).map(([k, n]) => `${labels[k] || k}${n ? ` (${n})` : ""}`).join(", ") + ". Untick a section, or remove some questions or notes."}))];
  const chars = pdfCharsSaid(s);   // what the PDF will print as "?", before it's downloaded
  if (chars) parts.push(el("p", {class: "hint", id: "sumPdfChars", text: chars + " This preview has them as they are."}));
  // what a section with nothing in it says: its own words for none, unless some of the records couldn't be read
  const none = t => el("p", {class: "muted", text: s.unread ? s.unread.none : t});
  // under a table and the charts, what their flags are judged against, as the PDF says it (the server's notes, #752)
  const said = k => s.notes?.[k] ? el("p", {class: "hint sum-said", text: s.notes[k]}) : null;
  for (const id of s.sections) {
    if ((id === "out_of_range" || id === "trends") && sumNone(s, since) && !s[id].length) continue;   // said first (#1567), as the PDF leaves them out
    if (id === "allergies") {   // (#1373) as recorded, as the PDF draws them; with none listed, what the records say
      const a = s.allergies;
      parts.push(el("h3", {text: `Allergies (${a.rows.length})`}));
      parts.push(a.rows.length ? table(["Substance", "Reactions", "Severity", "Source"], a.rows.map(r => el("tr", {},
        cell(r.name, "wrap"), cell(r.reactions.join(", "), "wrap"), cell(r.level), cell(r.src)))) : none(a.empty), said("allergies"));
    } else if (id === "conditions") {   // (#1373) current first, then those not active under their own heading (an h4)
      const c = s.conditions, n = c.current.length + c.other.length + c.more;
      const rows = xs => table(["Condition", "Status", "Since", "Source"], xs.map(r => el("tr", {},
        cell(r.name, "wrap"), cell(r.status || "not given", "wrap"), cell(sinceDay(r.since)), cell(r.source))));
      parts.push(el("h3", {text: `Conditions (${n})`}));
      if (!n) { parts.push(none("No conditions in the records.")); continue; }
      if (c.current.length) parts.push(rows(c.current));
      if (c.other.length) parts.push(el("h4", {text: "Not active, as recorded"}), rows(c.other));
      if (c.more) parts.push(el("p", {class: "hint", text: `and ${c.more} more in the records`}));
      parts.push(said("conditions"));
    } else if (id === "out_of_range") {
      parts.push(el("h3", {text: `${capFirst(flaggedWords(sumFlags(s.out_of_range), "short"))} since ${since} (${s.out_of_range.length})`}));   // (#819)
      parts.push(s.out_of_range.length ? table(["Test", "Result", "Flag", "Range", "Date", "Source"], s.out_of_range.map(r => el("tr", {},
        cell(r.label + (r.of > 1 ? ` (${r.out} of ${r.of})` : "")), cell(`${r.value} ${r.unit}`.trim(), null, sumReported(r)), cell(r.flag, "flag"),
        rangeCell(sumRange(r)), cell(fmtDay(r.date)), cell(r.source)))) : el("p", {class: "muted", text: s.none_out}), said("out_of_range"));   // (server/summary.py none_out)
    } else if (id === "trends") {
      parts.push(el("h3", {text: `Trends since ${since} (${s.trends.length})`}));
      parts.push(s.trends.length ? table(["Test", "Then", "Now", "Change", "How many since", "", "Now's range"], s.trends.map(r => el("tr", {},
        sumLabCell(r),
        r.then ? flagCell(r.then) : cell("none before"),   // flagged as on its chart (#649)
        r.now ? flagCell(r.now) : cell("no new result"),
        cell(r.change || ""), cell(String(r.since)), trendCell(r), rangeCell(r.now && r.now.range)))) : none("None of the key labs has results."), said("trends"));
      // their charts (#302), where the PDF has room for them (s.charts: else it's made without them)
      const drawn = s.charts ? s.trends.filter(r => r.spark.filter(p => p[1] != null).length > 1) : [];
      if (drawn.length) parts.push(el("div", {class: "sum-charts"}, ...drawn.map(sumChart)), said("charts"));
    } else if (id === "medications") {
      parts.push(el("h3", {text: `Current medications (${sumMeds(s)})`}));
      parts.push(s.medications.length ? table(["Medication", "Instructions", "Since", "Source"], s.medications.map(r => el("tr", {},
        cell(r.name + (r.listed ? ` (listed ${fmtDay(r.listed)})` : ""), "wrap"), cell(r.instructions, "wrap"), cell(fmtDay(r.since)), cell(r.source)))) : none("No current medications in the records."));
      if (s.medications_note) parts.push(el("p", {class: "hint", text: s.medications_note}));
    } else if (id === "family") {   // (#1134) each relative, as the records and your own entries say
      parts.push(el("h3", {text: `Family history (${s.family.length})`}));
      parts.push(s.family.length ? table(["Relative", "Conditions", "Living or deceased", "Source"], s.family.map(r => el("tr", {},
        cell(r.relative, "wrap"), cell(r.conditions || (s.unread ? s.unread.none : "none recorded"), "wrap"), cell(r.status), cell(r.source)))) : none("No family history in the records."));
    } else if (id === "appointments") {
      parts.push(el("h3", {text: `Upcoming appointments (${s.appointments.length})`}));
      // this visit's date in ink, as the others: red is for out of range only (#299)
      parts.push(s.appointments.length ? table(["Date", "Appointment", "With", "Where"], s.appointments.map(r => el("tr", {},
        cell(fmtDay(r.date)), cell(r.title + (r.this ? " (this visit)" : "")), cell(r.who), cell(r.where)))) : none("No upcoming appointments in the records."));
    } else if (id === "prep") {   // (#1668) the visit's questions (with an answer once asked), notes and what to mention, as the PDF has them
      const p = s.prep, n = p.questions.length + p.notes.length + p.mention.length;
      parts.push(el("h3", {text: `Questions and notes (${n})`}));
      if (!n) { parts.push(none("No questions or notes written down.")); continue; }
      if (p.questions.length) parts.push(el("ol", {class: "sum-prep"}, ...p.questions.map(q => el("li", {},
        el("span", {text: q.text}), q.answer ? el("p", {class: "hint", text: "Answer: " + q.answer}) : null))));
      if (p.notes.length) parts.push(el("h4", {text: "Notes"}), el("ul", {class: "sum-prep"}, ...p.notes.map(x => el("li", {text: x.text}))));
      if (p.mention.length) parts.push(el("h4", {text: "To mention"}), el("ul", {class: "sum-prep"}, ...p.mention.map(m => el("li", {},
        prepRefLine(m), m.text ? el("span", {class: "prep-own", text: ": " + m.text}) : null))));
    } else if (s.measures && s.measures[id]) {   // the phone's and watch's measures (#225): lead lines, a table, a note
      // "1,381", as the lead writes it (#531); the server's text as it is (#540: a typed "120,135,140" was rewritten)
      const b = s.measures[id], n = b.total.toLocaleString("en-US");
      parts.push(el("h3", {text: `${labels[id] || id}${b.history ? "" : ` since ${since}`} (${n})`}), ...b.lead.map(t => el("p", {text: t})));
      parts.push(b.rows.length ? table(b.cols.map(c => c[0]), b.rows.map(r => el("tr", {}, ...r.map((v, i) => cell(measureCell(b.cols[i][1], v))))), "measures") : none(b.empty));
      if (b.total > b.rows.length) parts.push(el("p", {class: "hint", text: `The latest ${b.rows.length} of ${n} are listed.`}));
      if (b.note) parts.push(el("p", {class: "hint", text: b.note}));
    } else {
      const ex = s.extra.find(x => x.id === id); if (!ex) continue;
      parts.push(el("h3", {text: `${labels[id] || id} (${ex.rows.length})`}));
      if (s.unread && !ex.rows.length) parts.push(none(""));
      parts.push(el("ul", {}, ...ex.rows.map(r => el("li", {text: [fmtDay(r.when), r.title, r.text].filter(Boolean).join(" · ")}))));
    }
  }
  if (s.settings_note) parts.push(el("p", {class: "hint", id: "sumSettingsNote", text: s.settings_note}));   // #44
  parts.push(el("p", {class: "hint sum-notice", text: s.notice}));
  for (const c of $("#prevBody").querySelectorAll(".ck-solo")) ckSoloRO.unobserve(c);   // (the charts drawn before)
  $("#prevBody").replaceChildren(...present(...parts)); box.removeAttribute("data-stale"); box.hidden = false;
  pvSight();
}
/* a preview that couldn't be drawn (#492): the pane is shown with what went wrong, the first time too (its message is
   inside it, and was hidden with it); one drawn before stays, dimmed and marked as not up to date */
function previewFailed(e) {
  const box = $("#preview"), had = $("#prevBody").childElementCount > 0;
  box.toggleAttribute("data-stale", had);
  sayIn($("#prevMsg"), had ? `Not up to date: ${e.message}` : `No preview: ${e.message}`, true);
  box.hidden = false;
  pvSight();
}
/* a tick below the preview (#571): the preview drawn again moved its box down, off the screen or under the toasts, and
   nothing brought it back (sgFoot does only as its layer grows, not as a fourth toast takes the first's place); so
   once the toasts are measured, and again once the preview's drawn, the box with focus is brought clear of them (the
   page's scroll padding), a frame later: after the browser's own scroll anchoring has moved the page */
let pvKeep = "";
const inSight = id => { sgFoot(); requestAnimationFrame(() => { const a = document.activeElement; if (a?.id === id) a.scrollIntoView({block: "nearest"}); }); };
function pvSight() { if (pvKeep) inSight(pvKeep); pvKeep = ""; }
/* the live preview (#288): any choice changed asks for it again, a moment later (the visit prep's changes once
   answered), only the last asked for drawn; meanwhile it's marked busy (aria-busy, dimmed). A lab being typed in isn't
   a choice until it's added. */
let pvSeq = 0, pvTimer = 0;
function previewSoon(wait = 300) {
  if (!OPTS || $("#build").hidden) return;
  const n = ++pvSeq;
  $("#preview").setAttribute("aria-busy", "true");
  clearTimeout(pvTimer);
  pvTimer = setTimeout(async () => {
    const pid = SUM_PID;
    try { const s = await call(`profiles/${pid}/summary/preview`, "POST", chosen(), {reads: true}); if (n === pvSeq && pid === SUM_PID) renderPreview(s); }
    catch (e) { if (n === pvSeq && pid === SUM_PID) previewFailed(e); }
    finally { if (n === pvSeq) $("#preview").removeAttribute("aria-busy"); }
  }, wait);
}
// (the visit prep's own forms and For have their own: #sumPrepBody's, #appt's above)
$("#build").addEventListener("change", ev => { if (ev.target.id !== "labIn" && ev.target.id !== "appt" && !ev.target.closest("#sumPrep")) { syncConds(); previewSoon(); } });

/* ---------------------------------------------------------------- download: the PDF is fetched, then saved from memory */
$("#sumGo").onsubmit = async ev => {
  ev.preventDefault();
  // not disabled while it's made (aria-disabled, as a toast's Undo): focus stays on it (#571: it went to the page)
  const b = $("#download");
  if (b.getAttribute("aria-disabled") === "true") return;
  b.setAttribute("aria-disabled", "true"); sayIn($("#buildMsg"), "Making the PDF…");
  try {
    const r = await api(`profiles/${SUM_PID}/summary/pdf`, {method: "POST", body: JSON.stringify(chosen())});
    if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error((typeof j.detail === "string" && j.detail) || "Please check the choices."); }
    const blob = await r.blob();
    const name = (/filename="([^"]+)"/.exec(r.headers.get("content-disposition") || "") || [])[1] || "visit-summary.pdf";
    const url = URL.createObjectURL(blob), a = el("a", {href: url, download: name, hidden: true});
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    sayIn($("#buildMsg"), `Downloaded ${name}.`);
  } catch (e) { sayIn($("#buildMsg"), e.message, true); }
  finally { b.removeAttribute("aria-disabled"); }
};

/* ---------------------------------------------------------------- the measures ticked at first (#186): the profile's
   setting summary.ticked, here beside the summary since #402 (Settings → Dashboard before; Dashboard, on this page since #1166, keeps it out of
   sight, for Start from a condition to fill in). Its owners and editors tick them, each tick saved as it's made with
   an Undo (#272), and the summary being made follows; someone who can only view the profile isn't shown it. */
const tickedSetting = pid => call(`profiles/${pid}/settings/sections`).then(d => d.sections.flatMap(s => s.settings).find(x => x.key === "summary.ticked"));
async function ticked() {
  const n = ++TICK_N, pid = SUM_PID, part = $("#sumTicked");
  part.hidden = true; sayIn($("#sumTickedMsg"), "");
  let st;
  try { st = await tickedSetting(pid); } catch (e) { return; }
  if (n !== TICK_N || !st || !st.can_change) return;
  // ids: focus goes back to the box an Undo drew again, from its toast (util.js, #419)
  $("#sumTickedBoxes").replaceChildren(...Object.entries(st.choices || {}).map(([id, label]) => el("label", {class: "check"},
    el("input", {type: "checkbox", id: "sumTick-" + id, value: id, checked: st.value.includes(id) || null, onchange: ev => tickSave(st, ev.target)}), " " + label)));
  part.hidden = false;
}
async function tickSave(st, input) {
  const pid = SUM_PID, msg = $("#sumTickedMsg"), name = $("#profile").selectedOptions[0]?.textContent.replace(/ \([^)]*\)$/, "");
  const value = [...document.querySelectorAll("#sumTickedBoxes input:checked")].map(i => i.value), was = {value: st.value, from: st.from};
  const path = `profiles/${pid}/settings/summary.ticked`, said = `Saved “${st.label}”.`, same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  // (#923, #956: util-app.js saveWhole) refused if changed elsewhere since, and drawn again as it is; a second tick made
  // before the first is answered goes on from it
  const r = await saveWhole(path, value, st.value).catch(e => ({ok: false, status: 0, json: async () => ({detail: e.message})}));
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    input.checked = !input.checked;
    if (r.status === 409) { await ticked(); $("#" + input.id)?.focus(); }
    sayIn(msg, typeof j.detail === "string" ? j.detail : `Not saved (${r.status}).`, true);
    return;
  }
  Object.assign(st, {value, from: "profile"});
  const box = document.querySelector(`#sumSections input[value="${input.value}"]`);
  if (box) { box.checked = input.checked; pvKeep = input.id; previewSoon(); }
  sayIn(msg, said, false, {say: false});
  toast(said, {action: "Undo", onAction: async () => {   // what it was, if it's still as ticked here
    const now = await tickedSetting(pid), back = !!now && same(now.value, value);
    if (back) { if (was.from === "default") await call(path, "DELETE"); else await saveWhole(path, was.value, now.value); }
    const text = back ? `Undone: “${st.label}” is as before.` : `“${st.label}” was changed since, so it's left as it is.`;
    if (SUM_PID !== pid) { toast(`${name}: ${text}`); return; }   // another profile shown now (#367)
    if (back && box) { box.checked = !input.checked; pvKeep = input.id; previewSoon(); }
    await ticked();
    sayIn($("#sumTickedMsg"), text);
  }});
  inSight(input.id);
}

/* ---------------------------------------------------------------- follow the profile picker */
/* sharing.js fills it once it knows who's signed in (and the dates' format, dates.js), then sets its value; with words
   typed in a visit prep form not sent, another profile is picked only once you say so (sidebar.js) */
(() => {
  const sel = $("#profile");
  const pick = () => {
    const v = +sel.value;
    if (!v || v === SUM_PID) return;
    SUM_PID = v;
    $("#summaryIntro").hidden = false;
    summaryLoad();
    ticked();
  };
  sel.addEventListener("change", pick);
  new MutationObserver(pick).observe(sel, {childList: true});
})();
