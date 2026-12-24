/* Sanguity · Costs tab: claims and out-of-pocket costs (typed in, uploaded, or a claim's share; #55, #1163).
   Plain script, loaded in order by index.html; all files share one global scope. */
"use strict";
/* ---------------------------------------------------------------- costs */
// (#1673, claim appeals 2) Claims' Which claims: what each choice sets (Denied as Denied only was); costState.appealed
// "yes" only the claims with an appeal, "no" only those without
const COST_SHOW = {"": {deniedOnly: false, appealed: ""}, denied: {deniedOnly: true, appealed: ""},
  appealed: {deniedOnly: false, appealed: "yes"}, unappealed: {deniedOnly: true, appealed: "no"}};
const COST_SHOW_SAID = {"": "All claims", denied: "Denied", appealed: "Appealed", unappealed: "Denied, not appealed"};
const costShowOf = () => Object.keys(COST_SHOW).find(k => COST_SHOW[k].deniedOnly === !!costState.deniedOnly && COST_SHOW[k].appealed === (costState.appealed || "")) ?? "";
/* a list's first rows (#1304): the claims and every amount paid or owed start at 25, Show all N raising the limit */
const COST_FIRST = 25;
const COST_VIEWS = [["summary", "Summary"], ["claims", "Claims"], ["paid", "Payments and bills"]];

/* "1 claim", "2 claims"; kind: a word before it ("pharmacy ") */
const claimsWord = (n, kind = "") => `${n} ${kind}claim${String(n) === "1" ? "" : "s"}`;
/* a summary tile (#260): the one tile component (app.css), its label, its figure and a line under it, a date in it
   kept on one line (#330); a figure to read, not a button. pts: its months as a sparkline under it, as the Overview's
   Readings tiles have (#1302: chartkit.js ckSpark, a grey line and the latest month's dot in --measure, the colour of
   your share in the claims' chart); three months or more, else none, so a tile with nothing to draw has no empty svg */
const statTile = (label, value, sub, id, pts = null) => el("div", {class: "tile", id: id || null},
  el("span", {class: "lbl", text: label}), el("span", {class: "val", text: value}), sub ? el("span", {class: "delta"}, keepDates(sub)) : null,
  pts && pts.length > 2 ? ckSpark(pts, {band: false, color: "var(--measure)"}) : null);
/* a tile's months (#1302): "YYYY-MM" keys from a to b, each month's rows' val summed, a point each mid-month (as the
   Overview's insurance card draws your share); a month with nothing in it a 0, so the line doesn't skip it */
const monthAdd = (k, n) => { const d = zdate(dayTs(k + "-15")); d.setMonth(d.getMonth() + n); return d.iso().slice(0, 7); };
function costMonths(rows, a, b, val) {
  const m = new Map();
  for (let k = a; k <= b; k = monthAdd(k, 1)) m.set(k, 0);
  for (const r of rows) { const k = (r.d || "").slice(0, 7); if (m.has(k)) m.set(k, m.get(k) + (val(r) || 0)); }
  return [...m].map(([k, v]) => { const ts = dayTs(k + "-15"); return Object.assign([ts, v], {ts}); });
}
/* a tile's change from the year before (#1302), worded as the Readings tiles' ("↑ $120 vs 2025", util-app.js chgWords):
   arithmetic only. back: the rows of that kind on file reach back to the earlier span's first month, so a change can
   be worked out; else null, and the tile keeps its own line */
/* the bills lined up with a claim, by their date of service: what they ask beyond that claim's share (or what was paid of
   it), which Not yet paid leaves out, counting the claim's share; so it's said beside it. Not one that is the full charge
   (costplan.py lined_up: charge), nor the shares of other claims it may be for too (others), counted already */
const billsBeyond = has => ((DATA.oop || {}).bills || []).filter(b => b.claim != null && !b.charge && b.service && has(b.service))
  .reduce((a, b) => a + Math.max(0, b.amount - Math.max(b.owe || 0, b.paid || 0) - (b.others || 0)), 0);
/* the claims of those days with several payments matched as parts that add up: how many payments, said beside Not yet paid */
const partsIn = has => { const auto = new Set(((DATA.oop || {}).payments || []).filter(p => p.match === "auto").map(p => p.i)), day = new Map((DATA.costs || []).map(c => [c.id, c.d]));
  return ((DATA.oop || {}).claims || []).filter(s => has(day.get(s.id) || "")).reduce((a, s) => (n => a + (n > 1 ? n : 0))((s.by || []).filter(i => auto.has(i)).length), 0); };
/* of what's tagged HSA or FSA in those days, the claim shares no payment is matched to: "; $90 of it not yet paid", or "" */
const tagUnpaid = (tag, has) => { const day = new Map((DATA.costs || []).map(c => [c.id, c.d]));
  const v = ((DATA.oop || {}).claims || []).filter(s => s.hsa === tag && has(day.get(s.id) || "")).reduce((a, s) => a + (s.counted || 0), 0);
  return v >= 0.5 ? `; ${usd(v)} of it not yet paid` : ""; };
/* the end of the Summary's and Payments and bills' headline: what isn't yet paid, then those bills */
const unpaidWords = (owed, beyond) => (owed >= 0.5 ? `; ${usd(owed)} is not yet paid` : beyond >= 0.5 ? "" : "; nothing is recorded as not yet paid")
  + (beyond >= 0.5 ? `${owed >= 0.5 ? ", and" : ";"} bills ask ${usd(beyond)} more than their claims' shares` : "") + ".";
/* its start: what was paid for care, or, more paid back than paid, by how much; any: whether a payment for care is recorded */
const paidWords = (paid, any) => (say => paid <= -0.005 ? `Refunds came to ${say} more than what you paid for care`
  : any || paid >= 0.005 ? `You paid ${say} for care` : "No payment for care is recorded")((v => (v >= 0.005 && v < 1 ? usd2 : usd)(v))(Math.abs(paid)));
/* what a person's linked payments have paid of a claim's share still counted in part (oop.py: owe, less what's counted and
   what a reversal took back), else 0; partPaid: whether any share of those days is */
const sharePaid = s => s.counted >= 0.005 ? Math.max(0, s.owe - s.counted - (s.back ?? s.owe - s.counted)) : 0;
const partPaid = has => { const day = new Map((DATA.costs || []).map(c => [c.id, c.d])); return ((DATA.oop || {}).claims || []).some(s => sharePaid(s) >= 0.005 && has(day.get(s.id) || "")); };
const unpaidSub = (beyond, parts, some = false) => "claim shares and bills with no payment recorded" + (some ? ", and what's left of shares paid in part" : "") + (parts ? `; ${parts} payments matched as parts` : "") + (beyond >= 0.5 ? `; not the ${usd(beyond)} that bills ask beyond their claims' shares` : "");
const costChg = (cur, prev, vs) => `${chgWords(cur - prev, usd(Math.abs(cur - prev)))} vs ${vs}`;
const reachesBack = (rows, day) => rows.some(r => r.d && r.d.slice(0, 7) <= day.slice(0, 7));
const sumIn = (rows, a, b, val) => rows.reduce((t, r) => t + (r.d >= a && r.d <= b ? val(r) || 0 : 0), 0);
/* payments for care, as out of pocket counts them (oopOf): never premiums, a payment that arrived twice once */
const carePays = () => oopRows().filter(r => r.type === "pay" && r.counted && !r.premium);
/* a view's figures (#278): three to read first, the rest (and after them, more) under More figures, open or shut as
   last left; in a card, so the tiles are tinted, not bordered like the tiles that open something (#442); top: what
   comes first in it, the card's head (What you paid's, so the h4 in its More figures follows its h3: #448, #1301). The three
   in one row, or one under another where a third is too narrow (.stats.three, app.css) */
function costFigures(box, head, rest, more, top = []) {
  const card = el("div", {class: "card ov-card cost-figs"}, ...top, threeFigures(head));
  if (rest.length || more) card.append(el("details", {class: "more cost-more", open: costState.more || null, ontoggle: e => { costState.more = e.target.open; }},
    el("summary", {text: "More figures"}), rest.length ? el("div", {class: "stats"}, ...rest) : null, more));
  box.append(card);
}
/* the three figures' grid (#448): in a row where a third is wide enough (.stats.three, app.css) and each figure fits
   its tile, else one under another (.one, #456: "1 002 666 $US" in a French browser is wider than a third of a narrow
   column). Measured as its width changes and once the fonts are in */
/* what a fit was measured at: the grid's width and the root's text size (#1692: a browser's text-size change leaves the
   width as it was, as presetsFit in core.js keys on) */
const figKey = g => Math.round(g.getBoundingClientRect().width) + "," + getComputedStyle(document.documentElement).fontSize;
const threeFit = g => {
  g.sgW = figKey(g);
  g.classList.remove("one");
  if (g.clientWidth && [...g.children].some(t => t.scrollWidth > t.clientWidth + 1)) g.classList.add("one");
};
const threeSeen = new ResizeObserver(es => { for (const e of es) {
  const g = e.target;
  if (!g.isConnected) threeSeen.unobserve(g);
  else if (figKey(g) !== g.sgW) threeFit(g);   // not again for its own height, which the fit changes
} });
document.fonts?.ready.then(() => document.querySelectorAll(".stats.three").forEach(threeFit));
new ResizeObserver(() => document.querySelectorAll(".stats.three, .stats.four").forEach(g => {   // the root's height follows its text size
  if (figKey(g) !== g.sgW) (g.classList.contains("four") ? fourFit : threeFit)(g);
})).observe(document.documentElement);
function threeFigures(tiles) { const g = el("div", {class: "stats three"}, ...tiles); threeSeen.observe(g); return g; }
/* the claims' table, a claim per stacked row (.fold, app.css) where it's wider than its box (#465): measured, as the
   figures are, not at a fixed width (in French figures it needs 700–723 px, in English 660). A table wider than its
   box is at its narrowest, so that's the width it needs, kept as the box changes. Measured as soon as it's in the page
   (renderCosts), so it's stacked in the frame it's drawn, before anything scrolls to or focuses a claim in it (#467),
   and again as its box changes. Once the fonts are in, one not stacked is measured again (a stacked one isn't drawn
   as a table to measure it: that moved the page, #329) */
const claimsFit = w => {
  const t = w.firstElementChild, bw = w.getBoundingClientRect().width;
  if (!bw) return;   // not shown (another tab): measured when it is
  if (!t.sgNeed) { t.classList.remove("fold"); const tw = t.getBoundingClientRect().width; if (tw > bw) t.sgNeed = tw; }
  t.classList.toggle("fold", bw < t.sgNeed);
};
const claimsSeen = new ResizeObserver(es => { for (const e of es) {
  const w = e.target, bw = Math.round(e.contentRect.width);
  if (!w.isConnected) claimsSeen.unobserve(w);
  else if (w.sgW !== bw) { w.sgW = bw; claimsFit(w); }   // not again for its own height, which the fold changes
} });
document.fonts?.ready.then(() => document.querySelectorAll("table.claims:not(.fold)").forEach(t => { t.sgNeed = 0; claimsFit(t.parentElement); }));
function claimsFold(w) { claimsSeen.observe(w); return w; }
/* the claims' three figures, in this order (#278, #442): your share, what insurance paid and what was billed. The
   Overview's insurance card (overview.js, #1279) says them in the same order, as a figure and two rows */
function claimFigures(rows) {
  const billed = sumOf(rows, "billed"), paid = sumOf(rows, "paid"), owe = sumOf(rows, "owe");
  // each a sparkline of its months (#1302): the period's, from its first month (or the first claim's, if later) to its
  // last (to today at the latest; with All, the latest claim's), so the line covers the claims the figure sums. In the line under it
  // the change from a span as long before it, where the claims on file reach back to that span's start: a year, the
  // year before (to the same point in it where this year is still going); 1y, 2y, 5y and any span over a year, as long
  // a span right before it; a shorter one (6m, 90d, 30d, since a milestone, custom dates), the same dates a year
  // before; with All, none
  const all = DATA.costs || [], p = state.preset, today = isoDay(Date.now());
  let spark = () => null, chg = () => null;
  if (rows.length) {
    const last = rows.reduce((a, r) => r.d > a ? r.d : a, rows[0].d), first = rows.reduce((a, r) => r.d < a ? r.d : a, rows[0].d);
    const b = (p === "all" ? last : [isoDay(state.to), today].sort()[0]).slice(0, 7);
    const begin = all.reduce((a, r) => r.d && r.d < a ? r.d : a, first);   // not the months before the claims on file begin
    const a = [b, (p === "all" ? first : [begin, isoDay(state.from)].sort()[1]).slice(0, 7)].sort()[0];
    spark = k => costMonths(rows, a, b, r => r[k]);
  }
  let pa = null, pb = null, vs = "";
  if (isYearKey(p)) {
    const going = `${p}-12-31` > today;
    [pa, pb, vs] = [`${p - 1}-01-01`, going ? `${p - 1}` + today.slice(4) : `${p - 1}-12-31`, (going ? "the same point in " : "") + (p - 1)];
  } else if (p !== "all") {
    const span = state.to - state.from, yrs = {"1y": "the year before", "2y": "the 2 years before", "5y": "the 5 years before"}[p];
    const long = !!yrs || span > 366 * DAY;   // a year or more: the span right before it, so the two don't overlap
    [pa, pb] = long ? [isoDay(state.from - span), isoDay(state.from - DAY)] : [isoDay(state.from - 365 * DAY), isoDay(state.to - 365 * DAY)];
    vs = yrs || (long ? "the same length of time before" : PRESET_TEXT[p] ? PRESET_TEXT[p].replace("the last", "the same") + " a year before" : "the same dates a year before");
  }
  if (pa && reachesBack(all, pa)) chg = (k, v) => costChg(v, sumIn(all, pa, pb, r => r[k]), vs);
  return [statTile("Your share", usd(owe), chg("owe", owe) || "per the insurers, before your payments", null, spark("owe")),
    statTile("Paid by insurance", usd(paid), chg("paid", paid) || (billed ? `${Math.round(paid / billed * 100)}% of billed` : ""), null, spark("paid")),
    statTile("Billed by providers", usd(billed), chg("billed", billed) || "list prices, before insurance", null, spark("billed"))];
}
function costRows() { return inPeriod(DATA.costs || []); }
/* a view's two columns where there's room (#1304, .cost-grid, app.css), as the Overview's (.ov-grid): main, what the
   view is about (its figures, its chart, its list); side, the cards beside it (on Claims the breakdowns, on Payments
   the bills and the tax-year report). foot: what goes under main, after side in the page's order, so one column (under
   1100 px, docked, a phone) keeps the order the view had: on Claims and Payments the long list last. With nothing
   beside, no grid: main the page's width */
function costGrid(box, main, side, foot = []) {
  main = present(main); side = present(side); foot = present(foot);
  if (!side.length) { box.append(...main, ...foot); return; }
  box.append(el("div", {class: "cost-grid"}, el("div", {class: "cost-main"}, ...main), el("div", {class: "cost-side"}, ...side),
    foot.length ? el("div", {class: "cost-main cost-foot"}, ...foot) : null));
}
/* Show all N under a list started short (#1304): the rest drawn, focus on the first row added (#443) */
const showAll = (n, onclick) => el("button", {class: "btn mt-2 cost-all", type: "button", text: `Show all ${n.toLocaleString("en-US")}`, onclick});
/* a card's head in the Overview's style (#1301, overview.js .ov-card-h): its h3, and its controls at the row's end
   (wrapped under it where there's no room). attrs the h3's own: tabindex -1 where focus is put on it (the command
   palette's costJump, a picked type of care). Under it one line of hint at most, the rest behind its ⓘ */
const costHead = (title, attrs, ...ctl) => (c => el("div", {class: "ov-card-h"}, el("h3", {...attrs, text: title}),
  c.length ? el("div", {class: "cost-hd-ctl"}, ...c) : null))(present(...ctl));
/* each view's headline sentence in the page header (#1301, app.js tabHead), as the Overview's (ovHeadline): what the
   view found, from the figures it shows and in their words, the period under it. Arithmetic only, nothing judged, no
   provider or insurer named. Nothing to say (no year summed, nothing paid or owed): the tab's name */
function costHero(view) {
  const per = capFirst(periodLabel((DATA.costs || []).length ? "all claims on file" : "everything on file"));
  if (view === "summary") {
    const [, y] = summaryYears();
    if (!y) return tabHead();
    const when = y.plan != null ? `in the plan year from ${fmtD(dayTs(y.start))}` : yearWhole(y) ? `in ${y.start.slice(0, 4)}` : `from ${yearSpans(y)}`;
    return tabHead(`${paidWords(y.paid, carePays().some(r => inYear(y, r.d || "")))} ${when}`
      + unpaidWords(y.notPaid, billsBeyond(d => inYear(y, d))));
  }
  if (view === "claims") {
    const rows = costRows(), billed = sumOf(rows, "billed"), paid = sumOf(rows, "paid"), owe = sumOf(rows, "owe");
    if (!rows.length) return tabHead("No claims in this period.", per + ".");
    return tabHead((billed >= 0.5 ? `Insurance paid ${Math.round(paid / billed * 100)}% of ${usd(billed)} billed` : `Insurance paid ${usd(paid)}`)
      + `; your share was ${usd(owe)}.`, `${per} · ${rows.length.toLocaleString("en-US")} claim${rows.length === 1 ? "" : "s"}`);
  }
  if (!oopRows().length && billsBeyond(costInDates) < 0.5) return tabHead();
  // what was paid for care, the part of it tagged HSA or FSA, and what isn't yet paid, apart, as the Summary's says them
  const o = oopOf(paidRows().filter(r => r.counted)), tagged = t => o.care.filter(r => r.type === "pay" && r.hsa === t).reduce((a, r) => a + r.counted, 0);
  const from = [["HSA", tagged("HSA")], ["FSA", tagged("FSA")]].filter(([, v]) => v >= 0.5).map(([t, v], i) => `${usd(v)}${i ? "" : " of it"} from an ${t}`);
  tabHead(paidWords(o.paid, o.care.some(r => r.type === "pay")) + (o.paid >= 0.5 && from.length ? ", " + listOf(from) : "")
    + unpaidWords(o.shares + o.bills, billsBeyond(costInDates)), per + (o.prem.length ? " · premiums not included" : ""));
}
/* where the claims came from, one wording (#1163): imported from the insurer's files (each insurer's name and months),
   a health plan's connection, or typed in. named false: shorter, the months only, first to last, no insurer named
   (#1301: the line beside the views, one line on a phone; the names behind its ⓘ) */
function claimsFrom(rows, named = true) {
  const g = {file: [], sync: [], manual: []};
  for (const r of rows) { const o = sourceOf(byId.get(r.id)?.imp)?.origin; (g[o] || g.file).push(r); }
  const span = xs => (t => t ? (named ? ` (${t})` : " " + t) : "")((ss => named ? ss.map(([n, a, b]) => `${n}, ${monthYear(a)} – ${monthYear(b)}`).join("; ")
    : ss.length ? `${monthYear(ss.map(x => x[1]).sort()[0])} – ${monthYear(ss.map(x => x[2]).sort().at(-1))}` : "")(insurerSpans(xs)));
  const parts = named ? [g.file.length && "from your insurer's claims you imported" + span(g.file), g.sync.length && "from your health plan's connection" + span(g.sync),
    g.manual.length && "typed in by you"].filter(Boolean)
    : [g.file.length && "imported" + span(g.file), g.sync.length && "from your plan's connection" + span(g.sync), g.manual.length && "typed in"].filter(Boolean);
  return parts.length ? (s => s[0].toUpperCase() + s.slice(1) + ".")(named ? listOf(parts) : "claims " + listOf(parts)) : "";
}
/* a table that stacks where its box is narrow (#443): each row its first cell, then the others, each named by its
   column (labelCells, util-app.js; table.stack, app.css), so no Costs table scrolls sideways. n: the table or its box */
const stacked = n => { const t = n.matches("table") ? n : n.querySelector("table"); t.classList.add("stack"); labelCells(t); return n; };
const isDenied = r => claimDenied(r.status);
/* Costs drawn, its tables' headings measured as they stick over the rows (#476): a table's --th-h, the cells' scroll
   margin (app.css), so focus moved up a column isn't left under headings wrapped to two or three lines (63 px at
   667 x 375). Measured as soon as they're in the page, as the claims' fold is, before the Close or a row's date takes
   focus, and again as their size changes (the window turned, the fonts in) */
const thSeen = new ResizeObserver(es => { for (const e of es) costTh(e.target); });
const costTh = h => { if (h.isConnected) h.parentElement.style.setProperty("--th-h", h.offsetHeight + "px"); else thSeen.unobserve(h); };
function renderCosts() {
  drawCosts();
  if (state.tab === "costs") periodBar();   // not on the Summary, with its own Year (app.js, #1381)
  for (const h of $("#view-costs").querySelectorAll("table.data thead")) { costTh(h); thSeen.observe(h); }
}
/* #199, #1163: what would be here and every real way in: claims files to upload (named), a payments file, a claim or
   a payment typed in (each its own form), a bill (#1128), a health plan's connection only while connected sources are
   on; and that nothing connects to a bank. The ways in only for owners and editors */
function costsEmpty() {
  const link = (hash, text) => el("a", {class: "empty-next", href: `sources.html?profile=${PROFILE.id}${hash}`, text});   // each a next step, as an empty state's are
  const es = emptyState("No claims or payments yet. Costs shows your insurance claims and what you paid for care.", null);
  if (canEdit()) es.append(el("p", {text: "Ways to add them:"}), el("ul", {class: "costs-ways"},
    el("li", {}, link("#upload", "Upload claims files"), ": UnitedHealthcare or Blue Cross Blue Shield claims.json, an EOB spreadsheet (CSV), or Blue Button (FHIR) claims from your insurer's website."),
    el("li", {}, link("#upload", "Upload a payments file"), ": a CSV of what you paid (date, payee, amount), or a file from Firefly III, Actual Budget, or an OFX, QFX or QIF download, made yourself from where you keep track."),
    el("li", {}, link("#claim", "Type in a claim"), " · ", link("#payment", "Type in a payment")),
    el("li", {}, el("button", {class: "btn empty-next needs-server", type: "button", id: "billFirst", text: "Add a bill",
      onclick: () => { billState.first = true; billState.edit = "new"; costState.view = "paid"; renderCosts(); $("#bill-service")?.focus(); }})),   // (bills are in Payments and bills)
    sgConnected(ME) ? el("li", {}, link("#portals", "Connect your health plan"), " (experimental)") : null));
  es.append(el("p", {class: "hint", text: "Sanguity doesn't connect to banks, cards or HSA accounts: payments are what you type in or upload."}));
  return es;
}
function drawCosts() {
  const box = $("#view-costs"); box.replaceChildren();
  costState.drawn = "";   // the view drawn: "" for the empty state (the records bar as it was), else costState.view (#1381)
  const claims = !!(DATA.costs || []).length;
  const aplAlone = () => { const ac = claims ? null : aplCostsCard(); if (ac) box.append(ac); };   // (#1673, Ruling 4) no claim left: the Appeals card still reaches their appeals
  if (!claims && !((DATA.outOfPocket || {}).payments || []).length && !((DATA.oop || {}).bills || []).length && !billState.first) {
    tabHead();   // the tab's name, not the last view's headline (#1301)
    box.append(costsEmpty()); aplAlone();
    { const bc = aplCostsCard("bill"); if (bc) box.append(bc); }   // (claim appeals 3) a removed bill's dispute still reached
    return;
  }
  // a new period starts at the top of the lists, with no payment open
  const seen = [state.preset, state.from, state.to].join();
  if (costState.seen !== seen) { costState.seen = seen; costState.limit = COST_FIRST; paidState.q = ""; paidState.open = null; paidState.limit = COST_FIRST; }
  const rows = costRows();
  // Summary | Claims | Payments and bills (#278, #1163): one year's answers, the insurance story, the money paid; with
  // no claims, no Claims
  const views = COST_VIEWS.filter(([k]) => claims || k !== "claims");
  if (!views.some(([k]) => k === costState.view)) costState.view = "summary";
  box.append(el("div", {class: "toolbar"},
    // named for what it shows, as Labs' and the Timeline's are; the view in the address (#costs-claims, #costs-paid,
    // app.js), Back returning to the one before (#442), and kept for the next visit (save(), core.js; #456)
    el("div", {class: "seg", id: "costView", role: "group", "aria-label": "Show the costs as"}, ...views.map(([k, l]) =>
      el("button", {type: "button", "aria-pressed": costState.view === k, text: l, onclick: () => { if (costState.view !== k) { costState.view = k; hideTip(); keepFocus(renderCosts); save(); tabAddress(true); } }}))),
    costState.view === "summary" ? sumYearPick() : null,   // the Summary's year beside the views, its own period (#1301)
    // where the claims came from (#1163), the insurers named behind its ⓘ, not under the headline (#1301)
    costState.view === "claims" ? el("span", {class: "cost-from"}, el("span", {class: "hint", style: {margin: 0}, text: claimsFrom(DATA.costs, false)}),
      aboutWords({title: "where the claims came from"}, claimsFrom(DATA.costs))) : null),
    // the view's one h2, under the tab's h1, its cards' titles h3s (#1301): named by the switcher's pressed button, so
    // for screen readers only, as the h1 is under a headline
    el("h2", {class: "vh", text: COST_VIEWS.find(([k]) => k === costState.view)[1]}));
  costState.drawn = costState.view;
  costHero(costState.view);
  if (costState.view === "summary") { renderSummary(box); aplAlone(); return; }
  if (costState.view === "paid") { renderPaid(box, rows); aplAlone(); return; }
  const billed = sumOf(rows, "billed"), paid = sumOf(rows, "paid"), owe = sumOf(rows, "owe");
  const denied = rows.filter(isDenied).length;
  const tile = statTile;
  // (#1304) the figures, the chart and the claims in the main column, the breakdowns beside them
  const main = el("div"), side = [];
  { const ac = aplCostsCard(); if (ac) side.push(ac); }   // (#1673) the Appeals card first beside the claims
  costFigures(main, claimFigures(rows),
  [tile("Discounts & not covered", usd(Math.max(0, billed - paid - owe)), "network discounts, write-offs, denials"),
    tile("Claims", rows.length.toLocaleString("en-US"), claimsWord(rows.filter(r => r.kind === "pharmacy").length, "pharmacy ")),
    tile("Denied", denied.toLocaleString("en-US"), denied ? `${rows.filter(r => /PROVIDER_DENIED/i.test(r.status)).length} provider-denied` : "")],
    null, [costHead("The claims added up")]);
  // the chart, by month or by year
  const ds = rows.map(r => r.d).sort(), span = ds.length ? (+ds.at(-1).slice(0, 4) - +ds[0].slice(0, 4)) * 12 + (+ds.at(-1).slice(5, 7) - +ds[0].slice(5, 7)) + 1 : 0;
  const by = costState.by || (span > 48 ? "year" : "month");
  // every Costs control draws the tab again with focus kept on it (store.js keepFocus), or given back to what it
  // belongs to, never left on <body> (#448)
  const mc = el("div", {class: "card ov-card"}, costHead(`Insurance claims by ${by}`, {},   // its period the header's (#1301)
      el("div", {class: "seg", id: "costBy", role: "group", "aria-label": "Group the claims"}, ...[["month", "By month"], ["year", "By year"]].map(([k, l]) =>
        el("button", {type: "button", "aria-pressed": by === k, text: l, onclick: () => { costState.by = k; keepFocus(renderCosts); }}))),
      viewSeg("#costBars", "the claims by " + by, renderCosts)));   // Chart | Table (#60)
  // its finding in one line over it, as the Overview's featured trend's (#1303): the month (or year) your share was
  // highest, in the claims' own figures; a share of cents with its cents. None for a period with no claims: the page
  // header says so already
  const buckets = [...costBuckets(rows, by)], peak = buckets.reduce((a, b) => b[1].owe > a[1].owe ? b : a, buckets[0] || ["", {owe: 0}]);
  const when = k => by === "year" ? k : zdate(dayTs(k + "-15")).toLocaleDateString(undefined, {month: "long", year: "numeric"});
  const owed = v => v >= 0.005, cash = v => (v < 1 ? usd2 : usd)(v);
  if (rows.length) mc.append(el("p", {class: "ov-feat-find", text: owed(peak[1].owe) ? (buckets.filter(b => owed(b[1].owe)).length > 1 ? `Your share peaked at ${cash(peak[1].owe)} in ${when(peak[0])}.`
    : `Your share was ${cash(peak[1].owe)}, all in ${when(peak[0])}.`) : "No share for you is listed on these claims."}));
  main.append(mc);
  if (state.tables.has("#costBars")) mc.append(stacked(chartTable([by === "year" ? "Year" : "Month", "Paid by insurance", "Your share", "Billed", "Claims"],
    [...buckets].reverse().map(([k, m]) => [when(k),
      usd(m.paid), usd(m.owe), usd(m.billed), m.n.toLocaleString("en-US")]))));
  else {
    // its key under it, as the Overview's featured trend's (.ov-feat-key, the approved design's): the finding right over
    // the plots, so the share plot is all on a 1400 × 900 window's first screen under the figures (#1303)
    const leg = ckLegend([["var(--measure)", "Your share"], [OTHER, "Paid by insurance"], ["var(--stay)", "Hospital stay", "stay-key"]]);   // a stay's edge too (#450)
    const svg = chartSvg(by === "year" ? "Yearly insurance costs" : "Monthly insurance costs", {id: "costChart"});   // a tab stop as it's made (#652)
    leg.classList.add("mt-2"); mc.append(svg, leg);
    requestAnimationFrame(() => drawCostBars(svg, rows, by));
  }
  // category + provider breakdowns
  const two = el("div", {class: "ov-cols"});
  const catCard = el("div", {class: "card ov-card"}, costHead("By type of care"), el("p", {class: "hint", text: "Grouped from billing codes on each claim."}),
    aboutWords("Click a row to list those claims."));   // the hint one line, the rest behind its ⓘ (#1301)
  const provCard = el("div", {class: "card ov-card"}, costHead("Top providers"), el("p", {class: "hint", text: "Ranked by total cost (paid by insurance + your share)."}));
  two.append(catCard, provCard); side.push(two);
  barList(catCard, groupCosts(rows, r => r.cat), k => { costState.cat = costState.cat === k ? "" : k; toClaims(); }, costState.cat);
  barList(provCard, groupCosts(rows, r => r.prov || "(unknown)").slice(0, 10), k => { costState.q = k; toClaims(); });
  // pharmacy
  const rx = rows.filter(r => r.kind === "pharmacy");
  if (rx.length) {
    const g = groupCosts(rx, r => r.title.replace(/\s+\d.*$/, ""));
    const pc = el("div", {class: "card ov-card"}, costHead(`Prescriptions (${claimsWord(rx.length)})`));
    pc.append(scrollBox({class: "tablewrap", "aria-label": "Prescriptions, by drug"}, stacked(el("table", {class: "data"},   // in the page's scroll (#456)
      el("thead", {}, el("tr", {}, ["Drug", "Claims", "First", "Last", "Paid by insurance", "Your share"].map((h, i) => el("th", {class: i === 1 || i > 3 ? "num" : null, text: h})))),
      el("tbody", {}, g.map(x => el("tr", {class: "link", onclick: () => { costState.q = x.key; costState.cat = "Pharmacy"; toClaims(); }},
        el("td", {}, el("button", {class: "cell-btn", type: "button", text: x.key})), el("td", {class: "num", text: x.n}), el("td", {text: fmtD(dayTs(x.first))}), el("td", {text: fmtD(dayTs(x.last))}),
        el("td", {class: "num", text: usd(x.paid)}), el("td", {class: "num", text: usd(x.owe)}))))))));
    side.push(pc);
  }
  // claims table
  const tc = el("div", {class: "card ov-card", id: "costTable"});
  const cats = [...new Set(rows.map(r => r.cat))].sort();
  const appeals = aplClaims();   // (#1673) each claim's latest appeal, once
  let list = rows.filter(r => (!costState.cat || r.cat === costState.cat) && (!costState.deniedOnly || isDenied(r)) &&
    (!costState.appealed || appeals.has(r.id) === (costState.appealed === "yes")) &&
    (!costState.q || `${r.title} ${r.prov} ${r.cat} ${r.ins}`.toLowerCase().includes(costState.q.toLowerCase())));
  const k = costState.sort, dir = costState.dir;
  list.sort((a, b) => (typeof a[k] === "number" ? (a[k] - b[k]) : String(a[k]).localeCompare(String(b[k]))) * dir);
  const q = el("input", {class: "search", type: "search", placeholder: "Search service, provider, drug…", "aria-label": "Search claims", value: costState.q});
  q.oninput = () => { clearTimeout(window._cq); window._cq = setTimeout(() => { costState.q = q.value; renderCosts(); const n = $("#costTable input.search"); n.focus(); n.setSelectionRange(n.value.length, n.value.length); }, 250); };
  const sel = el("select", {class: "search", "aria-label": "Type of care", style: {minWidth: "0"}, onchange: e => { costState.cat = e.target.value; keepFocus(renderCosts); }}, el("option", {value: "", text: "All types of care"}), ...cats.map(c => el("option", {value: c, text: c, selected: c === costState.cat || null})));
  const show = el("select", {class: "search cost-show", id: "costShow", "aria-label": "Which claims",   // (#1673: Denied only, a toggle chip, is its Denied)
    onchange: e => { Object.assign(costState, COST_SHOW[e.target.value]); keepFocus(renderCosts); }},   // focus kept on it, drawn again (store.js)
    ...Object.entries(COST_SHOW_SAID).map(([k, t]) => el("option", {value: k, text: t, selected: k === costShowOf() || null})));
  // with filters on: what they keep, with Reset filters, and the totals for the claims shown (#190, filters.js)
  const on = !!(costState.q || costState.cat || costState.deniedOnly || costState.appealed);
  const totals = `${on ? "For the claims shown: billed" : `${claimsWord(list.length)} · billed`} ${usd(sumOf(list, "billed"))} · paid by insurance ${usd(sumOf(list, "paid"))} · your share ${usd(sumOf(list, "owe"))}`;
  const claimsInfo = explainTermsButton("costs-claims", "About these words");
  tc.append(costHead("Claims", {tabindex: -1}, claimsInfo), el("div", {class: "toolbar", style: {marginTop: "8px"}}, q, sel, show),
    filterLine(on ? [`Showing ${list.length.toLocaleString("en-US")} of ${claimsWord(rows.length.toLocaleString("en-US"))}`, costState.cat && `type of care: ${costState.cat}`,
      costState.q && `matching “${costState.q.trim()}”`, {denied: "denied only", appealed: "appealed", unappealed: "denied, not appealed"}[costShowOf()]] : [],
      () => { Object.assign(costState, {q: "", cat: "", ...COST_SHOW[""]}); renderCosts(); }, () => $("#costTable input.search")),
    el("p", {class: "hint", text: totals}));
  const cols = [["d", "Date"], ["title", "Service / drug"], ["prov", "Provider"], ["cat", "Type"], ["billed", "Billed"], ["paid", "Ins. paid"], ["owe", "Your share"], ["status", "Status"]];
  const money = ["billed", "paid", "owe"];   // right-aligned, in tabular figures (#278)
  // where the table doesn't fit its box (measured, claimsFold) each claim is a stacked row, its headers a row of sort
  // buttons (.claims, app.css; #278, #443, #465)
  tc.append(claimsFold(scrollBox({class: "tablewrap", "aria-label": "Claims"}, el("table", {class: "data claims"},
    // a column's sort is a button in its header, its order said by aria-sort; a claim opens from its name, a button, or
    // anywhere on its row by pointer (#202: by keyboard too, and said as what they are)
    el("thead", {}, el("tr", {}, cols.map(([key, h], i) => el("th", {scope: "col", class: money.includes(key) ? "num" : null, "aria-sort": costState.sort === key ? (costState.dir > 0 ? "ascending" : "descending") : null},
      el("button", {class: "cell-btn", type: "button", onclick: () => {
        costState.dir = costState.sort === key ? -costState.dir : (["d", "billed", "paid", "owe"].includes(key) ? -1 : 1); costState.sort = key; renderCosts();
        $(`#costTable th:nth-child(${i + 1}) button`)?.focus(); }},   // the order an arrow (#257): ▲ and ▼ say out of range
        h, costState.sort === key ? [" ", icon(costState.dir > 0 ? "arrow-up" : "arrow-down")] : null))))),
    el("tbody", {}, list.slice(0, costState.limit).map(r => el("tr", {class: "link", onclick: () => openEvent(byId.get(r.id))},
      el("td", {text: fmtD(dayTs(r.d))}), el("td", {}, el("button", {class: "cell-btn", type: "button", text: r.title.length > 60 ? r.title.slice(0, 59) + "…" : r.title})),
      el("td", {text: r.prov}), el("td", {text: r.cat}),
      ...money.map(k => el("td", {class: "num", text: usd(r[k])})),
      // its status only when it isn't the usual one (#278): "processed", or "paid" from a FHIR plan
      el("td", {class: isDenied(r) ? "abn" : null}, (s => /^(processed|paid)?$/.test(s) ? "" : s)((r.status || "").replace(/_/g, " ").toLowerCase()),
        appeals.has(r.id) ? [" ", el("span", {class: "badge apl-badge", text: aplChip(appeals.get(r.id))})] : null))))))));   // (#1673) its appeal, in words
  if (list.length > costState.limit) tc.append(showAll(list.length,
    () => { const n = costState.limit; costState.limit = list.length; renderCosts(); $(`#costTable tbody tr:nth-child(${n + 1}) .cell-btn`)?.focus(); }));   // the first one added (#443)
  costGrid(box, [...main.children], side, [tc]);
  claimsFit(tc.querySelector(".tablewrap"));   // stacked now, not a frame late (#467)
}
/* ---- out of pocket (#55): payments typed in or from a payments file uploaded, and claims' shares with no payment.
   Where each amount came from, the HSA/FSA tags and the payment-to-claim matches are worked out by the server
   (server/oop.py, DATA.oop); this counts each once: a payment that arrived twice once, a claim's share only until a
   payment is matched to it. Out of pocket is oop.py's one definition (#1163): the claims' shares counted and the
   payments for care, never premiums (a row's "premium", the server's; oopOf adds them up for a period) */
const paidState = {q: "", open: null, limit: COST_FIRST};   // limit: the amounts listed, the first 25, then all, like the claims (#201, #1304)
/* where a payment came from, one label each wherever it's said (#1163): its row, its editor, the hint (taxreport.py
   says the same in its CSV); oopSrc, a payment's source by its key when the server's isn't there (oop.source), and
   OOP_FILES, the sources that are a file uploaded (#1164); each one line, as test_costs.py reads them */
const OOP_SRC = {typed: "Typed in by you", file: "From a payments file you uploaded", firefly: "From a Firefly III file you uploaded", ofx: "From an OFX or QFX file you uploaded", qif: "From a QIF file you uploaded", records: "Imported with your records"};
const oopSrc = key => new Map([["manual", "typed"], ["payments-csv", "file"], ["payments-firefly", "firefly"], ["payments-ofx", "ofx"], ["payments-qif", "qif"]]).get(String(key || "").split(":")[0]) || "records";
const OOP_FILES = new Set(["file", "firefly", "ofx", "qif"]);
function oopRows() {
  const pays = (DATA.outOfPocket || {}).payments || [], o = DATA.oop || {};
  const info = new Map((o.payments || []).map(x => [x.i, x]));
  const claimOf = new Map((DATA.costs || []).filter(c => c.id != null).map(c => [c.id, c]));
  const rows = [];
  pays.forEach((p, i) => {
    const x = info.get(i) || {i, key: p.key, src: oopSrc(p.key), hsa: p.hsa || null, premium: /premium/i.test(p.group || "")};
    rows.push({type: "pay", d: p.d, who: p.payee || "", group: p.group || "Other", amount: p.amount || 0, counted: x.dup != null ? 0 : (p.amount || 0),
      src: x.src, hsa: x.hsa || null, hsaFrom: x.hsaFrom, premium: !!x.premium, key: x.key, i, dup: x.dup, twin: x.twin, bill: x.bill, claim: x.claim != null ? claimOf.get(x.claim) || null : null,
      match: x.match, receipt: x.receipt, marked: x.marked, noClaim: !!x.noClaim, account: p.account || "", memo: p.memo || "", est: p.est});
  });
  const shares = o.claims || (DATA.costs || []).filter(c => c.id != null && c.owe >= 0.01).map(c => ({id: c.id, owe: c.owe, counted: c.owe, hsa: null}));
  for (const s of shares) {
    const c = claimOf.get(s.id);
    if (!c || !s.counted) continue;
    rows.push({type: "claim", d: c.d, who: c.prov || "", group: c.kind === "pharmacy" ? "Pharmacy" : "Medical bills", amount: s.counted, counted: s.counted,
      src: "claim", paid: sharePaid(s), back: s.back ?? s.owe - s.counted, hsa: s.hsa || null, claim: c, id: s.id, marked: s.marked, ins: c.ins || ""});
  }
  // (#1379) what's left of a bill with no claim, as the Summary's Not yet paid counts it (oop.py flows): owed, like a
  // claim's share with no payment, until the payments matched to it add up to it
  for (const b of o.bills || []) if (b.claim == null && b.left >= 0.005 && b.service)
    rows.push({type: "bill", d: b.service, who: b.provider || "", group: "Medical bills", amount: b.amount, counted: b.left,
      src: "bill", hsa: null, id: b.id, bill: b, paid: b.paid || 0});
  return rows;
}
function paidRows() { return inPeriod(oopRows()); }
/* out of pocket, of the rows counted (#1163): what care cost (the claims' shares with no payment and the payments for
   care), and the premiums apart, never added in */
function oopOf(rows) {
  const sum = xs => xs.reduce((a, r) => a + r.counted, 0), care = rows.filter(r => r.counted && !r.premium), prem = rows.filter(r => r.counted && r.premium);
  return {care, prem, total: sum(care), premiums: sum(prem), paid: sum(care.filter(r => r.type === "pay")), shares: sum(care.filter(r => r.type === "claim")),
    bills: sum(care.filter(r => r.type === "bill"))};
}
const srcText = r => r.type === "claim" ? `Your share, per ${r.ins ? r.ins + "'s" : "the"} claim; ${r.paid >= 0.005 ? `${usd2(r.paid)} paid, ${usd2(r.counted)} left` : "no payment recorded"}${r.back >= 0.005 ? `, less ${usd2(r.back)} the insurer took back` : ""}`
  : r.type === "bill" ? (r.paid ? `A bill you typed in; ${usd2(r.paid)} of ${usd2(r.amount)} paid` : "A bill you typed in; no payment recorded")
  : (OOP_SRC[r.src] || OOP_SRC.records) + (r.est ? " (estimated)" : "");
const oopKey = r => r.type === "claim" ? "c" + r.id : r.type === "bill" ? "b" + r.id : "p" + r.i;
/* focus once the editor's own buttons have drawn the list again (never <body>): Close's back to the row's date, the
   button that opened it (#448); a mark's (key) where it was, else, the button gone ("These are two payments" isn't
   drawn once they are, #1198), the editor's Save; its row filtered out since (a row above or HSA only picked, the
   editor under the list then), to what's picked, else the list (#455) */
function oopFocus(key, mark) {
  if (mark && document.activeElement && document.activeElement !== document.body) return;
  (mark && $("#oopEdit .oop-form .btn.primary") || $(`#paidTable tr[data-oop="${key}"] .cell-btn`) || $("#paidCard [aria-pressed=true]") || $("#paidTable"))?.focus();
}
async function sendMark(body, msg, key) {
  sayIn(msg, "Saving…");
  try {
    const r = await api(`profiles/${PROFILE.id}/costs/mark`, {method: "PUT", body: JSON.stringify(body)});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { sayIn(msg, typeof j.detail === "string" ? j.detail : `Couldn't save (${r.status}).`, true); return; }
    storePut("oop", j);   // a mark changes only the out-of-pocket part, which its reply carries (store.js, #405)
    oopFocus(key, true);
    const again = document.querySelector("#oopEdit .oop-msg");
    sayIn(again, "Saved.");
  } catch (e) { sayIn(msg, noServer(msg), true); }
}
/* how a payment was matched to its claim: by the share, by the amount of the claim's bill, or with others that add up to either */
function claimHow(r) {
  const s = ((DATA.oop || {}).claims || []).find(x => x.id === r.claim.id), n = s ? s.by.length - 1 : 0, share = Math.abs((s ? s.paid : r.amount) - r.claim.owe) < 0.005;
  const hand = n && !share ? ((DATA.oop || {}).payments || []).filter(p => s.by.includes(p.i) && p.match !== "auto").length : 0;
  if (hand) return `matched by amount, date and provider, beside ${hand} payment${hand === 1 ? "" : "s"} linked by hand`;   // (what they come to is neither's amount)
  return n > 0 ? `with ${n} other payment${n === 1 ? "" : "s"} to that provider that add up to ${share ? "it" : "its bill"}`
    : `matched by ${share ? "" : "its bill's "}amount, date and provider`;
}
function oopEditor(r) {
  const msg = el("p", {class: "hint oop-msg"});   // shown and said by sayIn (util.js, #209)
  const box = el("div", {class: "oop-edit", id: "oopEdit"});
  box.append(el("h4", {class: "sub", text: r.type === "claim" ? `Your share of “${r.claim.title}”, ${fmtD(dayTs(r.d))}`
    : r.type === "bill" ? `The bill from ${r.who || "(no provider)"}, ${fmtD(dayTs(r.d))}`
    : `${usd2(r.amount)} to ${r.who || "(no payee)"}, ${fmtD(dayTs(r.d))}`}));
  const lines = [];
  if (r.type === "pay") {
    lines.push(`Where the number came from: ${lcLabel(srcText(r))}${r.account ? ", paid with " + r.account : ""}${r.memo ? " (" + r.memo + ")" : ""}.`);
    if (r.dup != null) {
      const o = oopRows().find(x => x.type === "pay" && x.i === r.dup);
      lines.push(`Counted once: it looks like the ${o ? lcLabel(srcText(o)) : "other"} payment${o ? " of " + fmtD(dayTs(o.d)) : ""}, which is counted instead.`);
    } else if (r.twin != null) {   // the same amount and payee a few days apart: counted as two until said the same (#1193)
      const o = oopRows().find(x => x.type === "pay" && x.i === r.twin);
      if (o) lines.push(`Counted as its own payment. The payment of ${fmtD(dayTs(o.d))} is the same amount to the same payee; if it's this one, say so.`);
    }
    const left = r.claim && ((DATA.oop || {}).claims || []).find(x => x.id === r.claim.id)?.counted || 0;
    if (r.claim) lines.push(`Paid ${left >= 0.005 ? "part of " : ""}the claim “${r.claim.title}” of ${fmtD(dayTs(r.claim.d))} (your share ${usd2(r.claim.owe)}), ${r.match === "auto" ? claimHow(r) : "matched by hand"}; ${left >= 0.005 ? `${usd2(left)} of that share is still counted as not yet paid` : "that share isn't counted again"}.`);
    else if (r.bill != null) {   // a bill with no claim, paid by this one, or by it and others (#1193, #1355)
      const b = ((DATA.oop || {}).bills || []).find(x => x.id === r.bill);
      lines.push(b ? `Paid the bill from ${b.provider} of ${fmtD(dayTs(b.service))} (${usd2(b.amount)}), ${b.payments.length > 1 ? `with ${b.payments.length - 1} other payment${b.payments.length > 2 ? "s" : ""} to that provider that add up to it`
        : "matched by provider, amount and date"}; ${b.left >= 0.005 ? `${usd2(b.left)} of it is still counted as not yet paid` : "it's no longer counted as not yet paid"}.` : "Paid a bill.");
    } else if (r.counted) lines.push("Not matched to a claim or a bill.");
    if (r.hsa) lines.push(`Tagged ${r.hsa}${r.hsaFrom === "account" ? " from what it was paid with" : r.hsaFrom === "typed" ? " when it was typed in" : r.hsaFrom === "claim" ? ", as the claim it paid is" : ""}.`);
  } else if (r.type === "bill") {   // (#1379) a bill with no claim, owed until its payments add up to it
    lines.push(`Where the number came from: the bill you typed in, ${usd2(r.amount)}${r.paid ? `, less ${usd2(r.paid)} paid in the payment${r.bill.payments.length === 1 ? "" : "s"} matched to it` : ""}. It's counted as not yet paid until the payments matched to it add up to it.`,
      "If you paid a different amount, change the bill's amount under Bills.");
  } else lines.push(`Where the number came from: the claim's patient responsibility${r.ins ? ", as " + r.ins + " reported it" : ""}. ${r.paid >= 0.005 ? `${usd2(r.paid)} paid, ${usd2(r.counted)} left: the rest is counted until the payments linked to the claim add up to its share.` : "It's counted until a payment is matched to the claim."}${r.back >= 0.005 ? ` ${usd2(r.back)} of the claim's ${usd2(r.claim.owe)} isn't counted: another claim of that day takes it back.` : ""}`);
  for (const l of lines) box.append(el("p", {class: "hint", style: {margin: "2px 0"}, text: l}));
  const btns = el("div", {class: "btns my-2"});
  if (r.receipt != null && byId.get(r.receipt)) btns.append(el("button", {class: "btn", type: "button", text: "Open receipt", onclick: () => openEvent(byId.get(r.receipt))}));
  if (r.claim && byId.get(r.claim.id)) btns.append(el("button", {class: "btn", type: "button", text: "Open claim", onclick: () => openEvent(byId.get(r.claim.id))}));
  btns.append(el("button", {class: "btn", type: "button", text: "Close", onclick: () => { paidState.open = null; renderCosts(); oopFocus(oopKey(r)); }}));
  box.append(btns);
  if (canEdit() && r.type !== "bill") {   // a bill's own row: changed under Bills, its payments matched from theirs
    const target = r.type === "claim" ? {event: r.id} : {payment: r.key};
    const now = r.type === "claim" ? (r.hsa || "auto") : r.hsaFrom === "marked" ? (r.hsa || "none") : "auto";
    const opts = r.type === "claim" ? [["auto", "Not tagged"], ["HSA", "HSA"], ["FSA", "FSA"]]
      : [["auto", r.hsaFrom === "claim" ? `As its claim is tagged (${r.hsa})` : r.hsaFrom === "account" || r.hsaFrom === "typed" ? `As ${r.hsaFrom === "typed" ? "typed in" : "its paid with says"} (${r.hsa})` : "Not tagged"], ["HSA", "HSA"], ["FSA", "FSA"], ["none", "Neither"]];
    const hsa = el("select", {id: "oopHsaSel"}, ...opts.map(([v, t]) => el("option", {value: v, text: t, selected: v === now || null})));
    const form = el("div", {class: "oop-form needs-server"}, el("label", {for: "oopHsaSel"}, el("span", {text: "Paid with"}), hsa));   // Save and its fields: off offline (offline.js, #449)
    let claim = null;
    if (r.type === "pay") {
      // "No claim" only when a person chose it (#1410: any mark, a tag too, read as No claim, and its Save said so)
      const linked = r.claim && r.match !== "auto" ? String(r.claim.id) : r.noClaim ? "" : "-1";
      const near = claimsNear(((DATA.oop || {}).claims || []).map(s => (DATA.costs || []).find(c => c.id === s.id)).filter(Boolean), r.d, linked);
      claim = el("select", {id: "oopClaimSel"}, el("option", {value: "-1", text: r.match === "auto" ? "Work it out (matched now)" : "Work it out"}),
        el("option", {value: "0", text: "No claim", selected: linked === "" || null}),
        ...near.map(c => el("option", {value: String(c.id), selected: linked === String(c.id) || null,
          text: `${fmtD(dayTs(c.d))} · ${c.prov || c.title} · your share ${usd2(c.owe)}`})));
      claim.dataset.was = claim.value;   // what it read when drawn: Save says a claim only once it's changed (#1410)
      form.append(el("label", {for: "oopClaimSel"}, el("span", {text: "Paid the claim"}), claim));
    }
    form.append(el("button", {class: "btn primary", type: "button", text: "Save", onclick: () => {
      const body = {...target, hsa: hsa.value};
      if (claim && claim.value !== claim.dataset.was) body.claim = +claim.value;   // a tag alone leaves the claim's matching as it was (#1410)
      sendMark(body, msg, oopKey(r));
    }}));
    if (r.dup != null) form.append(el("button", {class: "btn", type: "button", text: "These are two payments", onclick: () => sendMark({...target, same: false}, msg, oopKey(r))}));
    else if (r.twin != null) form.append(el("button", {class: "btn", type: "button", text: "Same payment", onclick: () => sendMark({...target, same: true}, msg, oopKey(r))}));
    box.append(form);
  }
  box.append(msg);
  return box;
}
function renderPaid(box, claimRows) {
  const all = oopRows(), claims = !!(DATA.costs || []).length;
  const card = el("div", {class: "card ov-card", id: "paidCard"});
  // the figures' card's head and its ⓘ, named for what it's about, the period the page header's (#447, #1301)
  const head1 = costHead("Out of pocket");
  if (!all.length) {
    card.append(head1, el("p", {class: "hint"}, "No out-of-pocket payments yet, and no claim lists a share for you to pay. ",
      canEdit() ? el("a", {href: `sources.html?profile=${PROFILE.id}#payment`, text: "Type in a payment"}) : null));
    costGrid(box, card, [billCard(), aplCostsCard("bill")]); return;   // (claim appeals 3) the bill disputes right after the bills
  }
  const rows = paidRows(), counted = rows.filter(r => r.counted);
  const sum = xs => xs.reduce((a, r) => a + r.counted, 0);
  const pays = counted.filter(r => r.type === "pay"), shares = counted.filter(r => r.type === "claim"), owed = counted.filter(r => r.type === "bill");
  const has = s => all.some(r => s === "file" ? OOP_FILES.has(r.src) : r.src === s);
  // each source: its name, what the ⓘ adds, its shorter name where two are named and its shortest where three are
  // (one line at 390 px, #465, #467)
  const ways = [has("typed") && ["payments typed in", ""], has("file") && ["a payments file you uploaded", "", "a payments file", "a file"],
    has("records") && ["payments imported with your records", "", "payments imported", "imported"], has("claim") && ["claims' shares", " with no payment matched", "", "claims"],
    has("bill") && ["bills typed in", " not yet paid in full", "", "bills"]].filter(Boolean);
  const from = whole => "From " + (xs => xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs.at(-1))(ways.map(w => whole ? w[0] + w[1]
    : ways.length > 2 && w[3] || ways.length > 1 && w[2] || w[0])) + ".";
  // the view's heading, its figures under it in their card (#448); its hint one line, where the amounts came from, and
  // the rest behind its ⓘ: how each amount is counted (#280, #465)
  const top = [head1, aboutWords({name: "what you paid"}, from(true), "A payment that arrived two ways is counted once, a claim's share only until a payment is matched to it (what's left of it where a payment you linked pays part), and a bill with no claim until the payments matched to it add up to it. Click a row below to see where its number came from."),
    el("p", {class: "hint", text: from(false)})];
  const tile = statTile, o = oopOf(counted), forCare = o.care.filter(r => r.type === "pay"), n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
  const typed = sum(forCare.filter(r => r.src === "typed")), file = sum(forCare.filter(r => OOP_FILES.has(r.src))), imp = sum(forCare.filter(r => r.src === "records"));
  const hsa = sum(counted.filter(r => r.hsa === "HSA")), fsa = sum(counted.filter(r => r.hsa === "FSA"));
  const dups = rows.filter(r => r.dup != null).length, matched = pays.filter(r => r.claim).length;
  // the figures (#278): out of pocket and its two parts first (with no claims, the HSA's), the rest under More
  // figures; premiums on a tile of their own, never in out of pocket (#1163)
  const hsaTile = tile("Paid with an HSA", usd(hsa), "tagged HSA" + tagUnpaid("HSA", costInDates), "oopHsa");
  const head = [tile("Total out of pocket", usd(o.total), `${usd(o.paid)} paid for care${shares.length || owed.length ? ` + ${usd(o.shares + o.bills)} not yet paid` : ""}; premiums not included`, "oopTotal"),
    tile("Paid for care", usd(o.paid), [forCare.length && n(forCare.length, "payment"), typed && `${usd(typed)} typed in`, file && `${usd(file)} from a file`, imp && `${usd(imp)} imported`].filter(Boolean).join(" · ") || "none in this period"),
    // (#1379) what's not yet paid, as the Summary counts it: claim shares and bills with no payment recorded
    claims || owed.length ? tile("Not yet paid", usd(o.shares + o.bills), unpaidSub(billsBeyond(costInDates), partsIn(costInDates), partPaid(costInDates)), "oopOwed") : hsaTile];
  const tiles = [];
  if (o.prem.length) tiles.push(tile("Premiums paid", usd(o.premiums), (o.prem.some(r => r.est) ? "includes estimated months; " : "") + "insurance premiums, apart from out of pocket", "oopPrem"));
  if (claims) tiles.push(tile("Payments matched to claims", matched.toLocaleString("en-US"), dups ? `${dups} that arrived twice, counted once` : "by amount, date and provider, or by hand"), hsaTile);
  else if (dups) tiles.push(tile("Counted once", dups.toLocaleString("en-US"), "payments that arrived twice"));
  if (!claims && owed.length) tiles.push(hsaTile);
  tiles.push(tile("Paid with an FSA", usd(fsa), "tagged FSA" + tagUnpaid("FSA", costInDates), "oopFsa"));
  // HSA and FSA by year, under More figures too
  const years = new Map();
  for (const r of counted) if (r.hsa) {
    const y = years.get(r.d.slice(0, 4)) || {HSA: 0, FSA: 0, n: 0, rc: 0};
    y[r.hsa] += r.counted; y.n++; if (r.receipt != null) y.rc++;
    years.set(r.d.slice(0, 4), y);
  }
  const main = el("div");   // (#1304) the figures and the running totals in the main column, the list under them
  costFigures(main, head, tiles, years.size ? el("div", {id: "oopTax", class: "mt-3"}, el("h4", {class: "sub", text: "HSA and FSA, by year"}),   // in the figures' card (#442), under its h3 (#448, #1301)
    scrollBox({class: "tablewrap", "aria-label": "HSA and FSA, by year"}, stacked(el("table", {class: "data"},   // stacked where narrow (#443)
      el("thead", {}, el("tr", {}, ["Year", "HSA", "FSA", "Amounts", "With a receipt"].map((h, i) => el("th", {class: i ? "num" : null, text: h})))),
      el("tbody", {}, [...years.entries()].sort((a, b) => b[0].localeCompare(a[0])).map(([y, v]) => el("tr", {},
        el("td", {text: y}), ...[usd2(v.HSA), usd2(v.FSA), v.n, v.rc].map(t => el("td", {class: "num", text: t}))))))))) : null, top);
  // cumulative: share listed vs bills paid. The view's cards each titled by an h3, as the claims' are (#442, #448, #1301)
  let cum = null;   // (#1163) the second card, under the figures (#1303)
  if (claims) {   // Chart | Table (#60): the table by month
    const bills = pays.filter(r => r.group === "Medical bills");
    cum = el("div", {class: "card ov-card", id: "paidRun"});
    cum.append(costHead("Your share and the bills you paid, running totals", {}, viewSeg("#paidCum", "the running totals", renderCosts)));
    if (state.tables.has("#paidCum")) {
      const m = new Map();
      for (const [d, a, i] of [...claimRows.filter(r => r.owe).map(r => [r.d, r.owe, 0]), ...bills.map(r => [r.d, r.amount, 1])]) {
        const k = d.slice(0, 7), v = m.get(k) || [0, 0]; v[i] += a; m.set(k, v);
      }
      const acc = [0, 0], out = [...m.entries()].sort((p, q) => p[0].localeCompare(q[0])).map(([k, [s, p]]) => {
        acc[0] += s; acc[1] += p;
        return [zdate(dayTs(k + "-15")).toLocaleDateString(undefined, {month: "long", year: "numeric"}), usd(s), usd(p), usd(acc[0]), usd(acc[1]), usd(acc[0] - acc[1])];
      });
      cum.append(stacked(chartTable(["Month", "Your share listed", "Bills paid", "Share so far", "Paid so far", "Difference"], out.reverse())));
    } else {
      const svg = chartSvg("Your share and the bills you paid, running totals. Table lists them by month.", {id: "paidChart", height: 210});   // its height from the start, so what's under it doesn't move when it's drawn a frame later (#473); a tab stop (#652)
      const leg = ckLegend([["var(--measure)", "Your share per insurers, running total", "line"], [SERIES2, "Medical bills you paid, running total", "line"]]);
      leg.classList.add("mt-2"); cum.append(svg, leg);   // its key under it, as the claims chart's (#1303)
      requestAnimationFrame(() => drawPaidCum(svg, claimRows, bills));
    }
  }
  // breakdowns, what was paid and what isn't yet paid apart, then every amount
  const two = el("div", {class: "ov-cols mt-3"});
  const g1 = el("div", {}, el("h4", {class: "sub", text: "What it was for"})), g2 = el("div", {}, el("h4", {class: "sub", text: "Who was paid"}));
  const g3 = shares.length || owed.length ? el("div", {}, el("h4", {class: "sub", text: "Not yet paid"})) : null;
  two.append(...present(g1, g2, g3)); card.append(costHead("Every amount paid or owed"), two);
  const who = r => r.who || "(no payee)", grp = (rs, keyFn) => { const m = new Map(); for (const r of rs) { const k = keyFn(r), g = m.get(k) || {key: k, n: 0, v: 0}; g.n++; g.v += r.counted; m.set(k, g); } return [...m.values()].sort((a, b) => b.v - a.v); };
  // the list scrolled to, focus on its first control, in sight (HSA only, Reset filters or a date), not left on the
  // row above the screen (#462)
  const pick = k => { paidState.q = paidState.q === k ? "" : k; keepFocus(renderCosts); $("#paidTable").scrollIntoView({behavior: smoothly(), block: "nearest"});
    $("#paidTable :is(.toggle, .fsum-reset, .cell-btn)").focus({preventScroll: true}); };
  const bars = (host, groups) => {
    const max = Math.max(1, ...groups.map(g => g.v));
    // a row is a button, by keyboard too, saying whether it's picked, as the claims' are (#202, #448)
    // picked, tinted (in forced colours ringed, its bar in the text's colour: .cost-bar, app.css, #456)
    for (const g of groups) host.append(el("div", {class: "ov-row",
      ...pressable(() => pick(g.key)), "aria-pressed": paidState.q === g.key},
      el("span", {class: "n", text: g.key}), el("span", {class: "v", text: usd(g.v)}),
      el("span", {class: "s cost-bars"},   // the bar the row's width on one scale, its note under it, as the claims' (#483, #485)
        el("span", {class: "cost-bar-run"}, el("span", {class: "cost-bar", style: {width: Math.max(0, g.v / max * 100) + "%", background: OTHER}})),
        el("span", {class: "cost-bar-note", text: `${g.n} amount${g.n === 1 ? "" : "s"}`}))));
  };
  if (!pays.length) for (const g of [g1, g2]) g.append(el("p", {class: "hint", text: "No payment is recorded."}));
  bars(g1, grp(pays, r => r.group)); bars(g2, grp(pays, who)); if (g3) bars(g3, grp([...shares, ...owed], who));
  // every amount, with where it came from
  const fil = paidState.q;
  const list = rows.filter(r => !fil || r.group === fil || (r.who || "(no payee)") === fil || r.hsa === fil)
    .sort((a, b) => b.d.localeCompare(a.d) || a.type.localeCompare(b.type));
  const tw = el("div", {id: "paidTable", class: "mt-3", tabindex: -1});
  // filtered (HSA only, or a row above picked): what it keeps, with Reset filters, the total for those shown (#190)
  const kept = fil === "HSA" || fil === "FSA" ? `paid with an ${fil}` : rows.some(r => r.group === fil) ? `for ${fil}` : list.every(r => r.type === "pay") ? `paid to ${fil}` : list.some(r => r.type === "pay") ? `paid or owed to ${fil}` : `owed to ${fil}`;
  tw.append(el("div", {class: "toolbar mb-2"},
    el("span", {class: "hint", style: {margin: 0}, text: fil ? `For the amounts shown: ${usd(sum(list))} counted` : `${list.length} amount${list.length === 1 ? "" : "s"} · ${usd(sum(list))} counted`}),
    ...["HSA", "FSA"].filter(t => all.some(r => r.hsa === t)).map(t => el("button", {class: "toggle", type: "button", "aria-pressed": fil === t, text: `${t} only`,   // on/off chips (#193)
      onclick: () => { paidState.q = fil === t ? "" : t; keepFocus(renderCosts); }}))),
    filterLine(fil ? [`Showing ${list.length.toLocaleString("en-US")} of ${rows.length.toLocaleString("en-US")} amounts`, kept] : [],
      () => { paidState.q = ""; renderCosts(); }, () => $("#paidTable .toggle") || $("#paidTable")));
  // opened, its row in sight first, then as much of the editor under it as fits: an editor taller than the window (a
  // sideways phone) lined up with its top would put the date that has focus above it (#473, 2.4.11), and clear of the
  // headings stuck over it, however many lines they wrap to (63 px at 667 px)
  const toggle = r => { paidState.open = paidState.open === oopKey(r) ? null : oopKey(r); renderCosts(); const e = $("#oopEdit");
    const b = e && $(`#paidTable tr[data-oop="${oopKey(r)}"] .cell-btn`), th = b?.closest("table").tHead.rows[0].cells[0];
    if (e) e.scrollIntoView({block: "nearest"});
    if (b) { b.scrollIntoView({block: "nearest"}); const over = (th.checkVisibility() ? th.getBoundingClientRect().bottom : 0) - b.getBoundingClientRect().top; if (over > -8) scrollBy(0, -over - 8); } };
  const shown = Math.max(paidState.limit, list.findIndex(r => oopKey(r) === paidState.open) + 1);   // the open one too
  const open = paidState.open && rows.find(r => oopKey(r) === paidState.open), edit = open && oopEditor(open);
  // the amounts in the page's own scroll, the first 25, then Show all (#1304), as the claims are: no box that scrolls inside it
  // (#448; none on Costs, app.css, #456)
  tw.append(scrollBox({class: "tablewrap", "aria-label": "Every amount paid or owed"}, stacked(el("table", {class: "data oop"},
    el("thead", {}, el("tr", {}, ["Date", "Paid or owed to", "For", "Where the number came from", "HSA/FSA", "Amount"].map((h, i) => el("th", {class: i === 5 ? "num" : null, text: h})))),
    // a row opens its editor in a row of its own under it (#448: not under the whole list), from anywhere on it by
    // pointer; its date is the button that says whether it's open (#202: a table's row can't be expanded itself)
    el("tbody", {}, list.slice(0, shown).flatMap(r => [el("tr", {class: "link" + (r.dup != null ? " oop-dup" : ""), "data-oop": oopKey(r), onclick: () => toggle(r)},
      el("td", {style: {whiteSpace: "nowrap"}}, el("button", {class: "cell-btn", type: "button", "aria-expanded": paidState.open === oopKey(r), "aria-controls": r === open ? "oopEdit" : null, text: fmtD(dayTs(r.d)),
        onclick: ev => { ev.stopPropagation(); toggle(r); $(`#paidTable tr[data-oop="${oopKey(r)}"] .cell-btn`)?.focus({preventScroll: true}); }})),
      el("td", {text: r.who || "—"}),
      el("td", {"data-tip": r.memo || null, text: r.type === "claim" ? `${r.group} · ${r.claim.title}` : r.type === "bill" ? `${r.group} · bill not yet paid`
        : r.group + (r.claim ? " · paid a claim" : r.bill != null ? " · paid a bill" : "")}),
      el("td", {text: srcText(r) + (r.receipt != null ? " · receipt" : "")}),
      el("td", {text: r.hsa || ""}),
      el("td", {class: "num", style: {whiteSpace: "nowrap", color: r.amount < 0 ? "var(--good-text)" : null},
        text: r.type === "bill" && r.paid ? `${usd2(r.counted)} of ${usd2(r.amount)} left`
          : (r.amount < 0 ? `${usd2(-r.amount)} refund` : usd2(r.amount)) + (r.dup != null ? " · counted once" : "")})),
      r === open ? el("tr", {class: "oop-open"}, el("td", {colspan: 6}, edit)) : null].filter(Boolean)))))));
  if (list.length > shown) tw.append(showAll(list.length,
    () => { paidState.limit = list.length; renderCosts(); document.querySelectorAll("#paidTable tbody tr[data-oop] .cell-btn")[shown]?.focus(); }));   // the first one added
  if (edit && !edit.parentElement) tw.append(edit);   // its row not listed (a row above picked since): under the list
  card.append(tw);
  // (#1163) the running totals second, under the figures they add up (#1303: at the foot they were under 100 and more
  // payments), then the bills, short and to act on (#1128), the tax-year report (#1136), and the list of every amount
  // last; in two columns (#1304) the bills and the report beside the figures, the list under them
  costGrid(box, [...main.children, cum], [billCard(), aplCostsCard("bill"), taxCard()], [card]);   // (claim appeals 3) the bill disputes right after the bills
}
/* ---- plan years (#1127): how much of the deductible and the out-of-pocket max the claims' shares have met, per plan
   year typed in here (owners and editors), else per calendar year with no limits. The sums are the server's
   (costplan.py, DATA.oop.years); arithmetic only, the numbers always as text, each strip their picture (aria-hidden),
   on the limit's scale */
const planState = {edit: null};   // the plan year being typed: "new", its id, or null
/* an amount typed in ("$1,250.00", "12,50"), checked by ranges.js moneyRead and sent as typed, for the server to read
   (common.money_text, the same reading; release 0.3.0: every comma was taken out here, so "12,50" was saved as 1250):
   {t} the text to send, or {wrong(name, e.g.)} what's wrong with it in words; null for an empty field */
const amountIn = v => {
  const t = String(v).trim(), x = t === "" ? null : moneyRead(t);
  return t === "" ? null : x === "commas" ? {wrong: name => `The ${name}, ${t}, can't be read: ${MONEY_COMMAS}.`}
    : x == null || x < 0 ? {wrong: (name, eg) => `Type the ${name} as an amount, such as ${eg}.`} : {t};
};
/* a plan year's or a bill's change; its reply's oop put in place. -> true saved, false refused (the server's answer, so
   nothing was kept), null unknown (the server not reached). again: a form's, to draw it again once refused as changed
   since (followups.js staleSaid, #1563) */
async function costSend(path, method, body, msg, then, again = null) {
  sayIn(msg, "Saving…");
  try {
    const r = await api(`profiles/${PROFILE.id}/costs/${path}`, {method, body: body ? JSON.stringify(body) : undefined});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) {
      const said = typeof j.detail === "string" ? j.detail : `Couldn't save (${r.status}).`;
      if (r.status === 409 && again) staleSaid(msg, said, again); else sayIn(msg, said, true);
      return false;
    }
    then();
    if (j.records) storeRecords(j.records); else storePut("oop", j);   // a bill's file is a document new to the page (#1128)
    return true;
  } catch (e) { sayIn(msg, noServer(msg), true); return null; }
}
/* a limit's row (#1305): its name, what's met of it, a strip (chartkit.js ckMeter, in Key labs' place for a lab's), and
   what's left in words; a limit reached said so, in words, not in red. A note (whose claims, or the claims that don't
   say) under the name, as a lab's range is under its */
const planMeter = (label, got, of, note) => el("div", {class: "ov-row still plan-row"},
  el("span", {class: "n"}, label, note ? el("span", {class: "plan-note", text: note}) : null),
  el("span", {class: "v", text: gotOf(got, of)}), ckMeter(got, of),
  el("span", {class: "s", text: toGo(got, of)}));
const gotOf = (got, of) => `${(of - got >= 0.005 && of - got < 1 ? usd2 : usd)(got)} of ${usd(of)}`;   // its cents where only cents are left
const toGo = (got, of) => of - got >= 0.005 ? `${(of - got < 1 ? usd2 : usd)(of - got)} to go` : "Reached";
const UNSAID = "Your claims don't say how much went to the deductible";   // (#1163: only some claims files do)
const planUnsaid = label => el("div", {class: "ov-row still plan-row"}, el("span", {class: "n", text: label}), el("span", {class: "v", text: "Not said"}),
  el("span", {class: "s plan-unsaid", text: UNSAID}));
/* (#1593, WCAG 3.3.1) a refusal the page makes: said in the form's message line and put on its field (aria-invalid, described
   by the line), which has focus; the mark goes when the field is typed in, or at the next Save. A refusal from the server
   stays in the line, field-less. */
function costBad(msg, field, text) {
  costClear(msg);
  sayIn(msg, text, true);
  field.setAttribute("aria-invalid", "true");
  field.setAttribute("aria-describedby", [msg.id, field.getAttribute("aria-describedby")].filter(Boolean).join(" "));
  field.addEventListener("input", () => costClear(msg), {once: true});
  field.focus();
}
function costClear(msg) {
  for (const f of document.querySelectorAll(`[aria-describedby~="${msg.id}"]`)) {
    const rest = f.getAttribute("aria-describedby").split(" ").filter(x => x !== msg.id).join(" ");
    f.removeAttribute("aria-invalid");
    if (rest) f.setAttribute("aria-describedby", rest); else f.removeAttribute("aria-describedby");
  }
}
function planForm(p) {   // a plan year typed: new (p null) or changed
  const msg = el("p", {class: "hint", id: "planMsg"}), id = f => "plan-" + f;
  const f = (k, label, v, type = "text") => el("label", {for: id(k)}, el("span", {text: label}),
    el("input", {id: id(k), type, inputmode: type === "text" ? "decimal" : null, autocomplete: "off", value: v == null ? "" : String(v), size: type === "text" ? 9 : null}));
  const form = el("div", {class: "oop-form needs-server"}, f("start", "Plan year starts", p?.start, "date"), f("deductible", "Deductible", p?.deductible),
    f("oop", "Out-of-pocket max", p?.oop), f("familyDeductible", "Family deductible (optional)", p?.familyDeductible),
    f("familyOop", "Family out-of-pocket max (optional)", p?.familyOop));
  const back = () => { planState.edit = null; keepFocus(renderCosts); $(p ? `#plan-${p.id} .plan-change` : "#planAdd")?.focus(); };
  form.append(el("button", {class: "btn primary", type: "button", text: "Save", onclick: () => {
    costClear(msg);
    const body = {start: $("#plan-start").value};
    if (!body.start) { costBad(msg, $("#plan-start"), "Choose the date the plan year starts."); return; }
    for (const k of ["deductible", "oop", "familyDeductible", "familyOop"]) {
      const a = amountIn($("#plan-" + k).value), name = $(`label[for=plan-${k}] span`).textContent.replace(/ \(optional\)/, "").toLowerCase();
      body[k] = a && a.t;
      if (a && a.wrong) { costBad(msg, $("#plan-" + k), a.wrong(name, 3000)); return; }
    }
    if (p) body.was = p.rev;   // refused when someone saved it since
    costSend(p ? `plans/${p.id}` : "plans", p ? "PUT" : "POST", body, msg, () => { planState.edit = null; summaryState.year = body.start;   // the Summary on it (#1163)
      requestAnimationFrame(() => { ($(p ? `#plan-${p.id} .plan-change` : "#planAdd") || $("#planCard h3")).focus(); announce("Plan year saved."); }); },
      p && (() => { planState.edit = (DATA.oop?.plans || []).some(x => x.id === p.id) ? p.id : null; keepFocus(renderCosts); $("#plan-start")?.focus(); }));
  }}), el("button", {class: "btn", type: "button", text: "Cancel", onclick: back}));
  return el("div", {class: "oop-edit", id: "planEdit"}, el("h4", {class: "sub", text: p ? "Change the plan year" : "Add a plan year"}), form, msg);
}
/* the plan meters of the Summary's year y (#1127; #1163: one year, the Summary's own, not the records bar's period) */
function planCard(y) {
  const o = DATA.oop || {}, plans = o.plans || [], byId_ = new Map(plans.map(p => [p.id, p]));
  const claimOf = new Map((DATA.costs || []).map(c => [c.id, c]));
  const planInfo = explainTermsButton("costs-plan", "About these words");
  const card = el("div", {class: "card ov-card", id: "planCard"}, costHead("Deductible and out-of-pocket max", {tabindex: -1}, planInfo,
    canEdit() ? el("button", {class: "btn needs-server", type: "button", id: "planAdd", "aria-expanded": planState.edit === "new", text: "Add a plan year",
      onclick: () => { planState.edit = planState.edit === "new" ? null : "new"; keepFocus(renderCosts); $("#plan-start")?.focus(); }}) : null),
    el("p", {class: "hint", text: y && y.plan != null ? "Your share, and the part toward the deductible."
      : canEdit() ? "By calendar year; add a plan year for its deductible and out-of-pocket max."
      : "By calendar year, until a plan year is added."}));   // one line (#1301), pointing to the button where there's one (#1305)
  if (planState.edit === "new") card.append(planForm(null));
  if (!y) card.append(el("p", {class: "hint", text: "No claim lists a share for you to pay yet, and no plan year is typed in."}));
  if (y) {
    const p = y.plan != null ? byId_.get(y.plan) : null, part = el("div", {id: p ? "plan-" + p.id : null, class: "mt-3"});
    // (#1163) no claim of the year says what went to the deductible: no meter at $0, the claims' silence said instead
    const none = y.claims.length > 0 && y.noSplit === y.claims.length;
    const split = y.noSplit && !none ? `${y.noSplit} of ${y.claims.length} claims ${y.noSplit === 1 ? "doesn't" : "don't"} say how much went to the deductible` : "";
    part.append(el("h4", {class: "sub", text: p ? `Plan year ${fmtD(dayTs(y.start))} to ${fmtD(dayTs(y.end))}` : !yearWhole(y) ? `${yearSpans(y)}, outside the plan years typed in` : y.start.slice(0, 4)}));
    if (p) {
      part.append(none ? planUnsaid("Deductible") : planMeter("Deductible", y.towardDeductible, p.deductible, split), planMeter("Out-of-pocket max", y.share, p.oop));
      if (p.familyDeductible != null) part.append(none ? planUnsaid("Family deductible") : planMeter("Family deductible", y.towardDeductible, p.familyDeductible, "this profile's claims only"));
      if (p.familyOop != null) part.append(planMeter("Family out-of-pocket max", y.share, p.familyOop, "this profile's claims only"));
    } else part.append(...present(el("p", {text: (none ? "" : `${usd(y.towardDeductible)} toward the deductible · `) + `${usd(y.share)} your share of claims`}),
      none || split ? el("p", {class: "hint", text: (none ? UNSAID : split) + "."}) : null));   // (append(null) writes "null")
    const cs = y.claims.map(i => claimOf.get(i)).filter(Boolean);
    if (cs.length) part.append(el("details", {class: "more"}, el("summary", {text: `The ${cs.length} claim${cs.length === 1 ? "" : "s"} counted`}),
      scrollBox({class: "tablewrap", "aria-label": "Claims counted"}, stacked(el("table", {class: "data"},
        el("thead", {}, el("tr", {}, ["Date", "Service", "Provider", "Toward the deductible", "Your share"].map((h, i) => el("th", {class: i > 2 ? "num" : null, text: h})))),
        el("tbody", {}, cs.map(c => el("tr", {}, el("td", {text: fmtD(dayTs(c.d))}), el("td", {text: c.title}), el("td", {text: c.prov || ""}),
          el("td", {class: "num", text: typeof c.ded === "number" ? usd2(c.ded) : "—"}), el("td", {class: "num", text: usd2(c.owe)})))))))));
    if (p && canEdit()) {
      const msg = el("p", {class: "hint"});
      part.append(el("div", {class: "btns my-2"}, el("button", {class: "btn plan-change needs-server", type: "button", "aria-expanded": planState.edit === p.id, text: "Change",
        onclick: () => { planState.edit = planState.edit === p.id ? null : p.id; keepFocus(renderCosts); $("#plan-start")?.focus(); }}),
        el("button", {class: "btn needs-server", type: "button", text: "Remove", onclick: async () => {
          if (await ask({title: `Remove the plan year from ${fmtD(dayTs(p.start))}?`, message: "The claims stay as they are.", action: "Remove", danger: true}))
            costSend(`plans/${p.id}`, "DELETE", null, msg, () => { if (planState.edit === p.id) planState.edit = null; summaryState.year = null;
              requestAnimationFrame(() => { ($("#planAdd") || $("#planCard h3")).focus(); announce(`Removed the plan year from ${fmtD(dayTs(p.start))}.`); }); });
        }})), msg);
      if (planState.edit === p.id) part.append(planForm(p));
    }
    card.append(part);
  }
  return card;
}
/* ---- the Summary (#1163): one plan or calendar year, picked here (not the records bar's period), with the four
   answers (your share of claims, what you paid for care, what's not yet paid, what insurance paid), the deductible
   and out-of-pocket max, and premiums, HSA and FSA on lines of their own. The year's sums are the server's
   (costplan.years: oop.py's one definition of out of pocket); arithmetic only, nothing said about them */
function summaryYears() {
  const ys = (DATA.oop || {}).years || [], today = isoDay(Date.now());
  const y = ys.find(x => x.start === summaryState.year) || ys.find(x => x.start <= today && x.end >= today) || ys.find(x => x.start <= today) || ys[0] || null;
  return [ys, y];
}
/* a day in the Summary's year: a calendar year has only the days in no plan year typed in (costplan.years) */
const inYear = (y, d) => d >= y.start && d <= y.end && (y.plan != null || !((DATA.oop || {}).plans || []).some(p => d >= p.start && d <= p.end));
const costInDates = d => state.preset === "all" || d >= isoDay(state.from) && d <= isoDay(state.to);   // the records bar's period
/* the spans of a calendar year in no plan year typed in, [[first day, last day]]: the whole year, or what a plan year that
   starts in another month leaves of it, whose claims and payments are all the year sums */
function yearLeft(y) {
  const next = (d, n) => isoDay(dayTs(d) + n * DAY), out = [];
  let from = y.start;
  for (const p of ((DATA.oop || {}).plans || []).filter(p => p.end >= y.start && p.start <= y.end).sort((a, b) => a.start.localeCompare(b.start))) {
    if (p.start > from) out.push([from, next(p.start, -1)]);
    if (p.end >= y.end) return out;
    from = next(p.end, 1);
  }
  return [...out, [from, y.end]];
}
const yearWhole = y => y.plan != null || (s => s.length === 1 && s[0][0] === y.start && s[0][1] === y.end)(yearLeft(y));
const yearSpans = y => listOf(yearLeft(y).map(([a, b]) => `${fmtD(dayTs(a))} to ${fmtD(dayTs(b))}`));
/* years whose figures can be put side by side: both whole, so of one length, and neither a day of the other's (a plan
   year from July beside a calendar year is six of its own months again) */
const yearsAlike = (a, b) => yearWhole(a) && yearWhole(b) && b.end < a.start && (a.plan != null && b.plan != null || a.start.slice(5) === b.start.slice(5));
const yearName = y => y.plan != null ? `Plan year ${fmtD(dayTs(y.start))} to ${fmtD(dayTs(y.end))}` : yearWhole(y) ? `${y.start.slice(0, 4)}, calendar year` : `${yearSpans(y)}, outside the plan years`;
/* the Summary's year, picked beside the views (#1301: it's the view's own period, not the records bar's) */
function sumYearPick() {
  const [ys, y] = summaryYears();
  return ys.length ? el("label", {class: "cost-year", for: "sumYear"}, el("span", {text: "Year"}),
    el("select", {id: "sumYear", onchange: e => { summaryState.year = e.target.value; planState.edit = null; keepFocus(renderCosts); }},
      ...ys.map(x => el("option", {value: x.start, selected: x === y || null, text: yearName(x)})))) : null;
}
function renderSummary(box) {
  const [, y] = summaryYears(), n = (k, w) => `${k} ${w}${k === 1 ? "" : "s"}`;
  // its head the year it sums (#1301), the words on how behind its ⓘ
  const card = el("div", {class: "card ov-card cost-figs", id: "sumCard"}, costHead(y ? yearName(y) : "The year's figures"),
    aboutWords({name: "the summary"}, "Your insurer's claims and the payments recorded, for one plan or calendar year, picked beside the views.",
      "Out of pocket is what care cost you: your share of the claims with no payment recorded, or what's left of it, and the payments for care, each counted once. Premiums are never in it.",
      "What went to the deductible is only known where your claims say it."));
  if (!y) { card.append(el("p", {class: "hint", text: "No claims or payments yet: they're summed here by plan or calendar year."})); box.append(card, planCard(null)); return; }
  // each figure's months as a sparkline (#1302), the year's to today; and in the line under it the change from the
  // year before it on file, to the same point in it where this year is still going, where that kind of row on file
  // reaches back to its start. Worked out from the rows as the server sums them (costplan.years): the claims' share
  // and what insurance paid, and the payments for care
  const claims = DATA.costs || [], pays = carePays(), today = isoDay(Date.now()), upTo = y.end < today ? y.end : today;
  const left = y.plan != null ? [[y.start, y.end]] : yearLeft(y), last = left.length ? [left.at(-1)[1], upTo].sort()[0] : "";   // only its own days
  const spark = (rows, val) => !left.length || last < left[0][0] ? null : costMonths(rows.filter(r => inYear(y, r.d || "")), left[0][0].slice(0, 7), last.slice(0, 7), val);
  const [ys] = summaryYears(), prev = ys[ys.indexOf(y) + 1], chg = {};
  if (prev && upTo >= y.start && yearsAlike(y, prev)) {
    const going = y.end > today, pb = going ? [isoDay(dayTs(prev.start) + dayTs(upTo) - dayTs(y.start)), prev.end].sort()[0] : prev.end;
    const vs = (going ? "the same point in " : "") + (prev.plan != null ? "the plan year before" : prev.start.slice(0, 4));
    const one = (rows, val) => reachesBack(rows, prev.start) ? costChg(sumIn(rows, y.start, upTo, val), sumIn(rows, prev.start, pb, val), vs) : null;
    Object.assign(chg, {owe: one(claims, r => r.owe), paid: one(claims, r => r.paid), pay: one(pays, r => r.counted)});
  }
  card.append(el("p", {class: "hint", text: yearWhole(y) ? `Claims and payments in the ${y.plan != null ? "plan" : "calendar"} year.`
    : `Claims and payments of ${y.start.slice(0, 4)} in no plan year typed in.`}),
    fourFigures([statTile("Your share of claims", usd(y.share), chg.owe || `from ${n(y.claimCount, "claim")}`, "sumShare", spark(claims, r => r.owe)),
      statTile("You paid for care", usd(y.paid), chg.pay || "payments recorded; premiums not included", "sumPaid", spark(pays, r => r.counted)),
      statTile("Not yet paid", usd(y.notPaid), unpaidSub(billsBeyond(d => inYear(y, d)), partsIn(d => inYear(y, d)), partPaid(d => inYear(y, d))), "sumOwed"),   // no months of its own (#1302)
      statTile("Paid by insurance", usd(y.insurancePaid), chg.paid || "per the claims", "sumIns", spark(claims, r => r.paid))]));
  { const apl = aplSumLine(DATA.appeals, claims.filter(r => inYear(y, r.d || "")), y, (DATA.oop?.bills || []).filter(b => inYear(y, b.service || ""))); if (apl) card.append(el("p", {class: "sum-apl", id: "sumAppeals", text: apl})); }   // (#1673) the year's claims' open appeals, added up
  // the plan meters next, on a phone's first screen; then premiums, the HSA and the FSA, each a line of its own
  // (#1304) in two columns the year's figures and the plan meters in the main one, premiums, HSA and FSA beside them
  costGrid(box, [card, planCard(y)], el("div", {class: "card ov-card", id: "sumMore"}, costHead("Premiums, HSA and FSA"),
    el("div", {class: "sum-lines", id: "sumLines"}, ...[["Premiums paid", y.premiums, "insurance premiums, apart from out of pocket"],
      ["Paid with an HSA", y.hsa, "tagged HSA" + tagUnpaid("HSA", d => inYear(y, d))], ["Paid with an FSA", y.fsa, "tagged FSA" + tagUnpaid("FSA", d => inYear(y, d))]].map(([l, v, s]) =>
      el("div", {class: "ov-row still"}, el("span", {class: "n", text: l}), el("span", {class: "v", text: usd(v)}), el("span", {class: "s", text: s}))))));
}
/* four figures (#1163): in a row where a quarter is wide enough, else two by two, else one under another (.stats.four) */
const fourFit = g => {
  g.sgW = figKey(g);
  g.classList.remove("two", "one");
  const wide = () => g.clientWidth && [...g.children].some(t => t.scrollWidth > t.clientWidth + 1);
  if (wide()) { g.classList.add("two"); if (wide()) g.classList.add("one"); }
};
const fourSeen = new ResizeObserver(es => { for (const e of es) {
  const g = e.target;
  if (!g.isConnected) fourSeen.unobserve(g);
  else if (figKey(g) !== g.sgW) fourFit(g);   // not again for its own height, which the fit changes
} });
document.fonts?.ready.then(() => document.querySelectorAll(".stats.four").forEach(fourFit));
/* a figure wider than its quarter (six figures at the tiles' size, #1692) puts them two a row, and one a row where two
   don't fit either, as threeFigures does for three (.stats.four.two, .one): measured as its width changes and once the fonts are in */
const fourFigures = tiles => { const g = el("div", {class: "stats four"}, ...tiles); fourSeen.observe(g); return g; };
/* ---- bills (#1128): a provider's bill typed in (owners and editors), lined up against the claim's share, worked out
   by provider, date of service and amount or chosen (server: costplan.lined_up, DATA.oop.bills), with the payments
   matched to that claim. Plain facts. Its file, when given, is saved first as a document typed in (an import of its
   own, as Sources' hand entry saves one) and opens in the drawer; never read for numbers */
const billState = {edit: null, first: false};   // the bill being typed: "new", its id, or null; first: Add a bill from the empty page
const billFacts = b => b.claim == null ? (b.none ? "No claim for this bill yet, as chosen." : "No claim found for this bill yet.")
  : Math.abs(b.amount - b.owe) < 0.005 ? "Billed matches what your plan says you owe."
  : `Billed ${usd2(b.amount)}; your plan says you owe ${usd2(b.owe)}, a difference of ${usd2(Math.abs(b.amount - b.owe))}.`;
async function billFile(file, service, provider) {   // the bill's file, saved as a document typed in: its import's id
  const pid = PROFILE.id, call = async (path, opts) => {
    const r = await api(`profiles/${pid}/${path}`, opts), j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : noAnswer(r));
    return j;
  };
  const up = (await call("uploads", {method: "POST"})).id;
  try {
    await call(`uploads/${up}/files?path=${encodeURIComponent(file.name)}`, {method: "PUT", body: file, headers: {"Content-Type": "application/octet-stream"}});
    await call(`uploads/${up}/finish`, {method: "POST"});
    return (await call("manual", {method: "POST", body: JSON.stringify({save: true, keep_duplicates: true,
      items: [{kind: "document", date: service, title: `Bill: ${provider}`, upload: String(up), file: file.name}]})})).import_id;
  } catch (e) { api(`profiles/${pid}/uploads/${up}`, {method: "DELETE"}).catch(() => {}); throw e; }
}
/* the claims a menu offers: the 40 nearest a day (today without one), and the one chosen already, however far from it */
function claimsNear(list, day, chosen) {
  const at = dayTs(day || isoDay(Date.now())), far = c => Math.abs(dayTs(c.d) - at);
  return [...list].sort((a, b) => far(a) - far(b)).filter((c, i) => i < 40 || String(c.id) === chosen);
}
function billForm(b) {   // a bill typed: new (b null) or changed
  const msg = el("p", {class: "hint", id: "billMsg"}), id = f => "bill-" + f;
  const f = (k, label, v, type = "text", more = {}) => el("label", {for: id(k)}, el("span", {text: label}),
    el("input", {id: id(k), type, autocomplete: "off", value: v == null ? "" : String(v), ...more}));
  const chosen = b && b.match === "marked" ? String(b.claim) : b && b.none ? "0" : "-1";
  const offered = (day, now) => [el("option", {value: "-1", text: b && b.match === "auto" ? "Work it out (matched now)" : "Work it out"}),
    el("option", {value: "0", text: "No claim yet", selected: now === "0" || null}),
    ...claimsNear((DATA.costs || []).filter(c => c.id != null && byId.get(c.id)), day, now).map(c => el("option", {value: String(c.id), selected: now === String(c.id) || null,
      text: `${fmtD(dayTs(c.d))} · ${c.prov || c.title} · billed ${usd2(c.billed)} · your share ${usd2(c.owe)}`}))];
  const claim = el("select", {id: id("claim")}, ...offered(b?.service, chosen));
  const file = el("input", {id: id("file"), type: "file", accept: ".pdf,.png,.jpg,.jpeg", "aria-labelledby": `${id("file-cap")} ${id("file-b")}`}),
    picked = el("span", {class: "bill-file-name", "aria-live": "polite"});
  file.addEventListener("change", () => { picked.textContent = file.files[0]?.name || ""; });
  const form = el("div", {class: "oop-form needs-server"}, f("service", "Date of service", b?.service, "date"), f("provider", "Provider", b?.provider, "text", {size: 24}),
    f("amount", "Amount billed", b?.amount, "text", {inputmode: "decimal", size: 9}), f("due", "Due (optional)", b?.due, "date"),
    el("label", {for: id("claim")}, el("span", {text: "Its claim"}), claim),
    // its file: the app's own picker (.btn.pick), named by what it's for and the button, the file chosen beside it
    el("div", {class: "bill-file"}, el("span", {id: id("file-cap"), text: b?.file != null ? "Replace its file (optional)" : "The bill's file (optional)"}),
      el("div", {}, el("label", {class: "btn pick", id: id("file-b")}, "Choose a file…", file), picked)));
  // the claims offered are those around the date of service typed; the one picked stays
  form.querySelector("#bill-service").addEventListener("change", e => claim.replaceChildren(...offered(e.target.value, claim.value)));
  const drop = b?.file != null ? el("label", {class: "toggle"}, el("input", {type: "checkbox", id: id("drop")}), "Remove its file") : null;
  if (drop) form.append(drop);
  const back = () => { billState.edit = null; billState.first = false; keepFocus(renderCosts);   // from the empty page: back to it
    ($(b ? `#bill-${b.id} .bill-change` : "#billAdd") || $("#billFirst"))?.focus(); };
  let busy = false;   // (#1228) a Save at a time: another click waits for this one, its file taken back if it was refused
  form.append(el("button", {class: "btn primary", type: "button", text: "Save", onclick: async ev => {
    if (busy) return;
    busy = true;
    ev.currentTarget.setAttribute("aria-disabled", "true");
    try { await billSave(); } finally { busy = false; $("#billEdit .btn.primary")?.removeAttribute("aria-disabled"); }
  }}), el("button", {class: "btn", type: "button", text: "Cancel", onclick: back}));
  async function billSave() {
    costClear(msg);
    const a = amountIn($("#bill-amount").value), body = {service: $("#bill-service").value, provider: $("#bill-provider").value.trim(), amount: a && a.t,
      due: $("#bill-due").value || null, claim: +claim.value, drop_file: !!$("#bill-drop")?.checked};
    if (a && a.wrong) { costBad(msg, $("#bill-amount"), a.wrong("amount billed", 1240)); return; }
    // (#1228) what the server needs, before the file is sent: it was saved as a document first, then again on each Save
    const missing = [["service", "Choose the date of service."], ["provider", "Type who the bill is from."], ["amount", "Type the amount billed."]]
      .find(([k]) => body[k] == null || body[k] === "");
    if (missing) { costBad(msg, $("#bill-" + missing[0]), missing[1]); return; }
    const file = $("#bill-file").files[0];
    if (file) {
      sayIn(msg, "Saving the bill's file…");
      try { body.file_import = await billFile(file, body.service, body.provider); }
      catch (e) { sayIn(msg, "The bill's file wasn't saved: " + e.message, true); return; }
    }
    if (b) body.was = b.rev;   // (#1563) refused when someone saved it since
    const saved = await costSend(b ? `bills/${b.id}` : "bills", b ? "PUT" : "POST", body, msg, () => { billState.edit = null;
      requestAnimationFrame(() => { ($(b ? `#bill-${b.id} .bill-change` : "#billAdd") || $("#billCard h3")).focus(); announce("Bill saved."); }); },
      b && (() => { billState.edit = (DATA.oop?.bills || []).some(x => x.id === b.id) ? b.id : null; keepFocus(renderCosts); $("#bill-service")?.focus(); }));
    // the bill refused: its file's import taken back before the next Save can start, so it doesn't add a second copy
    // (#1228); its refusal stays said, and if the file can't be taken back, that too. Not when the server wasn't
    // reached: the bill may have been saved with it
    if (saved === false && body.file_import != null) {
      const refused = msg.textContent;
      const undone = await api(`profiles/${PROFILE.id}/imports/${body.file_import}/undo`, {method: "POST"}).then(r => r.ok, () => false);
      if (!undone) sayIn(msg, `${refused} Its file was saved as a document all the same and couldn't be taken back: undo it under ` +
        "Sources → Import history before you save again, or the bill will have it twice.", true);
    }
  }
  return el("div", {class: "oop-edit", id: "billEdit"}, el("h4", {class: "sub", text: b ? "Change the bill" : "Add a bill"}), form, msg);
}
function billCard() {
  const all = (DATA.oop || {}).bills || [], list = all.filter(b => costInDates(b.service));
  if (!all.length && !canEdit()) return null;
  const card = el("div", {class: "card ov-card", id: "billCard"}, costHead("Bills", {tabindex: -1},
    canEdit() ? el("button", {class: "btn needs-server", type: "button", id: "billAdd", "aria-expanded": billState.edit === "new", text: "Add a bill",
      onclick: () => { billState.edit = billState.edit === "new" ? null : "new"; keepFocus(renderCosts); $("#bill-service")?.focus(); }}) : null),
    el("p", {class: "hint", text: "A bill beside what your plan says you owe."}),
    aboutWords("Each bill is lined up with the claim of the same provider and date of service, and what that claim says you owe."));
  if (billState.edit === "new") card.append(billForm(null));
  if (!list.length) card.append(emptyState(all.length ? "No bill in this period." : "No bills typed in yet.", null, {cls: ""}));   // (#494)
  const disputes = aplBills();   // (#1673, claim appeals 3) each bill's latest dispute, once
  for (const b of list) {
    const dsp = disputes.get(b.id) || null;
    const c = b.claim != null ? byId.get(b.claim) : null, msg = el("p", {class: "hint"});
    const lines = [billFacts(b)];
    if (b.claim != null) lines.push(`Billed ${usd2(b.amount)} · owed per plan ${usd2(b.owe)} · paid so far ${usd2(b.paid)}${b.payments.length ? ` (${b.payments.length} payment${b.payments.length === 1 ? "" : "s"})` : ""}`,
      `Claim of ${c ? fmtD(dayTs(c.t)) : "—"}${c ? `: ${c.title}` : ""}, ${b.match === "auto" ? "matched by provider, date and amount" : "chosen by hand"}.`);
    else if (b.payments.length) {   // no claim: paid by the payments matched to the bill itself (#1193, #1355)
      const ps = (DATA.outOfPocket || {}).payments || [], p = b.payments.length === 1 ? ps[b.payments[0]] : null;
      lines.push(`Paid ${usd2(b.paid)} of ${usd2(b.amount)}${p ? ` on ${fmtD(dayTs(p.d))}` : ` in ${b.payments.length} payments`}${b.left >= 0.005 ? `; ${usd2(b.left)} not yet paid` : ""}.`,
        b.payments.length === 1 ? "The payment matched by provider, amount and date." : "Payments to the provider that add up to the bill.");
    } else lines.push("Not yet paid: no payment matched to it. A payment is matched by its provider, amount and date; if you paid a different amount, change the bill's amount.");
    if (b.due) lines.push(`Due ${fmtD(dayTs(b.due))}.`);
    const part = el("div", {id: "bill-" + b.id, class: "mt-3 bill-lines"}, el("h4", {class: "sub"}, `${b.provider}, ${fmtD(dayTs(b.service))} · ${usd2(b.amount)}`,
      dsp ? [" ", el("span", {class: "badge apl-badge", text: aplBillChip(dsp)})] : null),   // (claim appeals 3) its dispute's state, in words
      ...lines.map((l, i) => el("p", {class: i ? "hint" : null, text: l})));
    const btns = el("div", {class: "btns my-2"});
    if (b.file != null && byId.get(b.file)) btns.append(el("button", {class: "btn", type: "button", text: "Open the bill", onclick: () => openEvent(byId.get(b.file))}));
    if (c) btns.append(el("button", {class: "btn", type: "button", text: "Open claim", onclick: () => openEvent(c)}));
    // (claim appeals 3) its latest dispute, every member's; a new one, an owner's or an editor's (Remove stays last, #1204)
    if (dsp) btns.append(el("button", {class: "btn", type: "button", text: "Open the dispute", onclick: () => drawerGuard(() => openAppeal(dsp.id))}));
    if (canEdit()) btns.append(el("button", {class: "btn needs-server", type: "button", text: "Dispute this bill…", onclick: () => aplForm(null, {bill: b.id})}));
    if (canEdit()) btns.append(el("button", {class: "btn bill-change needs-server", type: "button", "aria-expanded": billState.edit === b.id, text: "Change",
      onclick: () => { billState.edit = billState.edit === b.id ? null : b.id; keepFocus(renderCosts); $("#bill-service")?.focus(); }}),
      el("button", {class: "btn needs-server", type: "button", text: "Remove", onclick: async () => {
        if (await ask({title: `Remove the bill from ${b.provider}?`, message: "Its file, if it has one, stays among the records' documents." + (dsp ? " Its dispute stays, listed under Bill disputes." : ""), action: "Remove", danger: true}))
          costSend(`bills/${b.id}`, "DELETE", null, msg, () => { if (billState.edit === b.id) billState.edit = null;
            const at = [...document.querySelectorAll("#billCard .bill-lines")].findIndex(x => x.id === "bill-" + b.id);
            requestAnimationFrame(() => {   // focus on the next bill's Remove, else the one before's, else Add a bill (#1204)
              focusNear([...document.querySelectorAll("#billCard .bill-lines")], Math.max(at, 0), ".btns button:last-child", $("#billAdd") || $("#billCard h3"));
              announce(`Removed the bill from ${b.provider}.`); }); });
      }}));
    if (btns.childNodes.length) part.append(btns);
    part.append(msg);
    if (billState.edit === b.id) part.append(billForm(b));
    card.append(part);
  }
  return card;
}
/* ---- the tax-year report (#1136): a tax year's payments as one zip, a PDF summary, a CSV and the receipts
   (server/taxreport.py). The year is the calendar year, or from the month the profile's setting costs.taxStart says
   (owners and editors change it here); its preview (total, how many, how many without a receipt) is the server's,
   so it's exactly what the zip holds. Facts only, with a word to check what counts with a tax adviser */
const taxState = {year: null, seen: {}, of: []};   // the year picked; previews by "year/month", of the records in of
/* the previews fetched, for the records as they are now (#1199): any change to the payments or bills puts in new
   records (store.js storeRecords) or a new out-of-pocket part (storePut "oop"), and the previews of the old are
   dropped, so the line never says other figures than the zip */
const taxSeen = () => {
  if (taxState.of[0] !== DATA || taxState.of[1] !== DATA.oop) { taxState.of = [DATA, DATA.oop]; taxState.seen = {}; }
  return taxState.seen;
};
const taxStart = () => Math.min(12, Math.max(1, Math.round(+(CFG.costs || {}).taxStart || 1)));
const taxYearOf = (d, m) => +d.slice(0, 4) - (+d.slice(5, 7) < m ? 1 : 0);
const taxLabel = (y, m) => m === 1 ? String(y) : `${y}–${String(y + 1).slice(2)}`;
const MONTH_NAMES = Array.from({length: 12}, (_, i) => new Date(2026, i, 15).toLocaleDateString("en-US", {month: "long"}));
async function taxPreview(y, m) {
  const k = `${y}/${m}`, out = $("#taxSays"), seen = taxSeen();
  if (!seen[k]) {
    try {
      const r = await api(`profiles/${PROFILE.id}/costs/tax-report?year=${y}&preview=1`), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `${r.status}`);
      seen[k] = j;
    } catch (e) { if (out && seen === taxSeen()) sayIn(out, "Couldn't get the year's figures: " + e.message, true); return; }
  }
  const j = seen[k];
  if (!out || taxState.year !== y || taxStart() !== m || seen !== taxSeen()) return;   // another picked since, or the records changed (its own preview follows)
  const n = k => `${k} payment${k === 1 ? "" : "s"}`;   // for care and for premiums apart, then both (#1163)
  out.textContent = `${fmtD(dayTs(j.from))} to ${fmtD(dayTs(j.to))}: ${usd2(j.care)} for care in ${n(j.careCount)} · ${usd2(j.premiums)} for premiums in ${n(j.premiumCount)}`
    + ` · ${usd2(j.total)} in ${n(j.count)} in all · ${j.receipts} with a receipt · ${j.missing} without one.`;
}
function taxCard() {
  const m = taxStart(), ys = [...new Set(oopRows().filter(r => r.type === "pay" && r.dup == null && r.d).map(r => taxYearOf(r.d, m)))].sort((a, b) => b - a);
  if (!ys.length) return null;
  if (!ys.includes(taxState.year)) taxState.year = ys[0];
  const y = taxState.year;
  const year = el("select", {id: "taxYear", onchange: e => { taxState.year = +e.target.value; keepFocus(renderCosts); }},
    ...ys.map(v => el("option", {value: String(v), selected: v === y || null, text: taxLabel(v, m)})));
  const month = canEdit() ? el("select", {id: "taxMonth", class: "needs-server", onchange: async e => {
    const v = +e.target.value, msg = $("#taxSays");
    try {
      const r = await api(`profiles/${PROFILE.id}/settings/costs.taxStart`, {method: "PUT", body: JSON.stringify({value: v})}), j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `${r.status}`);
      CFG.costs = {...CFG.costs, taxStart: v}; taxState.year = null; keepFocus(renderCosts); $("#taxMonth")?.focus(); announce("Tax year start saved.");
    } catch (x) { sayIn(msg, "Couldn't save it: " + x.message, true); }
  }}, ...MONTH_NAMES.map((n, i) => el("option", {value: String(i + 1), selected: i + 1 === m || null, text: n}))) : null;
  const card = el("div", {class: "card ov-card", id: "taxCard"}, costHead("Tax-year report", {tabindex: -1}),
    el("p", {class: "hint", text: "A tax year's payments in one zip."}),
    aboutWords("To keep, or to give your tax adviser.", "The zip holds a printable summary, a spreadsheet (CSV) of every payment and the receipts on file, each named by its row.",
      "It says what was paid, when and to whom; what counts for taxes, check with a tax adviser."),
    el("div", {class: "oop-form"}, el("label", {for: "taxYear"}, el("span", {text: "Tax year"}), year),
      month ? el("label", {for: "taxMonth"}, el("span", {text: "Tax year starts in"}), month) : el("p", {class: "hint", text: `The tax year starts in ${MONTH_NAMES[m - 1]}.`}),
      el("a", {class: "btn primary needs-server", id: "taxGet", href: `api/profiles/${PROFILE.id}/costs/tax-report?year=${y}`, download: "", text: "Download the zip"})),
    el("p", {id: "taxSays", class: "my-2", role: "status", text: "Adding up the year…"}));
  requestAnimationFrame(() => taxPreview(y, m));
  return card;
}
/* ---- a card of a view, found from the command palette (#1127, #1128, #1136: its Plan years, Bills and Tax-year
   report, palette.js TAB_VIEWS): its view opened, focus on its heading, the card's h3 (#1301). Each card is in the view it belongs to
   (#1163: the plan years in the Summary, bills and the report in Payments and bills), so nothing says "further down" */
const COST_CARDS = {plan: ["summary", "planCard"], bill: ["paid", "billCard"], tax: ["paid", "taxCard"]};
function costJump(k) {
  const [view, id] = COST_CARDS[k];
  if (costState.view !== view) { costState.view = view; hideTip(); renderCosts(); save(); tabAddress(true); }
  const h = $(`#${id} h3`);
  if (h) { h.scrollIntoView({block: "center", behavior: smoothly()}); h.focus({preventScroll: true}); }
}
/* ---- the charts (#300), on the chart kit (chartkit.js): its scales, value grid, time axis, crosshair and pinned
   readout; their gutters, rows and offsets grow with larger text (ckK, #633). Money on a value axis: "$30K", "$2.5K",
   never rounded to another gridline's (#654) */
const usdAxis = v => v >= 1e6 ? `$${ckNum(v / 1e6)}M` : v >= 1e3 ? `$${ckNum(v / 1e3)}K` : `$${ckNum(v)}`;
/* the value gutter: as wide as the widest of these numbers */
const costGutter = vals => Math.max(...vals.map(v => labelW(usdAxis(v), ""))) + 12;
function drawPaidCum(svg, claimRows, payRows) {
  const pts = [...claimRows.filter(r => r.owe).map(r => ({d: r.d, a: r.owe, s: 0})), ...payRows.map(r => ({d: r.d, a: r.amount, s: 1}))].sort((a, b) => a.d.localeCompare(b.d));
  if (!pts.length) { svg.replaceChildren(); svg.removeAttribute("tabindex"); return; }   // nothing to step through: no tab stop (#652)
  const t0 = dayTs(pts[0].d), t1 = Math.max(dayTs(pts.at(-1).d), t0 + 30 * DAY);
  const series = [[], []], acc = [0, 0];
  for (const p of pts) { acc[p.s] += p.a; series[p.s].push([dayTs(p.d), acc[p.s]]); }
  // money is a measure, not a kind of record (#301): your share in --measure, what was paid in the second series' (#1265)
  const color = ["var(--measure)", SERIES2], label = ["Your share", "Bills paid"], ends = label.map((l, i) => `${l} ${usd(acc[i])}`);
  const max = Math.max(1, acc[0], acc[1]) * 1.08, vals = niceTicks(0, max, 4), k = ckK();
  const w = Math.max(240, svg.parentElement.clientWidth - 32), endW = Math.max(...ends.map(t => labelW(t, "cum-end"))) + 25;
  const narrow = w < 560 || w - endW < 360, L = costGutter(vals), R = w - (narrow ? 10 : endW + 8);   // 240: fits 320 px (#202)
  const T = narrow ? 34 * k : 10 * k, B = T + (narrow ? 140 : 164), h = B + ckAxisH(2);   // 210 at the usual size, as made (#473)
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("height", h); svg._geom = {L, R, T, B, w};
  const x = ckScale(t0, t1, L, R), y = ckScale(0, max, B, T), g = [];
  ckGrid(g, y, vals, L, R, usdAxis);
  ckAxis(g, ckTimeTicks(t0, t1, x, w), L, R, B, B + 16);
  series.forEach((s, i) => {
    if (!s.length) return;
    let dp = `M${x(t0)},${y(0)}`;
    for (const [t, v] of s) dp += `H${x(t)}V${y(v)}`;
    g.push(el("svg:path", {d: dp + `H${x(t1)}`, fill: "none", stroke: color[i], "stroke-width": 2, "stroke-linejoin": "round"}));
    // its end label: the text in ink and a short line key in the series' colour before it, so the colour is on the
    // mark, not the text (#250: orange and green text were under 4.5:1). Narrow, the two stack above the chart.
    const lx = narrow ? 4 : R + 8, ly = narrow ? (11 + i * 14) * k : y(acc[i]) + 4 * k + (i && Math.abs(y(acc[0]) - y(acc[1])) < 14 * k ? 14 * k : 0);
    g.push(el("svg:line", {class: "cum-key", x1: lx, x2: lx + 12, y1: ly - 4 * k, y2: ly - 4 * k, stroke: color[i], "stroke-width": 2.5, "stroke-linecap": "round"}),
      el("svg:text", {class: "cum-end", x: lx + 17, y: ly, text: ends[i]}));
  });
  // the crosshair and the readout pinned over it (ckTip), by pointer, or stepped through each change from the keyboard
  const at = (s, t) => { let v = 0; for (const [tt, vv] of s) { if (tt <= t) v = vv; else break; } return v; };
  const cross = ckCross(T, B), hit = el("svg:rect", {x: L, y: T, width: R - L, height: B - T, fill: "transparent"});
  const show = t => {
    if (t == null) { ckCrossAt(cross, null); return hideTip(); }
    t = Math.max(t0, Math.min(t1, t)); ckCrossAt(cross, x(t));
    const a = at(series[0], t), b = at(series[1], t), rows = [el("div", {class: "v", text: fmtD(t)}),
      el("div", {class: "s"}, el("span", {class: "k", style: {background: color[0]}}), `Your share so far ${usd(a)}`),
      el("div", {class: "s"}, el("span", {class: "k", style: {background: color[1]}}), `Bills paid so far ${usd(b)}`),
      el("div", {class: "s", text: `Difference ${usd(a - b)}`})];
    ckTip(svg, x(t), rows);
    return tipWords(rows);
  };
  hit.addEventListener("pointermove", ev => { const r = svg.getBoundingClientRect(); show(x.inv((ev.clientX - r.left) * (w / r.width))); });
  hit.addEventListener("pointerleave", () => show(null));
  g.push(cross, hit);
  svg.replaceChildren(...g);
  const days = [...new Set(series.flat().map(p => p[0]))].sort((p, q) => p - q);
  chartKeys(svg, `Your share and the bills you paid, running totals: ${days.length} dates from ${fmtD(days[0])} to ${fmtD(days.at(-1))}. Left and right arrow keys step through them. The table lists them by month.`,
    () => days, show, () => show(null));
}
function groupCosts(rows, keyFn) {
  const m = new Map();
  for (const r of rows) {
    const k = keyFn(r); const g = m.get(k) || {key: k, n: 0, billed: 0, paid: 0, owe: 0, first: r.d, last: r.d};
    g.n++; g.billed += r.billed || 0; g.paid += r.paid || 0; g.owe += r.owe || 0;
    if (r.d < g.first) g.first = r.d; if (r.d > g.last) g.last = r.d; m.set(k, g);
  }
  return [...m.values()].sort((a, b) => (b.paid + b.owe) - (a.paid + a.owe));
}
/* a type of care, a provider or a drug picked: the claims drawn again and scrolled to, focus on their heading, in
   sight, not left on the row above the screen (#462, as Body's tiles do, #455) */
function toClaims() {
  keepFocus(renderCosts);
  const t = $("#costTable"); t.scrollIntoView({behavior: smoothly()}); t.querySelector("h3").focus({preventScroll: true});
}
function barList(card, groups, onPick, active) {
  const max = Math.max(1, ...groups.map(g => g.paid + g.owe));
  for (const g of groups) {
    const w1 = g.paid / max * 100, w2 = g.owe / max * 100;
    card.append(el("div", {class: "ov-row", ...pressable(() => onPick(g.key)),   // picked, as What you paid's (#456)
      "aria-pressed": active === undefined ? null : active === g.key,   // a type of care picked filters the claims (#202)
      "data-tip": `${g.key}: ${claimsWord(g.n)} · billed ${usd(g.billed)} · paid by insurance ${usd(g.paid)} · your share ${usd(g.owe)}`},
      el("span", {class: "n", text: g.key}),
      el("span", {class: "v", text: usd(g.paid + g.owe)}),
      // the bars across the row, on one scale for every row, and the note whole under them (#481: beside them, the
      // largest's bar squeezed its note to two lines, and bars sized to what each note left didn't compare)
      el("span", {class: "s cost-bars"},
        el("span", {class: "cost-bar-run"},
          el("span", {class: "cost-bar", style: {width: w1 + "%", background: OTHER, borderRadius: w2 > 0.3 ? "2px 0 0 2px" : null}}),
          w2 > 0.3 ? el("span", {class: "cost-bar", style: {width: w2 + "%", background: "var(--measure)", borderRadius: "0 2px 2px 0"}}) : null),
        el("span", {class: "cost-bar-note", text: `${g.n} claim${g.n === 1 ? "" : "s"}${g.owe >= 1 ? ` · your share ${usd(g.owe)}` : ""}`}))));
  }
}
/* the claims by month or year (by), every one from the first shown to the last, as two plots over one time axis (#300):
   your share on a scale of its own, in --measure, so a month's share reads even beside insurance's thousands; under it
   what insurance paid, in the data's grey (--other, #1265), for context. A hospital stay's months shaded in both, the milestones named over the top
   (#1303); a month's figures by pointer or the arrow keys, its slot marked in both */
function drawCostBars(svg, rows, by = "month") {
  if (!rows.length) { svg.replaceChildren(); svg.removeAttribute("tabindex"); return; }   // nothing to step through: no tab stop (#652)
  const months = costBuckets(rows, by), yearly = by === "year", keys = [...months.keys()], k = ckK();
  const start = key => dayTs(key + (yearly ? "-01-01" : "-01")), ts = keys.map(start);
  { const d = zdate(ts.at(-1)); if (yearly) d.setFullYear(d.getFullYear() + 1); else d.setMonth(d.getMonth() + 1); ts.push(d.getTime()); }
  const val = (i, f) => months.get(keys[i])[f], top = f => Math.max(1, ...keys.map((_, i) => val(i, f))) * 1.08;
  const vO = niceTicks(0, top("owe"), 4), vP = niceTicks(0, top("paid"), 2);
  const w = Math.max(240, svg.parentElement.clientWidth - 32), L = costGutter([...vO, ...vP]), R = w - 10;   // 240: fits 320 px (#202)
  const x = ckScale(ts[0], ts.at(-1), L, R), half = (ts[1] - ts[0]) / 2, g = [];
  // the profile's milestones named over the share plot (ckFlagNames, as ckSolo's), a dashed rule down through both
  // plots at each, so a peak in a treatment month has its name beside it (#1303)
  const ms = MILESTONES.map(m => [dayTs(m.date), m.label]).filter(([t]) => t >= ts[0] && t < ts.at(-1));
  const T0 = ms.length ? ckFlagNames(g, ms.map(([t, n]) => ({x: x(t), text: n, title: `${n} · ${fmtD(t)}`})), L, R, 2 * k) + 4 * k : 0;
  const T1 = T0 + 24 * k, B1 = T1 + 110, T2 = B1 + 32 * k, B2 = T2 + 56;
  const tk = ckTimeTicks(ts[0] - DAY, ts.at(-1) - half, t => x(t + half), w, yearly ? 365 : 28), h = B2 + ckAxisH(tk.rows);   // a label under its bar, mid-slot
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`); svg.setAttribute("height", h); svg._geom = {L, R, T: T1, B: B2, w, B1};   // B1: the share plot's foot (#1303)
  const yO = ckScale(0, top("owe"), B1, T1), yP = ckScale(0, top("paid"), B2, T2);
  keys.forEach((key, i) => {   // hospital stays as shaded slots
    const a = isoDay(ts[i]), b = isoDay(ts[i + 1] - DAY);
    if (STAYS.some(s => isoDay(s.ts) <= b && isoDay(s.te) >= a)) for (const [t, b] of [[T1, B1], [T2, B2]]) g.push(el("svg:rect", {x: x(ts[i]), y: t, width: x(ts[i + 1]) - x(ts[i]), height: b - t, fill: "var(--stay)"}));
  });
  for (const [t] of ms) g.push(el("svg:line", {class: "msmark", x1: x(t), x2: x(t), y1: T0 - 2 * k, y2: B2}));
  ckUnit(g, "Your share", T1 - 10 * k); ckGrid(g, yO, vO, L, R, usdAxis); ckFoot(g, L, R, B1);
  ckUnit(g, "Paid by insurance", T2 - 10 * k); ckGrid(g, yP, vP, L, R, usdAxis);
  ckAxis(g, tk, L, R, B2, B2 + 16);
  const mid = i => (x(ts[i]) + x(ts[i + 1])) / 2;
  keys.forEach((key, i) => {   // a bar a slot, 24 px at most, rounded at its end (2 px), from its plot's foot
    const bw = Math.max(2, Math.min(24, (x(ts[i + 1]) - x(ts[i])) * .7));
    for (const [f, y, B, fill] of [["owe", yO, B1, "var(--measure)"], ["paid", yP, B2, OTHER]]) {
      const v = val(i, f); if (v > 0) g.push(el("svg:rect", {x: mid(i) - bw / 2, y: Math.min(B - 1, y(v)), width: bw, height: Math.max(1, B - y(v)), rx: Math.min(2, bw / 2), fill}));
    }
  });
  const say = i => yearly ? keys[i] : zdate(ts[i] + 14 * DAY).toLocaleDateString(undefined, {month: "long", year: "numeric"});
  const cross = ckCross(T1, B2), hit = el("svg:rect", {x: L, y: T1, width: R - L, height: B2 - T1, fill: "transparent"});
  const show = t => {
    const i = t == null ? -1 : ts.findLastIndex(s => s <= t);
    if (i < 0 || i >= keys.length) { ckCrossAt(cross, null); return hideTip(); }
    ckCrossAt(cross, mid(i));
    const m = months.get(keys[i]), rows = [el("div", {class: "v", text: say(i)}),
      el("div", {class: "s"}, el("span", {class: "k", style: {background: "var(--measure)"}}), `Your share ${usd(m.owe)}`),
      el("div", {class: "s"}, el("span", {class: "k", style: {background: OTHER}}), `Paid by insurance ${usd(m.paid)}`),
      el("div", {class: "s", text: `${claimsWord(m.n)} · billed ${usd(m.billed)}`}),
      ...ms.filter(([t]) => t >= ts[i] && t < ts[i + 1]).map(([t, n]) => el("div", {class: "s", text: `${n}, ${fmtD(t)}`}))];   // a milestone in it, named
    ckTip(svg, mid(i), rows);
    return tipWords(rows);
  };
  hit.addEventListener("pointermove", ev => { const r = svg.getBoundingClientRect(); show(x.inv((ev.clientX - r.left) * (w / r.width))); });
  hit.addEventListener("pointerleave", () => show(null));
  g.push(cross, hit);
  svg.replaceChildren(...g);
  chartKeys(svg, `${yearly ? "Yearly" : "Monthly"} insurance costs: your share, and what insurance paid, for ${keys.length} ${yearly ? "years" : "months"} from ${say(0)} to ${say(keys.length - 1)}. Left and right arrow keys step through them. The table lists them.`,
    () => ts.slice(0, -1), show, () => show(null));
}
