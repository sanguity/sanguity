/* Sanguity · Labs' Latest (#993): each lab's latest result in the period, a row a lab, read by the one rule Labs reads
   them by: its value and unit as Labs shows them (the units chosen, a converted value's as reported), its flag
   (ranges.js FLAG_OF: ▲ ▼ ◆ and their word), its range said as #752 says it (ranges.js refWords, its unit after it,
   as Key labs') and its day; two results at the latest time both said, as the chart's readout says them (chartkit.js
   ckLast, #904). Each row a ledger row as the Overview's Key labs, drawn by the shared lab pieces (lab-ledger.js,
   #1297). A row is a link to its lab's chart: activating it charts the lab on Labs, focus on its chart, and Back returns
   to the row. It follows the period: a lab with no result in it isn't listed, and how many aren't is said. Grouped by
   panel, with a name filter and Flagged only (#994); each result's change since the one before and how long ago it was
   taken (#995); the results new to this account since it last left Latest marked New, or shown alone, or the latest
   draw day's (#1259). Plain script; all files share one scope. */
"use strict";
/* the period in the view's line: "in the last 2 years", "since diagnosis (…)", "on file" for All */
function ltPeriod() {
  const p = periodLabel("");
  return state.preset === "all" || !p ? "on file" : /^since /.test(p) ? p : /^(the |\d{4}$)/.test(p) ? "in " + p : "from " + p;
}
/* how long ago a result was taken (#995), by the days between its day and today in this person's time zone (dates.js
   isoDay, zToday): "today", "yesterday", "12 days ago", "6 weeks ago", "5 months ago", "2 years ago" (whole years by
   the calendar); old: a year or more */
function ltAge(t) {
  const day = isoDay(t), today = zToday(), n = Math.round((dayTs(today) - dayTs(day)) / DAY);
  const years = +today.slice(0, 4) - +day.slice(0, 4) - (today.slice(5) < day.slice(5) ? 1 : 0);
  return {old: years >= 1, words: n < 0 ? "dated ahead of today" : !n ? "today" : n === 1 ? "yesterday" : n < 14 ? `${n} days ago` : n < 61 ? `${Math.round(n / 7)} weeks ago`
    : years < 1 ? `${Math.floor(n / 30.44)} months ago` : `${years} year${years === 1 ? "" : "s"} ago`};
}
/* the change to each result at the latest time from the result before that time (#995), in its unit and to the places
   they're printed with, as a key lab's tile says it (overview.js ovPrev, util-app.js chgWords: "↑ 0.4", "↓ 12", "no
   change") and as the lab panel works out its change (lab-ledger.js labDec, labSure: never from a value given as "<5",
   "not worked out"); "–" with no result before it in the period. Two at the latest time each have theirs, in the order
   they're said (#982's rule for the lab panel's First to latest: the change to each) */
function ltChange(pts, last) {
  const prev = pts.findLast(p => p.ts < last[0].ts);
  if (!prev) return {words: "–", said: "no result before it in this period"};
  const each = last.map(q => !labSure(prev) || !labSure(q) ? "change not worked out"
    : labChgWords(prev, q));
  return {words: each.join("; "), said: `since ${fmtD(prev.ts)}`, prev};
}
/* ---- New (#1259; #996 marked them for this browser alone): the results that arrived on this profile since this
   account last left Latest, by when they came (an upload, a sync, typed in by someone else: an old result loaded today
   is new), not what it typed in itself, as the server keeps it for each account and profile (server/latest_seen.py;
   GET the imports that brought them, read with the records: app.js recordsDraw). Seen once Latest is left, not as it
   opens, so they stay new while they're read: another view or tab, another profile (the page loads again) or the page
   closed (pagehide, sent with keepalive), up to the newest import the page has (PUT). A row's chart opened from it is
   still reading (ltAway: Back returns to the list as it was), till that leaves Labs. The page hidden (another app on a
   phone, which may freeze or close it without a pagehide) sends the marker too, but the page keeps what it shows, so
   coming back to it they're still marked. Nothing is new before the first look; with the server out of reach
   (offline), nothing is marked. Marked "New" in Everything and the latest draw day */
let ltLooked = false;   // Latest shown since the page loaded, or since it was last left
let ltAway = false;   // a row's chart opened from Latest, not yet back
const ltIsNew = p => !!ltSeen?.new.has(p.imp);
const ltNewest = () => Math.max(0, ...Object.keys(DATA?.imports || {}).map(Number).filter(Number.isInteger));
const ltShowing = () => state.tab === "labs" && !$("#view-labs").hidden && !$("#labsLatest").hidden;
function ltLeave(closing) {
  if (!ltLooked || !PROFILE) return;
  ltLooked = false;
  const upto = ltNewest();
  if (ltSeen) ltSeen = {seen: {import: Math.max(upto, ltSeen.seen?.import || 0), at: Date.now() / 1000}, new: new Set([...ltSeen.new].filter(i => i > upto))};
  api(`profiles/${PROFILE.id}/latest/seen`, {method: "PUT", body: JSON.stringify({import: upto}), keepalive: true, headers: {"X-Sanguity-Background": "1"}})
    .then(r => r.ok && !closing ? r.json() : null).then(j => { if (j && !ltLooked) ltSeen = {seen: j.seen, new: new Set(j.new)}; }).catch(() => {});
}
{
  const reading = () => ltAway && state.tab === "labs" && !$("#view-labs").hidden && state.labsView === "chart";
  const left = new MutationObserver(() => { if (ltLooked && !ltShowing() && !reading()) ltLeave(); });
  for (const id of ["#view-labs", "#labsLatest", "#labsChart"]) left.observe($(id), {attributes: true, attributeFilter: ["hidden"]});
  addEventListener("pagehide", () => ltLeave(true));
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && ltLooked && PROFILE) api(`profiles/${PROFILE.id}/latest/seen`, {method: "PUT", body: JSON.stringify({import: ltNewest()}), keepalive: true, headers: {"X-Sanguity-Background": "1"}}).catch(() => {});
  });
  addEventListener("pageshow", ev => { if (ev.persisted && DATA && ltShowing()) ltLooked = true; });   // (back from the browser's cache)
}
// (also: the lab's latest isn't the new one, an older result of it is)
const ltNew = also => el("span", {class: "badge lt-new"}, "New", el("span", {class: "vh", text: also ? ", has a new result since you last looked" : " since you last looked"}));
/* ---- Show (#1259): Everything, New since I last looked, or The latest draw day: the account's own (the user setting
   latest.show, server/settings.py), on every device, kept as it's picked, focus staying on the choice */
const LT_SHOWS = ["all", "new", "day"];
const ltShow = () => LT_SHOWS.includes(CFG.latest?.show) ? CFG.latest.show : "all";
$("#ltShow").onchange = ev => {
  const v = ev.target.value;
  if (!LT_SHOWS.includes(v)) return;
  CFG.latest = {...CFG.latest, show: v};
  api("settings/user/latest.show", {method: "PUT", body: JSON.stringify({value: v}), keepalive: true}).catch(() => {});
  renderLatest();
  announce(ltSaid + (ltN ? ` ${$("#ltQn").textContent}.` : ""));   // the line's words, not its buttons'
};
/* a lab's row: [{s, pts: its results in the period, last: those at its latest time, the flagged first}] -> an <a>, a
   ledger row as the Overview's Key labs (#1297): its name and range, the value, where it sits in its range, the 6
   months up to it and the change, the cells drawn by the shared lab pieces (lab-ledger.js labLedgerCells, #1268) as
   Key labs' tiles are (overview.js labTile). Two results at one time each have their value, flag, strip and change, in
   the order they're said, the sparkline the latest's. The change is since the result before (ltChange), its second
   line "since" that result's day. The day it was taken and how long ago (ltAge) go under the value (#1694): a year or
   more ago dimmed (.old, its words ink that keeps 4.5:1)
   and said "last taken 2 years ago". Marked New where a result of newIn is (ltNew, #1259: its results in the period in
   Everything, so the tags agree with New alone; the day's in the latest draw day), newIn null in New alone. Its ranges
   said once where two at one time have one (#1027); "ref" said, not shown, as Key labs show a range */
const ltAhead = n => `${n.toLocaleString("en-US")} dated ahead of today`;
function ltRow({s, pts, last, ahead}, id, newIn) {   // ahead: how many of its results dated ahead of today aren't its latest (#2033), said after the day
  const ranges = [...new Set(last.map(p => refWords(p) ? `${refWords(p)} ${s.unit}` : "no range"))].map((r, i, all) => r !== "no range" ? [el("span", {class: "vh", text: "ref "}), r]
    : all.length === 1 && last.length > 1 ? "no range on their reports" : "no range on its report");
  const sep = () => el("span", {class: "vh", text: ", "}), age = ltAge(last[0].ts), chg = ltChange(pts, last);
  const cells = last.map(p => labLedgerCells(s, p, chg.prev || null));
  // the value and its unit as Labs says them (readText), a space between them for the words, the flag under it
  const vals = last.map((p, i) => { const f = FLAG_OF(p[4]), v = cells[i].val;
    v.insertBefore(document.createTextNode(" "), v.lastChild);
    return el("span", {class: "lt-v" + (f ? " out" : "")}, i ? el("span", {class: "vh", text: "; "}) : null, v,
      f ? el("span", {class: "st " + f.cls}, el("span", {"aria-hidden": "true", text: f.mark}), " " + f.word) : null, p.crit ? el("span", {class: "lt-crit"}, el("span", {class: "vh", text: ", "}), CRITICAL_SAID) : null); });
  const origs = cells.map(c => c.orig).filter(Boolean);
  // at its charts' own address (#1026); opened in a new tab or window (the browser's), the lab is among those charted there
  const elsewhere = () => { state.sel.add(s.name); save(); };
  return el("a", {class: "ov-row lt-row" + (age.old ? " old" : ""), id, href: "#labs-chart", "data-lab": s.name, "data-unit": s.unit, onclick: ev => {
      if (ev.ctrlKey || ev.metaKey || ev.shiftKey || ev.altKey || ev.button) return elsewhere();
      ev.preventDefault(); ltOpen(s, id); }, onauxclick: ev => { if (ev.button === 1) elsewhere(); }},
    el("span", {class: "lbl"}, el("span", {class: "n"}, nice(s.name), ...(newIn?.some(ltIsNew) ? [" ", ltNew(!last.some(ltIsNew))] : [])), sep(),
      el("span", {class: "r"}, ...ranges.flatMap((r, i) => [i ? "; " : "", r].flat()))), sep(),
    el("span", {class: "v"}, ...vals,
      // the day it was taken and how long ago (#1694), with its result: each part kept whole, so a narrow column breaks the line between them
      el("span", {class: "vh", text: ", "}), el("span", {class: "lt-day"}, el("span", {class: "nw", text: fmtD(last[0].ts)}), " · ", el("span", {class: "nw", text: (age.old ? "last taken " : "") + age.words}), ...(ahead ? [" · ", el("span", {class: "nw", text: ltAhead(ahead)})] : []))),
    origs.length ? el("span", {class: "lt-orig"}, el("span", {class: "vh", text: ", "}), ...origs.flatMap((o, i) => [i ? "; " : "", o])) : null,
    el("span", {class: "lt-pos"}, ...cells.map(c => c.pos)), el("span", {class: "vh", text: ", " + cells.map(c => c.posBare).join("; ")}), cells[0].spark,
    el("span", {class: "vh", text: ", " + cells[0].trendWords}), sep(),   // (#1532) said, as the strip and sparkline are aria-hidden
    el("span", {class: "c", "data-tip": chg.prev ? `Since ${fmtD(chg.prev.ts)}: ${readText(s, chg.prev)[0]}` : null}, chg.words,
      // what it's measured from (#1694): the day of the result before
      chg.prev ? [el("span", {class: "vh", text: " "}), el("span", {class: "s"}, "since ", el("span", {class: "nw", text: fmtD(chg.prev.ts)}))] : el("span", {class: "vh", text: " " + chg.said + ", "})));
}
/* ---- its filters (#994): a name and Flagged only, kept per profile in this browser (ht-latest:<profile>, every read
   and write guarded: with storage blocked they're kept for the page). ltKept(): what's kept, {} for nothing;
   ltKeep(part): part kept with it. What #996 kept there of what was seen goes the first time it's read (#1259) */
const LT_KEY = () => "ht-latest:" + (PROFILE ? PROFILE.id : "");
function ltKept() { try { const v = JSON.parse(localStorage.getItem(LT_KEY()) || "null"); return v && typeof v === "object" ? v : {}; } catch (e) { return {}; } }
function ltKeep(part) { try { localStorage.setItem(LT_KEY(), JSON.stringify({...ltKept(), ...part})); } catch (e) {} }
let ltF = null;   // {q: the name typed, flagged: Flagged only}, read once a profile's records are shown
const ltMatch = (s, q) => !q || [s.name, nice(s.name), s.panel || ""].some(t => t.toLowerCase().includes(q));   // as Labs' filter (trends.js labMatch)
const ltFlagged = r => !!r.words?.f || r.last.some(p => FLAG_OF(p[4]));   // its latest flagged by the one rule (▲ ▼ ◆), either of two at that time, or a later one in words that its report flags (#1236)
function ltFilters() {
  if (!ltF) {
    const k = ltKept();
    ltF = {q: typeof k.q === "string" ? k.q : "", flagged: k.flagged === true}; $("#ltQ").value = ltF.q;
    if ("seen" in k || "shown" in k) try { localStorage.setItem(LT_KEY(), JSON.stringify(ltF)); } catch (e) {}
  }
  $("#ltFlag").checked = ltF.flagged;
  return {q: ltF.q.trim().toLowerCase(), flagged: ltF.flagged};
}
{
  let t;
  $("#ltQ").oninput = ev => {
    clearTimeout(t); t = setTimeout(() => {
      ltF.q = ev.target.value; ltKeep({q: ltF.q}); renderLatest();
      if (ltF.q.trim()) announce(`${$("#ltQn").textContent}.`);   // the count changes without moving focus (#209)
    }, 150);
  };
  $("#ltFlag").onchange = ev => { ltF.flagged = ev.target.checked; ltKeep({flagged: ltF.flagged}); renderLatest(); announce(`${$("#ltQn").textContent}.`); };
}
function ltReset() { ltF.q = ""; ltF.flagged = false; $("#ltQ").value = ""; ltKeep({q: "", flagged: false}); renderLatest(); }
/* the view, drawn for the period shown (charts.js renderLabs): its labs by panel, as everywhere they're grouped (util.js
   labGroups, #279), the most measured first in each (as Labs' list), Other last; its count in its heading ("12 of 60
   labs, flagged only"). Shown as Show says (#1259): every lab's latest result; each lab's latest of those new since
   you last looked (the period's; how many more are outside it said); or the labs of the latest day with results in
   the period, that day's own (its drawer a click away: the day's results and their PDF, #1258) */
let ltSaid = "", ltN = 0;   // the view's line as words (no buttons, no separators), and how many labs it has
function renderLatest() {
  ltAway = false;
  if (ltShowing()) ltLooked = true;   // (#1259: seen once it's left)
  const show = ltShow(), f = ltFilters(), rows = [], ids = new Map();
  for (const i of $("#ltShow").querySelectorAll("input")) i.checked = i.value === show;
  let none = 0, out = 0, dayAt = null;
  // (#2033) a result dated ahead of today (a year typed wrong) is a lab's latest only where all of them are: after(t, u),
  // whether one at t stands as later than one at u; aheadOf: how many of xs are, for a row whose latest isn't
  const soon = ovTodayEnd(), after = (t, u) => t < soon === u < soon ? t > u : t < soon, aheadOf = (xs, t) => t < soon ? xs.filter(x => x.ts >= soon).length : 0;
  if (show === "day") for (const s of SERIES) if (!s.watch) for (const p of s.pts) if (p.ts >= state.from && p.ts <= state.to && (dayAt == null || after(p.ts, dayAt))) dayAt = p.ts;
  // (#1236) a result given in words ("Negative", "No growth": a series' txt), listed under the rows for a test with no
  // result in numbers in the period: its latest, its words and day. For New, those an import since brought;
  // for the latest draw day, that day's (the day of words where no result in numbers up to today is in the period)
  const said = s => (s.txt || []).map(x => ({ts: zParse(String(x[0])), v: String(x[1] ?? "").trim(), f: FLAG_OF(x.flag), unknown: !!x.unknown, other: !!x.other, imp: x.imp})).filter(w => w.v && w.ts >= state.from && w.ts <= state.to);
  const byNums = dayAt;
  if (show === "day" && !(byNums < soon && byNums != null)) for (const s of SERIES) if (!s.watch) for (const w of said(s)) if (dayAt == null || (byNums == null || w.ts < soon) && after(w.ts, dayAt)) dayAt = w.ts;
  const day = dayAt == null ? "" : isoDay(dayAt), wordsDay = dayAt !== byNums;
  const pick = ws => ws.reduce((a, w) => !a || after(w.ts, a.ts) || w.ts === a.ts && w.f && !a.f ? w : a, null);   // the latest of a test's words
  const words = [];
  for (const s of SERIES) {
    if (s.watch || s.pts.some(p => p.ts >= state.from && p.ts <= state.to && (show !== "new" || ltIsNew(p)))) continue;
    const ws = said(s).filter(w => show === "new" ? ltIsNew(w) : show !== "day" || isoDay(w.ts) === day);
    if (ws.length) { const last = pick(ws); words.push({s, last, ahead: aheadOf(ws, last.ts)}); }
  }
  for (const s of SERIES) {
    if (s.watch || !s.pts.length) continue;
    const base = "lt_" + s.name.replace(/\W/g, "_");   // its row's id, the same whatever's filtered: a lab in two units lt_Hemoglobin_2 (#438)
    let id = base;
    for (let k = 2; [...ids.values()].includes(id); k++) id = base + "_" + k;
    ids.set(s, id);
    const pts = s.pts.filter(p => p.ts >= state.from && p.ts <= state.to);
    const of = show === "new" ? pts.filter(ltIsNew) : show === "day" ? pts.filter(p => isoDay(p.ts) === day) : pts;
    const ws = of.length || wordsDay ? said(s).filter(w => show === "new" ? ltIsNew(w) : show !== "day" || isoDay(w.ts) === day) : [];
    if (of.length) {
      const last = ckLast(ovUpToday(of)), w = pick(ws), ahead = aheadOf([...of, ...ws], w && after(w.ts, last[0].ts) ? w.ts : last[0].ts);
      if (w && after(w.ts, last[0].ts)) words.push({s, last: w, before: last[0].ts < w.ts ? last : null, ahead});   // its latest is the words: listed by them, the number before it beside them
      else rows.push({s, pts, last, ahead, words: w && (w.f || w.unknown) && w.ts === last[0].ts ? w : null});   // (#1236: listed with the words, as well as its row)
    }
    else if (wordsDay && ws.length) { if (!words.some(w => w.s === s)) words.push({s, last: pick(ws)}); }   // (its numbers dated ahead, its words of the day shown)
    else if (show === "new") { if (s.pts.some(ltIsNew) && !words.some(w => w.s === s)) out++; }
    else if ((show === "all" || !pts.length) && !words.some(w => w.s === s)) none++;
  }
  // the number before a latest result in words, flagged, said whatever the period or Show leaves out, in the view's line too
  const flaggedB = flaggedBeforeWords(Math.min(state.to, soon - 1)).filter(x => words.some(w => testOf(w.s) === x.test) && !rows.some(r => testOf(r.s) === x.test && ltFlagged(r)));
  for (const w of words) { const x = flaggedB.find(x => x.test === testOf(w.s) && x.ts === w.last.ts); if (x) [w.before, w.unit, w.flagged] = [ckLast(x.s.pts.filter(p => p.ts <= x.p.ts)), x.s.unit, true]; }
  const wordsShown = words.filter(w => ltMatch(w.s, f.q) && (!f.flagged || w.last.f || w.flagged));   // (#1236: Flagged only keeps those their report flags)
  const shown = rows.filter(r => ltMatch(r.s, f.q) && (!f.flagged || ltFlagged(r))), n = rows.length + words.length, k = shown.length + wordsShown.length;
  const fresh = show === "new" ? 0 : shown.filter(r => (show === "day" ? r.last : r.pts).some(ltIsNew)).length + wordsShown.filter(w => ltIsNew(w.last)).length;   // as New alone counts them
  $("#ltQn").textContent = (k < n ? `${k || "None"} of ${n} lab${n === 1 ? "" : "s"}` : `${n} lab${n === 1 ? "" : "s"}`) + (f.flagged ? ", flagged only" : "");
  $("#ltNew").textContent = fresh ? ` · ${fresh} new` : "";   // in the heading (#1027)
  filterLine([f.flagged && "Showing flagged labs only", f.q && `${f.flagged ? "" : "Showing labs "}matching “${ltF.q.trim()}”`], ltReset, () => $("#ltQ"), $("#ltSum"));
  const longer = (m, what) => ` A longer period shows the ${m === 1 ? "one lab" : `${m} labs`}${what ? " " + what : ""}.`;
  const looked = ltSeen?.seen ? ` on ${fmtD(ltSeen.seen.at * 1000)}` : "";
  // with nothing to list: a way to every lab's, focus on its choice
  const everything = () => el("button", {class: "linkish", type: "button", id: "ltAll", text: "Show everything", onclick: () => {
    const all = $("#ltShow input[value=all]"); all.click(); all.focus(); }});
  const says = show === "new" ? (!ltSeen ? ["What's new couldn't be checked just now. ", everything()]
      : !ltSeen.seen ? ["This is your first look at Latest for this profile, so nothing is new yet: results that arrive after you leave it will be. ", everything()]
      : !n ? [`Nothing new since you last looked${looked}${out ? "" : "."}` + (out ? `, ${ltPeriod()}.` + longer(out, "with new results") : ""), " ", everything()]
      : [`Each lab's latest result new since you last looked${looked}, ${ltPeriod()}.` + (out ? longer(out, "with new results outside it") : "")])
    : show === "day" ? (!n ? [`No lab has a result ${ltPeriod()}.` + longer(none)] : ltDay(day))
    : [!n ? `No lab has a result ${ltPeriod()}.` + longer(none)
      : `Each lab's latest result ${ltPeriod()}.` + (none ? ` ${none} more ${none === 1 ? "has" : "have"} none in it.` : "")];   // (with none in the period, said once: #1027)
  $("#ltSays").replaceChildren(...says);
  const ltRowBox = $("#ltSays").parentElement;
  if (ltRowBox?.classList.contains("lt-says-row")) {
    ltRowBox.querySelector(".ex-info")?.remove();
    const ltInfo = explainTermsButton("latest");
    if (ltInfo) { ltInfo.dataset.place = "latest"; ltRowBox.append(ltInfo); }
  }
  // the heading's hint (#1298): how many of the labs Show lists are outside their range at their latest, whatever the
  // filters (lab-ledger.js labsOutWords; ◆, a flag that says neither way, said apart)
  const nw = show === "new" ? " new" : "", outR = rows.filter(r => r.last.some(p => flagOut(p[4]))).length, oddR = rows.filter(ltFlagged).length - outR + words.filter(w => w.last.f).length;
  const unsure = expectedFirst([...words.filter(w => w.last.unknown), ...rows.filter(r => r.words?.unknown)], x => (x.words || x.last).other).map(x => nice(x.s.name));
  const find = labsOutWords(n, outR, oddR, k => `at ${k > 1 ? "their" : "its"} latest${nw} result${k > 1 ? "s" : ""}`, false, unsure, rows.filter(r => !r.last.some(labHasRange)).length, rows.filter(r => r.last.some(rangeUnplaced)).length, flaggedBeforeSaid(flaggedB));
  $("#ltFind").textContent = find ? find + "." : "";
  $("#ltFind").hidden = !find;
  ltSaid = says.filter(x => typeof x === "string" && !/^\s*·?\s*$/.test(x)).join("").trim(); ltN = n;
  const by = new Map(shown.map(r => [r.s, r])), groups = labGroups(byFrequency(shown.map(r => r.s)));
  const panelH = panel => { const h = el("h3", {class: "ov-panel lab-panel", text: panel}), b = explainPanelButton(panel); return b ? el("div", {class: "panel-h"}, h, b) : h; };
  $("#ltRows").replaceChildren(...!n ? []
    : !k ? [el("p", {class: "hint", text: f.flagged && !f.q ? RANGES_LOST ? rangesUnsaid(`any lab's ${show === "new" ? "new" : "latest"} result in this period`) + "." : `No lab's ${show === "new" ? "new result" : "latest result"}${unsure.length ? " given in numbers" : ""} in this period is flagged${unsure.length ? `; ${wordsNotJudged(unsure)}` : ""}.` : "No lab matches these filters."})]
    : groups.flatMap(({panel, labs}) => [groups.length > 1 ? panelH(panel) : null,
      // each panel's columns named over its rows, as Key labs' (#1297)
      el("div", {class: "lab-cols lt-cols", "aria-hidden": "true"}, ...["Lab", "Latest", "Place in its range", "6 months", "Change"].map(t => el("span", {text: t})),
        el("span", {class: "lt-key", text: "Under each lab: its place in its range, then 6 months"})),   // (in their place where the rows are stacked)
      el("ul", {class: "lt-list"}, ...labs.map(s => el("li", {}, ltRow(by.get(s), ids.get(s), show === "new" ? null : show === "day" ? by.get(s).last : by.get(s).pts))))].filter(Boolean)));
  wordsShown.push(...shown.filter(r => r.words?.f).map(r => ({s: r.s, last: r.words})));
  $("#ltWordsBox").replaceChildren(...wordsShown.length ? [el("h3", {class: "ov-panel lab-panel", text: "Results given in words"}),
    el("ul", {class: "lt-words", id: "ltWords"}, ...wordsShown.sort((a, b) => nice(a.s.name).localeCompare(nice(b.s.name))).map(({s, last, before, unit, ahead}) =>
      el("li", {}, el("span", {class: "n", text: nice(s.name)}), ": ", el("span", {class: "v", text: last.v}), last.f ? [" ", el("span", {class: "st " + last.f.cls, text: `${last.f.mark} ${last.f.word}`})] : "", ", ", el("span", {class: "s", text: fmtD(last.ts)
      + (before ? ` (before it: ${before.map(p => flaggedNumber(p[5] || fmtNum(p[1]), unit ?? s.unit, p[4], p.crit).trim()).join("; ")}, ${fmtD(before[0].ts)})` : "") + (last.ts >= soon ? " · dated ahead of today" : ahead ? ` · ${ltAhead(ahead)}` : "")}))))] : []);
}
/* the latest draw day's line (#1259): its date, and a link to its drawer, each lab day of it (a day of two imports has
   two, each named by where it came from, numbered where that's the same), where its results are and its PDF (#1258) */
function ltDay(day) {
  const draws = EV.filter(e => e.k === "lab" && isoDay(e.ts) === day), from = draws.map(e => importName(e.imp) || "the records");
  return [`Results drawn on ${fmtD(dayTs(day))}, the latest day with results ${ltPeriod()}. `,
    ...draws.flatMap((e, i) => [i ? " · " : "", el("button", {class: "linkish lt-day", type: "button", onclick: ev => openFrom(ev.currentTarget, () => openEvent(e)),
      text: "Open that day's results" + (draws.length < 2 ? "" : ` from ${from[i]}` + (from.indexOf(from[i]) !== from.lastIndexOf(from[i]) ? ` (${i + 1})` : ""))})])];
}
/* a row's lab charted on Labs, focus on its chart (charts.js showSeries), the address a new entry (#labs-chart), so Back
   returns to Latest: focus then on the row again, and Forward on the chart. Each kept with its own entry of the history
   (history.state's ltRow on Latest's, ltChart on the chart's; #1027: a row kept for the page came back on a later
   Back, after Latest was left another way, and a Back after Forward had none) */
function ltOpen(s, id) {
  try { history.replaceState({...history.state, ltRow: id}, ""); } catch (e) {}
  ltAway = true;
  showSeries(s.name, s);
  try { history.replaceState({...history.state, ltChart: [s.name, s.unit]}, ""); } catch (e) {}
}
addEventListener("hashchange", () => requestAnimationFrame(() => {   // (after app.js has shown the view the address names)
  const h = history.state || {};
  if (state.tab !== "labs") return;
  if (state.labsView === "latest") ltAway = false;
  if (state.labsView === "latest" && h.ltRow) document.getElementById(h.ltRow)?.focus();
  else if (state.labsView === "chart" && h.ltChart) {
    const c = [...$("#charts").querySelectorAll(".chart")].find(c => c._s?.name === h.ltChart[0] && c._s.unit === h.ltChart[1]);
    c?.querySelector(tableShown(h.ltChart[0]) ? ".hd .lab-open" : "svg.ck")?.focus();
  }
}));
