/* Sanguity · Overview tab.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* a record that says there's no known allergy (server/problems.py's marked; in a copy kept from before it, the plainest words with nothing beside them): listed as recorded, never counted as one */
const ovNoneKnown = p => p.noneKnown ?? (!p.severity && !p.criticality && !p.note && ![].concat(p.reactions ?? []).length && (!p.code || ["716186003", "409137002", "429625007", "428607008"].includes(String(p.code))) && [p.substance, (p.name || "").replace(/^Allergy:\s*/, "")].every((w, i, all) => /^(nka|nkda|nkfa|no known ((drug|food|environmental) )?allerg(y|ies))$/i.test(String(w || all[1 - i] || "").trim())));
/* ---------------------------------------------------------------- overview */
// hint text built from the data, so no provider or insurer names live in the page
const listOf = (xs, sep = " and ") => { const u = [...new Set(xs.filter(Boolean))]; return u.length < 2 ? (u[0] || "") : u.slice(0, -1).join(", ") + sep + u.at(-1); };
const monthYear = d => zdate(dayTs(d.slice(0, 10))).toLocaleDateString(undefined, {month: "short", year: "numeric"});
const reactionsOf = p => Array.isArray(p.reactions) ? p.reactions : typeof p.reactions === "string" && p.reactions.trim() ? [p.reactions.trim()] : [];   // an allergy's (a text alone, as a file once saved may have it, is one)
function insurerSpans(rows) {   // [[insurer, first date, last date]] in order of first claim
  const by = new Map();
  for (const r of rows) { if (!r.ins) continue; const v = by.get(r.ins); if (!v) by.set(r.ins, [r.d, r.d]); else { if (r.d < v[0]) v[0] = r.d; if (r.d > v[1]) v[1] = r.d; } }
  return [...by.entries()].map(([n, [a, b]]) => [n, a, b]).sort((p, q) => p[1].localeCompare(q[1]));
}
/* a tile's sparkline (chartkit.js ckSpark, #299): a lab's latest in its colour, the watch's and scale's a measure (#301) */
/* (labSpark, lab-ledger.js: a lab's sparkline in its colour) */
/* a tile or row to its lab's chart on Labs, over the Overview's period (#1681: it opened at 6 months whatever the page
   showed): ovSpan's 6 months, 1 year, 2 years and All are the records bar's presets of the same keys, its Since <the
   primary milestone> the bar's Since for that milestone (msKey) */
const ovSpanPeriod = () => { const k = ovSpanOf(ovLastDraw())[0]; return k === "ms" ? msKey(primaryMs()) : k; };
function goSeries(name) { state.sel.add(name); state.labsView = "chart"; setPeriod(ovSpanPeriod()); pickTab("labs"); }
// RANGE_NOTE (ranges.js): beside every out-of-range colouring (Labs has the same line in index.html)

/* ---- readings taken at home as tiles (#225): blood pressure, glucose and body temperature, chosen under Settings →
   Overview → Home readings, in Body and activity after the watch's (#274). Each the latest reading, at home or at a visit, with
   its date and where it came from (health-data.js's hVitals and gData, the same readings as Body and activity); a click
   opens its card. */
function homeTiles() {
  const want = (CFG.overview || {}).homeTiles || [];
  if (!want.length) return [];
  const V = hVitals(), out = [];
  const latest = rows => rows.reduce((m, r) => !m || r.t > m.t ? r : m, null);
  const where = r => r.home ? `at home · ${r.src}` : `at a visit · ${r.src}`;
  // a reading at home above or below a target of the person's own, in words (#234): " · systolic ▲ above your target"
  const mine = (r, names) => r && r.home && r.tf ? r.tf.map((f, i) => f ? `${names[i]} ${tgtWord(f)}`.trim() : "").filter(Boolean).map(t => " · " + t).join("") : "";
  const tile = (label, val, unit, sub, id) => el("button", {class: "tile home-tile", "data-home": id.slice(3), onclick: () => tabThen("health", () => openVital(id))},   // (#1321: Body's scripts first)
    el("span", {class: "lbl"}, el("span", {text: label})), el("span", {class: "val"}, val, el("small", {text: unit})),
    // a date kept on one line (#330), and each "·" with the word before it (#379, #385): else a line can start with
    // one, as "· at home · Typed in" under the reading's date and time (a time keeps its AM or PM, keepDates)
    el("span", {class: "delta"}, keepDates(sub.replaceAll(" · ", "\u00a0· "))));
  for (const k of want) {
    if (k === "bp") {
      const r = latest([...V.bp.home, ...V.bp.clinic]);
      out.push(tile("Blood pressure", r ? bpText(r) : "–", "mmHg", r ? `${fmtDT(r.t)} · ${where(r)}${mine(r, ["systolic", "diastolic"])}` : "no readings yet", "#h-bp"));
    } else if (k === "temp") {
      const r = latest([...V.temp.home, ...V.temp.clinic]);
      out.push(tile("Body temperature", r ? r.v[0].toFixed(1) : "–", V.temp.unit, r ? `${fmtDT(r.t)} · ${where(r)}${mine(r, [""])}` : "no readings yet", "#h-temp"));
    } else if (k === "glucose") {
      if (G === undefined) G = gData();
      const m = G && G.meter.length ? G.meter.at(-1) : null, d = G && G.days.length ? G.days.at(-1) : null;
      if (d && (!m || d.t >= m[0] - DAY / 2)) out.push(tile("Blood glucose", G.fmt(d.avg), `${G.unit} avg`,
        `${fmtD(d.t)} · the day's CGM average (${G.fmt(d.lo)}–${G.fmt(d.hi)}) · phone app${d.oin != null ? ` · ${gPct(d.oin)} in your own range` : ""}`, "#h-glucose"));
      else out.push(tile("Blood glucose", m ? G.fmt(m[1]) : "–", G ? G.unit : "", !m ? "no readings yet"
        : (m[2] ? `${fmtDT(m[0])} · a meter reading at home · ${[m[2], m[3]].filter(Boolean).join(", ")}`   // typed in, its meal note (#232)
        : `${fmtDT(m[0])} · a meter reading · from a phone app`) + (m[4] ? ` · ${tgtWord(m[4])}` : ""), "#h-glucose"));   // against your target (#234)
    }
  }
  return out;
}

/* ---- the Overview as cards, each answering a question (#274, plan #243), each titled inside itself in one style: its
   h2 under the page's h1, a muted line under it (ovHead). In two columns the labs and readings on the left, and on the
   right Up next, today's doses, follow-ups, problems, Recent activity, the rest of the health record (allergies, key
   documents, immunizations, family history) and the insurance costs. In one column today's doses come first, so they
   stay on a phone's first screen (#440), then the featured trend, Key labs, Body and activity, Up next and the rest. A card
   with nothing in it says what would be there (#440), as Key labs does. */
const ovHead = (title, ...more) => el("div", {class: "ov-h"}, el("h2", {text: title}), ...more);
const ovEmpty = (title, what, id = null) => el("div", {class: "card ov-card", id}, ovHead(title), emptyState(what, null, {cls: ""}));
/* "today", "tomorrow", "in 9 days", "in 3 weeks", "in 4 months", "in 72 years": a day (YYYY-MM-DD) from today, in
   this person's zone; years beyond 24 months (#1103: it was "in 867 months") */
function inDays(day) {
  const n = Math.round((dayTs(day) - dayTs(zToday())) / DAY), m = Math.round(n / 30.4), y = Math.round(n / 365.25);
  return n <= 0 ? "today" : n === 1 ? "tomorrow" : n < 14 ? `in ${n} days` : n < 61 ? `in ${Math.round(n / 7)} weeks`
    : m <= 24 ? `in ${m} months` : `in ${y} year${y === 1 ? "" : "s"}`;
}
const summaryHref = () => `sharing.html?profile=${PROFILE.id}#summary`;   // the visit summary (#168), the next appointment chosen
/* an appointment's day (YYYY-MM-DD) in this person's zone: a date alone is that day, a time with Z or an offset the day
   it falls on here (dates.js zParse); null when t isn't a date ("T14:30", "2026-13-45"), so it's left out, as the
   server's visit summary leaves it out, not thrown on */
const upDay = u => {
  if (!u || typeof u.t !== "string" || isNaN(Date.parse(u.t.slice(0, 10) + "T12:00:00Z"))) return null;
  const t = zParse(u.t); return Number.isFinite(t) ? isoDay(t) : null;
};
/* the appointments from today on, the soonest first */
const upFrom = today => (DATA.upcoming || []).filter(u => upDay(u) && upDay(u) >= today).sort((a, b) => zParse(a.t) - zParse(b.t));
const upWhen = u => fmtD(dayTs(upDay(u))) + (u.t.length > 10 ? ", " + fmtTime(zParse(u.t)) : "");

/* a way to another tab, one look on the Overview (#440): a link drawn as a button, with its arrow. A click with Ctrl, ⌘,
   Shift or Alt is the browser's (a new tab or window), as the tabs' own are (app.js) */
const ovGo = (tab, text, go = () => pickTab(tab)) => el("a", {class: "btn", href: "#" + tab, onclick: ev => {
  if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return;
  ev.preventDefault(); go(); }}, text + " ", icon("arrow-right"));

function ovToday() {
  // today's medication doses (medlog.js, #235): how they look and work is the dose list's own. With the Medications
  // tab shown, the next few, one line each, so the card stays short on a phone's first screen (#440), and the way to
  // the tab under them, whoever is looking: to the rest, or to the tab
  const meds = shownTabs().includes("medications") && MEDS.length, doses = todayDoses({few: meds ? 3 : 0, head: el("h2", {text: "Today's medication doses"})});
  const more = doses ? +doses.dataset.more || 0 : 0, go = meds ? ovGo("medications", more ? `${more} more on Medications` : "Open Medications") : null;
  if (doses && go) doses.querySelector(".dose-week").after(go);
  // (refill 5, #1667) one line under its heading when one is running low by the count: the count asked for here, once
  // Today's doses is drawn, after the records, never waited for (supply.js; the line put in when it's in)
  if (doses) { supplyLoad(); supplyMark(doses); }
  // (#1359) none running today: those listed as current but starting later say so (the soonest named); only past ones give each an end
  const ahead = MEDS.filter(m => mrCurrent(m) && !mrStarted(m)).sort((a, b) => medSince(a) - medSince(b)), first = ahead[0];
  const none = !first ? "None listed as current: the records give each an end."
    : ahead.length === 1 ? `None started yet: ${first.name} starts ${fmtD(medSince(first))}.`
    : `None started yet: ${ahead.length} start after today, the first ${first.name} on ${fmtD(medSince(first))}.`;
  return doses || (go && el("div", {class: "card", id: "ovMeds"}, el("h2", {text: "Medications"}),
    el("p", {class: "hint", text: none}), go)) || null;
}
/* the appointments from today on, the next first, each saying when ("In 9 days") and opening its details; and the
   visit summary to prepare for the next. A row as the design draws it: a badge with the month over the day, what it
   is, who and where, then when, in ink (not a flag's colour: an ordinary visit). "Scheduled at" under the title only
   where a row shown doesn't name its place; and how many questions are left to ask, where it has a visit prep (prep.js) */
function ovUpcoming() {
  prepLoad();   // the questions left to ask on each row, once read, and the after rows (prep.js, #1668): read with no appointment to come too
  const up = upFrom(zToday());
  if (!up.length) return null;
  const FEW = 4, at = up.slice(0, FEW).some(u => !u.where) ? listOf(up.map(u => u.where)) : "";   // (said on every row: not again)
  const uc = el("div", {class: "card", id: "ovUpcoming"}, el("h2", {text: "Up next"}), at ? el("p", {class: "hint", text: "Scheduled at " + at}) : null);
  up.slice(0, FEW).forEach((u, i) => { const d = zdate(dayTs(upDay(u))); uc.append(el("div", {class: "ov-row up-row", "data-up": i, ...pressable(ev => openFrom(ev.currentTarget, () => openUpcoming(u)))},
    el("span", {class: "up-date", "aria-hidden": "true"}, ...dayBadge(d)),
    el("span", {class: "n", text: u.title || "Appointment"}),
    [u.who, u.where].some(Boolean) ? el("span", {class: "s", text: [u.who, u.where].filter(Boolean).join(" · ")}) : null,
    el("span", {class: "r"}, ...keepDates(`${capFirst(inDays(upDay(u)))} · ${upWhen(u)}`)), prepAskTag(u))); });
  if (up.length > FEW) uc.append(el("p", {class: "hint mt-2", text: `${up.length - FEW} more scheduled through ${fmtD(dayTs(upDay(up.at(-1))))}`}));
  uc.append(el("a", {class: "btn mt-3", href: summaryHref()}, "Prepare a visit summary ", icon("arrow-right")));
  return uc;
}
/* an upcoming appointment's details, in the drawer (drawer.js) */
function openUpcoming(u) {
  if (drawerHeld(openUpcoming, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  state.selEv = null;
  const procs = (Array.isArray(u.procs) ? u.procs : []).map(p => typeof p === "string" ? p : p && (p.name || p.title)).filter(Boolean);
  const body = drawerHead("visit", u.title || "Appointment", `Upcoming · ${upWhen(u)} · ${inDays(upDay(u))}`), same = JSON.stringify(u);
  drawerStill = () => (DATA.upcoming || []).some(x => JSON.stringify(x) === same);   // its import undone: closed (app.js, #517)
  body.append(...present(drawerFacts([["With", u.who], ["Where", u.where], ["For", u.dx], ["Planned", procs.join(", ")]], "facts")),
    prepPart(u),   // its visit prep (prep.js, #1668)
    el("div", {class: "btns"}, el("a", {class: "btn", href: summaryHref()}, "Prepare a visit summary ", icon("arrow-right"))),
    el("p", {class: "hint", text: "An appointment the records list as scheduled. The visit summary gathers what changed since the last visit, for this one."}));
  showDrawer();
}

/* the result before a series' latest (#833): the latest at an earlier time, never another result at its time (two the
   person said aren't the same), so no change is worked out between them. Of those, the latest is the flagged one
   (same.js joinSeries) */
const ovPrev = s => s.pts.findLast(p => p.ts < s.pts.at(-1).ts);
/* each lab's series with its latest result: a lab kept in two units is two series of one test (#438; #1648: the second
   named for its unit, units.js testOf), and its tile, its flag and the featured trend are the one with the latest result
   (#451), the earlier first on a tie, but a flagged one before one that isn't. A result dated after today is left out, so
   it's never a tile's latest or the featured trend's end (#1356): Labs says it's dated ahead of today. of: the series
   looked at. -> Map test to series (a copy without those results where it has any) */
function ovNewest(of = SERIES) {
  const m = new Map(), end = ovTodayEnd();
  for (const s0 of of) {
    if (s0.watch) continue;
    const pts = s0.pts.filter(p => p.ts < end), s = pts.length === s0.pts.length ? s0 : {...s0, pts}, last = pts.at(-1), was = m.get(testOf(s))?.pts.at(-1);
    if (last && (!was || last.ts > was.ts || last.ts === was.ts && last[4] && !was[4])) m.set(testOf(s), s);
  }
  return m;
}
/* (#1236) each test's latest result given in words ("Detected", "No growth"), up to today, with its series: of two at one
   time, a flagged one. -> Map test to {s, p, ts} */
function ovWords() {
  const m = new Map(), end = ovTodayEnd();
  for (const s of SERIES) if (!s.watch) for (const p of s.txt || []) {
    const ts = zParse(p[0]), was = m.get(testOf(s));
    if (ts < end && (!was || ts > was.ts || ts === was.ts && p.flag && !was.p.flag)) m.set(testOf(s), {s, p, ts});
  }
  return m;
}
/* a test's latest result where it's given in words (ovWords' words) after its last in numbers, else null: "Not detected"
   after an old High is its latest, wherever its latest is said */
const ovWordsAfter = (s, words = ovWords(), newest = ovNewest()) => { const w = words.get(testOf(s)); return w && w.ts > newest.get(testOf(s))?.pts.at(-1).ts ? w : null; };
/* the key labs' series: a pick is its test, so the newest of its units' (#1648), less a unit's own series picked beside
   it, which is a pick of its own; a pick of that alone, that one */
function ovKeySeries(keys) {
  const at = n => [...ovNewest(SERIES.filter(s => s.name === n || testOf(s) === n && !keys.includes(s.name))).values()][0];
  return [...new Set(keys.map(at).filter(Boolean))];
}
/* a key lab's tile: its latest value, the status only when it's outside its range, the change since the result before
   (its date only when it isn't the one the header says), and its trend over the page's period */
function labTile(s, since, lastDraw, said = null) {   // said: its latest where that's in words (ovWordsAfter): those in the value's place, no strip and no change
  const n = s.name, last = s.pts.at(-1), prev = said ? null : ovPrev(s);
  const st0 = said ? FLAG_OF(said.p.flag) && {cls: FLAG_OF(said.p.flag).cls, text: flagWord(said.p.flag)} : statusOf(last), st = st0 && st0.cls !== "ok" ? st0 : null;
  // its place in its range, value, trend and change, as every ledger row draws them (lab-ledger.js, #1268); the trend
  // over the page's period (ovSpan), up to its latest result
  const c = labLedgerCells(s, last, prev, {from: ovFrom(last.ts, s.pts[0].ts, lastDraw), flags: true});
  if (said) { c.pos = c.orig = null; c.val = el("span", {class: "val in-words"}, String(said.p[1])); }
  const at = said ? said.ts : last.ts, ref = said ? said.p.range : refWords(last) && `${refWords(last)} ${s.unit}`;
  // a date said without its year where it's the latest draw's (the header says that year once): "Sep 10", "10 Sep" (#339:
  // "21 Mar 2026" kept its year in the change column, past its edge); a year-month-day date whole
  const day = t => lastDraw && zdate(t).getFullYear() === zdate(lastDraw).getFullYear() ? fmtD(t).replace(/,? \d{4}$/, "") : fmtD(t);
  // "as of" (a value older than the latest draw) under the value, on a line of its own (#389, #338)
  if (!said && last.crit) c.val.append(el("span", {class: "asof"}, CRITICAL_SAID));
  if (at < (lastDraw || 0) - 2 * DAY) c.val.append(el("span", {class: "asof"}, ...keepDates(`as of ${day(at)}`)));
  // the number before its words, where that was flagged (the test's last, not an older one of this unit's)
  if (said && last[4] && ovNewest().get(testOf(s))?.pts.at(-1).ts === last.ts) c.val.append(" ", el("span", {class: "asof"}, ...keepDates(beforeWords(flaggedNumber(last[5] || fmtNum(last[1]), s.unit, last[4], last.crit), day(last.ts)))));
  // a nickname's name in the records and "Against a range from settings": the name's and the status's tips, said in
  // the tile's name for screen readers, and the tile's own tip, shown when it has focus (#358). The user's rename
  // only: a lab shown by Sanguity's name says nothing of the name in the records (#1335, util-app.js labRenamed). The
  // series' name in data-lab, as Settings' preview of these tiles has it (#1335: not in a tip on every tile now)
  const real = labRenamed(n, CFG.labNicknames, DATA && DATA.labNames) ? n : null, about = [real, st && st.title].filter(Boolean).join("\n");
  const own = prev && isoDay(prev.ts) !== since;
  const tile = el("button", {class: "tile lab-row", "data-lab": n, "data-tip": about || null, onclick: () => goSeries(n)},
    el("span", {class: "lbl"}, el("span", {text: nice(n), "data-tip": real}), real ? el("span", {class: "vh", text: ` (${real})`}) : null,
      st ? el("span", {class: "st " + st.cls, "data-tip": st.title}, st.text) : null,
      st && st.title ? el("span", {class: "vh", text: `, ${st.title.toLowerCase()}`}) : null,
      ref ? el("span", {class: "lab-ref", "aria-hidden": "true", text: ref}) : null),   // one-sided too ("≤ 5"), and a range from settings said so (#752)
    c.pos, c.val, c.orig,
    // the change as every other page says it ("↑ 0.4", "no change", labChgWords); a date of its own ("since Sep 10": not the header's) on the next line
    el("span", {class: "delta"}, ...(!prev ? [] : !c.sure ? [c.chg] : [el("span", {class: "sgn", text: c.chg}), ...(own ? ["\u00a0since", " ", el("br"), ...keepDates(day(prev.ts))] : [])])),
    c.spark,
    // (#1532) the strip and the sparkline are drawn, not read: their words end the button's name, after the value and the
    // change, "Platelets 263 K/µL ↓ 15 within its range, 150 to 400, trend in the period: …" (an aria-label on the button
    // would have to hold its visible text too, label-in-name, and lose the change's words; on a span it isn't allowed);
    // where the status says above or below, the range's figures only
    el("span", {class: "vh", text: [said ? "given in words" + (ref ? ", range " + ref : "") : st ? c.posFigures : c.posWords, c.trendWords].filter(Boolean).join(", ")}));
  // "What is this test?" (#163, #1520, explain.js): a link or button can't be inside the tile's button, so beside it in one card
  const tq = explainButton(n, true);
  return tq ? el("div", {class: "tile-tq"}, tile, tq) : tile;
}
/* Key labs: the header says the latest draw, the date the changes are from (once), and what's outside its range at its
   latest result: every key lab, however long ago it was last tested ("not repeated since"), and any other lab in the
   last two weeks of draws; the labs outside theirs that the list leaves out are counted under it (#1268). Then the tiles, in the person's order, grouped by panel (labGroups, trends.js: #279). from:
   the start of the page's period (a time; -Infinity for All), each row's trend over it, headed "Trend in period"; the
   last 6 months without one */
function ovKeyLabs(lastDraw) {
  const keyLabs = keyLabTiles(CFG.overview.keyLabs, SERIES, JSON.stringify(CFG.overview.keyLabs) === JSON.stringify(DEFAULT_SETTINGS.overview.keyLabs));
  // a lab kept in two units is two series of one test (#438): its tile is the one with the latest result (#451)
  const newest = ovNewest(), shown = ovKeySeries(keyLabs), words = ovWords();
  const tally = new Map();
  for (const s of shown) { const p = ovWordsAfter(s, words, newest) ? null : ovPrev(s); if (p) { const d = isoDay(p.ts); tally.set(d, (tally.get(d) || 0) + 1); } }
  const since = [...tally].sort((a, b) => b[1] - a[1] || b[0].localeCompare(a[0]))[0]?.[0] || null;   // the date most tiles compare with
  const out = [];
  let looked = 0, bare = 0, vague = 0;   // the tests looked at here whose latest is a number, those that came with no range, and those a bound their range can't place
  for (const s of newest.values()) {   // a unit superseded by a later result in another isn't "its latest" (#438)
    const last = s.pts.at(-1), key = keyLabs.includes(s.name) || keyLabs.includes(testOf(s));
    if (!(key || lastDraw && last.ts >= lastDraw - 14 * DAY)) continue;
    if (!ovWordsAfter(s, words, newest)) { looked++; if (!labHasRange(last)) bare++; if (rangeUnplaced(last)) vague++; }
    if (!last[4]) continue;
    // its run of one flag, over the test's results in every unit (#1648: another unit's between two ends it)
    const run = SERIES.filter(x => !x.watch && testOf(x) === testOf(s)).flatMap(x => x.pts).filter(p => p.ts <= last.ts).sort((a, b) => a.ts - b.ts || !!a[4] - !!b[4]);
    let i = run.length - 1; while (i > 0 && run[i - 1][4] === last[4]) i--;
    out.push({s, last, key, since: run[i].ts, streak: run.length - i, old: last.ts < (lastDraw || 0) - 2 * DAY});
  }
  // (#1236) a test whose latest result is given in words ("Detected") and flagged by its own report: listed in its words;
  // one whose words came after its numbers isn't listed by an older number, whatever the words say
  const flaggedB = flaggedBeforeWords(ovTodayEnd() - 1), before = flaggedB.filter(x => keyLabs.includes(x.s.name) || keyLabs.includes(x.test) || CFG.overview.keyLabs.includes(x.test) || lastDraw && x.ts >= lastDraw - 14 * DAY);
  const unsure = [];   // the tests looked at here whose latest is in words that may be flagged or not
  for (const [t, {s, p, ts}] of words) {
    const n = newest.get(t)?.pts.at(-1).ts, picks = [...keyLabs, ...CFG.overview.keyLabs], key = picks.includes(s.name) || picks.includes(t), was = out.find(o => testOf(o.s) === t);
    if (was && ts > was.last.ts) out.splice(out.indexOf(was), 1);   // (its latest is the words)
    if (n > ts || !(key || lastDraw && ts >= lastDraw - 14 * DAY)) continue;
    if (p.unknown) unsure.push({name: nice(s.name), other: p.other});
    if (!p.flag) continue;
    out.push({s, words: p, last: {ts}, key});
  }
  out.sort((a, b) => (b.key - a.key) || (b.s.n || 0) - (a.s.n || 0));
  const unsureNames = expectedFirst(unsure, x => x.other).map(x => x.name);
  const ovInfo = explainTermsButton("overview-keylabs");
  if (ovInfo) ovInfo.dataset.place = "overview-keylabs";
  // (#2033) every result dated ahead: none is a latest one, and that's what's said, not that nothing is outside
  const allAhead = !newest.size && !words.size && SERIES.some(s => !s.watch && (s.pts.length || s.txt?.length));
  // a key lab with only such results has no tile: named under the line instead
  const onlyAhead = allAhead ? [] : [...new Set(keyLabs.filter(n => { const of = SERIES.filter(s => !s.watch && (s.name === n || testOf(s) === n));
    return of.some(s => s.pts.length) && !of.some(s => newest.get(testOf(s)) || words.has(testOf(s))); }).map(nice))];
  const outSay = el("p", {class: "ov-out-say", text: allAhead ? "Every lab result is dated ahead of today." : RANGES_LOST && !out.length ? rangesUnsaid("anything") + "." : out.length
    ? `${capFirst(flaggedWords(out.map(o => o.words ? "Flagged" : o.last[4]), "its"))} at its latest result (${out.length}):`
    : (bare && bare === looked ? "No latest result here has a reference range to be outside of"
      : `${unsure.length ? `${NONE_IN_NUMBERS} is` : "Nothing"} outside its reference range at its latest result${noRangeWords(bare, looked)}${unplacedWords(vague)}`)
      + (unsure.length ? `; ${wordsNotJudged(unsureNames)}` : "") + (before.length ? "; flagged before a latest result in words:" : ".")});
  const flags = el("div", {class: "ov-out", id: "ovOut"}, ovInfo ? el("div", {class: "ov-out-hd"}, outSay, ovInfo) : outSay);   // (#819)
  for (const o of out.slice(0, 14)) {
    if (o.words) {   // (not a press: Labs charts numbers)
      const f = FLAG_OF(o.words.flag);
      flags.append(el("div", {class: "ov-row still"}, el("span", {class: "n", text: nice(o.s.name)}),
        el("span", {class: "v"}, `${o.words[1]} `, el("span", {class: "st " + f.cls, text: flagWord(o.words.flag)})),
        o.words.range ? el("span", {class: "r", text: `ref ${o.words.range}`}) : null, el("span", {class: "s", text: `${f.word} on ${fmtD(o.last.ts)}`})));
      continue;
    }
    const st = statusOf(o.last), word = FLAG_OF(o.last[4]).word;
    flags.append(el("div", {class: "ov-row", ...pressable(() => goSeries(o.s.name))},
      el("span", {class: "n", text: nice(o.s.name)}), el("span", {class: "v"}, `${o.last[5] || fmtNum(o.last[1])} ${o.s.unit} `, el("span", {class: "st " + st.cls, text: st.text}), ucOrig(o.s, o.last) ? el("span", {class: "orig", text: " reported " + ucOrig(o.s, o.last)}) : null),
      el("span", {class: "r", text: refText(o.last)}),
      el("span", {class: "s", text: (o.streak > 1 ? `${word} on the last ${o.streak} results, since ${fmtD(o.since)}` : `${word} on ${fmtD(o.last.ts)}`) + (o.last.crit ? `, ${o.streak > 1 ? "the latest " : ""}${CRITICAL_SAID}` : "") + (o.old ? ", not repeated since" : "")})));
  }
  if (onlyAhead.length) flags.append(el("p", {class: "hint", text: `${listOf(onlyAhead)} ${onlyAhead.length > 1 ? "have" : "has"} only results dated ahead of today.`}));
  for (const x of before) flags.append(el("p", {class: "ov-out-say ov-before"}, ...keepDates(flaggedBeforeSaid([x]).slice(2) + ".")));   // not counted: its latest is the words
  if (out.length && unsure.length) flags.append(el("p", {class: "hint", text: wordsNotJudged(unsureNames) + "."}));
  if (out.length && bare + vague) flags.append(el("p", {class: "hint ov-bare", text: (noRangeWords(bare, looked) + unplacedWords(vague)).slice(2) + "."}));
  if (out.length > 14) flags.append(el("p", {class: "hint", text: `${out.length - 14} more in Labs.`}));
  flags.append(...present(ovLeftOut(out, flaggedB.length - before.length)));
  const groups = labGroups(shown);   // the series themselves, each looked up by itself (#438)
  // one line of hint, the dates; the rest behind its ⓘ (#280, #460). The year said once, at the end, when both dates
  // share it, as the header says the draw: the hint's type (#1270) took two lines for both at 390 px
  const one = lastDraw && since && isoDay(lastDraw).slice(0, 4) === since.slice(0, 4);
  const hint = [lastDraw ? `Latest draw ${one ? fmtD(lastDraw).replace(/, \d{4}$/, "") : fmtD(lastDraw)}` : "", since ? `changes since ${fmtD(dayTs(since))}` : ""].filter(Boolean).join(" · ");
  const parts = [ovHead("Key labs", hint ? el("p", {class: "hint"}, keepDates(hint)) : null),
    aboutWords(`Each row: the latest result, where it sits in its reference range (the shaded middle of the track), its trend over the period shown (${ovSpanWords(lastDraw)}), and the change since the result before.`, "A row opens its lab's full trend on Labs."), flags,
    el("div", {class: "lab-cols", "aria-hidden": "true"}, ...["Lab", "Latest", "Place in its range", "Trend in period", "Change"].map(t => el("span", {text: t})))];
  for (const g of groups) {
    if (groups.length > 1) parts.push(el("h3", {class: "ov-panel lab-panel", text: g.panel}));
    parts.push(el("div", {class: "tiles lab-list"}, ...g.labs.map(s => labTile(s, since, lastDraw, ovWordsAfter(s, words, newest)))));
  }
  parts.push(el("p", {class: "range-note", text: RANGE_NOTE + (RANGES_USED ? RANGE_NOTE_SETTINGS : "")}));
  return [el("div", {class: "card ov-card", id: "ovKeyLabs"}, ...parts)];
}

/* (#1268) under Key labs' list: how many labs it leaves out are outside their range at their latest result, counted as
   Labs' Latest counts them (each series; its results at its latest time, up to today, #1356), in its words, as a link to
   it on everything on file, where they all are; null for none. Not a unit's series whose test has a later result in
   another (#1648): its own latest isn't the test's */
function ovLeftOut(listed, before = 0) {   // before: the labs flagged before a latest result in words that the list leaves out
  const end = ovTodayEnd(), key = s => s.name + "\n" + s.unit, had = new Set(listed.map(o => key(o.s)));
  const newest = ovNewest(), inWords = ovWords(), past = s => s.pts.findLast(p => p.ts < end)?.ts < newest.get(testOf(s))?.pts.at(-1).ts;
  const later = s => { const w = inWords.get(testOf(s)), n = newest.get(testOf(s))?.pts.at(-1).ts; return w && (w.ts > n || w.p.flag && w.ts >= n); };
  const rest = SERIES.filter(s => !s.watch && !had.has(key(s)) && !past(s) && !later(s)).map(s => ckLast(s.pts.filter(p => p.ts < end))).filter(last => last.some(p => FLAG_OF(p[4])));
  // (#1236) a test whose latest is in words its report flags, counted as one flagged by its report: once, by those
  const flaggedIn = [...inWords].filter(([t, w]) => w.p.flag && !listed.some(o => testOf(o.s) === t) && !(newest.get(t)?.pts.at(-1).ts > w.ts)).map(([t]) => t);
  const k = rest.length + flaggedIn.length, outside = rest.filter(last => last.some(p => flagOut(p[4]))).length;
  const words = shownTabs().includes("labs") && [k && labsOutWords(k, outside, k - outside, n => `at ${n > 1 ? "their" : "its"} latest result${n > 1 ? "s" : ""}`, true),
    before && `${before.toLocaleString("en-US")} other lab${before === 1 ? " was" : "s were"} flagged before a latest result in words`].filter(Boolean).join("; ");
  if (!words) return null;
  return el("p", {class: "ov-out-say"}, el("a", {href: "#labs-latest", text: words + ".", onclick: ev => {
    if (!(ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button)) periodVisit("all");   // for this visit: the saved period stays
  }}));
}

/* ---- the Overview's headline, in the page header (app.js tabHead, #1270): the latest draw in one sentence, what's
   outside its range said first, and the next appointment under it as its lead. Words from the records only: what's
   flagged against the reports' own ranges, never a judgement of it. It fills the header and returns nothing */
function ovHeadline(lastDraw) {
  const find = drawFinding(lastDraw, {upTo: ovTodayEnd() - 1});   // lab-ledger.js (#1268); each lab's latest up to today (#1356)
  const today = zToday(), up = upFrom(today);
  const first = up.filter(u => upDay(u) === upDay(up[0]));
  const past = MILESTONES.filter(m => m.date <= today).at(-1), months = past ? Math.round((dayTs(today) - dayTs(past.date)) / DAY / 30.44) : 0;
  const next = present(first.length ? ["Next up: ", el("b", {text: listOf(first.map(u => u.title || "Appointment"))}),
    first[0].who ? ` with ${first[0].who}` : "", ...keepDates(`, ${fmtD(dayTs(upDay(first[0]))).replace(/, \d{4}$/, "")} (${inDays(upDay(first[0]))}).`)] : null,
    past && months >= 1 ? [" ", ...keepDates(`${months >= 24 ? `${Math.floor(months / 12)} years` : `${months} month${months === 1 ? "" : "s"}`} since ${/^(end|start|beginning|completion|close) of /i.test(past.label) ? "the " + lcLabel(past.label) : lcLabel(past.label)} on ${fmtD(dayTs(past.date))}.`)] : null).flat();   // years past two (not "202 months"); "the" only before "end of …" and its like, never "the started chemo"
  // the sentence a title, so no full stop; its draw's month and day kept together ("Oct 17", a phone's break between them)
  tabHead(find ? find.replace(/(\p{L}{3,}\.?) (\d{1,2})( draw)/u, "$1\u00a0$2$3") : null, ...next);   // no draw: the tab's name, the next appointment under it
}

/* readings taken at home after the latest draw, which the headline, a draw's, doesn't speak of: one line under it, the
   newest of each kind as recorded (each different one of its time: both arms), with its date and no word of high or low, up to today; whether or not a tile shows
   them. Where a phone (or a glucose monitor) has a day's average of the newest reading's day or a later one, that after it,
   said as the day's average: neither hides the other. -> its line; null with none, or no draw */
function ovHomeLine(lastDraw) {
  if (!lastDraw) return null;
  if (G === undefined) G = gData();
  const V = hVitals(), end = ovTodayEnd(), at = r => r.t ?? r[0], said = [];
  for (const [name, rows, value, unit, days = [], dayValue = value] of [["blood pressure", V.bp.home, bpText, " mmHg"], ["body temperature", V.temp.home, r => r.v[0].toFixed(1), " " + V.temp.unit],
    ["blood oxygen", V.spo2.typed, r => fmtNum(r.v[0]), "%", V.spo2.home], ["blood glucose by meter", G ? G.meter : [], r => G.fmt(r[1]), " " + G?.unit, G ? G.days.map(d => ({t: d.t, v: [d.avg]})) : [], r => G.fmt(r.v[0])]]) {
    const r = rows.findLast(x => at(x) < end);
    if (!r || at(r) <= lastDraw) continue;
    const d = days.findLast(x => x.t < end && isoDay(x.t) >= isoDay(at(r)));
    said.push(`${name} ${listOf(rows.filter(x => at(x) === at(r)).map(value))}${unit} on ${fmtD(at(r))}`);
    if (d) said.push(`${name.replace(" by meter", "")} ${dayValue(d)}${unit}, the day's average, on ${fmtD(d.t)}`);
  }
  if (!said.length) return null;
  return el("p", {class: "hint", id: "ovHome"}, ...keepDates(`Newest home reading${said.length === 1 ? "" : "s"}: ${said.join("; ")}.`),
    ...(shownTabs().includes("health") ? [" ", el("a", {href: "#health", text: "See Body and activity", onclick: ev => {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return;
      ev.preventDefault(); pickTab("health"); }})] : []));
}

/* ---- the Overview's period (#1316): one for the page, in its top bar (#pageTools): All to 6 months, or since the
   first milestone (only where it's before the latest draw), the featured trend drawn over it and Key labs' sparklines
   ("Trend in period") each up to its own latest result. Its own, not the records bar's (which the Overview hides):
   a lab opened from here opens on Labs at the same period (goSeries, #1681) */
let ovSpan = "2y";
const OV_SPANS = [["all", "All", null], ["2y", "2 years", 730], ["1y", "1 year", 365], ["6m", "6 months", 182]];   // in the records bar's order (core.js PRESETS)
const ovSpans = end => { const pm = primaryMs(); return [...OV_SPANS, ...(pm && end && dayTs(pm.date) < end ? [["ms", "Since " + lcLabel(pm.label), null]] : [])]; };
function ovSpanOf(end) {
  const sp = ovSpans(end);
  if (!sp.some(([k]) => k === ovSpan)) ovSpan = "2y";
  return sp.find(([k]) => k === ovSpan);
}
/* where the period starts for results up to end (a time), the first at first; at (the latest draw) decides whether
   Since <milestone> is offered, as the bar offers it */
function ovFrom(end, first, at = end) {
  const sp = ovSpanOf(at), pm = primaryMs();
  return sp[0] === "all" ? first : sp[0] === "ms" ? Math.min(dayTs(pm.date) - 14 * DAY, end) : Math.max(first, end - sp[2] * DAY);
}
/* the period in words, for Key labs' ⓘ: "the last 2 years", "all the results", "since diagnosis" */
const ovSpanWords = at => { const sp = ovSpanOf(at); return sp[0] === "all" ? "all the results" : sp[0] === "ms" ? lcLabel(sp[1]) : "the last " + sp[1]; };
/* the end of today in this person's time zone (dates.js dayTs is its noon). A result dated after it is never the latest
   draw (#1356: one typed 2028 for 2026 became the headline's "Feb 29 draw"): Labs says it's dated ahead of today */
const ovTodayEnd = () => dayTs(zToday()) + DAY / 2;
/* (#2033) of a lab's results xs ({ts}), those its latest is picked from: the ones up to today, or all where every one is
   dated ahead; and what's said after a result at ts shown as the latest though it's one of those */
const ovUpToday = xs => { const end = ovTodayEnd(), past = xs.filter(x => x.ts < end); return past.length ? past : xs; };
const ovAheadSaid = ts => ts >= ovTodayEnd() ? ", dated ahead of today" : "";
const ovLastDraw = () => { const end = ovTodayEnd(), d = EV.filter(e => e.k === "lab" && e.ts < end).map(e => e.ts); return d.length ? Math.max(...d) : null; };
/* the bar's segment; a press draws the featured trend and Key labs again, focus kept on the pressed one */
function ovPeriodSeg(at) {
  return el("div", {class: "seg ov-feat-span", role: "group", "aria-label": "Period shown"}, ...ovSpans(at).map(([k, t]) =>
    el("button", {type: "button", "aria-pressed": String(k === ovSpanOf(at)[0]), onclick: () => { ovSpan = k; ovPeriodDraw(); }}, t)));
}
function ovPeriodDraw() {
  const at = ovLastDraw(), f = $("#ovFeatured"), kl = $("#ovKeyLabs");
  if (f) f.replaceWith(...ovFeatured());
  if (kl) kl.replaceWith(...ovKeyLabs(at));
  const seg = ovPeriodSeg(at);
  $("#pageTools").replaceChildren(seg);
  seg.querySelector("[aria-pressed=true]").focus();
}

/* ---- the featured trend (#ovFeatured): one key lab large, picked from the first few with a history, over the page's
   period (ovSpan), drawn by the chart kit (ckSolo: each result's own range, ▲/▼/◆, the milestones named over it), its
   finding said above it in words. A way to the lab on Labs under it */
let ovFeat = null, ovFeatZoom = null;   // ovFeatZoom: the zoom strip's window {key, wa, wb}, null for the whole period
/* the milestones as the featured trend draws them (#1316): a start and its end ("Treatment start" and "End of treatment",
   "Chemo start" and "Chemo end") as one shaded span named by their own word ("Treatment"), every other one a mark.
   -> {spans: [{from, to, label}], marks: [[time, name]]} */
function ovMsSpans(ms) {
  const of = (m, re) => re.map(r => m.label.trim().match(r)?.[1]).find(Boolean)?.toLowerCase();
  const starts = [/^(.+?)\s+start(?:ed|s)?$/i, /^start of\s+(.+)$/i], ends = [/^(.+?)\s+end(?:ed|s)?$/i, /^end of\s+(.+)$/i];
  const used = new Set(), spans = [];
  for (const m of ms) {
    const n = of(m, starts); if (!n || used.has(m)) continue;
    const e = ms.find(o => !used.has(o) && o !== m && o.date > m.date && of(o, ends) === n);
    if (!e) continue;
    used.add(m).add(e);
    const w = m.label.trim().match(starts[0])?.[1] ?? m.label.trim().match(starts[1])[1];
    spans.push({from: dayTs(m.date), to: dayTs(e.date), label: w[0].toUpperCase() + w.slice(1)});
  }
  return {spans, marks: ms.filter(m => !used.has(m)).map(m => [dayTs(m.date), m.label])};
}
/* the featured trend's key (#1316): its band with the range in numbers and where it came from, a treatment's span, and
   △ ▽ (◇) for a result outside its range, hollow as the chart draws them, each only where it's drawn */
function ovFeatKey(s, pts, steps, spans, a, b) {
  const out = [], last = steps.at(-1), src = [...new Set(steps.map(st => st.rs))];
  if (last) {
    const from = src.length > 1 ? "from your reports and settings" : src[0] === "settings" ? "from your settings" : "from your reports";
    out.push(el("span", {}, el("i", {class: "refband"}), steps.every(st => st.key === last.key) ? `Reference range ${last.key} ${s.unit} ${from}`
      : `Reference ranges ${from}, the latest ${last.key} ${s.unit}`));
  }
  if (spans.some(sp => sp.to > a && sp.from < b)) for (const l of new Set(spans.filter(sp => sp.to > a && sp.from < b).map(sp => sp.label))) out.push(el("span", {}, el("i", {class: "tx"}), l));
  const ways = new Set(pts.filter(p => p[4]).map(p => FLAG_OF(p[4])?.way ?? 0));
  if (ways.size) out.push(el("span", {}, el("span", {class: "abn-key", "aria-hidden": "true", text: [[1, "△"], [-1, "▽"], [0, "◇"]].filter(([w]) => ways.has(w)).map(([, g]) => g).join("")}),
    ways.has(0) && ways.size === 1 ? "Flagged on its report" : "Outside its reference range"));
  return out.length ? el("div", {class: "legend ov-feat-key"}, ...out) : null;
}
function ovFeatured() {
  const keys = keyLabTiles(CFG.overview.keyLabs, SERIES, JSON.stringify(CFG.overview.keyLabs) === JSON.stringify(DEFAULT_SETTINGS.overview.keyLabs));
  const cands = ovKeySeries(keys).filter(s => s.pts.length > 2).slice(0, 4);   // its latest unit, never an older one's stale trend
  if (!cands.length) return [];
  if (!cands.some(s => s.name === ovFeat)) ovFeat = cands[0].name;
  const s = cands.find(c => c.name === ovFeat), end = s.pts.at(-1).ts;
  const first = s.pts[0].ts, from = ovFrom(end, first, ovLastDraw());
  const to = end + 7 * DAY, zkey = [s.name, ovSpan, from, to].join();   // a window kept while the lab and the page's period are; a new period's its own (#1316)
  if (ovFeatZoom?.key !== zkey) ovFeatZoom = null;
  const inside = (a, b) => s.pts.filter(p => p.ts >= a && p.ts <= b && Number.isFinite(p[1]));
  const period = inside(from, to);   // (from - DAY drew one left of the plot, and counted it)
  const [wa, wb] = ovFeatZoom ? [ovFeatZoom.wa, ovFeatZoom.wb] : [from, to], pts = inside(wa, wb);
  const card = el("div", {class: "card ov-card", id: "ovFeatured"});
  const draw = () => { const n = ovFeatured()[0]; card.replaceWith(n); return n; };   // the whole card: its buttons' handlers are its own
  const chips = el("div", {class: "chips ov-feat-pick", role: "group", "aria-label": "Lab shown"}, ...cands.map(c =>
    el("button", {type: "button", class: "chip", "aria-pressed": String(c === s), onclick: () => { ovFeat = c.name; draw().querySelector(".ov-feat-pick [aria-pressed=true]")?.focus(); }}, nice(c.name))));
  // the finding in words (lab-ledger.js labFinding, #1268); the foot counts the results outside a range where any has one
  const name = nice(s.name), ranged = period.some(labHasRange);
  const say = p => `${fmtD(p.ts)}: ${p[5] || fmtNum(p[1])} ${s.unit}${p[4] ? ", " + FLAG_OF(p[4]).word : ""}`;
  const {spans, marks} = ovMsSpans(MILESTONES), steps = ranged ? rangeSteps(period, from, to) : [];
  const words = q => !q.length ? `${name}: no results in this stretch` : ovFeatZoom ? labFinding(s, q, ovTodayEnd()).replace(/\b(in|over) this period\b/, "$1 the dates shown") : labFinding(s, q, ovTodayEnd());   // zoomed: the window's words, not the period's
  const count = q => nResults(q.length) + (ranged ? ` · ${q.filter(p => p[4]).length} outside the reference range` : "");
  const label = q => `${name}, ${nResults(q.length)}: ${words(q)}.`;
  const find = el("p", {class: "ov-feat-find", text: words(pts)}), hint = el("span", {class: "hint", text: count(pts)});   // a heading's sentence: no full stop (#1316)
  const chart = ckSolo(pts, {h: w => w < 480 ? 170 : 220, unit: steps.length ? "" : s.unit, label: label(pts), say, from: wa, to: wb,
    marks, spans, quiet: true, fit: true, oneRow: true, hollow: true, vals: period.map(p => p[1])});   // the unit in its key's words where it has a range; vals, its axis while a window kept has none
  // its key, over the window shown: its range's steps (the period's while the window has none), a treatment's span, the marks
  const keyOf = (q, a, b) => ovFeatKey(s, q, ranged && q.length ? rangeSteps(q, a, b) : steps, spans, a, b);
  let key = keyOf(pts, wa, wb);
  // the zoom strip under it: the lab's whole history, the window the chart shows; its words and count once it's let go
  let raf = 0;
  const zoom = ckZoom(s.pts, {a: Math.min(first, from), b: to, chart, label: name, win: () => ovFeatZoom ? [ovFeatZoom.wa, ovFeatZoom.wb] : [from, to],
    set: (a, b, done) => {
      ovFeatZoom = Math.abs(a - from) < DAY && Math.abs(b - to) < DAY ? null : {key: zkey, wa: a, wb: b};
      const q = inside(a, b);
      cancelAnimationFrame(raf);
      if (!done) { raf = requestAnimationFrame(() => chart._zoom(q, a, b)); return; }
      chart._zoom(q, a, b, label(q)); find.textContent = words(q); hint.textContent = count(q);
      const k = keyOf(q, a, b); if (key) key.replaceWith(...present(k)); else if (k) zoom.after(k); key = k;
    }});
  card.append(el("div", {class: "ov-card-h"}, el("h2", {text: "Featured trend"}), chips),
    find,
    chart, zoom,
    ...present(key),
    el("div", {class: "ov-feat-foot"}, hint, ovGo("labs", `Open ${name} on Labs`, () => goSeries(s.name))));
  return [card];
}

/* the watch's and the scale's tiles: the last 7 days against the 4 weeks before, the latest weight against the weight
   at diagnosis. Not steps: the calendar under the tiles says them (ovSteps) */
let ovWeightSince = null;   // what the weight tile compared with ("diagnosis"), for Body and activity's hint: null when it compared with nothing
function watchTiles() {
  ovWeightSince = null;
  const ws = ["hr_rest", "sleep", "hr", "weight"].map(k => SERIES.find(s => s.key === k)).filter(s => s && s.pts.length);
  if (!ws.length) return [];
  const out = [], now = Math.max(...ws.filter(s => s.key !== "weight").flatMap(s => s.pts.map(p => p.ts)));
  const avg = (s, a, b) => { const v = s.pts.filter(p => p.ts > a && p.ts <= b).map(p => p[1]); return v.length ? v.reduce((x, y) => x + y, 0) / v.length : null; };
  for (const s of ws) {
    if (s.key === "weight") {
      const last = s.pts.at(-1), pm = primaryMs(), dx = pm ? dayTs(pm.date) : NaN;
      const at = pm ? s.pts.filter(p => Math.abs(p.ts - dx) < 75 * DAY).sort((a, b) => Math.abs(a.ts - dx) - Math.abs(b.ts - dx))[0] : null;
      const d = at && last !== at ? last[1] - at[1] : null;
      if (d != null) ovWeightSince = lcLabel(pm.label);
      const from = d != null ? Math.min(at.ts, last.ts) : last.ts - 365 * DAY + 1;   // the line from the weight the number compares with, else a year
      // the scale's readings left out (store.js weightsOut, #754) over the sparkline's time and after the latest kept,
      // said as Body says them: a later one was the latest nowhere, and said nowhere (#783)
      const gone = (s.out || []).filter(p => p.ts >= from).length;
      out.push(el("button", {class: "tile", onclick: () => { if (pm) periodVisit(msKey(pm), "health"); pickTab("health"); }},
        el("span", {class: "lbl", text: "Weight"}),
        el("span", {class: "val"}, last[1].toFixed(1), el("small", {text: s.unit})),
        ucOrig(s, last) ? el("span", {class: "orig", text: "Reported " + ucOrig(s, last)}) : null,   // #41
        el("span", {class: "delta"}, keepDates((d != null ? `${chgWords(d, Math.abs(d).toFixed(1), " " + s.unit)} since ${lcLabel(pm.label)} · ${fmtD(last.ts)}` : fmtD(last.ts))
          + (gone ? ` · ${gone} scale reading${gone === 1 ? "" : "s"} left out` : ""))),
        ckSpark(s.pts.filter(p => p.ts >= from), {band: false, color: "var(--measure)",   // faint each reading, bold the 7-day average, as the watch's
          trend: rolling(s.pts.map(p => [p.ts, p[1]]), 7).filter(([t]) => t >= from)})));
      continue;
    }
    // the 4 weeks before only with 4 weeks of history; "as of" its last day where the watch stopped syncing, as labTile's:
    // on a line of its own, with no "·" to start a line (#389, #1315)
    const cur = avg(s, now - 7 * DAY, now), base = s.pts[0].ts <= now - 28 * DAY ? avg(s, now - 35 * DAY, now - 7 * DAY) : null, stale = now < dayTs(zToday()) - 2 * DAY;
    const label = {hr_rest: "Resting heart rate", sleep: "Sleep", hr: "Heart rate, average"}[s.key];
    const fmt = v => s.key === "sleep" ? v.toFixed(1) : Math.round(v).toString();
    out.push(el("button", {class: "tile", onclick: () => { periodVisit("30d", "health"); pickTab("health"); }},
      el("span", {class: "lbl", text: label}),
      el("span", {class: "val"}, cur == null ? "–" : fmt(cur), el("small", {text: s.key === "sleep" ? "h / night" : "bpm"})),
      el("span", {class: "delta"}, ...keepDates(cur != null && base != null ? `${chgWords(cur - base, fmt(Math.abs(cur - base)))} vs prior 4 weeks`
        : cur == null ? "no readings in the last 7 days" : "not enough history yet"), ...(stale ? [" ", el("br"), ...keepDates(`as of ${fmtD(now)}`)] : [])),
      ckSpark(s.pts.filter(p => p.ts > now - 30 * DAY), {band: false, color: "var(--measure)",
        trend: rolling(s.pts.map(p => [p.ts, p[1]]), 7).filter(([t]) => t > now - 30 * DAY)})));
  }
  return out;
}
/* Body and activity: the watch's, the scale's and the readings at home (#225) as tiles, then the steps' calendar */
function ovReadings() {
  const watch = watchTiles(), home = homeTiles();
  // the hint says only what the tiles compare: the watch's week if it has a tile, the weight against the milestone it was compared with
  const hint = [watch.some(t => t.querySelector(".lbl")?.textContent !== "Weight") ? "the watch's last 7 days against the 4 weeks before" : "",
    ovWeightSince ? `the latest weight against your weight at ${ovWeightSince}` : ""].filter(Boolean).join(", and ");
  const steps = ovSteps();
  if (!watch.length && !home.length && !steps.length) return [ovEmpty("Body and activity", MISSED.has("watch") ? "The watch data couldn't be loaded." : "Readings from a watch, a smart scale or taken at home appear here as tiles, each with its latest value.")];
  // the lines' key under the title, as the design has it, where a tile draws one (the watch's and the scale's do)
  const key = watch.length ? "Faint line: each reading; bold line: 7-day average." : "";
  return [el("div", {class: "card ov-card", id: "ovReadings"},
    ovHead("Body and activity", hint || key ? el("p", {class: "hint", text: [hint ? capFirst(hint) + "." : "", key].filter(Boolean).join(" ")}) : null),
    watch.length ? aboutWords(`Sparklines show the last 30 days for the watch and ${ovWeightSince ? `the time since ${ovWeightSince}` : "the last year"} for weight: faint, each reading; bold, the 7-day average.`) : null,
    watch.length || home.length ? el("div", {class: "tiles ov-read"}, ...watch, ...home) : null, ...steps)];
}
/* the watch's steps over the last year as a calendar (chartkit.js ckCalendar): a week a column, a day a row, darker
   for more steps, about 150 px tall as the design draws it; its average and its days at 8,000 or more said over it */
function ovSteps() {
  const s = SERIES.find(x => x.key === "steps");
  if (!s || !s.pts.length) return [];
  const b = s.pts.at(-1).ts, a = Math.max(b - 364 * DAY, s.pts[0].ts - DAY), days = new Map(s.pts.filter(p => p.ts > a).map(p => [isoDay(p.ts), p[1]]));   // from its first day, a year at most
  if (days.size < 14) return [];   // two weeks of days in it, not of readings ever
  const vs = [...days.values()], hi = vs.filter(v => v >= 8000).length, fmt = v => Math.round(v).toLocaleString("en-US");
  const span = b - a >= 360 * DAY ? "over the past year" : `since ${fmtD(a + DAY)}`;   // (a year at most: less where the watch is newer)
  const head = `Steps: ${fmt(vs.reduce((x, y) => x + y, 0) / vs.length)} a day ${span}, ${hi} of ${days.size} days at 8,000 or more`;
  const words = `Steps a day, ${fmtD(a + DAY)} to ${fmtD(b)}: ${hi} of ${days.size} days at 8,000 or more`;
  return [el("h3", {class: "ov-steps-h", text: head}),
    ckCalendar(days, a + DAY, b, {level: v => v < 4000 ? 1 : v < 8000 ? 2 : 3, tip: (t, v) => [el("b", {text: fmtD(t)}), el("br"), `${fmt(v)} steps`], label: words + ".", h: 150}),
    el("div", {class: "ov-cal-key", "aria-hidden": "true"}, el("i", {class: "l0"}), "No data", ...["under 4,000", "4,000–8,000", "8,000 or more"].map((t, i) => el("span", {}, el("i", {class: "l" + (i + 1)}), t)))];   // each colour's steps beside it
}

/* a record's row (the Recent list's, the immunizations'): its kind's icon in its lane's colour, as on the Timeline (#354) */
function eventRow(e, s) {
  const key = kindIcon(e.k, "key"); key.style.color = CAT_OF[e.k].color;
  return el("div", {class: "ov-row", "data-id": e.id, ...pressable(ev => openFrom(ev.currentTarget, () => openEvent(e)))},
    el("span", {class: "n"}, key, e.title), el("span", {class: "r", text: fmtD(e.ts)}), s != null ? el("span", {class: "s", text: s}) : null);
}
/* a row of Recent activity as the design draws it: its kind's icon (a shape, not only a colour), the title and its date
   (the day and month this year, as "Nov 3"; with the year before), what the record adds under the title; every word
   kept, wrapped rather than cut short */
const ovShortD = t => _order() !== "ymd" && zdate(t).getFullYear() === zdate(Date.now()).getFullYear() ? _fmt(t, {month: "short", day: "numeric"}) : fmtD(t);
function recentRow(k, title, r, s, attrs) {
  const key = kindIcon(k, "key"); key.style.color = CAT_OF[k].color;
  return el("div", {class: "ov-row rec-row", ...attrs}, key, el("span", {class: "n", text: title}), el("span", {class: "r", text: r}), s ? el("span", {class: "s", text: s}) : null);
}
const NOT_CLINICAL = new Set(["exercise", "ecg", "rhythm", "journal", "mood", "cycle", "auto_msg", "claim"]);   // the watch's, the person's own, insurers'

function ovRecord() {
  const left = [], right = [];
  let probCard = null;
  // Conditions (the problem list; allergies have a card of their own, under it: #179): the active first, then the rest (resolved, inactive…)
  // with the status the record gives in a pill, each "Since" the month it gives and who recorded it. Past 8 the rest
  // behind a button that shows them in place. Not one entered in error: the record takes it back
  const probs = (DATA.problems || []).filter(p => p.type !== "Allergy" && !/^entered[ -]in[ -]error$/i.test(p.status || ""))
    .map((p, i) => [p, i]).sort(([a, i], [b, j]) => ((a.status || "").toLowerCase() !== "active") - ((b.status || "").toLowerCase() !== "active") || i - j).map(([p]) => p);
  if (probs.length) {
    // (no "As recorded by …" hint over them: each row names its source, and beside Up next two names took the hint two lines, #280)
    const pc = el("div", {class: "card", id: "ovProblems"}, el("h2", {text: "Conditions"}));
    const FEW = 8, rows = probs.map(p => el("div", {class: "ov-row still prob-row", role: "listitem"}, el("span", {class: "n plain", text: p.name}),
      p.status ? el("span", {class: "pill", text: capFirst(p.status)}) : null,
      p.date || p.src ? el("span", {class: "s", text: [p.date ? "Since " + (/^\d{4}-\d{2}(-\d{2})?/.test(p.date) ? monthYear(p.date.length === 7 ? p.date + "-15" : p.date) : p.date) : "", p.src].filter(Boolean).join(" · ")}) : null));
    const list = el("div", {class: "prob-list", role: "list"}, ...rows.slice(0, FEW));   // each problem announced on its own
    pc.append(list);
    if (rows.length > FEW) {
      const rest = rows.slice(FEW);
      list.append(...rest.map(r => { r.hidden = true; return r; }));
      pc.append(el("button", {class: "btn mt-2", "aria-expanded": "false", onclick: ev => {
        const b = ev.currentTarget, open = b.getAttribute("aria-expanded") !== "true";
        rest.forEach(r => { r.hidden = !open; }); b.setAttribute("aria-expanded", open); b.textContent = open ? "Fewer" : `${rest.length} more`; }}, `${rest.length} more`));
    }
    probCard = pc;
  }
  // ---- allergies and immunizations (#179): as the records say them, from C-CDA, FHIR, a Health Card or typed in
  const ended = s => /^(resolved|inactive|refuted|entered[ -]in[ -]error)$/i.test(s || "");
  const allergies = (DATA.problems || []).filter(p => p.type === "Allergy" && !ended(p.status));
  if (allergies.length) {
    const ac = el("div", {class: "card", id: "ovAllergies"}, el("h2", {text: `Allergies and intolerances (${allergies.length - allergies.filter(ovNoneKnown).length})`}),
      listOf(allergies.map(p => p.src)) ? el("p", {class: "hint", text: "As recorded by " + listOf(allergies.map(p => p.src))}) : null);
    for (const p of allergies) ac.append(el("div", {class: "ov-row still"},
      el("span", {class: "n plain", text: (p.substance || p.name.replace(/^Allergy: /, "")) + (p.noted ? ` (noted: ${p.noted})` : "")}),   // (#2140) why one that says none is known is listed
      el("span", {class: "r", text: p.date ? fmtD(dayTs(p.date)) : ""}),
      el("span", {class: "s", text: [reactionsOf(p).length ? "Reaction: " + reactionsOf(p).join(", ") : "", p.severity ? "Severity: " + p.severity : "",
        p.criticality ? "Criticality: " + p.criticality : "", p.status && p.status !== "Active" ? p.status : ""].filter(Boolean).join(" · ")})));
    left.push(ac);
  }
  // ---- key documents (#1135): each marked one, a tap from its drawer
  const keys = EV.filter(e => e.keyDoc && !e.hidden).sort((a, b) => Object.keys(KEYDOC).indexOf(a.keyDoc.kind) - Object.keys(KEYDOC).indexOf(b.keyDoc.kind) || b.ts - a.ts);
  if (keys.length) left.push(el("div", {class: "card", id: "ovKeyDocs"}, el("h2", {text: `Key documents (${keys.length})`}),
    ...keys.map(e => eventRow(e, KEYDOC[e.keyDoc.kind] + (e.keyDoc.kept ? ` · kept at ${e.keyDoc.kept}` : "")))));
  const imms = EV.filter(e => e.k === "immunization" && !e.hidden).sort((a, b) => b.ts - a.ts);
  if (imms.length) {
    const ic = el("div", {class: "card", id: "ovImmunizations"}, el("h2", {text: `Immunizations (${imms.length})`}),
      el("p", {class: "hint", text: "Vaccines the records say were given, newest first"}));
    for (const e of imms.slice(0, 8)) { const d = DATA.details[e.id] || {}; ic.append(eventRow(e, [d.dose ? "Dose " + d.dose : "", d.where || d.performer].filter(Boolean).join(" · "))); }
    // (all of them for this visit: the period and kinds saved stay the person's, #475)
    if (imms.length > 8) ic.append(el("button", {class: "btn mt-2", onclick: () => {
      periodVisit("all"); kindsVisit(["immunization"]); pickTab("timeline"); }}, `All ${imms.length} on the Timeline `, icon("arrow-right")));
    left.push(ic);
  }
  // (#1134) family history, grouped by relative (family.js); with no relative yet, only beside the record's other cards:
  // a Health record with nothing else says what would be there (#440), Add a relative in the palette
  const fam = ovFamily();
  if (fam && (left.length || probCard || famGroups().length || (DATA.hiddenFamily || []).length)) left.push(fam);
  // Recent: the clinical records (cycle records only in their lane, #183), and the watch's workouts in one line: those
  // of the 30 days to the latest one
  const recent = EV.filter(e => !e.hidden && !NOT_CLINICAL.has(e.k)).sort((a, b) => b.ts - a.ts).slice(0, 8);
  const all = EV.filter(e => e.k === "exercise" && !e.hidden && e.ts <= Date.now()), end = all.length ? Math.max(...all.map(e => e.ts)) : 0;
  const works = all.filter(e => e.ts > end - 30 * DAY);
  if (recent.length || works.length) {
    const rc = el("div", {class: "card", id: "ovRecent"}, ovHead("Recent activity"),
      ...recent.map(e => recentRow(e.k, e.title, ovShortD(e.ts), e.sub, {"data-id": e.id, ...pressable(ev => openFrom(ev.currentTarget, () => openEvent(e)))})));
    if (works.length) {
      const min = works.reduce((m, e) => m + ((DATA.details[e.id] || {}).minutes || 0), 0);
      rc.append(recentRow("exercise", `${works.length} workout${works.length === 1 ? "" : "s"} ` + (end > Date.now() - 2 * DAY ? "in the last 30 days" : `in the 30 days to ${fmtD(end)}`),
        min >= 60 ? `${Math.floor(min / 60)} h ${min % 60} min` : `${min} min`, listOf(works.map(e => e.title)) + ", from the watch",
        {id: "ovWorkouts", ...pressable(() => { periodVisit("30d", "health"); pickTab("health"); })}));
    }
    right.push(rc);
  } else right.push(ovEmpty("Recent activity", "The latest visits, results and other clinical records appear here.", "ovRecent"));
  // insurance costs (#1279): its h2 in its card, as Key labs' and Body and activity's are (a group of its own, #331, not an h3
  // under Recent). Your share first, a figure and its months as a sparkline (a grey line, the latest month's dot in
  // --measure, the colour of your share in Costs' chart), then what insurance paid and what was billed as rows of the ledger; in its foot, as the featured trend's, the date
  // the claims start from (no insurer named) and Open Costs
  if ((DATA.costs || []).length) {
    const rows = DATA.costs, pm = primaryMs(), dx = pm ? rows.filter(r => r.d >= pm.date) : rows;
    const billed = sumOf(dx, "billed"), paid = sumOf(dx, "paid"), owe = sumOf(dx, "owe");
    const by = [...costBuckets(dx, "month")], months = by.map(([k, m]) => { const ts = dayTs(k + "-15"); return Object.assign([ts, m.owe], {ts}); });
    const spark = months.length > 2 ? el("div", {class: "ov-cost-spark"}, ckSpark(months, {band: false, color: "var(--measure)"}),
      el("span", {class: "r", text: `By month, ${monthYear(by[0][0] + "-15")} to ${monthYear(by.at(-1)[0] + "-15")}`})) : null;   // three months or more: a line, not a dot
    const line = (name, sub, v) => el("div", {class: "ov-row still"}, el("span", {class: "n plain", text: name}), sub ? el("span", {class: "r", text: sub}) : null, el("span", {class: "v", text: v}));
    right.push(el("div", {class: "card ov-card", id: "ovCosts"},
      ovHead(pm ? `Insurance costs since ${lcLabel(pm.label)}` : "Insurance costs"),
      el("div", {class: "ov-cost-head"}, el("div", {class: "ov-cost-fig"}, el("span", {class: "lbl", text: "Your share"}), el("span", {class: "val", text: usd(owe)})), spark),
      line("Paid by insurance", billed ? `${Math.round(paid / billed * 100)}% of billed` : "", usd(paid)),
      line("Billed by providers", "", usd(billed)),
      el("div", {class: "ov-feat-foot"}, dx.length ? el("span", {class: "hint", text: `Claims from ${fmtD(dayTs(dx.reduce((m, r) => r.d < m ? r.d : m, dx[0].d)))} on`}) : el("span"), ovGo("costs", "Open Costs", () => { if (pm) periodVisit(msKey(pm), "costs"); costState.view = "claims"; pickTab("costs"); }))));   // the same period, on Claims (#443), as the Overview's other ways to a tab (#440)
  }
  // the problems first, then Recent activity, then the rest of the record, then the costs (right's last)
  const recentCard = right.shift(), rest = left.length || probCard ? left : [ovEmpty("Health record", "Conditions, allergies, immunizations and family history appear here, as the records list them.")];
  return [probCard, recentCard, ...rest, ...right].filter(Boolean);
}

/* nothing imported yet, whatever there is of a journal or a watch (#477: the empty profile's card, #199, is gone once
   either is there): the ways to bring records in, first. For those who only view it, who brings them in */
function ovStart() {
  if (!DATA.imports || Object.keys(DATA.imports).length) return [];
  const q = `?profile=${PROFILE.id}`, go = (href, text, cls = "") => el("a", {class: `btn large empty-next ${cls}`, href, text});
  if (!canEdit()) return [ovHead("Get started"), emptyState(`Nothing is imported into ${PROFILE.name} yet: its owners and editors bring records in, and they appear here for you too.`,
    {href: `sharing.html${q}#people`, text: "See who has access"})];
  const card = emptyState(`Nothing is imported into ${PROFILE.name} yet: lab results, visits, medications and the rest appear here once they're brought in.`);
  card.append(el("div", {class: "empty-acts"}, go(`guide.html${q}`, "Open the guide", "primary"), go(`sources.html${q}#upload`, "Upload files"),
    WATCH || MISSED.has("watch") ? null : go(`sources.html${q}#phone`, "Connect a phone"), go(`sources.html${q}#manual`, "Type records in")));
  ovWaiting(card.querySelector("p"), PROFILE);
  return [ovHead("Get started"), card];
}
/* (#1680) an upload left at its review (the page loaded before Add): the empty card says it waits, with the way to it
   in Upload files (import.js lists it there), not that nothing is imported (the person uploaded it again). Owners and
   editors only, who can review it (the jobs list is theirs) */
async function ovWaiting(line, P) {
  const r = await api(`profiles/${P.id}/jobs?state=preview`).catch(() => null);
  const n = sgWaiting(r && r.ok ? await r.json().catch(() => null) : null, null).length;
  if (!n || !line.isConnected || PROFILE.id !== P.id) return;
  line.replaceChildren(n === 1 ? `An upload into ${P.name} is waiting for your review: nothing from it is imported until you add it. `
    : `${n} uploads into ${P.name} are waiting for your review: nothing from them is imported until you add them. `,
    el("a", {id: "ovWaiting", href: `sources.html?profile=${P.id}#upload`, text: n === 1 ? "Review it in Upload files" : "Review them in Upload files"}));
}

function renderOverview() {
  const box = $("#view-overview"); box.replaceChildren();
  const lastDraw = ovLastDraw();
  // no lab results yet (#199): what the tiles would show, and where results come from, in place of the key labs
  // (which would otherwise say nothing is outside its range)
  const noLabs = !SERIES.some(s => !s.watch && s.pts.length);
  // two columns where there's room (#ovGrid): the labs and readings on the left; on the right Up next, today's doses,
  // then the follow-ups, one's own pinned views of Documents (doc-views.js), then the record. On a phone, a tablet or a small window today's doses come first (#440); wider, the
  // page's order is the screen's: the labs, Up next, the doses, the record (ovOrder)
  const doses = ovToday(), up = ovUpcoming(), fu = fuCard();
  const today = doses ? el("div", {class: "ov-side ov-side-top"}, doses) : null;
  const next = el("div", {class: "ov-side ov-side-next"}, up || ovEmpty("Up next", "Upcoming appointments appear here, from the records or typed in.", "ovUpEmpty"));
  const main = el("div", {class: "ov-main"}, ...(noLabs ? [el("div", {class: "card ov-card"}, ovHead("Key labs"), emptyState("Key lab results appear here, each with its latest value and whether it's outside its reference range.",
    canEdit() ? {href: `sources.html?profile=${PROFILE.id}#manual`, text: "Add lab results"} : null, {cls: ""}))] : [...ovFeatured(), ...ovKeyLabs(lastDraw)]), ...present(...ovReadings()));
  const record = el("div", {class: "ov-side ov-side-rec"}, ...present(fu), ...(typeof docViewCards === "function" ? docViewCards() : []), ...ovRecord());
  if (!noLabs) ovHeadline(lastDraw);
  $("#pageTools").replaceChildren(...(noLabs ? [] : [ovPeriodSeg(lastDraw)]));   // the page's period, in its top bar
  // (#1670, whats-new 2) What's new, the page's width, after the headline and before the columns (news.js)
  box.append(...present(ovHomeLine(lastDraw)), ...ovStart(), ...present(typeof ovNews === "function" ? ovNews() : null), el("div", {class: "ov-grid", id: "ovGrid"}, ...present(today, main, next, record)));
  ovOrder();
  if (typeof prepAfterRows === "function") prepAfterRows();   // (#1668, visit-prep 7) Up next's after rows, from the prep kept
}
// today's doses first in the page on a phone (#440) and wherever the side column is under the labs (records.css .ov-grid:
// a tablet, a small window, the drawer docked; they were four screens down), after Up next wider, so the order read by a keyboard or a screen
// reader is the order drawn (WCAG 1.3.2, 2.4.3); moved again when the width crosses one of those, focus in it kept there
// (#738: a dose's Taken focused, a phone turned, and moving its card took focus to the page), where it is on the screen
const OV_PHONE = matchMedia("(max-width:700px)"), OV_STACK = matchMedia("(max-width:1299px)"), OV_STACK_DOCKED = matchMedia("(max-width:1899px)");
function ovOrder() {
  const g = document.getElementById("ovGrid"), t = g && g.querySelector(":scope>.ov-side-top"), n = g && g.querySelector(":scope>.ov-side-next");
  if (!t || !n) return;
  const a = document.activeElement, had = a && a !== document.body && g.contains(a);
  if (OV_STACK.matches || OV_STACK_DOCKED.matches && document.documentElement.classList.contains("sg-docked")) { if (g.firstElementChild !== t) g.prepend(t); } else if (n.nextElementSibling !== t) n.after(t);
  if (had && document.activeElement !== a && a.isConnected) a.focus({preventScroll: true});
}
for (const q of [OV_STACK, OV_STACK_DOCKED]) q.addEventListener("change", ovOrder);
