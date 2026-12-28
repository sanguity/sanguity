/* Sanguity · Labs tab, as charts (#172; the heatmap is heatmap.js): a chart per chosen lab, or its table.
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* ---------------------------------------------------------------- labs */
/* ---- the Labs filter (#192): lab names, typed in the lab list's header (charts) or the heatmap's (#labQ, #hmQ: one
   filter for both views, not kept after a reload). state.labQ is what's typed, in lower case ("" for none); the
   Timeline's search is state.q. labMatch(s): a lab the filter lets through, by its name in the records, the name it's
   shown by or its panel. clearLabFilter(): no filter, both boxes emptied, the view drawn again */
state.labQ = "";
const labMatch = s => !state.labQ || [s.name, nice(s.name), s.panel || ""].some(t => t.toLowerCase().includes(state.labQ));
function labCount(box, n, all) {
  $(box).textContent = state.labQ ? `${n || "None"} of ${all}` : `${all} lab${all === 1 ? "" : "s"}`;   // "12 of 64", "64 labs"
  const hm = box === "#hmQn";   // and under the box, what it keeps, with Reset filters (#190, filters.js)
  filterLine(state.labQ ? [`Showing lab names matching “${$(hm ? "#hmQ" : "#labQ").value.trim()}”`] : [], clearLabFilter, () => $(hm ? "#hmQ" : "#labQ"), $(hm ? "#hmSum" : "#labSum"));
}
const labFilterDraw = () => state.labsView === "heatmap" ? renderHeatmap() : renderSeriesList();
function clearLabFilter() { state.labQ = ""; $("#labQ").value = $("#hmQ").value = ""; labFilterDraw(); }
{
  let t;
  for (const [id, other] of [["#labQ", "#hmQ"], ["#hmQ", "#labQ"]]) $(id).oninput = ev => {
    $(other).value = ev.target.value;
    clearTimeout(t); t = setTimeout(() => {
      state.labQ = ev.target.value.trim().toLowerCase(); labFilterDraw();
      if (state.labQ) announce(`${$(id + "n").textContent} labs match.`);   // the count changes without moving focus (#209)
    }, 150);
  };
}
/* a lab's row given focus scrolls clear of the list's sticky header (#202, 2.4.11) */
new ResizeObserver(([e]) => { const list = e.target.parentElement; if (list) list.style.scrollPaddingTop = e.target.offsetHeight + 4 + "px"; }).observe($("#series .series-hd"));
/* the list's labs by panel (#279, labGroups in util-app.js), the most measured first in each and the panels in that order;
   the labs with no panel in a collapsed Other (open while filtering, or once opened). Series, not names: a lab kept in
   two units is two rows (#438) */
const byFrequency = list => [...list].sort((a, b) => b.n - a.n || nice(a.name).localeCompare(nice(b.name)));
let labOtherOpen = false;
function renderSeriesList() {
  const wrap = $("#seriesRows"); wrap.replaceChildren();
  const all = SERIES.filter(s => !s.watch && s.n >= 1), top = all.filter(labMatch), ids = new Set();
  labCount("#labQn", top.length, all.length);
  const groups = labGroups(byFrequency(top));
  // the list's header (#192, index.html): under the filter, what's selected with Clear and Defaults, then the saved
  // views (#37, trends-views.js); the header stays while the rows scroll, so typing in the filter keeps its focus,
  // and Clear and Defaults keep it on themselves as the charts are drawn again (store.js keepFocus, #462)
  $("#seriesSel").replaceChildren(el("b", {text: `${state.sel.size} selected`}), el("span", {class: "spacer"}),
    el("button", {class: "btn", type: "button", text: "Clear", onclick: () => { state.sel.clear(); keepFocus(renderLabs); }}),
    el("button", {class: "btn", type: "button", text: "Defaults", onclick: () => { state.sel = startLabs(); keepFocus(renderLabs); }}));
  $("#tvBox").replaceChildren(...[viewsBar()].filter(Boolean));
  if (!top.length) wrap.append(el("p", {class: "hint lab-none"}, `No lab names match “${$("#labQ").value.trim()}”. `,
    el("button", {class: "btn", type: "button", text: "Clear the filter", onclick: () => { clearLabFilter(); $("#labQ").focus(); }})));
  for (const {panel, labs} of groups) {
    let box = wrap;
    if (panel === LAB_OTHER && groups.length > 1) {
      box = el("details", {class: "grp-other", open: labOtherOpen || !!state.labQ || null, ontoggle: ev => { if (!state.labQ) labOtherOpen = ev.target.open; }},
        el("summary", {class: "grp lab-panel"}, el("h3", {text: panel}), el("span", {class: "grp-n"})));
      wrap.append(el("div", {class: "grp-other-w"}, el("label", {class: "grp-all-o"}, panelAll(panel, labs, wrap)), box));   // its checkbox beside the summary, not in it (a control in a control)
    } else {   // the panels as headings, under the list's h2 (#441), each with its checkbox for all its labs (#1696) beside it, not in
      // it: in it, its name was in the heading's, "<panel>, all <panel>" (#1738). The name, a label for it, still ticks it
      const all = panelAll(panel, labs, wrap);
      const base = "grpall_" + panel.replace(/\W/g, "_");   // "A-B" and "A_B" apart, as the rows' ids
      all.id = base;
      for (let k = 2; ids.has(all.id); k++) all.id = base + "_" + k;
      ids.add(all.id);
      // in a label of its own, without words (its name its aria-label): on a phone its 44 px target (app.css .grp-all-b)
      wrap.append(el("div", {class: "grp-h"}, el("label", {class: "grp-all-b"}, all), el("h3", {class: "grp lab-panel"}, el("label", {class: "grp-all-l", for: all.id, text: panel})), explainPanelButton(panel)));
    }
    for (const s of labs) {
      const L = latest(s), tq = explainButton(s.name, true), fl = FLAG_OF(L?.[4]), lv = L ? `${L[5] || fmtNum(L[1])} ${s.unit}` : "";   // #163
      const base = "s_" + s.name.replace(/\W/g, "_");   // a lab's second unit: s_Hemoglobin_2 (#438)
      let id = base;
      for (let k = 2; ids.has(id); k++) id = base + "_" + k;
      ids.add(id);
      // the name's and the latest value's tips: the checkbox's too, shown when it has focus, and its description (#358).
      // Its name the lab's and its latest alone, "Hemoglobin, 14.4 g/dL": the row's "?" is in its label, and the words
      // of a link inside a label are in its name ("Hemoglobin What is this test? …, opens in a new tab 14.4 g/dL", #872)
      const nmTip = `${renamedTitle("lab", s.name)} · ${s.n} result${s.n === 1 ? "" : "s"}`, lvTip = L ? `Latest ${fmtD(L[0])}${ovAheadSaid(L.ts)}${ucOrig(s, L) ? " · reported " + ucOrig(s, L) : ""}` : "";
      box.append(el("label", {class: "srow" + (tq ? " has-tq" : ""), for: id},
        el("input", {type: "checkbox", id, "data-lab": s.name, checked: state.sel.has(s.name) || null, "aria-label": [nice(s.name), lv, fl?.word].filter(Boolean).join(", "),
          "aria-describedby": id + "_about", "data-tip": [nmTip, lvTip].filter(Boolean).join("\n"),
          onchange: ev => { ev.target.checked ? state.sel.add(s.name) : state.sel.delete(s.name);
            for (const c of wrap.querySelectorAll("input[data-lab]")) if (c.dataset.lab === s.name) c.checked = ev.target.checked;   // its other unit's row too (#438)
            renderCharts(); save(); $("#seriesSel b").textContent =`${state.sel.size} selected`; otherSays(); panelsSay(wrap); tvRefresh(); }}),
        el("span", {class: "nm", "data-tip": nmTip, text: nice(s.name)}), tq,
        // its mark as its chart's (ranges.js, #845: a ◆ was ▼); in the box's name and the row as it's read its word:
        // "20 U/L, Flagged", not "black diamond 20 U/L" (#866)
        el("span", {class: "lv" + (fl ? " abn" : ""), "data-tip": lvTip, "aria-hidden": fl ? "true" : null, text: fl ? `${fl.mark} ${lv}` : lv}),
        fl ? el("span", {class: "vh", text: `${lv}, ${fl.word}`}) : null,
        el("span", {id: id + "_about", hidden: "", text: [nmTip, lvTip].filter(Boolean).join(". ")})));
    }
  }
  otherSays(); panelsSay(wrap);
}
/* a panel's checkbox (#1696): "<panel>, all", ticked when every lab the list shows under it is charted, mixed (indeterminate,
   aria-checked mixed) when some are. Ticking it charts them all and clearing it clears them, the charts drawn once */
function panelAll(panel, labs, wrap) {
  const names = [...new Set(labs.map(s => s.name))];
  const a = el("input", {type: "checkbox", class: "grp-all", "aria-label": `${panel === LAB_OTHER ? "Other labs" : panel}, all`, onchange: ev => {
    for (const n of names) ev.target.checked ? state.sel.add(n) : state.sel.delete(n);
    for (const c of wrap.querySelectorAll("input[data-lab]")) if (names.includes(c.dataset.lab)) c.checked = ev.target.checked;   // (both units' rows)
    renderCharts(); save(); $("#seriesSel b").textContent = `${state.sel.size} selected`; otherSays(); panelsSay(wrap); tvRefresh(); }});
  a.names = names; return a;
}
function panelsSay(wrap = $("#seriesRows")) {
  for (const a of wrap.querySelectorAll("input.grp-all")) {
    const on = a.names.filter(n => state.sel.has(n)).length;
    a.checked = on > 0 && on === a.names.length; a.indeterminate = on > 0 && !a.checked;
    if (a.indeterminate) a.setAttribute("aria-checked", "mixed"); else a.removeAttribute("aria-checked");
  }
}
/* Other's count, with how many of its labs are charted, said on it while it's closed */
function otherSays() {
  const d = $("#seriesRows .grp-other"); if (!d) return;
  const n = d.querySelectorAll(".srow").length, on = d.querySelectorAll(".srow input:checked").length;
  d.querySelector(".grp-n").textContent = ` · ${n} lab${n === 1 ? "" : "s"}${on ? `, ${on} charted` : ""}`;
}
let hoverT = null;
function renderCharts() {
  const box = $("#charts"); box.replaceChildren();
  legendSync();   // the Legend's keys for what the charts draw (#250, #301)
  const sel = SERIES.filter(s => !s.watch && state.sel.has(s.name));
  if (!sel.length) { box.append(el("div", {class: "card empty", text: "Pick lab values in the list to chart them."})); return; }
  if (!sel.some(s => s.pts.some(p => p.ts >= state.from && p.ts <= state.to))) box.append(wayBack("results of the labs chosen"));   // #382
  // in the list's order, under its panels' names (#441)
  const groups = labGroups(byFrequency(sel));
  for (const {panel, labs} of groups) {
    if (groups.length > 1) box.append(el("h3", {class: "ov-panel lab-panel", text: panel}));   // at Key labs' size (#1299)
    for (const s of labs) box.append(chartCard(s, groups.length > 1 ? "h4" : "h3"));
  }
  const track = trackCard(); if (track) box.prepend(track);   // what happened in the period, over them, once (#294)
  if (box.querySelector("svg.ck")) labAxis(box);   // a chart drawn, not only tables: the stack's time axis under it
}
/* a lab chart's width in its own units: its card's, less the card's padding; the stack's axis takes the same (#293) */
const labW = card => { const cs = getComputedStyle(card); return Math.max(260, card.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)); };
/* the plot's left and right edges in a lab chart and the stack's axis, the same in both: a narrower gutter for the
   values on a phone (#615: the plot was three quarters of the card); wider with larger text (ckK, #622) */
const labLR = w => w < 480 ? [40 * ckK(), w - 8] : [52 * ckK(), w - 12];
/* the stack's axis's height (as tall as larger text makes it, ckK): the page's scroll padding at its foot (--foot-h,
   app.css), so what takes focus scrolls clear of it (#651, 2.4.11); not while it's hidden. Set as the axis is drawn,
   before what's given focus in the same frame is brought into view (#723: a chart charted from the drawer went under
   it), and again as it changes height */
const footH = f => { if (f.offsetHeight) { placeAt(document.documentElement, {"--foot-h": f.offsetHeight}); trackStick(); } };   // (the event track pinned where a chart fits beside it)
const footSeen = new ResizeObserver(es => { for (const {target: f} of es) if (!f.isConnected) footSeen.unobserve(f); else footH(f); });
/* the stack's one time axis (#293): the kit's (chartkit.js ckAxis), drawn once under the charts on their time scale,
   and kept in view at the foot of the window while they scroll, as the heatmap's is. In a box padded as a card is,
   so it's as wide as every chart and lines up with them */
function labAxis(box) {
  const svg = el("svg:svg", {class: "ck-axis", "aria-hidden": "true"}), foot = el("div", {class: "card ck-foot"}, svg);
  box.append(foot); footSeen.observe(foot);
  requestAnimationFrame(() => labAxisDraw(svg));
}
function labAxisDraw(svg = $("#charts .ck-axis")) {
  if (!svg?.isConnected) return;
  const w = labW(svg.parentElement), [L, R] = labLR(w), x = ckScale(state.from, state.to, L, R), tk = ckTimeTicks(state.from, state.to, x, w), h = ckAxisH(tk.rows), g = [];
  ckAxis(g, tk, L, R, .5, 15);
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("height", h); svg._geom = {L, R, B: .5, w};
  svg.replaceChildren(...g);
  if (svg._h !== h) { svg._h = h; footH(svg.parentElement); }   // (not again each frame of a drag)
}
/* a procedure's or an imaging's mark on the event track over the charts (#294), in its kind's colour and shape (util-app.js KIND_SHAPE,
   #301): a plus and a square, never a ● like a result or a ▲ or ▼, which on the same chart say above or below range
   (#250). The Legend draws the same. */
const evHead = (k, cx, cy) => shapeMark(KIND_SHAPE[k], cx, cy, 3.7, {class: "evhead", "data-k": k, fill: CAT_OF[k].color});
function legendTermsWire() {   // at the end of the caption on ranges: in the header's row it pushed the Legend to a second line at 1400 px
  const note = document.querySelector("#view-labs .labs-head .range-note");
  if (!note || note.querySelector(".ex-info")) return;
  const b = explainTermsButton("labs-legend");
  if (b) { b.dataset.place = "labs-legend"; b.classList.add("chart-only"); note.append(" ", b); }
}
function legendSync() { for (const k of document.querySelectorAll("#view-labs .chart-legend [data-legend]")) k.hidden = !LEGEND_HAS[k.dataset.legend]?.(); legendTermsWire(); }
{
  const legend = document.querySelector("#view-labs .chart-legend");
  const key = (k, words) => el("span", {class: "jlegend marks-key", "data-legend": k, hidden: true}, shapeKey(KIND_SHAPE[k], {fill: CAT_OF[k].color}), words);
  // after the markup's Hospital stay, before the keys journal.js, cycle.js and medlog.js add, which may be in first
  // (#1321: this script loads when Labs is first opened, or once the page is ready)
  legend?.querySelector(".stay-key")?.parentElement.after(key("procedure", "Procedure"), key("imaging", "Imaging"));
  legend?.querySelector(".abn-key")?.parentElement.after(el("span", {"data-legend": "flagged", hidden: true},
    el("b", {class: "abn-key", "aria-hidden": "true", text: "◆"}), "Flagged on its report"));
  // the header's Legend and ⓘ (#279, index.html): each opens under its button as a menu does (nav.js), words, not items
  if ($("#legendBtn")) menuWire({btn: $("#legendBtn"), list: $("#legendList"), text: true});   // (the ⓘ: util.js aboutWire, #280)
  legendTermsWire();
  if (!EXPLAIN && typeof explainLoad === "function") explainLoad().then(legendTermsWire);
}
/* under a lab's table: the source tags its results carry, each as shown, with the tag in the records and ✎ */
function tagLine(pts) {
  const tags = [...new Set(pts.map(p => p[6]).filter(t => t && t !== "Clinic"))];
  if (!tags.length) return null;
  return el("p", {class: "source tags"}, el("b", {text: tags.length > 1 ? "Source tags " : "Source tag "}),
    ...tags.flatMap((t, i) => [i ? "; " : null, el("span", {text: srcName(t)}),
      srcName(t) !== t ? el("span", {class: "muted", text: ` (${t})`}) : null, renameButton("tag", t)]));
}
function smooth7(pts, key = 1) {   // centered 7-day mean, by time
  const out = []; let a = 0, b = 0, sum = 0;
  for (let i = 0; i < pts.length; i++) {
    const t = pts[i].ts;
    while (b < pts.length && pts[b].ts <= t + 3.5 * DAY) { sum += pts[b][key]; b++; }
    while (pts[a].ts < t - 3.5 * DAY) { sum -= pts[a][key]; a++; }
    out.push(sum / (b - a));
  }
  return out;
}
function readText(s, p) {
  const u = s.unit;
  if (s.kind === "band") return [`${fmtNum(p[1])} ${u} avg`, p.lo != null ? `range ${fmtNum(p.lo)}–${fmtNum(p.hi)}` : ""];
  if (s.kind === "stack") { const pr = p.parts || {}; return [`${fmtNum(p[1])} h asleep`, ["deep", "rem", "light"].filter(k => pr[k]).map(k => `${k === "rem" ? "REM" : k} ${fmtNum(pr[k])} h`).join(" · ")]; }
  if (s.kind === "bars") return [`${Math.round(p[1]).toLocaleString("en-US")} ${u}`, ""];
  return [`${p[5] || fmtNum(p[1])} ${u}`, ucOrig(s, p) ? "Reported as " + ucOrig(s, p) : ""];   // #41: as reported, beside a converted value
}
/* under a chart's name, when its results' reference ranges differ (two labs, or a lab that changed its range): which
   ones, and that the band (or each table row) follows each result's own (#58) */
function rangeNote(s, pts, table) {
  const d = s.watch ? null : rangesDiffer(pts);
  const parts = d ? d.split(/((?:[<>≤≥] )?-?[\d.]+(?:–-?[\d.]+)?)/).map((t, i) => i % 2 ? el("span", {class: "nw", text: t}) : t) : [];   // a range isn't broken across lines
  return d ? el("p", {class: "rdiff"}, el("b", {text: RANGE_DIFFERS + ": "}), ...parts, ` ${s.unit}. `,
    table ? "Each row gives its own." : "The shaded band steps with each result's own range.") : null;
}
function chartCard(s, level = "h3") {   // level: its name's heading, under its panel's h3 an h4 (#1299)
  const card = el("div", {class: "chart card", "data-lab": s.name});   // the card (#353)
  card._s = s;   // (its series: a lab in two units is two cards, charts.js showSeries)
  const pts = s.pts.filter(p => p.ts >= state.from && p.ts <= state.to);
  const nAbn = pts.filter(p => p[4]).length;
  const read = el("span", {class: "read"});
  const showTable = tableShown(s.name);
  const hasStages = s.kind === "stack" && pts.some(p => p.parts && (p.parts.deep || p.parts.rem || p.parts.light));
  const legend = hasStages ? ckLegend([["var(--seq1)", "Deep"], ["var(--seq2)", "REM"], ["var(--seq3)", "Light"]], "span")
    : s.kind === "band" ? ckLegend([["var(--c-lab)", "Daily average", "line"], ["var(--c-lab)", "Low–high", "band"]], "span") : null;
  // its header in two lines, as an Overview card's (.ov-card-h, #1299): its name as a heading, its ✎ beside it (in it, the heading was read "Hemoglobin Rename Hemoglobin"), the readout,
  // Chart | Table and ✕ on the right; then a hint: its unit and counts, its name in the records when renamed (on the
  // screen, not in a tip only a mouse finds, #358; only for the user's rename, not Sanguity's name for it, #1335:
  // rename.js renamedOf) and What is this test?. The unit is said there only, not over the
  // plot's numbers too (#675). In a narrow card (#621, app.css) the readout and the name in the records (.rec-line) go
  // under the finding, out of the header's two lines; in this order for every width, so Tab follows the lines (#634):
  // those have nothing to focus
  const rec = !s.watch && renamedOf("lab", s.name) ? renamedTitle("lab", s.name) : null;
  const hint = el("span", {class: "hd-sub hint"}, el("span", {class: "unit"}, s.unit, rec ? el("span", {class: "rec", text: " · " + rec.replace(/^In/, "in")}) : null, `${s.uc ? ` (converted from ${s.uc.from})` : ""}${s.watch ? (s.key === "weight" ? " · scale + clinic visits" : s.panel.startsWith("Body") ? " · smart scale" : " · watch, daily") : ""} · ${pts.length} ${s.watch ? "day" : "result"}${pts.length === 1 ? "" : "s"}${nAbn ? ` · ${nAbn} ${flaggedWords(pts.map(p => p[4]))}` : ""}${pts.some(p => p.rs === "settings") ? " · " + RANGE_FROM_SETTINGS + " for results without one" : ""}`),
    explainButton(s.name), legend);   // "What is this test?" (#163, #1520, explain.js)
  const acts = [viewSeg(s.name, nice(s.name), renderCharts),   // Chart | Table (#60)
    el("button", {class: "btn quiet small", type: "button", "data-tip": `Remove ${nice(s.name)}`, "aria-label": `Remove ${nice(s.name)}`, onclick: () => {
      // focus to the next chart's ×, else to this lab's box in the list (or Other, closed, it's in), else to the
      // filter that hides it, not <body> (#462)
      const cs = [...$("#charts").querySelectorAll(".chart")], next = cs.slice(cs.indexOf(card) + 1).find(c => c.dataset.lab !== s.name)?.dataset.lab;
      state.sel.delete(s.name); renderLabs();
      const box = [...$("#seriesRows").querySelectorAll("input[data-lab]")].find(c => c.dataset.lab === s.name);
      ([...$("#charts").querySelectorAll(".chart")].find(c => c.dataset.lab === next)?.querySelector(".hd > [aria-label^=Remove]") || [box, box?.closest("details")?.querySelector("summary"), $("#labQ"), $("#labsPick")].find(x => x?.checkVisibility()))?.focus(); }}, icon("x"))];   // (on a phone, the list folded: Choose labs, #615)
  card.append(el("div", {class: "hd"}, el("div", {class: "lab-name"}, el(level, {}, s.watch ? el("span", {class: "name", text: nice(s.name)}) : labOpener(s, "name")), s.watch ? null : renameButton("lab", s.name)),
    read, ...acts, hint, rangeNote(s, pts, showTable), rec ? el("span", {class: "rec-line", text: rec}) : null));
  // what its results in the period say, as the featured trend says it for the same lab and period (lab-ledger.js
  // labFinding, #1299): its latest is the latest up to the period's end, and up to today (labFound)
  const shown = pts.filter(p => Number.isFinite(p[1]));
  if (!s.watch && shown.length) card.append(el("p", {class: "ov-feat-find chart-find", text: labFound(s, shown)}));
  { const v = vitalLink(s); if (v) card.append(v); }   // a vital's readings at home, on Body and activity (#180, health.js)
  if (showTable) {
    card.append(scrollBox({class: "tablewrap", "aria-label": `${nice(s.name)}, as a table`}, el("table", {class: "data"}, el("thead", {}, el("tr", {}, ["Date", "Value", s.watch ? "Detail" : "Ref range"].map(h => el("th", {scope: "col", text: h})), el("th", {scope: "col"}, el("span", {class: "vh", text: "Flag"})))),
      el("tbody", {}, [...pts].reverse().map(p => { const [a, b] = readText(s, p); return el("tr", {}, el("td", {text: s.watch ? fmtD(p.ts) : fmtDT(p.ts)}), el("td", {class: p[4] ? "abn" : "", text: a + (!s.watch && b ? ` (reported ${ucOrig(s, p)})` : "")}),
        el("td", {text: (s.watch ? b : refWords(p) || "") + (p[6] ? ` · ${p[6] === "Clinic" ? "clinic visit" + (p.org ? " (" + p.org + ")" : "") : srcName(p[6])}` : "") + (p.same ? " · same result from " + p.same.length + " more source" + (p.same.length > 1 ? "s" : "") : "") + alsoWords(p)}), el("td", {class: p[4] ? "abn" : ""}, ...flagNodes(p[4]))); })))));   // the mark and the word, not colour alone (#60)
    const src = seriesSource(s); if (src) card.append(src);
    { const t = tagLine(pts); if (t) card.append(t); }   // its results' source tags, renamed here (#38)
    return card;
  }
  const svg = chartSvg(labSays(s, pts), {class: "pz ck"});   // named as it's drawn (#652)
  svg._s = s; svg._read = read;
  card.append(svg);
  requestAnimationFrame(() => drawChart(svg, s, pts, read));
  return card;
}
/* the finding over a lab's chart, of its results with a number in the period (shown): from those up to today, how many
   are dated ahead said after it; with all of them ahead, that, and the
   test's latest result in words up to today where there is one, with its report's flag (#2033) */
function labFound(s, shown) {
  const pts = ovUpToday(shown), last = pts.at(-1).ts, n = shown.length - pts.length;
  if (ovAheadSaid(last)) {
    const to = Math.min(state.to, ovTodayEnd() - 1), w = ovWords().get(testOf(s)), said = w && w.ts <= to && !(ovNewest().get(testOf(s))?.pts.at(-1).ts > w.ts) ? w : null;   // (not where another unit's number is later)
    return `${nice(s.name)}: ${nResults(pts.length)}${said ? " given in numbers" : ""} in this period, ${pts.length > 1 ? "all " : ""}dated ahead of today`
      + (said ? `; its latest result, on ${fmtD(said.ts)}, is given in words: “${said.p[1]}”${said.p.flag ? ", " + flagWord(said.p.flag) : ""}.` : ".");
  }
  return labFinding({...s, pts: s.pts.filter(p => p.ts <= last && Number.isFinite(p[1]))}, pts, Math.min(state.to, ovTodayEnd())) + "." + (n ? ` ${nResults(n)} ${n === 1 ? "is" : "are"} dated ahead of today.` : "");
}
/* a lab chart's words, its name (chartKeys): its results in the period from first to latest (both of two at that time,
   #904), how many outside their range, the ranges where they differ, and the milestones */
function labSays(s, pts) {
  const unit = s.watch ? (s.kind === "stack" ? "night" : "day") : "result", nAbn = pts.filter(p => p[4]).length, last = ckLast(ovUpToday(pts)), ms = msSay(state.from, state.to);
  const latest = last.length > 1 ? ckEach(last, q => ckOne(q, readText(s, q)[0])).replace(/[▲▼◆]\s*/g, "") : last.length ? readText(s, last[0])[0] : "";
  return `${nice(s.name)}: ${pts.length} ${unit}${pts.length === 1 ? "" : "s"}${pts.length ? ` from ${fmtD(pts[0].ts)} to ${fmtD(pts.at(-1).ts)}, latest ${latest}${ovAheadSaid(last[0].ts)}` : " in this period"}`
    + `${nAbn ? `, ${nAbn} ${flaggedWords(pts.map(p => p[4]))}` : ""}${rangesDiffer(pts) ? `. ${RANGE_DIFFERS}: ${rangesDiffer(pts)} ${s.unit}` : ""}. Left and right arrow keys step through them.${ms ? " " + ms : ""}`;
}
function drawChart(svg, s, pts, read, live) {   // live: a frame of a drag, at the width it had (#292)
  if (!svg.isConnected) return;
  // one chart of the stack (#293): 200–220 px tall (and the first, the milestones' names over that), and no time axis
  // of its own: the stack's one is under it (labAxis), each chart on the same time scale (the kit's, chartkit.js).
  // Events are on the track over the stack (#294). Milestones as on the Overview's featured trend (#1299): a dashed line at each, named
  // with flags (ckFlagNames) over the first chart only, since the track names them already and stays over the charts
  // as they scroll; the plot moves down by the names' rows there
  const w = live && svg._geom ? svg._geom.w : labW(svg.parentElement), [L, R] = labLR(w), x = ckScale(state.from, state.to, L, R);
  const k = ckK(), ms = MILESTONES.map(m => [dayTs(m.date), m.label]).filter(([t]) => t >= state.from && t <= state.to), g = [];
  const T0 = ms.length && svg === chartsBox.querySelector(".chart svg.ck") ? ckFlagNames(g, ms.map(([t, n]) => ({x: x(t), text: n, title: `${n} · ${fmtD(t)}`})), L, R, 2 * k) + 4 * k : 0;
  const T = T0 + 8 * k, B = T + 198, h = B + 6 * k;   // (no unit over the numbers: the header says it, #675)
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("height", h); svg._geom = {L, R, T, B, w, T0};
  const smoothOn = state.smooth && s.watch && pts.length > 3;
  const vals = pts.map(p => p[1]).concat(s.kind === "band" ? pts.flatMap(p => [p.lo, p.hi]).filter(v => v != null) : []);
  // the reference band: each result's own range, as steps when they differ (#58, ranges.js), never one range for all
  const steps = s.watch ? [] : rangeSteps(pts, state.from, state.to);
  const lows = steps.map(st => st.lo).filter(v => v != null), highs = steps.map(st => st.hi).filter(v => v != null);
  const refLo = lows.length ? Math.min(...lows) : null, refHi = highs.length ? Math.max(...highs) : null;
  let lo, hi;
  if (s.kind === "stack" || s.kind === "bars") { lo = 0; hi = Math.max(1, ...vals) * 1.08; }
  else {
    lo = Math.min(...vals, ...(refLo != null ? [refLo] : []), ...(refHi != null && !vals.length ? [refHi] : []));
    hi = Math.max(...vals, ...(refHi != null ? [refHi] : []), ...(refLo != null && !vals.length ? [refLo] : []));
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    if (lo === hi) { lo -= Math.abs(lo) * .1 || 1; hi += Math.abs(hi) * .1 || 1; }
    const pad = (hi - lo) * .08; lo -= pad; hi += pad; if (lo < 0 && Math.min(...vals) >= 0) lo = Math.max(lo, 0 - pad * .5);
  }
  const y = ckScale(lo, hi, B, T);
  for (const st of STAYS) { if (st.te < state.from || st.ts > state.to) continue; const a = Math.max(L, x(st.ts)), b = Math.min(R, x(st.te)); g.push(el("svg:rect", {class: "stayband", x: a, y: T, width: Math.max(2, b - a), height: B - T})); }
  ckGrid(g, y, niceTicks(lo, hi, 5), L, R, v => s.kind === "bars" && v >= 1000 ? ckNum(v / 1000) + "k" : ckNum(v));   // "137.5", not "138" (#654)
  ckBand(g, steps, x, y, L, R, T, B);
  // each step's numbers as printed, with its source, the end's at the right (#293, #752)
  ckBandLabels(g, steps, x, y, L, R, T, B, pts.map(p => [x(p.ts), y(p[1])]));
  // a dashed line at each milestone, from its flag where it's named (#1299), and in the chart's words (labSays);
  // procedures and imaging, the medications and the rest are on the track only
  for (const [t] of ms) g.push(el("svg:line", {class: "msmark", x1: x(t), x2: x(t), y1: T0 ? T0 - 2 * k : T, y2: B}));
  ckFoot(g, L, R, B);
  const dayW = Math.max(1, x(state.from + DAY) - x(state.from));
  const barW = Math.max(1, Math.min(14, dayW * .72));
  // a line through [x, y]s, and bars and bands, decimated to what each pixel shows (chartkit.js ckDecimate, #292)
  const line = (arr, cls, extra = {}) => arr.length > 1 ? el("svg:path", {class: cls, d: ckDecimate(arr, q => q[0], 1, {ends: true}).map(([px, py], i) => (i ? "L" : "M") + px.toFixed(1) + "," + py.toFixed(1)).join(""), ...extra}) : null;
  const tallest = () => ckDecimate(pts, p => x(p.ts), 1, {lo: null});
  if (s.kind === "bars") {
    for (const p of tallest()) { const top = y(p[1]); g.push(el("svg:rect", {x: x(p.ts) - barW / 2, y: top, width: barW, height: Math.max(0, B - top), rx: Math.min(2, barW / 2), fill: "var(--c-lab)", "fill-opacity": smoothOn ? .45 : .85})); }
    if (smoothOn) g.push(line(smooth7(pts).map((v, i) => [x(pts[i].ts), y(v)]), "line", {stroke: SERIES2}));
  } else if (s.kind === "stack") {
    for (const p of tallest()) {
      const pr = p.parts || {}, cx = x(p.ts) - barW / 2; let acc = 0;
      const segs = pr.deep || pr.rem || pr.light ? [["deep", "--seq1"], ["rem", "--seq2"], ["light", "--seq3"]] : [];
      for (const [k, c] of segs) { const v = pr[k] || 0; if (!v) continue; const y1 = y(acc + v), y0 = y(acc); g.push(el("svg:rect", {x: cx, y: y1, width: barW, height: Math.max(0, y0 - y1 - (acc + v < p[1] - .01 ? 1 : 0)), fill: `var(${c})`, "fill-opacity": smoothOn ? .55 : 1})); acc += v; }
      if (!segs.length) g.push(el("svg:rect", {x: cx, y: y(p[1]), width: barW, height: Math.max(0, B - y(p[1])), fill: "var(--seq2)", "fill-opacity": smoothOn ? .55 : 1}));
    }
    if (smoothOn) g.push(line(smooth7(pts).map((v, i) => [x(pts[i].ts), y(v)]), "line", {stroke: SERIES2}));
  } else if (s.kind === "band") {
    const bp = pts.filter(p => p.lo != null && p.hi != null);
    if (bp.length > 1) {
      const loS = smoothOn ? smooth7(bp.map(p => Object.assign([p.ts, p.lo], {ts: p.ts}))) : bp.map(p => p.lo);
      const hiS = smoothOn ? smooth7(bp.map(p => Object.assign([p.ts, p.hi], {ts: p.ts}))) : bp.map(p => p.hi);
      const edges = ckDecimate(bp.map((p, i) => [x(p.ts), loS[i], hiS[i]]), q => q[0], 1, {lo: q => q[1], hi: q => q[2], ends: true});
      const top = edges.map(q => `${q[0].toFixed(1)},${y(q[2]).toFixed(1)}`), bot = edges.map(q => `${q[0].toFixed(1)},${y(q[1]).toFixed(1)}`).reverse();
      g.push(el("svg:path", {d: "M" + top.join("L") + "L" + bot.join("L") + "Z", fill: "var(--c-lab)", "fill-opacity": .16}));
    }
    const avg = smoothOn ? smooth7(pts) : pts.map(p => p[1]);
    g.push(line(avg.map((v, i) => [x(pts[i].ts), y(v)]), "line"));
  } else {
    if (smoothOn) { g.push(line(pts.map(p => [x(p.ts), y(p[1])]), "line", {"stroke-opacity": .3})); g.push(line(smooth7(pts).map((v, i) => [x(pts[i].ts), y(v)]), "line")); }
    else if (pts.length > 1) g.push(line(pts.map(p => [x(p.ts), y(p[1])]), "line"));
    const dense = pts.length > 120 || s.watch;
    for (const p of ckOnTop(pts)) if (!dense || p[4]) g.push(p[4] ? abnMark(x(p.ts), y(p[1]), p[4]) : el("svg:circle", {class: "pt", cx: x(p.ts), cy: y(p[1]), r: 3}));   // ▲ above, ▼ below its range (#60), never under a dot (#825)
  }
  if (!pts.length) g.push(el("svg:text", {x: (L + R) / 2, y: (T + B) / 2, "text-anchor": "middle", text: "No values in this period"}));
  const cross = ckCross(T, B);
  const dot = ckRing(5.5);
  const hit = el("svg:rect", {x: L, y: T - 12, width: R - L, height: B - T + 12, fill: "transparent"});
  g.push(cross, dot, hit);
  svg.replaceChildren(...g.filter(Boolean));
  const when = p => s.watch ? fmtD(p.ts) : fmtDT(p.ts);
  // the readout: the latest time's (last: both of two at that time, "Latest: 2 results: …", #904), or every result at
  // the time hovered (#848: "2 results: 5.6 mmol/L ▲ High (3.5–5.3); 5.0 mmol/L (3.5–5.1)", each told apart by its
  // range, chartkit.js ckEach). As big whatever it says (ckReadAt, #865, #894): laid out for the longest the lab's
  // results would say, latest or hovered, in any period, so the plot moves neither under the pointer nor while the
  // period's dragged (its room kept through a drag's frames)
  const each = at => " " + at.map(q => ckOne(q, readText(s, q)[0])).join("; ");
  const says = (at, last) => {
    if (!at) return !last?.length ? [] : last.length > 1 ? ["Latest: ", el("b", {text: `${last.length} results:`}), each(last), ` · ${fmtD(last[0].ts)}${ovAheadSaid(last[0].ts)}`]
      : ["Latest ", el("b", {text: readText(s, last[0])[0].replace(` ${s.unit}`, "")}), ` · ${fmtD(last[0].ts)}${ovAheadSaid(last[0].ts)}`];
    const p = at[0];
    if (at.length > 1) return [el("b", {text: `${at.length} results:`}), each(at), ` · ${when(p)}`];
    return [el("b", {text: readText(s, p)[0]}), p[4] ? el("span", {style: {color: "var(--crit)", fontWeight: "var(--fw-semibold)"}, text: " " + flagWord(p[4])}) : "", ` · ${when(p)}`];
  };
  if (!live || !read._say) read._say = ckReadAt(read, s.pts, says);
  const lastAt = ckLast(ovUpToday(pts)), setRead = at => read._say(says(at, lastAt));
  setRead(null);
  // every result at the time nearest t (within 3% of the period), the flagged one ringed: -> them, or null
  svg._hover = t => {
    const at = t == null ? [] : ckNearest(pts, t, Math.max((state.to - state.from) * 0.03, s.watch ? DAY * .6 : 0));
    if (!at.length) { ckCrossAt(cross, null); dot.setAttribute("visibility", "hidden"); setRead(null); return null; }
    const best = at[0];
    ckCrossAt(cross, x(best.ts));
    dot.setAttribute("cx", x(best.ts)); dot.setAttribute("cy", y(best[1])); dot.setAttribute("visibility", "visible");
    setRead(at); return at;
  };
  // what hovering at time t shows: every chart's crosshair and readout at that date (ckSync), this one's tooltip
  // pinned at the top of its crosshair (ckTip); the keyboard too (#60). Two results at that time: each on a line, its
  // flag and range with it, and their sources (#848)
  const showAt = (t, px) => {
    const at = ckSync(svg, t), mine = at?.[0];
    const nodes = [];
    if (at) {
      const [a, b] = readText(s, mine), one = at.length < 2, from = [...new Set(at.map(p => pointSources(s, p)).filter(Boolean))].join("; ");
      nodes.push(el("div", {class: "v", text: one ? a : `${at.length} results`}), el("div", {class: "s"}, el("span", {class: "k", style: {background: "var(--c-lab)"}}), nice(s.name), !s.watch && renamedOf("lab", s.name) ? el("span", {class: "muted", text: ` · ${s.name}`}) : null), one && b ? el("div", {class: "s", text: b}) : null,
        ...(one ? [] : at.map(p => el("div", {class: "s" + (p[4] ? " abn" : ""), text: ckOne(p, readText(s, p)[0])}))),
        el("div", {class: "s", text: when(mine) + (one && (mine[2] != null || mine[3] != null) ? " · " + refText(mine) : "")}),
        one && mine[6] ? el("div", {class: "s", text: "Source: " + srcName(mine[6]) + (srcName(mine[6]) !== mine[6] ? ` (${mine[6]})` : "")}) : null,
        !s.watch && from ? el("div", {class: "s", text: "From " + from}) : null,
        one && mine[4] ? el("div", {class: "s", style: {color: "var(--crit)"}, text: flagPast(mine[4])}) : null);
    }
    ckTip(svg, mine ? x(mine.ts) : px, nodes);
    return tipWords(nodes);
  };
  hit.addEventListener("pointermove", ev => {
    const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * (w / r.width);
    showAt(x.inv(px), px);
  });
  // the keyboard (#60): ← and → step through the results shown, with the same readout and tooltip as hovering
  chartKeys(svg, labSays(s, pts), () => pts.map(p => p.ts),
    t => showAt(t, x(t)), () => { ckSync(svg, null); hideTip(); });
  hit.addEventListener("pointerleave", () => { if (!chartsBox.classList.contains("dragging")) { ckSync(svg, null); hideTip(); } });
}
