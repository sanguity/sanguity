/* Sanguity · the records page's data store (#271): the records (GET api/profiles/{pid}/data), the profile's settings
   and the watch data in one place, with what every tab reads worked out from them (EV, the events, the journal's and
   the watch's among them; STAYS, SERIES, byId, STEPS), and a change notice for each part: "events", "labs",
   "medications" (and the doses logged, the reminders), "journal" and "costs" (the out-of-pocket part, DATA.oop).
   A view says which parts it shows (storeOn) and is drawn again, in place, only when one of them changes: the tab shown
   (app.js) and the journal's card (journal.js). A change made on the page doesn't load the page again: the API's
   reply carries what it changed, put in here (storePut: journal entries, doses, reminders, a Costs mark's out-of-pocket
   part), or, for an edit, which can change any record, the records whole (storeRecords, drawer.js afterEdit); the
   offline copy takes the same reply (offline.js, #405). Switching profile still loads the page.
   Plain script, loaded in order by index.html after core.js; all files share one global scope. */
"use strict";
let CFG = DEFAULT_SETTINGS;   // the settings (core.js has the defaults)
let DATA, EV = [], STAYS = [], SERIES = [], byId = new Map(), WATCH = null, STEPS = [];
const STORE_PARTS = ["events", "labs", "medications", "journal", "costs"];
/* (#1686) when the phone last sent readings: the time Sources → Phone and watch says (the server's "received"), for
   the sidebar, the page's foot and Health; an Apple Health export's own date where no phone has sent anything */
const watchSynced = () => WATCH && (WATCH.received ? WATCH.received * 1000 : WATCH.last_payload) || null;

/* each value as the server sent it (a name map it sends is the whole map: a default nickname removed in Settings
   stays removed); a missing or malformed one keeps the default */
function applySettings(u) {
  if (!u || typeof u !== "object") return;
  const obj = v => v && typeof v === "object" && !Array.isArray(v), list = (v, d) => Array.isArray(v) ? v : d;
  CFG = {...DEFAULT_SETTINGS, ...u,
    overview: {...DEFAULT_SETTINGS.overview, ...(obj(u.overview) ? u.overview : {})},
    trends: {...DEFAULT_SETTINGS.trends, ...(obj(u.trends) ? u.trends : {})},
    labNicknames: obj(u.labNicknames) ? u.labNicknames : DEFAULT_SETTINGS.labNicknames,
    sources: obj(u.sources) ? u.sources : DEFAULT_SETTINGS.sources,
    visitWorkouts: list(u.visitWorkouts, DEFAULT_SETTINGS.visitWorkouts),
    milestones: list(u.milestones, DEFAULT_SETTINGS.milestones),
    tabs: obj(u.tabs) ? u.tabs : DEFAULT_SETTINGS.tabs,
    theme: ["light", "dark", "system"].includes(u.theme) ? u.theme : DEFAULT_SETTINGS.theme,
    units: {...DEFAULT_SETTINGS.units, ...(obj(u.units) ? u.units : {})},
    person: {...DEFAULT_SETTINGS.person, ...(obj(u.person) ? u.person : {})},
    documents: {...DEFAULT_SETTINGS.documents, ...(obj(u.documents) ? u.documents : {})}};
  CFG.overview.keyLabs = list(CFG.overview.keyLabs, DEFAULT_SETTINGS.overview.keyLabs);
  CFG.trends.defaultLabs = list(CFG.trends.defaultLabs, DEFAULT_SETTINGS.trends.defaultLabs);
  CFG.trends.views = list(CFG.trends.views, DEFAULT_SETTINGS.trends.views);
  CFG.documents.views = list(CFG.documents.views, DEFAULT_SETTINGS.documents.views);   // (documents 5, #1402)
  // milestones are a setting since #39 (the server moved those of data.json and corrections.json in once)
  MILESTONES = CFG.milestones.filter(m => m && /^\d{4}-\d{2}-\d{2}/.test(m.date || ""))
    .map(m => ({...m, date: m.date.slice(0, 10), label: m.label || "Milestone"})).sort((a, b) => a.date.localeCompare(b.date));
  if (DATA) labDayWords();   // a lab day's search words, with the names labs are shown by now (#463: a rename)
}

/* ---------------------------------------------------------------- change notices */
const storeSubs = [];   // [parts, fn]
/* fn(parts changed, a Set) whenever one of these parts changes */
const storeOn = (parts, fn) => storeSubs.push([[].concat(parts), fn]);
function storeChanged(...parts) {
  const got = new Set(parts);
  for (const [want, fn] of storeSubs) if (want.some(p => got.has(p))) fn(got);
}
/* draw() draws part of the page again; the control that had focus, if draw() replaced it, gives focus to its new self
   (the same id, or the same kind of control with the same name, shown), so a redraw doesn't drop it to the page; an ⓘ left
   open opens again (util-app.js aboutKeep); and what focus goes back to when the drawer closes is found again too */
/* (its data-* but a change's on its way, util.js sendingFrom: a button sent from and drawn again mid-save is the same one, #1206) */
const focusKey = x => { const {sending, mine, ...d} = x.dataset;
  return [x.tagName, x.type, x.id || x.getAttribute("aria-label") || (x.labels?.[0] || x).textContent.trim(), JSON.stringify(d)].join("\n"); };
/* the control in sight, clear of the bar at the top and what's over the bottom (html's scroll-padding): some of it, or
   all of it (whole) */
function inSight(x, whole) {
  const r = x.getBoundingClientRect(), pad = getComputedStyle(document.documentElement), t = parseFloat(pad.scrollPaddingTop), b = innerHeight - parseFloat(pad.scrollPaddingBottom);
  return whole ? r.top >= t - 1 && r.bottom <= b + 1 : r.bottom > t && r.top < b;
}
/* draw: as below; was: where focus was in sight before a resize ([control, its top], null: it wasn't), for a draw after one
   (sightHold) */
function keepFocus(draw, was) {
  const a = document.activeElement, key = a && a !== document.body ? focusKey(a) : null, open = aboutOpen();
  const seen = key && (was === undefined ? inSight(a) : was?.[0] === a), top = seen ? (was ? was[1] : a.getBoundingClientRect().top) : 0;
  // focus off the page (in the drawer over it, a dialog, or nowhere): the page's scroll kept as it was (#271). Left to
  // the browser, its scroll anchoring picked a node as the page was drawn, its charts placeholders, and followed it down
  // as they took their heights (150 px, a dose logged from the drawer over the Overview): no anchoring till they're drawn
  // (only on the tab and view it was drawn on: a tab switch in the meantime starts its tab at the top, app.js switchTab;
  // and only while the page is where the draw left it, or pulled up to its foot as it got shorter: a scroll since, the person's or
  // the page's own, wins. Frames don't come while the tab is in the background, or under a test's paused clock, #1202)
  const held = was === undefined && (!key || a.closest("dialog")) ? scrollY : null, on = () => [state.tab, state.labsView, state.tlView].join("/"), at = on();
  let left = null;
  if (held !== null) { scrollHold(1); requestAnimationFrame(() => requestAnimationFrame(() => { if (on() === at && (Math.abs(scrollY - left) < 1 || scrollY < left && atFoot())) keepY(held); scrollHold(-1); })); }
  draw();
  if (held !== null && on() === at) keepY(held);
  left = scrollY;
  aboutWire();   // the ⓘ drawn with it, there now to be found (util.js, #280)
  // one shown: a tab not shown keeps its controls, and a twin of the same name there can't take focus (#455)
  if (key && !a.isConnected) [...document.querySelectorAll(a.tagName)].find(x => focusKey(x) === key && x.checkVisibility())?.focus({preventScroll: true});
  // in sight before: where it was after, and wholly in sight: a page that grew shorter, scrolled up by the browser,
  // can't leave it above the top, or half over it (#469, 2.4.11); and again once the charts are drawn (#720). Put back
  // where it was first, and only then into sight if it isn't: brought into sight on the layout drawn now, its charts
  // placeholders, it went to the window's foot and stayed there, or showed there a frame (#766)
  const f = document.activeElement;
  if (seen && f !== document.body) { keepAt(f, top); keepSight(f, top); }
  aboutKeep(open);   // and one left open, open still (#447)
  drawerBack();   // and what opened the drawer, found again (drawer.js, #404)
  if (was !== undefined) { sightHeld = 0; sightNote(); }
}
/* the page's scroll anchoring off while held (keepFocus: a redraw, focus off the page, and its charts drawn after) */
let scrollHeld = 0;
const scrollHold = n => document.documentElement.classList.toggle("scroll-held", (scrollHeld += n) > 0);
/* the page back at y, scrolled there at once */
function keepY(y) { if (Math.abs(scrollY - y) >= 1) scrollTo({top: y, left: scrollX, behavior: "instant"}); }
/* the page scrolled to its foot */
const atFoot = () => scrollY >= document.documentElement.scrollHeight - innerHeight - 1;
/* f back where it was (top, its box's top before), then into sight if it isn't wholly */
function keepAt(f, top) {
  const d = f.getBoundingClientRect().top - top;
  if (Math.abs(d) >= 1) scrollBy(0, d);
  if (!inSight(f, true)) f.scrollIntoView({block: "nearest"});
}
/* where focus is in sight, as last seen (#738): a phone turned (412×900 to 900×412) has moved what has focus, a Timeline
   row 10,000 px, by the time its "resize" comes, so the redraw after it (timeline.js) can't ask keepFocus to measure
   "in sight before" then. Noted as focus moves and as the page scrolls; held from a resize (sightHold) until its redraw
   (or a second), so the browser's own scrolling as the page reflows doesn't count */
let sightWas = null, sightHeld = 0;
function sightNote() {
  if (performance.now() < sightHeld) return;
  const a = document.activeElement;
  sightWas = a && a !== document.body && inSight(a) ? [a, a.getBoundingClientRect().top] : null;
}
addEventListener("focusin", sightNote);
addEventListener("scroll", sightNote, {passive: true});
const sightHold = () => { sightHeld = performance.now() + 1000; return sightWas; };
/* charts are drawn a frame after the page around them (health.js hChart, the workouts' calendar…), placeholders till
   then: as they take their heights, f, in sight as it's drawn, goes down, past the window's foot or under the phone's
   tab bar (#720, 2.4.11). Once they're drawn (this frame's callbacks run in turn, theirs first) it goes back to where it
   was, or into sight (#766: in sight, it was left where the charts above it had moved it, 50 to 130 px down).
   And it's kept there while the page settles (#1948): rows drawn anew with content-visibility, the Timeline's (app.css
   .tl-row), take their own heights only as they come near the window, a frame or more later, and the browser's scroll
   anchoring follows them only in part, or not at all (a phone turned: a row put back at y 202 was left at 34, under the
   top bar, as the 190 px above it settled). Each frame, if the page round it has moved it, it's put back again; till
   it has stayed put a second (5 s at most), or the person presses a key, wheels, touches or presses (a scrollbar
   too), a scroll moves it with the page round it as it was (the page's own: that one wins), focus moves on, or the
   next keepSight begins. Only where the page's scroll alone moves it: not in a dialog, the top bar or anything fixed
   or sticky, nor in a box that scrolls (a card's table, .tablewrap: health.js's Show more), whose own scroll this
   can't tell from the page settling; those get the first frame only, as before */
let sightKeeps = 0, sightInput = 0;
for (const k of ["keydown", "wheel", "touchstart", "pointerdown"]) addEventListener(k, () => sightInput++, {capture: true, passive: true});
const scrollsWith = f => {
  for (let x = f; x; x = x.parentElement) {
    const s = getComputedStyle(x);
    if (["fixed", "sticky"].includes(s.position)) return false;
    if (x !== f && x !== document.body && x !== document.documentElement && ["auto", "scroll"].includes(s.overflowY) && x.scrollHeight > x.clientHeight) return false;
  }
  return true;
};
function keepSight(f, top) {
  const me = ++sightKeeps, input = sightInput, t0 = performance.now(), held = scrollsWith(f);
  let y = 0, at = 0, still = t0;
  const step = first => {
    if (document.activeElement !== f) return;
    const now = performance.now();
    if (first) keepAt(f, top);
    else if (me !== sightKeeps || input !== sightInput) return;
    else {
      const r = f.getBoundingClientRect().top;
      if (Math.abs(r - at) >= 1) {
        // a scroll, the page round it as it was, the page's own: that one wins (but not the page pulled up to its foot as it got
        // shorter). One not counted above that lands in the same frame as the page settling is taken for the settling and
        // undone, once: if it goes on, the next frame sees it alone, the page round it as it was, and the hold ends
        if (Math.abs(r + scrollY - at - y) < 1 && !(scrollY < y && atFoot())) return;
        keepAt(f, top); still = now;
      }
    }
    y = scrollY; at = f.getBoundingClientRect().top;
    if (held && now - still < 1000 && now - t0 < 5000) requestAnimationFrame(() => step(false));
  };
  requestAnimationFrame(() => step(true));
}

/* ---------------------------------------------------------------- the records */
/* the records as the API sends them (with WATCH and CFG already in): every event and series made ready to draw, the
   watch's charts and workouts joined to them, the journal, the medications and their log; then a notice for each part */
function storeRecords(data) {
  DATA = data; byId = new Map();
  for (const e of DATA.events) {
    e.ts = zParse(e.t); e.te = e.end ? zParse(e.end) : e.ts;
    e._q = e._q0 = (e.title + " " + (e.sub || "") + " " + (KIND_LABEL[e.k] || "") + " " + (KIND_WORDS[e.k] || "") + " " + keyDocWords(e)).toLowerCase();   // (_q0: before labDayWords; a key document's kind, #1135)
    byId.set(e.id, e);
    if (e.k === "lab") { const d = DATA.details[e.id]; e.n = d ? d.ids.length : 1; }
  }
  EV = [...DATA.events];
  STAYS = DATA.events.filter(e => e.k === "stay");
  for (const e of DATA.events) if (e.k === "lab" && e.sub) e.sub = labDaySub(e);   // its panels as Labs names them (util-app.js, #451)
  for (const s of DATA.labs) {
    for (const p of s.pts) { p.ts = zParse(p[0]); p.raw = p[5] != null && p[5] !== "" ? p[5] : p[1]; }
    for (const p of s.txt || []) { p.ts = zParse(p[0]); p.raw = p[1]; }
  }
  // #44: results with no range of their own (ranges.js). Before the units, since an override is stated in the
  // reported unit and is then converted with the values (#41)
  RANGES_USED = applyRangeOverrides(DATA.labs, rangeConfig(CFG));   // with About this person's birth date and sex (#194)
  saidApart(DATA.labs); applyUnits(DATA.labs); applyUnitsToRows(DATA.labs, DATA.details);   // this person's units, exact conversions only (units.js, #41)
  // each unit as people write it (util-app.js unitSaid, #1103): the series', what a converted one came in, the drawer rows'
  for (const s of DATA.labs) { s.unit = unitSaid(s.unit); if (s.uc) s.uc.from = unitSaid(s.uc.from); }
  rowUnitsSaid(DATA.details);
  SERIES = joinSeries(DATA.labs);   // one chart per test, whichever imports brought it (same.js)
  labDayWords();   // a lab day found by its tests' names (#459)
  STEPS = [];
  if (WATCH) storeWatch();
  journalLoad();   // the journal's entries join EV as events of kind "journal" (journal.js)
  if (CYCLE.length) { for (const e of CYCLE) byId.set(e.id, e); EV = EV.concat(CYCLE); }   // cycle tracking, loaded once (cycle.js, #183)
  medsLoad();      // each medication's spans and fills (meds.js, #50)
  medLogLoad();    // the medication log: doses typed in and the phone's (medlog.js, #235)
  storeSpan();
  // what was worked out from the records before: the calendar years, Body and activity's data, the details opened
  YEARS = null; H = null; G = undefined; DETAILS_GOT.clear(); DETAILS_MISSED.clear();
  if (booted && state.preset !== "custom") setPeriod(state.preset);   // a period ending at the latest record
  storeChanged(...STORE_PARTS);
}
/* a lab day's search words (#459): besides its title, panels and kind, its reports' titles (the panels again, as the
   records spell them) and its tests' names, as the records and Labs name them ("ferritin" finds the draws with a
   Ferritin result, not only "iron studies"). Its tests are its own results, not its day's (util-app.js labDraws, #470:
   an outside lab's creatinine typed in on a clinic draw's day isn't the clinic draw's), kept as e.res [[series,
   point]] for its badge (timeline.js tlAbn, #782), a visit's Vitals aside. Made again when the settings
   change (applySettings): a lab renamed is found by its new name at once, and no longer by the old (#463) */
function labDayWords() {
  const draws = DATA.events.filter(e => e.k === "lab"), listed = e => (DATA.details[e.id]?.ids || []).map(i => byId.get(i)).filter(x => isFinite(x?.ts));
  const own = labDraws(draws.map(e => ({id: e.id, imp: e.imp, ts: e.ts, at: listed(e).map(x => x.ts), items: listed(e).map(x => [x.ts, x.imp]),
    folded: listed(e).flatMap(x => (x.folded || []).map(([i, t, n]) => [i, zParse(t), n]))})),   // (#972)
    SERIES.filter(s => !s.watch && s.panel !== "Vitals"), p => p.ts, isoDay);
  for (const e of draws) {
    const d = DATA.details[e.id], names = [...new Set((e.res = own.get(e.id)).map(([s]) => s.name))];
    e._q = e._q0 + " " + [...(d ? d.ids.map(i => byId.get(i)?.title || "") : []), ...names, ...names.map(nice), ...wordsOnly(DATA.labs, listed(e).map(x => x.ts))].join(" ").toLowerCase();
  }
}
/* the records' span, every lab result (#841) and the watch's last day included, and the journal's and cycle
   tracking's entries (EV, #472): one written after the latest import is in the period that ends at the latest
   record, as the palette finds it. A lab result dated after today (a year typed wrong) counts up to today, as the
   person's own entries do, or every period would end there with the real records before its start (#1671).
   state.last: the latest entry, where All ends (core.js setPeriod, #475); the person's own no more than a year ahead, so
   a year typed wrong (2207) doesn't squeeze every chart (#479) */
function storeSpan() {
  let min = Infinity, max = -Infinity, last = -Infinity;
  // the person's own entries (journal, mood, cycle) count up to today, not past it: one dated ahead mustn't move the
  // end of every period there (#472)
  const own = new Set(["journal", "mood", "cycle"]), labs = new Set(["lab", "labitem"]), today = dayTs(zToday()) + DAY - 1;
  for (const e of EV) if (isFinite(e.ts)) { const t = own.has(e.k) || labs.has(e.k) ? Math.min(e.ts, today) : e.ts; if (t < min) min = t; if (t > max) max = t; const l = own.has(e.k) ? Math.min(e.ts, today + 366 * DAY) : e.ts; if (l > last) last = l; }
  // every result too (#841): one with no lab event (a profile of results alone, which didn't open; a draw hidden by
  // hand, #950) is in All, never past its end
  for (const s of SERIES) if (!s.watch) for (const p of s.pts) if (isFinite(p.ts)) { const t = Math.min(p.ts, today); if (t < min) min = t; if (t > max) max = t; if (p.ts > last) last = p.ts; }
  // a medication of your own (#1091) as the journal's: its start and stop, up to today (one alone is a profile's records).
  // With a lab or a record on file it never moves the start back (#1742: one started in 1850 squeezed the overview strip
  // and All into a sliver); inside the span it counts as it did
  const had = isFinite(min);
  for (const m of MEDS) if (m.own) for (const s of m.spans) for (const t of [s.ts, s.te ?? s.ts]) if (isFinite(t)) { const x = Math.min(t, today); if (!had && x < min) min = x; if (x > max) max = x; if (x > last) last = x; }
  // a follow-up (#1138) or a records request (#1133) alone is a profile's records too: the day it was noted, so its
  // periods have a day to end on
  for (const f of [...DATA.followups || [], ...DATA.requests || []]) { const x = Math.min(f.at * 1000, today); if (isFinite(x)) { if (x < min) min = x; if (x > max) max = x; if (x > last) last = x; } }
  // a bill typed in (#1155) and a payment, typed in or from a payments spreadsheet (#1199: a profile of payments alone
  // didn't open, "Invalid time value"), on its day up to today
  for (const x of [...((DATA.oop || {}).bills || []).map(b => b.service), ...((DATA.outOfPocket || {}).payments || []).map(r => r.d)]
    .map(d => /^\d{4}-\d\d-\d\d/.test(d || "") ? Math.min(dayTs(d.slice(0, 10)), today) : NaN)) if (isFinite(x)) { if (x < min) min = x; if (x > max) max = x; if (x > last) last = x; }
  state.min = min; state.max = max; state.last = last;
  // the phone's and typed-in readings one by one (blood pressure, temperature, oxygen, a glucose meter's) and the CGM's
  // days, which are in no series (#1155: a reading typed in today was after every period's end, its mark not drawn,
  // its tooltip found at the edge), up to today
  const W = typeof WATCH === "object" && WATCH || {}, wt = s => String(s).length > 10 ? zParse(s) : dayTs(s);
  const timed = [...["bp_readings", "temp_readings", "spo2_readings", "glucose_readings"].map(k => (W[k] || []).map(r => Array.isArray(r) && r[0])),
    ...(W.metrics || []).filter(m => m.key.startsWith("glucose_")).map(m => m.pts.map(p => p[0]))];
  for (const ts of timed) for (const s of ts) { const x = s ? Math.min(wt(s), today) : NaN; if (!isFinite(x)) continue;
    state.max = Math.max(state.max, x); if (min === Infinity) state.min = Math.min(state.min, x); }
  // the watch's last day, a reading left out among them (#783: All ended at the last kept, the scale's later ones on
  // no period); with no records at all (a phone's readings, or weights typed in, alone), its first day too
  for (const s of SERIES) if (s.watch) for (const p of [s.pts[0], s.pts.at(-1), ...(s.out || [])]) if (p) {
    state.max = Math.max(state.max, p.ts); if (min === Infinity) state.min = Math.min(state.min, p.ts);
  }
  // records with no day among them that a period shows (#1199, #1207: a profile of problems typed in, an upcoming
  // appointment or family history alone, which didn't open, "Invalid time value"): from the earliest day those have
  // (a problem's since, an appointment's up to today) to today, so the periods have a day to start and end on. Only
  // then: with anything else on file a problem's since or an appointment ahead doesn't move every period's ends
  if (!isFinite(state.min) || !isFinite(state.max)) {
    const had = [...(DATA.problems || []).map(p => p?.date), ...(DATA.upcoming || []).map(u => u?.t)]
      .map(d => /^\d{4}-\d\d-\d\d/.test(d || "") ? dayTs(d.slice(0, 10)) : NaN).filter(isFinite);
    state.min = Math.min(dayTs(zToday()), ...had); state.max = dayTs(zToday());
  }
  if (!isFinite(state.last)) state.last = state.max;
}
/* the scale's weights left out (#754): one more than 12% from the median of the other weights, the scale's and the
   visits', less than 90 days either side, where there are 3 or more (a profile's weight typed into another app,
   someone else on the scale), and one not above 0. Never a weight typed in on Sources (typed: a Set of their days),
   nor one taken before 18 (born: About this person's birth date; growth charts judge a child's weights, not a
   median): #783. Both are among the others. The server leaves out the same in the visit summary and share links
   (measures.py scale_left_out, step for step). scale: [[day, weight]], clinic: [[time, weight]] in the same unit ->
   the scale's days left out. It's worked out for every page, so in one pass through the weights in time order,
   those within 90 days kept in order of weight as it goes, not sorted again for each (ten years of a daily scale: a
   few milliseconds, #201) */
const W_OUT = {days: 90, share: .12, adult: 18, why: "more than 12% from the median of the weights within 90 days of it"};
function weightsOut(scale, clinic, typed = new Set(), born = "") {
  const day = d => Date.parse(String(d).slice(0, 10) + "T00:00:00Z") / DAY, out = new Set();   // whole days, as the server's
  const ok = v => typeof v === "number" && v > 0;
  const ref = [...scale, ...clinic].map(([d, v]) => [day(d), v]).filter(r => isFinite(r[0]) && ok(r[1])).sort((x, y) => x[0] - y[0]);
  const win = [], at = v => { let lo = 0, hi = win.length; while (lo < hi) { const m = (lo + hi) >> 1; if (win[m] < v) lo = m + 1; else hi = m; } return lo; };
  let i = 0, j = 0;   // ref[i] to ref[j - 1]: the weights within 90 days of this one, their values in win, in order
  for (const [d, v] of scale.map(p => [p[0], p[1], day(p[0])]).sort((p, q) => p[2] - q[2])) {
    if (!ok(v)) { out.add(d); continue; }
    const age = born ? ageOn(born, d) : null;
    if (typed.has(d) || age != null && age < W_OUT.adult) continue;
    const t = day(d);
    for (; j < ref.length && ref[j][0] < t + W_OUT.days; j++) win.splice(at(ref[j][1]), 0, ref[j][1]);
    for (; i < j && ref[i][0] <= t - W_OUT.days; i++) win.splice(at(ref[i][1]), 1);
    // the others: win less this one (its value at at(v)); of an even count, the upper of the two middles
    const n = win.length - 1, k = n >> 1, mid = k < at(v) ? win[k] : win[k + 1];
    if (n >= 3 && Math.abs(v - mid) / mid > W_OUT.share) out.add(d);
  }
  return out;
}
/* the watch data from the Health Connect receiver, joined to the records: its charts in SERIES, its workouts, ECGs and
   rhythm notifications in the events */
function storeWatch() {
  const M = Object.fromEntries((WATCH.metrics || []).map(m => [m.key, m]));
  const byDay = k => Object.fromEntries(M[k] ? M[k].pts : []);
  const mkPts = m => m.pts.map(([d, v]) => { const p = [d + "T12:00:00", v, null, null, "", ""]; p.ts = dayTs(d); p.day = d; return p; });
  const add = (m, extra) => { const pts = mkPts(m); const s = {name: m.name, unit: m.unit, panel: m.group === "Body" ? "Body · smart scale" : "Watch · " + m.group, n: pts.length, pts, txt: [], watch: true, key: m.key, kind: "line", conv: m.conv, ...extra}; SERIES.push(s); return s; };
  if (M.hr_avg) {   // one chart: daily average inside a low–high band
    const lo = byDay("hr_min"), hi = byDay("hr_max");
    const s = add(M.hr_avg, {name: "Heart rate", key: "hr", kind: "band"});
    for (const p of s.pts) { p.lo = lo[p.day]; p.hi = hi[p.day]; }
  }
  if (M.sleep_h) {  // stacked deep / REM / light per night
    const parts = {deep: byDay("sleep_deep_min"), rem: byDay("sleep_rem_min"), light: byDay("sleep_light_min")};
    const s = add(M.sleep_h, {name: "Sleep", key: "sleep", kind: "stack"});
    for (const p of s.pts) p.parts = {deep: (parts.deep[p.day] || 0) / 60, rem: (parts.rem[p.day] || 0) / 60, light: (parts.light[p.day] || 0) / 60};
  }
  if (M.steps) { add(M.steps, {kind: "bars"}); STEPS = mkPts(M.steps).map(p => [zParse(p.day + "T00:00:00"), p[1]]); }
  const cw = DATA.clinicWeights || [];
  if (M.weight || cw.length) {
    const s = add(M.weight || {key: "weight", name: "Weight", unit: "lb", group: "Body", pts: [], conv: DATA.unitConv?.lb}, {name: "Body weight", key: "weight"});
    // the scale's weights left out here, where the series is made, so every page has the same ones (#754), never one
    // typed in or a child's (#783): the visits' weights fill their days, as any other day without one; s.out, those
    // left out (as sent, not converted)
    const out = weightsOut(s.pts.map(p => [p.day, p[1]]), cw, new Set(M.weight?.typed || []), personOf().birthDate);
    s.out = s.pts.filter(p => out.has(p.day)); s.pts = s.pts.filter(p => !out.has(p.day));
    const have = new Set(s.pts.map(p => p.day));
    for (const [t, v, org] of cw) {
      const day = t.slice(0, 10); if (have.has(day)) continue; have.add(day);
      const p = [day + "T12:00:00", v, null, null, "", "", "Clinic"]; p.ts = dayTs(day); p.day = day; p.org = org; s.pts.push(p);
    }
    s.pts.sort((a, b) => a.ts - b.ts); s.n = s.pts.length;
  }
  const folded = new Set(["weight", "hr_avg", "hr_min", "hr_max", "sleep_h", "sleep_deep_min", "sleep_rem_min", "sleep_light_min", "sleep_awake_min", "steps"]);
  for (const m of WATCH.metrics || []) if (!folded.has(m.key) && !m.key.startsWith("glucose_")) add(m);   // glucose: Body and activity's own (#181)
  const wids = new Set();   // ids from when each started (palette.js watchId, #534)
  for (const x of WATCH.exercise || []) {
    const ev = {id: watchId(x, "exercise", wids), t: x.start, end: x.end, k: "exercise", title: x.name.replace(/_/g, " "), sub: `${x.minutes} min`};
    ev.ts = zParse(ev.t); ev.te = zParse(ev.end); ev._q = (ev.title + " workout exercise").toLowerCase();
    DATA.events.push(ev); byId.set(ev.id, ev); DATA.details[ev.id] = {type: "exercise", kind: x.kind, minutes: x.minutes, hr: x.hr};   // hr: heart rate zones (#197)
  }
  ecgLoad(wids);   // ECGs and irregular rhythm notifications (ecg.js, #182)
  EV = [...DATA.events];
  applyUnits(SERIES.filter(s => s.watch));   // after the clinic weights joined the scale's (#41)
}
/* a change's reply (the API's, #271) put in: list, the records' list it changed ("journal", "doses" or "reminders"),
   reply[list] the rows added or changed, reply.removed the ids of those removed; or "oop", a Costs mark's, reply.oop
   the out-of-pocket part whole (#405). Only what follows from it is worked out again, and the part it belongs to gets
   its notice. */
function storePut(list, reply) {
  if (list === "oop") { DATA.oop = reply.oop || undefined; YEARS = null; storeSpan(); if (booted && state.preset !== "custom") setPeriod(state.preset); storeChanged("costs"); return; }   // a bill's day in the span (#1155)
  DATA[list] = putRows(DATA[list], list, reply);
  if (list === "journal") {   // the span with it, and a period ending at the latest record with that (#472)
    journalLoad(); YEARS = null; storeSpan();
    if (booted && state.preset !== "custom") setPeriod(state.preset);
  } else if (list === "doses") medLogLoad();
  storeChanged(list === "journal" ? "journal" : "medications");
}
/* a list's rows with a change's reply put in, as the server lists them: reminders as they were set, the rest by date
   (the offline copy's too, offline.js) */
function putRows(rows, list, reply) {
  const gone = new Set([...(Array.isArray(reply.removed) ? reply.removed : []), ...(reply[list] || []).map(x => x.id)]);   // (a supply count's DELETE: removed is the count, for Undo)
  return (Array.isArray(rows) ? rows : []).filter(x => !gone.has(x.id)).concat(reply[list] || [])
    .sort((a, b) => list !== "reminders" && ((a.t > b.t) - (a.t < b.t)) || a.id - b.id);
}
