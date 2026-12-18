/* Sanguity · a lab's panel (#296): its results in the period shown, as counts and positions, in the drawer. Opened from
   a lab's name (a chart's header on Labs, a row of the heatmap's table). What it says is what the lab's table says,
   counted: how many results, the first and the latest, the lowest and the highest with their days, the median, how
   many sat inside their own printed range (each result's own, as the chart's band) and the latest that did, and the
   change from the first to the latest; and a strip of every value against its band. Never a fitted line, a trend or a
   word for whether it's good: the records' own numbers only. Plain script; all files share one scope. */
"use strict";
/* the lab the drawer shows (openLab marks the drawer with it; drawerHead, drawing anything else there, takes the mark
   away), or null. A lab kept in two units is two series, told apart by the unit (#438) */
const labShown = () => drawer.classList.contains("open") && drawer.dataset.lab != null
  && SERIES.find(s => !s.watch && s.name === drawer.dataset.lab && s.unit === drawer.dataset.labUnit) || null;
/* "About this test" (#1520) left open stays open as the panel's drawn again (the period changed), as Labs' "Other labs"
   does (trends.js labOtherOpen) */
let labAboutOpen = false;
/* the lab's explanation in its panel (explain.js): a details, closed at first, "About this test" its summary (not a
   heading: the panel's facts keep theirs), what it measures, why it's done, the credit and review line and Read more;
   null for a lab with no entry. Nothing from the records in it but the lab's name */
function labAbout(s) {
  if (!explainLab(s.name)) return null;
  return el("details", {class: "ex-about", open: labAboutOpen || null, ontoggle: ev => { labAboutOpen = ev.target.open; }},
    el("summary", {text: EXPLAIN_SAYS.about}), ...explainBody(s.name, {title: false}));
}
/* a lab's name as the button that opens its panel: a chart's header's (cls "name"), a heatmap table row's; text, its
   words (the name, and the unit where the row gives it) */
const labOpener = (s, cls, text = nice(s.name)) => el("button", {class: `cell-btn lab-open ${cls}`.trim(), type: "button", text,
  "aria-haspopup": "dialog", onclick: () => openLab(s)});
/* a result with a range (its report's, or one from Settings), and one inside it: with a range, and no ▲ or ▼. By its
   flag, as the table and the chart's marks show it (ranges.js FLAG_OF: its report's, else the one worked out against
   its range, applyRangeOverrides, #752), so a result with a range and no flag is inside it, and so is a ◆, a flag its
   report gives that says neither way, which is placed by its range where the range can place it (#817, #845: it was
   counted as not inside; and a flagged result with no range as one with a range) */
const labRanged = p => p[2] != null || p[3] != null;
const labIn = p => labRanged(p) && !flagOut(p[4]);
/* the decimals a result is printed with, so a median or a change is said to the same places ("14.8", "0.91", "4,5"), by
   the page's one reader of a value (ranges.js valueRead, #888: its own pattern read "4,5" with none, so "4,5" to "4,9" was
   "+0"); its number's where what's printed isn't one */
const labDec = p => (valueRead(String(p[5] ?? "")) || numberRead(p[1]))?.dec || 0;
/* a lab's change from result a to result b, as every view says it (Labs > Latest, the lab panel, the Overview's key-lab
   tiles): its amount to the places either result is printed with (labDec), so 0.018 to 0.021 is "0.003" (#1201: the
   tile rounded it to fmtNum's 2 places, "no change"), and in words ("↑ 0.003", "no change": util-app.js chgWords) */
const labChgAmt = (a, b) => Math.abs(b[1] - a[1]).toFixed(Math.max(labDec(a), labDec(b)));
const labChgWords = (a, b) => chgWords(b[1] - a[1], labChgAmt(a, b));
/* a result given as the value measured, not as a bound ("<0.5", ">90", ranges.js rangeCmp): a change is worked out only
   between two such, here and on the Overview's tiles (#718), and Compare's medians are of these (#752) */
const labSure = p => !rangeCmp(p[5]);
/* the results' counts and positions, from the results the lab's table lists for the period (pts, oldest first) */
function labStats(pts) {
  if (!pts.length) return null;
  const n = pts.length, first = pts[0], last = pts[n - 1], dec = Math.max(...pts.map(labDec));
  // the lowest and highest: the first day each was reached, and how many more times it was
  const ext = pick => { const v = pick(...pts.map(p => p[1])), at = pts.filter(p => p[1] === v); return {p: at[0], more: at.length - 1}; };
  // the median: the middle result as printed; between two, their mean to one more place where it needs it. A value given
  // as a bound ("<0.5") stands for no one value: left out of it, and counted (bounds; #752, as Compare's medians)
  const ex = pts.filter(labSure), m = ex.length, by = [...ex].sort((a, b) => a[1] - b[1]), mid = by[(m - 1) >> 1];
  let median = mid ? mid[5] || fmtNum(mid[1]) : null;
  if (m && m % 2 === 0) { const v = (mid[1] + by[m >> 1][1]) / 2, t = v.toFixed(dec + 1); median = t.endsWith("0") ? v.toFixed(dec) : t; }
  const where = {above: 0, below: 0, flagged: 0};   // by mark: ▲, ▼, ◆
  for (const p of pts) if (FLAG_OF(p[4])) where[FLAG_OF(p[4]).place]++;
  // the change from the first to the latest, as printed; not worked out from a value given as "<0.5" or ">90". Each
  // result at the first time to each at the latest, as ckAt orders them (#982: it took the one last in the file of
  // two at one time, #848); none where every result is at one time. [{a, b, text, pct}], text and pct "" where it isn't
  const signed = (v, t) => (v > 0 ? "+" : v < 0 ? "−" : "") + t;   // a minus sign, not a hyphen
  const chg = (a, b, d = b[1] - a[1], pct = a[1] ? Math.round(d / Math.abs(a[1]) * 100) : null) => labSure(a) && labSure(b)
    ? {a, b, text: signed(d, labChgAmt(a, b)), pct: pct == null ? "" : ` (${signed(pct, Math.abs(pct))}%)`} : {a, b, text: "", pct: ""};
  const change = first.ts === last.ts ? null : ckAt(pts, first.ts).flatMap(a => ckAt(pts, last.ts).map(b => chg(a, b)));
  return {n, first, last, low: ext(Math.min), high: ext(Math.max), median, bounds: n - m, where, ranged: pts.filter(labRanged).length,
    inside: pts.filter(labIn).length, flagged: pts.filter(p => FLAG_OF(p[4])).length, change,
    lastIn: pts.findLast(labIn) || null, fromSettings: pts.filter(p => p.rs === "settings").length};
}
const labPct = (a, b) => b ? ` (${Math.round(a / b * 100)}%)` : "";
/* "First to latest" (labStats' change): "+0.4 g/dL (+3%)"; with two results at the first or the latest time, each
   change with the result it's from or to: "+1.5 mmol/L (+37%) to 5.6 mmol/L; +0.9 mmol/L (+22%) to 5.0 mmol/L" (#982);
   val(p): a result's value as the panel says it */
function labChange(st, u, val) {
  const c = st.change, many = k => new Set(c.map(x => x[k])).size > 1, ends = x => (many("a") ? ` from ${val(x.a)}` : "") + (many("b") ? ` to ${val(x.b)}` : "");
  if (!c) return st.n < 2 ? "One result" : `${st.n === 2 ? "Both" : `All ${st.n}`} at one time`;
  if (!c.some(x => x.text)) return "Not worked out";
  return c.map(x => (x.text ? `${x.text} ${u}${x.pct}` : "not worked out") + ends(x)).join("; ");
}
/* the period in the panel's line: "Results in the last 2 years", "Results since diagnosis (…)", "Every result on file" */
function labPeriod() {
  const p = periodLabel("");
  if (state.preset === "all" || !p) return "Every result on file";
  return /^since /.test(p) ? "Results " + p : /^(the |\d{4}$)/.test(p) ? "Results in " + p : "Results, " + p;
}
/* the lab's panel in the drawer (drawer.js), for the period shown */
function openLab(s) {
  if (drawerHeld(openLab, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  if (!s) return;
  state.selEv = null;
  const pts = s.pts.filter(p => p.ts >= state.from && p.ts <= state.to), st = labStats(pts), u = s.unit;
  const body = drawerHead("labitem", nice(s.name), `${labPeriod()} · ${u}`);
  drawer.dataset.lab = s.name; drawer.dataset.labUnit = s.unit;   // (labShown)
  const about = labAbout(s); if (about) body.append(about);   // first under its heading (#1520)
  // a result and its day; the first and the latest, every result at their time, told apart (chartkit.js ckEach, ckOne):
  // "2 results: 5.6 mmol/L ▲ High (3.5–5.3); 5.0 mmol/L (3.5–5.1) · Oct 26, 2026" (#974: it said one of the two)
  const val = p => readText(s, p)[0], at = p => `${val(p)} · ${fmtD(p.ts)}`;
  const atAll = p => { const ps = ckAt(pts, p.ts); return ps.length > 1 ? `${ckEach(ps, q => ckOne(q, val(q)))} · ${fmtD(p.ts)}` : at(p); };
  const row = (k, v, key) => v ? [el("dt", {text: k}), el("dd", {"data-k": key, text: v})] : [];
  if (!st) body.append(note("No results in this period. A longer period shows them."));
  else {
    const w = st.where, out = [["above", "▲", "above"], ["below", "▼", "below"], ["flagged", "◆", "flagged"]].filter(([k]) => w[k]);
    body.append(el("dl", {class: "facts lab-facts"}, ...[
      ["Results", String(st.n), "n"],
      ["Median", st.median == null ? `None: ${st.n > 1 ? `all ${st.n}` : "its one"} given as a bound` : `${st.median} ${u}` + (st.bounds ? ` (${st.bounds} given as a bound left out)` : ""), "median"],
      ["Inside own range", st.ranged ? `${st.inside} of ${st.ranged}${labPct(st.inside, st.ranged)}` : "None has a range", "in"],
      ["First to latest", labChange(st, u, val), "change"],
    ].map(([k, v, key]) => el("div", {class: key === "change" && st.change?.length > 1 ? "wide" : null}, el("dt", {text: k}), el("dd", {"data-k": key, text: v})))));   // two changes: a row of their own (#982)
    body.append(drawerSect("Every result against its range"), labStrip(s, pts));
    body.append(el("dl", {class: "kv lab-kv"},
      ...row("First", atAll(st.first), "first"), ...row("Latest", atAll(st.last), "latest"),
      ...row("Lowest", at(st.low.p) + (st.low.more ? `, and ${st.low.more} more time${st.low.more > 1 ? "s" : ""}` : ""), "low"),
      ...row("Highest", at(st.high.p) + (st.high.more ? `, and ${st.high.more} more time${st.high.more > 1 ? "s" : ""}` : ""), "high"),
      ...row("Latest inside its range", st.ranged ? (st.lastIn ? at(st.lastIn) : "None in this period") : "", "lastin"),
      ...row(capFirst(flaggedWords(pts.map(p => p[4]), "its")), st.ranged || st.flagged ? (out.length ? out.map(([k, m, word]) => `${m} ${w[k]} ${word}`).join(" · ") : "None") : "", "out"),   // (#819)
      ...row("No range on the report", st.n > st.ranged ? `${st.n - st.ranged} result${st.n - st.ranged > 1 ? "s" : ""}` : "", "norange"),
      ...row("Reference range", rangesDiffer(pts) ? `${rangesDiffer(pts)} ${u}: each result's own` : st.ranged && pts.some(rangeWords) ? `${rangeWords(pts.find(rangeWords))} ${u}` : "", "range"),
      ...row("Range from settings", st.fromSettings ? `${st.fromSettings} result${st.fromSettings > 1 ? "s" : ""}, whose report gives none` : "", "settings"),
      ...row("In the records", !looseSame(nice(s.name), s.name) ? s.name : "", "name")));   // renamed or Sanguity's name, not letter case alone (#1335)
  }
  // to the lab's chart or table on Labs, unless that's what's beside the panel already, the drawer docked (#755: over
  // the page, it's under the scrim, out of reach)
  const onLabs = drawerDocks() && state.tab === "labs" && state.labsView === "chart" && state.sel.has(s.name), table = tableShown(s.name);
  const go = (asTable) => { pickTable(s.name, asTable); showSeries(s.name); };   // (the person's pick, #1764)
  body.append(drawerActs(onLabs && !table ? null : goBtn("Chart these results", () => go(false)),
    onLabs && table ? null : goBtn("Show them as a table", () => go(true)),
    canRename() && !s.watch && !s.unitAsk ? goBtn("Same test as…", () => lmSameAs(s)) : null),   // a lab name match (#1097, lab-matches.js);
    // (#1648: a chart named for its unit is asked about in Waiting for you)
    el("p", {class: "hint dnote", text: "Counts and positions from the lab's table for this period. This isn't medical advice."}),
    aboutWords({title: "How these are counted"}, "Every result the lab's table lists for the period, against each result's own reference range on its report (or one you set under Labs and ranges, on the profile's page, where the report gives none), the range the chart's band steps with.",
      "A result counts as outside its range when its report flags it high or low, or when its value is past the range (one given as “<15”, when every value it stands for is); one its report flags without saying which way (◆) is counted as flagged on its report, and as inside its range where it has one; the median is the middle result, or the mean of the two in the middle, of those given as the value measured (one given as “<15” left out). The change is the latest result less the first, as printed (with two at the first or the latest time, each one's); it doesn't say how the results in between went."));
  showDrawer();
}
/* the panel drawn again as the period or the records change (app.js renderAll), in place: its scroll and focus kept */
function labAgain() { const s = labShown(); if (s) drawerKeep(() => openLab(s)); }
/* the strip: every result in the period as a mark over time, against the reference band of its own range (the chart's
   stepped band, ranges.js), ▲/▼/◆ for one outside it; no line between them. A picture of what the facts above say;
   its marks stepped through from the keyboard, each said, as a chart's are (charts.js chartKeys). A tab stop with its
   words as it's made (chartSvg, #652), so focus on it stays on it as the panel's drawn anew (#712: it went to the
   drawer's Close, the strip a frame from its name) */
const labStripSays = (s, pts, out = pts.filter(p => FLAG_OF(p[4])).map(p => p[4])) =>   // (#819, #845: a ◆ was "outside it")
  `${nice(s.name)}: ${pts.length} result${pts.length === 1 ? "" : "s"} against ${rangesDiffer(pts) ? "each one's own" : "its"} reference range, ${out.length} ${flaggedWords(out)}. Left and right arrow keys step through them.`;
function labStrip(s, pts) {
  const svg = chartSvg(labStripSays(s, pts), {class: "lab-strip", height: 96});
  requestAnimationFrame(() => labStripDraw(svg, s, pts));
  return svg;
}
function labStripDraw(svg, s, pts) {
  if (!svg.isConnected) return;
  const w = Math.max(200, svg.parentElement.clientWidth), h = 96, L = 6, R = w - 6, T = 8, B = h - 20;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg._geom = {w};
  const x = t => L + (t - state.from) / (state.to - state.from) * (R - L);
  const steps = rangeSteps(pts, state.from, state.to);
  const vs = pts.map(p => p[1]).concat(steps.flatMap(st => [st.lo, st.hi]).filter(v => v != null));
  let lo = Math.min(...vs), hi = Math.max(...vs);
  if (lo === hi) { lo -= Math.abs(lo) * .1 || 1; hi += Math.abs(hi) * .1 || 1; }
  const pad = (hi - lo) * .12; lo -= pad; hi += pad;
  const y = v => B - (v - lo) / (hi - lo) * (B - T), g = [];
  for (const st of steps) {   // each step of the band, its printed edges solid hairlines
    const a = Math.max(L, x(st.a)), b = Math.min(R, x(st.b)); if (b <= a) continue;
    const top = st.hi != null ? y(st.hi) : T, bot = st.lo != null ? y(st.lo) : B;
    g.push(el("svg:rect", {class: "refband", x: a, y: top, width: b - a, height: bot - top}));
    for (const k of ["lo", "hi"]) if (st[k] != null) g.push(el("svg:line", {class: "refedge", x1: a, x2: b, y1: y(st[k]), y2: y(st[k])}));
  }
  g.push(el("svg:line", {x1: L, x2: R, y1: B, y2: B, stroke: "var(--axis)"}),
    el("svg:text", {x: L, y: h - 5, text: fmtD(state.from)}), el("svg:text", {x: R, y: h - 5, "text-anchor": "end", text: fmtD(state.to)}));
  for (const p of ckOnTop(pts)) g.push(p[4] ? abnMark(x(p.ts), y(p[1]), p[4]) : el("svg:circle", {class: "pt", cx: x(p.ts), cy: y(p[1]), r: 4}));   // a flag never under a dot (#825)
  const ring = ckRing(7);
  g.push(ring);
  svg.replaceChildren(...g);
  // at: every result at the time hovered or stepped to (chartkit.js ckAt), the flagged one ringed; two at one time
  // each on a line, its flag and range with it (#848: the first of them alone was said)
  const show = (at, ev) => {
    if (!at?.length) { ring.setAttribute("visibility", "hidden"); hideTip(); return ""; }
    const p = at[0], f = flagWord(p[4]);
    ring.setAttribute("cx", x(p.ts)); ring.setAttribute("cy", y(p[1])); ring.setAttribute("visibility", "visible");
    const nodes = at.length > 1 ? [el("div", {class: "v", text: `${at.length} results`}), el("div", {class: "s", text: fmtDT(p.ts)}),
      ...at.map(q => el("div", {class: "s" + (q[4] ? " abn" : ""), text: ckOne(q, readText(s, q)[0])}))]
      : [el("div", {class: "v", text: readText(s, p)[0]}), el("div", {class: "s", text: fmtDT(p.ts)}),
        rangeWords(p) ? el("div", {class: "s", text: refText(p)}) : null, f ? el("div", {class: "s abn", text: f}) : null];
    showTip(nodes, ev || svgPoint(svg, x(p.ts), y(p[1])));
    return tipWords(nodes);
  };
  svg.onpointermove = ev => {
    const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * (w / r.width);
    let best = null; for (const p of pts) if (!best || Math.abs(x(p.ts) - px) < Math.abs(x(best.ts) - px)) best = p;
    show(best && Math.abs(x(best.ts) - px) < 12 ? ckAt(pts, best.ts) : null, ev);
  };
  svg.onpointerleave = () => show(null);
  chartKeys(svg, labStripSays(s, pts), () => pts.map(p => p.ts), t => show(ckAt(pts, t)), () => show(null));
}
