/* Sanguity · the medication timeline (#50): each medication as spans, with its dose changes and pharmacy fills.
   The records (GET api/profiles/{pid}/data) list them as DATA.medications = [{name, key, rxnorm, spans: [{from, to,
   open, stopped, dose, title, status, prescriber, sources, ids, rxnorm}], changes: [{t, from, to, id}], fills: [{t,
   id, title, pharmacy, supply}], start, stop}] (server/medications.py works them out from the med and rx events).
   On the Timeline the Medications lane draws one row per medication: a bar for each span (a new shade where the
   dose changes), a cap where the records say it stopped, an arrow where they give no end, and a tick for each fill.
   On Labs the same rows can be shown once, on the event track over the charts (#294; the "Medications" tick box, off until ticked).
   It shows what the records say, never whether a dose or a gap is right. Every date goes through dates.js.
   Its schedule (#1094, with #162's reminders, server/med_reminders.py): DATA.reminders = [{id, med (the medication's
   key), name, times, amounts, days, from, until, tz, asneeded, dose, on (Remind me), by, at}], its lines, set in a
   medication's drawer by owners and editors for a current medication; those with Remind me on listed by the calendar
   feed (Sharing → Calendar feed) as repeating events; the drawer says when one has ended.
   The medication log (#235, medlog.js) adds its doses to the drawer (medLogSection) and as marks on each span in the
   Timeline's lane (medLaneDoses).
   Its formatters mrTime, mrAmt and mrNum are doserow.js's (household 2), loaded before it.
   Plain script, loaded in order by index.html after journal.js; all files share one global scope. */
"use strict";
let MEDS = [];   // the medications
/* the medication whose history the drawer shows (openMedication marks the drawer with its key; drawerHead, drawing
   anything else there, takes the mark away), or null: not a listing or a fill of it, which have its name (#417) */
const medShown = () => drawer.classList.contains("open") && drawer.dataset.med != null && MEDS.find(m => m.key === drawer.dataset.med) || null;

function medsLoad() {
  MEDS = (Array.isArray(DATA.medications) ? DATA.medications : []).filter(m => m && Array.isArray(m.spans) && Array.isArray(m.fills)).map((m, i) => {
    const spans = m.spans.filter(s => s && /^\d{4}-\d{2}-\d{2}$/.test(s.from || "")).map(s => ({...s, ts: dayTs(s.from), te: s.to ? dayTs(s.to) : null}));
    const fills = m.fills.filter(f => f && /^\d{4}-\d{2}-\d{2}$/.test(f.t || "")).map(f => ({...f, ts: byId.get(f.id)?.ts ?? dayTs(f.t)}));
    const words = [m.name, ...spans.flatMap(s => [s.title, s.dose, s.prescriber]), ...fills.map(f => f.title), ...(m.rxnorm || []), "medication"];
    // (#1092) what the records list of one you changed, its spans as they were
    const listed = m.listed && Array.isArray(m.listed.spans) ? {...m.listed, spans: m.listed.spans.filter(s => s && /^\d{4}-\d{2}-\d{2}$/.test(s.from || "")).map(s => ({...s, ts: dayTs(s.from), te: s.to ? dayTs(s.to) : null}))} : null;
    return {...m, i, spans, fills, listed, changes: Array.isArray(m.changes) ? m.changes : [], _q: words.filter(Boolean).join(" ").toLowerCase()};
  });
}
/* where a span ends on screen: its last day, or today when the records give no end */
const medEnd = s => s.still ? s.until ? dayTs(s.until) : Math.max(s.ts, Date.now()) : s.te ?? Math.max(s.ts, Date.now());
const medFrom = m => Math.min(...m.spans.map(s => s.ts), ...m.fills.map(f => f.ts));
/* (refill 1) its fills but a pharmacy claim the insurer denied or replaced (void, medications.history): never its last
   fill, its count or a days' supply; its tick still drawn, and its history still lists it. A copy from before has no void */
const medFillSays = f => f.void === "denied" ? "Claim denied" : f.void === "replaced" ? "Claim replaced" : f.supply ? `${f.supply} days’ supply` : "";
const medKept = m => m.fills.filter(f => !f.void);
const medTo = m => Math.max(...m.spans.map(medEnd), ...m.fills.map(f => f.ts), ...medKept(m).map(f => f.ts + (f.supply || 0) * DAY));
/* q: the Timeline's search; the Labs charts show every medication, whatever was searched there (#192) */
const medsShown = (a, b, q = state.q) => MEDS.filter(m => (m.spans.length || m.fills.length) && medTo(m) >= a && medFrom(m) <= b && (!q || m._q.includes(q)));
/* "5 Jan 2026 – 3 Mar 2026", "5 Jan 2026 – no end in the records", "stopped 5 Jan 2026 (no start or end date)" */
function medSpanWhen(s) {
  if (s.open || (s.still && !s.until)) return `${fmtD(s.ts)} – no end in the records`;
  if (s.still) return `${fmtD(s.ts)} – ${fmtD(dayTs(s.until))}`;
  if (s.stopped && s.to === s.from) return `${fmtD(s.ts)} · listed as ${(s.status || "stopped").toLowerCase()}, no end date`;
  return `${fmtD(s.ts)} – ${fmtD(s.te)}`;
}
const medSpanSays = s => [s.title, s.dose].filter(Boolean).join(" · ");

/* ---------------------------------------------------------------- one row per medication, drawn by kind of mark */
const MED_ROW = 18;
/* (#1289) drawn by the chart kit's lane (chartkit.js ckLane), as the Medications tab's card, the Timeline's lane and Labs'
   layer all draw it: its shades, ticks and marks from app.css's classes, never a fill here. selectable: its marks open
   what they are (the Medications tab, the Timeline), its doses logged on its spans (medlog.js, #235) */
function medRow(g, m, x, y, L, R, opts = {}) {
  const st = (opts.selectable ? "ev" : "") + (opts.selectable && !opts.here && medShown() === m ? " sel" : "");   // here: in its own drawer (#1290)
  ckLane(g, [{y,
    spans: m.spans.map((s, n) => ({ts: s.ts, te: medEnd(s), alt: n % 2 === 1, change: n > 0 && m.changes.some(c => c.t === s.from), stop: s.stopped, open: s.open,
      cls: st, attrs: {"data-med": m.i, "data-span": n}})),
    doses: opts.selectable ? medLaneDoses(m) : [],
    fills: m.fills.map(f => ({ts: f.ts, te: f.supply && !f.void ? f.ts + f.supply * DAY : null, cls: (opts.selectable ? "ev" : "") + (state.selEv === f.id ? " sel" : ""),
      attrs: {"data-id": opts.selectable ? f.id : null, "data-med": m.i, "data-fill": f.id}}))}], x, {L, R});
}
/* a medication's name whole (#643: cut to "Acyclo…" with larger text, its title no help on a touch screen): broken
   into lines no wider than room, each word whole; null where a word is wider than room. Drawn as one label, a line
   MED_LH px under another (ckK), the first's baseline at y; cut only where a word is wider than a whole lane */
const MED_LH = 13;
/* a row's height where its name, of n lines, is over its bars: its bar under the name's last line, clear of its letters'
   tails with larger text (#1074: drawn over the bar at 200%) */
const medOverH = (n, k) => (19 + (n - 1) * MED_LH) * k + 7;
const medLines = (name, room) => name.split(" ").every(w => labelW(w, "medname") <= room) ? ckLines(name, "medname", room) : null;
function medName(m, lines, x, y, k) {
  return el("svg:text", {class: "medname", x, y}, lines.length > 1 ? lines.map((l, i) => el("svg:tspan", {x, dy: i ? MED_LH * k : null, text: l})) : lines[0],
    lines.join(" ") !== m.name ? el("svg:title", {text: m.name}) : null);
}
/* the Timeline's Medications lane (timeline.js asks TL_LANES for its height and drawing): a row a medication, its name in
   the gutter under the lane's, broken into lines that fit it; or over its bars, broken to the plot's width, where the
   lanes' names are over them, or a word of one doesn't fit the gutter (larger text, #633, #643). Each row as tall as
   its name's lines */
function medLaneRows(S) {
  const ms = medsShown(state.from, state.to), over = S.over || !ms.every(m => medLines(m.name, S.L - 14)), k = S.k;
  return {over, rows: ms.map(m => {
    const lines = medLines(m.name, over ? S.R - S.L : S.L - 14) || [ckFit(m.name, "medname", S.R - S.L)];
    return {m, lines, h: over ? medOverH(lines.length, k) : Math.max(MED_ROW, lines.length * MED_LH + 5) * k};
  })};
}
TL_LANES.med = {
  shows: () => medsShown(state.from, state.to).length > 0,
  labelY: S => 11 * S.k,
  // the gutter its names want, each on one line (timeline.js gives it up to a fifth of the chart, #1293)
  gutter: () => Math.max(0, ...medsShown(state.from, state.to).map(m => labelW(m.name, "medname"))) + 14,
  height(w, S) {
    if (!MEDS.length) return 0;
    const rows = medLaneRows(S).rows;
    return (S.over ? 0 : 20 * S.k) + (rows.length ? rows.reduce((a, r) => a + r.h, 0) : S.over ? 12 * S.k + 14 : MED_ROW * S.k);
  },
  draw(g, S, top, h, c) {
    const {L, R, x, k} = S, {over, rows} = medLaneRows(S);
    let y0 = top + (S.over ? 0 : 20 * k);
    for (const {m, lines, h: rh} of rows) {
      const y = over ? y0 + rh - 7 : y0 + rh / 2, wide = Math.max(...lines.map(l => labelW(l, "medname")));
      g.push(medName(m, lines, over ? Math.max(L, Math.min(x(medFrom(m)), R - wide)) : 8, over ? y0 + 11 * k : y + 4 * k - (lines.length - 1) * MED_LH * k / 2, k));
      medRow(g, m, x, y, L, R, {selectable: true});
      y0 += rh;
    }
  },
};
function medTip(m, ds, ev) {
  if (!m) return hideTip();
  if (ds.fill) { const e = byId.get(+ds.fill); if (e) { const f = m.fills.find(x => x.id === +ds.fill); return showEvTip(e, ev, f?.void ? medFillSays(f) : null); } }
  if (ds.dose != null) return doseTip(m, +ds.dose, ev, ds.doses ? ds.doses.split(",").map(Number) : null);   // a dose logged (medlog.js, #235), or a run of them (#1289)
  const s = m.spans[+ds.span]; if (!s) return hideTip();
  showTip([el("div", {class: "v", text: m.name}),
    el("div", {class: "s"}, el("span", {class: "k", style: {background: CAT_OF.med.color}}), medSpanWhen(s)),
    medSpanSays(s) && medSpanSays(s) !== m.name ? el("div", {class: "s", text: medSpanSays(s)}) : null,
    s.status ? el("div", {class: "s", text: "Status: " + s.status}) : null,
    s.prescriber ? el("div", {class: "s", text: "Prescribed by " + s.prescriber}) : null,
    (k => k ? el("div", {class: "s", text: `${k} pharmacy fill${k > 1 ? "s" : ""} in the records`}) : null)(medKept(m).length)], ev);   // (refill 1) not a void claim
}

/* ---------------------------------------------------------------- Labs: the same rows on the event track, when ticked */
/* once, over the charts (event-track.js, #294): each medication's name over its spans, clear of the fills of the row
   above (MED_TRACK px a row), whole: broken into lines no wider than the plot from L to R (medLines, as the Timeline's,
   #643), its row as tall as them (#978: cut to the plot and to 40 letters) */
let medsOnTrends = false;
try { medsOnTrends = localStorage.getItem("sg-meds-trends") === "1"; } catch (e) {}
const medsInWindow = () => medsOnTrends && state.cats.has("med") ? medsShown(state.from, state.to, "") : [];
const MED_TRACK = 30;
const medTrackRows = (L, R) => medsInWindow().map(m => {
  const lines = medLines(m.name, R - L - 2) || [ckFit(m.name, "medname", R - L - 2)];
  return {m, lines, h: (MED_TRACK + (lines.length - 1) * MED_LH) * ckK()};
});
CHART_LAYERS.push({
  name: "Medications",
  space: (L = 0, R = Infinity) => { const rows = medTrackRows(L, R); return rows.length ? 4 + rows.reduce((a, r) => a + r.h, 0) : 0; },
  rows: () => medsInWindow().flatMap(m => m.spans.filter(s => medEnd(s) >= state.from && s.ts <= state.to).map(s => [s.ts, "Medication", `${m.name} · ${medSpanWhen(s)}`, () => openMedication(m), "med"])),
  draw(g, x, top, R, L) {   // each name over its row's spans, as tall as the text (#633)
    const k = ckK();
    let y0 = top + 4;
    for (const {m, lines, h} of medTrackRows(L, R)) {
      const y = y0 + h - 10, wide = Math.max(...lines.map(l => labelW(l, "medname")));
      g.push(medName(m, lines, Math.max(L + 2, Math.min(x(medFrom(m)), R - wide)), y - 8 - (lines.length - 1) * MED_LH * k, k));
      y0 += h;
      const before = g.length;
      medRow(g, m, x, y, L, R);
      for (const node of g.slice(before)) if (node.dataset?.med != null) {
        node.addEventListener("pointermove", ev => { ev.stopPropagation(); medTip(m, node.dataset, ev); });
        node.addEventListener("pointerleave", hideTip);
        node.addEventListener("click", ev => { ev.stopPropagation(); hideTip(); node.dataset.fill ? openEvent(byId.get(+node.dataset.fill)) : openMedication(m); });
        node.style.cursor = "pointer";
      }
    }
  },
});
{
  const marks = $("#optMarks")?.closest("label");
  if (marks) marks.after(el("label", {id: "optMedsLabel", class: "toggle"}, el("input", {type: "checkbox", id: "optMeds", checked: medsOnTrends || null, onchange: ev => {
    medsOnTrends = ev.target.checked; try { localStorage.setItem("sg-meds-trends", medsOnTrends ? "1" : "0"); } catch (e) {} renderCharts(); }}), " Medications"));
}

/* ---------------------------------------------------------------- the drawer: one medication's history */
/* (#1290) the drawer laid out as the Overview's cards: its finding first, in a sentence from the records (.ov-feat-find:
   "Listed since 4 Mar 2025 with no end in the records; 1 dose change; 3 pharmacy fills, the last on 2 Nov 2026"), then
   the medication over its own dates (medChart), then its listings, changes and fills as dated ledger rows (medDayRows).
   Its head says only what it is (Medication history, Your own entry), so the dates are said once */
function medFind(m) {
  const n = (k, one) => `${k} ${one}${k === 1 ? "" : "s"}`, s0 = m.spans[0], last = medLead(m), f = medLastFill(m), kept = medKept(m), k = kept.length;
  const out = [!m.spans.length ? "No listing in the records"
    : last.open || (last.still && !last.until) ? `${m.own ? "From" : "Listed since"} ${fmtD(s0.ts)} with no end ${m.own ? "date" : "in the records"}`
    : m.stop ? `${m.own ? "From" : "Listed from"} ${fmtD(s0.ts)}; ${mrCurrent(m) ? "stops" : "stopped"} ${fmtD(dayTs(m.stop))}`
    : last.te != null ? `${m.own ? "From" : "Listed from"} ${fmtD(s0.ts)} to ${fmtD(last.te)}` : `Listed since ${fmtD(s0.ts)}`];
  if (m.changes.length) out.push(n(m.changes.length, "dose change"));
  if (k) out.push(k === 1 ? `1 pharmacy fill, on ${fmtD(f.ts)}` : `${n(k, "pharmacy fill")}, ${m.spans.length ? "" : `the first on ${fmtD(kept[0].ts)}, `}the last on ${fmtD(f.ts)}`);
  else if (!m.own) out.push("no pharmacy fill in the records");
  return out.join("; ") + ".";
}
/* (#1290) the medication over its own dates, a week either side, as the lane draws it (medRow, chartkit.js ckLane): its
   listings, where the dose changed and where it stopped, its fills and their supply, the doses logged; at the drawer's
   width, drawn again as that changes (ckSoloRO). A mark says what it is on hover; a listing or a fill opens it */
function medChart(m, find) {
  const ds = dosesOf(m), a0 = medFrom(m), b0 = Math.max(medTo(m), ...ds.map(d => d.ts)), pad = Math.max(7 * DAY, (b0 - a0) * .03), a = a0 - pad, b = b0 + pad;
  const svg = el("svg:svg", {class: "med-one", role: "img", "aria-label": `${m.name}, ${fmtD(a0)} to ${fmtD(b0)}: ${find} `
    + (ds.length ? `${ds.length} dose${ds.length === 1 ? "" : "s"} logged, marked on its bars.` : "No dose logged.")});
  svg._draw = () => {
    const w = Math.round(svg.getBoundingClientRect().width), k = ckK();
    if (!w || (w === svg._w && k === svg._k)) return;
    svg._w = w; svg._k = k;
    const L = 4, R = w - 10, x = ckScale(a, b, L, R), y = 12, plotB = 28, tk = ckTimeTicks(a, b, x, w), g = [];
    for (const t of tk.ticks) g.push(el("svg:line", {class: "gridline", x1: x(t.t), x2: x(t.t), y1: 0, y2: plotB}));
    ckAxis(g, tk, L, R, plotB, plotB + 16);
    medRow(g, m, x, y, L, R, {selectable: true, here: true});
    svg.setAttribute("viewBox", `0 0 ${w} ${plotB + ckAxisH(tk.rows)}`); svg.setAttribute("height", plotB + ckAxisH(tk.rows));
    svg.replaceChildren(...g);
  };
  const ds0 = ev => ev.target.dataset || {};
  svg.addEventListener("pointermove", ev => { const d = ds0(ev); d.med != null ? medTip(m, d, ev) : hideTip(); });
  svg.addEventListener("pointerleave", hideTip);
  svg.addEventListener("click", ev => {
    const d = ds0(ev), s = d.span != null && m.spans[+d.span], e = d.fill ? byId.get(+d.fill) : s && s.ids?.length ? byId.get(s.ids[0]) : null;
    if (e) { hideTip(); openEvent(e); }
  });
  ckSoloRO.observe(svg);
  return svg;
}
/* a day's badge's month: "Nov", or "Nov ’25" in another year (as the Medications tab's rows, medications.js medRows) */
const medBadgeMonth = ts => { const d = zdate(ts); return d.getFullYear() === zdate(Date.now()).getFullYear() ? d.toLocaleDateString(undefined, {month: "short"}) : ckMonth(ts); };
/* (#1290) a list of dated ledger rows, as the Overview's Up next (.ov-row.up-row): rows [{ts, say, r, s, open}], the
   day in a badge (seen, not said: r says the date, medDaySaid where the badge is all there is to see of it), say the
   row's one button where it opens something (open), else plain words; under it r, when, and s, the rest, where there is any */
const medDaySaid = ts => el("span", {class: "vh", text: fmtD(ts)});
function medDayRows(cls, label, rows) {
  return el("ul", {class: "med-ledger " + cls, "aria-label": label}, rows.map(o => el("li", {class: "ov-row up-row" + (o.open ? "" : " still"), onclick: o.open},
    el("span", {class: "up-date", "aria-hidden": "true"}, ...dayBadge(o.ts, medBadgeMonth(o.ts))),
    o.open ? el("button", {class: "cell-btn n", type: "button", text: o.say}) : el("span", {class: "n plain", text: o.say}),
    el("span", {class: "r"}, o.r), o.s ? el("span", {class: "s", text: o.s}) : null)));
}
function openMedication(m) {
  if (drawerHeld(openMedication, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  if (!m) return;
  state.selEv = null;
  const last = m.spans[m.spans.length - 1];
  const body = drawerHead("med", m.name, m.own ? "Your own entry" : "Medication history");   // drawer.js (#270); its dates in the finding (#1290)
  drawer.dataset.med = m.key;   // (medShown)
  const find = medFind(m);
  body.append(el("p", {class: "ov-feat-find med-find", text: find}), medChart(m, find),
    ...present(medNote(m) ? el("p", {class: "hint", text: medNote(m)}) : null));
  // its key facts, as every record's (#406): those the finding doesn't say
  body.append(...present(drawerFacts([["Why it stopped", m.stop && medLead(m)?.reason || ""], ["RxNorm", (m.rxnorm || []).join(", ")]], "facts")));
  body.append(...medMineSection(m));   // your own entry, or your change beside the records', and Edit (medmine.js, #1092)
  const listed = m.listed ? m.listed.spans : m.own ? [] : m.spans;   // what the records list (none: your own entry)
  const opens = id => { const e = id != null && byId.get(id); return e ? () => openEvent(e) : null; };
  if (listed.length) body.append(el("div", {class: "sect", text: "What the records list"}), medDayRows("medspans", "What the records list", listed.map(s => ({ts: s.ts,
    say: [s.title !== m.name && s.title, s.dose].filter(Boolean).join(" · ") || s.title || m.name, r: medSpanWhen(s), open: opens(s.ids?.[0]),   // (its name the drawer's, said once)
    s: [s.status, s.prescriber && "Prescribed by " + s.prescriber, ...(s.sources?.length ? s.sources : [...new Set((s.ids || []).map(id => importName(byId.get(id)?.imp)).filter(Boolean))])].filter(Boolean).join(" · ")}))));
  if (m.changes.length) body.append(el("div", {class: "sect", text: "Changes"}), medDayRows("medchanges", "Changes", m.changes.map(c => ({ts: dayTs(c.t),
    say: `${c.from} → ${c.to}`, r: medDaySaid(dayTs(c.t)), open: opens(c.id)}))));
  body.append(...medReminderSection(m));   // its schedule, and its reminders through the calendar feed (#1094, #162)
  body.append(...supplyPart(m));           // its supply as counted, and its own numbers (supply.js, refill 5, #1667)
  if (m.fills.length) {
    // the newest first, under its schedule and supply, as they can be many; the drug's name only on a fill that names it
    // otherwise (each fill on its own, so the others don't repeat it); the pharmacy only where it's given
    // (refill 1) a claim the insurer denied or replaced said as one, with no days' supply
    const other = f => f.title && f.title.toLowerCase() !== m.name.toLowerCase(),
      days = medFillSays;
    body.append(el("div", {class: "sect", text: "Pharmacy fills"}), medDayRows("medfills", "Pharmacy fills", [...m.fills].sort((a, b) => b.ts - a.ts).map(f => ({ts: f.ts,
      say: other(f) ? f.title : days(f) || "Filled", r: [medDaySaid(f.ts), other(f) && days(f) ? " " + days(f) : null], s: f.pharmacy || "", open: opens(f.id)}))));
  }
  body.append(...medLogSection(m));        // the doses logged (medlog.js, #235)
  const notes = JOURNAL.filter(e => e.j.med && (m.own ? e.j.med === m.name : medKeyOf(e.j.med) === m.key));   // your own: by its name (#1091)
  if (notes.length) body.append(el("div", {class: "sect", text: "Journal entries linked to it"}),
    ...notes.sort((a, b) => a.ts - b.ts).map(e => el("button", {class: "btn", type: "button", text: `${fmtD(e.ts)} · ${e.title}`, onclick: () => openEvent(e)})));
  // (documents 3b, #1766) your own entry: the documents linked to it, with Attach a document (doc-links.js)
  if (m.own && Number.isInteger(m.own.id)) {
    const oid = m.own.id, docs = recDocsPart({type: "med", id: oid}, {again: () => { const x = MEDS.find(y => y.own?.id === oid); if (x) openMedication(x); }});
    if (docs) body.append(...docs.part);
  }
  // your own entry is what you wrote, not a listing of the records (#1092's check: it said both of the records)
  body.append(el("p", {class: "hint", style: {color: "var(--ink2)"}, text: m.own ? "Your own entry, as you wrote it. This isn't medical advice."
      : "What the records say, in order: a listing's dates may not be when a medication started or ended. This isn't medical advice."}),
    // (its ⓘ here at the foot, named by the medication as the drawer is: titled, as the Supply section's heading above would take it, refill 5)
    ...(m.own ? [] : [aboutWords({title: plainText(m.name)}, "A clinic's medication list dates a medication from when it was recorded there, which may not be when it was started; a listing with no end date may still have ended.")]),
    el("div", {class: "btns"}, el("button", {class: "btn", type: "button", text: "Zoom timeline to this medication", onclick: () => {
      const a = medFrom(m), b = medTo(m), pad = Math.max(7 * DAY, (b - a) * .05); setRange(a - pad, b + pad); pickTab("timeline"); }})));
  showDrawer();
  // its chart and its log's calendar drawn now, at the drawer's width, not when the resize observer gets to them: so
  // drawn again in place (medAgain, drawer.js drawerKeep) it's as tall as it was when its scroll is put back (#1290)
  for (const svg of body.querySelectorAll("svg.med-one, svg.ck-cal")) svg._draw?.();
  renderTimeline();
}
/* the medication's history drawn again after a change: when the drawer shows it already, in place, as it was (its
   scroll, its log shown whole, focus: drawer.js drawerKeep, #404) */
function medAgain(m) {
  if (m && medShown() === m) return drawerKeep(() => openMedication(m));
  openMedication(m);
}
// a dose logged elsewhere (the Overview's, beside the panel) while the panel shows this medication: drawn again (#271)
// (focus stays where it was, outside the panel)
storeOn("medications", () => { const m = medShown(); if (m) medAgain(m); });
/* the same grouping as server/medications.med_key (#1191): the leading words before any strength or form (B12, D3
   kept), and a combination's each ingredient, sorted, joined by "-" */
const MED_FORM = "tab|tabs|tablet|tablets|cap|caps|capsule|capsules|oral|solution|injection|suspension|cream|ointment|patch|inhaler|er|xr|sr|dr|hcl|hydrochloride|sodium|calcium|potassium|mg|mcg|ml";
const MED_FORM_WORD = new RegExp(`^(?:${MED_FORM}|meq|units?|iu|g)$`);
const MED_CUT = new RegExp(`[(\\[]|(?<![a-z\\d-])\\d(?!\\d*-[a-z])|(?<=[a-z]{2})\\d|\\b(?:${MED_FORM})\\b`, "gi");
const MED_DENOM = "actuat\\w*|hr|hrs|hours?|h|doses?|day|kg|puffs?|sprays?|inh\\w*|ml|l|g|gm|grams?";
const MED_AND = new RegExp(`\\s[/+]\\s|(?<![a-z])(?:mg|mcg|ml|meq|g|units?|iu|%)\\s*[-/]\\s*(?=(?!(?:${MED_DENOM})\\b)[a-z][a-z\\s-]*\\d)`, "i");
const medWords = t => (t.toLowerCase().match(/\d+-[a-z][a-z'-]*|[a-z][a-z'-]*\d*/g) || [])
  .filter(w => w.replace(/^[-']+|[-']+$/g, "")).map(w => /\d$/.test(w) ? w : w.replace(/[-']+$/, ""));
function medHead(t) {
  MED_CUT.lastIndex = 0;
  for (let m; (m = MED_CUT.exec(t));) {
    if (/[a-z]/i.test(m[0][0]) && !medWords(t.slice(0, m.index)).length) continue;
    return [medWords(t.slice(0, m.index)), m.index];
  }
  return [medWords(t), t.length];
}
function medKeyOf(name) {
  name = String(name || "").split(/\s+/).join(" ").trim();
  const [first, cut] = medHead(name);
  if (!first.length) return name.toLowerCase();
  let parts = [first.join(" ")];
  for (const seg of name.slice(cut).split(MED_AND).slice(1)) {
    const w = medHead(seg)[0];
    if (w.some(x => !MED_FORM_WORD.test(x))) parts.push(w.join(" "));
  }
  parts = parts.flatMap(x => /^[a-z]{4,}-[a-z]{4,}$/.test(x) ? x.split("-") : [x]);
  return (parts.length > 1 ? [...parts].sort().join("-") : parts[0]).replace(/\b([a-z])-(\d)/g, "$1$2");
}
/* in a medication listing's or fill's drawer: its whole history */
function medHistoryAction(e) {
  if (!e || (e.k !== "med" && e.k !== "rx")) return null;
  const m = MEDS.find(m => m.spans.some(s => s.ids.includes(e.id)) || m.fills.some(f => f.id === e.id));
  return m ? el("div", {class: "btns"}, el("button", {class: "btn", type: "button", text: "Medication history", onclick: () => openMedication(m)})) : null;
}


/* ---------------------------------------------------------------- a medication's schedule, and its reminders (#1094, #162)
   Set here, for a current medication (the records give no end for its latest listing): one or more lines, each its
   times of day with the amount at each (two at one time, two doses), its days, from and until; or As needed, with no
   times. Every day at 8:00 and Mondays and Fridays at 20:00 is two lines (the owner, on #1094). A line edited counts
   from the day it's changed; the days before stay as a line that ended. Today lists each dose
   a line gives that day (medlog.js todayDoses), and the weeks count them. With Remind me on, a line's times reach the
   person's calendar app through the calendar feed, with the amounts. A line ends on its until day, or sooner on the
   day the records say the medication stopped, and the list here says which. Owners and editors set, change, turn
   Remind me on or off and remove them; every change is put in the records in place (store.js, #271) and this
   medication's drawer is drawn again. DATA.reminders keeps the lines (server/med_reminders.py), "on": Remind me;
   "paused": kept with its times to resume (the owner, on #1090), its doses on no Today and in no count or calendar:
   mrAll lists every line (the drawer's), mrOf those not paused (what gives doses). */
const MR_DAYS = [["mo", "Mon", "Monday"], ["tu", "Tue", "Tuesday"], ["we", "Wed", "Wednesday"], ["th", "Thu", "Thursday"],
  ["fr", "Fri", "Friday"], ["sa", "Sat", "Saturday"], ["su", "Sun", "Sunday"]];
const MR_MAX = 24;   // times a day on one line (server/med_reminders.TIMES_MAX)
const mrAll = m => (Array.isArray(DATA.reminders) ? DATA.reminders : []).filter(r => r && r.med === m.key);
const mrOf = m => mrAll(m).filter(r => !r.paused);
/* whether a listing is current on a day (server/medications.runs): no end, or one the records say is active beside a later
   strength ("still"), or an end after that day ("until") */
const medRuns = (s, day = zToday()) => !!s.open || (s.until ? s.until > day : !!s.still);
const mrCurrent = m => m.spans.some(s => medRuns(s));
/* the listing a medication is known by, its name that one's title (server/medications.lead), and those of another strength,
   or listed together with one, current beside it (beside) */
const medLead = m => m.spans.find(s => s.lead) || m.spans.at(-1);
const medBeside = m => m.spans.filter(s => s !== medLead(m) && !s.twin && medRuns(s));
/* the first day Stopped taking can be given: each strength taken now had begun (server/medications.mark_stopped) */
const medStopFrom = m => [medLead(m).from, ...m.spans.filter(s => s.from <= zToday() && medRuns(s)).map(s => s.from)].sort().at(-1);
/* said where more than one strength of a medication is listed as current (server/medications.SEVERAL), and the day of the
   latest record a listing is from */
const MED_SEVERAL = "The records list more than one strength and don't say whether one replaced another.";
const MED_LATER = "The records list another strength, no longer taken, and don't say whether one replaced the other.";   // (LATER there; unsure: only once the other's end has come)
const medLater = m => !!m.later && m.ended <= zToday() && mrCurrent(m) && !medBeside(m).length;
const MED_DIRECTIONS = "The records list more than one set of directions and don't say whether one replaced another.";
const MED_BOTH = "The records list more than one strength and more than one set of directions, and don't say whether one replaced another.";
/* which of the four is said of a medication, or null (server/medications.unsure) */
function medNote(m) {
  const on = [medLead(m), ...medBeside(m)], n = new Set(on.map(s => s?.together || s)).size;   // (n: the strengths)
  return on.length < 2 ? medLater(m) ? MED_LATER : null : n === on.length ? MED_SEVERAL : n > 1 || m.later && m.ended <= zToday() ? MED_BOTH : MED_DIRECTIONS;
}
const medSeen = s => s.seen || s.from;
/* a current medication whose latest span has started (#1359: one added with a start after today isn't taken yet, so
   it's neither today's doses nor counted as taken now) */
const mrStarted = m => mrCurrent(m) && m.spans.some(x => !(x.from > zToday()) && (medRuns(x) || !(x.to < zToday())));   // (a dose change dated ahead ends the span running now: that one still counts)
const mrAnd = xs => xs.length < 2 ? xs.join("") : xs.slice(0, -1).join(", ") + " and " + xs.at(-1);
function mrDays(days) {
  const k = MR_DAYS.map(d => d[0]).filter(d => days.includes(d)).join(",");
  return k === "mo,tu,we,th,fr,sa,su" ? "every day" : k === "mo,tu,we,th,fr" ? "on weekdays" : k === "sa,su" ? "at weekends"
    : "on " + mrAnd(MR_DAYS.filter(d => days.includes(d[0])).map(d => d[1]));
}
/* the day a line ends because a listing of its medication stopped while an earlier one goes on, or null: what stopped is
   compared with what the records said when the line was last set, changed or turned on (r.answered).
   server/med_reminders.stopped_on has the rule in words, and _news */
function mrStoppedOn(r, m) {
  const known = r.answered;
  if (!m.ended || !known) return m.ended || null;
  return (m.ended_by || [{day: m.ended, record: m.ended}]).filter(s => {
    const later = s.record > known.latest, taken = known.taken.filter(t => t.strength === s.strength);
    if (!taken.length && r.from && s.dated && s.day < r.from) return false;
    return !(s.end && taken.some(t => t.end && (t.end === s.end || !later && t.end < s.end))) && (later || taken.some(t => s.record > (t.stopped || "")));
  }).map(s => s.day).sort()[0] || null;
}
/* its end and why: {day, why: "stopped" | "until"} or null (server/med_reminders.ends) */
function mrEnds(r, m) {
  const stop = [m.stop, mrStoppedOn(r, m)].filter(Boolean).sort()[0];
  if (stop && (!r.until || stop < r.until)) return {day: stop, why: "stopped"};
  return r.until ? {day: r.until, why: "until"} : null;
}
/* "2 tablets at 8:00 AM and 1 tablet at 8:00 PM every day"; "8:00 AM on Mon and Fri" with no amounts; "1 tablet
   at 8:00 AM, and 8:00 PM without an amount, every day" where some have one (#2115); "As needed, usually 2 puffs" */
const mrWhat = r => {
  if (r.asneeded) return "As needed" + (mrAmt(r.dose) ? `, usually ${mrAmt(r.dose)}` : "") + (r.days.length < 7 ? " " + mrDays(r.days) : "");
  const at = [...new Set(r.times)].map(t => [t, r.times.flatMap((x, i) => x === t ? [mrAmt((r.amounts || [])[i])] : [])]);
  const none = ([, as]) => !as.some(Boolean), some = at.some(none) && !at.every(none);   // some times have an amount, others none
  const one = at.every(none) && at.some(([, as]) => as.length > 1) ? "1 dose" : "";   // "2 doses at 8:00 AM and 1 dose at 8:00 PM"
  const parts = at.map(x => (a => a ? `${a} at ${mrTime(x[0])}` : mrTime(x[0]))(mrTogether(x[1]) || one) + (some && none(x) ? " without an amount" : ""));
  return some ? `${parts.slice(0, -1).join(", ")}, and ${parts.at(-1)}, ${mrDays(r.days)}` : `${mrAnd(parts)} ${mrDays(r.days)}`;
};
/* the doses at one time (server/med_reminders.together): "1 tablet and 5 ml"; two alike "2 doses of 1 tablet";
   "1 tablet and a dose without an amount" */
const mrTogether = as => {
  if (as.length > 1 && as.every(a => a === as[0])) return `${as.length} doses` + (as[0] ? ` of ${as[0]}` : "");
  const said = as.filter(Boolean), none = as.length - said.length;
  return [...said, ...(none && said.length ? [none > 1 ? `${none} doses without an amount` : "a dose without an amount"] : [])].join(" and ");
};
/* "… every day, from 18 Nov 2026, no end date" */
const mrSays = r => `${mrWhat(r)}, from ${fmtD(dayTs(r.from))}` + (r.until ? ` until ${fmtD(dayTs(r.until))}` : ", no end date");
/* a line that ended with one listing of its medication, another current still: it can be turned on again, unless its own until has come */
const mrAsleep = (r, m) => mrCurrent(m) && (e => e?.why === "stopped" && e.day !== m.stop && e.day < zToday())(mrEnds(r, m)) && !(r.until && r.until <= zToday());
/* a day between the one a line ended and the one it was turned on again (server/med_reminders.off) */
const mrLineOff = (r, day) => (r.resumed || []).some(([a, b]) => b && a < day && day < b);
function mrState(r, m) {
  const end = mrEnds(r, m);
  if (m.held && !(end && end.day < zToday())) return {cls: "ended", text: `Not on Today or in the calendar feed while its status is ${medLead(m).status}`};
  if (end && end.why === "stopped" && !mrCurrent(m)) return {cls: "ended", text: `Ended ${fmtD(dayTs(end.day))}: this medication stopped then`};
  if (mrAsleep(r, m)) return {cls: "ended", text: `Ended ${fmtD(dayTs(end.day))}: one listing of this medication stopped then. It stays off until it’s turned on`};
  if (end && end.day < zToday()) return {cls: "ended", text: `Ended ${fmtD(dayTs(end.day))}`};
  if (r.paused) return {cls: "paused", text: "Paused: not on Today, in the counts or the calendar feed until resumed"};
  if (r.asneeded) return {cls: "asneeded", text: "Logged when taken: no reminders"};
  if (!r.on) return {cls: "quiet", text: "Remind me off: not in the calendar feed"};
  return {cls: "remind", text: "Remind me on: in the calendar feed"};
}
/* (#1161) whether a day ("YYYY-MM-DD") falls between the times it was taken (after a span that stopped, before the
   next starts: Started again), when its schedule gives nothing (server/medications.gaps) */
const mrOff = (m, day) => !m.spans.some(s => s.from <= day && (s.until ? s.until >= day : s.still || !s.to || s.to >= day))
  && m.spans.some(s => s.from <= day) && m.spans.some(s => s.from > day);
/* whether its source only no longer lists it: not current, and not said to be stopped (server/medications.unlisted) */
const medUnlisted = m => (s => !!s && !s.stopped && !s.open && !s.still && !s.until && /^last on a visit's list \d{4}-\d{2}-\d{2}/i.test(s.status || ""))(medLead(m));
/* its lines whose doses Today lists (server/med_reminders.on_today, Household's): all of a current one that has started;
   of one only no longer listed, or on its last day, the timed ones with Remind me on, as their reminders go out; none
   once Stopped taking is pressed that day, or while it's on hold by the person's word (held: server/medications.held) */
const mrToday = m => mrStarted(m) ? mrOf(m) : m.held ? [] : medUnlisted(m) || m.stop === zToday() && !mrPressed(m) ? mrOf(m).filter(r => r.on && !r.asneeded) : [];
/* whether Stopped taking was pressed for the day it stopped, not ahead of it (server/med_reminders.stopped_at) */
const mrPressed = m => (x => !!x && x.day === m.stop && typeof x.at === "number" && !x.ahead)((m.own || m.change)?.marked);
/* whether Today lists it: a current one always (Any time), any other for a dose of today's */
const mrOnToday = m => mrStarted(m) || mrDoses(m, zToday(), mrToday(m)).length > 0;
/* the doses its schedule gives on a day ("YYYY-MM-DD"), by time: [{at, amount, unit, tz: its line's, when set}], two at one time two (medlog.js);
   none before the medication starts (#1412: a line set ahead of it, server/med_reminders.begins) */
function mrDoses(m, day, lines = mrOf(m)) {
  const k = MR_DAYS[(new Date(day + "T12:00:00Z").getUTCDay() + 6) % 7][0];
  if (mrOff(m, day) || m.start > day) return [];
  return lines.filter(r => !r.asneeded && r.days.includes(k) && r.from <= day && !mrLineOff(r, day) && !(mrEnds(r, m) && mrEnds(r, m).day < day))
    .flatMap(r => r.times.map((at, i) => ({at, amount: null, unit: "", ...(r.amounts || [])[i], ...(r.tz ? {tz: r.tz} : {})})))
    .sort((a, b) => (a.at > b.at) - (a.at < b.at));
}
/* what Today says of a current medication whose schedule (its lines not ended by then) gives no dose that day: "Paused" when
   all of it is, else "Not today" (other days of the week, or it starts later); "" ("Any time") with no such line, or while
   one in another time zone gives a dose of the day before or after, which can be due by the person's own clock */
function mrIdle(m, day) {
  const lines = mrAll(m).filter(r => !(mrEnds(r, m) && mrEnds(r, m).day < day)), on = lines.filter(r => !r.paused);
  const beside = n => new Date(Date.parse(day + "T12:00:00Z") + n * 864e5).toISOString().slice(0, 10);
  if ([-1, 1].some(n => mrDoses(m, beside(n), on).some(s => zoneElse(s.tz)))) return "";
  return on.length ? "Not today" : lines.length ? "Paused" : "";
}
/* its As needed line that day, or null */
const mrAsNeeded = (m, day) => mrOff(m, day) || m.start > day ? null : mrOf(m).find(r => r.asneeded && r.from <= day && !mrLineOff(r, day) && !(mrEnds(r, m) && mrEnds(r, m).day < day)) || null;
function medReminderSection(m) {
  const rs = mrAll(m), write = canEdit(), cur = mrCurrent(m);
  if (!rs.length && !(write && cur)) return [];
  const out = [el("div", {class: "sect", text: "Schedule"})];
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  if (rs.length) out.push(el("ul", {class: "mr-list"}, ...rs.map(r => {
    const st = mrState(r, m), zone = r.tz && r.tz !== (DATES.zone || browserZone()) ? ` (${r.tz} time)` : "";
    return el("li", {class: "mr-item " + st.cls},
      el("span", {class: "mr-says", text: mrSays(r) + zone}),
      el("span", {class: "mr-state", text: st.text}),
      write ? el("span", {class: "mr-acts needs-server"},   // what saves, off while offline (offline.js, #449)
        st.cls !== "ended" || mrEnds(r, m)?.why === "until" ? el("button", {class: "btn small", type: "button", text: "Edit",
          "aria-label": "Edit the schedule line " + mrSays(r), onclick: () => medReminderForm(m, r)}) : null,
        mrAsleep(r, m) ? el("button", {class: "btn small", type: "button", text: "Turn on", "data-id": "pause-" + r.id,
          "aria-label": "Turn on the schedule line " + mrSays(r),
          onclick: () => mrSend(`/${r.id}`, {method: "PATCH", body: JSON.stringify({paused: false})}, msg, m)}) : null,
        st.cls !== "ended" && !r.asneeded && !r.paused ? el("button", {class: "toggle", type: "button", text: "Remind me", "aria-pressed": !!r.on,
          "aria-label": "Remind me: " + mrSays(r),
          onclick: () => mrSend(`/${r.id}`, {method: "PATCH", body: JSON.stringify({on: !r.on})}, msg, m)}) : null,
        st.cls !== "ended" ? el("button", {class: "btn small", type: "button", text: r.paused ? "Resume" : "Pause", "data-id": "pause-" + r.id,   // (focus kept on it: drawer.js recordSig)
          "aria-label": (r.paused ? "Resume" : "Pause") + " the schedule line " + mrSays(r),
          onclick: () => mrSend(`/${r.id}`, {method: "PATCH", body: JSON.stringify({paused: !r.paused})}, msg, m)}) : null,
        el("button", {class: "btn small", type: "button", text: "Remove", "aria-label": "Remove the schedule line " + mrSays(r), onclick: async () => {
          if (!await ask({title: "Remove this from the schedule?", message: mrSays(r) + ". Today stops listing its doses, and any reminders leave your calendar at its next refresh.",
            action: "Remove", danger: true})) return;
          mrSend(`/${r.id}`, {method: "DELETE"}, msg, m);
        }})) : null);
  })));
  if (write && cur) out.push(el("div", {class: "btns"}, el("button", {class: "btn needs-server", type: "button", text: rs.length ? "Add another line" : "Add a schedule",
    onclick: () => medReminderForm(m, null)})));
  else if (write && !cur && m.stop) out.push(el("p", {class: "hint", text: "This medication is stopped, so no new schedule can be set for it. Started again, above, takes it up again."}));
  out.push(el("p", {class: "hint"}, "Today lists each dose it gives. With Remind me on, its times reach your calendar app through ",
    el("a", {href: `sharing.html?profile=${PROFILE.id}#calendar`, text: "Profile → Sharing → Calendar feed"}), "; nothing is sent unless you set up notifications to your own server."), msg);
  return out;
}
/* from when a change to line r counts, in words; "" for one it's made in place of (server/med_reminders.py counted_from).
   Today's dose logged already (logged_today): from tomorrow, so no one is asked for it again at a new time */
function mrCounts(r, m) {
  const today = zToday();
  if (r.from > today || r.paused && !r.asneeded) return "";
  if (r.asneeded) return "Times given to it count from today, or from a later From you give. The days before stay As needed.";
  const {sched, got, other} = doseMatchDays(m, [today]), logged = got.some((d, i) => d && r.times.includes(sched[i].at)) || other.some(d => !d.asneeded);
  if (logged && r.until === today)   // (kept as it is: mrKept)
    return "This line ends today, and today's dose is already logged, so a change to its times, amounts or days changes nothing."
      + (mrNext(r) || " With a later Until, or none, it counts from tomorrow.");
  return logged
    ? "From tomorrow: today's dose is already logged. A change to its times, amounts or days counts from then, or from a later From you give. Today and the days before keep the schedule they had."
    : "A change to its times, amounts or days counts from today, or from a later From you give. The days before keep the schedule they had.";
}
/* the add / edit form of a schedule line, in the drawer. r: the line (null: a new one); draft (#1683): a new one's
   fields as typed in Add a medication, its schedule refused once the medication was saved, to try again; said: what
   went wrong, in its message line */
function medReminderForm(m, r, draft = null, said = "") {
  if (drawerHeld(medReminderForm, arguments)) return;   // words not saved in the drawer: asked first (drawer.js)
  const body = drawerHead("med", r ? "Edit schedule" : "New schedule", m.name);
  drawerStill = () => MEDS.some(x => x.key === m.key);   // (app.js, #517)
  const msg = el("p", {class: "hint edit-msg", role: "status"});
  const line = mrFields(r || draft, r ? "" : m.start, msg, {zoneOf: !!r});
  const form = el("form", {class: "jform", novalidate: true}, ...line.nodes,
    // (server/med_reminders.py counted_from) said where it's saved: its From is today after, the days before a line that ended
    r && mrCounts(r, m) ? el("p", {class: "hint", text: mrCounts(r, m)}) : null,
    el("div", {class: "btns"}, el("button", {class: "btn primary needs-server", type: "submit", text: r ? "Save" : "Add to schedule"}),
      el("button", {class: "btn", type: "button", text: "Cancel", onclick: ev => { drawerForget(ev.target); openMedication(m); }})), msg);   // (Cancel: what's typed is given up, drawer.js)
  form.onsubmit = ev => {
    ev.preventDefault();
    const out = line.read();
    if (!out) return;
    if (r) out.was = r.rev;   // (#1563) refused when someone saved it since
    mrSend(r ? `/${r.id}` : "", {method: r ? "PUT" : "POST", body: JSON.stringify({med: m.key, ...out})}, msg, m, r && (() => {
      const now = MEDS.find(x => x.key === m.key), line = (DATA.reminders || []).find(x => x.id === r.id);
      if (now && line) medReminderForm(now, line); else if (now) openMedication(now); else closeDrawer();
    }), {was: r});
  };
  body.append(form);
  showDrawer();
  if (said) sayIn(msg, said, true);
  line.first().focus({preventScroll: true});
}
/* a schedule line's fields (#1683: Add a schedule's, and How often in Add a medication): its times of day with their
   amounts, As needed and its usual amount, days, from and until, Remind me, and the time zone said. r: the line's values
   (null: a new one's); start: the medication's start, a new line's From when it's later than today; zoneOf: the zone
   said as the line's own ("the time zone it was set in"); blank: a new line's first time left empty (How often, optional),
   not 08:00. -> {nodes, from: its From, given(): whether anything is filled in, first(): what takes focus, read(): the
   line to send (without its medication), or null with what's wrong said in msg and focused} */
function mrFields(r, start, msg, {zoneOf = false, blank = false} = {}) {
  const uid = uidNext(), id = n => `mr-${n}-${uid}`;
  const times = el("div", {class: "mr-times"});
  const field = (t, attrs) => el("input", {type: "text", inputmode: t === "amount" ? "decimal" : "text", size: t === "amount" ? 5 : 9, maxlength: t === "amount" ? 12 : 40,
    autocomplete: "off", onkeydown: ev => { if (ev.key === "Enter") ev.preventDefault(); }, ...attrs});
  // each time named, and its id, by its place: one removed, those after it move up (#830: a second "Time 2" after it).
  // The only one's Remove is off, its reason its tip and description (#837: it did nothing, and said nothing)
  const named = () => [...times.children].forEach((row, i, all) => {
    const [input, amt, unit] = row.querySelectorAll("input"), rm = row.querySelector(".btn"), only = all.length < 2;
    input.id = id("t" + (i + 1)); input.setAttribute("aria-label", `Time ${i + 1}`); rm.setAttribute("aria-label", `Remove time ${i + 1}`);
    amt.setAttribute("aria-label", `Amount at time ${i + 1}`); unit.setAttribute("aria-label", `Unit at time ${i + 1}`);
    if (only) { rm.setAttribute("aria-disabled", "true"); rm.dataset.tip = "A schedule needs a time"; } else { rm.removeAttribute("aria-disabled"); delete rm.dataset.tip; }
  });
  const addTime = (v, a) => {
    // Enter in a time doesn't save the form, Save does (#853: a second Enter on Remove, in the next time's field, saved it)
    const input = el("input", {type: "time", required: true, onkeydown: ev => { if (ev.key === "Enter") ev.preventDefault(); }}); input.value = v || "";
    const amt = field("amount"), unit = field("unit");
    amt.value = a && a.amount != null ? String(a.amount) : ""; unit.value = a ? a.unit || "" : times.lastElementChild?.querySelectorAll("input")[2].value || "";
    // removed (never the only one), focus goes to the next time's field, or the one before (#830: it went to the page),
    // and that's said, as the next one takes its name (#853: "Time 2 removed; 2 times left")
    // the time and its Remove as before, its amount and unit on a line under them: the only time's tip (#837), above
    // Remove, covers none of them (#977)
    const row = el("div", {class: "mr-time"}, input, el("button", {class: "btn small", type: "button", text: "Remove", onclick: () => {
      const n = [...times.children].indexOf(row) + 1, left = times.children.length - 1;
      if (!left) return sayIn(msg, "A schedule needs a time, or As needed.");
      const to = row.nextElementSibling || row.previousElementSibling;
      row.remove(); more.hidden = false; named();
      to.querySelector("input").focus();
      sayIn(msg, `Time ${n} removed; ${left} time${left > 1 ? "s" : ""} left.`);
    }}), el("div", {}, el("label", {class: "jfield"}, "Amount", amt), el("label", {class: "jfield"}, "Unit", unit)));   // (named on the screen, not by a placeholder alone, #1197)
    times.append(row); more.hidden = times.children.length >= MR_MAX; named();
    return input;
  };
  // the time added said, in place of what was said last ("Time 2 removed; 1 time left" stayed, #867)
  const more = el("button", {class: "btn small mr-add", type: "button", text: "Add another time", onclick: () => { addTime("").focus(); sayIn(msg, `Time ${times.children.length} added.`); }});
  const days = new Set(r ? r.days : MR_DAYS.map(d => d[0]));
  // each day named by what it shows ("Mon"), so a person using voice control says what they see (WCAG 2.5.3), the whole
  // day its description, which screen readers say after it (its text in a hidden span the button points to)
  const dayBox = el("div", {class: "chips mr-days", role: "group", "aria-label": "Days of the week"}, ...MR_DAYS.map(([k, short]) => {
    const b = el("button", {type: "button", class: "toggle", "aria-pressed": days.has(k), "aria-describedby": id("day-" + k), text: short, onclick: () => {
      days.has(k) ? days.delete(k) : days.add(k); b.setAttribute("aria-pressed", days.has(k)); }});
    return b;
  }), MR_DAYS.map(([k, , long]) => el("span", {id: id("day-" + k), hidden: "", text: long})));
  // (#1412) a new line from today, or from the medication's start when that's later: one not started yet may be
  // scheduled ahead, from its start
  const from = el("input", {type: "date", id: id("from"), required: true}); from.value = r ? r.from : start > zToday() ? start : zToday();
  const until = el("input", {type: "date", id: id("until")}); until.value = r && r.until ? r.until : "";
  const zone = r && r.tz ? r.tz : DATES.zone || browserZone();
  // (#1684) the zone by its place ("New York time", dates.js zonePlace); UTC only because none is set (none read, or the
  // browser's own, which the first sign-in sets: settings.js atDefault's "at its default") said so, with where to set it
  const toSet = () => el("a", {href: "settings.html#sec-dates", text: "Settings → You → Display"});
  const zoneSaid = zoneOf && r.tz ? [`Times are in ${zonePlace(zone)}, the time zone it was set in.`]
    : zonePlace(zone) === "UTC" && (!DATES.zone || DATES.zone === browserZone())
      ? ["Times are in UTC, as no time zone is set. Set your time zone in ", toSet(), "."]
      : [`Times are in ${zonePlace(zone)}, your time zone (`, toSet(), ")."];
  const row = (lbl, input) => el("div", {class: "jfield"}, el("label", {for: input.id, text: lbl}), input);
  // As needed: no times, no reminders; its usual amount, to start each dose logged with
  const need = el("input", {type: "checkbox", checked: r && r.asneeded || null, onchange: () => shown()});
  const usual = field("amount", {id: id("amt")}), usualUnit = field("unit", {id: id("unit")});
  usual.value = r && r.dose && r.dose.amount != null ? String(r.dose.amount) : ""; usualUnit.value = r && r.dose ? r.dose.unit || "" : "";
  // (#1103) a new line's Remind me is on only where this person has a calendar feed (any of theirs: GET me's
  // calendar_feeds) for its reminders to reach; without one it starts off, saying a feed is needed
  const feeds = ME?.calendar_feeds || 0;
  const remind = el("input", {type: "checkbox", checked: (r ? r.on : feeds > 0) ? "" : null});
  const timed = el("div", {class: "jfield"}, el("span", {class: "jlabel", text: "Times of day, each with its amount"}), times, more);
  const usualBox = el("div", {class: "jwhen"}, row("Usual amount (optional)", usual), row("Unit", usualUnit));
  const remindBox = feeds ? el("div", {class: "btns"}, el("label", {class: "toggle"}, remind, "Remind me in my calendar"))
    : el("div", {}, el("div", {class: "btns"}, el("label", {class: "toggle"}, remind, "Remind me in my calendar")),
      el("p", {class: "hint", id: id("feed")}, "Reminders reach your calendar app only through a calendar feed, and you have none yet: make one under ",
      el("a", {href: `sharing.html?profile=${PROFILE.id}#calendar`, text: "Profile → Sharing → Calendar feed"}), "."));
  const shown = () => { timed.hidden = remindBox.hidden = need.checked; usualBox.hidden = !need.checked; };
  const nodes = [timed, el("div", {class: "btns"}, el("label", {class: "toggle"}, need, "As needed")), usualBox,
    el("div", {class: "jfield"}, el("span", {class: "jlabel", text: "Days"}), dayBox),
    el("div", {class: "jwhen"}, row("From", from), row("Until (optional)", until)), remindBox,
    el("p", {class: "hint"}, ...zoneSaid,
      " With Remind me on, your calendar app shows each one as a repeating event with its amount, from the calendar feed.")];
  if (r && r.times.length) r.times.forEach((t, i) => addTime(t, (r.amounts || [])[i])); else addTime(blank ? "" : "08:00");
  shown();
  const bad = (input, words) => { sayIn(msg, words, true); input.setAttribute("aria-invalid", "true"); input.addEventListener("input", () => input.removeAttribute("aria-invalid"), {once: true}); input.focus(); };
  // (#1683) anything changed from a new line's start: a time or amount, As needed, the days, From changed by hand, Until,
  // Remind me (then read() says what's missing, never dropped unsaid)
  let fromSet = false, remindWas = remind.checked;
  from.addEventListener("input", () => { fromSet = true; });
  const given = () => need.checked || [...times.querySelectorAll("input")].some(i => i.value.trim()) || days.size < MR_DAYS.length
    || fromSet || !!until.value || remind.checked !== remindWas;
  const read = () => {
    const rows = need.checked ? [] : [...times.children].map(t => t.querySelectorAll("input")).filter(t => t[0].value);
    if (!need.checked && !rows.length) { sayIn(msg, "Give at least one time of day.", true); times.querySelector("input").focus(); return null; }
    for (const t of rows) if (Number.isNaN(mrNum(t[1].value))) return bad(t[1], `${t[1].getAttribute("aria-label")} isn't a number above 0.`), null;
    if (need.checked && Number.isNaN(mrNum(usual.value))) return bad(usual, "The usual amount isn't a number above 0."), null;
    if (!days.size) { sayIn(msg, "Pick at least one day.", true); dayBox.querySelector("button").focus(); return null; }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(from.value)) { sayIn(msg, "Pick the date it starts from.", true); from.focus(); return null; }
    return {times: rows.map(t => t[0].value.slice(0, 5)), amounts: rows.map(t => ({amount: mrNum(t[1].value), unit: t[2].value.trim()})),
      days: MR_DAYS.map(d => d[0]).filter(d => days.has(d)), start: from.value, until: until.value || null, tz: zone, asneeded: need.checked,
      dose: need.checked ? {amount: mrNum(usual.value), unit: usualUnit.value.trim()} : null, on: !need.checked && remind.checked};
  };
  return {nodes, from, given, read, fromSet: () => fromSet, first: () => need.checked ? need : times.querySelector("input")};
}
/* a line's times with their amounts, and its days (As needed: its usual amount), to tell whether two are alike as the server keeps them */
const mrGives = r => {
  const amt = a => [a?.amount ?? null, (a?.unit || "").trim().replace(/\s+/g, " ")];
  return JSON.stringify(r.asneeded ? ["as needed", amt(r.dose)]
    : [r.times.map((t, i) => [t, ...amt((r.amounts || [])[i])]).sort((a, b) => (a[0] > b[0]) - (a[0] < b[0])), MR_DAYS.map(d => d[0]).filter(d => r.days.includes(d))]);
};
/* which lines of its medication count after line r's last day, the first to, as the ones to change; "" with none */
function mrNext(r) {
  const after = (DATA.reminders || []).filter(x => x.med === r.med && x.from > r.until), first = after.map(x => x.from).sort()[0];
  const next = after.filter(x => x.from === first).map(mrSays);
  return next.length ? ` To change the schedule after today, edit ${next.length > 1 ? "these lines" : "this line"} instead: ${next.join("; ")}.` : "";
}
/* a line changed (was: before; sent: as asked; now: as the server answers it's kept) on its last day, a dose of today
   logged: its times, amounts, days and From are kept as they were (server/med_reminders.py counted_from). -> what to say
   then: nothing changed, naming the lines that count after today, or what else of it did; null when they changed */
function mrKept(was, sent, now) {
  const gives = mrGives(was);
  if (!now?.until || mrGives(sent) === gives || mrGives(now) !== gives) return null;
  if (now.until !== was.until || now.on !== was.on)
    return `Schedule saved. Today's dose is already logged, so its times, amounts${sent.start !== was.from ? ", days and From" : " and days"} stay as they were.`;
  return "Nothing was changed. This line ends today, and today's dose is already logged, so today stays as it was." + mrNext(now);
}
/* a schedule line's change sent, its reply put in place. again: its form's, to draw it again once refused as changed
   since (followups.js staleSaid, #1563). at (#1683): the drawerNow() its form's save began at, when an earlier request
   went first (Add a medication's), so a drawer opened or closed meanwhile isn't drawn over; quiet: its caller says it;
   was: the line its form changed, to say so in a toast where the server kept it as it was (mrKept).
   -> true once saved, what was said when refused, or undefined with a save from it on its way already */
async function mrSend(path, opts, msg, m, again = null, {at: began = null, quiet = false, was = null} = {}) {
  const free = drawerBusy(msg), at = began ?? drawerNow();
  if (!free) return;   // (its save on its way already)
  sayIn(msg, "Saving…");
  let r, j;
  try { r = await api(`profiles/${PROFILE.id}/medications/reminders${path}`, opts); j = await r.json().catch(() => ({})); }
  catch (err) { free(); const said = noServer(msg); sayIn(msg, said, true); return said; }
  free();
  if (!r.ok) {
    const said = typeof j.detail === "string" ? j.detail : `Couldn't save the schedule (${r.status}).`;
    if (r.status === 409 && again) staleSaid(msg, said, again); else sayIn(msg, said, true);
    return said;
  }
  const same = drawerSaved(msg, at);   // saved (drawer.js): drawn again if the drawer still shows it
  storePut("reminders", j);
  if (same) medAgain(MEDS.find(x => x.key === m.key));
  const sw = opts.method === "PATCH" && JSON.parse(opts.body), now = j.reminders?.[0] || {};
  const kept = was && opts.method === "PUT" ? mrKept(was, JSON.parse(opts.body), j.reminder) : null;
  if (kept) { announce.unsay("Saving…"); toast(kept, {timeout: 20000}); }
  else if (!quiet) announce(opts.method === "DELETE" ? "Removed from the schedule." : !sw ? "Schedule saved." + (j.tomorrow ? " It counts from tomorrow: today's dose is already logged." : "")
    : "paused" in sw ? (now.paused ? "Paused: its doses leave Today and the counts." : "Resumed: its doses are on Today again.")
    : now.on ? "Remind me on." : "Remind me off.");
  return true;
}
