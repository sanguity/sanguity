/* Sanguity · settings, helpers, formatting, shared state, persistence, the records bar's period, tooltip, milestones.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
// CATS, CAT_OF, KIND_LABEL, KIND_ICON and kindIcon(): util-app.js (#470: the command palette's, on every page)
// money as the app writes it everywhere, "$4,772" (#543: the browser's own, "4 772 $US" in France, beside counts written "1,381")
const usd = v => (v || 0).toLocaleString("en-US", {style: "currency", currency: "USD", maximumFractionDigits: 0});
/* The profile's settings (server/settings.py), changed on the Settings page. The server sends every one, with its
   defaults filled in; these are only what the page uses if that fails, and should match the server's defaults. */
const DEFAULT_SETTINGS = {
  overview: {keyLabs: ["Hemoglobin", "Platelet Count", "WBC", "Automated Abs Neutrophil Cnt", "Lymphocytes Absolute", "Creatinine",
    "ALT", "AST", "Total Bilirubin", "Potassium, Blood", "Sodium, Blood", "Magnesium"],
    homeTiles: []},    // #225: "bp", "glucose", "temp" as tiles after the key labs (overview.js)
  trends: {defaultLabs: ["Hemoglobin", "Platelet Count", "WBC", "Automated Abs Neutrophil Cnt", "Creatinine", "ALT"],
    views: []},        // #37, saved views: [{name, labs, default}] (trends.js)
  labNicknames: {"Automated Abs Neutrophil Cnt": "Neutrophils (absolute)", "Lymphocytes Absolute": "Lymphocytes (absolute)", "Platelet Count": "Platelets",
    "Potassium, Blood": "Potassium", "Sodium, Blood": "Sodium", "Total Bilirubin": "Bilirubin (total)"},   // (as lab-aliases.json's displays, #1332)
  tabs: {order: ["overview", "health", "medications", "timeline", "documents", "labs", "costs"], hidden: []},   // #40, applied by app.js
  theme: "system",     // #45, this user's default: "light", "dark" or "system" (the light/dark toggle overrides it per browser)
  sources: {},         // short source tags on lab results -> display names, e.g. {"EXT": "Outside lab"}
  units: {lab: "reported", weight: "reported", temperature: "reported", height: "reported"},   // #41, this user's (units.js)
  person: {birthDate: "", sex: "", heights: []},   // #194, About this person (person.js has the helpers)
  visitWorkouts: [],   // past visits whose title matches count as workouts on Health, e.g. {"match": "physical therapy", "regex": false, "name": "Physical therapy", "minutes": 45}
  milestones: [],      // named dates, e.g. {"date": "2026-03-01", "label": "Diagnosis", "primary": true} (#39)
  documents: {views: []},   // (documents 5, #1402) this account's saved views of Documents on this profile (doc-views.js)
};
// CFG, the settings in use, and applySettings(): store.js (#271)
const srcName = tag => CFG.sources[tag] || tag;
const DAY = 864e5;

// fmtD, fmtDT, fmtMonth, isoDay, dayTs, zParse, zdate: dates.js, in this person's own time zone and date format (#42)
// fmtNum: util-app.js (#1540: units.js uses it on Settings and Sharing too, which don't load this file)

/* ---------------------------------------------------------------- the account and profile being viewed (api() is in util.js) */
let ME = null, PROFILE = null;   // the signed-in account and the profile being viewed
const stateKey = () => "ht-state" + (PROFILE ? ":" + PROFILE.id : "");

// DATA, EV, STAYS, SERIES, byId, WATCH, STEPS: the records and what's worked out from them, in store.js (#271)
const hasLane = c => EV.some(e => CAT_OF[e.k] === c) || (c.k === "watch" && STEPS.length > 0);
/* preset: the records bar's period (#171), shared by every tab with time ("period" below); labsView: the Labs tab's
   "chart", "heatmap" (#172), "compare" (#297) or "latest" (#993); tlView: the Timeline tab's "timeline" or "journal", and tlWork: its list has the
   workouts too (#277, timeline.js) */
const state = { from: 0, to: 0, min: 0, max: 0, last: 0, preset: "2y", cats: savedCats(null), q: "", tab: "overview", labsView: "latest", tlView: "timeline", tlWork: false, marks: true, smooth: false, sel: new Set(), selEv: null, tables: new Set(), asc: false, tags: new Set() };

/* ---------------------------------------------------------------- persistence */
/* the person's own period, saved in place of the one shown for this visit (periodVisit): the preset shown (periodShown),
   and the tab it's for (periodTab), another tab going back to their own (periodLeave); null: every tab */
let periodKept = null, periodShown = "", periodTab = null;
/* and their own kinds, saved in place of those a link shows for this visit (kindsVisit, #475), until they change them */
let catsKept = null, catsVisit = "";
const catsKey = s => [...s].sort().join();
/* the Labs view the person last picked with its switch (#997), kept with the rest; null till they pick one. labsHome():
   where Labs opens from its tab's own address, #labs alone (another page's bar; each view has its own, #1026): the view
   picked, else Latest, the first, at every width (#1160) */
let labsPicked = null;
const labsHome = () => labsPicked || "latest";
/* (#1764) a lab's Chart | Table on Labs (charts.js viewSeg): the person's pick for that lab, on a chart's pair or with
   its panel's Chart these results or Show them as a table (pickTable), kept with the rest (labPicks: its name to true,
   Table, or false, Chart); a lab not picked shows as its table while every lab Labs lists has one result (a chart of
   one point says little), else as its chart. Every lab: all the profile's labs with figures, not only those charted,
   so charting another doesn't turn the rest. (state.tables: this visit's tables, as every chart's pair keeps them) */
let labPicks = new Map();
const isLabKey = k => SERIES.some(s => !s.watch && s.name === k);
const labsOneEach = () => { const ls = SERIES.filter(s => !s.watch && s.pts.length); return ls.length > 0 && ls.every(s => s.pts.length === 1); };
const tableShown = k => state.tables.has(k) || (isLabKey(k) && (labPicks.has(k) ? labPicks.get(k) : labsOneEach()));
function pickTable(k, want) {
  if (want) state.tables.add(k); else state.tables.delete(k);
  if (isLabKey(k)) { labPicks.set(k, want); save(); }
}
let stateRestored = false, pendingPeriod = null;
// (not while the settings couldn't be loaded, ranges.js RANGES_LOST: a period since a milestone, unknown then, would be kept as All)
function save() { if (!stateRestored || typeof RANGES_LOST !== "undefined" && RANGES_LOST) return; if (state.preset !== periodShown) periodKept = null; if (catsKept && catsKey(state.cats) !== catsVisit) catsKept = null; const P = periodKept || state; try { localStorage.setItem(stateKey(), JSON.stringify({preset: P.preset, from: P.from, to: P.to, cats: [...(catsKept || state.cats)], known: CATS.map(c => c.k), tab: state.tab, labsView: state.labsView, labsPicked, labTable: Object.fromEntries(labPicks), tlView: state.tlView, costView: typeof costState === "object" ? costState.view : undefined, tlWork: state.tlWork, sel: [...state.sel], marks: state.marks, smooth: state.smooth, asc: state.asc, v: 2})); } catch (e) {} }
function restore() {
  stateRestored = true;
  try {
    let raw = localStorage.getItem(stateKey());
    // the one view saved before profiles existed goes to the first profile opened after the upgrade
    if (raw == null && (raw = localStorage.getItem("ht-state")) != null) localStorage.removeItem("ht-state");
    const s = JSON.parse(raw || "null");
    if (s) {
      if (s.cats) state.cats = savedCats(s);   // (util-app.js: the command palette counts by them too, #470)
      if (s.sel) state.sel = new Set(s.sel);
      if (s.tab && s.v === 2) [state.tab, state.labsView] = tabAlias(s.tab, s.labsView);   // Trends and Lab heatmap are Labs now (#172)
      // (#997) the view picked; one kept before it was kept apart, a heatmap or Compare (the old Lab heatmap tab's too,
      // #172), was one picked
      labsPicked = LABS_VIEWS.includes(s.labsPicked) ? s.labsPicked : !("labsPicked" in s) && ["heatmap", "compare"].includes(state.labsView) ? state.labsView : null;
      labPicks = new Map(s.labTable && typeof s.labTable === "object" ? Object.entries(s.labTable).filter(([, v]) => typeof v === "boolean") : []);   // (#1764)
      if (s.preset) state.preset = s.preset;
      if (s.tlView === "journal") state.tlView = "journal";
      if (["claims", "paid"].includes(s.costView) && typeof costState === "object") costState.view = s.costView;   // Costs' view (#452: as Labs' and the Timeline's; #1163: Summary unless another)
      if (typeof s.tlWork === "boolean") state.tlWork = s.tlWork;
      if (typeof s.marks === "boolean") state.marks = s.marks; if (typeof s.smooth === "boolean") state.smooth = s.smooth; if (typeof s.asc === "boolean") state.asc = s.asc;
      if (s.preset === "custom" && s.from && s.to) { state.from = s.from; state.to = s.to; }
    }
  } catch (e) {}
  if (pendingPeriod) {
    const p = pendingPeriod;
    pendingPeriod = null;
    if (p.preset === "custom") {
      if (state.preset !== "custom") setPeriod(state.preset);   // the saved one: where Reset goes back to (lastPeriod)
      state.preset = "custom"; state.from = p.from; state.to = p.to;
    }
    else setPeriod(p.preset);
    save();
  }
}
/* the light/dark toggle is in the top bar's menu (nav.js) */

/* ---------------------------------------------------------------- period (#171)
   The records bar's one period, shared by every tab with time (Body and activity, Timeline, Labs, Costs): a preset
   ("all", "5y" ... "30d"), a milestone ("m0", "m1"...: since that date), a calendar year ("2024"), or "custom" (dates
   typed in, or a chart dragged or zoomed). state.from/to are its dates. Presets and milestones end at the latest
   record; "All" is everything each tab has (Body and activity: the watch and scale data's span; Costs: every claim). */
const PRESETS = [["all","All"],["5y","5y"],["2y","2y"],["1y","1y"],["6m","6m"],["90d","90d"],["30d","30d"]];
const PRESET_DAYS = {"5y": 1826, "2y": 730, "1y": 365, "6m": 182, "90d": 90, "30d": 30};
// each preset's whole words, on its button where the row has room and always its name, hidden text beside "5y" where
// it hasn't (#1682: "5y" was hard to read)
const PRESET_WORDS = {"5y": "5 years", "2y": "2 years", "1y": "1 year", "6m": "6 months", "90d": "90 days", "30d": "30 days"};
const PRESET_TEXT = {"5y": "the last 5 years", "2y": "the last 2 years", "1y": "the last year", "6m": "the last 6 months", "90d": "the last 90 days", "30d": "the last 30 days"};
const isYearKey = k => /^\d{4}$/.test(k || "");
/* All's dates: to the latest entry, however far ahead (state.last, #475), padded by the records' span; the overview
   strip's too (#295, charts.js) */
const allSpan = () => { const pad = (state.max - state.min) * .02 + DAY; return [state.min - pad, Math.max(state.max, state.last) + pad]; };
let lastPeriod = state.preset;   // the last period that wasn't custom dates: where Reset goes back to (#191, #295)
/* the period's dates in state, drawing nothing (the tab switched to next draws it) */
function setPeriod(p) {
  if (p === "dx") p = msKey(primaryMs());   // the older saved key for the primary milestone ("all" if there's none)
  const end = state.max + DAY, m = msOf(p);
  if (!(p in PRESET_DAYS) && p !== "all" && !m && !isYearKey(p)) p = "all";   // e.g. a milestone since deleted
  state.preset = lastPeriod = p;
  if (p === "all") [state.from, state.to] = allSpan();
  else if (m) { state.to = end; state.from = Math.min(zParse(m.date + "T00:00:00"), end - 7 * DAY); }
  else if (isYearKey(p)) { state.from = zParse(p + "-01-01T00:00:00"); state.to = zParse((+p + 1) + "-01-01T00:00:00") - 1; }
  else { state.to = end; state.from = end - PRESET_DAYS[p] * DAY; }
}
function applyPreset(p) {
  periodKept = null;
  setPeriod(p);
  if (!stateRestored) pendingPeriod = {preset: state.preset, from: state.from, to: state.to};
  renderAll();
}
/* the presets' row drawn again by draw(): a preset or Since button with focus keeps it (store.js keepFocus; #724: it
   fell to the page, the next Tab starting again at All), or it goes to More… where its button has gone in there.
   Pressed (presetPick), and as the fonts arrive (presetsFit, #747) */
function presetsKeep(draw) {
  const had = !!document.activeElement?.closest("#presets");
  keepFocus(draw);
  if (had && document.activeElement === document.body) moreBtn.focus();
}
const presetPick = p => presetsKeep(() => applyPreset(p));
/* period p for this visit only (the palette's search of everything on file from another page, #472): the person's
   own stays the one saved, until they pick another. tab: for that tab alone (an Overview tile's: Labs showed no labs
   after a tap on Sleep, its 30 days kept), theirs back as another is opened (app.js switchTab) */
function periodVisit(p, tab = null) {
  const kept = periodKept || {preset: state.preset, from: state.from, to: state.to, last: lastPeriod};
  setPeriod(p); periodKept = kept; periodShown = state.preset; periodTab = tab;
}
function periodLeave(t) {
  if (!periodKept || !periodTab || t === periodTab) return;
  const k = periodKept; periodKept = null;
  if (k.preset === "custom") { [state.preset, state.from, state.to] = [k.preset, k.from, k.to]; lastPeriod = k.last; } else setPeriod(k.preset);
}
/* the kinds ks shown for this visit only (a link to one kind's records on the Timeline, #475): theirs stay saved */
function kindsVisit(ks) { catsKept = catsKept || new Set(state.cats); state.cats = new Set(ks); catsVisit = catsKey(state.cats); }
function setRange(a, b, fromUser = true) {
  const minSpan = 2 * DAY; if (b - a < minSpan) { const m = (a + b) / 2; a = m - minSpan/2; b = m + minSpan/2; }
  state.from = a; state.to = b;
  if (fromUser) { state.preset = "custom"; if (!stateRestored) pendingPeriod = {preset: "custom", from: a, to: b}; }
  renderAll();
}
/* the period in words, for a heading: "the last 2 years", "since diagnosis (Mar 1, 2026)", "2024", or its dates */
function periodLabel(all = "everything on file") {
  const p = state.preset, m = msOf(p);
  if (m) return `since ${lcLabel(m.label)} (${fmtD(dayTs(m.date))})`;
  return p === "all" ? all : isYearKey(p) ? p : PRESET_TEXT[p] || `${fmtD(state.from)} – ${fmtD(state.to)}`;
}
/* a tab's time window: the period's dates, or with "All" the span of what that tab shows ([first, last]) */
const periodWindow = span => state.preset === "all" && span ? [span[0] - DAY / 2, span[1] + DAY / 2] : [state.from, state.to];
/* rows with a .d (YYYY-MM-DD) inside the period: every row with "All" */
function inPeriod(rows) {
  if (state.preset === "all") return rows;
  const a = isoDay(state.from), b = isoDay(state.to);
  return rows.filter(r => r.d >= a && r.d <= b);
}
/* the calendar years with records, newest first: the records' own dates, watch days and payments */
let YEARS = null;
function periodYears() {
  if (!YEARS) {
    const ys = new Set();
    for (const e of EV) if (/^\d{4}/.test(e.t || "")) ys.add(e.t.slice(0, 4));
    for (const s of SERIES) if (s.watch) for (const p of s.pts) ys.add(String(p[0]).slice(0, 4));
    for (const r of (DATA.outOfPocket || {}).payments || []) if (/^\d{4}/.test(r.d || "")) ys.add(r.d.slice(0, 4));
    YEARS = [...ys].filter(isYearKey).sort().reverse();
  }
  return YEARS;
}
/* ---- the period's controls (#191): preset buttons (All, 5 years ... 30 days, or 5y ... where the row is narrow, #1682;
   and "Since <milestone>" for each milestone, #295), one More… menu (the milestones whose buttons don't fit, #656;
   the calendar years, Custom dates…), the period in words beside them, and the date boxes only for custom dates
   (typed in, or a chart or the overview strip dragged), with a Reset chip back to the period before (#295). One
   control shows as chosen: a preset button, or More… naming what it picked. */
/* the period in words, beside the controls: "Last 2 years", "Apr 14, 2025 – today" (since a milestone), "2025" (a year) */
function periodWords() {
  const p = state.preset, m = msOf(p);
  if (m) return `${fmtD(dayTs(m.date))} – today`;
  if (isYearKey(p)) return p;
  if (p === "custom") return `${fmtD(state.from)} – ${isoDay(state.to) >= zToday() ? "today" : fmtD(state.to)}`;
  return p === "all" ? "Everything on file" : (PRESET_TEXT[p] || "").replace(/^the l/, "L");
}
const moreBtn = $("#periodMoreBtn"), moreList = $("#periodMoreList");
let presetsCut = 0, presetsFor = "";   // how many Since buttons, from the last, are in More… instead, and for what row (#656)
let presetsShort = false;   // the presets as "5y" … "30d", only where their whole words leave less on the row (#1682)
function renderPeriod(fit = true) {
  const p = state.preset, n = MILESTONES.length - presetsCut;   // each milestone has a button: "Since diagnosis" (#295), as many as fit
  $("#presets").replaceChildren(...[...PRESETS, ...MILESTONES.slice(0, n).map(m => [msKey(m), "Since " + lcLabel(m.label), "Since " + fmtD(dayTs(m.date))])].map(([k, l, tip]) =>
    el("button", {type: "button", id: "period-" + k, "aria-pressed": p === k, "data-period": k, "data-tip": tip || null, onclick: () => presetPick(k)},
      // (#1682) the short form shown, its whole words its name, said from the button's own text (an aria-label "5 years"
      // over "5y" shown is a name speech can't reach by what it reads); its id keeps focus on it as its words change form
      // (store.js focusKey)
      PRESET_WORDS[k] && presetsShort ? [el("span", {"aria-hidden": "true", text: l}), el("span", {class: "vh", text: PRESET_WORDS[k]})] : PRESET_WORDS[k] || l)));
  const item = (k, text, note) => el("button", {type: "button", class: "menu-item", role: "menuitemradio", tabindex: "-1", "aria-checked": p === k, "data-period": k},
    icon("check"), text, note ? el("span", {class: "menu-note", text: note}) : null);
  const group = (label, items) => items.length ? el("div", {role: "group", "aria-label": label}, el("div", {class: "menu-head", "aria-hidden": "true", text: label}), ...items) : null;
  moreList.replaceChildren(...present(   // a group with nothing in it is left out
    group("Since a milestone", MILESTONES.slice(n).map(m => item(msKey(m), "Since " + lcLabel(m.label), fmtD(dayTs(m.date))))),
    group("Calendar year", periodYears().map(y => item(y, y))),
    el("div", {class: "menu-sep", role: "separator"}), item("custom", "Custom dates…")));
  const pm = msOf(p), picked = pm && MILESTONES.indexOf(pm) >= n ? "Since " + lcLabel(pm.label) : isYearKey(p) ? p : p === "custom" ? "Custom dates" : "";
  moreBtn.replaceChildren(picked || "More…", el("span", {class: "menu-caret", "aria-hidden": "true"}, icon("chevron-down")));
  moreBtn.classList.toggle("on", !!picked);
  moreBtn.setAttribute("aria-label", picked ? `Period: ${picked}. More periods` : "More periods");
  $("#periodWords").textContent = periodWords();
  periodShows(p === "custom");
  // on a phone (#269): the pill names the period, and its sheet lists every one
  pill.replaceChildren(el("span", {class: "vh", text: "Period: "}), el("span", {class: "pill-l", text: pm ? "Since " + lcLabel(pm.label) : periodWords()}),   // (its name, whole however it's cut, #658)
    el("span", {class: "menu-caret", "aria-hidden": "true"}, icon("chevron-down")));
  pillList.replaceChildren(...present(
    ...PRESETS.map(([k]) => item(k, k === "all" ? "Everything on file" : PRESET_TEXT[k].replace(/^the l/, "L"))),
    group("Since a milestone", MILESTONES.map(m => item(msKey(m), "Since " + lcLabel(m.label), fmtD(dayTs(m.date))))),
    group("Calendar year", periodYears().map(y => item(y, y)))));
  $("#from").value = isoDay(state.from); $("#to").value = isoDay(state.to);
  $("#periodReset").dataset.tip = backWords();
  if (fit) presetsFit();
}
/* the period in words, or for custom dates the date boxes and Reset after More… */
function periodShows(custom) {
  $("#periodWords").hidden = custom;   // the date boxes say it
  $("#dates").hidden = !custom && !PHONE.matches;   // in the phone's sheet they're always there
  $("#periodReset").hidden = !custom;
}
/* the Since buttons that don't fit the row with More… beside them, from the last, go in More… instead (#656: the row
   cut them off, Tab reaching one hidden). Measured with the date boxes and Reset after More…, whatever the period, so
   custom dates (a strip's edge dragged) find their room on the row: on a row of their own they moved the strip 40 px
   under the pointer (#1323); the words of any other period are narrower. Where even with every Since button in More…
   they don't fit (beside the rail), More… alone on the row, as before. Measured as drawn, again when the row, its text
   or the period changes (More… names what it picked); not on a phone, whose pill's sheet lists every milestone. The
   presets in their whole words ("2 years", #1682), a Since button going in More… before they're cut short; "2y" …
   only where that keeps more on the row: the date boxes beside More…, or More… itself */
function presetsFit() {
  const ps = $("#presets");
  if (PHONE.matches || !ps.checkVisibility()) return;
  const key = [$(".filters").clientWidth, getComputedStyle(ps).fontSize, state.preset, MILESTONES.map(m => m.label)].join();
  if (key === presetsFor) return;
  const over = row => {
    const bs = [...ps.children], b0 = bs[0]?.getBoundingClientRect().bottom - 1;
    return ps.scrollWidth > ps.clientWidth + 1
      || bs.some(b => b.getBoundingClientRect().top >= b0)   // (wrapped onto a second row, #1957)
      || row.some(e => e.getBoundingClientRect().top >= ps.getBoundingClientRect().bottom - 1);
  };
  const fits = (row, custom) => {
    const draw = () => { renderPeriod(false); periodShows(custom); };
    presetsCut = 0; draw();
    while (presetsCut < MILESTONES.length && over(row)) { presetsCut++; draw(); }
    return !over(row);
  };
  const fit = short => {   // -> what the row keeps: 2 the date boxes beside More…, 1 More… alone, 0 not even that
    presetsShort = short;
    return fits([moreBtn, $("#dates"), $("#periodReset")], true) ? 2 : fits([moreBtn], state.preset === "custom") ? 1 : 0;
  };
  const words = fit(false);
  if (words < 2 && fit(true) <= words) fit(false);   // (its whole words again where short keeps no more)
  periodShows(state.preset === "custom");
  presetsFor = key;
}
document.fonts.addEventListener("loadingdone", () => { presetsFor = ""; if (typeof booted !== "undefined" && booted && !document.querySelector(".dragging")) presetsKeep(presetsFit); });   // (Inter's widths, once it's in, through keepFocus, #747; not in a drag, whose end draws the bar for its dates, #895: mid-drag it grew a line over the charts)
/* back from custom dates to the period before (lastPeriod), or to p: Reset, and a chart's way back (#382). Focus
   goes to the period's control, which says which it is */
const backWords = () => { const lp = lastPeriod, lm = msOf(lp); return "Back to " + (lp === "all" ? "everything on file" : lm ? "since " + lcLabel(lm.label) : PRESET_TEXT[lp] || lp); };
function periodBack(p = lastPeriod) {
  applyPreset(p);
  const on = PHONE.matches ? pillList.querySelector("[aria-checked=true]") : $("#presets [aria-pressed=true]");
  (on?.checkVisibility() ? on : PHONE.matches ? pill : moreBtn).focus();   // (on a phone, its item while the sheet is open)
}
SgNav.menu({btn: moreBtn, list: moreList, wrap: $("#periodMore"), onOpen() {   // nav.js: a popover, kept on the screen by app.css
  const on = moreList.querySelector("[aria-checked=true]");
  if (on) moreList.scrollTop = on.offsetTop - moreList.clientHeight / 2;
}});
moreList.addEventListener("click", ev => {
  const b = ev.target.closest("[data-period]"); if (!b) return;
  if (b.dataset.period !== "custom") { applyPreset(b.dataset.period); moreBtn.focus(); return; }
  state.preset = "custom"; if (!stateRestored) pendingPeriod = {preset: "custom", from: state.from, to: state.to}; renderAll(); $("#from").focus();   // the period's dates, to change
});
$("#periodReset").onclick = () => periodBack();
/* ---- on a phone (#269, nav.js's sheets): the period is one pill, "Last 2 years ▾", whose sheet lists every period
   (the presets, each milestone, the calendar years: a menu, picked by touch or keyboard as More… is) with the date boxes
   for custom dates under it, moved there from the bar; and on the Timeline, the Events card's Filters (#277) opens a
   sheet of its own: the search (moved there too), each kind with records as a checkbox (its icon, name and count,
   renderKinds) and Reset. */
const pill = $("#periodPill"), pillList = $("#periodPillList");
const datesBox = el("section", {class: "sheet-dates", "aria-labelledby": "datesHd"}, el("h3", {id: "datesHd", text: "Custom dates"}));
menuSheet(SgNav.menu({btn: pill, list: pillList}), "Period", datesBox);
pillList.addEventListener("click", ev => { const b = ev.target.closest("[data-period]"); if (b) applyPreset(b.dataset.period); });   // the sheet closes (nav.js)
const kindChecks = el("div", {class: "kind-checks", role: "group", "aria-labelledby": "kindChecksHd"});
const qSlot = el("div", {class: "sheet-q"});
// (documents 3, #1401) and each document tag as a checkbox under its own heading, when the profile has tags (renderTagChips)
const tagChecksHd = el("h3", {id: "tagChecksHd", text: "Tags", hidden: true});
const tagChecks = el("div", {class: "kind-checks tag-checks", role: "group", "aria-labelledby": "tagChecksHd", hidden: true});
const kindChecksHdRow = el("div", {class: "set-hd"}, el("h3", {id: "kindChecksHd", text: "Kinds of records"}));
const fSheet = phoneSheet("Filters", el("div", {class: "sheet-body"}, qSlot, kindChecksHdRow, kindChecks, tagChecksHd, tagChecks),
  el("div", {class: "sheet-foot"}, el("button", {class: "btn", type: "button", text: "Reset filters", onclick() { resetTimelineFilters(); announce("Filters reset."); }}),
    el("button", {class: "btn primary", type: "button", text: "Done", onclick: () => fSheet.close()})));
$("#ftoggle").onclick = () => { openDialog(fSheet, {as: "sheet"}); $("#ftoggle").setAttribute("aria-expanded", "true"); };
fSheet.addEventListener("close", () => $("#ftoggle").setAttribute("aria-expanded", "false"));
/* the date boxes, the search and the record-kinds info button: in the sheets on a phone; wider, the dates in the records
   bar, the info button before the kinds and the search after them, in the Events card's header (#277, #1520) */
function barOrSheet() {
  if (!$("#periodWords") || !$("#chips")) return;   // an empty profile's Get started has no records bar or Events card (#500)
  const tk = $("#tlKindsInfo");
  if (PHONE.matches) { datesBox.append($("#dates")); qSlot.append($("#qBox")); if (tk) kindChecksHdRow.append(tk); }   // the search with its icon (#1267)
  else { $("#periodWords").after($("#dates")); if (tk) $("#chips").before(tk); $("#chips").after($("#qBox")); fSheet.close(); }
  if (typeof booted !== "undefined" && booted) renderPeriod();
}
PHONE.addEventListener("change", barOrSheet);
barOrSheet();
/* ---- Body's, Labs' and the Timeline's top on a phone (#615, #696): one row, the period's pill moved from the records
   bar (hidden then, with nothing left in it) into the charts' header (the Timeline's: its Timeline | Journal, in the
   page header, #1292), then Labs' Chart | Heatmap and Show. Show (.show-btn) opens what the
   charts also show, the legend and the ⓘ under the row, a disclosure; Labs' list of labs is folded under "Choose labs
   (6)", the charts first; Body's source line goes under its sections. Wider, all of them are as they were: the period
   in the records bar, Show's parts in the row (app.css: display: contents), the list beside the charts. The Reset chip
   and the overview strip (#295) go with the pill: the chip after it, the strip at the row's end, its own line (the
   Timeline's, in the records bar); wider, the chip after the date boxes and the strip under the bar. Called once a
   tab is drawn (renderAll) and as the window crosses 700 px; a node is only moved when it isn't where it goes, so
   focus on the pill stays through a redraw */
function phoneBar() {
  const pick = $(".period-pick"), filters = $(".filters"), v = $(`#view-${state.tab}`);
  const bar = PHONE.matches && v && !v.hidden && (v.querySelector(".chart-bar") || state.tab === "timeline" && $("#tabHd .tl-head")),   // (the Timeline's, in the page header: #696, #1292)
    to = bar && !periodless() && !bar.closest("[hidden]") ? bar : filters;
  if (pick && pick.parentNode !== to) to.prepend(pick);
  const reset = $("#periodReset"), after = PHONE.matches ? pick : $("#dates"), strip = $("#strip");
  if (reset && after && reset.previousElementSibling !== after) after.after(reset);
  filters.classList.toggle("moved", to !== filters);
  if (strip && (strip.parentNode !== to || strip.nextElementSibling)) { to.append(strip); stripDraw(); }   // at its new width
  const n = $("#labsPick");
  if (n && typeof state.sel !== "undefined") n.firstChild.textContent = `Choose labs (${state.sel.size})`;
}
PHONE.addEventListener("change", () => { if (typeof booted !== "undefined" && booted) phoneBar(); });
document.addEventListener("click", ev => {   // Show, and Choose labs: each opens and closes what it controls (app.css)
  const b = ev.target.closest(".show-btn, #labsPick");
  if (b) b.setAttribute("aria-expanded", String(b.getAttribute("aria-expanded") !== "true"));
});
if ($("#seriesSel")) new MutationObserver(() => phoneBar()).observe($("#seriesSel"), {childList: true, subtree: true, characterData: true});   // a lab ticked or cleared: its count
function renderFilters() {
  renderPeriod();
  renderKinds();
  renderTagChips();
  stripDraw();   // the overview strip's window (#295, charts.js)
}
/* ---------------------------------------------------------------- the Timeline's kinds (#189)
   In the Events card's header with the search (#277: they were in the records bar on every tab, and filter only the
   Timeline's chart and list). Each kind with records is an on/off chip (#193, app.css .toggle) in the kind's colour, its name saying the state
   ("Visits, 31, shown"). Beside it a "⋯" menu button: "Show only Visits", and "Show all" while any kind is hidden.
   Right-click on a chip, or the keyboard's menu key, opens the same menu (and a long press, on phones that send one
   as a right-click). Shown kinds: state.cats, kept by save(). The "Show all" button that followed the chips while any
   was hidden gave way to the filters' line under them and its Reset filters (#190, filters.js). */
/* every kind with records shown (only == null), or only that one */
function showKinds(only) {
  $("#chips .menu-list:popover-open")?.hidePopover();   // focus back on its ⋯ (nav.js), kept there once redrawn
  for (const c of CATS.filter(hasLane)) if (only == null || c.k === only) state.cats.add(c.k); else state.cats.delete(c.k);
  renderAll();
  announce(only == null ? "Showing every kind" : `Showing only ${CATS.find(c => c.k === only).label}`);
}
function renderKinds() {
  const box = $("#chips"), was = box.contains(document.activeElement) ? document.activeElement : null;
  const counts = {}; EV.forEach(e => { const c = CAT_OF[e.k]; if (c && inRange(e)) counts[c.k] = (counts[c.k] || 0) + 1; });
  const kinds = CATS.filter(hasLane), hidden = kinds.some(c => !state.cats.has(c.k));
  const item = (k, text, run) => el("button", {type: "button", class: "menu-item", role: "menuitem", tabindex: "-1", "data-k": k, text, onclick: run});
  const checks = [], had = kindChecks.contains(document.activeElement) && document.activeElement.dataset.k;
  box.replaceChildren(...kinds.map(c => {
    const on = state.cats.has(c.k), n = counts[c.k] || 0, id = "kindMenu-" + c.k;
    const chip = el("button", {type: "button", class: "toggle", "data-k": c.k, "aria-pressed": on, "aria-label": `${c.label}, ${n}, ${on ? "shown" : "hidden"}`,
      onclick: () => { on ? state.cats.delete(c.k) : state.cats.add(c.k); renderAll(); }},
      kindIcon(c.k, "key"), el("span", {class: "l", "data-l": `${c.label} ${n}`}, el("span", {}, `${c.label} `, el("span", {class: "n", text: n}))));   // its icon, in its colour: the chart's key (#354); the words, as wide as app.css's .l says (#434); a word space before the count, not an en space: the count in its own grey (--ink2, --muted while hidden) says where it starts (#1267)
    const btn = el("button", {type: "button", class: "kind-more", "data-k": c.k, "aria-label": `More for ${c.label}`,
      "data-tip": `Show only ${c.label}${hidden ? ", or show all" : ""}`, "aria-haspopup": "menu", "aria-expanded": "false", "aria-controls": id}, icon("ellipsis"));
    const items = [item(c.k, `Show only ${c.label}`, () => showKinds(c.k)), hidden ? item(c.k, "Show all", () => showKinds()) : null].filter(Boolean);
    const list = el("div", {class: "menu-list", id, role: "menu", "aria-label": c.label}, ...items);
    const m = SgNav.menu({btn, list});   // nav.js: a popover, kept on the screen by app.css
    chip.oncontextmenu = ev => { ev.preventDefault(); m.open(); items[0].focus(); };
    const check = el("label", {class: "kind-check"}, el("input", {type: "checkbox", "data-k": c.k, checked: on,
      onchange: () => { on ? state.cats.delete(c.k) : state.cats.add(c.k); renderAll(); }}), kindIcon(c.k, "key"), c.label, el("span", {class: "n", text: n}));
    checks.push(check);   // the phone's Filters sheet (#269)
    for (const x of [chip, btn, check]) x.style.setProperty("--tone", c.color);
    return el("span", {class: "kind"}, chip, btn, list);
  }));
  kindChecks.replaceChildren(...checks);
  if (had) kindChecks.querySelector(`[data-k="${had}"]`)?.focus();
  // a chip or its menu had focus: the same one keeps it once redrawn (or the first chip, if its kind went)
  if (was) (box.querySelector(`${was.classList.contains("toggle") ? ".toggle" : ".kind-more"}[data-k="${was.dataset.k}"]`) || box.querySelector(".toggle"))?.focus();
}
/* ---- the Timeline's document tags (documents 3, #1401): after the kinds, a toggle chip for each of the profile's tags
   (DATA.docTags, doccat.annotate), its chip (util-app.js docTagChip) and how many records in the period hold it; none
   pressed shows every record, and each pressed keeps those whose document has any of the tags pressed (state.tags,
   not saved: tag ids are the profile's, and a visit's filter), with the kinds and the search. No tags: no row. A tag
   deleted since is dropped from state.tags here, before the list is drawn (renderAll). On a phone, the Filters sheet's
   checkboxes under "Tags". */
const docTagsOf = e => Array.isArray(e.doc?.tags) ? e.doc.tags : [];
const matchTags = e => !state.tags.size || docTagsOf(e).some(t => state.tags.has(t));
function renderTagChips() {
  const box = $("#tagChips");
  if (!box) return;
  const tags = [...(DATA?.docTags || [])].sort((a, b) => a.name.localeCompare(b.name));
  const ids = new Set(tags.map(t => t.id));
  for (const t of state.tags) if (!ids.has(t)) state.tags.delete(t);
  const was = box.contains(document.activeElement) && document.activeElement.dataset.tag;
  const had = tagChecks.contains(document.activeElement) && document.activeElement.dataset.tag;
  const counts = new Map();
  for (const e of EV) if (!e.hidden && inRange(e)) for (const t of new Set(docTagsOf(e))) counts.set(t, (counts.get(t) || 0) + 1);
  const flip = t => { state.tags.has(t.id) ? state.tags.delete(t.id) : state.tags.add(t.id); renderAll(); };
  box.hidden = tagChecksHd.hidden = tagChecks.hidden = !tags.length;
  box.replaceChildren(...tags.map(t => {
    const on = state.tags.has(t.id), n = counts.get(t.id) || 0;
    return el("button", {type: "button", class: "toggle tag-toggle", "data-tag": String(t.id), "aria-pressed": on, "aria-label": `${t.name}, ${n}`, onclick: () => flip(t)},
      docTagChip(t), el("span", {class: "n", text: n}));
  }));
  tagChecks.replaceChildren(...tags.map(t => el("label", {class: "kind-check"},
    el("input", {type: "checkbox", "data-tag": String(t.id), checked: state.tags.has(t.id), onchange: () => flip(t)}), docTagChip(t), el("span", {class: "n", text: counts.get(t.id) || 0}))));
  if (was) (box.querySelector(`[data-tag="${was}"]`) || box.querySelector(".toggle") || $("#q"))?.focus();
  if (had) tagChecks.querySelector(`[data-tag="${had}"]`)?.focus();
}
$("#from").onchange = () => { const v = zParse($("#from").value + "T00:00"); if (!isNaN(v)) setRange(v, Math.max(state.to, v + DAY)); };
$("#to").onchange = () => { const v = zParse($("#to").value + "T23:59"); if (!isNaN(v)) setRange(Math.min(state.from, v - DAY), v); };
let qT; $("#q").oninput = () => { clearTimeout(qT); qT = setTimeout(() => { state.q = $("#q").value.trim().toLowerCase(); renderAll(); }, 150); };

const inRange = e => e.te >= state.from && e.ts <= state.to;
/* (#1129) a search also finds the records whose documents' text has it (util-app.js docsFound): asked once a search, from
   its third letter, and drawn again once they're in (DOC_GEN: the Timeline's drawing, timeline.js) */
const DOC_HITS = new Map();
let DOC_GEN = 0;
function docHits(q) {
  if (q.length < 3 || !PROFILE) return null;
  const k = DOCS_GEN + " " + PROFILE.id + " " + q;
  if (!DOC_HITS.has(k)) {
    DOC_HITS.set(k, null);
    docsFound(PROFILE.id, q).then(ids => { DOC_HITS.set(k, ids); if (ids.size) { DOC_GEN++; if (state.q === q) renderAll(); } });
  }
  return DOC_HITS.get(k);
}
const matchQ = e => !state.q || e._q.includes(state.q) || !!docHits(state.q)?.has(e.id);
const visible = e => !e.hidden && state.cats.has(CAT_OF[e.k]?.k) && inRange(e) && matchQ(e) && matchTags(e);

/* a chart's readout: .sg-follow (index.html), so it goes into a modal dialog with the rest (util.js liveFollow), painted
   over the drawer or a phone's sheet, not under it (#755: a lab panel's strip rang a point and showed no value) */
const tip = $("#tip");
/* beside the pointer, right and below, else left or above; kept 8 px inside the screen (#476: a phone's 270 px tip ran
   off its left), and where it fits on neither side, over the pointer's column, above or below it */
function showTip(nodes, ev, keep = null) {   // keep: a chart's box, to go under (else over) where the tip is too wide for either side of the point (chartkit.js ckTip, #740)
  tip.replaceChildren(...nodes.filter(Boolean)); tip.style.display = "block";
  const pad = 14, m = 8, r = tip.getBoundingClientRect(), W = document.documentElement.clientWidth, H = innerHeight, {clientX: cx, clientY: cy} = ev;
  const side = cx + pad + r.width <= W - m ? cx + pad : cx - pad - r.width >= m ? cx - pad - r.width : null;
  const y = keep && side == null ? (keep.bottom + m + r.height <= H - m ? keep.bottom + m : keep.top - m - r.height) : cy + pad + r.height <= H - m ? cy + pad : cy - pad - r.height;
  const clamp = (v, size, max) => Math.max(m, Math.min(v, max - m - size));
  tip.style.left = clamp(side ?? cx - r.width / 2, r.width, W) + "px"; tip.style.top = clamp(y, r.height, H) + "px";
}
function hideTip() { tip.style.display = "none"; }
addEventListener("keydown", e => { if (e.key === "Escape") hideTip(); });   // a hover's readout goes with Escape, the pointer left where it is (1.4.13, #202)
function showEvTip(e, ev, more = null) {   // more: one extra line under the sub (a void claim's "Claim denied", #1667)
  if (!e) return; const c = CAT_OF[e.k], abn = tlAbn(e);   // a lab draw's, under a search its tests' (timeline.js, #464)
  showTip([el("div", {class: "v", text: e.title}),
    el("div", {class: "s"}, el("span", {class: "k", style: {background: c.color}}), `${KIND_LABEL[e.k]} · ${e.k === "cycle" ? cycleWhen(e) : e.end && e.te - e.ts > DAY ? fmtD(e.ts) + " – " + fmtD(e.te) : fmtDT(e.ts)}`),
    e.sub ? el("div", {class: "s", text: e.sub}) : null,
    more ? el("div", {class: "s", text: more}) : null,
    abn ? el("div", {class: "s", style: {color: "var(--crit)"}, text: `▲ ${abn} value${abn > 1 ? "s" : ""} ${flaggedWords(tlAbnFlags(e) || [], "short")}`}) : null], ev);   // (#819)
}

/* milestones: named dates (diagnosis, surgery, treatment start...) from the settings (CFG.milestones), oldest first.
   Period keys "m0", "m1"... mean "since that milestone"; the older saved key "dx" means the primary one. */
let MILESTONES = [];
const primaryMs = () => MILESTONES.find(m => m.primary) || MILESTONES[0] || null;
const msKey = m => m ? "m" + MILESTONES.indexOf(m) : "all";
const isMsKey = k => k === "dx" || /^m\d+$/.test(k || "");
const msOf = k => k === "dx" ? primaryMs() : isMsKey(k) ? MILESTONES[+k.slice(1)] || null : null;
const lcLabel = s => /^[A-Z][a-z]/.test(s) ? s[0].toLowerCase() + s.slice(1) : s;   // "Treatment start" -> "treatment start", "CAR-T" stays
/* the old tab ids (#172): Trends and Lab heatmap are the Labs tab's chart and heatmap. -> [tab, labsView]. LABS_VIEWS:
   Labs' views, Latest the first (#993, #1160) */
const TAB_ALIAS = {trends: ["labs", "chart"], heatmap: ["labs", "heatmap"]};
const LABS_VIEWS = ["latest", "chart", "heatmap", "compare"];
const tabAlias = (t, view) => TAB_ALIAS[t] || [t, LABS_VIEWS.includes(view) ? view : "chart"];
/* (#1321, cold-load 2) what the first load uses of the tab scripts, moved here word for word: trends.js, trends-views.js, latest.js, costs.js */
function latest(s) { return ovUpToday(s.pts).at(-1); }   // (one dated ahead of today only where all are, #2033)
// the name a lab is shown by: the user's (Settings > Names, or renamed where shown: rename.js), else Sanguity's (the
// records' labNames, #1332), else the records' own (util-app.js labNameShown)
const nice = n => labNameShown(n, CFG.labNicknames, DATA && DATA.labNames);
const tvLabs = v => v.labs.filter(n => SERIES.some(s => !s.watch && s.name === n));   // the view's labs this profile has
/* what Trends charts when nothing is chosen on this device: the default view's labs, else trends.defaultLabs, else
   the one lab with numbers on file, where there's just one */
function startLabs() {
  const v = CFG.trends.views.find(x => x.default), have = v ? tvLabs(v) : [];
  const start = have.length ? have : CFG.trends.defaultLabs.filter(n => SERIES.some(s => s.name === n)), labs = SERIES.filter(s => !s.watch && s.pts.length);
  return new Set(start.length || labs.length !== 1 ? start : [labs[0].name]);
}
let ltSeen = null;   // {seen: {import, at} | null, new: Set of import ids}; null till read, or not read
async function ltSeenLoad() {
  ltSeen = null;
  try { const r = await api(`profiles/${PROFILE.id}/latest/seen`); if (r.ok) { const j = await r.json(); ltSeen = {seen: j.seen, new: new Set(j.new)}; } } catch (e) {}
}
/* three views (#1163): "summary", one plan or calendar year of its own (summaryState), the first; "claims", the chart
   and the table; "paid", payments and bills (#278). Claims and Payments and bills follow the records bar's period
   (#171, core.js; "All" is every claim on file), the bar hidden on the Summary (#1381, app.js periodBar). by: the chart's
   bars, "month" or "year" ("": by year once the claims shown span more than four years); more: a view's More figures
   open; drawn: the view last drawn ("" for the empty state) */
const costState = {q: "", cat: "", deniedOnly: false, appealed: "", sort: "d", dir: -1, limit: 25, by: "", seen: null, view: "summary", more: false, drawn: ""};
const sumOf = (rows, k) => rows.reduce((a, r) => a + (r[k] || 0), 0);
const usd2 = v => (v || 0).toLocaleString("en-US", {style: "currency", currency: "USD"});   // with its cents, as usd (#543)
const summaryState = {year: null};   // the year shown: its start ("2026-01-01"), else the one today is in
/* the claims' totals by month ("2025-03") or year ("2025"), every one from the first to the last, in order: the
   chart's bars and its table's rows (#60) */
function costBuckets(rows, by = "month") {
  const months = new Map(), yearly = by === "year", cut = yearly ? 4 : 7;
  if (!rows.length) return months;
  const first = rows.reduce((a, r) => r.d < a ? r.d : a, rows[0].d), last = rows.reduce((a, r) => r.d > a ? r.d : a, rows[0].d);
  if (yearly) for (let y = +first.slice(0, 4); y <= +last.slice(0, 4); y++) months.set(String(y), {paid: 0, owe: 0, billed: 0, n: 0});
  else for (let d = zdate(dayTs(first.slice(0, 7) + "-01")); d <= dayTs(last.slice(0, 7) + "-01"); d.setMonth(d.getMonth() + 1)) months.set(d.iso().slice(0, 7), {paid: 0, owe: 0, billed: 0, n: 0});
  for (const r of rows) { const m = months.get(r.d.slice(0, cut)); if (m) { m.paid += r.paid || 0; m.owe += r.owe || 0; m.billed += r.billed || 0; m.n++; } }
  return months;
}
